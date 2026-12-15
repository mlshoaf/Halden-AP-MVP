"""Compile reviewed Markdown addenda to dated snapshots of the base catalog."""
import argparse
from datetime import date
from decimal import Decimal
import hashlib
import json
from pathlib import Path
import re
import tomllib

from pydantic import Field

from .catalog import RuleCatalog, load_catalog
from .models import Account, Nature, StrictModel

# Each input updates every rule that uses that boundary. The operators remain in Python.
PARAMETERS = {
    "capitalization_usd": [("MEM-CAP", "capitalization_threshold_usd")],
    "prepaid_usd": [("PRE-QUALIFY", "amount_gte_usd"), ("PRE-EXPENSE", "amount_lt_usd")],
    "prepaid_months": [("PRE-QUALIFY", "duration_months_strictly_greater_than"),
                       ("PRE-EXPENSE", "duration_months_lte")],
    "review_usd": [("RV-LARGE", "amount_gte_usd")],
    "small_usd": [("RV-SMALL", "amount_lt_usd")],
    "entertainment_usd": [("SP-ENTERTAIN", "per_attendee_gt_usd")],
}


class Change(StrictModel):
    version: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,31}$")
    effective_from: date
    thresholds: dict[str, str] = Field(default_factory=dict)
    accounts: dict[Nature, Account] = Field(default_factory=dict)


class Approval(StrictModel):
    source: str
    reviewer: str = Field(min_length=1, max_length=100)
    reviewed_on: date


class Release(StrictModel):
    base_digest: str
    approvals: list[Approval] = Field(min_length=1)
    sha256: str


def parse(source):
    block = re.fullmatch(r"# Halden AP policy amendment\s+```toml\n(.+?)\n```", source.strip(), re.S)
    if not block:
        raise ValueError("Use the supplied Markdown amendment format with one TOML block")
    values = tomllib.loads(block[1])
    if type(values.get("effective_from")) is not date:
        raise ValueError("Use an unquoted ISO effective date")
    return Change.model_validate(values)


def apply_change(previous: RuleCatalog, change: Change):
    updated = previous.model_copy(deep=True)
    rules = {r.rule_id: r for r in updated.rules}
    edits = []
    for name, value in change.thresholds.items():
        if name not in PARAMETERS:
            raise ValueError(f"Unsupported threshold {name}")
        pattern = r"[1-9]\d{0,2}" if name == "prepaid_months" else r"(?:0|[1-9]\d{0,11})(?:\.\d{1,2})?"
        if not re.fullmatch(pattern, value, re.ASCII) or Decimal(value) <= 0:
            raise ValueError(f"Invalid positive threshold for {name}")
        for rid, field in PARAMETERS[name]:
            rule = rules[rid]
            before = rule.parameters[field]
            if Decimal(value) != Decimal(before):
                edits.append(f"{rid} ({rule.policy_refs[0]}) {field} {before} -> {value}")
                rule.parameters[field] = value
    if "capitalization_usd" in change.thresholds:
        # Credits can reverse assets acquired under any earlier threshold.
        unit = rules["CAP-UNIT"].parameters
        unit["credit_floor_usd"] = str(min(Decimal(unit.get("credit_floor_usd", unit["base_unit_threshold_usd"])),
                                           Decimal(change.thresholds["capitalization_usd"])))
    if Decimal(rules["RV-SMALL"].parameters["amount_lt_usd"]) >= Decimal(rules["RV-LARGE"].parameters["amount_gte_usd"]):
        raise ValueError("Small amount must be below the mandatory review threshold")
    for nature, account in change.accounts.items():
        old, ref, rid = updated.posting(nature)
        if not rid or nature == "asset_service" or account in rules["RV-ASSET"].account_options:
            raise ValueError(f"Unsupported expense mapping for {nature}")
        if nature == "customs":
            rule = rules["MEM-CUSTOMS"]
            old, ref, rid = rule.account_options[0], rule.policy_refs[0], rule.rule_id
            rule.account_options = [account]
        else:
            updated._postings[nature] = (account, ref, rid)
            if account not in rules[rid].account_options:
                rules[rid].account_options.append(account)
        if old != account:
            edits.append(f"{nature} ({ref}) GL {old} -> {account}")
    if not edits:
        raise ValueError("Amendment changes no supported value")
    updated.policy_version = change.version
    return updated, edits


def compile_release(base, approvals):
    """Resolve once at startup. Audit reviewer data stays out of model requests."""
    versions = {base.policy_version}
    previous, last = base, max(base.memo_dates.values())
    timeline = []
    for approval in approvals:
        change = parse(approval.source)
        if change.version in versions or change.effective_from <= last:
            raise ValueError(f"Use a new version and an effective date after {last}")
        updated, edits = apply_change(previous, change)
        updated.reviewer, updated.reviewed_on = approval.reviewer, approval.reviewed_on
        updated.policy_sha256 = hashlib.sha256(
            (previous.policy_sha256 + "\n" + approval.source).encode()).hexdigest()
        updated._notice = (previous._notice + f"\nPolicy amendment {change.version} from "
                           f"{change.effective_from}. These changes supersede earlier values.\n" + "\n".join(edits))
        if len(updated._notice) > 6000:
            raise ValueError("Amendment history exceeds the prompt budget. Consolidate the base policy first.")
        versions.add(change.version)
        previous, last = updated, change.effective_from
        timeline.append((last, updated))
    base._timeline = timeline
    return base


def digest(base, approvals):
    data = [base._digest, [a.model_dump(mode="json") for a in approvals]]
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def read_release(path, base):
    release = Release.model_validate_json(path.read_bytes())
    if release.base_digest != base._digest or release.sha256 != digest(base, release.approvals):
        raise ValueError("Policy release checksum or base catalog mismatch")
    return release


def active_catalog(settings):
    base = load_catalog(policy_path=settings.data_dir / "policy.md")
    if settings.policy_release:
        release = read_release(settings.policy_release, base)
        compile_release(base, release.approvals)
        base._digest = release.sha256
    return base


def probe(catalog, day, amount):
    """Exercise the actual engine with fixed purchase facts and a known vendor."""
    from .models import Facts, InvoiceLine
    from .rules import decide
    line = InvoiceLine(invoice_id="POLICY-CHECK", invoice_date=day, vendor="Known example",
                       description="Raw steel for production", quantity=1, unit_price=amount, amount=amount)
    facts = Facts(nature="raw_material", useful_life_over_year=None, asset_is_capitalized=None,
                  attendee_count=None, advance_payment=None, vendor_instruction=False, uncertain=False,
                  missing_information=[], evidence_quotes=["Raw steel"], policy_refs=["2.1"],
                  purchase_summary="Raw steel for production")
    decision = decide(line, facts, True, catalog=catalog)
    print(f"{day} | v{catalog.at(day).policy_version} | USD {amount} | GL {decision.account} | "
          f"review={decision.requires_review} | {', '.join(decision.review_reasons) or 'none'}")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["check", "publish", "inspect"])
    parser.add_argument("file", type=Path)
    parser.add_argument("--previous", type=Path, help="Existing approved release to extend")
    parser.add_argument("--reviewer")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--probe", nargs=2, metavar=("INVOICE_DATE", "USD"))
    args = parser.parse_args(argv)
    if args.action == "publish" and not (args.reviewer and args.output):
        parser.error("Publishing requires --reviewer and a new --output file")
    if args.action != "publish" and (args.reviewer or args.output):
        parser.error("Only publish accepts --reviewer and --output")
    try:
        base = load_catalog()
        if args.action == "inspect":
            if args.previous:
                parser.error("Inspect accepts one release")
            approvals = read_release(args.file, base).approvals
        else:
            approvals = read_release(args.previous, base).approvals if args.previous else []
            approvals.append(Approval(source=args.file.read_text(encoding="utf-8-sig"),
                                      reviewer=args.reviewer or "preview", reviewed_on=date.today()))
        compile_release(base, approvals)
        print(f"Validated {len(approvals)} amendment(s) against v{base.policy_version}")
        print(base.latest._notice.strip())
        if args.probe:
            probe(base, date.fromisoformat(args.probe[0]), args.probe[1])
        if args.action == "inspect":
            for approved in approvals:
                version = parse(approved.source).version
                print(f"v{version} | {approved.reviewer} | reviewed {approved.reviewed_on}")
        if args.action == "publish":
            release = Release(base_digest=base._digest, approvals=approvals, sha256=digest(base, approvals))
            args.output.parent.mkdir(parents=True, exist_ok=True)
            with args.output.open("x", encoding="utf-8", newline="\n") as stream:
                stream.write(release.model_dump_json(indent=2) + "\n")
            print(f"Published {args.output} | SHA-256 {release.sha256}")
    except (OSError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()

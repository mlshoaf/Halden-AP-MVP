"""Validate the signed rule catalog and generate its policy index."""
import hashlib
import json
from pathlib import Path
import re
from datetime import date
from typing import Literal, get_args

from pydantic import Field, PrivateAttr, model_validator

from .config import ROOT
from .models import ACCOUNTS, Nature, StrictModel


class RuleDefinition(StrictModel):
    rule_id: str = Field(pattern=r"^[A-Z]+-[A-Z0-9-]+$")
    title: str = Field(min_length=1)
    kind: Literal["governance", "account", "capitalization", "prepaid", "special", "review", "memo", "assumption", "recognition", "safety"]
    authority: Literal["policy", "implementation_assumption", "recognition_heuristic"]
    policy_refs: list[str]
    required_facts: list[str]
    conditions: list[str] = Field(min_length=1)
    exclusions: list[str]
    outcome: str = Field(min_length=1)
    account_options: list[str]
    review_reasons: list[str]
    parameters: dict[str, str]
    effective_from: date | None
    overrides: list[str]
    examples: list[str] = Field(min_length=1)


class RuleCatalog(StrictModel):
    schema_version: Literal["1"]
    ruleset_version: str
    policy_file: Literal["policy.md"]
    policy_version: str = Field(min_length=1, max_length=64)
    policy_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    review_status: Literal["draft", "approved"]
    reviewer: str | None
    reviewed_on: date | None
    facts: dict[str, str]
    policy_review_reasons: list[str]
    system_review_reasons: list[str]
    rules: list[RuleDefinition] = Field(min_length=1)

    # Only approved input files populate these runtime fields.
    _postings: dict[str, tuple[str, str, str]] = PrivateAttr(default_factory=dict)
    _extra_history: dict[str, list[str]] = PrivateAttr(default_factory=dict)
    _timeline: list[tuple[date, "RuleCatalog"]] = PrivateAttr(default_factory=list)
    _notice: str = PrivateAttr(default="")
    _digest: str = PrivateAttr(default="")

    @property
    def release_digest(self):
        return self._digest

    @property
    def schedule(self):
        return [{"version": snapshot.policy_version, "effective_from": start.isoformat()}
                for start, snapshot in self._timeline]

    @property
    def amendment_text(self):
        return self._notice

    def at(self, day: date):
        return next((snapshot for start, snapshot in reversed(self._timeline) if day >= start), self)

    @property
    def latest(self):
        return self._timeline[-1][1] if self._timeline else self

    @property
    def memo_dates(self):
        return {ref: r.effective_from for r in self.rules if r.kind == "memo"
                for ref in r.policy_refs if ref.startswith("A.")}

    def historical_accounts(self, section):
        # Some historical postings have more than one valid treatment per section.
        possible = set(self._extra_history.get(section, ()))
        possible.update(gl for gl, ref, _ in self._postings.values() if ref == section)
        return possible

    def posting(self, nature):
        """The resolved GL, primary policy section and authorizing rule for a purchase."""
        return self._postings.get(nature, (None, None, None))

    @model_validator(mode="after")
    def catalog_integrity(self):
        if self.review_status == "draft" and (self.reviewer is not None or self.reviewed_on is not None):
            raise ValueError("Draft rules must not imply sign-off")
        if self.review_status == "approved" and (not self.reviewer or not self.reviewed_on):
            raise ValueError("Approval requires an identified reviewer and review date")
        ids = [r.rule_id for r in self.rules]
        if len(ids) != len(set(ids)):
            raise ValueError("Duplicate rule IDs")
        reasons = set(self.policy_review_reasons + self.system_review_reasons)
        by_id = {r.rule_id: r for r in self.rules}
        for rule in self.rules:
            if not set(rule.account_options) <= set(ACCOUNTS):
                raise ValueError(f"Unknown account in {rule.rule_id}")
            if not set(rule.required_facts) <= set(self.facts):
                raise ValueError(f"Unknown required fact in {rule.rule_id}")
            if not set(rule.review_reasons) <= reasons:
                raise ValueError(f"Unknown review reason in {rule.rule_id}")
            if rule.authority == "policy" and not rule.policy_refs:
                raise ValueError(f"Policy rule needs a source: {rule.rule_id}")
            if rule.kind == "assumption" and rule.authority != "implementation_assumption":
                raise ValueError("An assumption cannot be presented as a policy requirement")
            if rule.kind == "recognition" and rule.authority != "recognition_heuristic":
                raise ValueError("Recognition rules must be identified as heuristics")
            if not set(rule.overrides) <= set(ids):
                raise ValueError(f"Unknown overridden rule in {rule.rule_id}")
            if rule.kind == "memo" and rule.effective_from is None:
                raise ValueError("A memo requires an effective date")
            for values in (rule.policy_refs, rule.required_facts, rule.overrides):
                if len(values) != len(set(values)):
                    raise ValueError(f"Duplicate reference in {rule.rule_id}")
        def visit(rule_id, trail):
            if rule_id in trail:
                raise ValueError("Cyclic overrides")
            for target in by_id[rule_id].overrides:
                visit(target, trail | {rule_id})
        for rule_id in ids:
            visit(rule_id, set())
        return self


def load_catalog(path: Path | None = None, policy_path: Path | None = None) -> RuleCatalog:
    specs = ROOT / "specs"
    source = (path or specs / "rule_catalog.json").read_bytes()
    if path is None:
        signoff = json.loads((specs / "phase1-signoff.json").read_text(encoding="utf-8"))
        if hashlib.sha256(source).hexdigest() != signoff["catalog_sha256"]:
            raise ValueError("Base catalog differs from its signed snapshot")
    catalog = RuleCatalog.model_validate_json(source)
    raw = (policy_path or ROOT / "policy.md").read_bytes()
    if hashlib.sha256(raw).hexdigest() != catalog.policy_sha256:
        raise ValueError("Policy changed: catalog policy hash differs from the supplied policy")
    refs = set(re.findall(r"^### ((?:\d+|A)\.\d+) ", raw.decode("utf-8-sig"), re.M))
    if any(not set(r.policy_refs) <= refs for r in catalog.rules):
        raise ValueError("Catalog cites an unknown policy section")
    bindings = (specs / "policy_bindings.json").read_bytes()
    mappings = json.loads(bindings)
    choices = mappings["posting_options"]
    catalog._extra_history = mappings["additional_historical_accounts"]
    if any(ref not in refs or not set(values) <= ACCOUNTS.keys()
           for ref, values in catalog._extra_history.items()):
        raise ValueError("Invalid historical account reference")
    by_id = {r.rule_id: r for r in catalog.rules}
    if set(choices) != set(get_args(Nature)) - {"no_account", "unknown"}:
        raise ValueError("Incomplete purchase mappings")
    for nature, (rid, option) in choices.items():
        rule = by_id.get(rid)
        if not rule or type(option) is not int or not 0 <= option < len(rule.account_options):
            raise ValueError(f"Invalid purchase mapping for {nature}")
        catalog._postings[nature] = (rule.account_options[option], rule.policy_refs[0], rid)
    catalog._digest = hashlib.sha256(source + bindings).hexdigest()
    return catalog


def render_rules(catalog: RuleCatalog) -> str:
    """Summarize active policy entries without duplicating the signed catalog."""
    lines = [
        "# AP coding rules", "",
        f"Policy v{catalog.policy_version} and ruleset {catalog.ruleset_version}. "
        "Regenerate this index with `python run.py spec --write`.", "",
        "The [policy](policy.md) governs coding. The [catalog](specs/rule_catalog.json) records "
        "parameters, assumptions, examples and precedence. Its [sign-off](specs/phase1-signoff.json) "
        "covers the original specification. Archived recognition heuristics remain in that signed file only.", "",
        "[Materiality](ap_coder/materiality.py) checks which gaps matter. "
        "[Accounting rules](ap_coder/rules.py) apply the treatments and controls. "
        "[Confidence](ap_coder/confidence.py) assigns a level and any conditional candidates. "
        "Mandatory review applies at every confidence level.", "",
        "| Rule ID | Treatment or control | Policy sections | Parameters or effective date |",
        "| --- | --- | --- | --- |",
    ]
    for rule in catalog.rules:
        if rule.kind == "recognition":
            continue
        details = [f"`{k}={v}`" for k, v in rule.parameters.items()]
        if rule.effective_from:
            details.append(f"From {rule.effective_from}")
        refs = ", ".join(rule.policy_refs) or "Implementation"
        lines.append(f"| {rule.rule_id} | {rule.title} | {refs} | {', '.join(details)} |")
    return "\n".join(lines) + "\n"

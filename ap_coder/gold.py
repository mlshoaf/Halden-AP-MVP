"""Prepare, evaluate, query and export the historical postings."""
import argparse
import asyncio
import csv
from dataclasses import replace
from datetime import date
import hashlib
import json
from pathlib import Path
import random
import re

from pydantic import ValidationError

from .catalog import ROOT, load_catalog
from .config import Settings
from .models import ACCOUNTS, InvoiceLine
from .results import ResultsStore
from .review import ReviewService, RUBRIC_VERSION, PIPELINE_VERSION

DEFAULT_DB = ROOT / "evaluation/results.sqlite"


def policy_refs(value):
    return sorted(set(part for part in re.split(r"[;,|\s]+", value.strip()) if part))


def check_labels(account, refs, invoice_date, catalog):
    """Diagnostics only: never rewrite a posted label to fit the policy."""
    issues = []
    available = {ref for rule in catalog.rules for ref in rule.policy_refs}
    if account is not None and account not in ACCOUNTS:
        issues.append("unknown_account")
    if not refs:
        issues.append("missing_policy_ref")
    if not set(refs) <= available:
        issues.append("unknown_policy_ref")
    memo_dates = {ref: rule.effective_from for rule in catalog.rules if rule.kind == "memo"
                  for ref in rule.policy_refs if ref.startswith("A.")}
    try:
        day = date.fromisoformat(invoice_date)
        if any(ref in memo_dates and day < memo_dates[ref] for ref in refs):
            issues.append("policy_ref_not_yet_effective")
    except ValueError:
        pass  # Input validation separately reports invalid dates.
    # Narrow conservative compatibility check with known exceptions included.
    # Multi-reference citations may describe overrides; do not force one-to-one mapping.
    possible = {
        "2.1": {"5100", "6200"}, "2.2": {"5200", "6200", "1500"},
        "2.3": {"5300", "1500"}, "2.4": {"6100"}, "2.5": {"6200", "1500", "1400"},
        "2.6": {"6300", "1400"}, "2.7": {"6400", "1400", "5300", "6900"},
        "2.8": {"6500", "1400", "6900", "6700"}, "2.9": {"6600", "1400"},
        "2.10": {"6650", "1400"}, "2.11": {"6700", "1400"}, "2.12": {"6800", "1500"},
        "2.13": {"6900", "1400"}, "3.1": {"1500", "6800", "6200"},
        "3.3": {"1500"}, "3.4": {"1500", "6200"}, "4.1": {"1400"},
        "5.1": {"6900", "6500", "6700", "1400"}, "5.2": {"6900", "1400"}, "5.3": {"6500"},
    }
    if len(refs) == 1 and refs[0] in possible and account not in possible[refs[0]]:
        issues.append("account_policy_pair_incompatible")
    return issues


def record_from_row(row, source_row_number=None, has_gold=True, catalog=None):
    raw = {key: value for key, value in row.items() if key not in {"account", "policy_ref"}}
    values = {key: value or None if key in {"service_start", "service_end"} else value for key, value in raw.items()}
    errors = []
    try:
        InvoiceLine.model_validate(values)
    except ValidationError as exc:
        errors = [{"field": ".".join(map(str, e["loc"])), "type": e["type"], "message": e["msg"]} for e in exc.errors()]
    account_value = row.get("account")
    expected = (str(account_value).strip() or None) if account_value is not None else None
    refs = policy_refs(str(row.get("policy_ref", "")))
    return {"source_row_number": source_row_number, "input": raw, "input_errors": errors,
            "has_gold": has_gold, "expected_account": expected, "expected_policy_refs": refs,
            "label_check": check_labels(expected, refs, str(raw.get("invoice_date", "")), catalog or load_catalog()) if has_gold else []}


def invoice_from_record(record):
    return InvoiceLine.model_validate({key: value or None if key in {"service_start", "service_end"} else value
                                      for key, value in record["input"].items()})


def read_gold(path: Path, catalog=None):
    catalog = catalog or load_catalog()
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        required = {"invoice_id", "invoice_date", "vendor", "description", "quantity", "unit_price", "amount", "account", "policy_ref"}
        if not required <= set(reader.fieldnames or []):
            raise ValueError("History CSV is missing required columns")
        records = [record_from_row(row, i + 2, catalog=catalog) for i, row in enumerate(reader)]
    if not records:
        raise ValueError("History CSV is empty")
    return records


def metadata(source: Path | None, scope, model=None, reasoning_effort=None, mode="single"):
    catalog = load_catalog()
    code_files = sorted((ROOT / "ap_coder").glob("*.py"))
    digest = hashlib.sha256(b"".join(path.name.encode() + path.read_bytes() for path in code_files)).hexdigest()
    return {
        "label_authority": "unlabeled" if scope.get("source") == "api_coding" else "historical_postings",
        "comparison_note": "Posted accounts and sections measure agreement with history. Review outcomes are unavailable.",
        "source": str(source) if source else None, "source_sha256": hashlib.sha256(source.read_bytes()).hexdigest() if source else None,
        "scope": scope, "model": model, "reasoning_effort": reasoning_effort, "policy_sha256": catalog.policy_sha256,
        "ruleset_version": catalog.ruleset_version, "rubric_version": RUBRIC_VERSION, "implementation_sha256": digest,
        "review_labels_available": False,
        "pipeline_version": PIPELINE_VERSION, "verification_mode": mode,
    }


async def score_run(store, run_id, records, settings, history_before, interpreter=None):
    service = ReviewService(settings, interpreter=interpreter, history_before=history_before)
    status = "complete"
    try:
        for index, record in enumerate(records):
            if record["input_errors"]:
                continue
            # Targets remain in the ledger; only unlabeled InvoiceLine reaches the model.
            result = await service.code_line(invoice_from_record(record), index)
            store.save_result(run_id, index, result)
            print(f"history row {index + 1}/{len(records)}: {result.status}", flush=True)
            if result.status == "error" and result.error_code in {"provider_authentication", "provider_request", "provider_billing", "missing_api_key"}:
                status = "stopped_provider_error"
                break
    except BaseException:
        status = "failed"
        raise
    finally:
        await service.close()
        store.finish(run_id, status)
    return store.run(run_id)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", nargs="?", choices=["prepare", "live", "compare", "query", "export"], default="prepare")
    parser.add_argument("--source", type=Path, default=ROOT / "ap_history.csv")
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--month", help="YYYY-MM or all; live defaults to latest month, prepare to all")
    parser.add_argument("--limit", type=int)
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--run-id")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--mismatches-only", action="store_true")
    parser.add_argument("--confidence", type=int, choices=range(1, 6))
    parser.add_argument("--status", choices=["pending", "input_invalid", "decided", "abstained", "error"])
    parser.add_argument("--reasoning-effort", help="Optional provider reasoning override for this run; does not edit .env")
    parser.add_argument("--mode", choices=["single", "two_pass"], help="Live mode override; compare runs both using shared initial assessments")
    args = parser.parse_args(argv)
    if args.limit is not None and not 1 <= args.limit <= 10000:
        parser.error("--limit must be 1..10000")
    try:
        store = ResultsStore(args.db)
        if args.action in {"query", "export"}:
            if not args.run_id:
                parser.error("--run-id is required")
            report = store.run(args.run_id)
            if args.action == "export":
                if not args.output:
                    parser.error("--output is required for export")
                store.export(args.run_id, args.output)
                print(f"Exported run {args.run_id} to {args.output}")
            else:
                report["results"] = store.rows(args.run_id, limit=args.limit or 20, confidence=args.confidence,
                                                status=args.status, mismatches_only=args.mismatches_only)
                print(json.dumps(report, indent=2, ensure_ascii=False))
            return 0
        records = read_gold(args.source)
        valid_dates = []
        for record in records:
            try:
                valid_dates.append(date.fromisoformat(record["input"]["invoice_date"]))
            except ValueError:
                pass
        months = sorted({day.isoformat()[:7] for day in valid_dates})
        live = args.action in {"live", "compare"}
        if live and not months:
            parser.error("No valid dates for a held-out-month evaluation")
        month = args.month or (months[-1] if live else "all")
        if month != "all":
            date.fromisoformat(month + "-01")
            records = [r for r in records if r["input"]["invoice_date"].startswith(month + "-")]
        if not records:
            parser.error("No rows match this month")
        cutoff = min(valid_dates) if month == "all" and valid_dates else date.fromisoformat(month + "-01") if month != "all" else None
        if live:
            random.Random(args.seed).shuffle(records)
            records = records[:args.limit or 5]
            settings = Settings.from_env()
            if args.reasoning_effort:
                settings = replace(settings, reasoning_effort=args.reasoning_effort)
            if args.mode:
                settings = replace(settings, verification_mode=args.mode)
            if not settings.api_key:
                parser.error("Configure OPENAI_API_KEY locally for live evaluation")
        else:
            records = records[:args.limit] if args.limit else records
            settings = None
        scope = {"month": month, "selection": "seeded uniform shuffle" if settings else "source order",
                 "seed": args.seed, "reference_history_before": cutoff.isoformat() if cutoff else None}
        if args.action == "compare":
            from .comparison import compare_run
            report = asyncio.run(compare_run(store, records, settings, cutoff, args.source, scope))
            if args.output:
                args.output.parent.mkdir(parents=True, exist_ok=True)
                args.output.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
                for key, suffix in [("single_pass", "single"), ("two_pass", "two-pass")]:
                    store.export(report[key]["run_id"], args.output.with_name(args.output.stem + "-" + suffix + ".csv"))
            print(json.dumps({key: value for key, value in report.items() if key != "rows"}, indent=2))
            return 0 if report["two_pass"]["status"] == "complete" else 1
        info = metadata(args.source, scope, settings.model if settings else None,
                        settings.reasoning_effort if settings else None, settings.verification_mode if settings else "single")
        run_id = store.create_run(records, info, status="running" if settings else "prepared")
        if settings:
            report = asyncio.run(score_run(store, run_id, records, settings, cutoff))
        else:
            report = store.run(run_id)
        if args.output:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(json.dumps(report, indent=2, ensure_ascii=False))
        return 0 if report["status"] != "stopped_provider_error" else 1
    except (ValueError, OSError, KeyError) as exc:
        parser.exit(2, f"Benchmark error: {exc}\n")


if __name__ == "__main__":
    raise SystemExit(main())

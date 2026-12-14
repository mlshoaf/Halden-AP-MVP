"""Reproducible rule checks and opt-in live evaluation. No gold facts enter live prompts."""
import argparse
import asyncio
from collections import Counter, defaultdict
import csv
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import random
import time

from pydantic import ValidationError

from .config import ROOT, Settings
from .models import Decision, Evidence, Facts, InvoiceLine, Usage
from .retrieval import HistoryStore, PolicyStore
from .rules import decide
from .review import SUPPORTED_POLICY_SHA256, ReviewDecision, ReviewService
from evaluation.cases import CASES


def compare(result, expected):
    if not isinstance(result, (Decision, ReviewDecision)):
        return {key: False for key in ("account", "status", "review_flag", "review_reasons", "required_refs")}
    return {
        "account": result.account == expected["account"],
        "status": result.status == expected["status"],
        "review_flag": result.requires_review == expected["requires_review"],
        "review_reasons": set(result.review_reasons) == set(expected["review_reasons"]),
        "required_refs": set(expected["required_refs"]).issubset(result.policy_refs),
    }


def ratio(numerator, denominator):
    return round(numerator / denominator, 6) if denominator else None


def summarize(records):
    n = len(records)
    successful = [r for r in records if r["result"]["status"] != "error"]
    tp = sum(r["checks"]["review_flag"] and r["expected"]["requires_review"] for r in records)
    fp = sum(not r["checks"]["review_flag"] and not r["expected"]["requires_review"] for r in records)
    fn = sum(not r["checks"]["review_flag"] and r["expected"]["requires_review"] for r in records)
    latency = sorted(r["elapsed_ms"] for r in records)
    usage = {key: sum(r["result"].get("evidence", {}).get("usage", {}).get(key, 0) for r in records)
             for key in ("input_tokens", "output_tokens", "cached_input_tokens")}
    # Counting a provider failure as an incorrect outcome prevents accuracy inflation.
    return {
        "cases": n, "fully_passed": sum(all(r["checks"].values()) for r in records),
        "pass_rates": {key: ratio(sum(r["checks"][key] for r in records), n)
                       for key in ("account", "status", "review_flag", "review_reasons", "required_refs")},
        "errors": n - len(successful),
        "abstentions": sum(r["result"]["status"] == "abstained" for r in records),
        "review_precision": ratio(tp, tp + fp), "review_recall": ratio(tp, tp + fn),
        "no_review_rate": ratio(sum(r["result"].get("requires_review") is False for r in records), n),
        "latency_ms": {"p50": latency[math.ceil(n * .50) - 1] if n else None,
                       "p95": latency[math.ceil(n * .95) - 1] if n else None},
        "usage_successful_responses_only": usage,
        "failed_cases": [r["name"] for r in records if not all(r["checks"].values())],
    }


def read_history(path):
    valid, invalid, raw = [], [], []
    with path.open(newline="", encoding="utf-8-sig") as stream:
        for row in csv.DictReader(stream):
            raw.append(row)
            values = {k: (v or None) if k in {"service_start", "service_end"} else v
                      for k, v in row.items() if k not in {"account", "policy_ref"}}
            try:
                valid.append((InvoiceLine(**values), row["account"]))
            except ValidationError as exc:
                invalid.append({"invoice_id": row["invoice_id"],
                                "errors": [{"type": e["type"], "message": e["msg"]} for e in exc.errors()]})
    ids = [r["invoice_id"] for r in raw]
    audit = {
        "rows": len(raw), "unique_invoice_ids": len(set(ids)), "duplicate_invoice_ids": len(ids) - len(set(ids)),
        "vendors": len({r["vendor"] for r in raw}), "date_min": min(r["invoice_date"] for r in raw),
        "date_max": max(r["invoice_date"] for r in raw),
        "account_counts": dict(sorted(Counter(r["account"] for r in raw).items())),
        "service_date_pairs": sum(bool(r["service_start"] and r["service_end"]) for r in raw),
        "credit_lines": sum(line.amount < 0 for line, _ in valid),
        "valid_input_rows": len(valid), "invalid_input_rows": len(invalid), "invalid_rows": invalid,
        "label_warning": "Historical accounts and citations are human postings. Review flags are unavailable.",
    }
    return valid, audit


def sample_history(valid, count):
    month = max(line.invoice_date.isoformat()[:7] for line, _ in valid)
    groups = defaultdict(list)
    for line, label in valid:
        if line.invoice_date.isoformat().startswith(month):
            groups[label].append((line, label))
    rng = random.Random(7)
    for label in sorted(groups):
        rng.shuffle(groups[label])
    selected = []
    while len(selected) < count and any(groups.values()):
        for label in sorted(groups):
            if groups[label] and len(selected) < count:
                selected.append(groups[label].pop())
    return month, selected


def rules_evaluation(settings, cases):
    policy = PolicyStore(settings.data_dir / "policy.md")
    if policy.sha256 != SUPPORTED_POLICY_SHA256:
        policy.close()
        raise ValueError("Policy hash does not match implemented rules")
    history = HistoryStore(settings.data_dir / "ap_history.csv", settings.cache_dir)
    records = []
    try:
        for case in cases:
            started = time.perf_counter()
            line = InvoiceLine(**case["line"])
            chunks = policy.retrieve(line)
            evidence = Evidence(policy_version=policy.version, policy_sha256=policy.sha256,
                                retrieved_policy_refs=[c.ref for c in chunks], history_invoice_ids=[],
                                model="supplied-facts-no-model-call", input_quotes=[], usage=Usage())
            result = decide(line, Facts(**case["facts"]), case["known_vendor"], evidence)
            records.append({"name": case["name"], "split": case["split"], "expected": case["expected"],
                            "checks": compare(result, case["expected"]), "result": result.model_dump(mode="json"),
                            "elapsed_ms": round((time.perf_counter() - started) * 1000, 3),
                            "initial_policy_context_chars": sum(len(c.text) for c in chunks),
                            "known_vendor_matches_fixture": history.known_vendor(line) == case["known_vendor"]})
    finally:
        policy.close()
    return records


async def live_evaluation(settings, cases, historical):
    service = ReviewService(settings)
    records, history_records = [], []
    try:
        # Serial evaluation measures one-line latency without batch queueing.
        for i, case in enumerate(cases):
            started = time.perf_counter()
            result = await service.code_line(InvoiceLine(**case["line"]), i)
            records.append({"name": case["name"], "split": case["split"], "expected": case["expected"],
                            "checks": compare(result, case["expected"]), "result": result.model_dump(mode="json"),
                            "elapsed_ms": round((time.perf_counter() - started) * 1000, 3)})
            print(f"policy case {i + 1}/{len(cases)}: {result.status}", flush=True)
            if result.status == "error" and result.error_code in {"provider_authentication", "provider_request", "provider_billing"}:
                # Preserve the first failure in the report and avoid repeating account-wide failures.
                return records, history_records
        if historical:
            latest = historical[0][0].invoice_date
            service.history_before = latest.replace(day=1)
        for i, (line, label) in enumerate(historical):
            started = time.perf_counter()
            result = await service.code_line(line, i)
            history_records.append({"invoice_id": line.invoice_id, "historical_account": label,
                                    "agrees_with_history": isinstance(result, (Decision, ReviewDecision)) and result.account == label,
                                    "result": result.model_dump(mode="json"),
                                    "elapsed_ms": round((time.perf_counter() - started) * 1000, 3)})
            print(f"historical case {i + 1}/{len(historical)}: {result.status}", flush=True)
            if result.status == "error" and result.error_code in {"provider_authentication", "provider_request", "provider_billing"}:
                return records, history_records
    finally:
        await service.close()
    return records, history_records


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=["rules", "live"], default="rules")
    parser.add_argument("--split", choices=["all", "development", "boundary_review"], default="all")
    parser.add_argument("--limit", type=int, default=len(CASES))
    parser.add_argument("--historical-sample", type=int, default=0)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if not 1 <= args.limit <= len(CASES) or not 0 <= args.historical_sample <= 500:
        parser.error("Use --limit 1..50 and --historical-sample 0..500")
    if args.mode == "rules" and args.historical_sample:
        parser.error("Historical classification requires --mode live")
    settings = Settings.for_cli() if args.mode == "live" else Settings.from_env()
    if args.mode == "live" and not settings.api_key:
        parser.error("Set OPENAI_API_KEY in the local .env or environment before live evaluation")
    cases = [c for c in CASES if args.split == "all" or c["split"] == args.split][:args.limit]
    valid, audit = read_history(settings.data_dir / "ap_history.csv")
    month, historical = sample_history(valid, args.historical_sample)
    history_records = []
    if args.mode == "rules":
        records = rules_evaluation(settings, cases)
    else:
        try:
            records, history_records = asyncio.run(live_evaluation(settings, cases, historical))
        except RuntimeError as exc:
            parser.error(str(exc))
    summary = summarize(records)
    report = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(), "mode": args.mode,
        "scope": ("Rule logic with supplied purchase facts; NOT end-to-end model accuracy."
                  if args.mode == "rules" else "Live model plus retrieval plus rules on authored policy cases."),
        "case_provenance": "AI-assisted authored fixtures derived from policy; neither split is an unseen or independent human-labeled holdout.",
        "model": settings.model if args.mode == "live" else None,
        "live_model_attempted": args.mode == "live",
        "live_model_evaluated": args.mode == "live" and any(r["result"]["status"] != "error" for r in records),
        "summary": summary, "cases": records,
        "requested_policy_cases": len(cases), "not_attempted_policy_cases": len(cases) - len(records),
        "history_audit": audit,
        "historical_evaluation": {
            "month": month, "sampling": "Seed 7; round-robin strata by historical account in latest month; not population weighted.",
            "cases": len(history_records),
            "label_agreement": ratio(sum(r["agrees_with_history"] for r in history_records), len(history_records)),
            "warning": "Legacy account-only evaluation. Labels are historical postings. Use benchmark for account/reference metrics and exclusion of the whole held-out month.",
            "results": history_records,
        },
    }
    output = args.output or ROOT / "evaluation" / ("rules-results.json" if args.mode == "rules" else "live-results.json")
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps({"report": str(output), "mode": args.mode, "summary": summary}, indent=2))
    return 0 if summary["fully_passed"] == len(cases) and len(history_records) == len(historical) else 1


if __name__ == "__main__":
    raise SystemExit(main())

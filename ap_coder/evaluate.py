"""Reproducible rule checks and opt-in live evaluation. No gold facts enter live prompts."""
import argparse
import asyncio
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import time

from .catalog import load_catalog
from .config import ROOT, Settings
from .models import Decision, Facts, InvoiceLine
from .retrieval import HistoryStore, PolicyStore
from .rules import decide
from .review import SUPPORTED_POLICY_SHA256, ReviewService
from .contract import ReviewDecision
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


def rules_evaluation(settings, cases):
    policy = PolicyStore(settings.data_dir / "policy.md")
    if policy.sha256 != SUPPORTED_POLICY_SHA256:
        policy.close()
        raise ValueError("Policy hash does not match implemented rules")
    catalog = load_catalog(policy_path=settings.data_dir / "policy.md")
    history = HistoryStore(settings.data_dir / "ap_history.csv", settings.cache_dir)
    records = []
    try:
        for case in cases:
            started = time.perf_counter()
            line = InvoiceLine(**case["line"])
            chunks = policy.retrieve(line)
            result = decide(line, Facts(**case["facts"]), case["known_vendor"], catalog=catalog)
            records.append({"name": case["name"], "split": case["split"], "expected": case["expected"],
                            "checks": compare(result, case["expected"]), "result": result.model_dump(mode="json"),
                            "elapsed_ms": round((time.perf_counter() - started) * 1000, 3),
                            "initial_policy_context_chars": sum(len(c.text) for c in chunks),
                            "known_vendor_matches_fixture": history.known_vendor(line) == case["known_vendor"]})
    finally:
        policy.close()
    return records


async def live_evaluation(settings, cases):
    service = ReviewService(settings)
    records = []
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
                return records
    finally:
        await service.close()
    return records


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=["rules", "live"], default="rules")
    parser.add_argument("--split", choices=["all", "development", "boundary_review"], default="all")
    parser.add_argument("--limit", type=int, default=len(CASES))
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if not 1 <= args.limit <= len(CASES):
        parser.error(f"Use --limit 1..{len(CASES)}")
    settings = Settings.for_cli() if args.mode == "live" else Settings.from_env()
    if args.mode == "live" and not settings.api_key:
        parser.error("Set OPENAI_API_KEY in the local .env or environment before live evaluation")
    cases = [c for c in CASES if args.split == "all" or c["split"] == args.split][:args.limit]
    if args.mode == "rules":
        records = rules_evaluation(settings, cases)
    else:
        try:
            records = asyncio.run(live_evaluation(settings, cases))
        except RuntimeError as exc:
            parser.error(str(exc))
    summary = summarize(records)
    report = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(), "mode": args.mode,
        "scope": ("Rule logic with supplied purchase facts."
                  if args.mode == "rules" else "Live model plus retrieval plus rules on authored policy cases."),
        "case_provenance": "AI-assisted examples derived from policy. Both splits are development fixtures.",
        "model": settings.model if args.mode == "live" else None,
        "live_model_attempted": args.mode == "live",
        "live_model_evaluated": args.mode == "live" and any(r["result"]["status"] != "error" for r in records),
        "summary": summary, "cases": records,
        "requested_policy_cases": len(cases), "not_attempted_policy_cases": len(cases) - len(records),
    }
    output = args.output or ROOT / "evaluation" / ("rules-results.json" if args.mode == "rules" else "live-results.json")
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps({"report": str(output), "mode": args.mode, "summary": summary}, indent=2))
    return 0 if summary["fully_passed"] == len(cases) else 1


if __name__ == "__main__":
    raise SystemExit(main())

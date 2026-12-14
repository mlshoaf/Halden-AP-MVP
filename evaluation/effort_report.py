"""Compare two completed effort_trial runs without making any model calls."""
import argparse
from collections import Counter, defaultdict
import csv
from decimal import Decimal
import json
from pathlib import Path
from statistics import median

from ap_coder.catalog import ROOT
from ap_coder.results import ResultsStore
from evaluation.effort_trial import LUNA, SAMPLE, TERRA


# Standard synchronous text pricing, USD per million, checked 2026-12-12.
# https://developers.openai.com/api/docs/models/gpt-6.1-terra
# https://developers.openai.com/api/docs/models/gpt-6-luna
# https://developers.openai.com/api/docs/pricing
# https://developers.openai.com/api/docs/guides/prompt-caching
RATES = {"ordinary": "1.00", "cached": "0.05", "write_30m": "1.25", "write_12h": "2.50", "output": "5.00"}
PRICING = {TERRA: RATES, LUNA: {"ordinary": "0.10", "cached": "0.01", "write_30m": "0.125",
                               "write_12h": "0.25", "output": "0.50"}}


def split_usage(usage):
    """Disjoint billing categories. Reasoning tokens are already in total output."""
    inputs = usage["input_tokens_details"]
    write = inputs.get("cache_write_tokens", 0)
    details = inputs.get("cache_write_tokens_details") or {}
    extended = details.get("ttl_12h_tokens", 0)
    standard = details.get("ttl_30m_tokens", write - extended)
    if write != standard + extended:
        raise ValueError("Cache-write lifetime subtotals differ from total")
    result = dict(input=usage["input_tokens"], output=usage["output_tokens"],
                  cached=inputs["cached_tokens"], write_30m=standard, write_12h=extended,
                  reasoning=usage["output_tokens_details"]["reasoning_tokens"])
    result["ordinary"] = result["input"] - result["cached"] - write
    if min(result.values()) < 0 or result["reasoning"] > result["output"]:
        raise ValueError("Inconsistent token counts")
    if result["input"] > 272000:
        raise ValueError("Short-context rates do not apply")
    return result


def cost(counts, model=TERRA):
    return sum(Decimal(rate) * counts[key] for key, rate in PRICING[model].items()) / 1_000_000


def measured_usage(event, model=TERRA):
    """Refuse to present an incomplete or differently priced run as fully costed."""
    if not event.get("usage"):
        raise ValueError("Missing provider usage. The full cost cannot be estimated.")
    if (event.get("service_tier") not in ("default", "standard")
            or model not in PRICING or event.get("model") != model):
        raise ValueError("Review model and service tier before pricing")
    usage = event["usage"]
    counts = split_usage(usage)
    if counts["input"] + counts["output"] != usage["total_tokens"]:
        raise ValueError("Input and output do not reconcile to total tokens")
    return counts


def details(row, events, model=TERRA):
    result = row["result"]
    audit = result["audit"]
    facts = audit.get("initial_facts") or {}
    if row["status"] != "error" and not (facts.get("model_rationale") and facts.get("model_confidence")):
        raise ValueError("Missing diagnostics on a completed interpretation")
    counts = Counter({name: 0 for name in (*RATES, "input", "reasoning")})
    for event in events:
        # The application discards rejected model content. A failed line has no
        # parsed decision hash, but both outgoing requests are still paired in compare().
        if (row["status"] != "error" or audit.get("initial_request_sha256") is not None) and (
                event["request_sha256"] != audit.get("initial_request_sha256")):
            raise ValueError("Request fingerprint differs from the saved decision")
        counts.update(measured_usage(event, model))
    outcome = ("Match" if row["account_match"] else "Disagreement" if row["status"] == "decided"
               else row["status"].capitalize())
    return dict(account=row["predicted_account"], outcome=outcome, error_code=result.get("error_code"),
                api_confidence=row["confidence_level"],
                requires_review=bool(row["requires_review"]), review_reasons=result["review_reasons"],
                candidate_accounts=row["candidate_accounts"], api_explanation=row["explanation"],
                api_policy_refs=row["predicted_policy_refs"], api_cites_expected=bool(row["policy_ref_match"]),
                api_confidence_basis=result.get("confidence", {}).get("basis", []),
                model_nature=facts.get("nature"), model_summary=facts.get("purchase_summary"),
                model_confidence=facts.get("model_confidence"), model_rationale=facts.get("model_rationale"),
                model_support=facts.get("support_kind"), model_quotes=facts.get("evidence_quotes", []),
                model_policy_refs=facts.get("policy_refs", []), model_uncertainties=facts.get("uncertainties", []),
                open_questions=result.get("missing_information", []), elapsed_ms=audit["initial_elapsed_ms"],
                tokens=dict(counts), estimated_usd=str(cost(counts, model)), attempts=len(events),
                metered_responses=sum(bool(e.get("usage")) for e in events))


def summarize(rows, effort, run):
    model = run["metadata"]["model"]
    items = [row[effort] for row in rows]
    counter = Counter(item["outcome"] for item in items)
    counts = Counter({name: 0 for name in (*RATES, "input", "reasoning")})
    for item in items:
        counts.update(item["tokens"])
    if cost(counts, model) != sum(Decimal(item["estimated_usd"]) for item in items):
        raise ValueError("Line and run costs differ")
    ratings = {}
    for score in range(1, 6):
        selected = [r for r in items if r["model_confidence"] == score]
        ratings[score] = dict(n=len(selected), outcomes=dict(Counter(r["outcome"] for r in selected)))
    return dict(run_id=run["run_id"], n=len(items), outcomes=dict(counter),
                errors=dict(Counter(r["api_explanation"] for r in items if r["outcome"] == "Error")),
                assigned=counter["Match"] + counter["Disagreement"],
                review_required=sum(r["requires_review"] for r in items),
                unflagged_disagreements=sum(r["outcome"] == "Disagreement" and not r["requires_review"] for r in items),
                api_cites_expected=sum(r["api_cites_expected"] for r in items),
                model_cites_expected=sum(set(r["expected_policy_refs"]) <= set(r[effort]["model_policy_refs"]) for r in rows),
                api_exact_reference=run["summary"]["reference_exact"],
                joint_match=sum(x["outcome"] == "Match" and x["api_cites_expected"] for x in items), model_ratings=ratings,
                total_tokens=counts["input"] + counts["output"], tokens=dict(counts),
                costs_usd={k: str(Decimal(rate) * counts[k] / 1_000_000) for k, rate in PRICING[model].items()},
                estimated_usd=str(cost(counts, model)), elapsed_seconds=run["elapsed_seconds"],
                median_line_ms=median(r["elapsed_ms"] for r in items),
                attempts=len(run["calls"]), metered_responses=sum(r["metered_responses"] for r in items))


def compare(store, low, medium):
    model = low["metadata"]["model"]
    for key in ("scope", "source_sha256", "policy_sha256", "ruleset_version", "rubric_version",
                "verification_mode", "model", "implementation_sha256", "pipeline_version"):
        if low["metadata"][key] != medium["metadata"][key]:
            raise ValueError(f"Different {key}")
    by_effort, calls = {}, {}
    for effort, run in (("low", low), ("medium", medium)):
        meta = run["metadata"]
        if (meta["scope"]["sample_sha256"] != SAMPLE or meta["reasoning_effort"] != effort
                or meta["verification_mode"] != "single" or run["status"] != "complete"):
            raise ValueError("The requested pair requires completed low and medium runs of the pinned sample")
        by_effort[effort] = store.rows(run["run_id"], limit=10000)
        calls[effort] = defaultdict(list)
        for event in run["calls"]:
            calls[effort][event["invoice_id"]].append(event)
        if len(calls[effort]) != 100 or set(calls[effort]) != {r["invoice_id"] for r in by_effort[effort]}:
            raise ValueError("Provider usage must cover exactly the 100 distinct saved invoices")
    rows = []
    for a, b in zip(by_effort["low"], by_effort["medium"], strict=True):
        keys = ("invoice_id", "input", "expected_account", "expected_policy_refs", "input_index", "source_row_number")
        if any(a[k] != b[k] for k in keys):
            raise ValueError("Input or gold target differs")
        events = [calls[effort][a["invoice_id"]] for effort in ("low", "medium")]
        if not all(events) or len({e["request_sha256"] for group in events for e in group}) != 1:
            raise ValueError("Unpaired provider requests")
        row = {k: a[k] for k in keys}
        row["low"], row["medium"] = details(a, events[0], model), details(b, events[1], model)
        row["change"] = ("Retained match" if a["account_match"] and b["account_match"] else
                         "Recovered" if b["account_match"] else "Lost match" if a["account_match"] else "Both missed")
        rows.append(row)
    if len(rows) != 100:
        raise ValueError("Incomplete trial")
    arms = {"low": summarize(rows, "low", low), "medium": summarize(rows, "medium", medium)}
    combined = dict(total_tokens=sum(arm["total_tokens"] for arm in arms.values()),
                    estimated_usd=str(sum(Decimal(arm["estimated_usd"]) for arm in arms.values())))
    return dict(model=model, rates_usd_per_million=PRICING[model],
                **arms, combined=combined, verified_pairs=len(rows), sample_sha256=SAMPLE,
                changes=dict(Counter(r["change"] for r in rows)), rows=rows)


def export(report, path):
    path = Path(path)
    path.parent.mkdir(exist_ok=True, parents=True)
    path.with_suffix(".json").write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    with path.with_suffix(".csv").open("w", newline="", encoding="utf-8-sig") as f:
        writer = None
        for row in report["rows"]:
            flat = {**row["input"], "gold_account": row["expected_account"], "gold_policy_refs": row["expected_policy_refs"],
                    "change": row["change"]}
            for effort in ("low", "medium"):
                flat.update({f"{effort}_{k}": val for k, val in row[effort].items() if k != "tokens"})
                flat.update({f"{effort}_{k}_tokens": val for k, val in row[effort]["tokens"].items()})
            if writer is None:
                writer = csv.DictWriter(f, fieldnames=list(flat))
                writer.writeheader()
            writer.writerow({k: json.dumps(v, ensure_ascii=False) if isinstance(v, list) else v for k, v in flat.items()})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("low", type=Path, help="Low-effort trial JSON")
    parser.add_argument("medium", type=Path, help="Medium-effort trial JSON")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    report = compare(ResultsStore(ROOT / "evaluation/results.sqlite"),
                     json.loads(args.low.read_text(encoding="utf-8")), json.loads(args.medium.read_text(encoding="utf-8")))
    tag = "luna-" if report["model"] == LUNA else ""
    export(report, args.output or ROOT / f"evaluation/gold-effort-{tag}comparison.json")
    print(json.dumps({k: v for k, v in report.items() if k != "rows"}, indent=2))

"""Compare four saved October runs and simulate selective Terra fallback. No inference."""
import argparse
from collections import Counter
from decimal import Decimal
import json
from math import ceil
from pathlib import Path
from statistics import mean, median

from ap_coder.catalog import ROOT
from ap_coder.results import ResultsStore
from evaluation.effort_report import compare, export
from evaluation.effort_trial import LUNA, TERRA


def verify_pairing(runs):
    """Each Luna request also has a hash computed with Terra's model ID substituted."""
    reference = {}
    for index, run in enumerate(runs):
        model = TERRA if index < 2 else LUNA
        if run["metadata"]["model"] != model:
            raise ValueError("Expected Terra low, Terra medium, Luna low, Luna medium")
        for field in ("scope", "source_sha256", "policy_sha256", "implementation_sha256",
                      "pipeline_version", "ruleset_version", "rubric_version"):
            if run["metadata"][field] != runs[0]["metadata"][field]:
                raise ValueError(f"Different {field} across models")
        for event in run["calls"]:
            key = event["invoice_id"]
            digest = event["request_sha256"] if index < 2 else event["terra_request_sha256"]
            if not index:
                reference.setdefault(key, digest)
            if not digest or digest != reference.get(key):
                raise ValueError(f"Request mismatch for {key}")
        if len(reference) != 100 or set(reference) != {event["invoice_id"] for event in run["calls"]}:
            raise ValueError("Missing or extra invoice in provider requests")


def scenario(rows, primary, fallback_on=(), lines=2_000_000):
    """Route on observable outcomes only. A second call costs time and money even if it abstains."""
    counts = Counter()
    spend = Decimal(0)
    latency = []
    tokens = Counter()
    for row in rows:
        first = final = row[primary]
        attempts = [first]
        if first["outcome"] in fallback_on:
            final = row["terra_low"]
            attempts.append(final)
            counts["fallbacks"] += 1
        counts[final["outcome"]] += 1
        counts["flags"] += int(final["requires_review"])
        counts["unflagged"] += int(final["outcome"] == "Disagreement" and not final["requires_review"])
        counts["policy"] += int(final["api_cites_expected"])
        latency.append(sum(a["elapsed_ms"] for a in attempts) / 1000)
        for a in attempts:
            spend += Decimal(a["estimated_usd"])
            tokens.update(a["tokens"])
    n = len(rows)
    return dict(n=n, matches=counts["Match"], disagreements=counts["Disagreement"],
                abstentions=counts["Abstained"], errors=counts["Error"], flags=counts["flags"],
                unflagged_disagreements=counts["unflagged"], policy_covered=counts["policy"],
                fallbacks=counts["fallbacks"], usd=str(spend), monthly_usd=str(spend * lines / n),
                monthly_flags=counts["flags"] * lines / n, tokens=dict(tokens),
                median_s=round(median(latency), 5), mean_s=round(mean(latency), 5),
                p95_s=round(sorted(latency)[ceil(.95 * n) - 1], 5))


def build(store, runs):
    verify_pairing(runs)
    terra = compare(store, *runs[:2])
    luna = compare(store, *runs[2:])
    rows = []
    for t, l in zip(terra["rows"], luna["rows"], strict=True):
        if any(t[k] != l[k] for k in ("input", "expected_account", "expected_policy_refs", "input_index")):
            raise ValueError("Invoices, labels or order changed across models")
        rows.append({model + "_" + effort: row[effort] for model, row in (("terra", t), ("luna", l))
                     for effort in ("low", "medium")})
    results = {name: scenario(rows, name) for name in rows[0]}
    for name in ("luna_low", "luna_medium"):
        results[name + "_errors"] = scenario(rows, name, {"Error"})
        results[name + "_unresolved"] = scenario(rows, name, {"Error", "Abstained"})
    report = dict(verified_invoices=len(rows), monthly_lines=2_000_000, scenarios=results,
                  terra={k: v for k, v in terra.items() if k != "rows"},
                  luna={k: v for k, v in luna.items() if k != "rows"})
    return report, luna


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runs", nargs=4, type=Path, help="Terra low, Terra medium, Luna low, Luna medium JSONs")
    parser.add_argument("--directory", type=Path, default=ROOT / "evaluation")
    args = parser.parse_args()
    report, luna = build(ResultsStore(ROOT / "evaluation/results.sqlite"),
                         [json.loads(p.read_text(encoding="utf-8")) for p in args.runs])
    export(luna, args.directory / "gold-effort-luna-comparison.json")
    (args.directory / "gold-scale-report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report["scenarios"], indent=2))

"""Opt-in, paid comparison. All arms use the locked October selection and pre-October history."""
import argparse
import asyncio
from collections import Counter
from datetime import date, datetime, timezone
from decimal import Decimal
import hashlib
import json
import math
from pathlib import Path
import random
import time

from ap_coder.config import ROOT, Settings
from ap_coder.dispatch import dispatch
from ap_coder.gold import metadata, read_gold
from ap_coder.results import ResultsStore
from ap_coder.review import ReviewService
from evaluation.throughput_report import LUNA, RATES, TERRA, compare

SAMPLE_SHA = "19c52976a56ad7d837105173c4dc82fb3d12420940543b8df0166a0abd0d4b85"
CUTOFF = date(2026, 10, 1)


def sample():
    rows = [r for r in read_gold(ROOT / "ap_history.csv") if r["input"]["invoice_date"].startswith("2026-10-")]
    random.Random(7).shuffle(rows)
    rows = rows[:100]
    fields = ("input", "expected_account", "expected_policy_refs", "source_row_number")
    raw = json.dumps([[r[k] for k in fields] for r in rows], sort_keys=True).encode()
    if hashlib.sha256(raw).hexdigest() != SAMPLE_SHA or any(r["input_errors"] for r in rows):
        raise ValueError("Original October sample, order or labels changed")
    return rows


ARMS = {"A": (1, 3), "B": (1, 8), "C": (5, 3), "D": (10, 3), "E": (20, 3)}
# Model, reasoning effort and per-call timeout for the four F comparisons.
MODELS = {"TL": (TERRA, "low", 45), "TH": (TERRA, "high", 120),
          "LL": (LUNA, "low", 120), "LH": (LUNA, "high", 120)}


def pick_batch(reports):
    # Prioritize correct routing over efficiency. Never select a partial run.
    eligible = [x for x in reports if x["arm"] in "CDE" and x["lines"] == 100 and not x["errors"]]
    if not eligible:
        raise ValueError("No complete error-free batch trial for F")
    return min(eligible, key=lambda x: (x["unflagged_disagreements"], -x["matches"],
               -x["policy_covered"], x["seconds"], Decimal(x["usd"]), x["batch_size"]))["batch_size"]


def metering(usage):
    details = usage.get("input_tokens_details") or {}
    writes = details.get("cache_write_tokens_details") or {}
    long = writes.get("ttl_12h_tokens") or 0
    written = details.get("cache_write_tokens") or 0
    cached = details.get("cached_tokens") or 0
    total = usage.get("input_tokens", 0)
    return dict(input=total, ordinary=total-cached-written, cached=cached, write_30m=written-long,
                write_12h=long, output=usage.get("output_tokens", 0),
                reasoning=(usage.get("output_tokens_details") or {}).get("reasoning_tokens", 0))


class Meter:
    """Count responses once at the HTTP boundary, even when validation fails."""
    def __init__(self, path, model=TERRA, effort="low"):
        self.model, self.effort = model, effort
        self.path = path
        self.calls = []

    async def sending(self, request):
        body = json.loads(request.content)
        if body["model"] != self.model or body["reasoning"]["effort"] != self.effort:
            raise ValueError("Unexpected runtime settings")
        context = json.loads(body["input"][1]["content"])
        event = {"lines": len(context.get("items", [None])), "started": time.perf_counter(),
                 "payload_sha256": hashlib.sha256(request.content).hexdigest()}
        self.calls.append(event)
        request.extensions["measurement"] = event

    async def received(self, response):
        await response.aread()
        event = response.request.extensions["measurement"]
        try:
            data = response.json()
        except ValueError:
            data = {}
        usage = data.get("usage") or {}
        event.update(http=response.status_code, status=data.get("status"), model=data.get("model"),
                     tier=data.get("service_tier"), seconds=round(time.perf_counter()-event.pop("started"), 4),
                     metered=bool(usage), tokens=metering(usage))
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(event) + "\n")

    def summary(self):
        totals = Counter()
        for e in self.calls:
            totals.update(e.get("tokens", {}))
        if any(x < 0 for x in totals.values()):
            raise ValueError("Provider token breakdown is inconsistent")
        cost = sum(rate * totals[k] for k, rate in RATES[self.model].items()) / 1_000_000
        times = sorted(c["seconds"] for c in self.calls if "seconds" in c)
        return dict(attempts=len(self.calls), metered=sum(bool(e.get("metered")) for e in self.calls),
                    calls_by_size=dict(Counter(e["lines"] for e in self.calls)), tokens=dict(totals),
                    models=sorted({e["model"] for e in self.calls if e.get("model")}),
                    tiers=sorted({e["tier"] for e in self.calls if e.get("tier")}),
                    usd=str(cost), mean_call_s=round(sum(times)/len(times), 3) if times else None,
                    p95_call_s=times[math.ceil(.95*len(times))-1] if times else None)


async def trial(arm, size, slots, rows, folder, key):
    out = folder / arm
    out.mkdir()
    model, effort, timeout = MODELS.get(arm, MODELS["TL"])
    settings = Settings(api_key=key, model=model, reasoning_effort=effort, timeout=timeout, concurrency=slots+1,
                        model_batch_size=size, results_db=folder / "runs.sqlite", cache_dir=folder / "cache")
    store = ResultsStore(settings.results_db)
    scope = dict(arm=arm, sample_sha256=SAMPLE_SHA, reference_history_before=CUTOFF.isoformat(),
                 model_batch_size=size, workers=slots, scheduling="waves" if arm == "A" else "rolling")
    run_id = store.create_run(rows, metadata(ROOT / "ap_history.csv", scope, model, effort),
                              kind="throughput", status="running")
    engine = ReviewService(settings, history_before=CUTOFF)
    meter = Meter(out / "requests.jsonl", model, effort)
    engine.interpreter.client.event_hooks = {"request": [meter.sending], "response": [meter.received]}
    indexed = [dict(row, input_index=i) for i, row in enumerate(rows)]
    completed = 0

    async def save(results):
        nonlocal completed
        await asyncio.to_thread(store.save_many, run_id, results)
        mark = completed // 10
        completed += len(results)
        if completed // 10 != mark:
            print(f"{arm} {completed}/100 in {time.perf_counter()-started:.1f}s", flush=True)

    print(f"Starting {arm}, {size} per call, {slots} slots", flush=True)
    started_utc = datetime.now(timezone.utc).isoformat()
    started = time.perf_counter()
    try:
        stop = await dispatch(engine, indexed, run_id, save, slots=slots, batch_size=size,
                              paused=lambda: False, baseline=arm == "A")
        elapsed = time.perf_counter() - started
    finally:
        await engine.close()
    store.finish(run_id, "paused" if stop else "complete")
    store.export(run_id, out / "lines.csv")
    if stop:
        raise SystemExit(f"Stopped on {stop}. Inspect the partial run before retrying.")
    outcomes = store.rows(run_id)
    assert completed == 100 and [r["input_index"] for r in outcomes] == list(range(100))
    assert [r["invoice_id"] for r in outcomes] == [r["input"]["invoice_id"] for r in rows]
    decided = [r for r in outcomes if r["status"] == "decided"]
    wrong = [r for r in decided if not r["account_match"]]
    report = dict(arm=arm, model=model, effort=effort, timeout=timeout, run_id=run_id, started_utc=started_utc, sample_sha256=SAMPLE_SHA, lines=completed,
                  batch_size=size, slots=slots, scheduling=scope["scheduling"], seconds=round(elapsed, 3),
                  matches=len(decided)-len(wrong), disagreements=len(wrong),
                  unflagged_disagreements=sum(not r["requires_review"] for r in wrong),
                  policy_covered=sum(r["policy_ref_match"] == 1 for r in outcomes),
                  flagged=sum(r["requires_review"] == 1 for r in outcomes),
                  abstentions=sum(r["status"] == "abstained" for r in outcomes),
                  errors=sum(r["status"] == "error" for r in outcomes), **meter.summary())
    (out / "summary.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report), flush=True)
    return report


async def main():
    p = argparse.ArgumentParser(description=__doc__)
    action = p.add_mutually_exclusive_group()
    action.add_argument("--report-only", action="store_true", help="Rebuild CSV comparisons without provider calls")
    action.add_argument("--live", action="store_true", help="Authorize paid inference")
    study = p.add_mutually_exclusive_group()
    study.add_argument("--runs", help="Subset of the original Terra low trials, e.g. ABC")
    study.add_argument("--models", nargs="+", choices=MODELS, help="Compare models at F, e.g. TL TH LL LH")
    p.add_argument("--output", type=Path, default=ROOT / "evaluation/throughput-results")
    args = p.parse_args()
    arms = args.models or ("ABCDEF" if args.runs is None else args.runs)
    if not arms or len(set(arms)) != len(arms) or (not args.models and any(a not in "ABCDEF" for a in arms)):
        p.error("Use distinct trial names")
    report_arms = MODELS if args.models else "ABCDEF"
    if args.models and args.output == ROOT / "evaluation/throughput-results":
        args.output = ROOT / "evaluation/throughput-results-models"
    rows = sample()
    print("Verified 100 October 2026 invoices", SAMPLE_SHA, flush=True)
    if args.report_only:
        compare(args.output, SAMPLE_SHA, report_arms)
        print("Rebuilt comparisons in", args.output)
        return
    if not args.live:
        print("Sample verified only. Add --live to run billable experiments.")
        return
    key = Settings.for_cli().api_key
    if not key:
        p.error("A provider key is required")
    args.output.mkdir(parents=True, exist_ok=True)
    for arm in arms:
        if (args.output / arm).exists():
            p.error(f"Existing run {arm}. Use a fresh output folder or select only unfinished arms.")
    for arm in arms:
        if args.models:
            size, slots = 5, 6
        elif arm == "F":
            prior = [json.loads((args.output / a / "summary.json").read_text()) for a in "CDE"]
            if any(r["sample_sha256"] != SAMPLE_SHA for r in prior):
                raise ValueError("Mismatched samples")
            size, slots = pick_batch(prior), 6
        else:
            size, slots = ARMS[arm]
        await trial(arm, size, slots, rows, args.output, key)
        compare(args.output, SAMPLE_SHA, report_arms)


if __name__ == "__main__":
    asyncio.run(main())

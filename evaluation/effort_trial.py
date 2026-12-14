"""Reproduce the fixed, single-pass October trial. Running this module calls OpenAI."""
import argparse
import asyncio
from dataclasses import replace
from datetime import date
import hashlib
import json
from pathlib import Path
import random
from time import perf_counter

from ap_coder.catalog import ROOT
from ap_coder.config import Settings
from ap_coder.gold import invoice_from_record, metadata, read_gold
from ap_coder.results import ResultsStore
from ap_coder.review import ReviewInterpreter, ReviewResponse, ReviewService, validate_review_response
from ap_coder.models import CodeRequest


CUTOFF = date(2026, 10, 1)
TERRA = "gpt-6.1-terra"
LUNA = "gpt-6-luna"
SAMPLE = "19c52976a56ad7d837105173c4dc82fb3d12420940543b8df0166a0abd0d4b85"


def sample():
    records = [r for r in read_gold(ROOT / "ap_history.csv") if r["input"]["invoice_date"].startswith("2026-10-")]
    random.Random(7).shuffle(records)
    rows = records[:100]
    keys = ("input", "expected_account", "expected_policy_refs", "source_row_number")
    digest = hashlib.sha256(json.dumps([[r[k] for k in keys] for r in rows], sort_keys=True).encode()).hexdigest()
    if digest != SAMPLE or any(r["input_errors"] for r in rows):
        raise ValueError("Selection, labels or source order differs from the original 100-row evaluation")
    return rows


def fingerprint(payload, model):
    """Reconstruct a request hash for either model without mutating the request."""
    return hashlib.sha256(json.dumps({**payload, "model": model}, sort_keys=True).encode()).hexdigest()


def reference_hashes(saved, records):
    m = saved["metadata"]
    current = metadata(ROOT / "ap_history.csv", m["scope"])
    if (saved["status"] != "complete" or m["model"] != TERRA or m["scope"]["sample_sha256"] != SAMPLE
            or m["verification_mode"] != "single" or any(m[k] != current[k] for k in
                ("policy_sha256", "source_sha256", "implementation_sha256", "ruleset_version", "rubric_version"))):
        raise ValueError("Select a completed Terra trial with the same data and implementation")
    hashes = {}
    for call in saved["calls"]:
        key = call["invoice_id"]
        if hashes.setdefault(key, call["request_sha256"]) != call["request_sha256"]:
            raise ValueError("Conflicting reference requests")
    if set(hashes) != {r["input"]["invoice_id"] for r in records}:
        raise ValueError("Different reference invoices")
    return hashes


async def run_arm(store, records, settings, fingerprints, reference=None):
    effort = settings.reasoning_effort
    scope = dict(month="2026-10", seed=7, selection="seeded uniform shuffle",
                 reference_history_before=CUTOFF.isoformat(), sample_sha256=SAMPLE)
    info = metadata(ROOT / "ap_history.csv", scope, settings.model, effort)
    provider = ReviewInterpreter(settings)
    service = ReviewService(settings, provider, history_before=CUTOFF)
    calls = []

    async def check_request(request):
        payload = json.loads(request.content)
        invoice = json.loads(payload["input"][1]["content"])["invoice"]
        key = invoice["invoice_id"]
        if payload.pop("reasoning") != {"effort": effort} or {"account", "policy_ref"} & invoice.keys():
            raise ValueError("Unexpected model request")
        if payload["model"] != settings.model:
            raise ValueError("Unexpected model")
        digest = fingerprint(payload, settings.model)
        terra_digest = fingerprint(payload, TERRA)
        if reference is not None and reference.get(key) != terra_digest:
            raise ValueError(f"Request differs from the Terra comparison for {key}")
        if effort == "low":
            fingerprints.setdefault(key, digest)
        if fingerprints.get(key) != digest:
            raise ValueError(f"Provider input differs across reasoning efforts for {key}")
        event = dict(invoice_id=key, request_sha256=digest, terra_request_sha256=terra_digest)
        calls.append(event)
        request.extensions["trial_event"] = event

    async def capture_usage(response):
        # Save counts even for an incomplete response. Never persist headers or response text.
        event = response.request.extensions["trial_event"]
        event["http_status"] = response.status_code
        await response.aread()
        try:
            body = response.json()
        except ValueError:
            return
        if isinstance(body, dict):
            for key in ("usage", "model", "service_tier", "status"):
                event[key] = body.get(key)

    provider.client.event_hooks["request"].append(check_request)
    provider.client.event_hooks["response"].append(capture_usage)
    rid = store.create_run(records, info, status="running")
    tag = "luna-" if settings.model == LUNA else ""
    prefix = ROOT / "evaluation" / f"gold-effort-{tag}{effort}-{rid}"
    status = "failed"
    lines = [invoice_from_record(record) for record in records]
    start = perf_counter()
    print(f"{effort} {rid} started", flush=True)
    try:
        results = []
        width = min(settings.concurrency, 4)
        for offset in range(0, len(lines), width):
            group = await asyncio.gather(*(service.initial_line(line, offset+i)
                for i, line in enumerate(lines[offset:offset+width])))
            for result in group:
                store.save_result(rid, result.input_index, result)
                results.append(result)
            errors = [r.error_code for r in group if r.status == "error"]
            print(f"{effort} {len(results)}/{len(lines)} {errors or 'ok'}", flush=True)
            if any(e in {"provider_authentication", "provider_request", "provider_billing", "missing_api_key"} for e in errors):
                status = "stopped_provider_error"
                raise RuntimeError(f"Stopped on provider configuration or billing error: {errors}")
        response = ReviewResponse(request_id=rid, ruleset_version=service.catalog.ruleset_version, results=results)
        validate_review_response(CodeRequest(lines=lines), response, service.catalog)
        status = "complete"
    finally:
        elapsed = perf_counter() - start
        await service.close()
        store.finish(rid, status)
        saved = store.run(rid)
        saved.update(elapsed_seconds=round(elapsed, 3), calls=calls)
        prefix.with_suffix(".json").write_text(json.dumps(saved, indent=2) + "\n", encoding="utf-8")
        store.export(rid, prefix.with_suffix(".csv"))
    print(effort, json.dumps(saved["summary"]), flush=True)
    return saved


async def main(model=None, reference_file=None):
    records = sample()
    cfg = Settings.from_env()
    cfg = replace(cfg, model=model or cfg.model)
    if not cfg.api_key or cfg.model not in (TERRA, LUNA) or cfg.data_dir.resolve() != ROOT.resolve():
        raise ValueError("Use the bundled data, a supported trial model and a local key")
    reference = (reference_hashes(json.loads(reference_file.read_text(encoding="utf-8")), records)
                 if reference_file else None)
    print(f"Model {cfg.model}, {len(reference or {})} Terra references", flush=True)
    store = ResultsStore(ROOT / "evaluation/results.sqlite")
    fingerprints = {}
    for effort in ("low", "medium"):
        settings = replace(cfg, reasoning_effort=effort, verification_mode="single")
        await run_arm(store, records, settings, fingerprints, reference)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", choices=[TERRA, LUNA], help="Override the model only for this trial")
    parser.add_argument("--terra-reference", type=Path, help="Check each request against a saved Terra trial before sending")
    args = parser.parse_args()
    asyncio.run(main(args.model, args.terra_reference))

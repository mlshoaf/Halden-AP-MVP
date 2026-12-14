"""Paired evaluation: one initial assessment, then one verifier on that same proposal."""
from dataclasses import replace

from .gold import invoice_from_record, metadata
from .review import ReviewDecision, ReviewService


def stage_totals(rows, mode):
    totals = {"input_tokens": 0, "output_tokens": 0, "cached_input_tokens": 0,
              "elapsed_ms": 0.0, "returned_interpretations": 0}
    for row in rows:
        audit = (row["result"] or {}).get("audit") or {}
        for stage in (["initial"] if mode == "single" else ["initial", "verification"]):
            for key in ("input_tokens", "output_tokens", "cached_input_tokens"):
                totals[key] += audit.get(stage + "_usage", {}).get(key, 0)
            totals["elapsed_ms"] += audit.get(stage + "_elapsed_ms", 0)
            totals["returned_interpretations"] += audit.get(stage + "_facts") is not None
    totals["elapsed_ms"] = round(totals["elapsed_ms"], 3)
    return totals


def summarize_pair(store, single_id, verified_id):
    single, verified = store.rows(single_id, limit=10000), store.rows(verified_id, limit=10000)
    if len(single) != len(verified) or any(a["input"] != b["input"] for a, b in zip(single, verified)):
        raise ValueError("Comparison inputs differ")
    pairs = []
    for a, b in zip(single, verified):
        audit = (b["result"] or {}).get("audit") or {}
        vf = audit.get("verification_facts") or {}
        pairs.append({
            "invoice_id": a["invoice_id"], "source_row_number": a["source_row_number"],
            "description": a["input"]["description"], "gold_account": a["expected_account"],
            "gold_policy_refs": a["expected_policy_refs"],
            "single_account": a["predicted_account"], "two_pass_account": b["predicted_account"],
            "single_status": a["status"], "two_pass_status": b["status"],
            "single_confidence": a["confidence_level"], "two_pass_confidence": b["confidence_level"],
            "single_match": a["account_match"], "two_pass_match": b["account_match"],
            "verification_status": audit.get("verification_status"), "verification_findings": vf.get("findings", []),
            "single_result": a["result"], "two_pass_result": b["result"],
        })
    return {
        "single_pass": store.run(single_id), "two_pass": store.run(verified_id),
        "account_matches_recovered": sum(p["single_match"] == 0 and p["two_pass_match"] == 1 for p in pairs),
        "correct_accounts_lost": sum(p["single_match"] == 1 and p["two_pass_match"] == 0 for p in pairs),
        "correct_account_changed_to_wrong_account": sum(p["single_match"] == 1 and p["two_pass_match"] == 0 and p["two_pass_status"] == "decided" for p in pairs),
        "correct_account_changed_to_abstention": sum(p["single_match"] == 1 and p["two_pass_status"] == "abstained" for p in pairs),
        "single_pass_usage": stage_totals(single, "single"), "two_pass_usage": stage_totals(verified, "two_pass"),
        "comparison_design": "Identical inputs and initial proposals; first-pass calls are shared. Two-pass totals include the shared first pass, so do not add both totals as the experiment's bill.",
        "rows": pairs,
    }


async def compare_run(store, records, settings, history_before, source, scope, interpreter=None, verifier=None):
    single_id = store.create_run(records, metadata(source, scope, settings.model, settings.reasoning_effort, "single"), status="running")
    second_scope = {**scope, "paired_initial_run_id": single_id}
    verified_id = store.create_run(records, metadata(source, second_scope, settings.model, settings.reasoning_effort, "two_pass"), status="running")
    service = None
    status = "complete"
    try:
        service = ReviewService(replace(settings, verification_mode="single"), interpreter=interpreter,
                                verifier=verifier, history_before=history_before)
        for index, record in enumerate(records):
            if record["input_errors"]:
                continue
            line = invoice_from_record(record)
            initial = await service.initial_line(line, index)
            store.save_result(single_id, index, initial)
            if isinstance(initial, ReviewDecision):
                final = await service.verify_line(line, initial)
            else:
                final = initial.model_copy(deep=True)
                final.audit.mode = "two_pass"
                final.audit.verification_status = "failed"
            store.save_result(verified_id, index, final)
            print(f"paired row {index + 1}/{len(records)}: single={initial.status}; two_pass={final.status}", flush=True)
            if any(result.status == "error" and result.error_code in {"provider_authentication", "provider_request", "provider_billing", "missing_api_key"}
                   for result in (initial, final)):
                status = "stopped_provider_error"
                break
    except BaseException:
        status = "failed"
        raise
    finally:
        try:
            if service is not None:
                await service.close()
        finally:
            store.finish(single_id, status)
            store.finish(verified_id, status)
    return summarize_pair(store, single_id, verified_id)

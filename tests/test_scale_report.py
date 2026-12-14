"""Offline regression tests for model pricing, pairing and routing."""
from copy import deepcopy
from decimal import Decimal

import pytest

from evaluation.effort_report import cost, details, measured_usage
from evaluation.effort_trial import fingerprint, LUNA, TERRA
from evaluation.scale_report import scenario, verify_pairing


def event():
    return dict(model=LUNA, service_tier="default", request_sha256="abc",
                usage={"input_tokens": 10000, "input_tokens_details": {
                    "cached_tokens": 4000, "cache_write_tokens": 5000,
                    "cache_write_tokens_details": {"ttl_30m_tokens": 3000, "ttl_12h_tokens": 2000}},
                    "output_tokens": 500, "total_tokens": 10500,
                    "output_tokens_details": {"reasoning_tokens": 300}})


def test_luna_pricing_includes_ordinary_cache_reads_two_write_rates_and_output():
    counts = measured_usage(event(), LUNA)
    assert cost(counts, LUNA) == Decimal("0.001265")
    assert cost(counts, TERRA) == Decimal("0.01245")
    with pytest.raises(ValueError, match="service tier"):
        measured_usage(event(), TERRA)


def test_rejected_evidence_still_costs_money_without_inventing_diagnostics():
    record = dict(status="error", account_match=False, predicted_account=None, requires_review=True,
                  result={"audit": {"initial_facts": None, "initial_elapsed_ms": 1200},
                          "review_reasons": ["processing_error"], "error_code": "invalid_model_evidence"},
                  confidence_level=None, candidate_accounts=[], explanation="Evidence check failed",
                  predicted_policy_refs=[], policy_ref_match=False)
    item = details(record, [event()], LUNA)
    assert item["outcome"] == "Error" and item["error_code"] == "invalid_model_evidence"
    assert item["model_confidence"] is item["api_confidence"] is item["model_rationale"] is None
    assert Decimal(item["estimated_usd"]) == Decimal("0.001265")
    record["result"]["audit"]["initial_request_sha256"] = "other"
    with pytest.raises(ValueError, match="fingerprint"):
        details(record, [event()], LUNA)


def test_fingerprint_only_normalizes_model_id_without_modifying_payload():
    data = dict(input=["original"], model=LUNA, max_output_tokens=3000)
    assert fingerprint(data, TERRA) == fingerprint(dict(data, model=TERRA), TERRA)
    assert fingerprint(data, TERRA) != fingerprint(dict(data, input=["other"]), TERRA)
    assert data["model"] == LUNA


def test_four_way_check_detects_modified_request_or_missing_row():
    meta = dict(scope={}, source_sha256="s", policy_sha256="p", implementation_sha256="i",
                pipeline_version="1", ruleset_version="1", rubric_version="1")
    calls = [dict(invoice_id=str(i), request_sha256=str(i), terra_request_sha256=str(i)) for i in range(100)]
    runs = [dict(metadata=dict(meta, model=m), calls=deepcopy(calls)) for m in (TERRA, TERRA, LUNA, LUNA)]
    verify_pairing(runs)
    runs[-1]["calls"][-1]["terra_request_sha256"] = "changed"
    with pytest.raises(ValueError, match="mismatch"):
        verify_pairing(runs)
    runs[-1]["calls"].pop()
    with pytest.raises(ValueError, match="Missing"):
        verify_pairing(runs)


def result(outcome, usd, ms):
    return dict(outcome=outcome, estimated_usd=usd, elapsed_ms=ms, api_cites_expected=False,
                requires_review=outcome in ("Abstained", "Error"), tokens={"input": 8000})


@pytest.mark.parametrize("route, expected", [((), (0, 1, 0, "0.003")),
    (("Error",), (1, 0, 1, "0.013")), (("Error", "Abstained"), (2, 0, 2, "0.023"))])
def test_fallback_uses_observable_outcome_and_prices_both_calls(route, expected):
    rows = [dict(luna_low=result(outcome, "0.001", 2000), terra_low=result("Match", "0.010", 3000))
            for outcome in ("Error", "Abstained", "Disagreement")]
    stats = scenario(rows, "luna_low", route, lines=300)
    assert (stats["fallbacks"], stats["errors"], stats["matches"], stats["usd"]) == expected
    assert Decimal(stats["monthly_usd"]) == Decimal(expected[-1]) * 100
    assert stats["tokens"]["input"] == (3 + expected[0]) * 8000
    assert stats["unflagged_disagreements"] == 1
    assert stats["p95_s"] == (5 if route else 2)

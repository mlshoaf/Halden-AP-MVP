from copy import deepcopy
import json
import socket

import pytest

from ap_coder.catalog import ROOT
from ap_coder.models import CodeRequest
from ap_coder.phase1_contract import ProposedError, validate_exchange

EXAMPLES = ROOT / "specs/examples"


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def blocked(*args, **kwargs):
        raise AssertionError("Phase 1 tests must not use the network")
    monkeypatch.setattr(socket.socket, "connect", blocked)
    monkeypatch.setattr(socket.socket, "connect_ex", blocked)


def example(name):
    return tuple(json.loads((EXAMPLES / f"{name}.{suffix}.json").read_text(encoding="utf-8")) for suffix in ("request", "response"))


@pytest.mark.parametrize("name", [p.name.removesuffix(".request.json") for p in sorted(EXAMPLES.glob("*.request.json"))])
def test_review_example_is_a_valid_exchange(name):
    request, response = example(name)
    assert len(validate_exchange(request, response).results) == len(request["lines"])


def test_confident_account_can_still_require_review():
    for name in ("02_chairs_review", "03_capital_review", "07_review_control_gap"):
        request, response = example(name)
        result = validate_exchange(request, response).results[0]
        assert result.confidence.level == "high"
        assert result.account is not None
        assert result.requires_review


def test_no_account_finding_and_uncertainty_are_distinct():
    request, response = example("06_confirmed_no_account")
    excluded = validate_exchange(request, response).results[0]
    request, response = example("05_unresolved")
    unclear = validate_exchange(request, response).results[0]
    assert excluded.account is unclear.account is None
    assert (excluded.status, excluded.confidence.level) == ("decided", "high")
    assert (unclear.status, unclear.confidence.level) == ("abstained", "unresolved")
    assert "no_account" not in unclear.review_reasons


def test_duplicate_invoice_ids_preserve_line_order():
    request, response = example("01_training")
    request["lines"].append(deepcopy(request["lines"][0]))
    response["results"].append(deepcopy(response["results"][0]))
    response["results"][1]["input_index"] = 1
    assert len(validate_exchange(request, response).results) == 2


@pytest.mark.parametrize("fault", ["unknown_account", "numeric_confidence", "no_review_abstention", "tentative_final_account", "high_missing_fact", "unsupported_null", "no_account_used_for_uncertainty", "duplicate_candidate", "too_many_candidates", "model_id_missing", "rules_claim_model_usage", "missing_review_flag", "missing_uncertainty_question", "high_but_ambiguous", "error_claims_decision", "billing_retryable"])
def test_inconsistent_or_unsafe_responses_are_rejected(fault):
    names = {
        "no_review_abstention": "05_unresolved", "tentative_final_account": "04_tentative_overhaul",
        "high_missing_fact": "07_review_control_gap", "no_account_used_for_uncertainty": "05_unresolved",
        "duplicate_candidate": "04_tentative_overhaul", "too_many_candidates": "04_tentative_overhaul",
        "model_id_missing": "08_model_assisted_illustration", "missing_review_flag": "03_capital_review",
        "missing_uncertainty_question": "07_review_control_gap", "error_claims_decision": "09_partial_batch_error",
        "billing_retryable": "09_partial_batch_error",
    }
    request, response = example(names.get(fault, "01_training"))
    result = response["results"][-1] if fault in {"error_claims_decision", "billing_retryable"} else response["results"][0]
    if fault == "unknown_account": result["account"] = "9999"
    elif fault == "numeric_confidence": result["confidence"]["score"] = .99
    elif fault == "no_review_abstention": result.update(requires_review=False, review_reasons=[])
    elif fault == "tentative_final_account": result["account"] = "6200"
    elif fault == "high_missing_fact": result["missing_information"][0]["affects"] = "account"
    elif fault == "unsupported_null": result["account"] = None
    elif fault == "no_account_used_for_uncertainty": result["review_reasons"].append("no_account")
    elif fault == "duplicate_candidate": result["candidate_accounts"].append(deepcopy(result["candidate_accounts"][0]))
    elif fault == "too_many_candidates": result["candidate_accounts"] *= 2
    elif fault == "model_id_missing": result["evidence"]["model"] = None
    elif fault == "rules_claim_model_usage": result["evidence"]["usage"]["input_tokens"] = 10
    elif fault == "missing_review_flag": result.update(requires_review=False, review_reasons=[])
    elif fault == "missing_uncertainty_question": result["missing_information"] = []
    elif fault == "high_but_ambiguous": result.update(requires_review=True, review_reasons=["ambiguous_classification"])
    elif fault == "error_claims_decision": result["account"] = "6300"
    else: result["retryable"] = True
    with pytest.raises(ValueError):
        validate_exchange(request, response)


@pytest.mark.parametrize("fault", ["amount_control_omitted", "future_memo", "unknown_rule", "unknown_ref", "fabricated_quote", "wrong_policy_hash", "wrong_ruleset", "wrong_invoice", "wrong_result_count", "wrong_order", "unsupported_account_rule", "missing_reason_source", "new_vendor_control_omitted"])
def test_input_and_catalog_grounding(fault):
    request, response = example("02_chairs_review")
    result = response["results"][0]
    if fault == "amount_control_omitted": result.update(requires_review=False, review_reasons=[])
    elif fault == "future_memo": request["lines"][0]["invoice_date"] = "2026-06-30"
    elif fault == "unknown_rule": result["matched_rule_ids"].append("UNKNOWN-RULE")
    elif fault == "unknown_ref": result["policy_refs"].append("2.99")
    elif fault == "fabricated_quote": result["evidence"]["input_quotes"] = ["An invented invoice statement"]
    elif fault == "wrong_policy_hash": result["evidence"]["policy_sha256"] = "0" * 64
    elif fault == "wrong_ruleset": response["ruleset_version"] = "invented"
    elif fault == "wrong_invoice": result["invoice_id"] = "different-invoice"
    elif fault == "wrong_result_count": request["lines"].append(deepcopy(request["lines"][0]))
    elif fault == "wrong_order": result["input_index"] = 1
    elif fault == "unsupported_account_rule": result["matched_rule_ids"] = ["RV-LARGE"]
    elif fault == "missing_reason_source": result["policy_refs"].remove("6.2")
    else: result["evidence"]["vendor_status"] = "no_prior_in_snapshot"
    with pytest.raises(ValueError):
        validate_exchange(request, response)


@pytest.mark.parametrize("fault", ["amount_mismatch", "one_service_date", "label_leakage", "boolean_money", "empty_batch"])
def test_input_contract_rejects_inconsistent_or_leaked_fields(fault):
    request, _ = example("01_training")
    line = request["lines"][0]
    if fault == "amount_mismatch": line["amount"] = "1"
    elif fault == "one_service_date": line["service_start"] = "2027-01-01"
    elif fault == "label_leakage": line["account"] = "6900"
    elif fault == "boolean_money": line["amount"] = True
    else: request["lines"] = []
    with pytest.raises(ValueError):
        CodeRequest.model_validate(request)


def test_operational_error_is_not_an_accounting_abstention():
    request, response = example("09_partial_batch_error")
    result = validate_exchange(request, response).results[1]
    assert isinstance(result, ProposedError)
    assert result.requires_review is True
    assert result.review_reasons == ["processing_error"]
    assert not hasattr(result, "confidence")
    assert not hasattr(result, "account")

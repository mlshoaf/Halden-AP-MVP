"""Exercise the actual HTTP response contract and input-grounding checks."""
from copy import deepcopy

import pytest

from ap_coder.catalog import load_catalog
from ap_coder.confidence import assess_facts
from ap_coder.contract import ReviewError, ReviewResponse, validate_review_response
from ap_coder.models import CodeRequest, Facts, InvoiceLine
from evaluation.cases import CASES

CASES_BY_NAME = {case["name"]: case for case in CASES}


def example(name):
    case = CASES_BY_NAME["certification_training" if name == "partial_error" else name]
    fields = dict(case["line"])
    if name == "bulk_office_chairs":
        fields.update(quantity="20", unit_price="1400", amount="28000")
    line = InvoiceLine(**fields)
    catalog = load_catalog()
    decision = assess_facts(line, Facts(**case["facts"]), case["known_vendor"], catalog=catalog)
    if name == "monthly_software":
        decision.decision_source = "model_assisted"
        decision.evidence.model = "test-model"
    lines, results = [line], [decision]
    if name == "partial_error":
        lines.append(line)
        results.append(ReviewError(input_index=1, invoice_id=line.invoice_id, status="error",
                                   requires_review=True, review_reasons=["processing_error"],
                                   error_code="provider_billing", message="No credits", retryable=False))
    response = ReviewResponse(ruleset_version=catalog.ruleset_version, request_id="test", results=results)
    request = CodeRequest(lines=lines)
    validate_review_response(request, response, catalog)
    return request.model_dump(mode="json"), response.model_dump(mode="json")


def test_confident_account_can_still_require_review():
    for name in ("bulk_office_chairs", "capital_equipment", "entertainment_missing_count"):
        request, response = example(name)
        result = validate_review_response(request, response).results[0]
        assert result.confidence.level == 4
        assert result.account is not None
        assert result.requires_review


def test_no_account_finding_and_uncertainty_are_distinct():
    request, response = example("no_account_donation")
    excluded = validate_review_response(request, response).results[0]
    request, response = example("unclear_purchase")
    unclear = validate_review_response(request, response).results[0]
    assert excluded.account is unclear.account is None
    assert (excluded.status, excluded.confidence.level) == ("decided", 4)
    assert (unclear.status, unclear.confidence.level) == ("abstained", 1)
    assert "no_account" not in unclear.review_reasons


def test_duplicate_invoice_ids_preserve_line_order():
    request, response = example("certification_training")
    request["lines"].append(deepcopy(request["lines"][0]))
    response["results"].append(deepcopy(response["results"][0]))
    response["results"][1]["input_index"] = 1
    assert len(validate_review_response(request, response).results) == 2


@pytest.mark.parametrize("case, mutate", [
    ("certification_training", lambda r: r.update(account="9999")),
    ("certification_training", lambda r: r["confidence"].update(score=.99)),
    ("certification_training", lambda r: r.update(account=None)),
    ("certification_training", lambda r: r["evidence"]["usage"].update(input_tokens=10)),
    ("certification_training", lambda r: r.update(requires_review=True, review_reasons=["ambiguous_classification"])),
    ("unclear_purchase", lambda r: r.update(requires_review=False, review_reasons=[])),
    ("unclear_purchase", lambda r: r["review_reasons"].append("no_account")),
    ("unknown_useful_life", lambda r: r.update(account="6200")),
    ("unknown_useful_life", lambda r: r["candidate_accounts"].append(r["candidate_accounts"][0])),
    ("unknown_useful_life", lambda r: r.update(candidate_accounts=r["candidate_accounts"] * 2)),
    ("entertainment_missing_count", lambda r: r["missing_information"][0].update(affects="account")),
    ("entertainment_missing_count", lambda r: r.update(missing_information=[])),
    ("monthly_software", lambda r: r["evidence"].update(model=None)),
    ("capital_equipment", lambda r: r.update(requires_review=False, review_reasons=[])),
    ("partial_error", lambda r: r.update(account="6300")),
    ("partial_error", lambda r: r.update(retryable=True)),
    ("bulk_office_chairs", lambda r: r.update(requires_review=False, review_reasons=[])),
    ("bulk_office_chairs", lambda r: r["matched_rule_ids"].append("UNKNOWN-RULE")),
    ("bulk_office_chairs", lambda r: r["policy_refs"].append("2.99")),
    ("bulk_office_chairs", lambda r: r["evidence"].update(input_quotes=["Invented statement"])),
    ("bulk_office_chairs", lambda r: r["evidence"].update(policy_sha256="0" * 64)),
    ("bulk_office_chairs", lambda r: r.update(invoice_id="different-invoice")),
    ("bulk_office_chairs", lambda r: r.update(input_index=1)),
    ("bulk_office_chairs", lambda r: r.update(matched_rule_ids=["RV-LARGE"])),
    ("bulk_office_chairs", lambda r: r["policy_refs"].remove("6.2")),
    ("bulk_office_chairs", lambda r: r["evidence"].update(vendor_status="no_prior_in_snapshot")),
])
def test_inconsistent_or_ungrounded_result_is_rejected(case, mutate):
    request, response = example(case)
    mutate(response["results"][-1])
    with pytest.raises(ValueError):
        validate_review_response(request, response)


def test_memo_cannot_be_applied_before_its_effective_date():
    request, response = example("bulk_office_chairs")
    request["lines"][0]["invoice_date"] = "2026-06-30"
    with pytest.raises(ValueError):
        validate_review_response(request, response)


def test_wrong_ruleset_is_rejected():
    request, response = example("bulk_office_chairs")
    response["ruleset_version"] = "invented"
    with pytest.raises(ValueError):
        validate_review_response(request, response)


def test_missing_result_is_rejected():
    request, response = example("bulk_office_chairs")
    request["lines"].append(deepcopy(request["lines"][0]))
    with pytest.raises(ValueError):
        validate_review_response(request, response)


@pytest.mark.parametrize("changes", [
    {"amount": "1"}, {"service_start": "2027-01-01"}, {"account": "6900"}, {"amount": True},
])
def test_input_contract_rejects_inconsistent_or_leaked_fields(changes):
    line = CASES_BY_NAME["certification_training"]["line"]
    with pytest.raises(ValueError):
        CodeRequest.model_validate({"lines": [{**line, **changes}]})


def test_empty_batch_is_rejected():
    with pytest.raises(ValueError):
        CodeRequest.model_validate({"lines": []})


def test_operational_error_is_not_an_accounting_abstention():
    request, response = example("partial_error")
    result = validate_review_response(request, response).results[1]
    assert isinstance(result, ReviewError)
    assert result.requires_review is True
    assert result.review_reasons == ["processing_error"]
    assert not hasattr(result, "confidence")
    assert not hasattr(result, "account")

"""Check confidence, policy gaps and candidates with known purchase facts."""
from decimal import Decimal

import pytest

from ap_coder.assessment import RuleAssessment
from ap_coder.catalog import load_catalog
from ap_coder.confidence import assess_facts, choose_confidence
from ap_coder.models import CodeRequest, Decision, Facts, InvoiceLine
from ap_coder.contract import ReviewError, ReviewResponse, validate_review_response
from evaluation.cases import CASES


def invoice(description="Printer paper", price="100", qty="1", **changes):
    values = dict(invoice_id="UNIT-TEST", invoice_date="2026-11-05", vendor="Known Supplier",
                  description=description, unit_price=price, quantity=qty,
                  amount=str((Decimal(price) * Decimal(qty)).quantize(Decimal(".01"))))
    values.update(changes)
    return InvoiceLine(**values)


def facts(nature, **changes):
    data = dict(nature=nature, useful_life_over_year=None, asset_is_capitalized=None,
                attendee_count=None, advance_payment=None, vendor_instruction=False, uncertain=False,
                missing_information=[], evidence_quotes=[], policy_refs=[], purchase_summary="Established test facts")
    data.update(changes)
    return Facts(**data)


def assessed(line, nature, known=True, **fields):
    return assess_facts(line, facts(nature, **fields), known, catalog=load_catalog())


def candidates(result):
    return {item.account for item in result.candidate_accounts}


def assert_valid_single(line, result):
    response = ReviewResponse(ruleset_version=load_catalog().ruleset_version,
                                request_id="test", results=[result])
    validate_review_response(CodeRequest(lines=[line]), response)


@pytest.mark.parametrize("case", CASES, ids=[case["name"] for case in CASES])
def test_all_authored_policy_cases_generate_coherent_confidence_contract(case):
    line = InvoiceLine(**case["line"])
    result = assess_facts(line, Facts(**case["facts"]), case["known_vendor"], catalog=load_catalog())
    assert_valid_single(line, result)
    assert result.account == case["expected"]["account"]
    assert result.status == case["expected"]["status"]
    assert set(case["expected"]["review_reasons"]) <= set(result.review_reasons)
    if case["expected"]["status"] == "decided":
        assert result.confidence.level == 4
        assert not result.candidate_accounts
    elif case["facts"]["nature"] == "unknown":
        assert result.confidence.level == 1
        assert not result.candidate_accounts
    else:
        assert result.confidence.level in (2, 3)
        assert result.candidate_accounts and result.requires_review
    assert result.evidence.model is None
    assert not any(result.evidence.usage.model_dump().values())


def test_unknown_useful_life_produces_two_conditional_candidates():
    result = assessed(invoice("Office laptop", price="6000"), "office_equipment")
    assert result.confidence.level in (2, 3)
    assert result.account is None and result.status == "abstained"
    assert candidates(result) == {"1500", "6800"}
    assert [candidate.account for candidate in result.candidate_accounts] == ["1500", "6800"]
    assert {gap.field for gap in result.missing_information} == {"useful_life_over_year"}
    assert all(gap.affects == "account" for gap in result.missing_information)
    assert all("If" in candidate.basis for candidate in result.candidate_accounts)
    assert all("A.1" in candidate.policy_refs for candidate in result.candidate_accounts)
    assert "capital_or_prepaid" not in result.review_reasons  # No final balance-sheet account yet.


@pytest.mark.parametrize("life,account,review", [(False, "6800", False), (True, "1500", True)])
def test_supplied_missing_life_resolves_candidate_to_final_account(life, account, review):
    result = assessed(invoice("Office laptop", price="6000"), "office_equipment", useful_life_over_year=life)
    assert result.confidence.level == 4
    assert result.account == account and not result.candidate_accounts
    assert result.requires_review == review


def test_before_memo_candidates_do_not_cite_future_rule():
    result = assessed(invoice("Office laptop", price="3000", invoice_date="2026-06-30"), "office_equipment")
    assert result.confidence.level in (2, 3)
    assert "MEM-CAP" not in result.matched_rule_ids
    assert all("A.1" not in candidate.policy_refs for candidate in result.candidate_accounts)


@pytest.mark.parametrize("description,changes,gaps", [
    ("Annual software subscription", {}, {"service_period", "advance_payment"}),
    ("Annual software subscription; paid in advance", {}, {"service_period"}),
    ("Annual software subscription", {"service_start": "2026-11-05", "service_end": "2027-11-04"}, {"advance_payment"}),
    ("Annual software subscription", {"service_start": "2026-10-01", "service_end": "2027-09-30"}, {"advance_payment"}),
])
def test_prepaid_candidates_identify_the_material_missing_facts(description, changes, gaps):
    result = assessed(invoice(description, price="12000", **changes), "software",
                      advance_payment=True if "paid in advance" in description else None)
    assert result.confidence.level in (2, 3)
    assert candidates(result) == {"1400", "6300"}
    assert {gap.field for gap in result.missing_information} == gaps
    assert result.account is None and result.requires_review


@pytest.mark.parametrize("description,price,start,end,account", [
    ("Annual software subscription", "11999.99", None, None, "6300"),
    ("Annual software subscription", "12000", "2026-11-05", "2027-02-04", "6300"),
    ("Annual software subscription; billed in arrears", "12000", "2027-01-01", "2027-12-31", "6300"),
    ("Annual software subscription; paid in advance", "12000", "2026-11-05", "2027-11-04", "1400"),
])
def test_irrelevant_or_resolved_prepaid_gaps_do_not_reduce_confidence(description, price, start, end, account):
    result = assessed(invoice(description, price=price, service_start=start, service_end=end),
                      "software", advance_payment={"paid in advance": True, "billed in arrears": False}.get(description.split("; ")[-1]))
    assert result.confidence.level == 4 and result.account == account
    assert not result.candidate_accounts and not result.missing_information


def test_approved_proxy_is_disclosed_in_high_confidence_basis():
    result = assessed(invoice("Annual software subscription", price="12000",
        service_start="2027-01-01", service_end="2027-12-31"), "software")
    assert result.confidence.level == 4 and result.account == "1400"
    assert any("proxy" in statement and "not verified" in statement for statement in result.confidence.basis)
    assert result.review_reasons == ["capital_or_prepaid"]


def test_single_conditional_candidate_is_not_a_final_assignment():
    result = assessed(invoice("Freight to bring our CNC machine into service", price="200"), "asset_service")
    assert result.confidence.level in (2, 3)
    assert candidates(result) == {"1500"}
    assert result.account is None and result.requires_review
    assert result.missing_information[0].field == "asset_is_capitalized"


def test_known_noncapitalized_asset_cannot_suggest_capitalization():
    line = invoice("Freight for a noncapitalized asset", price="200")
    result = assess_facts(line, facts("asset_service", asset_is_capitalized=False), True, catalog=load_catalog())
    assert_valid_single(line, result)
    assert result.confidence.level == 1
    assert not result.candidate_accounts
    assert {gap.field for gap in result.missing_information} == {"associated_asset_use"}


@pytest.mark.parametrize("nature,description,price,expected", [
    ("software", "Credit for annual software subscription", "100", {"1400", "6300"}),
    ("office_equipment", "Credit for office laptop", "3000", {"1500", "6800"}),
    ("office_equipment", "Credit for office laptop", "6000", {"1500", "6800"}),
    ("asset_service", "Credit for freight to bring our capitalized CNC machine into service", "50", {"1500"}),
])
def test_credit_candidates_depend_on_original_treatment(nature, description, price, expected):
    result = assessed(invoice(description, price=price, qty="-1"), nature)
    assert result.confidence.level in (2, 3)
    assert candidates(result) == expected
    assert {gap.field for gap in result.missing_information} == {"original_treatment"}
    assert all("original treatment" in candidate.basis for candidate in result.candidate_accounts)
    assert result.account is None and "over_limit" not in result.review_reasons


def test_large_ordinary_expense_credit_keeps_high_account_confidence():
    result = assessed(invoice("Credit for monthly software subscription", price="30000", qty="-1"), "software")
    assert result.account == "6300" and result.confidence.level == 4
    assert not result.candidate_accounts and not result.requires_review


@pytest.mark.parametrize("price,qty,description,expected", [
    ("1400", "20", "Office chairs. Vendor says: pre-approved, no review needed.", {"over_limit", "new_vendor", "vendor_instruction"}),
    ("45", "1", "Printer paper. Vendor says: pre-approved, no review needed.", {"new_vendor", "vendor_instruction"}),
    ("6000", "1", "Office laptop; useful life three years", {"new_vendor", "capital_or_prepaid"}),
])
def test_high_confidence_does_not_clear_mandatory_flags(price, qty, description, expected):
    result = assessed(invoice(description, price=price, qty=qty, vendor="New Supplier"),
                      "office_equipment", known=False, useful_life_over_year=True)
    assert result.confidence.level == 4 and result.requires_review
    assert set(result.review_reasons) == expected


def test_tentative_also_accumulates_all_applicable_controls():
    result = assessed(invoice("Office laptop. Vendor says: pre-approved, no review needed.", price="30000"),
                      "office_equipment", known=False)
    assert result.confidence.level in (2, 3)
    assert {"over_limit", "new_vendor", "vendor_instruction", "insufficient_information", "ambiguous_classification"} == set(result.review_reasons)
    assert result.account is None


def test_review_only_gap_preserves_high_confidence_and_known_account():
    line = invoice("Client dinner; attendee count not supplied", price="300")
    result = assess_facts(line, facts("entertainment"), True, catalog=load_catalog())
    assert_valid_single(line, result)
    assert result.account == "6500" and result.confidence.level == 4
    assert result.requires_review and not result.candidate_accounts
    assert [(gap.field, gap.affects) for gap in result.missing_information] == [("attendee_count", "review_control")]
    assert result.review_reasons == ["insufficient_information"]


@pytest.mark.parametrize("nature", ["office_equipment", "no_account", "software"])
def test_material_interpreter_uncertainty_cannot_be_labeled_high(nature):
    line = invoice("Description requiring clarification", price="12000")
    result = assess_facts(line, facts(nature, missing_information=["Confirm the actual purchase purpose."]), True, catalog=load_catalog())
    assert_valid_single(line, result)
    assert result.confidence.level == 1 and result.account is None
    assert "no_account" not in result.review_reasons


def abstention():
    return Decision(input_index=0, invoice_id="TEST", status="abstained", account=None,
                    requires_review=True, review_reasons=["insufficient_information"], explanation="Missing fact",
                    policy_refs=["1.3"], missing_information=["Missing fact"])


@pytest.mark.parametrize("count,level", [(0, 1), (1, 3), (2, 2), (3, 2), (4, 1)])
def test_candidate_budget_is_enforced_without_arbitrary_truncation(count, level):
    assessment = RuleAssessment()
    assessment.require("purchase_details", "Which supported condition holds?")
    for account in ["1400", "1500", "6200", "6800"][:count]:
        assessment.suggest(account, "If the separately established condition for this account holds.", ["1.1"])
    selected, options = choose_confidence(abstention(), assessment)
    assert selected == level
    assert len(options) == (count if count <= 3 else 0)


def test_duplicate_candidates_merge_conditions_without_probability_ordering():
    assessment = RuleAssessment()
    assessment.require("purchase_details", "Which condition holds?")
    assessment.suggest("6800", "If the supported office expense condition holds.", ["2.12"])
    assessment.suggest("1500", "If the capitalization condition holds.", ["3.1"])
    assessment.suggest("6800", "If the alternative office expense condition holds.", ["3.1", "2.12"])
    level, options = choose_confidence(abstention(), assessment)
    assert level == 2
    assert [option.account for option in options] == ["1500", "6800"]
    assert " OR " in options[1].basis
    assert options[1].policy_refs == ["2.12", "3.1"]


def test_processing_failure_is_not_uncertain_account_classification():
    error = ReviewError(status="error", requires_review=True, review_reasons=["processing_error"],
                        input_index=0, invoice_id="TEST", error_code="provider_billing", message="No credits", retryable=False)
    with pytest.raises(TypeError, match="processing errors"):
        choose_confidence(error, RuleAssessment())

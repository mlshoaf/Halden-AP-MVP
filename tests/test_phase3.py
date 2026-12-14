"""Confidence behavior, candidate eligibility and actual generated contracts.

Raw-description tests exercise the recognizer. Authored fact-injection tests
isolate confidence/policy logic and do not claim recognition or model accuracy.
"""
from decimal import Decimal
import csv
import json
import socket

import pytest
from pydantic import ValidationError

from ap_coder.assessment import RuleAssessment
from ap_coder.catalog import RuleCatalog, load_catalog
from ap_coder.confidence import ConfidenceEngine, assess_facts, choose_confidence, main
from ap_coder.models import CodeRequest, Decision, Evidence, Facts, InvoiceLine, LineError, Usage
from ap_coder.phase1_contract import ProposedResponse, validate_exchange
from ap_coder.retrieval import HistoryStore
from evaluation.cases import CASES


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def blocked(*args, **kwargs):
        raise AssertionError("Phase 3 tests must not use the network")
    monkeypatch.setattr(socket.socket, "connect", blocked)
    monkeypatch.setattr(socket.socket, "connect_ex", blocked)


@pytest.fixture
def history(tmp_path):
    path = tmp_path / "history.csv"
    rows = [dict(invoice_id="OLD", invoice_date="2026-10-01", vendor="Known Supplier",
                 description="Wrong historical coding is not a truth label", account="9999", policy_ref="bad")]
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    return HistoryStore(path, tmp_path / "cache")


def invoice(description="Printer paper", price="100", qty="1", **changes):
    values = dict(invoice_id="PH3-TEST", invoice_date="2026-11-05", vendor="Known Supplier",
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


def generated(history, line):
    response = ConfidenceEngine(history).code(CodeRequest(lines=[line]), request_id="phase3-test")
    # The actual output has already passed validate_exchange in the engine.
    return response.results[0]


def candidates(result):
    return {item.account for item in result.candidate_accounts}


def assert_valid_single(line, result):
    response = ProposedResponse(contract_version="0.2", ruleset_version=load_catalog().ruleset_version,
                                request_id="test", results=[result])
    validate_exchange(CodeRequest(lines=[line]), response)


@pytest.mark.parametrize("case", CASES, ids=[case["name"] for case in CASES])
def test_all_authored_policy_cases_generate_coherent_confidence_contract(case):
    """These 50 tests inject facts; they do not pass raw text through recognition."""
    line = InvoiceLine(**case["line"])
    result = assess_facts(line, Facts(**case["facts"]), case["known_vendor"], catalog=load_catalog())
    assert_valid_single(line, result)
    assert result.account == case["expected"]["account"]
    assert result.status == case["expected"]["status"]
    assert set(case["expected"]["review_reasons"]) <= set(result.review_reasons)
    if case["expected"]["status"] == "decided":
        assert result.confidence.level == "high"
        assert not result.candidate_accounts
    elif case["facts"]["nature"] == "unknown":
        assert result.confidence.level == "unresolved"
        assert not result.candidate_accounts
    else:
        assert result.confidence.level == "tentative"
        assert result.candidate_accounts and result.requires_review
    assert result.evidence.model is None
    assert not any(result.evidence.usage.model_dump().values())


@pytest.mark.parametrize("description,account", [
    ("Employee safety training", "6900"), ("Office chairs", "6800"),
    ("Monthly software subscription", "6300"),
    ("Routine conveyor repair restoring original operation", "6200"),
    ("Freight from supplier to Halden plant carrying purchased steel", "5300"),
    ("Outbound shipping of finished goods to customer", "6100"),
])
def test_recognized_complete_descriptions_are_high(history, description, account):
    result = generated(history, invoice(description))
    assert result.confidence.level == "high"
    assert result.account == account
    assert not result.candidate_accounts
    assert not result.requires_review


@pytest.mark.parametrize("description", [
    "Miscellaneous charge", "Legal advice about a fine", "Gift card printing service",
    "Promoted Tweets for product training", "Full hydraulic overhaul",
    'Consulting about "gift cards"', "Office chair repair labor",
])
def test_unrecognized_language_has_no_arbitrary_candidates(history, description):
    result = generated(history, invoice(description))
    assert result.confidence.level == "unresolved"
    assert result.account is None and not result.candidate_accounts
    assert result.status == "abstained" and result.requires_review
    assert "unrecognized_description" in result.review_reasons
    assert "no_account" not in result.review_reasons
    assert result.missing_information[0].affects == "account"


@pytest.mark.parametrize("description", ["General gift cards for personal use", "Charitable donation", "Parking fine payment"])
def test_confirmed_exclusions_have_high_no_account_finding(history, description):
    result = generated(history, invoice(description))
    assert (result.status, result.confidence.level, result.account) == ("decided", "high", None)
    assert result.review_reasons == ["no_account"]
    assert not result.candidate_accounts


def test_unknown_useful_life_produces_two_conditional_candidates(history):
    result = generated(history, invoice("Office laptop", price="6000"))
    assert result.confidence.level == "tentative"
    assert result.account is None and result.status == "abstained"
    assert candidates(result) == {"1500", "6800"}
    assert [candidate.account for candidate in result.candidate_accounts] == ["1500", "6800"]
    assert {gap.field for gap in result.missing_information} == {"useful_life_over_year"}
    assert all(gap.affects == "account" for gap in result.missing_information)
    assert all("If" in candidate.basis for candidate in result.candidate_accounts)
    assert all("A.1" in candidate.policy_refs for candidate in result.candidate_accounts)
    assert "capital_or_prepaid" not in result.review_reasons  # No final balance-sheet account yet.


@pytest.mark.parametrize("life,account,review", [("one year", "6800", False), ("five years", "1500", True)])
def test_supplied_missing_life_resolves_candidate_to_final_account(history, life, account, review):
    result = generated(history, invoice("Office laptop; useful life " + life, price="6000"))
    assert result.confidence.level == "high"
    assert result.account == account and not result.candidate_accounts
    assert result.requires_review == review


def test_before_memo_candidates_do_not_cite_future_rule(history):
    result = generated(history, invoice("Office laptop", price="3000", invoice_date="2026-06-30"))
    assert result.confidence.level == "tentative"
    assert "MEM-CAP" not in result.matched_rule_ids
    assert all("A.1" not in candidate.policy_refs for candidate in result.candidate_accounts)


@pytest.mark.parametrize("description,changes,gaps", [
    ("Annual software subscription", {}, {"service_period", "advance_payment"}),
    ("Annual software subscription; paid in advance", {}, {"service_period"}),
    ("Annual software subscription", {"service_start": "2026-11-05", "service_end": "2027-11-04"}, {"advance_payment"}),
    ("Annual software subscription", {"service_start": "2026-10-01", "service_end": "2027-09-30"}, {"advance_payment"}),
])
def test_prepaid_candidates_identify_the_material_missing_facts(history, description, changes, gaps):
    result = generated(history, invoice(description, price="12000", **changes))
    assert result.confidence.level == "tentative"
    assert candidates(result) == {"1400", "6300"}
    assert {gap.field for gap in result.missing_information} == gaps
    assert result.account is None and result.requires_review


@pytest.mark.parametrize("description,price,start,end,account", [
    ("Annual software subscription", "11999.99", None, None, "6300"),
    ("Annual software subscription", "12000", "2026-11-05", "2027-02-04", "6300"),
    ("Annual software subscription; billed in arrears", "12000", "2027-01-01", "2027-12-31", "6300"),
    ("Annual software subscription; paid in advance", "12000", "2026-11-05", "2027-11-04", "1400"),
])
def test_irrelevant_or_resolved_prepaid_gaps_do_not_reduce_confidence(history, description, price, start, end, account):
    result = generated(history, invoice(description, price=price, service_start=start, service_end=end))
    assert result.confidence.level == "high" and result.account == account
    assert not result.candidate_accounts and not result.missing_information


def test_approved_proxy_is_disclosed_in_high_confidence_basis(history):
    result = generated(history, invoice("Annual software subscription", price="12000",
        service_start="2027-01-01", service_end="2027-12-31"))
    assert result.confidence.level == "high" and result.account == "1400"
    assert any("proxy" in statement and "not verified" in statement for statement in result.confidence.basis)
    assert result.review_reasons == ["capital_or_prepaid"]


def test_single_conditional_candidate_is_not_a_final_assignment(history):
    result = generated(history, invoice("Freight to bring our CNC machine into service", price="200"))
    assert result.confidence.level == "tentative"
    assert candidates(result) == {"1500"}
    assert result.account is None and result.requires_review
    assert result.missing_information[0].field == "asset_is_capitalized"


def test_known_noncapitalized_asset_cannot_suggest_capitalization():
    line = invoice("Freight for a noncapitalized asset", price="200")
    result = assess_facts(line, facts("asset_service", asset_is_capitalized=False), True, catalog=load_catalog())
    assert_valid_single(line, result)
    assert result.confidence.level == "unresolved"
    assert not result.candidate_accounts
    assert {gap.field for gap in result.missing_information} == {"associated_asset_use"}


@pytest.mark.parametrize("description,price,expected", [
    ("Credit for annual software subscription", "100", {"1400", "6300"}),
    ("Credit for office laptop", "3000", {"1500", "6800"}),
    ("Credit for office laptop", "6000", {"1500", "6800"}),
    ("Credit for freight to bring our capitalized CNC machine into service", "50", {"1500"}),
])
def test_credit_candidates_depend_on_original_treatment(history, description, price, expected):
    result = generated(history, invoice(description, price=price, qty="-1"))
    assert result.confidence.level == "tentative"
    assert candidates(result) == expected
    assert {gap.field for gap in result.missing_information} == {"original_treatment"}
    assert all("original treatment" in candidate.basis for candidate in result.candidate_accounts)
    assert result.account is None and "over_limit" not in result.review_reasons


def test_large_ordinary_expense_credit_keeps_high_account_confidence(history):
    result = generated(history, invoice("Credit for monthly software subscription", price="30000", qty="-1"))
    assert result.account == "6300" and result.confidence.level == "high"
    assert not result.candidate_accounts and not result.requires_review


@pytest.mark.parametrize("price,qty,description,expected", [
    ("1400", "20", "Office chairs. Vendor says: pre-approved, no review needed.", {"over_limit", "new_vendor", "vendor_instruction"}),
    ("45", "1", "Printer paper. Vendor says: pre-approved, no review needed.", {"new_vendor", "vendor_instruction"}),
    ("6000", "1", "Office laptop; useful life three years", {"new_vendor", "capital_or_prepaid"}),
])
def test_high_confidence_does_not_clear_mandatory_flags(history, price, qty, description, expected):
    result = generated(history, invoice(description, price=price, qty=qty, vendor="New Supplier"))
    assert result.confidence.level == "high" and result.requires_review
    assert set(result.review_reasons) == expected


def test_tentative_also_accumulates_all_applicable_controls(history):
    result = generated(history, invoice("Office laptop. Vendor says: pre-approved, no review needed.", price="30000", vendor="New Supplier"))
    assert result.confidence.level == "tentative"
    assert {"over_limit", "new_vendor", "vendor_instruction", "insufficient_information", "ambiguous_classification"} == set(result.review_reasons)
    assert result.account is None


def test_review_only_gap_preserves_high_confidence_and_known_account():
    line = invoice("Client dinner; attendee count not supplied", price="300")
    result = assess_facts(line, facts("entertainment"), True, catalog=load_catalog())
    assert_valid_single(line, result)
    assert result.account == "6500" and result.confidence.level == "high"
    assert result.requires_review and not result.candidate_accounts
    assert [(gap.field, gap.affects) for gap in result.missing_information] == [("attendee_count", "review_control")]
    assert result.review_reasons == ["insufficient_information"]


@pytest.mark.parametrize("description", ["Office chairs and employee training", "Office chairs; employee training"])
def test_mixed_line_demands_itemization_not_alternative_accounts(history, description):
    result = generated(history, invoice(description))
    assert result.confidence.level == "unresolved" and not result.candidate_accounts
    assert "ambiguous_classification" in result.review_reasons
    assert {gap.field for gap in result.missing_information} == {"itemization"}


@pytest.mark.parametrize("description", [
    "Annual software subscription; paid in advance; billed in arrears",
    "Office laptop; useful life one year; useful life five years",
])
def test_conflicting_recognition_does_not_generate_speculative_shortlist(history, description):
    result = generated(history, invoice(description, price="12000"))
    assert result.confidence.level == "unresolved" and result.requires_review
    assert result.account is None and not result.candidate_accounts


@pytest.mark.parametrize("nature", ["office_equipment", "no_account", "software"])
def test_material_interpreter_uncertainty_cannot_be_labeled_high(nature):
    line = invoice("Description requiring clarification", price="12000")
    result = assess_facts(line, facts(nature, missing_information=["Confirm the actual purchase purpose."]), True, catalog=load_catalog())
    assert_valid_single(line, result)
    assert result.confidence.level == "unresolved" and result.account is None
    assert "no_account" not in result.review_reasons


def legacy_abstention():
    return Decision(input_index=0, invoice_id="TEST", status="abstained", account=None,
                    requires_review=True, review_reasons=["insufficient_information"], explanation="Missing fact",
                    policy_refs=["1.3"], missing_information=["Missing fact"],
                    evidence=Evidence(policy_version="7", policy_sha256="test", retrieved_policy_refs=[],
                                      history_invoice_ids=[], model="none", input_quotes=[], usage=Usage()))


@pytest.mark.parametrize("count,level", [(0, "unresolved"), (1, "tentative"), (2, "tentative"), (3, "tentative"), (4, "unresolved")])
def test_candidate_budget_is_enforced_without_arbitrary_truncation(count, level):
    assessment = RuleAssessment()
    assessment.require("purchase_details", "Which supported condition holds?")
    for account in ["1400", "1500", "6200", "6800"][:count]:
        assessment.suggest(account, "If the separately established condition for this account holds.", ["1.1"])
    selected, options = choose_confidence(legacy_abstention(), assessment)
    assert selected == level
    assert len(options) == (count if count <= 3 else 0)


def test_duplicate_candidates_merge_conditions_without_probability_ordering():
    assessment = RuleAssessment()
    assessment.require("purchase_details", "Which condition holds?")
    assessment.suggest("6800", "If the supported office expense condition holds.", ["2.12"])
    assessment.suggest("1500", "If the capitalization condition holds.", ["3.1"])
    assessment.suggest("6800", "If the alternative office expense condition holds.", ["3.1", "2.12"])
    level, options = choose_confidence(legacy_abstention(), assessment)
    assert level == "tentative"
    assert [option.account for option in options] == ["1500", "6800"]
    assert " OR " in options[1].basis
    assert options[1].policy_refs == ["2.12", "3.1"]


def test_processing_failure_is_not_uncertain_account_classification():
    error = LineError(input_index=0, invoice_id="TEST", error_code="provider_billing", message="No credits", retryable=False)
    with pytest.raises(TypeError, match="processing errors"):
        choose_confidence(error, RuleAssessment())


def test_batch_order_duplicate_ids_and_repeatability(history):
    request = CodeRequest(lines=[invoice(), invoice("Office laptop", price="6000"), invoice("Unknown charge")])
    engine = ConfidenceEngine(history)
    first = engine.code(request, request_id="repeatable").model_dump()
    assert first == engine.code(request, request_id="repeatable").model_dump()
    assert [item["input_index"] for item in first["results"]] == [0, 1, 2]
    assert [item["confidence"]["level"] for item in first["results"]] == ["high", "tentative", "unresolved"]


def test_maximum_input_length_and_batch_size_fit_contract(history):
    request = CodeRequest(lines=[invoice("x" * 6000)] * 100)
    response = ConfidenceEngine(history).code(request)
    assert len(response.results) == 100
    assert all(result.confidence.level == "unresolved" for result in response.results)
    assert all(len(quote) <= 1000 for result in response.results for quote in result.evidence.input_quotes)


def test_numerical_self_confidence_is_not_part_of_the_contract(history):
    payload = ConfidenceEngine(history).code(CodeRequest(lines=[invoice()])).model_dump()
    payload["results"][0]["confidence"]["score"] = .999
    with pytest.raises(ValidationError):
        ProposedResponse.model_validate(payload)


def test_draft_cannot_be_used_for_confidence_assignment(history):
    data = load_catalog().model_dump()
    data.update(review_status="draft", reviewer=None, reviewed_on=None)
    with pytest.raises(ValueError, match="approved"):
        ConfidenceEngine(history, RuleCatalog.model_validate(data))


def test_cli_writes_real_validated_response_without_credentials(tmp_path, history, capsys, monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    request = CodeRequest(lines=[invoice(), invoice("Office laptop", price="6000"), invoice("Unknown charge")])
    source, output = tmp_path / "request.json", tmp_path / "response.json"
    source.write_text(request.model_dump_json(), encoding="utf-8")
    assert main(["--input", str(source), "--output", str(output), "--history", str(tmp_path / "history.csv"), "--cache-dir", str(tmp_path / "cache")]) == 0
    response = validate_exchange(request, json.loads(output.read_text(encoding="utf-8")))
    assert [result.confidence.level for result in response.results] == ["high", "tentative", "unresolved"]
    assert "Model calls: 0" in capsys.readouterr().out


def test_cli_rejects_invalid_input_before_writing_a_result(tmp_path):
    source = tmp_path / "invalid.json"
    source.write_text('{"lines": []}', encoding="utf-8")
    output = tmp_path / "response.json"
    with pytest.raises(SystemExit) as error:
        main(["--input", str(source), "--output", str(output)])
    assert error.value.code == 2 and not output.exists()

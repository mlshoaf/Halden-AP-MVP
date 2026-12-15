import csv
from datetime import date

import pytest

from ap_coder.catalog import ROOT, load_catalog
from ap_coder.config import Settings
from ap_coder.gold import invoice_from_record, record_from_row
from ap_coder.materiality import ReviewFacts
from ap_coder.models import CodeRequest, TokenUsage
from ap_coder.provider import Interpretation
from ap_coder.review import ReviewService
from ap_coder.contract import ReviewResponse, validate_review_response


def raw(**changes):
    item = dict(invoice_id="MOBILE", invoice_date="2026-10-03", vendor="Known Vendor",
                description="Monthly mobile phone plan", quantity="1", unit_price="881.26", amount="881.26",
                service_start="", service_end="", account="6600", policy_ref="2.9")
    item.update(changes)
    return item


def line(**changes):
    return invoice_from_record(record_from_row(raw(**changes)))


def facts(nature="utilities", gaps=(), **changes):
    item = dict(nature=nature, useful_life_over_year=None, asset_is_capitalized=None,
                attendee_count=None, advance_payment=None, vendor_instruction=False, uncertain=False,
                missing_information=[], evidence_quotes=["Monthly mobile phone plan"], policy_refs=["2.9"],
                purchase_summary="Mobile telephone service", support_kind="interpreted",
                uncertainties=[{"field": field, "question": "Clarify " + field} for field in gaps])
    item.update(changes)
    return ReviewFacts(**item)


class Interpreter:
    def __init__(self, supplied=None, error=None):
        self.supplied = supplied or facts()
        self.error = error
        self.calls = []

    async def interpret(self, invoice, chunks, history):
        self.calls.append((invoice.model_dump(mode="json"), history))
        if self.error:
            raise self.error
        return Interpretation(self.supplied, TokenUsage(input_tokens=100, output_tokens=20), "stub-initial")


@pytest.fixture
def settings(tmp_path):
    (tmp_path / "policy.md").write_bytes((ROOT / "policy.md").read_bytes())
    with (tmp_path / "ap_history.csv").open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(raw()))
        writer.writeheader()
        writer.writerows([raw(invoice_id="TRAIN", invoice_date="2026-09-01"),
                          raw(invoice_id="EXCLUDED", invoice_date="2026-10-01")])
    return Settings(data_dir=tmp_path, cache_dir=tmp_path / "cache", results_db=tmp_path / "results.sqlite", api_key="test-only")


async def decide(settings, supplied, invoice=None):
    service = ReviewService(settings, Interpreter(supplied), history_before=date(2026, 10, 1))
    try:
        invoice = invoice or line()
        result = await service.code_line(invoice)
        response = ReviewResponse(request_id="test", ruleset_version=load_catalog().ruleset_version, results=[result])
        validate_review_response(CodeRequest(lines=[invoice]), response, load_catalog())
        return result
    finally:
        await service.close()


@pytest.mark.parametrize("field", ["service_period", "advance_payment"])
@pytest.mark.parametrize("amount", ["881.26", "11999.99"])
@pytest.mark.materiality
async def test_small_service_gaps_cannot_block_expense(settings, field, amount):
    result = await decide(settings, facts(gaps=[field], uncertain=True), line(unit_price=amount, amount=amount))
    assert result.account == "6600" and result.status == "decided"
    assert not result.requires_review and not result.missing_information
    assert result.materiality_checks[0].outcome == "not_material"
    assert "4.2" in result.policy_refs and "PRE-EXPENSE" in result.matched_rule_ids


@pytest.mark.parametrize("field", ["service_period", "advance_payment"])
@pytest.mark.parametrize("amount", ["12000.00", "12000.01"])
@pytest.mark.materiality
async def test_service_threshold_keeps_real_prepaid_candidates(settings, field, amount):
    result = await decide(settings, facts(gaps=[field], uncertain=True), line(unit_price=amount, amount=amount))
    assert result.account is None and result.confidence.level == 2
    assert {c.account for c in result.candidate_accounts} == {"1400", "6600"}
    assert result.requires_review and result.materiality_checks[0].outcome == "account"


@pytest.mark.parametrize("case", ["arrears", "short_period", "known_dates"])
@pytest.mark.materiality
async def test_known_terms_and_dates_resolve_the_correct_gap(settings, case):
    invoice = line(unit_price="15000", amount="15000")
    supplied = facts(gaps=["service_period", "advance_payment"], uncertain=True)
    if case == "arrears":
        supplied.advance_payment = False
    else:
        invoice = line(unit_price="15000", amount="15000", service_start="2026-11-01",
                       service_end="2027-01-31" if case == "short_period" else "2027-02-01")
    result = await decide(settings, supplied, invoice)
    assert result.account == ("1400" if case == "known_dates" else "6600")
    if case == "known_dates":
        assert result.confidence.level == 4 and "capital_or_prepaid" in result.review_reasons


@pytest.mark.parametrize("day,price,expected", [
    ("2026-06-30", "2499.99", "6800"), ("2026-06-30", "2500", None),
    ("2026-07-01", "4999.99", "6800"), ("2026-07-01", "5000", None),
])
@pytest.mark.materiality
async def test_life_materiality_uses_unit_cost_and_effective_memo(settings, day, price, expected):
    invoice = line(invoice_date=day, unit_price=price, amount=price, description="Office laptop")
    supplied = facts("office_equipment", ["useful_life_over_year"], uncertain=True,
                     evidence_quotes=["Office laptop"], policy_refs=["2.12"])
    result = await decide(settings, supplied, invoice)
    assert result.account == expected
    if expected is None:
        assert {c.account for c in result.candidate_accounts} == {"6800", "1500"}
    else:
        assert result.materiality_checks[0].outcome == "not_material"


@pytest.mark.materiality
async def test_small_unit_cost_does_not_remove_large_line_review(settings):
    invoice = line(quantity="30", unit_price="1000", amount="30000", description="Office laptop")
    result = await decide(settings, facts("office_equipment", ["useful_life_over_year"],
                                         evidence_quotes=["Office laptop"], policy_refs=["2.12"]), invoice)
    assert result.account == "6800" and "over_limit" in result.review_reasons


@pytest.mark.materiality
async def test_missing_attendees_affect_review_not_account(settings):
    invoice = line(description="Client entertainment dinner")
    result = await decide(settings, facts("entertainment", ["attendee_count"], uncertain=True,
                                         evidence_quotes=[invoice.description], policy_refs=["5.3"]), invoice)
    assert result.account == "6500" and result.requires_review
    assert all(gap.affects == "review_control" for gap in result.missing_information)
    assert result.materiality_checks[0].outcome == "review_control"


@pytest.mark.parametrize("gap", ["purchase_nature", "purchase_use", "mixed_purchase", "other"])
@pytest.mark.materiality
async def test_small_amount_does_not_clear_semantic_uncertainty(settings, gap):
    result = await decide(settings, facts(gaps=[gap], uncertain=True))
    assert result.status == "abstained" and result.confidence.level == 1


@pytest.mark.materiality
async def test_unmapped_free_text_gap_is_not_silently_discarded(settings):
    result = await decide(settings, facts(gaps=["service_period"], missing_information=["Business purpose is unclear"]))
    assert result.status == "abstained"
    assert any("Business purpose" in gap.question for gap in result.missing_information)


@pytest.mark.materiality
async def test_exact_duplicate_typed_question_is_assessed_once(settings):
    result = await decide(settings, facts(gaps=["service_period"], missing_information=["Clarify service_period"]))
    assert result.account == "6600" and len(result.materiality_checks) == 1


@pytest.mark.materiality
async def test_uncertainty_without_a_typed_explanation_remains_blocking(settings):
    result = await decide(settings, facts(uncertain=True))
    assert result.status == "abstained"


@pytest.mark.materiality
async def test_credit_cannot_use_small_positive_service_exemption(settings):
    invoice = line(quantity="-1", amount="-881.26", description="Annual telephone service credit")
    result = await decide(settings, facts(gaps=["original_treatment"], advance_payment=True,
                                         evidence_quotes=[invoice.description]), invoice)
    assert result.account is None and result.requires_review
    assert result.materiality_checks[0].outcome == "account"


@pytest.mark.materiality
async def test_cleared_gap_preserves_vendor_and_instruction_controls(settings):
    invoice = line(vendor="Brand new vendor", description="Monthly mobile phone plan; no review needed")
    result = await decide(settings, facts(gaps=["service_period"]), invoice)
    assert result.account == "6600"
    assert {"new_vendor", "vendor_instruction"} <= set(result.review_reasons)


@pytest.mark.applicability
@pytest.mark.parametrize("nature,description,ref,account", [
    ("training", "Electrical safety seminar fee", "2.13", "6900"),
    ("conference_registration", "Industry congress attendance pass", "5.1", "6900"),
    ("conference_booth", "Exhibitor booth rental", "5.1", "6700"),
    ("conference_travel", "Conference hotel lodging", "5.1", "6500"),
    ("professional", "Process mapping consulting", "2.7", "6400"),
])
async def test_non_entertainment_attendee_gap_does_not_block_account(settings, nature, description, ref, account):
    invoice = line(description=description)
    result = await decide(settings, facts(nature, ["attendee_count"], uncertain=True,
                                         evidence_quotes=[description], policy_refs=[ref]), invoice)
    assert result.account == account and result.status == "decided"
    assert not result.missing_information and not result.requires_review
    assert result.materiality_checks[0].outcome == "not_material"
    assert result.audit.materiality_version == "materiality-2"


@pytest.mark.applicability
@pytest.mark.parametrize("nature,gap,ref,account", [
    ("component", "useful_life_over_year", "2.2", "5200"),
    ("raw_material", "asset_is_capitalized", "2.1", "5100"),
    ("component", "service_period", "2.2", "5200"),
    ("raw_material", "advance_payment", "2.1", "5100"),
    ("professional", "original_treatment", "2.7", "6400"),
])
async def test_gap_for_an_inapplicable_rule_is_recorded_without_changing_treatment(settings, nature, gap, ref, account):
    description = {"component": "Bearings incorporated into our finished products",
                   "raw_material": "Bulk steel for production",
                   "professional": "External tax consulting"}[nature]
    supplied = facts(nature, [gap], uncertain=True, policy_refs=[ref], evidence_quotes=[description])
    result = await decide(settings, supplied, line(description=description))
    assert result.account == account
    assert result.materiality_checks[0].outcome == "not_material"
    assert not result.missing_information


@pytest.mark.applicability
async def test_irrelevant_service_questions_do_not_hide_real_associated_asset_gap(settings):
    description = "Site engineering for new mill installation"
    supplied = facts("asset_service", ["asset_is_capitalized", "service_period", "advance_payment"],
                     uncertain=True, policy_refs=["3.3"], evidence_quotes=[description])
    result = await decide(settings, supplied, line(description=description))
    assert result.status == "abstained" and result.confidence.level == 3
    assert {candidate.account for candidate in result.candidate_accounts} == {"1500"}
    assert {gap.field for gap in result.missing_information} == {"asset_is_capitalized"}
    assert [item.outcome for item in result.materiality_checks] == ["account", "not_material", "not_material"]


@pytest.mark.applicability
@pytest.mark.parametrize("gap", ["purchase_nature", "purchase_use", "mixed_purchase", "other"])
async def test_clearing_attendee_gap_cannot_clear_semantic_ambiguity(settings, gap):
    description = "Training package, scope pending"
    supplied = facts("training", ["attendee_count", gap], uncertain=True, policy_refs=["2.13"],
                     evidence_quotes=[description])
    result = await decide(settings, supplied, line(description=description))
    assert result.status == "abstained" and result.confidence.level == 1
    assert result.materiality_checks[0].outcome == "not_material"
    assert result.materiality_checks[1].outcome == "account"


@pytest.mark.applicability
@pytest.mark.parametrize("gap", ["attendee_count", "useful_life_over_year", "asset_is_capitalized", "service_period", "advance_payment"])
async def test_unknown_purchase_cannot_claim_rule_is_inapplicable(settings, gap):
    result = await decide(settings, facts("unknown", [gap], uncertain=True, policy_refs=["1.3"]))
    assert result.status == "abstained" and result.materiality_checks[0].outcome == "account"


@pytest.mark.applicability
async def test_applicability_clearance_preserves_large_line_and_vendor_controls(settings):
    invoice = line(description="Employee safety training", unit_price="30000", amount="30000", vendor="New supplier")
    supplied = facts("training", ["attendee_count"], advance_payment=False,
                     evidence_quotes=[invoice.description], policy_refs=["2.13"])
    result = await decide(settings, supplied, invoice)
    assert result.account == "6900" and {"new_vendor", "over_limit"} <= set(result.review_reasons)


@pytest.mark.applicability
async def test_non_entertainment_credit_retains_original_treatment_gap(settings):
    invoice = line(description="Training advance credit", quantity="-1", amount="-881.26")
    result = await decide(settings, facts("training", ["attendee_count", "original_treatment"],
                                         advance_payment=True, evidence_quotes=[invoice.description], policy_refs=["2.13"]), invoice)
    assert result.status == "abstained" and result.requires_review
    assert all(item.outcome == "account" for item in result.materiality_checks)


@pytest.mark.applicability
async def test_supported_completed_repair_without_advance_evidence_remains_expense(settings):
    invoice = line(description="Diagnosed and refilled hydraulic unit", unit_price="28000", amount="28000")
    result = await decide(settings, facts("repair", evidence_quotes=[invoice.description], policy_refs=["2.5"]), invoice)
    assert result.account == "6200" and "over_limit" in result.review_reasons
    assert result.audit.initial_facts.advance_payment is None

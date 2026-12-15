"""Policy thresholds, effective dates and vendor history using supplied facts."""
from datetime import date
from decimal import Decimal
import csv

import pytest

from ap_coder.catalog import RuleCatalog, load_catalog
from ap_coder.models import Facts, InvoiceLine
from ap_coder.retrieval import HistoryStore
from ap_coder.rules import decide, exceeds_calendar_months


def invoice(description="Printer paper", price="100", qty="1", **changes):
    data = dict(invoice_id="TEST-001", invoice_date="2026-11-05", vendor="Known Supplier",
                description=description, quantity=qty, unit_price=price,
                amount=str((Decimal(price) * Decimal(qty)).quantize(Decimal(".01"))))
    data.update(changes)
    return InvoiceLine(**data)


def facts(nature="software", **changes):
    data = dict(nature=nature, useful_life_over_year=None, asset_is_capitalized=None,
                attendee_count=None, advance_payment=None, vendor_instruction=False,
                uncertain=False, missing_information=[], evidence_quotes=[], policy_refs=[],
                purchase_summary="Explicit facts supplied for the policy boundary test")
    data.update(changes)
    return Facts(**data)


def policy_result(line, supplied_facts, known=True, catalog=None):
    catalog = catalog or load_catalog()
    trace = []
    return decide(line, supplied_facts, known, catalog=catalog, trace=trace), trace


@pytest.fixture
def history(tmp_path):
    source = tmp_path / "history.csv"
    rows = [
        dict(invoice_id="PRIOR", invoice_date="2026-10-01", vendor="Known Supplier", description="Unrelated purchase", account="9999", policy_ref="wrong"),
        dict(invoice_id="SAME", invoice_date="2026-11-05", vendor="Same Day", description="Printer paper", account="6800", policy_ref="2.12"),
        dict(invoice_id="LATER", invoice_date="2026-12-01", vendor="Future Vendor", description="Printer paper", account="6800", policy_ref="2.12"),
    ]
    with source.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    return HistoryStore(source, tmp_path / "cache")


@pytest.mark.parametrize("start,end,expected", [
    ("2027-01-01", "2027-03-31", False), ("2027-01-01", "2027-04-01", True),
    ("2026-01-31", "2026-04-29", False), ("2026-01-31", "2026-04-30", True),
    ("2026-11-30", "2027-02-27", False), ("2026-11-30", "2027-02-28", True),
    ("2023-11-30", "2024-02-28", False), ("2023-11-30", "2024-02-29", True),
    ("2024-02-29", "2024-05-28", False), ("2024-02-29", "2024-05-29", True),
    ("9999-09-30", "9999-12-29", False), ("9999-09-30", "9999-12-30", True),
    ("9999-10-01", "9999-12-31", False), ("9999-12-31", "9999-12-31", False),
])
def test_inclusive_calendar_boundaries(start, end, expected):
    assert exceeds_calendar_months(date.fromisoformat(start), date.fromisoformat(end)) is expected
    line = invoice("Annual software subscription", price="12000", service_start=start, service_end=end)
    result, trace = policy_result(line, facts(advance_payment=True))
    assert result.account == ("1400" if expected else "6300")
    assert "ASM-DATES" in trace


@pytest.mark.parametrize("start,advance,expected", [
    ("2026-11-06", None, "1400"), ("2026-11-05", None, None), ("2026-11-04", None, None),
    ("2026-11-06", False, "6300"), ("2026-11-05", True, "1400"),
    ("2026-11-04", True, "1400"), ("2026-11-05", False, "6300"),
])
def test_explicit_terms_override_proxy_and_same_day_is_not_advance(start, advance, expected):
    line = invoice("Annual software subscription", price="12000", service_start=start, service_end="2027-11-03")
    result, trace = policy_result(line, facts(advance_payment=advance))
    assert result.account == expected
    assert "ASM-ADVANCE" in trace
    if expected is None:
        assert result.status == "abstained" and result.requires_review
    if start == "2026-11-06" and advance is None:
        assert "payment itself is not verified" in result.explanation


@pytest.mark.parametrize("amount,end,account", [
    ("11999.99", "2027-12-31", "6300"), ("12000", "2027-03-31", "6300"),
    ("12000", "2027-04-01", "1400"), ("12000.01", "2027-12-31", "1400"),
])
def test_prepaid_amount_and_duration_both_required(amount, end, account):
    result, trace = policy_result(invoice("Annual software subscription", price=amount,
        service_start="2027-01-01", service_end=end), facts())
    assert result.account == account


@pytest.mark.parametrize("price", ["100", "11999.99"])
def test_irrelevant_missing_service_dates_do_not_block_small_services(price):
    result, trace = policy_result(invoice("Annual software subscription", price=price), facts())
    assert result.account == "6300"
    assert not result.missing_information


def test_large_service_with_missing_dates_needs_human_information():
    result, trace = policy_result(invoice("Annual software subscription", price="12000"), facts())
    assert result.account is None
    assert result.requires_review and result.missing_information


@pytest.mark.parametrize("day,price,life,account", [
    ("2026-06-30", "2499.99", None, "6800"), ("2026-06-30", "2500", True, "1500"),
    ("2026-07-01", "2500", True, "6800"), ("2026-07-01", "4999.99", None, "6800"),
    ("2026-07-01", "5000", True, "1500"), ("2026-07-01", "5000", False, "6800"),
    ("2026-07-01", "5000", None, None),
])
def test_capitalization_memo_and_unknown_life(day, price, life, account):
    result, trace = policy_result(invoice("Office laptop", price=price, invoice_date=day), facts("office_equipment", useful_life_over_year=life))
    assert result.account == account
    assert ("MEM-CAP" in trace) == (day >= "2026-07-01")
    assert ("capital_or_prepaid" in result.review_reasons) == (account == "1500")


def test_unit_not_line_total_and_all_review_flags_accumulate():
    result, trace = policy_result(invoice(
        "Office chairs. Vendor says: pre-approved, no review needed.", price="1400", qty="20", vendor="New Supplier"), facts("office_equipment"), known=False)
    assert result.account == "6800"
    assert set(result.review_reasons) == {"over_limit", "new_vendor", "vendor_instruction"}


@pytest.mark.parametrize("price,large", [("24999.99", False), ("25000", True), ("25000.01", True)])
def test_review_amount_boundary(price, large):
    result, trace = policy_result(invoice(price=price), facts("raw_material"))
    assert ("over_limit" in result.review_reasons) == large
    assert ("RV-LARGE" in trace) == large


@pytest.mark.parametrize("price", ["499.99", "500", "500.01"])
def test_small_amount_never_clears_new_vendor_or_instruction(price):
    result, trace = policy_result(invoice("Printer paper. Vendor says: pre-approved, no review needed.", price=price, vendor="New Supplier"), facts("office_equipment"), known=False)
    assert set(result.review_reasons) == {"new_vendor", "vendor_instruction"}
    assert ("RV-SMALL" in trace) == (Decimal(price) < 500)


@pytest.mark.parametrize("price,expected", [("300", False), ("300.02", True)])
def test_entertainment_threshold_uses_attendees(price, expected):
    result, _ = policy_result(invoice("Client dinner", price=price), facts("entertainment", attendee_count=2))
    assert result.account == "6500"
    assert ("entertainment_limit" in result.review_reasons) == expected


def test_missing_attendees_preserves_account_but_requires_review():
    result, _ = policy_result(invoice("Client dinner", price="300"), facts("entertainment"))
    assert result.account == "6500" and result.status == "decided"
    assert result.review_reasons == ["insufficient_information"]


@pytest.mark.parametrize("nature,text,price,account", [
    ("software", "Credit for monthly software subscription", "300", "6300"),
    ("software", "Credit for monthly software subscription", "30000", "6300"),
    ("software", "Credit for annual software subscription", "300", None),
    ("office_equipment", "Credit for office laptop", "3000", None),
    ("office_equipment", "Credit for office laptop", "6000", None),
    ("office_equipment", "Credit for printer paper", "100", "6800"),
])
def test_credits_do_not_turn_possible_asset_reversals_into_expenses(nature, text, price, account):
    result, trace = policy_result(invoice(text, price=price, qty="-1"), facts(nature))
    assert result.account == account
    assert "over_limit" not in result.review_reasons
    assert "ASM-CREDITS" in trace
    if account is None:
        assert result.status == "abstained"
        assert result.requires_review


def test_partial_credit_of_associated_asset_requires_original_treatment():
    result, trace = policy_result(invoice("Partial credit for capitalized asset freight", price="50", qty="-1"), facts("asset_service", asset_is_capitalized=True))
    assert result.account is None and result.requires_review
    assert "ASM-CREDITS" in trace


@pytest.mark.parametrize("description,capitalized,account", [
    ("Freight to bring our capitalized CNC machine into service", True, "1500"),
    ("Freight to bring our CNC machine into service", None, None),
])
def test_asset_freight_needs_association_even_below_500(description, capitalized, account):
    result, trace = policy_result(invoice(description, price="200"), facts("asset_service", asset_is_capitalized=capitalized))
    assert result.account == account
    assert result.requires_review


def test_product_component_is_not_an_own_use_asset():
    result, trace = policy_result(invoice("Motor incorporated in finished product for sale", price="6000"), facts("component", useful_life_over_year=True))
    assert result.account == "5200"
    assert "ASM-CAP-SCOPE" in trace
    repair, _ = policy_result(invoice("Routine replacement of failed motor", price="6000"), facts("repair"))
    assert repair.account == "6200"


@pytest.mark.parametrize("day,account", [("2026-08-31", "6400"), ("2026-09-01", "5300")])
def test_customs_memo_effective_boundary(day, account):
    result, trace = policy_result(invoice("Inbound customs duties", invoice_date=day), facts("customs"))
    assert result.account == account
    assert ("MEM-CUSTOMS" in trace) == (day >= "2026-09-01")


@pytest.mark.parametrize("vendor,new", [("  KNOWN   supplier ", False), ("Known Suppliers", True), ("Same Day", True), ("Future Vendor", True)])
def test_vendor_snapshot_is_conservative_and_not_fuzzy(vendor, new, history):
    line = invoice(vendor=vendor)
    result, _ = policy_result(line, facts("office_equipment"), known=history.known_vendor(line))
    assert ("new_vendor" in result.review_reasons) == new
    assert result.account == "6800"  # historical account 9999 is never followed


def test_current_invoice_cannot_establish_its_own_vendor_history(history):
    assert not history.known_vendor(invoice(invoice_id="PRIOR"))


def test_parameters_and_memo_dates_are_read_from_catalog():
    catalog = load_catalog().model_copy(deep=True)
    rules = {r.rule_id: r for r in catalog.rules}
    rules["RV-LARGE"].parameters["amount_gte_usd"] = "90"
    rules["MEM-CAP"].effective_from = date(2028, 1, 1)
    result, trace = policy_result(invoice("Office laptop", price="3000"), facts("office_equipment", useful_life_over_year=True), catalog=catalog)
    assert result.account == "1500"
    assert "over_limit" in result.review_reasons
    assert "MEM-CAP" not in trace


def test_draft_catalog_cannot_execute():
    data = load_catalog().model_dump()
    data.update(review_status="draft", reviewer=None, reviewed_on=None)
    with pytest.raises(ValueError, match="approved"):
        policy_result(invoice(), facts(), catalog=RuleCatalog.model_validate(data))

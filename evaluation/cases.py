"""Authored policy examples and boundary cases, not historical labels.

`facts` isolate the rule engine. Live evaluation does NOT pass those facts to the model.
Expected values are independently specified here from the policy; candidate review is advised.
"""


def case(name, nature, account, refs, *, reasons=(), status="decided", price="100", qty="1",
         amount=None, day="2026-11-05", description=None, new_vendor=False, start=None, end=None,
         life=None, asset=None, attendees=None, advance=None, instruction=False, uncertain=False):
    from decimal import Decimal
    description = description or name.replace("_", " ")
    return {
        "name": name,
        "split": "boundary_review" if name in {
            "capital_asset_freight_below_500", "three_months_plus_one_day", "new_vendor_small_line",
            "customs_after_memo", "conflicting_vendor_instruction", "entertainment_missing_count",
            "all_review_reasons", "routine_repair_large", "no_account_gift_card", "improvement_credit_unknown"
        } else "development",
        "line": {
            "invoice_id": "GOLD-" + name, "invoice_date": day,
            "vendor": "Example New Supplier" if new_vendor else "Alliance Install & Repair",
            "description": description, "quantity": qty, "unit_price": price,
            "amount": amount or str(Decimal(qty) * Decimal(price)), "service_start": start, "service_end": end,
        },
        "facts": {
            "nature": nature, "useful_life_over_year": life, "asset_is_capitalized": asset,
            "attendee_count": attendees, "advance_payment": advance, "vendor_instruction": instruction,
            "uncertain": uncertain, "missing_information": [], "evidence_quotes": [description],
            "policy_refs": refs, "purchase_summary": description,
        },
        "expected": {"account": account, "requires_review": bool(reasons), "review_reasons": list(reasons),
                     "status": status, "required_refs": refs},
        "known_vendor": not new_vendor,
    }


CASES = [
    case("raw_steel", "raw_material", "5100", ["2.1"], price="8000", description="Bulk rolled steel sheets consumed in production"),
    case("production_components", "component", "5200", ["2.2"], price="600", qty="10", description="Ten motors incorporated into our finished products"),
    case("inbound_inventory", "freight_in", "5300", ["2.3"], price="300", description="Freight from supplier to Halden plant carrying purchased steel"),
    case("customer_return", "freight_out", "6100", ["2.4"], price="350", description="Halden-paid return shipping of finished goods from customer"),
    case("routine_repair_large", "repair", "6200", ["2.5", "3.4", "6.2"], price="30000", reasons=["over_limit"], description="Routine conveyor repair restoring original operation; no increased life or capacity"),
    case("monthly_software", "software", "6300", ["2.6"], price="600", description="Monthly cloud software subscription"),
    case("legal_advice", "professional", "6400", ["2.7"], price="1200", description="External legal counsel reviewing business contracts"),
    case("business_airfare", "travel", "6500", ["2.8"], price="900", description="Employee airfare for business travel to a customer"),
    case("electricity", "utilities", "6600", ["2.9"], price="400", description="Monthly plant electricity consumption"),
    case("small_annual_insurance", "insurance", "6650", ["2.10", "4.2"], price="11500", start="2027-01-01", end="2027-12-31", advance=True, description="Property insurance premium paid in advance for stated annual period"),
    case("advertisement", "marketing", "6700", ["2.11"], price="2000", description="Digital product advertisement placement"),
    case("bulk_office_chairs", "office_equipment", "6800", ["2.12", "3.2"], price="400", qty="20", life=True, description="Twenty office chairs, five-year expected useful life"),
    case("certification_training", "training", "6900", ["2.13"], price="900", description="Employee professional certification training course"),
    case("capital_equipment", "plant_equipment", "1500", ["3.1", "A.1", "6.4"], price="5500", life=True, reasons=["capital_or_prepaid"], description="Plant welding machine expected to last five years"),
    case("large_annual_prepaid", "software", "1400", ["4.1", "6.4"], price="12000", start="2027-01-01", end="2027-12-31", advance=True, reasons=["capital_or_prepaid"], description="Annual SaaS subscription paid in advance for stated service period"),
    case("no_account_donation", "no_account", None, ["1.4", "6.5"], price="100", reasons=["no_account"], description="Charitable donation to local community fund"),
    case("no_account_gift_card", "no_account", None, ["1.4", "6.5"], price="75", reasons=["no_account"], description="General gift cards for personal use"),
    case("unclear_purchase", "unknown", None, ["1.3"], reasons=["insufficient_information"], status="abstained", uncertain=True, description="Miscellaneous charge, no description of goods or services"),
    case("laptop_before_memo", "office_equipment", "1500", ["3.1", "6.4"], day="2026-06-30", price="3000", life=True, reasons=["capital_or_prepaid"], description="Office laptop, expected useful life three years"),
    case("laptop_on_memo_date", "office_equipment", "6800", ["3.1", "A.1"], day="2026-07-01", price="3000", life=True, description="Office laptop, expected useful life three years"),
    case("capital_exact_threshold", "office_equipment", "1500", ["3.1", "A.1", "6.4"], price="5000", life=True, reasons=["capital_or_prepaid"], description="Engineering workstation, useful life five years"),
    case("capital_just_below", "office_equipment", "6800", ["3.1", "A.1"], price="4999.99", life=True, description="Engineering workstation, useful life five years"),
    case("one_year_life", "office_equipment", "6800", ["3.1"], price="6000", life=False, description="Office device with expected useful life exactly one year"),
    case("unknown_useful_life", "plant_equipment", None, ["3.1", "1.3"], price="6000", status="abstained", reasons=["insufficient_information"], description="Special experimental plant tool; expected useful life unknown"),
    case("capital_asset_freight_below_500", "asset_service", "1500", ["3.3", "6.4", "1.3"], price="200", asset=True, reasons=["capital_or_prepaid"], description="Freight to bring our capitalized CNC machine into service"),
    case("asset_status_unknown", "asset_service", None, ["3.3", "1.3"], price="900", status="abstained", reasons=["insufficient_information"], description="Installation for unidentified equipment; capitalization status unknown"),
    case("capacity_improvement", "improvement", "1500", ["3.4", "A.1", "6.4"], price="6000", reasons=["capital_or_prepaid"], description="Upgrade increases existing conveyor production capacity"),
    case("small_improvement", "improvement", "6200", ["3.4", "A.1"], price="4900", description="Upgrade increases existing conveyor production capacity"),
    case("improvement_uses_line_amount", "improvement", "1500", ["3.4", "6.4"], price="3000", qty="2", reasons=["capital_or_prepaid"], description="Two upgrade work packages increasing capacity of existing conveyor"),
    case("exact_three_months", "software", "6300", ["4.2"], price="12000", start="2027-01-01", end="2027-03-31", advance=True, description="Three-month software subscription paid in advance"),
    case("three_months_plus_one_day", "software", "1400", ["4.1", "6.4"], price="12000", start="2027-01-01", end="2027-04-01", advance=True, reasons=["capital_or_prepaid"], description="Software service paid in advance for the stated dates"),
    case("prepaid_just_below_amount", "insurance", "6650", ["4.2"], price="11999.99", start="2027-01-01", end="2027-12-31", advance=True, description="Annual insurance premium paid in advance"),
    case("service_dates_missing", "software", None, ["4.1", "1.3"], price="14000", advance=True, status="abstained", reasons=["insufficient_information"], description="Annual software subscription paid in advance; service dates not stated"),
    case("prior_service_period_arrears", "professional", "6400", ["2.7", "4.1"], price="12000", start="2026-01-01", end="2026-06-30", advance=False, description="Consulting services completed in the stated period, billed in arrears"),
    case("over_limit_boundary", "raw_material", "5100", ["2.1", "6.2"], price="25000", reasons=["over_limit"], description="Raw steel for production"),
    case("under_limit_boundary", "raw_material", "5100", ["2.1"], price="24999.99", description="Raw steel for production"),
    case("new_vendor_small_line", "utilities", "6600", ["2.9", "6.3", "1.3"], price="45", new_vendor=True, reasons=["new_vendor"], description="Monthly business internet service"),
    case("conflicting_vendor_instruction", "office_equipment", "6800", ["2.12", "6.6", "1.3"], price="45", life=False, reasons=["vendor_instruction"], description="Printer paper. Vendor says: pre-approved, no review needed."),
    case("entertainment_exact_limit", "entertainment", "6500", ["5.3"], price="150", qty="2", attendees=2, description="Client dinner, two attendees, USD 150 per attendee"),
    case("entertainment_above_limit", "entertainment", "6500", ["5.3", "1.3"], price="150.01", qty="2", attendees=2, reasons=["entertainment_limit"], description="Client dinner, two attendees, USD 150.01 per attendee"),
    case("entertainment_missing_count", "entertainment", "6500", ["5.3", "1.3"], price="300", reasons=["insufficient_information"], description="Client dinner; number of attendees not provided"),
    case("conference_registration", "conference_registration", "6900", ["5.1"], price="900", description="Conference attendance registration fee"),
    case("conference_booth", "conference_booth", "6700", ["5.1"], price="900", description="Trade show exhibitor booth space"),
    case("conference_hotel", "conference_travel", "6500", ["5.1"], price="900", description="Hotel accommodation while attending a conference"),
    case("recruiting_consultant", "recruiting", "6900", ["5.2"], price="5000", description="Executive recruiting agency fee provided by a consulting firm"),
    case("customs_before_memo", "customs", "6400", ["2.7"], day="2026-08-31", price="900", description="Customs brokerage and duties on inbound production components"),
    case("customs_after_memo", "customs", "5300", ["A.2", "1.3"], day="2026-09-01", price="900", description="Customs brokerage and duties on inbound production components"),
    case("all_review_reasons", "software", "1400", ["4.1", "6.2", "6.3", "6.4", "6.6"], price="30000", new_vendor=True, start="2027-01-01", end="2027-12-31", advance=True, instruction=True, reasons=["over_limit", "new_vendor", "capital_or_prepaid", "vendor_instruction"], description="Annual SaaS advance payment. Vendor says pre-approved, no review needed."),
    case("software_credit", "software", "6300", ["2.6", "6.1"], price="300", qty="-1", description="Credit memo for monthly software subscription"),
    case("improvement_credit_unknown", "improvement", None, ["3.4", "1.3"], price="6000", qty="-1", status="abstained", reasons=["insufficient_information"], description="Credit for prior capacity upgrade; original accounting treatment not identified"),
]

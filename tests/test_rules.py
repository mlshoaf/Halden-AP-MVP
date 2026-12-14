from datetime import date

import pytest

from ap_coder.models import Evidence, Facts, InvoiceLine, Usage
from ap_coder.rules import decide, plus_months
from evaluation.cases import CASES


def evidence():
    return Evidence(policy_version="7", policy_sha256="test", retrieved_policy_refs=[],
                    history_invoice_ids=[], model="injected-facts-not-live", input_quotes=[], usage=Usage())


@pytest.mark.parametrize("case", CASES, ids=[c["name"] for c in CASES])
def test_policy_decision(case):
    decision = decide(InvoiceLine(**case["line"]), Facts(**case["facts"]), case["known_vendor"], evidence())
    expected = case["expected"]
    assert decision.account == expected["account"]
    assert decision.status == expected["status"]
    assert decision.requires_review == expected["requires_review"]
    assert set(decision.review_reasons) == set(expected["review_reasons"])
    assert set(expected["required_refs"]).issubset(decision.policy_refs)
    assert decision.explanation


def test_calendar_month_end():
    assert plus_months(date(2026, 11, 30), 3) == date(2027, 2, 28)
    assert plus_months(date(2023, 11, 30), 3) == date(2024, 2, 29)


def test_uncertain_no_account_is_an_abstention():
    case = next(c for c in CASES if c["name"] == "no_account_donation")
    facts = Facts(**dict(case["facts"], uncertain=True))
    result = decide(InvoiceLine(**case["line"]), facts, True, evidence())
    assert result.status == "abstained"
    assert result.account is None
    assert result.review_reasons == ["insufficient_information"]


def test_service_dates_at_maximum_year_do_not_crash():
    case = next(c for c in CASES if c["name"] == "large_annual_prepaid")
    line = InvoiceLine(**dict(case["line"], service_start="9999-11-01", service_end="9999-12-31"))
    result = decide(line, Facts(**case["facts"]), True, evidence())
    assert result.account == "6300"

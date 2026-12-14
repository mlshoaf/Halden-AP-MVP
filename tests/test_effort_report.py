from decimal import Decimal

import pytest

from evaluation.effort_report import cost, measured_usage, split_usage


def usage():
    return {"input_tokens": 12000, "input_tokens_details": {
        "cached_tokens": 4000, "cache_write_tokens": 7000,
        "cache_write_tokens_details": {"ttl_30m_tokens": 3000, "ttl_12h_tokens": 4000}},
        "output_tokens": 500, "output_tokens_details": {"reasoning_tokens": 480}}


def test_billing_categories_are_exclusive_and_reasoning_is_billed_once():
    split = split_usage(usage())
    assert split["ordinary"] == 1000
    assert cost(split) == Decimal("0.01745")
    no_reasoning = usage()
    no_reasoning["output_tokens_details"]["reasoning_tokens"] = 0
    assert cost(split_usage(no_reasoning)) == cost(split)


@pytest.mark.parametrize("field,value", [("cache_write_tokens", 500), ("cached_tokens", 5500)])
def test_inconsistent_cache_counts_fail_loudly(field, value):
    details = usage()
    details["input_tokens_details"][field] = value
    with pytest.raises(ValueError):
        split_usage(details)


def test_missing_usage_is_not_treated_as_zero_dollars():
    with pytest.raises(ValueError, match="Missing provider usage"):
        measured_usage({"http_status": 200})


def test_report_reconciles_provider_totals_and_refuses_other_rates():
    event = dict(model="gpt-6.1-terra", service_tier="default", usage=dict(usage(), total_tokens=12500))
    assert measured_usage(event) == split_usage(usage())
    with pytest.raises(ValueError, match="service tier"):
        measured_usage(dict(event, service_tier="fast"))
    event["usage"]["total_tokens"] += 1
    with pytest.raises(ValueError, match="total tokens"):
        measured_usage(event)

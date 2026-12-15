from ap_coder.evaluate import compare, summarize
from ap_coder.contract import ReviewError


def test_provider_failure_never_counts_as_correct_null_account():
    expected = {"account": None, "status": "decided", "requires_review": True,
                "review_reasons": ["no_account"], "required_refs": ["1.4"]}
    error = ReviewError(status="error", requires_review=True, review_reasons=["processing_error"],
                        input_index=0, invoice_id="test", error_code="model_timeout", message="Timeout", retryable=True)
    checks = compare(error, expected)
    assert not any(checks.values())
    report = summarize([{"name": "failed", "expected": expected, "checks": checks,
                         "result": error.model_dump(), "elapsed_ms": 5}])
    assert report["pass_rates"]["account"] == 0
    assert report["errors"] == 1
    assert report["review_recall"] == 0
    assert report["no_review_rate"] == 0


async def test_live_evaluation_stops_on_account_wide_failure(monkeypatch):
    from ap_coder import evaluate
    from ap_coder.config import Settings
    from evaluation.cases import CASES
    closed = []
    class UnavailableService:
        def __init__(self, settings):
            pass
        async def code_line(self, line, index):
            return ReviewError(status="error", requires_review=True, review_reasons=["processing_error"],
                        input_index=index, invoice_id=line.invoice_id, error_code="provider_billing",
                             message="Credits exhausted", retryable=False)
        async def close(self):
            closed.append(True)
    monkeypatch.setattr(evaluate, "ReviewService", UnavailableService)
    records = await evaluate.live_evaluation(Settings(), CASES[:5])
    assert len(records) == 1
    assert records[0]["result"]["error_code"] == "provider_billing"

    assert closed == [True]

import asyncio

from fastapi.testclient import TestClient
import pytest

from ap_coder.api import create_app
from ap_coder.config import ROOT, Settings
from ap_coder.models import InvoiceLine, TokenUsage
from ap_coder.provider import Interpretation, ProviderError
from ap_coder.materiality import ReviewFacts
from ap_coder.review import ReviewService
from evaluation.cases import CASES


class StubInterpreter:
    def __init__(self, facts=None, error=None):
        self.facts = facts or ReviewFacts(**CASES[0]["facts"], support_kind="direct", uncertainties=[])
        self.error = error
        self.active = self.peak = 0

    async def interpret(self, line, chunks, history):
        self.active += 1
        self.peak = max(self.peak, self.active)
        await asyncio.sleep(0.005)
        self.active -= 1
        if self.error:
            raise self.error
        return Interpretation(self.facts, TokenUsage(), "test-stub-not-live")


@pytest.fixture
def settings(tmp_path):
    return Settings(data_dir=ROOT, cache_dir=tmp_path, results_db=tmp_path / "api.sqlite", concurrency=2)


def test_real_http_contract_health_docs_and_order(settings):
    with TestClient(create_app(settings, StubInterpreter())) as client:
        assert client.get("/health").json()["status"] == "ready"
        assert client.get("/docs").status_code == 200
        schema = client.get("/openapi.json").json()
        assert "/v2/code" in schema["paths"] and "/v1/code" not in schema["paths"]
        response = client.post("/v2/code", json={"lines": [CASES[0]["line"], CASES[0]["line"]]})
        assert response.status_code == 200
        data = response.json()
        assert [x["input_index"] for x in data["results"]] == [0, 1]
        assert all(x["account"] == "5100" for x in data["results"])
        assert data["results"][0]["evidence"]["model"] == "test-stub-not-live"


@pytest.mark.parametrize("change", [
    {"amount": "1"}, {"quantity": 0}, {"amount": True}, {"amount": "NaN"},
    {"invoice_date": "not-a-date"}, {"service_start": "2026-01-01"},
    {"service_start": "2026-02-01", "service_end": "2026-01-01"},
    {"description": ""}, {"account": "5100"},
])
def test_invalid_input_never_reaches_model(settings, change):
    with TestClient(create_app(settings, StubInterpreter(error=AssertionError("must not be called")))) as client:
        result = client.post("/v2/code", json={"lines": [dict(CASES[0]["line"], **change)]})
        assert result.status_code == 422
        assert result.json()["error_code"] == "invalid_request"


def test_empty_and_oversized_batch(settings):
    with TestClient(create_app(settings, StubInterpreter())) as client:
        assert client.post("/v2/code", json={"lines": []}).status_code == 422
        assert client.post("/v2/code", json={"lines": [CASES[0]["line"]] * 101}).status_code == 422


def test_missing_key_is_not_mock_success(settings):
    with TestClient(create_app(settings)) as client:
        assert client.get("/health").json()["status"] == "configuration_required"
        error = client.post("/v2/code", json={"lines": [CASES[0]["line"]]}).json()["results"][0]
        assert error["status"] == "error" and error["error_code"] == "missing_api_key"
        assert error["requires_review"]


def test_provider_failure_is_not_no_account(settings):
    stub = StubInterpreter(error=ProviderError("model_timeout", "timed out", True))
    with TestClient(create_app(settings, stub)) as client:
        result = client.post("/v2/code", json={"lines": [CASES[0]["line"]]}).json()["results"][0]
        assert result["status"] == "error"
        assert result["retryable"]
        assert "account" not in result


async def test_concurrency_bounded_across_batch(settings):
    stub = StubInterpreter()
    service = ReviewService(settings, stub)
    try:
        results = await service.code([InvoiceLine(**CASES[0]["line"])] * 8)
        assert len(results) == 8
        assert stub.peak == 2
    finally:
        await service.close()


def test_policy_change_fails_closed(tmp_path):
    (tmp_path / "policy.md").write_text((ROOT / "policy.md").read_text(encoding="utf-8") + "\nNew rule\n", encoding="utf-8")
    with pytest.raises(ValueError, match="Policy changed"):
        ReviewService(Settings(data_dir=tmp_path, cache_dir=tmp_path), StubInterpreter())

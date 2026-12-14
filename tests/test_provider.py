import json

import httpx
import pytest

from ap_coder.config import Settings
from ap_coder.models import InvoiceLine
from ap_coder.provider import OpenAIInterpreter, ProviderError
from ap_coder.retrieval import PolicyChunk
from evaluation.cases import CASES


def response_body(facts=None):
    return {"status": "completed", "model": "wire-test", "output": [{"type": "message", "content": [
        {"type": "output_text", "text": json.dumps(facts or CASES[0]["facts"])}
    ]}], "usage": {"input_tokens": 100, "output_tokens": 50, "input_tokens_details": {"cached_tokens": 20}}}


async def test_provider_payload_and_token_accounting():
    def handler(request):
        payload = json.loads(request.content)
        assert payload["store"] is False
        assert payload["text"]["format"]["strict"] is True
        schema = payload["text"]["format"]["schema"]
        assert set(schema["required"]) == set(schema["properties"])
        assert schema["additionalProperties"] is False
        assert "Authorization" in request.headers
        return httpx.Response(200, json=response_body())
    client = OpenAIInterpreter(Settings(api_key="test-not-a-real-key"), httpx.MockTransport(handler))
    try:
        value = await client.interpret(InvoiceLine(**CASES[0]["line"]), [PolicyChunk("2.1", "Raw materials", "policy")], [])
        assert value.facts.nature == "raw_material"
        assert value.usage.cached_input_tokens == 20
    finally:
        await client.close()


@pytest.mark.parametrize("body,expected", [
    ([], "invalid_model_output"),
    ({"status": "completed", "output": [None]}, "invalid_model_output"),
    ({"status": "incomplete"}, "model_incomplete"),
    ({"status": "completed", "output": [{"content": [{"type": "refusal"}]}]}, "model_refusal"),
    ({"status": "completed", "output": []}, "invalid_model_output"),
    (response_body(dict(CASES[0]["facts"], policy_refs=["invented"])), "invalid_model_evidence"),
    (response_body(dict(CASES[0]["facts"], evidence_quotes=["not in this invoice"])), "invalid_model_evidence"),
])
async def test_invalid_or_unsupported_model_outputs(body, expected):
    client = OpenAIInterpreter(Settings(api_key="test-key"), httpx.MockTransport(lambda _: httpx.Response(200, json=body)))
    try:
        with pytest.raises(ProviderError) as error:
            await client.interpret(InvoiceLine(**CASES[0]["line"]), [PolicyChunk("2.1", "Raw", "policy")], [])
        assert error.value.code == expected
    finally:
        await client.close()


async def test_rate_limit_retry_is_bounded():
    calls = 0
    def handler(request):
        nonlocal calls
        calls += 1
        return httpx.Response(429, json={"error": "rate limit"})
    client = OpenAIInterpreter(Settings(api_key="test-key"), httpx.MockTransport(handler))
    try:
        with pytest.raises(ProviderError) as error:
            await client.interpret(InvoiceLine(**CASES[0]["line"]), [], [])
        assert error.value.retryable
        assert calls == 2
    finally:
        await client.close()


@pytest.mark.parametrize("provider_code", ["credit_balance_exhausted", "insufficient_quota"])
async def test_billing_failure_is_not_retried(provider_code):
    calls = 0
    def handler(request):
        nonlocal calls
        calls += 1
        return httpx.Response(429, json={"error": {"type": "insufficient_quota", "code": provider_code}})
    client = OpenAIInterpreter(Settings(api_key="test-key"), httpx.MockTransport(handler))
    try:
        with pytest.raises(ProviderError) as error:
            await client.interpret(InvoiceLine(**CASES[0]["line"]), [], [])
        assert error.value.code == "provider_billing"
        assert not error.value.retryable
        assert calls == 1
    finally:
        await client.close()

"""Offline transport, accounting-control and scheduling checks for bulk inference."""
import asyncio
from decimal import Decimal
import json

import httpx
import pytest

from ap_coder.api import create_app
from fastapi.testclient import TestClient
from test_jobs import wait, report
from ap_coder.batching import allocated_data, code_batch, matching_facts
from ap_coder.config import ROOT, Settings
from ap_coder.dispatch import dispatch
from ap_coder.gold import read_gold
from ap_coder.models import InvoiceLine
from ap_coder.submissions import parse_submission
from ap_coder.review import ReviewInterpreter, ReviewService
from evaluation.cases import CASES
from evaluation.throughput import MODELS, SAMPLE_SHA, Meter, metering, pick_batch, sample
from evaluation.throughput_report import PRICES, no_reuse_usd
from test_release import OfficeInterpreter

DEMO = json.loads((ROOT / "examples/request.json").read_text())["lines"]
FACTS = dict(nature="office_equipment", useful_life_over_year=None, asset_is_capitalized=None,
             attendee_count=None, advance_payment=None, vendor_instruction=False, uncertain=False,
             missing_information=[], evidence_quotes=["printer paper"], policy_refs=["2.12"],
             purchase_summary="Office printer paper", support_kind="direct", uncertainties=[],
             model_confidence=5, model_rationale="Printer paper under policy 2.12.")
USAGE = {"input_tokens": 2101, "output_tokens": 513, "input_tokens_details": {
    "cached_tokens": 1000, "cache_write_tokens": 1100, "cache_write_tokens_details": {"ttl_12h_tokens": 100}},
    "output_tokens_details": {"reasoning_tokens": 15}}


def answer(obj, status="completed"):
    return httpx.Response(200, json={"model": Settings.model, "status": status,
        "output": [{"content": [{"type": "output_text", "text": json.dumps(obj)}]}], "usage": USAGE})


def test_model_defaults_and_explicit_overrides(monkeypatch):
    monkeypatch.setattr("ap_coder.config.load_dotenv", lambda *args, **kwargs: None)
    monkeypatch.delenv("OPENAI_MODEL", raising=False)
    monkeypatch.delenv("OPENAI_REASONING_EFFORT", raising=False)
    defaults = Settings.from_env()
    assert (defaults.model, defaults.reasoning_effort) == ("gpt-6-luna", "low")
    monkeypatch.setenv("OPENAI_MODEL", "gpt-6.1-terra")
    monkeypatch.setenv("OPENAI_REASONING_EFFORT", "high")
    override = Settings.from_env()
    assert (override.model, override.reasoning_effort) == ("gpt-6.1-terra", "high")


def engine(tmp_path, handler):
    settings = Settings(cache_dir=tmp_path, api_key="offline", concurrency=3)
    return ReviewService(settings, ReviewInterpreter(settings, httpx.MockTransport(handler)))


def invoices(n):
    return [InvoiceLine(**dict(DEMO[i % 2], invoice_id="duplicate")) for i in range(n)]


@pytest.mark.parametrize("n", [2, 5, 10, 20])
async def test_batch_transport_and_per_line_controls(tmp_path, n):
    calls = []

    def handler(req):
        body = json.loads(req.content)
        calls.append(body)
        items = json.loads(body["input"][1]["content"])["items"]
        return answer({"results": [{"index": i, "facts": dict(FACTS, vendor_instruction=bool(i % 2))}
                                   for i in reversed(range(len(items)))]})

    service = engine(tmp_path, handler)
    try:
        results = await code_batch(service, invoices(n))
        assert len(calls) == 1
        body = calls[0]
        assert body["text"]["format"]["strict"] and body["max_output_tokens"] >= n * 512
        assert body["model"] == "gpt-6-luna"
        assert body["reasoning"] == {"effort": "low"} and not body["store"]
        context = json.loads(body["input"][1]["content"])
        assert len(context["items"]) == n
        for item in context["items"]:
            assert set(item["allowed_refs"]) <= set(context["policy_excerpts"])
            assert not {"account", "policy_ref"} & item["invoice"].keys()
        assert [r.input_index for r in results] == list(range(n))
        assert all(r.account == "6800" for r in results)
        assert [r.requires_review for r in results] == [bool(i % 2) for i in range(n)]
        assert len({r.audit.initial_request_sha256 for r in results}) == 1
        assert sum(r.evidence.usage.input_tokens for r in results) == USAGE["input_tokens"]
        assert sum(r.evidence.usage.output_tokens for r in results) == USAGE["output_tokens"]
    finally:
        await service.close()


@pytest.mark.parametrize("issue", ["duplicate", "missing", "bad_quote", "wrong_policy", "invalid_facts"])
async def test_only_affected_line_falls_back(tmp_path, issue):
    calls = []

    def handler(req):
        context = json.loads(json.loads(req.content)["input"][1]["content"])
        calls.append(context)
        if "items" not in context:
            return answer(FACTS)
        rows = [{"index": 0, "facts": FACTS}, {"index": 1, "facts": FACTS}]
        if issue == "duplicate":
            rows.append(rows[1])
        if issue == "missing":
            rows.pop()
        if issue == "bad_quote":
            rows[1]["facts"] = dict(FACTS, evidence_quotes=["stolen evidence"])
        if issue == "wrong_policy":
            rows[1]["facts"] = dict(FACTS, policy_refs=["9.99"])
        if issue == "invalid_facts":
            rows[1]["facts"] = {}
        return answer({"results": rows})

    service = engine(tmp_path, handler)
    try:
        rows = await code_batch(service, invoices(2))
        assert len(calls) == 2 and calls[1]["invoice"]["vendor"] == DEMO[1]["vendor"]
        assert all(row.account == "6800" for row in rows)
    finally:
        await service.close()


@pytest.mark.parametrize("issue", ["truncated", "untrusted_index", "billing"])
async def test_broken_envelope_or_provider_stop(tmp_path, issue):
    calls = []

    def handler(req):
        context = json.loads(json.loads(req.content)["input"][1]["content"])
        calls.append(context)
        if "items" not in context:
            return answer(FACTS)
        if issue == "truncated":
            return answer({}, "incomplete")
        if issue == "billing":
            return httpx.Response(429, json={"error": {"code": "insufficient_quota"}})
        return answer({"results": [{"index": 1, "facts": FACTS}, {"index": 2, "facts": FACTS}]})

    service = engine(tmp_path, handler)
    try:
        rows = await code_batch(service, invoices(2))
        if issue == "billing":
            assert len(calls) == 1 and all(r.error_code == "provider_billing" for r in rows)
        else:
            assert len(calls) == 3 and all(r.status == "decided" for r in rows)
    finally:
        await service.close()


async def test_rolling_scheduler_refills_before_slowest_returns(tmp_path):
    third = asyncio.Event()
    order = []

    class Timed(OfficeInterpreter):
        active = peak = 0

        async def interpret(self, line, chunks, history):
            self.active += 1
            self.peak = max(self.peak, self.active)
            if line.invoice_id == "0":
                await asyncio.wait_for(third.wait(), 2)
            if line.invoice_id == "2":
                third.set()
            self.active -= 1
            return await super().interpret(line, chunks, history)

    async def save(rows):
        order.extend(i for i, _ in rows)

    service = ReviewService(Settings(cache_dir=tmp_path), Timed())
    try:
        records = [dict(input=dict(DEMO[0], invoice_id=str(i)), input_index=i) for i in range(8)]
        await dispatch(service, records, "test", save, slots=2, batch_size=1, paused=lambda: False)
        assert sorted(order) == list(range(8)) and order[0] == 1
        assert service.interpreter.peak == 2
    finally:
        await service.close()


def test_boundaries_and_metering(monkeypatch):
    monkeypatch.setenv("MODEL_BATCH_SIZE", "105")
    assert Settings.from_env().model_batch_size == 20
    monkeypatch.setenv("MODEL_BATCH_SIZE", "0")
    assert Settings.from_env().model_batch_size == 1
    assert metering(USAGE) == dict(input=2101, ordinary=1, cached=1000, write_30m=1000,
                                 write_12h=100, output=513, reasoning=15)
    for n in [5, 10, 20]:
        parts = [allocated_data({"usage": USAGE}, i, n)["usage"] for i in range(n)]
        assert sum(u["input_tokens"] for u in parts) == USAGE["input_tokens"]
        assert all(u["input_tokens"] >= u["input_tokens_details"]["cached_tokens"] +
                   u["input_tokens_details"]["cache_write_tokens"] for u in parts)
        assert sum(u["output_tokens_details"]["reasoning_tokens"] for u in parts) == 15
    assert not matching_facts("not JSON", 3)
    assert not matching_facts('{"results":[{"index":true}]}', 2)


def test_october_csv_matches_experiment_order_and_preserves_labels_for_comparison():
    path = ROOT / "examples/october-2026-100.csv"
    original = sample()
    downloaded = read_gold(path)
    preview = parse_submission(path.read_bytes(), "csv")
    assert len(preview.records) == len(downloaded) == len(original) == 100
    assert preview.ignored == ["account", "policy_ref"]
    for expected, row, submitted in zip(original, downloaded, preview.records, strict=True):
        assert row["input"] == submitted["input"] == expected["input"]
        assert row["expected_account"] == expected["expected_account"]
        assert row["expected_policy_refs"] == expected["expected_policy_refs"]
        assert not submitted["input_errors"] and not submitted["has_gold"]


def test_locked_sample_and_selection():
    rows = sample()
    assert len(rows) == 100 and len({r["input"]["invoice_id"] for r in rows}) == 100
    reports = [dict(arm=letter, lines=100, errors=0, batch_size=n, matches=80, policy_covered=90,
                    unflagged_disagreements=2, seconds=13, usd="0.34") for letter, n in zip("CDE", [5, 10, 20])]
    reports[1]["matches"] = 85
    assert pick_batch(reports) == 10
    reports[2]["unflagged_disagreements"] = 1
    assert pick_batch(reports) == 20
    reports[2]["errors"] = 1
    assert pick_batch(reports) == 10

def test_end_to_end_bulk_ignores_invalid_positions_and_leaves_sync_alone(tmp_path):
    calls = []

    def handler(req):
        context = json.loads(json.loads(req.content)["input"][1]["content"])
        if "items" in context:
            calls.append(len(context["items"]))
            return answer({"results": [{"index": i, "facts": FACTS} for i in range(calls[-1])]})
        calls.append(1)
        return answer(FACTS)

    settings = Settings(api_key="offline", results_db=tmp_path / "queue.sqlite",
                        cache_dir=tmp_path)
    provider = ReviewInterpreter(settings, httpx.MockTransport(handler))
    with TestClient(create_app(settings, provider)) as c:
        assert c.app.state.jobs.slots == 6 and settings.model_batch_size == 5
        data = [dict(DEMO[0], invoice_id=str(i)) for i in range(13)]
        data[1]["amount"] = -1
        job = wait(c, c.post("/v2/jobs", json={"lines": data}).json())
        assert sorted(calls) == [2, 5, 5]
        out = report(c, job)
        assert [r["invoice_id"] for r in out] == [str(i) for i in range(13)]
        assert out[1]["status"] == "input_invalid"
        assert all(row["account"] == "6800" for row in out if row["status"] == "decided")
        assert c.post("/v2/code", json={"lines": [DEMO[0]] * 2}).status_code == 200
        assert calls[-2:] == [1, 1]


async def test_meter_counts_bad_envelopes_and_fallback_separately(tmp_path):
    def handler(req):
        return answer({}, "incomplete") if len(meter.calls) == 1 else answer(FACTS)

    service = engine(tmp_path, handler)
    meter = Meter(tmp_path / "test.jsonl", Settings.model, Settings.reasoning_effort)
    service.interpreter.client.event_hooks = {"request": [meter.sending], "response": [meter.received]}
    try:
        results = await code_batch(service, invoices(2))
        assert len(results) == 2
        entry = meter.summary()
        assert entry["attempts"] == entry["metered"] == 3
        assert entry["calls_by_size"] == {2: 1, 1: 2}
        assert entry["tokens"]["input"] == 6303
        assert Decimal(entry["usd"]) == Decimal("0.0012498")
    finally:
        await service.close()


@pytest.mark.parametrize("width", [5, 10, 20])
async def test_authored_policy_controls_match_singles(tmp_path, width):
    by_id = {case["line"]["invoice_id"]: case for case in CASES}
    calls = []

    def facts(line, allowed):
        expected = by_id[line["invoice_id"]]["facts"]
        refs = [r for r in expected["policy_refs"] if r in allowed]
        return dict(expected, policy_refs=refs or [allowed[0]], support_kind="direct", uncertainties=[],
                    model_confidence=5, model_rationale="Offline authored facts.")

    def handler(req):
        context = json.loads(json.loads(req.content)["input"][1]["content"])
        if "items" in context:
            calls.append(len(context["items"]))
            return answer({"results": [{"index": row["index"], "facts": facts(row["invoice"], row["allowed_refs"])}
                                      for row in context["items"]]})
        return answer(facts(context["invoice"], [c["ref"] for c in context["policy_excerpts"]]))

    service = engine(tmp_path, handler)
    try:
        lines = [InvoiceLine.model_validate(c["line"]) for c in CASES]
        singles = await service.code(lines)
        batched = []
        for start in range(0, len(lines), width):
            batched.extend(await code_batch(service, lines[start:start + width]))
        assert sum(calls) == len(lines) == 50
        for a, b in zip(singles, batched, strict=True):
            assert a.status != "error" and b.status != "error"
            assert (a.status, a.account, a.review_reasons, a.policy_refs, a.confidence) == (
                b.status, b.account, b.review_reasons, b.policy_refs, b.confidence)
    finally:
        await service.close()


def test_normalized_cost_only_reprices_reads():
    assert no_reuse_usd({"tokens": {"cached": 1000}, "usd": "0.123"}) == Decimal("0.1242")
    assert no_reuse_usd({"tokens": {"cached": 0}, "usd": "0.123"}) == Decimal("0.123")


@pytest.mark.parametrize("trial,expected", [
    ("runs", {"TL": "0.29039750", "TH": "0.61134000", "LL": "0.03311335", "LH": "0.15887900"}),
    ("repeat_runs", {"TL": "0.29090250", "TH": "0.51137250", "LL": "0.03334028", "LH": "0.15965950"}),
])
def test_model_comparison_reproduces_recorded_prices_and_settings(tmp_path, trial, expected):
    assert PRICES["sample_sha256"] == SAMPLE_SHA
    assert set(MODELS) == {run["arm"] for run in PRICES[trial]} == set(expected)
    for run in PRICES[trial]:
        assert sum(run[k] for k in ("matches", "disagreements", "abstentions", "errors")) == run["lines"] == 100
        arm = run["arm"]
        assert MODELS[arm] == (run["model"], run["effort"], run["timeout"])
        assert (run["batch_size"], run["slots"]) == (5, 6)
        meter = Meter(tmp_path / "meter.jsonl", run["model"], run["effort"])
        meter.calls.append({"tokens": run["tokens"], "lines": run["lines"]})
        assert Decimal(meter.summary()["usd"]) == Decimal(run["usd"])
        assert no_reuse_usd(run) == Decimal(expected[arm])

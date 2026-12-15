"""First-pass diagnostic fields, request parity, persisted evidence and accounting independence."""
import csv
from dataclasses import replace
from datetime import date
import io
import json

import httpx
import pytest
from pydantic import ValidationError

from ap_coder.catalog import ROOT
from ap_coder.config import Settings
from ap_coder.gold import invoice_from_record, record_from_row
from ap_coder.materiality import ReviewFacts
from ap_coder.results import ResultsStore
from ap_coder.contract import DiagnosticFacts, ReviewDecision
from ap_coder.review import ReviewInterpreter, ReviewService


def sample():
    return record_from_row(dict(invoice_id="DIAGNOSTIC", invoice_date="2026-10-10",
        vendor="Supplier", description="Office laptop", quantity="1", unit_price="800",
        amount="800", account="6800", policy_ref="2.12", service_start="", service_end=""))


def data(**changes):
    response = dict(nature="office_equipment", useful_life_over_year=None,
        asset_is_capitalized=None, attendee_count=None, advance_payment=None,
        vendor_instruction=False, uncertain=False, missing_information=[],
        evidence_quotes=["Office laptop"], policy_refs=["2.12"], purchase_summary="Office laptop",
        support_kind="direct", uncertainties=[], model_confidence=5,
        model_rationale="The item is office IT equipment covered by section 2.12.")
    return {**response, **changes}


@pytest.mark.parametrize("changes", [
    {"model_confidence": value} for value in [0, 6, True, 2.5, "4", None]
] + [{"model_rationale": "   "}, {"model_rationale": "x" * 501}])
def test_diagnostics_require_valid_text_and_ordinal_scores(changes):
    with pytest.raises(ValidationError):
        DiagnosticFacts(**data(**changes))


def test_new_provider_contract_requires_both_diagnostics():
    schema = ReviewInterpreter.facts_type.model_json_schema()
    assert {"model_rationale", "model_confidence"} <= set(schema["required"])
    assert set(schema["required"]) == set(schema["properties"])
    legacy = {k: v for k, v in data().items() if not k.startswith("model_")}
    assert ReviewFacts.model_validate(legacy).nature == "office_equipment"
    with pytest.raises(ValidationError):
        DiagnosticFacts.model_validate(legacy)


async def test_paired_prompts_and_ledger_preserve_diagnostics_without_altering_decisions(tmp_path):
    captures = []
    def handler(request):
        payload = json.loads(request.content)
        captures.append(payload)
        prompt = json.loads(payload["input"][1]["content"])
        assert not {"account", "policy_ref"} & prompt["invoice"].keys()
        response = data(model_confidence=1 if len(captures) == 1 else 5)
        return httpx.Response(200, json={"status": "completed", "model": "test-model",
            "service_tier": "default", "output": [{"content": [{"type": "output_text",
            "text": json.dumps(response)}]}], "usage": {"input_tokens": 600,
            "input_tokens_details": {"cached_tokens": 300, "cache_write_tokens": 100,
                "cache_write_tokens_details": {"ttl_12h_tokens": 0, "ttl_30m_tokens": 100}},
            "output_tokens": 150, "output_tokens_details": {"reasoning_tokens": 25}}})

    store = ResultsStore(tmp_path / "results.sqlite")
    settings = Settings(data_dir=ROOT, cache_dir=tmp_path, api_key="test")
    decisions = []
    for effort in ("low", "medium"):
        cfg = replace(settings, reasoning_effort=effort)
        provider = ReviewInterpreter(cfg, httpx.MockTransport(handler))
        service = ReviewService(cfg, provider, history_before=date(2026, 10, 1))
        try:
            decision = await service.code_line(invoice_from_record(sample()))
        finally:
            await service.close()
        assert isinstance(decision, ReviewDecision)
        decisions.append(decision)
        run = store.create_run([sample()], {})
        store.save_result(run, 0, decision)
        record = store.rows(run)[0]["result"]
        assert ReviewDecision.model_validate(record).audit.initial_facts.model_confidence == (1 if effort == "low" else 5)
        exported = next(csv.DictReader(io.StringIO("".join(store.csv_chunks(run)))))
        assert exported["model_confidence"] == ("1" if effort == "low" else "5")
        assert exported["model_rationale"] == data()["model_rationale"]
        assert exported["confidence_level"] == "5" and exported["predicted_account"] == "6800"
        assert exported["initial_cache_write_tokens"] == "100"
        assert exported["initial_reasoning_tokens"] == "25" and exported["cached_input_tokens"] == "300"
        assert exported["output_tokens"] == "150" and exported["input_tokens"] == "600"
    assert all(p["model"] == "gpt-6-luna" for p in captures)
    assert [p.pop("reasoning") for p in captures] == [{"effort": "low"}, {"effort": "medium"}]
    assert captures[0] == captures[1]
    assert decisions[0].audit.initial_request_sha256 == decisions[1].audit.initial_request_sha256
    assert decisions[0].model_dump(exclude={"audit"}) == decisions[1].model_dump(exclude={"audit"})
    legacy = decisions[0].model_dump()
    legacy["audit"]["pipeline_version"] = "policy-coverage-2"
    for key in ("model_rationale", "model_confidence"):
        del legacy["audit"]["initial_facts"][key]
    assert type(ReviewDecision.model_validate(legacy).audit.initial_facts) is ReviewFacts

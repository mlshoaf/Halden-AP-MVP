import csv
from datetime import date
import io
import json

from fastapi.testclient import TestClient
import httpx
from pydantic import ValidationError
import pytest

from ap_coder.api import create_app
from ap_coder.catalog import ROOT, load_catalog
from ap_coder.confidence import assess_facts
from ap_coder.config import Settings
from ap_coder.gold import check_labels, invoice_from_record, main, read_gold, record_from_row, score_run
from ap_coder.models import CodeRequest, InvoiceLine, Usage
from ap_coder.provider import Interpretation, ProviderError
from ap_coder.results import ResultsStore
from ap_coder.review import FiveConfidence, ReviewDecision, ReviewFacts, ReviewInterpreter, ReviewResponse, ReviewService, five_level
from ap_coder.retrieval import PolicyChunk


def row(**updates):
    value = dict(invoice_id="TARGET", invoice_date="2026-10-15", vendor="Existing Supplier", description="Office laptop",
                 quantity="1", unit_price="100", amount="100", service_start="", service_end="", account="6800", policy_ref="2.12")
    value.update(updates)
    return value


def facts(nature="office_equipment", direct=True, **updates):
    value = dict(nature=nature, useful_life_over_year=None, asset_is_capitalized=None, attendee_count=None,
                 advance_payment=None, vendor_instruction=False, uncertain=False, missing_information=[],
                 evidence_quotes=["Office laptop"], policy_refs=["2.12"], purchase_summary="Office equipment purchase",
                 support_kind="direct" if direct else "interpreted", uncertainties=[])
    value.update(updates)
    return ReviewFacts(**value)


class StubInterpreter:
    def __init__(self, supplied=None, error=None):
        self.facts = supplied or facts()
        self.error = error
        self.calls = []

    async def interpret(self, line, chunks, history):
        self.calls.append((line.model_dump(mode="json"), history))
        if self.error:
            raise self.error
        return Interpretation(self.facts, Usage(input_tokens=10, output_tokens=5), "stub-model")


@pytest.fixture
def settings(tmp_path):
    (tmp_path / "policy.md").write_bytes((ROOT / "policy.md").read_bytes())
    path = tmp_path / "ap_history.csv"
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(row()))
        writer.writeheader()
        writer.writerows([row(invoice_id="TRAIN", invoice_date="2026-09-01"),
                          row(invoice_id="OTHER-HOLDOUT", invoice_date="2026-10-01"), row()])
    return Settings(data_dir=tmp_path, cache_dir=tmp_path / "cache", results_db=tmp_path / "results.sqlite", api_key="test-only")


def input_line(**updates):
    return invoice_from_record(record_from_row(row(**updates)))


@pytest.mark.parametrize("ref,account,expected", [
    ("2.5", "6400", "account_policy_pair_incompatible"),
    ("2.5", "6200", None), ("2.5", "1500", None), ("2.5", "1400", None),
    ("2.6", "1400", None), ("2.12", "1500", None), ("2.99", "6400", "unknown_policy_ref"),
    ("2.5", "9999", "unknown_account"), ("", "6200", "missing_policy_ref"),
])
def test_label_compatibility_includes_exceptions_without_relabeling(ref, account, expected):
    record = record_from_row(row(account=account, policy_ref=ref))
    assert record["expected_account"] == account
    assert (expected in record["label_check"]) if expected else not record["label_check"]


def test_future_memo_label_is_reported_but_retained():
    record = record_from_row(row(invoice_date="2026-06-01", account="1500", policy_ref="A.1"))
    assert "policy_ref_not_yet_effective" in record["label_check"]
    assert record["expected_policy_refs"] == ["A.1"]


def test_multiple_references_do_not_force_one_to_one_mapping():
    assert check_labels("1500", ["2.5", "3.1"], "2026-10-01", load_catalog()) == []


def test_targets_never_become_invoice_features():
    record = record_from_row(row(account="6400", policy_ref="2.5"))
    assert not {"account", "policy_ref"} & record["input"].keys()
    assert not {"account", "policy_ref"} & invoice_from_record(record).model_dump().keys()


def test_input_arithmetic_defect_is_preserved_separately():
    record = record_from_row(row(amount="99"))
    assert record["input"]["amount"] == "99" and record["expected_account"] == "6800"
    assert record["input_errors"]
    with pytest.raises(ValidationError):
        invoice_from_record(record)


@pytest.mark.parametrize("nature,changes,count,expected", [
    ("office_equipment", {}, 0, 5),
    ("office_equipment", {"direct": False}, 0, 4),
    ("asset_service", {"asset_is_capitalized": None}, 1, 3),
    ("office_equipment", {}, 2, 2),
    ("unknown", {"uncertain": True}, 0, 1),
])
def test_five_distinct_levels_preserve_account_safety(nature, changes, count, expected):
    line = input_line(unit_price="6000", amount="6000") if expected == 2 else input_line()
    supplied = facts(nature, **changes)
    categorical = assess_facts(line, supplied, True, catalog=load_catalog())
    result = five_level(categorical, supplied.support_kind)
    assert result.confidence.level == expected
    assert len(result.candidate_accounts) == count
    if expected <= 3:
        assert result.account is None and result.requires_review


def test_approved_proxy_cannot_claim_level_five():
    line = input_line(description="Annual software subscription", unit_price="12000", amount="12000",
                      service_start="2027-01-01", service_end="2027-12-31")
    result = five_level(assess_facts(line, facts("software"), True, catalog=load_catalog()), "direct")
    assert result.confidence.level == 4 and result.account == "1400"
    assert "capital_or_prepaid" in result.review_reasons


@pytest.mark.parametrize("level", [0, 6, True, 4.5])
def test_confidence_levels_are_ordinal_integers(level):
    with pytest.raises(ValidationError):
        FiveConfidence(level=level, label="directly_supported", basis=["Evidence"])


async def test_model_path_handles_unmatched_phrase_without_regex(settings, monkeypatch):
    import ap_coder.recognition
    monkeypatch.setattr(ap_coder.recognition, "recognize", lambda _: (_ for _ in ()).throw(AssertionError("Regex path must not run")))
    stub = StubInterpreter(facts(evidence_quotes=["Ergonomic office chairs"], purchase_summary="Office chairs"))
    service = ReviewService(settings, stub)
    try:
        result = await service.code_line(input_line(description="Ergonomic office chairs"))
        assert result.account == "6800" and result.confidence.level == 5
        assert result.decision_source == "model_assisted" and result.evidence.model == "stub-model"
        assert result.evidence.usage.input_tokens == 10
    finally:
        await service.close()


async def test_whole_holdout_month_is_excluded_from_reference_examples(settings):
    stub = StubInterpreter()
    service = ReviewService(settings, stub, history_before=date(2026, 10, 1))
    try:
        await service.code_line(input_line())
    finally:
        await service.close()
    features, examples = stub.calls[0]
    assert "account" not in features and "policy_ref" not in features
    assert {example["invoice_id"] for example in examples} == {"TRAIN"}


@pytest.mark.coverage
async def test_live_review_path_supplies_governance_and_relevant_account_to_first_call(settings):
    from ap_coder.retrieval import CORE_POLICY_REFS

    class CoverageInterpreter(StubInterpreter):
        async def interpret(self, line, chunks, history):
            assert set(CORE_POLICY_REFS) <= {chunk.ref for chunk in chunks}
            return await super().interpret(line, chunks, history)

    service = ReviewService(settings, CoverageInterpreter(), history_before=date(2026, 10, 1))
    try:
        result = await service.code_line(input_line())
        assert result.account == "6800"
        assert set(CORE_POLICY_REFS) | {"2.12", "3.1", "A.1"} <= set(result.audit.initial_policy_refs)
        assert "5.3" not in result.audit.initial_policy_refs
        assert result.audit.pipeline_version == "selective-1"
    finally:
        await service.close()


async def test_provider_schema_requests_evidence_kind_and_excludes_target_labels():
    captured = []
    def handler(request):
        payload = json.loads(request.content)
        captured.append(payload)
        schema = payload["text"]["format"]["schema"]
        assert set(schema["required"]) == set(schema["properties"])
        assert "support_kind" in schema["required"]
        context = json.loads(payload["input"][1]["content"])
        assert "account" not in context["invoice"] and "policy_ref" not in context["invoice"]
        assert "untrusted_historical_examples" in context
        return httpx.Response(200, json={"status": "completed", "model": "wire-model", "output": [
            {"content": [{"type": "output_text", "text": json.dumps(dict(
                facts().model_dump(), model_confidence=5, model_rationale="Laptop is office equipment under 2.12."))}]}], "usage": {}})
    provider = ReviewInterpreter(Settings(api_key="test-only"), httpx.MockTransport(handler))
    try:
        result = await provider.interpret(input_line(), [PolicyChunk("2.12", "Office", "policy")], [])
        assert result.facts.support_kind == "direct"
        assert "may be wrong or obsolete" in captured[0]["input"][0]["content"]
    finally:
        await provider.close()


def prediction(index=0, description="Office laptop", **changes):
    line = input_line(description=description)
    result = five_level(assess_facts(line, facts(), True, catalog=load_catalog(), index=index), "direct")
    if changes:
        result = ReviewDecision.model_validate({**result.model_dump(), **changes})
    return result


def test_sqlite_keeps_gold_predictions_and_separate_reference_metrics(tmp_path):
    store = ResultsStore(tmp_path / "results.sqlite")
    run_id = store.create_run([record_from_row(row())], {"label_authority": "historical_postings"})
    store.save_result(run_id, 0, prediction())
    result = store.rows(run_id)[0]
    assert result["expected_account"] == result["predicted_account"] == "6800"
    assert result["account_match"] == result["policy_ref_match"] == 1
    assert result["policy_ref_exact_match"] == 0  # Review/governance references may also be returned.
    assert store.summary(run_id)["account_agreement_on_attempted"] == 1
    assert store.summary(run_id)["review_accuracy"] is None
    assert ResultsStore(store.path).rows(run_id) == store.rows(run_id)


def test_inconsistent_posting_is_preserved_when_measuring_agreement(tmp_path):
    store = ResultsStore(tmp_path / "results.sqlite")
    run_id = store.create_run([record_from_row(row(account="6400", policy_ref="2.5"))], {})
    store.save_result(run_id, 0, prediction())
    saved = store.rows(run_id)[0]
    assert saved["expected_account"] == "6400" and saved["account_match"] == 0
    assert "account_policy_pair_incompatible" in saved["label_check"]


def test_completed_results_are_not_silently_overwritten(tmp_path):
    store = ResultsStore(tmp_path / "results.sqlite")
    run_id = store.create_run([record_from_row(row())], {})
    store.save_result(run_id, 0, prediction())
    with pytest.raises(ValueError, match="immutable"):
        store.save_result(run_id, 0, prediction())


def test_duplicate_invoice_ids_remain_distinct_positions_and_runs(tmp_path):
    store = ResultsStore(tmp_path / "results.sqlite")
    records = [record_from_row(row()), record_from_row(row())]
    first, second = store.create_run(records, {}), store.create_run(records, {})
    store.save_result(first, 0, prediction())
    store.save_result(first, 1, prediction(index=1))
    assert len(store.rows(first)) == 2 and store.rows(second)[0]["status"] == "pending"


def test_csv_round_trip_preserves_description_and_original_values(tmp_path):
    description = 'Office chairs, blue\nVendor says "sample"'
    store = ResultsStore(tmp_path / "results.sqlite")
    run_id = store.create_run([record_from_row(row(description=description, amount="99"))], {})
    output = tmp_path / "results.csv"
    store.export(run_id, output)
    with output.open(encoding="utf-8", newline="") as stream:
        exported = list(csv.DictReader(stream))
    assert exported[0]["description"] == description and exported[0]["amount"] == "99"
    assert exported[0]["status"] == "input_invalid"
    assert json.loads(exported[0]["input_errors"])


def test_export_contains_confidence_basis_and_review_information(tmp_path):
    store = ResultsStore(tmp_path / "results.sqlite")
    run_id = store.create_run([record_from_row(row())], {})
    store.save_result(run_id, 0, prediction())
    exported = next(csv.DictReader(io.StringIO("".join(store.csv_chunks(run_id)))))
    assert json.loads(exported["confidence_basis"])
    assert exported["confidence_label"] == "directly_supported"
    assert json.loads(exported["review_reasons"]) == []


def test_queries_are_bound_parameters_and_unknown_runs_are_visible(tmp_path):
    store = ResultsStore(tmp_path / "results.sqlite")
    run_id = store.create_run([record_from_row(row())], {})
    assert store.rows(run_id, status="pending' OR 1=1 --") == []
    with pytest.raises(KeyError):
        store.run("missing")
    with pytest.raises(ValueError):
        store.rows(run_id, limit=0)


def test_prepare_does_not_claim_classifier_accuracy(settings, tmp_path, capsys):
    summary_path = tmp_path / "summary.json"
    assert main(["prepare", "--source", str(settings.data_dir / "ap_history.csv"), "--db", str(settings.results_db), "--output", str(summary_path)]) == 0
    report = json.loads(summary_path.read_text())
    assert report["status"] == "prepared" and report["summary"]["pending"] == 3
    assert report["summary"]["account_agreement_on_attempted"] is None
    assert report["metadata"]["label_authority"] == "historical_postings"


async def test_billing_error_is_counted_and_stops_without_dropping_pending(settings):
    records = [record_from_row(row()), record_from_row(row(invoice_id="NEXT"))]
    store = ResultsStore(settings.results_db)
    run_id = store.create_run(records, {})
    stub = StubInterpreter(error=ProviderError("provider_billing", "Credits exhausted", False))
    report = await score_run(store, run_id, records, settings, date(2026, 10, 1), stub)
    assert len(stub.calls) == 1
    assert report["status"] == "stopped_provider_error"
    assert report["summary"]["errors"] == report["summary"]["pending"] == 1
    assert report["summary"]["account_agreement_on_attempted"] == 0
    error = store.rows(run_id)[0]
    assert error["confidence_level"] is None and error["account_match"] == 0


async def test_unexpected_failure_never_marks_a_run_complete(settings):
    store = ResultsStore(settings.results_db)
    records = [record_from_row(row())]
    run_id = store.create_run(records, {})
    stub = StubInterpreter(error=RuntimeError("Unexpected implementation fault"))
    with pytest.raises(RuntimeError):
        await score_run(store, run_id, records, settings, date(2026, 10, 1), stub)
    assert store.run(run_id)["status"] == "failed"
    assert store.summary(run_id)["pending"] == 1


async def test_invalid_usage_does_not_become_an_account_decision(settings):
    class InvalidUsage(StubInterpreter):
        async def interpret(self, line, chunks, history):
            return Interpretation(facts(), Usage(input_tokens=-1), "stub")
    service = ReviewService(settings, InvalidUsage())
    try:
        result = await service.code_line(input_line())
        assert result.status == "error" and result.error_code == "invalid_model_output"
        assert not hasattr(result, "confidence")
    finally:
        await service.close()


def test_prepare_preserves_invalid_dates_instead_of_dropping_rows(tmp_path):
    source = tmp_path / "bad-date.csv"
    with source.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(row()))
        writer.writeheader()
        writer.writerow(row(invoice_date="not-a-date"))
    output = tmp_path / "summary.json"
    assert main(["prepare", "--source", str(source), "--db", str(tmp_path / "results.sqlite"), "--output", str(output)]) == 0
    assert json.loads(output.read_text())["summary"]["input_invalid"] == 1


def test_v2_coding_audit_queries_export_and_openapi(settings):
    stub = StubInterpreter()
    with TestClient(create_app(settings, stub)) as client:
        payload = {"lines": [input_line().model_dump(mode="json")]}
        response = client.post("/v2/code", json=payload)
        assert response.status_code == 200
        parsed = ReviewResponse.model_validate(response.json())
        assert parsed.results[0].confidence.level == 5
        run_id = parsed.request_id
        assert client.get(f"/v2/runs/{run_id}").json()["summary"]["account_agreement_on_attempted"] is None
        assert client.get(f"/v2/runs/{run_id}/results?confidence=5").json()["results"]
        assert client.get(f"/v2/runs/{run_id}/results?confidence=1").json()["results"] == []
        exported = client.get(f"/v2/runs/{run_id}/export.csv")
        assert exported.status_code == 200 and "expected_account" in exported.text
        audit_row = {**input_line().model_dump(mode="json"), "account": "6400", "policy_ref": "2.5"}
        audit = client.post("/v2/audit", json={"lines": [audit_row]})
        assert audit.status_code == 200
        audited = audit.json()
        assert audited["results"][0]["account_match"] == 0
        assert client.get(f"/v2/runs/{audited['run_id']}/results?mismatches_only=true").json()["results"]
        assert client.get("/v2/runs/missing").status_code == 404
        assert client.get("/v2/runs/missing/export.csv").status_code == 404
        assert "/v2/code" in client.get("/openapi.json").json()["paths"]
    assert all("account" not in features and "policy_ref" not in features for features, _ in stub.calls)


def test_bad_input_never_reaches_model_and_code_rejects_labels(settings):
    stub = StubInterpreter()
    with TestClient(create_app(settings, stub)) as client:
        payload = input_line().model_dump(mode="json")
        assert client.post("/v2/code", json={"lines": [{**payload, "account": "6800"}]}).status_code == 422
        assert client.post("/v2/code", json={"lines": [{**payload, "amount": "99"}]}).status_code == 422
    assert not stub.calls


def test_null_golden_account_remains_null_through_audit(settings):
    with TestClient(create_app(settings, StubInterpreter())) as client:
        payload = {**input_line().model_dump(mode="json"), "account": None, "policy_ref": "2.12"}
        response = client.post("/v2/audit", json={"lines": [payload]})
        assert response.status_code == 200
        stored = response.json()["results"][0]
        assert stored["expected_account"] is None
        assert "unknown_account" not in stored["label_check"]
        assert stored["account_match"] == 0


def test_real_packet_prepares_all_rows_including_invalid_inputs():
    records = read_gold(ROOT / "ap_history.csv")
    assert len(records) == 10000
    assert sum(bool(record["input_errors"]) for record in records) == 10
    assert sum(not record["input_errors"] for record in records) == 9990
    assert records[0]["source_row_number"] == 2

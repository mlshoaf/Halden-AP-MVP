"""Release checks for a clean checkout, selective retrieval and the documented quick start."""
from datetime import date
import json

from fastapi.testclient import TestClient
import pytest

from ap_coder.api import create_app
from ap_coder.config import ROOT, Settings
from ap_coder.models import InvoiceLine, TokenUsage
from ap_coder.provider import Interpretation
from ap_coder.retrieval import CONTEXT_CHAR_LIMIT, PolicyStore
from ap_coder.contract import DiagnosticFacts, ReviewResponse
from ap_coder.smoke import check
from evaluation.cases import CASES


@pytest.fixture(scope="module")
def policy():
    store = PolicyStore(ROOT / "policy.md")
    yield store
    store.close()


@pytest.mark.parametrize("case", CASES, ids=lambda case: case["name"])
def test_retrieves_required_model_evidence_for_authored_cases(case, policy):
    chunks = policy.retrieve(InvoiceLine(**case["line"]))
    refs = {chunk.ref for chunk in chunks}
    # Section 6 approval checks are evaluated separately in rules.py.
    assert {r for r in case["expected"]["required_refs"] if not r.startswith("6.")} <= refs
    assert len(refs) < len(policy.chunks) / 2
    assert sum(len(c.text) for c in chunks) <= CONTEXT_CHAR_LIMIT


def test_policy_varies_by_purchase_and_never_promotes_untrusted_history(policy):
    line = InvoiceLine(**CASES[0]["line"])
    raw = {c.ref for c in policy.retrieve(line)}
    dinner = {c.ref for c in policy.retrieve(line.model_copy(update={"description": "Client dinner for two"}))}
    assert "2.1" in raw and "5.3" not in raw and "5.3" in dinner
    earlier = line.model_copy(update={"invoice_date": date(2026, 5, 31)})
    chunks = policy.retrieve(earlier, history=[{"policy_ref": "A.1 A.2 8.9", "account": "6400"}])
    assert not {"A.1", "A.2", "8.9"}.intersection(c.ref for c in chunks)


class OfficeInterpreter:
    def __init__(self):
        self.calls = 0

    async def interpret(self, invoice, chunks, history):
        self.calls += 1
        assert "2.12" in {c.ref for c in chunks}
        assert len(history) <= 3 and all(r["invoice_date"] < str(invoice.invoice_date) for r in history)
        facts = DiagnosticFacts(nature="office_equipment", useful_life_over_year=None,
            asset_is_capitalized=None, attendee_count=None, advance_payment=None,
            vendor_instruction="Vendor note" in invoice.description, uncertain=False,
            missing_information=[], evidence_quotes=["printer paper"], policy_refs=["2.12"],
            purchase_summary="Office printer paper", support_kind="direct", uncertainties=[],
            model_confidence=5, model_rationale="Office supplies under section 2.12.")
        return Interpretation(facts, TokenUsage(), "offline-test")


def test_home_navigation_docs_and_keyless_health(tmp_path):
    settings = Settings(cache_dir=tmp_path, results_db=tmp_path / "workspace.sqlite")
    with TestClient(create_app(settings)) as client:
        home = client.get("/", follow_redirects=False)
        assert home.status_code == 200
        for path, title in (("/docs", "API Direct"), ("/upload", "CSV Upload"), ("/status", "System Health")):
            assert f'href="{path}"' in home.text and title in home.text
            assert client.get(path).headers["content-type"].startswith("text/html")
        for asset in ("service.css", "service.js"):
            assert client.get("/assets/" + asset).status_code == 200
        assert '"defaultModelsExpandDepth": 1' in client.get("/docs").text
        schema = client.get("/openapi.json").json()
        assert {"CodeRequest", "ReviewResponse"} <= set(schema["components"]["schemas"])
        assert not {"/", "/status", "/upload"} & set(schema["paths"])
        assert 'href="/health"' in client.get("/status").text
        health = client.get("/health").json()
        assert health["status"] == "configuration_required" and health["model_configured"] is False
        assert health["model"] == settings.model == "gpt-6-luna"
        assert health["reasoning_effort"] == settings.reasoning_effort == "low"
        assert health["policy_version"] == "7" and "api_key" not in health


def test_quick_start_and_export_against_local_substitute(tmp_path):
    settings = Settings(cache_dir=tmp_path, results_db=tmp_path / "smoke.sqlite")
    stub = OfficeInterpreter()
    with TestClient(create_app(settings, stub)) as client:
        assert client.get("/health").json()["status"] == "ready"
        schema = client.get("/openapi.json").json()
        route = schema["paths"]["/v2/code"]["post"]
        examples = route["requestBody"]["content"]["application/json"]["examples"]
        assert examples["batch"]["value"] == json.loads((ROOT / "examples/request.json").read_text())
        assert len(examples["single"]["value"]["lines"]) == 1
        check(client)
        assert stub.calls == 0
        check(client, live=True)
        assert stub.calls == 2


def test_missing_key_cannot_be_mistaken_for_a_classification(tmp_path):
    settings = Settings(cache_dir=tmp_path, results_db=tmp_path / "keyless.sqlite")
    with TestClient(create_app(settings)) as client:
        check(client)
        with pytest.raises(ValueError, match="OPENAI_API_KEY"):
            check(client, live=True)
        payload = json.loads((ROOT / "examples/request.json").read_text())
        response = client.post("/v2/code", json=payload)
        body = ReviewResponse.model_validate(response.json())
        assert len(body.results) == 2
        assert all(r.status == "error" and r.requires_review and r.error_code == "missing_api_key"
                   for r in body.results)
        meta = client.get(f"/v2/runs/{body.request_id}").json()["metadata"]
        assert meta["label_authority"] == "unlabeled"


def test_one_interpretation_per_line_and_no_obsolete_audit_columns(tmp_path, monkeypatch):
    # A leftover setting from an older checkout must never cause extra inference.
    monkeypatch.setenv("AP_VERIFICATION_MODE", "two_pass")
    monkeypatch.setenv("AP_RESULTS_DB", str(tmp_path / "single.sqlite"))
    monkeypatch.setenv("AP_CACHE_DIR", str(tmp_path))
    settings = Settings.from_env()
    stub = OfficeInterpreter()
    with TestClient(create_app(settings, stub)) as client:
        payload = json.loads((ROOT / "examples/request.json").read_text())
        response = client.post("/v2/code", json=payload).json()
        assert response["contract_version"] == "0.5"
        assert len(response["results"]) == stub.calls == 2
        for row in response["results"]:
            assert row["status"] == "decided"
            assert row["audit"]["initial_facts"]["model_confidence"] == 5
            assert "initial_decision" not in row["audit"]
            assert not any(key.startswith("verification") for key in row["audit"])
        run_id = response["request_id"]
        header = client.get(f"/v2/runs/{run_id}/export.csv").text.splitlines()[0].split(",")
        assert "model_rationale" in header and "confidence_level" in header
        assert "initial_account" not in header and "pipeline_mode" not in header
        assert not any(key.startswith("verification") for key in header)
        assert stub.calls == 2

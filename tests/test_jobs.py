"""End-to-end job tests. No keys, real invoices or live provider calls required."""
import asyncio
import csv
from dataclasses import replace
from datetime import date
from io import StringIO
import json
import time

from fastapi.testclient import TestClient
import pytest

from ap_coder.api import create_app
from ap_coder.config import ROOT, Settings
from ap_coder.provider import ProviderError
from ap_coder.submissions import MAX_LINES
from test_release import OfficeInterpreter

CSV = {"Content-Type": "text/csv; charset=utf-8"}
EXAMPLE = json.loads((ROOT / "examples/request.json").read_text())
DEMO = EXAMPLE["lines"][0]
SAMPLE = (ROOT / "ap_coder/web/sample-invoices.csv").read_bytes()


@pytest.fixture
def config(tmp_path):
    return Settings(results_db=tmp_path / "bulk.sqlite", cache_dir=tmp_path, concurrency=3, model_batch_size=1)


@pytest.fixture
def client(config):
    with TestClient(create_app(config, OfficeInterpreter())) as c:
        yield c


def wait(client, job, until="complete"):
    end = time.monotonic() + 20
    while time.monotonic() < end:
        job = client.get(job["status_url"]).json()
        if job["status"] == until:
            return job
        time.sleep(.02)
    pytest.fail(str(job))


def report(client, job):
    response = client.get(job["download_url"])
    assert response.status_code == 200
    assert "attachment" in response.headers["content-disposition"]
    return list(csv.DictReader(StringIO(response.text)))


def test_static_page_and_schema(client):
    html = client.get("/upload").text
    assert "Invoice coding" in html and "<progress" in html
    assert 'id="drop"' in html and 'href="/docs"' in html
    assert 'id="outcomes"' in html and 'id="total"' in html
    for path in ("style.css", "upload.js", "sample-invoices.csv"):
        assert client.get("/assets/" + path).status_code == 200
    schema = client.get("/openapi.json").json()
    body = schema["paths"]["/v2/jobs"]["post"]["requestBody"]["content"]
    assert set(body) == {"application/json", "text/csv"}
    assert body["application/json"]["schema"]["properties"]["lines"]["maxItems"] == MAX_LINES
    assert "InvoiceLine" in schema["components"]["schemas"]
    for path in ("/v2/code", "/v2/jobs"):
        route = schema["paths"][path]["post"]
        tag = route["tags"][0].replace(" ", "%20")
        assert f'/docs#/{tag}/{route["operationId"]}' in html


def test_keyless_preview_does_not_create_a_job(config):
    with TestClient(create_app(config)) as c:
        reply = c.post("/v2/jobs/preview", headers=CSV, content=b"\xef\xbb\xbf" + SAMPLE).json()
        assert reply["total"] == reply["valid"] == 2 and reply["invalid"] == 0
        assert c.post("/v2/jobs", json=EXAMPLE).status_code == 503
        assert not c.get("/v2/jobs").json()


def test_csv_mixed_inputs_labels_and_formula_safety(client):
    rows = SAMPLE.decode().splitlines()
    text = "\r\n".join([rows[0] + ",account,policy_ref", rows[1] + ",6400,2.5",
                        rows[1].replace("400", "123") + ",invalid,label",
                        rows[1].replace("Alliance Install & Repair", "=1+1") + ",,"])
    info = client.post("/v2/jobs/preview", headers=CSV, content=text).json()
    assert info["ignored_columns"] == ["account", "policy_ref"]
    assert info["valid"] == 2 and info["issues"][0]["row"] == 3
    assert "account" not in info["examples"][0]
    assert client.app.state.review_service.interpreter.calls == 0
    job = wait(client, client.post("/v2/jobs", headers=CSV, content=text).json())
    assert job["invalid"] == 1 and job["completed"] == 3 and job["progress_pct"] == 100
    assert client.app.state.review_service.interpreter.calls == 2
    out = report(client, job)
    assert [r["source_row_number"] for r in out] == ["2", "3", "4"]
    assert [r["account"] for r in out] == ["6800", "", "6800"]
    assert out[2]["vendor"] == "'=1+1"
    assert out[1]["requires_review"] == "True" and out[1]["status"] == "input_invalid"
    assert out[0]["confidence_level"] and out[0]["policy_refs"] and out[0]["model_rationale"]
    assert "expected_account" not in out[0]
    assert client.get(job["results_url"]).json()["results"][2]["input"]["vendor"] == "=1+1"


@pytest.mark.parametrize("data,media,status", [
    ("", "text/csv", 422), ("invoice_id,invoice_id\nx,x", "text/csv", 422),
    (SAMPLE + b"a,b\n", "text/csv", 422), (SAMPLE + b'"broken', "text/csv", 422),
    (b"\xff", "text/csv", 422), ("{}", "text/plain", 415),
    ('{"lines":[]}', "application/json", 422), ('{"lines":[null]}', "application/json", 422),
    ('{"lines":[{"account":"6400"}]}', "application/json", 422),
    ('{"lines":[{"description":{}}]}', "application/json", 422),
    ('{"lines":[],"lines":[{}]}', "application/json", 422),
    (json.dumps({"lines": [{}] * (MAX_LINES + 1)}), "application/json", 413),
])
def test_reject_invalid_submissions(client, data, media, status):
    res = client.post("/v2/jobs", headers={"Content-Type": media}, content=data)
    assert res.status_code == status and not client.get("/v2/jobs").json()


def test_limits(client, monkeypatch):
    rows = SAMPLE.splitlines(keepends=True)
    large = rows[0] + rows[1] * (MAX_LINES + 1)
    assert client.post("/v2/jobs", headers=CSV, content=large).status_code == 413
    monkeypatch.setattr("ap_coder.submissions.MAX_BYTES", 100)
    assert client.post("/v2/jobs/preview", headers=CSV, content=SAMPLE).status_code == 413


def test_invalid_only_and_unknown_job(client):
    response = client.post("/v2/jobs", json={"lines": [{}]})
    assert response.status_code == 202 and response.json()["invalid"] == 1
    assert report(client, response.json())[0]["status"] == "input_invalid"
    assert client.get("/v2/jobs/missing").status_code == 404
    assert client.app.state.review_service.interpreter.calls == 0


def test_large_json_uses_async_route_and_preserves_duplicate_ids(client):
    data = {"lines": [DEMO] * 105}
    assert client.post("/v2/code", json=data).status_code == 422
    reply = client.post("/v2/jobs", json=data)
    assert reply.status_code == 202 and reply.headers["location"] == reply.json()["status_url"]
    assert reply.json()["pending"] == 105
    job = wait(client, reply.json())
    assert job["decided"] == 105 and job["pending"] == job["errors"] == 0
    page = client.get(job["results_url"] + "?offset=100&limit=5").json()["results"]
    assert [x["result"]["input_index"] for x in page] == list(range(100, 105))
    assert len(report(client, job)) == 105
    assert client.get("/v2/runs/" + job["job_id"]).json()["metadata"]["label_authority"] == "unlabeled"


def test_repeat_submission_does_not_duplicate_calls(client):
    headers = {"Idempotency-Key": "test-month-1"}
    first = client.post("/v2/jobs", json=EXAMPLE, headers=headers).json()
    assert client.post("/v2/jobs", json=EXAMPLE, headers=headers).json()["job_id"] == first["job_id"]
    assert client.post("/v2/jobs", headers=headers, json={"lines": [DEMO]}).status_code == 409
    wait(client, first)
    assert client.post("/v2/jobs", headers=headers, json=EXAMPLE).json()["status"] == "complete"
    assert client.app.state.review_service.interpreter.calls == 2
    assert len(client.get("/v2/jobs").json()) == 1


class Slow(OfficeInterpreter):
    async def interpret(self, *args):
        await asyncio.sleep(.07)
        return await super().interpret(*args)


def test_pause_restart_resume_and_interactive_request(config):
    stub = Slow()
    with TestClient(create_app(config, stub)) as c:
        job = c.post("/v2/jobs", json={"lines": [DEMO] * 24}).json()
        wait(c, job, "running")
        assert c.get(job["download_url"]).status_code == 409
        assert c.post("/v2/code", json={"lines": [DEMO]}).json()["results"][0]["account"] == "6800"
        c.post(job["status_url"] + "/pause")
        paused = wait(c, job, "paused")
        assert 0 < paused["completed"] < 24
        assert paused["completed"] == stub.calls - 1
    with TestClient(create_app(config, stub, history_before=date(2026, 10, 1))) as c:
        assert c.post(job["status_url"] + "/resume").status_code == 409
    with TestClient(create_app(replace(config, model="changed"), stub)) as c:
        assert c.post(job["status_url"] + "/resume").status_code == 409
    with TestClient(create_app(config, OfficeInterpreter())) as c:
        assert c.post(job["status_url"] + "/resume").status_code == 200
        assert wait(c, job)["decided"] == 24
        assert c.app.state.review_service.interpreter.calls == paused["pending"]


def test_server_exit_pauses_queued_and_running_jobs(config):
    with TestClient(create_app(config, Slow())) as c:
        first = c.post("/v2/jobs", json={"lines": [DEMO] * 100}).json()
        wait(c, first, "running")
        second = c.post("/v2/jobs", json=EXAMPLE).json()
    with TestClient(create_app(config, OfficeInterpreter())) as c:
        assert all(c.get(j["status_url"]).json()["status"] == "paused" for j in (first, second))
        assert c.app.state.review_service.interpreter.calls == 0


def test_provider_stop_and_recovery(config):
    class Blocked(OfficeInterpreter):
        async def interpret(self, *args):
            raise ProviderError("provider_billing", "Credit required")

    with TestClient(create_app(config, Blocked())) as c:
        job = c.post("/v2/jobs", json=EXAMPLE).json()
        paused = wait(c, job, "paused")
        assert paused["pending"] == 2 and "provider_billing" in paused["message"]
        c.app.state.review_service.interpreter = OfficeInterpreter()
        c.post(job["status_url"] + "/resume")
        assert wait(c, job)["decided"] == 2


def test_full_history_preview_is_free(client):
    info = client.post("/v2/jobs/preview", headers=CSV, content=(ROOT / "ap_history.csv").read_bytes()).json()
    assert info["total"] == 10000 and info["valid"] == 9990 and info["invalid"] == 10
    assert info["ignored_columns"] == ["account", "policy_ref"]
    assert client.app.state.review_service.interpreter.calls == 0
    assert client.get("/v2/jobs").json() == []


def test_review_breakdown_partitions_processed_lines(config):
    class Mixed(OfficeInterpreter):
        async def interpret(self, line, chunks, history):
            if line.invoice_id == "REFUSED":
                raise ProviderError("model_refusal", "No response")
            interpretation = await super().interpret(line, chunks, history)
            if line.invoice_id == "UNCLEAR":
                interpretation.facts.nature = "unknown"
                interpretation.facts.uncertain = True
            return interpretation

    lines = [*EXAMPLE["lines"], dict(DEMO, invoice_id="UNCLEAR"),
             dict(DEMO, invoice_id="REFUSED"), {}]
    with TestClient(create_app(config, Mixed())) as client:
        job = wait(client, client.post("/v2/jobs", json={"lines": lines}).json())
        rows = report(client, job)
        assert [row["status"] for row in rows] == ["decided", "decided", "abstained", "error", "input_invalid"]
        assert [row["requires_review"] for row in rows] == ["False", "True", "True", "True", "True"]
        assert rows[3]["error_code"] == "model_refusal"
        unflagged = job["completed"] - job["requires_review"]
        flagged_decisions = job["decided"] - unflagged
        assert unflagged == flagged_decisions == 1
        assert job["requires_review"] == flagged_decisions + job["abstained"] + job["invalid"] + job["errors"] == 4

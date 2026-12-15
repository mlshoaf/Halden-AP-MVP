"""HTTP and spreadsheet adapters for large coding jobs."""
import asyncio
import csv
import io
import re
from typing import Literal

from fastapi import APIRouter, Header, HTTPException, Request, Response
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from .config import ROOT
from .models import InvoiceLine, StrictModel
from .results import encode
from .submissions import MAX_LINES, read_submission


class JobReceipt(StrictModel):
    job_id: str
    status: Literal["queued", "running", "pausing", "paused", "complete"]
    created_at: str
    format: Literal["csv", "json"]
    total: int
    completed: int
    pending: int
    progress_pct: int
    decided: int
    abstained: int
    invalid: int
    errors: int
    requires_review: int
    message: str
    status_url: str
    results_url: str
    download_url: str


def spreadsheet_cell(name, value):
    if not isinstance(value, str):
        return value
    if name in {"quantity", "unit_price", "amount"} and re.fullmatch(r"-?\d+(\.\d+)?", value):
        return value
    if value.lstrip(" \t\r\n\ufeff").startswith(("=", "+", "-", "@", "＝", "＋", "－", "＠")):
        return "'" + value
    return value


def export_rows(store, job_id):
    fields = ["input_index", "source_row_number", *InvoiceLine.model_fields, "status", "account",
              "requires_review", "confidence_level", "policy_refs", "explanation", "review_reasons",
              "candidate_accounts", "missing_information", "input_errors", "error_code",
              "model_confidence", "model_rationale", "job_id", "policy_version", "policy_sha256"]
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=fields)
    writer.writeheader()
    offset = 0
    while rows := store.rows(job_id, limit=250, offset=offset):
        for row in rows:
            result = row["result"] or {}
            facts = (result.get("audit") or {}).get("initial_facts") or {}
            invalid = row["status"] == "input_invalid"
            reasons = ["input_invalid"] if invalid else result.get("review_reasons", [])
            values = {
                **row["input"], "input_index": row["input_index"], "source_row_number": row["source_row_number"],
                "policy_version": result.get("evidence", {}).get("policy_version"),
                "policy_sha256": result.get("evidence", {}).get("policy_sha256"),
                "status": row["status"], "account": row["predicted_account"], "job_id": job_id,
                "requires_review": invalid or bool(row["requires_review"]), "confidence_level": row["confidence_level"],
                "policy_refs": " | ".join(row["predicted_policy_refs"]), "review_reasons": " | ".join(reasons),
                "candidate_accounts": encode(row["candidate_accounts"]), "explanation": row["explanation"],
                "missing_information": encode(result.get("missing_information", [])),
                "input_errors": encode(row["input_errors"]), "error_code": result.get("error_code"),
                "model_confidence": facts.get("model_confidence"), "model_rationale": facts.get("model_rationale"),
            }
            writer.writerow({k: spreadsheet_cell(k, v) for k, v in values.items()})
        yield stream.getvalue()
        stream.seek(0)
        stream.truncate()
        offset += len(rows)


def download(store, job_id):
    if store.get_job(job_id)["status"] != "complete":
        raise HTTPException(409, "Wait for completion before downloading the consolidated CSV.")
    return StreamingResponse(export_rows(store, job_id), media_type="text/csv",
                             headers={"Content-Disposition": f'attachment; filename="ap-{job_id}.csv"',
                                      "Cache-Control": "no-store"})


def install_bulk(app, example):
    assets = ROOT / "ap_coder/web"
    app.mount("/assets", StaticFiles(directory=assets), name="assets")

    @app.get("/upload", include_in_schema=False)
    async def upload():
        return FileResponse(assets / "index.html")

    router = APIRouter(prefix="/v2/jobs", tags=["Bulk coding"])
    schema = {"type": "object", "required": ["lines"], "additionalProperties": False,
              "properties": {"lines": {"type": "array", "minItems": 1, "maxItems": MAX_LINES,
                                       "items": {"$ref": "#/components/schemas/InvoiceLine"}}}}
    body = {"requestBody": {"required": True, "content": {
        "application/json": {"schema": schema, "example": example},
        "text/csv": {"schema": {"type": "string"}, "example": (assets / "sample-invoices.csv").read_text()},
    }}}

    @router.post("/preview", openapi_extra=body, summary="Validate a CSV or JSON payload without model calls")
    async def preview(request: Request):
        return (await read_submission(request)).preview()

    @router.post("", status_code=202, response_model=JobReceipt, openapi_extra=body, summary="Queue up to 10,000 invoice lines")
    async def create(request: Request, response: Response, idempotency_key: str | None = Header(None)):
        """Send JSON or raw UTF-8 text/csv (16 MiB maximum). Reuse an Idempotency-Key only with
        identical bytes. Poll status_url until complete, then fetch download_url or page results_url.
        Invalid rows remain in the output and are excluded from model calls."""
        job = await request.app.state.jobs.enqueue(await read_submission(request), idempotency_key)
        response.headers["Location"] = job["status_url"]
        return job

    @router.get("", response_model=list[JobReceipt], summary="List the five most recent jobs on this local server")
    async def recent(request: Request):
        return await asyncio.to_thread(request.app.state.result_store.recent)

    @router.get("/{job_id}", response_model=JobReceipt, summary="Check progress and retrieve result links")
    async def status(job_id: str, request: Request):
        return await asyncio.to_thread(request.app.state.result_store.get_job, job_id)

    @router.post("/{job_id}/pause", response_model=JobReceipt, summary="Pause after active calls finish")
    async def pause(job_id: str, request: Request):
        return await request.app.state.jobs.change(job_id, resume=False)

    @router.post("/{job_id}/resume", response_model=JobReceipt, summary="Resume pending lines only")
    async def resume(job_id: str, request: Request):
        return await request.app.state.jobs.change(job_id, resume=True)

    @router.get("/{job_id}/export.csv", response_class=StreamingResponse,
                responses={200: {"content": {"text/csv": {}}}}, summary="Download all rows in input order")
    def export(job_id: str, request: Request):
        return download(request.app.state.result_store, job_id)

    app.include_router(router)

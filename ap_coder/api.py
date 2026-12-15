"""Thin HTTP adapter. The core is reusable directly from the evaluation runner."""
from contextlib import asynccontextmanager
from datetime import date
import json

from fastapi import Body, FastAPI, HTTPException, Request, Query
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from pydantic import Field

from .config import ROOT, Settings
from .models import CodeRequest, InvoiceLine, StrictModel
from .gold import metadata, record_from_row
from .bulk import download, install_bulk
from .jobs import JobQueue, JobStore
from .review import ReviewService
from .contract import ReviewResponse, validate_review_response


class AuditLine(InvoiceLine):
    account: str | None
    policy_ref: str = Field(min_length=1, max_length=300)


class AuditRequest(StrictModel):
    lines: list[AuditLine] = Field(min_length=1, max_length=100)


def create_app(settings: Settings | None = None, interpreter=None, *, history_before: date | None = None):
    cutoff = {"history_before": history_before.isoformat()} if history_before else {}

    settings = settings or Settings.from_env()

    @asynccontextmanager
    async def lifespan(app):
        app.state.review_service = ReviewService(settings, interpreter, history_before=history_before)
        app.state.result_store = JobStore(settings.results_db)
        app.state.jobs = JobQueue(app.state.result_store, app.state.review_service, bool(settings.api_key or interpreter))
        try:
            yield
        finally:
            await app.state.jobs.close()
            await app.state.review_service.close()

    app = FastAPI(
        title="Halden AP coding API", version="0.7.0", lifespan=lifespan,
        description=("" if settings.api_key or interpreter else
                     "**Docs only for live endpoints.** CSV and JSON preview are available. Restart `python run.py` and paste your key at the hidden prompt to code invoices.\n\n")
                    + "[Home](/) · [CSV Upload](/upload) · [System Health](/status) · [OpenAPI JSON](/openapi.json)\n\n"
                    "Use **POST /v2/jobs/preview** to validate invoice data for free. "
                    "Send up to 10,000 lines to **POST /v2/jobs**. "
                    "Open **POST /v2/code**, choose **Try it out** and submit the example. "
                    "Live coding uses your configured OpenAI account. Check each result's status "
                    "and review reasons. Copy request_id to the CSV export route to download a run. "
                    "This service only recommends accounts.",
        openapi_tags=[{"name": key} for key in ("Invoice coding", "Bulk coding", "Saved runs", "Historical comparison", "Service")],
        swagger_ui_parameters={"defaultModelsExpandDepth": 1},
    )

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc):
        return JSONResponse(status_code=422, content={"error_code": "invalid_request", "detail": [
            {"loc": list(e["loc"]), "msg": e["msg"], "type": e["type"]} for e in exc.errors()
        ]})

    @app.get("/", include_in_schema=False)
    async def home():
        return FileResponse(ROOT / "ap_coder/web/home.html")

    @app.get("/status", include_in_schema=False)
    async def system_status():
        return FileResponse(ROOT / "ap_coder/web/status.html")

    @app.get("/health", tags=["Service"], summary="Check startup and local configuration without a model call")
    async def health(request: Request):
        catalog = request.app.state.review_service.catalog
        today = catalog.at(date.today())
        return {
            **cutoff,
            "status": "ready" if settings.api_key or interpreter else "configuration_required",
            "model_configured": bool(settings.api_key or interpreter),
            "model": settings.model, "reasoning_effort": settings.reasoning_effort,
            "policy_version": today.policy_version,
            "policy_sha256": today.policy_sha256,
            "policy_release": catalog.release_digest,
            "amendments": catalog.schedule,
        }

    def results_store(request):
        return request.app.state.result_store

    async def execute_v2(lines, records, request, kind):
        if len(lines) > settings.max_batch:
            raise HTTPException(422, f"Batch limit is {settings.max_batch} lines")
        store = results_store(request)
        service = request.app.state.review_service
        meta = metadata(None, {"source": kind, **cutoff}, settings.model, settings.reasoning_effort,
                        catalog=service.catalog)
        run_id = store.create_run(records, meta, kind=kind, status="running")
        try:
            response = ReviewResponse(ruleset_version=service.catalog.ruleset_version, request_id=run_id,
                                      results=await service.code(lines))
            validate_review_response(CodeRequest(lines=lines), response, service.catalog)
            store.save_many(run_id, enumerate(response.results))
            store.finish(run_id)
            return response
        except Exception:
            store.finish(run_id, "failed")
            raise

    example = json.loads((ROOT / "examples/request.json").read_text(encoding="utf-8"))

    @app.post("/v2/code", response_model=ReviewResponse, tags=["Invoice coding"],
              summary="Recommend accounts and flag lines for AP review")
    async def code_v2(request: Request, payload: CodeRequest = Body(openapi_examples={
        "single": {"summary": "One office supply line", "value": {"lines": example["lines"][:1]}},
        "batch": {"summary": "Two lines with different review requirements", "value": example},
    })):
        """Submit 1–100 lines without account or policy_ref. A decided null account means no account
        fits. An abstention needs clarification. A processing error requires review and carries an
        error_code. The response preserves order and includes a request_id for retrieval and export."""
        records = [record_from_row(line.model_dump(mode="json"), has_gold=False) for line in payload.lines]
        return await execute_v2(payload.lines, records, request, "api_coding")

    @app.post("/v2/audit", tags=["Historical comparison"], summary="Compare to previously posted labels")
    async def audit_v2(payload: AuditRequest, request: Request):
        catalog = request.app.state.review_service.catalog
        records = [record_from_row(line.model_dump(mode="json"), catalog=catalog) for line in payload.lines]
        # Remove both target columns before classification, not just before prompting.
        lines = [InvoiceLine.model_validate(line.model_dump(exclude={"account", "policy_ref"})) for line in payload.lines]
        response = await execute_v2(lines, records, request, "api_audit")
        store = results_store(request)
        return {"run_id": response.request_id, "label_authority": "historical_postings",
                "summary": store.summary(response.request_id), "results": store.rows(response.request_id)}

    @app.get("/v2/runs/{run_id}", tags=["Saved runs"])
    async def run_summary(run_id: str, request: Request):
        try:
            return results_store(request).run(run_id)
        except KeyError:
            raise HTTPException(404, "Run not found")

    @app.get("/v2/runs/{run_id}/results", tags=["Saved runs"])
    async def run_results(run_id: str, request: Request, limit: int = Query(100, ge=1, le=1000),
                          offset: int = Query(0, ge=0), confidence: int | None = Query(None, ge=1, le=5),
                          status: str | None = None, mismatches_only: bool = False):
        store = results_store(request)
        try:
            store.run(run_id)
        except KeyError:
            raise HTTPException(404, "Run not found")
        return {"run_id": run_id, "results": store.rows(run_id, limit=limit, offset=offset,
                    confidence=confidence, status=status, mismatches_only=mismatches_only)}

    @app.get("/v2/runs/{run_id}/export.csv", tags=["Saved runs"], response_class=StreamingResponse,
             responses={200: {"content": {"text/csv": {}}}}, summary="Download results by request_id")
    async def run_export(run_id: str, request: Request):
        store = results_store(request)
        try:
            if store.run(run_id)["kind"] == "bulk":
                return download(store, run_id)
        except KeyError:
            raise HTTPException(404, "Run not found")
        return StreamingResponse(store.csv_chunks(run_id), media_type="text/csv",
                                 headers={"Content-Disposition": f'attachment; filename="{run_id}.csv"'})

    install_bulk(app, example)
    return app


app = create_app()

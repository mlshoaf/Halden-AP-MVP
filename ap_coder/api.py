"""Thin HTTP adapter. The core is reusable directly from the evaluation runner."""
from contextlib import asynccontextmanager
import json
from uuid import uuid4

from fastapi import Body, FastAPI, HTTPException, Request, Query
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, RedirectResponse, StreamingResponse
from pydantic import Field

from .config import ROOT, Settings
from .models import CodeRequest, CodeResponse, InvoiceLine, StrictModel
from .service import CodingService
from .gold import metadata, record_from_row
from .results import ResultsStore
from .review import ReviewService, ReviewResponse, validate_review_response


class AuditLine(InvoiceLine):
    account: str | None
    policy_ref: str = Field(min_length=1, max_length=300)


class AuditRequest(StrictModel):
    lines: list[AuditLine] = Field(min_length=1, max_length=100)


def create_app(settings: Settings | None = None, interpreter=None, verifier=None):
    settings = settings or Settings.from_env()

    @asynccontextmanager
    async def lifespan(app):
        app.state.service = CodingService(settings, interpreter)
        app.state.review_service = ReviewService(settings, interpreter, verifier=verifier)
        app.state.result_store = None
        try:
            yield
        finally:
            await app.state.service.close()
            await app.state.review_service.close()

    app = FastAPI(
        title="Halden AP coding API", version="0.4.0", lifespan=lifespan,
        description="Open **POST /v2/code**, choose **Try it out** and submit the example. "
                    "Live coding uses your configured OpenAI account. Check each result's status "
                    "and review reasons. Copy request_id to the CSV export route to download a run. "
                    "This service only recommends accounts.",
        openapi_tags=[{"name": key} for key in ("Invoice coding", "Saved runs", "Historical comparison", "Service", "Legacy")],
        swagger_ui_parameters={"defaultModelsExpandDepth": -1},
    )

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc):
        return JSONResponse(status_code=422, content={"error_code": "invalid_request", "detail": [
            {"loc": list(e["loc"]), "msg": e["msg"], "type": e["type"]} for e in exc.errors()
        ]})

    @app.get("/", include_in_schema=False)
    async def home():
        return RedirectResponse("/docs")

    @app.get("/health", tags=["Service"], summary="Check startup and local configuration without a model call")
    async def health(request: Request):
        return {
            "status": "ready" if settings.api_key or interpreter else "configuration_required",
            "model_configured": bool(settings.api_key or interpreter),
            "model": settings.model, "policy_version": "7",
            "verification_mode": settings.verification_mode,
            "policy_sha256": request.app.state.service.policy.sha256,
        }

    @app.post("/v1/code", response_model=CodeResponse, deprecated=True, tags=["Legacy"])
    async def code(payload: CodeRequest, request: Request):
        if len(payload.lines) > settings.max_batch:
            raise HTTPException(422, f"Batch limit is {settings.max_batch} lines")
        if not settings.api_key and interpreter is None:
            raise HTTPException(503, "Set OPENAI_API_KEY locally before coding invoices")
        return CodeResponse(request_id=str(uuid4()), results=await request.app.state.service.code(payload.lines))

    def results_store(request):
        if request.app.state.result_store is None:
            request.app.state.result_store = ResultsStore(settings.results_db)
        return request.app.state.result_store

    async def execute_v2(lines, records, request, kind):
        if len(lines) > settings.max_batch:
            raise HTTPException(422, f"Batch limit is {settings.max_batch} lines")
        store = results_store(request)
        run_id = store.create_run(records, metadata(None, {"source": kind}, settings.model, settings.reasoning_effort, settings.verification_mode), kind=kind, status="running")
        service = request.app.state.review_service
        try:
            response = ReviewResponse(ruleset_version=service.catalog.ruleset_version, request_id=run_id,
                                      results=await service.code(lines))
            validate_review_response(CodeRequest(lines=lines), response, service.catalog)
            for i, result in enumerate(response.results):
                store.save_result(run_id, i, result)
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
        records = [record_from_row(line.model_dump(mode="json")) for line in payload.lines]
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
            store.run(run_id)
        except KeyError:
            raise HTTPException(404, "Run not found")
        return StreamingResponse(store.csv_chunks(run_id), media_type="text/csv",
                                 headers={"Content-Disposition": f'attachment; filename="{run_id}.csv"'})

    return app


app = create_app()

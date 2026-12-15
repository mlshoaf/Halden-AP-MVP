"""Bounded scheduling shared by bulk jobs and the live throughput experiment."""
import asyncio

from .batching import code_batch
from .gold import invoice_from_record
from .models import CodeRequest
from .contract import ReviewResponse, validate_review_response

STOP_CODES = {"provider_billing", "provider_authentication", "provider_request", "missing_api_key"}
UNAVAILABLE = {"model_unavailable", "model_timeout", "line_timeout"}


async def dispatch(service, rows, job_id, save, *, slots, batch_size, paused, baseline=False):
    """One worker owns at most one outbound call, including any serial fallbacks.

    The baseline reproduces the old barrier between groups of concurrent singles.
    Rolling scheduling claims work only when a slot is free. Stop claiming on pause,
    but let other in-flight requests checkpoint before returning.
    """
    if not 1 <= slots <= 16 or not 1 <= batch_size <= 20:
        raise ValueError("Invalid worker count or model batch size")
    width = slots if baseline else batch_size
    groups = iter(rows[start:start + width] for start in range(0, len(rows), width))
    stop = ""
    commit_lock = asyncio.Lock()

    async def worker():
        nonlocal stop
        while not stop and not paused():
            group = next(groups, None)
            if not group:
                return
            request = CodeRequest(lines=[invoice_from_record(row) for row in group])
            if baseline or len(group) == 1:
                results = await service.code(request.lines)
            else:
                results = await code_batch(service, request.lines)
            response = ReviewResponse(ruleset_version=service.catalog.ruleset_version,
                                      request_id=job_id, results=results)
            validate_review_response(request, response, service.catalog)
            accepted = []
            for row, result in zip(group, response.results, strict=True):
                code = getattr(result, "error_code", "")
                if code in STOP_CODES or code in UNAVAILABLE:
                    stop = stop or code
                    continue
                index = row["input_index"]
                accepted.append((index, result.model_copy(update={"input_index": index})))
            if accepted:
                async with commit_lock:
                    await save(accepted)

    async with asyncio.TaskGroup() as pool:
        for _ in range(1 if baseline else min(len(rows), slots)):
            pool.create_task(worker())
    return stop

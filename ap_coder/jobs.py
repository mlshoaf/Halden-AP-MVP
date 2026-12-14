"""One local worker. The SQLite run ledger is also the durable job queue."""
import asyncio
import hashlib
import json
import logging
from uuid import uuid4

from fastapi import HTTPException

from .gold import invoice_from_record, metadata
from .models import CodeRequest
from .results import ResultsStore, encode
from .submissions import MAX_LINES
from .review import ReviewResponse, validate_review_response

STOP_CODES = {"provider_billing", "provider_authentication", "provider_request", "missing_api_key"}
INTERRUPTED = "Service stopped. Resume to finish the remaining lines."


class JobStore(ResultsStore):
    def get_job(self, job_id):
        with self.connect() as db:
            row = db.execute("""
                SELECT r.created_at, r.status, r.metadata_json, count(*) AS total,
                       sum(l.status='pending') AS pending, sum(l.status='input_invalid') AS invalid,
                       sum(l.status='decided') AS decided, sum(l.status='abstained') AS abstained,
                       sum(l.status='error') AS errors,
                       sum(l.status='input_invalid' OR coalesce(l.requires_review,0)) AS requires_review
                  FROM runs r JOIN line_results l ON l.run_id=r.run_id
                 WHERE r.kind='bulk' AND r.run_id=? GROUP BY r.run_id""", (job_id,)).fetchone()
        if row is None:
            raise HTTPException(404, "Job not found")
        job = dict(row)
        meta = json.loads(job.pop("metadata_json"))
        done = job["total"] - job["pending"]
        url = f"/v2/jobs/{job_id}"
        return dict(job, job_id=job_id, completed=done, progress_pct=100 * done // job["total"],
                    format=meta["scope"]["format"], message=meta.get("message", ""),
                    status_url=url, results_url=f"/v2/runs/{job_id}/results", download_url=url + "/export.csv")

    def state(self, job_id):
        with self.connect() as db:
            return db.execute("SELECT status FROM runs WHERE run_id=?", (job_id,)).fetchone()[0]

    def recent(self):
        with self.connect() as db:
            ids = db.execute("SELECT run_id FROM runs WHERE kind='bulk' ORDER BY created_at DESC LIMIT 5").fetchall()
        return [self.get_job(row[0]) for row in ids]

    def job_meta(self, job_id):
        with self.connect() as db:
            record = db.execute("SELECT metadata_json FROM runs WHERE run_id=? AND kind='bulk'", (job_id,)).fetchone()
        return json.loads(record[0]) if record else None

    def transition(self, job_id, state, message=""):
        meta = self.job_meta(job_id)
        meta["message"] = message
        with self.connect() as db:
            db.execute("UPDATE runs SET status=?,metadata_json=? WHERE run_id=? AND kind='bulk'",
                       (state, encode(meta), job_id))

    def recover(self):
        with self.connect() as db:
            rows = db.execute("""SELECT run_id FROM runs WHERE kind='bulk'
                              AND status IN ('queued','running','pausing')""").fetchall()
        for row in rows:
            self.transition(row[0], "paused", INTERRUPTED)


class JobQueue:
    """Serialize state transitions, never hold the lock during model calls."""

    def __init__(self, store, service, configured):
        self.store, self.service, self.configured = store, service, configured
        self.settings = service.settings
        self.lock = asyncio.Lock()
        self.waiting = asyncio.Queue()
        self.store.recover()
        self.worker = asyncio.create_task(self.work())

    async def close(self):
        self.worker.cancel()
        await asyncio.gather(self.worker, return_exceptions=True)
        self.store.recover()

    def check_key(self):
        if not self.configured:
            raise HTTPException(503, "Restart python run.py with your OpenAI API key before running a job.")

    def submit(self, submission, key):
        if key is not None and (not 1 <= len(key) <= 128 or not key.isprintable() or not key.strip()):
            raise HTTPException(400, "Use a nonblank Idempotency-Key of up to 128 characters.")
        job_id = hashlib.sha256(("halden/job/" + key).encode()).hexdigest() if key else str(uuid4())
        scope = {"source": "bulk", "format": submission.format, "digest": submission.digest}
        existing = self.store.job_meta(job_id)
        if existing:
            if existing["scope"] != scope:
                raise HTTPException(409, "This Idempotency-Key already identifies a different submission.")
            return self.store.get_job(job_id), False
        valid = any(not row["input_errors"] for row in submission.records)
        if valid:
            self.check_key()
        meta = metadata(None, scope, self.settings.model, self.settings.reasoning_effort)
        self.store.create_run(submission.records, meta, kind="bulk",
                              status="queued" if valid else "complete", run_id=job_id)
        return self.store.get_job(job_id), valid

    async def enqueue(self, submission, key):
        async with self.lock:
            job, fresh = await asyncio.to_thread(self.submit, submission, key)
            if fresh:
                self.waiting.put_nowait(job["job_id"])
            return job

    async def change(self, job_id, *, resume):
        async with self.lock:
            job = await asyncio.to_thread(self.store.get_job, job_id)
            if resume:
                if job["status"] != "paused":
                    raise HTTPException(409, "Only paused jobs can resume.")
                self.check_key()
                old = self.store.job_meta(job_id)
                new = metadata(None, old["scope"], self.settings.model, self.settings.reasoning_effort)
                if any(old[k] != new[k] for k in ("model", "reasoning_effort", "policy_sha256", "implementation_sha256")):
                    raise HTTPException(409, "Resume with the same model, reasoning, policy and code version.")
                self.store.transition(job_id, "queued")
                self.waiting.put_nowait(job_id)
            elif job["status"] == "queued":
                self.store.transition(job_id, "paused")
            elif job["status"] == "running":
                self.store.transition(job_id, "pausing")
            return await asyncio.to_thread(self.store.get_job, job_id)

    async def work(self):
        while True:
            job_id = await self.waiting.get()
            try:
                async with self.lock:
                    if self.store.state(job_id) != "queued":
                        continue
                    self.store.transition(job_id, "running")
                await self.process(job_id)
            except Exception:
                logging.exception("Paused bulk job %s", job_id)
                async with self.lock:
                    self.store.transition(job_id, "paused", "Processing stopped. Check the server log before resuming.")
            finally:
                self.waiting.task_done()

    async def process(self, job_id):
        # Keep one slot for interactive calls when concurrency allows.
        size = min(self.settings.max_batch, max(1, self.settings.concurrency - 1))
        pending = await asyncio.to_thread(self.store.rows, job_id, status="pending", limit=MAX_LINES)
        for start in range(0, len(pending), size):
            async with self.lock:
                if self.store.state(job_id) == "pausing":
                    self.store.transition(job_id, "paused")
                    return
            rows = pending[start:start + size]
            request = CodeRequest(lines=[invoice_from_record(row) for row in rows])
            response = ReviewResponse(ruleset_version=self.service.catalog.ruleset_version, request_id=job_id,
                                      results=await self.service.code(request.lines))
            validate_review_response(request, response, self.service.catalog)
            saved, stop = [], ""
            outage = all(getattr(r, "error_code", "") in {"model_unavailable", "model_timeout", "line_timeout"}
                         for r in response.results)
            for row, result in zip(rows, response.results, strict=True):
                code = getattr(result, "error_code", "")
                if code in STOP_CODES or outage:
                    stop = code
                    continue
                index = row["input_index"]
                saved.append((index, result.model_copy(update={"input_index": index})))
            if saved:
                await asyncio.to_thread(self.store.save_many, job_id, saved)
            if stop:
                async with self.lock:
                    self.store.transition(job_id, "paused", f"{stop}. Check provider access and limits before resuming.")
                return
        async with self.lock:
            self.store.transition(job_id, "complete")

import asyncio
import logging
import time

from .config import Settings
from .catalog import load_catalog
from .models import Evidence, InvoiceLine, LineError
from .provider import OpenAIInterpreter, ProviderError
from .retrieval import HistoryStore, PolicyStore
from .rules import decide

logger = logging.getLogger("ap_coder")
SUPPORTED_POLICY_SHA256 = "08370f131234fb1ca99b35b6257e35373067aba5f1a5fbbeb1bc9af199a66771"


class CodingService:
    def __init__(self, settings: Settings, interpreter=None):
        self.settings = settings
        self.policy = PolicyStore(settings.data_dir / "policy.md")
        if self.policy.sha256 != SUPPORTED_POLICY_SHA256:
            self.policy.close()
            raise ValueError("Policy changed: review rules.py and regression cases before updating SUPPORTED_POLICY_SHA256")
        try:
            self.catalog = load_catalog(policy_path=settings.data_dir / "policy.md")
            if self.catalog.review_status != "approved":
                raise ValueError("The service requires an approved rule catalog")
        except ValueError:
            self.policy.close()
            raise
        self.history = HistoryStore(settings.data_dir / "ap_history.csv", settings.cache_dir)
        self.interpreter = interpreter or OpenAIInterpreter(settings)
        self.semaphore = asyncio.Semaphore(settings.concurrency)

    async def close(self):
        self.policy.close()
        if hasattr(self.interpreter, "close"):
            await self.interpreter.close()

    async def code_line(self, line: InvoiceLine, index=0):
        started = time.perf_counter()
        async with self.semaphore:
            try:
                async with asyncio.timeout(self.settings.timeout * 2 + 2):
                    chunks = self.policy.retrieve(line)
                    examples = self.history.examples(line)
                    interpretation = await self.interpreter.interpret(line, chunks, examples)
                    evidence = Evidence(
                        policy_version=self.policy.version, policy_sha256=self.policy.sha256,
                        retrieved_policy_refs=[c.ref for c in chunks],
                        history_invoice_ids=[r["invoice_id"] for r in examples],
                        model=interpretation.model, input_quotes=interpretation.facts.evidence_quotes,
                        usage=interpretation.usage,
                    )
                    result = decide(line, interpretation.facts, self.history.known_vendor(line), evidence, index,
                                    catalog=self.catalog)
                    # Deterministic rules also retrieve their exact source sections for traceability.
                    for ref in result.policy_refs:
                        if ref not in self.policy.chunks or not self.policy.applicable(ref, line.invoice_date):
                            raise ProviderError("policy_evidence_error", "A decision used an unavailable policy reference")
                    result.evidence.retrieved_policy_refs = list(dict.fromkeys(
                        result.evidence.retrieved_policy_refs + result.policy_refs
                    ))
            except ProviderError as exc:
                result = LineError(input_index=index, invoice_id=line.invoice_id,
                                   error_code=exc.code, message=exc.message, retryable=exc.retryable)
            except TimeoutError:
                result = LineError(input_index=index, invoice_id=line.invoice_id,
                                   error_code="line_timeout", message="Line processing deadline exceeded", retryable=True)
        logger.info("line_completed index=%s status=%s elapsed_ms=%.0f", index, result.status,
                    (time.perf_counter() - started) * 1000)
        return result

    async def code(self, lines: list[InvoiceLine]):
        # gather preserves input ordering, including repeated invoice IDs.
        return await asyncio.gather(*(self.code_line(line, i) for i, line in enumerate(lines)))

"""Retrieve policy evidence, interpret a line and apply the accounting controls."""
import asyncio
from datetime import date
import hashlib
import time

from pydantic import ValidationError

from .catalog import load_catalog
from .confidence import assess_facts
from .config import Settings
from .contract import DecisionEvidence, DiagnosticFacts, PipelineAudit, ReviewDecision, ReviewError
from .materiality import assess_materiality
from .models import InvoiceLine
from .provider import OpenAIInterpreter, ProviderError, SYSTEM
from .retrieval import HistoryStore, PolicyStore

SUPPORTED_POLICY_SHA256 = "08370f131234fb1ca99b35b6257e35373067aba5f1a5fbbeb1bc9af199a66771"


class ReviewInterpreter(OpenAIInterpreter):
    facts_type = DiagnosticFacts
    instructions = SYSTEM + """
Historical postings are fallible examples. Use the current invoice and applicable
policy to determine the purchase facts. Never copy a historical treatment by default.
Report support_kind=direct only when the material purchase facts are explicitly stated
and have one clear policy interpretation. Use interpreted for semantic inference,
uncertain/conflicting descriptions, or reliance on an assumption. This describes
evidence, not a probability or confidence score. The application assigns the five
confidence levels and mandatory review requirements. Never invent missing facts.
Use uncertainties for typed missing facts and leave missing_information empty.
Set uncertain=true only for an unsupported/conflicting purchase nature or use;
missing dates, payment timing, useful life or attendee count alone do not make
the purchase nature uncertain. Code checks whether each typed gap is material.
Do not infer absent facts to remove a gap. Section 4.2 may render service dates
and payment timing immaterial for small positive service invoices.
Ask only for facts applicable to the supported purchase nature: attendee count
is for client entertainment, equipment useful life is for purchased equipment,
and associated-asset status is for costs bringing an asset into service.
Identify a plausible policy treatment supported by this invoice before asking
for facts that distinguish it. A large amount alone does not establish a future
service commitment. Completed work or an ordinary recurring charge does not by
itself establish a long-term advance payment. Do not invent service dates or
set advance_payment=false without explicit arrears terms. Keep genuine timing,
purchase-purpose, mixed-charge and asset-evidence uncertainties visible.
Use only the retrieved sections for citations. If the evidence cannot distinguish
two purchases, return a typed uncertainty. Do not force a fit to a retrieved example.
Copy each evidence quote verbatim from description only, without extra punctuation.

For the reviewer, give a concise model_rationale in one or two sentences.
Connect the decisive invoice evidence to the applicable policy section and
explain any material uncertainty. Explain the purchased item, leaving dollar and
calendar comparisons, approval and final treatment to the application.
Rate your confidence in the purchase nature and purpose as model_confidence:
5 explicit and unambiguous, 4 strong interpretation, 3 plausible with a
meaningful competing interpretation, 2 weak or conflicting support, 1 too
little evidence to identify the purchase. Rate unknown nature 1 or 2.
This self-assessment is separate from the application's account confidence.
An item can be clearly identified while its accounting treatment is unresolved.
"""


class ReviewService:
    def __init__(self, settings: Settings, interpreter=None, history_before: date | None = None):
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
        self.history_before = history_before
        self.interpreter = interpreter or ReviewInterpreter(settings)
        self.semaphore = asyncio.Semaphore(settings.concurrency)

    async def close(self):
        self.policy.close()
        if hasattr(self.interpreter, "close"):
            await self.interpreter.close()

    async def code(self, lines: list[InvoiceLine]):
        # gather preserves input ordering, including repeated invoice IDs.
        return await asyncio.gather(*(self.code_line(line, i) for i, line in enumerate(lines)))

    def _decision(self, line, index, interpretation, chunks, examples):
        facts = interpretation.facts
        if not facts.policy_refs or not set(facts.policy_refs) <= {c.ref for c in chunks}:
            raise ProviderError("invalid_model_evidence", "Interpretation references unavailable policy")
        quotes = facts.evidence_quotes
        if not quotes or any(not q.strip() or q.casefold() not in line.description.casefold() for q in quotes):
            raise ProviderError("invalid_model_evidence", "Interpretation lacks exact invoice evidence")
        bounded = [q[i:i + 1000].strip() for q in quotes for i in range(0, len(q), 1000)]
        known_vendor = self.history.known_vendor(line)
        evidence = DecisionEvidence(
            policy_version=self.policy.version, policy_sha256=self.policy.sha256,
            vendor_status="known_from_snapshot" if known_vendor else "no_prior_in_snapshot",
            input_quotes=[q for q in bounded if q][:8], history_invoice_ids=examples,
            model=interpretation.model, usage=interpretation.usage,
        )
        materiality = assess_materiality(line, facts, self.catalog)
        decision = assess_facts(line, materiality.facts, known_vendor, catalog=self.catalog,
                                index=index, model_evidence=evidence, typed_gaps=materiality.delegated,
                                support_kind=facts.support_kind)
        payload = decision.model_dump()
        clear = [finding for finding in materiality.findings if finding.outcome in {"not_material", "resolved"}]
        for finding in clear:
            payload["policy_refs"] = list(dict.fromkeys(payload["policy_refs"] + finding.policy_refs))
            if "4.2" in finding.policy_refs and finding.outcome == "not_material":
                payload["matched_rule_ids"] = list(dict.fromkeys(payload["matched_rule_ids"] + ["PRE-EXPENSE"]))
        if clear:
            notes = " ".join(dict.fromkeys(f.explanation for f in clear))
            payload["explanation"] = (payload["explanation"][:500] + " " + notes[:499])[:1000]
        for ref in payload["policy_refs"]:
            if ref not in self.policy.chunks or not self.policy.applicable(ref, line.invoice_date):
                raise ProviderError("policy_evidence_error", "Decision references unavailable policy")
        payload["materiality_checks"] = materiality.findings
        return ReviewDecision.model_validate(payload)

    @staticmethod
    def _error(line, index, exc, audit):
        if isinstance(exc, ProviderError):
            code, message, retryable = exc.code, exc.message, exc.retryable
        elif isinstance(exc, TimeoutError):
            code, message, retryable = "line_timeout", "Line processing deadline exceeded", True
        else:
            code, message, retryable = "invalid_model_output", "Interpretation could not form a valid decision", False
        return ReviewError(
            audit=audit, input_index=index, invoice_id=line.invoice_id, status="error",
            requires_review=True, review_reasons=["processing_error"],
            error_code=code, message=message, retryable=retryable,
        )

    def apply_interpretation(self, line, index, interpretation, chunks, examples, audit):
        audit.initial_facts = interpretation.facts
        audit.initial_request_sha256 = interpretation.request_sha256
        audit.initial_reasoning_tokens = interpretation.reasoning_tokens
        audit.initial_cache_write_tokens = interpretation.cache_write_tokens
        audit.initial_cache_write_12h_tokens = interpretation.cache_write_12h_tokens
        audit.initial_service_tier = interpretation.service_tier
        result = self._decision(line, index, interpretation, chunks, [r["invoice_id"] for r in examples])
        result.audit = audit
        return result

    async def code_line(self, line, index=0):
        audit = PipelineAudit(input_sha256=hashlib.sha256(line.model_dump_json().encode()).hexdigest())
        async with self.semaphore:
            started = time.perf_counter()
            try:
                async with asyncio.timeout(self.settings.timeout * 2 + 2):
                    examples = self.history.examples(line, before=self.history_before)
                    chunks = self.policy.retrieve(line, history=examples)
                    audit.initial_policy_refs = [c.ref for c in chunks]
                    interpretation = await self.interpreter.interpret(line, chunks, examples)
                    return self.apply_interpretation(line, index, interpretation, chunks, examples, audit)
            except (ProviderError, TimeoutError, ValidationError) as exc:
                return self._error(line, index, exc, audit)
            finally:
                audit.initial_elapsed_ms = round((time.perf_counter() - started) * 1000, 3)

"""Model-first invoice coding with five evidence levels and the same policy controls."""
import asyncio
from datetime import date
import hashlib
import time
from typing import Annotated, Literal

from pydantic import Field, ValidationError, model_validator

from .confidence import assess_facts
from .models import Facts, StrictModel
from .materiality import MATERIALITY_VERSION, MaterialityFinding, ReviewFacts, assess_materiality
from .phase1_contract import (
    Account, Candidate, DecisionEvidence, InformationGap, PolicyRef, ProposedDecision,
    ProposedError, ProposedResponse, ReviewReason, Text, TokenUsage, validate_exchange,
)
from .provider import OpenAIInterpreter, ProviderError, SYSTEM
from .service import CodingService

RUBRIC_VERSION = "five-level-1"
PIPELINE_VERSION = "selective-1"
LABELS = {5: "directly_supported", 4: "supported_interpretation", 3: "conditional", 2: "competing_treatments", 1: "insufficient_evidence"}


class DiagnosticFacts(ReviewFacts):
    """The model assesses purchase substance. The rules assign the account separately."""
    model_rationale: str = Field(min_length=1, max_length=500)
    model_confidence: int = Field(ge=1, le=5, strict=True)


class ReviewInterpreter(OpenAIInterpreter):
    facts_type = DiagnosticFacts
    common_instructions = SYSTEM + """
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
"""
    instructions = common_instructions + """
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


class VerificationFacts(ReviewFacts):
    verdict: Literal["confirm", "revise", "unresolved"]
    findings: list[Text] = Field(min_length=1, max_length=6)


class VerificationInterpreter(ReviewInterpreter):
    facts_type = VerificationFacts
    instructions = ReviewInterpreter.common_instructions + """
You are the verification pass. Examine the original invoice, applicable policy,
the initial structured facts and proposal, and deterministic materiality checks.
Challenge unsupported facts, omitted exceptions, wrong accounts and unnecessary
abstentions. Confirm correct answers; there is no quota for revisions. Do not
assume that the initial proposal or its confidence is correct. A missing fact
blocks classification only if it can change the account at this amount/date.
Reassess all mandatory review controls. Return the complete checked facts and
brief, checkable findings citing the applicable policy; not private reasoning.
Use confirm when the account/abstention and controls remain supported, revise
when a supported correction is needed, unresolved when a material gap remains.
Never invent useful life, payment terms, intended use or original credit coding.
Agreement does not raise confidence. Do not choose an account to match history.
"""

    async def verify(self, line, chunks, initial):
        return await self.interpret(line, chunks, [], extra_context={
            "initial_facts": initial.audit.initial_facts.model_dump(
                mode="json", exclude={"model_rationale", "model_confidence"}),
            "initial_proposal": initial.model_dump(mode="json", exclude={"audit"}),
        })


class FiveConfidence(StrictModel):
    level: int = Field(ge=1, le=5, strict=True)
    label: Literal["directly_supported", "supported_interpretation", "conditional", "competing_treatments", "insufficient_evidence"]
    basis: list[Text] = Field(min_length=1, max_length=8)

    @model_validator(mode="after")
    def label_matches(self):
        if self.label != LABELS[self.level]:
            raise ValueError("Confidence label differs from level")
        return self


class DecisionSnapshot(StrictModel):
    input_index: int = Field(ge=0, strict=True)
    invoice_id: Text
    status: Literal["decided", "abstained"]
    account: Account | None
    candidate_accounts: list[Candidate] = Field(max_length=3)
    confidence: FiveConfidence
    decision_source: Literal["rules", "model_assisted"]
    requires_review: bool = Field(strict=True)
    review_reasons: list[ReviewReason]
    explanation: Text
    policy_refs: list[PolicyRef] = Field(min_length=1)
    matched_rule_ids: list[str] = Field(min_length=1)
    missing_information: list[InformationGap]
    evidence: DecisionEvidence
    materiality_checks: list[MaterialityFinding] = Field(default_factory=list)

    def categorical(self):
        data = self.model_dump(exclude={"materiality_checks", "audit"})
        category = "high" if self.confidence.level >= 4 else "tentative" if self.confidence.level >= 2 else "unresolved"
        data["confidence"] = {"level": category, "basis": self.confidence.basis}
        return ProposedDecision.model_validate(data)

    @model_validator(mode="after")
    def coherent_decision(self):
        self.categorical()
        if self.confidence.level == 3 and len(self.candidate_accounts) != 1:
            raise ValueError("Level 3 requires exactly one conditional candidate")
        if self.confidence.level == 2 and not 2 <= len(self.candidate_accounts) <= 3:
            raise ValueError("Level 2 requires two or three competing candidates")
        return self


class PipelineAudit(StrictModel):
    pipeline_version: Literal["verified-materiality-1", "policy-coverage-2", "diagnostics-1", "selective-1"] = PIPELINE_VERSION
    materiality_version: Literal["materiality-1", "materiality-2"] = MATERIALITY_VERSION
    mode: Literal["single", "two_pass"]
    input_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    initial_facts: DiagnosticFacts | ReviewFacts | None = None
    initial_request_sha256: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    initial_reasoning_tokens: int | None = Field(default=None, ge=0)
    initial_cache_write_tokens: int | None = Field(default=None, ge=0)
    initial_cache_write_12h_tokens: int | None = Field(default=None, ge=0)
    initial_service_tier: str | None = None
    initial_decision: DecisionSnapshot | None = None
    verification_facts: VerificationFacts | None = None
    verification_status: Literal["not_requested", "confirmed", "revised", "unresolved", "failed"] = "not_requested"
    initial_policy_refs: list[PolicyRef] = Field(default_factory=list)
    verification_policy_refs: list[PolicyRef] = Field(default_factory=list)
    initial_usage: TokenUsage = Field(default_factory=TokenUsage)
    verification_usage: TokenUsage = Field(default_factory=TokenUsage)
    initial_elapsed_ms: float = Field(default=0, ge=0)
    verification_elapsed_ms: float = Field(default=0, ge=0)
    verification_model: Text | None = None
    error: ProposedError | None = None


class ReviewDecision(DecisionSnapshot):
    audit: PipelineAudit | None = None


class ReviewError(ProposedError):
    audit: PipelineAudit | None = None


class ReviewResponse(StrictModel):
    contract_version: Literal["0.4"] = "0.4"
    rubric_version: Literal["five-level-1"] = RUBRIC_VERSION
    ruleset_version: str
    request_id: Text
    results: list[Annotated[ReviewDecision | ReviewError, Field(discriminator="status")]] = Field(min_length=1, max_length=100)

    @model_validator(mode="after")
    def ordered(self):
        if [r.input_index for r in self.results] != list(range(len(self.results))):
            raise ValueError("Results must preserve input positions")
        return self


def five_level(result: ProposedDecision, support_kind="interpreted") -> ReviewDecision:
    if result.confidence.level == "high":
        uses_proxy = any("proxy" in basis.casefold() for basis in result.confidence.basis)
        level = 5 if support_kind == "direct" and not uses_proxy else 4
    elif result.confidence.level == "tentative":
        level = 3 if len(result.candidate_accounts) == 1 else 2
    else:
        level = 1
    payload = result.model_dump()
    payload["confidence"] = {"level": level, "label": LABELS[level], "basis": result.confidence.basis}
    if level == 5:
        payload["confidence"]["basis"].append("The interpreter reports direct textual support; this is an evidence category, not independently verified accuracy.")
    return ReviewDecision.model_validate(payload)


class ReviewService(CodingService):
    def __init__(self, settings, interpreter=None, history_before: date | None = None, verifier=None):
        super().__init__(settings, interpreter or ReviewInterpreter(settings))
        self.history_before = history_before
        self.verifier = verifier

    async def close(self):
        await super().close()
        if self.verifier is not None and self.verifier is not self.interpreter and hasattr(self.verifier, "close"):
            await self.verifier.close()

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
            model=interpretation.model, usage=TokenUsage(**interpretation.usage.model_dump()),
        )
        materiality = assess_materiality(line, facts, self.catalog)
        decision = assess_facts(line, materiality.facts, known_vendor, catalog=self.catalog,
                                index=index, model_evidence=evidence, typed_gaps=materiality.delegated)
        payload = decision.model_dump()
        clear = [finding for finding in materiality.findings if finding.outcome in {"not_material", "resolved"}]
        for finding in clear:
            payload["policy_refs"] = list(dict.fromkeys(payload["policy_refs"] + finding.policy_refs))
            if "4.2" in finding.policy_refs and finding.outcome == "not_material":
                payload["matched_rule_ids"] = list(dict.fromkeys(payload["matched_rule_ids"] + ["PRE-EXPENSE"]))
        if clear:
            notes = " ".join(dict.fromkeys(f.explanation for f in clear))
            payload["explanation"] = (payload["explanation"][:500] + " " + notes[:499])[:1000]
        decision = ProposedDecision.model_validate(payload)
        for ref in decision.policy_refs:
            if ref not in self.policy.chunks or not self.policy.applicable(ref, line.invoice_date):
                raise ProviderError("policy_evidence_error", "Decision references unavailable policy")
        result = five_level(decision, facts.support_kind)
        return ReviewDecision.model_validate({**result.model_dump(), "materiality_checks": materiality.findings})

    @staticmethod
    def _error(line, index, exc, audit):
        if isinstance(exc, ProviderError):
            code, message, retryable = exc.code, exc.message, exc.retryable
        elif isinstance(exc, TimeoutError):
            code, message, retryable = "line_timeout", "Line processing deadline exceeded", True
        else:
            code, message, retryable = "invalid_model_output", "Interpretation could not form a valid decision", False
        error = ProposedError(input_index=index, invoice_id=line.invoice_id, status="error",
                              requires_review=True, review_reasons=["processing_error"],
                              error_code=code, message=message, retryable=retryable)
        audit.error = error
        return ReviewError(**error.model_dump(), audit=audit)

    async def code_line(self, line, index=0):
        initial = await self.initial_line(line, index)
        if self.settings.verification_mode == "two_pass" and isinstance(initial, ReviewDecision):
            return await self.verify_line(line, initial)
        return initial

    async def initial_line(self, line, index=0):
        audit = PipelineAudit(mode="single", input_sha256=hashlib.sha256(line.model_dump_json().encode()).hexdigest())
        async with self.semaphore:
            started = time.perf_counter()
            try:
                async with asyncio.timeout(self.settings.timeout * 2 + 2):
                    examples = self.history.examples(line, before=self.history_before)
                    chunks = self.policy.retrieve(line, history=examples)
                    audit.initial_policy_refs = [c.ref for c in chunks]
                    interpretation = await self.interpreter.interpret(line, chunks, examples)
                    audit.initial_facts = interpretation.facts
                    audit.initial_request_sha256 = interpretation.request_sha256
                    audit.initial_reasoning_tokens = interpretation.reasoning_tokens
                    audit.initial_cache_write_tokens = interpretation.cache_write_tokens
                    audit.initial_cache_write_12h_tokens = interpretation.cache_write_12h_tokens
                    audit.initial_service_tier = interpretation.service_tier
                    audit.initial_usage = TokenUsage(**interpretation.usage.model_dump())
                    result = self._decision(line, index, interpretation, chunks, [r["invoice_id"] for r in examples])
                    audit.initial_decision = DecisionSnapshot.model_validate(result.model_dump(exclude={"audit"}))
                    return ReviewDecision(**result.model_dump(exclude={"audit"}), audit=audit)
            except (ProviderError, TimeoutError, ValidationError) as exc:
                return self._error(line, index, exc, audit)
            finally:
                audit.initial_elapsed_ms = round((time.perf_counter() - started) * 1000, 3)

    async def verify_line(self, line, initial: ReviewDecision):
        """Reuses the exact initial proposal for a paired comparison; never reads gold labels."""
        if not initial.audit or not initial.audit.initial_facts or initial.audit.mode != "single":
            raise ValueError("Verification requires one recorded initial assessment")
        if initial.invoice_id != line.invoice_id:
            raise ValueError("Verification invoice differs from the initial assessment")
        if initial.audit.input_sha256 != hashlib.sha256(line.model_dump_json().encode()).hexdigest():
            raise ValueError("Verification input differs from the initial assessment")
        audit = initial.audit.model_copy(deep=True)
        audit.mode = "two_pass"
        async with self.semaphore:
            started = time.perf_counter()
            try:
                async with asyncio.timeout(self.settings.timeout * 2 + 2):
                    if self.verifier is None:
                        self.verifier = VerificationInterpreter(self.settings)
                    refs = list(dict.fromkeys([*initial.policy_refs, *audit.initial_policy_refs]))
                    chunks = self.policy.retrieve(line, extra_refs=refs)
                    audit.verification_policy_refs = [c.ref for c in chunks]
                    interpretation = await self.verifier.verify(line, chunks, initial)
                    checked = VerificationFacts.model_validate(interpretation.facts.model_dump())
                    audit.verification_facts = checked
                    audit.verification_usage = TokenUsage(**interpretation.usage.model_dump())
                    audit.verification_model = interpretation.model
                    # A detected instruction remains reviewable even if a later model misses it.
                    checked = checked.model_copy(update={"vendor_instruction": checked.vendor_instruction or audit.initial_facts.vendor_instruction})
                    interpretation.facts = checked
                    result = self._decision(line, initial.input_index, interpretation, chunks, initial.evidence.history_invoice_ids)
                    signature = lambda r: (r.status, r.account, sorted(c.account for c in r.candidate_accounts), sorted(r.review_reasons))
                    if checked.verdict == "confirm" and signature(result) != signature(initial):
                        raise ProviderError("invalid_model_output", "Verifier confirmation conflicts with its checked treatment")
                    if checked.verdict == "unresolved" and result.status != "abstained":
                        raise ProviderError("invalid_model_output", "Verifier unresolved verdict lacks a material unresolved treatment")
                    # Agreement or a new support assertion alone never increases the category.
                    if result.status == initial.status == "decided" and result.account == initial.account and result.confidence.level > initial.confidence.level:
                        result = result.model_copy(update={"confidence": initial.confidence})
                    result.evidence.usage = TokenUsage(**{key: audit.initial_usage.model_dump()[key] + audit.verification_usage.model_dump()[key]
                                                         for key in TokenUsage.model_fields})
                    audit.verification_status = {"confirm": "confirmed", "revise": "revised", "unresolved": "unresolved"}[checked.verdict]
                    return ReviewDecision.model_validate({**result.model_dump(), "audit": audit})
            except (ProviderError, TimeoutError, ValidationError) as exc:
                audit.verification_status = "failed"
                return self._error(line, initial.input_index, exc, audit)
            finally:
                audit.verification_elapsed_ms = round((time.perf_counter() - started) * 1000, 3)


def validate_review_response(request, response: ReviewResponse, catalog):
    categorical = ProposedResponse(
        contract_version="0.2", ruleset_version=response.ruleset_version, request_id=response.request_id,
        results=[r.categorical() if isinstance(r, ReviewDecision) else ProposedError.model_validate(r.model_dump(exclude={"audit"})) for r in response.results],
    )
    validate_exchange(request, categorical, catalog)
    return response

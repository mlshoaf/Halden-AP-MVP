"""The v2 response shape and its accounting and evidence checks."""
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import Field, model_validator

from .catalog import RuleCatalog, load_catalog
from .materiality import MATERIALITY_VERSION, MaterialityFinding, ReviewFacts
from .models import Account, Candidate, CodeRequest, InformationGap, PolicyRef, StrictModel, Text, TokenUsage

RUBRIC_VERSION = "five-level-1"
PIPELINE_VERSION = "selective-1"
LABELS = {5: "directly_supported", 4: "supported_interpretation", 3: "conditional", 2: "competing_treatments", 1: "insufficient_evidence"}


class DiagnosticFacts(ReviewFacts):
    """The model assesses purchase substance. The rules assign the account separately."""
    model_rationale: str = Field(min_length=1, max_length=500)
    model_confidence: int = Field(ge=1, le=5, strict=True)


ReviewReason = Literal[
    "over_limit", "new_vendor", "capital_or_prepaid", "no_account",
    "vendor_instruction", "entertainment_limit", "insufficient_information", "ambiguous_classification",
    "unrecognized_description",
]


class DecisionEvidence(StrictModel):
    policy_version: str = Field(min_length=1, max_length=64)
    policy_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    vendor_status: Literal["known_from_snapshot", "no_prior_in_snapshot", "unknown"]
    input_quotes: list[Text] = Field(min_length=1, max_length=8)
    history_invoice_ids: list[str]
    model: Text | None
    usage: TokenUsage


class FiveConfidence(StrictModel):
    level: int = Field(ge=1, le=5, strict=True)
    label: Literal["directly_supported", "supported_interpretation", "conditional", "competing_treatments", "insufficient_evidence"]
    basis: list[Text] = Field(min_length=1, max_length=8)

    @model_validator(mode="after")
    def label_matches(self):
        if self.label != LABELS[self.level]:
            raise ValueError("Confidence label differs from level")
        return self


class PipelineAudit(StrictModel):
    pipeline_version: Literal["verified-materiality-1", "policy-coverage-2", "diagnostics-1", "selective-1"] = PIPELINE_VERSION
    materiality_version: Literal["materiality-1", "materiality-2"] = MATERIALITY_VERSION
    input_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    initial_facts: DiagnosticFacts | ReviewFacts | None = None
    initial_request_sha256: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    initial_reasoning_tokens: int | None = Field(default=None, ge=0)
    initial_cache_write_tokens: int | None = Field(default=None, ge=0)
    initial_cache_write_12h_tokens: int | None = Field(default=None, ge=0)
    initial_service_tier: str | None = None
    initial_policy_refs: list[PolicyRef] = Field(default_factory=list)
    initial_elapsed_ms: float = Field(default=0, ge=0)


class ReviewDecision(StrictModel):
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
    audit: PipelineAudit | None = None

    @model_validator(mode="after")
    def decision_invariants(self):
        level = self.confidence.level
        if self.requires_review != bool(self.review_reasons):
            raise ValueError("Review flag and reasons must agree")
        for values in (self.review_reasons, self.policy_refs, self.matched_rule_ids):
            if len(values) != len(set(values)):
                raise ValueError("Duplicate reason or reference")
        accounts = [c.account for c in self.candidate_accounts]
        if len(accounts) != len(set(accounts)):
            raise ValueError("Duplicate candidate accounts")
        if level >= 4:
            if self.status != "decided" or self.candidate_accounts:
                raise ValueError("High confidence is a decided outcome, not a candidate list")
            if any(g.affects == "account" for g in self.missing_information):
                raise ValueError("An unresolved classification fact prevents high confidence")
            if set(self.review_reasons) & {"ambiguous_classification", "unrecognized_description"}:
                raise ValueError("An ambiguous or unrecognized classification cannot be high confidence")
            if self.account is None and "no_account" not in self.review_reasons:
                raise ValueError("A decided null account requires a confirmed no_account finding")
        else:
            if self.status != "abstained" or self.account is not None or not self.requires_review:
                raise ValueError("Tentative/unresolved outcomes must abstain and require review")
            if level == 3 and len(accounts) != 1:
                raise ValueError("Level 3 requires exactly one conditional candidate")
            if level == 2 and not 2 <= len(accounts) <= 3:
                raise ValueError("Level 2 requires two or three competing candidates")
            if level == 1 and accounts:
                raise ValueError("Level 1 has no defensible candidate")
            if not set(self.review_reasons) & {"insufficient_information", "ambiguous_classification", "unrecognized_description"}:
                raise ValueError("Abstention needs an uncertainty reason")
        if "no_account" in self.review_reasons and (level < 4 or self.account is not None or self.status != "decided"):
            raise ValueError("no_account is a positive exclusion finding, not uncertainty")
        if self.missing_information and "insufficient_information" not in self.review_reasons:
            raise ValueError("Missing material information requires review")
        if "insufficient_information" in self.review_reasons and not self.missing_information:
            raise ValueError("Insufficient information must identify an actionable gap")
        if self.decision_source == "rules":
            if self.evidence.model is not None or any(self.evidence.usage.model_dump().values()):
                raise ValueError("Rules-only evidence cannot claim model usage")
        elif self.evidence.model is None:
            raise ValueError("Model-assisted results must identify the model")
        if self.evidence.vendor_status == "no_prior_in_snapshot" and "new_vendor" not in self.review_reasons:
            raise ValueError("No earlier vendor posting requires new_vendor review")
        if self.evidence.vendor_status == "unknown" and (
            "insufficient_information" not in self.review_reasons
            or not any(g.field == "prior_posted_vendor" and g.affects == "review_control" for g in self.missing_information)
        ):
            raise ValueError("Unchecked vendor history requires a review-control gap")
        return self


class ReviewError(StrictModel):
    input_index: int = Field(ge=0, strict=True)
    invoice_id: Text
    status: Literal["error"]
    requires_review: Literal[True]
    review_reasons: list[Literal["processing_error"]] = Field(min_length=1, max_length=1)
    error_code: Literal[
        "missing_api_key", "model_timeout", "line_timeout", "model_unavailable",
        "provider_authentication", "provider_billing", "provider_request", "model_incomplete",
        "model_refusal", "invalid_model_output", "invalid_model_evidence", "policy_evidence_error",
    ]
    message: Text
    retryable: bool = Field(strict=True)
    audit: PipelineAudit | None = None

    @model_validator(mode="after")
    def error_invariants(self):
        if self.error_code in {"missing_api_key", "provider_authentication", "provider_billing", "provider_request"} and self.retryable:
            raise ValueError("Configuration/billing errors require action before retrying")
        return self


class ReviewResponse(StrictModel):
    contract_version: Literal["0.5"] = "0.5"
    rubric_version: Literal["five-level-1"] = RUBRIC_VERSION
    ruleset_version: str
    request_id: Text
    results: list[Annotated[ReviewDecision | ReviewError, Field(discriminator="status")]] = Field(min_length=1, max_length=100)

    @model_validator(mode="after")
    def ordered(self):
        if [r.input_index for r in self.results] != list(range(len(self.results))):
            raise ValueError("Results must preserve input positions")
        return self


REASON_RULES = {
    "over_limit": ("RV-LARGE", "6.2"), "new_vendor": ("RV-NEW", "6.3"),
    "capital_or_prepaid": ("RV-ASSET", "6.4"), "no_account": ("RV-NO-ACCOUNT", "6.5"),
    "vendor_instruction": ("RV-INSTRUCTION", "6.6"), "entertainment_limit": ("SP-ENTERTAIN", "5.3"),
    "insufficient_information": ("SAFE-UNCERTAIN", "1.3"),
    "ambiguous_classification": ("SAFE-UNCERTAIN", "1.3"),
    "unrecognized_description": ("SAFE-UNCERTAIN", "1.3"),
}


def validate_review_response(request, response, catalog: RuleCatalog | None = None) -> ReviewResponse:
    """Check each response against the input line and effective catalog."""
    catalog = catalog or load_catalog()
    request = CodeRequest.model_validate(request)
    response = ReviewResponse.model_validate(response)
    if response.ruleset_version != catalog.ruleset_version:
        raise ValueError("Wrong ruleset version")
    if len(response.results) != len(request.lines):
        raise ValueError("Response count differs from input line count")
    memo_dates = catalog.memo_dates
    allowed_refs = {ref for r in catalog.rules for ref in r.policy_refs}
    for line, result in zip(request.lines, response.results):
        if result.invoice_id != line.invoice_id:
            raise ValueError("Response invoice ID differs from input")
        if isinstance(result, ReviewError):
            continue
        effective = catalog.at(line.invoice_date)
        by_id = {r.rule_id: r for r in effective.rules}
        amount_limit = by_id["RV-LARGE"].parameters["amount_gte_usd"]
        if result.evidence.policy_version != effective.policy_version:
            raise ValueError("Decision policy version differs from applicable policy")
        if result.evidence.policy_sha256 != effective.policy_sha256:
            raise ValueError("Decision policy hash differs from catalog")
        if not set(result.matched_rule_ids) <= set(by_id):
            raise ValueError("Unknown matched rule ID")
        if result.account is not None and not any(result.account in by_id[rid].account_options for rid in result.matched_rule_ids):
            raise ValueError("Final account is not supported by any matched account rule")
        refs = set(result.policy_refs) | {ref for c in result.candidate_accounts for ref in c.policy_refs}
        if not refs <= allowed_refs:
            raise ValueError("Unknown policy reference")
        if any(ref in memo_dates and line.invoice_date < memo_dates[ref] for ref in refs):
            raise ValueError("Future memo cited for invoice date")
        for rid in result.matched_rule_ids:
            rule = by_id[rid]
            if rule.effective_from and line.invoice_date < rule.effective_from:
                raise ValueError("Matched rule is not effective for invoice date")
        if any(q.casefold() not in line.description.casefold() for q in result.evidence.input_quotes):
            raise ValueError("Evidence quote is absent from invoice description")
        if result.account in by_id["RV-ASSET"].account_options and "capital_or_prepaid" not in result.review_reasons:
            raise ValueError("Balance-sheet coding always requires capital_or_prepaid review")
        if line.amount >= Decimal(amount_limit) and "over_limit" not in result.review_reasons:
            raise ValueError("Amount requires over_limit regardless of confidence")
        for reason in result.review_reasons:
            rid, ref = REASON_RULES[reason]
            if rid not in result.matched_rule_ids or ref not in result.policy_refs:
                raise ValueError("Review reason lacks its rule ID or policy reference")
        if "no_account" in result.review_reasons and ("GOV-NO-ACCOUNT" not in result.matched_rule_ids or "1.4" not in result.policy_refs):
            raise ValueError("No-account finding lacks exclusion evidence references")
    return response

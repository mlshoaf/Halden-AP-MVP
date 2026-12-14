"""Shared policy invariants and original contract checked by the v2 decision pipeline."""
from typing import Annotated, Literal

from pydantic import Field, model_validator

from .catalog import RuleCatalog, load_catalog
from .models import CodeRequest, StrictModel

CONTRACT_VERSION = "0.2"
Account = Literal["1400", "1500", "5100", "5200", "5300", "6100", "6200", "6300", "6400", "6500", "6600", "6650", "6700", "6800", "6900"]
Text = Annotated[str, Field(min_length=1, max_length=1000)]
PolicyRef = Annotated[str, Field(pattern=r"^(?:[1-6]\.[0-9]+|A\.[12])$")]
ReviewReason = Literal["over_limit", "new_vendor", "capital_or_prepaid", "no_account", "vendor_instruction", "entertainment_limit", "insufficient_information", "ambiguous_classification", "unrecognized_description"]


class Confidence(StrictModel):
    level: Literal["high", "tentative", "unresolved"]
    basis: list[Text] = Field(min_length=1, max_length=8)


class InformationGap(StrictModel):
    field: Text
    affects: Literal["account", "review_control"]
    question: Text


class Candidate(StrictModel):
    account: Account
    basis: Text
    policy_refs: list[PolicyRef] = Field(min_length=1)


class TokenUsage(StrictModel):
    input_tokens: int = Field(default=0, ge=0, strict=True)
    output_tokens: int = Field(default=0, ge=0, strict=True)
    cached_input_tokens: int = Field(default=0, ge=0, strict=True)

    @model_validator(mode="after")
    def coherent_usage(self):
        if self.cached_input_tokens > self.input_tokens:
            raise ValueError("Cached tokens cannot exceed input tokens")
        return self


class DecisionEvidence(StrictModel):
    policy_version: Literal["7"]
    policy_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    vendor_status: Literal["known_from_snapshot", "no_prior_in_snapshot", "unknown"]
    input_quotes: list[Text] = Field(min_length=1, max_length=8)
    history_invoice_ids: list[str]
    model: Text | None
    usage: TokenUsage


class ProposedDecision(StrictModel):
    input_index: int = Field(ge=0, strict=True)
    invoice_id: Text
    status: Literal["decided", "abstained"]
    account: Account | None
    candidate_accounts: list[Candidate] = Field(max_length=3)
    confidence: Confidence
    decision_source: Literal["rules", "model_assisted"]
    requires_review: bool = Field(strict=True)
    review_reasons: list[ReviewReason]
    explanation: Text
    policy_refs: list[PolicyRef] = Field(min_length=1)
    matched_rule_ids: list[str] = Field(min_length=1)
    missing_information: list[InformationGap]
    evidence: DecisionEvidence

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
        if level == "high":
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
            if level == "tentative" and not self.candidate_accounts:
                raise ValueError("Tentative requires at least one supported candidate")
            if level == "unresolved" and self.candidate_accounts:
                raise ValueError("Unresolved means no defensible candidate")
            if not set(self.review_reasons) & {"insufficient_information", "ambiguous_classification", "unrecognized_description"}:
                raise ValueError("Abstention needs an uncertainty reason")
        if "no_account" in self.review_reasons and (level != "high" or self.account is not None or self.status != "decided"):
            raise ValueError("no_account is a positive exclusion finding, not uncertainty")
        if self.account in {"1400", "1500"} and "capital_or_prepaid" not in self.review_reasons:
            raise ValueError("Balance-sheet coding always requires capital_or_prepaid review")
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


class ProposedError(StrictModel):
    input_index: int = Field(ge=0, strict=True)
    invoice_id: Text
    status: Literal["error"]
    requires_review: Literal[True]
    review_reasons: list[Literal["processing_error"]] = Field(min_length=1, max_length=1)
    error_code: Literal["missing_api_key", "model_timeout", "line_timeout", "model_unavailable", "provider_authentication", "provider_billing", "provider_request", "model_incomplete", "model_refusal", "invalid_model_output", "invalid_model_evidence", "policy_evidence_error"]
    message: Text
    retryable: bool = Field(strict=True)

    @model_validator(mode="after")
    def error_invariants(self):
        if self.error_code in {"missing_api_key", "provider_authentication", "provider_billing", "provider_request"} and self.retryable:
            raise ValueError("Configuration/billing errors require action before retrying")
        return self


class ProposedResponse(StrictModel):
    contract_version: Literal["0.2"]
    ruleset_version: str
    request_id: Text
    results: list[Annotated[ProposedDecision | ProposedError, Field(discriminator="status")]] = Field(min_length=1, max_length=100)

    @model_validator(mode="after")
    def ordered_results(self):
        if [r.input_index for r in self.results] != list(range(len(self.results))):
            raise ValueError("One result per input in original order is required")
        return self


REASON_RULES = {
    "over_limit": ("RV-LARGE", "6.2"), "new_vendor": ("RV-NEW", "6.3"),
    "capital_or_prepaid": ("RV-ASSET", "6.4"), "no_account": ("RV-NO-ACCOUNT", "6.5"),
    "vendor_instruction": ("RV-INSTRUCTION", "6.6"), "entertainment_limit": ("SP-ENTERTAIN", "5.3"),
    "insufficient_information": ("SAFE-UNCERTAIN", "1.3"),
    "ambiguous_classification": ("SAFE-UNCERTAIN", "1.3"),
    "unrecognized_description": ("SAFE-UNCERTAIN", "1.3"),
}


def validate_exchange(request, response, catalog: RuleCatalog | None = None) -> ProposedResponse:
    """Validate schema, relationships and input-grounded references; not classification quality."""
    catalog = catalog or load_catalog()
    request = CodeRequest.model_validate(request)
    response = ProposedResponse.model_validate(response)
    if response.ruleset_version != catalog.ruleset_version:
        raise ValueError("Wrong ruleset version")
    if len(response.results) != len(request.lines):
        raise ValueError("Response count differs from input line count")
    by_id = {r.rule_id: r for r in catalog.rules}
    allowed_refs = {ref for r in catalog.rules for ref in r.policy_refs}
    memo_dates = {ref: r.effective_from for r in catalog.rules if r.kind == "memo" for ref in r.policy_refs if ref.startswith("A.")}
    amount_limit = by_id["RV-LARGE"].parameters["amount_gte_usd"]
    from decimal import Decimal
    for line, result in zip(request.lines, response.results):
        if result.invoice_id != line.invoice_id:
            raise ValueError("Response invoice ID differs from input")
        if isinstance(result, ProposedError):
            continue
        if result.evidence.policy_sha256 != catalog.policy_sha256:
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
        if line.amount >= Decimal(amount_limit) and "over_limit" not in result.review_reasons:
            raise ValueError("Amount requires over_limit regardless of confidence")
        for reason in result.review_reasons:
            rid, ref = REASON_RULES[reason]
            if rid not in result.matched_rule_ids or ref not in result.policy_refs:
                raise ValueError("Review reason lacks its rule ID or policy reference")
        if "no_account" in result.review_reasons and ("GOV-NO-ACCOUNT" not in result.matched_rule_ids or "1.4" not in result.policy_refs):
            raise ValueError("No-account finding lacks exclusion evidence references")
    return response

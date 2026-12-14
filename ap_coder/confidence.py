"""Assign evidence categories and conditional candidates using policy findings.

No probability, model self-rating, historical-label vote, credentials or inference.
The public entry point for raw invoices is ConfidenceEngine, which first invokes
the existing recognizer. assess_facts is an internal seam for already-established
purchase facts; passing facts does not itself establish their truth.
"""
import argparse
import json
from pathlib import Path
from uuid import uuid4

from pydantic import ValidationError

from .assessment import RuleAssessment
from .catalog import ROOT, RuleCatalog, load_catalog
from .models import CodeRequest, Decision, Evidence, Facts, InvoiceLine, Usage
from .phase1_contract import (
    Candidate, Confidence, DecisionEvidence, ProposedDecision, ProposedResponse,
    TokenUsage, validate_exchange,
)
from .recognition import recognize
from .retrieval import HistoryStore
from .rules import decide


def choose_confidence(decision, assessment: RuleAssessment):
    """No candidate ranking: excessive/unsupported alternatives remain unresolved."""
    if not isinstance(decision, Decision):
        raise TypeError("Only an accounting decision can receive account confidence; processing errors cannot")
    if decision.status == "decided" and not assessment.account_gaps:
        return "high", []
    if not assessment.account_gaps:
        return "unresolved", []
    by_account: dict[str, Candidate] = {}
    for candidate in assessment.candidates:
        previous = by_account.get(candidate.account)
        if previous:
            conditions = list(dict.fromkeys([previous.basis, candidate.basis]))
            combined = " OR ".join(conditions)
            if len(combined) > 1000:
                return "unresolved", []  # Do not truncate an eligibility condition.
            by_account[candidate.account] = Candidate(
                account=candidate.account, basis=combined,
                policy_refs=list(dict.fromkeys(previous.policy_refs + candidate.policy_refs)),
            )
        else:
            by_account[candidate.account] = candidate
    if 1 <= len(by_account) <= 3:
        # Numeric order is stable and explicitly carries no likelihood ranking.
        return "tentative", [by_account[key] for key in sorted(by_account)]
    return "unresolved", []


def assess_facts(line: InvoiceLine, facts: Facts, known_vendor: bool, *, catalog: RuleCatalog,
                 index=0, recognition_status="recognized", recognition_rule_ids=(),
                 model_evidence: DecisionEvidence | None = None, typed_gaps=()) -> ProposedDecision:
    """Apply controls to established facts from recognition or validated model input."""
    if recognition_status not in {"recognized", "unrecognized", "ambiguous"}:
        raise ValueError("Invalid recognition status")
    if recognition_status != "recognized":
        facts = facts.model_copy(update={"uncertain": True})
    trace = list(recognition_rule_ids)
    assessment = RuleAssessment()
    evidence = Evidence(
        policy_version=catalog.policy_version, policy_sha256=catalog.policy_sha256,
        retrieved_policy_refs=[], history_invoice_ids=[], model="none (deterministic)",
        input_quotes=[line.description], usage=Usage(),
    )
    decision = decide(line, facts, known_vendor, evidence, index,
                      catalog=catalog, trace=trace, assessment=assessment, typed_gaps=typed_gaps)
    level, candidates = choose_confidence(decision, assessment)
    reasons = list(decision.review_reasons)
    refs = list(decision.policy_refs)
    if recognition_status != "recognized":
        reasons.append("ambiguous_classification" if recognition_status == "ambiguous" else "unrecognized_description")
    if level != "high":
        if not assessment.gaps:
            assessment.require("purchase_nature", "What evidence establishes the purchased goods or services and their business purpose?")
        reasons.append("insufficient_information")
        refs.append("1.3")
        trace.append("SAFE-UNCERTAIN")
        if level == "tentative":
            reasons.append("ambiguous_classification")
    if level == "high":
        basis = [
            "One account treatment is supported by the established purchase facts and applicable policy.",
            "No unresolved fact identified by the rule engine could change that account treatment.",
            "Account confidence does not clear mandatory review controls.",
        ]
        if decision.account is None:
            basis[0] = "The established purchase is excluded from the permitted chart; this is a positive no-account finding."
        if any(gap.affects == "review_control" for gap in assessment.gaps):
            basis.append("Missing information affects a review control rather than the supported account.")
        basis.extend(assessment.assumptions)
        explanation = decision.explanation
        if len(explanation) > 1000:
            summary = facts.purchase_summary.strip()
            notes = explanation[len(summary):].strip() if explanation.startswith(summary) else explanation
            explanation = summary[:240] + "... " + notes[:750]
    elif level == "tentative":
        basis = [
            "The purchase nature supports the listed conditional accounts, but a material fact remains unresolved.",
            "The final account is withheld. Candidate order is numeric, not a probability ranking.",
        ]
        explanation = "A final account cannot yet be selected. Resolve the stated information gaps, then apply the conditions attached to each candidate."
    else:
        basis = [
            "The current evidence does not support a bounded set of defensible account candidates.",
            "No account or arbitrary shortlist is assigned; review or further interpretation is required.",
        ]
        explanation = "The service cannot support an account finding from the current evidence. " + assessment.gaps[0].question
    # Quote chunks are exact substrings, allowing the full 6,000-character input
    # limit without weakening the public contract's per-quote size constraint.
    quotes = [line.description[i:i + 1000].strip() for i in range(0, len(line.description), 1000)]
    return ProposedDecision(
        input_index=index, invoice_id=line.invoice_id,
        status="decided" if level == "high" else "abstained",
        account=decision.account if level == "high" else None,
        candidate_accounts=candidates,
        confidence=Confidence(level=level, basis=basis),
        decision_source="model_assisted" if model_evidence else "rules", requires_review=bool(reasons),
        review_reasons=list(dict.fromkeys(reasons)), explanation=explanation[:1000],
        policy_refs=list(dict.fromkeys(refs)), matched_rule_ids=list(dict.fromkeys(trace)),
        missing_information=assessment.gaps,
        evidence=model_evidence or DecisionEvidence(
            policy_version=catalog.policy_version, policy_sha256=catalog.policy_sha256,
            vendor_status="known_from_snapshot" if known_vendor else "no_prior_in_snapshot",
            input_quotes=[quote for quote in quotes if quote], history_invoice_ids=[], model=None, usage=TokenUsage(),
        ),
    )


class ConfidenceEngine:
    """Raw invoice -> recognition -> policy findings -> approved response contract."""
    def __init__(self, history: HistoryStore, catalog=None):
        self.history = history
        self.catalog = catalog or load_catalog()
        if self.catalog.review_status != "approved":
            raise ValueError("Confidence assignment requires an approved catalog")

    def code_line(self, line: InvoiceLine, index=0) -> ProposedDecision:
        recognition = recognize(line)
        return assess_facts(
            line, recognition.facts, self.history.known_vendor(line), catalog=self.catalog,
            index=index, recognition_status=recognition.status,
            recognition_rule_ids=recognition.matched_rule_ids,
        )

    def code(self, request: CodeRequest, request_id=None) -> ProposedResponse:
        response = ProposedResponse(
            contract_version="0.2", ruleset_version=self.catalog.ruleset_version,
            request_id=request_id or str(uuid4()),
            results=[self.code_line(line, i) for i, line in enumerate(request.lines)],
        )
        # Validate real generated responses against inputs, not merely fixtures.
        return validate_exchange(request, response, self.catalog)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Phase 3 confidence and candidates: offline, no model calls.")
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--history", type=Path, default=ROOT / "ap_history.csv")
    parser.add_argument("--cache-dir", type=Path, default=ROOT / ".cache")
    args = parser.parse_args(argv)
    try:
        request = CodeRequest.model_validate_json(args.input.read_text(encoding="utf-8-sig"))
        engine = ConfidenceEngine(HistoryStore(args.history, args.cache_dir))
        response = engine.code(request)
        output = response.model_dump_json(indent=2) + "\n"
        if args.output:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(output, encoding="utf-8")
            counts = {level: sum(result.confidence.level == level for result in response.results)
                      for level in ("high", "tentative", "unresolved")}
            print(f"Phase 3: wrote {len(response.results)} validated results to {args.output}. "
                  f"Confidence counts: {json.dumps(counts)}. Model calls: 0.")
        else:
            print(output, end="")
    except (ValidationError, ValueError, OSError) as exc:
        parser.exit(2, f"Phase 3 input/configuration error: {exc}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

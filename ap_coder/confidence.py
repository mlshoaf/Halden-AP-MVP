"""Assign account confidence from policy gaps, independent of the model's self-rating."""
from .assessment import RuleAssessment
from .catalog import RuleCatalog
from .contract import LABELS, DecisionEvidence, FiveConfidence, ReviewDecision
from .models import Candidate, Decision, Facts, InvoiceLine, TokenUsage
from .rules import decide


def choose_confidence(decision: Decision, assessment: RuleAssessment, support_kind="interpreted"):
    """No candidate ranking: excessive/unsupported alternatives remain unresolved."""
    if not isinstance(decision, Decision):
        raise TypeError("Only an accounting decision can receive account confidence; processing errors cannot")
    if not assessment.account_gaps:
        if decision.status != "decided":
            return 1, []
        direct = support_kind == "direct" and not any("proxy" in note.casefold() for note in assessment.assumptions)
        return (5 if direct else 4), []
    by_account: dict[str, Candidate] = {}
    for candidate in assessment.candidates:
        previous = by_account.get(candidate.account)
        if previous:
            conditions = list(dict.fromkeys([previous.basis, candidate.basis]))
            combined = " OR ".join(conditions)
            if len(combined) > 1000:
                return 1, []  # Do not truncate an eligibility condition.
            by_account[candidate.account] = Candidate(
                account=candidate.account, basis=combined,
                policy_refs=list(dict.fromkeys(previous.policy_refs + candidate.policy_refs)),
            )
        else:
            by_account[candidate.account] = candidate
    if 1 <= len(by_account) <= 3:
        # Numeric order is stable and explicitly carries no likelihood ranking.
        return (3 if len(by_account) == 1 else 2), [by_account[key] for key in sorted(by_account)]
    return 1, []


def assess_facts(line: InvoiceLine, facts: Facts, known_vendor: bool, *, catalog: RuleCatalog,
                 index=0, model_evidence: DecisionEvidence | None = None,
                 typed_gaps=(), support_kind="interpreted") -> ReviewDecision:
    """Assess established facts and any unresolved policy conditions."""
    catalog = catalog.at(line.invoice_date)
    trace = []
    assessment = RuleAssessment()
    decision = decide(line, facts, known_vendor, index,
                      catalog=catalog, trace=trace, assessment=assessment, typed_gaps=typed_gaps)
    level, candidates = choose_confidence(decision, assessment, support_kind)
    reasons = list(decision.review_reasons)
    refs = list(decision.policy_refs)
    if level < 4:
        if not assessment.gaps:
            assessment.require("purchase_nature", "What evidence establishes the purchased goods or services and their business purpose?")
        reasons.append("insufficient_information")
        refs.append("1.3")
        trace.append("SAFE-UNCERTAIN")
        if candidates:
            reasons.append("ambiguous_classification")
    if level >= 4:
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
        if level == 5:
            basis.append("The interpreter reports direct textual support; this is an evidence category, not independently verified accuracy.")
        explanation = decision.explanation
        if len(explanation) > 1000:
            summary = facts.purchase_summary.strip()
            notes = explanation[len(summary):].strip() if explanation.startswith(summary) else explanation
            explanation = summary[:240] + "... " + notes[:750]
    elif candidates:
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
    return ReviewDecision(
        input_index=index, invoice_id=line.invoice_id,
        status="decided" if level >= 4 else "abstained",
        account=decision.account if level >= 4 else None,
        candidate_accounts=candidates,
        confidence=FiveConfidence(level=level, label=LABELS[level], basis=basis),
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

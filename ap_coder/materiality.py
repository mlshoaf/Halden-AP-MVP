"""Typed model gaps assessed against invoice facts and the approved policy."""
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

from pydantic import Field

from .models import Facts, PolicyRef, StrictModel, Text
from .rules import SERVICE_NATURES, exceeds_calendar_months

MATERIALITY_VERSION = "materiality-2"
GapField = Literal["purchase_nature", "purchase_use", "service_period", "advance_payment",
                   "useful_life_over_year", "asset_is_capitalized", "attendee_count",
                   "original_treatment", "mixed_purchase", "other"]


class Uncertainty(StrictModel):
    field: GapField
    question: Text


class ReviewFacts(Facts):
    support_kind: Literal["direct", "interpreted"]
    uncertainties: list[Uncertainty] = Field(max_length=12)


class MaterialityFinding(StrictModel):
    field: GapField
    question: Text
    outcome: Literal["not_material", "resolved", "account", "review_control"]
    explanation: Text
    policy_refs: list[PolicyRef] = Field(min_length=1)


@dataclass
class MaterialityResult:
    facts: Facts
    findings: list[MaterialityFinding]
    # Typed gaps delegated to existing policy branches, not erased by a generic veto.
    delegated: list[Uncertainty]


def assess_materiality(line, facts: ReviewFacts, catalog) -> MaterialityResult:
    catalog = catalog.at(line.invoice_date)
    rules = {rule.rule_id: rule for rule in catalog.rules}
    limit = Decimal(rules["PRE-QUALIFY"].parameters["amount_gte_usd"])
    months = int(rules["PRE-QUALIFY"].parameters["duration_months_strictly_greater_than"])
    memo = line.invoice_date >= rules["MEM-CAP"].effective_from
    cap = Decimal(rules["MEM-CAP"].parameters["capitalization_threshold_usd"] if memo
                  else rules["CAP-UNIT"].parameters["base_unit_threshold_usd"])
    findings, delegated = [], []
    # Preserve unknown legacy gaps. Only exact duplicate typed questions can be removed.
    questions = {gap.question for gap in facts.uncertainties}
    blocking = [question for question in facts.missing_information if question not in questions]
    for gap in facts.uncertainties:
        outcome, reason, refs = "account", "This fact could change the account or has no verified nonmaterial treatment.", ["1.2", "1.3"]
        # Establish applicability before testing whether a value is missing. Unknown
        # purchase substance and credits retain conservative handling below.
        inapplicable = None
        if facts.nature != "unknown" and line.amount >= 0:
            if gap.field == "attendee_count" and facts.nature != "entertainment":
                inapplicable = ("Attendee count applies to the client-entertainment review control, not this supported purchase nature.", ["5.3"])
            elif gap.field == "useful_life_over_year" and facts.nature not in {"office_equipment", "plant_equipment"}:
                inapplicable = ("The equipment useful-life test does not apply to this supported purchase nature.", ["3.1", "3.2"])
            elif gap.field == "asset_is_capitalized" and facts.nature != "asset_service":
                inapplicable = ("Associated-asset status is required for costs bringing an asset into service, not this supported purchase nature.", ["3.3"])
            elif gap.field in {"service_period", "advance_payment"} and facts.nature not in SERVICE_NATURES:
                inapplicable = ("The service-prepayment test does not apply to this supported non-service treatment.", ["4.1"])
            elif gap.field == "original_treatment":
                inapplicable = ("Original credit coding is not required for a positive purchase line.", ["1.2", "1.3"])
        if inapplicable:
            outcome = "not_material"
            reason, refs = inapplicable
        elif gap.field in {"service_period", "advance_payment"} and facts.nature in SERVICE_NATURES and line.amount >= 0:
            if line.amount < limit:
                outcome, reason, refs = "not_material", f"USD {line.amount} is below the USD {limit} prepaid threshold; expense the supported service nature regardless of duration or advance terms.", ["4.2"]
            elif facts.advance_payment is False:
                outcome, reason, refs = "not_material", "Explicit arrears terms exclude advance-payment treatment.", ["4.1"]
            elif line.service_start and not exceeds_calendar_months(line.service_start, line.service_end, months):
                outcome, reason, refs = "not_material", "The supplied service period does not exceed the prepaid duration threshold.", ["4.2"]
            elif gap.field == "service_period" and line.service_start:
                outcome, reason, refs = "resolved", "Both service dates are supplied; duration is calculated in code.", ["4.1", "4.2"]
            elif gap.field == "advance_payment" and (facts.advance_payment is True or (line.service_start and line.service_start > line.invoice_date)):
                outcome, reason, refs = "resolved", "Advance treatment is established by explicit terms or the approved future-service-start proxy; the policy engine records which applies.", ["4.1"]
            else:
                reason, refs = "At this amount, payment timing or duration could change service expense to prepaid treatment.", ["4.1", "4.2"]
                delegated.append(gap)
        elif gap.field == "useful_life_over_year" and facts.nature in {"office_equipment", "plant_equipment"} and line.amount >= 0:
            refs = ["3.1", "3.2"] + (["A.1"] if memo else [])
            if line.unit_price < cap:
                outcome, reason = "not_material", f"Unit cost USD {line.unit_price} is below the applicable USD {cap} capitalization threshold."
            elif facts.useful_life_over_year is not None:
                outcome, reason = "resolved", "A useful-life fact was supplied; the policy engine applies it."
            else:
                reason = "Useful life can change equipment expense to fixed-asset treatment at this unit cost."
                delegated.append(gap)
        elif gap.field == "asset_is_capitalized" and facts.nature == "asset_service" and line.amount >= 0:
            refs = ["3.3"]
            if facts.asset_is_capitalized is True:
                outcome, reason = "resolved", "The associated asset is identified as capitalized."
            else:
                reason = "Associated-asset treatment must be established before applying the asset account."
                delegated.append(gap)
        elif gap.field == "attendee_count" and facts.nature == "entertainment":
            refs = ["5.3"]
            if facts.attendee_count:
                outcome, reason = "resolved", "Attendee count is available for the per-person review check."
            else:
                outcome, reason = "review_control", "Attendee count affects the entertainment review threshold, not the established expense nature."
                delegated.append(gap)
        elif gap.field == "original_treatment" and line.amount < 0:
            reason = "A credit's small or negative amount does not establish the original account."
        if outcome == "account" and gap not in delegated:
            blocking.append(gap.question)
        findings.append(MaterialityFinding(field=gap.field, question=gap.question, outcome=outcome,
                                          explanation=reason, policy_refs=refs))

    # An explicit nature/use uncertainty is never cleared just because a threshold is low.
    nature_gaps = {"purchase_nature", "purchase_use", "mixed_purchase", "other"}
    explained_uncertainty = bool(facts.uncertainties) and not blocking and not any(
        gap.field in nature_gaps for gap in facts.uncertainties)
    payload = {key: getattr(facts, key) for key in Facts.model_fields}
    payload["missing_information"] = list(dict.fromkeys(blocking))
    payload["uncertain"] = facts.uncertain and not explained_uncertainty
    return MaterialityResult(Facts.model_validate(payload), findings, delegated)

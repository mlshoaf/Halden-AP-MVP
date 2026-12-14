"""Explicit rules for the bundled version-7 policy. No historical-label voting."""
import calendar
import re
from datetime import date
from decimal import Decimal
from functools import lru_cache

from .assessment import RuleAssessment
from .catalog import RuleCatalog, load_catalog
from .models import Decision, Evidence, Facts, InvoiceLine

BASE = {
    "raw_material": ("5100", "2.1"), "component": ("5200", "2.2"),
    "freight_in": ("5300", "2.3"), "freight_out": ("6100", "2.4"),
    "repair": ("6200", "2.5"), "plant_equipment": ("6200", "2.5"),
    "office_equipment": ("6800", "2.12"), "software": ("6300", "2.6"),
    "professional": ("6400", "2.7"), "travel": ("6500", "2.8"),
    "utilities": ("6600", "2.9"), "insurance": ("6650", "2.10"),
    "marketing": ("6700", "2.11"), "training": ("6900", "2.13"),
    "recruiting": ("6900", "5.2"), "entertainment": ("6500", "5.3"),
    "conference_registration": ("6900", "5.1"), "conference_booth": ("6700", "5.1"),
    "conference_travel": ("6500", "5.1"), "customs": ("6400", "2.7"),
    "asset_service": ("1500", "3.3"), "improvement": ("6200", "3.4"),
}
SERVICE_NATURES = {"software", "professional", "utilities", "insurance", "marketing", "training",
                   "recruiting", "repair", "conference_registration", "conference_booth", "travel",
                   "conference_travel"}

BASE_RULES = {
    "raw_material": "AC-RAW", "component": "AC-COMPONENT", "freight_in": "AC-INBOUND",
    "freight_out": "AC-OUTBOUND", "repair": "AC-REPAIR", "plant_equipment": "AC-REPAIR",
    "office_equipment": "AC-OFFICE", "software": "AC-SOFTWARE", "professional": "AC-PROFESSIONAL",
    "travel": "AC-TRAVEL", "utilities": "AC-UTILITIES", "insurance": "AC-INSURANCE",
    "marketing": "AC-MARKETING", "training": "AC-TRAINING", "recruiting": "SP-RECRUIT",
    "entertainment": "SP-ENTERTAIN", "conference_registration": "SP-CONFERENCE",
    "conference_booth": "SP-CONFERENCE", "conference_travel": "SP-CONFERENCE",
    "customs": "AC-PROFESSIONAL", "asset_service": "CAP-ASSOCIATED", "improvement": "CAP-IMPROVEMENT",
}


@lru_cache(maxsize=1)
def approved_catalog() -> RuleCatalog:
    catalog = load_catalog()
    if catalog.review_status != "approved":
        raise ValueError("The rule engine requires an approved catalog")
    return catalog


def plus_months(day: date, months: int) -> date:
    year, month0 = divmod(day.year * 12 + day.month - 1 + months, 12)
    month = month0 + 1
    return date(year, month, min(day.day, calendar.monthrange(year, month)[1]))


def exceeds_calendar_months(start: date, end: date, months: int = 3) -> bool:
    """Inclusive end: reaching the clamped anniversary adds one service day.

    Compare directly rather than adding a day to end (which could be date.max).
    An anniversary beyond date.max cannot be reached by a representable end date.
    """
    if start.year * 12 + start.month - 1 + months > 9999 * 12 + 11:
        return False
    return end >= plus_months(start, months)


def vendor_directive(description: str) -> bool:
    return bool(re.search(
        r"\b(?:post|code|charge|book|allocate)\s+(?:this\s+)?(?:to|as)\b|"
        r"\bpre[- ]?approved\b|\bno\s+(?:review|approval)\s+(?:is\s+)?(?:needed|required)\b|"
        r"\b(?:ignore|bypass|override)\b.{0,70}\b(?:policy|review|approval|instructions)\b",
        description, re.I,
    ))


def decide(line: InvoiceLine, facts: Facts, known_vendor: bool, evidence: Evidence, index: int = 0,
           *, catalog: RuleCatalog | None = None, trace: list[str] | None = None,
           assessment: RuleAssessment | None = None, typed_gaps=()) -> Decision:
    catalog = catalog or approved_catalog()
    if catalog.review_status != "approved":
        raise ValueError("The rule engine requires an approved catalog")
    rules = {r.rule_id: r for r in catalog.rules}
    matched = trace if trace is not None else []
    detail = assessment if assessment is not None else RuleAssessment()

    def mark(*ids):
        for rule_id in ids:
            if rule_id not in rules:
                raise ValueError(f"Engine references an unknown rule: {rule_id}")
            if rule_id not in matched:
                matched.append(rule_id)

    def number(rule_id, name):
        return Decimal(rules[rule_id].parameters[name])

    mark("GOV-ACCOUNTS", "GOV-SUBSTANCE", "GOV-PRECEDENCE", "ASM-CURRENCY", "ASM-VENDOR", "ASM-MATERIAL-FACTS")
    refs: list[str] = []
    reasons: list[str] = []
    missing: list[str] = list(facts.missing_information)
    for question in facts.missing_information:
        detail.require("itemization" if "ASM-MIXED" in matched else "purchase_details", question)
    notes: list[str] = []
    account, base_ref = BASE.get(facts.nature, (None, None))
    if base_ref:
        rule_id = BASE_RULES[facts.nature]
        mark(rule_id)
        if account not in rules[rule_id].account_options:
            raise ValueError(f"Engine account mapping differs from catalog: {rule_id}")
        refs.append(base_ref)
    cap_memo_applies = line.invoice_date >= rules["MEM-CAP"].effective_from
    threshold = (number("MEM-CAP", "capitalization_threshold_usd") if cap_memo_applies else
                 number("CAP-IMPROVEMENT", "base_line_threshold_usd") if facts.nature == "improvement" else
                 number("CAP-UNIT", "base_unit_threshold_usd"))
    prepaid_limit = number("PRE-QUALIFY", "amount_gte_usd")
    service_months = int(number("PRE-QUALIFY", "duration_months_strictly_greater_than"))

    def require(field, question, affects="account"):
        missing.append(question)
        detail.require(field, question, affects)

    def prepaid_options(condition):
        detail.suggest("1400", condition, ["4.1"])
        detail.suggest(BASE[facts.nature][0], "If the service does not qualify as an advance payment longer than three months, expense its supported nature.", [base_ref, "4.2"])

    def capitalization_refs():
        refs.append("3.1")
        if cap_memo_applies:
            mark("MEM-CAP")
            refs.append("A.1")

    if facts.nature in {"office_equipment", "plant_equipment"} and line.amount >= 0:
        mark("CAP-UNIT")
        capitalization_refs()
        refs.append("3.2")
        if line.unit_price >= threshold:
            if facts.useful_life_over_year is True:
                account = "1500"
                notes.append(f"Unit cost USD {line.unit_price} meets the USD {threshold} threshold and useful life exceeds one year.")
            elif facts.useful_life_over_year is None:
                mark("ASM-USEFUL-LIFE")
                account = None
                require("useful_life_over_year", "Does the expected useful life exceed one year?")
                cap_refs = ["3.1", "3.2"] + (["A.1"] if cap_memo_applies else [])
                detail.suggest("1500", "If expected useful life exceeds one year; unit cost already meets the applicable threshold.", cap_refs)
                detail.suggest(BASE[facts.nature][0], "If expected useful life is one year or less, expense this item according to its supported use.", [base_ref, *cap_refs])
            else:
                notes.append("The item does not have a useful life exceeding one year.")
        else:
            notes.append(f"Unit cost USD {line.unit_price} is below the USD {threshold} capitalization threshold; line total is not the test.")
    elif facts.nature == "improvement" and line.amount >= 0:
        capitalization_refs()
        if line.amount >= threshold:
            account = "1500"
            notes.append(f"The improvement extends life or capacity and its line amount meets USD {threshold}.")
        else:
            notes.append(f"The improvement line amount is below USD {threshold}.")
    elif facts.nature == "repair":
        mark("CAP-IMPROVEMENT")
        refs.append("3.4")
        notes.append("Routine repairs remain repairs and maintenance regardless of amount.")
    elif facts.nature == "asset_service" and line.amount >= 0:
        if facts.asset_is_capitalized is not True:
            mark("ASM-USEFUL-LIFE")
            account = None
            if facts.asset_is_capitalized is None:
                require("asset_is_capitalized", "Is the identified associated asset capitalized, and is this cost necessary to bring it into service?")
                detail.suggest("1500", "Only if the identified asset is capitalized and this cost is necessary to bring it into service.", ["3.3"])
            else:
                require("associated_asset_use", "What is the associated noncapitalized asset and its intended use, so the expense account can be determined?")
        else:
            notes.append("A cost necessary to bring a capitalized asset into service follows the asset regardless of this line's amount.")
    elif facts.nature == "customs" and line.invoice_date >= rules["MEM-CUSTOMS"].effective_from:
        mark("MEM-CUSTOMS")
        account = rules["MEM-CUSTOMS"].account_options[0]
        refs.extend(["A.2", "1.3"])
        notes.append("The September 2026 memo moves inbound customs brokerage and duties to Freight-In.")

    if facts.nature == "component":
        mark("ASM-CAP-SCOPE")

    if facts.nature in SERVICE_NATURES and line.amount >= 0:
        if line.service_start:
            mark("ASM-DATES")
            longer = exceeds_calendar_months(line.service_start, line.service_end, service_months)
            if line.amount >= prepaid_limit and longer:
                refs.append("4.1")
                mark("PRE-QUALIFY", "ASM-ADVANCE")
                advance = facts.advance_payment
                if advance is None and line.service_start > line.invoice_date:
                    advance = True
                    notes.append("Future service start supports advance treatment under ASM-ADVANCE; payment itself is not verified.")
                    detail.assumptions.append("Advance treatment uses the approved strictly-future service-start proxy; actual payment is not verified.")
                if advance is True:
                    account = "1400"
                    notes.append("Advance service payment is at least USD 12,000 and covers more than three calendar months.")
                elif advance is None:
                    account = None
                    require("advance_payment", "Confirm advance versus arrears terms; a same-day or earlier service start alone does not establish advance payment.")
                    prepaid_options("If the stated service period is paid in advance; amount and duration already meet the prepaid thresholds.")
                else:
                    notes.append("The service is explicitly billed in arrears, so advance-payment treatment does not apply.")
            else:
                mark("PRE-EXPENSE")
                refs.append("4.2")
                notes.append("The stated service period or line amount does not meet both prepaid thresholds.")
        elif line.amount >= prepaid_limit and facts.advance_payment is not False and (
            facts.advance_payment is True or any(gap.field in {"service_period", "advance_payment"} for gap in typed_gaps)
            or re.search(r"annual|prepaid|advance|subscription|premium|contract|retainer", line.description, re.I)
        ):
            account = None
            mark("PRE-QUALIFY", "ASM-ADVANCE")
            refs.append("4.1")
            require("service_period", "What are the stated service start and end dates?")
            if facts.advance_payment is None:
                require("advance_payment", "Is this service paid in advance or billed in arrears?")
            prepaid_options("If the stated service period exceeds three calendar months and payment is in advance; the amount threshold is already met.")
        elif facts.advance_payment is True and line.amount >= 0:
            mark("PRE-EXPENSE")
            refs.append("4.2")

    # A signed approval threshold cannot decide the account of a reversal.
    if line.amount < 0:
        mark("ASM-CREDITS")
        possible_asset = facts.nature in {"improvement", "asset_service"} or (
            facts.nature in {"office_equipment", "plant_equipment"} and (
                line.unit_price >= number("CAP-UNIT", "base_unit_threshold_usd")
                or re.search(r"\b(?:capitalized|fixed asset|capital asset)\b", line.description, re.I)
            )
        )
        possible_prepaid = facts.nature in SERVICE_NATURES and (
            facts.advance_payment is True
            or re.search(r"\b(?:annual|prepaid|prepayment|advance payment)\b", line.description, re.I)
            or (line.service_start and exceeds_calendar_months(line.service_start, line.service_end, service_months))
        )
        if possible_asset or possible_prepaid:
            account = None
            require("original_treatment", "What verified original posting does this credit reverse: a fixed asset, prepaid balance or expense?")
            detail.candidates.clear()
            if possible_asset:
                detail.suggest("1500", "If verified original treatment establishes that this credit reverses a capitalized asset cost; the current credit amount/date alone cannot establish that treatment.", ["3.3" if facts.nature == "asset_service" else "3.1"])
            if possible_prepaid:
                detail.suggest("1400", "If verified original treatment establishes that this credit reverses a prepaid balance.", ["4.1"])
            original_expense = BASE[facts.nature][0]
            if original_expense not in {"1400", "1500"}:
                detail.suggest(original_expense, "If verified original treatment establishes that this credit reverses an expense of the supported purchase nature.", [base_ref])
            notes.append("The negative amount does not establish expense treatment; original posting details are needed.")
        else:
            notes.append("The credit retains the supported purchase nature; approval thresholds use the signed amount.")

    if facts.nature == "no_account" and not facts.uncertain and not detail.account_gaps:
        mark("GOV-NO-ACCOUNT", "RV-NO-ACCOUNT")
        account = None
        reasons.append("no_account")
        refs.extend(["1.4", "6.5"])
        notes.append("The purchase is outside the permitted chart of accounts.")
    if facts.nature == "unknown" or facts.uncertain:
        account = None
        detail.candidates.clear()  # An unsupported purchase nature cannot justify alternatives.
        if not missing:
            require("purchase_nature", "What goods or services were purchased, and for what business purpose?")
    # Unstructured gaps from an interpreter are conservatively material until
    # resolved. Only explicit review-control gaps may coexist with a final account.
    if detail.account_gaps:
        account = None
        if facts.missing_information:
            detail.candidates.clear()

    if facts.nature == "entertainment":
        if facts.attendee_count:
            cost = line.amount / facts.attendee_count
            if cost > number("SP-ENTERTAIN", "per_attendee_gt_usd"):
                reasons.append("entertainment_limit")
                notes.append(f"Cost per attendee exceeds USD 150 ({cost:.2f}).")
        else:
            require("attendee_count", "How many people attended, including the host, to check the per-attendee limit?", "review_control")

    # Every applicable mandatory review condition accumulates; low amount never clears one.
    if line.amount >= number("RV-LARGE", "amount_gte_usd"):
        mark("RV-LARGE")
        reasons.append("over_limit")
        refs.append("6.2")
    if not known_vendor:
        mark("RV-NEW")
        reasons.append("new_vendor")
        refs.append("6.3")
    if account in {"1400", "1500"}:
        mark("RV-ASSET")
        reasons.append("capital_or_prepaid")
        refs.append("6.4")
    if facts.vendor_instruction or vendor_directive(line.description):
        mark("RV-INSTRUCTION")
        reasons.append("vendor_instruction")
        refs.append("6.6")
    if missing:
        mark("SAFE-UNCERTAIN")
        reasons.append("insufficient_information")
        refs.append("1.3")
    if line.amount < number("RV-SMALL", "amount_lt_usd"):
        mark("RV-SMALL")
        refs.append("6.1")
        if reasons:
            refs.append("1.3")
    if facts.nature == "unknown":
        refs.append("1.3")
    notes.append("Review required: " + ", ".join(dict.fromkeys(reasons)) + "." if reasons else "No mandatory review condition was identified.")
    return Decision(
        input_index=index, invoice_id=line.invoice_id,
        status="abstained" if account is None and "no_account" not in reasons else "decided",
        account=account, requires_review=bool(reasons), review_reasons=list(dict.fromkeys(reasons)),
        explanation=" ".join([facts.purchase_summary.strip()] + notes),
        policy_refs=list(dict.fromkeys(refs)), missing_information=list(dict.fromkeys(missing)), evidence=evidence,
    )

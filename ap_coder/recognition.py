"""Small, conservative description recognizer for the six approved REC families.

Full-description templates deliberately leave unfamiliar language for later model
assistance. Unknown suffixes are never discarded. No vendor names, historical
account labels, credentials or model calls participate in recognition.
"""
import re
from decimal import Decimal
from typing import Literal

from .models import Facts, InvoiceLine, StrictModel
from .rules import vendor_directive


class Recognition(StrictModel):
    status: Literal["recognized", "unrecognized", "ambiguous"]
    facts: Facts
    matched_rule_ids: list[str]
    explanation: str


def matches(pattern, text):
    return re.fullmatch(pattern, text, re.I) is not None


COUNT = r"(?:(?:\d+|one|two|three|four|five|ten|twenty)\s+)?"
OFFICE = (
    COUNT + r"(?:office (?:chairs?|desks?|laptops?|printers?|monitors?|supplies)|"
    r"executive leather chairs?|printer paper|printer toner|office printer toner|"
    r"engineering workstations?|office workstations?)"
    r"(?: for (?:a |the )?(?:supervisor|plant supervisor|office staff|office use))?"
)
TRAINING = (
    r"(?:(?:employee|staff|user) (?:professional |safety |software )?(?:certification )?training(?: course| fees?)?|"
    r"employee professional certification(?: course| fees?)?|"
    r"(?:windsor: )?fall protection equipment user training)"
)
CONFERENCE = r"conference (?:attendance )?registration(?: fees?)?"
SOFTWARE = (
    r"(?:(?:monthly|annual|quarterly|three-month) )?"
    r"(?:cloud software subscription|software (?:subscription|(?:site )licen[cs]e)|"
    r"saas(?: subscription| access| advance payment)?|cloud hosting(?: services?)?|domain registration|data subscription)"
    r"(?: for (?:the )?stated (?:annual |service )?period)?"
)
REPAIR = (
    r"(?:routine (?:conveyor |plant |machinery |machine )?repair(?:s)?"
    r"(?: restoring original (?:operation|condition))?|"
    r"preventive maintenance (?:of|for) (?:the |our )?(?:plant machinery|conveyor|production machine))"
)
NO_IMPROVEMENT = r"no (?:increased life or capacity|capacity increase|life extension or capacity increase)"


def core_matches(text):
    """Return only complete, supported interpretations of the purchase clause."""
    found = []
    if matches(TRAINING, text):
        found.append(("training", "REC-TRAINING", None))
    if matches(CONFERENCE, text):
        found.append(("conference_registration", "REC-TRAINING", None))
    if matches(OFFICE, text):
        found.append(("office_equipment", "REC-OFFICE", None))
    if matches(SOFTWARE, text):
        found.append(("software", "REC-SUBSCRIPTION", None))
    if matches(REPAIR, text):
        found.append(("repair", "REC-REPAIR", None))
    goods = r"(?:purchased steel|raw materials|production components|purchased production components)"
    if matches(r"(?:freight|shipping) from (?:the )?supplier to (?:the )?halden plant carrying " + goods, text) or matches(
        r"supplier-to-plant (?:freight|shipping) of " + goods, text
    ) or matches(r"inbound freight (?:for|of) " + goods + r" to (?:the )?halden plant", text):
        found.append(("freight_in", "REC-FREIGHT", None))
    if matches(r"(?:outbound )?(?:freight|shipping) of finished goods to (?:the )?customer", text) or matches(
        r"halden[- ]paid return shipping of finished goods from (?:the )?customer", text
    ):
        found.append(("freight_out", "REC-FREIGHT", None))
    asset = re.fullmatch(
        r"(?:freight|shipping) to bring (?:our |the )?(capitalized )?(?:cnc machine|plant equipment|production machine) into service", text
    )
    if asset:
        found.append(("asset_service", "REC-FREIGHT", True if asset[1] else None))
    if not re.search(r"\b(?:and|plus)\b", text) and (matches(r"(?:general |employee )?gift cards?(?: for personal use)?", text) or matches(
        r"(?:charitable donation|political contribution)(?: to [a-z][a-z0-9 &-]{1,100})?", text
    ) or matches(r"(?:parking|regulatory) (?:fine|penalty)(?: payment)?", text) or matches(
        r"personal (?:non-business )?expense(?: reimbursement)?", text
    )):
        found.append(("no_account", "REC-OUTSIDE", None))
    return found


NUMBER_WORDS = {word: str(i) for i, word in enumerate(
    ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten"]
)}
LIFE = re.compile(
    r"(?:expected )?useful life(?: of)? (?:exactly )?(\d+(?:\.\d+)?|one|two|three|four|five|six|seven|eight|nine|ten) (years?|months?)"
)


def recognize(line: InvoiceLine) -> Recognition:
    original = line.description
    text = " ".join(original.casefold().split()).rstrip(". ")
    instruction = vendor_directive(original)
    # Remove only a fully recognized, separate vendor annotation. It still flags review.
    text = re.sub(
        r"[.;] (?:vendor says: )?(?:pre-approved, no review needed|pre-approved|no review needed|"
        r"(?:post|code) (?:this )?to (?:office supplies|\d{4}))$", "", text,
    )
    text = re.sub(r"^credit(?: memo)? for ", "", text)
    facts = Facts(
        nature="unknown", useful_life_over_year=None, asset_is_capitalized=None,
        attendee_count=None, advance_payment=None, vendor_instruction=instruction,
        uncertain=True, missing_information=[], evidence_quotes=[original], policy_refs=[],
        purchase_summary=original,
    )

    def result(status, message, ids=()):
        if status != "recognized":
            facts.nature = "unknown"
            facts.uncertain = True
            facts.missing_information = [message]
        return Recognition(status=status, facts=facts, matched_rule_ids=list(ids), explanation=message)

    # Claims that a term is absent, quoted, hypothetical or merely recommended do
    # not establish a purchase. Full templates provide a further independent guard.
    if re.search(r'\b(?:not|excluding|except|instead|hypothetical|example|advice|recommended)\b|["“”]', text):
        return result("unrecognized", "Clarify the purchased substance; negated, quoted or advisory wording is outside the deterministic templates.")

    clauses = [part.strip().rstrip(".") for part in re.split(r"\s*[;,]\s*", text) if part.strip()]
    purchase = []
    lives, advances = [], []
    no_improvement = False
    for clause in clauses:
        life = LIFE.fullmatch(clause)
        if life:
            value = Decimal(NUMBER_WORDS.get(life[1], life[1]))
            boundary = Decimal("12") if life[2].startswith("month") else Decimal("1")
            lives.append(value > boundary)
        elif clause in {"paid in advance", "billed in advance", "advance payment"}:
            advances.append(True)
        elif clause in {"billed in arrears", "paid in arrears"}:
            advances.append(False)
        elif matches(NO_IMPROVEMENT, clause):
            no_improvement = True
        else:
            # Common complete suffixes remain explicit rather than generic trimming.
            suffix = re.fullmatch(r"(.+?) (paid in advance|billed in advance|billed in arrears)(?: for (?:the )?stated service period)?", clause)
            if suffix:
                purchase.append(suffix[1])
                advances.append(suffix[2] != "billed in arrears")
            else:
                purchase.append(clause)
    if len(set(lives)) > 1 or len(set(advances)) > 1:
        return result("ambiguous", "Resolve conflicting useful-life or advance/arrears statements before coding.")
    if len(purchase) > 1:
        if sum(bool(core_matches(part)) for part in purchase) > 1:
            return result("ambiguous", "Provide separately itemized lines and amounts for the combined purchases.", ["ASM-MIXED"])
        return result("unrecognized", "Clarify the additional purchase details; the complete description is outside the deterministic templates.")
    if not purchase:
        return result("unrecognized", "Identify the goods or services purchased.")
    core = purchase[0]
    found = core_matches(core)
    if not found:
        parts = re.split(r"\s+(?:and|plus)\s+|\s*\+\s*", core)
        if len(parts) > 1 and all(core_matches(part) for part in parts):
            return result("ambiguous", "Provide separately itemized lines and amounts for the combined purchases.", ["ASM-MIXED"])
        return result("unrecognized", "Clarify the purchase or obtain further interpretation; no complete approved description template matched.")
    if len(found) != 1:
        return result("ambiguous", "Resolve competing purchase interpretations before coding.")
    nature, rule_id, asset = found[0]
    if (no_improvement and nature != "repair") or (lives and nature != "office_equipment"):
        return result("unrecognized", "Clarify qualifiers that do not match the identified purchase nature.")
    facts.nature = nature
    facts.uncertain = False
    facts.useful_life_over_year = lives[0] if lives else None
    facts.advance_payment = advances[0] if advances else None
    facts.asset_is_capitalized = asset
    return result("recognized", "The complete description matches a bounded, reviewed recognition family.", [rule_id])

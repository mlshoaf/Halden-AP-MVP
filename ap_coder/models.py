"""Public contract and the deliberately narrow model-to-rules contract."""
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

ACCOUNTS = {
    "1400": "Prepaid Expenses", "1500": "Fixed Assets", "5100": "Raw Materials",
    "5200": "Components and Subassemblies", "5300": "Freight-In", "6100": "Freight-Out",
    "6200": "Repairs and Maintenance", "6300": "Software and Subscriptions",
    "6400": "Professional Fees", "6500": "Travel and Entertainment", "6600": "Utilities",
    "6650": "Insurance", "6700": "Marketing and Advertising",
    "6800": "Office Supplies and Small Equipment", "6900": "Training and Recruiting",
}


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class InvoiceLine(StrictModel):
    invoice_id: str = Field(min_length=1, max_length=120)
    invoice_date: date
    vendor: str = Field(min_length=1, max_length=300)
    description: str = Field(min_length=1, max_length=6000)
    quantity: Decimal = Field(allow_inf_nan=False, max_digits=18, decimal_places=6)
    unit_price: Decimal = Field(ge=0, allow_inf_nan=False, max_digits=18, decimal_places=6)
    amount: Decimal = Field(allow_inf_nan=False, max_digits=18, decimal_places=2)
    service_start: date | None = None
    service_end: date | None = None

    @field_validator("quantity", "unit_price", "amount", mode="before")
    @classmethod
    def reject_booleans(cls, value):
        if isinstance(value, bool):
            raise ValueError("A monetary or quantity value cannot be boolean")
        return value

    @model_validator(mode="after")
    def coherent_values(self):
        if self.quantity == 0:
            raise ValueError("quantity must not be zero")
        calculated = (self.quantity * self.unit_price).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        if calculated != self.amount:
            raise ValueError(f"amount must equal quantity × unit_price rounded to cents ({calculated})")
        if (self.service_start is None) != (self.service_end is None):
            raise ValueError("Provide both service dates or neither")
        if self.service_start and self.service_end < self.service_start:
            raise ValueError("service_end must not precede service_start")
        return self


class CodeRequest(StrictModel):
    lines: list[InvoiceLine] = Field(min_length=1, max_length=100)


Nature = Literal[
    "raw_material", "component", "freight_in", "freight_out", "repair",
    "plant_equipment", "office_equipment", "software", "professional", "travel",
    "utilities", "insurance", "marketing", "training", "recruiting", "entertainment",
    "conference_registration", "conference_booth", "conference_travel", "customs",
    "asset_service", "improvement", "no_account", "unknown",
]


class Facts(StrictModel):
    # No default values: every property is required in OpenAI's strict schema.
    nature: Nature
    useful_life_over_year: bool | None
    asset_is_capitalized: bool | None
    attendee_count: int | None
    advance_payment: bool | None
    vendor_instruction: bool
    uncertain: bool
    missing_information: list[str]
    evidence_quotes: list[str]
    policy_refs: list[str]
    purchase_summary: str


class Usage(StrictModel):
    input_tokens: int = 0
    output_tokens: int = 0
    cached_input_tokens: int = 0


class Evidence(StrictModel):
    policy_version: str
    policy_sha256: str
    retrieved_policy_refs: list[str]
    history_invoice_ids: list[str]
    model: str
    input_quotes: list[str]
    usage: Usage


class Decision(StrictModel):
    input_index: int
    invoice_id: str
    status: Literal["decided", "abstained"]
    account: str | None
    requires_review: bool
    review_reasons: list[str]
    explanation: str
    policy_refs: list[str]
    missing_information: list[str]
    evidence: Evidence


class LineError(StrictModel):
    input_index: int
    invoice_id: str
    status: Literal["error"] = "error"
    error_code: str
    message: str
    retryable: bool


class CodeResponse(StrictModel):
    request_id: str
    results: list[Annotated[Decision | LineError, Field(discriminator="status")]]

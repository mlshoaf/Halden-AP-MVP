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


class TokenUsage(StrictModel):
    input_tokens: int = Field(default=0, ge=0, strict=True)
    output_tokens: int = Field(default=0, ge=0, strict=True)
    cached_input_tokens: int = Field(default=0, ge=0, strict=True)

    @model_validator(mode="after")
    def coherent_usage(self):
        if self.cached_input_tokens > self.input_tokens:
            raise ValueError("Cached tokens cannot exceed input tokens")
        return self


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


Account = Literal["1400", "1500", "5100", "5200", "5300", "6100", "6200", "6300", "6400", "6500", "6600", "6650", "6700", "6800", "6900"]
Text = Annotated[str, Field(min_length=1, max_length=1000)]
PolicyRef = Annotated[str, Field(pattern=r"^(?:[1-6]\.[0-9]+|A\.[12])$")]


class InformationGap(StrictModel):
    field: Text
    affects: Literal["account", "review_control"]
    question: Text


class Candidate(StrictModel):
    account: Account
    basis: Text
    policy_refs: list[PolicyRef] = Field(min_length=1)

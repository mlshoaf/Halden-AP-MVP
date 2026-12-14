"""Phase 1 review catalog. Validates definitions; does not execute recognition rules."""
import hashlib
import json
from pathlib import Path
import re
from datetime import date
from typing import Literal

from pydantic import Field, model_validator

from .models import ACCOUNTS, StrictModel

ROOT = Path(__file__).resolve().parent.parent


class RuleDefinition(StrictModel):
    rule_id: str = Field(pattern=r"^[A-Z]+-[A-Z0-9-]+$")
    title: str = Field(min_length=1)
    kind: Literal["governance", "account", "capitalization", "prepaid", "special", "review", "memo", "assumption", "recognition", "safety"]
    authority: Literal["policy", "implementation_assumption", "recognition_heuristic"]
    policy_refs: list[str]
    required_facts: list[str]
    conditions: list[str] = Field(min_length=1)
    exclusions: list[str]
    outcome: str = Field(min_length=1)
    account_options: list[str]
    review_reasons: list[str]
    parameters: dict[str, str]
    effective_from: date | None
    overrides: list[str]
    examples: list[str] = Field(min_length=1)


class RuleCatalog(StrictModel):
    schema_version: Literal["1"]
    ruleset_version: str
    policy_file: Literal["policy.md"]
    policy_version: Literal["7"]
    policy_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    review_status: Literal["draft", "approved"]
    reviewer: str | None
    reviewed_on: date | None
    facts: dict[str, str]
    policy_review_reasons: list[str]
    system_review_reasons: list[str]
    rules: list[RuleDefinition] = Field(min_length=1)

    @model_validator(mode="after")
    def catalog_integrity(self):
        if self.review_status == "draft" and (self.reviewer is not None or self.reviewed_on is not None):
            raise ValueError("Draft rules must not imply sign-off")
        if self.review_status == "approved" and (not self.reviewer or not self.reviewed_on):
            raise ValueError("Approval requires an identified reviewer and review date")
        ids = [r.rule_id for r in self.rules]
        if len(ids) != len(set(ids)):
            raise ValueError("Duplicate rule IDs")
        reasons = set(self.policy_review_reasons + self.system_review_reasons)
        by_id = {r.rule_id: r for r in self.rules}
        for rule in self.rules:
            if not set(rule.account_options) <= set(ACCOUNTS):
                raise ValueError(f"Unknown account in {rule.rule_id}")
            if not set(rule.required_facts) <= set(self.facts):
                raise ValueError(f"Unknown required fact in {rule.rule_id}")
            if not set(rule.review_reasons) <= reasons:
                raise ValueError(f"Unknown review reason in {rule.rule_id}")
            if rule.authority == "policy" and not rule.policy_refs:
                raise ValueError(f"Policy rule needs a source: {rule.rule_id}")
            if rule.kind == "assumption" and rule.authority != "implementation_assumption":
                raise ValueError("An assumption cannot be presented as a policy requirement")
            if rule.kind == "recognition" and rule.authority != "recognition_heuristic":
                raise ValueError("Recognition rules must be identified as heuristics")
            if not set(rule.overrides) <= set(ids):
                raise ValueError(f"Unknown overridden rule in {rule.rule_id}")
            if rule.kind == "memo" and rule.effective_from is None:
                raise ValueError("A memo requires an effective date")
            for values in (rule.policy_refs, rule.required_facts, rule.overrides):
                if len(values) != len(set(values)):
                    raise ValueError(f"Duplicate reference in {rule.rule_id}")
        def visit(rule_id, trail):
            if rule_id in trail:
                raise ValueError("Cyclic overrides")
            for target in by_id[rule_id].overrides:
                visit(target, trail | {rule_id})
        for rule_id in ids:
            visit(rule_id, set())
        return self


def load_catalog(path: Path | None = None, policy_path: Path | None = None) -> RuleCatalog:
    catalog = RuleCatalog.model_validate_json((path or ROOT / "specs/rule_catalog.json").read_text(encoding="utf-8"))
    raw = (policy_path or ROOT / "policy.md").read_bytes()
    if hashlib.sha256(raw).hexdigest() != catalog.policy_sha256:
        raise ValueError("Catalog policy hash differs from the supplied policy")
    refs = set(re.findall(r"^### ((?:\d+|A)\.\d+) ", raw.decode("utf-8-sig"), re.M))
    if any(not set(r.policy_refs) <= refs for r in catalog.rules):
        raise ValueError("Catalog cites an unknown policy section")
    return catalog


def render_rules(catalog: RuleCatalog) -> str:
    approval = "DRAFT / NOT SIGNED OFF" if catalog.review_status == "draft" else "APPROVED"
    lines = ["# AP coding rules for review", "",
             f"Ruleset **{catalog.ruleset_version}** — **{approval}**.", "",
             "The service reads monetary parameters and memo dates from `specs/rule_catalog.json`. Python implements the decision logic. The approval recorded below covers the prototype specification only.", "",
             "Policy requirements, implementation assumptions, and recognition heuristics are explicitly labeled. A citation on a heuristic identifies the applicable accounting policy; it does not mean the policy prescribed that text-matching algorithm.", "",
             f"Source: [{catalog.policy_file}]({catalog.policy_file}), version {catalog.policy_version}, SHA-256 `{catalog.policy_sha256}`.", "",
             f"Reviewer: {catalog.reviewer or 'not recorded'}. Review date: {catalog.reviewed_on or 'not recorded'}. Passing tests do not constitute business sign-off.", "",
             "## Review order", "",
             "1. Check policy/account and review-control rules against the source.",
             "2. Review each `ASM-` assumption, especially ambiguous useful life, credits, service dates and mixed lines.",
             "3. The optional offline recognizer uses the `REC-` families. The live v2 service uses the model for interpretation.",
             "4. See the [current API and confidence guide](README.md).", "",
             "Required facts are conditional on the branch being evaluated: if a known fact already excludes a treatment, an absent fact that cannot change the outcome is not a classification gap (ASM-MATERIAL-FACTS).", "",
             "## Live execution order", "",
             "Validate each line, retrieve dated policy and earlier examples, interpret purchase facts, check the evidence, apply account rules and all review controls, then assign confidence. No confidence category removes a mandatory review flag.", "",
             "## Rule index", "", "| ID | Kind | Authority | Definition |", "| --- | --- | --- | --- |"]
    for r in catalog.rules:
        lines.append(f"| {r.rule_id} | {r.kind} | {r.authority} | {r.title} |")
    lines.extend(["", "## Detailed rules", ""])
    for r in catalog.rules:
        lines.extend([f"### {r.rule_id} — {r.title}", "", f"**Authority:** {r.authority}. **Policy:** {', '.join(r.policy_refs) or 'Implementation contract; no direct policy prescription'}.", "",
                      f"**Required facts:** {', '.join(r.required_facts) or 'None beyond validated input'}.", "",
                      "**Conditions:** " + " ".join(r.conditions), "",
                      "**Exclusions / unresolved cases:** " + (" ".join(r.exclusions) or "Apply general precedence and all review controls."), "",
                      "**Outcome:** " + r.outcome, "",
                      f"**Possible accounts:** {', '.join(r.account_options) or 'No account assigned by this rule'}. **Review reasons:** {', '.join(r.review_reasons) or 'No additional reason; other controls still apply'}.", ""])
        if r.parameters:
            lines.extend(["**Parameters:** " + "; ".join(f"`{k}={v}`" for k, v in r.parameters.items()) + ".", ""])
        if r.effective_from:
            lines.extend([f"**Effective from:** {r.effective_from.isoformat()} (invoice date, inclusive).", ""])
        if r.overrides:
            lines.extend(["**Overrides when its conditions hold:** " + ", ".join(r.overrides) + ".", ""])
        lines.extend(["**Review examples:**", "", *["- " + e for e in r.examples], ""])
    return "\n".join(lines)

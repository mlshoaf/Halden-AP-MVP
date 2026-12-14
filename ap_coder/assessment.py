"""Structured policy evidence for confidence assignment, not model self-scores."""
from dataclasses import dataclass, field

from .phase1_contract import Candidate, InformationGap


@dataclass
class RuleAssessment:
    gaps: list[InformationGap] = field(default_factory=list)
    candidates: list[Candidate] = field(default_factory=list)
    assumptions: list[str] = field(default_factory=list)

    def require(self, field_name: str, question: str, affects="account"):
        question = question.strip() or "Clarify the missing purchase details."
        gap = InformationGap(field=field_name, affects=affects, question=question[:1000])
        if gap not in self.gaps:
            self.gaps.append(gap)

    def suggest(self, account: str, condition: str, refs: list[str]):
        self.candidates.append(Candidate(account=account, basis=condition, policy_refs=list(dict.fromkeys(refs))))

    @property
    def account_gaps(self):
        return [gap for gap in self.gaps if gap.affects == "account"]

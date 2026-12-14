"""Offline Phase 2 harness; no model calls or environment/credential loading.

This diagnostic output precedes Phase 3 confidence assignment and later HTTP
integration. It is deliberately not presented as the approved public API response.
"""
import argparse
import json
from pathlib import Path
from typing import Literal

from pydantic import ValidationError

from .catalog import ROOT, load_catalog
from .models import CodeRequest, Decision, Evidence, InvoiceLine, StrictModel, Usage
from .recognition import recognize
from .retrieval import HistoryStore
from .rules import decide


class DeterministicResult(StrictModel):
    recognition_status: Literal["recognized", "unrecognized", "ambiguous"]
    recognition_explanation: str
    next_step: Literal["ready_for_confidence", "interpret_description", "clarify_information", "itemize_line"]
    matched_rule_ids: list[str]
    decision: Decision


class DeterministicEngine:
    def __init__(self, history: HistoryStore, catalog=None):
        self.catalog = catalog or load_catalog()
        if self.catalog.review_status != "approved":
            raise ValueError("Phase 2 requires an approved catalog")
        self.history = history

    def code_line(self, line: InvoiceLine, index=0) -> DeterministicResult:
        recognition = recognize(line)
        trace = list(recognition.matched_rule_ids)
        evidence = Evidence(
            policy_version=self.catalog.policy_version, policy_sha256=self.catalog.policy_sha256,
            retrieved_policy_refs=[], history_invoice_ids=[], model="none (deterministic)",
            input_quotes=recognition.facts.evidence_quotes, usage=Usage(),
        )
        decision = decide(line, recognition.facts, self.history.known_vendor(line), evidence,
                          index, catalog=self.catalog, trace=trace)
        evidence.retrieved_policy_refs = list(decision.policy_refs)
        if "ASM-MIXED" in trace:
            next_step = "itemize_line"
        elif recognition.status != "recognized":
            next_step = "interpret_description"
        elif decision.missing_information:
            next_step = "clarify_information"
        else:
            next_step = "ready_for_confidence"
        return DeterministicResult(
            recognition_status=recognition.status, recognition_explanation=recognition.explanation,
            next_step=next_step, matched_rule_ids=trace, decision=decision,
        )

    def code(self, request: CodeRequest):
        return {
            "stage": "phase2_diagnostic_not_public_api",
            "ruleset_version": self.catalog.ruleset_version,
            "policy_sha256": self.catalog.policy_sha256,
            "model_calls": 0,
            "results": [self.code_line(line, i).model_dump(mode="json") for i, line in enumerate(request.lines)],
        }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True, type=Path, help="JSON request with a lines array")
    parser.add_argument("--output", type=Path, help="Write diagnostic JSON; default is stdout")
    parser.add_argument("--history", type=Path, default=ROOT / "ap_history.csv")
    parser.add_argument("--cache-dir", type=Path, default=ROOT / ".cache")
    args = parser.parse_args(argv)
    try:
        request = CodeRequest.model_validate_json(args.input.read_text(encoding="utf-8-sig"))
        engine = DeterministicEngine(HistoryStore(args.history, args.cache_dir))
        output = json.dumps(engine.code(request), indent=2, ensure_ascii=False) + "\n"
        if args.output:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(output, encoding="utf-8")
            print(f"Phase 2: wrote {len(request.lines)} diagnostic results to {args.output}. Model calls: 0.")
        else:
            print(output, end="")
    except (ValidationError, ValueError, OSError) as exc:
        # Validation text can contain input descriptions but never loads .env.
        parser.exit(2, f"Phase 2 input/configuration error: {exc}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

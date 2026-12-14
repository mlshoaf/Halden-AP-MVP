"""Generate or check review artifacts. No credentials, network or model calls."""
import argparse
import json

from .catalog import ROOT, load_catalog, render_rules
from .models import CodeRequest
from .review import DiagnosticFacts, ReviewResponse, VerificationFacts
from .phase1_contract import ProposedResponse, validate_exchange


def artifacts():
    catalog = load_catalog()
    return {
        ROOT / "RULES.md": render_rules(catalog),
        ROOT / "specs/review-response.schema.json": json.dumps(ReviewResponse.model_json_schema(), indent=2) + "\n",
        ROOT / "specs/model-facts.schema.json": json.dumps(DiagnosticFacts.model_json_schema(), indent=2) + "\n",
        ROOT / "specs/verification-facts.schema.json": json.dumps(VerificationFacts.model_json_schema(), indent=2) + "\n",
        ROOT / "specs/request.schema.json": json.dumps(CodeRequest.model_json_schema(), indent=2) + "\n",
        ROOT / "specs/response.schema.json": json.dumps(ProposedResponse.model_json_schema(), indent=2) + "\n",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--write", action="store_true", help="Regenerate RULES.md and JSON Schemas")
    group.add_argument("--check", action="store_true", help="Check generated files without editing (default)")
    args = parser.parse_args()
    mismatches = []
    for path, content in artifacts().items():
        if args.write:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
        elif not path.exists() or path.read_text(encoding="utf-8") != content:
            mismatches.append(str(path.relative_to(ROOT)))
    examples = ROOT / "specs/examples"
    count = 0
    for request_path in sorted(examples.glob("*.request.json")):
        response_path = request_path.with_name(request_path.name.replace(".request.json", ".response.json"))
        validate_exchange(json.loads(request_path.read_text(encoding="utf-8")), json.loads(response_path.read_text(encoding="utf-8")))
        count += 1
    if not count:
        raise ValueError("No review examples found")
    if mismatches:
        print("Stale/missing generated files: " + ", ".join(mismatches))
        return 1
    print(f"Phase 1 artifacts {'written' if args.write else 'consistent'}; {count} illustrative request/response pairs validate. No classifier or model was run.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

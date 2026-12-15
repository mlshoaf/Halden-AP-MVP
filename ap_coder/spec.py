"""Generate or check review artifacts. No credentials, network or model calls."""
import argparse
import json

from .catalog import ROOT, load_catalog, render_rules
from .models import CodeRequest
from .api import AuditRequest
from .contract import DiagnosticFacts, ReviewResponse


def artifacts():
    models = {
        "request": CodeRequest,
        "audit-request": AuditRequest,
        "review-response": ReviewResponse,
        "model-facts": DiagnosticFacts,
    }
    return {
        ROOT / "RULES.md": render_rules(load_catalog()),
        **{ROOT / f"specs/{name}.schema.json": json.dumps(model.model_json_schema(), indent=2) + "\n"
           for name, model in models.items()},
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
            path.write_text(content, encoding="utf-8", newline="\n")
        elif not path.exists() or path.read_text(encoding="utf-8") != content:
            mismatches.append(str(path.relative_to(ROOT)))
    if mismatches:
        print("Stale/missing generated files: " + ", ".join(mismatches))
        return 1
    print("Rule index and four schemas " + ("written." if args.write else "verified."))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

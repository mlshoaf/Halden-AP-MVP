from copy import deepcopy
from datetime import date
import hashlib
import json
import re
import socket

import pytest

from ap_coder.catalog import ROOT, RuleCatalog, load_catalog
from ap_coder.phase1_spec import artifacts


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def blocked(*args, **kwargs):
        raise AssertionError("Phase 1 tests must not use the network")
    monkeypatch.setattr(socket.socket, "connect", blocked)
    monkeypatch.setattr(socket.socket, "connect_ex", blocked)


def raw_catalog():
    return json.loads((ROOT / "specs/rule_catalog.json").read_text(encoding="utf-8"))


def test_policy_sections_are_all_represented_and_source_is_pinned():
    catalog = load_catalog()
    raw = (ROOT / "policy.md").read_bytes()
    source_refs = set(re.findall(r"^### ((?:\d+|A)\.\d+) ", raw.decode("utf-8-sig"), re.M))
    policy_refs = {ref for rule in catalog.rules if rule.authority == "policy" for ref in rule.policy_refs}
    assert source_refs == policy_refs
    assert catalog.policy_sha256 == hashlib.sha256(raw).hexdigest()


def test_approval_matches_explicit_phase1_signoff():
    catalog = load_catalog()
    signoff = json.loads((ROOT / "specs/phase1-signoff.json").read_text(encoding="utf-8"))
    assert catalog.review_status == "approved"
    assert catalog.reviewer == signoff["reviewer"] == "Matt"
    assert catalog.reviewed_on == date.fromisoformat(signoff["approved_on"])
    assert catalog.ruleset_version == signoff["ruleset_version"] == "0.2.0"
    assert hashlib.sha256((ROOT / "specs/rule_catalog.json").read_bytes()).hexdigest() == signoff["catalog_sha256"]
    assert set(signoff["revised_assumptions"]) == {"ASM-DATES", "ASM-ADVANCE", "ASM-CREDITS"}


def test_accounting_thresholds_and_dated_overrides_match_policy():
    rules = {r.rule_id: r for r in load_catalog().rules}
    assert rules["CAP-UNIT"].parameters["base_unit_threshold_usd"] == "2500"
    assert rules["CAP-IMPROVEMENT"].parameters["base_line_threshold_usd"] == "2500"
    assert rules["MEM-CAP"].parameters["capitalization_threshold_usd"] == "5000"
    assert rules["MEM-CAP"].effective_from == date(2026, 7, 1)
    assert set(rules["MEM-CAP"].overrides) == {"CAP-UNIT", "CAP-IMPROVEMENT"}
    assert rules["MEM-CUSTOMS"].effective_from == date(2026, 9, 1)
    assert rules["MEM-CUSTOMS"].account_options == ["5300"]
    assert rules["PRE-QUALIFY"].parameters == {"amount_gte_usd": "12000", "duration_months_strictly_greater_than": "3"}
    assert rules["RV-LARGE"].parameters["amount_gte_usd"] == "25000"
    assert rules["RV-SMALL"].parameters["amount_lt_usd"] == "500"
    assert rules["SP-ENTERTAIN"].parameters["per_attendee_gt_usd"] == "150"


def test_recognition_and_assumptions_are_not_labeled_policy_requirements():
    catalog = load_catalog()
    for rule in catalog.rules:
        if rule.kind == "recognition":
            assert rule.authority == "recognition_heuristic"
            assert rule.exclusions, rule.rule_id
        if rule.kind == "assumption":
            assert rule.authority == "implementation_assumption"
    assert {r.rule_id for r in catalog.rules if r.kind == "assumption"} >= {
        "ASM-DATES", "ASM-VENDOR", "ASM-USEFUL-LIFE", "ASM-CREDITS", "ASM-MIXED"
    }


def test_generated_review_document_and_schemas_have_not_drifted():
    for path, expected in artifacts().items():
        assert path.read_text(encoding="utf-8") == expected, f"Regenerate {path.name} with python -m ap_coder.phase1_spec --write"


@pytest.mark.parametrize("fault", ["duplicate_id", "unknown_account", "unknown_fact", "unknown_override", "cycle", "missing_memo_date", "assumption_as_policy", "recognition_as_policy", "fake_approval"])
def test_invalid_catalog_changes_are_rejected(fault):
    data = deepcopy(raw_catalog())
    rules = {r["rule_id"]: r for r in data["rules"]}
    if fault == "duplicate_id":
        data["rules"].append(deepcopy(data["rules"][0]))
    elif fault == "unknown_account":
        rules["AC-OFFICE"]["account_options"] = ["9999"]
    elif fault == "unknown_fact":
        rules["AC-OFFICE"]["required_facts"] = ["invented_fact"]
    elif fault == "unknown_override":
        rules["MEM-CAP"]["overrides"] = ["MISSING-RULE"]
    elif fault == "cycle":
        rules["CAP-UNIT"]["overrides"] = ["MEM-CAP"]
    elif fault == "missing_memo_date":
        rules["MEM-CAP"]["effective_from"] = None
    elif fault == "assumption_as_policy":
        rules["ASM-DATES"]["authority"] = "policy"
    elif fault == "recognition_as_policy":
        rules["REC-OFFICE"]["authority"] = "policy"
    else:
        data["review_status"] = "approved"
        data["reviewer"] = None
    with pytest.raises(ValueError):
        RuleCatalog.model_validate(data)


def test_changed_policy_requires_explicit_catalog_update(tmp_path):
    policy = tmp_path / "policy.md"
    policy.write_bytes((ROOT / "policy.md").read_bytes() + b"\nChanged policy")
    with pytest.raises(ValueError, match="hash"):
        load_catalog(policy_path=policy)


def test_nonexistent_policy_citation_is_rejected(tmp_path):
    data = raw_catalog()
    data["rules"][0]["policy_refs"] = ["2.99"]
    path = tmp_path / "catalog.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ValueError, match="unknown policy section"):
        load_catalog(path=path)

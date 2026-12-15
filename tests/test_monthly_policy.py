"""Offline regression checks for monthly Markdown addenda, activation and rollback."""
from dataclasses import replace
from datetime import date
import json

from fastapi.testclient import TestClient
import pytest

from ap_coder.api import create_app
from ap_coder.catalog import load_catalog
from ap_coder.config import ROOT, Settings
from ap_coder.confidence import assess_facts
from ap_coder.gold import check_labels
from ap_coder.materiality import ReviewFacts, assess_materiality
from ap_coder.policy import active_catalog, apply_change, main, parse
from ap_coder.rules import decide
from test_jobs import CSV, EXAMPLE, report, wait
from test_policy_boundaries import facts, invoice
from test_release import OfficeInterpreter

DEMO = ROOT / "examples/january-2027.md"
START = "2027-01-01"


def amendment(values, version="8", start=START):
    return f'# Halden AP policy amendment\n\n```toml\nversion = "{version}"\neffective_from = {start}\n\n{values}\n```\n'


def publish(tmp_path, content=None, previous=None):
    source = tmp_path / "input.md"
    source.write_text(content or DEMO.read_text(encoding="utf-8"), encoding="utf-8")
    target = tmp_path / ("second.json" if previous else "first.json")
    args = ["publish", str(source), "--reviewer", "Test fixture", "--output", str(target)]
    if previous:
        args.extend(["--previous", str(previous)])
    main(args)
    return target


@pytest.fixture
def settings(tmp_path):
    return Settings(policy_release=publish(tmp_path), cache_dir=tmp_path, results_db=tmp_path / "test.sqlite")


@pytest.mark.parametrize("day,amount,review", [
    ("2026-12-31", "24999.99", False), ("2026-12-31", "25000", True),
    ("2026-12-31", "27000", True), (START, "27000", False), (START, "29999.99", False),
    (START, "30000", True), (START, "30000.01", True),
])
def test_review_boundary_by_invoice_date(settings, day, amount, review):
    catalog = active_catalog(settings)
    line = invoice(invoice_date=day, price=amount)
    result = assess_facts(line, facts("raw_material"), True, catalog=catalog)
    assert result.account == "5100" and result.requires_review is review
    assert ("over_limit" in result.review_reasons) is review
    assert result.evidence.policy_version == ("7" if day < START else "2027.01-demo")
    assert result.evidence.policy_sha256 == catalog.at(line.invoice_date).policy_sha256


def test_multiple_edits_and_rollback(settings, tmp_path):
    change = amendment('[thresholds]\nentertainment_usd = "175"\n[accounts]\nmarketing = "6900"',
                       "2027.02", "2027-02-01")
    new = publish(tmp_path, change, settings.policy_release)
    catalog = active_catalog(replace(settings, policy_release=new))
    line = invoice(invoice_date="2027-02-01", price="27000")
    assert not decide(line, facts("raw_material"), True, catalog=catalog).requires_review
    assert decide(line, facts("marketing"), True, catalog=catalog).account == "6900"
    assert decide(line, facts("marketing"), True, catalog=active_catalog(settings)).account == "6700"
    assert decide(line, facts("marketing"), True, catalog=load_catalog()).requires_review
    assert not check_labels("6900", ["2.11"], "2027-02-01", catalog)
    assert "account_policy_pair_incompatible" in check_labels("6700", ["2.11"], "2027-02-01", catalog)
    dinner = facts("entertainment", attendee_count=2)
    assert not decide(invoice(price="350", invoice_date="2027-02-01"), dinner, True, catalog=catalog).requires_review
    decision = decide(invoice(price="352", invoice_date="2027-02-01"), dinner, True, catalog=catalog)
    assert "USD 175" in decision.explanation and "entertainment_limit" in decision.review_reasons


@pytest.mark.parametrize("value", [
    '[thresholds]\nreview_usd = "0"', '[thresholds]\nreview_usd = "-5"',
    '[thresholds]\nreview_usd = "100.001"', '[thresholds]\nreview_usd = "NaN"',
    '[thresholds]\nreview_usd = "500"', '[thresholds]\nreview_usd = "25000"',
    '[thresholds]\nprepaid_months = "3.2"', '[thresholds]\nunknown = "100"',
    '[accounts]\nsoftware = "9999"', '[accounts]\nsoftware = "1500"',
    '[accounts]\nunknown = "5100"', '[accounts]\nmade_up = "5200"', '',
])
def test_invalid_amendment_is_rejected(value):
    with pytest.raises(ValueError):
        apply_change(load_catalog(), parse(amendment(value)))


def test_draft_modified_or_inconsistent_release_cannot_activate(settings, tmp_path):
    with pytest.raises(ValueError):
        active_catalog(replace(settings, policy_release=DEMO))
    for version, day in [("8", START), ("2027.01-demo", "2027-02-01"), ("7", "2027-03-01")]:
        with pytest.raises(SystemExit):
            publish(tmp_path, amendment('[thresholds]\nreview_usd = "40000"', version, day), settings.policy_release)
    path = settings.policy_release
    original = path.read_bytes()
    with pytest.raises(SystemExit):
        publish(tmp_path)
    assert path.read_bytes() == original
    path.write_bytes(original.replace(b"30000", b"90000"))
    with pytest.raises(ValueError, match="checksum"):
        active_catalog(settings)


def test_thresholds_materiality_and_candidates_agree(tmp_path):
    change = amendment('[thresholds]\ncapitalization_usd = "7500"\nprepaid_usd = "15000"\n'
                       'prepaid_months = "4"\n[accounts]\noffice_equipment = "6200"')
    catalog = active_catalog(Settings(policy_release=publish(tmp_path, change)))
    item = invoice(price="7000", invoice_date=START)
    supplied = ReviewFacts(**facts("office_equipment").model_dump(), support_kind="direct",
                           uncertainties=[{"field": "useful_life_over_year", "question": "Useful life?"}])
    finding = assess_materiality(item, supplied, catalog).findings[0]
    assert finding.outcome == "not_material" and "7500" in finding.explanation
    assert decide(item, supplied, True, catalog=catalog).account == "6200"
    expensive = invoice(price="7500", invoice_date=START)
    uncertain = assess_facts(expensive, supplied, True, catalog=catalog)
    assert {c.account for c in uncertain.candidate_accounts} == {"1500", "6200"}
    advance = facts("software", advance_payment=True)
    for amount, end, gl in [("14999", "2027-06-01", "6300"), ("15000", "2027-04-30", "6300"),
                            ("15000", "2027-05-01", "1400")]:
        line = invoice(price=amount, invoice_date=START, service_start=START, service_end=end)
        decision = decide(line, advance, True, catalog=catalog)
        assert decision.account == gl
        if gl == "1400":
            assert "15,000" in decision.explanation and "4 calendar months" in decision.explanation


def test_mixed_version_json_csv_and_job_identity(settings):
    class RecordingInterpreter(OfficeInterpreter):
        def __init__(self):
            super().__init__()
            self.policies = {}

        async def interpret(self, invoice, chunks, history):
            self.policies[invoice.invoice_date] = next(c.text for c in chunks if c.ref == "1.3")
            return await super().interpret(invoice, chunks, history)

    stub = RecordingInterpreter()
    dates = ["2026-12-31", START]
    data = [dict(EXAMPLE["lines"][0], invoice_date=d, quantity=540, unit_price=50, amount=27000) for d in dates]
    csv = (ROOT / "examples/review-limit.csv").read_bytes()
    headers = {**CSV, "Idempotency-Key": "release-01"}
    with TestClient(create_app(settings, stub)) as client:
        assert client.get("/health").json()["amendments"] == [{"version": "2027.01-demo", "effective_from": START}]
        results = client.post("/v2/code", json={"lines": data}).json()["results"]
        assert [r["requires_review"] for r in results] == [True, False]
        assert "30000" not in stub.policies[date.fromisoformat(dates[0])]
        assert "30000" in stub.policies[date.fromisoformat(START)]
        job = wait(client, client.post("/v2/jobs", content=csv, headers=headers).json())
        rows = report(client, job)
        assert [row["policy_version"] for row in rows] == ["7", "2027.01-demo", "2027.01-demo"]
        assert [row["policy_sha256"] for row in rows[:2]] == [r["evidence"]["policy_sha256"] for r in results]
        assert [row["requires_review"] for row in rows] == ["True", "False", "True"]
        assert [row["review_reasons"] for row in rows] == ["over_limit", "", "over_limit"]
        assert stub.calls == 5
    with TestClient(create_app(replace(settings, policy_release=None), stub)) as client:
        assert client.post("/v2/jobs", content=csv, headers=headers).status_code == 409


def test_preview_and_inspection_without_provider(tmp_path, capsys, monkeypatch):
    main(["check", str(DEMO), "--probe", "2026-12-31", "27000"])
    assert "v7 | USD 27000 | GL 5100 | review=True" in capsys.readouterr().out
    path = publish(tmp_path)
    monkeypatch.setenv("AP_POLICY_RELEASE", str(path))
    assert active_catalog(Settings.from_env()).latest.policy_version == "2027.01-demo"
    main(["inspect", str(path), "--probe", START, "27000"])
    assert "v2027.01-demo | USD 27000 | GL 5100 | review=False" in capsys.readouterr().out
    assert json.loads(path.read_text())["approvals"][0]["reviewer"] == "Test fixture"


def test_credit_uses_lowest_prior_capitalization_threshold(tmp_path):
    first = publish(tmp_path, amendment('[thresholds]\ncapitalization_usd = "1000"'))
    second = publish(tmp_path, amendment('[thresholds]\ncapitalization_usd = "6000"', "9", "2027-02-01"), first)
    catalog = active_catalog(Settings(policy_release=second))
    credit = invoice(invoice_date="2027-02-04", price="1600", qty="-1")
    result = decide(credit, facts("office_equipment"), True, catalog=catalog)
    assert result.status == "abstained" and result.requires_review


def test_dated_customs_mapping_and_review_controls(tmp_path):
    source = amendment('[accounts]\ncustoms = "6400"')
    catalog = active_catalog(Settings(policy_release=publish(tmp_path, source)))
    for day, gl in (("2026-08-31", "6400"), ("2026-09-01", "5300"), (START, "6400")):
        line = invoice(invoice_date=day)
        result = decide(line, facts("customs"), False, catalog=catalog)
        assert result.account == gl and "new_vendor" in result.review_reasons

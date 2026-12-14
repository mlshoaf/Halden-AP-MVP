import csv
from datetime import date

import pytest

from ap_coder.config import ROOT
from ap_coder.models import InvoiceLine
from ap_coder.retrieval import CORE_POLICY_REFS, CONTEXT_CHAR_LIMIT, HistoryStore, PolicyStore
from evaluation.cases import CASES


@pytest.fixture
def policy():
    store = PolicyStore(ROOT / "policy.md")
    yield store
    store.close()


def test_retrieves_memo_dependencies_without_entire_policy(policy):
    line = InvoiceLine(**next(c["line"] for c in CASES if c["name"] == "customs_after_memo"))
    chunks = policy.retrieve(line)
    refs = {c.ref for c in chunks}
    assert {"2.7", "A.2", "1.3"} <= refs
    assert len(chunks) < len(policy.chunks)
    assert sum(len(c.text) for c in chunks) <= 18500
    earlier = line.model_copy(update={"invoice_date": date(2026, 8, 31)})
    assert "A.2" not in {c.ref for c in policy.retrieve(earlier)}


def test_literal_fts_input_cannot_be_query_syntax(policy):
    line = InvoiceLine(**CASES[0]["line"]).model_copy(update={"description": '" OR * NOT ( ; -- steel'})
    assert policy.retrieve(line)


@pytest.mark.coverage
@pytest.mark.parametrize("description", ["ZXQ9971", "Encoder sets", "Amada press brake", "Summer hiring copywriting", '" OR * NOT ('])
def test_off_topic_and_short_descriptions_use_bounded_governance(policy, description):
    line = InvoiceLine(**CASES[0]["line"]).model_copy(update={"description": description, "invoice_date": date(2026, 10, 1)})
    chunks = policy.retrieve(line)
    assert set(CORE_POLICY_REFS) <= {chunk.ref for chunk in chunks}
    assert sum(len(chunk.text) for chunk in chunks) <= CONTEXT_CHAR_LIMIT
    assert len(chunks) == len({chunk.ref for chunk in chunks})
    for chunk in chunks:
        assert chunk.text in policy.chunks[chunk.ref].text  # Unedited source excerpts.


@pytest.mark.coverage
@pytest.mark.parametrize("day,memos", [
    (date(2026, 6, 30), set()), (date(2026, 7, 1), {"A.1"}),
    (date(2026, 8, 31), {"A.1"}), (date(2026, 9, 1), {"A.1", "A.2"}),
])
def test_requesting_both_memos_does_not_leak_future_memos(policy, day, memos):
    line = InvoiceLine(**CASES[0]["line"]).model_copy(update={"invoice_date": day})
    refs = {chunk.ref for chunk in policy.retrieve(line, extra_refs=["A.1", "A.2"])}
    assert refs & {"A.1", "A.2"} == memos
    assert "2.1" in refs
    assert "5.3" not in refs


@pytest.mark.coverage
def test_extra_retrieval_cannot_evict_core_policy(policy):
    line = InvoiceLine(**CASES[0]["line"]).model_copy(update={"invoice_date": date(2026, 10, 1)})
    chunks = policy.retrieve(line, extra_refs=list(reversed(policy.chunks)))
    assert set(CORE_POLICY_REFS) <= {chunk.ref for chunk in chunks}
    assert sum(len(chunk.text) for chunk in chunks) <= CONTEXT_CHAR_LIMIT


@pytest.mark.coverage
def test_core_budget_overflow_fails_instead_of_silently_dropping_governance(policy, monkeypatch):
    monkeypatch.setattr("ap_coder.retrieval.CONTEXT_CHAR_LIMIT", 100)
    with pytest.raises(ValueError, match="Core policy context exceeds"):
        policy.retrieve(InvoiceLine(**CASES[0]["line"]))


def test_history_excludes_self_future_and_same_day(tmp_path):
    source = tmp_path / "history.csv"
    cols = ["invoice_id", "invoice_date", "vendor", "description", "quantity", "unit_price", "amount", "service_start", "service_end", "account", "policy_ref"]
    with source.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=cols)
        writer.writeheader()
        for ident, day in [("self", "2026-01-01"), ("old", "2026-02-01"), ("same", "2026-03-01"), ("future", "2026-04-01")]:
            writer.writerow(dict(invoice_id=ident, invoice_date=day, vendor="ACME", description="steel", account="5100"))
    store = HistoryStore(source, tmp_path / "cache")
    line = InvoiceLine(invoice_id="self", invoice_date="2026-03-01", vendor=" acme ", description="steel", quantity=1, unit_price=100, amount=100)
    assert store.known_vendor(line)
    assert [r["invoice_id"] for r in store.examples(line)] == ["old"]
    earliest = line.model_copy(update={"invoice_date": date(2026, 1, 1)})
    assert not store.known_vendor(earliest)

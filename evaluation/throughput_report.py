"""Export a compact comparison from completed trials without extra model calls."""
import csv
from decimal import Decimal
import json

from ap_coder.bulk import spreadsheet_cell
from ap_coder.config import ROOT

# Both benchmark modes use the same archived price assumptions.
PRICES = json.loads((ROOT / "specs/experiment-summary.json").read_text(encoding="utf-8"))
TERRA = PRICES["terra"]["model"]
LUNA = PRICES["luna"]["model"]
RATES = {card["model"]: {k: Decimal(v) for k, v in card["rates_usd_per_million"].items()}
         for card in (PRICES["terra"], PRICES["luna"])}


def write_table(path, rows):
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, list(rows[0]))
        writer.writeheader()
        for row in rows:
            writer.writerow({k: spreadsheet_cell(k, v) for k, v in row.items()})


def no_reuse_usd(report):
    """Reprice each cache read as a short write at that model’s recorded rates."""
    rates = RATES[report.get("model", TERRA)]
    adjustment = Decimal(report["tokens"]["cached"]) * (rates["write_30m"] - rates["cached"])
    return (Decimal(report["usd"]) + adjustment / 1_000_000).quantize(Decimal(".00000001"))


def compare(folder, sample_sha, arms="ABCDEF"):
    aggregate, details = [], []
    keys = None
    for arm in arms:
        summary = folder / arm / "summary.json"
        if not summary.is_file():
            continue
        report = json.loads(summary.read_text(encoding="utf-8"))
        if report["arm"] != arm or report["sample_sha256"] != sample_sha:
            raise ValueError(f"Sample identity mismatch in experiment {arm}")
        with (folder / arm / "lines.csv").open(newline="", encoding="utf-8-sig") as f:
            rows = list(csv.DictReader(f))
        identities = [(row["input_index"], row["invoice_id"], row["expected_account"],
                       row["expected_policy_refs"]) for row in rows]
        keys = identities if keys is None else keys
        if len(rows) != 100 or identities != keys or any(row["run_id"] != report["run_id"] for row in rows):
            raise ValueError(f"Unexpected results or order in experiment {arm}")
        counts = {k: report[k] for k in ("arm", "batch_size", "slots", "scheduling", "lines", "seconds",
                  "attempts", "metered", "matches", "policy_covered", "flagged", "abstentions", "errors",
                  "disagreements", "unflagged_disagreements", "usd", "mean_call_s", "p95_call_s")}
        released = len(rows) - report["flagged"]
        counts.update(model=report.get("model", TERRA), effort=report.get("effort", "low"),
                      no_reuse_usd=str(no_reuse_usd(report)),
                      cache_read_pct=round(100*report["tokens"]["cached"]/max(1, report["tokens"]["input"]), 2),
                      lines_per_min=round(6000 / report["seconds"], 2),
                      model_usd_per_1000=str(Decimal(report["usd"]) * 10),
                      unflagged=released, unflagged_matches=released - report["unflagged_disagreements"],
                      **report["tokens"])
        aggregate.append(counts)
        for row in rows:
            outcome = row["status"]
            if outcome == "decided":
                outcome = "match" if row["account_match"] == "1" else "disagreement"
            details.append({"arm": arm, "outcome": outcome, **{k: row[k] for k in [
                "input_index", "source_row_number", "invoice_id", "invoice_date", "vendor", "description",
                "quantity", "unit_price", "amount", "service_start", "service_end", "expected_account",
                "predicted_account", "requires_review", "confidence_level", "explanation", "review_reasons",
                "expected_policy_refs", "predicted_policy_refs", "policy_ref_match", "model_confidence",
                "model_rationale", "candidate_accounts", "missing_information", "initial_request_sha256"]}})
    if not aggregate:
        raise ValueError("No completed experiments to compare")
    write_table(folder / "comparison.csv", aggregate)
    write_table(folder / "line-comparison.csv", sorted(details, key=lambda r: (int(r["input_index"]), r["arm"])))
    return aggregate

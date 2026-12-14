"""SQLite results ledger and lossless CSV export for coding/parity runs."""
import csv
from contextlib import contextmanager
from datetime import datetime, timezone
import io
import json
from pathlib import Path
import sqlite3
from uuid import uuid4


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


class ResultsStore:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS runs (
                    run_id TEXT PRIMARY KEY, created_at TEXT NOT NULL,
                    kind TEXT NOT NULL, status TEXT NOT NULL, metadata_json TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS line_results (
                    run_id TEXT NOT NULL REFERENCES runs(run_id), input_index INTEGER NOT NULL,
                    source_row_number INTEGER, invoice_id TEXT NOT NULL, input_json TEXT NOT NULL,
                    has_gold INTEGER NOT NULL, expected_account TEXT, expected_policy_refs_json TEXT NOT NULL,
                    label_check_json TEXT NOT NULL, status TEXT NOT NULL, input_errors_json TEXT NOT NULL,
                    result_json TEXT, predicted_account TEXT, predicted_policy_refs_json TEXT NOT NULL DEFAULT '[]',
                    confidence_level INTEGER, requires_review INTEGER, candidate_accounts_json TEXT NOT NULL DEFAULT '[]',
                    account_match INTEGER, policy_ref_match INTEGER, policy_ref_exact_match INTEGER,
                    joint_match INTEGER, explanation TEXT,
                    PRIMARY KEY(run_id, input_index)
                );
                CREATE INDEX IF NOT EXISTS result_run_status ON line_results(run_id,status);
                CREATE INDEX IF NOT EXISTS result_run_confidence ON line_results(run_id,confidence_level);
            """)

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=30)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        try:
            with db:
                yield db
        finally:
            db.close()

    def create_run(self, records, metadata, kind="gold_benchmark", status="prepared", run_id=None):
        run_id = run_id or str(uuid4())
        with self.connect() as db:
            db.execute("INSERT INTO runs VALUES (?,?,?,?,?)", (run_id, datetime.now(timezone.utc).isoformat(), kind, status, encode(metadata)))
            db.executemany("""INSERT INTO line_results
                (run_id,input_index,source_row_number,invoice_id,input_json,has_gold,expected_account,
                 expected_policy_refs_json,label_check_json,status,input_errors_json)
                VALUES (?,?,?,?,?,?,?,?,?,?,?)""", [
                (run_id, i, row.get("source_row_number"), row["input"].get("invoice_id", ""), encode(row["input"]),
                 int(row.get("has_gold", False)), row.get("expected_account"), encode(row.get("expected_policy_refs", [])),
                 encode(row.get("label_check", [])), "input_invalid" if row.get("input_errors") else "pending",
                 encode(row.get("input_errors", []))) for i, row in enumerate(records)
            ])
        return run_id

    def finish(self, run_id, status="complete"):
        with self.connect() as db:
            if db.execute("UPDATE runs SET status=? WHERE run_id=?", (status, run_id)).rowcount != 1:
                raise KeyError(run_id)

    def save_result(self, run_id, index, result):
        payload = result.model_dump(mode="json") if hasattr(result, "model_dump") else result
        with self.connect() as db:
            row = db.execute("SELECT * FROM line_results WHERE run_id=? AND input_index=?", (run_id, index)).fetchone()
            if row is None:
                raise KeyError((run_id, index))
            if row["invoice_id"] != payload["invoice_id"] or payload["input_index"] != index:
                raise ValueError("Result does not match the stored invoice position")
            if row["status"] != "pending":
                raise ValueError("Completed results are immutable; create a new run for parity comparison")
            refs = payload.get("policy_refs", [])
            expected_refs = json.loads(row["expected_policy_refs_json"])
            classified = payload["status"] in {"decided", "abstained"}
            account_match = (int(payload["status"] == "decided" and payload.get("account") == row["expected_account"])
                             if row["has_gold"] else None)
            ref_match = int(classified and set(expected_refs) <= set(refs)) if row["has_gold"] and expected_refs else None
            ref_exact = int(classified and set(expected_refs) == set(refs)) if row["has_gold"] and expected_refs else None
            joint = int(bool(account_match and ref_match)) if account_match is not None and ref_match is not None else None
            db.execute("""UPDATE line_results SET status=?,result_json=?,predicted_account=?,predicted_policy_refs_json=?,
                confidence_level=?,requires_review=?,candidate_accounts_json=?,account_match=?,policy_ref_match=?,
                policy_ref_exact_match=?,joint_match=?,explanation=? WHERE run_id=? AND input_index=?""", (
                    payload["status"], encode(payload), payload.get("account"), encode(refs),
                    payload.get("confidence", {}).get("level"), int(payload.get("requires_review", True)),
                    encode(payload.get("candidate_accounts", [])), account_match, ref_match, ref_exact, joint,
                    payload.get("explanation", payload.get("message", "")), run_id, index,
                ))

    def run(self, run_id):
        with self.connect() as db:
            row = db.execute("SELECT * FROM runs WHERE run_id=?", (run_id,)).fetchone()
        if row is None:
            raise KeyError(run_id)
        result = dict(row)
        result["metadata"] = json.loads(result.pop("metadata_json"))
        result["summary"] = self.summary(run_id)
        return result

    def rows(self, run_id, *, limit=100, offset=0, status=None, confidence=None, mismatches_only=False):
        if not 1 <= limit <= 10000 or offset < 0:
            raise ValueError("Invalid pagination")
        where, params = ["run_id=?"], [run_id]
        if status:
            where.append("status=?")
            params.append(status)
        if confidence is not None:
            where.append("confidence_level=?")
            params.append(confidence)
        if mismatches_only:
            where.append("(account_match=0 OR policy_ref_match=0)")
        with self.connect() as db:
            rows = db.execute("SELECT * FROM line_results WHERE " + " AND ".join(where) + " ORDER BY input_index LIMIT ? OFFSET ?",
                              (*params, limit, offset)).fetchall()
        decoded = []
        for row in rows:
            item = dict(row)
            for key in list(item):
                if key.endswith("_json"):
                    value = item.pop(key)
                    item[key[:-5]] = json.loads(value) if value is not None else None
            decoded.append(item)
        return decoded

    def summary(self, run_id):
        with self.connect() as db:
            row = dict(db.execute("""SELECT COUNT(*) selected,
                SUM(status='pending') pending, SUM(status='input_invalid') input_invalid,
                SUM(status='error') errors, SUM(status='abstained') abstentions,
                SUM(status IN ('decided','abstained','error')) attempted,
                SUM(account_match IS NOT NULL) account_scored, SUM(account_match=1) account_matches,
                SUM(policy_ref_match IS NOT NULL) reference_scored, SUM(policy_ref_match=1) reference_covered,
                SUM(policy_ref_exact_match=1) reference_exact, SUM(joint_match=1) joint_matches,
                SUM(label_check_json<>'[]') label_check_rows
                FROM line_results WHERE run_id=?""", (run_id,)).fetchone())
        row = {key: int(value or 0) for key, value in row.items()}
        ratio = lambda numerator, denominator: round(numerator / denominator, 6) if denominator else None
        row.update(
            account_agreement_on_attempted=ratio(row["account_matches"], row["account_scored"]),
            policy_reference_coverage_on_attempted=ratio(row["reference_covered"], row["reference_scored"]),
            policy_reference_exact_match_on_attempted=ratio(row["reference_exact"], row["reference_scored"]),
            joint_match_on_attempted=ratio(row["joint_matches"], row["reference_scored"]),
            account_matches_over_selected=ratio(row["account_matches"], row["selected"]) if row["account_scored"] else None,
            review_accuracy=None,
        )
        return row

    def csv_chunks(self, run_id):
        self.run(run_id)  # Unknown runs must not look like an empty successful export.
        fields = ["run_id", "input_index", "source_row_number", "invoice_id", "invoice_date", "vendor", "description",
                  "quantity", "unit_price", "amount", "service_start", "service_end", "expected_account", "expected_policy_refs",
                  "status", "predicted_account", "predicted_policy_refs", "confidence_level", "requires_review",
                  "candidate_accounts", "account_match", "policy_ref_match", "policy_ref_exact_match", "joint_match",
                  "label_check", "input_errors", "explanation", "confidence_label", "confidence_basis", "review_reasons",
                  "missing_information", "decision_source", "model", "policy_sha256", "input_tokens", "output_tokens",
                  "materiality_checks", "pipeline_mode", "initial_account", "initial_status", "initial_confidence",
                  "verification_status", "verification_findings", "initial_elapsed_ms", "verification_elapsed_ms", "audit",
                  "model_nature", "model_support", "model_rationale", "model_confidence", "model_policy_refs",
                  "model_quotes", "model_uncertainties", "cached_input_tokens", "initial_reasoning_tokens",
                  "initial_cache_write_tokens", "initial_cache_write_12h_tokens", "initial_request_sha256"]
        stream = io.StringIO(newline="")
        writer = csv.DictWriter(stream, fieldnames=fields, extrasaction="ignore", lineterminator="\n")
        writer.writeheader()
        yield stream.getvalue()
        offset = 0
        while True:
            rows = self.rows(run_id, limit=500, offset=offset)
            if not rows:
                break
            stream.seek(0)
            stream.truncate(0)
            for row in rows:
                item = {**row["input"], **row}
                result = row["result"] or {}
                evidence = result.get("evidence", {})
                audit = result.get("audit") or {}
                initial = audit.get("initial_decision") or {}
                facts = audit.get("initial_facts") or {}
                item.update(model_nature=facts.get("nature"), model_support=facts.get("support_kind"),
                            model_rationale=facts.get("model_rationale"), model_confidence=facts.get("model_confidence"),
                            model_policy_refs=encode(facts.get("policy_refs", [])),
                            model_quotes=encode(facts.get("evidence_quotes", [])),
                            model_uncertainties=encode(facts.get("uncertainties", [])),
                            cached_input_tokens=evidence.get("usage", {}).get("cached_input_tokens"),
                            initial_reasoning_tokens=audit.get("initial_reasoning_tokens"),
                            initial_cache_write_tokens=audit.get("initial_cache_write_tokens"),
                            initial_cache_write_12h_tokens=audit.get("initial_cache_write_12h_tokens"),
                            initial_request_sha256=audit.get("initial_request_sha256"))
                item.update(confidence_label=result.get("confidence", {}).get("label"),
                            confidence_basis=result.get("confidence", {}).get("basis", []),
                            review_reasons=result.get("review_reasons", []),
                            missing_information=result.get("missing_information", []),
                            decision_source=result.get("decision_source"), model=evidence.get("model"),
                            policy_sha256=evidence.get("policy_sha256"),
                            input_tokens=evidence.get("usage", {}).get("input_tokens"),
                            output_tokens=evidence.get("usage", {}).get("output_tokens"),
                            materiality_checks=result.get("materiality_checks", []),
                            pipeline_mode=audit.get("mode"), initial_account=initial.get("account"),
                            initial_status=initial.get("status"), initial_confidence=initial.get("confidence", {}).get("level"),
                            verification_status=audit.get("verification_status"),
                            verification_findings=(audit.get("verification_facts") or {}).get("findings", []),
                            initial_elapsed_ms=audit.get("initial_elapsed_ms"), verification_elapsed_ms=audit.get("verification_elapsed_ms"),
                            audit=audit)
                for key in ("expected_policy_refs", "predicted_policy_refs", "candidate_accounts", "label_check", "input_errors"):
                    item[key] = encode(item[key])
                for key in ("confidence_basis", "review_reasons", "missing_information", "materiality_checks", "verification_findings", "audit"):
                    item[key] = encode(item[key])
                writer.writerow(item)
            yield stream.getvalue()
            offset += len(rows)

    def export(self, run_id, path: Path):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding="utf-8", newline="") as stream:
            stream.writelines(self.csv_chunks(run_id))

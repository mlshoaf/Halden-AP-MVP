"""Validate bounded submissions before queuing any billable work."""
import csv
from dataclasses import dataclass
from decimal import InvalidOperation
import hashlib
import io
import json

from fastapi import HTTPException, Request

from .gold import record_from_row
from .models import InvoiceLine

MAX_LINES = 10_000
MAX_BYTES = 16 * 1024 * 1024
COLUMNS = set(InvoiceLine.model_fields)
DATES = {"service_start", "service_end"}
LABELS = {"account", "policy_ref"}


@dataclass
class Submission:
    records: list[dict]
    format: str
    digest: str
    ignored: list[str]

    def preview(self):
        invalid = [row for row in self.records if row["input_errors"]]
        return {
            "total": len(self.records), "valid": len(self.records) - len(invalid),
            "invalid": len(invalid), "ignored_columns": self.ignored,
            "examples": [r["input"] for r in self.records[:3]],
            "issues": [{"row": r["source_row_number"], "errors": r["input_errors"]} for r in invalid[:5]],
        }


def csv_rows(text):
    reader = csv.reader(io.StringIO(text, newline=""), strict=True)
    header = [name.strip() for name in next(reader, [])]
    if len(set(header)) != len(header) or "" in header:
        raise ValueError("Use a unique, nonblank name for each column.")
    missing = COLUMNS - DATES - set(header)
    if missing:
        raise ValueError("Missing columns: " + ", ".join(sorted(missing)))
    if set(header) - COLUMNS - LABELS:
        raise ValueError("Unexpected CSV columns. Use the sample headers.")
    if len(set(header) & DATES) == 1:
        raise ValueError("Provide both service date columns or neither.")
    rows = []
    for number, values in enumerate(reader, 2):
        if not values:
            continue
        if len(values) != len(header):
            raise ValueError(f"Record {number} has {len(values)} values for {len(header)} columns.")
        if len(rows) == MAX_LINES:
            raise HTTPException(413, "Split the file into jobs of at most 10,000 lines.")
        rows.append((number, {k: v.strip() for k, v in zip(header, values) if k in COLUMNS}))
    return rows, sorted(set(header) & LABELS)


def unique_fields(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("Duplicate JSON keys are not allowed.")
    return obj


def reject_constant(_):
    raise ValueError("Use finite JSON numbers.")


def json_rows(text):
    payload = json.loads(text, parse_float=str, parse_constant=reject_constant, object_pairs_hook=unique_fields)
    if not isinstance(payload, dict) or set(payload) != {"lines"} or not isinstance(payload["lines"], list):
        raise ValueError('Expected a JSON object with a "lines" array.')
    if len(payload["lines"]) > MAX_LINES:
        raise HTTPException(413, "Send at most 10,000 lines per job.")
    return enumerate(payload["lines"], 1), []


def parse_submission(raw, kind):
    try:
        text = raw.decode("utf-8-sig")
        if "\x00" in text:
            raise ValueError("Use a UTF-8 file without null characters.")
        rows, ignored = csv_rows(text) if kind == "csv" else json_rows(text)
        records = []
        for number, row in rows:
            if not isinstance(row, dict) or set(row) - COLUMNS:
                raise ValueError(f"Record {number} must be an invoice object without labels or extra fields.")
            if any(isinstance(value, (list, dict)) for value in row.values()):
                raise ValueError(f"Record {number} contains a nested value. Supply flat invoice fields.")
            # The ledger and model must use the same ID, including for repeated IDs.
            if isinstance(row.get("invoice_id"), str):
                row["invoice_id"] = row["invoice_id"].strip()
            if not isinstance(row.get("invoice_id"), str):
                row["invoice_id"] = ""
            record = record_from_row(row, source_row_number=number, has_gold=False)
            records.append(record)
        if not records:
            raise ValueError("Provide at least one invoice line.")
        # JSON can contain escaped surrogate characters which SQLite cannot store.
        if kind == "json":
            json.dumps(records, ensure_ascii=False).encode("utf-8")
    except (UnicodeError, csv.Error, json.JSONDecodeError, RecursionError, InvalidOperation, OverflowError):
        raise HTTPException(422, "Check the UTF-8 encoding, delimiters, numbers and file structure.") from None
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    return Submission(records, kind, hashlib.sha256(raw).hexdigest(), ignored)


async def read_submission(request: Request):
    from asyncio import to_thread

    media = request.headers.get("content-type", "").split(";")[0].lower().strip()
    if media not in {"application/json", "text/csv"}:
        raise HTTPException(415, "Use application/json or send the raw CSV file as text/csv.")
    body = bytearray()
    async for part in request.stream():
        if len(body) + len(part) > MAX_BYTES:
            raise HTTPException(413, "Each submission may be at most 16 MiB.")
        body.extend(part)
    return await to_thread(parse_submission, body, "csv" if media == "text/csv" else "json")

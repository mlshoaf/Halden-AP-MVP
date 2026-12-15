"""Bounded policy retrieval and indexed, date-filtered history access."""
import csv
import hashlib
import json
import re
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from .catalog import load_catalog
from .models import InvoiceLine


def tokens(text: str) -> list[str]:
    return re.findall(r"[a-z][a-z0-9]{2,}", text.lower())


def vendor_key(name: str) -> str:
    return " ".join(name.casefold().split())


@dataclass(frozen=True)
class PolicyChunk:
    ref: str
    title: str
    text: str


# Retrieval hints select evidence; they do not select the final account.
HINTS = {
    "2.1": "steel aluminium aluminum copper resin raw bulk lubricant production input",
    "2.2": "bearing motor fastener circuit board wiring harness component assembly casting sensor",
    "2.3": "inbound shipping supplier plant dock delivery import logistics freight",
    "2.4": "outbound customer return shipment shipping courier delivery freight",
    "2.5": "repair maintenance preventive overhaul plant tool drill welding janitorial cleaning",
    "2.6": "software license subscription saas cloud hosting domain data adobe microsoft oracle",
    "2.7": "legal audit tax consulting advice professional brokerage duties customs",
    "2.8": "airfare flight hotel taxi travel lodging dinner entertainment meal client",
    "2.9": "electricity gas water sewer waste recycling telephone internet utility",
    "2.10": "insurance premium liability property workers compensation cyber cargo bond",
    "2.11": "marketing advertising promotional branded brochure sponsorship booth exhibitor",
    "2.12": "office supply paper toner laptop monitor chair desk printer furniture workstation",
    "2.13": "training recruiting conference registration certification background check job advertising",
}

# Retrieve the rules that govern every line, then purchase-specific passages.
# Keywords select passages. Only the rules engine assigns an account.
CORE_POLICY_REFS = ("1.2", "1.3", "1.4", "6.6")
CONTEXT_CHAR_LIMIT = 18500
CUES = (
    (r"freight|ship|rigg|install|commission|site prep|site engineering|delivery", ("2.3", "2.4", "3.3")),
    (r"customs|brokerage|duties|\bduty\b|border entry", ("2.3", "2.7", "A.2")),
    (r"equipment|laptop|printer|chair|desk|machine|workstation|server|tool|scanner|"
     r"monitor|furniture|press brake|useful life|pallet jack|compressor|grinder|docking|backup|workbench|"
     r"storage array|computer|network switch", ("2.12", "2.5", "3.1", "3.2", "A.1")),
    (r"repair|spare part|replacement|overhaul|rebuild|upgrade|retrofit|capacity|diagnosed|maintenance", ("2.5", "3.4", "A.1")),
    (r"bearing|encoder|component|subassembl|motor|finished product", ("2.2", "2.1")),
    (r"steel|resin|additive|copper|alumin", ("2.1", "2.2")),
    (r"conference|trade show|congress|expo|registration|booth|exhibitor|sponsor|symposium|seminar", ("5.1", "2.13", "2.11", "2.8")),
    (r"recruit|executive search|background check|candidate|hiring|job ad", ("5.2", "2.13", "2.7", "2.11")),
    (r"training|seminar|certification|workshop", ("2.13", "2.7")),
    (r"client|entertain|attendee|hospitality|dinner|meal", ("5.3", "2.8")),
    (r"electric|water utility|utility|mobile|wireless|telephone|phone plan|internet|natural gas", ("2.9",)),
    (r"software|cloud|saas|license|subscription", ("2.6",)),
    (r"consult|process mapping|professional|legal|advisory|compliance", ("2.7",)),
    (r"donation|personal use|gift card|charitable|fine|penalty", ("6.5",)),
)
SERVICE_REFS = {"2.5", "2.6", "2.7", "2.8", "2.9", "2.10", "2.11", "2.13"}


class PolicyStore:
    def __init__(self, path: Path, catalog=None):
        self.catalog = catalog or load_catalog(policy_path=path)
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != self.catalog.policy_sha256:
            raise ValueError("Policy changed during startup")
        self.version = self.catalog.latest.policy_version
        self.sha256 = self.catalog.latest.policy_sha256
        self.memo_dates = self.catalog.memo_dates
        self.chunks: dict[str, PolicyChunk] = {}
        text = raw.decode("utf-8-sig")
        headings = list(re.finditer(r"^### ((?:\d+|A)\.\d+) (.+)$", text, re.M))
        for i, match in enumerate(headings):
            body = text[match.end():headings[i + 1].start() if i + 1 < len(headings) else len(text)]
            body = re.split(r"^## ", body, maxsplit=1, flags=re.M)[0].strip()
            self.chunks[match[1]] = PolicyChunk(match[1], match[2], body)
        if not self.chunks or not {ref for r in self.catalog.rules for ref in r.policy_refs} <= self.chunks.keys():
            raise ValueError("Unexpected policy structure; review policy parser and rule mapping")
        self.db = sqlite3.connect(":memory:", check_same_thread=False)
        self.db.execute("CREATE VIRTUAL TABLE policy_fts USING fts5(ref UNINDEXED, content)")
        self.db.executemany("INSERT INTO policy_fts VALUES (?,?)", [
            (c.ref, c.title + " " + c.text + " " + HINTS.get(c.ref, "")) for c in self.chunks.values()
        ])
        self.db.commit()

    def close(self):
        self.db.close()

    def applicable(self, ref: str, invoice_date: date) -> bool:
        return ref not in self.memo_dates or invoice_date >= self.memo_dates[ref]

    def retrieve(self, line: InvoiceLine, extra_refs=(), *, history=()) -> list[PolicyChunk]:
        terms = list(dict.fromkeys(tokens(line.description)))[:60]
        query = " OR ".join('"' + term + '"' for term in terms)
        ranked = [] if not query else [row[0] for row in self.db.execute(
            "SELECT ref FROM policy_fts WHERE policy_fts MATCH ? AND ref LIKE '2.%' "
            "ORDER BY bm25(policy_fts), ref LIMIT 3", (query,)
        )]
        d = line.description.casefold()
        selected = []
        for pattern, refs in CUES:
            if re.search(pattern, d):
                selected.extend(refs)
        # Earlier postings can suggest search terms, never establish the answer.
        # Only recognized policy references from this application's index qualify.
        hints = list(dict.fromkeys(
            ref for example in history for ref in re.split(r"[,;|\s]+", example.get("policy_ref", ""))
            if ref in self.chunks and self.applicable(ref, line.invoice_date)
        ))[:2]
        if "A.1" in hints or any(ref.startswith("3.") for ref in hints):
            selected.extend(("3.1", "3.2", "A.1"))
        if "A.2" in hints:
            selected.extend(("2.3", "2.7", "A.2"))
        if line.service_start or SERVICE_REFS.intersection(selected + ranked + hints) or re.search(
                r"annual|prepaid|advance|premium|contract|retainer|service", d):
            selected.extend(("4.1", "4.2"))
        # Preserve dated overrides and their base sections ahead of optional matches.
        priority = []
        if "A.1" in selected:
            priority.extend(("A.1", "3.1", "3.2"))
        if "A.2" in selected:
            priority.extend(("A.2", "2.7"))
        required = (*CORE_POLICY_REFS, *priority)
        ordered = dict.fromkeys((*required, *selected, *extra_refs, *ranked, *hints))
        result = []
        used = 0
        for ref in ordered:
            if not self.applicable(ref, line.invoice_date):
                continue
            chunk = self.chunks[ref]
            # Quote the source directly. Section 1.3 has two precedence rules.
            excerpt = "\n\n".join(chunk.text.split("\n\n")[:2 if ref == "1.3" else 1])
            if ref == "1.3":
                excerpt += self.catalog.at(line.invoice_date).amendment_text
            if used + len(excerpt) > CONTEXT_CHAR_LIMIT:
                if ref in required:
                    raise ValueError("Core policy context exceeds its budget")
                continue
            result.append(PolicyChunk(ref, chunk.title, excerpt))
            used += len(excerpt)
        return result


class HistoryStore:
    def __init__(self, source: Path, cache_dir: Path):
        digest = hashlib.sha256(source.read_bytes()).hexdigest()
        cache_dir.mkdir(parents=True, exist_ok=True)
        self.path = cache_dir / f"history-{digest[:16]}-v1.sqlite3"
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("PRAGMA busy_timeout=30000")
            db.execute("CREATE TABLE IF NOT EXISTS metadata (key TEXT PRIMARY KEY, value TEXT)")
            if db.execute("SELECT value FROM metadata WHERE key='ready'").fetchone():
                return
            db.execute("CREATE TABLE IF NOT EXISTS history (invoice_id TEXT PRIMARY KEY, invoice_date TEXT, vendor_key TEXT, payload TEXT)")
            db.execute("CREATE INDEX IF NOT EXISTS history_vendor_date ON history(vendor_key, invoice_date)")
            db.execute("CREATE VIRTUAL TABLE IF NOT EXISTS history_fts USING fts5(invoice_id UNINDEXED, description)")
            with source.open(newline="", encoding="utf-8-sig") as stream:
                rows = list(csv.DictReader(stream))
            db.execute("DELETE FROM history")
            db.execute("DELETE FROM history_fts")
            db.executemany("INSERT INTO history VALUES (?,?,?,?)", [
                (r["invoice_id"], r["invoice_date"], vendor_key(r["vendor"]), json.dumps(r)) for r in rows
            ])
            db.executemany("INSERT INTO history_fts VALUES (?,?)", [(r["invoice_id"], r["description"]) for r in rows])
            db.execute("INSERT OR REPLACE INTO metadata VALUES ('ready',?)", (digest,))

    def known_vendor(self, line: InvoiceLine) -> bool:
        with closing(sqlite3.connect(self.path)) as db, db:
            return db.execute(
                "SELECT 1 FROM history WHERE vendor_key=? AND invoice_date<? AND invoice_id<>? LIMIT 1",
                (vendor_key(line.vendor), line.invoice_date.isoformat(), line.invoice_id),
            ).fetchone() is not None

    def examples(self, line: InvoiceLine, limit: int = 3, before: date | None = None) -> list[dict]:
        terms = list(dict.fromkeys(tokens(line.description)))[:40]
        if not terms:
            return []
        query = " OR ".join('"' + t + '"' for t in terms)
        with closing(sqlite3.connect(self.path)) as db, db:
            result = db.execute(
                "SELECT h.payload FROM history_fts f JOIN history h ON h.invoice_id=f.invoice_id "
                "WHERE history_fts MATCH ? AND h.invoice_date<? AND h.invoice_id<>? "
                "ORDER BY bm25(history_fts) LIMIT ?",
                (query, min(line.invoice_date, before).isoformat() if before else line.invoice_date.isoformat(), line.invoice_id, limit),
            ).fetchall()
        return [json.loads(r[0]) for r in result]

"""Exercise a running local service. Only --live submits invoices to the model."""
import argparse
import csv
import io
import json
import os

import httpx
from dotenv import load_dotenv

from .config import ROOT


def require(condition, message):
    if not condition:
        raise ValueError(message)


def check(client, live=False):
    health = client.get("/health").raise_for_status().json()
    print(f"Service: {health['status']} | {health['model']} | policy {health['policy_version']}")
    paths = client.get("/openapi.json").raise_for_status().json()["paths"]
    require("post" in paths["/v2/code"], "The running server does not expose POST /v2/code.")
    home = client.get("/").raise_for_status().text
    for path in ("/docs", "/upload", "/status"):
        require(f'href="{path}"' in home and client.get(path).status_code == 200,
                f"Home navigation unavailable for {path}.")
    invalid = client.post("/v2/code", json={"lines": []})
    require(invalid.status_code == 422 and invalid.json()["error_code"] == "invalid_request",
            "An empty batch must return HTTP 422.")
    print("PASS  Server, API schema, home navigation and invalid-input handling")
    if not live:
        print("No model calls. Run python run.py smoke --live to test two invoice lines.")
        return
    require(health["model_configured"], "Restart python run.py and enter a key, or set OPENAI_API_KEY before startup.")
    payload = json.loads((ROOT / "examples/request.json").read_text(encoding="utf-8"))
    response = client.post("/v2/code", json=payload).raise_for_status().json()
    rows, run_id = response["results"], response["request_id"]
    print(f"Run: {run_id}")
    require(len(rows) == 2, "Expected two results.")
    for i, row in enumerate(rows):
        require(row["input_index"] == i and row["invoice_id"] == payload["lines"][i]["invoice_id"],
                "Invoice order changed.")
        if row["status"] == "error":
            raise ValueError(f"{row['error_code']}: {row['message']}")
        print(f"{row['invoice_id']} | {row['status']} | GL {row['account']} | review {row['requires_review']}")
        require(row["status"] == "decided" and row["account"] == "6800" and row["explanation"].strip(),
                f"Inspect {row['invoice_id']}: expected an explained office supply decision.")
        require("2.12" in row["policy_refs"], "Missing office supply policy reference.")
    require(not rows[0]["requires_review"], "Inspect the known vendor review flag.")
    require(rows[1]["requires_review"] and {"new_vendor", "vendor_instruction"} <= set(rows[1]["review_reasons"]),
            "Expected new vendor and vendor instruction controls.")
    path = f"/v2/runs/{run_id}"
    saved = client.get(path).raise_for_status().json()
    require(saved["status"] == "complete" and saved["summary"]["attempted"] == 2, "Run did not finish.")
    results = client.get(path + "/results").raise_for_status().json()["results"]
    require([r["invoice_id"] for r in results] == [r["invoice_id"] for r in rows], "Saved rows differ.")
    exported = client.get(path + "/export.csv").raise_for_status()
    records = list(csv.DictReader(io.StringIO(exported.text)))
    require(len(records) == 2 and all(
        r["invoice_id"] == rows[i]["invoice_id"] and r["predicted_account"] == rows[i]["account"]
        and r["model_rationale"] and r["model_confidence"] for i, r in enumerate(records)
    ), "CSV missing rows, decisions or diagnostics.")
    print(f"CSV: {exported.url}")
    print("PASS  Two live decisions, review controls, saved results and CSV export")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="Submit two example lines. Provider charges apply.")
    args = parser.parse_args(argv)
    load_dotenv(ROOT / ".env", override=False)
    url = "http://127.0.0.1:" + os.getenv("PORT", "8000")
    try:
        with httpx.Client(base_url=url, trust_env=False, timeout=120) as client:
            check(client, args.live)
    except httpx.ConnectError:
        parser.exit(1, f"No service at {url}. Start python run.py in another terminal first.\n")
    except (httpx.HTTPError, ValueError, KeyError, OSError) as error:
        parser.exit(1, f"Smoke check failed: {error}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

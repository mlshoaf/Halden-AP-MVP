"""Offline integration test at monthly scale, including the public HTTP client."""
import csv
import json
import socket
import threading
import time
from pathlib import Path
from urllib.request import urlopen

import uvicorn

from ap_coder.api import create_app
from ap_coder.config import ROOT, Settings
from examples.submit_job import run
from test_release import OfficeInterpreter


def exercise(tmp, size):
    stub = OfficeInterpreter()
    settings = Settings(cache_dir=tmp, results_db=tmp / "test.sqlite", concurrency=8)
    app = create_app(settings, stub)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        base = "http://127.0.0.1:" + str(sock.getsockname()[1])
        server = uvicorn.Server(uvicorn.Config(app, log_level="error"))
        worker = threading.Thread(target=server.run, kwargs={"sockets":[sock]}, daemon=True)
        worker.start()
        try:
            for _ in range(100):
                if server.started:
                    break
                time.sleep(.1)
            assert server.started
            example = json.loads((ROOT / "examples/request.json").read_text())
            rows = [dict(example["lines"][i % 2], invoice_id=f"AP-{i//2}") for i in range(size)]
            rows[size // 2]["amount"] = -1
            js = tmp / "month.json"
            js.write_text(json.dumps({"lines": rows}), encoding="utf-8")
            file = tmp / "month.csv"
            with file.open("w", newline="", encoding="utf-8-sig") as stream:
                writer = csv.DictWriter(stream, fieldnames=rows[0].keys())
                writer.writeheader()
                writer.writerows(rows)
            for source in (js, file):
                dest = source.with_suffix(".results.csv")
                info = run(base, source, dest, preview=True)
                assert info["valid"] == size - 1
                calls = stub.calls
                job = run(base, source, dest, interval=1)
                assert job["total"] == job["completed"] == size
                assert job["decided"] == size - 1 and job["invalid"] == 1 and job["errors"] == 0, job
                with dest.open(newline="", encoding="utf-8") as stream:
                    report = list(csv.DictReader(stream))
                assert len(report) == size
                assert all(row["invoice_id"] == rows[i]["invoice_id"] and int(row["input_index"]) == i
                           for i, row in enumerate(report))
                assert report[size // 2]["status"] == "input_invalid"
                assert all(row["model_rationale"] and row["account"] == "6800" for row in report if row["status"] != "input_invalid")
                with urlopen(base + job["results_url"] + "?limit=1000&offset=" + str(size - 1)) as response:
                    assert json.load(response)["results"][0]["input_index"] == size - 1
                again = run(base, source, dest, interval=1)
                assert again["job_id"] == job["job_id"] and stub.calls == calls + size - 1
                print("PASS", source.name, size, "positions, duplicate IDs, invalid row, pagination, safe retry", flush=True)
        finally:
            server.should_exit = True
            worker.join(10)


def test_month(tmp_path):
    # Explicit opt-in via python run.py test tests/check_bulk.py -q -s
    exercise(tmp_path, 3000)

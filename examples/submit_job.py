"""Submit a whole JSON or CSV file, poll its receipt, then download the CSV. No dependencies."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


def run(base, source, output, key=None, preview=False, interval=2):
    body = source.read_bytes()
    media = {".json": "application/json", ".csv": "text/csv"}.get(source.suffix.lower())
    if not media:
        raise ValueError("Choose a .json or .csv file.")
    # Use the same key and bytes when retrying after an interrupted connection.
    headers = {"Content-Type": media, "Idempotency-Key": key or hashlib.sha256(body).hexdigest()}
    path = "/v2/jobs/preview" if preview else "/v2/jobs"
    with urlopen(Request(base + path, data=body, headers=headers), timeout=90) as response:
        job = json.load(response)
    if preview:
        print(f"{job['total']} lines, {job['valid']} valid, {job['invalid']} invalid. No coding requested.")
        return job

    print("Job", job["job_id"], flush=True)
    while True:
        print(f"{job['status']}  {job['completed']}/{job['total']}  {job['progress_pct']}%", flush=True)
        if job["status"] == "complete":
            break
        if job["status"] not in {"queued", "running", "pausing"}:
            raise SystemExit(f"{job['message']} Open {base}/upload?job={job['job_id']} to check the job.")
        time.sleep(interval)
        with urlopen(base + job["status_url"], timeout=30) as response:
            job = json.load(response)

    partial = output.with_suffix(output.suffix + ".part")
    with urlopen(base + job["download_url"], timeout=90) as response, partial.open("wb") as stream:
        shutil.copyfileobj(response, stream)
    partial.replace(output)
    print(f"Saved {output}. For review: {job['requires_review']}. "
          f"Invalid: {job['invalid']}. Processing errors: {job['errors']}.")
    return job


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path)
    parser.add_argument("-o", "--output", type=Path, default=Path("ap-results.csv"))
    parser.add_argument("--base", default="http://127.0.0.1:8000")
    parser.add_argument("--key", help="Unique submission ID for retries. Defaults to a file hash. Never supply a credential.")
    parser.add_argument("--preview", action="store_true", help="Validate only, without invoking the model")
    args = parser.parse_args()
    if args.file.resolve() == args.output.resolve():
        parser.error("Choose an output path different from the input.")
    try:
        run(args.base.rstrip("/"), args.file, args.output, args.key, args.preview)
    except HTTPError as exc:
        raise SystemExit(f"HTTP {exc.code}: {exc.read().decode('utf-8', errors='replace')}") from None
    except (URLError, OSError, ValueError) as exc:
        raise SystemExit(f"{exc}. Check the server and retry with the same file and submission ID.") from None


if __name__ == "__main__":
    main()

# Test guide

Run these commands beside `run.py`. The first invocation installs dependencies. All checks below the first two headings work without a provider key. Run against a clean copy with default settings.

## 1. Local checks

| Command | Expected result |
| --- | --- |
| `python run.py spec` | Verifies the generated [rule index](RULES.md) and four schemas. |
| `python run.py test -q` | The default suite passes. It covers validation, policy boundaries, retrieval, confidence, provider failures, API responses, jobs and exports. The pinned Starlette test client may emit a deprecation warning. |
| `python run.py evaluate --mode rules` | All 50 authored cases pass using supplied facts. Inspect `evaluation/rules-results.json` for details. |
| `python run.py benchmark prepare` | A local run contains 10,000 history rows, 9,990 pending and 10 invalid. Nothing is coded. |
| `python run.py throughput` | Verifies the exact 100 October lines and labels. The SHA-256 starts with `19c52976`. |
| `python run.py test tests/check_bulk.py -q -s` | One additional integration test prints a PASS for each of JSON and CSV. Each sends 3,000 lines to a local server with a substitute interpreter and checks order, duplicate IDs, one invalid row, paging, download and retry safety. |

The integration test measures application behavior only. For a deliberate schema or rule index change, regenerate with `python run.py spec --write` and review the diff before rerunning the checks.

## 2. Fresh startup and preview

Start `python run.py` in one terminal. Press Enter at the key prompt. Leave it running and execute the following in a second terminal.

```sh
python run.py smoke
python examples/submit_job.py examples/request.json --preview
python examples/submit_job.py ap_history.csv --preview
```

Expect a server and schema PASS including rejection of an empty batch, then previews of **2 valid** lines and **9,990 valid / 10 invalid** lines. The [upload page](http://127.0.0.1:8000/upload) should show the same history counts. Stop at preview to avoid sending invoices for coding.

Open the [home page](http://127.0.0.1:8000/) and check all three choices.

1. **API Direct** should open Swagger UI. Look for POST `/v2/code` with single-line and batch examples and the **Schemas** section. Use the browser Back button to return home.
2. **CSV Upload** should show the drop area. Try **Preview sample data**, then **Change file** and drag in a CSV. With no key configured, a valid preview must leave **Run coding** disabled. Click the Halden logo to return home.
3. **System Health** should show **Online** and **Preview only**. Click **Check again** and confirm the timestamp updates. Open **View health JSON** to verify `model_configured` is false. These checks do not contact OpenAI.

For a completed job, download the CSV from **Recent jobs**. Count `decided` lines separately for `requires_review` False and True. Then count `abstained`, `input_invalid` and `error`. The five rows on screen should sum to the file length and 100%. During processing, the table includes a pending row.

To check the [October sample](examples/october-2026-100.csv), start `python run.py --history-before 2026-10-01`. Verify the cutoff appears in preview along with 100 valid lines, zero invalid and two ignored historical fields. The default suite checks the order, inputs and posted labels against the locked benchmark.

## 3. Optional live checks with charges

Only run these with authorized data and an OpenAI key. Standalone commands read their own environment or prompt for a key. A key entered at server startup stays in that process.

| Command | What it exercises |
| --- | --- |
| `python run.py smoke --live` | Restart the server with a key first. Two office supply lines should return 6800 and `2.12`. Only the new vendor line with an instruction should require review. Checks saved results and CSV. |
| `python run.py evaluate --mode live --split boundary_review` | Ten authored boundary cases, end to end. Inspect `evaluation/live-results.json` for deviations. |
| `python run.py benchmark live --month 2026-10 --limit 100` | Single-line processing against historical postings. Save the printed run ID for querying and export. |
| `python run.py throughput --models TL TH LL LH --live` | Four runs of 100 lines using five lines per call and six concurrent calls. T and L denote Terra and Luna. The second letter denotes low or high reasoning. |
| `python run.py throughput --live` | Six 100-line Terra low trials, A–F. F selects a batch size from completed C–E trials. |

For a saved benchmark, replace `RUN_ID` with the printed ID.

```sh
python run.py benchmark query --run-id RUN_ID --mismatches-only
python run.py benchmark export --run-id RUN_ID --output evaluation/gold-results.csv
```

The two throughput studies save `comparison.csv`, `line-comparison.csv` and per-run evidence under `evaluation/throughput-results-models/` or `evaluation/throughput-results/` respectively. Replace `--live` with `--report-only` to rebuild tables from completed local trials. A new live study needs a fresh `--output` directory. Keep raw results private.

[Recorded results](EVALUATION.md) provide a comparison point. Live responses, retries, cache usage, elapsed time and costs can vary.

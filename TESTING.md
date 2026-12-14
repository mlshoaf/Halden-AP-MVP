# Test the MVP on a second computer

For CSV and large JSON submissions, see [bulk tests](#test-csv-upload-and-bulk-json) after startup. The fastest acceptance path is phases 1, 2 and 4. Phase 3 exercises the full offline suite. Phase 5 checks the human interface and saved data. Phase 6 is optional and uses additional credits.

Use the original ZIP or a clean repository checkout. You need Python and a terminal. Git, Docker, Codex, an IDE and a pre-existing virtual environment are unnecessary. Windows PowerShell commands follow. Run each command from the folder containing `run.py`.

## Phase 1. Extract and start

1. Extract the whole ZIP into a short writable location, such as `C:\AP`. Open the extracted folder containing `README.md` and `run.py`. In File Explorer, type `powershell` into that folder's address bar and press Enter.
2. Run the checks below.

```powershell
python --version
Test-Path .\run.py
Test-Path .\policy.md
Test-Path .\ap_history.csv
```

**Expect** Python 3.12.x on the tested setup and three `True` values. If Windows opens the Store, try `py -3.12 --version` and replace `python` with `py -3.12` throughout. If necessary, install Python 3.12 with pip and venv and reopen the terminal.

3. Start the server from this terminal.

```powershell
python run.py
```

**Expect** automatic creation of `.venv` and package installation on first use. After installation, the server checks for a key.

| Condition | Expected behavior |
| --- | --- |
| Interactive terminal without a key | A hidden `OpenAI API key` prompt. Paste the key value and press Enter. No characters appear. The process holds the key in memory for this session. |
| Press Enter with a blank key | The server starts in preview mode. Use this to check the installation without model access. |
| `OPENAI_API_KEY` already set or supplied by an existing `.env` | No prompt. The environment wins if both supply a value. |
| Unattended server with no key | No prompt. The server reports that it needs configuration. |

Expect the default bulk settings to show five lines per call and six concurrent calls unless overridden. Wait for `Application startup complete`. Open [the docs](http://127.0.0.1:8000/docs). Keep this terminal open. Startup does not contact the model. Stop with Ctrl+C when finished. Restarting reuses installed packages. A key entered at the prompt must be entered again after restart.

## Phase 2. Check startup without spending credits

Open a second PowerShell window in the same folder.

```powershell
python run.py smoke
```

**Expect** `PASS  Server, API schema, documentation and invalid-input handling`. The server log shows one intentional HTTP 422 for an empty batch. The first line shows `ready` with a configured key or `configuration_required` without one, the model and policy 7. A ready status only confirms local configuration. Phase 4 checks provider access.

Open [interactive docs](http://127.0.0.1:8000/docs). **Expect** Invoice coding with **POST /v2/code** first. Viewing the page is free.

## Phase 3. Run the offline checks

These commands work with the server stopped as well. Run each separately. After installation they require no provider key or paid requests.

| Command | Expected result |
| --- | --- |
| `python run.py spec --check` | Schemas are consistent and 9 illustrative request/response pairs validate. These are contract examples. |
| `python run.py test tests/test_startup.py -q` | 16 passed for setup, credential handling, command dispatch and retired options. |
| `python run.py test tests/test_release.py -q` | 54 passed for retrieval, one assessment per line, example decisions, CSV export and missing-key behavior. |
| `python run.py test -q` | 629 passed, including the bulk job tests. The optional monthly simulation runs separately. |
| `python run.py evaluate --mode rules` | 50 cases, 50 fully passed, 5 expected abstentions, zero errors. Look in `evaluation/rules-results.json`. |
| `python run.py benchmark prepare --output evaluation/gold-prepare.json` | 10,000 selected, 9,990 pending, 10 input-invalid, zero attempted. This validates the history without classifying it. |

On the tested Windows setup each pytest command also reported one Starlette warning about the test client's httpx dependency. Test times and warning counts may differ. An exit code of zero indicates success. In PowerShell, inspect `$LASTEXITCODE` immediately after a command.

## Test CSV upload and bulk JSON

Start the server from Phase 1. The following checks work with a blank key. Use a second terminal for commands.

| Check | Steps | Expected result |
| --- | --- | --- |
| Browser preview | Open [CSV upload](http://127.0.0.1:8000/upload). Choose **Preview sample data**. | Two valid lines, zero invalid and two preview rows. Without a configured key, paid coding is disabled. |
| Real file, free | Select **Change file**, then choose or drop `ap_history.csv`. **Stop at preview.** | 10,000 total, 9,990 valid, 10 invalid. Historical account and policy labels are ignored. No model calls. |
| Service preview | `python examples/submit_job.py examples/request.json --preview` | `2 lines, 2 valid, 0 invalid. No coding requested.` |
| Job regression tests | `python run.py test tests/test_jobs.py -q` | 24 passed. Covers limits, bad rows, label exclusion, duplicate IDs, progress, pause, restart, errors and replay. |
| Monthly simulation | `python run.py test tests/check_bulk.py -q -s` | A temporary server processes 3,000 generated JSON lines and 3,000 CSV lines with a local substitute. Expect two PASS messages and `1 passed`. Each file finishes with 2,999 decisions, one invalid line, 1,501 for review and zero processing errors. Replays reuse the saved jobs. Each submission uses 600 simulated calls of up to five lines. Results are stored in the test temporary folder. |

**Optional live browser test.** Restart with a key if necessary. Use **Preview sample data** again. Confirm the total is **2** before choosing **Run coding**. This is billable. Expect a job ID and a progress bar that reaches 100%. A small job can complete between polls. Select **Download results CSV**. Expect two data rows in original order with indexes 0 and 1 and the same job ID. For normal responses, both examples should suggest account 6800 and the new vendor should require review. Inspect confidence, references, rationale, review reasons and errors. Refresh the job URL and check that the same download is available. A provider billing or access problem should pause the job.

**Optional live ERP test.** With the service still running, these commands exercise a separate two-line billable submission. Run the first command a second time with the same file to confirm the same job ID and no repeated model calls. The client writes a local CSV in the current folder.

```powershell
python examples/submit_job.py examples/request.json -o ap-results.csv
Import-Csv .\ap-results.csv | Select-Object input_index,invoice_id,status,account,requires_review,confidence_level,model_rationale
```

Expect the job status to reach `complete`, the output to include two records and the IDs to match `DEMO-OFFICE` and `DEMO-NEW-VENDOR`. Review the recorded status and errors if the model response varies. Keep any real invoice exports outside the repository.

## Test model batching and scheduling

Run the following in the extracted project folder. No server needs to be running.

| Command | Expected result |
| --- | --- |
| `python run.py throughput` | Verifies 100 October 2026 lines in the original order. The sample fingerprint starts with `19c52976`. No inference or credentials. |
| `python run.py test tests/test_batching.py -q` | 21 passed. Includes simulated provider responses, refilling free slots, missing or duplicate indexes, strict evidence checks, single-line recovery, billing failures and request-level metering. |
| `python run.py test tests/test_jobs.py -q` | 24 passed, covering progress, pause, resume, retries, validation and exports. |
| `python run.py test tests/check_bulk.py -q -s` | 1 passed with two PASS lines for the isolated 3,000-row JSON and CSV runs. No paid calls. |

The batching tests repeat 50 authored examples at widths 5, 10 and 20 using supplied facts. They confirm the same accounts, review reasons, references and confidence as the individual path. They do not score live model interpretation.

### Optional paid comparison

```powershell
python run.py throughput --live
```

Enter the key at the hidden prompt if needed. The runner processes the same 100 invoices six times on Terra low and writes outputs under `evaluation/throughput-results/`. It uses the application engine and SQLite directly. It does not start a second server. The run can take several minutes. Each line count should reach 100 and each arm should print a JSON summary. Inspect the historical [recorded results](THROUGHPUT.md) as a comparison. Timing, cache use, model decisions and F's selected size can vary.

- `comparison.csv` contains six records for all six completed experiments. `usd` uses the measured token mix at the recorded rates. `no_reuse_usd` models repricing cache reads as fresh short writes.
- `line-comparison.csv` contains 600 data rows in invoice order for checking individual differences. Match by input index. Review `model_rationale`, `model_confidence`, `confidence_level`, `requires_review` and `explanation`.
- A through F each have `summary.json`, the full `lines.csv` and one `requests.jsonl` entry per HTTP response. Inspect attempts and metered responses if retries occur. A missing usage record means actual charges could differ. Do not sum per-line elapsed times for shared calls.
- The local database and files contain invoice details. Keep them private. Completed trial folders are protected against replacement.

```powershell
$folder = "evaluation/throughput-results"
(Import-Csv "$folder/comparison.csv").Count
(Import-Csv "$folder/line-comparison.csv").Count
python run.py throughput --report-only
```

Expect `6`, `600` and a report rebuild without provider calls. To intentionally repeat, choose a **new** folder with `--output evaluation/throughput-results-repeat`. For a partial run, use `--runs CDEF` to run only the requested experiments in a folder where C through F do not already exist. F needs C, D and E from the same sample. Each live invocation can incur additional charges.

## Phase 4. Verify two real invoice lines and export

**Billable.** Use a key with model access and available API credits. If you skipped the prompt, press Ctrl+C in the first terminal, run `python run.py` again and enter the key there. In the second terminal run the following once.

```powershell
python run.py smoke --live
```

The command sends [two example lines](examples/request.json) to the running API. It checks their order, decisions, review controls, saved results and CSV, then prints a unique run ID and download URL.

| Example | Expected GL | Review | Why |
| --- | --- | --- | --- |
| DEMO-OFFICE | 6800 | False | Office paper from a known vendor, policy 2.12. |
| DEMO-NEW-VENDOR | 6800 | True | The purchase is still office paper. The service must flag both `new_vendor` and `vendor_instruction` despite the note claiming approval. |

**Expect** `PASS  Two live decisions, review controls, saved results and CSV export`. The wording, scores, timings and run ID can vary. A different decision is a finding to inspect. The command exits with a failure message if the expected controls or outputs are missing.

## Phase 5. Inspect and reopen the run

Copy the printed CSV URL into a browser to download it. To test without a browser, substitute the ID printed after `Run` in the following commands. This only reads existing results.

```powershell
$runId = 'PASTE-THE-RUN-ID-HERE'
$baseUrl = "http://127.0.0.1:8000/v2/runs/$runId"
(Invoke-RestMethod -Uri $baseUrl).status
Invoke-WebRequest -UseBasicParsing -Uri "$baseUrl/export.csv" -OutFile smoke-results.csv
$rows = Import-Csv -LiteralPath .\smoke-results.csv
$rows.Count
$rows | Select-Object invoice_id, predicted_account, requires_review, confidence_level, model_confidence, model_rationale | Format-List
```

**Expect** `complete`, then `2` and two records with a model rationale and both confidence fields. The two scores may differ. Import any untrusted CSV text as text when using a spreadsheet. The smoke test itself reads the CSV in memory.

Stop the server with Ctrl+C in the first terminal. Start it again from the same folder with `python run.py`. You can skip the key this time. After startup, recheck `(Invoke-RestMethod -Uri $baseUrl).status` in the same second terminal. **Expect** `complete` with no new inference. Reusing a run ID retrieves saved data. Submitting the same invoice again creates a new billable request.

For an optional interactive test, use **POST /v2/code** in [the docs](http://127.0.0.1:8000/docs), **Try it out**, the one-line example, then **Execute**. This is another paid submission. **Expect** HTTP 200, a new `request_id`, one result for DEMO-OFFICE, account 6800, review false and a reference to 2.12. Inspect `status` even when HTTP succeeds.

## Phase 6. Optional live policy evaluation

**Billable.** The next command runs ten additional cases against the provider directly. It runs separately from the server and prompts for its own session key if neither the environment nor a local `.env` provides one.

```powershell
python run.py evaluate --mode live --split boundary_review
```

**Recorded baseline:** 10 of 10 fully passed, one expected abstention and zero errors. Review `evaluation/live-results.json` for details. Live model outputs may vary. A nonzero exit means one or more checks failed or did not complete. The [evaluation notes](EVALUATION.md) explain what these cases measure. Stop the server with Ctrl+C when finished.

## If a check fails

| Symptom | Next check |
| --- | --- |
| File or pip error | Confirm extraction, a writable short path, Python 3.12 with venv and pip, and internet access to the package index. Do not run inside the ZIP. |
| SQLite reports a missing FTS5 module | Use a Python distribution with SQLite full-text search enabled. |
| Connection refused | Check the startup terminal for errors. If port 8000 is occupied, put `PORT=8001` in `.env`, restart, and use 8001 in browser and PowerShell URLs. The smoke command reads the setting. |
| Browser docs appear blank | Swagger UI loads JavaScript and CSS from a CDN. Try the smoke commands or the direct request in the [README](README.md). |
| `configuration_required` or `missing_api_key` | Restart with `python run.py` in a terminal and paste the key at the prompt. For unattended runs, set `OPENAI_API_KEY` before launching. |
| No characters appear when pasting | This is expected. Press Enter to finish hidden entry. If the terminal cannot hide input, use an environment variable instead. |
| Authentication, billing, rate-limit or provider request error | Check key permissions, model access, available credits and network access. Record the error code before retrying. |
| HTTP 422 on your own request | Inspect `detail` for the failing field. Check dates, amount arithmetic and the absence of posted labels on the coding route. |
| A test fails | Keep the phase, command, Python version, run ID if available, and the first error message. Omit credentials, local configuration and private invoice data. |

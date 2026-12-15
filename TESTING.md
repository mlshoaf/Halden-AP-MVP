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
3. **System Health** should show **Online** and **Preview only**. Click **Check again** and confirm the timestamp updates. Open **View health JSON** to verify `model_configured` is false. With no model overrides, expect `model` to be `gpt-6-luna` and `reasoning_effort` to be `low`. These checks do not contact OpenAI.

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

The locked four-model comparison uses 120 seconds per call for Luna and Terra High. The running API keeps its 45-second default. To match the Luna benchmark timeout for a manual run, set `MODEL_TIMEOUT_SECONDS=120` before startup.

For a saved benchmark, replace `RUN_ID` with the printed ID.

```sh
python run.py benchmark query --run-id RUN_ID --mismatches-only
python run.py benchmark export --run-id RUN_ID --output evaluation/gold-results.csv
```

The two throughput studies save `comparison.csv`, `line-comparison.csv` and per-run evidence under `evaluation/throughput-results-models/` or `evaluation/throughput-results/` respectively. Replace `--live` with `--report-only` to rebuild tables from completed local trials. A new live study needs a fresh `--output` directory. Keep raw results private.

[Recorded results](EVALUATION.md) provide a comparison point. Live responses, retries, cache usage, elapsed time and costs can vary.

## Monthly policy change

The demo raises the mandatory review threshold from $25,000 to $30,000 for invoices dated January 1, 2027 onward. This example is hypothetical. Nothing changes in the supplied `policy.md`, the sign-off or the Python files.

### 1. Preview for free

From the folder containing `run.py`, run the following in PowerShell. No server, key or model call is needed.

```powershell
python run.py test tests/test_monthly_policy.py -q
python run.py policy check examples/january-2027.md --probe 2026-12-31 27000
python run.py policy check examples/january-2027.md --probe 2027-01-01 27000
python run.py policy check examples/january-2027.md --probe 2027-01-01 30000
```

Expect all policy tests to pass. The probe uses known-vendor raw steel with fixed facts, leaving only the review limit to test. The printed diff shows `RV-LARGE` changing from 25000 to 30000.

| Invoice date | Amount | Version | GL | Review | Reason |
| --- | ---: | --- | --- | --- | --- |
| 2026-12-31 | $27,000 | 7 | 5100 | True | over_limit |
| 2027-01-01 | $27,000 | 2027.01-demo | 5100 | False | none |
| 2027-01-01 | $30,000 | 2027.01-demo | 5100 | True | over_limit |

To test another threshold, copy [the amendment](examples/january-2027.md) to a new Markdown file, change the quoted value and run `policy check` against that file. Values must be positive and USD amounts may have up to two decimal places. Test immediately below, at and above the threshold. A misspelled key, an unknown GL, conflicting limits or an out-of-order date must fail.

### 2. Publish a local demo and verify it

```powershell
python run.py policy publish examples/january-2027.md --reviewer "Local demo" --output policy-releases/demo.json
python run.py policy inspect policy-releases/demo.json --probe 2027-01-01 27000
```

Expect a release checksum and the same January result. Publishing creates a new file and refuses to overwrite an existing release. Reuse `inspect` or choose a fresh filename on repeat runs. A changed release or mismatched base stops activation. Review records are local attestations. The checksum detects accidental edits. Production requires authenticated approvals and protected release storage.

### 3. Activate and roll back

Stop any running server with Ctrl+C. In PowerShell, set the selection only for this shell and restart.

```powershell
$env:AP_POLICY_RELEASE = (Resolve-Path .\policy-releases\demo.json).Path
python run.py
```

Press Enter for free preview. [System Health](http://127.0.0.1:8000/status) shows today's version and the dated schedule. [Health JSON](http://127.0.0.1:8000/health) includes the release digest and the amendment starting on 2027-01-01. CSV preview of [review-limit.csv](examples/review-limit.csv) should show three valid lines. The offline tests exercise both JSON and CSV coding using a substitute interpreter.

For an optional live check that incurs charges, restart with a key, upload that CSV and choose **Run coding**. The office-paper example should return GL 6800. Check the CSV columns `policy_version`, `policy_sha256` and `review_reasons`. Expect the same review sequence as the probe if the model identifies office supplies. Other review controls remain independent. Batches spanning versions use separate requests to isolate excerpts.

For rollback, stop the server, restore the previous release path or clear the variable for the original configuration. Clear any selection in a local `.env` as well.

```powershell
Remove-Item Env:AP_POLICY_RELEASE -ErrorAction SilentlyContinue
python run.py
```

Expect version 7, an empty amendment list and the original $25,000 limit. Saved runs keep their original evidence. A job started on a different release needs its original configuration to resume.

### Supported amendments

Use one fenced TOML block with the example heading. In `[thresholds]` use `review_usd`, `small_usd`, `capitalization_usd`, `prepaid_usd`, `prepaid_months` (whole months), or `entertainment_usd`. An optional `[accounts]` table maps an existing purchase nature to a permitted expense account, for example `marketing = "6900"`. Asset and prepaid controls stay mandatory. Review [purchase mappings](specs/policy_bindings.json) alongside the [base catalog](specs/rule_catalog.json). Each base mapping names a catalog rule and its zero-based account option.

For the next month use a unique version and a date later than the previous amendment. The first date must follow the existing September 2026 memo. Supply `--previous policy-releases/demo.json` to **both** `check` and `publish` to carry earlier changes forward. Without `--previous` the starting point is the original signed catalog. Use a new output path. The complete ordered history is embedded in each release.

The model receives the effective changes with the precedence section. Python enforces the same resolved values. New facts, operators, account codes and unsupported policy language still need engineering review. The locked throughput experiment always runs the original policy for reproducibility.

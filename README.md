# Halden AP invoice coding API

Submit invoice lines to get a general ledger account recommendation, a review decision, a checkable explanation and policy references. The service can withhold an account and explain what is missing. Approval and posting stay with Accounts Payable.

## Start with one command

Extract the ZIP and open a terminal in the folder containing `run.py`. Use Python 3.12 with pip, venv and SQLite FTS5. The first launch needs internet access to install dependencies.

```sh
python run.py
```

1. **Enter your OpenAI API key** when prompted. Paste the value only and press Enter. The terminal hides the characters. The key stays in memory until you stop the server. You can press Enter without a key to preview files and explore the docs.
2. Wait for **Application startup complete**. Open [CSV upload](http://127.0.0.1:8000/upload) for a file or [API docs](http://127.0.0.1:8000/docs) for JSON. Use `POST /v2/code` for 1–100 lines and `POST /v2/jobs` for up to 10,000.
3. Live coding uses your OpenAI credits. Stop with Ctrl+C. Restart with the same command to access saved jobs.

**Already configured?** If `OPENAI_API_KEY` is set, the same command starts without prompting. An existing local `.env` also works. Environment variables take precedence. Non-interactive processes never wait for keyboard input. With no key they start in preview mode. No API call or key validation occurs at startup.

On Windows, `py -3.12 run.py` is equivalent if the Python launcher is installed. The included [.env.example](.env.example) lists optional settings. Keep keys out of Git and synced folders.

**Check the installation.** Run `python run.py smoke` in a second terminal in this folder. This checks the server for free. Run `python run.py smoke --live` for two billable examples and a CSV link. Both commands talk to the running server, so no second key entry is needed. See [testing and troubleshooting](TESTING.md).

## Upload a CSV

Open [Invoice coding](http://127.0.0.1:8000/upload). Choose **Preview sample data** or drop a UTF-8 CSV with the [sample headers](ap_coder/web/sample-invoices.csv). Preview counts valid and invalid lines without calling OpenAI or creating a job. To inspect the supplied history for free, preview `ap_history.csv` and stop there. Expect **10,000 lines, 9,990 valid, 10 invalid**. The upload ignores historical `account` and `policy_ref` columns.

Choose **Run coding** to send each valid line for a paid assessment. Leave the server running. You can close the browser, reopen a job under **Recent jobs**, or bookmark its URL. Select **Download results CSV** at completion. The file preserves order, duplicate invoice IDs and invalid rows. It includes the account, policy references, explanation, review reasons, confidence, model rationale and errors. The review count includes invalid lines, abstentions and processing errors. These categories overlap.

## Send several thousand lines from an ERP

The service accepts a single JSON object with the same `lines` array shown below, or a raw CSV body. A job accepts **1–10,000 lines and up to 16 MiB**. Split larger payloads into separate jobs. A background worker processes a few lines at a time using the same coding pipeline as the interactive API.

With the server running, use the [standard-library Python client](examples/submit_job.py) from another terminal. The first command validates only. The second starts a paid run, prints progress and saves the consolidated CSV. Substitute your own `month.json` or `month.csv` for the two-line example.

```powershell
python examples/submit_job.py examples/request.json --preview
python examples/submit_job.py examples/request.json -o ap-results.csv
```

| Step | HTTP call | Result |
| --- | --- | --- |
| Optional validation | `POST /v2/jobs/preview` | Counts, sample rows and up to five invalid records. No model access needed. |
| Submit once | `POST /v2/jobs` | HTTP 202 with `job_id`, `status_url`, `results_url`, `download_url` and a Location header. |
| Check progress | `GET /v2/jobs/{job_id}` | Poll every few seconds for `status`, `completed`, `total`, `progress_pct`, errors and review count. |
| Pause or resume | `POST /v2/jobs/{job_id}/pause` or `/resume` | Pause after calls in flight finish. Resume unfinished lines explicitly. |
| Collect CSV | `GET /v2/jobs/{job_id}/export.csv` | One CSV when complete. Earlier requests return HTTP 409. |
| Collect JSON | `GET /v2/runs/{job_id}/results?limit=1000&offset=0` | Fetch successive pages. Increment offset by the number returned. Each row includes input, status, input errors and the coding result when available. |

Use `Content-Type: application/json` or `text/csv` (raw bytes). Send an `Idempotency-Key` like `AP-2026-11-v1` per logical submission. Replaying the same bytes, format and key returns the original job. A different body with that key returns HTTP 409. The example client defaults to a file hash. Use `--key` with a fresh submission ID to intentionally rerun. This ID is separate from the OpenAI key, which stays on the server. A new file selection in the browser starts a new submission.

**Validation and recovery.** Bad structure returns 422, an unsupported media type 415, excess size 413 and missing model configuration for valid rows 503. Individual validation failures become `input_invalid` rows and skip inference. Match by zero-based `input_index` even when invoice IDs repeat. CSV cells resembling spreadsheet formulas have a protective apostrophe. Use the JSON results for unescaped values.

Jobs move from `queued` to `running` to `complete`. If a job is `pausing`, wait for `paused` or `complete`. For a paused job, inspect `message`, correct provider issues, then resume under the same batch size, model, reasoning, code and policy. Completed groups are saved. A crash may require repeating in-flight calls. Inspect error and review fields even at 100%.

### Configure outbound calls

**Bulk default** is five lines per call and six concurrent calls, chosen after [six live experiments](THROUGHPUT.md). The bulk worker [refills slots as calls complete](ap_coder/dispatch.py). Each [multi-line request](ap_coder/batching.py) shares repeated excerpts. Every line retains its own allowed references, examples, position and evidence. Python validates each quote and policy reference, then applies the same accounting checks as the synchronous service. Outputs are restored to input order before export.

- `MODEL_BATCH_SIZE` controls lines per outbound call for jobs only, from 1 to 20. Set it to 1 for independent calls. The synchronous API always uses independent calls.
- `MODEL_CONCURRENCY` controls total model slots, from 1 to 16. Bulk jobs reserve one slot for interactive work when possible. For example, 7 slots allow six bulk calls. The configured `MAX_BATCH_SIZE` also caps bulk slots. Provider rate limits still apply.
- A missing, duplicate or unsupported item gets one individual fallback. A truncated or unalignable response triggers individual fallback for affected lines. Malformed output can therefore raise costs. A provider refusal is a reviewable error. Provider access, billing or availability failures pause the job.
- Shared-call tokens are allocated across lines for display. Use the benchmark runner’s per-request logs for cost analysis, including unsuccessful responses with reported usage. Per-line time includes the shared call and should not be summed.

A fresh checkout uses these settings automatically. To override prior settings in PowerShell, set the options before starting. Environment settings take priority over an existing `.env`. Stop any previous instance on that port first.

```powershell
$env:MODEL_BATCH_SIZE = "5"
$env:MODEL_CONCURRENCY = "7"
python run.py
```

## Call the synchronous API

Open [interactive docs](http://127.0.0.1:8000/docs), expand **POST /v2/code**, select **Try it out**, choose an example and click **Execute**. Each valid submission with a configured key uses the provider. The ERP can send the same JSON directly.

```json
{
  "lines": [{
    "invoice_id": "DEMO-OFFICE",
    "invoice_date": "2026-11-05",
    "vendor": "Alliance Install & Repair",
    "description": "Five cartons of printer paper for the administrative office",
    "quantity": 5,
    "unit_price": 80,
    "amount": 400
  }]
}
```

To try the [two-line example](examples/request.json) from PowerShell, use the following command. On macOS or Linux, substitute `curl` for `curl.exe`.

```powershell
curl.exe -sS -X POST http://127.0.0.1:8000/v2/code -H "Content-Type: application/json" --data-binary "@examples/request.json"
```

Submit 1 to 100 lines without `account` or `policy_ref`. Use ISO dates. Supply both `service_start` and `service_end`, or omit both or send both as null. USD amounts must equal quantity times nonnegative unit price rounded half-up to cents. Use a negative quantity for a credit. An invalid line rejects the entire batch with HTTP 422 before inference.

### Read the response

The response contains a `request_id` and an ordered `results` array. Use `input_index` and `invoice_id` to align each result. HTTP 200 can include individual failures. Check every `status` before using an account.

| Status | What AP should do |
| --- | --- |
| `decided` | Check `account`, `explanation` and `policy_refs`. Route any `requires_review` line using `review_reasons`. A null account with `no_account` means the chart has no fit. |
| `abstained` | Hold the line. Inspect `missing_information` and any conditional `candidate_accounts`, then obtain the missing facts. |
| `error` | Hold the line. Read `error_code`, `message` and `retryable`. Resolve configuration or operational failures before resubmission. |

`confidence.level` describes support for the final treatment. **5** means direct evidence, **4** a supported interpretation, **3** one conditional candidate, **2** competing treatments and **1** insufficient evidence. Levels 1 through 3 withhold the account. A high score still permits mandatory review. These categories do not estimate the probability of correctness.

The model's separate `model_confidence` and `model_rationale` describe its purchase interpretation. Find them under `audit.initial_facts` when available and in the CSV. Use the final decision fields for routing.

| Endpoint | Use |
| --- | --- |
| `GET /health` | See configuration, model and policy version without a provider call. |
| `GET /v2/runs/{run_id}` | Read status and summary. Use the returned `request_id` as `run_id`. |
| `GET /v2/runs/{run_id}/results` | Inspect saved rows. Optional filters include `status`, `confidence`, `mismatches_only`, `limit` and `offset`. |
| `GET /v2/runs/{run_id}/export.csv` | Download all rows with recommendations, reasons and model diagnostics. |
| `POST /v2/audit` | Compare [labeled lines](examples/gold-audit-request.json) to their historical postings. The classifier receives neither target column. |

See the [request schema](specs/request.schema.json), [v2 response schema](specs/review-response.schema.json) and [running OpenAPI specification](http://127.0.0.1:8000/openapi.json). The synchronous response contract remains 0.5 in release 0.7. Use `/v2/code` for coding. This version removes the deprecated v1 route, the duplicate initial decision and second-assessment fields. Existing saved runs remain readable.

## Design and limits

1. [Retrieval](ap_coder/retrieval.py) selects dated passages from [policy v7](policy.md) using full-text search and purchase cues. It supplies at most three similar, earlier invoices from the indexed [history](ap_history.csv). The policy governs. Human postings can contain mistakes.
2. [The interpreter](ap_coder/provider.py) uses OpenAI to turn descriptions into structured purchase facts. [The review pipeline](ap_coder/review.py) checks evidence and distinguishes uncertainties that change a decision from immaterial details. The default is `gpt-6.1-terra`, low reasoning, single pass. It had the highest historical agreement among the four individual configurations tested and avoided the evidence failures observed with Luna. Each valid line receives a single assessment under normal operation. Transient errors can trigger a transport retry.
3. [Rules](ap_coder/rules.py) apply amounts, dates, exceptions and mandatory controls in Python. [The rule catalog](RULES.md) records assumptions, including inclusive service dates and conservative credit treatment. Earlier text-recognition experiments are outside the v2 coding path. Policy changes require review of the pinned policy and rules together.
4. [The API](ap_coder/api.py) saves requests and results through [SQLite](ap_coder/results.py) in `evaluation/results.sqlite`. Each synchronous submission creates a new run. Incoming lines do not change posted vendor history.

Use this unauthenticated prototype locally with authorized data. Live calls transmit the line and selected evidence to OpenAI. The local database and exports contain invoice text. Keep them private. Run one server process per local database. [Submission validation](ap_coder/submissions.py), [bulk routes and CSV export](ap_coder/bulk.py), the [worker](ap_coder/jobs.py) and the [upload page](ap_coder/web/) share this database. Anyone with access to the server can see local jobs. ERP posting, approval capture, authentication and tenant isolation are outside this release.

**Evidence and scale.** Read the [evaluation and failure examples](EVALUATION.md) and [cloud deployment and cost estimates](DEPLOY.md). The historical comparison predates the latest retrieval change.

**AI use.** OpenAI Codex assisted with reviewing the data, designing the solution, writing code and tests, analyzing experiments and drafting documentation. OpenAI Terra and Luna were used in model comparisons. The runtime uses the configured OpenAI model for interpretation and Python for accounting controls.

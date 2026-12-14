# Halden AP invoice coding API

Submit invoice lines to get a general ledger account recommendation, a review decision, a checkable explanation and policy references. The service can withhold an account and explain what is missing. Approval and posting stay with Accounts Payable.

## Start the service

Use Python 3.12 with pip, venv and SQLite FTS5. The launcher accepts Python 3.11 or later. Extract the project to a writable folder and open a terminal beside `run.py`. The first launch downloads pinned packages. Live coding also needs internet access and your own OpenAI API key with access to the selected model.

If `OPENAI_API_KEY` is already set in your environment, start immediately. Otherwise copy [.env.example](.env.example) to `.env` beside `run.py`, fill in the key locally and save. The operating system environment takes precedence. Keep credentials out of source control.

```sh
python run.py
```

This creates a local virtual environment, installs dependencies, indexes the supplied history and starts FastAPI at [127.0.0.1:8000](http://127.0.0.1:8000/docs). Leave the terminal open. Stop with Ctrl+C and restart after changing settings. On Windows, `py -3.12 run.py` also works with the Python launcher.

**First check.** In a second terminal in the same directory, run `python run.py smoke`. This checks the server without using model credits. Then run `python run.py smoke --live` for two paid example lines and a CSV link. See the [step-by-step test guide](TESTING.md) for expected output, offline tests and troubleshooting.

## Call the API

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

See the [request schema](specs/request.schema.json), [v2 response schema](specs/review-response.schema.json) and [running OpenAPI specification](http://127.0.0.1:8000/openapi.json). The deprecated v1 route is retained for compatibility.

## Design and limits

1. [Retrieval](ap_coder/retrieval.py) selects dated passages from [policy v7](policy.md) using full-text search and purchase cues. It supplies at most three similar, earlier invoices from the indexed [history](ap_history.csv). The policy governs. Human postings can contain mistakes.
2. [The interpreter](ap_coder/provider.py) uses OpenAI to turn descriptions into structured purchase facts. [The review pipeline](ap_coder/review.py) checks evidence and distinguishes uncertainties that change a decision from immaterial details. The default is `gpt-6.1-terra`, low reasoning, single pass. It had the highest historical agreement among the four individual configurations tested and avoided the evidence failures observed with Luna. A second pass remains experimental.
3. [Rules](ap_coder/rules.py) apply amounts, dates, exceptions and mandatory controls in Python. [The rule catalog](RULES.md) records assumptions, including inclusive service dates and conservative credit treatment. Earlier text-recognition experiments are outside the v2 coding path. Policy changes require review of the pinned policy and rules together.
4. [The API](ap_coder/api.py) saves requests and results through [SQLite](ap_coder/results.py) in `evaluation/results.sqlite`. Submitting again creates a new run. Incoming lines do not change posted vendor history.

Use this unauthenticated prototype locally with authorized data. Live calls transmit the line and selected evidence to OpenAI. The local database and exports contain invoice text. Keep them private. The prototype provides synchronous requests, interactive API docs and CSV export. ERP posting, an approval UI, tenant isolation and bulk job processing are outside this release.

**Evidence and scale.** Read the [evaluation and failure examples](EVALUATION.md) and [cloud deployment and cost estimates](DEPLOY.md). The historical comparison predates the latest retrieval change.

**AI use.** OpenAI Codex assisted with reviewing the data, designing the solution, writing code and tests, analyzing experiments and drafting documentation. OpenAI Terra and Luna were used in model comparisons. The runtime uses the configured OpenAI model for interpretation and Python for accounting controls.

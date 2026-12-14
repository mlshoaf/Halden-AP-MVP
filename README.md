# Halden AP invoice coding API

Submit invoice lines to get a general ledger account recommendation, a review decision, a checkable explanation and policy references. The service can withhold an account and explain what is missing. Approval and posting stay with Accounts Payable.

## Start with one command

Extract the ZIP and open a terminal in the folder containing `run.py`. Use Python 3.12 with pip, venv and SQLite FTS5. The first launch needs internet access to install dependencies.

```sh
python run.py
```

1. **Enter your OpenAI API key** when prompted. Paste the value only and press Enter. The terminal hides the characters. The key stays in memory until you stop the server. You can press Enter without a key to explore the docs.
2. Wait for **Application startup complete**. Open [the local API](http://127.0.0.1:8000/docs) and expand **POST /v2/code**.
3. Choose **Try it out** and **Execute** to classify a sample. Live submissions use your OpenAI credits. Stop the service with Ctrl+C.

**Already configured?** If `OPENAI_API_KEY` is set, the same command starts without prompting. An existing local `.env` also works. Environment variables take precedence. Non-interactive processes never wait for keyboard input. With no key they start in docs-only mode. No API call or key validation occurs at startup.

On Windows, `py -3.12 run.py` is equivalent if the Python launcher is installed. The included [.env.example](.env.example) lists optional settings. Keep keys out of Git and synced folders.

**Check the installation.** Run `python run.py smoke` in a second terminal in this folder. This checks the server for free. Run `python run.py smoke --live` for two billable examples and a CSV link. Both commands talk to the running server, so no second key entry is needed. See [testing and troubleshooting](TESTING.md).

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

See the [request schema](specs/request.schema.json), [v2 response schema](specs/review-response.schema.json) and [running OpenAPI specification](http://127.0.0.1:8000/openapi.json). The active contract is 0.5. Use `/v2/code` for coding. This version removes the deprecated v1 route, the duplicate initial decision and second-assessment fields. Existing saved runs remain readable.

## Design and limits

1. [Retrieval](ap_coder/retrieval.py) selects dated passages from [policy v7](policy.md) using full-text search and purchase cues. It supplies at most three similar, earlier invoices from the indexed [history](ap_history.csv). The policy governs. Human postings can contain mistakes.
2. [The interpreter](ap_coder/provider.py) uses OpenAI to turn descriptions into structured purchase facts. [The review pipeline](ap_coder/review.py) checks evidence and distinguishes uncertainties that change a decision from immaterial details. The default is `gpt-6.1-terra`, low reasoning, single pass. It had the highest historical agreement among the four individual configurations tested and avoided the evidence failures observed with Luna. Each line gets one assessment. A transient provider error can trigger a transport retry.
3. [Rules](ap_coder/rules.py) apply amounts, dates, exceptions and mandatory controls in Python. [The rule catalog](RULES.md) records assumptions, including inclusive service dates and conservative credit treatment. Earlier text-recognition experiments are outside the v2 coding path. Policy changes require review of the pinned policy and rules together.
4. [The API](ap_coder/api.py) saves requests and results through [SQLite](ap_coder/results.py) in `evaluation/results.sqlite`. Submitting again creates a new run. Incoming lines do not change posted vendor history.

Use this unauthenticated prototype locally with authorized data. Live calls transmit the line and selected evidence to OpenAI. The local database and exports contain invoice text. Keep them private. The prototype provides synchronous requests, interactive API docs and CSV export. ERP posting, an approval UI, tenant isolation and bulk job processing are outside this release.

**Evidence and scale.** Read the [evaluation and failure examples](EVALUATION.md) and [cloud deployment and cost estimates](DEPLOY.md). The historical comparison predates the latest retrieval change.

**AI use.** OpenAI Codex assisted with reviewing the data, designing the solution, writing code and tests, analyzing experiments and drafting documentation. OpenAI Terra and Luna were used in model comparisons. The runtime uses the configured OpenAI model for interpretation and Python for accounting controls.

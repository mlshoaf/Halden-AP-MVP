# Halden AP invoice coding

FastAPI service for accounts payable. Submit invoice lines to get a recommended general ledger account, a review flag, an explanation and policy references. AP retains approval and posting authority.

## Start locally

Extract the repository into a writable folder. Open a terminal beside `run.py` and use Python 3.12 with pip, venv and SQLite FTS5. The launcher supports Python 3.11 or later.

```sh
python run.py
```

The first start creates `.venv` and installs pinned dependencies over the internet. At the hidden prompt, enter your own OpenAI API key for this session or press **Enter** to explore the API and preview files for free. Restart with a key to enable coding. For unattended use, set `OPENAI_API_KEY` in the environment or a private local `.env`. See [optional settings](.env.example).

The default is **Luna Low** (`gpt-6-luna` with `low` reasoning) for both JSON and CSV. Existing `OPENAI_MODEL` and `OPENAI_REASONING_EFFORT` settings take precedence. To adopt the default, remove those overrides from your environment and local `.env`, restart and check [System Health](http://127.0.0.1:8000/status).

Open [Halden](http://127.0.0.1:8000/) and choose a task. Stop the server with Ctrl+C.

- [API Direct](http://127.0.0.1:8000/docs) shows request and response schemas, examples and interactive testing.
- [CSV Upload](http://127.0.0.1:8000/upload) lets you drop a file, preview it, start coding and download results.
- [System Health](http://127.0.0.1:8000/status) shows the local configuration and links to [health JSON](http://127.0.0.1:8000/health). A configured key does not guarantee provider access or credit.

**Data and charges.** Live coding sends invoice data, selected policy text and historical examples to OpenAI. Use authorized data and your own credits. One local server process stores jobs and results in `evaluation/results.sqlite`. Anyone with access to this unauthenticated server can read them. Keep the server on localhost and protect the database, cache, exports and keys.

## Code a line or a short batch

In a second terminal, run `python run.py smoke` for a free check of the server, navigation, API schema and rejection of an empty batch (HTTP 422).

To try live coding with a key, open **API Direct**, expand **POST /v2/code**, select **Try it out**, choose an example and click **Execute**. Check the response body under **Server response**. For an automated two-line check, run `python run.py smoke --live`. Both options can incur provider charges.

To send the same two lines from a terminal, use this command (`curl.exe` in Windows PowerShell).

```sh
curl -sS http://127.0.0.1:8000/v2/code -H "Content-Type: application/json" --data-binary "@examples/request.json"
```

Send [JSON](examples/request.json) with 1–100 objects in `lines`. Each needs `invoice_id`, `invoice_date`, `vendor`, `description`, `quantity`, `unit_price` and `amount`. Use ISO dates. Provide both `service_start` and `service_end` or omit both. USD amount must equal nonzero quantity times nonnegative unit price, rounded half-up to cents. Use a negative quantity for credits. Omit `account` and `policy_ref`. An invalid line rejects the request with HTTP 422 before inference.

Results follow input order. Use `input_index` to distinguish repeated invoice IDs and `request_id` to retrieve the run. Check `status` and `requires_review` on every line.

| Status | How AP should read it |
| --- | --- |
| `decided` | Check the account, explanation and policy references. A null account with `no_account` means no chart account fits. |
| `abstained` | The account is withheld. Inspect `missing_information` and any conditional candidates. |
| `error` | Processing failed. Inspect `error_code` and `retryable` before resubmitting. |

Confidence measures support for the treatment. **5** means direct support, **4** a supported interpretation, **3** one conditional candidate, **2** competing candidates and **1** insufficient evidence. Levels 1–3 require review. Mandatory controls can also flag levels 4–5. These levels are qualitative. The model's own confidence and rationale are separate diagnostics.

For [previously posted lines](examples/gold-audit-request.json), **POST /v2/audit** separates the labels before coding and returns a comparison. For either endpoint, **GET /v2/runs/{run_id}** returns the summary. Append `/results?limit=100&offset=0` to page through results, or `/export.csv` to download them. Use the coding request ID or the audit run ID.

## Process a month

**Browser.** Preview the [sample CSV](ap_coder/web/sample-invoices.csv) or drop a UTF-8 CSV into the upload page. CSV preview ignores historical `account` and `policy_ref` columns. **Run coding** starts paid processing. Watch progress or reopen the job from **Recent jobs**. **Download results CSV** preserves order, invalid rows and duplicate IDs.

**Reading results.** Each processed line counts once as a decision without review, a decision needing review, an abstention, an invalid input or a processing error. Pending lines appear until processing finishes. The table always totals the uploaded line count and 100%. The review queue includes all flagged decisions, abstentions, invalid inputs and errors.

A new vendor can trigger review for a confident decision under policy 6.3. The prototype looks for a strictly earlier invoice date for the same vendor in the history file. At the start of the available history, even established vendors can look new.

**Programmatic.** Use the same JSON envelope without labels or raw `text/csv`. The [example client](examples/submit_job.py) supports both formats. The first command only validates. The second submits, polls and downloads.

```sh
python examples/submit_job.py examples/request.json --preview
python examples/submit_job.py examples/request.json -o ap-results.csv
```

1. Send up to 10,000 lines and 16 MiB to `POST /v2/jobs/preview` for validation.
2. Send the same bytes to `POST /v2/jobs` with an `Idempotency-Key` unique to the submission. Reuse it on retries. The client defaults to a file hash.
3. Poll `status_url` from the HTTP 202 receipt, then fetch `download_url` or page through `results_url`. For a paused job, inspect its message before resuming with the same code, model, policy and settings. Completed groups persist. Interrupted calls may repeat.

## Compare the October experiment

Start a separate session with the same cutoff for historical examples used in the [model comparison](EVALUATION.md).

```sh
python run.py --history-before 2026-10-01
```

Drop [october-2026-100.csv](examples/october-2026-100.csv) into the [CSV upload area](http://127.0.0.1:8000/upload). Expect **100 valid, 0 invalid**. The file keeps the original order and historical `account` and `policy_ref` for comparison. Upload ignores those two columns when coding. Compare the output to the input by `invoice_id`.

Preview is free. **Run coding** uses your key and incurs charges. Both Luna Low runs returned **72 decisions without review, 6 decisions needing review, 22 abstentions and 0 errors**. The 28 lines sent to AP include all 22 abstentions. Live results can vary. Restart with `python run.py` to restore normal date-based retrieval. The cutoff restricts example retrieval only. Vendor checks still look for invoices dated before each line.

## How the service decides

[Retrieval](ap_coder/retrieval.py) selects applicable [policy](policy.md) sections and prior examples. [Model interpretation](ap_coder/review.py) extracts purchase facts from untrusted text. [Materiality checks](ap_coder/materiality.py) identify gaps that could change the treatment. [Accounting rules](ap_coder/rules.py) apply the [rule catalog](RULES.md), and [response validation](ap_coder/contract.py) checks decisions and supporting evidence.

Python applies the controls to model-interpreted purchases. The approved catalog supplies thresholds and account options. Each line uses the policy in force on its invoice date. Interactive requests interpret each line separately. [Bulk jobs](ap_coder/jobs.py) run one job at a time with up to six concurrent calls of five lines each. A failed batch can trigger [individual recovery](ap_coder/batching.py). See [test instructions](TESTING.md), [measured results](EVALUATION.md) and [deployment and scaled costs](DEPLOY.md).

## Why Luna Low

On two runs of the same 100 October lines, Luna Low averaged **30.89 seconds and $0.03025 in inference per 100 lines**, the fastest and least expensive of the four configurations. It matched the posted account on 153 of 156 decisions (98.1%). All three disagreements escaped review. The history is a comparison point, and AP still needs to validate the results. The two runs reused the same invoices.

Replaying identical model responses through the original and dated policy engines produced the same outcomes on all 400 comparisons. Independent live runs can vary. See the [System Analysis](analysis/Halden-AP-evaluation.pdf), [cost workbook](analysis/Halden-AP-cost-model.xlsx) and [caching study](analysis/Halden-AP-caching.pdf).

## Monthly policy changes

The supplied `policy.md` and signed catalog stay intact. A reviewer can issue a [dated Markdown amendment](examples/january-2027.md) for supported thresholds and expense account changes. The [monthly test](TESTING.md#monthly-policy-change) previews the effect offline, creates a local release and explains activation and rollback. Published files are inert until selected with `AP_POLICY_RELEASE` and loaded at startup. Leave it unset for the original policy and benchmark.

**AI use.** OpenAI Codex assisted with data review, design, implementation, testing, analysis and documentation. The live experiments used OpenAI Terra and Luna. The service uses the configured model for purchase interpretation.

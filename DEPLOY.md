# Deployment and scaled analysis

The [measured results](EVALUATION.md) come from local trials. The following Google Cloud design and monthly costs are planning estimates. The service has not been deployed or load tested in the cloud.

## Running the service

Use a private **Cloud Run** API for the ERP. Managed revisions make a policy or code rollback straightforward. Build the [container](Dockerfile) after [offline tests](TESTING.md), scan it, publish an immutable image to Artifact Registry and deploy a canary. Configure an always-warm instance for interactive requests. Require authenticated callers, restrict access by subsidiary and inject the provider key through Secret Manager. Check local readiness separately from provider availability.

The prototype uses local SQLite and one background worker. Before scaling beyond a local process, make these changes.

- **Separate interactive and bulk work.** Reserve provider request and token capacity for individual ERP calls. Use short deadlines and return a reviewable error on failure. Send bulk jobs through Cloud Tasks to independent workers. Bound retries, apply per-subsidiary quotas and retain idempotency keys and completed positions so a retry cannot duplicate a posting.
- **Persist evidence.** Use Cloud SQL for PostgreSQL for job state, tenant-scoped history, effective-dated policy sections and decisions. Use indexed text search for retrieval and private object storage for bulk files. Partition caches by subsidiary and policy version. Apply retention limits, encryption and access logging. Exclude invoice text and secrets from operational logs.
- **Control changes.** Each month, have AP approve the policy diff and corresponding rule changes. Rebuild the section index and run boundary cases and a sample of adjudicated lines before canary release. Pin each run to its policy, code, prompt and model versions. Preserve the original proposal, citations, reviewer edits, approval identity and timestamps. Keep posting behind an ERP approval control.
- **Monitor quality.** Track p95 interactive latency, queue age, quota failures, cost per line, abstentions, reviewer overrides and errors in randomly sampled unflagged lines by subsidiary. Pause automatic routing for an affected category if quality deteriorates. Roll back the version and route pending exceptions to AP.

## Peak capacity

The brief gives about **50,000 lines per month at Halden** (page 1, section 01) and **2 million across 40 subsidiaries** (page 2, scale question). These are separate views of the workload. The group total already includes Halden.

Assume 80% of group volume arrives over three 10-hour days. That requires 14.8 lines per second. Luna Low averaged 100 lines in 30.889 seconds, about 3.24 lines per second per six-slot worker. Five such workers are a lower bound under ideal linear scaling. Load test with close traffic, retries, provider quotas and a separate interactive pool before sizing production. The earlier ten Terra Low boundary cases do not establish an interactive service level for Luna Low.

## Monthly cost in USD

Use the pooled counts and tokens from both October trials per setting. Assume the same bulk workload mix and per-line rates at both volumes. The group hosting allowance is $550 per month, the midpoint of a $300–800 planning range for compute, database, queues, storage and monitoring. Halden is allocated 2.5% of that shared cost by volume. Neither allocation is a standalone hosting quote.

| Workflow | Model per 100 lines | Total per line | Halden per month | Group per month |
| --- | ---: | ---: | ---: | ---: |
| Manual coding | $0 | $0.666667 | $33,333.33 | $1,333,333.33 |
| Terra low | $0.29065 | $0.183865 | $9,193.24 | $367,729.67 |
| Terra high | $0.56136 | $0.219739 | $10,986.93 | $439,477.13 |
| Luna low | $0.03323 | $0.169674 | $8,483.70 | $339,347.87 |
| Luna high | $0.15927 | $0.252218 | $12,610.88 | $504,435.39 |

**Labor.** At $20/hour, manual entry costs two minutes ($0.6667) per line. In the automated workflows, charge two minutes for an abstention or error and one minute ($0.3333) to review a flagged decision. Sample 1% of unflagged lines for one minute each. Count each line in only one labor category.

**Inference.** Start with each run's [recorded token usage and rates](specs/experiment-summary.json), including recovery calls. To model no cache reuse, replace the cached-read cost with the short-write cost for those tokens. Scale the full-precision 100-line cost by monthly lines divided by 100. Size interactive use separately once its share is known. The single-line Terra low trial A cost about $0.614 per 100 on this basis.

**Luna Low example.** At group scale, 440,000 unresolved lines cost $293,333.33 to code. Another 120,000 flagged decisions cost $40,000 to review. Checking 14,400 unflagged lines adds $4,800. Inference adds $664.54 and shared infrastructure adds $550. The total of **$339,347.87 per month** is $28,381.80 below Terra Low on the same assumptions. The estimate excludes implementation, integration, policy upkeep, correction of undetected errors and any additional approval time.

**Simplified comparison.** At one minute per flag, using measured cache reuse and excluding sampling and infrastructure, the group would spend $187,271.63 per month for Luna Low and $201,733.65 for Terra Low. This comparison assumes even unresolved lines take one minute. The [workbook](analysis/Halden-AP-cost-model.xlsx) reconciles the two scenarios on the Trials tab. Both extrapolate from two trials per model on one 100-line sample. A one-point shift from review to full manual coding adds about $6,667 per month.

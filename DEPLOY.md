# Deployment and monthly cost

## Cloud choice and release path

Start with a private Google Cloud Run service for the synchronous API. Build the [container](Dockerfile) in CI after running the [offline checks](TESTING.md), scan dependencies and push a versioned image to Artifact Registry. Deploy a revision with a dedicated service account and provide `OPENAI_API_KEY` through Secret Manager. Require authenticated ERP callers with separate identities. The included container sets the host to 0.0.0.0 and reads the platform port. The locally tested launch path is `python run.py`. The container and cloud plan have not been deployed or load tested.

For a small pilot, keep one warm instance and one worker per container. Start load tests with 1 vCPU, 1 GiB, a tested concurrency setting per replica and a global cap tied to purchased quota. The prototype builds a local history index and stores run data in SQLite. Treat instance storage as disposable. Move saved results to a shared store before relying on them in the cloud. The health check reports local configuration. Add a separate, low-frequency synthetic provider check.

## Background processing in the prototype

The local application uses one server process, one worker and a local SQLite ledger. One bulk job runs at a time. The worker continuously refills available slots and reserves one for interactive traffic when possible. It saves each completed set of results and pauses unfinished jobs on restart. The local background worker needs a running process. Before enabling bulk requests in the cloud, move job state and idempotency keys into shared durable storage and dispatch work to an independent queue consumer. Require authentication for every endpoint including exports.

A job with 3,000 valid rows requires 600 initial calls at five rows per call before retries. The [six live runs](THROUGHPUT.md) measured scheduling, shared context, token usage and historical agreement. One hundred invoices give a useful point of comparison. Verify sustained throughput, cold-cache behavior, quotas and AP handling times on a fresh close before setting a service target.

## Forty subsidiaries

Two million lines per month average 50,000 per subsidiary. If 80% arrive during three ten-hour days, the close requires 1,600,000 / 108,000 = **14.81 lines per second** before bursts. At a hypothetical mean of three seconds per call, plan for about 45 calls in flight or 134 at three times that rate. At 4,404 input tokens per line this would require about 3.9 million input tokens per minute before bursts. Test with actual workloads and check provider requests, input and output quotas separately.

1. **Protect interactive requests.** Reserve capacity for single-line ERP calls. Keep warm replicas, measure end-to-end p50 and p95 and agree a response-time target with AP. Put bulk submissions on a durable queue with job IDs, per-entity fairness, bounded retries and a dead-letter queue. Apply backpressure to bulk work first.
2. **Separate entities.** Resolve the subsidiary from authenticated identity. Enforce entity filters before retrieval in a managed PostgreSQL database with full-text, vendor and invoice-date indexes. Ingest postings incrementally. Use only prior transactions for examples. Make line submission idempotent by entity, invoice, line and revision.
3. **Control monthly policy changes.** Store immutable policies by entity and effective date. Validate changed sections, adjust mappings and test both sides of each dated rule. Have AP sign off against adjudicated cases before a shadow run and gradual rollout. Keep policy, prompt, rules, index and model versions together for replay and rollback. The MVP pins policy 7 to detect accidental changes.
4. **Keep an audit trail.** Store input hash, policy and model versions, evidence IDs, recommendation, confidence, control reasons, reviewer corrections, timestamps and approval identity. Keep posting rights in the ERP. Restrict audit access and define retention. Avoid descriptions and secrets in operational logs. Review provider data handling and residency before sending production data.
5. **Watch quality and spend.** Measure queue age, retries, abstentions, evidence errors, tokens per line, review time, corrections and sampled errors in unflagged lines. Set limits per tenant. A capacity failure must be explicit and reviewable. Reuse a cached decision only when facts, entity, policy, vendor status and model versions match.

## Cost of interactive and bulk traffic

The later [throughput trial](THROUGHPUT.md) estimates $0.290 per 100 bulk lines in configuration F when all cache reads are repriced as new short writes. At two million similar lines that is approximately $5,793 in model charges alone. The single-line baseline on that sample projects to $12,278 on the same basis. These are no-reuse scenarios. For mixed traffic, weight the two costs by actual interactive and bulk volumes. Add infrastructure and review labor separately. Avoid extrapolating the warm-cache repeat of the same invoices as a normal month.

## Earlier single-line estimates

**Working estimate for the packaged Terra low pipeline: about $9,700 to $10,200 per month before human review.** This is a sensitivity calculation from ten deliberately difficult [live cases](specs/release-evaluation.json), with an assumed $300 to $800 monthly allowance for application compute, database, storage, queues, monitoring and headroom. The allowance needs a regional quote and load test. The earlier broader-context Terra low trial implies about $19,700 to $20,200 including the same allowance. Keep both scenarios in view until a representative close has been measured.

The December 12 [recorded pricing assumptions](specs/experiment-summary.json) use USD per million tokens. For the ten live cases, the calculation is (30 ordinary input x $1 + 13,086 cached reads x $0.05 + 30,919 short cache writes x $1.25 + 0 long writes x $2.50 + 1,526 output x $5) / 1,000,000 = $0.04696305. Multiplying by 200,000 yields **$9,392.61** in model charges for two million lines at that mix. Cache behavior, errors, retries, volume and invoice complexity can materially change this. Confirm provider rates before budgeting.

### Earlier model comparison

These forecasts scale the same 100-line October development sample by 20,000. The [earlier pipeline](EVALUATION.md) used different instructions and retrieval. Treat the figures as comparisons within that experiment only.

| Earlier scenario | Monthly model charges | Lines flagged for review | Median / p95 seconds |
| --- | ---: | ---: | ---: |
| Terra low | $19,447 | 420,000 | 3.05 / 5.80 |
| Terra medium | $20,876 | 540,000 | 3.82 / 9.49 |
| Luna low | $2,030 | 640,000 | 2.23 / 4.27 |
| Luna medium | $2,411 | 820,000 | 4.18 / 7.25 |
| Luna low then Terra low on evidence failure, simulated | $4,736 | 400,000 | 2.37 / 6.43 |

The simulated route charged for both attempts on 14 lines. It agreed with 85 posted accounts and left three disagreements unflagged. Validate this in a new pilot before using it. This package runs Terra low by default.

### Labor and the decision to automate

Compare the cost of all manual coding to model charges + hosting + review labor + quality sampling + correction costs. For two million monthly lines, review labor = 2,000,000 x flagged fraction x minutes per review x loaded hourly cost / 60. Each percentage point of extra flags adds 20,000 reviews. At an illustrative one minute per review and $30 per hour, that costs **$10,000 per point**.

For example, using the earlier Terra low workload and those hypothetical labor inputs, 420,000 reviews cost $210,000. Combined with the model and hosting, that is about $229,747 to $230,247 per month before sampling and corrections. At the same one minute and $30 per hour, fully manual coding would cost $1 million. These are scenarios. Measure actual handling times, acceptable residual risk and whether AP can release unflagged lines before claiming savings.

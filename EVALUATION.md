# How much should AP trust the recommendations?

**Use the service for a supervised pilot.** It handles the policy cases below, including overlapping mandatory reviews. Before allowing any automatic posting, have AP adjudicate a fresh sample that includes unflagged lines. Three of 100 earlier Terra low results differed from the human posting without triggering review. A disagreement can reflect a classifier error or a clerk error.

## Packaged version

The [recorded measurements](specs/release-evaluation.json) cover the single-pass `selective-1` pipeline with policy 7 before the launcher and response cleanup. The figures below are the original results. The current release retains that interpretation and rule logic. [Reproduction steps](TESTING.md) separate offline and paid runs.

| Check | Measured result | What it establishes |
| --- | --- | --- |
| Rules with supplied facts | 50/50 passed, 5 expected abstentions and no errors | Python applies the expected accounting treatment when the facts are known. |
| Live Terra low on the 10 boundary cases within those 50 | 10/10 passed, 1 abstention and no errors | Retrieval, interpretation and rules worked together for these specific cases. |
| Retrieval on 100 earlier development invoices | All historically cited sections were present for 100/100 lines. Mean 10.05 excerpts, range 5 to 15. | The selected context covered these clerk citations. This check made no provider calls and did not score decisions. |

The [policy fixtures](evaluation/cases.py) were authored with AI assistance. A full pass requires matching the account (including null), decision status, review flag and review reasons, and including required policy sections. Additional citations are permitted. The live set is deliberately difficult. Nine lines require review. Its review rate cannot be used for staffing. The tests do not establish accuracy on unseen November invoices.

**Examples from the live check**

- A gift card received a decided null account and a no-account review under 1.4 and 6.5. An improvement credit without the original treatment instead produced an abstention under 3.4.
- A prepaid purchase triggered all four relevant controls for the amount, new vendor, prepaid treatment and vendor instruction. The correct account alone would have been inadequate.
- A customs charge after memo A.2 received 5300 with no review. A large routine repair received 6200 and an over-limit flag.

The ten calls consumed 44,035 input and 1,526 output tokens. Median line time was 2.65 seconds and the 95th percentile was 3.91 seconds in a serial run. See the [deployment estimate](DEPLOY.md) for the cost assumptions.

## Earlier model selection

The [four-run comparison](specs/experiment-summary.json) used the previous `diagnostics-1` prompt and broader policy context. All four runs used the same 100 October 2026 invoices, seed 7. Request fingerprints were compared across models and reasoning settings. The service withheld the target columns and restricted historical examples to dates before October 1. The benchmark compared predictions to human postings. Those postings can be wrong, and no review labels are supplied.

| Per 100 lines | Account matches | Other GL | Abstained | Evidence errors | Flagged | All clerk refs included | Exact ref set |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Terra low | 81 | 3 | 16 | 0 | 21 | 88 | 28 |
| Terra medium | 75 | 3 | 22 | 0 | 27 | 87 | 24 |
| Luna low | 72 | 2 | 12 | 14 | 32 | 78 | 29 |
| Luna medium | 60 | 2 | 19 | 19 | 41 | 71 | 20 |

The first four columns of outcomes partition the 100 lines. Review flags and citation measures overlap them. Terra low agreed on 81 of 84 assigned accounts (96.4%) and 81 of all 100 attempts. Its extra citations sometimes reflect controls beyond the clerk's recorded section. Both reference measures matter because unnecessarily broad citations can hide poor reasoning.

**Where errors can hide**

- INV-09585 was posted to 6800 under 2.12. Both Terra settings chose 6300 under 2.6 because the line explicitly described SaaS. AP should resolve the discrepancy before counting it as an error.
- Luna low matched 6400 on INV-09630 but its rationale treated the amount as sufficient to resolve service timing. The $18,462.21 charge exceeded the $12,000 exception and had no service dates. A matching account can conceal unsupported reasoning.
- Luna's 33 rejected responses across both settings failed the required invoice-quote check. Such failures consume tokens, require review and give the caller no recommendation. A second model on these failures is a possible experiment. The packaged API uses one model.
- In the full CSV, 10 of 10,000 posted rows fail the amount check. Keep them visible as input exceptions. The application does not silently change their amounts.

The historical comparison guided model choice. These invoices were reused during development and the packaged retrieval strategy has changed. The four-run figures should not be presented as release accuracy. For the next evaluation, freeze the version and have AP independently label accounts, citations, review reasons and expected abstentions. Report incorrect unflagged treatments, review precision and recall, answer coverage, rationale defects and latency by vendor and policy exception.

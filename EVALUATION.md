# System as tested

On 100 October lines, the default Terra low bulk run returned **79 decisions**. Of those, 75 matched the posted account and four differed. All four disagreements were among the 73 lines that would bypass review. AP should sample unflagged lines and resolve discrepancies before allowing automatic posting.

## Evidence and limits

- **Policy checks.** All 50 [authored cases](evaluation/cases.py) passed with supplied facts, including five expected abstentions. The [recorded live check](specs/release-evaluation.json) passed the ten designated boundary cases, including nine flags and one abstention. These development cases check account, status, review flag, reasons and required citations.
- **Historical comparison.** We shuffled October 2026 with seed 7 and took the same 100 lines in the same order for each trial. The model never receives the target account or policy reference. Retrieved examples predate October. Vendor checks use earlier invoice dates and exclude the invoice itself.
- **Interpretation.** Historical accounts are human postings and can be wrong. There are no historical review decisions to score. The sample was reused for tuning, so these results do not estimate performance on unseen November data.

## Side by side model comparison

Every row covers 100 lines with five per call and six concurrent calls. Match, difference, abstention and error counts sum to 100. Flags include abstentions and errors. Reference coverage counts lines citing all historical sections, allowing extra citations and including abstentions.

| Model | Match | Different | Abstain | Error | Flagged | Refs covered | Calls | Seconds | Model USD |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Terra low | 75 | 4 | 21 | 0 | 27 | 84 | 20 | 54.44 | 0.2531 |
| Terra high | 66 | 4 | 30 | 0 | 35 | 78 | 40 | 243.93 | 0.4680 |
| Luna low | 76 | 2 | 22 | 0 | 28 | 85 | 22 | 33.87 | 0.0301 |
| Luna high | 64 | 2 | 33 | 1 | 39 | 83 | 120 | 218.35 | 0.1400 |

[Recorded model runs and rates](specs/experiment-summary.json) include recovery calls. Terra low used a 45-second timeout. The other completed runs used 120 seconds after an initial Terra high attempt timed out. The table excludes that incomplete attempt. Four Terra high and all 20 Luna high batches reached the output limit, triggering individual recovery. Luna high still could not ground the result for INV-09398.

**Default.** Terra low carried forward from the batching study. It had the fewest reviews here. Luna low cost less, ran faster and had two fewer unflagged disagreements. All four models had at least two disagreements that bypassed review. The differences warrant testing on a separate AP-adjudicated sample.

### Lines to take to AP

| Invoice | Description | Posted | Terra low | What to check |
| --- | --- | ---: | ---: | --- |
| INV-09473 | Root cause analysis workshop | 6400 | 6900 | Was the deliverable training or a consulting engagement? |
| INV-09585 | Autodesk Fusion 360 SaaS | 6800 | 6300 | Apply the subscription guidance in 2.6 and confirm the service term. |
| INV-09784 | Summer hiring campaign copywriting | 6700 | 6900 | Determine whether recruitment or campaign services drove the purchase. |
| INV-09879 | Overtime policy compliance check | 6900 | 6400 | Clarify what the vendor delivered to HR. |

## Batch size, concurrency and caching

The earlier [six Terra low trials](specs/throughput-summary.json) used the same lines. A waited for a group to finish. B–F refilled slots as calls finished. These trials varied scheduling and batch size. Cache reuse was observed, so differences in cost cannot be attributed to batching alone.

| Trial | Lines per call | Concurrent calls | Seconds | Match | Flagged | Unflagged differences | Cache read % | Model USD |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| A | 1 | 3 | 208.66 | 70 | 33 | 3 | 35.27 | 0.4412 |
| B | 1 | 8 | 63.12 | 68 | 35 | 3 | 99.93 | 0.1227 |
| C | 5 | 3 | 108.12 | 72 | 32 | 2 | 17.02 | 0.2577 |
| D | 10 | 3 | 94.93 | 74 | 28 | 4 | 14.28 | 0.2037 |
| E | 20 | 3 | 91.06 | 75 | 28 | 4 | 9.78 | 0.1712 |
| F | 5 | 6 | 57.68 | 72 | 31 | 3 | 99.96 | 0.0936 |

Five lines had the fewest unflagged differences among C–E. F kept five and increased concurrency to six, achieving the shortest time in this study. The later Terra low run above used F again. Its cache read share dropped to 19.02% and its match count moved from 72 to 75. Each row describes one run.

See [reproduction instructions](TESTING.md) and [scaled analysis](DEPLOY.md) for the cost assumptions and review workload.

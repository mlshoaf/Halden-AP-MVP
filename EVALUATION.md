# System as tested

**Luna Low is the default.** Across two trials on the same 100 October lines, it matched 153 of 156 posted accounts when it returned a decision. It had the lowest mean cost and elapsed time. All three disagreements were unflagged. AP should sample unflagged lines and adjudicate differences before allowing automatic posting.

## Evidence and limits

- **Policy checks.** All 50 [authored cases](evaluation/cases.py) passed with supplied facts, including five expected abstentions. The earlier [Terra Low live check](specs/release-evaluation.json) passed the ten designated boundary cases, including nine flags and one abstention. These development cases check account, status, review flag, reasons and required citations.
- **Historical comparison.** We shuffled October 2026 with seed 7 and took the same 100 lines in the same order for each trial. The model never receives the target account or policy reference. Retrieved examples predate October. Vendor checks use earlier invoice dates and exclude the invoice itself.
- **Interpretation.** Historical accounts are human postings and can be wrong. There are no historical review decisions to score. The sample was reused for tuning, so these results do not estimate performance on unseen November data.

## Side by side model comparison

The two trials used configuration F with five lines per call and six rolling slots. Match, differ, abstain and error add to 100 per row. Flags include all abstentions and errors plus flagged decisions. Refs counts lines citing all historical references. [Recorded runs and price assumptions](specs/experiment-summary.json) include recovery calls.

| Setting | Trial | Match | Differ | Abstain | Error | Flags | Refs | Calls | Seconds | Model USD |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Terra low | 1 | 75 | 4 | 21 | 0 | 27 | 84 | 20 | 54.440 | 0.25310 |
| Terra low | 2 | 70 | 3 | 27 | 0 | 32 | 78 | 20 | 50.808 | 0.25360 |
| Terra high | 1 | 66 | 4 | 30 | 0 | 35 | 78 | 40 | 243.933 | 0.46801 |
| Terra high | 2 | 69 | 3 | 28 | 0 | 34 | 81 | 30 | 187.229 | 0.46818 |
| Luna low | 1 | 76 | 2 | 22 | 0 | 28 | 85 | 22 | 33.869 | 0.03012 |
| Luna low | 2 | 77 | 1 | 22 | 0 | 28 | 85 | 23 | 27.909 | 0.03037 |
| Luna high | 1 | 64 | 2 | 33 | 1 | 39 | 83 | 120 | 218.352 | 0.14003 |
| Luna high | 2 | 63 | 1 | 33 | 3 | 40 | 79 | 120 | 301.074 | 0.14062 |

**Two trials combined.** Agreement uses decided lines only. All account differences bypassed review. Time and inference cost are means per 100 lines. A change means the account, status or review flag differed between the two independent calls for that line.

| Setting | Agreement | Unflagged differences | Review rate | Changes / 100 | Seconds | USD / 100 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Terra low | 145/152 (95.4%) | 7 | 29.5% | 8 | 52.624 | 0.25335 |
| Terra high | 135/142 (95.1%) | 7 | 34.5% | 6 | 215.581 | 0.46810 |
| Luna low | 153/156 (98.1%) | 3 | 28.0% | 12 | 30.889 | 0.03025 |
| Luna high | 127/130 (97.7%) | 3 | 39.5% | 12 | 259.713 | 0.14032 |

The service keeps a 45-second timeout. The benchmark allowed 45 seconds for Terra Low and 120 seconds for the other settings, after an incomplete Terra High attempt. The tables exclude that partial attempt. Both Luna High trials needed individual recovery on all 100 lines. No Luna Low call exceeded 45 seconds.

## Policy replay and repeatability

With the same model responses, the previous engine and the dated policy engine agreed on **400 of 400** outcomes. Activating the January 2027 example also left all 400 October outcomes unchanged. Separately, all 399 usable archived responses reproduced their earlier outcomes. One earlier Luna High error had no model facts to replay.

Independent live calls changed 38 of 400 outcomes. For Luna Low, six decisions became abstentions and six abstentions became decisions. Review status changed on ten lines. The 72 lines decided in both trials kept the same account. A stable review total can hide changes in which invoices reach AP.

### Luna Low disagreements to take to AP

| Invoice | Purchase | Posted | Trial 1 | Trial 2 | Check |
| --- | --- | ---: | ---: | ---: | --- |
| INV-09585 | Autodesk Fusion 360 SaaS | 6800 | 6300 | 6300 | Confirm the subscription term and apply section 2.6. |
| INV-09879 | Overtime policy compliance check | 6900 | 6400 | Abstained | Clarify the vendor deliverable. |

The [workbook](analysis/Halden-AP-cost-model.xlsx) includes the eight trials, line outcomes and cost assumptions. The [System Analysis](analysis/Halden-AP-evaluation.pdf) separates the measured sample from scaled estimates.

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

Five lines had the fewest unflagged differences among C–E. F kept five and increased concurrency to six, achieving the shortest time in this study. The first Terra Low comparison used F again. Its cache read share dropped to 19.02% and its match count moved from 72 to 75. Each row describes one run. See the [caching study](analysis/Halden-AP-caching.pdf).

See [reproduction instructions](TESTING.md) and [scaled analysis](DEPLOY.md) for the cost assumptions and review workload.

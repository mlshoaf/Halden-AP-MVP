# Six live throughput trials

**Use five lines per outbound call with six rolling slots for supervised bulk work.** On December 14, 2026, that configuration (F) processed 100 lines in 57.7 seconds, 3.62 times as fast as the prior baseline. It matched 72 posted accounts, flagged 31 lines and left the same three disagreements unflagged as the baseline. Keep unflagged transactions in the AP quality sample.

## Results for the same 100 invoices

| Trial | Lines per call | Parallel calls | Seconds | Lines/min | Matches | Policy covered | Flagged | Abstained | Unflagged discrepancies |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| A · Prior scheduler | 1 | 3 | 208.7 | 28.8 | 70 | 77 | 33 | 27 | 3 |
| B · Rolling singles | 1 | 8 | 63.1 | 95.1 | 68 | 72 | 35 | 29 | 3 |
| C · Rolling | 5 | 3 | 108.1 | 55.5 | 72 | 81 | 32 | 26 | 2 |
| D · Rolling | 10 | 3 | 94.9 | 63.2 | 74 | 83 | 28 | 22 | 4 |
| E · Rolling | 20 | 3 | 91.1 | 65.9 | 75 | 80 | 28 | 21 | 4 |
| **F · Bulk default** | **5** | **6** | **57.7** | **104.0** | **72** | **81** | **31** | **25** | **3** |

Each count in the last five columns is also a percentage of all 100 lines. A waited for all three calls in each group to finish. B through F refilled each slot independently. The selection rule for F prioritized fewer unflagged disagreements in C, D and E, then more matches, higher reference coverage, faster completion and lower cost. Five lines won on the first criterion. C and F used identical sets of request payloads and different parallelism.

**Projection for 3,000 valid lines.** F would take 28.8 minutes at its observed throughput, compared with 104.3 minutes for A. Only 100 lines per arm ran live. Cache reuse, retries, quota, different invoices and sustained provider load could change this materially. The separate 3,000-line test exercises transport, ordering and recovery with simulated inference. It establishes no live deadline.

## Model costs

| Trial | HTTP calls | Input tokens | Cache reads | Output tokens | Recorded mix USD | No reuse USD |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| A | 100 | 408,162 | 35.27% | 20,756 | 0.4412 | 0.6139 |
| B | 100 | 408,162 | 99.93% | 20,404 | 0.1227 | 0.6121 |
| C | 20 | 163,450 | 17.02% | 17,359 | 0.2577 | 0.2911 |
| D | 10 | 114,584 | 14.28% | 16,024 | 0.2037 | 0.2233 |
| E | 5 | 83,618 | 9.78% | 15,299 | 0.1712 | 0.1810 |
| F | 20 | 163,450 | 99.96% | 17,075 | 0.0936 | 0.2897 |

The six runs together used **255 metered responses and an estimated $1.29**. Zero lines failed. No fallback or HTTP retry was needed. The [machine-readable results](specs/throughput-summary.json) contain the run IDs, counts and recorded rate assumptions. The recorded mix prices ordinary input, cache reads, short writes, long writes and output at $1, $0.05, $1.25, $2.50 and $5 per million tokens respectively. Reasoning is included in output. Costs exclude hosting, labor and corrections.

B repeated the exact prompts of A. F repeated C. Repricing each cache read as a fresh short write adds $1.20 per million read tokens. This comparison indicates a **52.8% model cost reduction for F versus A** without relying on the high repeat-cache hit rate. F used 60.0% fewer input tokens. Real invoices will have their own cache mix.

## Quality and limits

- Matched means a decided account equals the historical posting. All 100 lines are in the denominator, including abstentions. An abstention requires review. Policy coverage means the response includes all posted references. History has no approved review labels, so the flag rate measures workload. Historical agreement is a proxy for accuracy.
- Of the 75 decisions in F, 72 matched history (96%). Against A, F recovered four matches and lost two. The same three lines disagreed without review. INV-09585 is described as Autodesk Fusion 360 SaaS. Section 2.6 supports the proposed 6300 even though history says 6800. AP should adjudicate that item, the hiring campaign in INV-09784 and the overtime compliance work in INV-09879.
- E matched three more accounts than F and flagged three fewer lines. It also left one more discrepancy unflagged, a supervisor workshop in INV-09473. That case could involve training or advisory services. The sample is too small to establish a quality difference of a few points.
- The 100 lines are the same seeded October 2026 development sample used previously. Invoice labels were excluded from prompts. Examples were restricted to dates before October 1. Earlier comparisons used different retrieval. The same sample selected and tested F. Before promoting an automated posting decision, test on independent, AP-adjudicated data.
- Wall time includes retrieval, HTTP, validation and result checkpoints. It excludes installation, service initialization and final export. These were sequential live runs under varying conditions. B changes both scheduling and concurrency, and A/B and C/F share input text despite differing results. The comparison cannot isolate any one cause of quality or timing changes.

See [the test guide](TESTING.md#test-model-batching-and-scheduling) for offline verification and an optional paid rerun.

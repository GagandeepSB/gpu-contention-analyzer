SYNTHETIC FIXTURE — no hardware evidence.

Gap tolerance 20.00%, long-gap increase 1.00 percentage points.

short / warm — B faster under tested conditions

Median aggregate tokens/s A (100 MiB) 3.333, B (200 MiB) 6.667

Stock range 0.000 tokens/s across four trials.

Separate exploratory checks at 20% and 1 percentage point follow.

short / warm (demo-2, demo-3, demo-4, demo-5) — B − A paired tokens/s +3.33, +3.33. A range 3.33–3.33, B range 6.67–6.67. Median B − A +3.33 tokens/s, range +3.33 to +3.33.

short / warm (demo-6, demo-7, demo-8, demo-9) — B − A paired tokens/s +3.33, +3.33. A range 3.33–3.33, B range 6.67–6.67. Median B − A +3.33 tokens/s, range +3.33 to +3.33.

| Trial | Status | Fixture | Cache | Reserve MiB | Matched/N | Truncated | First p50/p95 ms | Decode | E2E | Aggregate | Gaps N | Gap p99 ms | Long % | Min MiB | Pressure s | Incidents | Discards | Failed | Cutoffs | Exclusions |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| demo-0 | complete | — | — | — | — | — | —/— | — | — | — | 599 | 100.000 | 0.000 | 953.674 | 0.000 | 0 | 0 | — | — | — |
| demo-1 | complete | — | — | — | — | — | —/— | — | — | — | 599 | 100.000 | 0.000 | 953.674 | 0.000 | 0 | 0 | — | — | — |
| demo-2 | complete | short | warm | 100 | 40/40 | 0 | 1000.000/1000.000 | — | 5.000 | 3.333 | 1199 | 100.000 | 0.000 | 953.674 | 0.000 | 0 | 0 | 0 | 0 | — |
| demo-3 | complete | short | warm | 200 | 40/40 | 0 | 1000.000/1000.000 | — | 10.000 | 6.667 | 1199 | 100.000 | 0.000 | 953.674 | 0.000 | 0 | 0 | 0 | 0 | — |
| demo-4 | complete | short | warm | 200 | 40/40 | 0 | 1000.000/1000.000 | — | 10.000 | 6.667 | 1199 | 100.000 | 0.000 | 953.674 | 0.000 | 0 | 0 | 0 | 0 | — |
| demo-5 | complete | short | warm | 100 | 40/40 | 0 | 1000.000/1000.000 | — | 5.000 | 3.333 | 1199 | 100.000 | 0.000 | 953.674 | 0.000 | 0 | 0 | 0 | 0 | — |
| demo-6 | complete | short | warm | 200 | 40/40 | 0 | 1000.000/1000.000 | — | 10.000 | 6.667 | 1199 | 100.000 | 0.000 | 953.674 | 0.000 | 0 | 0 | 0 | 0 | — |
| demo-7 | complete | short | warm | 100 | 40/40 | 0 | 1000.000/1000.000 | — | 5.000 | 3.333 | 1199 | 100.000 | 0.000 | 953.674 | 0.000 | 0 | 0 | 0 | 0 | — |
| demo-8 | complete | short | warm | 100 | 40/40 | 0 | 1000.000/1000.000 | — | 5.000 | 3.333 | 1199 | 100.000 | 0.000 | 953.674 | 0.000 | 0 | 0 | 0 | 0 | — |
| demo-9 | complete | short | warm | 200 | 40/40 | 0 | 1000.000/1000.000 | — | 10.000 | 6.667 | 1199 | 100.000 | 0.000 | 953.674 | 0.000 | 0 | 0 | 0 | 0 | — |

Metric version 2. Rates in tokens/s. E2E = end-to-end generated tokens divided by elapsed time. Aggregate uses the full measured interval.

# Dukascopy XAUUSD Tick Validation — November 2026

## Result

A fresh-download reproducibility check passed for all seven sampled UTC dates: 2026-11-03, 2026-11-10, 2026-11-17, 2026-11-24, 2026-11-26, 2026-11-27, and 2026-11-30.

- Workflow run: 8
- Run ID: 50514550398
- Workflow commit on `main`: `8baeb7c2591997c9ae33bae33a7b28358e633a63`
- Conclusion: success
- Artifact ID: 17320630968
- Artifact SHA-256: `911a961b7ead86c9fc4c97d5bdbbc3c40a754e606ddcaa6685eb78d6923a44ab`

## Per-day comparison

| UTC date | Archived rows | Fresh Dukascopy rows | Per-second counts | Ask/Bid/volume mismatches |
|---|---:|---:|---|---:|
| 2026-11-03 | 424,125 | 424,125 | Match | 0 |
| 2026-11-10 | 534,766 | 534,766 | Match | 0 |
| 2026-11-17 | 601,319 | 601,319 | Match | 0 |
| 2026-11-24 | 712,833 | 712,833 | Match | 0 |
| 2026-11-26 | 466,336 | 466,336 | Match | 0 |
| 2026-11-27 | 524,954 | 524,954 | Match | 0 |
| 2026-11-30 | 557,876 | 557,876 | Match | 0 |
| **Total** | **3,822,209** | **3,822,209** | **All match** | **0** |

## Comparison method

The archived weekly CSV data records timestamps at whole-second precision, while the fresh Dukascopy export records milliseconds. The earlier comparison incorrectly treated these timestamp values as if they had the same precision.

The corrected check:
1. Normalizes both sources to UTC whole-second buckets without inventing millisecond precision for the archive.
2. Checks that the number of ticks in each second matches.
3. Preserves original tick order within each second.
4. Compares Ask, Bid, Ask volume, and Bid volume to 8 decimal places.
5. Retains duplicate ticks; no deduplication is performed.

All seven sampled dates matched exactly under this method.

## Scope and limitations

- This is a reproducibility check between the archived dataset and a fresh download from the **same Dukascopy public feed**. It is not an independent-provider comparison.
- Only the seven dates listed above were checked; this does not prove complete coverage for every day of November.
- Matching ticks do not establish the official XAUUSD trading-session calendar, holiday schedule, or completeness outside the sampled dates.
- The result does not by itself authorize Shadow Mode, live signal publication, or production integration.
- No live bot code, `main` application code, or FadeHost deployment was changed by this validation.

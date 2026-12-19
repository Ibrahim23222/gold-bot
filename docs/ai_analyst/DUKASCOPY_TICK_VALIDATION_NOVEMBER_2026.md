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

## Session-calendar verification status

Dukascopy's public general-features page states that XAU/USD has a regular winter daily break from 22:00 to 23:00 GMT and that, on US national holidays, the instrument is not tradable from 18:00 to 22:00 GMT. Dukascopy's Trading Breaks Calendar describes special holiday schedules in GMT and notes that displayed holiday hours are not guaranteed. Its 24 November 2026 notice specifically directs clients to that calendar for the 26–27 November Thanksgiving closures.

References:
- https://www.dukascopy.com/swiss/english/forex/forex-trading-accounts/link/
- https://www.dukascopy.com/swiss/english/marketwatch/trading-breaks-calendar/
- https://www.dukascopy.com/swiss/english/about/ournews/

The public page exposed the calendar shell but not the historical instrument-level rows in the accessible page content. Therefore the general hours above are useful context only; they are **not** a verified historical XAUUSD calendar for November 2026. Do not convert them into a `calendar_version`, mark coverage complete, or infer that every observed data gap is a scheduled closure. The next required evidence is an archived, date-specific XAUUSD schedule from Dukascopy support or an accessible historical calendar export.


## Offline Shadow preflight — full November tick archive

A separate offline preflight completed successfully on the development branch. It downloaded and parsed all five weekly source files, without invoking the AI analyst.

- Workflow run: 4
- Run ID: 50518566415
- Commit: `a353299f69cd80ec5d39bd0bd3764a954a88ff18`
- Conclusion: success
- Artifact ID: 17322405616
- Artifact SHA-256: `f8bdcc5caec267b319dfde275968420e75a601941dfb7593a93996f19d4c2471`
- Report: `shadow-preflight-report.json`

### Full-archive checks

- Weekly source rows parsed: 14,337,978.
- November 2026 tick rows: 12,458,106.
- Invalid timestamp/price rows or crossed/invalid quotes: 0.
- Days with observed ticks: 26.
- Observed one-minute buckets: 28,755.
- Observed gaps between minute buckets: 21.
- Maximum tick spread observed: USD 14.96.
- Maximum per-minute tick spread observed: USD 14.96.

The report records the 21 gaps as observations only. It does not classify them as holidays, maintenance windows, or scheduled closures. The spread cap was deliberately left unset; no production threshold was inferred from this dataset.

### Decision

The preflight job itself passed, but the assessment status is **SHADOW_BLOCKED**, for two explicit reasons:

1. No explicit maximum spread limit has been approved/configured.
2. The official date-specific XAUUSD session calendar for November 2026 remains unverified.

The workflow did not invoke AI, publish signals, execute trades, create synthetic bars, or deduplicate ticks. These results are a full-archive data-quality preflight, not proof of a complete official session calendar and not a strategy backtest.

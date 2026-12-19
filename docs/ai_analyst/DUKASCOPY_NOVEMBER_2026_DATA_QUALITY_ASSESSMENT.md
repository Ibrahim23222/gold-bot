# GOLD AI ELITE — XAUUSD November 2026 Data-Quality Assessment

**Assessment date:** 2026-12-19  
**Scope:** Dukascopy XAUUSD tick archive and derived November 2026 OHLC  
**Environment:** Development branch only  
**Decision:** `SHADOW_BLOCKED` — evidence is useful for offline research, but not sufficient to authorize historical Shadow replay.

## Executive result

The November archive was downloaded and parsed successfully. The source files contain 14,337,978 weekly tick rows; 12,458,106 rows fall within November 2026 UTC. Parsing reported zero invalid timestamp/price rows or invalid/crossed quotes. The derived OHLC contains 28,755 observed M1 bars across 26 days with ticks.

A fresh-download reproducibility check compared seven sampled dates against a fresh download from the same Dukascopy public feed. All 3,822,209 sampled ticks matched at whole-second timestamp-bucket resolution, preserving order within each second and comparing Ask, Bid, Ask volume, and Bid volume to 8 decimal places. This is a reproducibility check, not an independent-provider validation.

## Dataset and derived bars

| Measure | Result |
|---|---:|
| Weekly source rows parsed | 14,337,978 |
| November tick rows (UTC) | 12,458,106 |
| Invalid source rows | 0 |
| Days with observed ticks | 26 |
| Observed M1 bars | 28,755 |
| Derived M5 bars | 5,751 |
| Derived M15 bars | 1,917 |
| Derived H1 bars | 480 |

M5, M15, and H1 were derived from observed M1 data. No synthetic bars were inserted to fill quiet or missing intervals. Tick volume in the source is provider-supplied tick volume, not centralized exchange-traded volume.

## Reproducibility comparison

The archived weekly files and fresh Dukascopy exports matched on seven sampled dates:

| UTC date | Ticks in each source | Result |
|---|---:|---|
| 2026-11-03 | 424,125 | Exact match |
| 2026-11-10 | 534,766 | Exact match |
| 2026-11-17 | 601,319 | Exact match |
| 2026-11-24 | 712,833 | Exact match |
| 2026-11-26 | 466,336 | Exact match |
| 2026-11-27 | 524,954 | Exact match |
| 2026-11-30 | 557,876 | Exact match |
| **Total** | **3,822,209** | **All matched** |

The archived timestamps have whole-second precision while the fresh export includes milliseconds. The comparison therefore normalized to UTC whole-second buckets, checked per-second tick counts, preserved within-second order, and compared all four quote/volume values to eight decimal places. It retained duplicate ticks; it did not deduplicate by timestamp.

**Limitation:** both datasets come from the same Dukascopy public feed. Seven sampled dates do not establish full-month independent validation or prove completeness on every day.

## Spread observations

Observed M1 spread statistics (USD):

| Statistic | Median | P90 | P95 | P99 | Maximum |
|---|---:|---:|---:|---:|---:|
| Minimum spread within minute | 0.235 | 0.368 | 0.408 | 0.477 | 1.042 |
| Mean spread within minute | 0.5131 | 0.6113 | 0.6397 | 0.7129 | 2.4732 |
| Maximum spread within minute | 0.615 | 0.752 | 0.7893 | 1.023 | 14.96 |

The USD 14.96 value is the maximum spread observed inside an M1 bar, not the mean spread. Large extremes cluster around some market reopen/volatile observations, but the data alone does not establish their cause.

No spread cap has been approved. These descriptive statistics must not be converted automatically into a production threshold.

## Gaps and session-calendar evidence

The preflight identified 21 gaps between observed minute buckets. These include recurring intervals around 21:59–23:00 UTC, weekend-length gaps, and exceptional longer gaps. They are observations only; they have not been authoritatively classified as scheduled breaks, holidays, feed outages, or quiet periods.

Dukascopy public general trading-hour information is not a complete date-specific historical XAUUSD calendar. The accessible Trading Breaks Calendar did not expose the required historical instrument-level rows. The request to Dukascopy support is open under **ticket #864185**; the only response received so far was an automatic receipt confirmation, not the requested schedule.

Until written, versioned historical XAUUSD session evidence is received, do not mark the calendar verified, infer classifications from gaps, or create a complete-coverage attestation.

## Automated safeguards and CI

The historical Shadow replay gate is fail-closed. It requires:
- a valid November preflight with zero invalid rows and positive tick count;
- an explicit finite positive spread limit, with observed maximum minute spread within that limit;
- an official, versioned, complete historical XAUUSD calendar in UTC;
- exact reconciliation of every observed gap to an allowed classification and an official source reference.

The gate can return only `READY_FOR_MANUAL_REVIEW`; it never starts replay or invokes the AI analyst. With current evidence, it remains `SHADOW_BLOCKED`.

The latest gate and test changes validate UTC-aware timestamps and ensure each reported gap's elapsed duration agrees exactly with its missing-minute count. Both latest CI runs passed on Python 3.10, 3.11, 3.12, and 3.13:
- Gate implementation run: 50520148451
- Gate test suite run: 50520152928

## Current decision and next evidence

**Do not start historical AI Shadow replay yet.** The remaining blockers are:
1. Receive and review the official date-specific November 2026 XAUUSD session/holiday schedule and reconcile all 21 observed gaps.
2. Agree an explicit maximum spread threshold based on the intended strategy and execution assumptions; do not derive it from the sample's median or percentile alone.
3. If provider independence is required, compare against a genuinely different data provider under documented symbol, price-basis, timezone, and timestamp conventions.

No AI replay, signal publication, trade execution, production-bot modification, merge to `main`, or FadeHost deployment was performed as part of this assessment.

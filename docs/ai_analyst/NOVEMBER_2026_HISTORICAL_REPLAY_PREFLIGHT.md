# November 2026 Historical Replay — Preflight

Date: 2026-12-19
Branch: `feature/ai-primary-analyst`

## Decision

**BLOCKED — do not invoke the AI analyst or label this a completed historical Shadow Mode run.**

This is a data-readiness preflight only. It does not publish signals, execute trades, call a paid AI API, change `main`, or deploy to FadeHost.

## Available audited data

The local audit archive `GOLD_AI_ELITE_November_2026_OHLC_AUDIT.zip` contains:

| Timeframe | Bars | Notes |
|---|---:|---|
| M1 | 28,755 | 26 UTC dates with observed ticks |
| M5 | 5,751 | Aggregated from observed M1 |
| M15 | 1,917 | Aggregated from observed M1 |
| H1 | 480 | Includes 2 explicitly flagged partial bars |
| D1 | 0 | Not present in the archive |

The source archive contains 14,337,978 weekly rows, of which 12,458,106 fall in November UTC. The audit reported zero invalid timestamps, non-positive bid/ask values, ask-below-bid rows, and negative/zero volume rows. No synthetic missing candles were inserted.

## Blocking conditions

1. **D1 context is missing.** The analyst context and verified coverage contract require D1, H1, M15, M5, and M1. Do not manufacture D1 session candles from UTC calendar days or infer session boundaries from observed gaps.
2. **Official historical session calendar is not verified.** The observed 21 gaps over one minute remain unclassified. General trading hours and observed gaps are not a date-specific November 2026 calendar.
3. **Spread limit is not approved.** A numeric cap is mandatory in the BiQuote Shadow wrapper. Historical spread statistics are descriptive evidence only, not authorization to choose a production threshold.
4. **No real AI replay is authorized by this preflight.** No AI API calls, cost, signals, or trade execution are performed.

## Next release gates

- Obtain Dukascopy's date-specific XAU/USD schedule for November 2026 (support ticket #864185 is pending).
- Obtain a defensible D1 source or an approved, calendar-aligned D1 construction method.
- Review historical spread distribution and explicitly approve a spread cap.
- Build a versioned coverage report for all five required timeframes, with expected/observed counts and no unexplained gaps.
- Run deterministic replay tests first; only then request explicit approval for a mock-free AI Shadow run and its model/cost.

## Safety

Until all gates pass, the correct outcome is `SHADOW_BLOCKED / WAIT`. Keep all work on the development branch. Do not merge to `main` or deploy to FadeHost.

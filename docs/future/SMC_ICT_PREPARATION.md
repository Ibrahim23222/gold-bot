# SMC / ICT — Future Preparation Only

**Status: DEFERRED. NOT IMPLEMENTED. NOT CONNECTED TO THE BOT.**

This document preserves a design brief for a separate future phase. It is documentation only: no strategy functions, indicators, signal filters, database migrations, Telegram messages, or runtime hooks are introduced by this file.

Implementation and activation require the owner's explicit approval in a later, separately scheduled phase. Until then, the existing GOLD AI ELITE strategy, entry conditions, risk settings, and Arabic message templates remain unchanged.

## 1. Intended multi-timeframe responsibilities

| Timeframe | Future responsibility | Candidate observations |
|---|---|---|
| H1 | Directional context and market structure | Swing highs/lows, trend leg, BOS/CHoCH context, dealing range, major liquidity and key zones |
| M15 | Setup development and location | Liquidity sweeps, order blocks, fair value gaps, supply/demand areas, premium/discount location |
| M5 | Entry confirmation only | Confirmed CHoCH/BOS, displacement, retest/mitigation, invalidation level and entry timing |

These are proposed responsibilities, not active rules. The future implementation must not infer an H1 bias from M5 noise or let an M5 pattern override a clearly defined higher-timeframe context without a documented rule.

## 2. Definitions that must be frozen before coding

The future phase must agree on deterministic definitions for:

- **Swing point:** pivot left/right confirmation bars, equal-high/low tolerance, minimum prominence, and when a pivot becomes usable. A pivot is unavailable until all confirmation bars have closed.
- **BOS:** which confirmed swing level is broken, whether a candle close is required, and the minimum displacement/body threshold.
- **CHoCH:** the exact prior structure state and opposing swing break required to declare a character change. A wick-only breach must not silently count as a confirmed change.
- **Liquidity sweep:** price trades beyond a previously confirmed liquidity level by a defined buffer and closes back through the level; specify how equal highs/lows and spread are handled.
- **Order block:** identify the qualifying opposing candle/cluster before a defined displacement and structure break. Define invalidation, mitigation, expiry, and overlapping blocks. Do not label every opposing candle an order block.
- **Fair value gap:** a three-candle imbalance using closed candles only, with explicit bullish/bearish inequalities, minimum size, fill/mitigation definition, and expiry.
- **Supply/demand zone:** objective origin, impulse/displacement requirement, boundaries, freshness, invalidation, and overlap resolution.
- **Premium/discount:** derive from a confirmed dealing range with explicit 50% equilibrium and a rule for selecting the active range.

No term should be left to discretionary interpretation inside code. Every definition must have positive and negative examples in test fixtures.

## 3. Proposed future setup sequence

1. Build H1 context only from closed, contiguous H1 candles and confirmed pivots.
2. Identify relevant H1 dealing range, external liquidity, and directional context.
3. On M15, wait for a qualifying liquidity event or a documented alternative setup. Record the level, sweep depth, close-back condition, and source candle IDs.
4. Locate a qualifying M15 order block / FVG / supply-demand zone only after the required displacement and structure confirmation.
5. On M5, wait for the defined confirmation sequence (for example, CHoCH/BOS plus displacement and retest). The exact sequence remains a future owner decision.
6. Calculate the setup's invalidation and proposed entry zone, then pass it to the existing risk-control contract only after explicit compatibility approval.
7. Record the full evidence snapshot and reason codes for later audit and backtesting.

This sequence is a research outline. It must not be used as a signal-generation checklist until the definitions, thresholds, and acceptance tests are approved.

## 4. Compatibility constraints with the current bot

When the future phase is authorized:

- Preserve the existing signal and result message templates byte-for-byte unless the owner separately approves a template change.
- Do not silently change the currently approved fixed stop-loss / TP distances, zone rules, public daily entry limit, VIP/public result distribution, or Saudi-date accounting.
- Do not change an entry, stop, target, or active trade after publication without a separately approved trade-management rule.
- SMC/ICT may first run in **shadow mode**: calculate and log setup evidence without blocking, creating, or modifying any live signal.
- No SMC/ICT condition may become a mandatory filter, score threshold, or strategy override without explicit owner approval.
- Do not mix this work with payment, TRON, VIP membership, or administration migrations.

## 5. Data and non-repainting requirements

- Use provider event timestamps where available, stored separately from process receive time.
- Require contiguous closed candles for every timeframe; missing intervals block setup evaluation until verified real history is restored.
- Never create synthetic candles to fill gaps.
- Resample lower-timeframe candles only from complete, validated source candles, with explicit UTC boundaries.
- Use only information available at the evaluation timestamp. No future candles, unconfirmed pivots, or look-ahead selection of the best zone.
- Define market-session boundaries, weekend/holiday handling, spread filters, and stale-feed behavior before tests.
- Preserve source candle IDs/timestamps and the exact versions of all derived levels used in a setup.

## 6. Research and acceptance plan

Before any live use:

1. Create deterministic unit fixtures for BUY and SELL structures, sweeps, OBs, FVGs, premium/discount, and all invalidation cases.
2. Add negative fixtures: wick-only breaks, unconfirmed pivots, gaps, duplicate/out-of-order candles, stale data, overlapping zones, and false sweeps.
3. Verify no repainting by replaying the same historical stream incrementally and comparing each timestamp's decision with the decision made in a full replay truncated at that timestamp.
4. Backtest against the current strategy baseline with spread, commission, slippage, session effects, and realistic execution assumptions.
5. Use walk-forward and out-of-sample periods; avoid optimizing thresholds on the final evaluation period.
6. Report trade count, win/loss/breakeven, net points, drawdown, expectancy, missed trades, and false-positive/false-negative setup counts.
7. Run shadow mode without affecting live entries and compare results over an owner-approved observation window.
8. Require an owner review of the evidence and explicit activation approval before any SMC/ICT rule can affect signals.

## 7. Required deliverables in the future phase

- Approved glossary and deterministic rulebook.
- Candle/timeframe aggregation contract and gap behavior.
- Structure engine with non-repainting swing/structure events.
- Liquidity, OB, FVG, supply/demand, and premium/discount analyzers.
- M5 confirmation engine and explainable setup result object.
- Historical fixtures, unit tests, replay/no-lookahead tests, and performance evaluation report.
- Shadow-mode logger and monitoring.
- Separate activation/rollback switch with owner-only control and audit trail.
- Updated readiness review and a separate approval before production deployment.

## 8. Explicit hold point

Until the owner explicitly authorizes the separate SMC/ICT phase:

- Do not create or import SMC/ICT runtime modules.
- Do not add SMC/ICT fields to the live trade state or database schema.
- Do not change existing strategy decisions or signal templates.
- Do not enable shadow mode in FadeHost.
- Keep this document as a future preparation brief only.

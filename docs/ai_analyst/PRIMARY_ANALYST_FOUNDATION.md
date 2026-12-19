# GOLD AI ELITE — AI Primary Analyst Foundation

Status: isolated development foundation; not production-ready.

## Approved architecture

The AI agent is the primary market analyst. Deterministic Python components
remain responsible for indicator calculations, candle validation, price-level
calculations, and the separate risk gate. The AI may propose BUY, SELL, or WAIT;
it cannot execute trades, publish Telegram messages, change SL/TP, or alter
subscription/payment systems.

## Current implementation

- `biquote_timeframes.py`: retrieves validated closed candles from BiQuote
  for D1, H1, M15, and M5. D1 uses the documented `1d` interval and up to
  500 rolling bars; unfinished candles are excluded.
- `ai_analyst/context_adapter.py`: converts the existing deterministic
  engine/SMC-ICT output into the analyst context and excludes entry, SL, and TP.
- `biquote_market_status.py`: reads BiQuote's live XAUUSD quote and validates `marketState`, quote freshness, timestamp consistency, and bid/mid/ask integrity. It is a live quote gate only; it does not certify the historical session calendar.
- `ai_analyst/session_coverage.py`: compares expected candle timestamps with
  configured UTC trading sessions, daily breaks, and holidays across M1/D1/H1/
  M15/M5. The calendar is deliberately not hard-coded; it must come from the
  exact feed/instrument specification and include DST/holiday updates.
- `ai_analyst/market_context.py`: validates XAUUSD snapshots across D1, H1,
  M15, and M5; requires closed candles and an all-timeframe session-coverage
  report before the adapter can approve source quality.
- `ai_analyst/shadow_mode.py`: runs one advisory analysis and records the
  assessment with explicit `published=false` and `trade_execution=false`;
  it has no Telegram or broker interface. `run_biquote_shadow_assessment` first requires a valid, fresh, open BiQuote quote and fails to WAIT without calling the model if the quote is closed, stale, or unavailable.
- `ai_analyst/prompts.py`: versioned analyst instructions.
- `ai_analyst/schemas.py`: strict output contract and validation.
- `ai_analyst/agent.py`: optional OpenAI Agents SDK adapter; no tools exposed.
- `ai_analyst/decision_engine.py`: advisory-only assessment boundary.
- `ai_analyst/cost_tracker.py`: token usage record; intentionally does not
  assume model pricing.

The live quote gate has synthetic unit coverage and is not yet wired into the shadow runner. The foundation is not connected to Telegram, trade lifecycle, or FadeHost.
The session-coverage engine is implemented and unit-tested against synthetic
session calendars, but a provider-authoritative BiQuote XAUUSD calendar (weekly
open/close, daily breaks, DST transitions, and dated holidays) has not yet
been configured. Until that calendar is supplied, coverage must fail closed.
Shadow Mode is implemented and tested with a stub analyst; a real model/API
shadow run has not yet been performed. No API key or model name is
stored in source control. The SDK dependency is optional in
`requirements-ai.txt`, not the base production requirements.

## Fail-closed behavior

Malformed, incomplete, unconfirmed, or poor-quality market data must prevent
analysis. Invalid model output or runtime failure must be treated as WAIT by
the future caller. A non-WAIT model proposal is not a trade authorization.
Conflicting timeframes require review.

## Next stages

1. Obtain and version the authoritative BiQuote XAUUSD session calendar,
   including seasonal DST transitions and dated market holidays.
2. Connect the isolated shadow runner to verified snapshots on the development
   branch only; record proposals and failures without publishing or trading.
3. Add historical replay fixtures with point-in-time data and no look-ahead.
4. Evaluate decisions against a labelled historical sample; measure coverage,
   precision by setup, false positives, drawdown impact, latency, and token use.
5. Add a separate deterministic risk validator and explicit approval policy.
6. Any production integration requires a separate explicit owner approval.

## Safety constraints

- Do not merge this branch or deploy it to FadeHost as part of this foundation.
- Do not change `main`, the current production process, signal templates, or
  established SL/TP rules.
- Never auto-retry an ambiguous Telegram send.
- Do not allow model output to place or manage trades.
- Do not treat model confidence as a calibrated win probability.

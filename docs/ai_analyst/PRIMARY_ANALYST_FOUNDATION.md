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
- `ai_analyst/market_context.py`: validates XAUUSD snapshots across D1, H1,
  M15, and M5; requires closed candles and explicit source-quality approval.
- `ai_analyst/prompts.py`: versioned analyst instructions.
- `ai_analyst/schemas.py`: strict output contract and validation.
- `ai_analyst/agent.py`: optional OpenAI Agents SDK adapter; no tools exposed.
- `ai_analyst/decision_engine.py`: advisory-only assessment boundary.
- `ai_analyst/cost_tracker.py`: token usage record; intentionally does not
  assume model pricing.

The foundation is not connected to the live market feed, current analysis
pipeline, Telegram, trade lifecycle, or FadeHost. No API key or model name is
stored in source control. The SDK dependency is optional in
`requirements-ai.txt`, not the base production requirements.

## Fail-closed behavior

Malformed, incomplete, unconfirmed, or poor-quality market data must prevent
analysis. Invalid model output or runtime failure must be treated as WAIT by
the future caller. A non-WAIT model proposal is not a trade authorization.
Conflicting timeframes require review.

## Next stages

1. Add deterministic adapters from the existing analysis engine and SMC/ICT
   diagnostics into this input contract, without changing their rules.
2. Add historical replay fixtures with point-in-time data and no look-ahead.
3. Evaluate decisions against a labelled historical sample; measure coverage,
   precision by setup, false positives, drawdown impact, latency, and token use.
4. Add a separate deterministic risk validator and explicit approval policy.
5. Only after passing agreed tests, run shadow mode on the development branch.
6. Any production integration requires a separate explicit owner approval.

## Safety constraints

- Do not merge this branch or deploy it to FadeHost as part of this foundation.
- Do not change `main`, the current production process, signal templates, or
  established SL/TP rules.
- Never auto-retry an ambiguous Telegram send.
- Do not allow model output to place or manage trades.
- Do not treat model confidence as a calibrated win probability.

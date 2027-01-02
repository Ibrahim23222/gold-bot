# Live Market Feed Continuity Runbook

## Scope

The live signal path now uses the BiQuote provider timestamp to build UTC M1 candles. Local process receive time is retained for diagnostics only and is never used to assign a candle minute.

## Runtime behavior

- Ticks must pass symbol, timestamp, positive finite price, and bid/ask/mid validation.
- Stale ticks at or before the latest closed historical candle are ignored.
- Out-of-order provider ticks are ignored and cannot update trade monitoring or candle state.
- A valid tick continues monitoring an already-open trade, including while entry analysis is paused.
- A missing minute between live provider timestamps, or between the last historical candle and the first live tick, is checked against the configured scheduled daily/weekly XAUUSD closures.
- Expected daily/weekly session closures clear the M1 continuity buffer without tripping the outage guard; fresh M1 candles rebuild after reopening.
- Any other unresolved gap trips the market gap guard. Once tripped, entry analysis and signal publication remain paused for the lifetime of that bot process.
- No synthetic candles are created and no post-gap live candles are appended to the analysis window while paused.

## Scheduled market closures

The M1 live-feed continuity guard shares the daily/weekly scheduled-closure window used by the H1/M15/M5 validator. These expected closures are not treated as provider outages. The old M1 buffer is cleared at the boundary, and candle-dependent Smart Early Exit waits for enough new live M1 candles. An unexpected weekday gap still causes a process-lifetime entry pause.

## Recovery rule

A market-gap pause is intentionally not cleared by a timer, a reconnect, or a partial history response. The safe recovery path is:

1. Keep the existing bot process running while an active trade still needs monitoring; do not restart it solely to clear a market-data pause.
2. After the active trade is resolved and a controlled restart is independently approved, restart the application through the normal operator procedure.
3. Startup must reload 200 closed historical M1 candles. The existing loader rejects malformed, duplicate, missing, or non-contiguous candles.
4. The first live provider tick must be exactly in the minute immediately following the last closed historical candle. Otherwise the new process trips the guard again and remains unable to publish entries.

## Why automatic backfill is not enabled

The biquote_history adapter and market_gap_guard provide strict candidate parsing and structural validation, but structural validity does not prove provider provenance or that the historical OHLC feed is equivalent to the live SignalR stream. The provider's real gap-response payload and source provenance have not been independently validated against a live incident. Therefore the bot does not automatically insert those bars or clear a live gap based on an unverified response.

## Validation still required before any live trial

- Verify actual BiQuote SignalR timestamp semantics and historical OHLC provenance with captured, non-sensitive provider samples.
- Exercise a controlled disconnect/reconnect against a private test bot and private test channels.
- Confirm the market-gap log and pause behavior on the actual FadeHost runtime.
- Verify the active-trade monitor continues receiving valid ticks during a feed gap.
- Do not treat unit tests or GitHub Actions as proof of FadeHost/provider end-to-end behavior.

This change is development-branch code only. It does not alter FadeHost, main, Telegram message templates, trading rules, or deployment state.


## Repeated unresolved market gaps — follow-up hardening

When the first feed gap has already paused entry analysis, later distinct gaps are now logged as additional diagnostics without attempting to overwrite the original pending interval. This prevents the guard's intentional "different unresolved gap" exception from escaping the tick handler and restarting the market-feed monitor. The original pause remains active; no synthetic candles or new entry signals are allowed. A regression test now exercises two separate gaps in one process and confirms active-trade monitoring continues.


## Provider timestamp is mandatory

The candle builder no longer falls back to `received_at` when `timestamp` is absent or empty. The source/provider timestamp is mandatory for candle boundaries and gap detection; local receive time is diagnostic only. A regression test confirms receive-time-only payloads are rejected.

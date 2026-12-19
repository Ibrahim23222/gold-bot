# BiQuote XAUUSD Session-Calendar Verification

Status: BLOCKED pending an authoritative provider calendar.

## Findings

The public BiQuote API documents:
- `GET /api/XAUUSD` for the latest quote and the `marketState`, staleness, quote-age, and timestamp fields.
- `GET /api/XAUUSD/ohlc` for rolling OHLC windows. The documented windows are limited by timeframe; the API does not describe this endpoint as a complete historical archive.
- `GET /api/calendar` for economic-calendar events, not instrument trading sessions or weekly market hours.

The OHLC documentation also states that a candle closes when the first tick of the next window arrives and that a window with no ticks produces no candle. Therefore, a missing candle alone cannot distinguish a scheduled market closure from a feed outage or a quiet interval.

## Engineering decision

Do not infer or hard-code XAUUSD weekly hours, maintenance breaks, seasonal changes, or holidays from observed quote gaps. Do not treat the economic calendar as a trading-session calendar.

The existing `SessionCalendar` and `verify_all_timeframes` checks remain fail-closed: a caller must supply a provider-verified UTC calendar with a version identifier. Until BiQuote or its upstream quote provider supplies that schedule (including DST and holiday exceptions), the AI context adapter must reject the snapshot for missing verified coverage.

## Required evidence to unblock

Obtain a written, versioned schedule from BiQuote or the upstream XAUUSD quote provider that specifies:
- Weekly opening and closing times with timezone and DST rules.
- Daily maintenance breaks, if any.
- Full-day and early-close holidays.
- Effective dates or a revision/version identifier.

After receiving it, encode the schedule as data, add boundary tests for every session transition and holiday type, and rerun the full CI matrix. This research does not authorize live deployment or changes to the production bot.


## Candle-completeness limitation

BiQuote's OHLC candles are built from received ticks. Its documentation says a candle closes when the first tick of the next window arrives and a window with no ticks produces no candle. Consequently, even a correct session calendar cannot tell whether an absent candle means a quiet interval or missing feed data.

The generic `SessionCalendar` verifier now refuses to certify coverage unless the provider explicitly guarantees one emitted candle for every scheduled interval. This condition is intended for providers with that documented contract; it is not satisfied by the documented BiQuote candle behavior. The AI context adapter also checks that all timeframe reports carry one non-empty calendar version and internally consistent expected/observed counts.

Result: BiQuote candle data remains ineligible for a "complete history" attestation until the provider exposes a documented completeness mechanism or a separate independently verifiable data-quality signal. The system must remain blocked rather than interpreting no-tick intervals as missing data or assuming they are valid.

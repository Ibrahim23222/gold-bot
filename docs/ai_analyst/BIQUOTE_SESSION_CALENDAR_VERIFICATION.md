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


## Additional provider-contract findings (2026-12-19)

The current public API documentation adds two important details:
- A candle is created only for a window in which quotes arrived. A candle closes on the first tick of the next window; a quiet window with no ticks produces no candle.
- If BiQuote misses quotes, it may backfill the affected bars when the upstream source can replay them. Such bars carry `backfilled: true`. BiQuote warns that a backfilled bar may use bid or last-trade prices rather than mid prices and can differ from a live bar by about half a spread. If the source cannot replay the interval, the gap remains.
- The SignalR documentation says unchanged prices do not emit a tick event, updates can be sampled, there are no sequence numbers, and older updates can be dropped under load. Reconnection requires resubscription and short-gap recovery from tick history.

These fields improve diagnostics but do not establish complete coverage: absence of a candle can still mean no quote, and an unreplayed outage can remain indistinguishable from a quiet interval. A backfilled marker also means the price basis may differ from the normal mid-price candles. Any future adapter must preserve this provenance and must not silently treat backfilled and live bars as identical evidence.

The Terms of Use (last updated 30 September 2026) state that the free service has no SLA, no uptime or completeness warranty, and may change or discontinue sources/endpoints without notice. They direct production users needing contractual guarantees, dedicated support, or change notifications to support@biquote.io to discuss a separate written agreement. A support reply alone does not amend the terms; the terms say changes require a separate written agreement signed by both parties.

## Updated decision

BiQuote remains blocked for complete-history attestation. The next external evidence request should ask for a written, versioned completeness contract covering: candle emission or explicit no-quote markers, replay/backfill guarantees and price basis, tick sequencing/drop recovery, XAUUSD session schedule including DST/holidays, and production SLA/change notices. Do not enable the provider-guarantee flag based on an informal reply or on observed data alone.

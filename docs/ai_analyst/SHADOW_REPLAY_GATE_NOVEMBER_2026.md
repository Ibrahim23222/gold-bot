# Historical Shadow Replay Gate — November 2026

This is a fail-closed readiness check only. It does not load ticks, build candles, call the AI analyst, publish signals, or execute trades.

## Required inputs

1. The OFFLINE_SHADOW_PREFLIGHT report for XAUUSD / 2026-11, with zero invalid source rows and non-empty November tick data.
2. An explicit positive --max-spread-usd approved by the operator. It is checked against the report's maximum observed minute spread.
3. An operator-reviewed official historical XAUUSD calendar attestation containing:
   - verification = official_historical_xauusd_calendar
   - symbol = XAUUSD, period = 2026-11, timezone = UTC
   - official_source_verified = true, a non-empty source_reference, and a non-empty calendar_version
   - coverage_complete = true
   - gap_reconciliation: one entry for EVERY observed_minute_gaps item in the preflight report, matching its exact after_utc and before_utc values. Each entry must include an allowed classification (scheduled_daily_break, weekend_closure, holiday_closure, or special_trading_hours) and a non-empty official_source_reference.

The gate rejects missing, extra, duplicate, or unreferenced gap mappings. This prevents a general statement that gaps are explained from silently passing all 21 observed November gaps.

The attestation is an operator-supplied claim and is not cryptographically authenticated by this script. The source reference, official calendar, and every gap classification must be independently reviewed before use.

## Example

    python scripts/dukascopy_shadow_replay_gate.py \
      --preflight shadow-preflight-report.json \
      --calendar-attestation official-calendar-attestation.json \
      --max-spread-usd APPROVED_VALUE \
      --output shadow-replay-gate.json

READY_FOR_MANUAL_REVIEW means only that the supplied prerequisites passed this local gate. It is not authorization to run the AI or replay. A separate explicit review and implementation step is still required. With the currently recorded November preflight, the gate remains blocked because no official historical calendar or approved spread cap has been supplied.

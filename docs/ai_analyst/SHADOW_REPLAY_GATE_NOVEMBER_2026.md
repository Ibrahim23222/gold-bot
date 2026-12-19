# Historical Shadow Replay Gate — November 2026

This is a fail-closed readiness check only. It does not load ticks, build candles, call the AI analyst, publish signals, or execute trades.

## Required inputs

1. The OFFLINE_SHADOW_PREFLIGHT report for XAUUSD / 2026-11, with zero invalid source rows and non-empty November tick data.
2. An explicit positive --max-spread-usd approved by the operator. It is checked against the report's maximum observed minute spread.
3. An operator-reviewed calendar attestation JSON containing:
   - verification = official_historical_xauusd_calendar
   - symbol = XAUUSD, period = 2026-11, timezone = UTC
   - official_source_verified = true and a non-empty source_reference
   - a non-empty calendar_version
   - coverage_complete = true and unexplained_gaps = 0

The attestation is an operator-supplied claim and is not cryptographically authenticated by this script. The source reference and calendar must be independently reviewed before use.

## Example

    python scripts/dukascopy_shadow_replay_gate.py \
      --preflight shadow-preflight-report.json \
      --calendar-attestation official-calendar-attestation.json \
      --max-spread-usd APPROVED_VALUE \
      --output shadow-replay-gate.json

READY_FOR_MANUAL_REVIEW means only that the supplied prerequisites passed this local gate. It is not authorization to run the AI or replay. A separate explicit review and implementation step is still required. With the currently recorded November preflight, the gate remains blocked because no official historical calendar or approved spread cap has been supplied.

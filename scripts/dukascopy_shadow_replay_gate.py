#!/usr/bin/env python3
"""Fail-closed readiness gate for historical Shadow replay. Never invokes AI."""
from __future__ import annotations
import argparse
import json
import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def _gaps_reconciled(preflight: dict[str, Any], calendar: dict[str, Any]) -> bool:
    observed = preflight.get("observed_minute_gaps")
    reconciliations = calendar.get("gap_reconciliation")
    if not isinstance(observed, list) or not isinstance(reconciliations, list):
        return False
    expected_pairs = set()
    for gap in observed:
        if not isinstance(gap, dict):
            return False
        after, before = gap.get("after_utc"), gap.get("before_utc")
        missing = gap.get("missing_minutes")
        if (not isinstance(after, str) or not after.strip()
                or not isinstance(before, str) or not before.strip()
                or isinstance(missing, bool) or not isinstance(missing, int)
                or missing <= 0):
            return False
        try:
            after_dt = datetime.fromisoformat(after.replace("Z", "+00:00"))
            before_dt = datetime.fromisoformat(before.replace("Z", "+00:00"))
        except ValueError:
            return False
        if (after_dt.tzinfo is None or before_dt.tzinfo is None
                or after_dt.utcoffset() != timezone.utc.utcoffset(after_dt)
                or before_dt.utcoffset() != timezone.utc.utcoffset(before_dt)):
            return False
        elapsed = (before_dt - after_dt).total_seconds()
        if elapsed <= 60 or elapsed % 60 != 0 or int(elapsed // 60) - 1 != missing:
            return False
        pair = (after, before)
        if pair in expected_pairs:
            return False
        expected_pairs.add(pair)
    actual_pairs = set()
    allowed = {"scheduled_daily_break", "weekend_closure", "holiday_closure", "special_trading_hours"}
    for item in reconciliations:
        if not isinstance(item, dict):
            return False
        pair = (item.get("after_utc"), item.get("before_utc"))
        if pair in actual_pairs or item.get("classification") not in allowed:
            return False
        if not isinstance(item.get("official_source_reference"), str) or not item["official_source_reference"].strip():
            return False
        actual_pairs.add(pair)
    return actual_pairs == expected_pairs


def evaluate_gate(preflight: dict[str, Any], calendar: dict[str, Any] | None,
                  max_spread_usd: float | None) -> dict[str, Any]:
    reasons: list[str] = []
    if preflight.get("report_type") != "OFFLINE_SHADOW_PREFLIGHT":
        reasons.append("INVALID_PREFLIGHT_REPORT")
    if preflight.get("symbol") != "XAUUSD" or preflight.get("period") != "2026-11":
        reasons.append("PREFLIGHT_SCOPE_MISMATCH")
    invalid_rows = preflight.get("invalid_rows")
    if isinstance(invalid_rows, bool) or not isinstance(invalid_rows, int) or invalid_rows != 0:
        reasons.append("INVALID_SOURCE_ROWS_PRESENT")
    tick_rows = preflight.get("november_tick_rows")
    if isinstance(tick_rows, bool) or not isinstance(tick_rows, int) or tick_rows <= 0:
        reasons.append("NO_VALID_NOVEMBER_TICKS")

    if (isinstance(max_spread_usd, bool) or not isinstance(max_spread_usd, (int, float))
            or not math.isfinite(float(max_spread_usd)) or float(max_spread_usd) <= 0):
        reasons.append("SPREAD_LIMIT_NOT_CONFIGURED")
        spread_passed = False
    else:
        spread = preflight.get("spread_usd")
        maximum = spread.get("maximum_observed_minute_spread") if isinstance(spread, dict) else None
        spread_passed = (isinstance(maximum, (int, float)) and not isinstance(maximum, bool)
                         and math.isfinite(float(maximum)) and float(maximum) <= float(max_spread_usd))
        if not spread_passed:
            reasons.append("SPREAD_LIMIT_EXCEEDED_OR_UNAVAILABLE")

    if not isinstance(calendar, dict):
        reasons.append("OFFICIAL_SESSION_CALENDAR_NOT_PROVIDED")
    else:
        required = {"verification": "official_historical_xauusd_calendar",
                    "symbol": "XAUUSD", "period": "2026-11", "timezone": "UTC"}
        for key, expected in required.items():
            if calendar.get(key) != expected:
                reasons.append("CALENDAR_" + key.upper() + "_INVALID")
        if calendar.get("official_source_verified") is not True:
            reasons.append("CALENDAR_OFFICIAL_SOURCE_NOT_VERIFIED")
        if not isinstance(calendar.get("calendar_version"), str) or not calendar["calendar_version"].strip():
            reasons.append("CALENDAR_VERSION_MISSING")
        if not isinstance(calendar.get("source_reference"), str) or not calendar["source_reference"].strip():
            reasons.append("CALENDAR_SOURCE_REFERENCE_MISSING")
        if calendar.get("coverage_complete") is not True:
            reasons.append("CALENDAR_COVERAGE_INCOMPLETE")
        if not _gaps_reconciled(preflight, calendar):
            reasons.append("OBSERVED_GAPS_NOT_EXACTLY_RECONCILED")

    return {
        "report_type": "HISTORICAL_SHADOW_REPLAY_GATE",
        "symbol": "XAUUSD", "period": "2026-11",
        "status": "READY_FOR_MANUAL_REVIEW" if not reasons else "SHADOW_BLOCKED",
        "blocking_reasons": reasons,
        "configured_spread_limit_usd": max_spread_usd,
        "spread_limit_passed": spread_passed,
        "calendar_attestation_received": isinstance(calendar, dict),
        "observed_gap_count": len(preflight.get("observed_minute_gaps", []))
            if isinstance(preflight.get("observed_minute_gaps"), list) else None,
        "gap_reconciliation_passed": (
            _gaps_reconciled(preflight, calendar) if isinstance(calendar, dict) else False
        ),
        "ai_invoked": False, "signals_published": False, "trade_execution": False,
        "next_step": ("Manual review only; this gate does not start replay or invoke the AI."
                      if not reasons else
                      "Resolve every blocking reason, then rerun this gate. No replay was started."),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--preflight", required=True)
    parser.add_argument("--calendar-attestation")
    parser.add_argument("--max-spread-usd", type=float)
    parser.add_argument("--output", default="shadow-replay-gate.json")
    args = parser.parse_args()
    preflight = json.loads(Path(args.preflight).read_text(encoding="utf-8"))
    calendar = (json.loads(Path(args.calendar_attestation).read_text(encoding="utf-8"))
                if args.calendar_attestation else None)
    result = evaluate_gate(preflight, calendar, args.max_spread_usd)
    Path(args.output).write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

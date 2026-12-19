#!/usr/bin/env python3
"""Offline Dukascopy November tick preflight. Never invokes the AI analyst."""
from __future__ import annotations

import argparse
import csv
import gzip
import json
import math
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path


def parse_utc(value: str) -> datetime:
    value = value.strip()
    try:
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"Unsupported timestamp: {value!r}") from exc
    # Dukascopy CSV timestamps in this archive are timezone-naive UTC values.
    if stamp.tzinfo is None or stamp.utcoffset() is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    return stamp.astimezone(timezone.utc)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir", default="dukascopy-november-2026")
    parser.add_argument("--output", default="shadow-preflight-report.json")
    parser.add_argument("--max-spread-usd", default="")
    args = parser.parse_args()

    cap = None
    if args.max_spread_usd.strip():
        try:
            cap = float(args.max_spread_usd)
        except ValueError:
            parser.error("--max-spread-usd must be a positive number")
        if not math.isfinite(cap) or cap <= 0:
            parser.error("--max-spread-usd must be a positive finite number")

    root = Path(args.data_dir)
    files = sorted(root.glob("XAUUSD_2026_w*.csv.gz"))
    if len(files) != 5:
        raise SystemExit(f"Expected 5 weekly gzip files, found {len(files)}")

    minute_counts: Counter[str] = Counter()
    minute_max_spread: dict[str, float] = {}
    daily_counts: Counter[str] = Counter()
    invalid_rows = 0
    total_rows = 0
    november_rows = 0
    maximum_spread = 0.0
    minimum_spread = math.inf

    for path in files:
        with gzip.open(path, "rt", encoding="utf-8", newline="") as handle:
            reader = csv.DictReader(handle)
            required = {"timestamp", "ask", "bid"}
            if not reader.fieldnames or not required.issubset(reader.fieldnames):
                raise SystemExit(f"{path.name}: missing required columns {sorted(required)}")
            for row in reader:
                total_rows += 1
                try:
                    stamp = parse_utc(row["timestamp"])
                    ask = float(row["ask"])
                    bid = float(row["bid"])
                    if not (math.isfinite(ask) and math.isfinite(bid) and bid > 0 and ask > 0 and ask >= bid):
                        invalid_rows += 1
                        continue
                except (ValueError, TypeError, KeyError):
                    invalid_rows += 1
                    continue
                if (stamp.year, stamp.month) != (2026, 11):
                    continue
                november_rows += 1
                spread = ask - bid
                minute = stamp.replace(second=0, microsecond=0).isoformat()
                minute_counts[minute] += 1
                minute_max_spread[minute] = max(minute_max_spread.get(minute, 0.0), spread)
                daily_counts[stamp.date().isoformat()] += 1
                maximum_spread = max(maximum_spread, spread)
                minimum_spread = min(minimum_spread, spread)

    ordered_minutes = sorted(minute_counts)
    gaps = []
    previous = None
    from datetime import timedelta
    for item in ordered_minutes:
        current = datetime.fromisoformat(item)
        if previous is not None:
            missing_minutes = int((current - previous).total_seconds() // 60) - 1
            if missing_minutes > 0:
                gaps.append({
                    "after_utc": previous.isoformat(),
                    "before_utc": current.isoformat(),
                    "missing_minutes": missing_minutes,
                })
        previous = current

    spread_values = sorted(minute_max_spread.values())
    spread_cap_passed = cap is not None and all(value <= cap for value in spread_values)
    reasons = []
    if invalid_rows:
        reasons.append("INVALID_SOURCE_ROWS_PRESENT")
    if november_rows == 0:
        reasons.append("NO_NOVEMBER_TICKS_FOUND")
    if cap is None:
        reasons.append("SPREAD_LIMIT_NOT_CONFIGURED")
    elif not spread_cap_passed:
        reasons.append("SPREAD_LIMIT_EXCEEDED")
    # This remains false until Dukascopy supplies a dated, official XAUUSD calendar.
    reasons.append("OFFICIAL_SESSION_CALENDAR_NOT_VERIFIED")

    report = {
        "report_type": "OFFLINE_SHADOW_PREFLIGHT",
        "symbol": "XAUUSD",
        "period": "2026-11",
        "timezone": "UTC",\n        "timestamp_interpretation": "timezone-naive source timestamps interpreted as UTC",
        "source": "Dukascopy public tick archive",
        "source_files": [path.name for path in files],
        "total_source_rows": total_rows,
        "november_tick_rows": november_rows,
        "invalid_rows": invalid_rows,
        "days_with_ticks": len(daily_counts),
        "daily_tick_rows": dict(sorted(daily_counts.items())),
        "observed_minutes": len(ordered_minutes),
        "observed_minute_gaps": gaps,
        "gap_count": len(gaps),
        "spread_usd": {
            "minimum_tick_spread": None if math.isinf(minimum_spread) else minimum_spread,
            "maximum_tick_spread": maximum_spread,
            "maximum_observed_minute_spread": max(spread_values, default=None),
            "configured_limit": cap,
            "limit_passed": spread_cap_passed,
        },
        "official_session_calendar_verified": False,
        "ai_invoked": False,
        "signals_published": False,
        "trade_execution": False,
        "status": "SHADOW_BLOCKED",
        "blocking_reasons": reasons,
        "notes": [
            "Observed tick gaps are reported, not classified as holidays, maintenance, or scheduled closures.",
            "No missing bars are fabricated and no ticks are deduplicated.",
            "A spread cap is an explicit operator input; this workflow does not choose one.",
            "Even with a spread cap, the official historical XAUUSD session calendar is still required.",
        ],
    }
    Path(args.output).write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

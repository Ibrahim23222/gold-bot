"""Strict CSV loader for Dukascopy historical XAUUSD OHLC candles.

Supports the JForex Historical Data Manager export format (UTC wall-clock
timestamps) and the legacy normalized epoch-millisecond CSV format.
"""
from __future__ import annotations

import csv
import math
from datetime import datetime, timezone
from pathlib import Path

TIMEFRAMES = {"M1": "xauusd-m1.csv", "M5": "xauusd-m5.csv",
              "M15": "xauusd-m15.csv", "H1": "xauusd-h1.csv"}
MINIMUMS = {"M1": 200, "M5": 10, "M15": 10, "H1": 20}
TIME_HEADERS = ("timestamp", "time (utc)", "time utc")


def _parse_utc_timestamp(raw: str, header: str) -> tuple[int, datetime]:
    value = (raw or "").strip()
    if not value:
        raise ValueError("empty timestamp")
    # Existing normalized input: Unix epoch milliseconds.
    try:
        stamp_ms = int(value)
        if str(stamp_ms) == value:
            stamp = datetime.fromtimestamp(stamp_ms / 1000, tz=timezone.utc)
            return stamp_ms, stamp
    except (ValueError, OverflowError, OSError):
        pass

    # JForex CSV export uses a UTC date/time string, e.g. 2015.06.18 00:00:00.
    # Only accept naive timestamps when the column explicitly identifies UTC.
    normalized = value.replace("Z", "+00:00")
    try:
        stamp = datetime.fromisoformat(normalized)
    except ValueError:
        stamp = None
    if stamp is None:
        for pattern in ("%Y.%m.%d %H:%M:%S.%f", "%Y.%m.%d %H:%M:%S",
                        "%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%d %H:%M:%S"):
            try:
                stamp = datetime.strptime(value, pattern)
                break
            except ValueError:
                continue
    if stamp is None:
        raise ValueError("unsupported timestamp format")
    if stamp.tzinfo is None or stamp.utcoffset() is None:
        if header not in ("time (utc)", "time utc"):
            raise ValueError("naive timestamp requires an explicit UTC column")
        stamp = stamp.replace(tzinfo=timezone.utc)
    stamp = stamp.astimezone(timezone.utc)
    stamp_ms = int(stamp.timestamp() * 1000)
    return stamp_ms, stamp


def load_dukascopy_csv(path: str | Path) -> list[dict]:
    """Load OHLC CSV; timestamps must be UTC or explicit epoch milliseconds."""
    rows = []
    seen = set()
    previous = None
    with Path(path).open("r", encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        if not reader.fieldnames:
            raise ValueError("Dukascopy CSV has no header")
        headers = {name.strip().lower(): name for name in reader.fieldnames if name}
        time_header = next((headers[name] for name in TIME_HEADERS if name in headers), None)
        required = {"open", "high", "low", "close"}
        if time_header is None or not required.issubset(headers):
            raise ValueError("Dukascopy CSV requires UTC timestamp and OHLC columns")
        for line_number, row in enumerate(reader, start=2):
            try:
                stamp_ms, stamp = _parse_utc_timestamp(row[time_header], time_header.strip().lower())
                prices = {key: float(row[headers[key]]) for key in ("open", "high", "low", "close")}
            except (KeyError, TypeError, ValueError, OverflowError, OSError) as exc:
                raise ValueError(f"Invalid Dukascopy CSV row {line_number}") from exc
            if stamp_ms in seen:
                raise ValueError(f"Duplicate candle timestamp at row {line_number}")
            if previous is not None and stamp_ms <= previous:
                raise ValueError(f"Unsorted candle timestamp at row {line_number}")
            if any(not math.isfinite(value) or value <= 0 for value in prices.values()):
                raise ValueError(f"Invalid OHLC price at row {line_number}")
            opening, high, low, close = (prices[k] for k in ("open", "high", "low", "close"))
            if high < max(opening, close, low) or low > min(opening, close, high):
                raise ValueError(f"Inconsistent OHLC values at row {line_number}")
            rows.append({
                "time": stamp.isoformat().replace("+00:00", "Z"),
                "open": opening, "high": high, "low": low, "close": close,
            })
            seen.add(stamp_ms)
            previous = stamp_ms
    return rows


def load_dukascopy_timeframes(directory: str | Path = "historical-data") -> dict:
    """Load all required independent timeframe files and enforce minimum history."""
    root = Path(directory)
    result = {}
    for timeframe, filename in TIMEFRAMES.items():
        path = root / filename
        if not path.is_file():
            raise FileNotFoundError(f"Missing {timeframe} history file: {path}")
        candles = load_dukascopy_csv(path)
        if len(candles) < MINIMUMS[timeframe]:
            raise ValueError(
                f"Insufficient {timeframe} history: {len(candles)} < {MINIMUMS[timeframe]}"
            )
        result[timeframe] = candles
    return result

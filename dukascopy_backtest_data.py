"""Strict CSV loader for Dukascopy historical XAUUSD OHLC candles."""
from __future__ import annotations

import csv
import math
from datetime import datetime, timezone
from pathlib import Path

TIMEFRAMES = {"M1": "xauusd-m1.csv", "M5": "xauusd-m5.csv",
              "M15": "xauusd-m15.csv", "H1": "xauusd-h1.csv"}
MINIMUMS = {"M1": 200, "M5": 10, "M15": 10, "H1": 20}


def load_dukascopy_csv(path: str | Path) -> list[dict]:
    """Load timestamp/open/high/low/close CSV; timestamps are epoch milliseconds UTC."""
    rows = []
    seen = set()
    previous = None
    with Path(path).open("r", encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        required = {"timestamp", "open", "high", "low", "close"}
        if not reader.fieldnames or not required.issubset(set(reader.fieldnames)):
            raise ValueError("Dukascopy CSV is missing required OHLC columns")
        for line_number, row in enumerate(reader, start=2):
            try:
                raw_stamp = row["timestamp"]
                stamp_ms = int(raw_stamp)
                if str(stamp_ms) != str(raw_stamp).strip():
                    raise ValueError("timestamp must be an integer epoch-millisecond value")
                stamp = datetime.fromtimestamp(stamp_ms / 1000, tz=timezone.utc)
                prices = {key: float(row[key]) for key in ("open", "high", "low", "close")}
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

"""Strict loader for MetaTrader 5 broker-exported XAUUSD OHLC CSV files.

MT5 exports commonly use broker-server timestamps without timezone metadata.
Callers must provide the broker server UTC offset explicitly; timestamps are
converted to UTC before they enter the existing no-lookahead replay engine.
"""
from __future__ import annotations

import csv
import math
from datetime import datetime, timedelta, timezone
from pathlib import Path

TIMEFRAMES = {
    "M1": "xauusd-m1.csv",
    "M5": "xauusd-m5.csv",
    "M15": "xauusd-m15.csv",
    "H1": "xauusd-h1.csv",
}
MINIMUMS = {"M1": 200, "M5": 10, "M15": 10, "H1": 20}


def _normalise_header(value: str) -> str:
    return value.strip().lstrip("\ufeff").strip("<>").strip().lower().replace(" ", "").replace("_", "")


def _parse_datetime(row: dict[str, str], line_number: int) -> datetime:
    fields = {_normalise_header(key): (value or "").strip() for key, value in row.items() if key}
    combined = fields.get("datetime") or fields.get("timestamp")
    if combined:
        candidates = (combined, combined.replace(".", "-"))
        for candidate in candidates:
            try:
                parsed = datetime.fromisoformat(candidate.replace("Z", "+00:00"))
                if parsed.tzinfo is not None and parsed.utcoffset() is not None:
                    return parsed.astimezone(timezone.utc)
                return parsed
            except ValueError:
                pass
        for fmt in ("%Y.%m.%d %H:%M:%S", "%Y.%m.%d %H:%M",
                    "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
            try:
                return datetime.strptime(combined, fmt)
            except ValueError:
                pass
    date_part, time_part = fields.get("date"), fields.get("time")
    if date_part and time_part:
        for date_fmt in ("%Y.%m.%d", "%Y-%m-%d", "%d.%m.%Y", "%d/%m/%Y"):
            for time_fmt in ("%H:%M:%S", "%H:%M"):
                try:
                    return datetime.strptime(f"{date_part} {time_part}", f"{date_fmt} {time_fmt}")
                except ValueError:
                    pass
    raise ValueError(f"Invalid MT5 date/time at row {line_number}")


def load_mt5_csv(path: str | Path, *, server_utc_offset_minutes: int) -> list[dict]:
    """Load one MT5 OHLC export and convert broker-server time to UTC.

    The offset is the broker server's UTC offset at the exported period.
    For periods crossing a daylight-saving change, split the export by offset
    period or supply data with explicit UTC timestamps instead.
    """
    if isinstance(server_utc_offset_minutes, bool) or not isinstance(server_utc_offset_minutes, int):
        raise ValueError("server_utc_offset_minutes must be an integer")
    if not -14 * 60 <= server_utc_offset_minutes <= 14 * 60:
        raise ValueError("server_utc_offset_minutes is outside the valid UTC offset range")

    rows: list[dict] = []
    seen: set[datetime] = set()
    previous: datetime | None = None
    with Path(path).open("r", encoding="utf-8-sig", newline="") as stream:
        sample = stream.read(4096)
        stream.seek(0)
        try:
            dialect = csv.Sniffer().sniff(sample, delimiters=",;\\t")
        except csv.Error:
            dialect = csv.excel
        reader = csv.DictReader(stream, dialect=dialect)
        if not reader.fieldnames:
            raise ValueError("MT5 CSV has no header row")
        headers = {_normalise_header(name) for name in reader.fieldnames if name}
        has_datetime = "datetime" in headers or "timestamp" in headers
        has_date_time = "date" in headers and "time" in headers
        required_prices = {"open", "high", "low", "close"}
        if not (has_datetime or has_date_time) or not required_prices.issubset(headers):
            raise ValueError("MT5 CSV must contain Date+Time (or DateTime) and Open/High/Low/Close columns")

        offset = timedelta(minutes=server_utc_offset_minutes)
        for line_number, raw_row in enumerate(reader, start=2):
            row = {_normalise_header(key): value for key, value in raw_row.items() if key}
            try:
                stamp = _parse_datetime(row, line_number)
                if stamp.tzinfo is None or stamp.utcoffset() is None:
                    stamp = stamp.replace(tzinfo=timezone(offset)).astimezone(timezone.utc)
                prices = {key: float(row[key]) for key in ("open", "high", "low", "close")}
            except (KeyError, TypeError, ValueError, OverflowError) as exc:
                raise ValueError(f"Invalid MT5 CSV row {line_number}") from exc

            if stamp in seen:
                raise ValueError(f"Duplicate candle timestamp at row {line_number}")
            if previous is not None and stamp <= previous:
                raise ValueError(f"Unsorted candle timestamp at row {line_number}")
            if any(not math.isfinite(value) or value <= 0 for value in prices.values()):
                raise ValueError(f"Invalid OHLC price at row {line_number}")
            opening, high, low, close = (prices[key] for key in ("open", "high", "low", "close"))
            if high < max(opening, close, low) or low > min(opening, close, high):
                raise ValueError(f"Inconsistent OHLC values at row {line_number}")

            rows.append({
                "time": stamp.isoformat().replace("+00:00", "Z"),
                "open": opening, "high": high, "low": low, "close": close,
            })
            seen.add(stamp)
            previous = stamp
    return rows


def load_mt5_timeframes(
    directory: str | Path = "mt5-history",
    *,
    server_utc_offset_minutes: int,
) -> dict:
    """Load all required broker-exported timeframes with minimum-history checks."""
    root = Path(directory)
    result = {}
    for timeframe, filename in TIMEFRAMES.items():
        path = root / filename
        if not path.is_file():
            raise FileNotFoundError(f"Missing MT5 {timeframe} history file: {path}")
        candles = load_mt5_csv(path, server_utc_offset_minutes=server_utc_offset_minutes)
        if len(candles) < MINIMUMS[timeframe]:
            raise ValueError(
                f"Insufficient MT5 {timeframe} history: {len(candles)} < {MINIMUMS[timeframe]}"
            )
        result[timeframe] = candles
    return result

"""BiQuote 1-minute OHLC backfill adapter.

The documented OHLC endpoint exposes a rolling M1 window (up to 300 bars),
not an unlimited archive. This adapter requests only the exact gap and fails
closed unless every requested minute is returned as a closed, valid bar.
"""
from __future__ import annotations

import json
import math
from datetime import datetime, timezone
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from typing import Any

BASE_URL = "https://biquote.io"
MAX_M1_WINDOW_BARS = 300


def _utc_minute(value: Any, field: str) -> datetime:
    if not isinstance(value, str):
        raise ValueError(f"{field} must be ISO-8601 text")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"{field} must be ISO-8601 text") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError(f"{field} must include a timezone")
    result = parsed.astimezone(timezone.utc)
    if result.second or result.microsecond:
        raise ValueError(f"{field} must be aligned to a UTC minute")
    return result


def _price(value: Any, field: str) -> float:
    if isinstance(value, bool):
        raise ValueError(f"{field} must be positive and finite")
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError(f"{field} must be positive and finite") from exc
    if not math.isfinite(result) or result <= 0:
        raise ValueError(f"{field} must be positive and finite")
    return result


def parse_biquote_ohlc_backfill(payload: Any, *, gap_from_utc: str,
                                gap_to_utc: str, symbol: str = "XAUUSD") -> list[dict]:
    if not isinstance(payload, dict):
        raise ValueError("BiQuote OHLC response must be an object")
    expected_symbol = symbol.strip().upper() if isinstance(symbol, str) else ""
    if not expected_symbol or payload.get("symbol") != expected_symbol:
        raise ValueError("BiQuote OHLC response symbol mismatch")
    if payload.get("interval") != "1m":
        raise ValueError("Only 1-minute OHLC backfill is accepted")

    start = _utc_minute(gap_from_utc, "gap_from_utc")
    end = _utc_minute(gap_to_utc, "gap_to_utc")
    if start >= end:
        raise ValueError("Backfill interval must be positive")
    expected_count = int((end - start).total_seconds() // 60)
    if expected_count > MAX_M1_WINDOW_BARS:
        raise ValueError("Requested gap exceeds BiQuote's documented rolling M1 window")

    bars = payload.get("bars")
    if not isinstance(bars, list):
        raise ValueError("BiQuote OHLC response bars must be a list")

    by_minute = {}
    for bar in bars:
        if not isinstance(bar, dict):
            raise ValueError("BiQuote OHLC bar must be an object")
        stamp = _utc_minute(bar.get("openTime"), "openTime")
        if stamp < start or stamp >= end:
            continue
        if bar.get("isOpen") is not False:
            raise ValueError("An open or ambiguously marked candle cannot fill a historical gap")
        if stamp in by_minute:
            raise ValueError("Duplicate OHLC minute returned by provider")
        opening = _price(bar.get("open"), "open")
        high = _price(bar.get("high"), "high")
        low = _price(bar.get("low"), "low")
        close = _price(bar.get("close"), "close")
        if high < max(opening, close, low) or low > min(opening, close, high):
            raise ValueError("BiQuote OHLC values are inconsistent")
        by_minute[stamp] = {
            "symbol": expected_symbol,
            "open_time_utc": stamp.isoformat().replace("+00:00", "Z"),
            "open": opening, "high": high, "low": low, "close": close,
        }

    expected_times = [
        start + __import__("datetime").timedelta(minutes=index)
        for index in range(expected_count)
    ]
    missing = [stamp.isoformat() for stamp in expected_times if stamp not in by_minute]
    if missing:
        raise ValueError(f"BiQuote OHLC backfill is incomplete; missing {len(missing)} minute(s)")
    return [by_minute[stamp] for stamp in expected_times]


def fetch_biquote_ohlc_backfill(*, gap_from_utc: str, gap_to_utc: str,
                                symbol: str = "XAUUSD", timeout: int = 20) -> list[dict]:
    """Fetch exact 1m gap from the documented public OHLC endpoint."""
    start = _utc_minute(gap_from_utc, "gap_from_utc")
    end = _utc_minute(gap_to_utc, "gap_to_utc")
    if start >= end:
        raise ValueError("Backfill interval must be positive")
    expected_count = int((end - start).total_seconds() // 60)
    if expected_count > MAX_M1_WINDOW_BARS:
        raise ValueError("Requested gap exceeds BiQuote's documented rolling M1 window")
    if type(timeout) is not int or not 1 <= timeout <= 60:
        raise ValueError("timeout must be between 1 and 60 seconds")
    if not isinstance(symbol, str) or not symbol.strip():
        raise ValueError("symbol is required")
    params = urlencode({
        "interval": "1m",
        "from": start.isoformat().replace("+00:00", "Z"),
        "to": end.isoformat().replace("+00:00", "Z"),
        "limit": MAX_M1_WINDOW_BARS,
    })
    url = f"{BASE_URL}/api/{symbol.strip().upper()}/ohlc?{params}"
    request = Request(url, headers={"User-Agent": "GOLD-AI-ELITE"})
    with urlopen(request, timeout=timeout) as response:
        status = getattr(response, "status", 200)
        if status != 200:
            raise RuntimeError(f"BiQuote OHLC request failed with HTTP {status}")
        payload = json.loads(response.read().decode("utf-8"))
    return parse_biquote_ohlc_backfill(
        payload, gap_from_utc=start.isoformat(), gap_to_utc=end.isoformat(),
        symbol=symbol,
    )

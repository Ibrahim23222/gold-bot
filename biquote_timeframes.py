"""Strict closed-candle multi-timeframe OHLC loader for SMC/ICT."""
from __future__ import annotations

import json
import math
from datetime import datetime, timezone
from urllib.parse import urlencode
from urllib.request import Request, urlopen

BASE_URL = "https://biquote.io"
# BiQuote documents up to 500 rolling daily bars and 168 H1 / 192 M15 / 288 M5.
TIMEFRAMES = {
    "D1": ("1d", 500),
    "H1": ("1h", 168),
    "M15": ("15m", 192),
    "M5": ("5m", 288),
}
INTERVAL_MINUTES = {"1m": 1, "5m": 5, "15m": 15, "1h": 60, "1d": 1440}


def _utc(value):
    if not isinstance(value, str):
        raise ValueError("OHLC openTime must be ISO-8601 text")
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("OHLC openTime must include timezone")
    return parsed.astimezone(timezone.utc)


def _number(value, field):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{field} must be a JSON number")
    result = float(value)
    if not math.isfinite(result) or result <= 0:
        raise ValueError(f"{field} must be positive and finite")
    return result


def parse_closed_timeframe(payload, *, symbol="XAUUSD", interval, minimum):
    if interval not in INTERVAL_MINUTES:
        raise ValueError("Unsupported OHLC interval")
    if type(minimum) is not int or minimum < 1:
        raise ValueError("Invalid minimum candle count")
    if not isinstance(payload, dict) or payload.get("symbol") != symbol or payload.get("interval") != interval:
        raise ValueError("BiQuote OHLC response symbol or interval mismatch")
    bars = payload.get("bars")
    if not isinstance(bars, list):
        raise ValueError("BiQuote OHLC bars must be a list")
    parsed = []
    seen = set()
    for bar in bars:
        if not isinstance(bar, dict):
            raise ValueError("OHLC bar must be an object")
        if bar.get("isOpen") is not False:
            continue
        stamp = _utc(bar.get("openTime"))
        interval_minutes = INTERVAL_MINUTES[interval]
        aligned = (
            stamp.second == 0 and stamp.microsecond == 0
            and stamp.minute % interval_minutes == 0
        )
        if interval == "1d":
            aligned = aligned and stamp.hour == 0 and stamp.minute == 0
        elif interval == "1h":
            aligned = aligned and stamp.minute == 0
        if not aligned:
            raise ValueError("OHLC candle timestamp is not aligned to its interval")
        if stamp in seen:
            raise ValueError("Duplicate OHLC candle timestamp")
        seen.add(stamp)
        opening = _number(bar.get("open"), "open")
        high = _number(bar.get("high"), "high")
        low = _number(bar.get("low"), "low")
        close = _number(bar.get("close"), "close")
        if high < max(opening, close, low) or low > min(opening, close, high):
            raise ValueError("Inconsistent OHLC candle")
        parsed.append({
            "time": stamp.isoformat().replace("+00:00", "Z"),
            "is_closed": True,
            "open": opening, "high": high, "low": low, "close": close,
        })
    parsed.sort(key=lambda item: item["time"])
    if len(parsed) < minimum:
        raise ValueError(f"Insufficient closed {interval} candles: {len(parsed)} < {minimum}")
    return parsed


def fetch_timeframe(interval, limit, *, symbol="XAUUSD", timeout=15):
    if interval not in INTERVAL_MINUTES:
        raise ValueError("Unsupported SMC/ICT timeframe")
    max_limit = 500 if interval == "1d" else 300
    if type(limit) is not int or not 20 <= limit <= max_limit:
        raise ValueError("Invalid OHLC limit")
    params = urlencode({"interval": interval, "limit": limit})
    request = Request(
        f"{BASE_URL}/api/{symbol}/ohlc?{params}",
        headers={"User-Agent": "GOLD-AI-ELITE"},
    )
    with urlopen(request, timeout=timeout) as response:
        if getattr(response, "status", 200) != 200:
            raise RuntimeError("BiQuote timeframe request failed")
        payload = json.loads(response.read().decode("utf-8"))
    minimum = {"1m": 200, "5m": 10, "15m": 10, "1h": 20, "1d": 20}[interval]
    return parse_closed_timeframe(payload, symbol=symbol, interval=interval, minimum=minimum)


def fetch_smc_ict_timeframes(*, symbol="XAUUSD", timeout=15):
    """Fetch D1, H1, M15 and M5 as independent provider-built closed candles."""
    result = {}
    for name, (interval, limit) in TIMEFRAMES.items():
        result[name] = fetch_timeframe(interval, limit, symbol=symbol, timeout=timeout)
    return result


def fetch_backtest_timeframes(*, symbol="XAUUSD", timeout=20):
    """Fetch the maximum documented rolling windows for a short historical replay."""
    result = {"M1": fetch_timeframe("1m", 300, symbol=symbol, timeout=timeout)}
    result.update(fetch_smc_ict_timeframes(symbol=symbol, timeout=timeout))
    return result

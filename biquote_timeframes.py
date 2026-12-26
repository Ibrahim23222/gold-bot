"""Strict closed-candle multi-timeframe OHLC loader for SMC/ICT."""
from __future__ import annotations

import json
import math
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode
from urllib.request import Request, urlopen

BASE_URL = "https://biquote.io"
TIMEFRAMES = {"H1": ("1h", 168), "M15": ("15m", 192), "M5": ("5m", 288)}
INTERVAL_MINUTES = {"1m": 1, "5m": 5, "15m": 15, "1h": 60}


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
        if (stamp.second != 0 or stamp.microsecond != 0
                or stamp.minute % interval_minutes != 0):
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
            "open": opening, "high": high, "low": low, "close": close,
        })
    parsed.sort(key=lambda item: item["time"])
    if len(parsed) < minimum:
        raise ValueError(f"Insufficient closed {interval} candles: {len(parsed)} < {minimum}")
    return parsed


def fetch_timeframe(interval, limit, *, symbol="XAUUSD", timeout=15):
    if interval not in {"1m", "5m", "15m", "1h"}:
        raise ValueError("Unsupported SMC/ICT timeframe")
    if type(limit) is not int or not 20 <= limit <= 300:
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
    minimum = {"1m": 200, "5m": 10, "15m": 10, "1h": 20}[interval]
    return parse_closed_timeframe(payload, symbol=symbol, interval=interval, minimum=minimum)


def _is_market_session_gap(previous, current, delta):
    # Permit the normal Friday close and evening holiday closures
    # (for example, Good Friday), while rejecting weekday data outages.
    if (
        delta > timedelta(hours=2)
        and previous.weekday() in (3, 4)
        and previous.hour >= 18
        and current.weekday() in (5, 6, 0)
    ):
        return True
    if delta <= timedelta(hours=2):
        cursor = previous.replace(minute=0, second=0, microsecond=0)
        while cursor <= current:
            if cursor.hour in (21, 22):
                return True
            cursor += timedelta(hours=1)
    return False


def validate_smc_ict_timeframes(timeframes, *, now=None):
    """Reject stale, misaligned, out-of-order or unexpectedly gapped MTF data."""
    if not isinstance(timeframes, dict) or set(timeframes) != {"H1", "M15", "M5"}:
        raise ValueError("SMC/ICT requires H1, M15 and M5 datasets")
    now_utc = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    latest_close = {}
    for name, (interval, _) in TIMEFRAMES.items():
        bars = timeframes.get(name)
        if not isinstance(bars, list) or not bars:
            raise ValueError(f"Missing {name} candles")
        minutes = INTERVAL_MINUTES[interval]
        stamps = [_utc(bar.get("time")) for bar in bars]
        if stamps != sorted(stamps) or len(stamps) != len(set(stamps)):
            raise ValueError(f"{name} candle timestamps are not strictly increasing")
        for stamp in stamps:
            if stamp.second or stamp.microsecond or stamp.minute % minutes:
                raise ValueError(f"{name} candle timestamp is not interval-aligned")
        for previous, current in zip(stamps, stamps[1:]):
            delta = current - previous
            if delta < timedelta(minutes=minutes):
                raise ValueError(f"{name} candles overlap")
            if delta > timedelta(minutes=minutes) and not _is_market_session_gap(previous, current, delta):
                raise ValueError(f"Unexpected {name} candle gap: {delta}")
        close_time = stamps[-1] + timedelta(minutes=minutes)
        age = now_utc - close_time
        if age < timedelta(seconds=-30):
            raise ValueError(f"{name} latest candle closes in the future")
        if age > timedelta(minutes=minutes + 2):
            raise ValueError(f"Stale {name} candles: latest close age {age}")
        latest_close[name] = close_time

    if not (latest_close["H1"] <= latest_close["M15"] <= latest_close["M5"]):
        raise ValueError("H1/M15/M5 latest closed candles are not chronologically aligned")
    if latest_close["M15"] - latest_close["H1"] > timedelta(minutes=60):
        raise ValueError("M15 data is too far ahead of H1 data")
    if latest_close["M5"] - latest_close["M15"] > timedelta(minutes=15):
        raise ValueError("M5 data is too far ahead of M15 data")
    return True


def fetch_smc_ict_timeframes(*, symbol="XAUUSD", timeout=15):
    """Fetch and validate synchronized provider-built closed-candle timeframes."""
    result = {}
    for name, (interval, limit) in TIMEFRAMES.items():
        result[name] = fetch_timeframe(interval, limit, symbol=symbol, timeout=timeout)
    validate_smc_ict_timeframes(result)
    return result


def fetch_backtest_timeframes(*, symbol="XAUUSD", timeout=20):
    """Fetch the maximum documented rolling windows for a short historical replay."""
    result = {"M1": fetch_timeframe("1m", 300, symbol=symbol, timeout=timeout)}
    result.update(fetch_smc_ict_timeframes(symbol=symbol, timeout=timeout))
    return result

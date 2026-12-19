"""Strict BiQuote XAUUSD live-market and quote-freshness gate.

This is an observation gate only. It does not infer the weekly trading
calendar and cannot certify historical candle coverage.
"""
from __future__ import annotations

import json
import math
from datetime import datetime, timezone
from urllib.request import Request, urlopen


BASE_URL = "https://biquote.io"


class MarketStatusError(ValueError):
    """Raised when BiQuote live-status data is malformed or inconsistent."""


def _finite_positive(payload, key):
    value = payload.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise MarketStatusError(f"{key} must be numeric")
    value = float(value)
    if not math.isfinite(value) or value <= 0:
        raise MarketStatusError(f"{key} must be positive and finite")
    return value


def _utc_timestamp(value):
    if not isinstance(value, str):
        raise MarketStatusError("timestamp must be ISO-8601 text")
    try:
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise MarketStatusError("timestamp is invalid") from exc
    if stamp.tzinfo is None or stamp.utcoffset() is None:
        raise MarketStatusError("timestamp must include a timezone")
    return stamp.astimezone(timezone.utc)


def validate_market_status(
    payload,
    *,
    now_utc=None,
    max_quote_age_seconds=120,
    future_tolerance_seconds=5,
    age_tolerance_seconds=15,
):
    """Return a fail-closed status snapshot from BiQuote's documented tick."""
    if not isinstance(payload, dict) or payload.get("symbol") != "XAUUSD":
        raise MarketStatusError("BiQuote response symbol must be XAUUSD")
    if payload.get("marketState") not in {"open", "closed"}:
        raise MarketStatusError("marketState must be open or closed")
    if not isinstance(payload.get("stale"), bool):
        raise MarketStatusError("stale must be boolean")

    age = payload.get("quoteAgeSeconds")
    if isinstance(age, bool) or not isinstance(age, (int, float)):
        raise MarketStatusError("quoteAgeSeconds must be numeric")
    age = float(age)
    if not math.isfinite(age) or age < 0:
        raise MarketStatusError("quoteAgeSeconds must be non-negative and finite")

    bid = _finite_positive(payload, "bid")
    ask = _finite_positive(payload, "ask")
    mid = _finite_positive(payload, "mid")
    if ask < bid or not bid <= mid <= ask:
        raise MarketStatusError("bid, mid and ask are inconsistent")

    stamp = _utc_timestamp(payload.get("timestamp"))
    now = now_utc or datetime.now(timezone.utc)
    if now.tzinfo is None or now.utcoffset() is None:
        raise MarketStatusError("now_utc must be timezone-aware")
    now = now.astimezone(timezone.utc)
    observed_age = (now - stamp).total_seconds()
    if observed_age < -future_tolerance_seconds:
        raise MarketStatusError("quote timestamp is in the future")
    if abs(max(0.0, observed_age) - age) > age_tolerance_seconds:
        raise MarketStatusError("quoteAgeSeconds does not match timestamp age")

    state = payload["marketState"]
    if state == "closed":
        eligible = False
        reason = "MARKET_CLOSED"
    elif payload["stale"] or age > max_quote_age_seconds:
        eligible = False
        reason = "STALE_QUOTE"
    else:
        eligible = True
        reason = "LIVE_QUOTE"

    return {
        "symbol": "XAUUSD",
        "market_state": state,
        "analysis_eligible": eligible,
        "reason": reason,
        "bid": bid,
        "ask": ask,
        "mid": mid,
        "spread": ask - bid,
        "timestamp_utc": stamp.isoformat().replace("+00:00", "Z"),
        "quote_age_seconds": age,
        "source": payload.get("source"),
        "provider": "BiQuote",
        "calendar_verified": False,
    }


def fetch_market_status(*, timeout=10, now_utc=None, max_quote_age_seconds=120):
    """Fetch one public BiQuote tick and validate its market/freshness state."""
    if type(timeout) is not int or not 1 <= timeout <= 30:
        raise ValueError("timeout must be an integer from 1 to 30 seconds")
    request = Request(
        f"{BASE_URL}/api/XAUUSD",
        headers={"Accept": "application/json", "User-Agent": "GOLD-AI-ELITE"},
    )
    with urlopen(request, timeout=timeout) as response:
        if getattr(response, "status", 200) != 200:
            raise RuntimeError("BiQuote market-status request failed")
        payload = json.loads(response.read().decode("utf-8"))
    return validate_market_status(
        payload, now_utc=now_utc,
        max_quote_age_seconds=max_quote_age_seconds,
    )

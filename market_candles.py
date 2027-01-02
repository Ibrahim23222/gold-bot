"""UTC minute-candle builder used by the development bot's live tick path.

It never fills missing minutes with synthetic candles. The development bot
keeps new-entry analysis paused when a gap is reported; this code is not
deployed to the production FadeHost process.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import math
from typing import Any, Dict, Optional


class InvalidTick(ValueError):
    """Raised when a market tick is malformed or unsafe to aggregate."""


def _parse_timestamp(value: Any) -> datetime:
    if isinstance(value, datetime):
        stamp = value
    elif isinstance(value, str):
        try:
            stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError as exc:
            raise InvalidTick("tick timestamp must be ISO-8601") from exc
    else:
        raise InvalidTick("tick timestamp is required")
    if stamp.tzinfo is None or stamp.utcoffset() is None:
        raise InvalidTick("tick timestamp must include a timezone")
    return stamp.astimezone(timezone.utc)


def _minute_start(stamp: datetime) -> datetime:
    return stamp.replace(second=0, microsecond=0)


def _positive_finite(value: Any, field: str) -> float:
    if isinstance(value, bool):
        raise InvalidTick(f"{field} must be a positive finite number")
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise InvalidTick(f"{field} must be a positive finite number") from exc
    if not math.isfinite(number) or number <= 0:
        raise InvalidTick(f"{field} must be a positive finite number")
    return number


class MinuteCandleBuilder:
    """Build completed UTC one-minute OHLC candles from ordered ticks."""

    def __init__(self, symbol: str = "XAUUSD") -> None:
        if not isinstance(symbol, str) or not symbol.strip():
            raise ValueError("symbol is required")
        self.symbol = symbol.strip().upper()
        self._current: Optional[Dict[str, Any]] = None
        self._last_tick_at: Optional[datetime] = None

    @property
    def current_candle(self) -> Optional[Dict[str, Any]]:
        return dict(self._current) if self._current is not None else None

    @property
    def last_tick_at(self) -> Optional[datetime]:
        return self._last_tick_at

    def ingest(self, tick: Dict[str, Any]) -> Dict[str, Any]:
        if not isinstance(tick, dict):
            raise InvalidTick("tick must be an object")
        symbol = tick.get("symbol")
        if not isinstance(symbol, str) or symbol.upper() != self.symbol:
            raise InvalidTick("tick symbol does not match configured symbol")
        # Provider source time is mandatory. Never substitute local receive time:
        # doing so can silently hide stale ticks or market-feed gaps.
        stamp = _parse_timestamp(tick.get("timestamp"))
        bid = _positive_finite(tick.get("bid"), "bid")
        ask = _positive_finite(tick.get("ask"), "ask")
        mid = _positive_finite(tick.get("mid"), "mid")
        if bid > ask:
            raise InvalidTick("bid cannot exceed ask")
        if not (bid <= mid <= ask):
            raise InvalidTick("mid must be between bid and ask")

        if self._last_tick_at is not None and stamp < self._last_tick_at:
            return {"status": "out_of_order", "completed_candle": None,
                    "missing_minutes": 0, "candle": self.current_candle}

        minute = _minute_start(stamp)
        if self._current is None:
            self._current = self._new_candle(minute, mid, bid, ask, self.symbol)
            self._last_tick_at = stamp
            return {"status": "started", "completed_candle": None,
                    "missing_minutes": 0, "candle": self.current_candle}

        current_minute = datetime.fromisoformat(
            self._current["open_time_utc"].replace("Z", "+00:00")
        )
        if minute < current_minute:
            return {"status": "out_of_order", "completed_candle": None,
                    "missing_minutes": 0, "candle": self.current_candle}

        self._last_tick_at = stamp
        if minute == current_minute:
            self._update_candle(mid, bid, ask)
            return {"status": "updated", "completed_candle": None,
                    "missing_minutes": 0, "candle": self.current_candle}

        elapsed_minutes = int((minute - current_minute).total_seconds() // 60)
        completed = dict(self._current)
        missing = max(0, elapsed_minutes - 1)
        self._current = self._new_candle(minute, mid, bid, ask, self.symbol)
        return {"status": "closed", "completed_candle": completed,
                "missing_minutes": missing,
                # The missing interval is [first missing minute, next observed minute).
                "gap_from_utc": ((current_minute + timedelta(minutes=1)).isoformat()
                                 if missing else None),
                "gap_to_utc": (minute.isoformat() if missing else None),
                "candle": self.current_candle}

    def flush(self) -> Optional[Dict[str, Any]]:
        """Return the in-progress candle and clear it; safe to call repeatedly."""
        if self._current is None:
            return None
        completed = dict(self._current)
        self._current = None
        self._last_tick_at = None
        return completed

    @staticmethod
    def _new_candle(minute: datetime, mid: float, bid: float, ask: float, symbol: str) -> Dict[str, Any]:
        return {
            "symbol": symbol,
            "open_time_utc": minute.isoformat().replace("+00:00", "Z"),
            "open": mid, "high": mid, "low": mid, "close": mid,
            "tick_count": 1, "last_bid": bid, "last_ask": ask,
        }

    def _update_candle(self, mid: float, bid: float, ask: float) -> None:
        self._current["high"] = max(self._current["high"], mid)
        self._current["low"] = min(self._current["low"], mid)
        self._current["close"] = mid
        self._current["tick_count"] += 1
        self._current["last_bid"] = bid
        self._current["last_ask"] = ask

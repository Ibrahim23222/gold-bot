"""Fail-closed live market continuity guard and candidate backfill validator.

The development bot uses this guard to pause new-entry analysis on unresolved
feed gaps. This module performs no network access or provenance verification
and never creates synthetic candles; automatic backfill remains disabled.
"""
from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone
from typing import Any


def _minute(value: Any, field: str) -> datetime:
    if not isinstance(value, str):
        raise ValueError(f"{field} must be ISO-8601 text")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"{field} must be ISO-8601 text") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError(f"{field} must include a timezone")
    utc = parsed.astimezone(timezone.utc)
    if utc.second or utc.microsecond:
        raise ValueError(f"{field} must be aligned to a UTC minute")
    return utc


def is_expected_market_session_gap(gap_from_utc: Any, gap_to_utc: Any) -> bool:
    """Identify the scheduled daily/weekly closures used by MTF validation."""
    start = _minute(gap_from_utc, "gap_from_utc")
    end = _minute(gap_to_utc, "gap_to_utc")
    if start >= end:
        raise ValueError("market gap interval must be positive")

    previous = start - timedelta(minutes=1)
    delta = end - previous
    if (
        delta > timedelta(hours=2)
        and previous.weekday() in (3, 4)
        and previous.hour >= 18
        and end.weekday() in (5, 6, 0)
    ):
        return True
    if delta <= timedelta(hours=2):
        cursor = previous.replace(minute=0, second=0, microsecond=0)
        while cursor <= end:
            if cursor.hour in (21, 22):
                return True
            cursor += timedelta(hours=1)
    return False


def _price(value: Any, field: str) -> float:
    if isinstance(value, bool):
        raise ValueError(f"{field} must be positive and finite")
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError(f"{field} must be positive and finite") from exc
    if not math.isfinite(number) or number <= 0:
        raise ValueError(f"{field} must be positive and finite")
    return number


class MarketGapGuard:
    """Tracks one unresolved gap and validates backfill shape, not provenance."""

    def __init__(self, symbol: str = "XAUUSD") -> None:
        if not isinstance(symbol, str) or not symbol.strip():
            raise ValueError("symbol is required")
        self.symbol = symbol.strip().upper()
        self._gap_from: datetime | None = None
        self._gap_to: datetime | None = None

    @property
    def paused(self) -> bool:
        return self._gap_from is not None

    @property
    def pending_gap(self) -> dict | None:
        if not self.paused:
            return None
        return {
            "gap_from_utc": self._gap_from.isoformat(),
            "gap_to_utc": self._gap_to.isoformat(),
        }

    def reset_after_discarding_history(self) -> None:
        """Clear a pending gap only after the caller discards all pre-gap candles."""
        self._gap_from = None
        self._gap_to = None

    def observe(self, candle_result: dict) -> dict:
        if not isinstance(candle_result, dict):
            raise ValueError("candle_result must be a dictionary")
        missing = candle_result.get("missing_minutes", 0)
        if isinstance(missing, bool) or not isinstance(missing, int) or missing < 0:
            raise ValueError("missing_minutes must be a non-negative integer")
        if missing == 0:
            return {"paused": self.paused, "gap_detected": False}
        start = _minute(candle_result.get("gap_from_utc"), "gap_from_utc")
        end = _minute(candle_result.get("gap_to_utc"), "gap_to_utc")
        expected = int((end - start).total_seconds() // 60)
        if start >= end or expected != missing:
            raise ValueError("Gap boundaries do not match missing_minutes")
        if self.paused:
            pending = self.pending_gap
            if start == self._gap_from and end == self._gap_to:
                return {
                    "paused": True,
                    "gap_detected": False,
                    "already_pending": True,
                    "additional_gap": False,
                    "pending_gap": pending,
                }
            # Preserve the first unresolved interval. Record later gaps as
            # diagnostics only so another disconnect cannot clear or replace
            # the original pause state.
            return {
                "paused": True,
                "gap_detected": False,
                "additional_gap": True,
                "additional_gap_from_utc": start.isoformat(),
                "additional_gap_to_utc": end.isoformat(),
                "pending_gap": pending,
            }
        self._gap_from, self._gap_to = start, end
        return {"paused": True, "gap_detected": True, "pending_gap": self.pending_gap}

    def validate_backfill(self, candles: list[dict]) -> dict:
        if not self.paused:
            raise RuntimeError("No pending gap requires backfill")
        if not isinstance(candles, list):
            raise ValueError("backfill candles must be a list")
        expected_count = int((self._gap_to - self._gap_from).total_seconds() // 60)
        if len(candles) != expected_count:
            raise ValueError("Backfill must contain exactly one real candle per missing minute")

        normalized = []
        expected_time = self._gap_from
        for candle in candles:
            if (not isinstance(candle, dict) or not isinstance(candle.get("symbol", self.symbol), str)
                    or candle.get("symbol", self.symbol).upper() != self.symbol):
                raise ValueError("Backfill candle symbol is invalid")
            stamp = _minute(candle.get("open_time_utc"), "open_time_utc")
            if stamp != expected_time:
                raise ValueError("Backfill candles must be contiguous, ordered, and gap-aligned")
            opening = _price(candle.get("open"), "open")
            high = _price(candle.get("high"), "high")
            low = _price(candle.get("low"), "low")
            close = _price(candle.get("close"), "close")
            if high < max(opening, close, low) or low > min(opening, close, high):
                raise ValueError("Backfill OHLC values are inconsistent")
            normalized.append({
                "symbol": self.symbol,
                "open_time_utc": stamp.isoformat().replace("+00:00", "Z"),
                "open": opening, "high": high, "low": low, "close": close,
                "source": "BACKFILL_CANDIDATE",
            })
            expected_time += timedelta(minutes=1)

        return {
            "status": "STRUCTURALLY_VALIDATED_READ_ONLY",
            "gap_from_utc": self._gap_from.isoformat(),
            "gap_to_utc": self._gap_to.isoformat(),
            "candles": normalized,
            "resume_allowed": False,
        }

    def acknowledge_inserted_backfill(self, validated_backfill: dict) -> bool:
        """Clear pause only after caller independently verifies and inserts history."""
        if not self.paused:
            return False
        if not isinstance(validated_backfill, dict):
            raise ValueError("validated_backfill must be a dictionary")
        if validated_backfill.get("status") != "STRUCTURALLY_VALIDATED_READ_ONLY":
            raise ValueError("Backfill structure has not passed validation")
        if validated_backfill.get("gap_from_utc") != self._gap_from.isoformat():
            raise ValueError("Backfill start does not match pending gap")
        if validated_backfill.get("gap_to_utc") != self._gap_to.isoformat():
            raise ValueError("Backfill end does not match pending gap")
        candles = validated_backfill.get("candles")
        # Re-validate the exact data before allowing the caller to resume.
        checked = self.validate_backfill(candles)
        if checked["candles"] != candles:
            raise ValueError("Backfill changed after validation")
        self._gap_from = None
        self._gap_to = None
        return True

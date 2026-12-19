"""Session-calendar-aware candle coverage validation for XAUUSD.

No broker hours are hard-coded. A caller must supply a provider-verified UTC
calendar and explicit evidence that the provider emits a candle for every
scheduled interval. BiQuote does not guarantee this: quiet intervals can have
no candle, so this module must not certify BiQuote candle completeness.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone


class CoverageError(ValueError):
    pass


@dataclass(frozen=True)
class WeeklySession:
    open_weekday: int
    open_minute_utc: int
    close_weekday: int
    close_minute_utc: int

    def __post_init__(self):
        if not (0 <= self.open_weekday <= 6 and 0 <= self.close_weekday <= 6):
            raise CoverageError("weekday must be between 0 and 6")
        if not (0 <= self.open_minute_utc < 1440 and 0 <= self.close_minute_utc < 1440):
            raise CoverageError("session minute must be within a UTC day")
        if self.open_weekday * 1440 + self.open_minute_utc == self.close_weekday * 1440 + self.close_minute_utc:
            raise CoverageError("session cannot have zero duration")


@dataclass(frozen=True)
class UtcWindow:
    weekday: int
    start_minute_utc: int
    end_minute_utc: int

    def __post_init__(self):
        if not 0 <= self.weekday <= 6:
            raise CoverageError("weekday must be between 0 and 6")
        if not (0 <= self.start_minute_utc < self.end_minute_utc <= 1440):
            raise CoverageError("maintenance window must be within one UTC day")


@dataclass(frozen=True)
class SessionCalendar:
    """Explicit weekly open sessions plus daily breaks and full-day holidays."""
    sessions: tuple[WeeklySession, ...]
    maintenance: tuple[UtcWindow, ...] = ()
    holidays_utc: frozenset[date] = frozenset()
    version: str = ""
    provider_guarantees_bar_each_interval: bool = False

    def __post_init__(self):
        if not self.sessions or not self.version.strip():
            raise CoverageError("provider-verified calendar and version are required")
        if self.provider_guarantees_bar_each_interval is not True:
            raise CoverageError(
                "provider must explicitly guarantee one candle per scheduled interval"
            )

    def is_open(self, stamp: datetime) -> bool:
        if stamp.tzinfo is None or stamp.utcoffset() is None:
            raise CoverageError("calendar timestamps must be timezone-aware")
        utc = stamp.astimezone(timezone.utc)
        if utc.date() in self.holidays_utc:
            return False
        minute = utc.weekday() * 1440 + utc.hour * 60 + utc.minute
        opened = False
        for session in self.sessions:
            start = session.open_weekday * 1440 + session.open_minute_utc
            end = session.close_weekday * 1440 + session.close_minute_utc
            if end <= start:
                end += 7 * 1440
            point = minute
            if point < start:
                point += 7 * 1440
            if start <= point < end:
                opened = True
                break
        if not opened:
            return False
        for window in self.maintenance:
            if utc.weekday() == window.weekday:
                current = utc.hour * 60 + utc.minute
                if window.start_minute_utc <= current < window.end_minute_utc:
                    return False
        return True


def verify_timeframe_coverage(
    candles: list[dict],
    timeframe: str,
    calendar: SessionCalendar,
    *,
    max_expected_bars: int = 10000,
) -> dict:
    """Compare bars only when the provider guarantees emission for every interval.

    This is not suitable for BiQuote's tick-built candles, where quiet intervals
    may legitimately have no candle.
    """
    interval_minutes = {"D1": 1440, "H1": 60, "M15": 15, "M5": 5, "M1": 1}
    if timeframe not in interval_minutes:
        raise CoverageError("unsupported timeframe")
    if not isinstance(candles, list) or len(candles) < 2:
        raise CoverageError("at least two candles are required")
    stamps = []
    interval = interval_minutes[timeframe]
    for candle in candles:
        raw = candle.get("timestamp_utc", candle.get("time")) if isinstance(candle, dict) else None
        if not isinstance(raw, str):
            raise CoverageError("candle timestamp is missing")
        try:
            stamp = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError as exc:
            raise CoverageError("invalid candle timestamp") from exc
        if stamp.tzinfo is None or stamp.utcoffset() is None:
            raise CoverageError("candle timestamp must include timezone")
        stamp = stamp.astimezone(timezone.utc)
        if stamp.second or stamp.microsecond or stamp.minute % interval:
            raise CoverageError("candle timestamp is not aligned to its timeframe")
        if timeframe == "D1" and (stamp.hour != 0 or stamp.minute != 0):
            raise CoverageError("D1 candle timestamp must be UTC midnight")
        if timeframe == "H1" and stamp.minute != 0:
            raise CoverageError("H1 candle timestamp must be on the hour")
        stamps.append(stamp)
    if stamps != sorted(set(stamps)):
        raise CoverageError("candle timestamps must be unique and increasing")

    step = timedelta(minutes=interval)
    expected = []
    cursor = stamps[0]
    last = stamps[-1]
    while cursor <= last:
        if calendar.is_open(cursor):
            expected.append(cursor)
            if len(expected) > max_expected_bars:
                raise CoverageError("coverage window exceeds configured safety bound")
        cursor += step
    actual = set(stamps)
    expected_set = set(expected)
    missing = sorted(expected_set - actual)
    unexpected = sorted(actual - expected_set)
    if unexpected:
        raise CoverageError("received candles outside the configured trading sessions")
    if missing:
        return {
            "complete": False,
            "gaps_detected": True,
            "timeframe": timeframe,
            "missing_count": len(missing),
            "missing_first_utc": missing[0].isoformat().replace("+00:00", "Z"),
            "missing_last_utc": missing[-1].isoformat().replace("+00:00", "Z"),
            "calendar_version": calendar.version,
        }
    return {
        "complete": True,
        "gaps_detected": False,
        "timeframe": timeframe,
        "expected_count": len(expected),
        "observed_count": len(stamps),
        "calendar_version": calendar.version,
    }


def verify_all_timeframes(
    timeframe_candles: dict[str, list[dict]],
    calendar: SessionCalendar,
) -> dict:
    reports = {
        name: verify_timeframe_coverage(timeframe_candles[name], name, calendar)
        for name in ("D1", "H1", "M15", "M5", "M1")
    }
    complete = all(report["complete"] for report in reports.values())
    return {
        "complete": complete,
        "gaps_detected": not complete,
        "calendar_version": calendar.version,
        "timeframes": reports,
    }

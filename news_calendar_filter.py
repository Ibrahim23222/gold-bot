"""Load and apply a historical USD high-impact economic-news calendar.

The pinned research snapshot is a Forex Factory calendar export. Its times are
GMT; they are normalized to timezone-aware UTC datetimes before replay.
"""
from __future__ import annotations

import csv
from bisect import bisect_right
from datetime import datetime, timezone, timedelta
from pathlib import Path


def load_usd_high_impact_event_times(
    path: str | Path,
    *,
    start: datetime | None = None,
    end: datetime | None = None,
) -> list[datetime]:
    """Return one UTC timestamp per USD High event, preserving simultaneous releases."""
    events: list[datetime] = []
    with Path(path).open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        required = {"date", "time", "currency", "impact"}
        if not reader.fieldnames or not required.issubset(set(reader.fieldnames)):
            raise ValueError(f"Calendar CSV must contain columns: {sorted(required)}")
        for row in reader:
            if (row.get("currency") or "").strip().upper() != "USD":
                continue
            if (row.get("impact") or "").strip().casefold() != "high":
                continue
            date_text = (row.get("date") or "").strip()
            time_text = (row.get("time") or "").strip()
            if not date_text or not time_text or time_text.casefold() in {"all day", "tentative", "tba"}:
                continue
            try:
                day = datetime.strptime(date_text, "%a %b %d %Y").date()
                clock = datetime.strptime(time_text, "%H:%M").time()
            except ValueError:
                continue
            stamp = datetime.combine(day, clock, tzinfo=timezone.utc)
            if start is not None and stamp < start:
                continue
            if end is not None and stamp >= end:
                continue
            events.append(stamp)
    return sorted(events)


def is_in_news_blackout(
    decision_time: datetime,
    event_times: list[datetime],
    minutes_before: int,
) -> bool:
    """True only in [event - minutes_before, event); the release instant is excluded."""
    if minutes_before <= 0:
        raise ValueError("minutes_before must be positive")
    if not event_times:
        return False
    index = bisect_right(event_times, decision_time)
    if index >= len(event_times):
        return False
    next_event = event_times[index]
    return next_event - timedelta(minutes=minutes_before) <= decision_time < next_event

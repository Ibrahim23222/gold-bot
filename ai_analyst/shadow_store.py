"""Small in-process store for the latest private Shadow Mode diagnostic."""
from __future__ import annotations

from copy import deepcopy
from threading import RLock
from typing import Any

_lock = RLock()
_latest: dict[str, Any] | None = None


def record_shadow_event(event: dict[str, Any]) -> None:
    """Keep only the latest diagnostic; never writes to disk or publishes."""
    global _latest
    if not isinstance(event, dict):
        return
    with _lock:
        _latest = deepcopy(event)


def get_latest_shadow_event() -> dict[str, Any] | None:
    with _lock:
        return deepcopy(_latest) if _latest is not None else None

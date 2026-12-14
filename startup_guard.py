"""Fail-closed startup preflight for the legacy JSON trade state.

The development-branch bot calls this before starting signal generation.
The live FadeHost deployment has not been updated or validated with this guard.
It never creates, rewrites, or migrates the state file. Missing state is
blocked by default and can be treated as a fresh install only when an operator
explicitly opts in.
"""
from __future__ import annotations

from pathlib import Path
import stat
from typing import Any

from legacy_state_importer import inspect_state_file


class StartupStateBlocked(RuntimeError):
    """Raised when trading must not start because state is unsafe or unknown."""


def start_hold_enabled(value: str | None = None) -> bool:
    """Fail closed for any non-empty hold value except explicit '0'."""
    if value is None:
        import os
        value = os.getenv("GOLD_AI_START_HOLD", "")
    if not isinstance(value, str):
        return True
    return value.strip().lower() not in {"", "0", "false", "no", "off"}


def require_valid_startup_state(path: str | Path, *, allow_missing: bool = False) -> dict:
    if type(allow_missing) is not bool:
        raise ValueError("allow_missing must be boolean")
    source = Path(path)
    if source.parent.is_symlink():
        raise StartupStateBlocked("Trade state directory is a symbolic link; trading startup is blocked.")
    try:
        source_info = source.lstat()
    except FileNotFoundError:
        if not allow_missing:
            raise StartupStateBlocked(
                "Trade state file is missing; trading startup is blocked until an operator verifies the state location."
            )
        return {
            "active_trade": None,
            "last_signal_candle": None,
            "public_signals_sent": 0,
            "public_signals_date": None,
            "startup_mode": "EXPLICIT_EMPTY_INSTALL",
            "trading_start_allowed": True,
        }
    except OSError as exc:
        raise StartupStateBlocked("Trade state path cannot be inspected; trading startup is blocked.") from exc
    if stat.S_ISLNK(source_info.st_mode) or not stat.S_ISREG(source_info.st_mode):
        raise StartupStateBlocked("Trade state path is not a regular non-symlink file; trading startup is blocked.")
    try:
        preview = inspect_state_file(source)
    except Exception as exc:
        raise StartupStateBlocked(
            f"Trade state is malformed or inconsistent; trading startup is blocked: {type(exc).__name__}"
        ) from exc
    preview["startup_mode"] = "VALIDATED_EXISTING_STATE"
    preview["trading_start_allowed"] = True
    return preview

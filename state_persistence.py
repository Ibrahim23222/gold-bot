"""Atomic JSON state persistence primitives.

The development-branch bot uses these primitives for JSON state writes and
process-local fail-closed behavior. This does not make Telegram delivery and
state persistence one transaction; ambiguous sends still require reconciliation.
Callers must treat every PersistenceError as a stop condition.
"""
import json
import os
import tempfile
from pathlib import Path
from typing import Any


class PersistenceError(RuntimeError):
    """Raised when state cannot be durably replaced."""


def atomic_write_json(path: str, state: Any) -> None:
    """Atomically replace *path* with JSON, or raise without hiding failure.

    The temporary file is created in the destination directory so os.replace
    stays on one filesystem. The file is flushed and fsynced before replace.
    The parent directory is fsynced after replace where supported.
    """
    destination = Path(path)
    parent = destination.parent
    temporary_path = None

    try:
        parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(
            state, ensure_ascii=False, indent=2, allow_nan=False
        )
        fd, temporary_path = tempfile.mkstemp(
            prefix=f".{destination.name}.",
            suffix=".tmp",
            dir=str(parent),
        )
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())

        os.replace(temporary_path, destination)
        temporary_path = None

        # Directory fsync makes the rename durable on filesystems that support it.
        flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
        directory_fd = os.open(str(parent), flags)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)

    except Exception as exc:
        raise PersistenceError(
            f"Could not durably persist state to {destination}"
        ) from exc
    finally:
        if temporary_path is not None:
            try:
                os.unlink(temporary_path)
            except FileNotFoundError:
                pass
            except OSError:
                # Preserve the original persistence exception.
                pass



class TradingPersistenceGuard:
    """One-way process-local circuit breaker for durable state failures."""

    def __init__(self):
        self._failure = None

    @property
    def failed(self):
        return self._failure is not None

    def trip(self, error):
        if self._failure is None:
            self._failure = error

    def ensure_ready(self):
        if self._failure is not None:
            raise PersistenceError(
                "Trading halted because persistent state previously failed"
            ) from self._failure



def failure_marker_path(state_path: str) -> Path:
    return Path(str(state_path) + ".persistence_failed")


def write_failure_marker(state_path: str, reason: str) -> None:
    """Write a generic marker without persisting exception text or secrets."""
    marker = failure_marker_path(state_path)
    atomic_write_json(
        str(marker),
        {
            "status": "PERSISTENCE_FAILURE",
            "reason": "Trading halted; owner reconciliation is required",
        },
    )


def ensure_no_failure_marker(state_path: str) -> None:
    marker = failure_marker_path(state_path)
    try:
        marker.lstat()
    except FileNotFoundError:
        return
    except OSError as exc:
        raise PersistenceError(
            "Startup blocked: persistence failure marker cannot be inspected; "
            "owner reconciliation is required"
        ) from exc
    # Any filesystem entry at the marker path blocks startup, including a
    # dangling symlink that Path.exists() would otherwise treat as absent.
    raise PersistenceError(
        "Startup blocked: unresolved or unsafe persistence failure marker exists; "
        "owner reconciliation and explicit marker removal required"
    )

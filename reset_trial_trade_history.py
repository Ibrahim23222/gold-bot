"""Owner-confirmed reset of GOLD AI ELITE trial trade history.

This utility is deliberately separate from bot startup. It never runs automatically.
It backs up the JSON state, failure marker (if present), and SQLite database before
clearing only trade/performance records. Payment, customer, subscription, VIP,
admin, and audit records are preserved.
"""
from __future__ import annotations

import argparse
import os
import shutil
import sqlite3
import stat
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

import admin_database
from state_persistence import atomic_write_json

CONFIRMATION = "RESET_GOLD_AI_TRIAL_TRADE_HISTORY"
DEFAULT_STATE_PATH = Path("/data/gold_ai_state.json")

# Child tables first. The SQLite database itself is never deleted.
TRADE_TABLES_DELETE_ORDER = (
    "trade_notifications",
    "trade_forward_events",
    "trade_runtime_state",
    "trade_events",
    "trade_publications",
    "performance_report_deliveries",
    "performance_reports",
    "trades",
    "bot_runtime_state",
)


def _require_regular_file(path: Path) -> bool:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
        raise RuntimeError(f"Refusing unsafe non-regular file: {path}")
    return True


def _backup_file(source: Path, destination: Path) -> bool:
    if not _require_regular_file(source):
        return False
    shutil.copy2(source, destination)
    os.chmod(destination, 0o600)
    return True


def _backup_sqlite(source_path: Path, destination_path: Path) -> bool:
    if not _require_regular_file(source_path):
        return False
    source = sqlite3.connect(str(source_path), timeout=30)
    destination = sqlite3.connect(str(destination_path))
    try:
        source.backup(destination)
        destination.commit()
    finally:
        destination.close()
        source.close()
    os.chmod(destination_path, 0o600)
    return True


def _delete_trial_rows(db_path: Path) -> dict[str, int]:
    connection = sqlite3.connect(str(db_path), timeout=30)
    connection.execute("PRAGMA foreign_keys = ON")
    removed: dict[str, int] = {}
    try:
        connection.execute("BEGIN IMMEDIATE")
        existing = {
            row[0] for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
        for table in TRADE_TABLES_DELETE_ORDER:
            if table not in existing:
                continue
            cursor = connection.execute(f'DELETE FROM "{table}"')
            removed[table] = max(cursor.rowcount, 0)

        violations = connection.execute("PRAGMA foreign_key_check").fetchall()
        if violations:
            raise RuntimeError(
                "Foreign-key validation failed after trial trade cleanup; transaction rolled back."
            )
        remaining = connection.execute(
            "SELECT COUNT(*) FROM trades"
        ).fetchone()[0] if "trades" in existing else 0
        if remaining:
            raise RuntimeError("Trade rows remain after cleanup; transaction rolled back.")
        connection.commit()
        return removed
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def reset_trial_trade_history(
    *,
    state_path: Path = DEFAULT_STATE_PATH,
    db_path: Path | None = None,
    backup_root: Path | None = None,
    confirmation: str,
) -> dict:
    """Back up current state, then clear trade-only state after explicit confirmation."""
    if confirmation != CONFIRMATION:
        raise PermissionError("Exact owner confirmation is required; nothing was changed.")

    state_path = Path(state_path)
    marker_path = Path(str(state_path) + ".persistence_failed")
    db_path = Path(db_path or admin_database.get_db_path())
    backup_root = Path(backup_root or state_path.parent / "gold_ai_trial_reset_backups")

    # Reject symlinks/non-files before copying or opening any target.
    _require_regular_file(state_path)
    _require_regular_file(marker_path)
    _require_regular_file(db_path)

    backup_root.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(backup_root, 0o700)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    backup_dir = backup_root / f"before_reset_{stamp}"
    backup_dir.mkdir(mode=0o700)

    # All backups complete before the first destructive operation.
    backed_up = {
        "state": _backup_file(state_path, backup_dir / "gold_ai_state.json.bak"),
        "failure_marker": _backup_file(
            marker_path, backup_dir / "gold_ai_state.json.persistence_failed.bak"
        ),
        "database": _backup_sqlite(db_path, backup_dir / "gold_ai_admin.sqlite3.bak"),
    }

    removed: dict[str, int] = {}
    if db_path.exists():
        removed = _delete_trial_rows(db_path)

    # Write a valid empty state (not a missing state file), then clear the
    # failure marker last. If any earlier step fails, startup remains blocked.
    atomic_write_json(str(state_path), {
        "active_trade": None,
        "last_signal_candle": None,
        "public_signals_sent": 0,
        "public_signals_date": None,
    })

    if _require_regular_file(marker_path):
        marker_path.unlink()

    return {
        "backup_directory": str(backup_dir),
        "backed_up": backed_up,
        "removed_rows": removed,
        "state_reset": True,
        "failure_marker_cleared": True,
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Back up and clear GOLD AI ELITE trial trade history only."
    )
    parser.add_argument(
        "--confirm",
        required=True,
        help=f"Type the exact confirmation phrase: {CONFIRMATION}",
    )
    args = parser.parse_args()
    result = reset_trial_trade_history(confirmation=args.confirm)
    print("Trial trade-history reset completed.")
    print(f"Backup directory: {result['backup_directory']}")
    print(f"Backup status: {result['backed_up']}")
    print(f"Removed rows by table: {result['removed_rows']}")
    print("Customer, payment, subscription, VIP, admin, and audit data were preserved.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

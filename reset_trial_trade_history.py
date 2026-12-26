"""Owner-confirmed reset of GOLD AI ELITE trial runtime state.

This utility is deliberately separate from bot startup and never runs automatically.
It backs up the JSON state, failure marker (if present), and SQLite database before
making changes. Open experimental trades are marked cancelled for maintenance;
closed trade history, trade events, and performance reports are preserved.
Customer, payment, subscription, VIP, admin, and audit records are untouched.
"""
from __future__ import annotations

import argparse
import os
import shutil
import sqlite3
import stat
from datetime import datetime, timezone
from pathlib import Path

import admin_database
from state_persistence import atomic_write_json

CONFIRMATION = "RESET_GOLD_AI_TRIAL_TRADE_HISTORY"
DEFAULT_STATE_PATH = Path("/data/gold_ai_state.json")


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


def _cancel_open_experimental_trades(db_path: Path) -> dict:
    """Cancel open trades only; preserve all historical trade/report records."""
    connection = sqlite3.connect(str(db_path), timeout=30)
    connection.execute("PRAGMA foreign_keys = ON")
    try:
        connection.execute("BEGIN IMMEDIATE")
        tables = {
            row[0] for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
        if "trades" not in tables:
            connection.commit()
            return {"cancelled_trade_ids": [], "cancelled_count": 0}

        open_rows = connection.execute(
            "SELECT id FROM trades WHERE status='open' ORDER BY id"
        ).fetchall()
        trade_ids = [int(row[0]) for row in open_rows]
        if not trade_ids:
            connection.commit()
            return {"cancelled_trade_ids": [], "cancelled_count": 0}

        now = datetime.now(timezone.utc).isoformat()
        placeholders = ",".join("?" for _ in trade_ids)
        connection.execute(
            f"""UPDATE trades
                SET status='cancelled_maintenance',
                    final_outcome='CANCELLED_MAINTENANCE',
                    closed_at_utc=?,
                    close_reason='Cancelled during owner-approved trial reset'
                WHERE id IN ({placeholders}) AND status='open'""",
            [now, *trade_ids],
        )

        # Remove only live runtime tracking for the cancelled trades. Keep the
        # trade rows, event history, publications, reports, and delivery history.
        if "trade_runtime_state" in tables:
            connection.execute(
                f"DELETE FROM trade_runtime_state WHERE trade_id IN ({placeholders})",
                trade_ids,
            )

        # Prevent queued, not-yet-sent trade notifications from publishing stale
        # updates after cancellation. Already-sent and uncertain deliveries remain.
        if "trade_notifications" in tables:
            columns = {
                row[1] for row in connection.execute(
                    "PRAGMA table_info(trade_notifications)"
                )
            }
            if {"trade_id", "status"}.issubset(columns):
                assignments = ["status='dead'"]
                if "last_error" in columns:
                    assignments.append(
                        "last_error='Suppressed because the experimental trade was cancelled'"
                    )
                connection.execute(
                    f"""UPDATE trade_notifications
                        SET {", ".join(assignments)}
                        WHERE trade_id IN ({placeholders})
                          AND status IN ('pending','sending','retryable')""",
                    trade_ids,
                )

        violations = connection.execute("PRAGMA foreign_key_check").fetchall()
        if violations:
            raise RuntimeError(
                "Foreign-key validation failed after maintenance cancellation; "
                "transaction rolled back."
            )
        connection.commit()
        return {
            "cancelled_trade_ids": trade_ids,
            "cancelled_count": len(trade_ids),
        }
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
    """Back up current state, cancel open trial trades, and reset runtime state."""
    if confirmation != CONFIRMATION:
        raise PermissionError("Exact owner confirmation is required; nothing was changed.")

    state_path = Path(state_path)
    marker_path = Path(str(state_path) + ".persistence_failed")
    db_path = Path(db_path or admin_database.get_db_path())
    backup_root = Path(backup_root or state_path.parent / "gold_ai_trial_reset_backups")

    _require_regular_file(state_path)
    _require_regular_file(marker_path)
    _require_regular_file(db_path)

    backup_root.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(backup_root, 0o700)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    backup_dir = backup_root / f"before_reset_{stamp}"
    backup_dir.mkdir(mode=0o700)

    # Complete all available backups before the first state/database change.
    backed_up = {
        "state": _backup_file(state_path, backup_dir / "gold_ai_state.json.bak"),
        "failure_marker": _backup_file(
            marker_path, backup_dir / "gold_ai_state.json.persistence_failed.bak"
        ),
        "database": _backup_sqlite(db_path, backup_dir / "gold_ai_admin.sqlite3.bak"),
    }

    # Never reset runtime state or mutate the ledger unless both required
    # sources have been backed up successfully. The marker is optional.
    if not backed_up["state"] or not backed_up["database"]:
        raise RuntimeError(
            "Required state/database backup is missing; nothing was reset. "
            f"Backup status: {backed_up}"
        )

    # Verify the SQLite backup can be opened and is internally consistent
    # before allowing any source database changes.
    backup_db = sqlite3.connect(str(backup_dir / "gold_ai_admin.sqlite3.bak"))
    try:
        integrity = backup_db.execute("PRAGMA integrity_check").fetchone()
        if not integrity or integrity[0] != "ok":
            raise RuntimeError("SQLite backup integrity check failed; nothing was reset.")
    finally:
        backup_db.close()

    cancelled = {"cancelled_trade_ids": [], "cancelled_count": 0}
    if db_path.exists():
        cancelled = _cancel_open_experimental_trades(db_path)

    # Write a valid empty state (not a missing state file), then clear the
    # failure marker last. If an earlier step fails, startup remains blocked.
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
        "cancelled_trades": cancelled,
        "state_reset": True,
        "failure_marker_cleared": True,
        "historical_trades_and_reports_preserved": True,
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Back up runtime state and cancel open GOLD AI ELITE trial trades."
    )
    parser.add_argument(
        "--confirm",
        required=True,
        help=f"Type the exact confirmation phrase: {CONFIRMATION}",
    )
    args = parser.parse_args()
    result = reset_trial_trade_history(confirmation=args.confirm)
    print("Trial runtime-state reset completed.")
    print(f"Backup directory: {result['backup_directory']}")
    print(f"Backup status: {result['backed_up']}")
    print(f"Cancelled open trades: {result['cancelled_trades']['cancelled_count']}")
    print("Closed trade history, trade events, and performance reports were preserved.")
    print("Customer, payment, subscription, VIP, admin, and audit data were preserved.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

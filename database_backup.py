"""SQLite backup/restore helpers for isolated GOLD AI ELITE development.

Backups are local plaintext SQLite files. Deployment storage permissions,
off-host copies, encryption-at-rest, and recovery drills must be configured
operationally before production use.
"""
from __future__ import annotations

import os
import sqlite3
import stat
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import admin_database


def _require_regular_file(path: Path, description: str) -> None:
    try:
        info = path.lstat()
    except FileNotFoundError as exc:
        raise ValueError(f"{description} is missing") from exc
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
        raise ValueError(f"{description} must be a regular, non-symlink file")


def _require_private_directory(path: Path) -> None:
    if path.exists() and path.is_symlink():
        raise ValueError("Backup directory must not be a symbolic link")
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    if not path.is_dir():
        raise ValueError("Backup path is not a directory")
    os.chmod(path, 0o700)


def _safe_mtime_ns(path: Path) -> int:
    """Read directory-entry time without following symlinks or failing on stale entries."""
    try:
        return path.lstat().st_mtime_ns
    except OSError:
        return 0


def _fsync_file(path: Path) -> None:
    fd = os.open(str(path), os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _fsync_directory(path: Path) -> None:
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
    fd = os.open(str(path), flags)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _validate_sqlite(path: str, *, require_current_schema: bool = True) -> dict:
    source = Path(path)
    _require_regular_file(source, "Database/backup file")
    if source.stat().st_size == 0:
        raise ValueError("Database/backup file is empty")
    conn = sqlite3.connect(f"file:{source.resolve()}?mode=ro", uri=True, timeout=30)
    try:
        integrity = conn.execute("PRAGMA integrity_check").fetchone()
        if not integrity or integrity[0] != "ok":
            raise ValueError("SQLite integrity check failed")
        foreign_key_violations = conn.execute("PRAGMA foreign_key_check").fetchmany(1)
        if foreign_key_violations:
            raise ValueError("SQLite foreign key check failed")
        user_version = int(conn.execute("PRAGMA user_version").fetchone()[0])
        meta_exists = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='schema_meta'"
        ).fetchone()
        if not meta_exists:
            raise ValueError("Database schema metadata is missing")
        meta_row = conn.execute(
            "SELECT value FROM schema_meta WHERE key='schema_version'"
        ).fetchone()
        if meta_row is None:
            raise ValueError("Database schema version is missing")
        meta_version = int(meta_row[0])
        if user_version != meta_version:
            raise ValueError("SQLite user_version and schema_meta disagree")
        if require_current_schema and meta_version != admin_database.SCHEMA_VERSION:
            raise ValueError("Backup schema version does not match this application")
        if meta_version > admin_database.SCHEMA_VERSION:
            raise ValueError("Backup was created by a newer application version")
        return {
            "integrity": integrity[0],
            "schema_version": meta_version,
            "size_bytes": source.stat().st_size,
        }
    finally:
        conn.close()


def create_backup(*, source_path: Optional[str] = None,
                  backup_dir: str, keep: int = 14) -> dict:
    if type(keep) is not int or not 1 <= keep <= 365:
        raise ValueError("keep must be between 1 and 365")
    source = Path(source_path or admin_database.get_db_path())
    _require_regular_file(source, "Source database")
    source_info = _validate_sqlite(str(source))
    directory = Path(backup_dir)
    _require_private_directory(directory)
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    destination = directory / (
        f"gold_ai_admin_v{source_info['schema_version']}_{timestamp}.sqlite3"
    )
    fd, temp_name = tempfile.mkstemp(
        prefix=".gold-ai-backup-", suffix=".tmp", dir=str(directory)
    )
    os.close(fd)
    try:
        src = sqlite3.connect(
            f"file:{source.resolve()}?mode=ro", uri=True, timeout=30
        )
        dst = sqlite3.connect(temp_name, timeout=30)
        try:
            src.backup(dst)
            dst.commit()
            integrity = dst.execute("PRAGMA integrity_check").fetchone()
            if not integrity or integrity[0] != "ok":
                raise ValueError("Created backup failed SQLite integrity_check")
        finally:
            dst.close()
            src.close()
        os.chmod(temp_name, 0o600)
        _fsync_file(Path(temp_name))
        info = _validate_sqlite(temp_name)
        os.replace(temp_name, destination)
        _fsync_directory(directory)
    except Exception:
        try:
            os.unlink(temp_name)
        except FileNotFoundError:
            pass
        raise
    # Never prune backups here. Current backups are plaintext and there is no
    # encrypted off-host lifecycle or verified restore drill. The legacy
    # keep argument remains accepted for API compatibility, but is
    # intentionally non-operative until that lifecycle is implemented.
    _fsync_directory(directory)
    return {
        "path": str(destination),
        **info,
        "retention_pruning": "disabled_until_encrypted_backup_and_restore_drill",
    }


def restore_backup(*, backup_path: str, target_path: str,
                   allow_overwrite: bool = False) -> dict:
    if type(allow_overwrite) is not bool:
        raise ValueError("allow_overwrite must be boolean")
    backup = Path(backup_path)
    backup_info = _validate_sqlite(str(backup))
    target = Path(target_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.is_symlink():
        raise ValueError("Restore target must not be a symbolic link")
    if target.exists() and not allow_overwrite:
        raise FileExistsError(
            "Target database exists; explicit allow_overwrite=True is required"
        )
    fd, temp_name = tempfile.mkstemp(
        prefix=".gold-ai-restore-", suffix=".sqlite3", dir=str(target.parent)
    )
    os.close(fd)
    try:
        src = sqlite3.connect(
            f"file:{backup.resolve()}?mode=ro", uri=True, timeout=30
        )
        dst = sqlite3.connect(temp_name, timeout=30)
        try:
            src.backup(dst)
            dst.commit()
            integrity = dst.execute("PRAGMA integrity_check").fetchone()
            if not integrity or integrity[0] != "ok":
                raise ValueError("Restored database failed SQLite integrity_check")
        finally:
            dst.close()
            src.close()
        os.chmod(temp_name, 0o600)
        _fsync_file(Path(temp_name))
        restored_info = _validate_sqlite(temp_name)
        os.replace(temp_name, target)
        _fsync_directory(target.parent)
    except Exception:
        try:
            os.unlink(temp_name)
        except FileNotFoundError:
            pass
        raise
    return {
        "path": str(target),
        **restored_info,
        "restored_from": str(backup),
        "source_schema_version": backup_info["schema_version"],
    }


def list_backups(backup_dir: str) -> list[dict]:
    directory = Path(backup_dir)
    if directory.is_symlink() or not directory.is_dir():
        return []
    items = []
    for path in sorted(
        directory.glob("gold_ai_admin_v*_*.sqlite3"),
        key=_safe_mtime_ns,
        reverse=True,
    ):
        try:
            info = _validate_sqlite(str(path))
            items.append({"path": str(path), **info})
        except (OSError, ValueError, sqlite3.DatabaseError):
            # Do not expose filesystem paths or raw SQLite/provider diagnostics.
            items.append({"name": path.name, "valid": False,
                          "error": "Backup validation failed; inspect protected operator logs"})
    return items

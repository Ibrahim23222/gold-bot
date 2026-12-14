"""SQLite backup/restore helpers for isolated GOLD AI ELITE development.

Backups are local plaintext SQLite files. Deployment storage permissions,
off-host copies, encryption-at-rest, and recovery drills must be configured
operationally before production use.
"""
from __future__ import annotations

import os
import sqlite3
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import admin_database


def _validate_sqlite(path: str, *, require_current_schema: bool = True) -> dict:
    source = Path(path)
    if not source.is_file() or source.stat().st_size == 0:
        raise ValueError("Database/backup file is missing or empty")
    conn = sqlite3.connect(f"file:{source.resolve()}?mode=ro", uri=True, timeout=30)
    try:
        integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
        if integrity != "ok":
            raise ValueError("SQLite integrity check failed")
        user_version = int(conn.execute("PRAGMA user_version").fetchone()[0])
        meta_exists = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='schema_meta'").fetchone()
        if not meta_exists:
            raise ValueError("Database schema metadata is missing")
        meta_row = conn.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()
        if meta_row is None:
            raise ValueError("Database schema version is missing")
        meta_version = int(meta_row[0])
        if user_version != meta_version:
            raise ValueError("SQLite user_version and schema_meta disagree")
        if require_current_schema and meta_version != admin_database.SCHEMA_VERSION:
            raise ValueError("Backup schema version does not match this application")
        if meta_version > admin_database.SCHEMA_VERSION:
            raise ValueError("Backup was created by a newer application version")
        return {"integrity": integrity, "schema_version": meta_version, "size_bytes": source.stat().st_size}
    finally:
        conn.close()


def create_backup(*, source_path: Optional[str] = None,
                  backup_dir: str, keep: int = 14) -> dict:
    if type(keep) is not int or not 1 <= keep <= 365:
        raise ValueError("keep must be between 1 and 365")
    source = source_path or admin_database.get_db_path()
    source_info = _validate_sqlite(source)
    directory = Path(backup_dir)
    directory.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    destination = directory / f"gold_ai_admin_v{source_info['schema_version']}_{timestamp}.sqlite3"
    fd, temp_name = tempfile.mkstemp(prefix=".gold-ai-backup-", suffix=".tmp", dir=str(directory))
    os.close(fd)
    try:
        src = sqlite3.connect(f"file:{Path(source).resolve()}?mode=ro", uri=True, timeout=30)
        dst = sqlite3.connect(temp_name, timeout=30)
        try:
            src.backup(dst)
            dst.execute("PRAGMA integrity_check")
            dst.commit()
        finally:
            dst.close()
            src.close()
        os.chmod(temp_name, 0o600)
        info = _validate_sqlite(temp_name)
        os.replace(temp_name, destination)
        os.chmod(destination, 0o600)
    except Exception:
        try:
            os.unlink(temp_name)
        except FileNotFoundError:
            pass
        raise
    backups = sorted(directory.glob("gold_ai_admin_v*_*.sqlite3"), key=lambda p: p.stat().st_mtime, reverse=True)
    for old in backups[keep:]:
        old.unlink()
    return {"path": str(destination), **info}


def restore_backup(*, backup_path: str, target_path: str,
                   allow_overwrite: bool = False) -> dict:
    if type(allow_overwrite) is not bool:
        raise ValueError("allow_overwrite must be boolean")
    backup = Path(backup_path)
    backup_info = _validate_sqlite(str(backup))
    target = Path(target_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists() and target.stat().st_size > 0 and not allow_overwrite:
        raise FileExistsError("Target database exists; explicit allow_overwrite=True is required")
    fd, temp_name = tempfile.mkstemp(prefix=".gold-ai-restore-", suffix=".sqlite3", dir=str(target.parent))
    os.close(fd)
    try:
        src = sqlite3.connect(f"file:{backup.resolve()}?mode=ro", uri=True, timeout=30)
        dst = sqlite3.connect(temp_name, timeout=30)
        try:
            src.backup(dst)
            dst.commit()
        finally:
            dst.close()
            src.close()
        os.chmod(temp_name, 0o600)
        restored_info = _validate_sqlite(temp_name)
        os.replace(temp_name, target)
        os.chmod(target, 0o600)
    except Exception:
        try:
            os.unlink(temp_name)
        except FileNotFoundError:
            pass
        raise
    return {"path": str(target), **restored_info, "restored_from": str(backup)}


def list_backups(backup_dir: str) -> list[dict]:
    directory = Path(backup_dir)
    if not directory.is_dir():
        return []
    items = []
    for path in sorted(directory.glob("gold_ai_admin_v*_*.sqlite3"), key=lambda p: p.stat().st_mtime, reverse=True):
        try:
            info = _validate_sqlite(str(path))
            items.append({"path": str(path), **info})
        except (OSError, ValueError, sqlite3.DatabaseError) as exc:
            items.append({"path": str(path), "valid": False, "error": str(exc)})
    return items

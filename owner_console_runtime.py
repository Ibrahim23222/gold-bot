"""Fail-closed, opt-in owner-console activation for isolated test deployments."""
from __future__ import annotations

import asyncio
import os
from typing import Mapping, Optional

import admin_database
import admin_panel
from config import CHANNEL_MODE


def resolve_owner_console_config(env: Optional[Mapping[str, str]] = None,
                                 channel_mode: Optional[str] = None) -> Optional[int]:
    values = os.environ if env is None else env
    if values.get("GOLD_AI_ENABLE_OWNER_CONSOLE") != "1":
        return None
    mode = (channel_mode or CHANNEL_MODE).strip().lower()
    if mode != "test":
        raise RuntimeError("Owner console is permitted only in GOLD_AI_CHANNEL_MODE=test")

    # Never let a test deployment silently fall back to the production DB path.
    raw_db_path = values.get("GOLD_AI_ADMIN_DB_PATH", "")
    if not isinstance(raw_db_path, str) or not raw_db_path.strip() or not os.path.isabs(raw_db_path):
        raise RuntimeError("GOLD_AI_ADMIN_DB_PATH must be an explicit absolute TEST database path")
    configured_db_path = os.path.normcase(os.path.realpath(raw_db_path))
    production_db_path = os.path.normcase(os.path.realpath(admin_database.DEFAULT_DB_PATH))
    test_db_path = os.path.normcase(os.path.realpath("/data/gold_ai_admin_test.sqlite3"))
    if configured_db_path == production_db_path:
        raise RuntimeError("Owner console cannot use the production admin database path")
    if configured_db_path != test_db_path:
        raise RuntimeError("GOLD_AI_ADMIN_DB_PATH must point to the dedicated TEST database")

    raw_id = values.get("GOLD_AI_OWNER_TELEGRAM_ID", "")
    if not isinstance(raw_id, str) or not raw_id.isascii() or not raw_id.isdigit():
        raise RuntimeError("GOLD_AI_OWNER_TELEGRAM_ID must be a positive numeric Telegram ID")
    owner_id = int(raw_id)
    if owner_id <= 0:
        raise RuntimeError("GOLD_AI_OWNER_TELEGRAM_ID must be positive")
    return owner_id


def activate_owner_console(application, env: Optional[Mapping[str, str]] = None):
    """Initialize the isolated admin DB, verify/bootstrap one owner, and start workers."""
    values = os.environ if env is None else env
    owner_id = resolve_owner_console_config(values)
    if owner_id is None:
        return None

    admin_panel.initialize_database()
    with admin_database.connect() as conn:
        active_owner = conn.execute(
            "SELECT telegram_id FROM admins WHERE role='owner' AND is_active=1"
        ).fetchone()
        any_admin = conn.execute("SELECT 1 FROM admins LIMIT 1").fetchone()

    if active_owner is None:
        if any_admin is not None:
            raise RuntimeError("Admin database has records but no active owner; manual review required")
        setup_secret = values.get("GOLD_AI_OWNER_SETUP_SECRET", "")
        if not isinstance(setup_secret, str) or len(setup_secret) < 32:
            raise RuntimeError("GOLD_AI_OWNER_SETUP_SECRET must contain at least 32 characters for first owner setup")
        admin_panel.initialize_owner(owner_id, setup_secret)
    elif int(active_owner["telegram_id"]) != owner_id:
        raise RuntimeError("Configured owner ID does not match the active database owner")

    import owner_console
    import background_jobs

    owner_console.register_owner_console(application, owner_id)
    return asyncio.create_task(
        background_jobs.run_maintenance_loop(application.bot, interval_seconds=15)
    )

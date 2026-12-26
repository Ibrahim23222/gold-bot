"""
GOLD AI ELITE - isolated administration/statistics database foundation.

This module is intentionally NOT imported by bot.py yet.
It creates tables only; it does not contact Telegram, TRON, FadeHost, or the live bot.

Production default: /data/gold_ai_admin.sqlite3
Override with GOLD_AI_ADMIN_DB_PATH for local testing.
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import stat
from pathlib import Path
from contextlib import contextmanager
from typing import Iterator

DEFAULT_DB_PATH = "/data/gold_ai_admin.sqlite3"
SCHEMA_VERSION = 14
AUDIT_GENESIS_HASH = "0" * 64


def _audit_record_hash(
    row_id: int,
    actor_id: int,
    action: str,
    target_type: str | None,
    target_id: str | None,
    details: str | None,
    created_at: str,
    previous_hash: str,
) -> str:
    payload = {
        "id": int(row_id),
        "admin_telegram_id": int(actor_id),
        "action": action,
        "target_type": target_type,
        "target_id": target_id,
        "details": details,
        "created_at": created_at,
        "previous_hash": previous_hash,
    }
    canonical = json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def _audit_chain_result(rows) -> dict:
    previous = AUDIT_GENESIS_HASH
    checked = 0
    for row in rows:
        if row["previous_hash"] != previous:
            return {"healthy": False, "checked": checked, "failed_record_id": row["id"]}
        expected = _audit_record_hash(
            row["id"], row["admin_telegram_id"], row["action"],
            row["target_type"], row["target_id"], row["details"],
            row["created_at"], row["previous_hash"],
        )
        if row["audit_hash"] != expected:
            return {"healthy": False, "checked": checked, "failed_record_id": row["id"]}
        previous = row["audit_hash"]
        checked += 1
    return {"healthy": True, "checked": checked, "head_hash": previous}


def audit_log_integrity_check(db_path: str | None = None) -> dict:
    """Verify the application-level hash chain; this is detection, not immutability."""
    with connect(db_path) as conn:
        rows = conn.execute(
            "SELECT id,admin_telegram_id,action,target_type,target_id,details,"
            "created_at,previous_hash,audit_hash FROM admin_logs ORDER BY id"
        ).fetchall()
    return _audit_chain_result(rows)


def append_audit_record(
    conn: sqlite3.Connection,
    actor_id: int,
    action: str,
    target_type: str | None,
    target_id: str | None,
    details: str,
    created_at: str,
) -> int:
    if not conn.in_transaction:
        conn.execute("BEGIN IMMEDIATE")
    rows = conn.execute(
        "SELECT id,admin_telegram_id,action,target_type,target_id,details,"
        "created_at,previous_hash,audit_hash FROM admin_logs ORDER BY id"
    ).fetchall()
    chain = _audit_chain_result(rows)
    if not chain["healthy"]:
        raise RuntimeError("Audit log integrity check failed; refusing to append.")
    previous = chain["head_hash"]
    sequence = conn.execute(
        "SELECT COALESCE(MAX(id),0), "
        "COALESCE((SELECT seq FROM sqlite_sequence WHERE name='admin_logs'),0) "
        "FROM admin_logs"
    ).fetchone()
    record_id = max(int(sequence[0]), int(sequence[1])) + 1
    digest = _audit_record_hash(
        record_id, actor_id, action, target_type, target_id, details, created_at, previous
    )
    conn.execute(
        "INSERT INTO admin_logs(id,admin_telegram_id,action,target_type,target_id,"
        "details,created_at,previous_hash,audit_hash) VALUES(?,?,?,?,?,?,?,?,?)",
        (record_id, actor_id, action, target_type, target_id, details, created_at, previous, digest),
    )
    return record_id


def get_db_path() -> str:
    """Use FadeHost's persistent /data directory when it exists."""
    configured = os.getenv("GOLD_AI_ADMIN_DB_PATH")
    if configured:
        return configured
    if Path("/data").is_dir():
        return DEFAULT_DB_PATH
    return str(Path(__file__).with_name("gold_ai_admin.sqlite3"))


@contextmanager
def connect(db_path: str | None = None) -> Iterator[sqlite3.Connection]:
    """Open a database connection with safe SQLite defaults."""
    path = Path(db_path or get_db_path())
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink():
        raise ValueError("Admin database path must not be a symbolic link")
    # Inspect an existing directory entry before SQLite opens it. Checking
    # only after connect could already follow a symlink and touch its target.
    try:
        existing = path.lstat()
    except FileNotFoundError:
        existing = None
    if existing is not None and (
        stat.S_ISLNK(existing.st_mode) or not stat.S_ISREG(existing.st_mode)
    ):
        raise ValueError("Admin database must be a regular, non-symlink file")

    conn = sqlite3.connect(str(path), timeout=30)
    try:
        opened = path.lstat()
        if stat.S_ISLNK(opened.st_mode) or not stat.S_ISREG(opened.st_mode):
            raise ValueError("Admin database must be a regular, non-symlink file")
        os.chmod(path, 0o600)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA busy_timeout = 30000")
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


SCHEMA = """
CREATE TABLE IF NOT EXISTS schema_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS users (
    telegram_id INTEGER PRIMARY KEY,
    username TEXT,
    first_name TEXT,
    last_name TEXT,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    is_blocked INTEGER NOT NULL DEFAULT 0 CHECK (is_blocked IN (0,1))
);

CREATE TABLE IF NOT EXISTS admins (
    telegram_id INTEGER PRIMARY KEY,
    role TEXT NOT NULL CHECK (role IN ('owner','admin','support')),
    added_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    added_by INTEGER,
    is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0,1))
);

CREATE TABLE IF NOT EXISTS payment_requests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    telegram_id INTEGER NOT NULL REFERENCES users(telegram_id),
    package_code TEXT NOT NULL CHECK (package_code IN ('monthly','quarterly','yearly')),
    expected_amount_usdt TEXT NOT NULL,
    base_amount_usdt TEXT,
    discount_percent INTEGER NOT NULL DEFAULT 0 CHECK (discount_percent BETWEEN 0 AND 100),
    discount_code_id INTEGER REFERENCES discount_codes(id),
    referral_reward_id INTEGER REFERENCES referral_rewards(id),
    network TEXT NOT NULL DEFAULT 'TRON-TRC20',
    txid TEXT UNIQUE,
    sender_address TEXT,
    receiver_address TEXT,
    receiver_address_snapshot TEXT,
    received_amount_usdt TEXT,
    transfer_time_utc TEXT,
    chain_status TEXT,
    token_contract TEXT,
    is_solidified INTEGER CHECK (is_solidified IN (0,1) OR is_solidified IS NULL),
    block_number INTEGER,
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending','needs_review','verified_waiting_owner','confirmed','rejected','expired')),
    submitted_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    verified_at TEXT,
    confirmed_at TEXT,
    resolved_at_utc TEXT,
    confirmed_by INTEGER REFERENCES admins(telegram_id),
    rejection_reason TEXT,
    notes TEXT
);

CREATE INDEX IF NOT EXISTS idx_payment_requests_user
    ON payment_requests(telegram_id, submitted_at);
CREATE INDEX IF NOT EXISTS idx_payment_requests_status
    ON payment_requests(status, submitted_at);

CREATE TABLE IF NOT EXISTS subscriptions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    telegram_id INTEGER NOT NULL REFERENCES users(telegram_id),
    payment_request_id INTEGER UNIQUE REFERENCES payment_requests(id),
    package_code TEXT NOT NULL CHECK (package_code IN ('monthly','quarterly','yearly','manual')),
    starts_at_utc TEXT NOT NULL,
    ends_at_utc TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'active'
        CHECK (status IN ('active','expired','cancelled')),
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    created_by INTEGER REFERENCES admins(telegram_id)
);

CREATE INDEX IF NOT EXISTS idx_subscriptions_user_status
    ON subscriptions(telegram_id, status, ends_at_utc);

CREATE TABLE IF NOT EXISTS admin_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    admin_telegram_id INTEGER NOT NULL,
    action TEXT NOT NULL,
    target_type TEXT,
    target_id TEXT,
    details TEXT,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);

CREATE INDEX IF NOT EXISTS idx_admin_logs_created
    ON admin_logs(created_at);

CREATE TABLE IF NOT EXISTS notifications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    telegram_id INTEGER,
    notification_type TEXT NOT NULL,
    message TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending','sent','failed','read')),
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    sent_at TEXT,
    error TEXT
);

CREATE TABLE IF NOT EXISTS trades (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    signal_key TEXT NOT NULL UNIQUE,
    symbol TEXT NOT NULL DEFAULT 'XAUUSD',
    direction TEXT NOT NULL CHECK (direction IN ('BUY','SELL')),
    entry_low REAL,
    entry_high REAL,
    reference_entry REAL,
    stop_loss REAL,
    tp1 REAL,
    tp2 REAL,
    tp3 REAL,
    opened_at_utc TEXT NOT NULL,
    closed_at_utc TEXT,
    status TEXT NOT NULL DEFAULT 'open'
        CHECK (status IN ('open','closed','cancelled_maintenance')),
    final_outcome TEXT
        CHECK (final_outcome IN ('TP1_BE','TP2','TP3','SL','EARLY_EXIT','FRIDAY_PROTECTION','NEWS_PROTECTION','CANCELLED_MAINTENANCE') OR final_outcome IS NULL),
    points INTEGER,
    close_price REAL,
    close_reason TEXT,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);

CREATE INDEX IF NOT EXISTS idx_trades_status_opened
    ON trades(status, opened_at_utc);

CREATE TABLE IF NOT EXISTS trade_runtime_state (
    trade_id INTEGER PRIMARY KEY REFERENCES trades(id) ON DELETE RESTRICT,
    current_stop REAL NOT NULL CHECK (current_stop > 0),
    next_target INTEGER NOT NULL DEFAULT 0 CHECK (next_target BETWEEN 0 AND 2),
    protection_stage INTEGER NOT NULL DEFAULT 0 CHECK (protection_stage BETWEEN 0 AND 2),
    message_ids_json TEXT NOT NULL DEFAULT '{}',
    updated_at_utc TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    CHECK (next_target = protection_stage)
);

CREATE TABLE IF NOT EXISTS bot_runtime_state (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    last_signal_candle TEXT,
    public_signals_sent INTEGER NOT NULL DEFAULT 0
        CHECK (public_signals_sent BETWEEN 0 AND 2),
    public_signals_date TEXT,
    legacy_state_sha256 TEXT UNIQUE,
    migration_completed_at_utc TEXT NOT NULL,
    CHECK (public_signals_sent = 0 OR public_signals_date IS NOT NULL)
);

CREATE TABLE IF NOT EXISTS trade_forward_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    trade_id INTEGER NOT NULL REFERENCES trades(id) ON DELETE RESTRICT,
    event_key TEXT NOT NULL UNIQUE CHECK (length(event_key) = 64),
    status TEXT NOT NULL CHECK (status IN ('in_flight','vip_sent','completed')),
    vip_result_message_id INTEGER,
    public_forward_message_id INTEGER,
    created_at_utc TEXT NOT NULL,
    updated_at_utc TEXT NOT NULL,
    CHECK (status != 'vip_sent' OR vip_result_message_id IS NOT NULL),
    CHECK (status != 'completed' OR
        (vip_result_message_id IS NOT NULL AND public_forward_message_id IS NOT NULL))
);

CREATE TABLE IF NOT EXISTS trade_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    trade_id INTEGER NOT NULL REFERENCES trades(id),
    event_key TEXT NOT NULL UNIQUE,
    event_type TEXT NOT NULL CHECK (event_type IN (
        'signal_created','signal_published','tp1_reached','tp2_reached',
        'tp3_reached','stop_loss_reached','protection_activated',
        'early_exit','friday_protection','news_protection',
        'maintenance_cancelled','trade_closed','recovery_note'
    )),
    price REAL,
    points REAL,
    details_json TEXT,
    occurred_at_utc TEXT NOT NULL,
    created_at_utc TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);
CREATE INDEX IF NOT EXISTS idx_trade_events_trade_time
    ON trade_events(trade_id, occurred_at_utc, id);

CREATE TABLE IF NOT EXISTS trade_publications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    trade_id INTEGER NOT NULL REFERENCES trades(id),
    channel_type TEXT NOT NULL CHECK (channel_type IN ('public','vip')),
    entry_message_id INTEGER,
    entry_published INTEGER NOT NULL DEFAULT 0 CHECK (entry_published IN (0,1)),
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    UNIQUE(trade_id, channel_type)
);

CREATE TABLE IF NOT EXISTS performance_reports (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    channel_type TEXT NOT NULL CHECK (channel_type IN ('public','vip')),
    period_type TEXT NOT NULL CHECK (period_type IN ('daily','weekly','monthly')),
    period_start_utc TEXT NOT NULL,
    period_end_utc TEXT NOT NULL,
    total_trades INTEGER NOT NULL DEFAULT 0,
    winning_trades INTEGER NOT NULL DEFAULT 0,
    losing_trades INTEGER NOT NULL DEFAULT 0,
    breakeven_trades INTEGER NOT NULL DEFAULT 0,
    profit_points INTEGER NOT NULL DEFAULT 0,
    loss_points INTEGER NOT NULL DEFAULT 0,
    net_points INTEGER NOT NULL DEFAULT 0,
    win_rate REAL NOT NULL DEFAULT 0,
    sent_at_utc TEXT,
    telegram_message_id INTEGER,
    UNIQUE(channel_type, period_type, period_start_utc)
);

CREATE TABLE IF NOT EXISTS performance_report_deliveries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    report_id INTEGER NOT NULL REFERENCES performance_reports(id),
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending','sending','sent','retryable','uncertain','dead')),
    attempts INTEGER NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    available_at_utc TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    lease_until_utc TEXT,
    claim_token TEXT,
    telegram_message_id INTEGER,
    last_error TEXT,
    sent_at_utc TEXT,
    created_at_utc TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    UNIQUE(report_id)
);
CREATE INDEX IF NOT EXISTS idx_report_deliveries_delivery
    ON performance_report_deliveries(status,available_at_utc,lease_until_utc);

CREATE TABLE IF NOT EXISTS discount_codes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT NOT NULL UNIQUE COLLATE NOCASE,
    discount_percent INTEGER NOT NULL CHECK (discount_percent BETWEEN 1 AND 100),
    max_uses INTEGER CHECK (max_uses IS NULL OR max_uses > 0),
    uses_count INTEGER NOT NULL DEFAULT 0 CHECK (uses_count >= 0),
    one_per_user INTEGER NOT NULL DEFAULT 1 CHECK (one_per_user IN (0,1)),
    starts_at_utc TEXT,
    ends_at_utc TEXT,
    is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0,1)),
    created_by INTEGER REFERENCES admins(telegram_id),
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    CHECK (ends_at_utc IS NULL OR starts_at_utc IS NULL OR ends_at_utc > starts_at_utc),
    CHECK (max_uses IS NULL OR uses_count <= max_uses)
);

CREATE TABLE IF NOT EXISTS discount_redemptions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    discount_code_id INTEGER NOT NULL REFERENCES discount_codes(id),
    telegram_id INTEGER NOT NULL REFERENCES users(telegram_id),
    payment_request_id INTEGER NOT NULL UNIQUE REFERENCES payment_requests(id),
    discount_percent INTEGER NOT NULL CHECK (discount_percent BETWEEN 1 AND 100),
    redeemed_at_utc TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    UNIQUE(discount_code_id, telegram_id)
);

CREATE TABLE IF NOT EXISTS referral_codes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    referrer_telegram_id INTEGER NOT NULL UNIQUE REFERENCES users(telegram_id),
    code TEXT NOT NULL UNIQUE COLLATE NOCASE,
    created_at_utc TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0,1))
);

CREATE TABLE IF NOT EXISTS referrals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    referrer_telegram_id INTEGER NOT NULL REFERENCES users(telegram_id),
    referred_telegram_id INTEGER NOT NULL UNIQUE REFERENCES users(telegram_id),
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','rewarded','rejected')),
    created_at_utc TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    rewarded_at_utc TEXT,
    CHECK (referrer_telegram_id != referred_telegram_id)
);

CREATE TABLE IF NOT EXISTS referral_rewards (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    referral_id INTEGER NOT NULL REFERENCES referrals(id),
    beneficiary_telegram_id INTEGER NOT NULL REFERENCES users(telegram_id),
    reward_code TEXT NOT NULL UNIQUE,
    discount_percent INTEGER NOT NULL DEFAULT 20 CHECK (discount_percent = 20),
    redeemed_at_utc TEXT,
    created_at_utc TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    UNIQUE(referral_id, beneficiary_telegram_id)
);

CREATE TABLE IF NOT EXISTS referral_reward_redemptions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    referral_reward_id INTEGER NOT NULL UNIQUE REFERENCES referral_rewards(id),
    beneficiary_telegram_id INTEGER NOT NULL REFERENCES users(telegram_id),
    payment_request_id INTEGER NOT NULL UNIQUE REFERENCES payment_requests(id),
    redeemed_at_utc TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);

CREATE TABLE IF NOT EXISTS trade_notifications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    idempotency_key TEXT NOT NULL UNIQUE,
    trade_id INTEGER REFERENCES trades(id),
    channel_type TEXT NOT NULL CHECK (channel_type IN ('public','vip')),
    notification_type TEXT NOT NULL,
    message_text TEXT NOT NULL,
    reply_to_message_id INTEGER,
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending','sending','sent','retryable','uncertain','dead')),
    attempts INTEGER NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    available_at_utc TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    lease_until_utc TEXT,
    claim_token TEXT,
    telegram_message_id INTEGER,
    last_error TEXT,
    created_at_utc TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    sent_at_utc TEXT
);
CREATE INDEX IF NOT EXISTS idx_trade_notifications_delivery
    ON trade_notifications(status, available_at_utc, lease_until_utc);

CREATE TABLE IF NOT EXISTS vip_memberships (
    telegram_id INTEGER PRIMARY KEY REFERENCES users(telegram_id),
    subscription_id INTEGER NOT NULL REFERENCES subscriptions(id),
    invite_link TEXT UNIQUE,
    invite_expires_at_utc TEXT,
    status TEXT NOT NULL DEFAULT 'pending_invite'
        CHECK (status IN ('pending_invite','joined','removed','manual_review')),
    joined_at_utc TEXT,
    removed_at_utc TEXT,
    last_error TEXT,
    updated_at_utc TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);

CREATE TABLE IF NOT EXISTS vip_membership_actions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    action_key TEXT NOT NULL UNIQUE,
    subscription_id INTEGER NOT NULL REFERENCES subscriptions(id),
    telegram_id INTEGER NOT NULL REFERENCES users(telegram_id),
    action_type TEXT NOT NULL CHECK (action_type IN ('create_invite','remove_member')),
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending','sending','link_created','retryable','uncertain','done','dead')),
    attempts INTEGER NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    available_at_utc TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    lease_until_utc TEXT,
    claim_token TEXT,
    invite_link TEXT,
    invite_expires_at_utc TEXT,
    last_error TEXT,
    created_at_utc TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    completed_at_utc TEXT
);
CREATE INDEX IF NOT EXISTS idx_vip_membership_actions_delivery
    ON vip_membership_actions(status,available_at_utc,lease_until_utc);

CREATE TABLE IF NOT EXISTS app_settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    updated_by INTEGER REFERENCES admins(telegram_id)
);
"""


def _execute_schema_transactionally(conn: sqlite3.Connection, script: str) -> None:
    statement = ""
    for line in script.splitlines(keepends=True):
        statement += line
        if sqlite3.complete_statement(statement):
            sql = statement.strip()
            if sql:
                conn.execute(sql)
            statement = ""
    if statement.strip():
        raise RuntimeError("Incomplete SQL statement in schema definition.")


def init_db(db_path: str | None = None) -> str:
    """Create/migrate schema atomically; refuse databases newer than this code."""
    path = db_path or get_db_path()
    with connect(path) as conn:
        conn.execute("BEGIN IMMEDIATE")

        # Read existing version before any DDL. Never downgrade a newer database.
        has_meta = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='schema_meta'"
        ).fetchone() is not None
        current_version = 0
        if has_meta:
            version_row = conn.execute(
                "SELECT value FROM schema_meta WHERE key='schema_version'"
            ).fetchone()
            if version_row is not None:
                try:
                    current_version = int(version_row["value"])
                except (TypeError, ValueError):
                    raise RuntimeError("Database schema version is invalid; refusing initialization.")
        pragma_version = int(conn.execute("PRAGMA user_version").fetchone()[0])
        if max(current_version, pragma_version) > SCHEMA_VERSION:
            raise RuntimeError(
                f"Database schema is newer than supported (meta={current_version}, "
                f"user_version={pragma_version}, supported={SCHEMA_VERSION}). Refusing downgrade."
            )

        _execute_schema_transactionally(conn, SCHEMA)

        existing = {row[1] for row in conn.execute("PRAGMA table_info(payment_requests)")}
        migrations = {
            "token_contract": "ALTER TABLE payment_requests ADD COLUMN token_contract TEXT",
            "is_solidified": "ALTER TABLE payment_requests ADD COLUMN is_solidified INTEGER CHECK (is_solidified IN (0,1) OR is_solidified IS NULL)",
            "block_number": "ALTER TABLE payment_requests ADD COLUMN block_number INTEGER",
            "receiver_address_snapshot": "ALTER TABLE payment_requests ADD COLUMN receiver_address_snapshot TEXT",
            "base_amount_usdt": "ALTER TABLE payment_requests ADD COLUMN base_amount_usdt TEXT",
            "discount_percent": "ALTER TABLE payment_requests ADD COLUMN discount_percent INTEGER NOT NULL DEFAULT 0 CHECK (discount_percent BETWEEN 0 AND 100)",
            "discount_code_id": "ALTER TABLE payment_requests ADD COLUMN discount_code_id INTEGER REFERENCES discount_codes(id)",
            "referral_reward_id": "ALTER TABLE payment_requests ADD COLUMN referral_reward_id INTEGER REFERENCES referral_rewards(id)",
            "resolved_at_utc": "ALTER TABLE payment_requests ADD COLUMN resolved_at_utc TEXT",
        }
        for column, statement in migrations.items():
            if column not in existing:
                conn.execute(statement)

        reports_sql_row = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='performance_reports'"
        ).fetchone()
        reports_sql = reports_sql_row["sql"] if reports_sql_row else ""
        if "'monthly'" not in reports_sql:
            conn.execute("ALTER TABLE performance_reports RENAME TO performance_reports_v3")
            conn.execute("""CREATE TABLE performance_reports (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                channel_type TEXT NOT NULL CHECK (channel_type IN ('public','vip')),
                period_type TEXT NOT NULL CHECK (period_type IN ('daily','weekly','monthly')),
                period_start_utc TEXT NOT NULL,
                period_end_utc TEXT NOT NULL,
                total_trades INTEGER NOT NULL DEFAULT 0,
                winning_trades INTEGER NOT NULL DEFAULT 0,
                losing_trades INTEGER NOT NULL DEFAULT 0,
                breakeven_trades INTEGER NOT NULL DEFAULT 0,
                profit_points INTEGER NOT NULL DEFAULT 0,
                loss_points INTEGER NOT NULL DEFAULT 0,
                net_points INTEGER NOT NULL DEFAULT 0,
                win_rate REAL NOT NULL DEFAULT 0,
                sent_at_utc TEXT,
                telegram_message_id INTEGER,
                UNIQUE(channel_type, period_type, period_start_utc)
            )""")
            conn.execute("""INSERT INTO performance_reports(
                id,channel_type,period_type,period_start_utc,period_end_utc,
                total_trades,winning_trades,losing_trades,breakeven_trades,
                profit_points,loss_points,net_points,win_rate,sent_at_utc,telegram_message_id
            ) SELECT id,channel_type,period_type,period_start_utc,period_end_utc,
                total_trades,winning_trades,losing_trades,breakeven_trades,
                profit_points,loss_points,net_points,win_rate,sent_at_utc,telegram_message_id
                FROM performance_reports_v3""")
            conn.execute("DROP TABLE performance_reports_v3")

        # Enforce TXID uniqueness on both fresh and pre-existing databases.
        # The expression index also treats uppercase/lowercase and surrounding
        # whitespace as the same TXID, protecting legacy rows as well.
        duplicate_txids = conn.execute("""
            SELECT lower(trim(txid)) AS normalized_txid, GROUP_CONCAT(id) AS request_ids
            FROM payment_requests
            WHERE txid IS NOT NULL AND trim(txid) != ''
            GROUP BY lower(trim(txid))
            HAVING COUNT(*) > 1
            LIMIT 10
        """).fetchall()
        if duplicate_txids:
            # Do not expose transaction identifiers or customer request IDs in
            # startup errors/logs. Operators must inspect the database locally.
            raise RuntimeError(
                "Duplicate normalized TXIDs exist in payment_requests. "
                "No rows were changed; inspect the local database securely and "
                "resolve the duplicates before retrying the migration."
            )
        conn.execute("""
            CREATE UNIQUE INDEX IF NOT EXISTS idx_payment_requests_txid_normalized
            ON payment_requests(lower(trim(txid)))
            WHERE txid IS NOT NULL AND trim(txid) != ''
        """)

        # v11: backfill an application-level audit hash chain. This detects
        # later row edits/deletions but does not prevent them or defeat a
        # privileged actor who can rewrite the entire database and chain.
        audit_columns = {row[1] for row in conn.execute("PRAGMA table_info(admin_logs)")}
        if "previous_hash" not in audit_columns:
            conn.execute("ALTER TABLE admin_logs ADD COLUMN previous_hash TEXT")
        if "audit_hash" not in audit_columns:
            conn.execute("ALTER TABLE admin_logs ADD COLUMN audit_hash TEXT")
        if current_version < 11:
            preexisting_chain = conn.execute(
                "SELECT COUNT(*) FROM admin_logs "
                "WHERE previous_hash IS NOT NULL OR audit_hash IS NOT NULL"
            ).fetchone()[0]
            if preexisting_chain:
                raise RuntimeError(
                    "Partial audit hash chain found during migration; refusing to overwrite it."
                )
            previous = AUDIT_GENESIS_HASH
            rows = conn.execute(
                "SELECT id,admin_telegram_id,action,target_type,target_id,details,created_at "
                "FROM admin_logs ORDER BY id"
            ).fetchall()
            for row in rows:
                digest = _audit_record_hash(
                    row["id"], row["admin_telegram_id"], row["action"],
                    row["target_type"], row["target_id"], row["details"],
                    row["created_at"], previous,
                )
                conn.execute(
                    "UPDATE admin_logs SET previous_hash=?,audit_hash=? WHERE id=?",
                    (previous, digest, row["id"]),
                )
                previous = digest

        # Require chain metadata on every new audit row and prevent direct
        # rewriting of the chain links. Other record fields remain erasable
        # pending the approved retention policy; full-chain verification detects
        # content edits/deletions but does not block them.
        conn.execute("""CREATE TRIGGER IF NOT EXISTS trg_admin_logs_require_hash_insert
            BEFORE INSERT ON admin_logs
            WHEN NEW.previous_hash IS NULL OR NEW.audit_hash IS NULL
            BEGIN SELECT RAISE(ABORT, 'Audit hash fields are required'); END""")
        conn.execute("""CREATE TRIGGER IF NOT EXISTS trg_admin_logs_hash_immutable
            BEFORE UPDATE OF previous_hash, audit_hash ON admin_logs
            BEGIN SELECT RAISE(ABORT, 'Audit hash links cannot be rewritten'); END""")

        # Database-level enforcement: there can be only one owner, and an
        # existing owner cannot be demoted, deactivated, or deleted.
        conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_admins_single_owner ON admins(role) WHERE role='owner'")
        conn.execute("""CREATE TRIGGER IF NOT EXISTS trg_owner_immutable_update
            BEFORE UPDATE OF role, is_active ON admins
            WHEN OLD.role='owner' AND (NEW.role!='owner' OR NEW.is_active!=1)
            BEGIN SELECT RAISE(ABORT, 'Owner account is immutable'); END""")
        conn.execute("""CREATE TRIGGER IF NOT EXISTS trg_owner_immutable_delete
            BEFORE DELETE ON admins WHEN OLD.role='owner'
            BEGIN SELECT RAISE(ABORT, 'Owner account cannot be deleted'); END""")

        conn.execute(
            "INSERT INTO schema_meta(key,value) VALUES('schema_version',?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (str(SCHEMA_VERSION),),
        )
        conn.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
    return path


def health_check(db_path: str | None = None) -> dict:
    """Return basic database health information without exposing customer data."""
    path = db_path or get_db_path()
    with connect(path) as conn:
        version_row = conn.execute(
            "SELECT value FROM schema_meta WHERE key='schema_version'"
        ).fetchone()
        table_count = conn.execute(
            "SELECT COUNT(*) AS n FROM sqlite_master WHERE type='table'"
        ).fetchone()["n"]
        integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
    return {
        "database_path": path,
        "schema_version": version_row["value"] if version_row else None,
        "table_count": table_count,
        "integrity_check": integrity,
    }


if __name__ == "__main__":
    database_path = init_db()
    print("GOLD AI ELITE admin database initialized.")
    print(health_check(database_path))
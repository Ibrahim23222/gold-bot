"""Owner-controlled, test-only retention primitives.

No scheduler imports this module. Production deletion is deliberately blocked.
"""
from __future__ import annotations

import calendar
import json
import os
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

import admin_database

UTC = timezone.utc
HOLD_SCOPES = ['global','trade','trade_notification','payment_request','user','subscription','discount_code','discount_redemption','referral_code','referral','referral_reward','referral_reward_redemption','vip_membership','vip_membership_action','notification','performance_report','performance_report_delivery','admin_log','backup']
HOLD_REASONS = {
    "dispute", "investigation", "legal_request", "regulatory_duty",
    "fraud_review", "owner_review",
}
APPLY_CONFIRMATION = "PURGE_TEST_DATABASE"


def _now(value: Optional[datetime] = None) -> datetime:
    result = value or datetime.now(UTC)
    if not isinstance(result, datetime) or result.tzinfo is None:
        raise ValueError("now must be a timezone-aware datetime")
    return result.astimezone(UTC)


def _iso(value: datetime) -> str:
    return value.astimezone(UTC).isoformat()


def _subtract_months(value: datetime, months: int) -> datetime:
    """Subtract calendar months, clamping to the last valid day of the target month."""
    total_month = value.year * 12 + (value.month - 1) - months
    year, month_zero = divmod(total_month, 12)
    month = month_zero + 1
    day = min(value.day, calendar.monthrange(year, month)[1])
    return value.replace(year=year, month=month, day=day)


def _ensure_schema(conn) -> None:
    scope_sql = ",".join("'" + value + "'" for value in sorted(HOLD_SCOPES))
    existing = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='retention_holds'"
    ).fetchone()
    if existing is None:
        conn.execute(f"""CREATE TABLE retention_holds (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            scope_type TEXT NOT NULL CHECK(scope_type IN ({scope_sql})),
            scope_id TEXT,
            reason_code TEXT NOT NULL CHECK(reason_code IN
                ('dispute','investigation','legal_request','regulatory_duty','fraud_review','owner_review')),
            created_by INTEGER NOT NULL,
            created_at_utc TEXT NOT NULL,
            released_by INTEGER,
            released_at_utc TEXT,
            CHECK ((scope_type='global' AND scope_id IS NULL) OR
                   (scope_type!='global' AND scope_id IS NOT NULL))
        )""")
    elif "'subscription'" not in (existing["sql"] or ""):
        # Expand the hold enum without losing active or released hold history.
        conn.execute("ALTER TABLE retention_holds RENAME TO retention_holds_legacy")
        conn.execute(f"""CREATE TABLE retention_holds (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            scope_type TEXT NOT NULL CHECK(scope_type IN ({scope_sql})),
            scope_id TEXT,
            reason_code TEXT NOT NULL CHECK(reason_code IN
                ('dispute','investigation','legal_request','regulatory_duty','fraud_review','owner_review')),
            created_by INTEGER NOT NULL,
            created_at_utc TEXT NOT NULL,
            released_by INTEGER,
            released_at_utc TEXT,
            CHECK ((scope_type='global' AND scope_id IS NULL) OR
                   (scope_type!='global' AND scope_id IS NOT NULL))
        )""")
        conn.execute("""INSERT INTO retention_holds(
            id,scope_type,scope_id,reason_code,created_by,created_at_utc,released_by,released_at_utc
        ) SELECT id,scope_type,scope_id,reason_code,created_by,created_at_utc,released_by,released_at_utc
          FROM retention_holds_legacy""")
        conn.execute("DROP TABLE retention_holds_legacy")
    conn.execute("""CREATE UNIQUE INDEX IF NOT EXISTS idx_retention_active_hold
      ON retention_holds(scope_type, COALESCE(scope_id,'')) WHERE released_at_utc IS NULL""")
    conn.execute("""CREATE TABLE IF NOT EXISTS retention_runs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        mode TEXT NOT NULL CHECK(mode IN ('dry_run','test_apply')),
        started_at_utc TEXT NOT NULL,
        finished_at_utc TEXT NOT NULL,
        summary_json TEXT NOT NULL
    )""")
    # Schema migration must finish before callers begin their write transaction.
    conn.commit()


def _require_owner(conn, owner_id: int) -> None:
    if type(owner_id) is not int or owner_id <= 0:
        raise PermissionError("Active owner authorization is required.")
    row = conn.execute(
        "SELECT 1 FROM admins WHERE telegram_id=? AND role='owner' AND is_active=1",
        (owner_id,),
    ).fetchone()
    if row is None:
        raise PermissionError("Only the active owner may manage retention holds.")


def add_hold(*, owner_telegram_id: int, scope_type: str, scope_id=None,
             reason_code: str, db_path: Optional[str] = None,
             now: Optional[datetime] = None) -> int:
    if scope_type not in HOLD_SCOPES or reason_code not in HOLD_REASONS:
        raise ValueError("Unsupported retention hold scope or reason.")
    if scope_type == "global":
        if scope_id is not None:
            raise ValueError("Global hold must not have a scope ID.")
    elif scope_id is None or not str(scope_id).strip() or len(str(scope_id)) > 128:
        raise ValueError("A bounded scope ID is required.")
    instant = _iso(_now(now))
    with admin_database.connect(db_path) as conn:
        _ensure_schema(conn)
        conn.execute("BEGIN IMMEDIATE")
        _require_owner(conn, owner_telegram_id)
        cur = conn.execute(
            "INSERT INTO retention_holds(scope_type,scope_id,reason_code,created_by,created_at_utc) "
            "VALUES(?,?,?,?,?)",
            (scope_type, None if scope_id is None else str(scope_id), reason_code,
             owner_telegram_id, instant),
        )
        return int(cur.lastrowid)


def release_hold(*, owner_telegram_id: int, hold_id: int,
                 db_path: Optional[str] = None,
                 now: Optional[datetime] = None) -> bool:
    if type(hold_id) is not int or hold_id <= 0:
        raise ValueError("Invalid hold ID.")
    with admin_database.connect(db_path) as conn:
        _ensure_schema(conn)
        conn.execute("BEGIN IMMEDIATE")
        _require_owner(conn, owner_telegram_id)
        cur = conn.execute(
            "UPDATE retention_holds SET released_by=?,released_at_utc=? "
            "WHERE id=? AND released_at_utc IS NULL",
            (owner_telegram_id, _iso(_now(now)), hold_id),
        )
        return cur.rowcount == 1


def _is_held(conn, scope_type: str, scope_id, trade_id=None) -> bool:
    if conn.execute(
        "SELECT 1 FROM retention_holds WHERE scope_type='global' AND released_at_utc IS NULL LIMIT 1"
    ).fetchone():
        return True
    keys = [(scope_type, str(scope_id))]
    if trade_id is not None:
        keys.append(("trade", str(trade_id)))
    for kind, value in keys:
        if conn.execute(
            "SELECT 1 FROM retention_holds WHERE scope_type=? AND scope_id=? "
            "AND released_at_utc IS NULL LIMIT 1", (kind, value)
        ).fetchone():
            return True
    return False


def _has_related_profile_hold(conn, telegram_id: int) -> bool:
    """Fail closed when a linked record has its own active legal hold."""
    if _is_held(conn, "user", telegram_id):
        return True
    linked_queries = (
        ("subscription", "SELECT id FROM subscriptions WHERE telegram_id=?"),
        ("payment_request", "SELECT id FROM payment_requests WHERE telegram_id=?"),
        ("vip_membership_action", "SELECT id FROM vip_membership_actions WHERE telegram_id=?"),
        ("discount_redemption", "SELECT id FROM discount_redemptions WHERE telegram_id=?"),
        ("referral_code", "SELECT id FROM referral_codes WHERE referrer_telegram_id=?"),
        ("referral", "SELECT id FROM referrals WHERE referrer_telegram_id=? OR referred_telegram_id=?"),
        ("referral_reward", "SELECT rr.id FROM referral_rewards rr JOIN referrals r ON r.id=rr.referral_id WHERE rr.beneficiary_telegram_id=? OR r.referrer_telegram_id=? OR r.referred_telegram_id=?"),
        ("referral_reward_redemption", "SELECT rrr.id FROM referral_reward_redemptions rrr JOIN referral_rewards rr ON rr.id=rrr.referral_reward_id JOIN referrals r ON r.id=rr.referral_id WHERE rrr.beneficiary_telegram_id=? OR r.referrer_telegram_id=? OR r.referred_telegram_id=?"),
    )
    for scope, query in linked_queries:
        params = (telegram_id, telegram_id, telegram_id) if query.count("?") == 3 else ((telegram_id, telegram_id) if " OR " in query else (telegram_id,))
        for row in conn.execute(query, params).fetchall():
            if _is_held(conn, scope, row[0]):
                return True
            if scope == "discount_redemption":
                code = conn.execute(
                    "SELECT discount_code_id FROM discount_redemptions WHERE id=?", (row[0],)
                ).fetchone()
                if code and _is_held(conn, "discount_code", code[0]):
                    return True
    # Membership holds are keyed by the member Telegram ID in this schema.
    return _is_held(conn, "vip_membership", telegram_id)


def _build_plan(conn, instant: datetime) -> dict:
    outbox_cutoff = _iso(instant - timedelta(days=45))
    trade_cutoff = _iso(_subtract_months(instant, 12))
    message_candidates = []
    for row in conn.execute(
        "SELECT id,trade_id,sent_at_utc FROM trade_notifications "
        "WHERE status='sent' AND sent_at_utc IS NOT NULL AND sent_at_utc<=? "
        "AND message_text!='' ORDER BY id", (outbox_cutoff,)
    ).fetchall():
        if not _is_held(conn, "trade_notification", row["id"], row["trade_id"]):
            message_candidates.append(int(row["id"]))

    metadata_cutoff = _iso(_subtract_months(instant, 12))
    metadata_candidates = []
    for row in conn.execute(
        "SELECT id,trade_id,message_text FROM trade_notifications "
        "WHERE status='sent' AND sent_at_utc IS NOT NULL AND sent_at_utc<=? "
        "ORDER BY id", (metadata_cutoff,)
    ).fetchall():
        notification_id = int(row["id"])
        if notification_id in message_candidates or not row["message_text"]:
            if not _is_held(conn, "trade_notification", notification_id, row["trade_id"]):
                metadata_candidates.append(notification_id)

    # No-TXID rejected/expired requests may enter an owner-review queue
    # after six months. This is review-only: no payment row is deleted here.
    payment_review_cutoff = _iso(_subtract_months(instant, 6))
    payment_review_candidates = []
    payment_review_blocked_by_references = []
    payment_rows = conn.execute(
        "SELECT id,telegram_id FROM payment_requests "
        "WHERE status IN ('rejected','expired') AND (txid IS NULL OR trim(txid)='') "
        "AND resolved_at_utc IS NOT NULL AND resolved_at_utc<=? ORDER BY id",
        (payment_review_cutoff,),
    ).fetchall()
    for payment in payment_rows:
        payment_id = int(payment["id"])
        user_id = int(payment["telegram_id"])
        if (_is_held(conn, "payment_request", payment_id)
                or _is_held(conn, "user", user_id)):
            continue
        referenced = conn.execute(
            "SELECT 1 FROM subscriptions WHERE payment_request_id=? "
            "UNION ALL SELECT 1 FROM discount_redemptions WHERE payment_request_id=? "
            "UNION ALL SELECT 1 FROM referral_reward_redemptions WHERE payment_request_id=? "
            "LIMIT 1",
            (payment_id, payment_id, payment_id),
        ).fetchone()
        if referenced:
            payment_review_blocked_by_references.append(payment_id)
        else:
            payment_review_candidates.append(payment_id)

    # Profile minimization is limited to non-operational display fields.
    # Telegram IDs and all financial/referral/VIP relationships remain intact.
    profile_cutoff = _iso(_subtract_months(instant, 6))
    profile_candidates = []
    for user in conn.execute(
        "SELECT u.telegram_id, COALESCE(MAX(s.ends_at_utc),u.created_at) AS last_service_end "
        "FROM users u LEFT JOIN subscriptions s ON s.telegram_id=u.telegram_id "
        "GROUP BY u.telegram_id ORDER BY u.telegram_id"
    ).fetchall():
        user_id = int(user["telegram_id"])
        if user["last_service_end"] > profile_cutoff or _has_related_profile_hold(conn, user_id):
            continue
        active_subscription = conn.execute(
            "SELECT 1 FROM subscriptions WHERE telegram_id=? AND status='active' "
            "AND ends_at_utc>? LIMIT 1", (user_id, _iso(instant))
        ).fetchone()
        unresolved_payment = conn.execute(
            "SELECT 1 FROM payment_requests WHERE telegram_id=? "
            "AND status IN ('pending','needs_review','verified_waiting_owner') LIMIT 1",
            (user_id,),
        ).fetchone()
        unresolved_vip = conn.execute(
            "SELECT 1 FROM vip_memberships WHERE telegram_id=? "
            "AND (status IN ('pending_invite','joined','manual_review') OR invite_link IS NOT NULL) "
            "UNION ALL SELECT 1 FROM vip_membership_actions WHERE telegram_id=? "
            "AND status IN ('pending','sending','link_created','retryable','uncertain','dead') LIMIT 1",
            (user_id, user_id),
        ).fetchone()
        if not active_subscription and not unresolved_payment and not unresolved_vip:
            profile_candidates.append(user_id)

    # Expired/exhausted discount codes are deactivated, never deleted;
    # redemption/payment rows and their FK history remain intact.
    discount_codes_to_deactivate = []
    for row in conn.execute(
        "SELECT id FROM discount_codes WHERE is_active=1 "
        "AND ((ends_at_utc IS NOT NULL AND ends_at_utc<=?) "
        "OR (max_uses IS NOT NULL AND uses_count>=max_uses)) ORDER BY id",
        (_iso(instant),),
    ).fetchall():
        code_id = int(row["id"])
        if not _is_held(conn, "discount_code", code_id):
            discount_codes_to_deactivate.append(code_id)

    # Expired Telegram invite URLs are bearer credentials. Clear only local
    # copies after Telegram's explicit expiry time, and only after the
    # membership/action is in a resolved state. Never call Telegram here.
    expired_membership_invites = []
    for row in conn.execute(
        "SELECT telegram_id,invite_expires_at_utc,status FROM vip_memberships "
        "WHERE invite_link IS NOT NULL AND invite_expires_at_utc IS NOT NULL "
        "AND invite_expires_at_utc<=? AND status IN ('joined','removed')",
        (_iso(instant),),
    ).fetchall():
        if not _is_held(conn, "vip_membership", row["telegram_id"]):
            expired_membership_invites.append(int(row["telegram_id"]))

    expired_vip_action_invites = []
    for row in conn.execute(
        "SELECT id,telegram_id,invite_expires_at_utc,status FROM vip_membership_actions "
        "WHERE invite_link IS NOT NULL AND invite_expires_at_utc IS NOT NULL "
        "AND invite_expires_at_utc<=? AND status='done'",
        (_iso(instant),),
    ).fetchall():
        if not _is_held(conn, "vip_membership_action", row["id"]):
            expired_vip_action_invites.append(int(row["id"]))

    trade_candidates = []
    trade_blocked_by_outbox = []
    for row in conn.execute(
        "SELECT id,status,closed_at_utc FROM trades "
        "WHERE status IN ('closed','cancelled_maintenance') "
        "AND closed_at_utc IS NOT NULL AND closed_at_utc<=? ORDER BY id",
        (trade_cutoff,),
    ).fetchall():
        trade_id = int(row["id"])
        if _is_held(conn, "trade", trade_id):
            continue
        children = conn.execute(
            "SELECT id FROM trade_notifications WHERE trade_id=?", (trade_id,)
        ).fetchall()
        blockers = [int(child["id"]) for child in children
                    if int(child["id"]) not in metadata_candidates]
        if blockers:
            trade_blocked_by_outbox.append(trade_id)
        else:
            trade_candidates.append(trade_id)

    return {
        "read_only": True,
        "cutoffs_utc": {
            "outbox_text_45_days": outbox_cutoff,
            "outbox_metadata_365_days": metadata_cutoff,
            "closed_trade_365_days": trade_cutoff,
            "no_txid_payment_review_183_days": payment_review_cutoff,
        },
        "erase_outbox_message_text_ids": message_candidates,
        "delete_outbox_metadata_ids": metadata_candidates,
        "delete_closed_trade_ids": trade_candidates,
        "trades_retained_pending_outbox_metadata": trade_blocked_by_outbox,
        "no_txid_payment_request_review_ids": payment_review_candidates,
        "payment_requests_retained_pending_references": payment_review_blocked_by_references,
        "payment_request_review_only": "no payment request is deleted or anonymized by this plan",
        "minimize_customer_profile_ids": profile_candidates,
        "deactivate_discount_code_ids": discount_codes_to_deactivate,
        "discount_code_action": "deactivate expired/exhausted codes only; preserve all redemptions and payment references",
        "clear_expired_vip_membership_invite_ids": expired_membership_invites,
        "clear_expired_vip_action_invite_ids": expired_vip_action_invites,
        "vip_invite_action": "clear only expired local bearer URLs; no Telegram API call and no membership deletion",
        "customer_profile_action": "clear username/first_name/last_name only; preserve Telegram ID and all FK/financial history",
        "audit_logs": "retained: hash-chain checkpoint/segmented-chain design is not implemented",
        "payment_requests": "retained: payment evidence and statutory retention mapping require separate verified workflow",
        "customer_profiles": "retained: foreign-key-safe anonymization workflow is not implemented",
        "subscriptions_referrals_discounts_vip": "retained: linked records require a separately approved FK-safe lifecycle",
        "backup_data": "retained: encrypted backup and restore lifecycle is not implemented",
    }


def plan_retention(*, db_path: str, now: Optional[datetime] = None) -> dict:
    """Read-only dry-run; returns identifiers/counts only, never message/customer data."""
    instant = _now(now)
    with admin_database.connect(db_path) as conn:
        _ensure_schema(conn)
        plan = _build_plan(conn, instant)
        summary = {
            "erase_outbox_message_text": len(plan["erase_outbox_message_text_ids"]),
            "delete_outbox_metadata": len(plan["delete_outbox_metadata_ids"]),
            "delete_closed_trades": len(plan["delete_closed_trade_ids"]),
            "trades_blocked_by_outbox_metadata": len(plan["trades_retained_pending_outbox_metadata"]),
            "no_txid_payment_requests_for_owner_review": len(plan["no_txid_payment_request_review_ids"]),
            "payment_requests_blocked_by_references": len(plan["payment_requests_retained_pending_references"]),
            "customer_profiles_for_minimization": len(plan["minimize_customer_profile_ids"]),
            "discount_codes_to_deactivate": len(plan["deactivate_discount_code_ids"]),
            "expired_vip_membership_invites_to_clear": len(plan["clear_expired_vip_membership_invite_ids"]),
            "expired_vip_action_invites_to_clear": len(plan["clear_expired_vip_action_invite_ids"]),
        }
        conn.execute(
            "INSERT INTO retention_runs(mode,started_at_utc,finished_at_utc,summary_json) "
            "VALUES('dry_run',?,?,?)",
            (_iso(instant), _iso(instant), json.dumps(summary, sort_keys=True)),
        )
        return plan


def apply_test_retention(*, db_path: str, environment: str,
                         confirmation: str, now: Optional[datetime] = None) -> dict:
    """Apply only the implemented, non-financial retention actions to an isolated test DB.

    This function intentionally refuses production paths and has no scheduler integration.
    """
    requested_path = Path(db_path).expanduser()
    if requested_path.is_symlink():
        raise PermissionError("Retention test database must not be a symbolic link.")
    path = requested_path.resolve()
    if environment != "test" or confirmation != APPLY_CONFIRMATION:
        raise PermissionError("Test environment and explicit confirmation are required.")
    temp_root = str(Path(tempfile.gettempdir()).resolve())
    try:
        is_temp_path = os.path.commonpath([temp_root, str(path)]) == temp_root
    except ValueError:
        is_temp_path = False
    if not is_temp_path or not path.is_file() or os.getenv("FADEHOST"):
        raise PermissionError("Retention apply is restricted to an existing regular test database under the system temporary directory.")
    instant = _now(now)
    with admin_database.connect(str(path)) as conn:
        _ensure_schema(conn)
        conn.execute("BEGIN IMMEDIATE")
        plan = _build_plan(conn, instant)
        erased_text = 0
        for notification_id in plan["erase_outbox_message_text_ids"]:
            row = conn.execute(
                "SELECT trade_id FROM trade_notifications WHERE id=? AND status='sent' "
                "AND sent_at_utc<=? AND message_text!=''",
                (notification_id, plan["cutoffs_utc"]["outbox_text_45_days"]),
            ).fetchone()
            if row is None or _is_held(conn, "trade_notification", notification_id, row["trade_id"]):
                continue
            cur = conn.execute(
                "UPDATE trade_notifications SET message_text='' "
                "WHERE id=? AND status='sent' AND sent_at_utc<=? AND message_text!=''",
                (notification_id, plan["cutoffs_utc"]["outbox_text_45_days"]),
            )
            erased_text += cur.rowcount
        deleted_metadata = 0
        for notification_id in plan["delete_outbox_metadata_ids"]:
            row = conn.execute(
                "SELECT trade_id,status,sent_at_utc,message_text FROM trade_notifications WHERE id=?",
                (notification_id,),
            ).fetchone()
            if (row is None or row["status"] != "sent" or not row["sent_at_utc"]
                    or row["sent_at_utc"] > plan["cutoffs_utc"]["outbox_metadata_365_days"]
                    or row["message_text"]):
                continue
            if _is_held(conn, "trade_notification", notification_id, row["trade_id"]):
                continue
            cur = conn.execute(
                "DELETE FROM trade_notifications WHERE id=? AND status='sent' "
                "AND sent_at_utc<=? AND message_text=''",
                (notification_id, plan["cutoffs_utc"]["outbox_metadata_365_days"]),
            )
            deleted_metadata += cur.rowcount

        minimized_profiles = 0
        for user_id in plan["minimize_customer_profile_ids"]:
            if _has_related_profile_hold(conn, user_id):
                continue
            active_subscription = conn.execute(
                "SELECT 1 FROM subscriptions WHERE telegram_id=? AND status='active' "
                "AND ends_at_utc>? LIMIT 1", (user_id, _iso(instant))
            ).fetchone()
            unresolved_payment = conn.execute(
                "SELECT 1 FROM payment_requests WHERE telegram_id=? "
                "AND status IN ('pending','needs_review','verified_waiting_owner') LIMIT 1",
                (user_id,),
            ).fetchone()
            unresolved_vip = conn.execute(
                "SELECT 1 FROM vip_memberships WHERE telegram_id=? "
                "AND (status IN ('pending_invite','joined','manual_review') OR invite_link IS NOT NULL) "
                "UNION ALL SELECT 1 FROM vip_membership_actions WHERE telegram_id=? "
                "AND status IN ('pending','sending','link_created','retryable','uncertain','dead') LIMIT 1",
                (user_id, user_id),
            ).fetchone()
            if active_subscription or unresolved_payment or unresolved_vip:
                continue
            cur = conn.execute(
                "UPDATE users SET username=NULL,first_name=NULL,last_name=NULL,updated_at=? "
                "WHERE telegram_id=?",
                (_iso(instant), user_id),
            )
            minimized_profiles += cur.rowcount

        deactivated_discount_codes = 0
        for code_id in plan["deactivate_discount_code_ids"]:
            if _is_held(conn, "discount_code", code_id):
                continue
            cur = conn.execute(
                "UPDATE discount_codes SET is_active=0 WHERE id=? AND is_active=1 "
                "AND ((ends_at_utc IS NOT NULL AND ends_at_utc<=?) "
                "OR (max_uses IS NOT NULL AND uses_count>=max_uses))",
                (code_id, _iso(instant)),
            )
            deactivated_discount_codes += cur.rowcount

        cleared_vip_invites = 0
        for telegram_id in plan["clear_expired_vip_membership_invite_ids"]:
            if _is_held(conn, "vip_membership", telegram_id):
                continue
            cur = conn.execute(
                "UPDATE vip_memberships SET invite_link=NULL,updated_at_utc=? "
                "WHERE telegram_id=? AND invite_link IS NOT NULL "
                "AND invite_expires_at_utc IS NOT NULL AND invite_expires_at_utc<=? "
                "AND status IN ('joined','removed')",
                (_iso(instant), telegram_id, _iso(instant)),
            )
            cleared_vip_invites += cur.rowcount
        for action_id in plan["clear_expired_vip_action_invite_ids"]:
            row = conn.execute(
                "SELECT telegram_id FROM vip_membership_actions WHERE id=?",
                (action_id,),
            ).fetchone()
            if row is None or _is_held(conn, "vip_membership_action", action_id):
                continue
            cur = conn.execute(
                "UPDATE vip_membership_actions SET invite_link=NULL "
                "WHERE id=? AND status='done' AND invite_link IS NOT NULL "
                "AND invite_expires_at_utc IS NOT NULL AND invite_expires_at_utc<=?",
                (action_id, _iso(instant)),
            )
            cleared_vip_invites += cur.rowcount

        deleted_trades = 0
        for trade_id in plan["delete_closed_trade_ids"]:
            # Recheck the state and dependencies under the same write transaction.
            row = conn.execute(
                "SELECT status,closed_at_utc FROM trades WHERE id=?", (trade_id,)
            ).fetchone()
            if row is None or row["status"] not in {"closed", "cancelled_maintenance"}:
                continue
            if _is_held(conn, "trade", trade_id):
                continue
            if conn.execute(
                "SELECT 1 FROM trade_notifications WHERE trade_id=? LIMIT 1", (trade_id,)
            ).fetchone():
                continue
            conn.execute("DELETE FROM trade_events WHERE trade_id=?", (trade_id,))
            conn.execute("DELETE FROM trade_publications WHERE trade_id=?", (trade_id,))
            cur = conn.execute(
                "DELETE FROM trades WHERE id=? AND status IN ('closed','cancelled_maintenance')",
                (trade_id,),
            )
            deleted_trades += cur.rowcount
        summary = {
            "outbox_message_text_erased": erased_text,
            "outbox_metadata_deleted": deleted_metadata,
            "closed_trades_deleted": deleted_trades,
            "customer_profiles_minimized": minimized_profiles,
            "expired_vip_invite_urls_cleared": cleared_vip_invites,
            "discount_codes_deactivated": deactivated_discount_codes,
        }
        conn.execute(
            "INSERT INTO retention_runs(mode,started_at_utc,finished_at_utc,summary_json) "
            "VALUES('test_apply',?,?,?)",
            (_iso(instant), _iso(instant), json.dumps(summary, sort_keys=True)),
        )
        return {"applied": True, "environment": "test", **summary}

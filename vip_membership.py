"""VIP Telegram membership action worker.

Uses join-request invite links bound to an intended Telegram user in the local
database. Forwarded links do not grant access: only the subscriber whose ID
matches the stored invite is approved. This module is not started by bot.py yet.
"""
from __future__ import annotations

import asyncio
import json
import uuid
from datetime import datetime, timedelta, timezone
from typing import Optional, Any

import admin_database
from config import VIP_CHANNEL

UTC=timezone.utc
MAX_ATTEMPTS=8
MAX_BACKOFF_SECONDS=3600
_SAFE_EXCEPTION_TYPES={"RetryAfter","Forbidden","BadRequest","ChatMigrated","RuntimeError","TimeoutError","ConnectionError","TimedOut","NetworkError","TelegramError"}
_SAFE_ERROR_PREFIXES={
    "private invite delivery failed",
    "invite-link creation outcome unknown",
    "membership removal failed",
}


def _safe_membership_error(error: Any) -> str:
    """Persist only a known exception class or a fixed generic label."""
    if isinstance(error,str):
        prefix,separator,suffix=error.partition(": ")
        if separator and prefix in _SAFE_ERROR_PREFIXES and suffix in _SAFE_EXCEPTION_TYPES:
            return f"{suffix}: Telegram membership operation failed"
    return "Telegram membership operation failed; inspect protected operational logs"


def _now() -> datetime:
    return datetime.now(UTC)


def _iso(value: datetime) -> str:
    return value.astimezone(UTC).isoformat()


def _parse_utc(value: str) -> datetime:
    parsed=datetime.fromisoformat(value.replace("Z","+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("Timestamp must include timezone")
    return parsed.astimezone(UTC)


def _channel_id() -> int:
    try:
        return int(VIP_CHANNEL)
    except (TypeError,ValueError):
        raise RuntimeError("VIP_CHANNEL must be a numeric Telegram chat ID")


def claim_next_action(*, db_path: Optional[str]=None, lease_seconds: int=90) -> Optional[dict]:
    if type(lease_seconds) is not int or not 15 <= lease_seconds <= 900:
        raise ValueError("lease_seconds must be between 15 and 900")
    now=_now()
    now_text=_iso(now)
    lease=_iso(now+timedelta(seconds=lease_seconds))
    with admin_database.connect(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        expired=conn.execute("""SELECT id,action_type FROM vip_membership_actions
            WHERE status IN ('sending','link_created')
              AND (lease_until_utc IS NULL OR lease_until_utc<=?)""",(now_text,)).fetchall()
        for row in expired:
            if row["action_type"]=="create_invite":
                # The worker may have died before, during, or after Telegram
                # accepted the private message. A known invite link does not
                # prove whether the message was delivered; quarantine it.
                status="uncertain"
                error="worker lease expired during private invite delivery; outcome unknown"
            else:
                status="retryable"
                error="worker lease expired during membership removal"
            conn.execute("""UPDATE vip_membership_actions SET status=?,claim_token=NULL,
                lease_until_utc=NULL,last_error=? WHERE id=? AND status IN ('sending','link_created')""",
                (status,error,row["id"]))
        # Invite delivery is never reclaimed automatically after a worker
        # lease expires. Only an owner-reviewed retry can move it to retryable.
        candidates=conn.execute("""SELECT * FROM vip_membership_actions
            WHERE status IN ('pending','retryable')
            ORDER BY id""").fetchall()
        row=None
        for candidate in candidates:
            try:
                if _parse_utc(candidate["available_at_utc"])<=now:
                    row=candidate
                    break
            except (TypeError,ValueError):
                continue
        if row is None:
            return None
        token=uuid.uuid4().hex
        cur=conn.execute("""UPDATE vip_membership_actions SET status='sending',
            attempts=attempts+1,claim_token=?,lease_until_utc=?
            WHERE id=? AND status IN ('pending','retryable')""",
            (token,lease,row["id"]))
        if cur.rowcount!=1:
            return None
        claimed=conn.execute("SELECT * FROM vip_membership_actions WHERE id=?",(row["id"],)).fetchone()
        return dict(claimed)


def _mark_done(action: dict, *, db_path: Optional[str]=None) -> bool:
    with admin_database.connect(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        cur=conn.execute("""UPDATE vip_membership_actions SET status='done',
            completed_at_utc=?,claim_token=NULL,lease_until_utc=NULL,last_error=NULL
            WHERE id=? AND status='sending' AND claim_token=?""",
            (_iso(_now()),action["id"],action["claim_token"]))
        return cur.rowcount==1


def _mark_uncertain(action: dict, error: str, *, db_path: Optional[str]=None) -> bool:
    with admin_database.connect(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        cur=conn.execute("""UPDATE vip_membership_actions SET status='uncertain',
            last_error=?,claim_token=NULL,lease_until_utc=NULL
            WHERE id=? AND status IN ('sending','link_created') AND claim_token=?""",
            (_safe_membership_error(error),action["id"],action["claim_token"]))
        return cur.rowcount==1


def _mark_retryable(action: dict, error: str, *, db_path: Optional[str]=None) -> bool:
    with admin_database.connect(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        row=conn.execute("""SELECT attempts FROM vip_membership_actions
            WHERE id=? AND status IN ('sending','link_created') AND claim_token=?""",
            (action["id"],action["claim_token"])).fetchone()
        if row is None:
            return False
        attempts=int(row["attempts"])
        if attempts>=MAX_ATTEMPTS:
            status="dead"
            available=_iso(_now())
        else:
            status="retryable"
            delay=min(30*(2**max(0,attempts-1)),MAX_BACKOFF_SECONDS)
            available=_iso(_now()+timedelta(seconds=delay))
        cur=conn.execute("""UPDATE vip_membership_actions SET status=?,
            available_at_utc=?,last_error=?,claim_token=NULL,lease_until_utc=NULL
            WHERE id=? AND status IN ('sending','link_created') AND claim_token=?""",
            (status,available,_safe_membership_error(error),action["id"],action["claim_token"]))
        return cur.rowcount==1


def _defer_action_until(action: dict, starts_at: datetime, *, db_path: Optional[str]=None) -> bool:
    """Release a claimed invite action until its subscription actually starts."""
    with admin_database.connect(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        cur=conn.execute("""UPDATE vip_membership_actions SET status='retryable',
            available_at_utc=?,claim_token=NULL,lease_until_utc=NULL,
            last_error='subscription has not started yet'
            WHERE id=? AND status='sending' AND claim_token=?""",
            (_iso(starts_at),action["id"],action["claim_token"]))
        return cur.rowcount==1


def _mark_dead(action: dict, error: str, *, db_path: Optional[str]=None) -> bool:
    with admin_database.connect(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        cur=conn.execute("""UPDATE vip_membership_actions SET status='dead',
            last_error=?,claim_token=NULL,lease_until_utc=NULL
            WHERE id=? AND status IN ('sending','link_created') AND claim_token=?""",
            (_safe_membership_error(error),action["id"],action["claim_token"]))
        return cur.rowcount==1


async def _process_invite(bot: Any, action: dict, *, db_path: Optional[str]=None) -> str:
    channel=_channel_id()
    with admin_database.connect(db_path) as conn:
        sub=conn.execute("""SELECT s.status,s.starts_at_utc,s.ends_at_utc,u.is_blocked
            FROM subscriptions s JOIN users u ON u.telegram_id=s.telegram_id
            WHERE s.id=? AND s.telegram_id=?""",(action["subscription_id"],action["telegram_id"])).fetchone()
        if sub is not None and bool(sub["is_blocked"]):
            _mark_done(action,db_path=db_path)
            if action.get("invite_link"):
                try:
                    await bot.revoke_chat_invite_link(chat_id=channel,invite_link=action["invite_link"])
                except Exception:
                    pass
            return "skipped_blocked_account"
        if sub is None or sub["status"]!="active" or _parse_utc(sub["ends_at_utc"])<=_now():
            # A previously-created link may be present when an owner-authorized
            # retry reaches this branch after cancellation/expiry. Revoke it
            # before completing the action; never leave a stale bearer-like URL
            # active merely because the subscription is no longer eligible.
            revoke_failed=False
            stale_link=action.get("invite_link")
            if stale_link:
                try:
                    await bot.revoke_chat_invite_link(
                        chat_id=channel,invite_link=stale_link)
                except Exception:
                    revoke_failed=True
            with admin_database.connect(db_path) as conn:
                conn.execute("BEGIN IMMEDIATE")
                if revoke_failed:
                    # Keep the action visible to the owner's uncertain-invite
                    # queue; marking it done would hide an unreconciled live URL.
                    conn.execute("""UPDATE vip_membership_actions SET status='uncertain',
                        completed_at_utc=NULL,claim_token=NULL,lease_until_utc=NULL,
                        last_error='inactive subscription; invite link revocation requires manual review'
                        WHERE id=? AND claim_token=?""",
                        (action["id"],action["claim_token"]))
                    conn.execute("""UPDATE vip_memberships SET status=CASE
                        WHEN status='pending_invite' THEN 'manual_review' ELSE status END,
                        last_error='inactive subscription; invite link revocation requires manual review',
                        updated_at_utc=? WHERE telegram_id=? AND invite_link=?""",
                        (_iso(_now()),action["telegram_id"],stale_link))
                else:
                    conn.execute("""UPDATE vip_membership_actions SET status='done',
                        completed_at_utc=?,claim_token=NULL,lease_until_utc=NULL,last_error=NULL,
                        invite_link=NULL,invite_expires_at_utc=NULL
                        WHERE id=? AND claim_token=?""",
                        (_iso(_now()),action["id"],action["claim_token"]))
                    if stale_link:
                        conn.execute("""UPDATE vip_memberships SET invite_link=NULL,
                            invite_expires_at_utc=NULL,updated_at_utc=?
                            WHERE telegram_id=? AND invite_link=?""",
                            (_iso(_now()),action["telegram_id"],stale_link))
            return ("skipped_inactive_subscription_revoke_failed"
                    if revoke_failed else "skipped_inactive_subscription")
        starts_at=_parse_utc(sub["starts_at_utc"])
        if starts_at>_now():
            _defer_action_until(action,starts_at,db_path=db_path)
            return "scheduled"
        member=conn.execute("SELECT status FROM vip_memberships WHERE telegram_id=?",(action["telegram_id"],)).fetchone()
    if member and member["status"]=="joined":
        with admin_database.connect(db_path) as conn:
            conn.execute("UPDATE vip_memberships SET subscription_id=?,updated_at_utc=? WHERE telegram_id=?",
                (action["subscription_id"],_iso(_now()),action["telegram_id"]))
        _mark_done(action,db_path=db_path)
        return "already_joined"
    invite_link=action.get("invite_link")
    if invite_link:
        saved_expiry=action.get("invite_expires_at_utc")
        try:
            if not saved_expiry:
                raise ValueError("missing invite expiry")
            saved_expiry_dt=_parse_utc(saved_expiry)
        except (TypeError,ValueError):
            _mark_uncertain(action,"saved invite expiry is missing or invalid",db_path=db_path)
            return "uncertain"
        if saved_expiry_dt<=_now():
            # Telegram already enforces this link's expiry. Clear the expired
            # bearer URL under the current lease before creating a fresh link.
            # Do not resend an expired URL and do not treat unknown expiry as safe.
            with admin_database.connect(db_path) as conn:
                conn.execute("BEGIN IMMEDIATE")
                cur=conn.execute("""UPDATE vip_membership_actions SET invite_link=NULL,
                    invite_expires_at_utc=NULL WHERE id=? AND status='sending'
                    AND claim_token=?""",(action["id"],action["claim_token"]))
                if cur.rowcount!=1:
                    return "claim_lost"
                conn.execute("""UPDATE vip_memberships SET invite_link=NULL,
                    invite_expires_at_utc=NULL,updated_at_utc=?
                    WHERE telegram_id=? AND invite_link=?""",
                    (_iso(_now()),action["telegram_id"],invite_link))
            action["invite_link"]=None
            action["invite_expires_at_utc"]=None
            invite_link=None
    expires=_now()+timedelta(hours=24)
    if not invite_link:
        try:
            created=await bot.create_chat_invite_link(
                chat_id=channel,
                creates_join_request=True,
                expire_date=expires,
                name=f"GOLD AI VIP {action['telegram_id']}",
            )
            invite_link=getattr(created,"invite_link",None)
            if not isinstance(invite_link,str) or not invite_link.startswith("https://t.me/"):
                raise ValueError("Telegram returned an invalid invite link")
        except Exception as exc:
            _mark_uncertain(action,f"invite-link creation outcome unknown: {type(exc).__name__}",db_path=db_path)
            return "uncertain"
        stale=False
        with admin_database.connect(db_path) as conn:
            conn.execute("BEGIN IMMEDIATE")
            owned=conn.execute("""SELECT 1 FROM vip_membership_actions
                WHERE id=? AND status='sending' AND claim_token=?""",
                (action["id"],action["claim_token"])).fetchone()
            current=conn.execute("""SELECT s.status,s.starts_at_utc,s.ends_at_utc,u.is_blocked
                FROM subscriptions s JOIN users u ON u.telegram_id=s.telegram_id
                WHERE s.id=? AND s.telegram_id=?""",
                (action["subscription_id"],action["telegram_id"])).fetchone()
            blocked=bool(current and current["is_blocked"])
            authorized=bool(current and not blocked and current["status"]=="active"
                and _parse_utc(current["starts_at_utc"])<=_now()
                and _parse_utc(current["ends_at_utc"])>_now())
            if not owned or not authorized:
                stale=True
                if owned:
                    # Persist the newly-created bearer URL as uncertain before
                    # attempting revocation. If Telegram revocation fails, the
                    # owner must still be able to inspect and revoke this link.
                    conn.execute("""UPDATE vip_membership_actions SET status='uncertain',
                        completed_at_utc=NULL,claim_token=NULL,lease_until_utc=NULL,
                        invite_link=?,invite_expires_at_utc=?,last_error=?
                        WHERE id=? AND status='sending' AND claim_token=?""",
                        (invite_link,_iso(expires),
                         "account blocked while invite link was being created; revocation requires review" if blocked
                         else "subscription changed while invite link was being created; revocation requires review",
                         action["id"],action["claim_token"]))
                else:
                    # A concurrent lease transition may already have quarantined
                    # this action. Preserve the orphaned URL only in that
                    # uncertain state; never overwrite a newer active claim.
                    conn.execute("""UPDATE vip_membership_actions SET invite_link=?,
                        invite_expires_at_utc=?,last_error=?
                        WHERE id=? AND action_type='create_invite' AND status='uncertain'
                          AND invite_link IS NULL""",
                        (invite_link,_iso(expires),
                         "invite creation completed after claim loss; revocation requires review",
                         action["id"]))
            else:
                conn.execute("""UPDATE vip_membership_actions SET status='link_created',
                    invite_link=?,invite_expires_at_utc=?,lease_until_utc=?
                    WHERE id=? AND status='sending' AND claim_token=?""",
                    (invite_link,_iso(expires),_iso(_now()+timedelta(seconds=90)),action["id"],action["claim_token"]))
                conn.execute("""INSERT INTO vip_memberships(
                    telegram_id,subscription_id,invite_link,invite_expires_at_utc,status,updated_at_utc
                ) VALUES(?,?,?,?, 'pending_invite',?)
                ON CONFLICT(telegram_id) DO UPDATE SET
                    subscription_id=excluded.subscription_id,
                    invite_link=excluded.invite_link,
                    invite_expires_at_utc=excluded.invite_expires_at_utc,
                    status='pending_invite',joined_at_utc=NULL,removed_at_utc=NULL,
                    last_error=NULL,updated_at_utc=excluded.updated_at_utc""",
                (action["telegram_id"],action["subscription_id"],invite_link,_iso(expires),_iso(_now())))
        if stale:
            revoked=False
            try:
                await bot.revoke_chat_invite_link(chat_id=channel,invite_link=invite_link)
                revoked=True
            except Exception:
                revoked=False
            if revoked:
                # Clear the quarantined bearer URL only after Telegram confirms
                # revocation. A failed revoke remains owner-visible as uncertain.
                with admin_database.connect(db_path) as conn:
                    conn.execute("BEGIN IMMEDIATE")
                    conn.execute("""UPDATE vip_membership_actions SET status='done',
                        completed_at_utc=?,claim_token=NULL,lease_until_utc=NULL,
                        invite_link=NULL,invite_expires_at_utc=NULL,last_error=NULL
                        WHERE id=? AND action_type='create_invite' AND status='uncertain'
                          AND invite_link=?""",
                        (_iso(_now()),action["id"],invite_link))
            return ("skipped_blocked_account" if blocked else "skipped_inactive_subscription") if revoked else "revocation_requires_manual_review"
        action["invite_link"]=invite_link
    # Revalidate both the durable claim and account status immediately before
    # the private Telegram send. A concurrent owner block invalidates the claim.
    with admin_database.connect(db_path) as conn:
        gate=conn.execute("""SELECT a.status,a.claim_token,u.is_blocked
            FROM vip_membership_actions a JOIN users u ON u.telegram_id=a.telegram_id
            WHERE a.id=? AND a.telegram_id=?""",
            (action["id"],action["telegram_id"])).fetchone()
    if gate is None or gate["status"] not in {"sending","link_created"} or gate["claim_token"]!=action["claim_token"] or bool(gate["is_blocked"]):
        try:
            await bot.revoke_chat_invite_link(chat_id=channel,invite_link=invite_link)
        except Exception:
            pass
        _mark_done(action,db_path=db_path)
        return "skipped_blocked_account" if gate and gate["is_blocked"] else "claim_lost"
    try:
        await bot.send_message(
            chat_id=action["telegram_id"],
            text=("تم تأكيد اشتراكك في GOLD AI ELITE.\n"
                  "استخدم الرابط التالي لطلب الانضمام إلى مجموعة VIP.\n"
                  "سيتم قبول طلب الانضمام لحسابك فقط.\n"
                  f"{invite_link}"),
        )
    except Exception as exc:
        kind=type(exc).__name__
        reason=f"private invite delivery failed: {kind}"
        if kind=="RetryAfter":
            _mark_retryable(action,reason,db_path=db_path)
            return "retryable"
        if kind in {"Forbidden","BadRequest","ChatMigrated"}:
            _mark_dead(action,reason,db_path=db_path)
            return "dead"
        # The message may have reached Telegram even when the client raised.
        # Preserve the same invite but never resend an ambiguous delivery.
        _mark_uncertain(action,reason,db_path=db_path)
        return "uncertain"
    # Re-check after Telegram delivery: a cancellation/expiry that raced
    # the network call must revoke the invite and clear the stale membership.
    stale=False
    with admin_database.connect(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        current=conn.execute("""SELECT s.status,s.starts_at_utc,s.ends_at_utc,u.is_blocked
            FROM subscriptions s JOIN users u ON u.telegram_id=s.telegram_id
            WHERE s.id=? AND s.telegram_id=?""",
            (action["subscription_id"],action["telegram_id"])).fetchone()
        blocked=bool(current and current["is_blocked"])
        authorized=bool(current and not blocked and current["status"]=="active"
            and _parse_utc(current["starts_at_utc"])<=_now()
            and _parse_utc(current["ends_at_utc"])>_now())
        if not authorized:
            stale=True
            conn.execute("""UPDATE vip_membership_actions SET status='done',
                completed_at_utc=?,claim_token=NULL,lease_until_utc=NULL,
                last_error=? WHERE id=? AND status IN ('sending','link_created') AND claim_token=?""",
                (_iso(_now()),
                 "account blocked during invite delivery" if blocked else "subscription became inactive during invite delivery",
                 action["id"],action["claim_token"]))
            conn.execute("""UPDATE vip_memberships SET status='removed',invite_link=NULL,
                invite_expires_at_utc=NULL,updated_at_utc=?
                WHERE telegram_id=? AND subscription_id=? AND invite_link=?""",
                (_iso(_now()),action["telegram_id"],action["subscription_id"],invite_link))
        else:
            cur=conn.execute("""UPDATE vip_membership_actions SET status='done',
                completed_at_utc=?,claim_token=NULL,lease_until_utc=NULL,last_error=NULL
                WHERE id=? AND status IN ('sending','link_created') AND claim_token=?""",
                (_iso(_now()),action["id"],action["claim_token"]))
    if stale:
        try:
            await bot.revoke_chat_invite_link(chat_id=channel,invite_link=invite_link)
        except Exception:
            pass
        return "skipped_blocked_account" if blocked else "skipped_inactive_subscription"
    return "invite_sent" if cur.rowcount==1 else "claim_lost"


async def _process_remove(bot: Any, action: dict, *, db_path: Optional[str]=None) -> str:
    channel=_channel_id()
    now=_now()
    # A block-generated removal remains authoritative even if the owner clears
    # the block flag before this queued action reaches Telegram.
    block_suspension=":blocked:" in str(action.get("action_key",""))
    with admin_database.connect(db_path) as conn:
        user=conn.execute("SELECT is_blocked FROM users WHERE telegram_id=?",(action["telegram_id"],)).fetchone()
        blocked=bool(user and user["is_blocked"])
        active=conn.execute("""SELECT id FROM subscriptions
            WHERE telegram_id=? AND status='active'
              AND starts_at_utc<=? AND ends_at_utc>?
            ORDER BY ends_at_utc DESC LIMIT 1""",
            (action["telegram_id"],_iso(now),_iso(now))).fetchone()
        if active is not None and not blocked and not block_suspension:
            conn.execute("UPDATE vip_memberships SET subscription_id=?,updated_at_utc=? WHERE telegram_id=?",
                (active["id"],_iso(now),action["telegram_id"]))
            cur=conn.execute("""UPDATE vip_membership_actions SET status='done',
                completed_at_utc=?,claim_token=NULL,lease_until_utc=NULL,last_error=NULL
                WHERE id=? AND status='sending' AND claim_token=?""",
                (_iso(now),action["id"],action["claim_token"]))
            return "skipped_active_subscription" if cur.rowcount==1 else "claim_lost"
        # Revoke all known invite links before removing access; this also prevents stale links after expiry.
        links=conn.execute("""SELECT invite_link FROM vip_membership_actions
            WHERE telegram_id=? AND invite_link IS NOT NULL
            UNION SELECT invite_link FROM vip_memberships
            WHERE telegram_id=? AND invite_link IS NOT NULL""",
            (action["telegram_id"],action["telegram_id"])).fetchall()
    revoke_failed=False
    for link_row in links:
        try:
            await bot.revoke_chat_invite_link(chat_id=channel,invite_link=link_row["invite_link"])
        except Exception:
            revoke_failed=True
    try:
        await bot.ban_chat_member(chat_id=channel,user_id=action["telegram_id"])
        await bot.unban_chat_member(chat_id=channel,user_id=action["telegram_id"],only_if_banned=True)
    except Exception as exc:
        _mark_retryable(action,f"membership removal failed: {type(exc).__name__}",db_path=db_path)
        return "retryable"
    with admin_database.connect(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        user=conn.execute("SELECT is_blocked FROM users WHERE telegram_id=?",(action["telegram_id"],)).fetchone()
        blocked=bool(user and user["is_blocked"])
        active=conn.execute("""SELECT id FROM subscriptions
            WHERE telegram_id=? AND status='active'
              AND starts_at_utc<=? AND ends_at_utc>?
            ORDER BY ends_at_utc DESC LIMIT 1""",
            (action["telegram_id"],_iso(_now()),_iso(_now()))).fetchone()
        if active is not None and not blocked and not block_suspension:
            conn.execute("""UPDATE vip_memberships SET status='removed',subscription_id=?,
                removed_at_utc=?,invite_link=NULL,invite_expires_at_utc=NULL,
                last_error='active subscription detected after removal; re-invite queued',
                updated_at_utc=? WHERE telegram_id=?""",
                (active["id"],_iso(_now()),_iso(_now()),action["telegram_id"]))
            conn.execute("""INSERT OR IGNORE INTO vip_membership_actions(
                action_key,subscription_id,telegram_id,action_type,status,available_at_utc
            ) VALUES(?,?,?,'create_invite','pending',?)""",
                (f"vip:{active['id']}:post_removal_reinvite",active["id"],
                 action["telegram_id"],_iso(_now())))
        else:
            conn.execute("""UPDATE vip_memberships SET status='removed',removed_at_utc=?,
                invite_link=NULL,invite_expires_at_utc=NULL,last_error=?,updated_at_utc=?
                WHERE telegram_id=?""",
                (_iso(_now()),"owner block suspended VIP access; explicit reactivation required" if block_suspension else ("account remains blocked; VIP access suspended" if blocked else None),
                 _iso(_now()),action["telegram_id"]))
        cur=conn.execute("""UPDATE vip_membership_actions SET status='done',
            completed_at_utc=?,claim_token=NULL,lease_until_utc=NULL,last_error=?
            WHERE id=? AND status='sending' AND claim_token=?""",
            (_iso(_now()),"one or more invite links could not be revoked" if revoke_failed else None,
             action["id"],action["claim_token"]))
        if cur.rowcount!=1:
            return "claim_lost"
        if blocked or block_suspension:
            return "removed_blocked_account" if not revoke_failed else "removed_blocked_account_link_revoke_warning"
        return "reinvite_queued_after_race" if active is not None else "removed"


async def process_next_action(bot: Any, *, db_path: Optional[str]=None) -> Optional[dict]:
    action=claim_next_action(db_path=db_path)
    if action is None:
        return None
    if action["action_type"]=="create_invite":
        outcome=await _process_invite(bot,action,db_path=db_path)
    else:
        outcome=await _process_remove(bot,action,db_path=db_path)
    return {"action_id":action["id"],"outcome":outcome}


async def handle_chat_join_request(update: Any, context: Any, *, db_path: Optional[str]=None) -> bool:
    request=getattr(update,"chat_join_request",None)
    if request is None:
        return False
    channel=_channel_id()
    user_id=int(request.from_user.id)
    chat_id=int(request.chat.id)
    invite_obj=getattr(request,"invite_link",None)
    invite_link=getattr(invite_obj,"invite_link",None) if invite_obj else None
    bot=context.bot
    valid=False
    if chat_id==channel and isinstance(invite_link,str):
        now_dt=_now()
        with admin_database.connect(db_path) as conn:
            row=conn.execute("""SELECT m.*,s.status AS subscription_status,
                s.starts_at_utc,s.ends_at_utc,u.is_blocked FROM vip_memberships m
                JOIN subscriptions s ON s.id=m.subscription_id
                JOIN users u ON u.telegram_id=m.telegram_id
                WHERE m.invite_link=? AND m.telegram_id=?""",(invite_link,user_id)).fetchone()
            try:
                valid=bool(row and not row["is_blocked"] and row["status"]=="pending_invite"
                    and row["subscription_status"]=="active"
                    and _parse_utc(row["starts_at_utc"])<=now_dt
                    and _parse_utc(row["ends_at_utc"])>now_dt
                    and row["invite_expires_at_utc"]
                    and _parse_utc(row["invite_expires_at_utc"])>now_dt)
            except (TypeError,ValueError):
                valid=False
    if valid:
        approved_at=_now()
        subscription_id=int(row["subscription_id"])
        await bot.approve_chat_join_request(chat_id=channel,user_id=user_id)
        still_authorized=False
        checked_at=_now()
        with admin_database.connect(db_path) as conn:
            conn.execute("BEGIN IMMEDIATE")
            user=conn.execute("SELECT is_blocked FROM users WHERE telegram_id=?",(user_id,)).fetchone()
            blocked=bool(user and user["is_blocked"])
            active=conn.execute("""SELECT id FROM subscriptions
                WHERE telegram_id=? AND status='active'
                  AND starts_at_utc<=? AND ends_at_utc>?
                ORDER BY ends_at_utc DESC LIMIT 1""",
                (user_id,_iso(checked_at),_iso(checked_at))).fetchone()
            if active is not None and not blocked:
                still_authorized=True
                conn.execute("""UPDATE vip_memberships SET subscription_id=?,
                    status='joined',joined_at_utc=?,removed_at_utc=NULL,
                    updated_at_utc=?,last_error=NULL
                    WHERE telegram_id=? AND invite_link=?""",
                    (active["id"],_iso(approved_at),_iso(checked_at),user_id,invite_link))
            else:
                conn.execute("""UPDATE vip_memberships SET status='manual_review',
                    last_error=?,updated_at_utc=? WHERE telegram_id=? AND invite_link=?""",
                    ("blocked account detected after join approval; removal queued" if blocked else "inactive subscription detected after join approval; removal queued",
                     _iso(checked_at),user_id,invite_link))
                # Approval already reached Telegram. Reuse a pending removal
                # queued by cancellation/expiry; otherwise queue a new event.
                # A removal already in flight may have kicked before this
                # approval, so it must not be treated as sufficient.
                pending_removal=conn.execute("""SELECT 1 FROM vip_membership_actions
                    WHERE telegram_id=? AND action_type='remove_member'
                      AND status='pending' LIMIT 1""",(user_id,)).fetchone()
                if pending_removal is None:
                    conn.execute("""INSERT INTO vip_membership_actions(
                        action_key,subscription_id,telegram_id,action_type,status,available_at_utc
                    ) VALUES(?,?,?,'remove_member','pending',?)""",
                        (f"vip:{subscription_id}:post-approval-remove:{uuid.uuid4().hex}",
                         subscription_id,user_id,_iso(checked_at)))
        try:
            await bot.revoke_chat_invite_link(chat_id=channel,invite_link=invite_link)
        except Exception:
            # Join authorization is bound to the exact user and DB state. The
            # revoked/expired link is still checked on every later request.
            pass
        return still_authorized
    await bot.decline_chat_join_request(chat_id=chat_id,user_id=user_id)
    return False


def list_uncertain_invite_actions(owner_telegram_id: int, *, limit: int=50,
                                  db_path: Optional[str]=None) -> list[dict]:
    """Owner-only list for VIP private-message outcomes requiring reconciliation."""
    if type(owner_telegram_id) is not int or owner_telegram_id<=0:
        raise PermissionError("Owner authentication required")
    if type(limit) is not int or not 1<=limit<=100:
        raise ValueError("limit must be between 1 and 100")
    with admin_database.connect(db_path) as conn:
        owner=conn.execute("""SELECT 1 FROM admins
            WHERE telegram_id=? AND role='owner' AND is_active=1""",
            (owner_telegram_id,)).fetchone()
        if owner is None:
            raise PermissionError("Owner access required")
        rows=conn.execute("""SELECT a.id,a.subscription_id,a.telegram_id,a.status,
            a.invite_link,a.invite_expires_at_utc,a.last_error,a.attempts,
            u.username,u.first_name,u.last_name,s.status AS subscription_status,
            s.starts_at_utc,s.ends_at_utc
            FROM vip_membership_actions a
            LEFT JOIN users u ON u.telegram_id=a.telegram_id
            LEFT JOIN subscriptions s ON s.id=a.subscription_id
            WHERE a.action_type='create_invite' AND a.status='uncertain'
              AND COALESCE(u.is_blocked,0)=0
            ORDER BY a.id LIMIT ?""",(limit,)).fetchall()
        return [dict(row) for row in rows]


def reconcile_uncertain_invite(owner_telegram_id: int, action_id: int,
                                decision: str, reason: str, *,
                                db_path: Optional[str]=None) -> dict:
    """Owner explicitly confirms delivery or authorizes one retry after inspection."""
    if type(owner_telegram_id) is not int or owner_telegram_id<=0:
        raise PermissionError("Owner authentication required")
    if type(action_id) is not int or action_id<=0:
        raise ValueError("Invalid VIP action ID")
    if decision not in {"delivered","retry"}:
        raise ValueError("decision must be delivered or retry")
    if not isinstance(reason,str) or not reason.strip() or len(reason.strip())>500:
        raise ValueError("A reconciliation reason of 1–500 characters is required")
    now=_now()
    with admin_database.connect(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        owner=conn.execute("""SELECT 1 FROM admins
            WHERE telegram_id=? AND role='owner' AND is_active=1""",
            (owner_telegram_id,)).fetchone()
        if owner is None:
            raise PermissionError("Owner access required")
        action=conn.execute("""SELECT * FROM vip_membership_actions
            WHERE id=? AND action_type='create_invite' AND status='uncertain'""",
            (action_id,)).fetchone()
        if action is None:
            raise ValueError("Uncertain VIP invite action not found")
        if not action["invite_link"]:
            raise ValueError("Invite-link creation itself is uncertain; manual Telegram inspection/revocation is required")
        if not action["invite_expires_at_utc"] or _parse_utc(action["invite_expires_at_utc"])<=now:
            raise ValueError("Invite link has expired; create a new owner-reviewed action instead of resending it")
        sub=conn.execute("""SELECT s.status,s.starts_at_utc,s.ends_at_utc,u.is_blocked
            FROM subscriptions s JOIN users u ON u.telegram_id=s.telegram_id
            WHERE s.id=? AND s.telegram_id=?""",
            (action["subscription_id"],action["telegram_id"])).fetchone()
        if sub is not None and bool(sub["is_blocked"]):
            raise PermissionError("Blocked accounts cannot receive or retry VIP invitations")
        if (sub is None or sub["status"]!="active"
                or _parse_utc(sub["starts_at_utc"])>now
                or _parse_utc(sub["ends_at_utc"])<=now):
            raise ValueError("Subscription is not currently active; reconcile subscription state first")
        if decision=="delivered":
            status="done"
            completed=_iso(now)
            available=action["available_at_utc"]
            error=None
        else:
            status="retryable"
            completed=None
            available=_iso(now)
            error="Owner authorized retry after manual inspection"
        cur=conn.execute("""UPDATE vip_membership_actions SET status=?,
            available_at_utc=?,completed_at_utc=?,claim_token=NULL,lease_until_utc=NULL,
            last_error=? WHERE id=? AND status='uncertain'""",
            (status,available,completed,error,action_id))
        if cur.rowcount!=1:
            raise ValueError("VIP reconciliation lost a concurrent update")
        admin_database.append_audit_record(
            conn, owner_telegram_id, "vip_invite_delivery_reconciled",
            "vip_membership_action", str(action_id),
            json.dumps({"decision":decision,"reason_recorded":bool(reason.strip())},ensure_ascii=False,sort_keys=True),
            _iso(now),
        )
        return {"action_id":action_id,"status":status,"decision":decision}

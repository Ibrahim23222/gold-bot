"""Isolated background worker orchestration for GOLD AI ELITE.

This module is not started by bot.py yet. It is the future single entry point
for subscription expiry, VIP membership actions, and durable trade notifications.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Optional, Any

import admin_database
import admin_panel
import trade_outbox
import trade_ledger
import vip_membership
from config import PUBLIC_CHANNEL, VIP_CHANNEL

logger=logging.getLogger(__name__)


def _channel(channel_type: str):
    if channel_type=="public":
        return PUBLIC_CHANNEL
    if channel_type=="vip":
        return VIP_CHANNEL
    raise ValueError("Unsupported notification channel")


async def deliver_trade_notifications(bot: Any, *, limit: int=10,
                                      db_path: Optional[str]=None) -> dict:
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError("limit must be between 1 and 100")
    claimed=trade_outbox.claim_notifications(limit=limit,db_path=db_path)
    outcomes={"sent":0,"retryable":0,"uncertain":0,"dead":0}
    for row in claimed:
        kwargs={"chat_id":_channel(row["channel_type"]),"text":row["message_text"]}
        if row["reply_to_message_id"] is not None:
            kwargs["reply_parameters"]={"message_id":int(row["reply_to_message_id"])}
        try:
            message=await bot.send_message(**kwargs)
            message_id=getattr(message,"message_id",None)
            if type(message_id) is not int or message_id<=0:
                trade_outbox.mark_uncertain(row["id"],row["claim_token"],
                    "Telegram send returned without a valid message ID",db_path=db_path)
                outcomes["uncertain"]+=1
                continue
            if trade_outbox.mark_sent(row["id"],row["claim_token"],message_id,db_path=db_path):
                outcomes["sent"]+=1
                if row["notification_type"]=="entry" and row["trade_id"] is not None:
                    try:
                        trade_ledger.mark_published(
                            trade_id=int(row["trade_id"]),
                            channel_type=row["channel_type"],
                            entry_message_id=message_id,
                            db_path=db_path,
                        )
                    except Exception:
                        logger.exception("Could not persist Telegram entry publication")
            else:
                outcomes["uncertain"]+=1
        except Exception as exc:
            kind=type(exc).__name__
            reason=f"{kind}: {str(exc)[:400]}"
            if kind=="RetryAfter":
                trade_outbox.mark_retryable(row["id"],row["claim_token"],reason,db_path=db_path)
                outcomes["retryable"]+=1
            elif kind in {"Forbidden","BadRequest","ChatMigrated"}:
                trade_outbox.mark_dead(row["id"],row["claim_token"],reason,db_path=db_path)
                outcomes["dead"]+=1
            else:
                # A timeout or generic transport failure may happen after
                # Telegram accepted the message. Never blindly resend it.
                trade_outbox.mark_uncertain(row["id"],row["claim_token"],reason,db_path=db_path)
                outcomes["uncertain"]+=1
    return outcomes


async def process_membership_actions(bot: Any, *, limit: int=10,
                                     db_path: Optional[str]=None) -> dict:
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError("limit must be between 1 and 100")
    outcomes={"invite_sent":0,"already_joined":0,"removed":0,"retryable":0,
              "uncertain":0,"skipped_inactive_subscription":0,"claim_lost":0,"errors":0}
    for _ in range(limit):
        try:
            result=await vip_membership.process_next_action(bot,db_path=db_path)
        except Exception:
            logger.exception("VIP membership action failed")
            outcomes["errors"]+=1
            break
        if result is None:
            break
        key=result["outcome"]
        outcomes[key]=outcomes.get(key,0)+1
    return outcomes



def sync_entry_publications(*, db_path: Optional[str]=None) -> int:
    """Repair publication links if Telegram send succeeded but DB update failed."""
    with admin_database.connect(db_path) as conn:
        rows=conn.execute("""SELECT trade_id,channel_type,telegram_message_id
            FROM trade_notifications
            WHERE status='sent' AND notification_type='entry'
              AND trade_id IS NOT NULL AND telegram_message_id IS NOT NULL
            ORDER BY id""").fetchall()
    synced=0
    for row in rows:
        try:
            trade_ledger.mark_published(
                trade_id=int(row["trade_id"]),
                channel_type=row["channel_type"],
                entry_message_id=int(row["telegram_message_id"]),
                db_path=db_path,
            )
            synced+=1
        except Exception:
            logger.exception("Could not reconcile trade entry publication")
    return synced


async def run_maintenance_cycle(bot: Any, *, db_path: Optional[str]=None,
                                limit: int=10) -> dict:
    """Run one bounded maintenance cycle; safe to invoke repeatedly."""
    expired_subscriptions=admin_panel.expire_subscriptions(db_path=db_path)
    expired_payment_requests=admin_panel.expire_payment_requests(db_path=db_path)
    memberships=await process_membership_actions(bot,limit=limit,db_path=db_path)
    notifications=await deliver_trade_notifications(bot,limit=limit,db_path=db_path)
    synced_publications=sync_entry_publications(db_path=db_path)
    return {
        "expired_subscriptions":expired_subscriptions,
        "expired_payment_requests":expired_payment_requests,
        "membership_actions":memberships,
        "trade_notifications":notifications,
        "synced_entry_publications":synced_publications,
    }


async def run_maintenance_loop(bot: Any, *, interval_seconds: int=15,
                               db_path: Optional[str]=None, limit: int=10) -> None:
    if type(interval_seconds) is not int or not 5 <= interval_seconds <= 3600:
        raise ValueError("interval_seconds must be between 5 and 3600")
    while True:
        try:
            result=await run_maintenance_cycle(bot,db_path=db_path,limit=limit)
            logger.info("GOLD AI ELITE maintenance cycle: %s",result)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("GOLD AI ELITE maintenance cycle failed")
        await asyncio.sleep(interval_seconds)

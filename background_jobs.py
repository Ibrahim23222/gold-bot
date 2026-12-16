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
import report_scheduler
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
                # Entry publication pointer is persisted atomically by
                # trade_outbox.mark_sent() in the same SQLite transaction.
            else:
                outcomes["uncertain"]+=1
        except Exception as exc:
            kind=type(exc).__name__
            reason=f"{kind}: Telegram delivery failed"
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
        except Exception as exc:
            logger.error("VIP membership action failed; error_type=%s",type(exc).__name__)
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
        except Exception as exc:
            logger.error("Could not reconcile trade entry publication; error_type=%s",type(exc).__name__)
    return synced


def inspect_trade_delivery_integrity(*, db_path: Optional[str]=None) -> dict:
    """Read-only reconciliation report; never recreates or resends notifications."""
    anomalies = []
    counts = {
        "trades": 0, "open_trades": 0, "closed_trades": 0,
        "uncertain_notifications": 0, "sending_notifications": 0,
    }
    with admin_database.connect(db_path) as conn:
        trades = conn.execute(
            "SELECT id,signal_key,status,final_outcome FROM trades ORDER BY id"
        ).fetchall()
        counts["trades"] = len(trades)
        for trade in trades:
            trade_id = int(trade["id"])
            if trade["status"] == "open":
                counts["open_trades"] += 1
            else:
                counts["closed_trades"] += 1
            created = conn.execute(
                "SELECT 1 FROM trade_events WHERE event_key=?",
                (f"{trade['signal_key']}:created",),
            ).fetchone()
            if created is None:
                anomalies.append({
                    "trade_id": trade_id, "type": "missing_signal_created_event",
                    "automatic_repair": False,
                })
            if trade["status"] != "open":
                outcome = trade["final_outcome"]
                if not outcome:
                    anomalies.append({
                        "trade_id": trade_id, "type": "closed_trade_missing_outcome",
                        "automatic_repair": False,
                    })
                if outcome:
                    final_event = conn.execute(
                        "SELECT 1 FROM trade_events WHERE event_key=?",
                        (f"trade:{trade_id}:final:{outcome}",),
                    ).fetchone()
                    if final_event is None:
                        anomalies.append({
                            "trade_id": trade_id, "type": "missing_final_lifecycle_event",
                            "automatic_repair": False,
                        })
                # A maintenance cancellation is not a trading result and must
                # never generate or require a Telegram final-result message.
                if outcome != "CANCELLED_MAINTENANCE":
                    for channel in ("vip", "public"):
                        rows = conn.execute("""SELECT id,status FROM trade_notifications
                            WHERE trade_id=? AND channel_type=? AND notification_type='final_result'
                            ORDER BY id DESC""", (trade_id, channel)).fetchall()
                        if not rows:
                            anomalies.append({
                                "trade_id": trade_id, "channel": channel,
                                "type": "missing_final_result_notification",
                                "automatic_repair": False,
                                "reason": "Original result template must be recovered; never invent message text.",
                            })
                        elif not any(row["status"] == "sent" for row in rows):
                            anomalies.append({
                                "trade_id": trade_id, "channel": channel,
                                "type": "final_result_not_confirmed_sent",
                                "statuses": [row["status"] for row in rows],
                                "automatic_repair": False,
                            })
        uncertain = conn.execute(
            "SELECT id,trade_id,channel_type,notification_type FROM trade_notifications WHERE status='uncertain' ORDER BY id"
        ).fetchall()
        counts["uncertain_notifications"] = len(uncertain)
        for row in uncertain:
            anomalies.append({
                "notification_id": row["id"], "trade_id": row["trade_id"],
                "channel": row["channel_type"], "type": "uncertain_telegram_delivery",
                "automatic_repair": False,
                "reason": "Requires owner channel inspection; automatic resend is prohibited.",
            })
        sending = conn.execute(
            "SELECT id,trade_id,channel_type FROM trade_notifications WHERE status='sending' ORDER BY id"
        ).fetchall()
        counts["sending_notifications"] = len(sending)
        for row in sending:
            anomalies.append({
                "notification_id": row["id"], "trade_id": row["trade_id"],
                "channel": row["channel_type"], "type": "notification_still_in_flight",
                "automatic_repair": False,
                "reason": "Worker lease handling must determine whether this is active or expired.",
            })
        sent_entries = conn.execute("""SELECT n.id,n.trade_id,n.channel_type,n.telegram_message_id,
            p.entry_message_id AS published_message_id
            FROM trade_notifications n LEFT JOIN trade_publications p
              ON p.trade_id=n.trade_id AND p.channel_type=n.channel_type
            WHERE n.status='sent' AND n.notification_type='entry' AND n.trade_id IS NOT NULL""").fetchall()
        for row in sent_entries:
            if row["telegram_message_id"] is None or row["published_message_id"] != row["telegram_message_id"]:
                anomalies.append({
                    "notification_id": row["id"], "trade_id": row["trade_id"],
                    "channel": row["channel_type"], "type": "entry_publication_pointer_mismatch",
                    "automatic_repair": False,
                    "reason": "Requires explicit reconciliation; conflicting message IDs must not be overwritten.",
                })
    return {
        "read_only": True,
        "automatic_resend_performed": False,
        "automatic_repair_performed": False,
        "counts": counts,
        "anomalies": anomalies,
        "healthy": not anomalies,
    }


async def run_maintenance_cycle(bot: Any, *, db_path: Optional[str]=None,
                                limit: int=10, report_now=None) -> dict:
    """Run one bounded maintenance cycle; safe to invoke repeatedly."""
    expired_subscriptions=admin_panel.expire_subscriptions(db_path=db_path)
    expired_payment_requests=admin_panel.expire_payment_requests(db_path=db_path)
    memberships=await process_membership_actions(bot,limit=limit,db_path=db_path)
    notifications=await deliver_trade_notifications(bot,limit=limit,db_path=db_path)
    synced_publications=sync_entry_publications(db_path=db_path)
    delivery_integrity=inspect_trade_delivery_integrity(db_path=db_path)
    reports=await report_scheduler.run_report_cycle(
        bot,now=report_now,limit=min(limit,20),db_path=db_path)
    return {
        "expired_subscriptions":expired_subscriptions,
        "expired_payment_requests":expired_payment_requests,
        "membership_actions":memberships,
        "trade_notifications":notifications,
        "synced_entry_publications":synced_publications,
        "trade_delivery_integrity":delivery_integrity,
        "performance_reports":reports,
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
        except Exception as exc:
            logger.error("GOLD AI ELITE maintenance cycle failed; error_type=%s",type(exc).__name__)
        await asyncio.sleep(interval_seconds)

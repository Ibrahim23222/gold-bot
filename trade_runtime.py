"""Adapter between the current signal/result message templates and durable ledgers.

Callers supply the exact existing Arabic message text. This module never
reformats or simplifies the bot's published templates and is not yet wired
into bot.py.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

import admin_database
import trade_ledger
import trade_outbox


def _candle_iso(value: str) -> str:
    if not isinstance(value,str) or not value.strip():
        raise ValueError("candle_time must be ISO-8601 text")
    try:
        parsed=datetime.fromisoformat(value.strip().replace("Z","+00:00"))
    except ValueError:
        raise ValueError("candle_time must be ISO-8601")
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("candle_time must include a timezone")
    return parsed.astimezone(timezone.utc).isoformat()


def create_signal_record(result: dict, candle_time: str, message_text: str,
                         *, public_allowed: bool,
                         db_path: Optional[str]=None) -> dict:
    if not isinstance(result,dict):
        raise ValueError("result must be a dictionary")
    direction=result.get("signal")
    if direction not in {"BUY","SELL"}:
        raise ValueError("Only BUY/SELL results can be recorded")
    zone=result.get("entry_zone")
    targets=result.get("take_profit")
    if not isinstance(zone,(list,tuple)) or len(zone)!=2:
        raise ValueError("Signal entry_zone must contain two prices")
    if not isinstance(targets,(list,tuple)) or len(targets)!=3:
        raise ValueError("Signal must contain exactly three take-profit levels")
    if type(public_allowed) is not bool:
        raise ValueError("public_allowed must be boolean")
    candle=_candle_iso(candle_time)
    signal_key=f"XAUUSD:{candle}"
    trade=trade_ledger.create_trade(
        signal_key=signal_key,direction=direction,
        entry_low=zone[0],entry_high=zone[1],
        reference_entry=result["entry"],stop_loss=result["stop_loss"],
        tp1=targets[0],tp2=targets[1],tp3=targets[2],
        opened_at_utc=candle,db_path=db_path,
    )
    trade_ledger.add_trade_event(
        trade_id=trade["id"],event_key=f"{signal_key}:created",
        event_type="signal_created",price=result["entry"],
        details={"symbol":"XAUUSD","direction":direction},occurred_at_utc=candle,
        db_path=db_path,
    )
    channels=["vip"]+(["public"] if public_allowed else [])
    for channel in channels:
        trade_outbox.enqueue_notification(
            idempotency_key=f"trade:{trade['id']}:entry:{channel}",
            trade_id=trade["id"],channel_type=channel,
            notification_type="entry",message_text=message_text,db_path=db_path,
        )
    return {"trade":trade,"queued_channels":channels,"signal_key":signal_key}


def enqueue_trade_update(*, trade_id: int, event_key: str, event_type: str,
                         message_text: str, price: Optional[float]=None,
                         points: Optional[float]=None,
                         details: Optional[dict]=None,
                         db_path: Optional[str]=None) -> list[dict]:
    event=trade_ledger.add_trade_event(
        trade_id=trade_id,event_key=event_key,event_type=event_type,
        price=price,points=points,details=details,db_path=db_path,
    )
    with admin_database.connect(db_path) as conn:
        publications=conn.execute("""SELECT channel_type,entry_message_id
            FROM trade_publications WHERE trade_id=? AND entry_published=1""",
            (trade_id,)).fetchall()
    publication_map={row["channel_type"]:row["entry_message_id"] for row in publications}
    queued=[]
    for channel in ("vip","public"):
        queued.append(trade_outbox.enqueue_notification(
            idempotency_key=f"{event_key}:{channel}",trade_id=trade_id,
            channel_type=channel,notification_type=event_type,
            message_text=message_text,
            reply_to_message_id=publication_map.get(channel),
            db_path=db_path,
        ))
    return queued


def finalize_trade(*, trade_id: int, outcome: str, points: float,
                   close_price: float, close_reason: str,
                   message_text: str,
                   db_path: Optional[str]=None) -> dict:
    if outcome=="EARLY_EXIT":
        event_type="early_exit"
    elif outcome=="FRIDAY_PROTECTION":
        event_type="friday_protection"
    elif outcome=="NEWS_PROTECTION":
        event_type="news_protection"
    elif outcome=="CANCELLED_MAINTENANCE":
        event_type="maintenance_cancelled"
    else:
        event_type="trade_closed"
    trade=trade_ledger.close_trade(
        trade_id=trade_id,outcome=outcome,points=points,
        close_price=close_price,close_reason=close_reason,db_path=db_path,
    )
    trade_ledger.add_trade_event(
        trade_id=trade_id,event_key=f"trade:{trade_id}:outcome:{outcome}",
        event_type=event_type,price=close_price,points=points,
        details={"outcome":outcome,"reason":close_reason},db_path=db_path,
    )
    queued=[]
    with admin_database.connect(db_path) as conn:
        publications=conn.execute("""SELECT channel_type,entry_message_id
            FROM trade_publications WHERE trade_id=?""",(trade_id,)).fetchall()
    publication_map={row["channel_type"]:row["entry_message_id"] for row in publications}
    for channel in ("vip","public"):
        queued.append(trade_outbox.enqueue_notification(
            idempotency_key=f"trade:{trade_id}:final:{outcome}:{channel}",
            trade_id=trade_id,channel_type=channel,
            notification_type="final_result",message_text=message_text,
            reply_to_message_id=publication_map.get(channel),
            db_path=db_path,
        ))
    return {"trade":trade,"queued_channels":[row["channel_type"] for row in queued]}

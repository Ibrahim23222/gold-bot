"""Durable Saudi-time performance report scheduler and Telegram delivery worker.

This module is isolated from bot.py. Scheduling is idempotent; ambiguous Telegram
sends are quarantined and never automatically retried.
"""
from __future__ import annotations

import uuid
from datetime import datetime, time, timedelta, timezone
from typing import Optional, Any
from zoneinfo import ZoneInfo

import admin_database
import performance_reports
from config import PUBLIC_CHANNEL, VIP_CHANNEL

UTC=timezone.utc
SAUDI=ZoneInfo("Asia/Riyadh")
_SAFE_EXCEPTION_TYPES={"RetryAfter","Forbidden","BadRequest","ChatMigrated","RuntimeError","TimeoutError","ConnectionError","TimedOut","NetworkError","TelegramError"}


def _safe_delivery_error(error: Any) -> str:
    """Persist only a known exception class or a fixed generic label."""
    if isinstance(error,str):
        prefix,separator,suffix=error.partition(": ")
        if separator and suffix=="Telegram report delivery failed" and prefix in _SAFE_EXCEPTION_TYPES:
            return f"{prefix}: Telegram report delivery failed"
    return "Telegram report delivery failed; inspect protected operational logs"



def _now(value: Optional[datetime]=None) -> datetime:
    instant=value or datetime.now(UTC)
    if instant.tzinfo is None:
        raise ValueError("now must include a timezone")
    return instant.astimezone(UTC)


def _channels() -> dict:
    return {"public":PUBLIC_CHANNEL,"vip":VIP_CHANNEL}


def _ensure_public_mirror_table(db_path: Optional[str]=None) -> None:
    """Create an independent durable queue for publishing VIP reports publicly."""
    with admin_database.connect(db_path) as conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS performance_report_public_mirrors (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            report_id INTEGER NOT NULL UNIQUE REFERENCES performance_reports(id),
            status TEXT NOT NULL DEFAULT 'pending'
                CHECK (status IN ('pending','sending','sent','retryable','uncertain','dead')),
            attempts INTEGER NOT NULL DEFAULT 0 CHECK (attempts >= 0),
            available_at_utc TEXT NOT NULL,
            lease_until_utc TEXT,
            claim_token TEXT,
            telegram_message_id INTEGER,
            last_error TEXT,
            sent_at_utc TEXT,
            created_at_utc TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
        )""")
        conn.execute("""CREATE INDEX IF NOT EXISTS idx_report_public_mirrors_delivery
            ON performance_report_public_mirrors(status,available_at_utc,lease_until_utc)""")


def schedule_completed_reports(*, now: Optional[datetime]=None,
                               db_path: Optional[str]=None) -> int:
    """Create completed reports; VIP reports also get a public marketing copy."""
    _ensure_public_mirror_table(db_path)
    instant=_now(now)
    local=instant.astimezone(SAUDI)
    local_time=local.timetz().replace(tzinfo=None)
    periods={}
    # Fixed Saudi-time schedule; repeated maintenance cycles are safe because
    # report and delivery rows are unique by channel/period.
    if local_time>=time(0,10):
        periods["daily"]=performance_reports.period_bounds("daily",instant-timedelta(days=1))
    # Saturday 00:10 Saudi time: anchor the weekly report to Friday so the
    # completed Sunday-Friday trading week is included, excluding Saturday.
    if local.weekday()==5 and local_time>=time(0,10):
        periods["weekly"]=performance_reports.period_bounds("weekly",instant-timedelta(days=1))
    if local.day==1 and local_time>=time(0,10):
        first_this_month=datetime(local.year,local.month,1,tzinfo=SAUDI)
        previous_month_instant=(first_this_month-timedelta(days=1)).astimezone(UTC)
        periods["monthly"]=performance_reports.period_bounds("monthly",previous_month_instant)
    created=0
    for period_type,(start,end) in periods.items():
        for channel_type in ("public","vip"):
            report=performance_reports.aggregate_report(
                channel_type=channel_type,period_type=period_type,
                now=start+timedelta(seconds=1),db_path=db_path)
            # Aggregate at the exact requested period; period_bounds(now)
            # must resolve to the same period, otherwise fail closed.
            if report["period_start_utc"]!=start.isoformat() or report["period_end_utc"]!=end.isoformat():
                raise RuntimeError("Computed report period did not match scheduler period")
            saved=performance_reports.save_report(report,db_path=db_path)
            with admin_database.connect(db_path) as conn:
                conn.execute("BEGIN IMMEDIATE")
                cur=conn.execute("""INSERT OR IGNORE INTO performance_report_deliveries(
                    report_id,status,available_at_utc
                ) VALUES(?,'pending',?)""",(saved["id"],instant.isoformat()))
                created+=cur.rowcount
                if channel_type=="vip":
                    mirror=conn.execute("""INSERT OR IGNORE INTO performance_report_public_mirrors(
                        report_id,status,available_at_utc
                    ) VALUES(?,'pending',?)""",(saved["id"],instant.isoformat()))
                    created+=mirror.rowcount
    return created


def claim_next_delivery(*, now: Optional[datetime]=None,
                        lease_seconds: int=90,
                        db_path: Optional[str]=None) -> Optional[dict]:
    instant=_now(now)
    if type(lease_seconds) is not int or not 15<=lease_seconds<=900:
        raise ValueError("lease_seconds must be between 15 and 900")
    now_text=instant.isoformat()
    lease=(instant+timedelta(seconds=lease_seconds)).isoformat()
    with admin_database.connect(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        # A process may have died after Telegram accepted the report. Never
        # convert an expired send lease back into a retryable delivery.
        conn.execute("""UPDATE performance_report_deliveries SET status='uncertain',
            claim_token=NULL,lease_until_utc=NULL,
            last_error='delivery lease expired; Telegram acceptance is unknown'
            WHERE status='sending' AND lease_until_utc<=?""",(now_text,))
        conn.execute("""UPDATE performance_report_public_mirrors SET status='uncertain',
            claim_token=NULL,lease_until_utc=NULL,
            last_error='delivery lease expired; Telegram acceptance is unknown'
            WHERE status='sending' AND lease_until_utc<=?""",(now_text,))
        row=conn.execute("""SELECT * FROM performance_report_deliveries
            WHERE status IN ('pending','retryable') AND available_at_utc<=?
            ORDER BY id LIMIT 1""",(now_text,)).fetchone()
        if row is None:
            mirror=conn.execute("""SELECT * FROM performance_report_public_mirrors
                WHERE status IN ('pending','retryable') AND available_at_utc<=?
                ORDER BY id LIMIT 1""",(now_text,)).fetchone()
            if mirror is None:
                return None
            token=uuid.uuid4().hex
            cur=conn.execute("""UPDATE performance_report_public_mirrors SET status='sending',
                attempts=attempts+1,claim_token=?,lease_until_utc=?
                WHERE id=? AND status IN ('pending','retryable')""",
                (token,lease,mirror["id"]))
            if cur.rowcount!=1:
                return None
            claimed=conn.execute("""SELECT m.*, 'public_mirror' AS delivery_kind,
                r.channel_type,r.period_type,r.period_start_utc,r.period_end_utc,
                r.total_trades,r.winning_trades,r.losing_trades,r.breakeven_trades,
                r.profit_points,r.loss_points,r.net_points,r.win_rate
                FROM performance_report_public_mirrors m
                JOIN performance_reports r ON r.id=m.report_id WHERE m.id=?""",
                (mirror["id"],)).fetchone()
            return dict(claimed)
        token=uuid.uuid4().hex
        cur=conn.execute("""UPDATE performance_report_deliveries SET status='sending',
            attempts=attempts+1,claim_token=?,lease_until_utc=?
            WHERE id=? AND status IN ('pending','retryable')""",
            (token,lease,row["id"]))
        if cur.rowcount!=1:
            return None
        claimed=conn.execute("""SELECT d.*, 'primary' AS delivery_kind,r.channel_type,r.period_type,
            r.period_start_utc,r.period_end_utc,r.total_trades,r.winning_trades,
            r.losing_trades,r.breakeven_trades,r.profit_points,r.loss_points,
            r.net_points,r.win_rate
            FROM performance_report_deliveries d
            JOIN performance_reports r ON r.id=d.report_id WHERE d.id=?""",
            (row["id"],)).fetchone()
        return dict(claimed)


def render_report(row: dict) -> str:
    """Stable Arabic report body; distinct from existing signal/result templates."""
    def points(value: Any) -> str:
        number=float(value or 0)
        return f"{number:+g}" if number else "0"
    period={"daily":"اليومي","weekly":"الأسبوعي","monthly":"الشهري"}[row["period_type"]]
    channel={"public":"العامة","vip":"VIP"}[row["channel_type"]]
    start=datetime.fromisoformat(row["period_start_utc"].replace("Z","+00:00")).astimezone(SAUDI)
    end=datetime.fromisoformat(row["period_end_utc"].replace("Z","+00:00")).astimezone(SAUDI)
    end_label=(end-timedelta(seconds=1)).strftime("%Y-%m-%d")
    return (
        f"📊 تقرير الأداء {period} — قناة {channel}\n"
        f"الفترة: {start:%Y-%m-%d} إلى {end_label}\n"
        f"إجمالي الصفقات: {row['total_trades']}\n"
        f"الرابحة: {row['winning_trades']} | الخاسرة: {row['losing_trades']} | "
        f"التعادل: {row['breakeven_trades']}\n"
        f"نسبة الفوز: {float(row['win_rate']):.2f}%\n"
        f"إجمالي النقاط الرابحة: {points(row['profit_points'])}\n"
        f"إجمالي النقاط الخاسرة: -{abs(float(row['loss_points'] or 0)):g}\n"
        f"الصافي: {points(row['net_points'])}"
    )


def _mark_retryable(row: dict,error: str,*,now: Optional[datetime]=None,
                    db_path: Optional[str]=None) -> bool:
    instant=_now(now)
    table="performance_report_public_mirrors" if row.get("delivery_kind")=="public_mirror" else "performance_report_deliveries"
    with admin_database.connect(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        current=conn.execute(f"""SELECT attempts FROM {table}
            WHERE id=? AND status='sending' AND claim_token=?""",
            (row["id"],row["claim_token"])).fetchone()
        if current is None:
            return False
        attempts=int(current["attempts"])
        if attempts>=8:
            status="dead"
            available=instant
        else:
            status="retryable"
            available=instant+timedelta(seconds=min(30*(2**max(0,attempts-1)),3600))
        cur=conn.execute(f"""UPDATE {table} SET status=?,
            available_at_utc=?,last_error=?,claim_token=NULL,lease_until_utc=NULL
            WHERE id=? AND status='sending' AND claim_token=?""",
            (status,available.isoformat(),_safe_delivery_error(error),row["id"],row["claim_token"]))
        return cur.rowcount==1


def _mark_terminal(row: dict,status: str,error: str,*,db_path: Optional[str]=None) -> bool:
    if status not in {"uncertain","dead"}:
        raise ValueError("Unsupported terminal report delivery status")
    table="performance_report_public_mirrors" if row.get("delivery_kind")=="public_mirror" else "performance_report_deliveries"
    with admin_database.connect(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        cur=conn.execute(f"""UPDATE {table} SET status=?,
            last_error=?,claim_token=NULL,lease_until_utc=NULL
            WHERE id=? AND status='sending' AND claim_token=?""",
            (status,_safe_delivery_error(error),row["id"],row["claim_token"]))
        return cur.rowcount==1


def _mark_sent(row: dict,message_id: int,*,now: Optional[datetime]=None,
               db_path: Optional[str]=None) -> bool:
    instant=_now(now)
    if type(message_id) is not int or message_id<=0:
        raise ValueError("Telegram message ID must be a positive integer")
    table="performance_report_public_mirrors" if row.get("delivery_kind")=="public_mirror" else "performance_report_deliveries"
    with admin_database.connect(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        cur=conn.execute(f"""UPDATE {table} SET status='sent',
            telegram_message_id=?,sent_at_utc=?,claim_token=NULL,lease_until_utc=NULL,
            last_error=NULL WHERE id=? AND status='sending' AND claim_token=?""",
            (message_id,instant.isoformat(),row["id"],row["claim_token"]))
        if cur.rowcount!=1:
            return False
        if row.get("delivery_kind")!="public_mirror":
            report=conn.execute("SELECT sent_at_utc,telegram_message_id FROM performance_reports WHERE id=?",
                (row["report_id"],)).fetchone()
            if report is None:
                raise ValueError("Performance report disappeared before delivery acknowledgement")
            if report["sent_at_utc"] is not None and report["telegram_message_id"]!=message_id:
                raise ValueError("Report already acknowledged with a different Telegram message ID")
            conn.execute("""UPDATE performance_reports SET sent_at_utc=?,telegram_message_id=?
                WHERE id=? AND sent_at_utc IS NULL""",
                (instant.isoformat(),message_id,row["report_id"]))
        return True


async def deliver_next_report(bot: Any,*,now: Optional[datetime]=None,
                              db_path: Optional[str]=None) -> Optional[dict]:
    row=claim_next_delivery(now=now,db_path=db_path)
    if row is None:
        return None
    channel=PUBLIC_CHANNEL if row.get("delivery_kind")=="public_mirror" else _channels()[row["channel_type"]]
    try:
        message=await bot.send_message(chat_id=channel,text=render_report(row))
        message_id=getattr(message,"message_id",None)
        if type(message_id) is not int or message_id<=0:
            _mark_terminal(row,"uncertain","Telegram returned no valid message ID",db_path=db_path)
            return {"delivery_id":row["id"],"outcome":"uncertain"}
        if not _mark_sent(row,message_id,now=now,db_path=db_path):
            return {"delivery_id":row["id"],"outcome":"uncertain"}
        return {"delivery_id":row["id"],"outcome":"sent"}
    except Exception as exc:
        kind=type(exc).__name__
        reason=f"{kind}: Telegram report delivery failed"
        if kind=="RetryAfter":
            _mark_retryable(row,reason,now=now,db_path=db_path)
            return {"delivery_id":row["id"],"outcome":"retryable"}
        if kind in {"Forbidden","BadRequest","ChatMigrated"}:
            _mark_terminal(row,"dead",reason,db_path=db_path)
            return {"delivery_id":row["id"],"outcome":"dead"}
        _mark_terminal(row,"uncertain",reason,db_path=db_path)
        return {"delivery_id":row["id"],"outcome":"uncertain"}


async def run_report_cycle(bot: Any,*,now: Optional[datetime]=None,
                           limit: int=6,db_path: Optional[str]=None) -> dict:
    if type(limit) is not int or not 1<=limit<=20:
        raise ValueError("limit must be between 1 and 20")
    scheduled=schedule_completed_reports(now=now,db_path=db_path)
    outcomes={"sent":0,"retryable":0,"uncertain":0,"dead":0}
    for _ in range(limit):
        result=await deliver_next_report(bot,now=now,db_path=db_path)
        if result is None:
            break
        outcomes[result["outcome"]]+=1
    return {"scheduled":scheduled,"deliveries":outcomes}


def list_uncertain_deliveries(owner_telegram_id: int,*,limit: int=50,
                              db_path: Optional[str]=None) -> list[dict]:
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
        rows=conn.execute("""SELECT d.id,d.report_id,d.last_error,d.attempts,
            r.channel_type,r.period_type,r.period_start_utc,r.period_end_utc
            FROM performance_report_deliveries d
            JOIN performance_reports r ON r.id=d.report_id
            WHERE d.status='uncertain' ORDER BY d.id LIMIT ?""",(limit,)).fetchall()
        return [dict(row) for row in rows]


def reconcile_uncertain_delivery(owner_telegram_id: int,delivery_id: int,
                                 decision: str,reason: str,*,
                                 telegram_message_id: Optional[int]=None,
                                 db_path: Optional[str]=None) -> dict:
    if type(owner_telegram_id) is not int or owner_telegram_id<=0:
        raise PermissionError("Owner authentication required")
    if type(delivery_id) is not int or delivery_id<=0:
        raise ValueError("Invalid report delivery ID")
    if decision not in {"delivered","retry"}:
        raise ValueError("decision must be delivered or retry")
    if not isinstance(reason,str) or not reason.strip() or len(reason.strip())>500:
        raise ValueError("A reconciliation reason of 1–500 characters is required")
    if decision=="delivered" and (type(telegram_message_id) is not int or telegram_message_id<=0):
        raise ValueError("A verified Telegram message ID is required")
    instant=datetime.now(UTC)
    with admin_database.connect(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        owner=conn.execute("""SELECT 1 FROM admins
            WHERE telegram_id=? AND role='owner' AND is_active=1""",
            (owner_telegram_id,)).fetchone()
        if owner is None:
            raise PermissionError("Owner access required")
        row=conn.execute("""SELECT d.*,r.sent_at_utc AS report_sent_at,
            r.telegram_message_id AS report_message_id
            FROM performance_report_deliveries d
            JOIN performance_reports r ON r.id=d.report_id
            WHERE d.id=? AND d.status='uncertain'""",(delivery_id,)).fetchone()
        if row is None:
            raise ValueError("Uncertain report delivery not found")
        if decision=="retry":
            if row["report_sent_at"] is not None:
                raise ValueError("Report is already marked sent; retry is prohibited")
            cur=conn.execute("""UPDATE performance_report_deliveries SET status='retryable',
                available_at_utc=?,claim_token=NULL,lease_until_utc=NULL,
                last_error=? WHERE id=? AND status='uncertain'""",
                (instant.isoformat(),"Owner authorized retry after manual inspection",delivery_id))
            status="retryable"
        else:
            if row["report_sent_at"] is not None and row["report_message_id"]!=telegram_message_id:
                raise ValueError("Report already has a conflicting Telegram message ID")
            cur=conn.execute("""UPDATE performance_report_deliveries SET status='sent',
                telegram_message_id=?,sent_at_utc=?,claim_token=NULL,lease_until_utc=NULL,
                last_error=NULL WHERE id=? AND status='uncertain'""",
                (telegram_message_id,instant.isoformat(),delivery_id))
            if cur.rowcount==1:
                conn.execute("""UPDATE performance_reports SET sent_at_utc=?,telegram_message_id=?
                    WHERE id=? AND sent_at_utc IS NULL""",
                    (instant.isoformat(),telegram_message_id,row["report_id"]))
            status="sent"
        if cur.rowcount!=1:
            raise ValueError("Report reconciliation lost a concurrent update")
        import json
        admin_database.append_audit_record(
            conn, owner_telegram_id, "performance_report_delivery_reconciled",
            "performance_report_delivery", str(delivery_id),
            json.dumps({"decision":decision,"reason_recorded":bool(reason.strip()),"telegram_message_id_recorded":telegram_message_id is not None},ensure_ascii=False,sort_keys=True),
            instant.isoformat(),
        )
        return {"delivery_id":delivery_id,"status":status,"decision":decision}

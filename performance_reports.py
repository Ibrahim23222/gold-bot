"""Saudi-time daily/weekly/monthly performance aggregation.

This module calculates reports from finalized ledger records whose final
result notification was actually delivered to the channel. It does not send
Telegram messages or schedule jobs.
"""
from __future__ import annotations

import math
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo
from typing import Optional

import admin_database

SAUDI = ZoneInfo("Asia/Riyadh")
UTC = timezone.utc
PERIODS = {"daily", "weekly", "monthly"}
WIN_OUTCOMES = {"TP1_BE", "TP2", "TP3"}

# Ledger trades.points is a legacy-named field that stores realized XAUUSD
# price P/L in dollars (not report points). Convert $1.00 to 10 gold points.
DOLLAR_TO_GOLD_POINTS = 10


def period_bounds(period_type: str, now: Optional[datetime] = None) -> tuple[datetime, datetime]:
    if period_type not in PERIODS:
        raise ValueError("period_type must be daily, weekly, or monthly")
    instant = now or datetime.now(UTC)
    if instant.tzinfo is None:
        raise ValueError("now must include a timezone")
    local = instant.astimezone(SAUDI)
    day = local.date()
    if period_type == "daily":
        start_day = day
        end_day = day + timedelta(days=1)
    elif period_type == "weekly":
        # Saudi trading week: Sunday through Friday, ending at Saturday 00:00.
        start_day = day - timedelta(days=(day.weekday() + 1) % 7)
        end_day = start_day + timedelta(days=6)
    else:
        start_day = day.replace(day=1)
        if start_day.month == 12:
            end_day = date(start_day.year + 1, 1, 1)
        else:
            end_day = date(start_day.year, start_day.month + 1, 1)
    start_local = datetime.combine(start_day, time.min, tzinfo=SAUDI)
    end_local = datetime.combine(end_day, time.min, tzinfo=SAUDI)
    return start_local.astimezone(UTC), end_local.astimezone(UTC)


def aggregate_report(*, channel_type: str, period_type: str,
                     now: Optional[datetime] = None,
                     db_path: Optional[str] = None) -> dict:
    if channel_type not in {"public", "vip"}:
        raise ValueError("channel_type must be public or vip")
    start, end = period_bounds(period_type, now)
    start_iso, end_iso = start.isoformat(), end.isoformat()
    with admin_database.connect(db_path) as conn:
        rows = conn.execute("""SELECT t.id,t.final_outcome,t.points,
                   (SELECT MAX(e.points) FROM trade_events e
                    WHERE e.trade_id=t.id
                      AND e.event_type IN ('tp1_reached','tp2_reached','tp3_reached'))
                   AS highest_target_points
            FROM trades t
            WHERE t.status='closed'
              AND t.final_outcome!='CANCELLED_MAINTENANCE'
              AND t.closed_at_utc>=? AND t.closed_at_utc<?
              AND EXISTS (
                  SELECT 1 FROM trade_publications p
                  WHERE p.trade_id=t.id AND p.channel_type=?
                    AND p.entry_published=1
              )
              AND EXISTS (
                  SELECT 1 FROM trade_notifications n
                  WHERE n.trade_id=t.id AND n.channel_type=?
                    AND n.notification_type='final_result' AND n.status='sent'
              )
            ORDER BY t.closed_at_utc,t.id""",
            (start_iso,end_iso,channel_type,channel_type)).fetchall()
    total = wins = losses = breakeven = profit = loss = net = 0.0
    for row in rows:
        outcome = row["final_outcome"]
        # The legacy database column is named "points", but ledger writers
        # store realized dollar P/L here. Keep that unit explicit at this boundary.
        realized_pnl_usd = float(row["points"] or 0)
        if not math.isfinite(realized_pnl_usd):
            raise ValueError("Non-finite dollar P/L found in trade ledger")
        # Validate the stored dollar result before converting it to report points.
        if outcome in {"TP1_BE", "TP2", "TP3"} and realized_pnl_usd < 0:
            raise ValueError(f"Winning outcome has negative dollar P/L for trade {row['id']}")
        if outcome in {"TP2", "TP3"} and realized_pnl_usd <= 0:
            raise ValueError(f"Target outcome has non-positive dollar P/L for trade {row['id']}")
        if outcome == "SL" and realized_pnl_usd > 0:
            raise ValueError(f"Stop-loss outcome has positive dollar P/L for trade {row['id']}")
        if outcome in {"FRIDAY_PROTECTION", "NEWS_PROTECTION"} and realized_pnl_usd <= 0:
            raise ValueError(f"Profit-protection outcome is not profitable for trade {row['id']}")
        # Target points are milestone credits, not additive and not derived
        # from the dollar distance between entry and exit. The highest target
        # reached determines the trade's credited points (TP1=100, TP2=150,
        # TP3=200), including trades later closed by protection/early exit.
        highest_target_points = row["highest_target_points"]
        if outcome == "SL":
            # The bot's stop-loss scoring is a fixed milestone, independent
            # of the realized gold-price distance stored in the legacy field.
            gold_points = -100.0
        elif highest_target_points is not None:
            if highest_target_points not in {100, 150, 200}:
                raise ValueError(f"Invalid target milestone points for trade {row['id']}")
            gold_points = float(highest_target_points)
        elif outcome == "TP1_BE":
            # Backward compatibility for older TP1 records without target events.
            gold_points = 100.0
        elif outcome == "TP2":
            gold_points = 150.0
        elif outcome == "TP3":
            gold_points = 200.0
        else:
            # For trades that never reached a target, retain realized P/L points.
            gold_points = realized_pnl_usd * DOLLAR_TO_GOLD_POINTS
        total += 1
        net += gold_points
        profit += max(gold_points, 0)
        loss += abs(min(gold_points, 0))
        if outcome in WIN_OUTCOMES:
            wins += 1
        elif outcome in {"SL"}:
            losses += 1
        elif outcome in {"FRIDAY_PROTECTION", "NEWS_PROTECTION", "EARLY_EXIT"}:
            if gold_points > 0:
                wins += 1
            elif gold_points < 0:
                losses += 1
            else:
                breakeven += 1
        elif gold_points > 0:
            wins += 1
        elif gold_points < 0:
            losses += 1
        else:
            breakeven += 1
    return {
        "channel_type": channel_type,
        "period_type": period_type,
        "period_start_utc": start_iso,
        "period_end_utc": end_iso,
        "total_trades": int(total),
        "winning_trades": int(wins),
        "losing_trades": int(losses),
        "breakeven_trades": int(breakeven),
        "profit_points": profit,
        "loss_points": loss,
        "net_points": net,
        "win_rate": (wins / total * 100.0) if total else 0.0,
    }


def save_report(report: dict, *, db_path: Optional[str] = None) -> dict:
    required = {
        "channel_type","period_type","period_start_utc","period_end_utc",
        "total_trades","winning_trades","losing_trades","breakeven_trades",
        "profit_points","loss_points","net_points","win_rate",
    }
    if not isinstance(report, dict) or not required.issubset(report):
        raise ValueError("Incomplete report payload")
    if report["channel_type"] not in {"public","vip"} or report["period_type"] not in PERIODS:
        raise ValueError("Invalid report scope")
    numeric = [report[k] for k in ("profit_points","loss_points","net_points","win_rate")]
    if any(isinstance(v,bool) or not isinstance(v,(int,float)) or not math.isfinite(v) for v in numeric):
        raise ValueError("Report metrics must be finite numbers")
    if report["profit_points"] < 0 or report["loss_points"] < 0:
        raise ValueError("Profit and loss point totals must be non-negative")
    if not math.isclose(report["net_points"],
                        report["profit_points"] - report["loss_points"],
                        rel_tol=1e-9, abs_tol=1e-8):
        raise ValueError("Net points do not reconcile with profit and loss totals")
    if not 0 <= report["win_rate"] <= 100:
        raise ValueError("Win rate must be between 0 and 100")
    for field in ("period_start_utc", "period_end_utc"):
        value=report[field]
        if not isinstance(value,str):
            raise ValueError("Report period bounds must be ISO-8601 text")
        try:
            parsed=datetime.fromisoformat(value.replace("Z","+00:00"))
        except ValueError:
            raise ValueError("Report period bounds must be ISO-8601")
        if parsed.tzinfo is None:
            raise ValueError("Report period bounds must include a timezone")
        report[field]=parsed.astimezone(UTC).isoformat()
    if datetime.fromisoformat(report["period_end_utc"]) <= datetime.fromisoformat(report["period_start_utc"]):
        raise ValueError("Report period end must be after its start")
    expected_start, expected_end = period_bounds(
        report["period_type"], datetime.fromisoformat(report["period_start_utc"])
    )
    if (datetime.fromisoformat(report["period_start_utc"]) != expected_start
            or datetime.fromisoformat(report["period_end_utc"]) != expected_end):
        raise ValueError("Report period bounds do not match the selected Saudi period")
    counts = [report[k] for k in ("total_trades","winning_trades","losing_trades","breakeven_trades")]
    if any(type(v) is not int or v < 0 for v in counts):
        raise ValueError("Report counts must be non-negative integers")
    if report["winning_trades"] + report["losing_trades"] + report["breakeven_trades"] != report["total_trades"]:
        raise ValueError("Trade outcome counts do not reconcile")
    expected_rate=(report["winning_trades"] / report["total_trades"] * 100.0) if report["total_trades"] else 0.0
    if not math.isclose(report["win_rate"],expected_rate,rel_tol=1e-9,abs_tol=1e-8):
        raise ValueError("Win rate does not reconcile with trade counts")
    with admin_database.connect(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("""INSERT INTO performance_reports(
            channel_type,period_type,period_start_utc,period_end_utc,
            total_trades,winning_trades,losing_trades,breakeven_trades,
            profit_points,loss_points,net_points,win_rate
        ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
        ON CONFLICT(channel_type,period_type,period_start_utc) DO UPDATE SET
            period_end_utc=excluded.period_end_utc,
            total_trades=excluded.total_trades,
            winning_trades=excluded.winning_trades,
            losing_trades=excluded.losing_trades,
            breakeven_trades=excluded.breakeven_trades,
            profit_points=excluded.profit_points,
            loss_points=excluded.loss_points,
            net_points=excluded.net_points,
            win_rate=excluded.win_rate
        WHERE performance_reports.sent_at_utc IS NULL
          AND NOT EXISTS (
              SELECT 1 FROM performance_report_deliveries d
              WHERE d.report_id=performance_reports.id
                AND d.status IN ('sending','uncertain','sent')
          )""",
        (report["channel_type"],report["period_type"],report["period_start_utc"],
         report["period_end_utc"],report["total_trades"],report["winning_trades"],
         report["losing_trades"],report["breakeven_trades"],report["profit_points"],
         report["loss_points"],report["net_points"],report["win_rate"]))
        row=conn.execute("""SELECT * FROM performance_reports
            WHERE channel_type=? AND period_type=? AND period_start_utc=?""",
            (report["channel_type"],report["period_type"],report["period_start_utc"])).fetchone()
        return dict(row)


def mark_report_sent(*, report_id: int, telegram_message_id: int,
                     sent_at_utc: Optional[str] = None,
                     db_path: Optional[str] = None) -> dict:
    if type(report_id) is not int or report_id <= 0 or type(telegram_message_id) is not int or telegram_message_id <= 0:
        raise ValueError("Report and Telegram message IDs must be positive integers")
    sent = sent_at_utc or datetime.now(UTC).isoformat()
    try:
        parsed=datetime.fromisoformat(sent.replace("Z","+00:00"))
    except (AttributeError,ValueError):
        raise ValueError("sent_at_utc must be ISO-8601")
    if parsed.tzinfo is None:
        raise ValueError("sent_at_utc must include a timezone")
    with admin_database.connect(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        row=conn.execute("SELECT * FROM performance_reports WHERE id=?",(report_id,)).fetchone()
        if row is None:
            raise ValueError("Report not found")
        if row["sent_at_utc"] is not None:
            if row["telegram_message_id"] != telegram_message_id:
                raise ValueError("Report already sent with a different Telegram message ID")
            return dict(row)
        conn.execute("""UPDATE performance_reports SET sent_at_utc=?,telegram_message_id=?
            WHERE id=? AND sent_at_utc IS NULL""",(parsed.astimezone(UTC).isoformat(),telegram_message_id,report_id))
        return dict(conn.execute("SELECT * FROM performance_reports WHERE id=?",(report_id,)).fetchone())

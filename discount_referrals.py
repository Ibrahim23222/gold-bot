"""Discount and referral business rules for GOLD AI ELITE.

This module creates payment requests atomically with a single discount source.
Referral rewards are issued by admin_panel.confirm_payment only after the
owner confirms a successfully verified payment.
"""
from __future__ import annotations

import re
import secrets
from datetime import datetime, timezone
from decimal import Decimal
from typing import Optional

import admin_panel as panel


CODE_PATTERN = re.compile(r"^[A-Z0-9_-]{4,32}$", re.ASCII)


def _code(value: str) -> str:
    if not isinstance(value, str):
        raise ValueError("Code must be text")
    normalized=value.strip().upper()
    if not CODE_PATTERN.fullmatch(normalized):
        raise ValueError("Code must contain 4-32 letters, numbers, hyphens or underscores")
    return normalized


def _utc(value: str) -> datetime:
    return panel.normalize_utc_timestamp(value)


def create_discount_code(owner_telegram_id: int, code: str, discount_percent: int,
                         *, max_uses: Optional[int] = 1,
                         starts_at_utc: Optional[str] = None,
                         ends_at_utc: Optional[str] = None) -> dict:
    owner=panel.positive_int(owner_telegram_id,"Owner Telegram ID")
    normalized=_code(code)
    if type(discount_percent) is not int or not 1 <= discount_percent <= 99:
        raise ValueError("discount_percent must be an integer from 1 to 99")
    if max_uses is not None and (type(max_uses) is not int or max_uses <= 0):
        raise ValueError("max_uses must be a positive integer or None")
    start=_utc(starts_at_utc).isoformat() if starts_at_utc else None
    end=_utc(ends_at_utc).isoformat() if ends_at_utc else None
    if start and end and _utc(end) <= _utc(start):
        raise ValueError("Discount end must be later than start")
    with panel.db_session() as conn:
        panel.begin_write_transaction(conn)
        panel.require_admin(conn,owner,True)
        cur=conn.execute("""INSERT INTO discount_codes(
            code,discount_percent,max_uses,one_per_user,starts_at_utc,ends_at_utc,
            is_active,created_by
        ) VALUES(?,?,?,1,?,?,1,?)""",
        (normalized,discount_percent,max_uses,start,end,owner))
        panel.log_action(conn,owner,"discount_code_created","discount_code",cur.lastrowid,
            {"code_recorded":True,"discount_percent":discount_percent,"max_uses":max_uses})
        row=conn.execute("SELECT * FROM discount_codes WHERE id=?",(cur.lastrowid,)).fetchone()
        return dict(row)


def get_or_create_referral_code(referrer_telegram_id: int) -> str:
    referrer=panel.positive_int(referrer_telegram_id,"Referrer Telegram ID")
    with panel.db_session() as conn:
        panel.begin_write_transaction(conn)
        user=conn.execute("SELECT is_blocked FROM users WHERE telegram_id=?",(referrer,)).fetchone()
        if user is None or int(user["is_blocked"]):
            raise PermissionError("Referrer must be a registered, unblocked user")
        row=conn.execute("SELECT code FROM referral_codes WHERE referrer_telegram_id=? AND is_active=1",(referrer,)).fetchone()
        if row:
            return row["code"]
        for _ in range(5):
            code="GOLD"+secrets.token_hex(5).upper()
            try:
                conn.execute("INSERT INTO referral_codes(referrer_telegram_id,code) VALUES(?,?)",(referrer,code))
                return code
            except Exception as exc:
                if "UNIQUE" not in str(exc).upper():
                    raise
        raise RuntimeError("Could not allocate a unique referral code")


def register_referral_by_code(referred_telegram_id: int, referral_code: str) -> dict:
    referred=panel.positive_int(referred_telegram_id,"Referred Telegram ID")
    code=_code(referral_code)
    now=panel.utc_now_string()
    with panel.db_session() as conn:
        panel.begin_write_transaction(conn)
        referred_user=conn.execute("SELECT is_blocked FROM users WHERE telegram_id=?",(referred,)).fetchone()
        if referred_user is None or int(referred_user["is_blocked"]):
            raise PermissionError("New customer must be registered and unblocked")
        code_row=conn.execute("SELECT referrer_telegram_id FROM referral_codes WHERE code=? COLLATE NOCASE AND is_active=1",(code,)).fetchone()
        if code_row is None:
            raise ValueError("Referral code is invalid or inactive")
        referrer=int(code_row["referrer_telegram_id"])
        if referrer==referred:
            raise ValueError("Self-referrals are not allowed")
        referrer_user=conn.execute("SELECT is_blocked FROM users WHERE telegram_id=?",(referrer,)).fetchone()
        if referrer_user is None or int(referrer_user["is_blocked"]):
            raise ValueError("Referrer is not eligible")
        paid=conn.execute("""SELECT 1 FROM payment_requests
            WHERE telegram_id=? AND status='confirmed' LIMIT 1""",(referred,)).fetchone()
        subscribed=conn.execute("SELECT 1 FROM subscriptions WHERE telegram_id=? LIMIT 1",(referred,)).fetchone()
        if paid or subscribed:
            raise ValueError("Referral must be registered before the customer's first subscription")
        existing=conn.execute("SELECT * FROM referrals WHERE referred_telegram_id=?",(referred,)).fetchone()
        if existing:
            if int(existing["referrer_telegram_id"])==referrer:
                return dict(existing)
            raise ValueError("Customer already has a different referral attribution")
        cur=conn.execute("""INSERT INTO referrals(referrer_telegram_id,referred_telegram_id,status,created_at_utc)
            VALUES(?,?,'pending',?)""",(referrer,referred,now))
        return dict(conn.execute("SELECT * FROM referrals WHERE id=?",(cur.lastrowid,)).fetchone())


def create_payment_request_with_discount(telegram_id: int, package_code: str,
                                         *, discount_code: Optional[str] = None,
                                         referral_reward_code: Optional[str] = None) -> dict:
    uid=panel.positive_int(telegram_id,"Telegram ID")
    package=panel.validate_package(package_code)
    if discount_code and referral_reward_code:
        raise ValueError("Discount codes and referral rewards cannot be stacked")
    if not discount_code and not referral_reward_code:
        return panel.create_payment_request(uid,package)
    now=panel.utc_now()
    now_text=now.isoformat()
    with panel.db_session() as conn:
        panel.begin_write_transaction(conn)
        user=conn.execute("SELECT is_blocked FROM users WHERE telegram_id=?",(uid,)).fetchone()
        if user is None:
            raise ValueError("User is not registered")
        if int(user["is_blocked"]):
            raise PermissionError("Blocked users cannot create payment requests")
        wallet=conn.execute("SELECT value FROM app_settings WHERE key='tron_receiver_address'").fetchone()
        receiver=panel.validate_tron_address(wallet["value"]) if wallet else None
        if not receiver:
            raise ValueError("TRON receiving wallet is not configured")
        base=panel.PACKAGE_PRICES[package]
        discount_id=reward_id=None
        if discount_code:
            code=_code(discount_code)
            row=conn.execute("SELECT * FROM discount_codes WHERE code=? COLLATE NOCASE",(code,)).fetchone()
            if row is None or int(row["is_active"])!=1:
                raise ValueError("Discount code is invalid or inactive")
            if row["starts_at_utc"] and now < _utc(row["starts_at_utc"]):
                raise ValueError("Discount code is not active yet")
            if row["ends_at_utc"] and now >= _utc(row["ends_at_utc"]):
                raise ValueError("Discount code has expired")
            if row["max_uses"] is not None and int(row["uses_count"]) >= int(row["max_uses"]):
                raise ValueError("Discount code has reached its usage limit")
            if int(row["one_per_user"]) and conn.execute(
                "SELECT 1 FROM discount_redemptions WHERE discount_code_id=? AND telegram_id=?",
                (row["id"],uid)).fetchone():
                raise ValueError("This customer has already used this discount code")
            discount_id=int(row["id"])
            percent=int(row["discount_percent"])
            if not 1 <= percent <= 99:
                raise ValueError("Discount percentage must be between 1 and 99")
        else:
            code=_code(referral_reward_code)
            row=conn.execute("""SELECT * FROM referral_rewards
                WHERE reward_code=? COLLATE NOCASE AND beneficiary_telegram_id=?""",(code,uid)).fetchone()
            if row is None:
                raise ValueError("Referral reward is invalid or does not belong to this customer")
            if row["redeemed_at_utc"] is not None or conn.execute(
                "SELECT 1 FROM referral_reward_redemptions WHERE referral_reward_id=?",(row["id"],)).fetchone():
                raise ValueError("Referral reward has already been used")
            reward_id=int(row["id"])
            percent=int(row["discount_percent"])
            if not 1 <= percent <= 99:
                raise ValueError("Referral reward percentage must be between 1 and 99")
        net=(base*Decimal(100-percent)/Decimal(100)).quantize(Decimal("0.000001"))
        cur=conn.execute("""INSERT INTO payment_requests(
            telegram_id,package_code,expected_amount_usdt,base_amount_usdt,discount_percent,
            discount_code_id,referral_reward_id,network,receiver_address_snapshot,status,submitted_at
        ) VALUES(?,?,?,?,?,?,?,?,?,'pending',?)""",
        (uid,package,panel.amount_string(net),panel.amount_string(base),percent,
         discount_id,reward_id,panel.NETWORK_NAME,receiver,now_text))
        rid=int(cur.lastrowid)
        if discount_id is not None:
            conn.execute("""INSERT INTO discount_redemptions(
                discount_code_id,telegram_id,payment_request_id,discount_percent
            ) VALUES(?,?,?,?)""",(discount_id,uid,rid,percent))
            updated=conn.execute("""UPDATE discount_codes SET uses_count=uses_count+1
                WHERE id=? AND is_active=1 AND (max_uses IS NULL OR uses_count<max_uses)""",(discount_id,))
            if updated.rowcount!=1:
                raise ValueError("Discount code usage limit was reached concurrently")
        else:
            conn.execute("""INSERT INTO referral_reward_redemptions(
                referral_reward_id,beneficiary_telegram_id,payment_request_id
            ) VALUES(?,?,?)""",(reward_id,uid,rid))
            conn.execute("UPDATE referral_rewards SET redeemed_at_utc=? WHERE id=? AND redeemed_at_utc IS NULL",(now_text,reward_id))
        panel.log_action(conn,0,"discounted_payment_request_created","payment_request",rid,
            {"package_code":package,"base_amount_usdt":panel.amount_string(base),
             "discount_percent":percent,"expected_amount_usdt":panel.amount_string(net),
             "discount_type":"custom" if discount_id else "referral"})
        return {"payment_request_id":rid,"package_code":package,
            "base_amount_usdt":panel.amount_string(base),"discount_percent":percent,
            "amount_usdt":panel.amount_string(net),"network":panel.NETWORK_NAME,
            "receiver_address":receiver,"status":"pending"}


def list_referral_rewards(telegram_id: int) -> list[dict]:
    uid=panel.positive_int(telegram_id,"Telegram ID")
    with panel.db_session() as conn:
        return [dict(row) for row in conn.execute("""SELECT reward_code,discount_percent,
            created_at_utc,redeemed_at_utc FROM referral_rewards
            WHERE beneficiary_telegram_id=? ORDER BY id DESC""",(uid,)).fetchall()]

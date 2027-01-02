"""GOLD AI ELITE admin panel backend. Version 4.2 integration candidate.
Independent module; no Telegram, TRON, or live-bot connection.
Blockchain verification is supplied by a trusted external integration.
"""
from __future__ import annotations
import json, re, sqlite3, hashlib, hmac, os, secrets, unicodedata
from contextlib import contextmanager
from datetime import datetime, timezone, timedelta
from decimal import Decimal, InvalidOperation
from typing import Optional, Any
import admin_database

VERSION = "4.2-integration-candidate"
PACKAGE_PRICES = {"monthly": Decimal("50"), "quarterly": Decimal("110"), "yearly": Decimal("350")}
PACKAGE_DURATIONS_DAYS = {"monthly": 30, "quarterly": 90, "yearly": 365}
NETWORK_NAME = "TRON-TRC20"
OFFICIAL_USDT_TRC20_CONTRACT = "TR7NHqjeKQxGTCi8q8ZY4pL8otSzgjLj6t"
TRANSFER_CLOCK_TOLERANCE = timedelta(minutes=2)
ALLOWED_VERIFICATION_SOURCES = {"tron_provider"}
ALLOWED_CHAIN_STATUSES = {"success", "failed", "pending", "needs_review"}
TXID_PATTERN = re.compile(r"^[a-fA-F0-9]{64}$")
TRON_ADDRESS_PATTERN = re.compile(r"^T[1-9A-HJ-NP-Za-km-z]{33}$")
TRON_INTEGRATION_SECRET_ENV = "GOLD_AI_TRON_INTEGRATION_SECRET"
TRON_INTEGRATION_ACTOR_ID = 0


def authenticate_tron_integration(provided_secret: Any) -> None:
    """Authenticate the isolated TRON integration using a deployment secret."""
    configured = os.environ.get(TRON_INTEGRATION_SECRET_ENV)
    if not isinstance(configured, str) or len(configured) < 32 or not configured.strip():
        raise PermissionError("TRON integration secret is not securely configured.")
    if not isinstance(provided_secret, str):
        raise PermissionError("TRON integration authentication failed.")
    if not hmac.compare_digest(
        provided_secret.encode("utf-8"), configured.encode("utf-8")
    ):
        raise PermissionError("TRON integration authentication failed.")


def validate_block_number(value: Any) -> int:
    """Accept only a positive integer or an ASCII decimal integer string."""
    if type(value) is int:
        block_no = value
    elif isinstance(value, str):
        raw = value.strip()
        if not raw or re.fullmatch(r"[0-9]+", raw, flags=re.ASCII) is None:
            raise ValueError("Invalid block number.")
        block_no = int(raw)
    else:
        raise ValueError("Invalid block number.")
    # SQLite INTEGER is a signed 64-bit value; reject overflow before writing.
    if block_no <= 0 or block_no > 9_223_372_036_854_775_807:
        raise ValueError("Invalid block number.")
    return block_no


# ----------------------------- strict input validation ---------------------
def positive_int(value: Any, field_name: str) -> int:
    """Accept a positive integer or ASCII decimal string; reject bool/float."""
    if type(value) is int:
        result = value
    elif isinstance(value, str) and re.fullmatch(r"[0-9]+", value.strip(), flags=re.ASCII):
        result = int(value.strip())
    else:
        raise ValueError(f"{field_name} must be a positive integer.")
    if result <= 0 or result > 9_223_372_036_854_775_807:
        raise ValueError(f"{field_name} must be a positive integer.")
    return result


def bounded_text(value: Any, field_name: str, max_length: int, *, required: bool = True) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{field_name} must be text.")
    result = value.strip()
    if (required and not result) or len(result) > max_length:
        raise ValueError(f"Invalid {field_name} length.")
    return result

def optional_profile_text(value: Any, field_name: str, max_length: int = 64) -> Optional[str]:
    """Validate optional Telegram profile fields before storing customer data."""
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"{field_name} must be text or None.")
    result = value.strip()
    if len(result) > max_length or any(unicodedata.category(ch) == "Cc" for ch in result):
        raise ValueError(f"Invalid {field_name} value.")
    return result or None

# ----------------------------- time/validation -----------------------------
def utc_now(): return datetime.now(timezone.utc)
def utc_now_string(): return utc_now().isoformat()
def normalize_utc_timestamp(value: Any) -> datetime:
    if isinstance(value, datetime): parsed = value
    elif isinstance(value, str):
        raw=value.strip()
        if not raw: raise ValueError("Timestamp is empty.")
        if raw.endswith("Z"): raw=raw[:-1]+"+00:00"
        parsed=datetime.fromisoformat(raw)
    else: raise ValueError("Invalid timestamp.")
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("Timestamp must include an explicit timezone.")
    return parsed.astimezone(timezone.utc)
def decimal_amount(value: Any) -> Decimal:
    try: amount=Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError): raise ValueError("Invalid USDT amount.")
    if not amount.is_finite(): raise ValueError("Amount must be finite.")
    return amount
def amount_string(value: Any) -> str: return format(decimal_amount(value).normalize(), "f")
def validate_package(package_code: str) -> str:
    if package_code not in PACKAGE_PRICES: raise ValueError("Unknown subscription package.")
    return package_code
def validate_txid(txid: str) -> str:
    if not isinstance(txid,str): raise ValueError("TXID must be text.")
    txid=txid.strip()
    if not TXID_PATTERN.fullmatch(txid): raise ValueError("Invalid transaction ID format.")
    return txid.lower()
def validate_tron_address(address: str) -> str:
    if not isinstance(address,str): raise ValueError("Invalid TRON address.")
    address=address.strip()
    if not TRON_ADDRESS_PATTERN.fullmatch(address): raise ValueError("Invalid TRON address format.")
    # Validate Base58Check checksum and TRON mainnet 0x41 prefix, not format alone.
    alphabet = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
    number = 0
    for char in address:
        number = number * 58 + alphabet.index(char)
    raw = number.to_bytes((number.bit_length() + 7) // 8, "big") if number else b""
    leading_zeroes = len(address) - len(address.lstrip("1"))
    decoded = (b"\x00" * leading_zeroes) + raw
    if len(decoded) != 25 or decoded[0] != 0x41:
        raise ValueError("Invalid TRON mainnet address payload.")
    checksum = hashlib.sha256(hashlib.sha256(decoded[:21]).digest()).digest()[:4]
    if decoded[21:] != checksum:
        raise ValueError("Invalid TRON address checksum.")
    return address
def json_details(data: dict) -> str: return json.dumps(data,ensure_ascii=False,default=str)
def validate_transfer_time(transfer_time: Any, submitted_at: Any) -> datetime:
    transfer=normalize_utc_timestamp(transfer_time); submitted=normalize_utc_timestamp(submitted_at); now=utc_now()
    if transfer < submitted-TRANSFER_CLOCK_TOLERANCE: raise ValueError("Transfer predates the payment request.")
    if transfer > now+TRANSFER_CLOCK_TOLERANCE: raise ValueError("Transfer timestamp is in the future.")
    return transfer

# ----------------------------- database/auth -------------------------------
@contextmanager
def db_session(db_path: Optional[str]=None):
    if db_path is None:
        with admin_database.connect() as conn: yield conn
    else:
        with admin_database.connect(db_path) as conn: yield conn
def begin_write_transaction(conn):
    if conn.in_transaction: raise RuntimeError("Unexpected open transaction before BEGIN IMMEDIATE.")
    conn.execute("BEGIN IMMEDIATE")
def initialize_database(db_path: Optional[str]=None): return admin_database.init_db(db_path)

def initialize_owner(owner_telegram_id, setup_secret, db_path: Optional[str]=None):
    """Create the sole owner once, using a deployment-provided bootstrap secret.

    Set GOLD_AI_OWNER_SETUP_SECRET to a random secret of at least 32 characters.
    The secret is never stored in the database. This function is intentionally
    separate from normal admin creation and is safe against concurrent attempts.
    """
    try:
        owner_id = positive_int(owner_telegram_id, "Owner Telegram ID")
    except (TypeError, ValueError):
        raise ValueError("A valid owner Telegram ID is required.")
    if owner_id <= 0:
        raise ValueError("Owner Telegram ID must be positive.")
    configured_secret = os.environ.get("GOLD_AI_OWNER_SETUP_SECRET", "")
    if len(configured_secret) < 32:
        raise RuntimeError("Owner setup secret is not configured securely.")
    if not isinstance(setup_secret, str) or not hmac.compare_digest(configured_secret, setup_secret):
        raise PermissionError("Invalid owner setup secret.")
    with db_session(db_path) as c:
        begin_write_transaction(c)
        existing_owner = c.execute("SELECT telegram_id FROM admins WHERE role='owner' LIMIT 1").fetchone()
        if existing_owner:
            raise ValueError("An owner account is already initialized.")
        existing_admin = c.execute("SELECT telegram_id FROM admins LIMIT 1").fetchone()
        if existing_admin:
            raise ValueError("Admin records already exist; owner bootstrap is disabled.")
        c.execute(
            "INSERT INTO admins(telegram_id,role,added_at,added_by,is_active) VALUES(?,?,?,?,1)",
            (owner_id, "owner", utc_now_string(), None),
        )
        log_action(c, owner_id, "owner_initialized", "admin", owner_id,
                   {"actor_type": "owner_bootstrap", "secret_stored": False})
    return {"success": True, "owner_telegram_id": owner_id, "role": "owner"}
def database_health(db_path: Optional[str]=None): return admin_database.health_check(db_path)
def get_admin(conn, admin_telegram_id):
    row=conn.execute("SELECT telegram_id,role,is_active FROM admins WHERE telegram_id=?",(positive_int(admin_telegram_id, "Admin Telegram ID"),)).fetchone()
    if row is None or int(row["is_active"])!=1: raise PermissionError("Admin access denied.")
    return row
def require_role(conn, admin_telegram_id, allowed_roles):
    row=get_admin(conn,admin_telegram_id)
    if row["role"] not in allowed_roles: raise PermissionError("Insufficient permissions.")
    return row
def require_admin(conn, admin_telegram_id, owner_only=False):
    return require_role(conn,admin_telegram_id,{"owner"} if owner_only else {"owner","admin","support"})
def require_manager(conn, admin_telegram_id): return require_role(conn,admin_telegram_id,{"owner","admin"})
def log_action(conn, admin_telegram_id, action, target_type, target_id, details=None):
    actor_id = 0 if admin_telegram_id == 0 and type(admin_telegram_id) is int else positive_int(admin_telegram_id, "Audit actor ID")
    action = bounded_text(action, "audit action", 80)
    target_type = bounded_text(target_type, "audit target type", 80, required=False)
    admin_database.append_audit_record(
        conn,
        actor_id,
        action,
        target_type,
        str(target_id)[:128] if target_id is not None else None,
        json_details(details or {}),
        utc_now_string(),
    )

# ----------------------------- admin management ----------------------------
def add_admin(owner_telegram_id,new_admin_telegram_id,role="admin"):
    if role not in {"admin","support"}: raise ValueError("Role must be admin or support.")
    owner_telegram_id=positive_int(owner_telegram_id, "Owner Telegram ID"); new_admin_telegram_id=positive_int(new_admin_telegram_id, "Admin Telegram ID")
    if owner_telegram_id==new_admin_telegram_id: raise ValueError("The owner account cannot be changed.")
    with db_session() as c:
        begin_write_transaction(c); require_admin(c,owner_telegram_id,True)
        old=c.execute("SELECT role FROM admins WHERE telegram_id=?",(new_admin_telegram_id,)).fetchone()
        if old and old["role"]=="owner": raise ValueError("An owner account cannot be downgraded.")
        c.execute("INSERT INTO admins(telegram_id,role,added_at,added_by,is_active) VALUES(?,?,?,?,1) ON CONFLICT(telegram_id) DO UPDATE SET role=excluded.role,is_active=1",
          (new_admin_telegram_id,role,utc_now_string(),owner_telegram_id))
        log_action(c,owner_telegram_id,"admin_added_or_updated","admin",new_admin_telegram_id,{"role":role})
    return True
def deactivate_admin(owner_telegram_id,target_admin_telegram_id):
    owner_telegram_id=positive_int(owner_telegram_id, "Owner Telegram ID"); target_admin_telegram_id=positive_int(target_admin_telegram_id, "Admin Telegram ID")
    if owner_telegram_id==target_admin_telegram_id: raise ValueError("The owner cannot deactivate themselves.")
    with db_session() as c:
        begin_write_transaction(c); require_admin(c,owner_telegram_id,True)
        row=c.execute("SELECT role,is_active FROM admins WHERE telegram_id=?",(target_admin_telegram_id,)).fetchone()
        if row is None or row["role"]=="owner": raise ValueError("Admin not found or cannot be deactivated.")
        cur=c.execute("UPDATE admins SET is_active=0 WHERE telegram_id=? AND role!='owner' AND is_active=1",(target_admin_telegram_id,))
        if cur.rowcount!=1: raise ValueError("Admin is already inactive.")
        log_action(c,owner_telegram_id,"admin_deactivated","admin",target_admin_telegram_id)
    return True

# ----------------------------- users ----------------------------------------
def add_or_update_user(telegram_id,username=None,first_name=None,last_name=None):
    uid = positive_int(telegram_id, "Telegram ID")
    username = optional_profile_text(username, "username", 64)
    first_name = optional_profile_text(first_name, "first_name", 64)
    last_name = optional_profile_text(last_name, "last_name", 64)
    now=utc_now_string()
    with db_session() as c:
        c.execute("""INSERT INTO users(telegram_id,username,first_name,last_name,created_at,updated_at,is_blocked) VALUES(?,?,?,?,?,?,0)
        ON CONFLICT(telegram_id) DO UPDATE SET username=COALESCE(excluded.username,users.username),first_name=COALESCE(excluded.first_name,users.first_name),last_name=COALESCE(excluded.last_name,users.last_name),updated_at=excluded.updated_at""",
        (uid,username,first_name,last_name,now,now))
    return True
def list_users(admin_telegram_id,limit=100,offset=0):
    """List the bounded user profile projection for owner/admin roles only."""
    limit=max(1,min(int(limit),500)); offset=max(0,int(offset))
    with db_session() as c:
        require_manager(c,admin_telegram_id)
        rows=c.execute("""SELECT telegram_id,username,first_name,last_name,
            created_at,updated_at,is_blocked FROM users
            ORDER BY created_at DESC LIMIT ? OFFSET ?""",(limit,offset)).fetchall()
        return [dict(r) for r in rows]
def search_users(admin_telegram_id,search_text,limit=100):
    """Search the bounded user profile projection; support has no directory access."""
    s=str(search_text).strip()
    if not s: return []
    p=f"%{s}%"; limit=max(1,min(int(limit),500))
    with db_session() as c:
        require_manager(c,admin_telegram_id)
        rows=c.execute("""SELECT telegram_id,username,first_name,last_name,
            created_at,updated_at,is_blocked FROM users
            WHERE CAST(telegram_id AS TEXT) LIKE ? OR username LIKE ?
               OR first_name LIKE ? OR last_name LIKE ?
            ORDER BY created_at DESC LIMIT ?""",(p,p,p,p,limit)).fetchall()
        return [dict(r) for r in rows]
def set_user_blocked(admin_telegram_id,telegram_id,blocked):
    if type(blocked) is not bool:
        raise ValueError("blocked must be a boolean value.")
    uid=positive_int(telegram_id, "Telegram ID")
    now=utc_now_string()
    with db_session() as c:
        begin_write_transaction(c); require_admin(c,admin_telegram_id,True)
        user=c.execute("SELECT is_blocked FROM users WHERE telegram_id=?",(uid,)).fetchone()
        if user is None: raise ValueError("User not found.")
        was_blocked=bool(user["is_blocked"])
        cur=c.execute("UPDATE users SET is_blocked=?,updated_at=? WHERE telegram_id=?",(1 if blocked else 0,now,uid))
        if cur.rowcount!=1: raise ValueError("User block status could not be updated.")
        if blocked and not was_blocked:
            # A block is an access suspension: stop queued invites and enqueue
            # a durable VIP removal. Unblocking never silently restores access.
            c.execute("""UPDATE vip_membership_actions SET status='done',
                completed_at_utc=?,claim_token=NULL,lease_until_utc=NULL,
                last_error='account blocked; invite delivery cancelled'
                WHERE telegram_id=? AND action_type='create_invite'
                  AND status IN ('pending','sending','link_created','retryable','uncertain')""",(now,uid))
            membership=c.execute("SELECT subscription_id FROM vip_memberships WHERE telegram_id=?",(uid,)).fetchone()
            sub_id=int(membership["subscription_id"]) if membership else None
            if sub_id is None:
                latest=c.execute("SELECT id FROM subscriptions WHERE telegram_id=? ORDER BY id DESC LIMIT 1",(uid,)).fetchone()
                sub_id=int(latest["id"]) if latest else None
            if sub_id is not None:
                c.execute("""INSERT OR IGNORE INTO vip_membership_actions(
                    action_key,subscription_id,telegram_id,action_type,status,available_at_utc
                ) VALUES(?,?,?,'remove_member','pending',?)""",
                    (f"vip:{sub_id}:blocked:{uid}:{now}",sub_id,uid,now))
        log_action(c,admin_telegram_id,"user_block_status_changed","user","redacted",{"is_blocked":bool(blocked)})
    return True

# ----------------------------- payment requests -----------------------------
def create_payment_request(telegram_id,package_code):
    package_code=validate_package(package_code)
    uid=positive_int(telegram_id, "Telegram ID")
    with db_session() as c:
        user=c.execute("SELECT telegram_id,is_blocked FROM users WHERE telegram_id=?",(uid,)).fetchone()
        if user is None: raise ValueError("User is not registered.")
        if int(user["is_blocked"]): raise PermissionError("This user is blocked.")
        wallet_row=c.execute("SELECT value FROM app_settings WHERE key='tron_receiver_address'").fetchone()
        receiver_snapshot=validate_tron_address(wallet_row["value"]) if wallet_row else None
        if not receiver_snapshot:
            raise ValueError("TRON receiving wallet is not configured by the owner.")
        submitted=utc_now_string()
        cur=c.execute("INSERT INTO payment_requests(telegram_id,package_code,expected_amount_usdt,base_amount_usdt,discount_percent,network,receiver_address_snapshot,status,submitted_at) VALUES(?,?,?,?,0,?,?,'pending',?)",
          (uid,package_code,amount_string(PACKAGE_PRICES[package_code]),amount_string(PACKAGE_PRICES[package_code]),NETWORK_NAME,receiver_snapshot,submitted))
        rid=cur.lastrowid
    return {"payment_request_id":rid,"package_code":package_code,"amount_usdt":amount_string(PACKAGE_PRICES[package_code]),"network":NETWORK_NAME,"receiver_address":receiver_snapshot,"status":"pending"}
def submit_payment_txid(telegram_id,payment_request_id,txid):
    txid=validate_txid(txid)
    with db_session() as c:
        begin_write_transaction(c)
        req=c.execute("SELECT id,status,txid FROM payment_requests WHERE id=? AND telegram_id=?",(positive_int(payment_request_id, "Payment request ID"),positive_int(telegram_id, "Telegram ID"))).fetchone()
        if req is None: raise ValueError("Payment request not found.")
        if req["status"]!="pending" or req["txid"]: raise ValueError("Payment request is not awaiting a TXID.")
        try: cur=c.execute("UPDATE payment_requests SET txid=?,status='needs_review' WHERE id=? AND telegram_id=? AND status='pending' AND txid IS NULL",(txid,positive_int(payment_request_id, "Payment request ID"),positive_int(telegram_id, "Telegram ID")))
        except sqlite3.IntegrityError: raise ValueError("This TXID has already been submitted.")
        if cur.rowcount!=1: raise ValueError("Payment request could not be updated.")
    return True
def list_payment_requests(admin_telegram_id,status=None,limit=100):
    """Return full payment evidence only to the owner account."""
    limit=max(1,min(int(limit),500))
    with db_session() as c:
        require_admin(c,admin_telegram_id,True)
        sql="SELECT p.*,u.username,u.first_name,u.last_name FROM payment_requests p LEFT JOIN users u ON u.telegram_id=p.telegram_id"
        if status: rows=c.execute(sql+" WHERE p.status=? ORDER BY p.submitted_at DESC LIMIT ?",(status,limit)).fetchall()
        else: rows=c.execute(sql+" ORDER BY p.submitted_at DESC LIMIT ?",(limit,)).fetchall()
        return [dict(r) for r in rows]

# ----------------------------- TRON settings --------------------------------
def set_tron_receiver_address(owner_telegram_id,receiver_address):
    receiver_address=validate_tron_address(receiver_address)
    with db_session() as c:
        begin_write_transaction(c); require_admin(c,owner_telegram_id,True)
        c.execute("""INSERT INTO app_settings(key,value,updated_at,updated_by) VALUES('tron_receiver_address',?,?,?)
        ON CONFLICT(key) DO UPDATE SET value=excluded.value,updated_at=excluded.updated_at,updated_by=excluded.updated_by""",(receiver_address,utc_now_string(),positive_int(owner_telegram_id, "Owner Telegram ID")))
        log_action(c,owner_telegram_id,"tron_receiver_address_updated","setting","tron_receiver_address")
    return True
def get_tron_receiver_address():
    with db_session() as c:
        row=c.execute("SELECT value FROM app_settings WHERE key='tron_receiver_address'").fetchone()
        return row["value"] if row else None

# ----------------------------- verification ---------------------------------
def record_chain_verification(integration_secret,payment_request_id,verification_source,txid,chain_status,sender_address,receiver_address,received_amount_usdt,transfer_time_utc,token_contract,is_solidified,block_number,network=NETWORK_NAME):
    """Record an external provider's result; this function does not call TRON.

    Provider-supplied status/source/contract values are normalized to fixed
    allowlisted values before storage; unknown strings are never preserved.
    Our independent evaluation is stored in audit details and payment status.
    Only an allowlisted 'success' result can pass validation. A transfer must use the official
    Tether USDT TRC20 contract and be confirmed/solidified on TRON. The trusted
    integration must derive these fields from on-chain transaction/receipt data.
    Eligible needs_review requests can be retried; successful requests await
    owner confirmation and are locked. The integration must authenticate with
    GOLD_AI_TRON_INTEGRATION_SECRET before any database access.
    """
    authenticate_tron_integration(integration_secret)
    actor = TRON_INTEGRATION_ACTOR_ID
    rid=positive_int(payment_request_id, "Payment request ID")
    with db_session() as c:
        begin_write_transaction(c)
        req=c.execute("SELECT * FROM payment_requests WHERE id=?",(rid,)).fetchone()
        if req is None: raise ValueError("Payment request not found.")
        if req["status"] in {"confirmed","rejected","expired"}: raise ValueError("Payment request is in a final state.")
        if req["status"]!="needs_review": raise ValueError("Payment request is not eligible for verification.")
        errors=[]; norm_txid=None; amount=None; sender=None; receiver=None; transfer=None
        contract = token_contract.strip() if isinstance(token_contract, str) else ""
        if len(contract) > 128:
            contract = contract[:128]
            errors.append("token_contract_too_long")
        solidified = is_solidified is True
        try:
            block_no = validate_block_number(block_number)
        except (TypeError, ValueError):
            block_no = None
            errors.append("invalid_block_number")
        if contract != OFFICIAL_USDT_TRC20_CONTRACT:
            errors.append("usdt_contract_mismatch")
        if not solidified:
            errors.append("transaction_not_solidified")
        input_source = verification_source.strip() if isinstance(verification_source, str) else None
        input_chain_status = chain_status.strip().lower() if isinstance(chain_status, str) else None
        if input_source is not None and len(input_source) > 64:
            input_source = input_source[:64]
            errors.append("verification_source_too_long")
        if input_chain_status is not None and len(input_chain_status) > 64:
            input_chain_status = input_chain_status[:64]
            errors.append("chain_status_too_long")
        if input_source not in ALLOWED_VERIFICATION_SOURCES: errors.append("unapproved_verification_source")
        if input_chain_status not in ALLOWED_CHAIN_STATUSES: errors.append("unsupported_chain_status")
        elif input_chain_status!="success": errors.append("chain_status_not_success")
        try:
            norm_txid=validate_txid(txid)
            if req["txid"]!=norm_txid: errors.append("txid_mismatch")
        except Exception: errors.append("invalid_txid")
        try:
            amount=decimal_amount(received_amount_usdt)
            if amount<=0: errors.append("non_positive_amount")
        except Exception: errors.append("invalid_amount")
        try: sender=validate_tron_address(sender_address)
        except Exception: errors.append("missing_or_invalid_sender")
        try: receiver=validate_tron_address(receiver_address)
        except Exception: errors.append("missing_or_invalid_receiver")
        try: transfer=normalize_utc_timestamp(transfer_time_utc)
        except Exception: errors.append("missing_or_invalid_transfer_time")
        if not isinstance(network, str) or len(network) > 32 or network!=NETWORK_NAME: errors.append("network_mismatch")
        if req["network"]!=NETWORK_NAME: errors.append("request_network_mismatch")
        package=req["package_code"]
        official=PACKAGE_PRICES.get(package)
        if official is None: errors.append("unknown_package")
        expected_net=None
        try:
            base_stored=decimal_amount(req["base_amount_usdt"] or req["expected_amount_usdt"])
            discount_percent=int(req["discount_percent"] or 0)
            if discount_percent < 0 or discount_percent > 99: raise ValueError("invalid discount")
            expected_net=(official * Decimal(100-discount_percent) / Decimal(100)).quantize(Decimal("0.000001")) if official is not None else None
            if official is None or base_stored!=official: errors.append("stored_package_price_mismatch")
            if expected_net is None or decimal_amount(req["expected_amount_usdt"])!=expected_net: errors.append("discounted_price_mismatch")
            if bool(req["discount_code_id"]) == bool(req["referral_reward_id"]) and discount_percent != 0:
                errors.append("discount_reference_mismatch")
            if discount_percent == 0 and (req["discount_code_id"] or req["referral_reward_id"]):
                errors.append("discount_reference_mismatch")
            if req["discount_code_id"]:
                redemption=c.execute("SELECT 1 FROM discount_redemptions WHERE discount_code_id=? AND telegram_id=? AND payment_request_id=?",
                    (req["discount_code_id"],req["telegram_id"],rid)).fetchone()
                if redemption is None: errors.append("discount_redemption_missing")
            if req["referral_reward_id"]:
                redemption=c.execute("SELECT 1 FROM referral_reward_redemptions WHERE referral_reward_id=? AND beneficiary_telegram_id=? AND payment_request_id=?",
                    (req["referral_reward_id"],req["telegram_id"],rid)).fetchone()
                if redemption is None: errors.append("referral_reward_redemption_missing")
        except Exception: errors.append("invalid_stored_package_price")
        if amount is not None and expected_net is not None and amount!=expected_net: errors.append("received_amount_mismatch")
        configured=req["receiver_address_snapshot"]
        if not configured or receiver!=configured: errors.append("request_receiver_snapshot_mismatch")
        if transfer is not None:
            try: validate_transfer_time(transfer,req["submitted_at"])
            except Exception: errors.append("transfer_time_invalid")
        success=not errors
        payment_status="verified_waiting_owner" if success else "needs_review"
        evaluation_status="passed" if success else "needs_review"
        # Persist only allowlisted provider labels. Unknown provider text is
        # reduced to a fixed marker so arbitrary response content cannot enter
        # payment records, audit details, or owner-facing results.
        stored_chain=input_chain_status if input_chain_status in ALLOWED_CHAIN_STATUSES else "unknown"
        stored_source=input_source if input_source in ALLOWED_VERIFICATION_SOURCES else "unapproved"
        stored_contract=contract if contract == OFFICIAL_USDT_TRC20_CONTRACT else None
        cur=c.execute("""UPDATE payment_requests SET sender_address=?,receiver_address=?,received_amount_usdt=?,transfer_time_utc=?,chain_status=?,token_contract=?,is_solidified=?,block_number=?,status=?,verified_at=?
        WHERE id=? AND txid=? AND status='needs_review' AND verified_at IS NULL""",
          (sender,receiver,amount_string(amount) if amount is not None else None,transfer.isoformat() if transfer else None,stored_chain,stored_contract,1 if solidified else 0,block_no,payment_status,utc_now_string() if success else None,rid,req["txid"]))
        if cur.rowcount!=1: raise ValueError("Verification result could not be saved safely.")
        log_action(c,actor,"chain_verification_attempt","payment_request",rid,{
          "actor_type":"authenticated_tron_integration","verification_source":stored_source,
          "input_chain_status":stored_chain,"evaluation_status":evaluation_status,
          "payment_status":payment_status,"success":success,"errors":errors,
          "token_contract":stored_contract,"is_solidified":solidified,"block_number":block_no,
          "verified_at_set":success})
    return {"payment_request_id":rid,"chain_status":stored_chain,"evaluation_status":evaluation_status,"payment_status":payment_status,"success":success,"errors":errors}

# ----------------------------- payment confirmation -------------------------
def confirm_payment(owner_telegram_id,payment_request_id):
    now=utc_now(); owner=positive_int(owner_telegram_id, "Owner Telegram ID"); rid=positive_int(payment_request_id, "Payment request ID")
    with db_session() as c:
        begin_write_transaction(c); require_admin(c,owner,True)
        req=c.execute("SELECT * FROM payment_requests WHERE id=?",(rid,)).fetchone()
        if req is None: raise ValueError("Payment request not found.")
        if req["status"]!="verified_waiting_owner": raise ValueError("Payment has not passed verification.")
        if not req["txid"]: raise ValueError("Payment request has no TXID.")
        txid=validate_txid(req["txid"]); package=validate_package(req["package_code"]); official=PACKAGE_PRICES[package]
        base_amount=decimal_amount(req["base_amount_usdt"] or req["expected_amount_usdt"])
        discount_percent=int(req["discount_percent"] or 0)
        if base_amount!=official: raise ValueError("Stored base package price does not match official price.")
        if discount_percent < 0 or discount_percent > 99: raise ValueError("Invalid discount percentage.")
        expected_net=(official * Decimal(100-discount_percent) / Decimal(100)).quantize(Decimal("0.000001"))
        if decimal_amount(req["expected_amount_usdt"])!=expected_net: raise ValueError("Stored discounted price is inconsistent.")
        if decimal_amount(req["received_amount_usdt"])!=expected_net: raise ValueError("Received amount does not match discounted package price.")
        if bool(req["discount_code_id"]) == bool(req["referral_reward_id"]) and discount_percent != 0: raise ValueError("Discount reference is invalid.")
        if discount_percent == 0 and (req["discount_code_id"] or req["referral_reward_id"]): raise ValueError("Discount reference is invalid.")
        if req["discount_code_id"] and c.execute("SELECT 1 FROM discount_redemptions WHERE discount_code_id=? AND telegram_id=? AND payment_request_id=?",(req["discount_code_id"],req["telegram_id"],rid)).fetchone() is None: raise ValueError("Discount redemption is missing.")
        if req["referral_reward_id"] and c.execute("SELECT 1 FROM referral_reward_redemptions WHERE referral_reward_id=? AND beneficiary_telegram_id=? AND payment_request_id=?",(req["referral_reward_id"],req["telegram_id"],rid)).fetchone() is None: raise ValueError("Referral reward redemption is missing.")
        if req["network"]!=NETWORK_NAME: raise ValueError("Payment network mismatch.")
        if req["chain_status"]!="success": raise ValueError("Blockchain verification is not successful.")
        if req["token_contract"] != OFFICIAL_USDT_TRC20_CONTRACT: raise ValueError("USDT token contract is not the official TRON contract.")
        if req["is_solidified"] != 1: raise ValueError("TRON transaction is not solidified.")
        if not req["block_number"] or int(req["block_number"]) <= 0: raise ValueError("Solidified block number is missing.")
        if not req["verified_at"]: raise ValueError("Successful verification timestamp is missing.")
        if not req["sender_address"] or not req["receiver_address"]: raise ValueError("Verified sender or receiver is missing.")
        validate_tron_address(req["sender_address"]); validate_tron_address(req["receiver_address"])
        configured=req["receiver_address_snapshot"]
        if not configured or req["receiver_address"]!=configured: raise ValueError("Receiver does not match the wallet snapshot saved with this request.")
        if not req["transfer_time_utc"]: raise ValueError("Transfer time is missing.")
        transfer=validate_transfer_time(req["transfer_time_utc"],req["submitted_at"])
        if transfer>now+TRANSFER_CLOCK_TOLERANCE: raise ValueError("Transfer time cannot be in the future.")
        dup=c.execute("SELECT id FROM payment_requests WHERE txid=? AND id!=? LIMIT 1",(txid,rid)).fetchone()
        if dup: raise ValueError("TXID is already linked to another payment request.")
        if c.execute("SELECT id FROM subscriptions WHERE payment_request_id=?",(rid,)).fetchone(): raise ValueError("This payment already created a subscription.")
        user=c.execute("SELECT is_blocked FROM users WHERE telegram_id=?",(int(req["telegram_id"]),)).fetchone()
        if user is None: raise ValueError("Payment customer does not exist.")
        if int(user["is_blocked"]): raise PermissionError("Blocked users cannot receive a subscription.")
        existing=c.execute("""SELECT status,starts_at_utc,ends_at_utc FROM subscriptions
            WHERE telegram_id=? AND status!='cancelled'""",(int(req["telegram_id"]),)).fetchall()
        future_ends=[]
        for row in existing:
            st=normalize_utc_timestamp(row["starts_at_utc"]); en=normalize_utc_timestamp(row["ends_at_utc"])
            if st>=en: raise ValueError("Existing subscription has invalid dates.")
            if row["status"]=="expired":
                if st>now or en>now:
                    raise ValueError("Expired subscription has a future date; status/date conflict.")
                continue
            if row["status"]!="active":
                raise ValueError("Existing subscription has an unsupported status.")
            if en<=now:
                raise ValueError("Active subscription has already ended; expire it before confirming payment.")
            future_ends.append(en)
        start=max(future_ends) if future_ends else now; end=start+timedelta(days=PACKAGE_DURATIONS_DAYS[package])
        cur=c.execute("INSERT INTO subscriptions(telegram_id,payment_request_id,package_code,starts_at_utc,ends_at_utc,status,created_at,created_by) VALUES(?,?,?,?,?,'active',?,?)",
          (int(req["telegram_id"]),rid,package,start.isoformat(),end.isoformat(),now.isoformat(),owner))
        sid=cur.lastrowid
        c.execute("""INSERT OR IGNORE INTO vip_membership_actions(
            action_key,subscription_id,telegram_id,action_type,status,available_at_utc
        ) VALUES(?,?,?,'create_invite','pending',?)""",
            (f"vip:{sid}:create_invite",sid,int(req["telegram_id"]),now.isoformat()))
        updated=c.execute("UPDATE payment_requests SET status='confirmed',confirmed_at=?,resolved_at_utc=?,confirmed_by=? WHERE id=? AND status='verified_waiting_owner'",(now.isoformat(),now.isoformat(),owner,rid))
        if updated.rowcount!=1: raise ValueError("Payment confirmation failed.")
        if req["referral_reward_id"]:
            c.execute("UPDATE referral_rewards SET redeemed_at_utc=? WHERE id=? AND beneficiary_telegram_id=? AND redeemed_at_utc IS NULL",
                (now.isoformat(),req["referral_reward_id"],req["telegram_id"]))
        log_action(c,owner,"payment_confirmed_and_subscription_created","payment_request",rid,{"subscription_id":sid,"package_code":package,"base_amount_usdt":amount_string(official),"discount_percent":discount_percent,"amount_usdt":amount_string(expected_net),"starts_at_utc":start.isoformat(),"ends_at_utc":end.isoformat()})
        referral=c.execute("SELECT * FROM referrals WHERE referred_telegram_id=? AND status='pending'",(int(req["telegram_id"]),)).fetchone()
        if referral is not None:
            for beneficiary in (int(referral["referrer_telegram_id"]),int(referral["referred_telegram_id"])):
                reward_code="REF"+secrets.token_hex(6).upper()
                c.execute("INSERT INTO referral_rewards(referral_id,beneficiary_telegram_id,reward_code,discount_percent) VALUES(?,?,?,20)",
                    (int(referral["id"]),beneficiary,reward_code))
            c.execute("UPDATE referrals SET status='rewarded',rewarded_at_utc=? WHERE id=? AND status='pending'",(now.isoformat(),int(referral["id"])))
            log_action(c,owner,"referral_rewards_issued","referral",referral["id"],{"discount_percent":20,"reward_count":2})
    return {"success":True,"payment_request_id":rid,"subscription_id":sid,"telegram_id":int(req["telegram_id"]),"package_code":package,"starts_at_utc":start.isoformat(),"ends_at_utc":end.isoformat()}

def reject_payment(admin_telegram_id,payment_request_id,reason):
    reason=bounded_text(reason, "rejection reason", 500)
    with db_session() as c:
        begin_write_transaction(c); require_admin(c,admin_telegram_id,True)
        req=c.execute("SELECT id,status,discount_code_id,referral_reward_id FROM payment_requests WHERE id=?",(positive_int(payment_request_id, "Payment request ID"),)).fetchone()
        if req is None: raise ValueError("Payment request not found.")
        if req["status"] in {"confirmed","rejected","expired"}: raise ValueError("Payment request cannot be rejected in this state.")
        cur=c.execute("UPDATE payment_requests SET status='rejected',rejection_reason=?,resolved_at_utc=? WHERE id=? AND status NOT IN ('confirmed','rejected','expired')",(reason,utc_now_string(),positive_int(payment_request_id, "Payment request ID")))
        if cur.rowcount!=1: raise ValueError("Payment rejection failed.")
        if req["discount_code_id"]:
            released=c.execute("DELETE FROM discount_redemptions WHERE payment_request_id=? AND discount_code_id=?",
                (positive_int(payment_request_id, "Payment request ID"),req["discount_code_id"]))
            if released.rowcount:
                c.execute("UPDATE discount_codes SET uses_count=MAX(uses_count-1,0) WHERE id=?",(req["discount_code_id"],))
        if req["referral_reward_id"]:
            released=c.execute("DELETE FROM referral_reward_redemptions WHERE payment_request_id=? AND referral_reward_id=?",
                (positive_int(payment_request_id, "Payment request ID"),req["referral_reward_id"]))
            if released.rowcount:
                c.execute("UPDATE referral_rewards SET redeemed_at_utc=NULL WHERE id=? AND redeemed_at_utc IS NOT NULL",
                    (req["referral_reward_id"],))
        log_action(c,admin_telegram_id,"payment_rejected","payment_request",payment_request_id,{"reason_recorded":bool(reason)})
    return True

# ----------------------------- subscriptions --------------------------------
# Reserved audit actor for automated system jobs. Telegram user IDs are positive;
# admin_logs intentionally has no foreign key to admins so system events can be recorded.
SYSTEM_AUDIT_ACTOR_ID = 0

def expire_subscriptions(db_path: Optional[str]=None):
    """Expire elapsed subscriptions and audit every state transition atomically.

    db_path is optional and exists to support isolated database testing.
    """
    now = utc_now_string()
    with db_session(db_path) as c:
        begin_write_transaction(c)
        due = c.execute(
            "SELECT id, telegram_id, starts_at_utc, ends_at_utc "
            "FROM subscriptions WHERE status='active' AND ends_at_utc<=? "
            "ORDER BY id",
            (now,),
        ).fetchall()
        expired_count = 0
        for sub in due:
            cur = c.execute(
                "UPDATE subscriptions SET status='expired' "
                "WHERE id=? AND status='active' AND ends_at_utc<=?",
                (sub["id"], now),
            )
            if cur.rowcount != 1:
                continue
            remaining = c.execute("""SELECT id FROM subscriptions
                WHERE telegram_id=? AND status='active'
                  AND starts_at_utc<=? AND ends_at_utc>?
                ORDER BY ends_at_utc DESC LIMIT 1""",(sub["telegram_id"],now,now)).fetchone()
            if remaining is None:
                c.execute("""UPDATE vip_membership_actions SET status='done',
                    completed_at_utc=?,last_error='subscription expired before invite delivery',
                    claim_token=NULL,lease_until_utc=NULL
                    WHERE subscription_id=? AND action_type='create_invite'
                      AND status IN ('pending','retryable','link_created')""",
                    (now,sub["id"]))
                c.execute("""INSERT OR IGNORE INTO vip_membership_actions(
                    action_key,subscription_id,telegram_id,action_type,status,available_at_utc
                ) VALUES(?,?,?,'remove_member','pending',?)""",
                    (f"vip:{sub['id']}:remove_member",sub["id"],sub["telegram_id"],now))
            log_action(
                c,
                SYSTEM_AUDIT_ACTOR_ID,
                "subscription_expired_automatically",
                "subscription",
                sub["id"],
                {
                    "actor_type": "system",
                    "previous_status": "active",
                    "new_status": "expired",
                    "starts_at_utc": sub["starts_at_utc"],
                    "ends_at_utc": sub["ends_at_utc"],
                    "expired_at_utc": now,
                },
            )
            expired_count += 1
        return expired_count

def expire_payment_requests(max_age_hours=24, now=None, db_path: Optional[str]=None):
    """Expire abandoned payment requests and release reserved discounts/rewards."""
    if type(max_age_hours) is not int or not 1 <= max_age_hours <= 720:
        raise ValueError("max_age_hours must be between 1 and 720")
    instant=now or utc_now()
    if not isinstance(instant,datetime) or instant.tzinfo is None:
        raise ValueError("now must be a timezone-aware datetime")
    cutoff=(instant.astimezone(timezone.utc)-timedelta(hours=max_age_hours)).isoformat()
    with db_session(db_path) as c:
        begin_write_transaction(c)
        # Only abandoned requests with no submitted TXID may expire
        # automatically. Once a customer submits a transaction, preserve the
        # record for verification/owner review even if review exceeds the TTL.
        due=c.execute("""SELECT id,discount_code_id,referral_reward_id FROM payment_requests
            WHERE status='pending' AND (txid IS NULL OR trim(txid)='')
              AND submitted_at<=? ORDER BY id""",(cutoff,)).fetchall()
        expired=0
        for req in due:
            cur=c.execute("""UPDATE payment_requests SET status='expired',resolved_at_utc=?
                WHERE id=? AND status IN ('pending','needs_review','verified_waiting_owner')""",(instant.astimezone(timezone.utc).isoformat(),req["id"]))
            if cur.rowcount!=1:
                continue
            if req["discount_code_id"]:
                released=c.execute("DELETE FROM discount_redemptions WHERE payment_request_id=? AND discount_code_id=?",
                    (req["id"],req["discount_code_id"]))
                if released.rowcount:
                    c.execute("UPDATE discount_codes SET uses_count=MAX(uses_count-1,0) WHERE id=?",(req["discount_code_id"],))
            if req["referral_reward_id"]:
                released=c.execute("DELETE FROM referral_reward_redemptions WHERE payment_request_id=? AND referral_reward_id=?",
                    (req["id"],req["referral_reward_id"]))
                if released.rowcount:
                    c.execute("UPDATE referral_rewards SET redeemed_at_utc=NULL WHERE id=? AND redeemed_at_utc IS NOT NULL",
                        (req["referral_reward_id"],))
            log_action(c,SYSTEM_AUDIT_ACTOR_ID,"payment_request_expired","payment_request",req["id"],
                {"actor_type":"system","reason":"request_ttl_elapsed","max_age_hours":max_age_hours})
            expired+=1
        return expired

def list_subscriptions(admin_telegram_id,status=None,limit=100):
    """List subscription records for owner/admin roles, not support."""
    limit=max(1,min(int(limit),500))
    with db_session() as c:
        require_manager(c,admin_telegram_id)
        sql="""SELECT s.id,s.telegram_id,s.payment_request_id,s.package_code,
            s.starts_at_utc,s.ends_at_utc,s.status,s.created_at,s.created_by,
            u.username,u.first_name,u.last_name
            FROM subscriptions s LEFT JOIN users u ON u.telegram_id=s.telegram_id"""
        rows=c.execute(sql+(" WHERE s.status=?" if status else "")+" ORDER BY s.ends_at_utc DESC LIMIT ?",((status,limit) if status else (limit,))).fetchall()
        return [dict(r) for r in rows]
def get_user_active_subscription(telegram_id):
    now=utc_now_string()
    with db_session() as c:
        row=c.execute("SELECT * FROM subscriptions WHERE telegram_id=? AND status='active' AND starts_at_utc<=? AND ends_at_utc>? ORDER BY ends_at_utc DESC LIMIT 1",(positive_int(telegram_id, "Telegram ID"),now,now)).fetchone()
        return dict(row) if row else None

def extend_subscription(admin_telegram_id,subscription_id,extra_days,reason):
    extra_days=positive_int(extra_days, "Extension days"); reason=bounded_text(reason, "extension reason", 500); sid=positive_int(subscription_id, "Subscription ID")
    if extra_days<=0: raise ValueError("Extension days must be positive.")
    if not reason: raise ValueError("Extension reason is required.")
    now=utc_now()
    with db_session() as c:
        begin_write_transaction(c); require_admin(c,admin_telegram_id,True)
        sub=c.execute("SELECT * FROM subscriptions WHERE id=?",(sid,)).fetchone()
        if sub is None: raise ValueError("Subscription not found.")
        status=sub["status"]
        if status=="cancelled": raise ValueError("Cancelled subscriptions cannot be extended.")
        if status not in {"active","expired"}: raise ValueError("Unsupported subscription state.")
        uid=int(sub["telegram_id"]); old_start=normalize_utc_timestamp(sub["starts_at_utc"]); old_end=normalize_utc_timestamp(sub["ends_at_utc"])
        if old_start>=old_end: raise ValueError("Subscription has invalid date range.")
        # Status/date consistency is strict: do not silently repair stale rows.
        if status=="expired":
            if old_end>now: raise ValueError("Expired subscription has a future end date; status/date conflict.")
            if old_start>now: raise ValueError("Expired subscription cannot have a future start date.")
            new_start=now; base_end=now
        else: # active
            if old_end<=now: raise ValueError("Active subscription has already ended; expire it before extending.")
            new_start=old_start; base_end=old_end
        new_end=base_end+timedelta(days=extra_days)
        others=c.execute("SELECT id,starts_at_utc,ends_at_utc,status FROM subscriptions WHERE telegram_id=? AND id!=? AND status!='cancelled'",(uid,sid)).fetchall()
        for other in others:
            os_=normalize_utc_timestamp(other["starts_at_utc"]); oe=normalize_utc_timestamp(other["ends_at_utc"])
            if os_>=oe: raise ValueError("Another subscription has an invalid date range.")
            if os_<new_end and oe>new_start: raise ValueError("Another subscription period overlaps the proposed extension. Extend the later subscription instead.")
        cur=c.execute("UPDATE subscriptions SET starts_at_utc=?,ends_at_utc=?,status='active' WHERE id=? AND status=?",(new_start.isoformat(),new_end.isoformat(),sid,status))
        if cur.rowcount!=1: raise ValueError("Subscription extension failed.")
        # If an expired subscriber was already removed from VIP, extending
        # the subscription must queue a fresh invite. Avoid duplicating an
        # invitation that is already active or a member who is already joined.
        membership=c.execute("SELECT status,invite_expires_at_utc FROM vip_memberships WHERE telegram_id=?",(uid,)).fetchone()
        needs_invite=(membership is None or membership["status"]=="removed"
            or (membership["status"]=="pending_invite" and
                (not membership["invite_expires_at_utc"] or
                 normalize_utc_timestamp(membership["invite_expires_at_utc"])<=now)))
        pending_invite=c.execute("""SELECT 1 FROM vip_membership_actions
            WHERE subscription_id=? AND action_type='create_invite'
              AND status IN ('pending','sending','link_created','retryable') LIMIT 1""",(sid,)).fetchone()
        if needs_invite and pending_invite is None:
            action_key=f"vip:{sid}:extension:{new_end.isoformat()}:create_invite"
            c.execute("""INSERT OR IGNORE INTO vip_membership_actions(
                action_key,subscription_id,telegram_id,action_type,status,available_at_utc
            ) VALUES(?,?,?,'create_invite','pending',?)""",
                (action_key,sid,uid,now.isoformat()))
        log_action(c,admin_telegram_id,"subscription_extended","subscription",sid,{"previous_status":status,"old_starts_at_utc":old_start.isoformat(),"new_starts_at_utc":new_start.isoformat(),"old_ends_at_utc":old_end.isoformat(),"new_ends_at_utc":new_end.isoformat(),"extra_days":extra_days,"reason_recorded":bool(reason)})
    return {"success":True,"subscription_id":sid,"old_ends_at_utc":old_end.isoformat(),"new_ends_at_utc":new_end.isoformat(),"extra_days":extra_days}
def cancel_subscription(admin_telegram_id,subscription_id,reason):
    reason=bounded_text(reason, "cancellation reason", 500)
    with db_session() as c:
        begin_write_transaction(c); require_admin(c,admin_telegram_id,True)
        sub=c.execute("SELECT id,telegram_id,status,ends_at_utc FROM subscriptions WHERE id=?",(positive_int(subscription_id, "Subscription ID"),)).fetchone()
        if sub is None: raise ValueError("Subscription not found.")
        if sub["status"]=="cancelled": raise ValueError("Subscription is already cancelled.")
        cur=c.execute("UPDATE subscriptions SET status='cancelled' WHERE id=? AND status IN ('active','expired')",(positive_int(subscription_id, "Subscription ID"),))
        if cur.rowcount!=1: raise ValueError("Subscription cancellation failed.")
        now=utc_now_string()
        # Do not deliver a pending invite for a subscription the owner cancelled.
        c.execute("""UPDATE vip_membership_actions SET status='done',
            completed_at_utc=?,claim_token=NULL,lease_until_utc=NULL,
            last_error='subscription cancelled before invite delivery'
            WHERE subscription_id=? AND action_type='create_invite'
              AND status IN ('pending','retryable','link_created')""",(now,subscription_id))
        # Queue removal atomically; the worker checks for another active
        # subscription before kicking the user, so renewals remain protected.
        c.execute("""INSERT OR IGNORE INTO vip_membership_actions(
            action_key,subscription_id,telegram_id,action_type,status,available_at_utc
        ) VALUES(?,?,?,'remove_member','pending',?)""",
            (f"vip:{subscription_id}:cancel_remove_member",subscription_id,int(sub["telegram_id"]),now))
        log_action(c,admin_telegram_id,"subscription_cancelled","subscription",subscription_id,{"previous_status":sub["status"],"previous_ends_at_utc":sub["ends_at_utc"],"reason_recorded":bool(reason)})
    return True

# ----------------------------- dashboard ------------------------------------
def dashboard_summary(admin_telegram_id):
    now=utc_now_string()
    with db_session() as c:
        require_admin(c,admin_telegram_id)
        def count(sql,args=()): return c.execute(sql,args).fetchone()["total"]
        return {"version":VERSION,"users_total":count("SELECT COUNT(*) total FROM users"),"users_blocked":count("SELECT COUNT(*) total FROM users WHERE is_blocked=1"),
          "pending_payments":count("SELECT COUNT(*) total FROM payment_requests WHERE status IN ('pending','needs_review','verified_waiting_owner')"),
          "confirmed_payments":count("SELECT COUNT(*) total FROM payment_requests WHERE status='confirmed'"),
          "active_subscriptions":count("SELECT COUNT(*) total FROM subscriptions WHERE status='active' AND starts_at_utc<=? AND ends_at_utc>?",(now,now)),
          "scheduled_subscriptions":count("SELECT COUNT(*) total FROM subscriptions WHERE status='active' AND starts_at_utc>? AND ends_at_utc>?",(now,now)),
          "expired_subscriptions":count("SELECT COUNT(*) total FROM subscriptions WHERE status='expired' OR (status='active' AND ends_at_utc<=?)",(now,)),
          "cancelled_subscriptions":count("SELECT COUNT(*) total FROM subscriptions WHERE status='cancelled'"),"generated_at_utc":now}

if __name__=="__main__":
    print(f"GOLD AI ELITE admin_panel.py Version {VERSION}")
    print("Independent backend; no live bot, Telegram, TRON, or default DB initialization.")
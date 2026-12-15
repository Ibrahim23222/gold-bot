import json
import os
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

import importlib.util
import sys
from concurrent.futures import ThreadPoolExecutor

ROOT = Path(__file__).resolve().parent
DB_SPEC = importlib.util.spec_from_file_location(
    "admin_database", ROOT / "admin_database.py"
)
db_module = importlib.util.module_from_spec(DB_SPEC)
sys.modules["admin_database"] = db_module
DB_SPEC.loader.exec_module(db_module)

import admin_panel as panel


class AdminPanel412SecurityTests(unittest.TestCase):
    def test_optional_profile_fields_are_bounded_and_reject_controls(self):
        self.assertIsNone(panel.optional_profile_text(None, "username"))
        self.assertIsNone(panel.optional_profile_text("   ", "username"))
        self.assertEqual(panel.optional_profile_text(" trader_1 ", "username"), "trader_1")
        self.assertEqual(panel.optional_profile_text("متداول", "first_name"), "متداول")
        for value in (123, "x" * 65, "name\\nmalicious", "name\\x00hidden"):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    panel.optional_profile_text(value, "profile field")

    def test_secret_configuration_and_comparison(self):
        secret = "TEST_ONLY_TRON_INTEGRATION_SECRET_123456789"
        old = os.environ.get(panel.TRON_INTEGRATION_SECRET_ENV)
        try:
            os.environ.pop(panel.TRON_INTEGRATION_SECRET_ENV, None)
            with self.assertRaises(PermissionError):
                panel.authenticate_tron_integration(secret)

            os.environ[panel.TRON_INTEGRATION_SECRET_ENV] = "too-short"
            with self.assertRaises(PermissionError):
                panel.authenticate_tron_integration(secret)

            os.environ[panel.TRON_INTEGRATION_SECRET_ENV] = " " * 40
            with self.assertRaises(PermissionError):
                panel.authenticate_tron_integration(secret)

            os.environ[panel.TRON_INTEGRATION_SECRET_ENV] = secret
            panel.authenticate_tron_integration(secret)
            with self.assertRaises(PermissionError):
                panel.authenticate_tron_integration("wrong-secret-that-is-long-enough-123")
            with self.assertRaises(PermissionError):
                panel.authenticate_tron_integration("123456789")
        finally:
            if old is None:
                os.environ.pop(panel.TRON_INTEGRATION_SECRET_ENV, None)
            else:
                os.environ[panel.TRON_INTEGRATION_SECRET_ENV] = old

    def test_strict_block_number_validation(self):
        for value in (True, False, 12.8, 12.0, None, "12.8", "-1", 0, "", "１２", 2**63, str(2**63)):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    panel.validate_block_number(value)
        self.assertEqual(panel.validate_block_number(12), 12)
        self.assertEqual(panel.validate_block_number("12"), 12)
        self.assertEqual(panel.validate_block_number(" 12 "), 12)

    def test_legacy_owner_id_rejected_before_database_access(self):
        # Configure a valid integration secret so this proves the legacy owner
        # Telegram ID is not accepted as an authentication substitute.
        key = panel.TRON_INTEGRATION_SECRET_ENV
        old = os.environ.get(key)
        os.environ[key] = "TEST_ONLY_TRON_INTEGRATION_SECRET_123456789"
        try:
            with self.assertRaises(PermissionError):
                panel.record_chain_verification(
                    "123456789", 1, "tron_provider", "a" * 64, "success",
                    "TQn9Y2khEsLJW1ChVWFMSMeRDow5KcbLSE",
                    "TLvmG1D1GmcDuxM2qVRH6HrkRTUWPF5DNY",
                    "50", panel.utc_now_string(),
                    panel.OFFICIAL_USDT_TRC20_CONTRACT, True, 123
                )
        finally:
            if old is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = old

    def test_authenticated_integration_audit_and_payment_flow(self):
        secret = "TEST_ONLY_TRON_INTEGRATION_SECRET_123456789"
        owner_secret = "TEST_ONLY_OWNER_BOOTSTRAP_SECRET_123456789"
        receiver = "TLvmG1D1GmcDuxM2qVRH6HrkRTUWPF5DNY"
        sender = "TQn9Y2khEsLJW1ChVWFMSMeRDow5KcbLSE"

        with tempfile.TemporaryDirectory() as tmp:
            db_path = str(Path(tmp) / "test.sqlite3")
            old_db = os.environ.get("GOLD_AI_ADMIN_DB_PATH")
            old_owner = os.environ.get("GOLD_AI_OWNER_SETUP_SECRET")
            old_integration = os.environ.get(panel.TRON_INTEGRATION_SECRET_ENV)
            try:
                os.environ["GOLD_AI_ADMIN_DB_PATH"] = db_path
                os.environ["GOLD_AI_OWNER_SETUP_SECRET"] = owner_secret
                os.environ[panel.TRON_INTEGRATION_SECRET_ENV] = secret

                panel.initialize_database()
                panel.initialize_owner(123456789, owner_secret)
                panel.add_or_update_user(555001, username="security_test")
                panel.set_tron_receiver_address(123456789, receiver)
                request = panel.create_payment_request(555001, "monthly")
                txid = "c" * 64
                panel.submit_payment_txid(555001, request["payment_request_id"], txid)

                result = panel.record_chain_verification(
                    secret, request["payment_request_id"], "tron_provider",
                    txid, "success", sender, receiver, "50",
                    panel.utc_now_string(), panel.OFFICIAL_USDT_TRC20_CONTRACT,
                    True, "123456"
                )
                self.assertTrue(result["success"])

                subscription = panel.confirm_payment(123456789, request["payment_request_id"])
                self.assertTrue(subscription["success"])

                with sqlite3.connect(db_path) as conn:
                    row = conn.execute(
                        "SELECT admin_telegram_id, details FROM admin_logs "
                        "WHERE action='chain_verification_attempt' ORDER BY id DESC LIMIT 1"
                    ).fetchone()
                    self.assertIsNotNone(row)
                    self.assertEqual(row[0], 0)
                    details = json.loads(row[1])
                    self.assertEqual(details["actor_type"], "authenticated_tron_integration")
                    self.assertNotIn(secret, row[1])
                    count = conn.execute(
                        "SELECT COUNT(*) FROM subscriptions WHERE payment_request_id=?",
                        (request["payment_request_id"],)
                    ).fetchone()[0]
                    self.assertEqual(count, 1)
                    resolved_at = conn.execute(
                        "SELECT resolved_at_utc FROM payment_requests WHERE id=?",
                        (request["payment_request_id"],)
                    ).fetchone()[0]
                    self.assertTrue(resolved_at)
                    payment_audit = conn.execute(
                        "SELECT details FROM admin_logs "
                        "WHERE action='payment_confirmed_and_subscription_created' "
                        "ORDER BY id DESC LIMIT 1"
                    ).fetchone()
                    self.assertIsNotNone(payment_audit)
                    audit_text = payment_audit[0]
                    audit_details = json.loads(audit_text)
                    self.assertNotIn("txid", audit_details)
                    self.assertNotIn("telegram_id", audit_details)
                    self.assertNotIn(txid, audit_text)
                    self.assertNotIn(sender, audit_text)
                    self.assertNotIn(receiver, audit_text)

                # Unknown provider labels and contract text are reduced to
                # fixed safe values before entering payment/audit records.
                request2 = panel.create_payment_request(555001, "monthly")
                txid2 = "d" * 64
                panel.submit_payment_txid(555001, request2["payment_request_id"], txid2)
                source_secret = "PROVIDER_RESPONSE_SECRET_SOURCE"
                status_secret = "PROVIDER_RESPONSE_SECRET_STATUS"
                contract_secret = "PROVIDER_RESPONSE_SECRET_CONTRACT"
                rejected = panel.record_chain_verification(
                    secret, request2["payment_request_id"], source_secret,
                    txid2, status_secret, sender, receiver, "50",
                    panel.utc_now_string(), contract_secret, True, 123456
                )
                self.assertFalse(rejected["success"])
                self.assertEqual(rejected["chain_status"], "unknown")
                with sqlite3.connect(db_path) as conn:
                    stored = conn.execute(
                        "SELECT chain_status,token_contract FROM payment_requests WHERE id=?",
                        (request2["payment_request_id"],)
                    ).fetchone()
                    audit = conn.execute(
                        "SELECT details FROM admin_logs WHERE action='chain_verification_attempt' "
                        "ORDER BY id DESC LIMIT 1"
                    ).fetchone()[0]
                self.assertEqual(stored, ("unknown", None))
                self.assertNotIn(source_secret, audit)
                self.assertNotIn(status_secret, audit)
                self.assertNotIn(contract_secret, audit)
                self.assertEqual(json.loads(audit)["verification_source"], "unapproved")
            finally:
                for key, value in (
                    ("GOLD_AI_ADMIN_DB_PATH", old_db),
                    ("GOLD_AI_OWNER_SETUP_SECRET", old_owner),
                    (panel.TRON_INTEGRATION_SECRET_ENV, old_integration),
                ):
                    if value is None:
                        os.environ.pop(key, None)
                    else:
                        os.environ[key] = value

    def test_strict_positive_identifiers_reject_bool_float_and_bad_strings(self):
        for value in (True, False, 1.0, 1.9, 0, -1, "", "  ", "١٢", None, [], {}):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    panel.positive_int(value, "test ID")
        self.assertEqual(panel.positive_int(123, "test ID"), 123)
        self.assertEqual(panel.positive_int(" 123 ", "test ID"), 123)

    def test_role_boundaries_and_owner_only_confirmation(self):
        owner_secret = "TEST_ONLY_OWNER_BOOTSTRAP_SECRET_123456789"
        with tempfile.TemporaryDirectory() as tmp:
            db_path = str(Path(tmp) / "roles.sqlite3")
            keys = {k: os.environ.get(k) for k in ("GOLD_AI_ADMIN_DB_PATH", "GOLD_AI_OWNER_SETUP_SECRET")}
            try:
                os.environ["GOLD_AI_ADMIN_DB_PATH"] = db_path
                os.environ["GOLD_AI_OWNER_SETUP_SECRET"] = owner_secret
                panel.initialize_database()
                panel.initialize_owner(123456789, owner_secret)
                panel.add_admin(123456789, 222222, "admin")
                panel.add_admin(123456789, 333333, "support")
                panel.add_or_update_user(555001, username="roles_test")
                panel.set_tron_receiver_address(123456789, "TLvmG1D1GmcDuxM2qVRH6HrkRTUWPF5DNY")
                # User directory and subscription listings are manager-only;
                # support has no bulk access to customer identity or entitlement data.
                with self.assertRaises(PermissionError):
                    panel.list_users(333333)
                with self.assertRaises(PermissionError):
                    panel.search_users(333333, "roles_test")
                with self.assertRaises(PermissionError):
                    panel.list_subscriptions(333333)
                self.assertEqual(len(panel.list_users(222222)), 1)
                self.assertEqual(len(panel.search_users(222222, "roles_test")), 1)
                self.assertEqual(panel.list_subscriptions(222222), [])
                with self.assertRaises(PermissionError):
                    panel.set_user_blocked(333333, 555001, True)
                with self.assertRaises(PermissionError):
                    panel.set_user_blocked(222222, 555001, True)
                panel.set_user_blocked(123456789, 555001, True)
                panel.set_user_blocked(123456789, 555001, False)
                request = panel.create_payment_request(555001, "monthly")
                # Full payment evidence includes TXIDs, wallet addresses, and
                # rejection details; only the owner may retrieve this listing.
                with self.assertRaises(PermissionError):
                    panel.list_payment_requests(222222)
                with self.assertRaises(PermissionError):
                    panel.list_payment_requests(333333)
                self.assertEqual(
                    panel.list_payment_requests(123456789)[0]["id"],
                    request["payment_request_id"],
                )
                with self.assertRaises(PermissionError):
                    panel.reject_payment(222222, request["payment_request_id"], "admin must not reject")
                with self.assertRaises(PermissionError):
                    panel.confirm_payment(222222, request["payment_request_id"])
                with self.assertRaises(PermissionError):
                    panel.confirm_payment(333333, request["payment_request_id"])
                with self.assertRaises(PermissionError):
                    panel.add_admin(222222, 444444, "admin")
            finally:
                for k, v in keys.items():
                    if v is None: os.environ.pop(k, None)
                    else: os.environ[k] = v


    def test_payment_request_wallet_snapshot_survives_wallet_rotation(self):
        owner_secret = "TEST_ONLY_OWNER_BOOTSTRAP_SECRET_123456789"
        wallet_a = "TLvmG1D1GmcDuxM2qVRH6HrkRTUWPF5DNY"
        wallet_b = "TQn9Y2khEsLJW1ChVWFMSMeRDow5KcbLSE"
        with tempfile.TemporaryDirectory() as tmp:
            db_path = str(Path(tmp) / "wallet_snapshot.sqlite3")
            old_db = os.environ.get("GOLD_AI_ADMIN_DB_PATH")
            old_owner = os.environ.get("GOLD_AI_OWNER_SETUP_SECRET")
            try:
                os.environ["GOLD_AI_ADMIN_DB_PATH"] = db_path
                os.environ["GOLD_AI_OWNER_SETUP_SECRET"] = owner_secret
                panel.initialize_database()
                panel.initialize_owner(123456789, owner_secret)
                panel.add_or_update_user(555010)
                panel.set_tron_receiver_address(123456789, wallet_a)
                req = panel.create_payment_request(555010, "monthly")
                self.assertEqual(req["receiver_address"], wallet_a)
                panel.set_tron_receiver_address(123456789, wallet_b)
                with panel.db_session() as conn:
                    row = conn.execute("SELECT receiver_address_snapshot FROM payment_requests WHERE id=?", (req["payment_request_id"],)).fetchone()
                self.assertEqual(row["receiver_address_snapshot"], wallet_a)
            finally:
                if old_db is None: os.environ.pop("GOLD_AI_ADMIN_DB_PATH", None)
                else: os.environ["GOLD_AI_ADMIN_DB_PATH"] = old_db
                if old_owner is None: os.environ.pop("GOLD_AI_OWNER_SETUP_SECRET", None)
                else: os.environ["GOLD_AI_OWNER_SETUP_SECRET"] = old_owner

    def test_invalid_payment_ids_are_rejected_before_database_work(self):
        key = panel.TRON_INTEGRATION_SECRET_ENV
        old = os.environ.get(key)
        os.environ[key] = "TEST_ONLY_TRON_INTEGRATION_SECRET_123456789"
        try:
            for value in (True, False, 1.5, 0, -1, "١٢", None):
                with self.subTest(value=value):
                    with self.assertRaises(ValueError):
                        panel.record_chain_verification(
                            "TEST_ONLY_TRON_INTEGRATION_SECRET_123456789", value,
                            "tron_provider", "a" * 64, "success",
                            "TQn9Y2khEsLJW1ChVWFMSMeRDow5KcbLSE",
                            "TLvmG1D1GmcDuxM2qVRH6HrkRTUWPF5DNY", "50",
                            panel.utc_now_string(), panel.OFFICIAL_USDT_TRC20_CONTRACT,
                            True, 123
                        )
        finally:
            if old is None: os.environ.pop(key, None)
            else: os.environ[key] = old

    def test_bounded_audit_text_and_reason_validation(self):
        with self.assertRaises(ValueError):
            panel.bounded_text("x" * 501, "reason", 500)
        with self.assertRaises(ValueError):
            panel.bounded_text("   ", "reason", 500)
        with self.assertRaises(ValueError):
            panel.positive_int(True, "Telegram ID")



    def test_subscription_timestamp_normalization_requires_timezone(self):
        self.assertEqual(
            panel.normalize_utc_timestamp("2026-12-14T10:00:00+03:00").isoformat(),
            "2026-12-14T07:00:00+00:00",
        )
        with self.assertRaisesRegex(ValueError, "explicit timezone"):
            panel.normalize_utc_timestamp("2026-12-14T10:00:00")
        with self.assertRaisesRegex(ValueError, "explicit timezone"):
            panel.normalize_utc_timestamp(datetime(2026, 12, 14, 10, 0, 0))

    def test_extending_removed_expired_subscription_queues_new_invite(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path=str(Path(tmp)/"extend.sqlite3")
            owner_secret="TEST_ONLY_OWNER_BOOTSTRAP_SECRET_123456789"
            old_db=os.environ.get("GOLD_AI_ADMIN_DB_PATH")
            old_owner=os.environ.get("GOLD_AI_OWNER_SETUP_SECRET")
            try:
                os.environ["GOLD_AI_ADMIN_DB_PATH"]=db_path
                os.environ["GOLD_AI_OWNER_SETUP_SECRET"]=owner_secret
                panel.initialize_database()
                panel.initialize_owner(123456789,owner_secret)
                panel.add_or_update_user(7001)
                now=panel.utc_now()
                with panel.db_session() as conn:
                    conn.execute("""INSERT INTO subscriptions(
                        telegram_id,package_code,starts_at_utc,ends_at_utc,status
                    ) VALUES(7001,'monthly',?,?,'expired')""",
                        ((now-timedelta(days=40)).isoformat(),(now-timedelta(days=10)).isoformat()))
                    sid=conn.execute("SELECT MAX(id) FROM subscriptions").fetchone()[0]
                    conn.execute("INSERT INTO vip_memberships(telegram_id,subscription_id,status) VALUES(7001,?,'removed')",(sid,))
                result=panel.extend_subscription(123456789,sid,30,"restore expired customer")
                self.assertTrue(result["success"])
                with panel.db_session() as conn:
                    action=conn.execute("""SELECT action_type,status FROM vip_membership_actions
                        WHERE subscription_id=? ORDER BY id DESC LIMIT 1""",(sid,)).fetchone()
                self.assertEqual(action["action_type"],"create_invite")
                self.assertEqual(action["status"],"pending")
            finally:
                if old_db is None: os.environ.pop("GOLD_AI_ADMIN_DB_PATH",None)
                else: os.environ["GOLD_AI_ADMIN_DB_PATH"]=old_db
                if old_owner is None: os.environ.pop("GOLD_AI_OWNER_SETUP_SECRET",None)
                else: os.environ["GOLD_AI_OWNER_SETUP_SECRET"]=old_owner

    def test_duplicate_confirmation_and_subscription_lifecycle(self):
        secret = "TEST_ONLY_TRON_INTEGRATION_SECRET_123456789"
        owner_secret = "TEST_ONLY_OWNER_BOOTSTRAP_SECRET_123456789"
        receiver = "TLvmG1D1GmcDuxM2qVRH6HrkRTUWPF5DNY"
        sender = "TQn9Y2khEsLJW1ChVWFMSMeRDow5KcbLSE"
        with tempfile.TemporaryDirectory() as tmp:
            db_path = str(Path(tmp) / "lifecycle.sqlite3")
            env_keys = ("GOLD_AI_ADMIN_DB_PATH", "GOLD_AI_OWNER_SETUP_SECRET", panel.TRON_INTEGRATION_SECRET_ENV)
            old = {k: os.environ.get(k) for k in env_keys}
            try:
                os.environ["GOLD_AI_ADMIN_DB_PATH"] = db_path
                os.environ["GOLD_AI_OWNER_SETUP_SECRET"] = owner_secret
                os.environ[panel.TRON_INTEGRATION_SECRET_ENV] = secret
                panel.initialize_database()
                panel.initialize_owner(123456789, owner_secret)
                panel.add_or_update_user(555002)
                panel.set_tron_receiver_address(123456789, receiver)
                req = panel.create_payment_request(555002, "monthly")
                txid = "d" * 64
                panel.submit_payment_txid(555002, req["payment_request_id"], txid)
                verified = panel.record_chain_verification(
                    secret, req["payment_request_id"], "tron_provider", txid, "success",
                    sender, receiver, "50", panel.utc_now_string(),
                    panel.OFFICIAL_USDT_TRC20_CONTRACT, True, "987654"
                )
                self.assertTrue(verified["success"])
                with ThreadPoolExecutor(max_workers=2) as pool:
                    futures = [pool.submit(panel.confirm_payment, 123456789, req["payment_request_id"]) for _ in range(2)]
                    outcomes = []
                    for future in futures:
                        try: outcomes.append(("success", future.result()))
                        except ValueError as exc: outcomes.append(("rejected", str(exc)))
                successful = [item[1] for item in outcomes if item[0] == "success"]
                rejected = [item for item in outcomes if item[0] == "rejected"]
                self.assertEqual(len(successful), 1)
                self.assertEqual(len(rejected), 1)
                sub = successful[0]
                panel.add_admin(123456789, 222222, "admin")
                with self.assertRaises(PermissionError):
                    panel.extend_subscription(222222, sub["subscription_id"], 10, "admin attempt")
                with self.assertRaises(PermissionError):
                    panel.cancel_subscription(222222, sub["subscription_id"], "admin attempt")
                extended = panel.extend_subscription(123456789, sub["subscription_id"], 10, "test extension")
                self.assertTrue(extended["success"])
                self.assertEqual(extended["extra_days"], 10)
                self.assertTrue(panel.cancel_subscription(123456789, sub["subscription_id"], "test cancellation"))
                panel.set_user_blocked(123456789, 555002, True)
                with self.assertRaises(ValueError):
                    panel.extend_subscription(123456789, sub["subscription_id"], 5, "should fail")
                with sqlite3.connect(db_path) as conn:
                    count = conn.execute("SELECT COUNT(*) FROM subscriptions WHERE payment_request_id=?", (req["payment_request_id"],)).fetchone()[0]
                    status = conn.execute("SELECT status FROM subscriptions WHERE payment_request_id=?", (req["payment_request_id"],)).fetchone()[0]
                    create_action = conn.execute("SELECT status FROM vip_membership_actions WHERE subscription_id=? AND action_type='create_invite'",(sub["subscription_id"],)).fetchone()[0]
                    remove_action = conn.execute("SELECT status FROM vip_membership_actions WHERE subscription_id=? AND action_type='remove_member'",(sub["subscription_id"],)).fetchone()[0]
                    self.assertEqual(count, 1)
                    self.assertEqual(status, "cancelled")
                    self.assertEqual(create_action, "done")
                    self.assertEqual(remove_action, "pending")
                    audit_count = conn.execute("SELECT COUNT(*) FROM admin_logs WHERE action IN ('payment_confirmed_and_subscription_created','subscription_extended','subscription_cancelled')").fetchone()[0]
                    self.assertEqual(audit_count, 3)
                    audit_rows = conn.execute(
                        "SELECT action, target_id, details FROM admin_logs "
                        "WHERE action IN ('subscription_extended','subscription_cancelled','user_block_status_changed')"
                    ).fetchall()
                    self.assertEqual(len(audit_rows), 3)
                    for action, target_id, details_text in audit_rows:
                        details = json.loads(details_text)
                        self.assertNotIn("telegram_id", details)
                        self.assertNotIn("reason", details)
                        self.assertNotIn("555001", details_text)
                        if action == "user_block_status_changed":
                            self.assertEqual(target_id, "redacted")
            finally:
                for k, v in old.items():
                    if v is None: os.environ.pop(k, None)
                    else: os.environ[k] = v


    def test_payment_expiry_preserves_requests_with_submitted_txids(self):
        owner_secret="TEST_ONLY_OWNER_BOOTSTRAP_SECRET_123456789"
        with tempfile.TemporaryDirectory() as tmp:
            db_path=str(Path(tmp)/"payment_expiry.sqlite3")
            old_db=os.environ.get("GOLD_AI_ADMIN_DB_PATH")
            old_owner=os.environ.get("GOLD_AI_OWNER_SETUP_SECRET")
            try:
                os.environ["GOLD_AI_ADMIN_DB_PATH"]=db_path
                os.environ["GOLD_AI_OWNER_SETUP_SECRET"]=owner_secret
                panel.initialize_database()
                panel.initialize_owner(123456789,owner_secret)
                panel.add_or_update_user(7001)
                panel.set_tron_receiver_address(123456789,"TLvmG1D1GmcDuxM2qVRH6HrkRTUWPF5DNY")
                pending=panel.create_payment_request(7001,"monthly")
                needs_review=panel.create_payment_request(7001,"monthly")
                panel.submit_payment_txid(7001,needs_review["payment_request_id"],"a"*64)
                verified=panel.create_payment_request(7001,"monthly")
                panel.submit_payment_txid(7001,verified["payment_request_id"],"b"*64)
                old=(panel.utc_now()-timedelta(days=2)).isoformat()
                with panel.db_session() as conn:
                    conn.execute("UPDATE payment_requests SET submitted_at=?",(old,))
                    conn.execute("UPDATE payment_requests SET status='verified_waiting_owner' WHERE id=?",
                        (verified["payment_request_id"],))
                expired=panel.expire_payment_requests(max_age_hours=24,db_path=db_path)
                self.assertEqual(expired,1)
                with panel.db_session() as conn:
                    states={row["id"]:row["status"] for row in conn.execute(
                        "SELECT id,status FROM payment_requests").fetchall()}
                    resolutions={row["id"]:row["resolved_at_utc"] for row in conn.execute(
                        "SELECT id,resolved_at_utc FROM payment_requests").fetchall()}
                self.assertEqual(states[pending["payment_request_id"]],"expired")
                self.assertTrue(resolutions[pending["payment_request_id"]])
                self.assertIsNone(resolutions[needs_review["payment_request_id"]])
                self.assertIsNone(resolutions[verified["payment_request_id"]])
                self.assertEqual(states[needs_review["payment_request_id"]],"needs_review")
                self.assertEqual(states[verified["payment_request_id"]],"verified_waiting_owner")
            finally:
                if old_db is None: os.environ.pop("GOLD_AI_ADMIN_DB_PATH",None)
                else: os.environ["GOLD_AI_ADMIN_DB_PATH"]=old_db
                if old_owner is None: os.environ.pop("GOLD_AI_OWNER_SETUP_SECRET",None)
                else: os.environ["GOLD_AI_OWNER_SETUP_SECRET"]=old_owner


    def test_payment_rejection_records_final_resolution_timestamp(self):
        owner_secret="TEST_ONLY_OWNER_BOOTSTRAP_SECRET_123456789"
        with tempfile.TemporaryDirectory() as tmp:
            db_path=str(Path(tmp)/"payment_rejection.sqlite3")
            old_db=os.environ.get("GOLD_AI_ADMIN_DB_PATH")
            old_owner=os.environ.get("GOLD_AI_OWNER_SETUP_SECRET")
            try:
                os.environ["GOLD_AI_ADMIN_DB_PATH"]=db_path
                os.environ["GOLD_AI_OWNER_SETUP_SECRET"]=owner_secret
                panel.initialize_database()
                panel.initialize_owner(123456789,owner_secret)
                panel.add_or_update_user(7002)
                panel.set_tron_receiver_address(123456789,"TLvmG1D1GmcDuxM2qVRH6HrkRTUWPF5DNY")
                request=panel.create_payment_request(7002,"monthly")
                self.assertTrue(panel.reject_payment(123456789,request["payment_request_id"],"test rejection"))
                with panel.db_session() as conn:
                    row=conn.execute(
                        "SELECT status,resolved_at_utc FROM payment_requests WHERE id=?",
                        (request["payment_request_id"],)
                    ).fetchone()
                self.assertEqual(row["status"],"rejected")
                self.assertTrue(row["resolved_at_utc"])
            finally:
                if old_db is None: os.environ.pop("GOLD_AI_ADMIN_DB_PATH",None)
                else: os.environ["GOLD_AI_ADMIN_DB_PATH"]=old_db
                if old_owner is None: os.environ.pop("GOLD_AI_OWNER_SETUP_SECRET",None)
                else: os.environ["GOLD_AI_OWNER_SETUP_SECRET"]=old_owner


    def test_payment_confirmation_rejects_expired_subscription_with_future_dates(self):
        secret="TEST_ONLY_TRON_INTEGRATION_SECRET_123456789"
        owner_secret="TEST_ONLY_OWNER_BOOTSTRAP_SECRET_123456789"
        receiver="TLvmG1D1GmcDuxM2qVRH6HrkRTUWPF5DNY"
        sender="TQn9Y2khEsLJW1ChVWFMSMeRDow5KcbLSE"
        with tempfile.TemporaryDirectory() as tmp:
            db_path=str(Path(tmp)/"subscription_conflict.sqlite3")
            keys=("GOLD_AI_ADMIN_DB_PATH","GOLD_AI_OWNER_SETUP_SECRET",panel.TRON_INTEGRATION_SECRET_ENV)
            old={key:os.environ.get(key) for key in keys}
            try:
                os.environ["GOLD_AI_ADMIN_DB_PATH"]=db_path
                os.environ["GOLD_AI_OWNER_SETUP_SECRET"]=owner_secret
                os.environ[panel.TRON_INTEGRATION_SECRET_ENV]=secret
                panel.initialize_database()
                panel.initialize_owner(123456789,owner_secret)
                panel.add_or_update_user(7002)
                panel.set_tron_receiver_address(123456789,receiver)
                request=panel.create_payment_request(7002,"monthly")
                txid="e"*64
                panel.submit_payment_txid(7002,request["payment_request_id"],txid)
                verified=panel.record_chain_verification(
                    secret,request["payment_request_id"],"tron_provider",txid,"success",
                    sender,receiver,"50",panel.utc_now_string(),
                    panel.OFFICIAL_USDT_TRC20_CONTRACT,True,123456)
                self.assertTrue(verified["success"])
                now=panel.utc_now()
                with panel.db_session() as conn:
                    conn.execute("""INSERT INTO subscriptions(
                        telegram_id,package_code,starts_at_utc,ends_at_utc,status
                    ) VALUES(7002,'monthly',?,?,'expired')""",
                        ((now+timedelta(days=1)).isoformat(),
                         (now+timedelta(days=31)).isoformat()))
                with self.assertRaisesRegex(ValueError,"status/date conflict"):
                    panel.confirm_payment(123456789,request["payment_request_id"])
            finally:
                for key,value in old.items():
                    if value is None: os.environ.pop(key,None)
                    else: os.environ[key]=value


if __name__ == "__main__":
    unittest.main(verbosity=2)
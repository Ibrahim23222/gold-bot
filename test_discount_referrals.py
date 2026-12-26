import os
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

import admin_panel
import admin_database
import discount_referrals


OWNER_SECRET="TEST_ONLY_OWNER_SECRET_FOR_DISCOUNTS_123456"
WALLET="TLvmG1D1GmcDuxM2qVRH6HrkRTUWPF5DNY"


class DiscountReferralTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.db=str(Path(self.tmp.name)/"discounts.sqlite3")
        self.old={k:os.environ.get(k) for k in ("GOLD_AI_ADMIN_DB_PATH","GOLD_AI_OWNER_SETUP_SECRET")}
        os.environ["GOLD_AI_ADMIN_DB_PATH"]=self.db
        os.environ["GOLD_AI_OWNER_SETUP_SECRET"]=OWNER_SECRET
        admin_database.init_db(self.db)
        admin_panel.initialize_owner(123456789,OWNER_SECRET)
        admin_panel.set_tron_receiver_address(123456789,WALLET)
        for uid in (1001,1002,1003):
            admin_panel.add_or_update_user(uid)

    def tearDown(self):
        for k,v in self.old.items():
            if v is None: os.environ.pop(k,None)
            else: os.environ[k]=v
        self.tmp.cleanup()

    def test_custom_discount_applies_once_and_prevents_stacking(self):
        discount_referrals.create_discount_code(123456789,"SAVE20",20,max_uses=1)
        first=discount_referrals.create_payment_request_with_discount(1001,"monthly",discount_code="save20")
        self.assertEqual(first["amount_usdt"],"40")
        self.assertEqual(first["discount_percent"],20)
        with self.assertRaises(ValueError):
            discount_referrals.create_payment_request_with_discount(1002,"monthly",discount_code="SAVE20")
        with self.assertRaises(ValueError):
            discount_referrals.create_payment_request_with_discount(1001,"monthly",discount_code="SAVE20",referral_reward_code="REFTEST")

    def test_full_discount_is_rejected_because_paid_subscriptions_require_positive_payment(self):
        with self.assertRaises(ValueError):
            discount_referrals.create_discount_code(123456789,"FREE100",100,max_uses=1)

    def test_discounted_payment_audit_omits_customer_identifier(self):
        discount_referrals.create_discount_code(123456789,"AUDIT20",20,max_uses=1)
        request=discount_referrals.create_payment_request_with_discount(
            1001,"monthly",discount_code="AUDIT20")
        with admin_panel.db_session() as conn:
            row=conn.execute(
                "SELECT details FROM admin_logs WHERE action='discounted_payment_request_created' AND target_id=?",
                (str(request["payment_request_id"]),)).fetchone()
        details=__import__("json").loads(row["details"])
        self.assertNotIn("telegram_id",details)
        self.assertNotIn("1001",row["details"])

    def test_referral_code_rewards_both_people_only_after_owner_confirms(self):
        secret="TEST_ONLY_TRON_INTEGRATION_SECRET_123456789"
        old_secret=os.environ.get(admin_panel.TRON_INTEGRATION_SECRET_ENV)
        os.environ[admin_panel.TRON_INTEGRATION_SECRET_ENV]=secret
        try:
            code=discount_referrals.get_or_create_referral_code(1001)
            referral=discount_referrals.register_referral_by_code(1002,code)
            self.assertEqual(referral["status"],"pending")
            self.assertEqual(discount_referrals.list_referral_rewards(1001),[])
            self.assertEqual(discount_referrals.list_referral_rewards(1002),[])

            request=admin_panel.create_payment_request(1002,"monthly")
            txid="f"*64
            admin_panel.submit_payment_txid(1002,request["payment_request_id"],txid)
            verified=admin_panel.record_chain_verification(
                secret,request["payment_request_id"],"tron_provider",txid,"success",
                "TQn9Y2khEsLJW1ChVWFMSMeRDow5KcbLSE",WALLET,"50",
                admin_panel.utc_now_string(),admin_panel.OFFICIAL_USDT_TRC20_CONTRACT,
                True,"987654")
            self.assertTrue(verified["success"])
            self.assertEqual(discount_referrals.list_referral_rewards(1001),[])
            self.assertEqual(discount_referrals.list_referral_rewards(1002),[])

            confirmed=admin_panel.confirm_payment(123456789,request["payment_request_id"])
            self.assertTrue(confirmed["success"])
            referrer_rewards=discount_referrals.list_referral_rewards(1001)
            referred_rewards=discount_referrals.list_referral_rewards(1002)
            self.assertEqual(len(referrer_rewards),1)
            self.assertEqual(len(referred_rewards),1)
            self.assertEqual(referrer_rewards[0]["discount_percent"],20)
            self.assertEqual(referred_rewards[0]["discount_percent"],20)
            self.assertNotEqual(referrer_rewards[0]["reward_code"],referred_rewards[0]["reward_code"])
            with admin_panel.db_session() as conn:
                state=conn.execute("SELECT status FROM referrals WHERE id=?",(referral["id"],)).fetchone()
            self.assertEqual(state["status"],"rewarded")
        finally:
            if old_secret is None:
                os.environ.pop(admin_panel.TRON_INTEGRATION_SECRET_ENV,None)
            else:
                os.environ[admin_panel.TRON_INTEGRATION_SECRET_ENV]=old_secret

    def test_referral_reward_is_single_use_and_not_stackable(self):
        code=discount_referrals.get_or_create_referral_code(1001)
        referral=discount_referrals.register_referral_by_code(1002,code)
        with admin_panel.db_session() as conn:
            conn.execute("""INSERT INTO referral_rewards(referral_id,beneficiary_telegram_id,reward_code,discount_percent)
                VALUES(?,?,?,20)""",(referral["id"],1002,"REF-ABC123"))
        request=discount_referrals.create_payment_request_with_discount(1002,"quarterly",referral_reward_code="REF-ABC123")
        self.assertEqual(request["amount_usdt"],"88")
        with self.assertRaises(ValueError):
            discount_referrals.create_payment_request_with_discount(1002,"quarterly",referral_reward_code="REF-ABC123")


    def test_rejected_payment_releases_reserved_custom_discount(self):
        discount_referrals.create_discount_code(123456789,"TRYAGAIN",20,max_uses=1)
        request=discount_referrals.create_payment_request_with_discount(1001,"monthly",discount_code="TRYAGAIN")
        admin_panel.reject_payment(123456789,request["payment_request_id"],"test rejection")
        retry=discount_referrals.create_payment_request_with_discount(1002,"monthly",discount_code="TRYAGAIN")
        self.assertEqual(retry["amount_usdt"],"40")

    def test_expired_payment_request_releases_discount_reservation(self):
        discount_referrals.create_discount_code(123456789,"EXPIRE20",20,max_uses=1)
        request=discount_referrals.create_payment_request_with_discount(1001,"monthly",discount_code="EXPIRE20")
        with admin_panel.db_session() as conn:
            conn.execute("UPDATE payment_requests SET submitted_at='2026-12-01T00:00:00+00:00' WHERE id=?",(request["payment_request_id"],))
        expired=admin_panel.expire_payment_requests(max_age_hours=24,now=datetime(2026,12,14,tzinfo=timezone.utc))
        self.assertEqual(expired,1)
        retry=discount_referrals.create_payment_request_with_discount(1002,"monthly",discount_code="EXPIRE20")
        self.assertEqual(retry["amount_usdt"],"40")


    def test_rejected_payment_releases_reserved_referral_reward(self):
        code=discount_referrals.get_or_create_referral_code(1001)
        referral=discount_referrals.register_referral_by_code(1002,code)
        with admin_panel.db_session() as conn:
            conn.execute("""INSERT INTO referral_rewards(referral_id,beneficiary_telegram_id,reward_code,discount_percent)
                VALUES(?,?,?,20)""",(referral["id"],1002,"REF-RETRY-REJECT"))
        first=discount_referrals.create_payment_request_with_discount(1002,"monthly",referral_reward_code="REF-RETRY-REJECT")
        admin_panel.reject_payment(123456789,first["payment_request_id"],"test rejection")
        second=discount_referrals.create_payment_request_with_discount(1002,"monthly",referral_reward_code="REF-RETRY-REJECT")
        self.assertEqual(second["amount_usdt"],"40")

    def test_expired_payment_request_releases_reserved_referral_reward(self):
        code=discount_referrals.get_or_create_referral_code(1001)
        referral=discount_referrals.register_referral_by_code(1002,code)
        with admin_panel.db_session() as conn:
            conn.execute("""INSERT INTO referral_rewards(referral_id,beneficiary_telegram_id,reward_code,discount_percent)
                VALUES(?,?,?,20)""",(referral["id"],1002,"REF-RETRY-EXPIRE"))
        first=discount_referrals.create_payment_request_with_discount(1002,"monthly",referral_reward_code="REF-RETRY-EXPIRE")
        with admin_panel.db_session() as conn:
            conn.execute("UPDATE payment_requests SET submitted_at='2026-12-01T00:00:00+00:00' WHERE id=?",(first["payment_request_id"],))
        expired=admin_panel.expire_payment_requests(max_age_hours=24,now=datetime(2026,12,14,tzinfo=timezone.utc))
        self.assertEqual(expired,1)
        second=discount_referrals.create_payment_request_with_discount(1002,"monthly",referral_reward_code="REF-RETRY-EXPIRE")
        self.assertEqual(second["amount_usdt"],"40")

    def test_self_referral_and_referral_after_existing_subscription_are_rejected(self):
        code=discount_referrals.get_or_create_referral_code(1001)
        with self.assertRaises(ValueError):
            discount_referrals.register_referral_by_code(1001,code)
        with admin_panel.db_session() as conn:
            conn.execute("INSERT INTO subscriptions(telegram_id,package_code,starts_at_utc,ends_at_utc,status) VALUES(1003,'manual','2026-01-01T00:00:00+00:00','2027-01-01T00:00:00+00:00','active')")
        with self.assertRaises(ValueError):
            discount_referrals.register_referral_by_code(1003,code)



    def test_discount_code_creation_audit_does_not_duplicate_redeemable_code(self):
        code="PRIVATE20"
        discount_referrals.create_discount_code(123456789,code,20,max_uses=1)
        with admin_panel.db_session() as conn:
            row=conn.execute(
                "SELECT details FROM admin_logs WHERE action='discount_code_created' "
                "ORDER BY id DESC LIMIT 1").fetchone()
        details=__import__("json").loads(row["details"])
        self.assertTrue(details["code_recorded"])
        self.assertNotIn(code,row["details"])
        self.assertEqual(details["discount_percent"],20)

if __name__=="__main__":
    unittest.main()

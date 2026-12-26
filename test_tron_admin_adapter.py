import os
import tempfile
import unittest
from pathlib import Path

import admin_panel
import discount_referrals
from tron_admin_adapter import _hex_to_base58check, verify_payment_request
from tron_verifier import TRC20_TRANSFER_TOPIC, normalize_tron_address, USDT_MAINNET_CONTRACT


class FakeSolidifiedClient:
    def __init__(self, txid, amount_usdt=50):
        self.txid = txid
        self.amount_usdt = amount_usdt

    def get_solidified_transaction(self, txid):
        return {"txID": self.txid, "ret": [{"contractRet": "SUCCESS"}],
                "raw_data": {"contract": [{"type": "TriggerSmartContract",
                "parameter": {"value": {"contract_address": normalize_tron_address(USDT_MAINNET_CONTRACT)}}}]}}

    def get_solidified_receipt(self, txid):
        import time
        sender, receiver = "41" + "11" * 20, "41" + "22" * 20
        def topic(address): return "0" * 24 + address[-40:]
        return {"id": self.txid, "result": "SUCCESS", "contractResult": ["0" * 63 + "1"],
                "receipt": {"result": "SUCCESS"}, "blockNumber": 123,
                "blockTimeStamp": int(time.time() * 1000),
                "log": [{"address": normalize_tron_address(USDT_MAINNET_CONTRACT),
                "topics": [TRC20_TRANSFER_TOPIC, topic(sender), topic(receiver)],
                "data": format(int(self.amount_usdt * 1_000_000), "064x")}]}


class AdapterTests(unittest.TestCase):

    def test_discounted_payment_verifies_and_confirms_at_net_amount(self):
        old={key:os.environ.get(key) for key in ("GOLD_AI_ADMIN_DB_PATH","GOLD_AI_OWNER_SETUP_SECRET","GOLD_AI_TRON_INTEGRATION_SECRET")}
        with tempfile.TemporaryDirectory() as tmp:
            try:
                os.environ["GOLD_AI_ADMIN_DB_PATH"]=str(Path(tmp)/"discounted.sqlite3")
                os.environ["GOLD_AI_OWNER_SETUP_SECRET"]="TEST_ONLY_OWNER_SETUP_SECRET_123456789"
                os.environ["GOLD_AI_TRON_INTEGRATION_SECRET"]="TEST_ONLY_TRON_INTEGRATION_SECRET_123456789"
                admin_panel.initialize_database()
                admin_panel.initialize_owner(123456789,os.environ["GOLD_AI_OWNER_SETUP_SECRET"])
                wallet=_hex_to_base58check("41" + "22" * 20)
                admin_panel.set_tron_receiver_address(123456789,wallet)
                admin_panel.add_or_update_user(555020)
                discount_referrals.create_discount_code(123456789,"SAVE20",20,max_uses=1)
                request=discount_referrals.create_payment_request_with_discount(555020,"monthly",discount_code="SAVE20")
                self.assertEqual(request["amount_usdt"],"40")
                txid="b"*64
                admin_panel.submit_payment_txid(555020,request["payment_request_id"],txid)
                verified=verify_payment_request(request["payment_request_id"],client=FakeSolidifiedClient(txid,40))
                self.assertTrue(verified["recorded"]["success"], (verified["reason"], verified["recorded"]["errors"]))
                confirmed=admin_panel.confirm_payment(123456789,request["payment_request_id"])
                self.assertTrue(confirmed["success"])
                self.assertEqual(confirmed["telegram_id"],555020)
            finally:
                for key,value in old.items():
                    if value is None: os.environ.pop(key,None)
                    else: os.environ[key]=value

    def test_hex_address_conversion_and_owner_confirmation_gate(self):
        wallet = _hex_to_base58check("41" + "22" * 20)
        self.assertEqual(normalize_tron_address(wallet), "41" + "22" * 20)
        old = {key: os.environ.get(key) for key in (
            "GOLD_AI_ADMIN_DB_PATH", "GOLD_AI_OWNER_SETUP_SECRET", "GOLD_AI_TRON_INTEGRATION_SECRET")}
        with tempfile.TemporaryDirectory() as tmp:
            try:
                os.environ["GOLD_AI_ADMIN_DB_PATH"] = str(Path(tmp) / "adapter.sqlite3")
                os.environ["GOLD_AI_OWNER_SETUP_SECRET"] = "TEST_ONLY_OWNER_SETUP_SECRET_123456789"
                os.environ["GOLD_AI_TRON_INTEGRATION_SECRET"] = "TEST_ONLY_TRON_INTEGRATION_SECRET_123456789"
                admin_panel.initialize_database()
                admin_panel.initialize_owner(123456789, os.environ["GOLD_AI_OWNER_SETUP_SECRET"])
                admin_panel.set_tron_receiver_address(123456789, wallet)
                admin_panel.add_or_update_user(555010)
                admin_panel.add_or_update_user(555011)
                referral_code=discount_referrals.get_or_create_referral_code(555011)
                discount_referrals.register_referral_by_code(555010,referral_code)
                request = admin_panel.create_payment_request(555010, "monthly")
                txid = "a" * 64
                admin_panel.submit_payment_txid(555010, request["payment_request_id"], txid)
                result = verify_payment_request(request["payment_request_id"], client=FakeSolidifiedClient(txid))
                self.assertEqual(result["verification_status"], "verified")
                self.assertTrue(result["recorded"]["success"])
                self.assertTrue(result["owner_confirmation_required"])
                with admin_panel.db_session() as conn:
                    count = conn.execute("SELECT COUNT(*) FROM subscriptions WHERE payment_request_id=?", (request["payment_request_id"],)).fetchone()[0]
                self.assertEqual(count, 0, "verification must not activate VIP access")
                admin_panel.add_admin(123456789, 222222, "admin")
                with self.assertRaises(PermissionError):
                    admin_panel.confirm_payment(222222, request["payment_request_id"])
                self.assertTrue(admin_panel.confirm_payment(123456789, request["payment_request_id"])["success"])
                with admin_panel.db_session() as conn:
                    rewards=conn.execute("SELECT beneficiary_telegram_id,reward_code,discount_percent FROM referral_rewards ORDER BY beneficiary_telegram_id").fetchall()
                    referral_status=conn.execute("SELECT status FROM referrals WHERE referred_telegram_id=555010").fetchone()["status"]
                self.assertEqual(referral_status,"rewarded")
                self.assertEqual({row["beneficiary_telegram_id"] for row in rewards},{555010,555011})
                self.assertEqual(len(rewards),2)
                self.assertTrue(all(row["discount_percent"]==20 for row in rewards))
                for reward in rewards:
                    discounted=discount_referrals.create_payment_request_with_discount(
                        reward["beneficiary_telegram_id"],"monthly",referral_reward_code=reward["reward_code"])
                    self.assertEqual(discounted["amount_usdt"],"40")
            finally:
                for key, value in old.items():
                    if value is None: os.environ.pop(key, None)
                    else: os.environ[key] = value


    def test_hex_to_base58check_round_trips_known_tron_addresses(self):
        for address in (
            "TLvmG1D1GmcDuxM2qVRH6HrkRTUWPF5DNY",
            "TQn9Y2khEsLJW1ChVWFMSMeRDow5KcbLSE",
        ):
            payload=normalize_tron_address(address)
            self.assertEqual(_hex_to_base58check(payload),address)


if __name__ == "__main__":
    unittest.main()

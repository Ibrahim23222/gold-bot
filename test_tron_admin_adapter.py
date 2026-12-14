import os
import tempfile
import unittest
from pathlib import Path

import admin_panel
from tron_admin_adapter import _hex_to_base58check, verify_payment_request
from tron_verifier import TRC20_TRANSFER_TOPIC, normalize_tron_address, USDT_MAINNET_CONTRACT


class FakeSolidifiedClient:
    def __init__(self, txid):
        self.txid = txid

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
                "data": format(50_000_000, "064x")}]}


class AdapterTests(unittest.TestCase):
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
            finally:
                for key, value in old.items():
                    if value is None: os.environ.pop(key, None)
                    else: os.environ[key] = value


if __name__ == "__main__":
    unittest.main()

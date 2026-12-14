import hashlib
import http.client
import unittest
from decimal import Decimal

import tron_verifier as v

TXID = 'a' * 64
RECEIVER = '41' + '22' * 20
SENDER = '41' + '11' * 20
CONTRACT = v.normalize_tron_address(v.USDT_MAINNET_CONTRACT)

def topic(address_hex):
    return '0' * 24 + address_hex[-40:]

class FakeClient:
    def __init__(self, tx=None, receipt=None):
        self.tx = tx if tx is not None else {
            'txID': TXID,
            'ret': [{'contractRet': 'SUCCESS'}],
            'raw_data': {'contract': [{
                'type': 'TriggerSmartContract',
                'parameter': {'value': {'contract_address': CONTRACT}},
            }]},
        }
        self.receipt = receipt if receipt is not None else {
            'id': TXID,
            'result': 'SUCCESS',
            'contractResult': ['0' * 63 + '1'],
            'receipt': {'result': 'SUCCESS'},
            'blockNumber': 123,
            'blockTimeStamp': 1_700_000_000_000,
            'log': [{
                'address': CONTRACT,
                'topics': [v.TRC20_TRANSFER_TOPIC, topic(SENDER), topic(RECEIVER)],
                'data': format(50_000_000, '064x'),
            }],
        }
    def get_solidified_transaction(self, txid):
        return self.tx
    def get_solidified_receipt(self, txid):
        return self.receipt

def verify(client=None, **kwargs):
    args = dict(txid=TXID, expected_amount_usdt='50',
                expected_receiver_address=RECEIVER, client=client or FakeClient())
    args.update(kwargs)
    return v.verify_transfer(**args)

class VerifierTests(unittest.TestCase):
    def test_valid_solidified_transfer(self):
        result = verify()
        self.assertEqual(result.status, 'verified')
        self.assertEqual(result.amount_usdt, '50.000000')
        self.assertTrue(result.is_solidified)

    def test_amount_mismatch_rejected(self):
        with self.assertRaises(v.RejectedTransferError):
            verify(expected_amount_usdt='51')

    def test_wrong_recipient_rejected(self):
        with self.assertRaises(v.RejectedTransferError):
            verify(expected_receiver_address='41' + '33' * 20)

    def test_not_solidified_is_not_accepted(self):
        client = FakeClient(tx={}, receipt={})
        with self.assertRaises(v.NotYetSolidifiedError):
            verify(client=client)

    def test_txid_body_hash_mismatch_rejected(self):
        tx = FakeClient().tx
        tx['raw_data_hex'] = '00'
        with self.assertRaises(v.RejectedTransferError):
            verify(client=FakeClient(tx=tx))

    def test_safe_provider_error_result_does_not_expose_provider_body(self):
        class ErrorClient:
            def get_solidified_transaction(self, txid):
                raise v.ProviderError("SENSITIVE_PROVIDER_RESPONSE_WITH_ECHOED_DATA")
        result=v.verify_transfer_safely(
            txid="a"*64,
            expected_amount_usdt="50",
            expected_receiver_address="TLvmG1D1GmcDuxM2qVRH6HrkRTUWPF5DNY",
            client=ErrorClient(),
        )
        self.assertEqual(result.status,"provider_error")
        self.assertIn("manual review",result.reason)
        self.assertNotIn("SENSITIVE_PROVIDER_RESPONSE",result.reason)

    def test_malformed_raw_data_hex_provider_error(self):
        tx = FakeClient().tx
        tx['raw_data_hex'] = 'xyz'
        with self.assertRaises(v.ProviderError):
            verify(client=FakeClient(tx=tx))

    def test_valid_raw_data_hash_binding(self):
        raw_hex = 'deadbeef'
        txid = hashlib.sha256(bytes.fromhex(raw_hex)).hexdigest()
        tx = FakeClient().tx
        tx['txID'] = txid
        tx['raw_data_hex'] = raw_hex
        receipt = FakeClient().receipt
        receipt['id'] = txid
        result = verify(txid=txid, client=FakeClient(tx=tx, receipt=receipt))
        self.assertEqual(result.status, 'verified')

    def test_wrong_receipt_txid_rejected(self):
        receipt = FakeClient().receipt
        receipt['id'] = 'b' * 64
        with self.assertRaises(v.RejectedTransferError):
            verify(client=FakeClient(receipt=receipt))

    def test_contract_return_false_rejected(self):
        receipt = FakeClient().receipt
        receipt['contractResult'] = ['0' * 64]
        with self.assertRaises(v.RejectedTransferError):
            verify(client=FakeClient(receipt=receipt))

    def test_missing_contract_return_rejected(self):
        receipt = FakeClient().receipt
        del receipt['contractResult']
        with self.assertRaises(v.RejectedTransferError):
            verify(client=FakeClient(receipt=receipt))

    def test_malformed_contract_return_rejected(self):
        receipt = FakeClient().receipt
        receipt['contractResult'] = ['not-hex']
        with self.assertRaises(v.RejectedTransferError):
            verify(client=FakeClient(receipt=receipt))

    def test_failed_contract_execution_rejected(self):
        receipt = FakeClient().receipt
        receipt['receipt']['result'] = 'FAILED'
        with self.assertRaises(v.RejectedTransferError):
            verify(client=FakeClient(receipt=receipt))

    def test_boolean_amount_rejected(self):
        with self.assertRaises(v.InvalidInputError):
            verify(expected_amount_usdt=True)

    def test_boolean_max_age_rejected(self):
        with self.assertRaises(v.InvalidInputError):
            verify(max_age_days=True)

    def test_valid_max_age_window(self):
        result = verify(max_age_days=3650, now_utc_seconds=1_800_000_000)
        self.assertEqual(result.status, 'verified')

    def test_non_finite_now_timestamp_rejected(self):
        with self.assertRaises(v.InvalidInputError):
            verify(max_age_days=30, now_utc_seconds=float('nan'))

    def test_bad_txid_rejected(self):
        with self.assertRaises(v.InvalidInputError):
            verify(txid='not-a-txid')

    def test_invalid_base58_checksum_rejected(self):
        with self.assertRaises(v.InvalidInputError):
            v.normalize_tron_address('T' + '1' * 33)

    def test_infinite_block_timestamp_rejected_safely(self):
        receipt = FakeClient().receipt
        receipt['blockTimeStamp'] = float('inf')
        result = v.verify_transfer_safely(
            txid=TXID, expected_amount_usdt='50',
            expected_receiver_address=RECEIVER, client=FakeClient(receipt=receipt)
        )
        self.assertEqual(result.status, 'rejected')

    def test_nan_block_timestamp_rejected_safely(self):
        receipt = FakeClient().receipt
        receipt['blockTimeStamp'] = float('nan')
        result = v.verify_transfer_safely(
            txid=TXID, expected_amount_usdt='50',
            expected_receiver_address=RECEIVER, client=FakeClient(receipt=receipt)
        )
        self.assertEqual(result.status, 'rejected')

    def test_extremely_large_expected_amount_rejected_cleanly(self):
        with self.assertRaises(v.InvalidInputError):
            verify(expected_amount_usdt='1e999999')



    def test_extremely_small_amount_exponent_rejected_without_large_power(self):
        with self.assertRaises(v.InvalidInputError):
            verify(expected_amount_usdt="1e-1000000000")

    def test_amount_with_trailing_zero_precision_is_accepted(self):
        result = verify(expected_amount_usdt='50.0000000')
        self.assertEqual(result.amount_usdt, '50.000000')

    def test_amount_with_more_than_six_nonzero_decimals_rejected(self):
        with self.assertRaises(v.InvalidInputError):
            verify(expected_amount_usdt='50.0000001')

    def test_uint256_overflow_expected_amount_rejected(self):
        with self.assertRaises(v.InvalidInputError):
            verify(expected_amount_usdt='1e72')

    def test_exact_large_integer_base_units_compare_without_rounding(self):
        raw = 10**30 + 123456
        client = FakeClient()
        client.receipt['log'][0]['data'] = format(raw, '064x')
        expected = f'{raw // 10**6}.{raw % 10**6:06d}'
        result = verify(client=client, expected_amount_usdt=expected)
        self.assertEqual(result.amount_usdt, expected)

    def test_incomplete_http_response_becomes_provider_error(self):
        class BrokenResponse:
            status = 200
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False
            def read(self, size):
                raise http.client.IncompleteRead(b'{"partial":', 10)

        client = v.TronGridClient(opener=lambda request, timeout: BrokenResponse())
        with self.assertRaises(v.ProviderError):
            client.post_json('/walletsolidity/getnowblock', {})


    def test_http_error_with_broken_body_becomes_provider_error(self):
        import urllib.error
        class BrokenHTTPError(urllib.error.HTTPError):
            def read(self, size=-1):
                raise http.client.IncompleteRead(b'{', 20)
        def failing_opener(request, timeout):
            raise BrokenHTTPError(request.full_url, 503, 'Unavailable', {}, None)
        client = v.TronGridClient(opener=failing_opener)
        with self.assertRaises(v.ProviderError) as caught:
            client.post_json('/walletsolidity/getnowblock', {})
        self.assertIn('HTTP 503', str(caught.exception))

    def test_safe_rejected_result_does_not_expose_exception_text(self):
        class ErrorClient:
            def get_solidified_transaction(self, txid):
                raise v.RejectedTransferError("SENSITIVE_REJECTION_DETAIL")

        result = v.verify_transfer_safely(
            txid=TXID,
            expected_amount_usdt="50",
            expected_receiver_address=RECEIVER,
            client=ErrorClient(),
        )
        self.assertEqual(result.status, "rejected")
        self.assertNotIn("SENSITIVE_REJECTION_DETAIL", result.reason)

    def test_safe_invalid_input_result_does_not_echo_input(self):
        class ErrorClient:
            def get_solidified_transaction(self, txid):
                raise v.InvalidInputError("SENSITIVE_INPUT_VALUE")

        result = v.verify_transfer_safely(
            txid=TXID,
            expected_amount_usdt="50",
            expected_receiver_address=RECEIVER,
            client=ErrorClient(),
        )
        self.assertEqual(result.status, "rejected")
        self.assertEqual(result.reason, "Invalid verification input")
        self.assertNotIn("SENSITIVE_INPUT_VALUE", result.reason)

    def test_safe_not_solidified_result_uses_stable_message(self):
        class ErrorClient:
            def get_solidified_transaction(self, txid):
                raise v.NotYetSolidifiedError("SENSITIVE_PROVIDER_DETAIL")

        result = v.verify_transfer_safely(
            txid=TXID,
            expected_amount_usdt="50",
            expected_receiver_address=RECEIVER,
            client=ErrorClient(),
        )
        self.assertEqual(result.status, "needs_review")
        self.assertNotIn("SENSITIVE_PROVIDER_DETAIL", result.reason)

    def test_safe_result_contains_unexpected_client_exception(self):
        class ErrorClient:
            def get_solidified_transaction(self, txid):
                raise RuntimeError("SENSITIVE_UNEXPECTED_CLIENT_DETAIL")

        result = v.verify_transfer_safely(
            txid=TXID,
            expected_amount_usdt="50",
            expected_receiver_address=RECEIVER,
            client=ErrorClient(),
        )
        self.assertEqual(result.status, "provider_error")
        self.assertIn("manual review", result.reason)
        self.assertNotIn("SENSITIVE_UNEXPECTED_CLIENT_DETAIL", result.reason)

    def test_version_is_1_11_draft(self):
        self.assertEqual(v.VERSION, '1.11-draft')


    def test_http_error_body_is_not_exposed(self):
        import urllib.error
        secret = "SENSITIVE_PROVIDER_BODY_ECHO"
        class BodyHTTPError(urllib.error.HTTPError):
            def read(self, size=-1):
                return secret.encode("utf-8")
        def failing_opener(request, timeout):
            raise BodyHTTPError(request.full_url, 503, "Unavailable", {}, None)
        client = v.TronGridClient(opener=failing_opener)
        with self.assertRaises(v.ProviderError) as caught:
            client.post_json("/walletsolidity/getnowblock", {})
        self.assertIn("HTTP 503", str(caught.exception))
        self.assertNotIn(secret, str(caught.exception))

    def test_provider_json_error_is_not_exposed(self):
        import io
        class Response:
            status = 200
            def __enter__(self): return self
            def __exit__(self, *args): return False
            def read(self, size): return b'{"Error":"SENSITIVE_PROVIDER_JSON_ERROR"}'
        client = v.TronGridClient(opener=lambda request, timeout: Response())
        with self.assertRaises(v.ProviderError) as caught:
            client.post_json("/walletsolidity/getnowblock", {})
        self.assertNotIn("SENSITIVE_PROVIDER_JSON_ERROR", str(caught.exception))

    def test_connection_error_text_is_not_exposed(self):
        import urllib.error
        secret = "SENSITIVE_TRANSPORT_URL_OR_REQUEST"
        client = v.TronGridClient(
            opener=lambda request, timeout: (_ for _ in ()).throw(urllib.error.URLError(secret))
        )
        with self.assertRaises(v.ProviderError) as caught:
            client.post_json("/walletsolidity/getnowblock", {})
        self.assertNotIn(secret, str(caught.exception))

if __name__ == '__main__':
    unittest.main(verbosity=2)
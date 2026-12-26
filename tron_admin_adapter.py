"""Authenticated adapter from the read-only TRON verifier to the admin backend.

The verifier never writes to the database. This adapter maps its verified result
into the admin panel's narrow authenticated integration contract. It does not
confirm payments or create subscriptions; owner confirmation remains mandatory.
"""
from __future__ import annotations

import hashlib
import os
from typing import Any

import admin_panel
from tron_verifier import verify_transfer_safely


def _hex_to_base58check(address_hex: str) -> str:
    raw = bytes.fromhex(address_hex)
    if len(raw) != 21 or raw[0] != 0x41:
        raise ValueError("Verifier returned an invalid TRON address payload")
    checksum = hashlib.sha256(hashlib.sha256(raw).digest()).digest()[:4]
    number = int.from_bytes(raw + checksum, "big")
    alphabet = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
    encoded = ""
    while number:
        number, rem = divmod(number, 58)
        encoded = alphabet[rem] + encoded
    leading = len(raw + checksum) - len((raw + checksum).lstrip(bytes([0])))
    return ("1" * leading) + (encoded or "1")


def verify_payment_request(payment_request_id: int, *, client: Any = None) -> dict:
    """Verify a submitted request and record only the on-chain result.

    Non-success outcomes remain in needs_review for owner/manual review. This
    function never calls confirm_payment and never issues a VIP invitation.
    """
    rid = admin_panel.positive_int(payment_request_id, "Payment request ID")
    with admin_panel.db_session() as conn:
        request = conn.execute("SELECT * FROM payment_requests WHERE id=?", (rid,)).fetchone()
        if request is None:
            raise ValueError("Payment request not found")
        if request["status"] != "needs_review" or not request["txid"]:
            raise ValueError("Payment request is not awaiting blockchain verification")
        receiver = request["receiver_address_snapshot"]
        if not receiver:
            raise ValueError("Payment request has no immutable receiving-wallet snapshot")
        expected_amount = request["expected_amount_usdt"]
        txid = request["txid"]

    result = verify_transfer_safely(
        txid=txid,
        expected_amount_usdt=expected_amount,
        expected_receiver_address=receiver,
        client=client,
    )
    verified = result.status == "verified"
    if verified:
        sender = _hex_to_base58check(result.sender_address)
        receiver_verified = _hex_to_base58check(result.receiver_address)
        chain_status = "success"
        amount = result.amount_usdt
        transfer_time = result.transfer_time_utc
        contract = result.token_contract
        solidified = result.is_solidified
        block_number = result.block_number
    else:
        sender = receiver_verified = amount = transfer_time = contract = None
        chain_status = "needs_review" if result.status in {"needs_review", "provider_error"} else "failed"
        solidified = False
        block_number = None

    secret = os.environ.get(admin_panel.TRON_INTEGRATION_SECRET_ENV)
    if not secret:
        raise PermissionError("TRON integration secret is not configured")
    recorded = admin_panel.record_chain_verification(
        integration_secret=secret,
        payment_request_id=rid,
        verification_source="tron_provider",
        txid=txid,
        chain_status=chain_status,
        sender_address=sender,
        receiver_address=receiver_verified,
        received_amount_usdt=amount,
        transfer_time_utc=transfer_time,
        token_contract=contract,
        is_solidified=solidified,
        block_number=block_number,
        network=admin_panel.NETWORK_NAME,
    )
    return {"verification_status": result.status, "reason": result.reason,
            "recorded": recorded, "owner_confirmation_required": True}

"""GOLD AI ELITE - isolated TRON USDT (TRC20) payment verifier.

This module is intentionally independent from Telegram and the live bot.
It performs read-only requests to a TronGrid-compatible API and verifies a
solidified transaction body plus its solidified execution receipt and USDT
Transfer event. It does NOT activate subscriptions or write to a database.

Environment variables:
    TRONGRID_BASE_URL   default: https://api.trongrid.io
    TRONGRID_API_KEY    optional for local tests; recommended for production
    TRONGRID_TIMEOUT   default: 15 seconds

Python: 3.10+
Dependencies: standard library only.
"""
from __future__ import annotations

import hashlib
import http.client
import json
import math
import os
import re
import time
import urllib.error
import urllib.request
from urllib.parse import urlsplit
from dataclasses import asdict, dataclass
from decimal import Decimal, InvalidOperation
from typing import Any, Mapping, Optional


VERSION = "1.11-draft"
MAX_RESPONSE_BYTES = 2 * 1024 * 1024
MAINNET_BASE_URL = "https://api.trongrid.io"
USDT_MAINNET_CONTRACT = "TR7NHqjeKQxGTCi8q8ZY4pL8otSzgjLj6t"
USDT_DECIMALS = 6
TRC20_TRANSFER_TOPIC = (
    "ddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"
)
TXID_RE = re.compile(r"^[0-9a-fA-F]{64}$")
HEX_RE = re.compile(r"^[0-9a-fA-F]+$")
BASE58_ALPHABET = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
BASE58_INDEX = {char: index for index, char in enumerate(BASE58_ALPHABET)}


class VerificationError(Exception):
    """Base class for expected verification failures."""


class InvalidInputError(VerificationError):
    pass


class ProviderError(VerificationError):
    pass


class NotYetSolidifiedError(VerificationError):
    pass


class RejectedTransferError(VerificationError):
    pass


@dataclass(frozen=True)
class VerificationResult:
    status: str
    reason: str
    txid: str
    network: str = "TRON_MAINNET"
    verification_source: str = "trongrid_solidity"
    token_contract: Optional[str] = None
    sender_address: Optional[str] = None
    receiver_address: Optional[str] = None
    raw_amount: Optional[str] = None
    token_decimals: int = USDT_DECIMALS
    amount_usdt: Optional[str] = None
    block_number: Optional[int] = None
    transfer_time_utc: Optional[str] = None
    is_solidified: bool = False
    provider_request_id: Optional[str] = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Reject redirects so API credentials cannot be forwarded elsewhere."""
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ProviderError("TRON provider redirects are not allowed")


class TronGridClient:
    """Small read-only HTTP client for TronGrid / java-tron compatible APIs."""

    def __init__(
        self,
        base_url: Optional[str] = None,
        api_key: Optional[str] = None,
        timeout: Optional[float] = None,
        opener: Any = None,
    ) -> None:
        self.base_url = (base_url or os.getenv("TRONGRID_BASE_URL") or MAINNET_BASE_URL).rstrip("/")
        self.api_key = api_key if api_key is not None else os.getenv("TRONGRID_API_KEY")
        raw_timeout = timeout if timeout is not None else os.getenv("TRONGRID_TIMEOUT", "15")
        try:
            self.timeout = float(raw_timeout)
        except (TypeError, ValueError) as exc:
            raise InvalidInputError("TRONGRID_TIMEOUT must be a number") from exc
        if not (1 <= self.timeout <= 60):
            raise InvalidInputError("TRONGRID_TIMEOUT must be between 1 and 60 seconds")
        parsed_url = urlsplit(self.base_url)
        # This draft deliberately pins the outbound host to the official
        # TronGrid mainnet API. It prevents a misconfigured environment value
        # from redirecting verification requests to an arbitrary HTTPS host.
        if (parsed_url.scheme != "https"
                or parsed_url.hostname != "api.trongrid.io"
                or parsed_url.port not in (None, 443)
                or parsed_url.path not in ("", "/")
                or parsed_url.username or parsed_url.password
                or parsed_url.query or parsed_url.fragment):
            raise InvalidInputError(
                "TRONGRID_BASE_URL must use https://api.trongrid.io on port 443"
            )
        # A default urllib opener follows redirects. Build a redirect-blocking
        # opener so TRON-PRO-API-KEY is never forwarded to another host.
        self._opener = opener or urllib.request.build_opener(_NoRedirectHandler()).open

    def post_json(self, path: str, payload: Mapping[str, Any]) -> dict[str, Any]:
        url = f"{self.base_url}/{path.lstrip('/')}"
        body = json.dumps(dict(payload), separators=(",", ":")).encode("utf-8")
        headers = {"Accept": "application/json", "Content-Type": "application/json"}
        if self.api_key:
            headers["TRON-PRO-API-KEY"] = self.api_key
        request = urllib.request.Request(url, data=body, headers=headers, method="POST")
        try:
            response = self._opener(request, timeout=self.timeout)
            with response:
                raw = response.read(MAX_RESPONSE_BYTES + 1)
                status = getattr(response, "status", 200)
        except urllib.error.HTTPError as exc:
            # Error bodies are untrusted and may themselves be truncated or
            # malformed. Never let a secondary read failure escape the
            # provider-error boundary or expose an uncontrolled exception.
            try:
                detail = exc.read(512).decode("utf-8", errors="replace")
            except (http.client.HTTPException, OSError, TimeoutError):
                detail = "(error response body unavailable)"
            raise ProviderError(f"TRON provider HTTP {exc.code}: {detail}") from exc
        except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException) as exc:
            # HTTPException includes IncompleteRead and malformed-response cases
            # that can occur after a connection has already been established.
            raise ProviderError(f"TRON provider connection or response failed: {exc}") from exc
        if status < 200 or status >= 300:
            raise ProviderError(f"TRON provider returned HTTP {status}")
        if len(raw) > MAX_RESPONSE_BYTES:
            raise ProviderError("TRON provider response exceeded the 2 MiB safety limit")
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ProviderError("TRON provider returned invalid JSON") from exc
        if not isinstance(data, dict):
            raise ProviderError("TRON provider response must be a JSON object")
        if data.get("Error"):
            raise ProviderError(f"TRON provider error: {data['Error']}")
        return data

    def get_solidified_transaction(self, txid: str) -> dict[str, Any]:
        return self.post_json("/walletsolidity/gettransactionbyid", {"value": txid})

    def get_solidified_receipt(self, txid: str) -> dict[str, Any]:
        return self.post_json("/walletsolidity/gettransactioninfobyid", {"value": txid})


def _b58decode(value: str) -> bytes:
    number = 0
    try:
        for char in value:
            number = number * 58 + BASE58_INDEX[char]
    except KeyError as exc:
        raise InvalidInputError("Invalid Base58 address") from exc
    decoded = number.to_bytes((number.bit_length() + 7) // 8, "big") if number else b""
    leading_zeroes = len(value) - len(value.lstrip("1"))
    return (b"\x00" * leading_zeroes) + decoded


def normalize_tron_address(value: str) -> str:
    """Return a TRON address as 21-byte hex (41-prefixed), lowercase."""
    if not isinstance(value, str) or not value.strip():
        raise InvalidInputError("TRON address is required")
    address = value.strip()
    if address.startswith(("0x", "0X")):
        address = address[2:]
    if re.fullmatch(r"(?i)41[0-9a-f]{40}", address):
        return address.lower()
    if re.fullmatch(r"(?i)[0-9a-f]{40}", address):
        return ("41" + address).lower()
    decoded = _b58decode(address)
    if len(decoded) != 25:
        raise InvalidInputError("Invalid TRON Base58Check address length")
    payload, checksum = decoded[:-4], decoded[-4:]
    expected = hashlib.sha256(hashlib.sha256(payload).digest()).digest()[:4]
    if checksum != expected or len(payload) != 21 or payload[0] != 0x41:
        raise InvalidInputError("Invalid TRON Base58Check address checksum or prefix")
    return payload.hex()


def _topic_address(topic: Any) -> str:
    if not isinstance(topic, str):
        raise RejectedTransferError("Transfer event contains a malformed address topic")
    topic = topic.removeprefix("0x").removeprefix("0X")
    if len(topic) != 64 or not HEX_RE.fullmatch(topic):
        raise RejectedTransferError("Transfer event contains a malformed address topic")
    # ABI-encoded address is a 20-byte value left-padded with 12 zero bytes.
    if topic[:24] != "0" * 24:
        raise RejectedTransferError("Transfer event address topic has invalid ABI padding")
    return ("41" + topic[-40:]).lower()


def _parse_uint256(data: Any) -> int:
    if not isinstance(data, str):
        raise RejectedTransferError("Transfer event amount is missing")
    raw = data.removeprefix("0x").removeprefix("0X")
    if len(raw) != 64 or not HEX_RE.fullmatch(raw):
        raise RejectedTransferError("Transfer event amount is not a valid uint256")
    return int(raw, 16)


def _transaction_contract_addresses(tx: Mapping[str, Any]) -> list[str]:
    found: list[str] = []
    raw_data = tx.get("raw_data")
    if not isinstance(raw_data, dict):
        raise ProviderError("Solidified transaction raw_data is malformed")
    contracts = raw_data.get("contract") or []
    if not isinstance(contracts, list):
        raise RejectedTransferError("Transaction contract data is malformed")
    for item in contracts:
        if not isinstance(item, dict) or item.get("type") != "TriggerSmartContract":
            continue
        parameter = item.get("parameter") or {}
        if not isinstance(parameter, dict):
            raise ProviderError("Transaction contract parameter is malformed")
        value = parameter.get("value") or {}
        if not isinstance(value, dict):
            raise ProviderError("Transaction contract value is malformed")
        contract_address = value.get("contract_address")
        if isinstance(contract_address, str):
            try:
                found.append(normalize_tron_address(contract_address))
            except InvalidInputError:
                # Hex fields may be 20 bytes without the TRON 0x41 prefix.
                candidate = contract_address.removeprefix("0x").removeprefix("0X")
                if re.fullmatch(r"(?i)[0-9a-f]{40}", candidate):
                    found.append(("41" + candidate).lower())
                else:
                    raise RejectedTransferError("Transaction contains an invalid contract address")
    return found


def _check_transaction_success(tx: Mapping[str, Any]) -> None:
    if not tx:
        raise NotYetSolidifiedError("Transaction body is not available in the solidified chain yet")
    ret = tx.get("ret")
    if not isinstance(ret, list) or not ret:
        raise RejectedTransferError("Solidified transaction has no valid execution result list")
    if any(not isinstance(item, dict) or item.get("contractRet") != "SUCCESS" for item in ret):
        raise RejectedTransferError("Transaction contract execution was not successful or its result is malformed")


def _extract_transfer_event(
    receipt: Mapping[str, Any], expected_contract_hex: str
) -> list[tuple[str, str, int]]:
    logs = receipt.get("log") or []
    if not isinstance(logs, list):
        raise RejectedTransferError("Receipt event logs are malformed")
    matches: list[tuple[str, str, int]] = []
    for log in logs:
        if not isinstance(log, dict):
            continue
        contract = log.get("address")
        if not isinstance(contract, str):
            continue
        contract = contract.removeprefix("0x").removeprefix("0X")
        if len(contract) == 40 and HEX_RE.fullmatch(contract):
            contract = "41" + contract
        elif len(contract) == 42 and contract[:2].lower() == "41" and HEX_RE.fullmatch(contract):
            pass
        else:
            continue
        if contract.lower() != expected_contract_hex:
            continue
        topics = log.get("topics") or []
        if not isinstance(topics, list) or len(topics) < 3:
            continue
        signature = str(topics[0]).removeprefix("0x").lower()
        if signature != TRC20_TRANSFER_TOPIC:
            continue
        sender = _topic_address(topics[1])
        receiver = _topic_address(topics[2])
        amount = _parse_uint256(log.get("data"))
        matches.append((sender, receiver, amount))
    return matches


def _check_contract_return_value(receipt: Mapping[str, Any]) -> None:
    """Require the official USDT transfer(bool) return value to be true.

    The verified TRON USDT contract ABI declares transfer(address,uint256)
    returns (bool). For this contract, a successful receipt must therefore
    include a 32-byte ABI bool value equal to one.
    """
    values = receipt.get("contractResult")
    if not isinstance(values, list) or len(values) != 1:
        raise RejectedTransferError(
            "USDT contract return value is missing or malformed"
        )
    value = values[0]
    if not isinstance(value, str):
        raise RejectedTransferError("USDT contract return value is malformed")
    value = value.removeprefix("0x").removeprefix("0X")
    if len(value) != 64 or not HEX_RE.fullmatch(value):
        raise RejectedTransferError("USDT contract return value is not a valid ABI bool")
    # Solidity ABI bool is encoded as a 32-byte uint with value exactly 0 or 1.
    if int(value, 16) != 1:
        raise RejectedTransferError("USDT contract returned false")


def _format_utc(milliseconds: Any) -> str:
    if (isinstance(milliseconds, bool)
            or not isinstance(milliseconds, (int, float))
            or not math.isfinite(milliseconds)
            or milliseconds <= 0):
        raise RejectedTransferError("Receipt block timestamp is missing or invalid")
    # Keep formatting deterministic and timezone-aware without third-party packages.
    from datetime import datetime, timezone
    try:
        return datetime.fromtimestamp(
            milliseconds / 1000, tz=timezone.utc
        ).isoformat().replace("+00:00", "Z")
    except (OverflowError, OSError, ValueError) as exc:
        raise RejectedTransferError("Receipt block timestamp is outside the supported range") from exc


def verify_transfer(
    *,
    txid: str,
    expected_amount_usdt: Decimal | str | int | float,
    expected_receiver_address: str,
    expected_sender_address: Optional[str] = None,
    client: Optional[TronGridClient] = None,
    now_utc_seconds: Optional[float] = None,
    max_age_days: Optional[int] = None,
) -> VerificationResult:
    """Verify one USDT transfer using solidified TRON transaction data.

    Returns status='verified' only when all required on-chain checks pass.
    A caller must still enforce TXID uniqueness and owner confirmation in the DB.
    """
    if not isinstance(txid, str) or not TXID_RE.fullmatch(txid.strip()):
        raise InvalidInputError("TXID must be exactly 64 hexadecimal characters")
    txid = txid.strip().lower()
    if isinstance(expected_amount_usdt, bool):
        raise InvalidInputError("Expected USDT amount must be numeric, not boolean")
    try:
        expected_amount = Decimal(str(expected_amount_usdt))
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise InvalidInputError("Expected USDT amount is invalid") from exc
    if not expected_amount.is_finite() or expected_amount <= 0:
        raise InvalidInputError("Expected USDT amount must be positive and finite")
    # Convert the requested amount to the token's integer base units without
    # Decimal-context rounding. TRC-20 USDT has exactly six decimal places.
    parts = expected_amount.as_tuple()
    if len(parts.digits) > 78 or expected_amount.adjusted() > 71:
        raise InvalidInputError("Expected USDT amount exceeds the uint256 token range")
    coefficient = int("".join(str(digit) for digit in parts.digits) or "0")
    power = parts.exponent + USDT_DECIMALS
    if power >= 0:
        expected_raw_amount = coefficient * (10 ** power)
    else:
        # A nonzero coefficient with fewer digits than the divisor cannot be
        # exactly represented at six decimals. Bound this before exponentiation
        # to avoid huge allocations from inputs such as 1e-1000000000.
        if -power > len(parts.digits):
            raise InvalidInputError("Expected USDT amount cannot exceed 6 decimal places")
        divisor = 10 ** (-power)
        if coefficient % divisor:
            raise InvalidInputError("Expected USDT amount cannot exceed 6 decimal places")
        expected_raw_amount = coefficient // divisor
    if expected_raw_amount <= 0 or expected_raw_amount > (2 ** 256 - 1):
        raise InvalidInputError("Expected USDT amount is outside the supported uint256 range")

    expected_receiver_hex = normalize_tron_address(expected_receiver_address)
    expected_sender_hex = normalize_tron_address(expected_sender_address) if expected_sender_address else None
    expected_contract_hex = normalize_tron_address(USDT_MAINNET_CONTRACT)
    api = client or TronGridClient()

    tx = api.get_solidified_transaction(txid)
    if not tx:
        raise NotYetSolidifiedError("Transaction body is not available in the solidified chain yet")
    returned_txid = tx.get("txID") or tx.get("txid")
    if not isinstance(returned_txid, str) or not TXID_RE.fullmatch(returned_txid):
        raise ProviderError("Solidified transaction response is missing a valid transaction ID")
    if returned_txid.lower() != txid:
        raise RejectedTransferError("Provider transaction ID does not match the requested TXID")

    # When the provider supplies raw_data_hex, independently bind the returned
    # transaction body to the requested TXID (TRON TXID = SHA-256(raw_data)).
    # Some compatible providers omit this optional field; in that case the
    # solidified endpoint's returned txID remains the available binding.
    raw_data_hex = tx.get("raw_data_hex")
    if raw_data_hex is not None:
        if (not isinstance(raw_data_hex, str) or not raw_data_hex
                or len(raw_data_hex) % 2 != 0 or not HEX_RE.fullmatch(raw_data_hex)):
            raise ProviderError("Solidified transaction raw_data_hex is malformed")
        calculated_txid = hashlib.sha256(bytes.fromhex(raw_data_hex)).hexdigest()
        if calculated_txid.lower() != txid:
            raise RejectedTransferError("Transaction body hash does not match the requested TXID")

    _check_transaction_success(tx)

    tx_contracts = _transaction_contract_addresses(tx)
    if tx_contracts and expected_contract_hex not in tx_contracts:
        raise RejectedTransferError("Transaction did not call the official USDT contract")
    if not tx_contracts:
        raise RejectedTransferError("Could not verify the transaction's USDT contract call")

    receipt = api.get_solidified_receipt(txid)
    if not receipt:
        raise NotYetSolidifiedError("Solidified execution receipt is not available yet")
    receipt_txid = receipt.get("id") or receipt.get("txID")
    if not isinstance(receipt_txid, str) or not TXID_RE.fullmatch(receipt_txid):
        raise ProviderError("Solidified receipt response is missing a valid transaction ID")
    if receipt_txid.lower() != txid:
        raise RejectedTransferError("Receipt transaction ID does not match the requested TXID")
    top_level_result = receipt.get("result")
    # TRON documents the omitted top-level result as its default success value;
    # some protobuf-facing docs spell the enum as SUCESS. Reject any other
    # explicit value rather than treating unknown statuses as success.
    if top_level_result is not None and str(top_level_result).upper() not in {"SUCCESS", "SUCESS"}:
        raise RejectedTransferError("Top-level transaction execution status is not successful")
    execution_receipt = receipt.get("receipt")
    if not isinstance(execution_receipt, dict):
        raise ProviderError("Solidified transaction receipt is missing or malformed")
    receipt_status = execution_receipt.get("result")
    if not isinstance(receipt_status, str) or receipt_status.upper() != "SUCCESS":
        raise RejectedTransferError("TRC20 contract execution receipt is not SUCCESS")

    block_number = receipt.get("blockNumber")
    if isinstance(block_number, bool) or not isinstance(block_number, int) or block_number <= 0:
        raise RejectedTransferError("Solidified receipt has no valid block number")
    transfer_time = _format_utc(receipt.get("blockTimeStamp"))
    _check_contract_return_value(receipt)

    events = _extract_transfer_event(receipt, expected_contract_hex)
    matching = [event for event in events if event[1] == expected_receiver_hex]
    if expected_sender_hex:
        matching = [event for event in matching if event[0] == expected_sender_hex]
    if len(matching) != 1:
        if not matching:
            raise RejectedTransferError("No matching official USDT Transfer event to the expected recipient")
        raise RejectedTransferError("More than one matching Transfer event; manual review required")

    sender_hex, receiver_hex, raw_amount = matching[0]
    if raw_amount != expected_raw_amount:
        raise RejectedTransferError(
            f"USDT amount mismatch: expected {expected_raw_amount} base units, received {raw_amount}"
        )
    # Format from integer base units so even uint256-sized values remain exact.
    actual_amount_text = (
        f"{raw_amount // (10 ** USDT_DECIMALS)}."
        f"{raw_amount % (10 ** USDT_DECIMALS):0{USDT_DECIMALS}d}"
    )

    if max_age_days is not None:
        if isinstance(max_age_days, bool) or not isinstance(max_age_days, int) or max_age_days < 1:
            raise InvalidInputError("max_age_days must be a positive integer")
        from datetime import datetime
        transfer_seconds = datetime.fromisoformat(transfer_time.replace("Z", "+00:00")).timestamp()
        now_seconds = now_utc_seconds if now_utc_seconds is not None else time.time()
        if isinstance(now_seconds, bool) or not isinstance(now_seconds, (int, float)):
            raise InvalidInputError("now_utc_seconds must be a finite timestamp")
        if not math.isfinite(now_seconds):
            raise InvalidInputError("now_utc_seconds must be a finite timestamp")
        if transfer_seconds > now_seconds + 300:
            raise RejectedTransferError("Transfer timestamp is unexpectedly in the future")
        if now_seconds - transfer_seconds > max_age_days * 86400:
            raise RejectedTransferError("Transfer is older than the allowed payment window")

    return VerificationResult(
        status="verified",
        reason="Solidified USDT Transfer event, contract, recipient, amount and execution receipt verified",
        txid=txid,
        token_contract=USDT_MAINNET_CONTRACT,
        sender_address=sender_hex,
        receiver_address=receiver_hex,
        raw_amount=str(raw_amount),
        token_decimals=USDT_DECIMALS,
        amount_usdt=actual_amount_text,
        block_number=block_number,
        transfer_time_utc=transfer_time,
        is_solidified=True,
    )


def verify_transfer_safely(**kwargs: Any) -> VerificationResult:
    """Convert expected verification outcomes into stable result statuses."""
    txid = kwargs.get("txid", "")
    try:
        return verify_transfer(**kwargs)
    except NotYetSolidifiedError:
        return VerificationResult(
            status="needs_review",
            reason="Transaction is not yet solidified; manual review is required",
            txid=str(txid),
        )
    except ProviderError:
        # Provider error bodies are untrusted and may contain echoed request
        # data or operational details. Keep the customer/owner-facing result
        # stable; diagnostics belong in a separately redacted secure log.
        return VerificationResult(
            status="provider_error",
            reason="TRON provider could not complete verification; manual review is required",
            txid=str(txid),
        )
    except RejectedTransferError:
        return VerificationResult(
            status="rejected",
            reason="Transfer did not satisfy the required verification checks",
            txid=str(txid),
        )
    except InvalidInputError:
        return VerificationResult(
            status="rejected",
            reason="Invalid verification input",
            txid=str(txid),
        )
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError) as exc:
        return VerificationResult(
            status="provider_error",
            reason=f"TRON provider returned malformed data ({type(exc).__name__})",
            txid=str(txid),
        )
    except Exception:
        # Keep unexpected client/transport exceptions inside the safe result
        # boundary; exception text may contain request or provider details.
        return VerificationResult(
            status="provider_error",
            reason="TRON verification failed unexpectedly; manual review is required",
            txid=str(txid),
        )


__all__ = [
    "VERSION",
    "MAX_RESPONSE_BYTES",
    "USDT_MAINNET_CONTRACT",
    "USDT_DECIMALS",
    "VerificationResult",
    "VerificationError",
    "InvalidInputError",
    "ProviderError",
    "NotYetSolidifiedError",
    "RejectedTransferError",
    "TronGridClient",
    "normalize_tron_address",
    "verify_transfer",
    "verify_transfer_safely",
]
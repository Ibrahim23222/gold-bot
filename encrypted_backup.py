"""Authenticated encryption wrapper for SQLite backups.

The key is supplied out-of-band through GOLD_AI_BACKUP_ENCRYPTION_KEY as
URL-safe/base64-encoded 32 random bytes. This module never generates, logs,
stores, or rotates keys. Off-host transport is intentionally a separate step.
"""
from __future__ import annotations

import base64
import os
import re
import secrets
import tempfile
from pathlib import Path
from typing import Mapping

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

import database_backup

MAGIC = b"GAE-AESGCM\x01"  # legacy envelope v1
MAGIC_V2 = b"GAE-AESGCM\x02"  # key-ID envelope v2
KEY_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
NONCE_BYTES = 12
KEY_ENV = "GOLD_AI_BACKUP_ENCRYPTION_KEY"
MAX_BACKUP_BYTES = 256 * 1024 * 1024


def generate_key() -> str:
    """Return a new URL-safe base64 key; caller must store it outside the repo."""
    return base64.urlsafe_b64encode(secrets.token_bytes(32)).decode("ascii")


def _load_key(key: str | None = None) -> bytes:
    raw = key if key is not None else os.getenv(KEY_ENV)
    if not isinstance(raw, str) or not raw.strip():
        raise RuntimeError(f"{KEY_ENV} is required; no backup key is generated automatically")
    try:
        decoded = base64.b64decode(raw.strip().encode("ascii"), altchars=b"-_", validate=True)
    except (ValueError, UnicodeEncodeError) as exc:
        raise ValueError("Backup encryption key must be URL-safe base64") from exc
    if len(decoded) != 32:
        raise ValueError("Backup encryption key must decode to exactly 32 bytes")
    return decoded


def _validate_key_id(key_id: str) -> bytes:
    if not isinstance(key_id, str) or not KEY_ID_PATTERN.fullmatch(key_id):
        raise ValueError("Backup key ID is invalid")
    return key_id.encode("ascii")


def _private_dir(path: Path) -> None:
    if path.exists() and path.is_symlink():
        raise ValueError("Encrypted backup directory must not be a symbolic link")
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    if not path.is_dir():
        raise ValueError("Encrypted backup path is not a directory")
    os.chmod(path, 0o700)


def create_encrypted_backup(*, backup_dir: str, source_path: str | None = None,
                            key: str | None = None, key_id: str | None = None) -> dict:
    """Create v1 (legacy) or key-ID v2 authenticated AES-256-GCM backup.

    Supplying key_id opts into v2. The caller remains responsible for storing
    the matching key in an independent vault and retaining it for recovery.
    """
    key_bytes = _load_key(key)
    key_id_bytes = _validate_key_id(key_id) if key_id is not None else None
    header = MAGIC if key_id_bytes is None else MAGIC_V2 + bytes([len(key_id_bytes)]) + key_id_bytes
    directory = Path(backup_dir)
    _private_dir(directory)
    with tempfile.TemporaryDirectory(prefix=".gae-stage-", dir=str(directory)) as staging:
        os.chmod(staging, 0o700)
        plain = database_backup.create_backup(
            source_path=source_path, backup_dir=staging, keep=1
        )
        plain_path = Path(plain["path"])
        size = plain_path.stat().st_size
        if size > MAX_BACKUP_BYTES:
            raise ValueError("Database backup exceeds the configured encrypted-backup size limit")
        payload = plain_path.read_bytes()
        nonce = secrets.token_bytes(NONCE_BYTES)
        ciphertext = AESGCM(key_bytes).encrypt(nonce, payload, header)
        destination = directory / f"{plain_path.stem}.sqlite3.aesgcm"
        envelope = header + nonce + ciphertext
        fd, temp_name = tempfile.mkstemp(prefix=".gae-encrypted-", suffix=".tmp", dir=str(directory))
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "wb") as handle:
                handle.write(envelope)
                handle.flush()
                os.fsync(handle.fileno())
            # Hard-link publication is atomic and refuses to replace an existing backup.
            # Both paths are in the same private directory/filesystem.
            os.link(temp_name, destination)
            os.unlink(temp_name)
            dir_fd = os.open(str(directory), os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
            try:
                os.fsync(dir_fd)
            finally:
                os.close(dir_fd)
        except Exception:
            try:
                os.unlink(temp_name)
            except FileNotFoundError:
                pass
            raise
    return {
        "path": str(destination),
        "encrypted": True,
        "algorithm": "AES-256-GCM",
        "envelope_version": 2 if key_id_bytes is not None else 1,
        **({"key_id": key_id} if key_id is not None else {}),
        "size_bytes": destination.stat().st_size,
        "schema_version": plain["schema_version"],
        "integrity": "ok_before_encryption",
        "retention_pruning": "disabled",
    }


def restore_encrypted_backup(*, backup_path: str, target_path: str,
                             key: str | None = None,
                             keyring: Mapping[str, str] | None = None,
                             allow_overwrite: bool = False) -> dict:
    """Authenticate/decrypt v1 or key-ID v2 backups into private staging.

    v1 uses the legacy single key. v2 requires a mapping of non-secret key IDs
    to base64 keys supplied by the caller from an independent secret vault.
    """
    source = Path(backup_path)
    if source.is_symlink() or not source.is_file():
        raise ValueError("Encrypted backup must be a regular, non-symlink file")
    size = source.stat().st_size
    max_overhead = len(MAGIC_V2) + 1 + 64 + NONCE_BYTES + 16
    if size <= len(MAGIC) + NONCE_BYTES + 16 or size > MAX_BACKUP_BYTES + max_overhead:
        raise ValueError("Encrypted backup size is invalid")
    envelope = source.read_bytes()

    if envelope.startswith(MAGIC_V2):
        offset = len(MAGIC_V2)
        if len(envelope) <= offset:
            raise ValueError("Encrypted backup format is invalid")
        key_id_length = envelope[offset]
        if not 1 <= key_id_length <= 64:
            raise ValueError("Encrypted backup key ID is invalid")
        key_id_start = offset + 1
        nonce_start = key_id_start + key_id_length
        if len(envelope) <= nonce_start + NONCE_BYTES + 16:
            raise ValueError("Encrypted backup format is invalid")
        try:
            key_id = envelope[key_id_start:nonce_start].decode("ascii")
            _validate_key_id(key_id)
        except (UnicodeDecodeError, ValueError) as exc:
            raise ValueError("Encrypted backup key ID is invalid") from exc
        if not isinstance(keyring, Mapping) or key_id not in keyring:
            raise ValueError("Required backup key ID is unavailable")
        key_material = keyring[key_id]
        if not isinstance(key_material, str) or not key_material.strip():
            raise ValueError("Required backup key material is unavailable")
        key_bytes = _load_key(key_material)
        header = envelope[:nonce_start]
        key_version = 2
    elif envelope.startswith(MAGIC):
        nonce_start = len(MAGIC)
        key_bytes = _load_key(key)
        header = MAGIC
        key_id = None
        key_version = 1
    else:
        raise ValueError("Encrypted backup format is invalid")

    nonce = envelope[nonce_start:nonce_start + NONCE_BYTES]
    ciphertext = envelope[nonce_start + NONCE_BYTES:]
    try:
        plaintext = AESGCM(key_bytes).decrypt(nonce, ciphertext, header)
    except Exception as exc:
        raise ValueError("Encrypted backup authentication failed") from exc
    with tempfile.TemporaryDirectory(prefix=".gae-restore-") as staging:
        os.chmod(staging, 0o700)
        staged = Path(staging) / "restore.sqlite3"
        fd = os.open(str(staged), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as handle:
            handle.write(plaintext)
            handle.flush()
            os.fsync(handle.fileno())
        restored = database_backup.restore_backup(
            backup_path=str(staged), target_path=target_path,
            allow_overwrite=allow_overwrite,
        )
    # The plaintext staging path is temporary and must not escape in returned metadata.
    return {
        **restored,
        "restored_from": str(source),
        "encrypted": True,
        "algorithm": "AES-256-GCM",
        "envelope_version": key_version,
        **({"key_id": key_id} if key_id is not None else {}),
    }

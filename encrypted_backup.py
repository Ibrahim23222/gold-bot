"""Authenticated encryption wrapper for SQLite backups.

The key is supplied out-of-band through GOLD_AI_BACKUP_ENCRYPTION_KEY as
URL-safe/base64-encoded 32 random bytes. This module never generates, logs,
stores, or rotates keys. Off-host transport is intentionally a separate step.
"""
from __future__ import annotations

import base64
import os
import secrets
import tempfile
from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

import database_backup

MAGIC = b"GAE-AESGCM\x01"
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


def _private_dir(path: Path) -> None:
    if path.exists() and path.is_symlink():
        raise ValueError("Encrypted backup directory must not be a symbolic link")
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    if not path.is_dir():
        raise ValueError("Encrypted backup path is not a directory")
    os.chmod(path, 0o700)


def create_encrypted_backup(*, backup_dir: str, source_path: str | None = None,
                            key: str | None = None) -> dict:
    """Create an authenticated AES-256-GCM backup; plaintext staging is private and temporary."""
    key_bytes = _load_key(key)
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
        ciphertext = AESGCM(key_bytes).encrypt(nonce, payload, MAGIC)
        destination = directory / f"{plain_path.stem}.sqlite3.aesgcm"
        envelope = MAGIC + nonce + ciphertext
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
        "size_bytes": destination.stat().st_size,
        "schema_version": plain["schema_version"],
        "integrity": "ok_before_encryption",
        "retention_pruning": "disabled",
    }


def restore_encrypted_backup(*, backup_path: str, target_path: str,
                             key: str | None = None,
                             allow_overwrite: bool = False) -> dict:
    """Authenticate/decrypt into private temporary staging, then use validated SQLite restore."""
    key_bytes = _load_key(key)
    source = Path(backup_path)
    if source.is_symlink() or not source.is_file():
        raise ValueError("Encrypted backup must be a regular, non-symlink file")
    size = source.stat().st_size
    if size <= len(MAGIC) + NONCE_BYTES + 16 or size > MAX_BACKUP_BYTES + len(MAGIC) + NONCE_BYTES + 16:
        raise ValueError("Encrypted backup size is invalid")
    envelope = source.read_bytes()
    if not envelope.startswith(MAGIC):
        raise ValueError("Encrypted backup format is invalid")
    nonce_start = len(MAGIC)
    nonce = envelope[nonce_start:nonce_start + NONCE_BYTES]
    ciphertext = envelope[nonce_start + NONCE_BYTES:]
    try:
        plaintext = AESGCM(key_bytes).decrypt(nonce, ciphertext, MAGIC)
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
    }

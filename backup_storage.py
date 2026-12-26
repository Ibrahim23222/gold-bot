"""Provider-neutral storage contract for already-encrypted backups.

This module deliberately contains no cloud SDK, credentials, network transport,
or bot integration. The local implementation is a development/test adapter only.
"""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import stat
import tempfile
from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path

from encrypted_backup import MAGIC, MAGIC_V2


_OBJECT_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,179}\.sqlite3\.aesgcm$")


@dataclass(frozen=True)
class StoredBackup:
    name: str
    size_bytes: int
    sha256: str


class EncryptedBackupStore(ABC):
    """Contract implemented by a future off-host provider adapter."""

    @abstractmethod
    def put(self, source_path: str, object_name: str) -> StoredBackup:
        """Store a validated encrypted backup without replacing an existing object."""

    @abstractmethod
    def get(self, object_name: str, destination_path: str) -> StoredBackup:
        """Download an object atomically without replacing an existing destination."""

    @abstractmethod
    def delete(self, object_name: str) -> None:
        """Delete one explicitly named backup object."""

    @abstractmethod
    def list(self) -> list[StoredBackup]:
        """List stored encrypted backups and their ciphertext checksums."""


def _validate_name(name: str) -> str:
    if not isinstance(name, str) or not _OBJECT_NAME.fullmatch(name):
        raise ValueError("Backup object name is invalid")
    if name in {".", ".."} or "/" in name or "\\" in name:
        raise ValueError("Backup object name is invalid")
    return name


def _validate_encrypted_file(path: Path) -> tuple[int, str]:
    try:
        info = path.lstat()
    except FileNotFoundError as exc:
        raise ValueError("Encrypted backup is missing") from exc
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
        raise ValueError("Backup must be a regular, non-symlink file")
    if info.st_size <= len(MAGIC) + 12 + 16:
        raise ValueError("Encrypted backup is too small")
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        marker = handle.read(len(MAGIC))
        if marker not in {MAGIC, MAGIC_V2}:
            raise ValueError("Only GOLD AI ELITE encrypted backups may be stored")
        handle.seek(0)
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return info.st_size, digest.hexdigest()


class LocalDirectoryBackupStore(EncryptedBackupStore):
    """Local-only adapter for contract tests; it is NOT off-host storage."""

    def __init__(self, directory: str):
        self.directory = Path(directory)
        if self.directory.exists() and self.directory.is_symlink():
            raise ValueError("Storage directory must not be a symbolic link")
        self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        if not self.directory.is_dir():
            raise ValueError("Storage path is not a directory")
        os.chmod(self.directory, 0o700)

    def _destination(self, name: str) -> Path:
        return self.directory / _validate_name(name)

    def put(self, source_path: str, object_name: str) -> StoredBackup:
        source = Path(source_path)
        size, digest = _validate_encrypted_file(source)
        destination = self._destination(object_name)
        fd, temp_name = tempfile.mkstemp(
            prefix=".backup-upload-", suffix=".tmp", dir=str(self.directory)
        )
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "wb") as target, source.open("rb") as origin:
                shutil.copyfileobj(origin, target, length=1024 * 1024)
                target.flush()
                os.fsync(target.fileno())
            copied_size, copied_digest = _validate_encrypted_file(Path(temp_name))
            if copied_size != size or copied_digest != digest:
                raise ValueError("Encrypted backup copy verification failed")
            # Atomic create-only publication; never overwrite an existing backup.
            os.link(temp_name, destination)
            os.unlink(temp_name)
            dir_fd = os.open(str(self.directory), os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
            try:
                os.fsync(dir_fd)
            finally:
                os.close(dir_fd)
        except Exception:
            try:
                os.close(fd)
            except OSError:
                pass
            try:
                os.unlink(temp_name)
            except FileNotFoundError:
                pass
            raise
        return StoredBackup(object_name, size, digest)

    def get(self, object_name: str, destination_path: str) -> StoredBackup:
        source = self._destination(object_name)
        size, digest = _validate_encrypted_file(source)
        destination = Path(destination_path)
        destination.parent.mkdir(parents=True, exist_ok=True)
        if destination.exists() or destination.is_symlink():
            raise FileExistsError("Download destination already exists")
        fd, temp_name = tempfile.mkstemp(
            prefix=".backup-download-", suffix=".tmp", dir=str(destination.parent)
        )
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "wb") as target, source.open("rb") as origin:
                shutil.copyfileobj(origin, target, length=1024 * 1024)
                target.flush()
                os.fsync(target.fileno())
            copied_size, copied_digest = _validate_encrypted_file(Path(temp_name))
            if copied_size != size or copied_digest != digest:
                raise ValueError("Downloaded backup verification failed")
            os.link(temp_name, destination)
            os.unlink(temp_name)
        except Exception:
            try:
                os.close(fd)
            except OSError:
                pass
            try:
                os.unlink(temp_name)
            except FileNotFoundError:
                pass
            raise
        return StoredBackup(object_name, size, digest)

    def delete(self, object_name: str) -> None:
        path = self._destination(object_name)
        if path.is_symlink() or not path.is_file():
            raise ValueError("Stored backup is not a regular file")
        path.unlink()

    def list(self) -> list[StoredBackup]:
        result = []
        for path in sorted(self.directory.iterdir(), key=lambda item: item.name):
            if path.name.startswith("."):
                continue
            size, digest = _validate_encrypted_file(path)
            result.append(StoredBackup(path.name, size, digest))
        return result

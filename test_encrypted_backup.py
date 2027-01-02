import os
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

import admin_database
import encrypted_backup


class EncryptedBackupTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.source = str(self.root / "source.sqlite3")
        admin_database.init_db(self.source)
        self.key = encrypted_backup.generate_key()

    def tearDown(self):
        self.tmp.cleanup()

    def test_encrypted_backup_round_trip(self):
        with admin_database.connect(self.source) as conn:
            conn.execute("INSERT INTO users(telegram_id,username) VALUES(4321,'encrypted-test')")
        result = encrypted_backup.create_encrypted_backup(
            source_path=self.source, backup_dir=str(self.root / "backups"), key=self.key
        )
        self.assertTrue(result["encrypted"])
        self.assertEqual(result["algorithm"], "AES-256-GCM")
        encrypted_path = Path(result["path"])
        self.assertEqual(encrypted_path.read_bytes()[:len(encrypted_backup.MAGIC)], encrypted_backup.MAGIC)
        self.assertEqual(os.stat(encrypted_path).st_mode & 0o777, 0o600)
        self.assertFalse(list((self.root / "backups").glob("*.sqlite3")))
        self.assertFalse(list((self.root / "backups").glob(".gae-stage-*")))
        target = str(self.root / "restored.sqlite3")
        restored = encrypted_backup.restore_encrypted_backup(
            backup_path=str(encrypted_path), target_path=target, key=self.key
        )
        self.assertEqual(restored["integrity"], "ok")
        with sqlite3.connect(target) as conn:
            row = conn.execute("SELECT username FROM users WHERE telegram_id=4321").fetchone()
        self.assertEqual(row[0], "encrypted-test")


    def test_staging_is_removed_when_encryption_fails(self):
        backup_dir = self.root / "backups"
        observed = {}
        original_create = encrypted_backup.database_backup.create_backup

        def capture_create(**kwargs):
            observed["directory"] = Path(kwargs["backup_dir"])
            self.assertEqual(os.stat(observed["directory"]).st_mode & 0o777, 0o700)
            return original_create(**kwargs)

        with patch("encrypted_backup.database_backup.create_backup", side_effect=capture_create), patch.object(encrypted_backup.AESGCM, "encrypt", side_effect=RuntimeError("simulated encryption failure")):
            with self.assertRaisesRegex(RuntimeError, "simulated encryption failure"):
                encrypted_backup.create_encrypted_backup(
                    source_path=self.source, backup_dir=str(backup_dir), key=self.key
                )
        self.assertIn("directory", observed)
        self.assertFalse(observed["directory"].exists())
        self.assertEqual(list(backup_dir.iterdir()), [])

    def test_backup_can_be_restored_from_independent_directory(self):
        with admin_database.connect(self.source) as conn:
            conn.execute("INSERT INTO users(telegram_id,username) VALUES(9876,'independent-restore')")
        backup = encrypted_backup.create_encrypted_backup(
            source_path=self.source, backup_dir=str(self.root / "original"), key=self.key
        )
        independent_dir = self.root / "independent-copy"
        independent_dir.mkdir()
        copied_backup = independent_dir / Path(backup["path"]).name
        copied_backup.write_bytes(Path(backup["path"]).read_bytes())

        target = self.root / "isolated-restore" / "restored.sqlite3"
        restored = encrypted_backup.restore_encrypted_backup(
            backup_path=str(copied_backup), target_path=str(target), key=self.key
        )
        self.assertEqual(restored["integrity"], "ok")
        self.assertEqual(restored["schema_version"], admin_database.SCHEMA_VERSION)
        with admin_database.connect(str(target)) as conn:
            row = conn.execute("SELECT username FROM users WHERE telegram_id=9876").fetchone()
        self.assertEqual(row[0], "independent-restore")

    def test_restore_staging_is_removed_after_success(self):
        backup = encrypted_backup.create_encrypted_backup(
            source_path=self.source, backup_dir=str(self.root / "backups"), key=self.key
        )
        observed = {}
        original_restore = encrypted_backup.database_backup.restore_backup

        def capture_restore(**kwargs):
            staged_path = Path(kwargs["backup_path"])
            observed["directory"] = staged_path.parent
            self.assertEqual(os.stat(observed["directory"]).st_mode & 0o777, 0o700)
            self.assertEqual(os.stat(staged_path).st_mode & 0o777, 0o600)
            return original_restore(**kwargs)

        with patch("encrypted_backup.database_backup.restore_backup", side_effect=capture_restore):
            encrypted_backup.restore_encrypted_backup(
                backup_path=backup["path"], target_path=str(self.root / "restored.sqlite3"),
                key=self.key,
            )
        self.assertIn("directory", observed)
        self.assertFalse(observed["directory"].exists())

    def test_restore_staging_is_removed_after_restore_failure(self):
        backup = encrypted_backup.create_encrypted_backup(
            source_path=self.source, backup_dir=str(self.root / "backups"), key=self.key
        )
        observed = {}

        def fail_restore(**kwargs):
            observed["directory"] = Path(kwargs["backup_path"]).parent
            self.assertEqual(os.stat(observed["directory"]).st_mode & 0o777, 0o700)
            self.assertEqual(os.stat(Path(kwargs["backup_path"])).st_mode & 0o777, 0o600)
            raise RuntimeError("simulated restore failure")

        with patch("encrypted_backup.database_backup.restore_backup", side_effect=fail_restore):
            with self.assertRaisesRegex(RuntimeError, "simulated restore failure"):
                encrypted_backup.restore_encrypted_backup(
                    backup_path=backup["path"], target_path=str(self.root / "restored.sqlite3"),
                    key=self.key,
                )
        self.assertIn("directory", observed)
        self.assertFalse(observed["directory"].exists())

    def test_wrong_key_and_tampering_are_rejected(self):
        backup = encrypted_backup.create_encrypted_backup(
            source_path=self.source, backup_dir=str(self.root / "backups"), key=self.key
        )
        with self.assertRaisesRegex(ValueError, "authentication failed"):
            encrypted_backup.restore_encrypted_backup(
                backup_path=backup["path"], target_path=str(self.root / "wrong.sqlite3"),
                key=encrypted_backup.generate_key(),
            )
        data = bytearray(Path(backup["path"]).read_bytes())
        data[-1] ^= 1
        Path(backup["path"]).write_bytes(data)
        with self.assertRaisesRegex(ValueError, "authentication failed"):
            encrypted_backup.restore_encrypted_backup(
                backup_path=backup["path"], target_path=str(self.root / "tampered.sqlite3"),
                key=self.key,
            )

    def test_key_is_required_and_must_be_32_bytes(self):
        with self.assertRaises(RuntimeError):
            encrypted_backup._load_key("")
        with self.assertRaises(ValueError):
            encrypted_backup._load_key("not-a-valid-key")
        with self.assertRaises(ValueError):
            encrypted_backup._load_key("YQ==")

    def test_create_does_not_overwrite_existing_encrypted_backup(self):
        backup_dir = self.root / "backups"
        backup_dir.mkdir()
        destination = backup_dir / "fixed.sqlite3.aesgcm"
        destination.write_bytes(b"keep-existing")

        def fake_create_backup(*, source_path, backup_dir, keep):
            staged = Path(backup_dir) / "fixed.sqlite3"
            staged.write_bytes(b"temporary database bytes")
            return {"path": str(staged), "schema_version": 14}

        with patch("encrypted_backup.database_backup.create_backup", side_effect=fake_create_backup):
            with self.assertRaises(FileExistsError):
                encrypted_backup.create_encrypted_backup(
                    source_path=self.source, backup_dir=str(backup_dir), key=self.key
                )
        self.assertEqual(destination.read_bytes(), b"keep-existing")

    def test_restore_does_not_overwrite_without_explicit_flag(self):
        backup = encrypted_backup.create_encrypted_backup(
            source_path=self.source, backup_dir=str(self.root / "backups"), key=self.key
        )
        target = self.root / "existing.sqlite3"
        target.write_bytes(b"preserve")
        with self.assertRaises(FileExistsError):
            encrypted_backup.restore_encrypted_backup(
                backup_path=backup["path"], target_path=str(target), key=self.key
            )
        self.assertEqual(target.read_bytes(), b"preserve")


    def test_version_two_key_id_backup_round_trip(self):
        backup = encrypted_backup.create_encrypted_backup(
            source_path=self.source,
            backup_dir=str(self.root / "versioned"),
            key=self.key,
            key_id="key-2026-01",
        )
        self.assertEqual(backup["envelope_version"], 2)
        self.assertEqual(backup["key_id"], "key-2026-01")
        self.assertTrue(Path(backup["path"]).read_bytes().startswith(encrypted_backup.MAGIC_V2))
        restored = encrypted_backup.restore_encrypted_backup(
            backup_path=backup["path"],
            target_path=str(self.root / "versioned-restore.sqlite3"),
            keyring={"key-2026-01": self.key},
        )
        self.assertEqual(restored["envelope_version"], 2)
        self.assertEqual(restored["key_id"], "key-2026-01")
        self.assertEqual(restored["integrity"], "ok")

    def test_version_two_requires_matching_key_id_in_keyring(self):
        backup = encrypted_backup.create_encrypted_backup(
            source_path=self.source,
            backup_dir=str(self.root / "versioned"),
            key=self.key,
            key_id="key-2026-01",
        )
        with self.assertRaisesRegex(ValueError, "key ID is unavailable"):
            encrypted_backup.restore_encrypted_backup(
                backup_path=backup["path"],
                target_path=str(self.root / "missing-key.sqlite3"),
                keyring={},
            )

    def test_version_two_authenticates_key_id_header(self):
        backup = encrypted_backup.create_encrypted_backup(
            source_path=self.source,
            backup_dir=str(self.root / "versioned"),
            key=self.key,
            key_id="key-2026-01",
        )
        data = bytearray(Path(backup["path"]).read_bytes())
        key_id_start = len(encrypted_backup.MAGIC_V2) + 1
        data[key_id_start:key_id_start + len("key-2026-01")] = b"key-2026-02"
        tampered = self.root / "tampered-key-id.sqlite3.aesgcm"
        tampered.write_bytes(data)
        with self.assertRaisesRegex(ValueError, "authentication failed"):
            encrypted_backup.restore_encrypted_backup(
                backup_path=str(tampered),
                target_path=str(self.root / "tampered-key-id.sqlite3"),
                keyring={"key-2026-02": self.key},
            )

    def test_invalid_key_id_is_rejected_before_backup_creation(self):
        with self.assertRaisesRegex(ValueError, "key ID is invalid"):
            encrypted_backup.create_encrypted_backup(
                source_path=self.source,
                backup_dir=str(self.root / "invalid-key-id"),
                key=self.key,
                key_id="../secret",
            )


    def test_version_two_rejects_empty_key_material_even_if_legacy_env_exists(self):
        backup = encrypted_backup.create_encrypted_backup(
            source_path=self.source,
            backup_dir=str(self.root / "versioned"),
            key=self.key,
            key_id="key-2026-01",
        )
        with patch.dict(os.environ, {encrypted_backup.KEY_ENV: self.key}):
            with self.assertRaisesRegex(ValueError, "key material is unavailable"):
                encrypted_backup.restore_encrypted_backup(
                    backup_path=backup["path"],
                    target_path=str(self.root / "empty-key.sqlite3"),
                    keyring={"key-2026-01": None},
                )


if __name__ == "__main__":
    unittest.main(verbosity=2)

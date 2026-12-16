import os
import tempfile
import unittest
from pathlib import Path

import admin_database
import encrypted_backup
from backup_storage import LocalDirectoryBackupStore


class BackupStorageContractTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.source_db = str(self.root / "source.sqlite3")
        admin_database.init_db(self.source_db)
        self.key = encrypted_backup.generate_key()
        result = encrypted_backup.create_encrypted_backup(
            source_path=self.source_db,
            backup_dir=str(self.root / "encrypted"),
            key=self.key,
        )
        self.encrypted_path = Path(result["path"])
        self.store = LocalDirectoryBackupStore(str(self.root / "store"))

    def tearDown(self):
        self.tmp.cleanup()

    def test_put_get_preserves_ciphertext_and_checksum(self):
        stored = self.store.put(str(self.encrypted_path), self.encrypted_path.name)
        downloaded = self.store.get(
            stored.name, str(self.root / "download" / stored.name)
        )
        self.assertEqual(stored, downloaded)
        self.assertEqual(
            self.encrypted_path.read_bytes(),
            (self.root / "download" / stored.name).read_bytes(),
        )
        restored_path = self.root / "restored.sqlite3"
        result = encrypted_backup.restore_encrypted_backup(
            backup_path=str(self.root / "download" / stored.name),
            target_path=str(restored_path),
            key=self.key,
        )
        self.assertEqual(result["integrity"], "ok")

    def test_put_refuses_plaintext_and_wrong_format(self):
        plaintext = self.root / "plain.sqlite3.aesgcm"
        plaintext.write_bytes(b"X" * (len(encrypted_backup.MAGIC) + 29))
        with self.assertRaisesRegex(ValueError, "Only GOLD AI ELITE encrypted"):
            self.store.put(str(plaintext), plaintext.name)

    def test_put_never_overwrites_existing_object(self):
        self.store.put(str(self.encrypted_path), self.encrypted_path.name)
        existing = self.store._destination(self.encrypted_path.name)
        before = existing.read_bytes()
        with self.assertRaises(FileExistsError):
            self.store.put(str(self.encrypted_path), self.encrypted_path.name)
        self.assertEqual(existing.read_bytes(), before)

    def test_rejects_traversal_names_and_symlink_sources(self):
        with self.assertRaises(ValueError):
            self.store.put(str(self.encrypted_path), "../escape.sqlite3.aesgcm")
        link = self.root / "link.sqlite3.aesgcm"
        link.symlink_to(self.encrypted_path)
        with self.assertRaisesRegex(ValueError, "non-symlink"):
            self.store.put(str(link), link.name)

    def test_download_does_not_overwrite_existing_destination(self):
        stored = self.store.put(str(self.encrypted_path), self.encrypted_path.name)
        destination = self.root / "already.sqlite3.aesgcm"
        destination.write_bytes(b"preserve")
        with self.assertRaises(FileExistsError):
            self.store.get(stored.name, str(destination))
        self.assertEqual(destination.read_bytes(), b"preserve")

    def test_list_and_delete(self):
        stored = self.store.put(str(self.encrypted_path), self.encrypted_path.name)
        self.assertEqual(self.store.list(), [stored])
        self.store.delete(stored.name)
        self.assertEqual(self.store.list(), [])


    def test_storage_adapter_accepts_version_two_envelope(self):
        backup = encrypted_backup.create_encrypted_backup(
            source_path=self.source_db,
            backup_dir=str(self.root / "encrypted-v2"),
            key=self.key,
            key_id="key-2026-01",
        )
        stored = self.store.put(backup["path"], Path(backup["path"]).name)
        downloaded = self.store.get(
            stored.name, str(self.root / "download-v2" / stored.name)
        )
        restored = encrypted_backup.restore_encrypted_backup(
            backup_path=str(self.root / "download-v2" / stored.name),
            target_path=str(self.root / "restored-v2.sqlite3"),
            keyring={"key-2026-01": self.key},
        )
        self.assertEqual(downloaded.sha256, stored.sha256)
        self.assertEqual(restored["envelope_version"], 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)

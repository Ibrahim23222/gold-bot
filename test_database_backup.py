import os
import sqlite3
import tempfile
import unittest
from pathlib import Path

import admin_database
import database_backup


class DatabaseBackupTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.source = str(self.root / "source.sqlite3")
        admin_database.init_db(self.source)

    def tearDown(self):
        self.tmp.cleanup()

    def test_backup_and_restore_round_trip(self):
        with admin_database.connect(self.source) as conn:
            conn.execute(
                "INSERT INTO users(telegram_id,username) VALUES(12345,'backup-test')"
            )
        result = database_backup.create_backup(
            source_path=self.source, backup_dir=str(self.root / "backups")
        )
        self.assertEqual(result["schema_version"], admin_database.SCHEMA_VERSION)
        self.assertEqual(result["integrity"], "ok")
        self.assertEqual(
            os.stat(self.root / "backups").st_mode & 0o777, 0o700
        )
        self.assertEqual(os.stat(result["path"]).st_mode & 0o777, 0o600)
        target = str(self.root / "restored.sqlite3")
        restored = database_backup.restore_backup(
            backup_path=result["path"], target_path=target
        )
        self.assertEqual(restored["integrity"], "ok")
        self.assertEqual(os.stat(target).st_mode & 0o777, 0o600)
        with sqlite3.connect(target) as conn:
            user = conn.execute(
                "SELECT username FROM users WHERE telegram_id=12345"
            ).fetchone()
        self.assertEqual(user[0], "backup-test")

    def test_restore_refuses_overwrite_without_explicit_flag(self):
        backup = database_backup.create_backup(
            source_path=self.source, backup_dir=str(self.root / "backups")
        )
        target = self.root / "existing.sqlite3"
        target.write_bytes(b"keep-this")
        with self.assertRaises(FileExistsError):
            database_backup.restore_backup(
                backup_path=backup["path"], target_path=str(target)
            )
        self.assertEqual(target.read_bytes(), b"keep-this")

    def test_restore_refuses_to_replace_existing_empty_target_without_flag(self):
        backup = database_backup.create_backup(
            source_path=self.source, backup_dir=str(self.root / "backups")
        )
        target = self.root / "empty-existing.sqlite3"
        target.write_bytes(b"")
        with self.assertRaises(FileExistsError):
            database_backup.restore_backup(
                backup_path=backup["path"], target_path=str(target)
            )
        self.assertEqual(target.read_bytes(), b"")

    def test_backup_rejects_foreign_key_violations(self):
        with sqlite3.connect(self.source) as conn:
            conn.execute(
                "INSERT INTO payment_requests(telegram_id,package_code,expected_amount_usdt) "
                "VALUES(999999,'monthly','50')"
            )
        with self.assertRaisesRegex(ValueError, "foreign key check failed"):
            database_backup.create_backup(
                source_path=self.source, backup_dir=str(self.root / "backups")
            )

    def test_corrupt_backup_is_rejected(self):
        corrupt = self.root / "corrupt.sqlite3"
        corrupt.write_bytes(b"not a sqlite database")
        with self.assertRaises((ValueError, sqlite3.DatabaseError)):
            database_backup.restore_backup(
                backup_path=str(corrupt), target_path=str(self.root / "out.sqlite3")
            )

    def test_backup_creation_never_prunes_existing_backups(self):
        directory = self.root / "backups"
        for _ in range(3):
            result = database_backup.create_backup(
                source_path=self.source, backup_dir=str(directory), keep=2
            )
            self.assertEqual(
                result["retention_pruning"],
                "disabled_until_encrypted_backup_and_restore_drill",
            )
        self.assertEqual(
            len(list(directory.glob("gold_ai_admin_v*_*.sqlite3"))), 3
        )
        self.assertEqual(len(database_backup.list_backups(str(directory))), 3)

    def test_backup_rejects_symlink_source(self):
        link = self.root / "source-link.sqlite3"
        link.symlink_to(self.source)
        with self.assertRaises(ValueError):
            database_backup.create_backup(
                source_path=str(link), backup_dir=str(self.root / "backups")
            )

    def test_backup_rejects_symlink_directory(self):
        real = self.root / "real-backups"
        real.mkdir()
        link = self.root / "backup-link"
        link.symlink_to(real, target_is_directory=True)
        with self.assertRaises(ValueError):
            database_backup.create_backup(
                source_path=self.source, backup_dir=str(link)
            )

    def test_restore_rejects_symlink_target(self):
        backup = database_backup.create_backup(
            source_path=self.source, backup_dir=str(self.root / "backups")
        )
        real = self.root / "real-target.sqlite3"
        real.write_bytes(b"preserve")
        link = self.root / "target-link.sqlite3"
        link.symlink_to(real)
        with self.assertRaises(ValueError):
            database_backup.restore_backup(
                backup_path=backup["path"], target_path=str(link),
                allow_overwrite=True,
            )
        self.assertEqual(real.read_bytes(), b"preserve")

    def test_list_backups_handles_dangling_symlink_without_following_it(self):
        directory = self.root / "backups"
        database_backup.create_backup(
            source_path=self.source, backup_dir=str(directory)
        )
        link = directory / "gold_ai_admin_v10_dangling.sqlite3"
        link.symlink_to(self.root / "missing-target.sqlite3")
        listed = database_backup.list_backups(str(directory))
        dangling_entry = next(item for item in listed if item.get("name") == link.name)
        self.assertFalse(dangling_entry["valid"])
        self.assertNotIn("path", dangling_entry)
        self.assertEqual(
            dangling_entry["error"],
            "Backup validation failed; inspect protected operator logs",
        )

    def test_list_backups_reports_symlink_as_invalid(self):
        directory = self.root / "backups"
        backup = database_backup.create_backup(
            source_path=self.source, backup_dir=str(directory)
        )
        link = directory / "gold_ai_admin_v10_symlink.sqlite3"
        link.symlink_to(backup["path"])
        listed = database_backup.list_backups(str(directory))
        symlink_entry = next(item for item in listed if item.get("name") == link.name)
        self.assertFalse(symlink_entry["valid"])
        self.assertNotIn("path", symlink_entry)
        self.assertEqual(symlink_entry["error"],
            "Backup validation failed; inspect protected operator logs")

    def test_backup_directory_permissions_are_restricted_on_existing_directory(self):
        directory = self.root / "existing-backups"
        directory.mkdir(mode=0o777)
        os.chmod(directory, 0o777)
        database_backup.create_backup(
            source_path=self.source, backup_dir=str(directory)
        )
        self.assertEqual(os.stat(directory).st_mode & 0o777, 0o700)


if __name__ == "__main__":
    unittest.main(verbosity=2)

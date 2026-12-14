import os
import sqlite3
import tempfile
import unittest
from pathlib import Path

import admin_database
import database_backup


class DatabaseBackupTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.root=Path(self.tmp.name)
        self.source=str(self.root/"source.sqlite3")
        admin_database.init_db(self.source)

    def tearDown(self):
        self.tmp.cleanup()

    def test_backup_and_restore_round_trip(self):
        with admin_database.connect(self.source) as conn:
            conn.execute("INSERT INTO users(telegram_id,username) VALUES(12345,'backup-test')")
        result=database_backup.create_backup(source_path=self.source,backup_dir=str(self.root/"backups"))
        self.assertEqual(result["schema_version"],admin_database.SCHEMA_VERSION)
        target=str(self.root/"restored.sqlite3")
        restored=database_backup.restore_backup(backup_path=result["path"],target_path=target)
        self.assertEqual(restored["integrity"],"ok")
        with sqlite3.connect(target) as conn:
            user=conn.execute("SELECT username FROM users WHERE telegram_id=12345").fetchone()
        self.assertEqual(user[0],"backup-test")

    def test_restore_refuses_overwrite_without_explicit_flag(self):
        backup=database_backup.create_backup(source_path=self.source,backup_dir=str(self.root/"backups"))
        target=self.root/"existing.sqlite3"
        target.write_bytes(b"keep-this")
        with self.assertRaises(FileExistsError):
            database_backup.restore_backup(backup_path=backup["path"],target_path=str(target))
        self.assertEqual(target.read_bytes(),b"keep-this")

    def test_corrupt_backup_is_rejected(self):
        corrupt=self.root/"corrupt.sqlite3"
        corrupt.write_bytes(b"not a sqlite database")
        with self.assertRaises((ValueError,sqlite3.DatabaseError)):
            database_backup.restore_backup(backup_path=str(corrupt),target_path=str(self.root/"out.sqlite3"))

    def test_backup_retention_keeps_requested_count(self):
        directory=self.root/"backups"
        for i in range(3):
            database_backup.create_backup(source_path=self.source,backup_dir=str(directory),keep=2)
        self.assertEqual(len(list(directory.glob("gold_ai_admin_v*_*.sqlite3"))),2)
        self.assertEqual(len(database_backup.list_backups(str(directory))),2)


if __name__=="__main__":
    unittest.main()

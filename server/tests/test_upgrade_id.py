"""Tests for upgrade approve/reject with the `--id` guard (license_db + admin.py CLI).

Run from sky_tool/server:   python -m unittest discover -s tests -v
(admin.py tests need `cryptography`, as admin.py itself does; they are skipped otherwise.)
"""
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

SERVER = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SERVER))

from license_db import LicenseDB, LicenseError  # noqa: E402

DEV = "a" * 32


def make_db(path):
    db = LicenseDB(path)
    db.register("alice", "secret123")
    uid = db.find_user("alice")["id"]
    cur = db._conn.execute(
        "INSERT INTO upgrades (user_id, device_id, image, created_at) VALUES (?, ?, ?, ?)",
        (uid, DEV, "20260101-120000-0123456789ab.jpg", int(time.time())))
    return db, uid, cur.lastrowid


class UpgradeIdTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db, self.uid, self.up = make_db(Path(self.tmp.name) / "licenses.db")

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    def status(self):
        return self.db._conn.execute("SELECT status FROM upgrades WHERE id = ?", (self.up,)).fetchone()["status"]

    def test_approve_wrong_id_changes_nothing(self):
        with self.assertRaises(LicenseError) as cm:
            self.db.approve_upgrade("alice", "", self.up + 1)
        self.assertEqual(cm.exception.code, "upgrade_changed")
        self.assertEqual(self.status(), "pending")

    def test_approve_matching_id(self):
        self.assertEqual(self.db.approve_upgrade("alice", "note", self.up), DEV)
        self.assertEqual(self.status(), "approved")

    def test_approve_without_id_as_before(self):
        self.assertEqual(self.db.approve_upgrade("alice"), DEV)
        self.assertEqual(self.status(), "approved")

    def give_license(self, device=DEV):
        self.db._conn.execute(
            "INSERT INTO licenses (code_hash, code_hint, user_id, device_id, created_at) VALUES (?, ?, ?, ?, ?)",
            ("h" + device, "ABCD", self.uid, device, int(time.time())))

    def test_approve_refused_when_already_upgraded(self):
        self.give_license("b" * 32)
        with self.assertRaises(LicenseError) as cm:
            self.db.approve_upgrade("alice", "", self.up)
        self.assertEqual((cm.exception.code, cm.exception.status), ("already_upgraded", 409))
        self.assertEqual(self.status(), "pending")
        n = self.db._conn.execute("SELECT COUNT(*) AS n FROM licenses").fetchone()["n"]
        self.assertEqual(n, 1)

    def test_approve_ok_when_active_license_has_no_device(self):
        self.give_license("")
        self.db._conn.execute("UPDATE licenses SET device_id = NULL")
        self.assertEqual(self.db.approve_upgrade("alice", "", self.up), DEV)

    def test_reject_wrong_id_changes_nothing(self):
        with self.assertRaises(LicenseError) as cm:
            self.db.reject_upgrade("alice", "no money", self.up + 1)
        self.assertEqual(cm.exception.code, "upgrade_changed")
        self.assertEqual(self.status(), "pending")

    def test_reject_matching_id_stores_reason(self):
        self.db.reject_upgrade("alice", "  blurry  ", self.up)
        row = self.db._conn.execute("SELECT status, reason FROM upgrades WHERE id = ?", (self.up,)).fetchone()
        self.assertEqual((row["status"], row["reason"]), ("rejected", "blurry"))

    def test_no_pending_is_404_code(self):
        self.db.reject_upgrade("alice", "x")
        with self.assertRaises(LicenseError) as cm:
            self.db.approve_upgrade("alice", "", self.up)
        self.assertEqual(cm.exception.code, "no_pending_upgrade")


class UpgradeAdminCliTests(unittest.TestCase):
    def setUp(self):
        try:
            import cryptography  # noqa: F401
        except ImportError:
            self.skipTest("cryptography not installed")
        self.tmp = tempfile.TemporaryDirectory()
        data = Path(self.tmp.name)
        db, self.uid, self.up = make_db(data / "licenses.db")
        self.db_path = data / "licenses.db"
        db.close()
        self.env = dict(os.environ, SKY_LICENSE_DATA=str(data), PYTHONIOENCODING="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def run_admin(self, *args):
        return subprocess.run([sys.executable, str(SERVER / "admin.py"), *args], capture_output=True, text=True,
                              encoding="utf-8", errors="replace", env=self.env, cwd=str(SERVER))

    def row(self):
        db = LicenseDB(self.db_path)
        try:
            return db._conn.execute("SELECT status, reason FROM upgrades WHERE id = ?", (self.up,)).fetchone()
        finally:
            db.close()

    def test_wrong_id_exits_3_and_changes_nothing(self):
        for verb in ("upgrade-approve", "upgrade-reject"):
            r = self.run_admin(verb, "alice", f"--id={self.up + 5}")
            self.assertEqual(r.returncode, 3, r.stderr)
        self.assertEqual(self.row()["status"], "pending")

    def test_already_upgraded_exits_4_and_changes_nothing(self):
        db = LicenseDB(self.db_path)
        db._conn.execute(
            "INSERT INTO licenses (code_hash, code_hint, user_id, device_id, created_at) VALUES ('h', 'ABCD', ?, ?, ?)",
            (self.uid, "b" * 32, int(time.time())))
        db.close()
        r = self.run_admin("upgrade-approve", "alice", f"--id={self.up}")
        self.assertEqual(r.returncode, 4, r.stderr)
        self.assertTrue(r.stderr.strip())
        self.assertEqual(self.row()["status"], "pending")

    def test_reject_equals_form_keeps_leading_dash_in_reason(self):
        r = self.run_admin("upgrade-reject", "alice", f"--id={self.up}", "--reason=-rf anh mo")
        self.assertEqual(r.returncode, 0, r.stderr)
        row = self.row()
        self.assertEqual((row["status"], row["reason"]), ("rejected", "-rf anh mo"))

    def test_approve_equals_form_note_with_dash(self):
        r = self.run_admin("upgrade-approve", "alice", f"--id={self.up}", "--note=-da nhan")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.row()["status"], "approved")

    def test_no_id_as_before(self):
        r = self.run_admin("upgrade-reject", "alice")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.row()["status"], "rejected")

    def test_non_numeric_id_rejected_by_argparse(self):
        r = self.run_admin("upgrade-approve", "alice", "--id=abc")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(self.row()["status"], "pending")


if __name__ == "__main__":
    unittest.main()

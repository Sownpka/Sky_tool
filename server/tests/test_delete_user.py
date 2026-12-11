"""Test xoá tài khoản theo yêu cầu (license_db.delete_user + admin.py delete-user).

Chạy trong sky_tool/server:   python -m unittest discover -s tests -p "test_delete_user.py"
Chỉ dùng DB tạm.
"""
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SERVER = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SERVER))

from license_db import LicenseDB, LicenseError  # noqa: E402

DEV1 = "a" * 32
DEV2 = "b" * 32
TABLES = ("users", "sessions", "licenses", "device_requests", "upgrades")


def fill(db: LicenseDB, name: str, image: str):
    """Tạo 1 tài khoản có đủ phiên, code đã kích hoạt, yêu cầu cấp lại và yêu cầu nâng cấp."""
    db.register(name, "secret123")
    uid = db.find_user(name)["id"]
    db.submit_upgrade(uid, DEV2, image, "đã chuyển khoản")  # trước khi có code (có code thì bị từ chối)
    code = db.issue(name, "note")
    db.activate(uid, code, DEV1)
    db.request_device(uid, DEV2, "máy mới")
    return uid


def counts(path: Path, uid: int) -> dict:
    c = sqlite3.connect(str(path))
    try:
        out = {"users": c.execute("SELECT COUNT(*) FROM users WHERE id = ?", (uid,)).fetchone()[0]}
        for table in TABLES[1:]:
            out[table] = c.execute(f"SELECT COUNT(*) FROM {table} WHERE user_id = ?", (uid,)).fetchone()[0]
        return out
    finally:
        c.close()


class DeleteUserDbTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "licenses.db"
        self.db = LicenseDB(self.path)
        self.addCleanup(self.db.close)

    def test_deletes_everything_of_that_user_only(self):
        alice = fill(self.db, "alice", "20260101-120000-aaaaaaaaaaaa.jpg")
        bob = fill(self.db, "bob", "20260101-120000-bbbbbbbbbbbb.jpg")
        result = self.db.delete_user("ALICE")  # không phân biệt hoa thường như đăng nhập
        self.assertEqual(result["username"], "alice")
        self.assertEqual(result["images"], ["20260101-120000-aaaaaaaaaaaa.jpg"])
        self.assertEqual((result["sessions"], result["licenses"], result["device_requests"], result["upgrades"]),
                         (1, 1, 1, 1))
        self.assertEqual(counts(self.path, alice), dict.fromkeys(TABLES, 0))
        self.assertEqual(counts(self.path, bob), dict.fromkeys(TABLES, 1))
        self.assertIsNone(self.db.find_user("alice"))

    def test_unknown_user(self):
        with self.assertRaises(LicenseError) as ctx:
            self.db.delete_user("nobody")
        self.assertEqual(ctx.exception.code, "no_such_user")

    def test_name_can_register_again(self):
        fill(self.db, "alice", "x.jpg")
        self.db.delete_user("alice")
        self.assertTrue(self.db.register("alice", "another123"))


class DeleteUserCliTests(unittest.TestCase):
    def setUp(self):
        try:
            import cryptography  # noqa: F401
        except ImportError:
            self.skipTest("cryptography not installed")
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.data = Path(self.tmp.name)
        self.payments = self.data / "payments"
        self.payments.mkdir()
        db = LicenseDB(self.data / "licenses.db")
        self.uid = fill(db, "alice", "20260101-120000-aaaaaaaaaaaa.jpg")
        fill(db, "bob", "20260101-120000-bbbbbbbbbbbb.jpg")
        db.close()
        for name in ("20260101-120000-aaaaaaaaaaaa.jpg", "20260101-120000-bbbbbbbbbbbb.jpg"):
            (self.payments / name).write_bytes(b"\xff\xd8\xff" + b"0" * 200)
        self.env = dict(os.environ, SKY_LICENSE_DATA=str(self.data), PYTHONIOENCODING="utf-8")

    def run_admin(self, *args, stdin=""):
        return subprocess.run([sys.executable, str(SERVER / "admin.py"), *args], capture_output=True, text=True,
                              encoding="utf-8", errors="replace", env=self.env, cwd=str(SERVER), input=stdin)

    def test_confirm_mismatch_deletes_nothing(self):
        r = self.run_admin("delete-user", "alice", stdin="bob\n")
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertEqual(counts(self.data / "licenses.db", self.uid)["users"], 1)
        self.assertTrue((self.payments / "20260101-120000-aaaaaaaaaaaa.jpg").exists())

    def test_confirmed_delete_removes_rows_and_image(self):
        r = self.run_admin("delete-user", "alice", stdin="alice\n")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("1 ảnh chuyển khoản", r.stdout)
        self.assertEqual(counts(self.data / "licenses.db", self.uid), dict.fromkeys(TABLES, 0))
        self.assertFalse((self.payments / "20260101-120000-aaaaaaaaaaaa.jpg").exists())
        self.assertTrue((self.payments / "20260101-120000-bbbbbbbbbbbb.jpg").exists())

    def test_yes_flag_and_unknown_user(self):
        self.assertEqual(self.run_admin("delete-user", "alice", "--yes").returncode, 0)
        r = self.run_admin("delete-user", "alice", "--yes")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("Không có tài khoản này", r.stderr)


if __name__ == "__main__":
    unittest.main()

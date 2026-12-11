"""Tests for approve/reject with the `device` guard (license_db + admin.py CLI).

Run from sky_tool/server:   python -m unittest discover -s tests -v
(admin.py tests need `cryptography`, as admin.py itself does; they are skipped otherwise.)
"""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SERVER = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SERVER))

from license_db import LicenseDB, LicenseError  # noqa: E402

DEV_OLD = "a" * 32
DEV_NEW = "b" * 32
DEV_NEWER = "c" * 32


def make_db(path):
    db = LicenseDB(path)
    db.register("alice", "secret123")
    uid = db.find_user("alice")["id"]
    code = db.issue("alice")
    # attach the issued license to DEV_OLD as an activated one
    db._conn.execute("UPDATE licenses SET device_id = ?, activated_at = 1 WHERE user_id = ?", (DEV_OLD, uid))
    db.request_device(uid, DEV_NEW, "note")
    return db, uid


class DeviceGuardTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "licenses.db"
        self.db, self.uid = make_db(self.path)

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    def req_status(self):
        return [r["status"] for r in self.db._conn.execute("SELECT status FROM device_requests ORDER BY id")]

    def active_device(self):
        r = self.db._conn.execute(
            "SELECT device_id FROM licenses WHERE user_id = ? AND status = 'active'", (self.uid,)).fetchone()
        return r["device_id"] if r else None

    def test_approve_mismatch_changes_nothing(self):
        with self.assertRaises(LicenseError) as cm:
            self.db.approve_request("alice", device=DEV_OLD)
        self.assertEqual(cm.exception.code, "request_changed")
        self.assertEqual(self.req_status(), ["pending"])
        self.assertEqual(self.active_device(), DEV_OLD)

    def test_approve_match_proceeds(self):
        self.assertEqual(self.db.approve_request("alice", device=DEV_NEW), DEV_NEW)
        self.assertEqual(self.req_status(), ["approved"])
        self.assertEqual(self.active_device(), DEV_NEW)

    def test_approve_without_device_behaves_as_before(self):
        self.assertEqual(self.db.approve_request("alice"), DEV_NEW)
        self.assertEqual(self.req_status(), ["approved"])

    def test_approve_after_user_resent_with_other_device(self):
        # the admin saw DEV_NEW, then the user re-sent with DEV_NEWER
        self.db.request_device(self.uid, DEV_NEWER, "again")
        with self.assertRaises(LicenseError) as cm:
            self.db.approve_request("alice", device=DEV_NEW)
        self.assertEqual(cm.exception.code, "request_changed")
        self.assertEqual(self.req_status(), ["pending"])
        self.assertEqual(self.active_device(), DEV_OLD)

    def test_reject_mismatch_changes_nothing(self):
        with self.assertRaises(LicenseError) as cm:
            self.db.reject_request("alice", device=DEV_OLD)
        self.assertEqual(cm.exception.code, "request_changed")
        self.assertEqual(self.req_status(), ["pending"])

    def test_reject_match_proceeds(self):
        self.db.reject_request("alice", device=DEV_NEW)
        self.assertEqual(self.req_status(), ["rejected"])

    def test_reject_without_device_behaves_as_before(self):
        self.db.reject_request("alice")
        self.assertEqual(self.req_status(), ["rejected"])

    def test_no_pending_request_still_404_with_device(self):
        self.db.reject_request("alice")
        for fn in (self.db.approve_request, self.db.reject_request):
            with self.assertRaises(LicenseError) as cm:
                fn("alice", device=DEV_NEW) if fn == self.db.reject_request else fn("alice", "", DEV_NEW)
            self.assertEqual(cm.exception.code, "no_pending_request")

    def test_unknown_user(self):
        with self.assertRaises(LicenseError) as cm:
            self.db.approve_request("nobody", device=DEV_NEW)
        self.assertEqual(cm.exception.code, "no_such_user")


class AdminCliTests(unittest.TestCase):
    def setUp(self):
        try:
            import cryptography  # noqa: F401
        except ImportError:
            self.skipTest("cryptography not installed")
        self.tmp = tempfile.TemporaryDirectory()
        data = Path(self.tmp.name)
        db, self.uid = make_db(data / "licenses.db")
        db.close()
        self.env = dict(os.environ, SKY_LICENSE_DATA=str(data), PYTHONIOENCODING="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def run_admin(self, *args):
        return subprocess.run([sys.executable, str(SERVER / "admin.py"), *args],
                              capture_output=True, text=True, encoding="utf-8", errors="replace", env=self.env, cwd=str(SERVER))

    def test_mismatch_exits_3(self):
        for verb in ("approve", "reject"):
            r = self.run_admin(verb, "alice", f"--device={DEV_OLD}")
            self.assertEqual(r.returncode, 3, r.stderr)

    def test_match_exits_0_and_equals_form(self):
        r = self.run_admin("approve", "alice", f"--device={DEV_NEW}")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_dash_prefixed_device_via_equals_form_is_not_a_flag(self):
        r = self.run_admin("reject", "alice", "--device=--rm")
        self.assertEqual(r.returncode, 3, r.stderr)  # parsed as a device value, mismatch

    def test_no_flag_as_before(self):
        r = self.run_admin("reject", "alice")
        self.assertEqual(r.returncode, 0, r.stderr)


if __name__ == "__main__":
    unittest.main()

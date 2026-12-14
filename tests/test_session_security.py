"""
Test bảo mật phiên đăng nhập:
  - phiên hết hạn 30 ngày sau lúc đăng nhập / 14 ngày không dùng, gia hạn khi dùng, phiên cũ 60 ngày bị rút hạn;
  - «Đăng xuất mọi máy» (/api/logout-all, LicenseClient.logout_all);
  - giới hạn tần suất theo tài khoản, theo IP được nới cho route cần đăng nhập;
  - IP thật chỉ lấy từ CF-Connecting-IP, không tin X-Forwarded-For;
  - token trong license.json mã hoá bằng DPAPI (chỉ Windows).

Chạy: python -m unittest tests.test_session_security -v
"""

import base64
import json
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "server"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from cryptography.hazmat.primitives import serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: E402

import license_client  # noqa: E402
import license_db  # noqa: E402
import license_server  # noqa: E402
from google_fake import make_google, sign_in, sign_up  # noqa: E402
from license_client import LicenseClient, LicenseError  # noqa: E402
from license_db import LicenseDB, sha256  # noqa: E402

DEV_A = "a" * 32
DEV_B = "b" * 32
DAY = 86400


class ServerCase(unittest.TestCase):
    trust_proxy = False

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        tmp = Path(self.tmp.name)
        self.tmp_path = tmp
        self.key = Ed25519PrivateKey.generate()
        self.pub = base64.b64encode(self.key.public_key().public_bytes(
            serialization.Encoding.Raw, serialization.PublicFormat.Raw)).decode()
        self.db = LicenseDB(tmp / "licenses.db")
        self.app = license_server.App(self.db, self.key, payments_dir=tmp / "payments",
                                      payment_path=tmp / "payment.json", update_path=tmp / "update.json",
                                      google=make_google(tmp))
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), license_server.make_handler(
            self.app, license_server.RateLimiter(), trust_proxy=self.trust_proxy))
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.db.close()
        self.tmp.cleanup()

    def post(self, route, body, headers=None) -> int:
        req = urllib.request.Request(self.url + route, data=json.dumps(body).encode(), method="POST",
                                     headers={"Content-Type": "application/json", **(headers or {})})
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                return resp.status
        except urllib.error.HTTPError as exc:
            exc.read()
            return exc.code

    def client(self, device, name):
        return LicenseClient(server_url=self.url, public_key=self.pub,
                             store_path=self.tmp_path / f"store_{name}.json", device_id=device)


class SessionTest(ServerCase):
    def _session(self, token):
        return self.db._conn.execute("SELECT created_at, expires_at FROM sessions WHERE token_hash = ?",
                                     (sha256(token),)).fetchone()

    def test_new_session_idle_expiry(self):
        token = self.db.google_register("sub1", "a@x.com", "khach1")
        row = self._session(token)
        self.assertEqual(row["expires_at"] - row["created_at"], license_db.SESSION_IDLE_DAYS * DAY)

    def test_use_renews_up_to_cap(self):
        token = self.db.google_register("sub1", "a@x.com", "khach1")
        now = int(time.time())
        # đăng nhập 10 ngày trước, còn 1 ngày → dùng là gia hạn thêm 14 ngày kể từ giờ
        self.db._conn.execute("UPDATE sessions SET created_at = ?, expires_at = ?",
                              (now - 10 * DAY, now + DAY))
        self.db.user_for_token(token)
        self.assertAlmostEqual(self._session(token)["expires_at"], now + 14 * DAY, delta=5)
        # đăng nhập 29 ngày trước → không quá 30 ngày kể từ lúc đăng nhập
        self.db._conn.execute("UPDATE sessions SET created_at = ?, expires_at = ?",
                              (now - 29 * DAY, now + 60))
        self.db.user_for_token(token)
        self.assertAlmostEqual(self._session(token)["expires_at"], now + DAY, delta=5)
        # quá 30 ngày → hết hạn dù vẫn dùng
        self.db._conn.execute("UPDATE sessions SET created_at = ?, expires_at = ?", (now - 31 * DAY, now - DAY))
        with self.assertRaises(license_db.LicenseError):
            self.db.user_for_token(token)

    def test_renew_skips_when_lock_held(self):
        token = self.db.google_register("sub1", "a@x.com", "khach1")
        now = int(time.time())
        self.db._conn.execute("UPDATE sessions SET expires_at = ?", (now + DAY,))
        with self.db._lock:  # nơi gọi đang giữ khoá DB → không treo, chỉ bỏ qua gia hạn
            self.assertEqual(self.db.user_for_token(token)["username"], "khach1")
        self.assertEqual(self._session(token)["expires_at"], now + DAY)

    def test_old_60_day_sessions_clamped(self):
        token = self.db.google_register("sub1", "a@x.com", "khach1")
        now = int(time.time())
        self.db._conn.execute("UPDATE sessions SET created_at = ?, expires_at = ?",
                              (now - 5 * DAY, now + 55 * DAY))
        self.db.close()
        self.db = LicenseDB(self.tmp_path / "licenses.db")
        self.assertAlmostEqual(self._session(token)["expires_at"], now + 14 * DAY, delta=5)

    def test_logout_all(self):
        a = self.client(DEV_A, "a")
        b = self.client(DEV_B, "b")
        sign_up(a, self.url, "khach1")
        sign_in(b, self.url, "khach1")
        other = self.db.google_register("sub-other", "o@x.com", "khach2")
        self.assertEqual(a.logout_all(), 2)
        self.assertFalse(a.logged_in)
        with self.assertRaises(LicenseError) as ctx:
            b.refresh()  # máy kia: lần hỏi máy chủ kế tiếp bị đăng xuất
        self.assertEqual(ctx.exception.code, "not_logged_in")
        self.assertFalse(b.logged_in)
        self.assertEqual(self.db.user_for_token(other)["username"], "khach2")  # tài khoản khác không ảnh hưởng
        with self.assertRaises(LicenseError):
            a.logout_all()  # đã đăng xuất

    def test_logout_all_network_error_keeps_session(self):
        a = self.client(DEV_A, "a")
        sign_up(a, self.url, "khach1")
        a.server_url = "http://127.0.0.1:1"
        with self.assertRaises(LicenseError) as ctx:
            a.logout_all()
        self.assertEqual(ctx.exception.code, "network")
        self.assertTrue(a.logged_in)


class RateLimitTest(ServerCase):
    trust_proxy = True

    def setUp(self):
        super().setUp()
        self._saved = dict(license_server.RATE_LIMITS)
        license_server.RATE_LIMITS.update({"/api/community/liked": 2, "/api/activate": 2})

    def tearDown(self):
        license_server.RATE_LIMITS.clear()
        license_server.RATE_LIMITS.update(self._saved)
        super().tearDown()

    def test_account_routes(self):
        self.assertIn("/api/community/liked", license_server.ACCOUNT_ROUTES)
        self.assertIn("/api/market/me", license_server.ACCOUNT_ROUTES)
        for route in ("/api/activate", "/api/admin/login", "/api/auth/google", "/api/community/get", "/download"):
            self.assertNotIn(route, license_server.ACCOUNT_ROUTES)

    def test_per_account_limit_and_shared_ip(self):
        ip = {"CF-Connecting-IP": "203.0.113.7"}
        alice = self.db.google_register("s1", "a@x.com", "alice")
        bob = self.db.google_register("s2", "b@x.com", "bob")
        alice2 = self.db.google_login("s1")  # cùng tài khoản, phiên khác → vẫn chung giới hạn
        body = lambda tok: {"token": tok, "ids": []}  # noqa: E731
        self.assertEqual(self.post("/api/community/liked", body(alice), ip), 200)
        self.assertEqual(self.post("/api/community/liked", body(alice2), ip), 200)
        self.assertEqual(self.post("/api/community/liked", body(alice), ip), 429)
        # cùng IP, tài khoản khác: chưa chạm giới hạn IP (2 × SHARED_IP_FACTOR)
        self.assertEqual(self.post("/api/community/liked", body(bob), ip), 200)
        self.assertEqual(self.post("/api/community/liked", body(bob), ip), 200)
        self.assertEqual(self.post("/api/community/liked", body(bob), ip), 429)

    def test_shared_ip_cap(self):
        ip = {"CF-Connecting-IP": "203.0.113.8"}
        cap = 2 * license_server.SHARED_IP_FACTOR
        for i in range(cap):  # token sai: không có tài khoản → chỉ tính theo IP (đã nới)
            self.assertEqual(self.post("/api/community/liked", {"token": f"x{i}", "ids": []}, ip), 401)
        self.assertEqual(self.post("/api/community/liked", {"token": "y", "ids": []}, ip), 429)

    def test_x_forwarded_for_ignored(self):
        for i in range(2):
            self.post("/api/activate", {}, {"X-Forwarded-For": f"198.51.100.{i}"})
        # đổi X-Forwarded-For không lách được: vẫn tính chung IP kết nối
        self.assertEqual(self.post("/api/activate", {}, {"X-Forwarded-For": "198.51.100.99"}), 429)
        # CF-Connecting-IP (Cloudflare ghi) vẫn tách IP thật
        self.assertNotEqual(self.post("/api/activate", {}, {"CF-Connecting-IP": "203.0.113.9"}), 429)


@unittest.skipUnless(sys.platform == "win32", "DPAPI chỉ có trên Windows")
class DpapiStoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Path(self.tmp.name) / "license.json"

    def tearDown(self):
        self.tmp.cleanup()

    def make(self):
        return LicenseClient(server_url="https://example.invalid", public_key="", store_path=self.store,
                             device_id=DEV_A)

    def test_roundtrip_and_no_plaintext(self):
        enc = license_client.protect_token("tok-123")
        self.assertTrue(enc)
        self.assertEqual(license_client.unprotect_token(enc), "tok-123")
        c = self.make()
        c._token, c.username = "secret-token-xyz", "khach1"
        c._save()
        raw = self.store.read_text(encoding="utf-8")
        self.assertNotIn("secret-token-xyz", raw)
        data = json.loads(raw)
        self.assertNotIn("token", data)
        self.assertIn("token_dpapi", data)
        self.assertEqual(self.make().token, "secret-token-xyz")

    def test_plaintext_file_migrated(self):
        self.store.write_text(json.dumps({"server": "https://example.invalid", "username": "khach1",
                                          "token": "old-plain-token"}), encoding="utf-8")
        self.assertEqual(self.make().token, "old-plain-token")
        data = json.loads(self.store.read_text(encoding="utf-8"))
        self.assertNotIn("token", data)
        self.assertEqual(license_client.unprotect_token(data["token_dpapi"]), "old-plain-token")

    def test_foreign_blob_logged_out(self):
        self.store.write_text(json.dumps({"server": "https://example.invalid", "username": "khach1",
                                          "token_dpapi": base64.b64encode(b"not a dpapi blob").decode()}),
                              encoding="utf-8")
        c = self.make()
        self.assertFalse(c.logged_in)
        self.assertEqual(c.username, "khach1")


if __name__ == "__main__":
    unittest.main()

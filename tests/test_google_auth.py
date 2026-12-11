"""
Test đăng nhập bằng Google (server/google_auth.py + license_server + license_client), "Google" giả (google_fake).

Chạy: python -m unittest tests.test_google_auth -v
"""

import base64
import json
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlencode

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "server"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from cryptography.hazmat.primitives import serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: E402

import google_auth  # noqa: E402
import license_server  # noqa: E402
from google_fake import browser, google_round, location, make_google, sign_in, sign_up  # noqa: E402
from license_client import LicenseClient, LicenseError  # noqa: E402
from license_db import LicenseDB  # noqa: E402

DEV_A = "a" * 32
DEV_B = "b" * 32
VERIFIER = "v" * 50


class GoogleFlowTest(unittest.TestCase):
    configured = True

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        tmp = Path(self.tmp.name)
        key = Ed25519PrivateKey.generate()
        self.pub = base64.b64encode(key.public_key().public_bytes(
            serialization.Encoding.Raw, serialization.PublicFormat.Raw)).decode()
        self.db = LicenseDB(tmp / "licenses.db")
        self.google = make_google(tmp, self.configured)
        self.app = license_server.App(self.db, key, payments_dir=tmp / "payments", payment_path=tmp / "payment.json",
                                      google=self.google)
        handler = license_server.make_handler(self.app, license_server.RateLimiter(), trust_proxy=False)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.store = tmp

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.db.close()
        self.tmp.cleanup()

    def client(self, device=DEV_A, name="a"):
        return LicenseClient(server_url=self.url, public_key=self.pub, store_path=self.store / f"{name}.json",
                             device_id=device)

    def assertErr(self, code, fn, *args, **kw):
        with self.assertRaises(LicenseError) as ctx:
            fn(*args, **kw)
        self.assertEqual(ctx.exception.code, code)

    def web_ticket(self, who, verifier=VERIFIER):
        """Luồng web: start (challenge của verifier) → Google → /#/login?ticket=…"""
        start = self.url + "/auth/google/start?" + urlencode(
            {"client": "web", "challenge": google_auth.challenge_for(verifier)})
        back = google_round(self.url, start, who)
        self.assertTrue(back.startswith("/#/login?"), back)
        return parse_qs(back.split("?", 1)[1])

    def post(self, route, body):
        return self.app.handle(route, body)


class GoogleSignInTest(GoogleFlowTest):
    def test_new_account_then_sign_in_on_other_device(self):
        a = self.client()
        sign_up(a, self.url, "khach1")
        self.assertTrue(a.logged_in)
        self.assertEqual(a.username, "khach1")
        user = self.db.find_user("khach1")
        self.assertEqual((user["google_sub"], user["email"], user["pw_hash"]), ("g-khach1", "khach1@gmail.com", ""))

        b = self.client(DEV_B, "b")
        sign_in(b, self.url, "khach1")  # Google đã gắn → vào thẳng
        self.assertEqual(b.username, "khach1")
        self.assertTrue(self.client(DEV_B, "b").logged_in)  # phiên lưu lại

    def test_password_login_is_gone(self):
        for route in ("/api/login", "/api/register"):
            with self.assertRaises(license_server.LicenseError) as ctx:
                self.post(route, {"username": "x", "password": "matkhau1"})
            self.assertEqual((ctx.exception.code, ctx.exception.status), ("google_only", 410))

    def test_link_old_account_once(self):
        self.db.register("nguoicu", "matkhau1")  # tài khoản tạo trước khi chuyển sang Google
        a = self.client()
        link = a.google_sign_in(open_browser=browser(self.url, "cu"), timeout=10)
        self.assertEqual(link["email"], "cu@gmail.com")
        self.assertErr("bad_login", a.google_link, link["link"], "nguoicu", "saimatkhau")
        self.assertErr("bad_login", a.google_link, link["link"], "khongco", "matkhau1")
        a.google_link(link["link"], "NGUOICU", "matkhau1")
        self.assertEqual(a.username, "nguoicu")
        self.assertErr("link_expired", a.google_link, link["link"], "nguoicu", "matkhau1")  # mã gắn dùng 1 lần

        # Lần sau: Google vào thẳng tài khoản cũ
        b = self.client(DEV_B, "b")
        sign_in(b, self.url, "cu")
        self.assertEqual(b.username, "nguoicu")

        # Google khác không gắn được vào tài khoản đã gắn Google
        c = self.client(DEV_B, "c")
        other = c.google_sign_in(open_browser=browser(self.url, "khac"), timeout=10)
        self.assertErr("account_linked", c.google_link, other["link"], "nguoicu", "matkhau1")
        # Tài khoản tạo bằng Google không có mật khẩu để gắn
        sign_up(self.client(name="d"), self.url, "moi")
        self.assertErr("bad_login", c.google_link, other["link"], "moi", "")
        # Admin gỡ Google → gắn lại được
        self.assertTrue(self.db.google_unlink("nguoicu"))
        c.google_link(other["link"], "nguoicu", "matkhau1")
        self.assertEqual(self.db.find_user("nguoicu")["google_sub"], "g-khac")

    def test_register_checks(self):
        self.db.register("dacoroi", "matkhau1")
        a = self.client()
        link = a.google_sign_in(open_browser=browser(self.url, "dacoroi"), timeout=10)
        self.assertEqual(link["suggested"], "dacoroi1")  # tên trong email đã có người dùng → gợi ý tên khác
        self.assertErr("username_taken", a.google_register, link["link"], "DACOROI")
        self.assertErr("bad_username", a.google_register, link["link"], "a b")
        a.google_register(link["link"], link["suggested"])
        self.assertEqual(a.username, "dacoroi1")
        with self.assertRaises(license_server.LicenseError) as ctx:  # cùng Google tạo thêm tài khoản: không được
            self.db.google_register("g-dacoroi", "", "taikhoan2")
        self.assertEqual(ctx.exception.code, "google_linked")

    def test_disabled_account(self):
        sign_up(self.client(), self.url, "khach1")
        self.db.set_disabled("khach1", True)
        self.assertErr("account_disabled", sign_in, self.client(DEV_B, "b"), self.url, "khach1")

    def test_cancel_and_timeout_in_app(self):
        a = self.client()
        self.assertErr("cancelled", a.google_sign_in, open_browser=browser(self.url, error="access_denied"),
                       timeout=10)
        stop = threading.Event()
        stop.set()
        self.assertErr("cancelled", a.google_sign_in, open_browser=lambda _url: True, cancel=stop, timeout=10)
        self.assertErr("timeout", a.google_sign_in, open_browser=lambda _url: True, timeout=0.3)
        self.assertFalse(a.logged_in)

    def test_web_ticket_needs_verifier_and_works_once(self):
        sign_up(self.client(), self.url, "khach1")
        q = self.web_ticket("khach1")
        ticket = q["ticket"][0]
        with self.assertRaises(license_server.LicenseError) as ctx:  # vé lộ ra, người khác không có verifier
            self.post("/api/auth/google", {"ticket": ticket, "verifier": "x" * 50})
        self.assertEqual(ctx.exception.code, "bad_ticket")
        with self.assertRaises(license_server.LicenseError):  # vé đã bị huỷ sau lần thử sai
            self.post("/api/auth/google", {"ticket": ticket, "verifier": VERIFIER})

        ticket = self.web_ticket("khach1")["ticket"][0]
        r = self.post("/api/auth/google", {"ticket": ticket, "verifier": VERIFIER})
        self.assertEqual(r["username"], "khach1")
        self.assertTrue(self.db.user_for_token(r["token"]))
        with self.assertRaises(license_server.LicenseError) as ctx:  # dùng lại vé
            self.post("/api/auth/google", {"ticket": ticket, "verifier": VERIFIER})
        self.assertEqual(ctx.exception.code, "bad_ticket")

    def test_redirect_errors(self):
        start = self.url + "/auth/google/start?"
        self.assertEqual(google_round(self.url, start + "client=web&challenge=ngan"), "/#/login?error=bad_request")
        self.assertEqual(google_round(self.url, start + urlencode(
            {"client": "app", "port": "80", "challenge": google_auth.challenge_for(VERIFIER)})),
            "/#/login?error=bad_request")  # cổng app ngoài 1024–65535
        # state lạ / hết hạn
        self.assertEqual(location(self.url + "/auth/google/callback?state=khongco&code=x"), "/#/login?error=expired")
        # Google báo lỗi (người dùng bấm Huỷ)
        start_ok = start + urlencode({"client": "web", "challenge": google_auth.challenge_for(VERIFIER)})
        self.assertEqual(google_round(self.url, start_ok, error="access_denied"), "/#/login?error=cancelled")
        self.assertEqual(google_round(self.url, start_ok, error="server_error"), "/#/login?error=google_failed")

    def test_app_redirect_goes_to_loopback_only(self):
        start = self.url + "/auth/google/start?" + urlencode(
            {"client": "app", "port": 54321, "challenge": google_auth.challenge_for(VERIFIER)})
        back = google_round(self.url, start, "khach1")
        self.assertTrue(back.startswith("http://127.0.0.1:54321/callback?ticket="), back)

    def test_log_line_hides_ticket(self):
        import io
        from contextlib import redirect_stderr
        buf = io.StringIO()
        with redirect_stderr(buf):
            start = self.url + "/auth/google/start?" + urlencode(
                {"client": "web", "challenge": google_auth.challenge_for(VERIFIER)})
            google_round(self.url, start, "khach1")
        self.assertNotIn("code=khach1", buf.getvalue())
        self.assertNotIn("challenge=", buf.getvalue())


class NotConfiguredTest(GoogleFlowTest):
    configured = False

    def test_start_reports_not_configured(self):
        self.assertErr("not_configured", self.client().google_sign_in,
                       open_browser=browser(self.url, "khach1"), timeout=10)
        start = self.url + "/auth/google/start?" + urlencode(
            {"client": "web", "challenge": google_auth.challenge_for(VERIFIER)})
        self.assertEqual(google_round(self.url, start), "/#/login?error=not_configured")


class ClaimsTest(unittest.TestCase):
    CID = "cid.apps.googleusercontent.com"

    def claims(self, **kw):
        base = {"iss": "https://accounts.google.com", "aud": self.CID, "exp": 2_000_000_000, "sub": "1234567890",
                "email": "a@gmail.com", "email_verified": True}
        base.update(kw)
        return base

    def test_valid(self):
        self.assertEqual(google_auth.check_claims(self.claims(), self.CID, now=1_900_000_000),
                         {"sub": "1234567890", "email": "a@gmail.com", "picture": ""})
        who = google_auth.check_claims(self.claims(picture="https://lh3.googleusercontent.com/a/x=s96-c"),
                                       self.CID, now=1_900_000_000)
        self.assertEqual(who["picture"], "https://lh3.googleusercontent.com/a/x=s96-c")
        who = google_auth.check_claims(self.claims(picture="javascript:alert(1)"), self.CID, now=1_900_000_000)
        self.assertEqual(who["picture"], "")

    def test_unverified_email_dropped(self):
        who = google_auth.check_claims(self.claims(email_verified=False), self.CID, now=1_900_000_000)
        self.assertEqual(who["email"], "")

    def test_rejects(self):
        for bad in (self.claims(aud="khac"), self.claims(iss="https://evil.test"), self.claims(exp=1),
                    self.claims(sub=""), self.claims(sub="a b")):
            with self.assertRaises(google_auth.GoogleError):
                google_auth.check_claims(bad, self.CID, now=1_900_000_000)

    def test_config_validation(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "g.json"
            good = {"client_id": "x", "client_secret": "y", "redirect_uri": "https://sky.test/auth/google/callback"}
            path.write_text(json.dumps(good), encoding="utf-8")
            self.assertIsNotNone(google_auth.load_config(path))
            for uri in ("http://sky.test/auth/google/callback", "https://sky.test/khac"):
                path.write_text(json.dumps({**good, "redirect_uri": uri}), encoding="utf-8")
                self.assertIsNone(google_auth.load_config(path))

    def test_suggest_username(self):
        self.assertEqual(google_auth.suggest_username("nguyen.van+a@gmail.com"), "nguyen.vana")
        self.assertEqual(google_auth.suggest_username("ab@gmail.com"), "")


if __name__ == "__main__":
    unittest.main()

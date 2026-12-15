"""
Test trang quản trị trên web (server/web_admin.py): hai lớp xác thực, khoá khi nhập sai, phiên hết hạn,
các thao tác kiểm duyệt / duyệt nâng cấp, đăng hàng loạt không bị giới hạn, và qua HTTP thật.

Chạy: python -m unittest tests.test_web_admin -v
"""

import json
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "server"))

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: E402

import community  # noqa: E402
import license_server  # noqa: E402
import web_admin  # noqa: E402
from license_db import LicenseDB, LicenseError  # noqa: E402

KEYS = community.KEY_LAYOUT
DEV_A = "a" * 32
DEV_B = "b" * 32
IP = "203.0.113.5"
PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 200


def sheet(offset=0, n=12):
    return json.dumps({"events": [{"time": i * 0.25, "duration": 0.1, "key": KEYS[(i * 7 + offset) % 15]}
                                  for i in range(n)] + [{"time": 10 + offset * 0.01, "duration": 0.1, "key": "y"}]})


class Clock:
    def __init__(self):
        self.now = 1_800_000_000.0

    def __call__(self):
        return self.now


class WebAdminTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        tmp = Path(self.tmp.name)
        self.db = LicenseDB(tmp / "licenses.db")
        self.admins = tmp / "web_admins.json"
        self.audit = tmp / "admin_audit.log"
        self.app = license_server.App(self.db, Ed25519PrivateKey.generate(), payments_dir=tmp / "payments",
                                      payment_path=tmp / "payment.json", update_path=tmp / "update.json",
                                      admins_path=self.admins, audit_path=self.audit)
        self.clock = Clock()
        self.app.admin.clock = self.clock
        self.store = self.app.community.store
        self.boss = self.db.register("boss", "matkhau1")
        self.key = web_admin.add_admin(self.admins, self.db, "boss")

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    def call(self, route, body=None, ip=IP):
        return self.app.handle("/api/admin/" + route, body or {}, ip)

    def err(self, code, route, body=None, ip=IP):
        with self.assertRaises(LicenseError) as cm:
            self.call(route, body, ip)
        self.assertEqual(cm.exception.code, code)
        return cm.exception

    def login(self, token=None, key=None, ip=IP):
        r = self.call("login", {"token": token or self.boss, "key": key or self.key}, ip)
        return {"token": token or self.boss, "admin_token": r["admin_token"]}

    def audit_actions(self):
        return [json.loads(line)["action"] for line in self.audit.read_text(encoding="utf-8").splitlines()]

    # ------------------------------------------------------------ xác thực

    def test_disabled_when_no_admins(self):
        web_admin.remove_admin(self.admins, "boss")
        self.assertEqual(self.err("not_found", "login", {"token": self.boss, "key": self.key}).status, 404)

    def test_key_is_hashed_not_stored(self):
        raw = self.admins.read_text(encoding="utf-8")
        self.assertNotIn(self.key, raw)
        self.assertIn("scrypt$", raw)

    def test_needs_both_login_and_key(self):
        self.err("not_logged_in", "login", {"token": "", "key": self.key})
        self.err("admin_denied", "login", {"token": self.boss, "key": "sai"})
        other = self.db.register("khach", "matkhau1")
        self.err("admin_denied", "login", {"token": other, "key": self.key})  # mã đúng nhưng không phải admin
        s = self.login()
        self.assertIn("users", self.call("overview", s))

    def test_every_route_needs_admin_session(self):
        self.err("admin_session", "overview", {"token": self.boss})
        self.err("admin_session", "overview", {"token": self.boss, "admin_token": "giả"})
        s = self.login()
        other = self.db.register("khach", "matkhau1")
        self.err("admin_session", "overview", {"token": other, "admin_token": s["admin_token"]})
        # phiên bị huỷ khi dùng sai tài khoản → kể cả đúng chủ cũng phải nhập lại mã
        self.err("admin_session", "overview", s)

    def test_lockout_after_failed_keys(self):
        for _ in range(web_admin.MAX_FAILS):
            self.err("admin_denied", "login", {"token": self.boss, "key": "sai"})
        self.assertEqual(self.err("admin_locked", "login", {"token": self.boss, "key": self.key}).status, 429)
        self.clock.now += web_admin.LOCK_SECONDS + 1
        self.login()
        self.assertIn("login_fail", self.audit_actions())
        self.assertIn("login_locked", self.audit_actions())

    def test_session_expires_and_binds_ip(self):
        s = self.login()
        self.err("admin_session", "overview", s, ip="198.51.100.9")
        s = self.login()
        self.clock.now += web_admin.SESSION_IDLE - 5
        self.call("overview", s)
        self.clock.now += web_admin.SESSION_IDLE - 5   # vẫn dùng đều thì sống tới SESSION_MAX
        self.call("overview", s)
        self.clock.now += web_admin.SESSION_IDLE + 1
        self.err("admin_session", "overview", s)
        s = self.login()
        for _ in range(web_admin.SESSION_MAX // (web_admin.SESSION_IDLE - 60) + 1):
            self.clock.now += web_admin.SESSION_IDLE - 60
            try:
                self.call("overview", s)
            except LicenseError as exc:
                self.assertEqual(exc.code, "admin_session")
                break
        else:
            self.fail("phiên không hết hạn sau SESSION_MAX")

    def test_removed_admin_and_logout_kill_session(self):
        s = self.login()
        web_admin.remove_admin(self.admins, "boss")
        self.db.register("khac", "matkhau1")
        web_admin.add_admin(self.admins, self.db, "khac")   # còn admin khác → API vẫn bật
        self.err("admin_session", "overview", s)
        self.key = web_admin.add_admin(self.admins, self.db, "boss")
        s = self.login()
        self.call("logout", s)
        self.err("admin_session", "overview", s)
        self.db.logout(self.boss)  # đăng xuất tài khoản → phiên admin cũng hết
        self.err("not_logged_in", "login", {"token": self.boss, "key": self.key})

    def test_recreated_account_cannot_reuse_key(self):
        self.db.register("khac", "matkhau1")
        web_admin.add_admin(self.admins, self.db, "khac")
        self.db.delete_user("boss")
        token = self.db.register("BOSS", "matkhau2")   # cùng tên (không phân biệt hoa thường), id mới
        self.err("admin_denied", "login", {"token": token, "key": self.key})

    def test_rotating_key_invalidates_old(self):
        new = web_admin.add_admin(self.admins, self.db, "boss")
        self.err("admin_denied", "login", {"token": self.boss, "key": self.key})
        self.login(key=new)

    # ------------------------------------------------------------ thao tác

    def test_bulk_upload_ignores_daily_limit(self):
        s = self.login()
        n = community.MAX_UPLOADS_PER_DAY + 5
        for i in range(n):
            r = self.call("upload", {**s, "title": f"Bài {i}", "content": sheet(i), "category": "anime"})
            self.assertEqual(r["sheet"]["uploader"], "boss")
            self.assertEqual(r["sheet"]["category"], "anime")
        self.assertEqual(self.store.search(page=1)["total"], n)
        self.err("duplicate", "upload", {**s, "title": "Trùng", "content": sheet(0)})
        self.err("bad_sheet", "upload", {**s, "title": "Hỏng", "content": "abc"})
        # tài khoản thường vẫn bị giới hạn như cũ
        with self.assertRaises(LicenseError) as cm:
            for i in range(n):
                self.store.upload(self.db.user_for_token(self.boss)["id"], f"x{i}", "", "", sheet(100 + i))
        self.assertEqual(cm.exception.code, "upload_limit")

    def test_moderation(self):
        s = self.login()
        uploader = self.db.register("nguoidang", "matkhau1")
        uid = self.db.user_for_token(uploader)["id"]
        sid = self.store.upload(uid, "Bài bị báo", "", "", sheet(1))["id"]
        rep = self.db.register("nguoibao", "matkhau1")
        rid = self.db.user_for_token(rep)["id"]
        self.store.report(f"u:{rid}", rid, sid, "spam", "rác quá")
        listed = self.call("sheets", {**s, "reported": True})
        self.assertEqual([(r["id"], r["reports"]) for r in listed["items"]], [(sid, 1)])
        self.assertEqual(self.call("sheets", {**s, "q": "bai bi"})["total"], 1)
        self.assertEqual(self.call("sheets", {**s, "q": "khong co"})["total"], 0)
        reports = self.call("sheet-reports", {**s, "id": sid})["items"]
        self.assertEqual((reports[0]["user"], reports[0]["reason"], reports[0]["note"]), ("nguoibao", "spam", "rác quá"))
        self.call("sheet-status", {**s, "id": sid, "status": "hidden"})
        self.assertEqual(self.call("sheets", {**s, "status": "hidden"})["total"], 1)
        self.err("bad_request", "sheet-status", {**s, "id": sid, "status": "xoá"})
        self.err("bad_request", "sheet-status", {**s, "id": "1 OR 1=1", "status": "public"})
        self.call("sheet-status", {**s, "id": sid, "status": "public"})
        self.assertEqual(self.call("sheets", {**s, "reported": True})["total"], 0)  # duyệt hiện lại: xoá báo cáo

        c = self.store.add_comment(rid, sid, "bình luận rác")
        items = self.call("comments", {**s, "user": "nguoibao"})["items"]
        self.assertEqual([i["body"] for i in items], ["bình luận rác"])
        self.call("comment-delete", {**s, "id": c["id"]})
        self.assertEqual(self.call("comments", {**s, "sheet_id": sid})["items"], [])
        self.err("no_such_comment", "comment-delete", {**s, "id": c["id"]})

        q = self.store.add_request(rid, "Bài muốn có", "", "")
        self.assertEqual([r["title"] for r in self.call("requests", s)["items"]], ["Bài muốn có"])
        self.call("request-delete", {**s, "id": q["id"]})
        self.assertEqual(self.call("requests", s)["items"], [])

        self.call("sheet-delete", {**s, "id": sid})
        self.err("not_found", "sheet-delete", {**s, "id": sid})
        actions = self.audit_actions()
        for a in ("sheet_status", "comment_delete", "request_delete", "sheet_delete"):
            self.assertIn(a, actions)

    def test_overview(self):
        s = self.login()
        uid = self.db.user_for_token(self.boss)["id"]
        self.store.upload(uid, "Một", "", "", sheet(1))
        hidden = self.store.upload(uid, "Hai", "", "", sheet(2))["id"]
        self.store.admin_set_status(hidden, "hidden")
        o = self.call("overview", s)
        self.assertEqual((o["users"]["total"], o["sheets"]["public"], o["sheets"]["hidden"]), (1, 1, 1))
        self.assertEqual(o["pending"], {"devices": 0, "upgrades": 0, "bugs": 0})

    def test_upgrades_and_devices(self):
        s = self.login()
        khach = self.db.register("khach", "matkhau1")
        kid = self.db.user_for_token(khach)["id"]
        payments = Path(self.tmp.name) / "payments"
        payments.mkdir()
        (payments / "ck.png").write_bytes(PNG)
        self.db.submit_upgrade(kid, DEV_A, "ck.png", "đã chuyển")
        items = self.call("upgrades", s)["items"]
        self.assertEqual((items[0]["username"], items[0]["transfer_content"]), ("khach", "SKY khach"))
        img = self.call("upgrade-image", {**s, "id": items[0]["id"]})["image"]
        self.assertTrue(img.startswith("data:image/png;base64,"))
        self.err("upgrade_changed", "upgrade-approve", {**s, "username": "khach", "id": items[0]["id"] + 99})
        self.assertEqual(self.call("upgrade-approve", {**s, "username": "khach", "id": items[0]["id"]})["device"], DEV_A)
        self.assertTrue(self.db.is_licensed(kid, DEV_A))
        self.err("no_pending_upgrade", "upgrade-image", {**s, "id": items[0]["id"]})

        self.db.request_device(kid, DEV_B, "máy mới")
        dev = self.call("devices", s)["items"]
        self.assertEqual((dev[0]["username"], dev[0]["device_id"], dev[0]["old_device"]), ("khach", DEV_B, DEV_A))
        self.err("request_changed", "device-approve", {**s, "username": "khach", "device": DEV_A})
        self.call("device-approve", {**s, "username": "khach", "device": DEV_B})
        self.assertTrue(self.db.is_licensed(kid, DEV_B))
        self.assertIn("upgrade_approve", self.audit_actions())
        self.assertIn("device_approve", self.audit_actions())

    def test_upgrade_image_path_is_not_trusted(self):
        s = self.login()
        kid = self.db.user_for_token(self.db.register("khach", "matkhau1"))["id"]
        self.db.submit_upgrade(kid, DEV_A, "../licenses.db", "")
        uid = self.call("upgrades", s)["items"][0]["id"]
        self.err("not_found", "upgrade-image", {**s, "id": uid})


class WebAdminHttpTest(unittest.TestCase):
    """Qua máy chủ HTTP thật: IP lấy từ kết nối, body lớn cho đăng bài, giới hạn số lần nhập mã."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        tmp = Path(self.tmp.name)
        self.db = LicenseDB(tmp / "licenses.db")
        self.admins = tmp / "web_admins.json"
        self.app = license_server.App(self.db, Ed25519PrivateKey.generate(), payments_dir=tmp / "payments",
                                      payment_path=tmp / "payment.json", update_path=tmp / "update.json",
                                      admins_path=self.admins, audit_path=tmp / "admin_audit.log")
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), license_server.make_handler(
            self.app, license_server.RateLimiter(), trust_proxy=False))
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.token = self.db.register("boss", "matkhau1")
        self.key = web_admin.add_admin(self.admins, self.db, "boss")

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.db.close()
        self.tmp.cleanup()

    def post(self, route, body):
        req = urllib.request.Request(self.url + route, json.dumps(body).encode(),
                                     {"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req) as resp:
                return resp.status, json.loads(resp.read())
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read())

    def test_flow_over_http(self):
        status, data = self.post("/api/admin/login", {"token": self.token, "key": self.key})
        self.assertEqual(status, 200, data)
        s = {"token": self.token, "admin_token": data["admin_token"]}
        big = json.dumps({"events": [{"time": i * 0.05, "duration": 0.05, "key": KEYS[i % 15]} for i in range(9000)]})
        self.assertGreater(len(big), license_server.MAX_BODY)
        status, data = self.post("/api/admin/upload", {**s, "title": "Bài dài", "content": big})
        self.assertEqual(status, 200, data)
        status, data = self.post("/api/admin/overview", {**s})
        self.assertEqual((status, data["sheets"]["public"]), (200, 1))

    def test_login_rate_limited_per_ip(self):
        codes = [self.post("/api/admin/login", {"token": self.token, "key": "sai"})[0]
                 for _ in range(license_server.RATE_LIMITS["/api/admin/login"] + 1)]
        self.assertEqual(codes[-1], 429)


if __name__ == "__main__":
    unittest.main()

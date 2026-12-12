"""
Test luồng tài khoản + code mở khoá: máy chủ thật (cổng ngẫu nhiên, DB tạm) ↔ license_client.

Chạy: python -m unittest tests.test_license -v
"""

import base64
import json
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "server"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from cryptography.hazmat.primitives import serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: E402

import license_server  # noqa: E402
from google_fake import make_google, sign_in, sign_up  # noqa: E402
from license_client import LicenseClient, LicenseError  # noqa: E402
from license_db import LicenseDB  # noqa: E402
from test_market import sheet_json  # noqa: E402

DEV_A = "a" * 32
DEV_B = "b" * 32


class LicenseFlowTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        tmp = Path(self.tmp.name)
        self.key = Ed25519PrivateKey.generate()
        self.pub = base64.b64encode(self.key.public_key().public_bytes(
            serialization.Encoding.Raw, serialization.PublicFormat.Raw)).decode()
        self.db = LicenseDB(tmp / "licenses.db")
        self.payments_dir = tmp / "payments"
        self.payment_path = tmp / "payment.json"
        app = license_server.App(self.db, self.key, lease_days=3, payments_dir=self.payments_dir,
                                 payment_path=self.payment_path, google=make_google(tmp), free_tools=False)
        self.app = app
        handler = license_server.make_handler(app, license_server.RateLimiter(), trust_proxy=False)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.server_running = True
        self.store_dir = tmp

    def stop_server(self):
        if self.server_running:
            self.server.shutdown()
            self.server.server_close()
            self.server_running = False

    def tearDown(self):
        self.stop_server()
        self.db.close()
        self.tmp.cleanup()

    def client(self, device, name="a"):
        return LicenseClient(server_url=self.url, public_key=self.pub,
                             store_path=self.store_dir / f"store_{name}.json", device_id=device)

    def assertErr(self, code, fn, *args):
        with self.assertRaises(LicenseError) as ctx:
            fn(*args)
        self.assertEqual(ctx.exception.code, code)

    def test_full_flow(self):
        a = self.client(DEV_A, "a")
        sign_up(a, self.url, "khach1")
        self.assertTrue(a.logged_in)
        self.assertFalse(a.is_unlocked())
        self.assertErr("bad_code", a.activate, "SKY-AAAAA-AAAAA-AAAAA-AAAAA")

        code1 = self.db.issue("khach1")
        a.activate(code1.lower().replace("-", " "))  # gõ thường / cách = vẫn nhận
        self.assertTrue(a.is_unlocked())
        a.activate(code1)  # kích hoạt lại trên cùng máy: vẫn được
        self.assertTrue(a.is_unlocked())

        # Đăng nhập cùng tài khoản trên máy B: code đã gắn máy A
        b = self.client(DEV_B, "b")
        sign_in(b, self.url, "khach1")
        self.assertFalse(b.is_unlocked())
        self.assertErr("code_other_device", b.activate, code1)

        # Lưu trạng thái: mở lại app trên máy A vẫn mở khoá (không cần mạng)
        self.assertTrue(self.client(DEV_A, "a").is_unlocked())

        # Đổi thiết bị: chủ app cấp code mới → code cũ mất tác dụng
        code2 = self.db.issue("khach1", note="đổi máy")
        self.assertErr("code_revoked", b.activate, code1)
        b.activate(code2)
        self.assertTrue(b.is_unlocked())
        a.refresh()
        self.assertFalse(a.is_unlocked())
        self.assertErr("code_other_device", a.activate, code2)

        # Code của tài khoản khác
        c = self.client(DEV_A, "c")
        sign_up(c, self.url, "khach2")
        self.assertErr("code_other_account", c.activate, code2)

    def test_creator_flag(self):
        """Bán sheet chỉ dành cho creator đã xác minh (creator.status của /api/market/me), nhớ được khi offline."""
        a = self.client(DEV_A, "a")
        sign_up(a, self.url, "khach1")
        self.assertTrue(a.logged_in)
        self.assertFalse(a.creator)
        self.assertFalse(a.can_sell)

        body = {"token": a.token}
        sheet = self.app.handle("/api/community/upload", {**body, "title": "Mẫu", "content": sheet_json()})["sheet"]
        self.app.handle("/api/market/apply", {**body, "display_name": "Nhà chép", "samples": [sheet["id"]],
                                              "bio": "Mình chép sheet Sky từ 2022, chuyên nhạc game.",
                                              "links": ["https://youtube.com/@khach1"]})
        a.refresh()
        self.assertFalse(a.can_sell)  # hồ sơ đang chờ duyệt
        self.app.market.store.decide_creator("khach1", "approved")
        a.refresh()
        self.assertTrue(a.can_sell)

        # Mở lại app khi máy chủ tắt: vẫn nhớ là creator
        self.stop_server()
        self.assertErr("network", a.refresh)
        self.assertTrue(self.client(DEV_A, "a").can_sell)

        # Đăng xuất → mất quyền bán
        a.logout()
        self.assertFalse(a.can_sell)
        self.assertFalse(self.client(DEV_A, "a").can_sell)

    def test_creator_revoked(self):
        a = self.client(DEV_A, "a")
        sign_up(a, self.url, "khach1")
        body = {"token": a.token}
        sheet = self.app.handle("/api/community/upload", {**body, "title": "Mẫu", "content": sheet_json()})["sheet"]
        self.app.handle("/api/market/apply", {**body, "display_name": "Nhà chép", "samples": [sheet["id"]],
                                              "bio": "Mình chép sheet Sky từ 2022, chuyên nhạc game.",
                                              "links": ["https://youtube.com/@khach1"]})
        self.app.market.store.decide_creator("khach1", "approved")
        self.assertTrue(a.check_creator())
        self.app.market.store.decide_creator("khach1", "revoked")
        a.refresh()
        self.assertFalse(a.can_sell)

    def test_password_routes_disabled(self):
        a = self.client(DEV_A)
        self.assertErr("google_only", a._post, "/api/login", {"username": "khach1", "password": "matkhau1"})
        self.assertErr("google_only", a._post, "/api/register", {"username": "khach1", "password": "matkhau1"})

    def test_offline_and_tampering(self):
        a = self.client(DEV_A, "a")
        sign_up(a, self.url, "khach1")
        a.activate(self.db.issue("khach1"))
        self.assertTrue(a.is_unlocked())

        # Máy chủ tắt: vẫn mở khoá nhờ phiếu ký còn hạn
        self.stop_server()
        self.assertErr("network", a.refresh)
        self.assertTrue(a.is_unlocked())

        store = self.store_dir / "store_a.json"
        data = json.loads(store.read_text(encoding="utf-8"))

        # Chép phiếu sang máy khác → không dùng được
        b_store = self.store_dir / "store_b.json"
        b_store.write_text(json.dumps(data), encoding="utf-8")
        self.assertFalse(self.client(DEV_B, "b").is_unlocked())

        # Sửa phiếu (gia hạn) → sai chữ ký
        payload = json.loads(base64.b64decode(data["lease"]["payload"]))
        payload["exp"] += 10 ** 8
        data["lease"]["payload"] = base64.b64encode(json.dumps(payload).encode()).decode()
        store.write_text(json.dumps(data), encoding="utf-8")
        self.assertFalse(self.client(DEV_A, "a").is_unlocked())

        # Phiếu ký bằng khoá khác → không nhận
        other = LicenseClient(server_url=self.url, public_key=base64.b64encode(b"\0" * 32).decode(),
                              store_path=self.store_dir / "x.json", device_id=DEV_A)
        self.assertFalse(other.is_unlocked())

    def test_disabled_account_logs_out(self):
        a = self.client(DEV_A)
        sign_up(a, self.url, "khach1")
        a.activate(self.db.issue("khach1"))
        self.db.set_disabled("khach1", True)
        self.assertErr("not_logged_in", a.refresh)
        self.assertFalse(a.logged_in)
        self.assertFalse(a.is_unlocked())

    def test_device_request_flow(self):
        a = self.client(DEV_A, "a")
        sign_up(a, self.url, "khach1")
        # Chưa từng kích hoạt code → không được xin cấp lại
        self.assertErr("no_code_yet", a.request_device, "")
        a.activate(self.db.issue("khach1"))
        self.assertErr("already_unlocked", a.request_device, "")

        # Máy B (máy mới) xin cấp lại
        b = self.client(DEV_B, "b")
        sign_in(b, self.url, "khach1")
        b.request_device("đổi laptop")
        self.assertTrue(b.request_pending)
        self.assertFalse(b.is_unlocked())
        b.request_device("gửi lại")  # gửi lại không tạo thêm yêu cầu
        rows = self.db.pending_requests()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["note"], "gửi lại")
        self.assertEqual(rows[0]["old_device"], DEV_A)

        # Từ chối → app thấy bị từ chối, gửi lại được
        self.db.reject_request("khach1")
        b.refresh()
        self.assertEqual(b.request["status"], "rejected")
        b.request_device("")
        self.assertTrue(b.request_pending)

        # Duyệt → máy B mở khoá không cần nhập code, máy A mất quyền
        self.assertEqual(self.db.approve_request("khach1"), DEV_B)
        b.refresh()
        self.assertTrue(b.is_unlocked())
        self.assertIsNone(b.request)
        a.refresh()
        self.assertFalse(a.is_unlocked())
        self.assertIsNone(a.request)  # máy A không có yêu cầu nào
        self.assertEqual(self.db.pending_requests(), [])
        with self.assertRaises(Exception):
            self.db.approve_request("khach1")  # không còn yêu cầu chờ

    def make_image(self, name="ck.png", size=(900, 1600), color=(30, 160, 90)):
        from PIL import Image
        path = self.store_dir / name
        Image.new("RGB", size, color).save(path)
        return path

    def test_upgrade_flow(self):
        a = self.client(DEV_A, "a")
        sign_up(a, self.url, "khach1")
        self.assertIsNone(a.payment)  # chưa có payment.json
        self.payment_path.write_text(json.dumps({"bank": "VCB", "account_number": "0123456789",
                                                 "account_name": "NGUYEN VAN A", "amount": 50000}),
                                     encoding="utf-8")
        a.refresh()
        self.assertEqual(a.payment["account_number"], "0123456789")
        self.assertEqual(a.payment["amount"], 50000)
        self.assertRegex(a.payment["content"], r"^SKY[A-Z2-9]{8}$")  # mã đơn riêng của tài khoản + máy
        self.assertFalse(a.payment["auto"])  # chưa có sepay_api_key
        self.assertEqual(a.payment["qr"], "")  # chưa có bank_bin

        # File không phải ảnh → bad_image, không gửi gì lên
        junk = self.store_dir / "junk.png"
        junk.write_bytes(b"not an image")
        self.assertErr("bad_image", a.submit_upgrade, junk)
        self.assertEqual(self.db.pending_upgrades(), [])

        a.submit_upgrade(self.make_image(size=(4000, 3000)), )
        self.assertTrue(a.upgrade_pending)
        self.assertTrue(a.waiting_approval)
        self.assertFalse(a.is_unlocked())
        rows = self.db.pending_upgrades()
        self.assertEqual(len(rows), 1)
        first_id, first_img = rows[0]["id"], rows[0]["image"]
        saved = (self.payments_dir / first_img).read_bytes()
        self.assertTrue(saved.startswith(b"\xff\xd8\xff"))  # app nén lại thành JPEG

        # Gửi lại ảnh khác: thay yêu cầu cũ, xoá ảnh cũ chưa duyệt
        a.submit_upgrade(self.make_image("ck2.png", color=(200, 30, 30)))
        rows = self.db.pending_upgrades()
        self.assertEqual(len(rows), 1)
        self.assertNotEqual(rows[0]["id"], first_id)
        self.assertFalse((self.payments_dir / first_img).exists())

        # Admin duyệt theo id đã xem nhưng khách vừa gửi lại → không đổi gì
        with self.assertRaises(Exception) as ctx:
            self.db.approve_upgrade("khach1", upgrade_id=first_id)
        self.assertEqual(ctx.exception.code, "upgrade_changed")

        # Từ chối kèm lý do → app hiện lý do, gửi lại được
        self.db.reject_upgrade("khach1", "chưa nhận được tiền", upgrade_id=rows[0]["id"])
        a.refresh()
        self.assertEqual(a.upgrade["status"], "rejected")
        self.assertEqual(a.upgrade["reason"], "chưa nhận được tiền")
        a.submit_upgrade(self.make_image("ck3.png"))
        self.assertTrue(a.upgrade_pending)

        # Duyệt → máy A mở khoá vĩnh viễn, không cần code
        self.assertEqual(self.db.approve_upgrade("khach1", "50k 20/11"), DEV_A)
        a.refresh()
        self.assertTrue(a.is_unlocked())
        self.assertIsNone(a.upgrade)
        self.assertIsNone(a.payment)
        self.assertErr("already_unlocked", a.submit_upgrade, self.make_image("ck4.png"))

        # Máy B cùng tài khoản: không phải trả lại — dùng "xin cấp lại cho máy này"
        b = self.client(DEV_B, "b")
        sign_in(b, self.url, "khach1")
        self.assertFalse(b.is_unlocked())
        self.assertTrue(b.purchased)      # đã mua ở máy A → không mời trả tiền lần nữa
        self.assertIsNone(b.payment)
        self.assertErr("already_upgraded", b.submit_upgrade, self.make_image("ck5.png"))
        b.request_device("máy mới")
        self.db.approve_request("khach1")
        b.refresh()
        self.assertTrue(b.is_unlocked())
        self.assertFalse(b.purchased)

    def test_upgrade_rejects_bad_payload(self):
        a = self.client(DEV_A, "a")
        sign_up(a, self.url, "khach1")
        token = a._token
        for image, code in (("@@@", "bad_image"),
                            (base64.b64encode(b"GIF89a" + b"\0" * 200).decode(), "bad_image"),
                            ("", "bad_image")):
            self.assertErr(code, a._post, "/api/upgrade", {"token": token, "device_id": DEV_A, "image": image})
        # Quá giới hạn ảnh của máy chủ
        big = base64.b64encode(b"\xff\xd8\xff" + b"\0" * (license_server.MAX_IMAGE + 10)).decode()
        self.assertErr("image_too_large", a._post, "/api/upgrade",
                       {"token": token, "device_id": DEV_A, "image": big})
        self.assertEqual(self.db.pending_upgrades(), [])
        self.assertFalse(self.payments_dir.exists() and any(self.payments_dir.iterdir()))

    def test_insecure_url_refused(self):
        a = LicenseClient(server_url="http://example.com", public_key=self.pub,
                          store_path=self.store_dir / "y.json", device_id=DEV_A)
        self.assertErr("insecure_url", lambda: a.google_sign_in(open_browser=lambda _url: True, timeout=1))


if __name__ == "__main__":
    unittest.main()

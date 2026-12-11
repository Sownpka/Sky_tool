"""
Test phía app của sheet trả phí: máy chủ thật (cổng ngẫu nhiên, DB tạm, server/market.py) ↔ community_client
(search price=paid, buy / claim / cancel / order / confirm, full_detail, download(paid=True)).

Chạy: python -m unittest tests.test_market_client -v
"""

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

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: E402

import community  # noqa: E402
import license_server  # noqa: E402
from community_client import OWNED, CommunityClient, CommunityError  # noqa: E402
from license_db import LicenseDB  # noqa: E402

KEYS = community.KEY_LAYOUT


def sheet_json(n=200, step=0.25, offset=0):
    """Sheet dài 50 giây — dài hơn phần nghe thử 20 giây của sheet bán."""
    return json.dumps({"events": [{"time": i * step, "duration": 0.1, "key": KEYS[(i * 7 + offset) % 15]}
                                  for i in range(n)]})


class FakeLicense:
    def __init__(self, url, token="", username=""):
        self.server_url, self.token, self.username = url, token, username
        self.device_id = "d" * 32

    def session_expired(self):
        self.token = ""


class MarketClientTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        tmp = Path(self.tmp.name)
        payment = tmp / "payment.json"
        payment.write_text(json.dumps({"bank": "MB", "account_number": "0123456789", "account_name": "SKY",
                                       "amount": 50000, "bank_bin": "970422"}), encoding="utf-8")
        self.db = LicenseDB(tmp / "licenses.db")
        self.app = license_server.App(self.db, Ed25519PrivateKey.generate(), payments_dir=tmp / "payments",
                                      payment_path=payment, update_path=tmp / "update.json")
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), license_server.make_handler(
            self.app, license_server.RateLimiter(), trust_proxy=False))
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.market = self.app.market.store
        self.sheets = tmp / "sheets"
        self.tok = {name: self.db.register(name, "matkhau1") for name in ("creator", "buyer")}
        # creator đã duyệt + 1 sheet miễn phí (mẫu) + 1 sheet bán 20.000 đ
        call = lambda route, **body: self.app.handle(route, {"token": self.tok["creator"], **body}, "127.0.0.1")  # noqa: E731
        sample = call("/api/community/upload", title="Bài miễn phí", content=sheet_json(offset=3))["sheet"]
        call("/api/market/apply", display_name="Nhà chép", bio="Mình chép sheet Sky từ 2022, chuyên nhạc game.",
             links=["https://youtube.com/@creator"], samples=[sample["id"]])
        self.market.decide_creator("creator", "approved")
        self.free = sample
        self.paid = call("/api/community/upload", title="Bài bán", content=sheet_json(), price=20000, preview=True)["sheet"]

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.db.close()
        self.tmp.cleanup()

    def client(self, user=""):
        return CommunityClient(FakeLicense(self.url, self.tok.get(user, ""), user))

    def test_price_filter(self):
        c = self.client()
        paid = c.search(price="paid")["items"]
        free = c.search(price="free")["items"]
        self.assertEqual([s["id"] for s in paid], [self.paid["id"]])
        self.assertEqual(paid[0]["price"], 20000)
        self.assertTrue(paid[0]["verified"])
        self.assertEqual([s["id"] for s in free], [self.free["id"]])
        self.assertEqual(len(c.search()["items"]), 2)

    def test_preview_only_until_bought(self):
        c = self.client("buyer")
        detail = c.detail(self.paid["id"])
        self.assertTrue(detail.get("preview"))
        self.assertLess(max(e[0] for e in detail["events"]), 15.0)
        with self.assertRaises(CommunityError) as cm:
            c.download(self.paid["id"], self.sheets)
        self.assertEqual(cm.exception.code, "payment_required")
        with self.assertRaises(CommunityError) as cm:
            c.download(self.paid["id"], self.sheets, paid=True)
        self.assertEqual(cm.exception.code, "payment_required")
        with self.assertRaises(CommunityError) as cm:
            c.full_detail(self.paid["id"])
        self.assertEqual(cm.exception.code, "payment_required")
        self.assertEqual(c.sheet_orders(), {})

    def test_buy_needs_login(self):
        c = self.client()
        with self.assertRaises(CommunityError) as cm:
            c.buy(self.paid["id"])
        self.assertEqual(cm.exception.code, "not_logged_in")
        self.assertEqual(c.sheet_orders(), {})  # chưa đăng nhập → rỗng, không gọi máy chủ

    def test_buy_claim_pay_download_confirm(self):
        c = self.client("buyer")
        order = c.buy(self.paid["id"])
        self.assertEqual(order["status"], "pending")
        self.assertEqual(order["amount"], 20000)
        pay = order["payment"]
        self.assertTrue(pay["content"].startswith("SKM"))
        self.assertEqual(pay["amount"], 20000)
        self.assertTrue(pay["qr"])
        self.assertEqual(c.buy(self.paid["id"])["id"], order["id"])  # bấm Mua lại → dùng lại đơn đang chờ
        self.assertIsNotNone(c.claim(order["id"])["claimed_at"])
        self.assertEqual(c.sheet_orders()[self.paid["id"]]["status"], "pending")

        self.market.admin_mark_paid(order["id"])  # chủ app xác nhận đã nhận tiền
        polled = c.order(order["id"])
        self.assertIn(polled["status"], OWNED)
        self.assertIsNone(polled["payment"])
        self.assertEqual(c.sheet_orders()[self.paid["id"]]["status"], "held")
        with self.assertRaises(CommunityError) as cm:
            c.buy(self.paid["id"])
        self.assertEqual(cm.exception.code, "already_bought")

        full = c.full_detail(self.paid["id"])
        self.assertEqual(len(full["events"]), 200)
        path = c.download(self.paid["id"], self.sheets, paid=True)
        data = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(data["source_community"], self.paid["id"])
        self.assertEqual(len(data["events"]), 200)
        self.assertEqual(c.download(self.paid["id"], self.sheets, paid=True), path)  # tải lại → ghi đè file cũ

        self.assertEqual(c.confirm(order["id"])["status"], "released")
        self.assertEqual(c.sheet_orders()[self.paid["id"]]["status"], "released")

    def test_cancel_pending_order(self):
        c = self.client("buyer")
        order = c.buy(self.paid["id"])
        self.assertEqual(c.cancel(order["id"])["status"], "cancelled")
        self.assertEqual(c.sheet_orders(), {})  # đơn huỷ không còn trong danh sách
        self.assertNotEqual(c.buy(self.paid["id"])["id"], order["id"])

    def test_owner_downloads_own_paid_sheet(self):
        c = self.client("creator")
        self.assertEqual(len(c.full_detail(self.paid["id"])["events"]), 200)
        self.assertTrue(c.download(self.paid["id"], self.sheets, paid=True).exists())
        with self.assertRaises(CommunityError) as cm:
            c.buy(self.paid["id"])
        self.assertEqual(cm.exception.code, "own_sheet")

    def test_orders_url(self):
        self.assertTrue(self.client().orders_url.endswith("/#/orders"))


if __name__ == "__main__":
    unittest.main()

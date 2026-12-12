"""
Test thanh toán tự động (server/payments.py + license_db + webhook SePay) ↔ license_client.

Máy chủ thật (cổng ngẫu nhiên, DB tạm); webhook gọi bằng urllib như SePay gọi.
Chạy: python -m unittest tests.test_payments -v
"""

import base64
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
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "server"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from cryptography.hazmat.primitives import serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: E402

import license_server  # noqa: E402
from google_fake import make_google, sign_in, sign_up  # noqa: E402
import payments  # noqa: E402
from license_client import LicenseClient  # noqa: E402
from license_db import LicenseDB, LicenseError, find_order_codes  # noqa: E402

DEV_A = "a" * 32
DEV_B = "b" * 32
KEY = "khoa-bi-mat-webhook"
ACCOUNT = "0123456789"


class PureFunctionsTest(unittest.TestCase):
    def test_crc16_check_value(self):
        self.assertEqual(payments.crc16_ccitt(b"123456789"), 0x29B1)  # giá trị kiểm chuẩn CRC-16/CCITT-FALSE

    def test_vietqr_payload_fields(self):
        qr = payments.vietqr_payload("970422", "0123-456 789", 50000, "SKYAB2C3D4E")
        self.assertTrue(qr.startswith("000201010212"))
        self.assertIn("0010A000000727", qr)
        self.assertIn("0006970422" + "0110" + "0123456789", qr)
        self.assertIn("0208QRIBFTTA", qr)
        self.assertIn("5303704" + "540550000" + "5802VN", qr)
        self.assertIn("62150811SKYAB2C3D4E", qr)
        body, crc = qr[:-4], qr[-4:]
        self.assertTrue(body.endswith("6304"))
        self.assertEqual(crc, f"{payments.crc16_ccitt(body.encode()):04X}")

    def test_vietqr_static_without_amount(self):
        """Ủng hộ: QR tĩnh (01 = 11), không có trường số tiền 54 → người chuyển tự nhập."""
        qr = payments.vietqr_payload("970422", "0123456789", 0, payments.DONATE_CONTENT)
        self.assertTrue(qr.startswith("000201010211"))
        self.assertNotIn("5303704" + "54", qr)
        self.assertIn("5303704" + "5802VN", qr)
        self.assertIn("0809UNGHO SKY", qr)
        self.assertEqual(qr[-4:], f"{payments.crc16_ccitt(qr[:-4].encode()):04X}")

    def test_donation_detection_and_info(self):
        for content in ("UNGHO SKY", "MBVCB.123.UNGHO SKY.CT tu NGUYEN VAN B", "ung ho sky", "IBFT UNG-HO-SKY"):
            self.assertTrue(payments.is_donation(content), content)
        self.assertFalse(payments.is_donation("chuyen tien"))
        self.assertIsNone(payments.donate_info(None))
        self.assertIsNone(payments.donate_info({"bank": "MB"}))  # chưa có số tài khoản
        info = payments.donate_info({"bank": "MB", "bank_bin": "970422", "account_number": ACCOUNT,
                                     "account_name": "NGUYEN VAN A", "sepay_api_key": KEY, "amount": 50000,
                                     "donate_message": "Cảm ơn bạn!",
                                     "donate_links": [{"name": "Ko-fi", "url": "https://ko-fi.com/x"},
                                                      {"name": "Lạ", "url": "javascript:alert(1)"},
                                                      {"name": "", "url": "https://a.b"}, "rác"]})
        self.assertEqual(info["content"], "UNGHO SKY")
        self.assertTrue(info["qr"].startswith("000201010211"))
        self.assertEqual(info["links"], [{"name": "Ko-fi", "url": "https://ko-fi.com/x"}])
        self.assertEqual(info["message"], "Cảm ơn bạn!")
        self.assertNotIn("sepay_api_key", info)   # không lộ khoá webhook
        self.assertNotIn("amount", info)
        self.assertEqual(payments.donate_info({"account_number": ACCOUNT})["qr"], "")  # thiếu BIN → không QR

    def test_bank_bin_and_price(self):
        self.assertEqual(payments.bank_bin({"bank_bin": "970 422"}), "970422")
        self.assertEqual(payments.bank_bin({"bank_bin": "MB"}), "")
        self.assertEqual(payments.price({"amount": "70000"}), 70000)
        self.assertEqual(payments.price({"amount": "abc"}), payments.DEFAULT_AMOUNT)
        self.assertEqual(payments.price(None), payments.DEFAULT_AMOUNT)

    def test_check_auth(self):
        self.assertTrue(payments.check_sepay_auth("Apikey " + KEY, KEY))
        self.assertTrue(payments.check_sepay_auth("apikey  " + KEY + " ", KEY))
        self.assertFalse(payments.check_sepay_auth("Bearer " + KEY, KEY))
        self.assertFalse(payments.check_sepay_auth("Apikey sai", KEY))
        self.assertFalse(payments.check_sepay_auth(None, KEY))
        self.assertFalse(payments.check_sepay_auth("Apikey ", ""))

    def test_find_order_codes_tolerates_bank_formatting(self):
        for content in ("SKYAB2C3D4E", "MBVCB.123456.SKYAB2C3D4E.CT tu 0123 NGUYEN VAN A",
                        "sky ab2c-3d4e chuyen tien", "IBFT SKY AB2C3D4E"):
            self.assertIn("AB2C3D4E", find_order_codes(content), content)
        self.assertEqual(find_order_codes("chuyen tien"), [])
        self.assertEqual(find_order_codes("SKYAB12"), [])  # thiếu ký tự

    def test_parse_sepay(self):
        tx = payments.parse_sepay({"id": 92704, "transferAmount": "50000", "transferType": "in",
                                   "content": "SKYAB2C3D4E", "code": None, "referenceCode": "FT123",
                                   "accountNumber": "0123456789"})
        self.assertEqual(tx["id"], "92704")
        self.assertEqual(tx["amount"], 50000)
        self.assertEqual(tx["direction"], "in")
        self.assertEqual(tx["content"], "SKYAB2C3D4E")
        self.assertEqual(payments.parse_sepay({"id": 0, "transferAmount": 1})["id"], "0")  # «Gửi thử»
        self.assertIsNone(payments.parse_sepay({"id": -1, "transferAmount": 1}))
        self.assertIsNone(payments.parse_sepay({"id": "x", "transferAmount": 1}))
        self.assertIsNone(payments.parse_sepay({"transferAmount": 1}))

    def test_same_account(self):
        self.assertTrue(payments.same_account("0123 456 789", "0123456789"))
        self.assertTrue(payments.same_account("0123456789", ""))
        self.assertFalse(payments.same_account("0123456789", "999"))


class AutoPaymentFlowTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        tmp = Path(self.tmp.name)
        self.key = Ed25519PrivateKey.generate()
        self.pub = base64.b64encode(self.key.public_key().public_bytes(
            serialization.Encoding.Raw, serialization.PublicFormat.Raw)).decode()
        self.db = LicenseDB(tmp / "licenses.db")
        self.payment_path = tmp / "payment.json"
        self.write_config()
        app = license_server.App(self.db, self.key, lease_days=3, payments_dir=tmp / "payments",
                                 payment_path=self.payment_path, google=make_google(tmp), free_tools=False)
        handler = license_server.make_handler(app, license_server.RateLimiter(), trust_proxy=False)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.store_dir = tmp
        self.tx = 1000

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.db.close()
        self.tmp.cleanup()

    def write_config(self, **extra):
        cfg = {"bank": "MB", "bank_bin": "970422", "account_number": ACCOUNT, "account_name": "NGUYEN VAN A",
               "amount": 50000, "sepay_api_key": KEY, **extra}
        self.payment_path.write_text(json.dumps(cfg), encoding="utf-8")

    def client(self, device, name):
        return LicenseClient(server_url=self.url, public_key=self.pub,
                             store_path=self.store_dir / f"store_{name}.json", device_id=device)

    def hook(self, content, amount=50000, key=KEY, tx_id=None, direction="in", account=ACCOUNT):
        """Gọi webhook như SePay. Trả (mã HTTP, JSON)."""
        if tx_id is None:
            self.tx += 1
            tx_id = self.tx
        body = {"id": tx_id, "gateway": "MBBank", "transactionDate": "2026-11-24 10:00:00",
                "accountNumber": account, "code": None, "content": content, "transferType": direction,
                "transferAmount": amount, "accumulated": 0, "subAccount": None, "referenceCode": "FT" + str(tx_id),
                "description": "BankAPINotify " + content}
        req = urllib.request.Request(self.url + "/api/pay/sepay", data=json.dumps(body).encode(), method="POST",
                                     headers={"Content-Type": "application/json", "Authorization": f"Apikey {key}"})
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                return resp.status, json.loads(resp.read())
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read() or b"{}")

    def results(self):
        return [r["result"] for r in self.db.payment_transactions(unresolved_only=False)][::-1]

    def test_paid_unlocks_device(self):
        a = self.client(DEV_A, "a")
        sign_up(a, self.url, "khach1")
        self.assertTrue(a.payment_auto)
        content = a.payment["content"]
        self.assertRegex(content, r"^SKY[A-Z2-9]{8}$")
        self.assertIn(content, a.payment["qr"])
        a.refresh()
        self.assertEqual(a.payment["content"], content)  # mã đơn giữ nguyên giữa các lần hỏi

        status, data = self.hook(f"MBVCB.88.{content}.CT tu NGUYEN VAN B")
        self.assertEqual(status, 200)
        self.assertEqual(data, {"ok": True, "success": True, "result": "paid"})
        a.refresh()
        self.assertTrue(a.is_unlocked())
        self.assertIsNone(a.payment)

        # SePay gửi lại cùng giao dịch → không ghi / mở khoá thêm
        status, data = self.hook(content, tx_id=self.tx)
        self.assertEqual((status, data["result"]), (200, "duplicate"))
        # Trả lần 2 (giao dịch khác, cùng mã) → ghi lại để hoàn tiền
        self.assertEqual(self.hook(content)[1]["result"], "already")
        self.assertEqual(self.results(), ["paid", "already"])
        self.assertEqual([r["result"] for r in self.db.payment_transactions()], ["already"])

        # Máy B cùng tài khoản: không hiện QR, chỉ xin cấp lại
        b = self.client(DEV_B, "b")
        sign_in(b, self.url, "khach1")
        self.assertTrue(b.purchased)
        self.assertIsNone(b.payment)

    def test_order_is_per_device(self):
        a, b = self.client(DEV_A, "a"), self.client(DEV_B, "b")
        sign_up(a, self.url, "khach1")
        sign_in(b, self.url, "khach1")
        self.assertNotEqual(a.payment["content"], b.payment["content"])
        self.hook(b.payment["content"])
        a.refresh()
        b.refresh()
        self.assertTrue(b.is_unlocked())  # mở khoá đúng máy đã trả
        self.assertFalse(a.is_unlocked())
        self.assertTrue(a.purchased)

    def test_bad_key_wrong_direction_other_account(self):
        a = self.client(DEV_A, "a")
        sign_up(a, self.url, "khach1")
        content = a.payment["content"]
        status, data = self.hook(content, key="sai")
        self.assertEqual((status, data["error"]), (401, "unauthorized"))
        self.assertEqual(self.hook(content, direction="out")[1]["result"], "ignored")
        self.assertEqual(self.hook(content, account="999888")[1]["result"], "ignored")
        self.assertEqual(self.hook(content, tx_id=0), (200, {"ok": True, "success": True, "result": "test"}))
        self.assertEqual(self.results(), [])
        a.refresh()
        self.assertFalse(a.is_unlocked())

    def test_disabled_without_key(self):
        self.write_config(sepay_api_key="")
        a = self.client(DEV_A, "a")
        sign_up(a, self.url, "khach1")
        self.assertFalse(a.payment_auto)
        self.assertTrue(a.payment["qr"])
        status, data = self.hook(a.payment["content"])
        self.assertEqual((status, data["error"]), (404, "not_found"))

    def test_underpaid_and_unmatched_then_admin_fix(self):
        a = self.client(DEV_A, "a")
        sign_up(a, self.url, "khach1")
        self.assertEqual(self.hook(a.payment["content"], amount=20000)[1]["result"], "underpaid")
        self.assertEqual(self.hook("chuyen tien nang cap khach1")[1]["result"], "unmatched")
        a.refresh()
        self.assertFalse(a.is_unlocked())
        pending = self.db.payment_transactions()
        self.assertEqual([r["result"] for r in pending], ["unmatched", "underpaid"])

        unmatched = pending[0]["id"]
        with self.assertRaises(LicenseError) as ctx:
            self.db.assign_payment(unmatched, "khongco")
        self.assertEqual(ctx.exception.code, "no_such_user")
        self.assertEqual(self.db.assign_payment(unmatched, "khach1", "ghi sai nội dung"), DEV_A)
        a.refresh()
        self.assertTrue(a.is_unlocked())
        with self.assertRaises(LicenseError) as ctx:
            self.db.assign_payment(unmatched, "khach1")
        self.assertEqual(ctx.exception.code, "payment_already_used")

        self.db.resolve_payment(pending[1]["id"], "đã hoàn 20k")
        self.assertEqual(self.db.payment_transactions(), [])
        with self.assertRaises(LicenseError):
            self.db.resolve_payment(pending[1]["id"])

    def test_donation_webhook_and_api(self):
        with urllib.request.urlopen(self.url + "/api/donate", timeout=5) as resp:
            data = json.loads(resp.read())
        self.assertEqual(data["donate"]["account_number"], ACCOUNT)
        self.assertEqual(data["donate"]["content"], "UNGHO SKY")
        self.assertNotIn("sepay_api_key", json.dumps(data))
        # Tiền ủng hộ: ghi lại, không nằm trong danh sách cần xử lý
        self.assertEqual(self.hook("MBVCB.9.UNGHO SKY.CT tu B", amount=20000)[1]["result"], "donation")
        self.assertEqual(self.results(), ["donation"])
        self.assertEqual(self.db.payment_transactions(), [])
        # Chưa có tài khoản nhận tiền → 404
        self.payment_path.write_text("{}", encoding="utf-8")
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(self.url + "/api/donate", timeout=5)
        self.assertEqual(ctx.exception.code, 404)

    def test_payment_closes_pending_screenshot(self):
        a = self.client(DEV_A, "a")
        sign_up(a, self.url, "khach1")
        uid = self.db.find_user("khach1")["id"]
        self.db.submit_upgrade(uid, DEV_A, "x.jpg")
        self.assertEqual(self.db.pending_upgrades()[0]["order_code"], a.payment["content"][3:])
        self.hook(a.payment["content"])
        self.assertEqual(self.db.pending_upgrades(), [])  # admin không phải duyệt ảnh nữa
        a.refresh()
        self.assertTrue(a.is_unlocked())
        self.assertIsNone(a.upgrade)

    def test_delete_user_removes_payment_data(self):
        a = self.client(DEV_A, "a")
        sign_up(a, self.url, "khach1")
        self.hook(a.payment["content"])
        self.hook("khong khop")
        result = self.db.delete_user("khach1")
        self.assertEqual((result["pay_orders"], result["pay_transactions"]), (1, 1))
        # Giao dịch không gắn tài khoản nào giữ lại tới khi chủ app xử lý
        self.assertEqual(self.results(), ["unmatched"])


if __name__ == "__main__":
    unittest.main()

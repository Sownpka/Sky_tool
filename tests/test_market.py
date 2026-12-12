"""
Test chợ sheet (server/market.py): creator, bán sheet, thưởng xin sheet, giữ tiền trung gian, gói mua trên web.

Chạy: python -m unittest tests.test_market -v
"""

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "server"))

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: E402

import community  # noqa: E402
import license_server  # noqa: E402
import market  # noqa: E402
import web_admin  # noqa: E402
from license_db import LicenseDB, LicenseError  # noqa: E402

KEYS = community.KEY_LAYOUT
DEV = "c" * 32
SEPAY_KEY = "khoa-thu-sepay"
IP = "127.0.0.1"


def sheet_json(n=200, step=0.25, offset=0):
    """Sheet dài 50 giây (200 nốt × 0.25s) — đủ dài để thử phần nghe thử 20 giây."""
    return json.dumps({"events": [{"time": i * step, "duration": 0.1, "key": KEYS[(i * 7 + offset) % 15]}
                                  for i in range(n)]})


class Clock:
    def __init__(self):
        self.now = 1_800_000_000.0

    def __call__(self):
        return self.now


class MarketTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        tmp = Path(self.tmp.name)
        self.payment = tmp / "payment.json"
        self.payment.write_text(json.dumps({"bank": "MB", "account_number": "0123456789", "account_name": "SKY",
                                            "amount": 50000, "bank_bin": "970422", "sepay_api_key": SEPAY_KEY}),
                                encoding="utf-8")
        self.admins = tmp / "web_admins.json"
        self.db = LicenseDB(tmp / "licenses.db")
        self.app = license_server.App(self.db, Ed25519PrivateKey.generate(), payments_dir=tmp / "payments",
                                      payment_path=self.payment, update_path=tmp / "update.json",
                                      admins_path=self.admins, audit_path=tmp / "audit.log")
        self.clock = Clock()
        self.store = self.app.market.store
        self.store.clock = self.clock
        self.tok = {name: self.db.register(name, "matkhau1") for name in ("creator", "buyer", "other", "boss")}
        self.tx = 1000

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    # ---------------------------------------------------------------- tiện ích

    def call(self, route, user, **body):
        return self.app.handle(route, {"token": self.tok[user], **body}, IP)

    def m(self, _route, user, **body):
        return self.call("/api/market/" + _route, user, **body)

    def make_creator(self, user="creator"):
        sheet = self.call("/api/community/upload", user, title="Mẫu " + user, content=sheet_json(offset=len(user)))["sheet"]
        self.m("apply", user, display_name="Nhà chép " + user, bio="Mình chép sheet Sky từ 2022, chuyên nhạc game.",
               links=["https://youtube.com/@" + user], samples=[sheet["id"]])
        self.store.decide_creator(user, "approved")

    def pay(self, order, amount=None):
        self.tx += 1
        body = {"id": self.tx, "transferType": "in", "transferAmount": amount or order["amount"],
                "content": "MBVCB.123." + order["payment"]["content"] + ".CT tu 0987", "accountNumber": "0123456789"}
        return self.app.handle("/api/pay/sepay", body, IP, {"Authorization": "Apikey " + SEPAY_KEY})

    def paid_sheet(self, price=20000):
        self.make_creator()
        return self.call("/api/community/upload", "creator", title="Bài bán", content=sheet_json(), price=price,
                         preview=True)["sheet"]

    # ---------------------------------------------------------------- creator

    def test_apply_needs_proof_and_admin_approval(self):
        with self.assertRaises(LicenseError) as cm:
            self.m("apply", "buyer", display_name="A", bio="Giới thiệu đủ dài để qua kiểm tra.", links=[], samples=[])
        self.assertEqual(cm.exception.code, "need_proof")
        with self.assertRaises(LicenseError) as cm:
            self.m("apply", "buyer", display_name="A", bio="Giới thiệu đủ dài để qua kiểm tra.",
                   links=["javascript:alert(1)"], samples=[])
        self.assertEqual(cm.exception.code, "bad_link")
        c = self.m("apply", "buyer", display_name="A", bio="Giới thiệu đủ dài để qua kiểm tra.",
                   links=["https://example.com/a"], samples=[])["creator"]
        self.assertEqual(c["status"], "pending")
        # chưa duyệt → chưa đặt giá được
        with self.assertRaises(LicenseError) as cm:
            self.call("/api/community/upload", "buyer", title="x", content=sheet_json(), price=20000)
        self.assertEqual(cm.exception.code, "not_creator")
        self.store.decide_creator("buyer", "approved")
        self.assertTrue(self.store.is_creator(self.db.find_user("buyer")["id"]))
        with self.assertRaises(LicenseError):
            self.m("apply", "buyer", display_name="A", bio="Giới thiệu đủ dài để qua kiểm tra.",
                   links=["https://example.com/a"], samples=[])

    def test_sample_must_be_own_public_sheet(self):
        other = self.call("/api/community/upload", "other", title="Của người khác", content=sheet_json())["sheet"]
        with self.assertRaises(LicenseError) as cm:
            self.m("apply", "buyer", display_name="A", bio="Giới thiệu đủ dài để qua kiểm tra.", links=[],
                   samples=[other["id"]])
        self.assertEqual(cm.exception.code, "bad_sample")

    def test_price_bounds(self):
        self.make_creator()
        for bad in (1000, 5500, 3_000_000, -5, True, "20000"):
            with self.assertRaises(LicenseError, msg=bad):
                self.store.check_price(self.db.find_user("creator")["id"], bad)
        self.assertEqual(self.store.check_price(self.db.find_user("creator")["id"], 20000), 20000)

    # ---------------------------------------------------------------- bán sheet

    def test_paid_sheet_preview_and_402(self):
        s = self.paid_sheet()
        self.assertEqual(s["price"], 20000)
        self.assertTrue(s["verified"])
        data, _ = self.app.community.get(f"/api/community/sheets/{s['id']}", "")
        self.assertTrue(data["preview"])
        self.assertTrue(all(t < market.PREVIEW_SECONDS for t, _k, _d in data["events"]))
        self.assertLess(len(data["events"]), 200)
        with self.assertRaises(LicenseError) as cm:
            self.app.community.get(f"/api/community/sheets/{s['id']}/file", "")
        self.assertEqual(cm.exception.code, "payment_required")
        with self.assertRaises(LicenseError) as cm:
            self.m("sheet", "buyer", id=s["id"])
        self.assertEqual(cm.exception.code, "payment_required")
        # người đăng nghe / tải đủ
        self.assertEqual(len(self.m("sheet", "creator", id=s["id"])["events"]), 200)
        # lọc chỉ sheet bán / miễn phí
        paid, _ = self.app.community.get("/api/community/sheets", "price=paid")
        self.assertEqual([x["id"] for x in paid["items"]], [s["id"]])

    def test_selling_needs_preview_consent(self):
        self.make_creator()
        with self.assertRaises(LicenseError) as cm:
            self.call("/api/community/upload", "creator", title="Bài bán", content=sheet_json(), price=20000)
        self.assertEqual(cm.exception.code, "preview_consent")
        with self.assertRaises(LicenseError) as cm:   # chỉ True mới tính là đồng ý
            self.call("/api/community/upload", "creator", title="Bài bán", content=sheet_json(), price=20000,
                      preview="yes")
        self.assertEqual(cm.exception.code, "preview_consent")
        free = self.call("/api/community/upload", "creator", title="Miễn phí", content=sheet_json(offset=3))["sheet"]
        self.assertFalse(free["preview_ok"])

        def edit(**kw):
            return self.call("/api/community/edit", "creator", id=free["id"], title="Miễn phí", **kw)["sheet"]

        with self.assertRaises(LicenseError) as cm:   # đặt giá mà chưa đồng ý
            edit(price=20000)
        self.assertEqual(cm.exception.code, "preview_consent")
        paid = edit(price=20000, preview=True)
        self.assertEqual((paid["price"], paid["preview_ok"]), (20000, True))
        self.assertTrue(edit()["preview_ok"])   # không gửi preview → giữ nguyên
        with self.assertRaises(LicenseError) as cm:   # đang bán thì không thôi cho nghe thử được
            edit(preview=False)
        self.assertEqual(cm.exception.code, "preview_consent")
        back = edit(price=0, preview=False)
        self.assertEqual((back["price"], back["preview_ok"]), (0, False))

    def test_preview_clip_for_every_sheet(self):
        s = self.paid_sheet()
        late = json.dumps({"events": [{"time": 3 + i * 0.25, "duration": 0.1, "key": KEYS[(i * 5) % 15]}
                                      for i in range(200)]})
        free = self.call("/api/community/upload", "other", title="Miễn phí", content=late)["sheet"]
        for sid in (s["id"], free["id"]):
            data, name = self.app.community.get(f"/api/community/sheets/{sid}/preview", "")
            self.assertIsNone(name)
            self.assertEqual(data["seconds"], market.PREVIEW_SECONDS)
            self.assertEqual(data["events"][0][0], 0)   # bỏ khoảng lặng trước nốt đầu
            self.assertTrue(all(t < market.PREVIEW_SECONDS for t, _k, _d in data["events"]))
            self.assertEqual(len(data["events"]), 60)   # 15 giây × 4 nốt / giây
            self.assertNotIn("sheet", data)
        # sheet bán chưa có đồng ý (DB cũ / sửa tay) → không nghe thử, không mua được
        with self.db._tx() as c:
            c.execute("UPDATE sheets SET preview_ok = 0 WHERE id = ?", (s["id"],))
        with self.assertRaises(LicenseError) as cm:
            self.app.community.get(f"/api/community/sheets/{s['id']}/preview", "")
        self.assertEqual(cm.exception.code, "preview_off")
        data, _ = self.app.community.get(f"/api/community/sheets/{s['id']}", "")
        self.assertEqual(data["events"], [])
        with self.assertRaises(LicenseError) as cm:
            self.m("buy", "buyer", sheet_id=s["id"])
        self.assertEqual(cm.exception.code, "seller_unavailable")

    def test_old_paid_sheets_keep_preview(self):
        """DB trước khi có cột preview_ok: sheet đang bán vẫn nghe thử / bán được sau khi nâng cấp."""
        import sqlite3
        path = Path(self.tmp.name) / "old.db"
        old = LicenseDB(path)
        try:
            old.register("nguoicu", "matkhau1")
            community.CommunityStore(old)
            uid = old.find_user("nguoicu")["id"]
            with old._tx() as c:
                for title, price in (("Bán", 20000), ("Free", 0)):
                    c.execute("INSERT INTO sheets (user_id, title, notes, duration, events, sha, created_at, "
                              "updated_at, price) VALUES (?, ?, 1, 1, '[[0,0,0.1]]', ?, 0, 0, ?)",
                              (uid, title, title, price))
                c.execute("ALTER TABLE sheets DROP COLUMN preview_ok")
        finally:
            old.close()
        again = LicenseDB(path)
        try:
            store = community.CommunityStore(again)
            rows = {r["title"]: r["preview_ok"] for r in store._c.execute("SELECT title, preview_ok FROM sheets")}
            self.assertEqual(rows, {"Bán": 1, "Free": 0})
        finally:
            again.close()

    def test_buy_pay_confirm_payout(self):
        s = self.paid_sheet()
        order = self.m("buy", "buyer", sheet_id=s["id"])["order"]
        self.assertEqual(order["status"], "pending")
        self.assertTrue(order["payment"]["content"].startswith("SKM"))
        self.assertTrue(order["payment"]["qr"])
        # bấm mua lại → cùng đơn (nội dung CK không đổi)
        self.assertEqual(self.m("buy", "buyer", sheet_id=s["id"])["order"]["id"], order["id"])
        with self.assertRaises(LicenseError):
            self.m("buy", "creator", sheet_id=s["id"])  # không tự mua bài mình
        self.assertEqual(self.pay(order)["result"], "paid")
        self.assertEqual(self.pay(order)["result"], "already")  # trả 2 lần → ghi lại để hoàn
        got = self.m("order", "buyer", id=order["id"])["order"]
        self.assertEqual(got["status"], "held")
        self.assertIsNone(got["payment"])
        self.assertEqual(len(self.m("sheet", "buyer", id=s["id"])["events"]), 200)
        f = self.m("file", "buyer", id=s["id"], format="skystudio")
        self.assertTrue(f["filename"].endswith(".skystudio.json"))
        with self.assertRaises(LicenseError) as cm:
            self.m("buy", "buyer", sheet_id=s["id"])
        self.assertEqual(cm.exception.code, "already_bought")
        # đã có người mua → không xoá bài được
        with self.assertRaises(LicenseError) as cm:
            self.call("/api/community/delete", "creator", id=s["id"])
        self.assertEqual(cm.exception.code, "has_sales")
        self.assertEqual(self.m("sales", "creator")["totals"]["held"], 20000)
        self.m("confirm", "buyer", id=order["id"])
        self.assertEqual(self.m("sales", "creator")["totals"]["released"], 20000)
        due = self.store.payouts_due()
        self.assertEqual([(d["username"], d["total"], d["ids"]) for d in due], [("creator", 20000, [order["id"]])])
        res = self.store.admin_payout("creator", [order["id"]], "CK 24/11")
        self.assertEqual(res["total"], 20000)
        self.assertEqual(self.m("sales", "creator")["totals"]["paid_out"], 20000)
        self.assertEqual(self.store.payouts_due(), [])

    def test_auto_release_after_hold(self):
        s = self.paid_sheet()
        order = self.m("buy", "buyer", sheet_id=s["id"])["order"]
        self.pay(order)
        self.clock.now += market.HOLD_SECONDS - 10
        self.assertEqual(self.m("order", "buyer", id=order["id"])["order"]["status"], "held")
        self.clock.now += 20
        self.assertEqual(self.m("order", "buyer", id=order["id"])["order"]["status"], "released")
        with self.assertRaises(LicenseError):
            self.m("dispute", "buyer", id=order["id"], reason="sai nốt nhiều", refund_info="")

    def test_dispute_then_refund_revokes_access(self):
        s = self.paid_sheet()
        order = self.m("buy", "buyer", sheet_id=s["id"])["order"]
        self.pay(order)
        self.m("dispute", "buyer", id=order["id"], reason="Sheet sai bài hoàn toàn", refund_info="MB 0999 NGUYEN A")
        self.clock.now += market.HOLD_SECONDS * 2
        self.assertEqual(self.m("order", "buyer", id=order["id"])["order"]["status"], "disputed")  # không tự xác nhận
        self.store.admin_resolve(order["id"], "refund", "hoàn 24/11")
        with self.assertRaises(LicenseError):
            self.m("sheet", "buyer", id=s["id"])
        self.store.admin_resolve(order["id"], "refunded")
        self.assertEqual(self.m("order", "buyer", id=order["id"])["order"]["status"], "refunded")

    def test_underpaid_and_admin_mark_paid(self):
        s = self.paid_sheet()
        order = self.m("buy", "buyer", sheet_id=s["id"])["order"]
        self.assertEqual(self.pay(order, amount=10000)["result"], "underpaid")
        self.assertEqual(self.m("order", "buyer", id=order["id"])["order"]["status"], "pending")
        self.assertEqual(len(self.store.admin_payments()), 1)
        self.m("claim", "buyer", id=order["id"])
        self.assertEqual([o["id"] for o in self.store.admin_orders("attention")], [order["id"]])
        self.assertEqual(self.store.admin_mark_paid(order["id"], "đã đối chiếu"), "paid")
        self.assertEqual(self.m("order", "buyer", id=order["id"])["order"]["status"], "held")

    def test_webhook_without_market_code_falls_through(self):
        # nội dung không có mã SKM… → luồng nâng cấp trong app ghi "unmatched" như cũ
        body = {"id": 77, "transferType": "in", "transferAmount": 50000, "content": "chuyen tien",
                "accountNumber": "0123456789"}
        res = self.app.handle("/api/pay/sepay", body, IP, {"Authorization": "Apikey " + SEPAY_KEY})
        self.assertEqual(res["result"], "unmatched")

    def test_revoked_seller_cannot_sell(self):
        s = self.paid_sheet()
        self.store.decide_creator("creator", "revoked", "vi phạm")
        with self.assertRaises(LicenseError) as cm:
            self.m("buy", "buyer", sheet_id=s["id"])
        self.assertEqual(cm.exception.code, "seller_unavailable")

    # ---------------------------------------------------------------- thưởng xin sheet

    def bounty_request(self, amount=30000):
        req = self.call("/api/community/request-new", "buyer", title="Bài khó tìm", artist="", note="")["request"]
        order = self.m("bounty", "buyer", request_id=req["id"], amount=amount)["order"]
        self.pay(order)
        return req, order

    def test_bounty_submit_accept(self):
        self.make_creator()
        req, order = self.bounty_request()
        listed, _ = self.app.community.get("/api/community/requests", "status=bounty")
        self.assertEqual(listed["items"][0]["bounty"], {"amount": 30000, "state": "open", "release_at": None})
        sheet = self.call("/api/community/upload", "creator", title="Bài khó tìm", content=sheet_json(), price=20000,
                          preview=True)["sheet"]
        # người thường không gắn tay được lời xin đang có thưởng
        with self.assertRaises(LicenseError) as cm:
            self.call("/api/community/request-fill", "creator", id=req["id"], sheet_id=sheet["id"])
        self.assertEqual(cm.exception.code, "bounty_request")
        with self.assertRaises(LicenseError) as cm:
            self.m("bounty-submit", "other", request_id=req["id"], sheet_id=sheet["id"])
        self.assertEqual(cm.exception.code, "not_creator")
        r = self.m("bounty-submit", "creator", request_id=req["id"], sheet_id=sheet["id"])["request"]
        self.assertEqual(r["bounty"]["state"], "submitted")
        self.assertEqual(r["sheet"]["id"], sheet["id"])
        # người xin có quyền tải sheet bán đã nộp cho mình
        self.assertEqual(len(self.m("sheet", "buyer", id=sheet["id"])["events"]), 200)
        with self.assertRaises(LicenseError) as cm:
            self.call("/api/community/request-delete", "buyer", id=req["id"])
        self.assertEqual(cm.exception.code, "bounty_active")
        self.m("confirm", "buyer", id=order["id"])
        self.assertEqual(self.m("sales", "creator")["totals"]["released"], 30000)

    def test_bounty_dispute_reopen_and_withdraw(self):
        self.make_creator()
        req, order = self.bounty_request()
        sheet = self.call("/api/community/upload", "creator", title="Bài khác", content=sheet_json())["sheet"]
        self.m("bounty-submit", "creator", request_id=req["id"], sheet_id=sheet["id"])
        self.m("dispute", "buyer", id=order["id"], reason="Không phải bài mình xin", refund_info="")
        self.store.admin_resolve(order["id"], "reopen", "sai bài")
        r, _ = self.app.community.get(f"/api/community/requests/{req['id']}", "")
        self.assertIsNone(r["request"]["sheet"])
        self.assertEqual(r["request"]["bounty"]["state"], "open")
        # rút thưởng khi chưa ai nộp → chờ hoàn tiền
        with self.assertRaises(LicenseError) as cm:
            self.m("cancel", "buyer", id=order["id"], refund_info="")
        self.assertEqual(cm.exception.code, "need_refund_info")
        self.assertEqual(self.m("cancel", "buyer", id=order["id"], refund_info="MB 0999888 NGUYEN A")["order"]["status"],
                         "refund")
        self.assertEqual(self.store.overview()["refund"], 1)

    # ---------------------------------------------------------------- gói Convert + Sửa nốt: đã ngừng bán

    def test_package_discontinued_tools_free(self):
        self.assertTrue(self.m("me", "buyer")["tools"])  # công cụ web: mọi tài khoản đã đăng nhập
        self.make_creator()
        me = self.m("me", "creator")
        self.assertTrue(me["tools"])  # không cần mua gói
        self.assertNotIn("package_price", me)
        with self.assertRaises(LicenseError) as cm:
            self.m("buy-package", "creator")
        self.assertEqual(cm.exception.code, "package_discontinued")
        # app (cả bản cũ còn khoá): đăng nhập trên máy nào cũng mở khoá, không mời trả tiền
        for dev in (DEV, "d" * 32):
            st = self.app.handle("/api/status", {"token": self.tok["buyer"], "device_id": dev}, IP)
            self.assertTrue(st["licensed"])
            self.assertTrue(st["lease"])
            self.assertIsNone(st["payment"])

    # ---------------------------------------------------------------- convert MIDI trên máy chủ (web_convert.py)

    @staticmethod
    def midi_b64(chord=False):
        import base64
        import io
        import mido
        mid = mido.MidiFile(ticks_per_beat=96)
        tr = mido.MidiTrack(); mid.tracks.append(tr)
        tr.append(mido.MetaMessage("track_name", name="Melody", time=0))
        for i in range(40):
            n = [62, 64, 66, 67, 69, 71, 73, 74][i % 8] + (12 if i % 5 == 0 else 0)
            tr.append(mido.Message("note_on", note=n, velocity=90, time=0 if i == 0 else 10))
            if chord:
                tr.append(mido.Message("note_on", note=n - 12, velocity=70, time=0))
                tr.append(mido.Message("note_off", note=n - 12, time=0))
            tr.append(mido.Message("note_off", note=n, time=86))
        buf = io.BytesIO(); mid.save(file=buf)
        return base64.b64encode(buf.getvalue()).decode(), mid

    def unlock_tools(self, user="creator"):
        self.make_creator(user)

    def test_convert_open_to_all_accounts(self):
        b64, _ = self.midi_b64()
        self.assertTrue(self.m("convert", "buyer", midi=b64)["events"])  # tài khoản thường: dùng được
        self.make_creator()
        self.assertTrue(self.m("convert", "creator", midi=b64)["events"])
        with self.assertRaises(LicenseError) as cm:   # vẫn phải đăng nhập
            self.app.handle("/api/market/convert", {"token": "", "midi": b64}, IP)
        self.assertEqual(cm.exception.code, "not_logged_in")

    def test_only_creators_sell(self):
        """Tài khoản thường dùng được công cụ nhưng không đặt giá / nhận thưởng; creator bị thu hồi thì thôi bán."""
        with self.assertRaises(LicenseError) as cm:
            self.call("/api/community/upload", "buyer", title="Bán thử", content=sheet_json(offset=3), price=20000)
        self.assertEqual(cm.exception.code, "not_creator")
        free = self.call("/api/community/upload", "buyer", title="Tặng", content=sheet_json(offset=4))["sheet"]
        self.assertFalse(free["price"])

    def test_convert_matches_app_converter(self):
        import midi_converter as mc
        self.unlock_tools()
        b64, mid = self.midi_b64(chord=True)
        for opts in ({}, {"root": "G3", "accomp": "drop", "speed": 1.25}, {"melody_only": True, "compress_gaps": False}):
            res = self.m("convert", "creator", midi=b64, **opts)
            expected, summary = mc.build_sheet(mc.extract_notes(mid), {}, opts.get("root", "auto"), opts.get("speed", 1.0),
                                               opts.get("melody_only", False), opts.get("accomp", "smart"),
                                               opts.get("compress_gaps", True))
            self.assertEqual(res["events"], expected["events"], opts)
            self.assertEqual(res["summary"]["root_note"], summary["root_note"])
        self.assertEqual(res["tracks"], [{"index": 0, "name": "Melody", "notes": 80}])
        # sheet ra đăng được lên cộng đồng
        sheet = self.call("/api/community/upload", "creator", title="Từ Studio", content=json.dumps({"events": res["events"]}))
        self.assertEqual(sheet["sheet"]["notes"], len(res["events"]))

    def test_convert_rejects_bad_input(self):
        self.unlock_tools()
        for body, code in (({"midi": "bm90IG1pZGk="}, "bad_music_file"), ({"midi": "%%%"}, "bad_music_file"),
                           ({"midi": "TVRoZAAAAAYAAQABAGBNVHJrAAAABAD/LwA="}, "no_notes"),
                           ({"midi": self.midi_b64()[0], "root": "<b>"}, "bad_root"),
                           ({"midi": self.midi_b64()[0], "speed": 99}, "bad_request")):
            with self.assertRaises(LicenseError, msg=body) as cm:
                self.m("convert", "creator", **body)
            self.assertEqual(cm.exception.code, code)

    MUSICXML = ("<?xml version='1.0'?><score-partwise><part-list><score-part id='P1'><part-name>Piano</part-name>"
                "</score-part></part-list><part id='P1'><measure number='1'><attributes><divisions>1</divisions>"
                "</attributes><direction><sound tempo='90'/></direction>"
                + "".join(f"<note><pitch><step>{s}</step><octave>4</octave></pitch><duration>1</duration></note>"
                          for s in "CDEFGABCDEFG")
                + "</measure></part></score-partwise>")

    def test_convert_musicxml_and_mxl_like_the_app(self):
        import base64
        import io
        import zipfile
        import midi_converter as mc
        import score_importer as si
        self.unlock_tools()
        xml = self.MUSICXML.encode()
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("META-INF/container.xml", "<container><rootfiles><rootfile full-path='score.xml'/></rootfiles>"
                                                  "</container>")
            zf.writestr("score.xml", xml)
        expected, _ = mc.build_sheet(si.score_to_notes([si.parse_musicxml(xml)], None, 120), {}, speed=1.5)
        for data in (xml, buf.getvalue()):
            b64 = base64.b64encode(data).decode()
            info = self.m("convert", "creator", **{"file": b64, "name": "bai.mxl", "inspect": True})
            self.assertEqual(info["kind"], "score")
            self.assertEqual(info["tracks"], [{"index": 0, "name": "Piano", "notes": 12}])
            self.assertNotIn("events", info)
            res = self.m("convert", "creator", file=b64, bpm=120, speed=1.5)
            self.assertEqual(res["events"], expected["events"])

    def test_convert_rejects_images_and_junk(self):
        import base64
        self.unlock_tools()
        for raw, code in ((b"%PDF-1.7 ...........", "omr_unsupported"), (b"\x89PNG\r\n\x1a\n........", "omr_unsupported"),
                          (b"hello world, not music", "bad_music_file"), (b"<html><body>x</body></html>", "bad_music_file")):
            with self.assertRaises(LicenseError, msg=raw) as cm:
                self.m("convert", "creator", file=base64.b64encode(raw).decode())
            self.assertEqual(cm.exception.code, code)

    # ---------------------------------------------------------------- kho sheet của creator

    def test_vault_private_crud(self):
        events = [{"time": i * 0.3, "duration": 0.1, "key": KEYS[i % 15]} for i in range(20)]
        events[3].update(flag="snapped", orig="C#4")
        events.append({"time": "x", "key": "q"})   # nốt hỏng → bỏ
        # tài khoản thường cũng có kho riêng (từ 2026-12-12)
        mine = self.m("vault-save", "buyer", title="A", events=events)["sheet"]
        self.assertEqual(self.m("vault-list", "buyer")["total"], 1)
        self.m("vault-delete", "buyer", id=mine["id"])
        self.make_creator()
        saved = self.m("vault-save", "creator", title="Bản nháp", artist="X", source="convert", events=events)["sheet"]
        self.assertEqual((saved["notes"], saved["flagged"], saved["source"]), (20, 1, "convert"))
        got = self.m("vault-get", "creator", id=saved["id"])["sheet"]
        self.assertEqual(got["events"][3]["orig"], "C#4")
        # sửa = ghi đè đúng bài đó
        upd = self.m("vault-save", "creator", id=saved["id"], title="Bản nháp 2", events=events[:10])["sheet"]
        self.assertEqual((upd["id"], upd["title"], upd["notes"]), (saved["id"], "Bản nháp 2", 10))
        self.assertEqual(self.m("vault-list", "creator")["total"], 1)
        # người khác (kể cả creator khác) không đọc / sửa / xoá được
        self.make_creator("other")
        for name, body in (("vault-get", {}), ("vault-delete", {}), ("vault-save", {"title": "hack", "events": events})):
            with self.assertRaises(LicenseError, msg=name) as cm:
                self.m(name, "other", id=saved["id"], **body)
            self.assertEqual(cm.exception.code, "not_found")
        self.assertEqual(self.m("vault-list", "other")["items"], [])
        # bị thu hồi creator: kho vẫn dùng như tài khoản thường (chỉ mất quyền bán)
        self.store.decide_creator("creator", "revoked")
        extra = self.m("vault-save", "creator", title="Mới", events=events)["sheet"]
        self.m("vault-delete", "creator", id=saved["id"])
        self.m("vault-delete", "creator", id=extra["id"])
        self.assertEqual(self.m("vault-list", "creator")["total"], 0)

    def test_vault_rejects_bad_sheets(self):
        self.make_creator()
        for events, code in (([], "too_few_notes"), ("x", "bad_sheet"),
                             ([{"time": 1, "key": "y"}] * 20001, "too_many_notes")):
            with self.assertRaises(LicenseError) as cm:
                self.m("vault-save", "creator", title="x", events=events)
            self.assertEqual(cm.exception.code, code)
        with self.assertRaises(LicenseError) as cm:
            self.m("vault-save", "creator", title="  ", events=[{"time": 0, "key": "y"}])
        self.assertEqual(cm.exception.code, "bad_title")

    def test_admin_routes(self):
        key = web_admin.add_admin(self.admins, self.db, "boss")
        sess = self.app.handle("/api/admin/login", {"token": self.tok["boss"], "key": key}, IP)
        call = lambda route, **b: self.app.handle(  # noqa: E731
            "/api/admin/" + route, {"token": self.tok["boss"], "admin_token": sess["admin_token"], **b}, IP)
        self.m("apply", "other", display_name="O", bio="Giới thiệu đủ dài để qua kiểm tra.",
               links=["https://example.com/o"], samples=[])
        items = call("creators", status="pending")["items"]
        self.assertEqual([i["username"] for i in items], ["other"])
        call("creator-decide", username="other", status="approved")
        self.assertTrue(self.store.is_creator(self.db.find_user("other")["id"]))
        self.assertEqual(call("overview")["market"]["creators"], 1)


if __name__ == "__main__":
    unittest.main()

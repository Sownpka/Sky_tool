"""
QA độc lập (F24 T53): phía app của đơn chợ sheet — can_download, đơn trả một phần + QR còn thiếu, đơn bị từ chối,
i18n. Dùng client giả; hộp thoại dựng thật bằng Tk ẩn (bỏ qua nếu máy không có màn hình).
Chạy: python -m unittest tests.test_qa_market_desktop -v
"""

import re
import string
import subprocess
import sys
import threading
import time
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "server"))

import i18n  # noqa: E402
import market_page  # noqa: E402
import payments  # noqa: E402
from community_client import OWNED, CommunityClient  # noqa: E402

BIN, ACCT, CONTENT = "970422", "0123456789", "SKMABCD1234"


def server_qr(amount):
    return payments.vietqr_payload(BIN, ACCT, amount, CONTENT)


def crc_ok(qr):
    return qr[-4:] == f"{payments.crc16_ccitt(qr[:-4].encode('ascii')):04X}" and qr[-8:-4] == "6304"


def fields(qr):
    out, pos = [], 0
    while pos < len(qr):
        tag, n = qr[pos:pos + 2], int(qr[pos + 2:pos + 4])
        out.append((tag, qr[pos + 4:pos + 4 + n]))
        pos += 4 + n
    return out


class FakeLic:
    def __init__(self, token="tok", username="me"):
        self.token, self.username = token, username
        self.logged_in = bool(token)


def make_orders_client(orders):
    c = CommunityClient.__new__(CommunityClient)
    c.license = FakeLic()
    c.orders = lambda: orders  # type: ignore[method-assign]
    return c


# ---------------------------------------------------------------- trang (không dựng widget thật)

class PageHarness:
    """MarketPage dựng bằng __new__ với các phần phụ giả: chỉ thử logic của trang."""

    def make(self, orders, sheet_uploader="creator", songs=()):
        p = object.__new__(market_page.MarketPage)
        p._orders = make_orders_client(orders).sheet_orders()
        p._selected = {"id": 7, "title": "Bài", "uploader": sheet_uploader, "price": 20000, "downloads": 0}
        p._busy_ids = set()
        p._message = None
        p._liked = set()
        p.app = types.SimpleNamespace(_license=FakeLic(), _songs=list(songs), _show_page=mock.Mock(),
                                      _load_library=mock.Mock(), _open_url=mock.Mock())
        p._render_detail = mock.Mock()
        p._render_list = mock.Mock()
        p._ask_login = mock.Mock()
        p._previewing = None
        import queue as _queue
        p._q = _queue.Queue()
        p.stop_preview = mock.Mock()
        return p


def order(status, **kw):
    return {"id": 1, "kind": "sheet", "sheet_id": 7, "status": status, "amount": 20000, **kw}


class DownloadTest(unittest.TestCase, PageHarness):
    def test_offered_matrix(self):
        cases = [(order("held", can_download=True), True), (order("held"), True), (order("disputed"), True),
                 (order("released"), True), (order("paid_out"), True),
                 (order("held", can_download=False), False), (order("released", can_download=False), False),
                 (order("pending"), False), (order("pending", can_download=True), True),  # máy chủ nói tải được thì tin
                 (order("cancelled"), False), (order("refund"), False), (order("refunded"), False),
                 (order("weird"), False), (order("done"), False),
                 (order("cancelled", can_download=False), False), (order("refund", can_download=False), False)]
        for o, want in cases:
            p = self.make([o])
            self.assertEqual(p._can_get(p._selected), want, o)
        # can_download=true cho trạng thái lạ: phụ thuộc mô tả "True = tải thành công": ghi nhận, không khẳng định ở đây
        # đơn gói / thưởng không có sheet: không vào bản đồ
        for o in ({"id": 2, "kind": "package", "sheet_id": None, "status": "done"},
                  {"id": 3, "kind": "bounty", "sheet_id": None, "status": "held"},
                  {"id": 4, "kind": "package", "sheet_id": 7, "status": "done"}):
            p = self.make([o])
            self.assertFalse(p._can_get(p._selected), o)
        p = self.make([])
        self.assertFalse(p._can_get(p._selected))

    def test_mine_always(self):
        p = self.make([], sheet_uploader="me")
        self.assertTrue(p._can_get(p._selected))

    def test_download_once_off_ui_thread_normal_paid_path(self):
        p = self.make([order("held", can_download=True)])
        threads, calls = [], []
        gate = threading.Event()

        def fake_dl(sid, folder, paid=False):
            threads.append(threading.get_ident())
            calls.append((sid, paid))
            gate.wait(5)
            return Path("x.json")
        p.client = types.SimpleNamespace(download=fake_dl, buy=mock.Mock(), claim=mock.Mock())
        import queue
        p._q = queue.Queue()
        ui = threading.get_ident()
        p._download()
        p._download()      # bấm đúp
        p._download()
        gate.set()
        kind, data, exc = p._q.get(timeout=5)
        self.assertIsNone(exc)
        time.sleep(0.2)
        self.assertEqual(calls, [(7, True)])          # đúng 1 lần, đường trả phí thường
        self.assertNotEqual(threads[0], ui)
        p.client.buy.assert_not_called()
        self.assertTrue(p._q.empty())

    def test_not_offered_never_orders(self):
        for o in (order("pending"), order("cancelled"), order("refund"), order("refunded"), order("weird"),
                  order("held", can_download=False)):
            p = self.make([o])
            p.client = types.SimpleNamespace(download=mock.Mock(), buy=mock.Mock())
            p._say = mock.Mock()
            with mock.patch.object(market_page, "BuyDialog") as dlg:
                p._download()
                # held + can_download False: có đơn → không mở hộp mua, không tải
                if o["status"] in OWNED:
                    dlg.assert_not_called()
                    p.client.download.assert_not_called()
                    p._say.assert_called()
            p.client.buy.assert_not_called()

    def test_validation_and_duplicate_in_client(self):
        import tempfile
        c = CommunityClient.__new__(CommunityClient)
        c.license = FakeLic()
        resp = {"data": {"events": [{"time": 0, "duration": 0.1, "key": "y"}], "title": "T", "source_community": 7,
                         "artist": "", "uploader": "c"}}
        c._request = lambda path, body=None, timeout=0: resp  # type: ignore[method-assign]
        c._need_login = lambda: "tok"  # type: ignore[method-assign]
        with tempfile.TemporaryDirectory() as d:
            p1 = c.download(7, Path(d), paid=True)
            p2 = c.download(7, Path(d), paid=True)      # tải lại → ghi đè đúng file, không nhân đôi
            self.assertEqual(p1, p2)
            self.assertEqual(len(list(Path(d).glob("*.json"))), 1)
            resp["data"] = {"events": "bad"}
            with self.assertRaises(Exception):
                c.download(7, Path(d), paid=True)


class StatusTextTest(unittest.TestCase, PageHarness):
    def text(self, o, lang="vi", **page_kw):
        i18n.set_language(lang)
        p = self.make([o] if o else [])
        p._dl_btn = mock.Mock()
        p._order_row = mock.Mock()
        p._confirm_btn = mock.Mock()
        p._status = mock.Mock()
        with mock.patch.object(market_page, "icon", return_value=None):
            p._render_extra(p._selected)
        return p._status.configure.call_args.kwargs["text"], p

    def tearDown(self):
        i18n.set_language("vi")

    def test_success_text_only_paid(self):
        for lang in ("vi", "en"):
            ok_words = (i18n.STRINGS["mk_bought"][0 if lang == "vi" else 1].split("{")[0].strip(),
                        i18n.STRINGS["mk_held"][0 if lang == "vi" else 1].split("{")[0].strip()[:12])
            for st in ("cancelled", "refund", "refunded", "weird", "pending", "done"):
                txt, _ = self.text(order(st, claim_rejected_at=1_800_000_000, note="x"), lang)
                for w in ok_words:
                    self.assertNotIn(w, txt, (lang, st))
            for st in ("released", "paid_out"):
                txt, _ = self.text(order(st, paid_at=1_800_000_000), lang)
                self.assertIn(ok_words[0], txt)

    def test_rejected_plain_text_and_rebuy(self):
        html = "<b>ĐÃ THANH TOÁN</b><script>alert(1)</script>\u202e"
        txt, p = self.text(order("cancelled", claim_rejected_at=1_800_000_000, note=html))
        self.assertIn("<b>ĐÃ THANH TOÁN</b>", txt)       # nguyên văn → Tk label không dựng HTML
        self.assertIn(i18n.t("mk_can_rebuy"), txt)
        # nút mua không bị khoá: _dl_btn không bị disabled, và _download mở hộp mua
        for call in p._dl_btn.configure.call_args_list:
            self.assertNotEqual(call.kwargs.get("state"), "disabled")
        p.client = types.SimpleNamespace()
        p.stop_preview = mock.Mock()
        with mock.patch.object(market_page, "BuyDialog") as dlg:
            p._download()
            dlg.assert_called_once()
        long = "A" * 5000
        txt, _ = self.text(order("cancelled", claim_rejected_at=1, note=long))
        self.assertLess(len(txt), 1000)

    def test_rejected_with_held_money_both(self):
        txt, _ = self.text(order("cancelled", claim_rejected_at=1_800_000_000, amount_received=8000, amount_missing=None))
        self.assertIn(i18n.t("mk_can_rebuy"), txt)
        self.assertIn(market_page.fmt_vnd(8000), txt)
        self.assertNotIn(i18n.t("mk_order_cancelled"), txt)
        txt, _ = self.text(order("cancelled"))
        self.assertIn(i18n.t("mk_order_cancelled"), txt)

    def test_cancel_after_values_and_old_json(self):
        now = int(time.time())
        for ca in (None, 0, now - 10, now + 10_000, "junk", -5, 1e30, True):
            o = order("pending", claimed_at=now - 100, cancel_after=ca)
            txt, _ = self.text(o)                           # không được văng
            if ca in (None, 0):
                self.assertNotIn(i18n.t("mk_cancel_after", when=""), txt)
        # JSON cũ: không có trường mới → như trước
        txt_old, _ = self.text({"id": 1, "kind": "sheet", "sheet_id": 7, "status": "pending", "amount": 20000,
                                "claimed_at": now})
        self.assertIn(i18n.t("mk_pending_claimed"), txt_old)
        txt_old, _ = self.text({"id": 1, "kind": "sheet", "sheet_id": 7, "status": "held", "amount": 20000,
                                "creator": "c", "release_at": now + 100})
        self.assertIn(i18n.t("mk_held", date=market_page.fmt_date(now + 100)), txt_old)
        txt_old, _ = self.text({"id": 1, "kind": "sheet", "sheet_id": 7, "status": "cancelled", "amount": 20000})
        self.assertIn(i18n.t("mk_order_cancelled"), txt_old)

    def test_fmt_when_junk(self):
        for v in (None, "x", 1e30, -1e30, float("nan"), float("inf"), [], {}, 10 ** 30):
            self.assertIsInstance(market_page.fmt_when(v), str)


# ---------------------------------------------------------------- QR

class QrTest(unittest.TestCase):
    def test_same_as_server(self):
        for price, missing in ((20000, 5000), (50000, 1), (20000, 19999), (1_000_000, 999_999), (20000, 20000)):
            got = market_page.qr_with_amount(server_qr(price), missing)
            self.assertEqual(got, server_qr(missing), (price, missing))
            self.assertTrue(crc_ok(got))
            f = dict(fields(got))
            self.assertEqual(f["54"], str(missing))

    def test_hostile_inputs_no_crash(self):
        good = server_qr(20000)
        bad = [
            "", "x", "0", "6304", "630400", good[:-1], good[:-4], good[:10], good[:40], good + "0", good + "00",
            "00020101021238" + "99" * 40, good.replace("5802VN", "5802VNxx"),
            good.replace("5303704", "5303 704"), "\u0000" * 50, good + "\u202e", "ǧ" * 100,
            good.replace("0002", "00-2", 1), good.replace("6304", "6399"), good[:-8] + "6304" + "ZZZZ",
            "00" + "9999" + "a" * 9999, "5" * 10_000, "00+501" + "x" * 5, "00 501" + "x" * 5,
            "０００２０１", "0002０１" + good,
            good.replace("5802VN", "5802V\u1ec7"),
        ]
        for amt in (5000, 0, -1, 10 ** 30):
            for b in bad + [good]:
                try:
                    r = market_page.qr_with_amount(b, amt)
                except Exception as exc:                      # noqa: BLE001
                    self.fail(f"văng {exc!r} với {b[:40]!r}, {amt}")
                if r is not None:
                    self.assertTrue(crc_ok(r), (b[:30], amt))
                    self.assertGreater(amt, 0)

    def test_no_wrong_qr_for_bad_server_code(self):
        good = server_qr(20000)
        # Tiếng Việt / không ASCII
        viet = good.replace(f"08{len(CONTENT):02d}{CONTENT}", "0811Thanh toán", 1)
        self.assertIsNone(market_page.qr_with_amount(viet, 5000))
        # CRC hỏng: phải không ra QR mới (đầu vào đã hỏng) — nếu trả QR thì QR đó mang dữ liệu của chuỗi hỏng
        broken = good[:-4] + ("0000" if not good.endswith("0000") else "FFFF")
        r = market_page.qr_with_amount(broken, 5000)
        self.assertIsNone(r, "CRC hỏng mà vẫn ra QR mới (CRC tính lại che mất lỗi)")
        # thiếu tag 54: mã tĩnh
        static = payments.vietqr_payload(BIN, ACCT, 0, CONTENT)
        self.assertNotIn("54", dict(fields(static)))
        r = market_page.qr_with_amount(static, 5000)
        if r is not None:
            self.assertEqual(dict(fields(r))["54"], "5000")
        # độ dài chữ số khác: số tiền 5/7 chữ số
        for price in (10000, 123456, 1234567):
            r = market_page.qr_with_amount(server_qr(price), 5000)
            self.assertEqual(r, server_qr(5000))
        # tag 54 lồng trong 62 / 38 không bị đụng
        nested = server_qr(20000)
        self.assertEqual(sum(1 for tag, _ in fields(nested) if tag == "54"), 1)
        r = market_page.qr_with_amount(nested, 700)
        self.assertEqual([x for x in fields(r) if x[0] == "38"], [x for x in fields(nested) if x[0] == "38"])
        self.assertEqual([x for x in fields(r) if x[0] == "62"], [x for x in fields(nested) if x[0] == "62"])

    def test_money_helpers(self):
        m = market_page
        self.assertEqual(m._money(None), 0)
        self.assertEqual(m._money(True), 0)
        self.assertEqual(m._money("5"), 0)
        self.assertEqual(m._money(-5), 0)
        self.assertEqual(m._money(5.9), 5)
        for bad in (float("nan"), float("inf")):
            try:
                m._money(bad)
            except Exception as exc:                          # noqa: BLE001
                self.fail(f"_money({bad}) văng {exc!r}")
        self.assertEqual(m._missing({"amount": 20000, "amount_received": 15000}), 5000)
        self.assertEqual(m._missing({"amount": 20000, "amount_received": 15000, "amount_missing": 4000}), 4000)


# ---------------------------------------------------------------- hộp thoại thật (Tk ẩn)

try:
    import tkinter as tk
    import customtkinter as ctk
except Exception:  # noqa: BLE001
    tk = ctk = None


class FakeApp:
    def __init__(self):
        pass


@unittest.skipIf(ctk is None, "không có customtkinter")
class DialogTest(unittest.TestCase):
    def setUp(self):
        try:
            self.root = ctk.CTk()
        except Exception as exc:  # noqa: BLE001
            self.skipTest(str(exc))
        self.root.withdraw()
        root = self.root
        root._license = FakeLic()
        root._songs = []
        root._ghost_button = lambda parent, text, cmd, icon_name=None, **kw: ctk.CTkButton(  # noqa: E731
            parent, text=text, command=cmd, width=kw.get("width", 100))
        root._primary_button = root._ghost_button
        root._open_url = mock.Mock()
        self.qrs = []
        self.patches = [mock.patch.object(market_page, "qr_image", side_effect=lambda p: self.qrs.append(p) or None),
                        mock.patch.object(market_page, "icon", return_value=None),
                        mock.patch.object(market_page, "POLL_MS", 10 ** 8, create=True)]
        for p in self.patches:
            p.start()
        self.page = types.SimpleNamespace(app=root, client=mock.Mock(), reload=mock.Mock(), _on_order_changed=mock.Mock(),
                                          winfo_toplevel=lambda: root)
        self.paid = []

    def tearDown(self):
        for p in self.patches:
            p.stop()
        try:
            self.root.destroy()
        except Exception:  # noqa: BLE001
            pass

    def dialog(self, first_order):
        self.page.client.buy = mock.Mock(return_value=first_order)
        self.page.winfo_toplevel = lambda: self.root
        dlg = market_page.BuyDialog.__new__(market_page.BuyDialog)
        # dựng bằng __init__ thật nhưng master = root
        page = types.SimpleNamespace(**self.page.__dict__)
        page.app = self.root
        with mock.patch.object(market_page.BuyDialog, "_schedule_poll", lambda s: None):
            dlg = market_page.BuyDialog.__new__(market_page.BuyDialog)
            market_page.BuyDialog.__init__(dlg, page_wrapper(page, self.root), {"id": 7, "title": "T", "uploader": "u",
                                                                               "price": 20000},
                                           lambda s, o: self.paid.append(o))
            dlg._on_created(first_order, None)
            if dlg.winfo_exists():
                dlg._busy = False
                dlg._sync_buttons()
        return dlg

    def labels(self, dlg):
        out = []

        def walk(w):
            for c in w.winfo_children():
                if isinstance(c, ctk.CTkLabel):
                    out.append(c.cget("text"))
                walk(c)
        walk(dlg._body)
        return out

    def copy_buttons(self, dlg):
        return [c for c in dlg._body.winfo_children() if isinstance(c, ctk.CTkButton)]

    def pending(self, **kw):
        pay = {"bank": "MB", "account_number": ACCT, "account_name": "SKY", "amount": 20000, "content": CONTENT,
               "qr": server_qr(20000), "auto": True}
        return {"id": 1, "kind": "sheet", "sheet_id": 7, "status": "pending", "amount": 20000, "payment": pay, **kw}

    def test_part_paid_amount_qr_copy(self):
        dlg = self.dialog(self.pending(amount_received=15000, amount_missing=5000))
        self.assertEqual(self.qrs[-1], server_qr(5000))
        labels = " | ".join(self.labels(dlg))
        self.assertIn(market_page.fmt_vnd(5000), labels)
        self.assertIn(market_page.fmt_vnd(15000), labels)
        self.assertNotIn(market_page.fmt_vnd(20000) + " |", labels + " |")
        copied = []
        for b in self.copy_buttons(dlg):
            b.invoke()
            copied.append(dlg.clipboard_get())
        self.assertIn("5000", copied)
        self.assertNotIn("20000", copied)
        dlg.destroy()

    def test_nothing_received_server_qr_untouched(self):
        for extra in ({}, {"amount_received": 0, "amount_missing": 20000}, {"amount_received": None, "amount_missing": None}):
            self.qrs.clear()
            dlg = self.dialog(self.pending(**extra))
            self.assertEqual(self.qrs[-1], server_qr(20000), extra)
            dlg.destroy()

    def test_bad_missing_no_wrong_qr(self):
        for received, missing in ((20000, 0), (25000, 0), (15000, -5000), (15000, 30000), (15000, None), (15000, "x"),
                                  (-5, 5000), (15000, 0)):
            self.qrs.clear()
            o = self.pending(amount_received=received, amount_missing=missing)
            try:
                dlg = self.dialog(o)
            except Exception as exc:  # noqa: BLE001
                self.fail(f"văng {exc!r} với {received}/{missing}")
            for qr in self.qrs:
                amt = int(dict(fields(qr)).get("54", "0"))
                self.assertTrue(0 < amt <= 20000, (received, missing, "QR sai số tiền", amt))
            dlg.destroy()

    def test_money_arrives_while_open(self):
        dlg = self.dialog(self.pending())
        self.assertEqual(self.qrs[-1], server_qr(20000))
        dlg._on_polled(self.pending(amount_received=15000, amount_missing=5000), None)
        self.assertEqual(self.qrs[-1], server_qr(5000))
        self.assertIn(market_page.fmt_vnd(15000), " ".join(self.labels(dlg)))
        dlg._on_polled(self.pending(amount_received=18000, amount_missing=2000), None)
        self.assertEqual(self.qrs[-1], server_qr(2000))
        held = {**self.pending(), "status": "held"}
        dlg._on_polled(held, None)
        self.assertEqual(len(self.paid), 1)

    def test_status_text_never_says_paid_unless_owned(self):
        for st in ("cancelled", "refund", "refunded", "weird", "done", "unknown"):
            dlg = self.dialog({**self.pending(), "status": st, "claim_rejected_at": 5})
            self.assertEqual(self.paid, [], st)
            txt = dlg._msg.cget("text")
            self.assertNotIn(i18n.t("mk_confirmed"), txt)
            for w in ("thanh toán xong", "tiền đã về", "payment arrived", "paid"):
                self.assertNotIn(w, txt.lower(), (st, txt))
            dlg.destroy()
        for st in OWNED:
            self.paid.clear()
            dlg = self.dialog({**self.pending(), "status": st})
            self.assertEqual(len(self.paid), 1, st)

    def test_cancel_button_waits(self):
        now = time.time()
        for ca, enabled in ((None, True), (now - 100, True), (now + 10_000, False), (0, True)):
            dlg = self.dialog(self.pending(claimed_at=int(now) - 50, cancel_after=ca))
            self.assertEqual(dlg._cancel_btn.cget("state") == "normal", enabled, ca)
            dlg.destroy()
        dlg = self.dialog(self.pending())   # JSON cũ
        self.assertEqual(dlg._cancel_btn.cget("state"), "normal")
        dlg.destroy()


def page_wrapper(page, root):
    """BuyDialog dùng page.app / page.client / page.reload / page._on_order_changed; master của hộp thoại = page.app."""
    ns = types.SimpleNamespace(app=root, client=page.client, reload=page.reload,
                               _on_order_changed=page._on_order_changed, winfo_toplevel=lambda: root)
    return ns


# ---------------------------------------------------------------- i18n

class I18nTest(unittest.TestCase):
    def new_keys(self):
        old = subprocess.run(["git", "show", "HEAD:i18n.py"], cwd=ROOT, capture_output=True).stdout.decode("utf-8")
        ns = {}
        exec(compile(old, "old_i18n", "exec"), ns)  # noqa: S102 (mã của repo ở HEAD)
        return [k for k in i18n.STRINGS if k not in ns["STRINGS"]]

    @staticmethod
    def holders(s):
        return sorted(f[1] for f in string.Formatter().parse(s) if f[1] is not None)

    def test_new_keys_both_languages_same_placeholders(self):
        keys = self.new_keys()
        self.assertGreaterEqual(len(keys), 9)
        for k in keys:
            vi, en = i18n.STRINGS[k]
            self.assertTrue(vi.strip() and en.strip(), k)
            self.assertEqual(self.holders(vi), self.holders(en), k)
            self.assertNotEqual(vi, en, k) if len(vi) > 25 else None

    def test_all_keys_used_by_page_exist_and_format(self):
        src = (ROOT / "market_page.py").read_text(encoding="utf-8")
        used = set(re.findall(r'\bt\("((?:mk|com|account)_[a-z_]+)"', src))
        for k in used:
            self.assertIn(k, i18n.STRINGS, k)
        for lang in ("vi", "en"):
            i18n.set_language(lang)
            try:
                for k in self.new_keys():
                    kw = {h: "X" for h in self.holders(i18n.STRINGS[k][0])}
                    self.assertIn("X" if kw else i18n.STRINGS[k][0 if lang == "vi" else 1][:3], i18n.t(k, **kw) or "X")
            finally:
                i18n.set_language("vi")


# ---------------------------------------------------------------- vòng thử lại (retest)

BAD_NUMS = (float("nan"), float("inf"), float("-inf"), "5000", "x", True, False, -5, -1e30, [], {}, None)


@unittest.skipIf(ctk is None, "không có customtkinter")
class RetestDialog(DialogTest):
    """Dùng lại khung dựng hộp thoại của DialogTest (bỏ các test cũ kế thừa bằng cách không chạy chúng ở đây)."""

    def shown_money(self, dlg):
        return " | ".join(self.labels(dlg))

    def test_mismatch_no_qr_no_amount(self):
        for kw in ({"amount_received": 15000, "amount_missing": 4000}, {"amount_received": 15000, "amount_missing": None},
                   {"amount_received": 15000, "amount_missing": 0}, {"amount_received": 15000, "amount_missing": -5000},
                   {"amount_received": 15000, "amount_missing": 30000}, {"amount_received": 15000},
                   {"amount_received": 15000, "amount_missing": float("nan")}):
            self.qrs.clear()
            dlg = self.dialog(self.pending(**kw))
            self.assertEqual(self.qrs, [], kw)
            shown = self.shown_money(dlg)
            self.assertNotIn(market_page.fmt_vnd(20000), shown, kw)
            copied = []
            for b in self.copy_buttons(dlg):
                b.invoke()
                copied.append(dlg.clipboard_get())
            self.assertEqual(sorted(copied), sorted([ACCT, CONTENT]), kw)
            self.assertIn(i18n.t("mk_part_unclear", got=market_page.fmt_vnd(15000)), dlg._msg.cget("text"), kw)
            # poll sau với số khớp → số + QR đúng quay lại
            dlg._on_polled(self.pending(amount_received=15000, amount_missing=5000), None)
            self.assertEqual(self.qrs[-1], server_qr(5000))
            self.assertIn(market_page.fmt_vnd(5000), self.shown_money(dlg))
            dlg.destroy()

    def test_bad_numbers_everywhere(self):
        for field in ("amount_received", "amount_missing", "cancel_after", "claim_rejected_at", "amount"):
            for bad in BAD_NUMS:
                o = self.pending(claimed_at=int(time.time()) - 5)
                o[field] = bad
                try:
                    dlg = self.dialog(o)
                    self.assertTrue(dlg.winfo_exists())
                    dlg.destroy()
                except Exception as exc:  # noqa: BLE001
                    self.fail(f"{field}={bad!r}: {exc!r}")
        # đơn huỷ: trường coi như vắng → chỉ «đơn đã huỷ», không báo bị từ chối / đang giữ tiền
        for field in ("claim_rejected_at", "amount_received"):
            for bad in (float("nan"), float("inf"), "x", True, -5, False):
                o = {**self.pending(), "status": "cancelled", field: bad}
                dlg = self.dialog(o)
                txt = dlg._msg.cget("text")
                self.assertEqual(txt, i18n.t("mk_order_cancelled"), (field, bad, txt))
                dlg.destroy()

    def test_claim_keeps_part_state(self):
        dlg = self.dialog(self.pending(amount_received=15000, amount_missing=5000))
        claimed = self.pending(amount_received=15000, amount_missing=5000, claimed_at=int(time.time()),
                               cancel_after=time.time() + 10_000)
        self.qrs.clear()
        dlg._on_claimed(claimed, None)
        shown = self.shown_money(dlg)
        self.assertIn(market_page.fmt_vnd(15000), shown)
        self.assertIn(market_page.fmt_vnd(5000), shown)
        self.assertNotIn(market_page.fmt_vnd(20000), shown)
        self.assertEqual(self.qrs[-1] if self.qrs else server_qr(5000), server_qr(5000))
        self.assertNotIn(market_page.fmt_vnd(20000), dlg._claim_btn.cget("text"))
        self.assertIn(market_page.fmt_vnd(5000), dlg._msg.cget("text"))


class RetestPage(unittest.TestCase, PageHarness):
    def render(self, o):
        i18n.set_language("vi")
        p = self.make([o])
        p._dl_btn = mock.Mock()
        p._order_row = mock.Mock()
        p._confirm_btn = mock.Mock()
        p._status = mock.Mock()
        with mock.patch.object(market_page, "icon", return_value=None):
            p._render_extra(p._selected)
        return p

    def test_pay_button_not_full_price_when_part_paid(self):
        full = market_page.fmt_vnd(20000)
        p = self.render(order("pending", amount_received=15000, amount_missing=5000))
        texts = [c.kwargs.get("text") for c in p._dl_btn.configure.call_args_list if "text" in c.kwargs]
        self.assertTrue(texts)
        for tx in texts:
            self.assertNotIn(full, tx, "nút trả tiền vẫn ghi cả giá đơn khi đã trả một phần")

    def test_bad_numbers_page(self):
        for field in ("amount_received", "amount_missing", "cancel_after", "claim_rejected_at"):
            for bad in BAD_NUMS:
                for st in ("pending", "cancelled"):
                    o = order(st, claimed_at=1_800_000_000)
                    o[field] = bad
                    try:
                        self.render(o)
                    except Exception as exc:  # noqa: BLE001
                        self.fail(f"{field}={bad!r} {st}: {exc!r}")
        p = self.render(order("cancelled", claim_rejected_at=float("nan")))
        self.assertNotIn(i18n.t("mk_can_rebuy"), p._status.configure.call_args.kwargs["text"])

    def test_cancelled_with_money_visible_and_rebuy_warns(self):
        o = order("cancelled", amount_received=8000, claim_rejected_at=1_800_000_000, note="Không thấy tiền")
        p = self.render(o)
        txt = p._status.configure.call_args.kwargs["text"]
        self.assertIn("Không thấy tiền", txt)
        self.assertIn(market_page.fmt_vnd(8000), txt)
        # mua lại: phải cảnh báo tiền đang giữ trước khi mở hộp mua (đặt đơn mới)
        p.client = types.SimpleNamespace()
        with mock.patch.object(market_page, "BuyDialog") as dlg, \
                mock.patch.object(market_page.messagebox, "askyesno", return_value=False) as ask, \
                mock.patch.object(market_page.messagebox, "showwarning") as warn, \
                mock.patch.object(market_page.messagebox, "showinfo") as info:
            p._download()
            warned = ask.called or warn.called or info.called
            self.assertTrue(warned or not dlg.called, "mua lại sau đơn huỷ còn giữ tiền: không cảnh báo mà mở thẳng hộp mua")

    def test_cancelled_with_money_stays_after_dialog_close(self):
        o = order("cancelled", amount_received=8000)
        p = self.render(o)
        p._on_order_changed(p._selected, o)
        self.assertIn(7, p._orders, "đơn huỷ còn giữ tiền biến mất khỏi trang sau khi đóng hộp thoại")

    def test_hidden_bought_sheet_reachable(self):
        # Desktop không có danh sách «đơn đã mua»: sheet đã mua nhưng ẩn không nằm trong danh sách trang → không có đường tải.
        src = (ROOT / "market_page.py").read_text(encoding="utf-8")
        self.assertTrue(re.search(r"orders\(\)|sheet_orders\(\)", src))
        self.fail("Chưa thấy danh sách đơn đã mua trong app: sheet đã mua bị ẩn / gỡ khỏi danh sách công khai thì không tải được từ app "
                  "(chỉ còn trang web).") if not hasattr(market_page.MarketPage, "_render_orders") else None


if __name__ == "__main__":
    unittest.main()

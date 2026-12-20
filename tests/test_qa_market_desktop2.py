"""
QA độc lập F24 T53 (vòng 3): «Đơn đã mua», «Thanh toán tiếp», đơn huỷ còn giữ tiền, đã báo CK chưa nhận gì.
MarketPage thật trên cửa sổ Tk ẩn, client giả (không mạng). Chạy: python -m unittest tests.test_qa_market_desktop2 -v
"""

import subprocess
import sys
import threading
import time
import tkinter as tk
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
from community_client import CommunityError  # noqa: E402

try:
    import customtkinter as ctk
except Exception:  # noqa: BLE001
    ctk = None

BIN, ACCT, CONTENT = "970422", "0123456789", "SKMABCD1234"
MAIN = threading.get_ident()
_ROOT = None


def server_qr(amount):
    return payments.vietqr_payload(BIN, ACCT, amount, CONTENT)


class Lic:
    def __init__(self, token="tokA", username="me"):
        self.token, self.username = token, username
        self.server_url = "http://127.0.0.1:1"
        self.device_id = "d" * 32

    @property
    def logged_in(self):
        return bool(self.token)


def pay(amount=20000, **kw):
    return {"bank": "MB", "account_number": ACCT, "account_name": "SKY", "amount": amount, "content": CONTENT,
            "qr": server_qr(amount), "auto": True, **kw}


def od(id, status="pending", sheet_id=7, kind="sheet", **kw):
    o = {"id": id, "kind": kind, "sheet_id": sheet_id, "status": status, "amount": 20000, "title": f"Bài {id}",
         "creator": "cr"}
    if status == "pending":
        o["payment"] = pay()
    o.update(kw)
    return o


class FakeClient:
    web_url = "http://x"
    orders_url = "http://x/#/orders"

    def __init__(self, orders=None):
        self.orders_list = orders if orders is not None else []
        self.calls = []
        self.threads = []
        self.gate = None
        self.fail = None
        self.by_id = {}
        self.buy_result = None

    def _rec(self, name, *a):
        self.calls.append((name, *a))
        self.threads.append((name, threading.get_ident()))

    def orders(self):
        self._rec("orders")
        snap = list(self.orders_list)   # câu trả lời theo lúc hỏi (tài khoản lúc đó)
        if self.gate:
            self.gate.wait(5)
        if self.fail:
            raise self.fail
        return snap

    def sheet_orders(self):
        from community_client import orders_by_sheet
        return orders_by_sheet(self.orders())

    def order(self, oid):
        self._rec("order", oid)
        for o in self.orders_list:
            if o["id"] == oid:
                return self.by_id.get(oid, o)
        raise CommunityError("not_found")

    def buy(self, sid):
        self._rec("buy", sid)
        return self.buy_result or od(99, sheet_id=sid)

    def claim(self, oid):
        self._rec("claim", oid)
        return self.by_id[oid]

    def cancel(self, oid):
        self._rec("cancel", oid)
        return self.by_id[oid]

    def download(self, sid, folder, paid=False):
        self._rec("download", sid, paid)
        time.sleep(0.15)
        return Path(f"sheet{sid}.json")

    def detail(self, sid):
        return {"sheet": {}, "events": []}

    full_detail = detail

    def names(self, name):
        return [c for c in self.calls if c[0] == name]


@unittest.skipIf(ctk is None, "không có customtkinter")
class Base(unittest.TestCase):
    def setUp(self):
        i18n.set_language("vi")
        global _ROOT
        try:
            if _ROOT is None:
                _ROOT = ctk.CTk()   # một cửa sổ cho cả module: ảnh icon() được cache gắn với cửa sổ đầu tiên
                _ROOT.withdraw()
        except Exception as exc:  # noqa: BLE001
            self.skipTest(str(exc))
        self.root = _ROOT
        for w in list(self.root.winfo_children()):
            w.destroy()
        r = self.root
        r._license = Lic()
        r.settings = {}
        r._songs = []
        r._show_page = mock.Mock()
        r._load_library = mock.Mock()
        r._open_url = mock.Mock()
        r._card = lambda m, **kw: ctk.CTkFrame(m, **kw)

        def header(m, title, desc=None, icon_name=None):
            h = ctk.CTkFrame(m)
            h.sub = ctk.CTkLabel(h, text="")
            h.tools = ctk.CTkFrame(h)
            return h
        r._page_header = header
        r._ghost_button = lambda m, text, cmd, icon_name=None, icon_color=None, **kw: ctk.CTkButton(
            m, text=text, command=cmd, **{k: v for k, v in kw.items() if k in ("width", "height", "fg_color")})
        r._outline_button = lambda m, text, cmd, color=None, icon_name=None, **kw: ctk.CTkButton(
            m, text=text, command=cmd, **{k: v for k, v in kw.items() if k in ("width", "height")})
        r._primary_button = lambda m, text, cmd, icon_name=None, **kw: ctk.CTkButton(
            m, text=text, command=cmd, **{k: v for k, v in kw.items() if k in ("width", "height", "fg_color")})
        self.patches = [mock.patch.object(market_page, "qr_image", side_effect=self._qr_image)]
        self.qrs = []
        self.violations = []
        self._wrap_threads()
        for p in self.patches:
            p.start()
        self.page = market_page.MarketPage(r, r)
        self.page.client = FakeClient()
        self.page._fetch = lambda *_a, **_k: None          # không tải danh sách công khai
        self.page.stop_preview = lambda: None
        self.page._render_detail = lambda: self.page._render_extra(self.page._selected)
        self.page._render_list = lambda: None
        self.page._selected = {"id": 7, "title": "Bài 7", "uploader": "cr", "price": 20000, "downloads": 0,
                               "likes": 0, "duration": 10, "artist": "", "notes": 5, "category": "", "difficulty": 1,
                               "description": "", "verified": True, "created_at": 1_800_000_000, "updated_at": 1_800_000_000, "price_label": "", "rating": None, "ratings": 0, "comments": 0}
        self.page._items = [self.page._selected]

    def _qr_image(self, p):
        self.qrs.append(p)
        return None

    def _wrap_threads(self):
        """Mọi lệnh Tk từ luồng khác luồng chính được ghi lại."""
        viol = self.violations

        def guard(fn, name):
            def inner(*a, **k):
                if threading.get_ident() != MAIN:
                    viol.append(name)
                return fn(*a, **k)
            return inner
        for cls, names in ((ctk.CTkLabel, ("configure",)), (ctk.CTkButton, ("configure",)),
                           (tk.Misc, ("after", "after_idle", "winfo_exists"))):
            for n in names:
                p = mock.patch.object(cls, n, guard(getattr(cls, n), f"{cls.__name__}.{n}"))
                self.patches.append(p)

    def tearDown(self):
        for p in reversed(self.patches):
            try:
                p.stop()
            except RuntimeError:
                pass
        for w in list(self.root.winfo_children()):
            try:
                w.destroy()
            except Exception:  # noqa: BLE001
                pass

    # ---- tiện ích
    def pump(self, cond=None, secs=4.0):
        end = time.time() + secs
        while time.time() < end:
            self.root.update()
            self.page._poll()
            dlg = self.page._buy
            if dlg is not None and dlg.winfo_exists():
                dlg._drain_now = True
            if cond and cond():
                return True
            time.sleep(0.02)
        return cond() if cond else True

    def texts(self, w):
        out = []

        def walk(x):
            for c in x.winfo_children():
                if isinstance(c, (ctk.CTkLabel, ctk.CTkButton)):
                    try:
                        out.append(c.cget("text"))
                    except Exception:  # noqa: BLE001
                        pass
                walk(c)
        walk(w)
        return out

    def buttons(self, w, text=None):
        out = []

        def walk(x):
            for c in x.winfo_children():
                if isinstance(c, ctk.CTkButton) and (text is None or c.cget("text") == text):
                    out.append(c)
                walk(c)
        walk(w)
        return out

    def open_orders(self, orders, wait=True):
        self.page.client.orders_list = orders
        self.page.open_orders()
        if wait:
            self.assertTrue(self.pump(lambda: self.page._history is not None and not self.page._history_loading))

    def scroll_text(self):
        return "\n".join(self.texts(self.page._orders_scroll))

    def dialog_text(self, dlg):
        return "\n".join(self.texts(dlg))


# ---------------------------------------------------------------- 2. danh sách «Đơn đã mua»

class OrdersListTest(Base):
    def orders(self):
        return [
            od(1, "held", sheet_id=7, can_download=True, creator="c1"),                 # sheet ẩn nhưng tải được
            od(2, "released", sheet_id=8, can_download=False, amount=30000),              # không tải được
            od(3, "pending", sheet_id=9, amount_received=5000, amount_missing=15000),
            od(4, "cancelled", sheet_id=10, amount_received=8000, claim_rejected_at=1_800_000_000,
               note="Không thấy tiền <b>x</b>"),
            od(5, "held", sheet_id=11, kind="bounty", can_download=True),                # thưởng có sheet
            od(6, "held", sheet_id=None, kind="bounty"),                                 # thưởng chưa có sheet
            od(7, "done", sheet_id=None, kind="package"),
            od(8, "refund", sheet_id=12), od(9, "refunded", sheet_id=13), od(10, "weird", sheet_id=14),
        ]

    def test_content_and_download_buttons(self):
        self.open_orders(self.orders())
        txt = self.scroll_text()
        for needle in ("Bài 1", "Bài 4", market_page.fmt_vnd(20000), market_page.fmt_vnd(30000),
                       market_page.fmt_vnd(8000), "Không thấy tiền <b>x</b>", market_page.fmt_vnd(5000),
                       market_page.fmt_vnd(15000)):
            self.assertIn(needle, txt)
        dl = self.buttons(self.page._orders_scroll, i18n.t("com_download"))
        self.assertEqual(len(dl), 2, "chỉ đơn 1 (sheet ẩn) và đơn 5 (thưởng có sheet) có nút tải")
        pay_btns = [b for b in self.buttons(self.page._orders_scroll)
                    if b.cget("text").startswith("Thanh toán tiếp") or b.cget("text") == i18n.t("mk_view_order")]
        self.assertEqual(len(pay_btns), 1)
        self.assertEqual(self.page.client.names("download"), [])

    def test_double_click_downloads_once_off_thread(self):
        self.open_orders(self.orders())
        btn = self.buttons(self.page._orders_scroll, i18n.t("com_download"))[0]
        btn.invoke()
        btn2 = [b for b in self.buttons(self.page._orders_scroll)][0]  # nút hiện tại (đã vẽ lại)
        for b in self.buttons(self.page._orders_scroll):
            if b.cget("text") in (i18n.t("com_download"), i18n.t("com_downloading")):
                try:
                    b.invoke()
                except Exception:  # noqa: BLE001
                    pass
        self.page._order_download(self.orders()[0])
        self.page._order_download(self.orders()[0])
        self.assertTrue(self.pump(lambda: bool(self.page.client.names("download")) and 7 not in self.page._busy_ids))
        self.assertEqual([c for c in self.page.client.names("download") if c[1] == 7], [("download", 7, True)])
        t_dl = [th for n, th in self.page.client.threads if n == "download"]
        self.assertNotEqual(t_dl[0], MAIN)
        self.assertEqual(self.violations, [])

    def test_states(self):
        # đang tải
        self.page.client.gate = threading.Event()
        self.page.open_orders()
        self.assertIn(i18n.t("com_loading"), self.scroll_text())
        self.page.client.gate.set()
        self.assertTrue(self.pump(lambda: self.page._history is not None))
        self.assertIn(i18n.t("mk_orders_empty"), self.scroll_text())
        # lỗi + thử lại
        self.page.client.fail = CommunityError("network")
        self.page._history = None
        self.page.load_orders()
        self.assertTrue(self.pump(lambda: self.page._history_error is not None))
        retry = self.buttons(self.page._orders_scroll, i18n.t("mk_orders_retry"))
        self.assertEqual(len(retry), 1)
        self.page.client.fail = None
        self.page.client.orders_list = [od(1, "held", can_download=True)]
        retry[0].invoke()
        self.assertTrue(self.pump(lambda: bool(self.page._history)))
        self.assertIn("Bài 1", self.scroll_text())
        self.assertEqual(self.violations, [])

    def test_signed_out(self):
        self.root._license.token = ""
        self.page.open_orders()
        self.pump()
        self.assertIn(i18n.t("mk_orders_login"), self.scroll_text())
        self.assertEqual(self.page.client.names("orders"), [])

    def test_account_change_clears_and_drops_late_answer(self):
        self.page.client.gate = threading.Event()
        self.page.client.orders_list = [od(1, "held", can_download=True, title="CUA-A")]
        self.page.open_orders()                       # câu hỏi của tài khoản A đang treo
        self.pump(secs=0.3)
        self.root._license.token = "tokB"             # đổi tài khoản
        self.page.client.orders_list = []             # tài khoản B không có đơn nào
        self.page._check_account()
        self.assertEqual(self.page._orders, {})
        self.assertNotIn("CUA-A", self.scroll_text())
        self.page.client.gate.set()
        self.pump(secs=1.5)
        self.assertNotIn("CUA-A", self.scroll_text())
        self.assertFalse(any(o.get("title") == "CUA-A" for o in (self.page._history or [])))
        # cũng khi đăng xuất ngay lúc có dữ liệu
        self.page.client.gate = None
        self.page.client.orders_list = [od(1, "held", can_download=True, title="CUA-B")]
        self.page.load_orders()
        self.assertTrue(self.pump(lambda: bool(self.page._history)))
        self.root._license.token = ""
        self.page._check_account()
        self.assertIsNone(self.page._history)
        self.assertIn(i18n.t("mk_orders_login"), self.scroll_text())

    def test_download_result_of_old_account_not_shown(self):
        self.open_orders([od(1, "held", can_download=True)])
        self.page._order_download(od(1, "held", can_download=True))
        self.root._license.token = "tokB"
        self.page._check_account()
        self.pump(lambda: 7 not in self.page._busy_ids, secs=2)
        self.assertEqual(self.page._history_msg, ("", ""))


# ---------------------------------------------------------------- 3 + 4 + 5. hộp thoại

class DialogFlowTest(Base):
    def run_dialog(self, sheet_orders, order_id=None, first=None, patch_ask=None):
        self.page.client.orders_list = sheet_orders
        s = {"id": 7, "title": "Bài 7", "uploader": "cr", "price": 20000}
        self.page._open_buy(s, order_id=order_id)
        return self.page._buy

    def settle(self, dlg, cond=None, secs=3):
        def done():
            return (not dlg.winfo_exists()) or (cond() if cond else not dlg._busy)
        return self.pump(done, secs)

    def test_continue_opens_exact_order_never_buys(self):
        old, new = od(1, "pending", amount=20000), od(2, "pending", amount=25000)
        dlg = self.run_dialog([new, old], order_id=1)       # 2 đơn chờ cùng 1 sheet, bấm đơn 1
        self.settle(dlg, lambda: dlg.order is not None)
        self.assertEqual(dlg.order["id"], 1)
        self.assertEqual(self.page.client.names("order"), [("order", 1)])
        self.assertEqual(self.page.client.names("buy"), [])
        self.assertEqual(self.qrs[-1], server_qr(20000))
        dlg.destroy()

    def test_continue_but_now_held_or_cancelled_shows_true_state(self):
        o = od(1, "pending")
        self.page.client.by_id[1] = od(1, "cancelled")
        dlg = self.run_dialog([o], order_id=1)
        self.settle(dlg, lambda: dlg.order is not None)
        self.assertEqual(dlg.order["status"], "cancelled")
        self.assertIn(i18n.t("mk_order_cancelled"), dlg.winfo_exists() and dlg._msg.cget("text"))
        self.assertEqual(self.page.client.names("buy"), [])
        dlg.destroy()
        # đơn đã trả
        paid = []
        self.page.client.by_id[1] = od(1, "held", can_download=True)
        s = {"id": 7, "title": "T", "uploader": "cr", "price": 20000}
        self.page._on_paid = lambda s, o: paid.append(o)
        self.page.client.orders_list = [o]
        self.page._buy = None
        self.page._open_buy(s, order_id=1)
        self.pump(lambda: bool(paid))
        self.assertEqual(len(paid), 1)
        self.assertEqual(self.page.client.names("buy"), [])

    def test_continue_owned_through_other_order(self):
        pending, held = od(1, "pending"), od(2, "held", can_download=True)
        dlg = self.run_dialog([held, pending], order_id=1)
        self.settle(dlg, lambda: bool(self.page.client.names("orders")) and not dlg._busy)
        self.assertIn(i18n.t("mk_already_bought"), dlg._msg.cget("text"))
        self.assertEqual(self.page.client.names("buy"), [])
        self.assertEqual(self.page.client.names("order"), [])
        dlg.destroy()

    def test_click_continue_in_list_opens_that_order(self):
        o1, o2 = od(1, "pending", sheet_id=7), od(2, "pending", sheet_id=7, amount=25000)
        self.open_orders([o2, o1])
        btns = [b for b in self.buttons(self.page._orders_scroll) if b.cget("text").startswith("Thanh toán tiếp")]
        self.assertEqual(len(btns), 2)
        btns[1].invoke()                     # thẻ của đơn 1 (cũ hơn, ở dưới)
        dlg = self.page._buy
        self.settle(dlg, lambda: dlg.order is not None)
        self.assertEqual(dlg.order["id"], 1)
        self.assertEqual(self.page.client.names("buy"), [])
        dlg.destroy()

    # ---- 4. tiền đang giữ
    def held_orders(self):
        return [od(2, "cancelled", claim_rejected_at=1_800_000_000, note="r"),            # mới, bị từ chối, không tiền
                od(1, "cancelled", amount_received=8000)]                                 # cũ, web giữ 8000

    def test_older_money_not_hidden_by_newer_rejected(self):
        from community_client import orders_by_sheet
        best = orders_by_sheet(self.held_orders())[7]
        self.assertEqual(best["id"], 1)
        self.page._orders = {7: best}

    def test_warning_before_every_new_order(self):
        for restart in (False, True):
            for answer in (False, True):
                self.page.client = FakeClient(self.held_orders())
                self.page._buy = None
                self.page._orders = {}
                if not restart:
                    self.page._orders = market_page.orders_by_sheet(self.held_orders())
                asks = []
                with mock.patch.object(market_page.messagebox, "askyesno",
                                       side_effect=lambda *a, **k: asks.append(a) or answer):
                    self.page._download()
                    dlg = self.page._buy
                    if dlg is not None and dlg.winfo_exists():
                        self.settle(dlg, lambda: bool(self.page.client.names("buy")) or not dlg.winfo_exists(), 3)
                    self.pump(secs=0.3)
                self.assertGreaterEqual(len(asks), 1, (restart, answer))
                self.assertIn(market_page.fmt_vnd(8000), " ".join(map(str, asks[0])))
                self.assertEqual(len(self.page.client.names("buy")), 1 if answer else 0, (restart, answer))
                if self.page._buy is not None and self.page._buy.winfo_exists():
                    self.page._buy.destroy()

    def test_double_click_at_most_one_order(self):
        self.page.client = FakeClient(self.held_orders())
        self.page._orders = market_page.orders_by_sheet(self.held_orders())
        with mock.patch.object(market_page.messagebox, "askyesno", return_value=True):
            self.page._download()
            self.page._download()
            dlg = self.page._buy
            self.settle(dlg, lambda: bool(self.page.client.names("buy")), 3)
            self.page._download()
            self.pump(secs=0.5)
        self.assertEqual(len(self.page.client.names("buy")), 1)

    def test_failed_orders_read_places_none(self):
        self.page.client = FakeClient([])
        self.page.client.fail = CommunityError("network")
        self.page._orders = {}
        self.page._download()
        dlg = self.page._buy
        self.settle(dlg, lambda: not dlg._busy, 3)
        self.assertEqual(self.page.client.names("buy"), [])
        self.assertIn(i18n.t("com_err_network"), dlg._msg.cget("text"))
        dlg.destroy()

    def test_normal_purchase_unchanged(self):
        self.page.client = FakeClient([])
        self.page.client.buy_result = od(5, "pending", sheet_id=7)
        self.page._orders = {}
        with mock.patch.object(market_page.messagebox, "askyesno") as ask:
            self.page._download()
            dlg = self.page._buy
            self.settle(dlg, lambda: dlg.order is not None)
            ask.assert_not_called()
        self.assertEqual(len(self.page.client.names("buy")), 1)
        self.assertEqual(self.qrs[-1], server_qr(20000))
        self.assertIn(market_page.fmt_vnd(20000), self.dialog_text(dlg))
        dlg.destroy()

    def test_old_server_json(self):
        old = {"id": 5, "kind": "sheet", "sheet_id": 7, "status": "pending", "amount": 20000, "title": "x",
               "payment": pay(), "claimed_at": None}
        self.page.client = FakeClient([])
        self.page.client.buy_result = old
        self.page._orders = {}
        self.page._download()
        dlg = self.page._buy
        self.settle(dlg, lambda: dlg.order is not None)
        self.assertEqual(self.qrs[-1], server_qr(20000))
        dlg.destroy()

    # ---- 5. đã báo CK, chưa nhận gì
    def test_claimed_nothing_received_hides_pay_until_asked(self):
        o = od(1, "pending", claimed_at=int(time.time()) - 60, cancel_after=time.time() + 5000)
        self.page.client.by_id[1] = o
        dlg = self.run_dialog([o], order_id=1)
        self.settle(dlg, lambda: dlg.order is not None)
        txt = self.dialog_text(dlg)
        self.assertEqual(self.qrs, [])
        for secret in (ACCT, market_page.fmt_vnd(20000), "SKY"):
            self.assertNotIn(secret, txt)
        self.assertIn(i18n.t("mk_show_pay").strip(), txt)
        self.buttons(dlg._body, i18n.t("mk_show_pay"))[0].invoke()
        self.assertEqual(self.qrs[-1], server_qr(20000))
        self.assertIn(ACCT, self.dialog_text(dlg))
        dlg.destroy()

    def test_claimed_then_part_money_shows_missing_and_qr(self):
        o = od(1, "pending", claimed_at=int(time.time()) - 60)
        dlg = self.run_dialog([o], order_id=1)
        self.settle(dlg, lambda: dlg.order is not None)
        self.assertEqual(self.qrs, [])
        dlg._on_polled({**o, "amount_received": 15000, "amount_missing": 5000}, None)
        self.assertEqual(self.qrs[-1], server_qr(5000))
        txt = "\n".join(self.texts(dlg._body))
        self.assertIn(market_page.fmt_vnd(5000), txt)
        self.assertIn(market_page.fmt_vnd(15000), txt)
        self.assertNotIn(market_page.fmt_vnd(20000), txt)
        dlg.destroy()


# ---------------------------------------------------------------- 6. i18n

class I18nTest(unittest.TestCase):
    def test_keys(self):
        import string
        old = subprocess.run(["git", "show", "HEAD:i18n.py"], cwd=ROOT, capture_output=True).stdout.decode("utf-8")
        ns = {}
        exec(compile(old, "old_i18n", "exec"), ns)  # noqa: S102
        new = [k for k in i18n.STRINGS if k not in ns["STRINGS"]]
        self.assertGreaterEqual(len(new), 15)
        hold = lambda s: sorted(f[1] for f in string.Formatter().parse(s) if f[1] is not None)  # noqa: E731
        for k in new:
            vi, en = i18n.STRINGS[k]
            self.assertTrue(vi.strip() and en.strip(), k)
            self.assertEqual(hold(vi), hold(en), k)
        src = (ROOT / "market_page.py").read_text(encoding="utf-8")
        import re
        for k in set(re.findall(r'\bt\("((?:mk|com)_[a-z_]+)"', src)):
            self.assertIn(k, i18n.STRINGS, k)
            vi, en = i18n.STRINGS[k]
        for k in set(re.findall(r'\bt\("((?:mk|com)_[a-z_]+)"((?:,[^)]*)?)\)', src)):
            pass


if __name__ == "__main__":
    unittest.main()

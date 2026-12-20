"""
Trang Sheet trả phí: câu trả lời về sau khi đổi tài khoản không được ghi vào tài khoản mới.
Chạy: python -m unittest tests.test_market_account_switch -v
"""

import queue
import sys
import threading
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import market_page  # noqa: E402
from community_client import CommunityError  # noqa: E402

SHEET = {"id": 7, "title": "Bài", "uploader": "creator", "price": 20000}
HELD = {"id": 1, "kind": "sheet", "sheet_id": 7, "status": "held", "creator": "creator"}
RELEASED = {**HELD, "status": "released"}


class AccountSwitchTest(unittest.TestCase):
    def setUp(self):
        self.gate = threading.Event()
        self.error = None
        p = self.page = object.__new__(market_page.MarketPage)
        p._q = queue.Queue()
        p._orders, p._events, p._busy_ids = {7: HELD}, {}, set()
        p._selected, p._message = SHEET, None
        p._previewing = p._pending_preview = None
        p._account_token = "A"
        p.app = types.SimpleNamespace(_license=types.SimpleNamespace(token="A", username="me", logged_in=True),
                                      _page="market", _playing=False, _editor=types.SimpleNamespace(playing=False))
        p.client = types.SimpleNamespace(confirm=lambda _id: self.answer(RELEASED),
                                         full_detail=lambda _id: self.answer({"events": [[0, 0, 0.1]]}))
        for name in ("_render_detail", "_render_list", "_start_preview"):
            setattr(p, name, mock.Mock())

    def answer(self, value):
        self.gate.wait(5)
        if self.error:
            raise self.error
        return value

    def finish(self, switch_to=None):
        """Đổi tài khoản (nếu có) khi câu hỏi còn đang chờ, rồi cho máy chủ trả lời và xử lý như _poll."""
        if switch_to is not None:
            self.page.app._license.token = switch_to
            self.page._check_account()
        self.gate.set()
        kind, data, exc = self.page._q.get(timeout=5)
        getattr(self.page, "_on_" + kind)(data, exc)

    def confirm(self):
        with mock.patch.object(market_page.messagebox, "askyesno", return_value=True):
            self.page._confirm()

    def test_same_account_is_stored(self):
        self.confirm()
        self.finish()
        self.assertEqual(self.page._orders[7]["status"], "released")
        self.gate.clear()
        self.page._toggle_preview()
        self.finish()
        self.assertEqual(len(self.page._events[7]), 1)
        self.page._start_preview.assert_called_once()

    def test_late_confirm_dropped(self):
        for error in (None, CommunityError("order_changed")):
            with self.subTest(error=error):
                self.setUp()
                self.error = error
                self.confirm()
                self.finish(switch_to="B")
                self.assertEqual(self.page._orders, {})
                self.assertIsNone(self.page._message)
                self.assertEqual(self.page._busy_ids, set())  # nút không bị khoá mãi

    def test_late_preview_notes_dropped(self):
        for error in (None, CommunityError("network")):
            with self.subTest(error=error):
                self.setUp()
                self.error = error
                self.page._toggle_preview()
                self.finish(switch_to="B")
                self.assertEqual(self.page._events, {})
                self.assertIsNone(self.page._message)
                self.page._start_preview.assert_not_called()


if __name__ == "__main__":
    unittest.main()

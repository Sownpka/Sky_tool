"""
Test an toàn cho đơn chợ sheet đã trả / đã báo chuyển khoản (server/market.py, community.py, license_db.delete_user):
đổi giá, huỷ đơn, xoá sheet, sheet bị ẩn, thiếu tiền, xoá tài khoản creator / người mua, hai yêu cầu cùng lúc.

Chạy: python -m unittest tests.test_market_safety -v
"""

import os
import subprocess
import sys
import threading
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT / "server"))

import test_market as base  # noqa: E402

import community  # noqa: E402
import market  # noqa: E402
from license_db import LicenseDB, LicenseError  # noqa: E402

DAY = 86400


class SafetyTest(unittest.TestCase):
    call, m, make_creator = base.MarketTest.call, base.MarketTest.m, base.MarketTest.make_creator
    pay, paid_sheet = base.MarketTest.pay, base.MarketTest.paid_sheet
    bounty_request = base.MarketTest.bounty_request
    tearDown = base.MarketTest.tearDown

    def setUp(self):
        base.MarketTest.setUp(self)
        self.clock.now = float(int(time.time()))  # cùng mốc với đồng hồ của community / license_db

    # ---------------------------------------------------------------- tiện ích

    def assertCode(self, code, fn, *args, **kw):
        with self.assertRaises(LicenseError) as cm:
            fn(*args, **kw)
        self.assertEqual(cm.exception.code, code)

    def sql(self, query, *args):
        with self.db._tx() as c:
            return c.execute(query, args).fetchall()

    def buy(self, sheet, user="buyer"):
        return self.m("buy", user, sheet_id=sheet["id"])["order"]

    def order(self, order, user="buyer"):
        return self.m("order", user, id=order["id"])["order"]

    def set_price(self, sheet, price):
        self.call("/api/community/edit", "creator", id=sheet["id"], title=sheet["title"], price=price)

    def delete(self, sheet):
        return self.call("/api/community/delete", "creator", id=sheet["id"])

    def age(self, order, days):
        """Lùi giờ tạo / giờ báo chuyển khoản của đơn."""
        self.sql("UPDATE market_orders SET created_at = created_at - ?, claimed_at = claimed_at - ? WHERE id = ?",
                 days * DAY, days * DAY, order["id"])

    def hide_by_reports(self, sheet):
        for i in range(community.REPORT_HIDE):
            name = f"baocao{i}"
            if name not in self.tok:
                self.tok[name] = self.db.register(name, "matkhau1")
            self.sql("UPDATE users SET created_at = created_at - ? WHERE username = ?", 10 * DAY, name)
            self.call("/api/community/report", name, id=sheet["id"], reason="wrong")
        self.assertEqual(self.status_of(sheet), "hidden")

    def status_of(self, sheet):
        rows = self.sql("SELECT status FROM sheets WHERE id = ?", sheet["id"])
        return rows[0]["status"] if rows else None

    def together(self, *jobs):
        """Chạy các việc cùng một lúc; trả kết quả hoặc mã lỗi theo thứ tự."""
        gate, out = threading.Barrier(len(jobs)), [None] * len(jobs)

        def run(i, job):
            gate.wait()
            try:
                out[i] = job()
            except LicenseError as exc:
                out[i] = exc.code
            except Exception as exc:  # lỗi lạ phải làm hỏng test, không được nuốt trong luồng
                out[i] = exc
        threads = [threading.Thread(target=run, args=(i, job)) for i, job in enumerate(jobs)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(30)
        for res in out:
            self.assertNotIsInstance(res, Exception, repr(res))
        return out

    # ---------------------------------------------------------------- 1. đổi giá

    def test_price_change_keeps_claimed_order(self):
        s = self.paid_sheet(20000)
        order = self.buy(s)
        claimed = self.m("claim", "buyer", id=order["id"])["order"]
        for price in (50000, 0):
            self.set_price(s, price)
            again = self.buy(s)
            self.assertEqual((again["id"], again["amount"], again["status"], again["claimed_at"]),
                             (order["id"], 20000, "pending", claimed["claimed_at"]))
            self.assertEqual(again["payment"]["content"], order["payment"]["content"])
        self.assertEqual(self.pay(order)["result"], "paid")
        self.assertEqual(self.order(order)["status"], "held")

    def test_price_change_replaces_unclaimed_order(self):
        s = self.paid_sheet(20000)
        order = self.buy(s)
        self.set_price(s, 50000)
        new = self.buy(s)
        self.assertNotEqual(new["id"], order["id"])
        self.assertEqual(new["amount"], 50000)
        self.assertEqual(self.order(order)["status"], "cancelled")

    def test_claim_and_rebuy_at_the_same_moment(self):
        s = self.paid_sheet(20000)
        for i, user in enumerate(("buyer", "other", "boss")):
            self.set_price(s, 20000 + i * 1000)
            order = self.buy(s, user)
            self.set_price(s, 90000)
            claim, again = self.together(lambda: self.m("claim", user, id=order["id"]), lambda: self.buy(s, user))
            if claim == "order_changed":      # đổi đơn trước: đơn cũ huỷ khi chưa báo chuyển khoản
                self.assertEqual(again["amount"], 90000)
            else:                             # báo trước: giữ nguyên đơn cũ
                self.assertEqual((again["id"], self.order(order, user)["status"]), (order["id"], "pending"))

    def test_two_buys_make_one_order(self):
        s = self.paid_sheet()
        a, b = self.together(lambda: self.buy(s), lambda: self.buy(s))
        self.assertEqual(a["id"], b["id"])

    # ---------------------------------------------------------------- 2. huỷ đơn

    def test_cancel_claimed_order_refused_then_allowed(self):
        s = self.paid_sheet()
        order = self.buy(s)
        self.assertIsNone(order["cancel_after"])
        claimed = self.m("claim", "buyer", id=order["id"])["order"]
        self.assertEqual(claimed["cancel_after"], claimed["claimed_at"] + market.CLAIM_WAIT_SECONDS)
        self.assertCode("order_claimed", self.m, "cancel", "buyer", id=order["id"])
        self.assertEqual(self.order(order)["status"], "pending")
        self.clock.now += DAY                  # báo lại không kéo dài hạn
        self.assertEqual(self.m("claim", "buyer", id=order["id"])["order"]["claimed_at"], claimed["claimed_at"])
        self.clock.now = claimed["cancel_after"] - 1
        self.assertCode("order_claimed", self.m, "cancel", "buyer", id=order["id"])
        self.clock.now += 1                    # bấm nhầm: hết hạn chờ thì huỷ được
        self.assertEqual(self.m("cancel", "buyer", id=order["id"])["order"]["status"], "cancelled")
        self.assertEqual(self.pay(order)["result"], "paid")   # tiền về muộn vẫn được nhận

    def test_cancel_unclaimed_as_before(self):
        order = self.buy(self.paid_sheet())
        self.assertEqual(self.m("cancel", "buyer", id=order["id"])["order"]["status"], "cancelled")

    def test_claim_and_cancel_at_the_same_moment(self):
        s = self.paid_sheet()
        for _ in range(8):
            order = self.buy(s)
            claim, cancel = self.together(lambda: self.m("claim", "buyer", id=order["id"]),
                                          lambda: self.m("cancel", "buyer", id=order["id"]))
            now = self.order(order)
            if cancel == "order_claimed":
                self.assertEqual(now["status"], "pending")
                self.sql("UPDATE market_orders SET status = 'cancelled' WHERE id = ?", order["id"])
            else:
                self.assertEqual((claim, now["status"], now["claimed_at"]), ("order_changed", "cancelled", None))

    # ---------------------------------------------------------------- 3. sheet bị ẩn

    def test_buyer_downloads_sheet_hidden_by_reports(self):
        s = self.paid_sheet()
        self.pay(self.buy(s))
        self.hide_by_reports(s)
        self.assertEqual(len(self.m("file", "buyer", id=s["id"])["data"]["events"]), 200)
        self.assertEqual(len(self.m("sheet", "buyer", id=s["id"])["events"]), 200)
        self.set_price(s, 0)                   # sheet ẩn thành miễn phí: vẫn chỉ người đã mua
        for route in ("file", "sheet"):
            self.assertCode("not_found", self.m, route, "other", id=s["id"])
        self.assertCode("not_found", self.m, "buy", "other", sheet_id=s["id"])
        self.db.delete_user("baocao0")         # người báo cáo xoá tài khoản: vẫn là bài tự ẩn
        self.assertTrue(self.m("file", "buyer", id=s["id"])["data"])

    def test_sheet_taken_down_by_admin_stays_blocked(self):
        s = self.paid_sheet()
        self.pay(self.buy(s))
        for status in ("hidden", "removed"):
            self.app.community.store.admin_set_status(s["id"], status)
            self.assertCode("not_found", self.m, "file", "buyer", id=s["id"])
        self.app.community.store.admin_set_status(s["id"], "public")
        self.assertTrue(self.m("file", "buyer", id=s["id"])["data"])
        self.hide_by_hand_after_reports(s)

    def hide_by_hand_after_reports(self, s):
        self.sql("UPDATE sheets SET reviewed = 0 WHERE id = ?", s["id"])
        self.hide_by_reports(s)
        self.assertTrue(self.m("file", "buyer", id=s["id"])["data"])
        self.app.community.store.admin_set_status(s["id"], "hidden")   # chủ app xem rồi quyết định ẩn
        self.assertCode("not_found", self.m, "file", "buyer", id=s["id"])

    def test_sheet_hidden_before_this_version(self):
        """DB cũ: reviewed = 0, không ghi ai ẩn → đủ báo cáo mới cho tải."""
        s = self.paid_sheet()
        self.pay(self.buy(s))
        self.sql("UPDATE sheets SET status = 'hidden', reviewed = 0 WHERE id = ?", s["id"])
        self.assertCode("not_found", self.m, "file", "buyer", id=s["id"])
        self.sql("UPDATE sheets SET status = 'public' WHERE id = ?", s["id"])
        self.hide_by_reports(s)
        self.sql("UPDATE sheets SET reviewed = 0 WHERE id = ?", s["id"])
        self.assertTrue(self.m("file", "buyer", id=s["id"])["data"])

    # ---------------------------------------------------------------- 4. creator xoá sheet

    def test_delete_refused_while_money_may_arrive(self):
        s = self.paid_sheet()
        order = self.buy(s)
        self.assertCode("has_orders", self.delete, s)      # đơn mới, chưa trả
        self.age(order, 4)
        self.m("claim", "buyer", id=order["id"])
        self.assertCode("has_orders", self.delete, s)      # đơn cũ nhưng vừa báo chuyển khoản
        self.assertEqual(self.pay(order)["result"], "paid")
        self.assertCode("has_sales", self.delete, s)

    def test_abandoned_orders_do_not_block_and_late_money_is_flagged(self):
        for claim, days in ((False, 4), (True, 31)):
            with self.subTest(claim=claim):
                if claim:
                    s = self.call("/api/community/upload", "creator", title="Bài hai", price=20000, preview=True,
                                  content=base.sheet_json(offset=4))["sheet"]
                else:
                    s = self.paid_sheet()
                order = self.buy(s)
                if claim:
                    self.m("claim", "buyer", id=order["id"])
                self.age(order, days)
                self.delete(s)
                self.assertIsNone(self.status_of(s))
                self.assertEqual(self.order(order)["status"], "cancelled")
                self.assertEqual(self.pay(order)["result"], "sheet_gone")
                late = self.order(order)
                self.assertEqual(late["status"], "refund")
                self.assertTrue(late["note"])
                self.assertIn(order["id"], [o["id"] for o in self.store.admin_orders("attention")])
                self.assertIn("sheet_gone", [p["result"] for p in self.store.admin_payments()])
        self.clock.now += 10 * DAY                         # không bao giờ tự chuyển tiền cho creator
        self.assertEqual(self.m("sales", "creator")["totals"]["released"], 0)

    def test_money_for_sheet_removed_by_admin_is_flagged(self):
        s = self.paid_sheet()
        order = self.buy(s)
        self.app.community.store.admin_set_status(s["id"], "removed")
        self.assertEqual(self.store.admin_mark_paid(order["id"]), "sheet_gone")
        self.assertEqual(self.order(order)["status"], "refund")

    def test_buy_and_delete_at_the_same_moment(self):
        self.make_creator()
        for i in range(8):
            s = self.call("/api/community/upload", "creator", title=f"Bài {i}", price=20000, preview=True,
                          content=base.sheet_json(n=60 + i))["sheet"]
            bought, deleted = self.together(lambda: self.buy(s), lambda: self.delete(s))
            if deleted == "has_orders":
                self.assertEqual((bought["status"], self.status_of(s)), ("pending", "public"))
                self.m("cancel", "buyer", id=bought["id"])
            else:
                self.assertEqual((bought, self.status_of(s)), ("not_found", None))

    def test_payment_and_delete_at_the_same_moment(self):
        s = self.paid_sheet()
        order = self.buy(s)
        self.age(order, 4)
        paid, deleted = self.together(lambda: self.pay(order), lambda: self.delete(s))
        if deleted == "has_sales":
            self.assertEqual((paid["result"], self.order(order)["status"]), ("paid", "held"))
        else:
            self.assertEqual((paid["result"], self.order(order)["status"]), ("sheet_gone", "refund"))

    # ---------------------------------------------------------------- 5. chuyển thiếu

    def test_buyer_sees_underpaid_order(self):
        order = self.buy(self.paid_sheet(20000))
        self.assertEqual((order["amount_received"], order["amount_missing"]), (0, 20000))
        self.pay(order, amount=12000)
        for got in (self.order(order), self.m("orders", "buyer")["items"][0]):
            self.assertEqual((got["status"], got["amount_received"], got["amount_missing"]), ("pending", 12000, 8000))
        self.store.admin_payment_resolve(self.store.admin_payments()[0]["id"], "đã hoàn")
        self.assertEqual(self.order(order)["amount_received"], 0)
        self.pay(order)
        paid = self.order(order)
        self.assertEqual((paid["status"], paid["amount_received"], paid["amount_missing"]), ("held", None, None))
        self.assertNotIn("amount_received", self.m("sales", "creator")["items"][0])   # chỉ người mua thấy

    # ---------------------------------------------------------------- 6. creator xoá tài khoản

    def test_creator_account_deleted_buyers_keep_sheet(self):
        s = self.paid_sheet()
        self.call("/api/community/edit", "creator", id=s["id"], title="Bài bán", description="Zalo 0909",
                  artist="Ca sĩ", price=20000)
        order = self.buy(s)
        self.pay(order)
        self.m("confirm", "buyer", id=order["id"])
        waiting = self.buy(s, "other")
        claimed = self.buy(s, "boss")
        self.m("claim", "boss", id=claimed["id"])
        self.m("bank", "creator", bank_bin="970422", bank_name="MB", account_number="0123456", account_name="NGUYEN A")
        self.m("vault-save", "creator", title="Nháp", events=[{"time": i, "key": "y"} for i in range(6)])
        self.call("/api/community/comment", "creator", id=s["id"], body="cảm ơn")
        self.call("/api/community/request-new", "creator", title="Xin bài", artist="", note="")
        self.sql("UPDATE users SET email = 'a@example.com', google_sub = '123' WHERE username = 'creator'")
        uid = self.db.find_user("creator")["id"]
        self.assertEqual(self.db.creator_owed("creator"), 20000)

        res = self.db.delete_user("creator")
        self.assertEqual((res["username"], res["sheets_kept"], res["sheets"]), ("creator", 1, 1))
        self.assertIsNone(self.db.find_user("creator"))
        user = self.sql("SELECT * FROM users WHERE id = ?", uid)[0]
        self.assertTrue(user["username"].startswith("deleted-"))
        self.assertEqual((user["email"], user["google_sub"], user["disabled"]), ("", None, 1))
        self.assertCode("bad_login", self.db.login, user["username"], "matkhau1")
        self.assertCode("not_logged_in", self.m, "me", "creator")
        for table in ("creators", "creator_vault", "sheet_comments", "sheet_requests", "sessions", "upload_log"):
            self.assertEqual(self.sql(f"SELECT COUNT(*) FROM {table} WHERE user_id = ?", uid)[0][0], 0, table)
        sheet = self.sql("SELECT * FROM sheets WHERE user_id = ?", uid)
        self.assertEqual([(r["id"], r["description"], r["search"]) for r in sheet], [(s["id"], "", "bai ban ca si")])

        data = self.m("file", "buyer", id=s["id"])["data"]      # người mua vẫn tải được, không lộ tên cũ
        self.assertEqual(len(data["events"]), 200)
        self.assertTrue(data["uploader"].startswith("deleted-"))
        self.assertEqual(self.app.community.store.search()["total"], 0)   # thôi bán
        self.assertCode("not_found", self.m, "buy", "other", sheet_id=s["id"])
        self.assertCode("owner_deleted", self.app.community.store.admin_set_status, s["id"], "public")
        self.assertEqual(self.order(waiting, "other")["status"], "cancelled")
        self.assertEqual(self.order(claimed, "boss")["status"], "pending")
        self.assertEqual(self.pay(claimed)["result"], "sheet_gone")       # tiền về sau → chờ hoàn
        self.assertEqual([d["total"] for d in self.store.payouts_due()], [20000])   # tiền nợ không biến mất
        self.assertTrue(self.db.register("creator", "matkhau1"))          # tên cũ đăng ký lại được
        self.assertEqual(self.sql("PRAGMA foreign_key_check"), [])

    def test_creator_without_sales_is_deleted_completely(self):
        s = self.paid_sheet()
        self.buy(s)
        uid = self.db.find_user("creator")["id"]
        res = self.db.delete_user("creator")
        self.assertEqual((res["sheets"], res["sheets_kept"]), (2, 0))
        self.assertEqual(self.sql("SELECT COUNT(*) FROM users WHERE id = ?", uid)[0][0], 0)
        self.assertIsNone(self.status_of(s))

    def test_creator_deleted_keeps_admin_takedown_blocked(self):
        s = self.paid_sheet()
        self.pay(self.buy(s))
        self.app.community.store.admin_set_status(s["id"], "hidden")
        self.db.delete_user("creator")
        self.assertCode("not_found", self.m, "file", "buyer", id=s["id"])

    def test_buy_and_creator_deleted_at_the_same_moment(self):
        """Xoá tài khoản chạy ở kết nối DB khác (admin.py) đúng lúc có người trả tiền."""
        s = self.paid_sheet()
        order = self.buy(s)
        other = LicenseDB(self.db.path)
        try:
            paid, deleted = self.together(lambda: self.pay(order), lambda: other.delete_user("creator"))
        finally:
            other.close()
        status = self.order(order)["status"]
        if deleted["sheets_kept"]:
            self.assertEqual((paid["result"], status), ("paid", "held"))
            self.assertTrue(self.m("file", "buyer", id=s["id"])["data"])
        else:
            self.assertEqual((paid["result"], status), ("sheet_gone", "refund"))

    def test_admin_command_warns_about_unpaid_money(self):
        self.pay(self.buy(self.paid_sheet()))
        data = Path(self.tmp.name)
        env = dict(os.environ, SKY_LICENSE_DATA=str(data), PYTHONIOENCODING="utf-8")

        def run(answer):
            return subprocess.run([sys.executable, str(ROOT / "server" / "admin.py"), "delete-user", "creator"],
                                  capture_output=True, text=True, encoding="utf-8", env=env, input=answer + "\n")
        r = run("khong")
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("20,000đ", r.stdout)
        r = run("creator")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("Giữ lại 1 sheet", r.stdout)

    # ---------------------------------------------------------------- 7. người mua xoá tài khoản

    def private(self, order):
        r = self.sql("SELECT dispute, refund_info, buyer_id FROM market_orders WHERE id = ?", order["id"])[0]
        return r["dispute"], r["refund_info"], r["buyer_id"]

    def disputed(self):
        s = self.paid_sheet()
        order = self.buy(s)
        self.pay(order)
        self.m("dispute", "buyer", id=order["id"], reason="Sheet sai bài", refund_info="MB 0999 NGUYEN A")
        return order

    def test_settled_order_cleared_when_buyer_deleted(self):
        order = self.disputed()
        self.store.admin_resolve(order["id"], "release")
        self.assertEqual(self.private(order)[:2], ("Sheet sai bài", "MB 0999 NGUYEN A"))
        self.db.delete_user("buyer")
        self.assertEqual(self.private(order), ("", "", None))

    def test_open_dispute_kept_until_settled(self):
        order = self.disputed()
        self.db.delete_user("buyer")
        self.assertEqual(self.private(order), ("Sheet sai bài", "MB 0999 NGUYEN A", None))
        self.store.admin_resolve(order["id"], "refund")
        self.assertEqual(self.private(order)[1], "MB 0999 NGUYEN A")   # còn cần để hoàn tiền
        self.store.admin_resolve(order["id"], "refunded")
        self.assertEqual(self.private(order), ("", "", None))

    def test_creator_who_also_bought_is_unlinked(self):
        self.make_creator("other")
        s = self.call("/api/community/upload", "other", title="Của other", price=20000, preview=True,
                      content=base.sheet_json(offset=6))["sheet"]
        mine = self.paid_sheet()
        self.pay(self.buy(mine))                      # creator có sheet đã bán → giữ dòng users trống
        order = self.buy(s, "creator")
        self.pay(order)
        self.m("dispute", "creator", id=order["id"], reason="Sheet sai bài", refund_info="MB 0888 LE B")
        self.store.admin_resolve(order["id"], "release")
        self.db.delete_user("creator")
        self.assertEqual(self.private(order), ("", "", None))

    def test_other_buyers_are_not_touched_and_old_orders_cleared_on_start(self):
        order = self.disputed()
        self.store.admin_resolve(order["id"], "release")
        market.MarketStore(self.db, self.app.community.store)
        self.assertEqual(self.private(order)[1], "MB 0999 NGUYEN A")   # tài khoản còn → giữ
        self.sql("UPDATE market_orders SET buyer_id = NULL WHERE id = ?", order["id"])   # đã xoá ở bản cũ
        market.MarketStore(self.db, self.app.community.store)
        self.assertEqual(self.private(order), ("", "", None))


if __name__ == "__main__":
    unittest.main()

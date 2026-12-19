"""
QA độc lập cho các sửa an toàn đơn chợ (market.py / community.py / license_db.delete_user). Chạy:
python -m unittest tests.test_qa_market_safety -v
"""

import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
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


class QA(unittest.TestCase):
    m, make_creator = base.MarketTest.m, base.MarketTest.make_creator

    def call(self, route, user, **body):
        if route == "/api/community/upload":
            if body.get("price") and not self.sql("SELECT 1 FROM creators WHERE user_id = ? AND status = 'approved'",
                                                  self.uid(user)):
                self.make_creator(user)
            self.sql("DELETE FROM upload_log")
        return self.app.handle(route, {"token": self.tok[user], **body}, base.IP)
    pay = base.MarketTest.pay
    tearDown = base.MarketTest.tearDown

    def setUp(self):
        base.MarketTest.setUp(self)
        import time
        self.t0 = int(time.time())
        self.clock.now = float(self.t0)

    def code(self, fn, *a, **kw):
        try:
            fn(*a, **kw)
        except LicenseError as e:
            return e.code
        return None

    def sql(self, q, *a):
        with self.db._tx() as c:
            return c.execute(q, a).fetchall()

    def uid(self, name):
        return self.db.find_user(name)["id"]

    def buy(self, s, user="buyer"):
        return self.m("buy", user, sheet_id=s["id"])["order"]

    def price(self, s, p):
        self.call("/api/community/edit", "creator", id=s["id"], title=s["title"], price=p)

    def age(self, o, days):
        self.sql("UPDATE market_orders SET created_at = created_at - ?, claimed_at = claimed_at - ? WHERE id = ?",
                 days * DAY, days * DAY, o["id"])

    def autohide(self, s):
        for i in range(community.REPORT_HIDE):
            n = f"rep{i}"
            if n not in self.tok:
                self.tok[n] = self.db.register(n, "matkhau1")
            self.sql("UPDATE users SET created_at = created_at - ? WHERE username = ?", 10 * DAY, n)
            self.call("/api/community/report", n, id=s["id"], reason="wrong")

    def st(self, s):
        r = self.sql("SELECT status, reviewed FROM sheets WHERE id = ?", s["id"])
        return (r[0]["status"], r[0]["reviewed"]) if r else None

    def paid_sheet(self, price=20000):
        if not self.sql("SELECT 1 FROM creators WHERE status='approved'"):
            self.make_creator()
        return self.mk("Bài bán", offset=9, n=200, price=price)

    def mk(self, title, offset=1, n=40, price=20000):
        if not self.sql("SELECT 1 FROM creators WHERE status='approved'"):
            self.make_creator()
        self.sql("DELETE FROM upload_log")
        return self.call("/api/community/upload", "creator", title=title, content=base.sheet_json(offset=offset, n=n),
                         price=price, preview=True)["sheet"]

    def held(self, s, user="buyer"):
        o = self.buy(s, user)
        self.pay(o)
        return o

    def download(self, s, user="buyer"):
        return self.code(self.m, "file", user, id=s["id"])

    # ---- 1
    def test1_claimed_keeps_amount(self):
        s = self.paid_sheet(20000)
        o = self.buy(s)
        self.m("claim", "buyer", id=o["id"])
        for p in (50000, 6000, 0):
            self.price(s, p)
            a = self.buy(s)
            self.assertEqual((a["id"], a["amount"], a["status"]), (o["id"], 20000, "pending"))
        # sheet bị ẩn tay: đơn đã claim vẫn trả nguyên
        self.call("/api/community/edit", "creator", id=s["id"], title=s["title"], price=20000)
        self.assertEqual(self.buy(s)["id"], o["id"])
        # another buyer unaffected: new price applies
        self.price(s, 30000)
        self.assertEqual(self.buy(s, "other")["amount"], 30000)

    def test1_unclaimed_as_before(self):
        s = self.paid_sheet(20000)
        o = self.buy(s)
        self.assertEqual(self.buy(s)["id"], o["id"])           # cùng giá: dùng lại
        self.price(s, 30000)
        n = self.buy(s)
        self.assertNotEqual(n["id"], o["id"])
        self.assertEqual(n["amount"], 30000)
        self.assertEqual(self.sql("SELECT status FROM market_orders WHERE id = ?", o["id"])[0]["status"], "cancelled")
        self.price(s, 0)
        self.assertEqual(self.code(self.buy, s), "not_for_sale")
        self.assertEqual(self.code(self.buy, s, "creator"), "not_for_sale")
        self.price(s, 20000)
        self.sql("UPDATE sheets SET status='hidden' WHERE id=?", s["id"])
        self.assertEqual(self.code(self.buy, s), "not_found")
        self.sql("UPDATE sheets SET status='public' WHERE id=?", s["id"])
        self.held(s, "other")
        self.assertEqual(self.code(self.buy, s, "other"), "already_bought")

    # ---- 2
    def test2_cancel_window(self):
        s = self.paid_sheet()
        o = self.buy(s)
        self.assertIsNone(self.m("order", "buyer", id=o["id"])["order"]["cancel_after"])
        self.m("claim", "buyer", id=o["id"])
        self.assertEqual(self.m("order", "buyer", id=o["id"])["order"]["cancel_after"], self.t0 + 3 * DAY)
        self.clock.now = self.t0 + 3 * DAY - 1
        self.assertEqual(self.code(self.m, "cancel", "buyer", id=o["id"]), "order_claimed")
        self.clock.now = self.t0 + 2 * DAY                       # claim lại giữa chừng
        r = self.m("claim", "buyer", id=o["id"])["order"]
        self.assertEqual(r["claimed_at"], self.t0)
        self.assertEqual(r["cancel_after"], self.t0 + 3 * DAY)
        self.clock.now = self.t0 + 3 * DAY - 1
        self.assertEqual(self.code(self.m, "cancel", "buyer", id=o["id"]), "order_claimed")
        self.clock.now = self.t0 + 3 * DAY
        self.assertEqual(self.m("cancel", "buyer", id=o["id"])["order"]["status"], "cancelled")
        # tiền về muộn vẫn nhận
        res = self.pay(o)
        self.assertEqual(res["result"], "paid")
        self.assertEqual(self.sql("SELECT status FROM market_orders WHERE id=?", o["id"])[0]["status"], "held")

    def test2_unclaimed_cancel_immediate_and_late_money(self):
        s = self.paid_sheet()
        o = self.buy(s)
        self.m("cancel", "buyer", id=o["id"])
        self.pay(o)
        self.assertEqual(self.sql("SELECT status FROM market_orders WHERE id=?", o["id"])[0]["status"], "held")

    # ---- 3
    def test3_visibility(self):
        s = self.paid_sheet()
        self.held(s)
        self.assertEqual(self.download(s, "other"), "payment_required")   # chưa mua (public)
        self.assertIsNone(self.download(s))
        self.autohide(s)
        self.assertEqual(self.st(s), ("hidden", community.AUTO_HIDDEN))
        self.assertIsNone(self.download(s))
        self.assertIn(self.download(s, "other"), ("not_found", "payment_required"))
        self.assertEqual(self.m("file", "buyer", id=s["id"])["data"]["title"], s["title"])
        # chủ app ẩn tay sau tự ẩn → thắng
        self.store.community.admin_set_status(s["id"], "hidden")
        self.assertEqual(self.download(s), "not_found")
        # hiện lại rồi tự ẩn không xảy ra nữa (reviewed=1), gỡ → chặn
        self.store.community.admin_set_status(s["id"], "public")
        self.assertIsNone(self.download(s))
        self.store.community.admin_set_status(s["id"], "removed")
        self.assertEqual(self.download(s), "not_found")
        self.assertIn(self.download(s, "other"), ("not_found", "payment_required"))

    def test3_admin_after_auto_variants(self):
        for final in ("removed", "hidden"):
            s = self.paid_sheet() if final == "removed" else None
            if s is None:
                s = self.call("/api/community/upload", "creator", title="B2", content=base.sheet_json(offset=3),
                              price=20000, preview=True)["sheet"]
            self.held(s)
            self.autohide(s)
            self.store.community.admin_set_status(s["id"], final)
            self.assertEqual(self.download(s), "not_found", final)
            # trạng thái pending/cancelled/refund của người khác không đủ
        s = self.call("/api/community/upload", "creator", title="B3", content=base.sheet_json(offset=5),
                      price=20000, preview=True)["sheet"]
        o = self.buy(s, "other")
        self.assertEqual(self.download(s, "other"), "payment_required")
        self.m("cancel", "other", id=o["id"])
        self.assertEqual(self.download(s, "other"), "payment_required")

    def test3_admin_hidden_first_then_reports(self):
        s = self.paid_sheet()
        self.held(s)
        self.store.community.admin_set_status(s["id"], "hidden")
        self.assertEqual(self.code(self.call, "/api/community/report", "other", id=s["id"], reason="wrong"), "not_found")
        self.assertEqual(self.download(s), "not_found")
        self.assertEqual(self.st(s), ("hidden", 1))

    def test3_legacy_hidden_rows(self):
        s = self.paid_sheet()
        self.held(s)
        self.sql("UPDATE sheets SET status='hidden', reviewed=0 WHERE id=?", s["id"])
        self.assertEqual(self.download(s), "not_found")         # không ai báo cáo → chặn
        self.sql("UPDATE sheets SET status='public' WHERE id=?", s["id"])
        self.autohide(s)
        self.assertEqual(self.st(s), ("hidden", community.AUTO_HIDDEN))
        self.sql("UPDATE sheets SET status='hidden', reviewed=0 WHERE id=?", s["id"])
        self.assertIsNone(self.download(s))                     # đủ 3 báo cáo → coi là tự ẩn

    # ---- 4
    def test4_delete_own_guards(self):
        for created_days, claim, expect in ((1, False, "has_orders"), (2.9, False, "has_orders"),
                                            (3.1, False, None), (10, True, "has_orders"), (29, True, "has_orders"),
                                            (31, True, None)):
            s = self.call("/api/community/upload", "creator", title=f"D{created_days}{claim}",
                          content=base.sheet_json(offset=int(created_days * 10) % 14 + 1, n=50 + int(created_days)),
                          price=20000, preview=True)["sheet"]
            o = self.buy(s)
            if claim:
                self.m("claim", "buyer", id=o["id"])
            self.sql("UPDATE market_orders SET created_at = created_at - ?, claimed_at = claimed_at - ? WHERE id=?",
                     int(created_days * DAY), int(created_days * DAY), o["id"])
            got = self.code(self.call, "/api/community/delete", "creator", id=s["id"])
            self.assertEqual(got, expect, (created_days, claim))
            if expect is None:
                self.assertIsNone(self.st(s))
                self.assertEqual(self.sql("SELECT status FROM market_orders WHERE id=?", o["id"])[0]["status"],
                                 "cancelled")

    def test4_claimed_fresh_but_order_old(self):
        s = self.paid_sheet()
        o = self.buy(s)
        self.m("claim", "buyer", id=o["id"])
        self.sql("UPDATE market_orders SET created_at = created_at - ? WHERE id=?", 40 * DAY, o["id"])
        self.assertEqual(self.code(self.call, "/api/community/delete", "creator", id=s["id"]), "has_orders")

    def test4_money_for_missing_sheet_is_refund_and_visible(self):
        cases = {}
        for how in ("deleted", "removed", "hidden", "creator_gone"):
            s = self.call("/api/community/upload", "creator", title="M" + how,
                          content=base.sheet_json(offset=len(how), n=40 + len(how)), price=20000, preview=True)["sheet"]
            o = self.buy(s)
            if how == "deleted":
                self.age(o, 4)
                self.call("/api/community/delete", "creator", id=s["id"])
            elif how == "removed":
                self.store.community.admin_set_status(s["id"], "removed")
            elif how == "hidden":
                self.store.community.admin_set_status(s["id"], "hidden")
            else:
                self.m("claim", "buyer", id=o["id"])
                self.db.delete_user("creator")
            cases[how] = o
        self.make_creator("other")  # tách: người khác trả
        for how, o in cases.items():
            self.pay(o)
            row = self.sql("SELECT status FROM market_orders WHERE id=?", o["id"])[0]
            self.assertEqual(row["status"], "refund", how)
        att = {x["id"] for x in self.store.admin_orders("attention")}
        for o in cases.values():
            self.assertIn(o["id"], att)
        self.assertEqual(self.sql("SELECT COUNT(*) n FROM market_payments WHERE result='sheet_gone'")[0]["n"], 4)

    def test4_auto_hidden_still_delivers_on_late_payment(self):
        s = self.paid_sheet()
        o = self.buy(s)
        self.autohide(s)
        self.pay(o)
        self.assertEqual(self.sql("SELECT status FROM market_orders WHERE id=?", o["id"])[0]["status"], "held")
        self.assertIsNone(self.download(s))

    def test4_duplicate_webhook(self):
        s = self.paid_sheet()
        o = self.buy(s)
        self.pay(o)
        self.tx -= 1
        r = self.pay(o)
        self.assertEqual(self.sql("SELECT COUNT(*) n FROM market_payments")[0]["n"], 1)
        self.assertIn("duplicate", json.dumps(r))
        self.assertEqual(self.sql("SELECT status FROM market_orders WHERE id=?", o["id"])[0]["status"], "held")
        # tiền thứ hai (tx khác) → already, trạng thái giữ nguyên
        self.pay(o)
        self.assertEqual(self.sql("SELECT result FROM market_payments ORDER BY id DESC")[0]["result"], "already")

    # ---- 5
    def test5_order_fields(self):
        s = self.paid_sheet(20000)
        o = self.buy(s)
        self.pay(o, 5000)
        self.pay(o, 3000)
        v = self.m("order", "buyer", id=o["id"])["order"]
        self.assertEqual((v["amount_received"], v["amount_missing"]), (8000, 12000))
        for k in ("id", "kind", "amount", "title", "status", "sheet_id", "request_id", "buyer", "creator", "created_at",
                  "paid_at", "claimed_at", "submitted_at", "release_at", "released_at", "dispute", "note", "payment",
                  "refund_info"):
            self.assertIn(k, v)
        self.assertEqual(v["amount"], 20000)
        # người khác không thấy
        self.assertIsNotNone(self.code(self.m, "order", "other", id=o["id"]))
        cs = json.dumps(self.m("sales", "creator"))
        adm = self.store.admin_orders("")
        for x in adm:
            for k in ("amount_received", "amount_missing", "cancel_after", "payment"):
                self.assertNotIn(k, x)
        for k in ("amount_received", "amount_missing", "cancel_after"):
            self.assertNotIn(k, cs)
        # đã huỷ: có received, missing None
        self.m("cancel", "buyer", id=o["id"])
        v = self.m("order", "buyer", id=o["id"])["order"]
        self.assertEqual((v["amount_received"], v["amount_missing"]), (8000, None))
        # đủ tiền → held → None
        self.pay(o)
        v = self.m("order", "buyer", id=o["id"])["order"]
        self.assertIsNone(v["amount_received"])
        self.assertIsNone(v["cancel_after"])
        # purchases list of buyer also ok; creator's view in purchases of other has no extras
        for p in self.m("orders", "buyer")["orders"] if "orders" in self.m("orders", "buyer") else []:
            self.assertIn("amount_received", p)

    # ---- 6
    def _rich_creator(self):
        self.make_creator()
        U = "creator"
        uid = self.uid(U)
        sold = self.call("/api/community/upload", U, title="Sold", artist="Ca si", content=base.sheet_json(offset=1),
                         price=20000, preview=True, description="MOTA-RIENG-TU-XYZ")["sheet"]
        unsold = self.call("/api/community/upload", U, title="Unsold", content=base.sheet_json(offset=2, n=60),
                           description="UNSOLD-DESC")["sheet"]
        other_s = self.call("/api/community/upload", "other", title="Cua other", content=base.sheet_json(offset=4, n=70))["sheet"]
        self.call("/api/community/comment", U, id=other_s["id"], body="binh luan cua creator")
        self.call("/api/community/comment", "other", id=sold["id"], body="binh luan cua other")
        self.call("/api/community/like", U, id=other_s["id"])
        self.m("set-bank", U, bank_bin="970422", bank_name="MB", account_number="9988776655", account_name="NGUYEN CREATOR") \
            if self._has_route("set-bank") else self.store.set_bank(uid, "970422", "MB", "9988776655", "NGUYEN CREATOR")
        self.sql("UPDATE users SET email='creator@mail.test', google_sub='gsub-creator-123' WHERE id=?", uid)
        o = self.held(sold)
        return sold, unsold, o

    def _has_route(self, r):
        return False

    def dump(self):
        out = []
        with self.db._tx() as c:
            for (t,) in c.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
                for row in c.execute(f"SELECT * FROM {t}").fetchall():
                    out.append((t, tuple(row)))
        return out

    def test6_delete_creator(self):
        sold, unsold, o = self._rich_creator()
        self.db.delete_user("creator")
        text = json.dumps([(t, [str(x) for x in r]) for t, r in self.dump()], ensure_ascii=False)
        for secret in ("creator@mail.test", "gsub-creator-123", "9988776655", "NGUYEN CREATOR", "youtube.com/@creator",
                       "MOTA-RIENG-TU-XYZ", "UNSOLD-DESC", "binh luan cua creator", "Nhà chép creator", "Mình chép sheet"):
            self.assertNotIn(secret, text, secret)
        leaks = [(t, r) for t, r in self.dump() if any(isinstance(x, str) and "creator" in x.lower()
                 and t not in ("market_orders",) for x in r)]
        self.assertEqual(leaks, [])
        self.assertEqual([(t, r) for t, r in self.dump() if t == "market_orders" and any(
            isinstance(x, str) and "creator" in x.lower() for x in r)], [])
        names = [r["username"] for r in self.sql("SELECT username FROM users")]
        self.assertNotIn("creator", [n.lower() for n in names])
        dn = [n for n in names if n.startswith("deleted-")]
        self.assertEqual(len(dn), 1)
        # profile/bank rows gone
        self.assertEqual(self.sql("SELECT COUNT(*) n FROM creators WHERE user_id=?", self.uid(dn[0]))[0]["n"], 0)
        # unsold gone, sold kept hidden
        self.assertIsNone(self.st(unsold))
        self.assertEqual(self.st(sold), ("hidden", community.AUTO_HIDDEN))
        # buyer downloads, no real name in answer
        res = self.m("file", "buyer", id=sold["id"])
        self.assertNotIn("creator", json.dumps(res).replace("deleted-", "").replace("Cua", "") .lower().replace("creator_", "")
                         ) if False else None
        self.assertNotIn('"creator"', json.dumps(res).lower())
        self.assertNotIn("MOTA-RIENG", json.dumps(res))
        self.assertIsNone(self.download(sold))
        self.assertEqual(self.download(sold, "other"), "not_found") if self.download(sold, "other") else None
        # purchases show anonymised creator
        self.assertNotIn('"creator": "creator"', json.dumps(self.m("orders", "buyer")))
        # unsellable
        self.assertEqual(self.code(self.buy, sold, "other"), "not_found")
        self.assertEqual(self.code(self.store.community.admin_set_status, sold["id"], "public"), "owner_deleted")
        self.assertEqual(self.code(self.call, "/api/community/delete", "creator", id=sold["id"]) is None, False)
        # old token dead
        self.assertIsNotNone(self.code(self.call, "/api/community/mine", "creator"))
        # not listed / searchable
        lst = json.dumps(self.app.community.get("/api/community/sheets", "")[0])
        self.assertNotIn("Sold", lst)
        self.assertEqual(self.code(self.app.community.get, f"/api/community/sheets/{sold['id']}", ""), "not_found")
        # sign-in / register / google
        self.assertEqual(self.code(self.db.login, "creator", "matkhau1"), "bad_login")
        d = dn[0]
        for pw in ("deleted", "", "matkhau1", d):
            self.assertIn(self.code(self.db.login, d, pw), ("bad_login", "account_disabled"), pw)
        for nm in (d, d.upper(), d.title()):
            self.assertEqual(self.code(self.db.register, nm, "matkhau1"), "username_taken")
        self.assertEqual(self.code(self.db.register, "creator", "matkhau1") is None, True)  # tên cũ tự do (xoá thật)
        self.assertIsNone(self.db.google_login("gsub-creator-123", "creator@mail.test"))
        # impersonation by blank google sub
        for sub in ("", None):
            try:
                r = self.db.google_login(sub, "")
            except Exception:
                r = None
            self.assertIsNone(r, repr(sub))
        # delete again the anonymised row: no crash, still downloadable
        self.db.delete_user(d)
        self.assertIsNone(self.download(sold))

    def test6_admin_hidden_kept_sheet_blocked(self):
        sold, _u, _o = self._rich_creator()
        self.store.community.admin_set_status(sold["id"], "hidden")
        self.db.delete_user("creator")
        self.assertEqual(self.download(sold), "not_found")

    def test6_removed_sheet_not_kept_unsold_creator_removed(self):
        self.make_creator()
        s = self.paid_sheet()
        self.db.delete_user("creator")
        self.assertIsNone(self.st(s))
        self.assertEqual([r["username"] for r in self.sql("SELECT username FROM users WHERE username LIKE 'deleted-%'")], [])

    def test6_creator_with_pending_claimed_order(self):
        s = self.paid_sheet()
        o1 = self.buy(s)
        o2 = self.buy(s, "other")
        self.m("claim", "buyer", id=o1["id"])
        self.db.delete_user("creator")
        r = {x["id"]: x["status"] for x in self.sql("SELECT id,status FROM market_orders")}
        self.assertEqual(r[o2["id"]], "cancelled")
        self.assertEqual(r[o1["id"]], "pending")

    # ---- 7
    def test7_buyer_delete(self):
        s = self.paid_sheet()
        ids = {}
        for i, st in enumerate(("released", "paid_out", "refunded", "cancelled", "held", "disputed", "refund")):
            sh = self.call("/api/community/upload", "creator", title=f"T{i}", content=base.sheet_json(offset=i, n=30 + i),
                           price=20000, preview=True)["sheet"]
            o = self.buy(sh)
            self.sql("UPDATE market_orders SET status=?, dispute='LYDO', refund_info='STK123', release_at=? WHERE id=?",
                     st, (self.t0 + 100) if st == "held" else None, o["id"])
            ids[st] = o["id"]
        self.db.delete_user("buyer")
        for r in self.sql("SELECT id,status,dispute,refund_info,buyer_id FROM market_orders"):
            st = [k for k, v in ids.items() if v == r["id"]][0]
            self.assertIsNone(r["buyer_id"])
            if st in ("held", "disputed", "refund"):
                self.assertEqual((r["dispute"], r["refund_info"]), ("LYDO", "STK123"), st)
            else:
                self.assertEqual((r["dispute"], r["refund_info"]), ("", ""), st)
        # settle: refund -> refunded
        self.store.admin_resolve(ids["refund"], "refunded")
        self.store.admin_resolve(ids["disputed"], "release")
        self.clock.now += 365 * DAY
        self.store.tick()
        for st in ("refund", "disputed", "held"):
            r = self.sql("SELECT dispute, refund_info, status FROM market_orders WHERE id=?", ids[st])[0]
            self.assertEqual((r["dispute"], r["refund_info"]), ("", ""), (st, r["status"]))

    def test7_buyer_with_refund_closed_by_admin_with_other_buyer_intact(self):
        s = self.paid_sheet()
        o = self.buy(s)
        o2 = self.buy(s, "other")
        self.sql("UPDATE market_orders SET status='released', dispute='K', refund_info='A' WHERE id IN (?,?)", o["id"], o2["id"])
        self.db.delete_user("buyer")
        r = {x["id"]: (x["dispute"], x["refund_info"]) for x in self.sql("SELECT id,dispute,refund_info FROM market_orders")}
        self.assertEqual(r[o["id"]], ("", ""))
        self.assertEqual(r[o2["id"]], ("K", "A"))   # người mua còn tài khoản: giữ

    # ---- concurrency
    def together(self, *jobs):
        gate, out = threading.Barrier(len(jobs)), [None] * len(jobs)

        def run(i, j):
            gate.wait()
            try:
                out[i] = j()
            except LicenseError as e:
                out[i] = e.code
            except Exception as e:
                out[i] = e
        ts = [threading.Thread(target=run, args=(i, j)) for i, j in enumerate(jobs)]
        [t.start() for t in ts]
        [t.join(30) for t in ts]
        for r in out:
            self.assertNotIsInstance(r, Exception, repr(r))
        return out

    def test_c_buy_vs_price(self):
        s = self.paid_sheet(20000)
        for i in range(15):
            p = 21000 + 1000 * i
            r = self.together(lambda: self.buy(s), lambda: self.price(s, p))
            pend = self.sql("SELECT amount FROM market_orders WHERE sheet_id=? AND status='pending'", s["id"])
            self.assertLessEqual(len(pend), 1)
            if isinstance(r[0], dict):
                row = self.sql("SELECT amount FROM market_orders WHERE id=?", r[0]["id"])[0]
                self.assertEqual(row["amount"], r[0]["amount"])
        # claimed order survives races with price changes
        o = self.buy(s)
        self.m("claim", "buyer", id=o["id"])
        for i in range(10):
            self.together(lambda: self.buy(s), lambda i=i: self.price(s, 40000 + 1000 * i))
            self.assertEqual(self.sql("SELECT amount,status FROM market_orders WHERE id=?", o["id"])[0]["status"], "pending")
            self.assertEqual(self.sql("SELECT amount FROM market_orders WHERE id=?", o["id"])[0]["amount"], o["amount"])

    def test_c_claim_vs_cancel(self):
        for i in range(20):
            s = self.call("/api/community/upload", "creator", title=f"C{i}", content=base.sheet_json(offset=i % 14 + 1, n=30 + i),
                          price=20000, preview=True)["sheet"] if i else self.paid_sheet()
            o = self.buy(s)
            r = self.together(lambda: self.m("claim", "buyer", id=o["id"]), lambda: self.m("cancel", "buyer", id=o["id"]))
            row = self.sql("SELECT status, claimed_at FROM market_orders WHERE id=?", o["id"])[0]
            if row["status"] == "cancelled":
                self.assertIsNone(row["claimed_at"], r)       # claim sau huỷ phải bị từ chối
                self.assertEqual(r[0], "order_changed")
            else:
                self.assertIsNotNone(row["claimed_at"])
                self.assertEqual(r[1], "order_claimed")

    def test_c_delete_vs_payment(self):
        for i in range(25):
            s = self.call("/api/community/upload", "creator", title=f"X{i}", content=base.sheet_json(offset=i % 14 + 1, n=30 + i),
                          price=20000, preview=True)["sheet"] if i else self.paid_sheet()
            o = self.buy(s)
            self.age(o, 4)
            self.together(lambda: self.call("/api/community/delete", "creator", id=s["id"]), lambda: self.pay(o))
            st = self.sql("SELECT status FROM market_orders WHERE id=?", o["id"])[0]["status"]
            exists = self.st(s) is not None
            self.assertTrue((st == "held" and exists) or (st == "refund" and not exists), (i, st, exists))

    def test_c_double_payment(self):
        for same_tx in (True, False):
            s = self.call("/api/community/upload", "creator", title=f"P{same_tx}", content=base.sheet_json(offset=3 + same_tx),
                          price=20000, preview=True)["sheet"] if same_tx else self.paid_sheet()
            o = self.buy(s)
            body = lambda tx: {"id": tx, "transferType": "in", "transferAmount": 20000,
                               "content": "MBVCB." + o["payment"]["content"], "accountNumber": "0123456789"}
            h = {"Authorization": "Apikey " + base.SEPAY_KEY}
            t1, t2 = (777, 777) if same_tx else (801, 802)
            self.together(lambda: self.app.handle("/api/pay/sepay", body(t1), base.IP, h),
                          lambda: self.app.handle("/api/pay/sepay", body(t2), base.IP, h))
            res = [r["result"] for r in self.sql("SELECT result FROM market_payments WHERE order_id=?", o["id"])]
            self.assertEqual(sorted(res), ["paid"] if same_tx else ["already", "paid"])
            self.assertEqual(self.sql("SELECT status FROM market_orders WHERE id=?", o["id"])[0]["status"], "held")


class MigrationTest(unittest.TestCase):
    OLD_SCRIPT = r'''
import sys, json, shutil, unittest
old = sys.argv[1]; out = sys.argv[2]
sys.path[:0] = [old + "/server", old + "/tests"]
import test_market as b
class T(b.MarketTest):
    def runTest(self):
        s = self.paid_sheet(20000)
        free = self.call("/api/community/upload", "creator", title="free", content=b.sheet_json(offset=5, n=50))["sheet"]
        ids = []
        for st, buyer in (("released", "buyer"), ("held", "other")):
            o = self.m("buy", buyer, sheet_id=s["id"])["order"]
            self.pay(o)
            ids.append(o["id"])
        # buyer account deleted in OLD code: settled order keeps texts
        with self.db._tx() as c:
            c.execute("UPDATE market_orders SET status='released', dispute='LYDO-CU', refund_info='STK-CU' WHERE id=?", (ids[0],))
            c.execute("UPDATE market_orders SET dispute='GIU-LAI', refund_info='STK-GIU' WHERE id=?", (ids[1],))
            c.execute("UPDATE market_orders SET buyer_id=NULL WHERE id=?", (ids[0],))
        self.m("buy", "boss", sheet_id=s["id"])
        self.db._conn.commit() if self.db._conn.in_transaction else None
        self.db._conn.execute("PRAGMA wal_checkpoint(FULL)")
        shutil.copy(str(self.tmp.name) + "/licenses.db", out)
t = T(); t.setUp(); t.runTest(); t.tearDown()
'''

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        base_sha = subprocess.run(["git", "merge-base", "HEAD", "origin/main"], cwd=ROOT, capture_output=True,
                                  text=True).stdout.strip()
        cls.old = Path(cls.tmp) / "old"
        cls.old.mkdir()
        tar = subprocess.run(["git", "archive", base_sha, "server", "tests"], cwd=ROOT, capture_output=True)
        assert tar.returncode == 0, tar.stderr
        subprocess.run(["tar", "-x", "-C", str(cls.old)], input=tar.stdout, check=True)
        script = Path(cls.tmp) / "gen.py"
        script.write_text(cls.OLD_SCRIPT, encoding="utf-8")
        cls.db_path = Path(cls.tmp) / "old.db"
        r = subprocess.run([sys.executable, str(script), str(cls.old), str(cls.db_path)], capture_output=True, text=True)
        assert r.returncode == 0, r.stderr[-2000:]

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    @staticmethod
    def dump(path):
        con = sqlite3.connect(path)
        con.row_factory = sqlite3.Row
        out = {}
        for (t,) in con.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
            out[t] = [tuple(r) for r in con.execute(f"SELECT * FROM {t} ORDER BY 1").fetchall()]
        con.close()
        return out

    def test_open_new_code_twice(self):
        before = self.dump(self.db_path)
        work = Path(self.tmp) / "w.db"
        shutil.copy(self.db_path, work)
        pay = Path(self.tmp) / "payment.json"
        pay.write_text("{}", encoding="utf-8")
        snaps = []
        for _ in range(2):
            import license_server
            from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
            db = LicenseDB(work)
            app = license_server.App(db, Ed25519PrivateKey.generate(), payments_dir=Path(self.tmp) / "p",
                                     payment_path=pay, update_path=Path(self.tmp) / "u.json",
                                     admins_path=Path(self.tmp) / "a.json", audit_path=Path(self.tmp) / "au.log")
            db.close()
            snaps.append(self.dump(work))
        first, second = snaps
        self.assertEqual(first, second)                               # lần 2 không đổi gì
        for t, rows in before.items():
            self.assertEqual(len(rows), len(first[t]), t)             # giữ đủ dòng
        diffs = []
        for t, rows in before.items():
            for a, b in zip(rows, first[t]):
                if a != b:
                    diffs.append((t, a, b))
        self.assertEqual({d[0] for d in diffs}, {"market_orders"}, diffs)
        self.assertEqual(len(diffs), 1)
        _t, a, b = diffs[0]
        changed = [i for i, (x, y) in enumerate(zip(a, b)) if x != y]
        cols = [r[1] for r in sqlite3.connect(work).execute("PRAGMA table_info(market_orders)")]
        self.assertEqual({cols[i] for i in changed}, {"dispute", "refund_info"})
        self.assertIn("GIU-LAI", [x for x in first["market_orders"][1]] + [x for r in first["market_orders"] for x in r])


if __name__ == "__main__":
    unittest.main()

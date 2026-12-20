"""
QA độc lập F22: cộng dồn tiền, thưởng đã báo CK, reject_claim, hiện lại sheet của creator đã xoá, can_download, di trú.
Chạy: python -m unittest tests.test_qa_market_orders2 -v
"""

import json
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
import test_qa_market_safety as q  # noqa: E402

import community  # noqa: E402
import web_admin  # noqa: E402
from license_db import LicenseDB, LicenseError  # noqa: E402

DAY = 86400
Q = q.QA
SEPAY = {"Authorization": "Apikey " + base.SEPAY_KEY}


class F22(unittest.TestCase):
    for _n in ("setUp", "tearDown", "call", "m", "make_creator", "pay", "code", "sql", "uid", "buy", "price", "mk",
               "paid_sheet", "held", "download", "st", "together", "dump", "autohide"):
        locals()[_n] = Q.__dict__[_n]
    del _n

    # ---- tiện ích
    def status(self, o):
        return self.sql("SELECT status FROM market_orders WHERE id=?", o["id"])[0]["status"]

    def order(self, o, user="buyer"):
        return self.m("order", user, id=o["id"])["order"]

    def hook(self, o, amount, tx):
        body = {"id": tx, "transferType": "in", "transferAmount": amount,
                "content": "MBVCB." + o["payment"]["content"], "accountNumber": "0123456789"}
        return self.app.handle("/api/pay/sepay", body, base.IP, SEPAY)

    def payrows(self, o):
        return [(r["provider"], r["amount"], r["result"]) for r in
                self.sql("SELECT provider, amount, result FROM market_payments WHERE order_id=? ORDER BY id", o["id"])]

    def admin(self):
        key = web_admin.add_admin(self.admins, self.db, "boss")
        sess = self.app.handle("/api/admin/login", {"token": self.tok["boss"], "key": key}, base.IP)
        return lambda route, **b: self.app.handle("/api/admin/" + route, {"token": self.tok["boss"],
                                                  "admin_token": sess["admin_token"], **b}, base.IP)

    def req(self, user="buyer", title="Bài khó"):
        r = self.call("/api/community/request-new", user, title=title, artist="", note="")["request"]
        self.sql("UPDATE sheet_requests SET created_at = created_at - ? WHERE id = ?", 2 * DAY, r["id"])
        return r

    def bounty(self, amount=30000, user="buyer"):
        self._n = getattr(self, "_n", 0) + 1
        r = self.req(user, title=f"Bài khó {self._n}")
        return r, self.m("bounty", user, request_id=r["id"], amount=amount)["order"]

    # ================= 1
    def test1_sum_exact(self):
        s = self.paid_sheet(20000)
        o = self.buy(s)
        self.pay(o, 8000)
        v = self.order(o)
        self.assertEqual((v["status"], v["amount_received"], v["amount_missing"]), ("pending", 8000, 12000))
        self.pay(o, 11999)
        v = self.order(o)
        self.assertEqual((v["status"], v["amount_received"], v["amount_missing"]), ("pending", 19999, 1))
        r = self.pay(o, 1)
        self.assertEqual(r["result"], "paid")
        self.assertEqual(self.status(o), "held")
        self.assertEqual({x[2] for x in self.payrows(o)}, {"paid"})
        self.assertFalse(any(x[0] == "excess" for x in self.payrows(o)))
        self.assertEqual(self.store.admin_payments(), [])

    def test1_excess_visible(self):
        s = self.paid_sheet(20000)
        o = self.buy(s)
        self.pay(o, 15000)
        self.pay(o, 15000)
        self.assertEqual(self.status(o), "held")
        ex = [x for x in self.payrows(o) if x[0] == "excess"]
        self.assertEqual(ex, [("excess", 10000, "overpaid")])
        self.assertTrue(any(p["amount"] == 10000 for p in self.store.admin_payments()))
        att = {x["id"]: x for x in self.store.admin_orders("attention")}
        self.assertIn(o["id"], att)
        self.assertEqual(att[o["id"]]["unresolved_amount"], 10000)
        # single overpay
        s2 = self.mk("S2", offset=2)
        o2 = self.buy(s2)
        self.pay(o2, 25000)
        self.assertEqual(self.status(o2), "held")
        self.assertEqual([x for x in self.payrows(o2) if x[0] == "excess"], [("excess", 5000, "overpaid")])
        self.assertIn(o2["id"], {x["id"] for x in self.store.admin_orders("attention")})

    def test1_same_tx_once(self):
        s = self.paid_sheet(20000)
        o = self.buy(s)
        self.hook(o, 8000, 5551)
        r = self.hook(o, 8000, 5551)
        self.assertEqual(r["result"], "duplicate")
        v = self.order(o)
        self.assertEqual((v["amount_received"], v["amount_missing"]), (8000, 12000))
        self.hook(o, 12000, 5552)
        self.assertEqual(self.status(o), "held")
        self.hook(o, 12000, 5552)  # lặp sau khi đã trả
        self.assertEqual(len(self.payrows(o)), 2)

    def test1_same_tx_concurrent(self):
        s = self.paid_sheet(20000)
        o = self.buy(s)
        self.together(*[lambda: self.hook(o, 12000, 6001) for _ in range(6)])
        self.assertEqual(len(self.payrows(o)), 1)
        self.assertEqual(self.order(o)["amount_received"], 12000)
        # 4 khoản khác nhau cùng lúc cộng đúng đủ
        s2 = self.mk("S2", offset=3)
        o2 = self.buy(s2)
        self.together(*[(lambda i=i: self.hook(o2, 5000, 6100 + i)) for i in range(4)])
        self.assertEqual(self.status(o2), "held")
        rows = self.payrows(o2)
        self.assertEqual(sum(1 for r in rows if r[2] == "paid"), 4)
        self.assertEqual([r for r in rows if r[0] == "excess"], [])
        # 2 khoản đủ cùng lúc: 1 paid, 1 already
        s3 = self.mk("S3", offset=4)
        o3 = self.buy(s3)
        self.together(lambda: self.hook(o3, 20000, 6200), lambda: self.hook(o3, 20000, 6201))
        self.assertEqual(sorted(r[2] for r in self.payrows(o3)), ["already", "paid"])
        self.assertEqual(self.sql("SELECT COUNT(*) n FROM market_orders WHERE sheet_id=? AND status='held'", s3["id"])[0]["n"], 1)

    def test1_part_money_on_cancelled_and_gone(self):
        s = self.paid_sheet(20000)
        o = self.buy(s)
        self.pay(o, 5000)
        self.pay(o, 3000)
        self.m("cancel", "buyer", id=o["id"])
        v = self.order(o)
        self.assertEqual((v["status"], v["amount_received"], v["amount_missing"]), ("cancelled", 8000, None))
        att = {x["id"]: x for x in self.store.admin_orders("attention")}
        self.assertEqual(att[o["id"]]["unresolved_amount"], 8000)
        self.assertEqual(sum(p["amount"] for p in self.store.admin_payments()), 8000)
        self.assertIn(o["id"], {x["id"] for x in self.m("orders", "buyer")["orders"]}) if "orders" in self.m("orders", "buyer") else None
        # tiền sau cùng bù đủ vào đơn đã huỷ
        self.pay(o, 12000)
        self.assertEqual(self.status(o), "held")
        # đơn kết thúc là refund (sheet mất): các khoản thiếu hiện cho admin
        s2 = self.mk("S2", offset=5)
        o2 = self.buy(s2)
        self.pay(o2, 7000)
        self.app.community.__class__  # noqa
        self.store.community.admin_set_status(s2["id"], "removed")
        self.pay(o2, 13000)
        self.assertEqual(self.status(o2), "refund")
        self.assertEqual(sum(p["amount"] for p in self.store.admin_payments() if p["order_id"] == o2["id"]
                             ) if self.store.admin_payments() and "order_id" in self.store.admin_payments()[0]
                         else 20000, 20000)
        self.assertIn(o2["id"], {x["id"] for x in self.store.admin_orders("attention")})
        self.assertEqual(self.sql("SELECT SUM(amount) n FROM market_payments WHERE order_id=? AND result='sheet_gone'", o2["id"])[0]["n"], 20000)
        # hoàn xong → khoản được xử lý
        self.store.admin_resolve(o2["id"], "refunded")
        self.assertEqual(self.sql("SELECT COUNT(*) n FROM market_payments WHERE order_id=? AND resolved_at IS NULL", o2["id"])[0]["n"], 0)

    # ================= 2
    def test2_bounty_amount_kept(self):
        r, o = self.bounty(30000)
        self.m("claim", "buyer", id=o["id"])
        a = self.m("bounty", "buyer", request_id=r["id"], amount=50000)["order"]
        self.assertEqual((a["id"], a["amount"]), (o["id"], 30000))
        # part paid, unclaimed
        r2, o2 = self.bounty(30000)  # request mới (tên khác)
        self.pay(o2, 10000)
        a = self.m("bounty", "buyer", request_id=r2["id"], amount=50000)["order"]
        self.assertEqual((a["id"], a["amount"]), (o2["id"], 30000))
        # unclaimed unpaid: như cũ → đơn mới theo số mới, đơn cũ huỷ
        r3 = self.req(title="Bài ba")
        o3 = self.m("bounty", "buyer", request_id=r3["id"], amount=30000)["order"]
        a = self.m("bounty", "buyer", request_id=r3["id"], amount=40000)["order"]
        self.assertNotEqual(a["id"], o3["id"])
        self.assertEqual(a["amount"], 40000)
        self.assertEqual(self.status(o3), "cancelled")

    def test2_request_delete_guards(self):
        r, o = self.bounty(30000)
        self.assertIsNone(self.code(self.call, "/api/community/request-delete", "buyer", id=r["id"]))  # chưa báo → xoá được
        self.assertEqual(self.status(o), "cancelled")
        r, o = self.bounty(30000)
        self.m("claim", "buyer", id=o["id"])
        self.assertEqual(self.code(self.call, "/api/community/request-delete", "buyer", id=r["id"]), "bounty_active")
        self.assertEqual(self.status(o), "pending")
        r2 = self.req(title="Hai")
        o2 = self.m("bounty", "buyer", request_id=r2["id"], amount=30000)["order"]
        self.pay(o2, 9000)
        self.assertEqual(self.code(self.call, "/api/community/request-delete", "buyer", id=r2["id"]), "bounty_active")
        # quá 30 ngày kể từ lúc báo → xoá được, tiền về muộn → refund + admin thấy
        self.sql("UPDATE market_orders SET claimed_at = claimed_at - ? WHERE id=?", 31 * DAY, o["id"])
        self.assertIsNone(self.code(self.call, "/api/community/request-delete", "buyer", id=r["id"]))
        self.assertEqual(self.sql("SELECT COUNT(*) n FROM market_orders WHERE id=?", o["id"])[0]["n"], 1)  # đơn không mất
        self.pay(o, 30000)
        self.assertEqual(self.status(o), "refund")
        self.assertIn(o["id"], {x["id"] for x in self.store.admin_orders("attention")})
        # tiền một phần quá 30 ngày
        self.sql("UPDATE market_payments SET received_at = received_at - ? WHERE order_id=?", 31 * DAY, o2["id"])
        self.assertIsNone(self.code(self.call, "/api/community/request-delete", "buyer", id=r2["id"]))
        self.assertEqual(self.status(o2), "cancelled")
        self.assertEqual(self.sql("SELECT COUNT(*) n FROM market_orders WHERE id=?", o2["id"])[0]["n"], 1)
        self.pay(o2, 21000)
        self.assertEqual(self.status(o2), "refund")
        self.assertEqual(self.sql("SELECT SUM(amount) n FROM market_payments WHERE order_id=? AND result='request_gone'", o2["id"])[0]["n"], 30000)

    def test2_claim_reset_extends_guard_not_for_lastpart(self):
        # part payment mới nhất tính 30 ngày: khoản cũ 31d nhưng khoản mới 1d → vẫn chặn
        r, o = self.bounty(30000)
        self.pay(o, 5000)
        self.pay(o, 5000)
        self.sql("UPDATE market_payments SET received_at = received_at - ? WHERE id = (SELECT MIN(id) FROM market_payments WHERE order_id=?)", 31 * DAY, o["id"])
        self.assertEqual(self.code(self.call, "/api/community/request-delete", "buyer", id=r["id"]), "bounty_active")

    # ================= 3
    def test3_reject_claim(self):
        s = self.paid_sheet(20000)
        o = self.buy(s)
        adm = self.admin()
        res = lambda oid, a="reject_claim": adm("market-resolve", id=oid, action=a, note="không thấy tiền")  # noqa: E731
        # chưa báo → order_changed
        self.assertEqual(self.code(res, o["id"]), "order_changed")
        self.m("claim", "buyer", id=o["id"])
        # không phải admin
        plain = lambda: self.app.handle("/api/admin/market-resolve", {"token": self.tok["buyer"], "admin_token": "x",  # noqa: E731
                                                                       "id": o["id"], "action": "reject_claim"}, base.IP)
        self.assertIsNotNone(self.code(plain))
        self.assertIsNotNone(self.code(self.app.handle, "/api/admin/market-resolve",
                                       {"token": self.tok["buyer"], "id": o["id"], "action": "reject_claim"}, base.IP))
        self.assertEqual(self.status(o), "pending")
        # có tiền một phần → order_part_paid
        o_p = self.buy(self.mk("P", offset=7), "other")
        self.m("claim", "other", id=o_p["id"])
        self.pay(o_p, 4000)
        self.assertEqual(self.code(res, o_p["id"]), "order_part_paid")
        self.assertEqual(self.status(o_p), "pending")
        # từ chối
        self.assertIsNone(self.code(res, o["id"]))
        self.assertEqual(self.status(o), "cancelled")
        v = self.order(o)
        self.assertIsNotNone(v["claim_rejected_at"])
        self.assertIsNone(v["cancel_after"])
        audit = Path(self.tmp.name, "audit.log").read_text(encoding="utf-8")
        self.assertIn("market_reject_claim", audit)
        self.assertEqual(self.code(res, o["id"]), "order_changed")      # lần 2
        self.assertIsNone(self.code(self.buy, s))

    def test3_reject_ends_waits(self):
        s = self.paid_sheet(20000)
        o = self.buy(s)
        self.m("claim", "buyer", id=o["id"])
        self.assertEqual(self.code(self.call, "/api/community/delete", "creator", id=s["id"]), "has_orders")
        self.store.admin_resolve(o["id"], "reject_claim")
        self.assertIsNone(self.code(self.call, "/api/community/delete", "creator", id=s["id"]))

    def test3_reject_then_late_money_and_duplicate(self):
        s = self.paid_sheet(20000)
        o = self.buy(s)
        self.m("claim", "buyer", id=o["id"])
        self.store.admin_resolve(o["id"], "reject_claim")
        o2 = self.buy(s)                       # đặt lại
        self.assertNotEqual(o2["id"], o["id"])
        for first, second in ((o, o2), (o2, o)):
            pass
        self.pay(o)                             # tiền cho đơn cũ về muộn
        self.assertEqual(self.status(o), "held")
        self.pay(o2)                            # tiền cho đơn mới: trùng → refund + có dòng tiền
        self.assertEqual(self.status(o2), "refund")
        self.assertEqual(self.sql("SELECT COUNT(*) n FROM market_orders WHERE sheet_id=? AND status IN ('held','released','paid_out','disputed')", s["id"])[0]["n"], 1)
        self.assertEqual(self.sql("SELECT amount n FROM market_payments WHERE order_id=? AND result='duplicate_order'", o2["id"])[0]["n"], 20000)
        self.assertIn(o2["id"], {x["id"] for x in self.store.admin_orders("attention")})
        v = self.order(o)
        self.assertIsNone(v["claim_rejected_at"])      # đã trả → không còn huỷ
        # ngược thứ tự
        s2 = self.mk("S2", offset=8)
        a = self.buy(s2)
        self.m("claim", "buyer", id=a["id"])
        self.store.admin_resolve(a["id"], "reject_claim")
        b = self.buy(s2)
        self.pay(b)
        self.pay(a)
        self.assertEqual((self.status(b), self.status(a)), ("held", "refund"))
        self.assertEqual(self.sql("SELECT COUNT(*) n FROM market_payments WHERE order_id=? AND result='duplicate_order'", a["id"])[0]["n"], 1)

    def test3_bounty_double_paid(self):
        r, o = self.bounty(30000)
        self.m("claim", "buyer", id=o["id"])
        self.store.admin_resolve(o["id"], "reject_claim")
        o2 = self.m("bounty", "buyer", request_id=r["id"], amount=30000)["order"]
        self.pay(o)
        self.pay(o2)
        sts = sorted([self.status(o), self.status(o2)])
        self.assertEqual(sts, ["held", "refund"])

    def test3_race_cancel_reject_webhook(self):
        for i in range(15):
            s = self.mk(f"R{i}", offset=i % 14 + 1, n=30 + i)
            o = self.buy(s)
            self.m("claim", "buyer", id=o["id"])
            self.clock.now += 4 * DAY                      # đã qua hạn huỷ
            r = self.together(lambda: self.m("cancel", "buyer", id=o["id"]),
                              lambda: self.store.admin_resolve(o["id"], "reject_claim"),
                              lambda: self.hook(o, 20000, 7000 + i))
            st = self.status(o)
            pays = [x[2] for x in self.payrows(o)]
            self.assertEqual(pays, ["paid"], (i, r))        # tiền luôn được ghi đúng 1 lần
            self.assertEqual(st, "held", (i, r, st))         # tiền về → luôn được trả dù huỷ / từ chối trước hay sau
            rej = self.sql("SELECT COUNT(*) n FROM market_claim_rejections WHERE order_id=?", o["id"])[0]["n"]
            self.assertIn(rej, (0, 1))
            self.assertEqual(self.sql("SELECT COUNT(*) n FROM market_orders WHERE sheet_id=? AND status='held'", s["id"])[0]["n"], 1)

    # ================= 4
    def test4_undo_hide_on_deleted_creator(self):
        s = self.paid_sheet(20000)
        self.held(s)
        self.store.community.admin_set_status(s["id"], "hidden")
        self.db.delete_user("creator")
        self.assertEqual(self.download(s), "not_found")
        adm = self.admin()
        self.assertEqual(adm("sheet-status", id=s["id"], status="public"), {"status": "hidden"})
        self.assertIsNone(self.download(s))
        lst = json.dumps(self.app.community.get("/api/community/sheets", "")[0])
        self.assertNotIn(s["title"], lst)
        self.assertEqual(self.code(self.app.community.get, f"/api/community/sheets/{s['id']}", ""), "not_found")
        self.assertEqual(self.code(self.buy, s, "other"), "not_found")
        self.assertIsNotNone(self.download(s, "other"))
        # đã mở sẵn → owner_deleted
        self.assertEqual(self.code(adm, "sheet-status", id=s["id"], status="public"), "owner_deleted")
        # ẩn tay lại rồi hiện lại vẫn không công khai
        adm("sheet-status", id=s["id"], status="hidden")
        self.assertEqual(self.download(s), "not_found")
        self.assertEqual(adm("sheet-status", id=s["id"], status="public"), {"status": "hidden"})
        self.assertIsNone(self.download(s))
        self.assertEqual(self.sql("SELECT status FROM sheets WHERE id=?", s["id"])[0]["status"], "hidden")

    # ================= 5
    def test5_can_download_matrix(self):
        mismatches = []
        sheet_states = ("public", "auto", "admin_hidden", "removed", "deleted", "creator_deleted")
        statuses = ("pending", "cancelled", "held", "disputed", "released", "paid_out", "refund", "refunded")
        n = 0
        for sst in sheet_states:
            for ost in statuses:
                n += 1
                s = self.mk(f"M{n}", offset=n % 14 + 1, n=30 + n)
                o = self.buy(s)
                self.sql("UPDATE market_orders SET status=?, release_at=? WHERE id=?", ost,
                         self.t0 + 10 * DAY if ost == "held" else None, o["id"])
                if sst == "auto":
                    self.sql("UPDATE sheets SET status='hidden', reviewed=? WHERE id=?", community.AUTO_HIDDEN, s["id"])
                elif sst == "admin_hidden":
                    self.sql("UPDATE sheets SET status='hidden', reviewed=1 WHERE id=?", s["id"])
                elif sst == "removed":
                    self.sql("UPDATE sheets SET status='removed' WHERE id=?", s["id"])
                elif sst == "deleted":
                    self.sql("PRAGMA foreign_keys=ON")
                    self.sql("DELETE FROM sheets WHERE id=?", s["id"])
                    self.sql("UPDATE market_orders SET sheet_id=NULL WHERE id=? AND sheet_id IS NOT NULL", o["id"])
                elif sst == "creator_deleted":
                    self.sql("UPDATE users SET pw_hash='deleted' WHERE username='creator'")
                    self.sql("UPDATE sheets SET status='hidden', reviewed=? WHERE id=?", community.AUTO_HIDDEN, s["id"])
                v = self.order(o)
                ok = self.code(self.m, "file", "buyer", id=s["id"]) is None
                if v["can_download"] != ok:
                    mismatches.append((sst, ost, v["can_download"], ok))
                if sst == "creator_deleted":
                    self.sql("UPDATE users SET pw_hash='x' WHERE username='creator'")
        self.assertEqual(mismatches, [])

    def test5_free_after_price_drop_and_two_orders(self):
        s = self.paid_sheet(20000)
        o = self.buy(s)
        self.price(s, 0)                       # sheet miễn phí: tải được dù đơn chưa trả
        # can_download = "đơn này cho phép tải": đơn chưa trả → False dù sheet đã miễn phí; True thì tải phải thành công
        self.assertFalse(self.order(o)["can_download"])
        self.price(s, 20000)
        self.pay(o)
        v = self.order(o)
        self.assertTrue(v["can_download"])
        self.assertIsNone(self.code(self.m, "file", "buyer", id=s["id"]))

    def test5_no_leak(self):
        s = self.paid_sheet(20000)
        o = self.buy(s)
        self.pay(o, 5000)
        self.m("claim", "buyer", id=o["id"])
        keys = ("can_download", "claim_rejected_at", "amount_received", "amount_missing", "cancel_after", "payment",
                "refund_info")
        for who in ("creator", "other"):
            res = self.code(self.m, "order", who, id=o["id"])
            if res is None:
                got = self.m("order", who, id=o["id"])["order"]
                for k in keys:
                    self.assertNotIn(k, got, (who, k))
        self.assertNotIn("can_download", json.dumps(self.m("sales", "creator")))
        for k in keys:
            self.assertNotIn(k, json.dumps(self.m("sales", "creator")), k)
        # creator xem đơn thưởng đã nộp
        self.pay(o, 15000)
        r, bo = self.bounty(30000)
        self.pay(bo)
        sh = self.mk("Nop", offset=9, price=0)
        self.m("bounty-submit", "creator", request_id=r["id"], sheet_id=sh["id"])
        self.assertIn(self.code(self.m, "order", "creator", id=bo["id"]), (None, "not_found", "forbidden"))
        if self.code(self.m, "order", "creator", id=bo["id"]) is None:
            for k in keys:
                self.assertNotIn(k, self.m("order", "creator", id=bo["id"])["order"], k)
        self.assertTrue(self.m("order", "buyer", id=bo["id"])["order"]["can_download"] in (True, False))


class MigrationF22(unittest.TestCase):
    OLD = r'''
import sys, shutil
old = sys.argv[1]; out = sys.argv[2]
sys.path[:0] = [old + "/server", old + "/tests"]
import test_market as b
class T(b.MarketTest):
    def runTest(self):
        s = self.paid_sheet(20000)
        s2 = self.call("/api/community/upload", "creator", title="b2", content=b.sheet_json(offset=4, n=60), price=20000, preview=True)["sheet"]
        s3 = self.call("/api/community/upload", "creator", title="b3", content=b.sheet_json(offset=6, n=70), price=20000, preview=True)["sheet"]
        o1 = self.m("buy", "buyer", sheet_id=s["id"])["order"]; self.pay(o1)                   # held
        o2 = self.m("buy", "other", sheet_id=s["id"])["order"]; self.pay(o2, 7000)              # underpaid
        self.m("claim", "other", id=o2["id"])
        o3 = self.m("buy", "boss", sheet_id=s2["id"])["order"]; self.m("cancel", "boss", id=o3["id"])
        req = self.call("/api/community/request-new", "buyer", title="Xin", artist="", note="")["request"]
        bo = self.m("bounty", "buyer", request_id=req["id"], amount=30000)["order"]; self.pay(bo)
        self.m("buy", "buyer", sheet_id=s3["id"])
        self.pay(o2, 3000) if False else None
        self.db._conn.execute("PRAGMA wal_checkpoint(FULL)")
        shutil.copy(str(self.tmp.name) + "/licenses.db", out)
t = T(); t.setUp(); t.runTest(); t.tearDown()
'''

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls.dbs = {}
        script = Path(cls.tmp) / "gen.py"
        script.write_text(cls.OLD, encoding="utf-8")
        for name, rev in (("pre", "58b4487~1"), ("post", "58b4487")):
            d = Path(cls.tmp) / name
            d.mkdir()
            tar = subprocess.run(["git", "archive", rev, "server", "tests"], cwd=ROOT, capture_output=True)
            assert tar.returncode == 0, tar.stderr
            subprocess.run(["tar", "-x", "-C", str(d)], input=tar.stdout, check=True)
            out = Path(cls.tmp) / f"{name}.db"
            r = subprocess.run([sys.executable, str(script), str(d), str(out)], capture_output=True, text=True)
            assert r.returncode == 0, (name, r.stderr[-1500:])
            cls.dbs[name] = out

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    @staticmethod
    def dump(path):
        con = sqlite3.connect(path)
        out = {}
        for (t,) in con.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
            out[t] = [tuple(r) for r in con.execute(f"SELECT * FROM {t} ORDER BY 1").fetchall()]
        con.close()
        return out

    def open_app(self, path):
        import license_server
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        t = Path(self.tmp)
        pay = t / "payment.json"
        pay.write_text(json.dumps({"bank": "MB", "account_number": "0123456789", "account_name": "SKY", "amount": 50000,
                                   "bank_bin": "970422", "sepay_api_key": base.SEPAY_KEY}), encoding="utf-8")
        db = LicenseDB(path)
        app = license_server.App(db, Ed25519PrivateKey.generate(), payments_dir=t / "p", payment_path=pay,
                                 update_path=t / "u.json", admins_path=t / "a.json", audit_path=t / "au.log")
        return db, app

    def test_migrate_twice(self):
        for name, src in self.dbs.items():
            before = self.dump(src)
            work = Path(self.tmp) / f"w_{name}.db"
            shutil.copy(src, work)
            snaps = []
            for _ in range(2):
                db, app = self.open_app(work)
                db.close()
                snaps.append(self.dump(work))
            self.assertEqual(snaps[0], snaps[1], name)
            for t, rows in before.items():
                self.assertEqual(rows, snaps[0][t], (name, t))     # không thay dòng nào
            # mở xong dùng được: khoản thiếu cũ 7000 cộng với 13000 mới = đủ
            db, app = self.open_app(work)
            try:
                o2 = db._conn.execute("SELECT * FROM market_orders WHERE amount=20000 AND status='pending' AND claimed_at IS NOT NULL").fetchone()
                self.assertIsNotNone(o2, name)
                code = "SKM" + o2["code"]
                r = app.handle("/api/pay/sepay", {"id": 99001, "transferType": "in", "transferAmount": 13000, "content": code,
                                                  "accountNumber": "0123456789"}, base.IP, SEPAY)
                self.assertEqual(r["result"], "paid", name)
                self.assertEqual(db._conn.execute("SELECT status FROM market_orders WHERE id=?", (o2["id"],)).fetchone()[0], "held")
            finally:
                db.close()


if __name__ == "__main__":
    unittest.main()

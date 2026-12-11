"""
Test thư viện sheet cộng đồng: máy chủ thật (cổng ngẫu nhiên, DB tạm) ↔ community_client, và trang web.

Chạy: python -m unittest tests.test_community -v
"""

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

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: E402

import community  # noqa: E402
import license_server  # noqa: E402
import player  # noqa: E402
from community_client import CommunityClient, CommunityError, find_downloaded  # noqa: E402
from license_db import LicenseDB, LicenseError  # noqa: E402

KEYS = community.KEY_LAYOUT
DEV_A = "a" * 32
DEV_B = "b" * 32


def app_sheet(n=12, step=0.25, offset=0):
    return json.dumps({"events": [{"time": i * step, "duration": 0.1, "key": KEYS[(i + offset) % 15]}
                                  for i in range(n)]})


def skystudio(n=10, encrypted=False):
    notes = [{"time": i * 300, "key": f"1Key{(i * 2) % 15}"} for i in range(n)]
    song = {"name": "Bài Sky Studio", "bpm": 120, "songNotes": notes}
    if encrypted:
        text = json.dumps(notes)
        song["songNotes"] = [ord(ch) - community.ENCRYPTED_MASK[i % 32] for i, ch in enumerate(text)]
        song["isEncrypted"] = True
    return json.dumps([song])


class FakeLicense:
    """Thay license_client.LicenseClient: chỉ cần server_url, token, device_id."""

    def __init__(self, url, token="", device_id=DEV_A):
        self.server_url, self.token, self.device_id = url, token, device_id
        self.expired = False

    def session_expired(self):
        self.expired = True
        self.token = ""


class CommunityTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        tmp = Path(self.tmp.name)
        self.db = LicenseDB(tmp / "licenses.db")
        self.app = license_server.App(self.db, Ed25519PrivateKey.generate(), payments_dir=tmp / "payments",
                                      payment_path=tmp / "payment.json", update_path=tmp / "update.json")
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), license_server.make_handler(
            self.app, license_server.RateLimiter(), trust_proxy=False))
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.sheets = tmp / "sheets"
        self.store = self.app.community.store

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.db.close()
        self.tmp.cleanup()

    def user(self, name, age_days: float = 2):
        """Tài khoản test; mặc định đã tạo 2 ngày (báo cáo chỉ tính tài khoản ≥ 24 giờ)."""
        token = self.db.register(name, "matkhau1")
        uid = self.db.user_for_token(token)["id"]
        self.db._conn.execute("UPDATE users SET created_at = created_at - ? WHERE id = ?", (int(age_days * 86400), uid))
        return token, uid

    def client(self, token="", device=DEV_A):
        return CommunityClient(FakeLicense(self.url, token, device))

    def get(self, path):
        try:
            with urllib.request.urlopen(self.url + path) as resp:
                return resp.status, resp.headers, resp.read()
        except urllib.error.HTTPError as exc:
            return exc.code, exc.headers, exc.read()

    def assertCode(self, code, fn, *args, **kw):
        with self.assertRaises((CommunityError, LicenseError)) as ctx:
            fn(*args, **kw)
        self.assertEqual(ctx.exception.code, code)

    # ------------------------------------------------------------ app ↔ máy chủ

    def test_upload_browse_download_like(self):
        token, _ = self.user("khach1")
        src = Path(self.tmp.name) / "Bắc Bling.json"
        src.write_text(app_sheet(), encoding="utf-8")
        c = self.client(token)
        meta = c.upload(src, "  Bắc   Bling ", "Hoà Minzy", "dòng 1\n\n\n\ndòng 2")
        self.assertEqual((meta["title"], meta["uploader"], meta["notes"]), ("Bắc Bling", "khach1", 12))
        self.assertEqual(meta["description"], "dòng 1\n\ndòng 2")
        self.assertCode("duplicate", c.upload, src, "Tên khác")  # cùng chuỗi nốt

        anon = self.client(device=DEV_B)  # xem / tải không cần đăng nhập
        for q in ("bac bling", "BLING hoa", "khach1", "minzy"):
            self.assertEqual([i["id"] for i in anon.search(q)["items"]], [meta["id"]], q)
        self.assertEqual(anon.search("khongco")["total"], 0)
        detail = anon.detail(meta["id"])
        self.assertEqual(len(detail["events"]), 12)

        path = anon.download(meta["id"], self.sheets)
        self.assertEqual(path.name, "Bắc Bling.json")
        info = player.sheet_info(path)  # app đọc được như sheet bình thường
        self.assertEqual((info["notes"], info["community_id"]), (12, meta["id"]))
        self.assertEqual(player.load_sheet(str(path))[0]["key"], "y")
        self.assertEqual(anon.download(meta["id"], self.sheets), path)  # tải lại → ghi đè, không nhân bản
        self.assertEqual(find_downloaded(self.sheets, meta["id"]), path)
        self.assertEqual(anon.search()["items"][0]["downloads"], 2)

        self.assertCode("not_logged_in", anon.like, meta["id"], True)   # thích cần tài khoản
        self.assertEqual(anon.liked([meta["id"]]), set())               # chưa đăng nhập → không hỏi máy chủ
        # Mã thiết bị giả không còn được tính lượt thích
        self.assertCode("not_logged_in", self.app.handle, "/api/community/like",
                        {"device_id": DEV_B, "id": meta["id"], "like": True})
        fan = self.client(self.user("fan")[0])
        self.assertEqual(c.like(meta["id"], True)["likes"], 1)
        self.assertEqual(c.like(meta["id"], True)["likes"], 1)          # thích lại không cộng thêm
        self.assertEqual(fan.like(meta["id"], True)["likes"], 2)
        self.assertEqual(fan.liked([meta["id"], 999]), {meta["id"]})
        self.assertEqual(fan.like(meta["id"], False)["likes"], 1)
        self.assertEqual(fan.liked([meta["id"]]), set())
        self.assertEqual(anon.search(sort="top")["items"][0]["likes"], 1)

    def test_name_clash_gets_suffix(self):
        token, _ = self.user("khach1")
        self.sheets.mkdir()
        (self.sheets / "Blue.json").write_text(app_sheet(offset=3), encoding="utf-8")  # bài riêng trùng tên
        src = Path(self.tmp.name) / "x.json"
        src.write_text(app_sheet(), encoding="utf-8")
        meta = self.client(token).upload(src, "Blue")
        self.assertEqual(self.client().download(meta["id"], self.sheets).name, "Blue (2).json")

    def test_upload_needs_login_and_expired_session(self):
        src = Path(self.tmp.name) / "x.json"
        src.write_text(app_sheet(), encoding="utf-8")
        self.assertCode("not_logged_in", self.client().upload, src, "x")
        c = self.client("token-het-han")
        self.assertCode("not_logged_in", c.upload, src, "x")
        self.assertTrue(c.license.expired)  # app tự đăng xuất phiên hỏng

    def test_report_hides_after_three_accounts(self):
        owner, owner_id = self.user("chu")
        src = Path(self.tmp.name) / "x.json"
        src.write_text(app_sheet(), encoding="utf-8")
        meta = self.client(owner).upload(src, "Bài bị báo cáo")
        self.assertCode("not_logged_in", self.client(device=DEV_B).report, meta["id"], "spam")  # theo máy: không
        self.assertCode("own_sheet", self.client(owner).report, meta["id"], "spam")
        t1, _ = self.user("nguoi1")
        self.assertCode("bad_reason", self.client(t1).report, meta["id"], "ghet")
        for _ in range(3):
            self.client(t1).report(meta["id"], "copyright", "trùng")  # 1 người báo nhiều lần = 1
        self.assertEqual(self.client().search()["total"], 1)
        for name in ("nguoi2", "nguoi3"):
            self.client(self.user(name)[0]).report(meta["id"], "spam")
        self.assertEqual(self.client().search()["total"], 0)               # tự ẩn
        self.assertCode("not_found", self.client().detail, meta["id"])
        mine = self.client(owner).mine()["items"]
        self.assertEqual([(i["id"], i["status"]) for i in mine], [(meta["id"], "hidden")])
        self.store.admin_set_status(meta["id"], "public")                   # chủ app hiện lại → xoá báo cáo
        self.assertEqual(self.client().search()["total"], 1)
        self.assertEqual(self.store.admin_reports(meta["id"]), [])
        for name in ("nguoi1", "nguoi2", "nguoi3"):                         # đã duyệt → báo lại không ẩn nữa
            self.client(self.db.login(name, "matkhau1")).report(meta["id"], "spam")
        self.assertEqual(self.client().search()["total"], 1)
        self.assertEqual(len(self.store.admin_reports(meta["id"])), 3)      # nhưng chủ app vẫn thấy
        self.store.admin_set_status(meta["id"], "removed")                  # gỡ hẳn → không đăng lại được
        self.assertCode("removed_sheet", self.client(owner).upload, src, "Đăng lại")
        self.assertEqual(self.client(owner).mine()["items"], [])

    def test_new_accounts_cannot_auto_hide(self):
        owner, _ = self.user("chu")
        src = Path(self.tmp.name) / "x.json"
        src.write_text(app_sheet(), encoding="utf-8")
        meta = self.client(owner).upload(src, "Bài")
        for name in ("moi1", "moi2", "moi3"):                               # tài khoản vừa tạo
            self.client(self.user(name, age_days=0)[0]).report(meta["id"], "spam")
        self.assertEqual(self.client().search()["total"], 1)
        self.assertEqual(len(self.store.admin_reports(meta["id"])), 3)

    def test_deleting_hidden_sheet_keeps_tombstone(self):
        owner, owner_id = self.user("chu")
        src = Path(self.tmp.name) / "x.json"
        src.write_text(app_sheet(), encoding="utf-8")
        meta = self.client(owner).upload(src, "Bài")
        for name in ("bc1", "bc2", "bc3"):
            self.client(self.user(name)[0]).report(meta["id"], "copyright")
        self.client(owner).delete(meta["id"])                               # xoá lúc đang ẩn
        self.assertCode("removed_sheet", self.client(owner).upload, src, "Đăng lại để né")
        self.assertEqual(self.client(owner).mine()["items"], [])
        self.db.delete_user("chu")                                          # xoá tài khoản → xoá hết
        self.assertEqual(self.store.admin_list(), [])

    def test_edit_delete_own_only(self):
        owner, _ = self.user("chu")
        other, _ = self.user("khac")
        src = Path(self.tmp.name) / "x.json"
        src.write_text(app_sheet(), encoding="utf-8")
        meta = self.client(owner).upload(src, "Tên cũ")
        resp = self.app.handle("/api/community/edit", {"token": owner, "id": meta["id"], "title": "Tên mới",
                                                       "artist": "Ca sĩ", "description": ""})
        self.assertEqual(resp["sheet"]["title"], "Tên mới")
        self.assertEqual(self.client().search("ten moi")["total"], 1)
        self.assertCode("not_found", self.app.handle, "/api/community/edit",
                        {"token": other, "id": meta["id"], "title": "Chiếm"})
        self.assertCode("bad_title", self.app.handle, "/api/community/edit",
                        {"token": owner, "id": meta["id"], "title": "   "})
        self.assertCode("not_found", self.client(other).delete, meta["id"])
        self.client(owner).delete(meta["id"])
        self.assertEqual(self.client().search()["total"], 0)

    def test_delete_user_removes_sheets_likes_reports(self):
        owner, owner_id = self.user("chu")
        fan, fan_id = self.user("fan")
        src = Path(self.tmp.name) / "x.json"
        src.write_text(app_sheet(), encoding="utf-8")
        meta = self.client(owner).upload(src, "Của chủ")
        src.write_text(app_sheet(offset=5), encoding="utf-8")
        meta2 = self.client(fan).upload(src, "Của fan")
        self.client(fan).like(meta["id"], True)
        self.client(fan).report(meta["id"], "spam")
        result = self.db.delete_user("fan")
        self.assertEqual((result["sheets"], result["sheet_likes"], result["sheet_reports"]), (1, 1, 1))
        self.assertCode("not_found", self.client().detail, meta2["id"])
        self.assertEqual(self.client().search()["items"][0]["likes"], 0)
        self.assertEqual(self.store.admin_reports(meta["id"]), [])

    def test_comments(self):
        owner, _ = self.user("chu")
        fan, _ = self.user("fan")
        other, _ = self.user("khac")
        src = Path(self.tmp.name) / "x.json"
        src.write_text(app_sheet(), encoding="utf-8")
        sid = self.client(owner).upload(src, "Bài")["id"]
        h = self.app.handle
        self.assertCode("not_logged_in", h, "/api/community/comment", {"id": sid, "body": "hay"})
        self.assertCode("empty_comment", h, "/api/community/comment", {"token": fan, "id": sid, "body": " \n\t "})
        self.assertCode("not_found", h, "/api/community/comment", {"token": fan, "id": 999, "body": "hay"})
        first = h("/api/community/comment", {"token": fan, "id": sid, "body": "  Hay quá\n\n\n\nnghe êm  "})["comment"]
        self.assertEqual((first["user"], first["body"]), ("fan", "Hay quá\n\nnghe êm"))
        long = h("/api/community/comment", {"token": other, "id": sid, "body": "x" * 5000})["comment"]
        self.assertEqual(len(long["body"]), community.MAX_COMMENT)

        status, _, raw = self.get(f"/api/community/sheets/{sid}/comments")  # xem không cần đăng nhập
        data = json.loads(raw)
        self.assertEqual(status, 200)
        self.assertEqual([c["id"] for c in data["items"]], [long["id"], first["id"]])  # mới nhất trước
        self.assertFalse(data["more"])
        self.assertEqual(self.client().detail(sid)["sheet"]["comments"], 2)
        self.assertEqual(self.client().search()["items"][0]["comments"], 2)

        # Xoá: người viết hoặc người đăng bài; người khác không được (báo not_found, không lộ có hay không)
        self.assertCode("not_found", h, "/api/community/comment-delete", {"token": other, "id": first["id"]})
        h("/api/community/comment-delete", {"token": owner, "id": long["id"]})
        h("/api/community/comment-delete", {"token": fan, "id": first["id"]})
        self.assertEqual(self.store.comments(sid)["items"], [])

        # Phân trang bằng before
        for i in range(community.COMMENT_PAGE + 3):
            h("/api/community/comment", {"token": fan, "id": sid, "body": f"c{i}"})
        page1 = self.store.comments(sid)
        self.assertTrue(page1["more"])
        self.assertEqual(len(page1["items"]), community.COMMENT_PAGE)
        page2 = json.loads(self.get(f"/api/community/sheets/{sid}/comments?before={page1['items'][-1]['id']}")[2])
        self.assertEqual([c["body"] for c in page2["items"]], ["c2", "c1", "c0"])
        self.assertFalse(page2["more"])
        self.assertEqual(self.get(f"/api/community/sheets/{sid}/comments?before=abc")[0], 400)
        self.assertEqual(self.get("/api/community/sheets/999/comments")[0], 404)

        # Giới hạn / ngày
        uid = self.db.user_for_token(other)["id"]
        self.db._conn.executemany("INSERT INTO sheet_comments (sheet_id, user_id, body, created_at) VALUES (?, ?, 'x', ?)",
                                  [(sid, uid, 2_000_000_000)] * community.MAX_COMMENTS_PER_DAY)
        self.assertCode("comment_limit", h, "/api/community/comment", {"token": other, "id": sid, "body": "nữa"})

        # Bài bị ẩn → không xem / bình luận được nữa
        self.store.admin_set_status(sid, "hidden")
        self.assertEqual(self.get(f"/api/community/sheets/{sid}/comments")[0], 404)
        self.assertCode("not_found", h, "/api/community/comment", {"token": fan, "id": sid, "body": "hay"})

    def test_ratings(self):
        owner, _ = self.user("chu")
        tokens = [self.user(f"fan{i}")[0] for i in range(3)]
        src = Path(self.tmp.name) / "x.json"
        src.write_text(app_sheet(), encoding="utf-8")
        a = self.client(owner).upload(src, "Bài A")["id"]
        src.write_text(app_sheet(offset=4), encoding="utf-8")
        b = self.client(owner).upload(src, "Bài B")["id"]
        h = self.app.handle
        self.assertCode("not_logged_in", h, "/api/community/rate", {"id": a, "stars": 5})
        self.assertCode("own_sheet", h, "/api/community/rate", {"token": owner, "id": a, "stars": 5})
        for bad in (6, -1, "5", 4.5, True, None):
            self.assertCode("bad_stars", h, "/api/community/rate", {"token": tokens[0], "id": a, "stars": bad})

        r = h("/api/community/rate", {"token": tokens[0], "id": a, "stars": 5})
        self.assertEqual((r["stars"], r["rating"], r["ratings"]), (5, 5.0, 1))
        r = h("/api/community/rate", {"token": tokens[0], "id": a, "stars": 3})  # chấm lại = sửa điểm
        self.assertEqual((r["rating"], r["ratings"]), (3.0, 1))
        h("/api/community/rate", {"token": tokens[1], "id": a, "stars": 4})
        self.assertEqual(h("/api/community/rated", {"token": tokens[0], "ids": [a, b, 999]})["ratings"], {str(a): 3})
        meta = self.client().detail(a)["sheet"]
        self.assertEqual((meta["rating"], meta["ratings"]), (3.5, 2))
        self.assertIsNone(self.client().detail(b)["sheet"]["rating"])

        # «Điểm cao» cộng sẵn 2 lượt 3 sao: B (1 lượt 5 sao) = 3.67 > A (3 + 4 sao) = 3.25,
        # nhưng thua A khi A có 3 lượt 5 sao (4.2) — 1 lượt chấm không đủ đẩy bài lên đầu
        h("/api/community/rate", {"token": tokens[0], "id": b, "stars": 5})
        self.assertEqual([i["id"] for i in self.client().search(sort="rated")["items"]], [b, a])
        for t in tokens:
            h("/api/community/rate", {"token": t, "id": a, "stars": 5})
        self.assertEqual(self.client().search(sort="rated")["items"][0]["id"], a)

        r = h("/api/community/rate", {"token": tokens[0], "id": a, "stars": 0})  # 0 = bỏ điểm
        self.assertEqual((r["stars"], r["ratings"]), (0, 2))
        self.assertEqual(h("/api/community/rated", {"token": tokens[0], "ids": [a]})["ratings"], {})
        self.assertCode("bad_request", h, "/api/community/rated", {"token": tokens[0], "ids": "1"})

    def test_delete_user_removes_comments_and_ratings(self):
        owner, _ = self.user("chu")
        fan, _ = self.user("fan")
        src = Path(self.tmp.name) / "x.json"
        src.write_text(app_sheet(), encoding="utf-8")
        sid = self.client(owner).upload(src, "Bài")["id"]
        self.app.handle("/api/community/comment", {"token": fan, "id": sid, "body": "hay"})
        self.app.handle("/api/community/comment", {"token": owner, "id": sid, "body": "cảm ơn"})
        self.app.handle("/api/community/rate", {"token": fan, "id": sid, "stars": 4})
        result = self.db.delete_user("fan")
        self.assertEqual((result["sheet_comments"], result["sheet_ratings"]), (1, 1))
        meta = self.client().detail(sid)["sheet"]
        self.assertEqual((meta["comments"], meta["ratings"]), (1, 0))
        # Xoá chủ bài → bình luận trên bài đó đi theo
        self.db.delete_user("chu")
        self.assertEqual(self.db._conn.execute("SELECT COUNT(*) FROM sheet_comments").fetchone()[0], 0)

    def test_upload_limit(self):
        token, _ = self.user("khach1")
        uid = self.db.user_for_token(token)["id"]
        for i in range(community.MAX_UPLOADS_PER_DAY):
            meta = self.store.upload(uid, f"Bài {i}", "", "", app_sheet(n=6 + i))
        self.assertCode("upload_limit", self.store.upload, uid, "Một bài nữa", "", "", app_sheet(n=40))
        self.store.delete_own(uid, meta["id"])  # xoá bài không trả lại lượt đăng
        self.assertCode("upload_limit", self.store.upload, uid, "Một bài nữa", "", "", app_sheet(n=40))

    def test_paging(self):
        uids = [self.user(f"khach{k}")[1] for k in range(3)]  # mỗi tài khoản tối đa 20 bài / ngày
        for i in range(community.PAGE_SIZE + 5):
            self.store.upload(uids[i % 3], f"Bài {i}", "", "", app_sheet(n=6 + i))
        c = self.client()
        p1, p2 = c.search(page=1), c.search(page=2)
        self.assertEqual((p1["pages"], p1["total"], len(p1["items"]), len(p2["items"])),
                         (2, community.PAGE_SIZE + 5, community.PAGE_SIZE, 5))
        self.assertFalse({i["id"] for i in p1["items"]} & {i["id"] for i in p2["items"]})
        self.assertEqual(c.search(page=99)["page"], 2)

    # ------------------------------------------------------------ định dạng sheet

    def test_parse_formats(self):
        events, name = community.parse_sheet(skystudio())
        self.assertEqual((len(events), name, events[1]), (10, "Bài Sky Studio", [0.3, 2, 0.1]))
        enc, _ = community.parse_sheet(skystudio(encrypted=True))
        self.assertEqual(enc, events)
        utf16_bom = "﻿" + app_sheet()
        self.assertEqual(len(community.parse_sheet(utf16_bom)[0]), 12)
        # Nốt trùng (cùng lúc, cùng phím) bỏ; phím lạ bỏ; sắp theo thời gian
        raw = json.dumps({"events": [{"time": 1, "key": "y"}, {"time": 1, "key": "y"}, {"time": 0, "key": "q"}]
                         + [{"time": 2 + i, "key": "u"} for i in range(5)]})
        self.assertEqual([e[:2] for e in community.parse_sheet(raw)[0]][:2], [[1.0, 0], [2.0, 1]])
        # Phím kiểu lạ / số khổng lồ → bỏ nốt đó, không lỗi 500
        weird = json.dumps({"events": [{"time": 0, "key": [1]}, {"time": 0, "key": {"a": 1}}]
                           + [{"time": i, "key": "u"} for i in range(5)]})
        self.assertEqual(len(community.parse_sheet(weird)[0]), 5)
        huge = json.dumps([{"songNotes": [{"time": 0, "key": "1Key" + "9" * 5000}]
                            + [{"time": i * 100, "key": "1Key1"} for i in range(1, 6)]}])
        self.assertEqual(len(community.parse_sheet(huge)[0]), 5)
        for bad, code in (("không phải json", "bad_sheet"), ("{}", "bad_sheet"), (app_sheet(n=3), "too_few_notes"),
                          (json.dumps({"events": [{"time": 4000, "key": "y"}] * 1 +
                                       [{"time": i, "key": "u"} for i in range(5)]}), "too_long"),
                          ("x" * (community.MAX_CONTENT + 1), "sheet_too_large")):
            self.assertCode(code, community.parse_sheet, bad)

    def test_utf16_upload_from_app(self):
        token, _ = self.user("khach1")
        src = Path(self.tmp.name) / "sky.txt"
        src.write_bytes(skystudio().encode("utf-16"))                       # Sky xuất UTF-16 có BOM
        meta = self.client(token).upload(src, "UTF-16")
        self.assertEqual(meta["notes"], 10)
        src.write_bytes(skystudio(n=12).encode("utf-16-le"))                # không BOM
        self.assertEqual(self.client(token).upload(src, "UTF-16 LE")["notes"], 12)

    def test_list_does_not_load_events(self):
        token, uid = self.user("khach1")
        self.store.upload(uid, "Bài", "", "", app_sheet())
        row = self.db._conn.execute(self.store._select("WHERE 1")).fetchone()
        self.assertNotIn("events", row.keys())
        self.assertIn("events", self.db._conn.execute(self.store._select("WHERE 1", events=True)).fetchone().keys())

    def test_skystudio_download_roundtrip(self):
        token, _ = self.user("khach1")
        uid = self.db.user_for_token(token)["id"]
        meta = self.store.upload(uid, "Vòng lặp", "", "", skystudio())
        status, headers, raw = self.get(f"/api/community/sheets/{meta['id']}/file?format=skystudio")
        self.assertEqual(status, 200)
        self.assertIn("filename*=UTF-8''V%C3%B2ng", headers["Content-Disposition"])
        self.assertIn('filename="vong_lap_skystudio.json"', headers["Content-Disposition"])  # bản ASCII
        again, _ = community.parse_sheet(raw.decode("utf-8"))
        self.assertEqual(again, community.parse_sheet(skystudio())[0])

    # ------------------------------------------------------------ trang web

    @unittest.skipUnless((license_server.WEB_DIR / "index.html").is_file(),
                         "không thấy trang web (repo sky_web cạnh sky_tool, hoặc đặt SKY_WEB_DIR)")
    def test_web_pages(self):
        status, headers, raw = self.get("/")
        self.assertEqual(status, 200)
        self.assertIn(b"/static/app.js", raw)
        csp = headers["Content-Security-Policy"]
        self.assertIn("script-src 'self'", csp)
        self.assertIn("frame-ancestors 'none'", csp)
        for name, ctype in (("app.js", "text/javascript"), ("docs.js", "text/javascript"), ("style.css", "text/css"),
                            ("icon.png", "image/png"), ("favicon.png", "image/png")):
            status, headers, _ = self.get("/static/" + name)
            self.assertEqual(status, 200, name)
            self.assertTrue(headers["Content-Type"].startswith(ctype), name)
        for path in ("/static/../license_db.py", "/static/%2e%2e/license_db.py", "/static/x.py",
                     "/static/APP.JS", "/web/app.js", "/static/"):
            self.assertEqual(self.get(path)[0], 404, path)

    @unittest.skipUnless((license_server.WEB_DIR / "index.html").is_file(),
                         "không thấy trang web (repo sky_web cạnh sky_tool, hoặc đặt SKY_WEB_DIR)")
    def test_web_country(self):
        """Sau Cloudflare: mã nước CF-IPCountry ghi vào <meta name="sky-country"> để app.js chọn ngôn ngữ."""
        import http.client
        import re

        def page(trust, country):
            server = ThreadingHTTPServer(("127.0.0.1", 0), license_server.make_handler(
                self.app, license_server.RateLimiter(), trust_proxy=trust))
            threading.Thread(target=server.serve_forever, daemon=True).start()
            try:
                conn = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=5)
                conn.request("GET", "/", headers={"CF-IPCountry": country} if country is not None else {})
                raw = conn.getresponse().read()
                conn.close()
            finally:
                server.shutdown()
                server.server_close()
            m = re.search(rb'<meta name="sky-country" content="([^"]*)">', raw)
            self.assertIsNotNone(m)
            return m.group(1).decode()

        self.assertEqual(page(True, "VN"), "VN")
        self.assertEqual(page(True, "us"), "US")
        for bad in (None, "", "XX", "T1", "VNM", 'V"', "1A"):
            self.assertEqual(page(True, bad), "", bad)
        self.assertEqual(page(False, "US"), "")   # không sau proxy → không tin header

    def test_web_host_redirect(self):
        import http.client
        from unittest import mock

        def get(path, host):
            conn = http.client.HTTPConnection("127.0.0.1", self.server.server_address[1], timeout=5)
            conn.request("GET", path, headers={"Host": host})
            resp = conn.getresponse()
            resp.read()
            conn.close()
            return resp.status, resp.getheader("Location")

        with mock.patch.object(license_server, "WEB_HOST", ""):
            self.assertNotEqual(get("/", "license.hxnos.com")[0], 301)   # chưa đặt → không chuyển
        with mock.patch.object(license_server, "WEB_HOST", "sky.hxnos.com"):
            self.assertEqual(get("/", "license.hxnos.com"), (301, "https://sky.hxnos.com/"))
            self.assertEqual(get("/index.html?x=1", "license.hxnos.com:443"), (301, "https://sky.hxnos.com/?x=1"))
            self.assertNotEqual(get("/", "sky.hxnos.com")[0], 301)
            self.assertNotEqual(get("/", "localhost:8787")[0], 301)
            # API và file tĩnh vẫn chạy ở tên miền cũ (app đã phát hành gọi license.hxnos.com)
            self.assertEqual(get("/health", "license.hxnos.com"), (200, None))
            self.assertNotEqual(get("/api/update", "license.hxnos.com")[0], 301)
            self.assertNotEqual(get("/static/app.js", "license.hxnos.com")[0], 301)

    @unittest.skipUnless((license_server.WEB_DIR / "sounds" / "harp" / "0.mp3").is_file(),
                         "trang web chưa có tiếng mẫu nhạc cụ (site/sounds)")
    def test_web_sounds(self):
        status, headers, raw = self.get("/static/sounds/harp/0.mp3")
        self.assertEqual(status, 200)
        self.assertEqual(headers["Content-Type"], "audio/mpeg")
        self.assertIn("max-age", headers["Cache-Control"])
        self.assertTrue(raw[:3] == b"ID3" or raw[0] == 0xFF)
        for path in ("/static/sounds/harp/99.mp3", "/static/sounds/../app.js", "/static/sounds/harp/../../app.js",
                     "/static/sounds/Harp/0.mp3", "/static/sounds/harp/0.wav", "/static/sounds/harp/x/0.mp3",
                     "/static/sounds/harp/", "/static/sounds/0.mp3"):
            self.assertEqual(self.get(path)[0], 404, path)

    # ------------------------------------------------------------ thể loại, độ khó, thư viện, thống kê

    def _upload(self, token, title, n=12, step=0.25, offset=0, category=None):
        body = {"token": token, "title": title, "artist": "", "description": "",
                "content": app_sheet(n, step, offset)}
        if category is not None:
            body["category"] = category
        return self.app.handle("/api/community/upload", body)["sheet"]

    def get_json(self, path):
        status, _h, raw = self.get(path)
        self.assertEqual(status, 200, path)
        return json.loads(raw)

    def test_category_difficulty_sorts(self):
        token, _ = self.user("khach1")
        easy = self._upload(token, "Bai de", n=10, step=1.0, category="anime")        # ~1 nốt/giây
        hard = self._upload(token, "Bai kho", n=60, step=0.1, offset=3, category="vpop")  # ~10 nốt/giây
        odd = self._upload(token, "Bai la", n=12, step=0.3, offset=7, category="khong-co")
        self.assertEqual((easy["category"], easy["difficulty"]), ("anime", "easy"))
        self.assertEqual((hard["category"], hard["difficulty"]), ("vpop", "extreme"))
        self.assertEqual(odd["category"], "other")                     # thể loại lạ → other
        ids = lambda q: [i["id"] for i in self.get_json("/api/community/sheets?" + q)["items"]]  # noqa: E731
        self.assertEqual(ids("category=anime"), [easy["id"]])
        self.assertEqual(ids("difficulty=extreme"), [hard["id"]])
        self.assertEqual(ids("difficulty=easy&category=vpop"), [])
        self.assertEqual(ids("sort=easy")[0], easy["id"])
        self.assertEqual(ids("sort=hard")[0], hard["id"])
        self.assertEqual(ids("sort=old")[0], easy["id"])
        self.assertEqual(ids("sort=az"), [easy["id"], hard["id"], odd["id"]])
        # sửa bài: đổi thể loại; không gửi category → giữ nguyên
        r = self.app.handle("/api/community/edit", {"token": token, "id": easy["id"], "title": "Bai de",
                                                     "artist": "", "description": "", "category": "game"})
        self.assertEqual(r["sheet"]["category"], "game")
        r = self.app.handle("/api/community/edit", {"token": token, "id": easy["id"], "title": "Bai de 2",
                                                     "artist": "", "description": ""})
        self.assertEqual(r["sheet"]["category"], "game")

        stats = self.get_json("/api/community/stats")
        self.assertEqual((stats["sheets"], stats["creators"]), (3, 1))
        self.assertEqual(stats["categories"], {"game": 1, "vpop": 1, "other": 1})
        creator = self.get_json("/api/community/creators/khach1")["creator"]
        self.assertEqual((creator["username"], creator["sheets"]), ("khach1", 3))
        self.assertEqual(self.get("/api/community/creators/khongco")[0], 404)

    def test_favorites(self):
        token, _ = self.user("khach1")
        fan, _ = self.user("fan")
        a = self._upload(token, "A")
        b = self._upload(token, "B", offset=4)
        self.assertCode("not_logged_in", self.app.handle, "/api/community/favorites", {})
        for sid in (a["id"], b["id"]):
            self.app.handle("/api/community/like", {"token": fan, "id": sid, "like": True})
        self.db._conn.execute("UPDATE sheet_likes SET created_at = created_at - 100 WHERE sheet_id = ?", (a["id"],))
        fav = self.app.handle("/api/community/favorites", {"token": fan})
        self.assertEqual([i["id"] for i in fav["items"]], [b["id"], a["id"]])  # mới thích trước
        self.store.admin_set_status(b["id"], "hidden")                       # bài bị ẩn không hiện
        fav = self.app.handle("/api/community/favorites", {"token": fan})
        self.assertEqual(([i["id"] for i in fav["items"]], fav["total"]), ([a["id"]], 1))
        self.assertEqual(self.app.handle("/api/community/favorites", {"token": token})["total"], 0)

    # ------------------------------------------------------------ yêu cầu bài

    def test_requests(self):
        alice, _ = self.user("alice")
        bob, _ = self.user("bob")
        h = self.app.handle
        self.assertCode("not_logged_in", h, "/api/community/request-new", {"title": "X"})
        self.assertCode("bad_title", h, "/api/community/request-new", {"token": alice, "title": "  "})
        r1 = h("/api/community/request-new", {"token": alice, "title": "Bắc Bling", "artist": "Hoà Minzy",
                                               "note": "bản piano"})["request"]
        self.assertEqual((r1["user"], r1["votes"], r1["sheet"]), ("alice", 1, None))  # tự có 1 phiếu
        self.assertCode("request_exists", h, "/api/community/request-new",
                        {"token": bob, "title": "bac bling", "artist": "hoa minzy"})
        r2 = h("/api/community/request-new", {"token": bob, "title": "Bài khác"})["request"]

        self.assertEqual(h("/api/community/request-vote", {"token": bob, "id": r1["id"], "vote": True})["votes"], 2)
        self.assertEqual(h("/api/community/request-vote", {"token": bob, "id": r1["id"], "vote": True})["votes"], 2)
        self.assertEqual(h("/api/community/request-voted", {"token": bob, "ids": [r1["id"], r2["id"], 999]})["ids"],
                         [r1["id"], r2["id"]])
        lst = self.get_json("/api/community/requests")
        self.assertEqual([i["id"] for i in lst["items"]], [r1["id"], r2["id"]])   # nhiều phiếu trước
        self.assertEqual([i["id"] for i in self.get_json("/api/community/requests?sort=new")["items"]],
                         [r2["id"], r1["id"]])
        self.assertEqual(self.get_json("/api/community/requests?q=minzy")["total"], 1)

        # bob đăng sheet rồi gắn vào yêu cầu của alice; không gắn được sheet của người khác
        sheet = self._upload(bob, "Bắc Bling")
        other = self._upload(alice, "Khác", offset=5)
        self.assertCode("not_your_sheet", h, "/api/community/request-fill",
                        {"token": bob, "id": r1["id"], "sheet_id": other["id"]})
        done = h("/api/community/request-fill", {"token": bob, "id": r1["id"], "sheet_id": sheet["id"]})["request"]
        self.assertEqual(done["sheet"], {"id": sheet["id"], "title": "Bắc Bling", "uploader": "bob"})
        self.assertCode("request_filled", h, "/api/community/request-fill",
                        {"token": alice, "id": r1["id"], "sheet_id": other["id"]})
        self.assertEqual([i["id"] for i in self.get_json("/api/community/requests")["items"]], [r2["id"]])
        self.assertEqual([i["id"] for i in self.get_json("/api/community/requests?status=done")["items"]], [r1["id"]])
        self.assertEqual(self.get_json("/api/community/stats")["open_requests"], 1)
        # sheet bị ẩn → yêu cầu tự mở lại
        self.store.admin_set_status(sheet["id"], "hidden")
        self.assertEqual(self.get_json("/api/community/requests?status=open")["total"], 2)
        self.store.admin_set_status(sheet["id"], "public")
        # bỏ gắn: chỉ người yêu cầu / người đã gắn
        carol, _ = self.user("carol")
        self.assertCode("not_found", h, "/api/community/request-fill", {"token": carol, "id": r1["id"], "sheet_id": 0})
        self.assertIsNone(h("/api/community/request-fill", {"token": alice, "id": r1["id"], "sheet_id": 0})
                          ["request"]["sheet"])
        # xoá: chỉ người yêu cầu
        self.assertCode("not_found", h, "/api/community/request-delete", {"token": bob, "id": r1["id"]})
        h("/api/community/request-delete", {"token": alice, "id": r1["id"]})
        self.assertEqual(self.get_json("/api/community/requests?status=all")["total"], 1)
        # xoá tài khoản → xoá yêu cầu và phiếu của tài khoản đó
        self.db._conn.execute("DELETE FROM users WHERE username = 'bob'")
        self.assertEqual(self.get_json("/api/community/requests?status=all")["total"], 0)

    def test_request_limit(self):
        token, _ = self.user("khach1")
        for i in range(community.MAX_REQUESTS_PER_DAY):
            self.app.handle("/api/community/request-new", {"token": token, "title": f"Bài {i}"})
        self.assertCode("request_limit", self.app.handle, "/api/community/request-new",
                        {"token": token, "title": "Thêm nữa"})

    def test_bad_requests(self):
        self.assertEqual(self.get("/api/community/sheets/abc")[0], 404)
        self.assertEqual(self.get("/api/community/sheets/12345")[0], 404)
        self.assertEqual(self.get("/api/community/sheets?page=xyz&sort=hack")[0], 200)
        token, _ = self.user("khach1")
        self.assertCode("bad_request", self.app.handle, "/api/community/liked", {"token": token, "ids": "1"})
        self.assertEqual(self.get("/api/community/sheets/" + "9" * 9)[0], 404)
        self.assertCode("not_logged_in", self.app.handle, "/api/community/like", {"id": 1})


if __name__ == "__main__":
    unittest.main()

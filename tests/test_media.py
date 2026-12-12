"""
Test ảnh trên web (server/media.py): avatar Google lấy lúc đăng nhập, ảnh bìa bài hát tự tìm.
Không gọi mạng: dịch vụ tìm và tải ảnh đều giả.

Chạy: python -m unittest tests.test_media -v
"""

import base64
import json
import sys
import tempfile
import threading
import time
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

import community  # noqa: E402
import license_server  # noqa: E402
import media  # noqa: E402
from google_fake import make_google, sign_up  # noqa: E402
from license_client import LicenseClient  # noqa: E402
from license_db import LicenseDB  # noqa: E402

JPEG = b"\xff\xd8\xff\xe0" + b"x" * 64
PNG = b"\x89PNG\r\n\x1a\n" + b"y" * 64
PIC = "https://lh3.googleusercontent.com/a/ACg8ocK-abc=s96-c"
DEEZER_IMG = "https://cdn-images.dzcdn.net/images/cover/abc/500x500.jpg"


def app_sheet(n=12):
    keys = community.KEY_LAYOUT
    return json.dumps({"events": [{"time": i * 0.25, "duration": 0.1, "key": keys[i % 15]} for i in range(n)]})


class TitleMatchTest(unittest.TestCase):
    def test_clean_title(self):
        self.assertEqual(media.clean_title("Unravel (Tokyo Ghoul) - Sky Cover [Easy]"), "unravel")
        self.assertEqual(media.clean_title("Lạc Trôi"), "lac troi")
        self.assertEqual(media.clean_title("Sky"), "sky")  # toàn chữ "nhiễu" thì giữ nguyên
        self.assertEqual(media.clean_title("Shape of You ft. Someone"), "shape you")

    def test_score(self):
        self.assertEqual(media.cover_score("Lạc Trôi", "", "Lạc Trôi (Triple D Remix)", "Son Tung M-TP"), 1.0)
        self.assertEqual(media.cover_score("Bắc Bling", "", "Something Else", "X"), 0.0)
        right = media.cover_score("Lullaby", "Brahms", "Lullaby", "Johannes Brahms")
        wrong = media.cover_score("Lullaby", "Brahms", "Lullaby", "Some Band")
        self.assertGreater(right, wrong)
        self.assertGreater(wrong, 0)

    def test_best_cover_skips_foreign_hosts_and_weak_matches(self):
        results = [("Lac Troi", "A", "http://evil.test/x.jpg"),   # không phải https / host lạ
                   ("Nope", "A", DEEZER_IMG),                     # tên không khớp
                   ("Lạc Trôi", "A", DEEZER_IMG + "?ok")]
        self.assertEqual(media.best_cover("Lạc Trôi", "", results), DEEZER_IMG + "?ok")
        self.assertEqual(media.best_cover("Lạc Trôi", "", results[:2]), "")

    def test_avatar_url(self):
        self.assertEqual(media.avatar_url(PIC), "https://lh3.googleusercontent.com/a/ACg8ocK-abc=s160-c")
        self.assertEqual(media.avatar_url("https://lh3.googleusercontent.com/a/xyz"),
                         "https://lh3.googleusercontent.com/a/xyz=s160-c")
        for bad in ("", "http://lh3.googleusercontent.com/a/x", "https://evil.test/a.jpg",
                    "https://googleusercontent.com.evil.test/a", None, 5):
            self.assertEqual(media.avatar_url(bad), "", bad)


class ArtistInTitleTest(unittest.TestCase):
    def test_file_name_with_artist(self):
        for title, cand in (("Cupid_-_FIFTY_FIFTY", ("Cupid", "FIFTY FIFTY")),
                            ("Lily_-_Alan_Walker", ("Lily", "Alan Walker")),
                            ("Alan Walker - Faded (sky cover)", ("Faded", "Alan Walker"))):
            self.assertGreater(media.cover_score(title, "", *cand), 0.9, title)
        # ca sĩ trùng nhưng tên bài khác → vẫn không nhận
        self.assertEqual(media.cover_score("Cupid_-_FIFTY_FIFTY", "", "Barbie Dreams", "FIFTY FIFTY"), 0.0)
        # tên ca sĩ quá ngắn / chỉ trùng 1 phần chữ → không coi là ca sĩ
        self.assertEqual(media._artist_in_title("Idol IU", "IU"), "")
        self.assertEqual(media._artist_in_title("Haru Haru", "Haru Nemuri"), "")
        self.assertEqual(media._artist_in_title("Yoasobi", "YOASOBI"), "")


class CoverStoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.calls = []
        self.stores = []

    def tearDown(self):
        for s in self.stores:
            s.idle(10)
        self.tmp.cleanup()

    def store(self, *searchers, fetcher=None):
        return self.track(media.CoverStore(Path(self.tmp.name), searchers=searchers,
                                fetcher=fetcher or (lambda url: JPEG), gap=0))

    def track(self, store):
        self.stores.append(store)
        return store

    def searcher(self, results, fail=False):
        def search(title, artist):
            self.calls.append(title)
            if fail:
                raise urllib.error.URLError("offline")
            return results
        return search

    def test_found_then_cached_and_shared(self):
        s = self.store(self.searcher([("Lạc Trôi", "Sơn Tùng", DEEZER_IMG)]))
        self.assertEqual(s.get("Lạc Trôi", "Sơn Tùng"), (JPEG, "image/jpeg"))
        self.assertEqual(s.get("Lạc Trôi", "Sơn Tùng"), (JPEG, "image/jpeg"))
        self.assertEqual(s.get("lac troi (sky cover)", "son tung"), (JPEG, "image/jpeg"))  # cùng khoá
        self.assertEqual(len(self.calls), 1)

    def test_second_service_when_first_has_nothing(self):
        s = self.store(self.searcher([]), self.searcher([("Bắc Bling", "Hòa Minzy", DEEZER_IMG)]))
        self.assertEqual(s.get("Bắc Bling", ""), (JPEG, "image/jpeg"))
        self.assertEqual(len(self.calls), 2)

    def test_not_found_is_remembered(self):
        s = self.store(self.searcher([("Other Song", "X", DEEZER_IMG)]))
        self.assertIsNone(s.get("asdkjh qwe", ""))
        self.assertIsNone(s.get("asdkjh qwe", ""))
        self.assertEqual(len(self.calls), 1)
        self.assertIs(s.cached("asdkjh qwe", ""), False)

    def test_too_short_title_not_searched(self):
        s = self.store(self.searcher([("A", "X", DEEZER_IMG)]))
        self.assertIsNone(s.get("a", ""))
        self.assertIsNone(s.get("(sky) b", ""))
        self.assertEqual(self.calls, [])
        self.assertEqual(s.get("Up", "Ed"), None)  # có nghệ sĩ thì vẫn tìm (ở đây không khớp)
        self.assertEqual(self.calls, ["Up"])

    def test_network_error_is_not_remembered(self):
        s = self.store(self.searcher([], fail=True))
        self.assertIsNone(s.get("Lạc Trôi", ""))
        self.assertIsNone(s.cached("Lạc Trôi", ""))  # lần sau tìm lại

    def test_non_image_download_rejected(self):
        s = self.store(self.searcher([("Lạc Trôi", "", DEEZER_IMG)]), fetcher=lambda url: b"<html>")
        self.assertIsNone(s.get("Lạc Trôi", ""))

    def test_prefetch_queues_only_unsearched(self):
        s = self.store(self.searcher([("Lạc Trôi", "", DEEZER_IMG), ("Bắc Bling", "", DEEZER_IMG)]))
        self.assertEqual(s.get("Lạc Trôi", ""), (JPEG, "image/jpeg"))
        n = s.prefetch([("Lạc Trôi", ""), ("a", ""), ("Bắc Bling", None), ("bac bling (sky cover)", "")])
        self.assertEqual(n, 1)  # đã có ảnh / tên quá ngắn / trùng khoá → bỏ
        for _ in range(200):
            if s.cached("Bắc Bling", ""):
                break
            time.sleep(0.01)
        self.assertEqual(s.cached("Bắc Bling", ""), (JPEG, "image/jpeg"))
        self.assertEqual(s.prefetch([("Bắc Bling", "")]), 0)

    def test_viewer_jumps_ahead_of_prefetch_backlog(self):
        gate = threading.Event()

        def search(title, artist):
            if title == "blocker":
                gate.wait(5)
            self.calls.append(title)
            return [(title, "", DEEZER_IMG)]
        s = self.store(search)
        s.prefetch([("blocker", "")] + [(f"song number {i}", "") for i in range(20)])
        time.sleep(0.05)  # luồng tìm đang kẹt ở "blocker"
        waiter = threading.Thread(target=s.get, args=("song number 19", ""), kwargs={"wait": 5})
        waiter.start()
        time.sleep(0.05)
        gate.set()
        waiter.join(5)
        self.assertEqual(self.calls[:2], ["blocker", "song number 19"])
        self.assertTrue(s.cached("song number 19", ""))

    def test_slow_search_returns_none_then_image_later(self):
        gate = threading.Event()

        def slow(title, artist):
            gate.wait(5)
            return [("Lạc Trôi", "", DEEZER_IMG)]
        s = self.store(slow)
        self.assertIsNone(s.get("Lạc Trôi", "", wait=0.05))
        gate.set()
        self.assertEqual(s.get("Lạc Trôi", "", wait=5), (JPEG, "image/jpeg"))


class MediaHttpTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        tmp = Path(self.tmp.name)
        self.db = LicenseDB(tmp / "licenses.db")
        self.google = make_google(tmp)
        self.google.exchange = lambda _cfg, code: {"sub": "g-" + code, "email": code + "@gmail.com",
                                                   "picture": PIC}
        key = Ed25519PrivateKey.generate()
        self.pub = base64.b64encode(key.public_key().public_bytes(
            serialization.Encoding.Raw, serialization.PublicFormat.Raw)).decode()
        self.app = license_server.App(self.db, key, payments_dir=tmp / "payments",
                                      payment_path=tmp / "payment.json", google=self.google,
                                      avatars_dir=tmp / "avatars", covers_dir=tmp / "covers")
        self.fetched = []
        self.app.avatars.fetch = lambda url: (self.fetched.append(url), PNG)[1]
        self.app.covers = media.CoverStore(tmp / "covers", searchers=(
            lambda t, a: [("Lạc Trôi", "Sơn Tùng M-TP", DEEZER_IMG)],), fetcher=lambda url: JPEG, gap=0)
        handler = license_server.make_handler(self.app, license_server.RateLimiter(), trust_proxy=False)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.store = tmp

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.db.close()
        self.tmp.cleanup()

    def get(self, path):
        try:
            with urllib.request.urlopen(self.url + path) as resp:
                return resp.status, resp.headers, resp.read()
        except urllib.error.HTTPError as exc:
            return exc.code, exc.headers, exc.read()

    def test_warm_up_and_upload_prefetch(self):
        self.assertEqual(self.app.warm_up_covers(), 0)
        queued = []
        self.app.covers.prefetch = lambda items: queued.extend(items) or len(queued)
        token = self.db.register("chu", "matkhau1")
        self.app.community.store.upload(self.db.user_for_token(token)["id"], "Bài cũ", "", "", app_sheet(9))
        self.app.warm_up_covers()
        self.assertEqual([t for t, _ in queued], ["Bài cũ"])
        queued.clear()
        self.app.handle("/api/community/upload", {"token": token, "title": "Bài mới", "artist": "Ca sĩ",
                                                  "description": "", "content": app_sheet(10)})
        self.assertEqual(queued, [])  # App dựng không bật warm_covers (test) → không tìm sẵn
        self.app.warm_covers = True
        self.app.handle("/api/community/upload", {"token": token, "title": "Bài mới 2", "artist": "Ca sĩ",
                                                  "description": "", "content": app_sheet(11)})
        self.assertEqual(queued, [("Bài mới 2", "Ca sĩ")])

    def test_google_sign_in_saves_avatar(self):
        self.assertEqual(self.get("/api/avatar/khach1")[0], 404)
        client = LicenseClient(server_url=self.url, public_key=self.pub, store_path=self.store / "a.json",
                               device_id="a" * 32)
        sign_up(client, self.url, "khach1")
        uid = self.db.find_user("khach1")["id"]
        for _ in range(100):  # ảnh tải trên luồng riêng
            if self.app.avatars.get(uid):
                break
            time.sleep(0.02)
        status, headers, raw = self.get("/api/avatar/KHACH1")  # tên không phân biệt hoa thường
        self.assertEqual((status, headers["Content-Type"], raw), (200, "image/png", PNG))
        self.assertEqual(self.fetched, ["https://lh3.googleusercontent.com/a/ACg8ocK-abc=s160-c"])
        self.db.set_disabled("khach1", True)
        self.assertEqual(self.get("/api/avatar/khach1")[0], 404)
        self.assertEqual(self.get("/api/avatar/..%2F..%2Fx")[0], 404)

    def test_cover_for_public_sheet_only(self):
        token = self.db.register("chu", "matkhau1")
        uid = self.db.user_for_token(token)["id"]
        sheet = self.app.community.store.upload(uid, "Lạc Trôi (Sky cover)", "Sơn Tùng M-TP", "", app_sheet())
        status, headers, raw = self.get(f"/api/cover/{sheet['id']}")
        self.assertEqual((status, headers["Content-Type"], raw), (200, "image/jpeg", JPEG))
        self.assertIn("max-age", headers["Cache-Control"])
        self.assertEqual(self.get("/api/cover/99999")[0], 404)
        self.assertEqual(self.get("/api/cover/abc")[0], 404)
        # trang web tải cả loạt ảnh cùng lúc: không được lỗi sqlite khi đọc song song
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(24) as pool:
            codes = list(pool.map(lambda _: self.get(f"/api/cover/{sheet['id']}")[0], range(96)))
        self.assertEqual(set(codes), {200})
        self.app.community.store.admin_set_status(sheet["id"], "hidden")
        self.assertEqual(self.get(f"/api/cover/{sheet['id']}")[0], 404)

    def test_cover_find_by_title(self):
        from urllib.parse import quote
        status, headers, raw = self.get("/api/cover-find?t=" + quote("Lạc Trôi piano") + "&a=")
        self.assertEqual((status, raw), (200, JPEG))
        status, headers, _ = self.get("/api/cover-find?t=" + quote("Bài không tồn tại gì cả"))
        self.assertEqual((status, headers["X-Cover"]), (404, "none"))
        self.app.covers.get = lambda t, a, wait=0: None  # máy chủ bận: chưa tìm xong
        status, headers, _ = self.get("/api/cover-find?t=" + quote("Một bài mới tinh"))
        self.assertEqual((status, headers["X-Cover"]), (404, "pending"))
        del self.app.covers.get
        self.assertEqual(self.get("/api/cover-find")[0], 404)  # thiếu tên
        self.assertEqual(self.get("/api/cover-find?t=a")[0], 404)  # tên quá ngắn: không tìm
        self.assertEqual(self.get("/api/cover-find/x?t=" + quote("Lạc Trôi"))[0], 404)
        codes = [self.get("/api/cover-find?t=" + quote("Lạc Trôi"))[0]
                 for _ in range(license_server.RATE_LIMITS["/api/cover-find"])]
        self.assertEqual(codes[-1], 429)  # 2 lần ở trên + 300 → vượt giới hạn


if __name__ == "__main__":
    unittest.main()

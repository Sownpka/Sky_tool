"""
Test ảnh bìa phía app (cover_cache.py + vẽ ảnh trong song_list).

Chạy: python -m unittest tests.test_cover_cache -v
"""

import io
import sys
import tempfile
import time
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PIL import Image  # noqa: E402

import cover_cache  # noqa: E402
import song_list  # noqa: E402

SERVER = "https://license.example.com"


def jpeg(w=200, h=120, color=(200, 40, 40)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (w, h), color).save(buf, "JPEG")
    return buf.getvalue()


class FakeServer:
    def __init__(self, responses):
        self.responses = responses  # ref → list of (status, bytes) or exception (lấy lần lượt)
        self.calls = []

    def __call__(self, url):
        ref = url[len(SERVER):]
        self.calls.append(ref)
        seq = self.responses[ref]
        out = seq.pop(0) if len(seq) > 1 else seq[0]
        if isinstance(out, Exception):
            raise out
        return out


def wait_for(cond, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.01)
    return False


class CoverCacheTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def cache(self, server):
        return cover_cache.CoverCache(SERVER, self.folder, opener=server)

    def test_refs(self):
        self.assertEqual(cover_cache.community_ref("12"), "/api/cover/12")
        self.assertEqual(cover_cache.title_ref("Lạc Trôi"), "/api/cover-find?t=L%E1%BA%A1c+Tr%C3%B4i")
        self.assertEqual(cover_cache.title_ref(" x " * 100)[:20], "/api/cover-find?t=x+")
        self.assertLessEqual(len(cover_cache.title_ref("a" * 500)), len("/api/cover-find?t=") + 120)
        self.assertIn("&a=", cover_cache.title_ref("Idol", "Yoasobi"))

    def test_image_loads_then_comes_from_disk(self):
        ref = "/api/cover/1"
        server = FakeServer({ref: [(200, jpeg())]})
        c = self.cache(server)
        self.assertIsNone(c.image(ref))  # đang tải
        self.assertTrue(wait_for(lambda: c.image(ref) is not None))
        im = c.image(ref)
        self.assertEqual((im.size, im.mode), ((cover_cache.SIDE, cover_cache.SIDE), "RGBA"))
        self.assertTrue(c.take_ready())
        self.assertFalse(c.take_ready())
        c2 = self.cache(FakeServer({}))  # mở app lần sau: lấy từ đĩa, không gọi máy chủ
        self.assertIsNotNone(c2.image(ref))
        self.assertEqual(server.calls, [ref])

    def test_404_rechecks_once_then_remembers_none(self):
        ref = "/api/cover-find?t=abc"
        server = FakeServer({ref: [(404, b"")]})
        c = self.cache(server)
        with mock.patch.object(cover_cache, "RECHECK", 0.0):
            c.image(ref)
            self.assertTrue(wait_for(lambda: len(server.calls) == 1 and ref not in c._queued))
            c.image(ref)  # hết thời gian chờ → hỏi lại lần 2
            self.assertTrue(wait_for(lambda: len(server.calls) == 2 and ref not in c._queued))
        for _ in range(3):
            self.assertIsNone(c.image(ref))
        time.sleep(0.05)
        self.assertEqual(len(server.calls), 2)
        self.assertTrue(list(self.folder.glob("*.none")))
        c2 = self.cache(FakeServer({}))
        self.assertIsNone(c2.image(ref))  # "không có" lưu trên đĩa → không hỏi lại

    def test_pending_keeps_asking_none_is_remembered(self):
        ref = "/api/cover-find?t=Cupid"
        server = FakeServer({ref: [(404, b"", "pending"), (404, b"", "pending"), (404, b"", "pending"),
                                   (200, jpeg())]})
        c = self.cache(server)
        with mock.patch.object(cover_cache, "RECHECK", 0.0):
            self.assertTrue(wait_for(lambda: c.image(ref) is not None))
        self.assertEqual(len(server.calls), 4)
        self.assertFalse(list(self.folder.glob("*.none")))
        ref2 = "/api/cover-find?t=Nope"
        server2 = FakeServer({ref2: [(404, b"", "none")]})
        c2 = self.cache(server2)
        c2.image(ref2)
        self.assertTrue(wait_for(lambda: server2.calls and ref2 not in c2._queued))
        self.assertTrue(list(self.folder.glob("*.none")))  # "none" ngay lần đầu → nhớ luôn
        self.assertIsNone(c2.image(ref2))
        self.assertEqual(len(server2.calls), 1)

    def test_pending_backoff_grows(self):
        ref = "/api/cover/9"
        c = self.cache(FakeServer({ref: [(404, b"", "pending")]}))
        delays = []
        c._retry_later = lambda r, d: delays.append(d)
        for _ in range(8):
            c._fetch(ref)
        self.assertEqual(delays[:3], [cover_cache.RECHECK, cover_cache.RECHECK * 2, cover_cache.RECHECK * 4])
        self.assertEqual(delays[-1], cover_cache.RECHECK_MAX)

    def test_network_error_retries_later_without_caching(self):
        ref = "/api/cover/2"
        server = FakeServer({ref: [urllib.error.URLError("down"), (200, jpeg())]})
        c = self.cache(server)
        with mock.patch.object(cover_cache, "RETRY", 0.0):
            c.image(ref)
            self.assertTrue(wait_for(lambda: server.calls and ref not in c._queued))
            self.assertFalse(list(self.folder.iterdir()))
            self.assertTrue(wait_for(lambda: c.image(ref) is not None))
        self.assertEqual(len(server.calls), 2)

    def test_rate_limited_and_junk_are_not_cached(self):
        refs = {"/api/cover/3": [(429, b"")], "/api/cover/4": [(200, b"<html>")],
                "/api/cover/5": [(200, b"x" * (cover_cache.MAX_BYTES + 1))]}
        server = FakeServer(refs)
        c = self.cache(server)
        for ref in refs:
            c.image(ref)
        self.assertTrue(wait_for(lambda: len(server.calls) == 3 and not c._queued))
        self.assertFalse(list(self.folder.glob("*.img")))
        self.assertTrue(all(c.image(ref) is None for ref in refs))

    def test_insecure_server_disabled(self):
        server = FakeServer({})
        for url in ("http://license.example.com", "", "ftp://x"):
            c = cover_cache.CoverCache(url, self.folder, opener=server)
            self.assertFalse(c.enabled)
            self.assertIsNone(c.image("/api/cover/1"))
        self.assertTrue(cover_cache.CoverCache("http://127.0.0.1:8787", self.folder).enabled)
        self.assertEqual(server.calls, [])

    def test_shared_cache_follows_server(self):
        a = cover_cache.get_cache(mock.Mock(server_url=SERVER))
        self.assertIs(cover_cache.get_cache(mock.Mock(server_url=SERVER + "/")), a)
        self.assertIsNot(cover_cache.get_cache(mock.Mock(server_url="https://other.example.com")), a)


class RoundedTest(unittest.TestCase):
    def test_corners_transparent_center_opaque(self):
        im = song_list.rounded(Image.new("RGBA", (128, 128), (10, 200, 30, 255)), 40, 12)
        self.assertEqual(im.size, (40, 40))
        self.assertEqual(im.getpixel((0, 0))[3], 0)
        self.assertEqual(im.getpixel((39, 39))[3], 0)
        self.assertEqual(im.getpixel((20, 20))[3], 255)
        self.assertEqual(im.getpixel((20, 0))[3], 255)


if __name__ == "__main__":
    unittest.main()

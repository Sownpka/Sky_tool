"""
Test báo lỗi (server/bug_reports.py): gửi mô tả + ảnh / video qua HTTP thật, giới hạn, quyền xem của admin,
xoá theo hạn / theo tài khoản, và phía app (bug_report.py).

Chạy: python -m unittest tests.test_bug_reports -v
"""

import http.client
import json
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "server"))

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: E402

import bug_report  # noqa: E402
import bug_reports  # noqa: E402
import license_server  # noqa: E402
import web_admin  # noqa: E402
from license_db import LicenseDB, LicenseError  # noqa: E402

PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 500
MP4 = b"\0\0\0\x20ftypisom" + bytes(range(256)) * 3000  # ~750 KB
TEXT = "Mở app lên không thấy cửa sổ nào cả"


class Clock:
    def __init__(self):
        self.now = 1_800_000_000.0

    def __call__(self):
        return self.now


class ServerCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        tmp = Path(self.tmp.name)
        self.files_dir = tmp / "bugs"
        self.db = LicenseDB(tmp / "licenses.db")
        self.app = license_server.App(self.db, Ed25519PrivateKey.generate(), payments_dir=tmp / "payments",
                                      payment_path=tmp / "payment.json", update_path=tmp / "update.json",
                                      admins_path=tmp / "web_admins.json", audit_path=tmp / "audit.log",
                                      bugs_dir=self.files_dir)
        self.clock = Clock()
        self.app.bugs.clock = self.clock
        self.limiter = license_server.RateLimiter()
        handler = license_server.make_handler(self.app, self.limiter, False)
        handler.log_message = lambda *a: None
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.port = self.httpd.server_address[1]
        self.url = f"http://127.0.0.1:{self.port}"

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.db.close()
        self.tmp.cleanup()

    def post(self, route, body):
        req = urllib.request.Request(self.url + route, json.dumps(body).encode(),
                                     {"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            with e:
                return e.code, json.loads(e.read())

    def upload(self, report, data, name="a.png", key=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            c.request("POST", "/api/bug-report/file", data, {
                "X-Report-Id": str(report["id"]), "X-Upload-Key": key or report["upload_key"], "X-File-Name": name})
            r = c.getresponse()
            return r.status, json.loads(r.read())
        finally:
            c.close()

    def new(self, **kw):
        status, out = self.post("/api/bug-report", {"description": TEXT, "source": "web", **kw})
        self.assertEqual(status, 200, out)
        return out

    def on_disk(self):
        return sorted(p.name for p in self.files_dir.iterdir()) if self.files_dir.exists() else []


class SendTest(ServerCase):
    def test_guest_report_with_image_and_video(self):
        rep = self.new(contact="fb.com/abc", area="app", app_version="1.0.21", system="Windows 10")
        self.assertEqual(self.upload(rep, PNG, "anh%20l%E1%BB%97i.png"), (200, {"ok": True, "files": 1}))
        self.assertEqual(self.upload(rep, MP4, "quay.mp4"), (200, {"ok": True, "files": 2}))
        got = self.app.bugs.get(rep["id"])
        self.assertEqual((got["description"], got["contact"], got["username"], got["area"]),
                         (TEXT, "fb.com/abc", None, "app"))
        self.assertEqual([(f["kind"], f["label"], f["size"]) for f in got["files"]],
                         [("image", "anh lỗi.png", len(PNG)), ("video", "quay.mp4", len(MP4))])
        self.assertEqual((self.files_dir / got["files"][1]["name"]).read_bytes(), MP4)

    def test_logged_in_report_keeps_account_and_expired_session_still_works(self):
        token = self.db.register("anan", "matkhau1")
        self.assertEqual(self.app.bugs.get(self.new(token=token)["id"])["username"], "anan")
        self.assertIsNone(self.app.bugs.get(self.new(token="het-han")["id"])["username"])

    def test_rejects_bad_text(self):
        for body in ({"description": "lỗi", "source": "web"}, {"description": ["x"] * 20, "source": "web"}):
            self.assertEqual(self.post("/api/bug-report", body)[1]["error"], "bug_too_short")
        self.assertEqual(self.post("/api/bug-report", {"description": TEXT, "source": "?"})[1]["error"], "bad_request")

    def test_control_characters_stripped(self):
        rep = self.new(description="dòng 1\x1b[31m\x00 dài hơn\ndòng 2", contact="a\nb")
        got = self.app.bugs.get(rep["id"])
        self.assertEqual((got["description"], got["contact"]), ("dòng 1[31m dài hơn\ndòng 2", "a b"))

    def test_rejects_other_file_types(self):
        rep = self.new()
        for data in (b"MZ" + b"\0" * 300, b"<html><script>" + b"x" * 300, b"<svg xmlns=" + b"x" * 300, PNG[:50],
                     b"\0\0\0\x20ftypheic" + b"\0" * 300):
            self.assertEqual(self.upload(rep, data, "x.png"), (400, {"ok": False, "error": "bug_bad_file"}))
        self.assertEqual(self.on_disk(), [])

    def test_upload_needs_key_and_window(self):
        rep, other = self.new(), self.new()
        self.assertEqual(self.upload(rep, PNG, key=other["upload_key"])[1]["error"], "bug_upload_denied")
        self.assertEqual(self.upload({"id": "x", "upload_key": "k"}, PNG)[1]["error"], "bug_upload_denied")
        self.clock.now += bug_reports.UPLOAD_WINDOW + 1
        self.assertEqual(self.upload(rep, PNG)[1]["error"], "bug_upload_denied")

    def test_limits(self):
        rep = self.new()
        for _ in range(bug_reports.MAX_FILES):
            self.assertEqual(self.upload(rep, PNG)[0], 200)
        self.assertEqual(self.upload(rep, PNG)[1]["error"], "bug_too_many_files")
        rep = self.new()
        with mock.patch.object(bug_reports, "MAX_IMAGE", 100), mock.patch.object(bug_reports, "MAX_VIDEO", 5000):
            self.assertEqual(self.upload(rep, PNG), (413, {"ok": False, "error": "bug_file_too_large"}))
            self.assertEqual(self.upload(rep, MP4[:5001])[1]["error"], "bug_file_too_large")
        with mock.patch.object(bug_reports, "MAX_TOTAL_BYTES", 1000):
            self.assertEqual(self.upload(rep, PNG)[1]["error"], "bug_storage_full")
        with mock.patch.object(bug_reports, "MAX_REPORT_BYTES", 400):
            self.assertEqual(self.upload(rep, PNG)[1]["error"], "bug_file_too_large")

    def test_large_rejected_upload_still_gets_the_error(self):
        """Từ chối ngay từ đầu file nhưng khách vẫn phải đọc được mã lỗi (không phải «mất kết nối»)."""
        self.assertEqual(self.upload(self.new(), b"MZ" + b"\0" * (6 * 1024 * 1024)),
                         (400, {"ok": False, "error": "bug_bad_file"}))

    def test_broken_upload_leaves_nothing(self):
        import socket
        import time
        rep = self.new()
        s = socket.create_connection(("127.0.0.1", self.port))
        s.sendall((f"POST /api/bug-report/file HTTP/1.0\r\nX-Report-Id: {rep['id']}\r\n"
                   f"X-Upload-Key: {rep['upload_key']}\r\nContent-Length: {len(MP4)}\r\n\r\n").encode() + MP4[:300000])
        s.close()
        for _ in range(50):
            time.sleep(0.05)
            if self.files_dir.exists() and not self.on_disk():
                break
        self.assertEqual(self.on_disk(), [])
        self.assertEqual(self.app.bugs.files(rep["id"]), [])

    def test_rate_limit(self):
        for _ in range(license_server.RATE_LIMITS["/api/bug-report"]):
            self.new()
        self.assertEqual(self.post("/api/bug-report", {"description": TEXT, "source": "web"})[0], 429)


class AdminTest(ServerCase):
    def setUp(self):
        super().setUp()
        self.token = self.db.register("boss", "matkhau1")
        key = web_admin.add_admin(self.app.admin.admins_path, self.db, "boss")
        self.auth = {"token": self.token}
        self.auth["admin_token"] = self.admin("login", key=key)["admin_token"]

    def admin(self, route, **body):
        status, out = self.post("/api/admin/" + route, {**self.auth, **body})
        self.assertEqual(status, 200, out)
        return out

    def get(self, path, headers=None):
        try:
            with urllib.request.urlopen(urllib.request.Request(self.url + path, headers=headers or {}), timeout=10) as r:
                return r.status, r.headers, r.read()
        except urllib.error.HTTPError as e:
            with e:
                return e.code, e.headers, e.read()

    def test_needs_admin_session(self):
        for route in ("bug-reports", "bug-status", "bug-delete"):
            self.assertEqual(self.post("/api/admin/" + route, {"token": self.token, "id": 1})[1]["error"],
                             "admin_session")

    def test_view_files_and_seek(self):
        rep = self.new()
        self.upload(rep, MP4, "quay.mp4")
        item = self.admin("bug-reports")["items"][0]
        f = item["files"][0]
        self.assertNotIn("name", f)
        status, headers, raw = self.get(f["url"])
        self.assertEqual((status, headers["Content-Type"], raw), (200, "video/mp4", MP4))
        self.assertEqual(headers["X-Content-Type-Options"], "nosniff")
        self.assertIn("no-store", headers["Cache-Control"])
        status, headers, raw = self.get(f["url"], {"Range": "bytes=100-199"})
        self.assertEqual((status, raw), (206, MP4[100:200]))
        self.assertEqual(headers["Content-Range"], f"bytes 100-199/{len(MP4)}")

    def test_ticket_cannot_be_forged_shared_or_reused_later(self):
        rep = self.new()
        self.upload(rep, PNG)
        url = self.admin("bug-reports")["items"][0]["files"][0]["url"]
        self.assertEqual(self.get(url[:-1] + ("0" if url[-1] != "0" else "1"))[0], 404)
        self.assertEqual(self.get("/api/bug-file/1")[0], 404)
        self.assertEqual(self.get("/api/bug-file/..%2f..%2flicenses.db")[0], 404)
        self.assertIsNone(self.app.bugs.open_ticket(url.rsplit("/", 1)[1], "198.51.100.9"))
        self.clock.now += bug_reports.TICKET_SECONDS + 1
        self.assertEqual(self.get(url)[0], 404)

    def test_status_overview_delete(self):
        a, b = self.new(), self.new()
        self.upload(a, PNG)
        self.assertEqual(self.admin("overview")["pending"]["bugs"], 2)
        self.admin("bug-status", id=a["id"], status="done")
        self.assertEqual([i["id"] for i in self.admin("bug-reports")["items"]], [b["id"]])
        self.assertEqual([i["id"] for i in self.admin("bug-reports", status="done")["items"]], [a["id"]])
        self.assertEqual(self.admin("bug-delete", id=a["id"])["files"], 1)
        self.assertEqual(self.on_disk(), [])
        self.assertEqual(self.post("/api/admin/bug-delete", {**self.auth, "id": a["id"]})[1]["error"], "no_such_bug")


class RetentionTest(ServerCase):
    def test_prune(self):
        old, done, fresh = self.new(), self.new(), self.new()
        for r in (old, done, fresh):
            self.upload(r, PNG)
        self.app.bugs.set_status(done["id"], "done")
        self.assertEqual(self.app.bugs.prune(), 0)
        self.clock.now += bug_reports.KEEP_DONE_DAYS * 86400 + 10
        self.assertEqual(self.app.bugs.prune(), 1)  # chỉ báo lỗi đã xử lý
        with self.assertRaises(LicenseError):
            self.app.bugs.get(done["id"])
        self.clock.now += bug_reports.KEEP_DAYS * 86400
        self.assertEqual(self.app.bugs.prune(), 2)
        self.assertEqual(self.on_disk(), [])

    def test_delete_user_returns_files(self):
        token = self.db.register("anan", "matkhau1")
        rep = self.new(token=token)
        self.upload(rep, PNG)
        self.new()
        result = self.db.delete_user("anan")
        self.assertEqual((result["bug_reports"], len(result["bug_files"])), (1, 1))
        self.app.bugs.remove_files(result["bug_files"])
        self.assertEqual(self.on_disk(), [])
        self.assertEqual(self.app.bugs.open_count(), 1)  # báo lỗi của khách khác còn nguyên


class ClientTest(ServerCase):
    """Phía app (bug_report.py) nói chuyện với máy chủ thật."""

    def setUp(self):
        super().setUp()
        self.client = bug_report.BugReportClient(mock.Mock(token=""), self.url)
        self.src = Path(self.tmp.name) / "src"
        self.src.mkdir()

    def test_send_image_recompressed_and_video_intact(self):
        from PIL import Image
        img, vid, bad = self.src / "lỗi.png", self.src / "quay.mp4", self.src / "giả.mp4"
        exif = Image.Exif()
        exif[0x010F] = "MayAnhBiMat"
        Image.effect_noise((2600, 1200), 60).save(img, exif=exif)
        vid.write_bytes(MP4)
        bad.write_bytes(b"MZ" + b"x" * 5000)
        progress = []
        out = self.client.send(TEXT, "a@b.c", [img, vid, bad, self.src / "mat.png"], progress.append)
        self.assertEqual(sorted((p.name, code) for p, code in out["failed"]),
                         [("giả.mp4", "bug_bad_file"), ("mat.png", "bug_bad_file")])
        got = self.app.bugs.get(out["id"])
        self.assertEqual((got["source"], got["contact"]), ("app", "a@b.c"))
        self.assertTrue(got["app_version"] and got["system"])
        self.assertEqual([(f["label"], f["mime"]) for f in got["files"]],
                         [("lỗi.png", "image/jpeg"), ("quay.mp4", "video/mp4")])
        raw = (self.files_dir / got["files"][0]["name"]).read_bytes()
        self.assertNotIn(b"MayAnhBiMat", raw)
        self.assertEqual((self.files_dir / got["files"][1]["name"]).read_bytes(), MP4)
        self.assertEqual(progress, sorted(progress))
        self.assertEqual(progress[-1], 1.0)

    def test_errors(self):
        with self.assertRaises(bug_report.CommunityError) as cm:
            self.client.send("lỗi", "", [])
        self.assertEqual(cm.exception.code, "bug_too_short")
        offline = bug_report.BugReportClient(mock.Mock(token=""), "http://127.0.0.1:9")
        with self.assertRaises(bug_report.CommunityError) as cm:
            offline.send(TEXT, "", [])
        self.assertEqual(cm.exception.code, "network")

    def test_limits_match_server(self):
        for name in ("MAX_FILES", "MAX_VIDEO", "MIN_DESCRIPTION", "MAX_DESCRIPTION"):
            self.assertEqual(getattr(bug_report, name), getattr(bug_reports, name), name)


class UnitTest(unittest.TestCase):
    def test_sniff(self):
        self.assertEqual(bug_reports.sniff(b"\0\0\0\x14ftypqt  "), "mov")
        self.assertEqual(bug_reports.sniff(b"RIFF\0\0\0\0WEBPVP8 "), "webp")
        self.assertEqual(bug_reports.sniff(b"\x1a\x45\xdf\xa3....B\x82\x84webm"), "webm")
        self.assertEqual(bug_reports.sniff(b"\x1a\x45\xdf\xa3....matroska"), "mkv")
        self.assertIsNone(bug_reports.sniff(b""))

    def test_range(self):
        for header, want in ((None, None), ("bytes=0-", (0, 99)), ("bytes=-10", (90, 99)), ("bytes=5-5", (5, 5)),
                             ("bytes=50-999", (50, 99)), ("bytes=200-", None), ("bytes=9-3", None),
                             ("bytes=0-1,5-6", None), ("bytes=-", None), ("bytes=a-b", None)):
            self.assertEqual(bug_reports.parse_range(header, 100), want, header)


if __name__ == "__main__":
    unittest.main()

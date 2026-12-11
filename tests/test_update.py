"""
Test tự cập nhật: phát hành (server/releases.py) → máy chủ thật (cổng ngẫu nhiên) → updater.py kiểm tra,
tải, xác minh. Không chạy trình cài đặt thật (install() được kiểm bằng cách thay subprocess.Popen).

Chạy: python -m unittest tests.test_update -v
"""

import base64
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

from cryptography.hazmat.primitives import serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: E402

import license_server  # noqa: E402
import releases  # noqa: E402
import updater  # noqa: E402
from license_db import LicenseDB, make_lease  # noqa: E402
from updater import UpdateError, Updater  # noqa: E402


def pub_b64(key) -> str:
    return base64.b64encode(key.public_key().public_bytes(serialization.Encoding.Raw,
                                                          serialization.PublicFormat.Raw)).decode()


class UpdateFlowTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.license_key = Ed25519PrivateKey.generate()   # khoá ký phiếu license (nằm trên máy chủ)
        self.key = Ed25519PrivateKey.generate()           # khoá cập nhật (chỉ ở máy build, ký offline)
        self.pub = pub_b64(self.key)
        self.db = LicenseDB(self.dir / "licenses.db")
        self.releases_dir = self.dir / "releases"
        self.update_path = self.dir / "update.json"
        app = license_server.App(self.db, self.license_key, releases_dir=self.releases_dir,
                                 update_path=self.update_path,
                                 payments_dir=self.dir / "payments", payment_path=self.dir / "payment.json")
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), license_server.make_handler(
            app, license_server.RateLimiter(), trust_proxy=False))
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.install_dir = self.dir / "app"
        self.install_dir.mkdir()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.db.close()
        self.tmp.cleanup()

    def make_setup(self, name="setup.exe", size=300_000) -> Path:
        path = self.dir / name
        path.write_bytes(b"MZ" + bytes(range(256)) * (size // 256))
        return path

    def publish(self, version, notes_vi="", notes_en="", required=False, force=False, src=None, key=None) -> dict:
        """Như publish_update.ps1: ký offline (sign_update.py) rồi máy chủ phát hành (admin.py release)."""
        src = src or self.make_setup()
        manifest = releases.sign(key or self.key, src, version, notes_vi, notes_en, required=required)
        return releases.publish(src, manifest, self.releases_dir, self.update_path, force=force)

    def client(self, current="1.0.0", pub=None) -> Updater:
        return Updater(server_url=self.url, public_key=pub or self.pub, current_version=current,
                       download_dir=self.dir / "downloads", install_dir=self.install_dir)

    # ------------------------------------------------------------------ test

    def test_no_release(self):
        self.assertIsNone(self.client().check())

    def test_check_download_and_install(self):
        self.publish("1.1.0", notes_vi="Sửa lỗi phát nhạc", notes_en="Playback fixes")
        info = self.client().check()
        self.assertEqual(info.version, "1.1.0")
        self.assertFalse(info.required)
        self.assertEqual(info.notes_for("vi"), "Sửa lỗi phát nhạc")
        self.assertEqual(info.notes_for("en"), "Playback fixes")
        self.assertTrue(info.url.startswith(self.url + "/download/SkyAutoPlayer-Setup-1.1.0.exe"))

        upd = self.client()
        seen = []
        path = upd.download(info, lambda d, n: seen.append((d, n)))
        self.assertEqual(path.read_bytes(), (self.releases_dir / "SkyAutoPlayer-Setup-1.1.0.exe").read_bytes())
        self.assertEqual(seen[-1], (info.size, info.size))
        self.assertFalse(list((self.dir / "downloads").glob("*.part")))

        # Tải lại: dùng file đã có (đúng SHA-256), không tải lần nữa
        with mock.patch("urllib.request.urlopen", side_effect=AssertionError("không được tải lại")):
            self.assertEqual(upd.download(info), path)

        # Chưa có trình gỡ cạnh exe → không phải bản cài đặt → không tự cài
        with mock.patch.object(updater.app_config, "IS_PACKAGED", True):
            self.assertFalse(upd.can_install)
            with self.assertRaises(UpdateError) as cm:
                upd.install(info, path, "vi")
            self.assertEqual(cm.exception.code, "not_installable")

            (self.install_dir / "unins000.exe").write_bytes(b"MZ")
            self.assertTrue(upd.can_install)
            with mock.patch("subprocess.Popen") as popen:
                upd.install(info, path, "vi")
            cmd = popen.call_args[0][0]
            self.assertEqual(cmd[0], str(path))
            self.assertIn("/SILENT", cmd)
            self.assertIn("/UPDATE=1", cmd)
            self.assertIn("/LANG=vi", cmd)

            # File bị sửa sau khi tải → không chạy
            path.write_bytes(path.read_bytes()[:-1] + b"X")
            with mock.patch("subprocess.Popen") as popen, self.assertRaises(UpdateError) as cm:
                upd.install(info, path, "vi")
            self.assertEqual(cm.exception.code, "bad_file")
            popen.assert_not_called()

    def test_same_or_older_version_is_ignored(self):
        self.publish("1.1.0")
        self.assertIsNone(self.client(current="1.1.0").check())
        self.assertIsNone(self.client(current="1.1").check())
        self.assertIsNone(self.client(current="1.2.0").check())
        self.assertIsNotNone(self.client(current="1.0.9").check())

    def test_required_update(self):
        self.publish("1.1.0", required=True)
        self.assertTrue(self.client(current="1.0.0").check().required)

    def test_publish_rejects_downgrade_and_bad_input(self):
        self.publish("1.2.0")
        with self.assertRaises(releases.ReleaseError):
            self.publish("1.1.0")
        with self.assertRaises(releases.ReleaseError):
            self.publish("1.2.0")
        with self.assertRaises(releases.ReleaseError):
            self.publish("v1.3")
        bad = self.dir / "notes.txt"
        bad.write_text("không phải exe", encoding="utf-8")
        with self.assertRaises(releases.ReleaseError):
            self.publish("1.3.0", src=bad)
        self.assertEqual(releases.current_info(self.update_path)["v"], "1.2.0")
        self.publish("1.1.5", force=True)  # --force cho phép thay
        self.assertEqual(releases.current_info(self.update_path)["v"], "1.1.5")

    def test_prune_keeps_two_releases(self):
        for v in ("1.1.0", "1.2.0", "1.3.0"):
            self.publish(v)
        names = sorted(p.name for p in self.releases_dir.iterdir())
        self.assertEqual(names, ["SkyAutoPlayer-Setup-1.2.0.exe", "SkyAutoPlayer-Setup-1.3.0.exe"])

    def test_tampered_file_is_rejected(self):
        self.publish("1.1.0")
        info = self.client().check()
        (self.releases_dir / "SkyAutoPlayer-Setup-1.1.0.exe").write_bytes(b"MZ" + b"\0" * (info.size - 2))
        with self.assertRaises(UpdateError) as cm:
            self.client().download(info)
        self.assertEqual(cm.exception.code, "bad_file")
        self.assertFalse(any((self.dir / "downloads").iterdir()))

    def test_signature_checks(self):
        self.publish("1.1.0")
        # Khoá công khai khác (máy chủ / bản tin giả)
        with self.assertRaises(UpdateError) as cm:
            self.client(pub=pub_b64(Ed25519PrivateKey.generate())).check()
        self.assertEqual(cm.exception.code, "bad_signature")

        # Sửa bản tin (đổi sha256) mà không ký lại
        data = json.loads(self.update_path.read_text(encoding="utf-8"))
        payload = json.loads(base64.b64decode(data["payload"]))
        payload["sha256"] = "0" * 64
        data["payload"] = base64.b64encode(json.dumps(payload).encode()).decode()
        self.update_path.write_text(json.dumps(data), encoding="utf-8")
        with self.assertRaises(UpdateError) as cm:
            self.client().check()
        self.assertEqual(cm.exception.code, "bad_signature")

        # Máy chủ bị chiếm: kẻ tấn công có khoá license (nằm trên máy chủ) ký bản tin giả → app từ chối,
        # vì app chỉ tin khoá cập nhật (ký offline, không ở máy chủ)
        evil = self.make_setup("evil.exe")
        forged = releases.sign(self.license_key, evil, "9.9.0", required=True)
        releases.publish(evil, forged, self.releases_dir, self.update_path, force=True)
        with self.assertRaises(UpdateError) as cm:
            self.client().check()
        self.assertEqual(cm.exception.code, "bad_signature")

        # Phiếu license không được dùng làm bản tin cập nhật (phòng khi lỡ dùng chung khoá)
        self.update_path.write_text(json.dumps(make_lease(self.key, "alice", "a" * 32, 3)), encoding="utf-8")
        with self.assertRaises(UpdateError) as cm:
            self.client().check()
        self.assertEqual(cm.exception.code, "bad_manifest")

    def test_server_rejects_manifest_not_matching_file(self):
        signed_for = self.make_setup("a.exe", size=300_000)
        other = self.make_setup("b.exe", size=200_000)
        manifest = releases.sign(self.key, signed_for, "1.1.0")
        with self.assertRaises(releases.ReleaseError):
            releases.publish(other, manifest, self.releases_dir, self.update_path)
        with self.assertRaises(releases.ReleaseError):
            releases.publish(signed_for, {"payload": "xx", "sig": "yy"}, self.releases_dir, self.update_path)
        self.assertIsNone(releases.current_info(self.update_path))

    def test_download_url_changes_with_content(self):
        # Cùng phiên bản nhưng nội dung khác (--force) → URL khác → proxy không trả nhầm file cũ đã cache
        self.publish("1.1.0", src=self.make_setup("a.exe", size=300_000))
        first = self.client().check().url
        self.publish("1.1.0", src=self.make_setup("b.exe", size=200_000), force=True)
        second = self.client().check()
        self.assertNotEqual(first, second.url)
        self.assertIn("?sha=" + second.sha256[:12], second.url)
        self.assertEqual(self.client().download(second).stat().st_size, second.size)

    def test_manifest_url_must_be_secure(self):
        manifest = releases.make_update(self.key, "1.1.0", "http://evil.example/x.exe", "a" * 64, 100, {})
        with self.assertRaises(UpdateError) as cm:
            self.client().parse_manifest(manifest)
        self.assertEqual(cm.exception.code, "bad_manifest")
        ok = releases.make_update(self.key, "1.1.0", "https://cdn.example/x.exe", "a" * 64, 100, {})
        self.assertEqual(self.client().parse_manifest(ok).url, "https://cdn.example/x.exe")

    def test_insecure_server_refused(self):
        upd = Updater(server_url="http://license.example", public_key=self.pub, current_version="1.0.0",
                      download_dir=self.dir / "d", install_dir=self.install_dir)
        with self.assertRaises(UpdateError) as cm:
            upd.check()
        self.assertEqual(cm.exception.code, "insecure_url")

    def test_cancel_download(self):
        self.publish("1.1.0")
        info = self.client().check()
        cancel = threading.Event()
        cancel.set()
        with self.assertRaises(UpdateError) as cm:
            self.client().download(info, cancel=cancel)
        self.assertEqual(cm.exception.code, "cancelled")
        self.assertFalse(any((self.dir / "downloads").iterdir()))

    def test_download_route_only_serves_release_files(self):
        self.publish("1.1.0")
        (self.dir / "secret.txt").write_text("x", encoding="utf-8")
        for path in ("/download/../update.json", "/download/update.json", "/download/..%2Fupdate.json",
                     "/download/SkyAutoPlayer-Setup-9.9.exe", "/download/", "/download/secret.txt"):
            with self.subTest(path=path), self.assertRaises(urllib.error.HTTPError) as cm:
                urllib.request.urlopen(self.url + path, timeout=5)
            self.assertEqual(cm.exception.code, 404)
        with urllib.request.urlopen(self.url + "/download/SkyAutoPlayer-Setup-1.1.0.exe", timeout=5) as resp:
            self.assertEqual(resp.headers["Content-Type"], "application/octet-stream")
            self.assertTrue(resp.read(2) == b"MZ")

    def test_withdraw(self):
        self.publish("1.1.0")
        self.assertTrue(releases.withdraw(self.update_path))
        self.assertIsNone(self.client().check())
        self.assertFalse(releases.withdraw(self.update_path))


class VersionTest(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(updater.parse_version("1.2.0"), (1, 2))
        self.assertEqual(updater.parse_version("1.10"), (1, 10))
        self.assertGreater(updater.parse_version("1.10"), updater.parse_version("1.9.9"))
        for bad in ("", "1", "v1.2", "1.2.x", "1..2", "1.2.3.4.5", None):
            self.assertIsNone(updater.parse_version(bad))
        for text in ("1.2.0", "1.10", "2.0.0.1", "v1", "1"):
            self.assertEqual(updater.parse_version(text), releases.parse_version(text))


class PackagedOverrideTest(unittest.TestCase):
    def test_env_ignored_when_packaged(self):
        import app_config
        with mock.patch.dict("os.environ", {"SKY_LICENSE_SERVER": "https://evil.example"}):
            self.assertEqual(app_config.dev_override("SKY_LICENSE_SERVER", "x"), "https://evil.example")
            with mock.patch.object(app_config, "IS_PACKAGED", True):
                self.assertEqual(app_config.dev_override("SKY_LICENSE_SERVER", "x"), "x")


if __name__ == "__main__":
    unittest.main()

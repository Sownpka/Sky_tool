"""
Test gói đọc ảnh / PDF dựng sẵn: ký offline (releases.sign_omr) → máy chủ thật phát hành (admin.py omr-release
/ releases.publish_omr, cổng ngẫu nhiên) → app (omr_pack.py) kiểm chữ ký, tải, so SHA-256, giải nén an toàn
→ score_importer dùng python.exe trong gói.

Chạy: python -m unittest tests.test_omr_pack -v
"""

import base64
import io
import json
import sys
import tempfile
import threading
import unittest
import zipfile
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "server"))

from cryptography.hazmat.primitives import serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: E402

import license_server  # noqa: E402
import omr_pack  # noqa: E402
import releases  # noqa: E402
import score_importer  # noqa: E402
from license_db import LicenseDB  # noqa: E402
from updater import UpdateError  # noqa: E402


def pub_b64(key) -> str:
    return base64.b64encode(key.public_key().public_bytes(serialization.Encoding.Raw,
                                                          serialization.PublicFormat.Raw)).decode()


def make_zip(path: Path, files: dict[str, bytes]) -> Path:
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in files.items():
            z.writestr(name, data)
    return path


GOOD_FILES = {"python.exe": b"MZ-fake-python", "python311._pth": b"python311.zip\n.\nLib\\site-packages\nimport site\n",
              "Lib/site-packages/homr/__init__.py": b"", "pack.json": b'{"v": "1.0"}'}


class OmrPackFlowTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.key = Ed25519PrivateKey.generate()          # khoá cập nhật (máy build)
        self.db = LicenseDB(self.dir / "licenses.db")
        self.addCleanup(self.db.close)
        self.releases_dir = self.dir / "releases"
        self.omr_path = self.dir / "omr.json"
        app = license_server.App(self.db, Ed25519PrivateKey.generate(), releases_dir=self.releases_dir,
                                 update_path=self.dir / "update.json", omr_path=self.omr_path,
                                 payments_dir=self.dir / "payments", payment_path=self.dir / "payment.json")
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), license_server.make_handler(
            app, license_server.RateLimiter(), trust_proxy=False))
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.app_dir = self.dir / "app"
        self.app_dir.mkdir()

    def publish(self, files=None, version="1.0", key=None) -> Path:
        src = make_zip(self.dir / f"pack-{version}.zip", files or GOOD_FILES)
        manifest = releases.sign_omr(key or self.key, src, version)
        releases.publish_omr(src, manifest, self.releases_dir, self.omr_path)
        return src

    def client(self, pub=None) -> omr_pack.OmrPack:
        return omr_pack.OmrPack(server_url=self.url, public_key=pub or pub_b64(self.key), base_dir=self.app_dir,
                                download_dir=self.dir / "downloads")

    def code(self, fn, *args) -> str:
        with self.assertRaises(UpdateError) as cm:
            fn(*args)
        return cm.exception.code

    # ------------------------------------------------------------------ test

    def test_full_flow(self):
        self.publish()
        pack = self.client()
        info = pack.check()
        self.assertEqual(info.version, "1.0")
        self.assertTrue(info.url.startswith(self.url + "/download/SkyAutoPlayer-OMR-1.0.zip?sha="))
        seen = []
        zip_file = pack.download(info, lambda d, n: seen.append((d, n)))
        self.assertEqual(seen[-1], (info.size, info.size))
        self.assertIsNone(omr_pack.installed_python(self.app_dir))
        steps = []
        python = pack.install(zip_file, info, lambda d, n: steps.append((d, n)))
        self.assertEqual(steps[-1][0], steps[-1][1])
        self.assertEqual(python, omr_pack.installed_python(self.app_dir))
        self.assertEqual(python.read_bytes(), b"MZ-fake-python")
        self.assertEqual(omr_pack.installed_version(self.app_dir), "1.0")
        self.assertFalse(zip_file.exists())  # đã giải nén thì xoá zip cho đỡ tốn ổ đĩa
        self.assertFalse((self.app_dir / "omr-runtime.new").exists())
        # score_importer dùng python của gói (bản .exe, không có .venv-omr)
        with mock.patch.object(score_importer.app_config, "BASE_DIR", self.app_dir), \
                mock.patch.object(score_importer.app_config, "IS_PACKAGED", True):
            self.assertEqual(score_importer.find_homr_python(), str(python))
            self.assertIsNone(score_importer.find_oemer_python())
            self.assertEqual(score_importer.omr_python(), str(python))

    def test_old_oemer_pack_still_works(self):
        """Gói 1.x (oemer) đã cài trước đây: vẫn chạy oemer, app gợi ý cài lại để lên homr (oemer_only)."""
        files = {k: v for k, v in GOOD_FILES.items() if "homr" not in k}
        self.publish({**files, "Lib/site-packages/oemer/__init__.py": b""})
        pack = self.client()
        info = pack.check()
        python = pack.install(pack.download(info), info)
        with mock.patch.object(score_importer.app_config, "BASE_DIR", self.app_dir), \
                mock.patch.object(score_importer.app_config, "IS_PACKAGED", True), \
                mock.patch.object(score_importer, "find_audiveris", return_value=None):
            self.assertIsNone(score_importer.find_homr_python())
            self.assertEqual(score_importer.find_oemer_python(), str(python))
            self.assertEqual(score_importer.available_engines(), ["oemer"])
            self.assertTrue(score_importer.oemer_only())

    def test_reinstall_replaces_old_pack(self):
        self.publish()
        pack = self.client()
        info = pack.check()
        pack.install(pack.download(info), info)
        (self.app_dir / "omr-runtime" / "stale.txt").write_text("old")
        self.publish({**GOOD_FILES, "pack.json": b'{"v": "1.1"}'}, version="1.1")
        info = pack.check()
        self.assertEqual(info.version, "1.1")
        pack.install(pack.download(info), info)
        self.assertFalse((self.app_dir / "omr-runtime" / "stale.txt").exists())
        self.assertEqual(omr_pack.installed_version(self.app_dir), "1.1")
        self.assertFalse((self.app_dir / "omr-runtime.old").exists())

    def test_no_pack_published(self):
        self.assertEqual(self.code(self.client().check), "no_pack")

    def test_wrong_key_rejected(self):
        self.publish(key=Ed25519PrivateKey.generate())  # máy chủ / đường truyền bị chiếm, ký bằng khoá khác
        self.assertEqual(self.code(self.client().check), "bad_signature")

    def test_update_manifest_is_not_a_pack(self):
        """Bản tin cập nhật app (t=update, ký đúng khoá) không được dùng làm bản tin gói OMR."""
        setup = self.dir / "s.exe"
        setup.write_bytes(b"MZ" + b"x" * 1000)
        self.omr_path.write_text(json.dumps(releases.sign(self.key, setup, "1.0")))
        self.assertEqual(self.code(self.client().check), "bad_manifest")

    def test_tampered_file_rejected(self):
        self.publish()
        pack = self.client()
        info = pack.check()
        served = self.releases_dir / "SkyAutoPlayer-OMR-1.0.zip"
        data = bytearray(served.read_bytes())
        data[-5] ^= 0xFF  # đổi nội dung, giữ kích thước
        served.write_bytes(bytes(data))
        self.assertEqual(self.code(pack.download, info), "bad_file")
        self.assertFalse(list((self.dir / "downloads").glob("*")))

    def test_disk_full(self):
        self.publish()
        pack = self.client()
        info = pack.check()
        with mock.patch("shutil.disk_usage", return_value=mock.Mock(free=10)):
            self.assertEqual(self.code(pack.download, info), "disk_full")

    def test_unsafe_zip_rejected(self):
        """Gói (dù ký đúng) có đường dẫn đi ra ngoài thư mục đích → từ chối, không ghi gì."""
        pack = self.client()
        for bad in ("../evil.txt", "/abs.txt", "C:/x.txt", "a/../../evil.txt", ".installed"):
            with self.subTest(bad=bad):
                buf = io.BytesIO()
                with zipfile.ZipFile(buf, "w") as z:
                    z.writestr("python.exe", b"MZ")
                    z.writestr(bad, b"x")
                zip_file = self.dir / "bad.zip"
                zip_file.write_bytes(buf.getvalue())
                info = omr_pack.PackInfo("1.0", self.url, "0" * 64, zip_file.stat().st_size)
                self.assertEqual(self.code(pack.install, zip_file, info), "bad_pack")
                self.assertIsNone(omr_pack.installed_python(self.app_dir))
                self.assertFalse((self.dir / "evil.txt").exists())

    def test_pack_without_python_rejected(self):
        zip_file = make_zip(self.dir / "nopy.zip", {"Lib/x.py": b""})
        info = omr_pack.PackInfo("1.0", self.url, "0" * 64, zip_file.stat().st_size)
        self.assertEqual(self.code(self.client().install, zip_file, info), "bad_pack")
        self.assertFalse((self.app_dir / "omr-runtime").exists())

    def test_half_extracted_pack_not_used(self):
        """Chưa có file đánh dấu (giải nén dở / mất điện) → chưa coi là cài xong."""
        d = self.app_dir / "omr-runtime"
        d.mkdir()
        (d / "python.exe").write_bytes(b"MZ")
        self.assertIsNone(omr_pack.installed_python(self.app_dir))

    def test_server_rejects_other_names(self):
        self.assertIsNone(releases.release_file(self.releases_dir, "../omr.json"))
        self.assertIsNone(releases.release_file(self.releases_dir, "SkyAutoPlayer-OMR-1.0.exe"))
        self.publish()
        self.assertIsNotNone(releases.release_file(self.releases_dir, "SkyAutoPlayer-OMR-1.0.zip"))

    def test_publish_checks(self):
        src = make_zip(self.dir / "p.zip", GOOD_FILES)
        manifest = releases.sign_omr(self.key, src, "1.0")
        other = make_zip(self.dir / "q.zip", {"python.exe": b"other"})
        with self.assertRaises(releases.ReleaseError):  # bản tin của file khác
            releases.publish_omr(other, manifest, self.releases_dir, self.omr_path)
        not_zip = self.dir / "n.zip"
        not_zip.write_bytes(b"MZ not a zip")
        with self.assertRaises(releases.ReleaseError):
            releases.sign_omr(self.key, not_zip, "1.0")
        with self.assertRaises(releases.ReleaseError):  # nhầm bản tin cập nhật app
            setup = self.dir / "s.exe"
            setup.write_bytes(b"MZ" + b"x" * 100)
            releases.publish_omr(src, releases.sign(self.key, setup, "1.0"), self.releases_dir, self.omr_path)
        self.assertFalse(self.omr_path.exists())

    GH = "https://github.com/Sownpka/Sky_tool/releases/download/omr-1.0/SkyAutoPlayer-OMR-1.0.zip"

    def test_pack_hosted_on_github(self):
        src = make_zip(self.dir / "p.zip", GOOD_FILES)
        manifest = releases.sign_omr(self.key, src, "1.0", url=self.GH)
        # máy chủ chỉ giữ bản tin, không cần (và không chép) file
        releases.publish_omr(None, manifest, self.releases_dir, self.omr_path)
        self.assertFalse(self.releases_dir.exists() and any(self.releases_dir.iterdir()))
        info = self.client().check()
        self.assertEqual(info.url, self.GH)
        self.assertEqual(info.size, src.stat().st_size)
        self.assertEqual(info.sha256, releases.sha256_file(src))
        # có file thì vẫn so khớp
        other = make_zip(self.dir / "q.zip", {"python.exe": b"other"})
        with self.assertRaises(releases.ReleaseError):
            releases.publish_omr(other, manifest, self.releases_dir, self.omr_path)
        releases.publish_omr(src, manifest, self.releases_dir, self.omr_path)

    def test_github_url_checks(self):
        src = make_zip(self.dir / "p.zip", GOOD_FILES)
        for bad in ("http://github.com/a/b/releases/download/t/SkyAutoPlayer-OMR-1.0.zip",     # không https
                    "https://evil.example/a/b/releases/download/t/SkyAutoPlayer-OMR-1.0.zip",  # không phải GitHub
                    "https://github.com/a/b/releases/download/t/SkyAutoPlayer-OMR-2.0.zip",    # sai phiên bản
                    "https://github.com/a/b/releases/download/t/../SkyAutoPlayer-OMR-1.0.zip",
                    "https://github.com/a/b/releases/download/../SkyAutoPlayer-OMR-1.0.zip",
                    "https://github.com/a/b/blob/main/SkyAutoPlayer-OMR-1.0.zip"):
            with self.assertRaises(releases.ReleaseError, msg=bad):
                releases.sign_omr(self.key, src, "1.0", url=bad)
        # bản tin trỏ tới máy chủ này mà thiếu file → từ chối
        with self.assertRaises(releases.ReleaseError):
            releases.publish_omr(None, releases.sign_omr(self.key, src, "1.0"), self.releases_dir, self.omr_path)
        self.assertFalse(self.omr_path.exists())


if __name__ == "__main__":
    unittest.main()

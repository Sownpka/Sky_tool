"""Tests for `admin.py release-info --json`.

Run from sky_tool/server:   python -m unittest discover -s tests -v
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SERVER = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SERVER))

try:
    import cryptography  # noqa: F401
    HAVE_CRYPTO = True
except ImportError:
    HAVE_CRYPTO = False

FILE = "SkyAutoPlayer-Setup-1.2.3.exe"


def manifest(**over):
    import base64
    p = {"t": "update", "v": "1.2.3", "url": "/releases/" + FILE, "sha256": "ab" * 32, "size": 1234,
         "notes": {"vi": "Sửa lỗi", "en": "Fixes"}, "min": "", "iat": 1760000000}
    p.update(over)
    raw = json.dumps(p, ensure_ascii=False).encode("utf-8")
    return {"payload": base64.b64encode(raw).decode(), "sig": base64.b64encode(b"x" * 64).decode()}


@unittest.skipUnless(HAVE_CRYPTO, "admin.py needs cryptography")
class ReleaseInfoJson(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.data = Path(self.tmp.name)
        (self.data / "releases").mkdir()
        self.env = dict(os.environ, SKY_LICENSE_DATA=str(self.data), PYTHONIOENCODING="utf-8")

    def run_info(self, *extra):
        return subprocess.run([sys.executable, str(SERVER / "admin.py"), "release-info", *extra],
                              capture_output=True, encoding="utf-8", env=self.env, cwd=str(SERVER))

    def write(self, text):
        (self.data / "update.json").write_text(text, encoding="utf-8")

    def test_none(self):
        r = self.run_info("--json")
        self.assertEqual(r.returncode, 0)
        self.assertEqual(r.stdout, '{"release":null}\n')

    def test_present_and_file_missing(self):
        self.write(json.dumps(manifest(min="1.0.0")))
        r = self.run_info("--json")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(len(r.stdout.splitlines()), 1)
        rel = json.loads(r.stdout)["release"]
        self.assertEqual(rel, {"version": "1.2.3", "min": "1.0.0", "required": True, "iat": 1760000000,
                               "url": "/releases/" + FILE, "file": FILE, "size": 1234, "sha256": "ab" * 32,
                               "notes": {"vi": "Sửa lỗi", "en": "Fixes"}, "file_exists": False})
        self.assertIn("Sửa lỗi", r.stdout)

    def test_file_exists_not_required(self):
        self.write(json.dumps(manifest()))
        (self.data / "releases" / FILE).write_bytes(b"MZ")
        rel = json.loads(self.run_info("--json").stdout)["release"]
        self.assertTrue(rel["file_exists"])
        self.assertFalse(rel["required"])

    def test_query_url_file_exists_and_missing(self):
        url = "/releases/" + FILE + "?sha=e0d0da8695c4"
        self.write(json.dumps(manifest(url=url)))
        rel = json.loads(self.run_info("--json").stdout)["release"]
        self.assertEqual(rel["file"], FILE)
        self.assertEqual(rel["url"], url)
        self.assertFalse(rel["file_exists"])
        (self.data / "releases" / FILE).write_bytes(b"MZ")
        rel = json.loads(self.run_info("--json").stdout)["release"]
        self.assertTrue(rel["file_exists"])

    def test_text_output_query_url(self):
        self.write(json.dumps(manifest(url="/releases/" + FILE + "?sha=e0d0da8695c4#x")))
        r = self.run_info()
        self.assertIn("KHÔNG CÒN FILE", r.stdout)
        (self.data / "releases" / FILE).write_bytes(b"MZ")
        self.assertNotIn("KHÔNG CÒN FILE", self.run_info().stdout)

    def test_withdraw(self):
        self.write(json.dumps(manifest(url="/releases/" + FILE + "?sha=e0d0da8695c4")))
        r = subprocess.run([sys.executable, str(SERVER / "admin.py"), "release-withdraw"],
                           capture_output=True, encoding="utf-8", env=self.env, cwd=str(SERVER))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse((self.data / "update.json").exists())

    def test_broken(self):
        for text in ("not json", json.dumps({"payload": "!!", "sig": "x"}), json.dumps({"a": 1})):
            self.write(text)
            r = self.run_info("--json")
            self.assertEqual(r.returncode, 1)
            self.assertEqual(r.stdout, "")
            self.assertTrue(r.stderr.strip())

    def test_text_output_unchanged(self):
        self.write(json.dumps(manifest()))
        r = self.run_info()
        self.assertEqual(r.returncode, 0)
        self.assertIn("Phiên bản: 1.2.3", r.stdout)


if __name__ == "__main__":
    unittest.main()

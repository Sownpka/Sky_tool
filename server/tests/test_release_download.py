"""Tests for the public /download/<file> route and releases.file_name_from_url."""
import socket
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

SERVER = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SERVER))

import releases  # noqa: E402

try:
    import license_server  # noqa: E402
except ImportError:  # cryptography missing
    license_server = None

FILE = "SkyAutoPlayer-Setup-1.0.1.exe"


class FileNameFromUrl(unittest.TestCase):
    def test_cases(self):
        f = releases.file_name_from_url
        self.assertEqual(f("/releases/" + FILE), FILE)
        self.assertEqual(f("/releases/" + FILE + "?sha=e0d0da8695c4"), FILE)
        self.assertEqual(f("https://x/releases/" + FILE + "?a=b/c#frag"), FILE)
        self.assertEqual(f(""), "")


@unittest.skipUnless(license_server, "license_server needs cryptography")
class DownloadRoute(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        d = Path(tmp.name)
        (d / FILE).write_bytes(b"MZ-data")
        app = license_server.App(None, None, releases_dir=d, update_path=d / "update.json")
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), license_server.make_handler(app, license_server.RateLimiter(), False))
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)

    def get(self, path):
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{self.srv.server_address[1]}{path}", timeout=5) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            return e.code, b""

    def raw(self, path):
        with socket.create_connection(("127.0.0.1", self.srv.server_address[1]), timeout=5) as s:
            s.sendall(f"GET {path} HTTP/1.1\r\nHost: x\r\nConnection: close\r\n\r\n".encode())
            return int(s.recv(64).split()[1])

    def test_plain_and_query(self):
        self.assertEqual(self.get("/download/" + FILE), (200, b"MZ-data"))
        self.assertEqual(self.get("/download/" + FILE + "?sha=e0d0da8695c4"), (200, b"MZ-data"))

    def test_traversal_refused(self):
        for p in ("/download/../update.json", "/download/..%2Fupdate.json?sha=1", "/download/" + FILE + "/../x",
                  "/download/other.exe?sha=1"):
            self.assertEqual(self.raw(p), 404, p)


if __name__ == "__main__":
    unittest.main()

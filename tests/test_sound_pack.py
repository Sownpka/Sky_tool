"""Test nhạc cụ nghe thử + gói tiếng .zip (mở file trên máy / tải từ máy chủ thật, cổng ngẫu nhiên).

Chạy: python -m unittest tests.test_sound_pack
"""

import base64
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
import zipfile
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "server"))

from cryptography.hazmat.primitives import serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: E402

import i18n  # noqa: E402
import instrument  # noqa: E402
import license_server  # noqa: E402
import releases  # noqa: E402
import sound_pack  # noqa: E402
from updater import UpdateError  # noqa: E402

MP3 = b"\xff\xfb\x90\x64"


class PackCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.sounds = self.tmp / "app" / "sounds"
        patcher = mock.patch.object(instrument, "SOUNDS_DIR", self.sounds)
        patcher.start()
        self.addCleanup(patcher.stop)

    def make_zip(self, entries: dict) -> Path:
        path = self.tmp / "goi.zip"
        with zipfile.ZipFile(path, "w") as z:
            for name, data in entries.items():
                z.writestr(name, data)
        return path

    @staticmethod
    def notes(name: str, count: int, data: bytes = MP3) -> dict:
        return {f"{name}/{i}.mp3": data + bytes([i]) for i in range(count)}


class SoundPackTest(PackCase):
    def assert_error(self, code: str, path):
        with self.assertRaises(sound_pack.SoundPackError) as ctx:
            sound_pack.install_pack(path)
        self.assertEqual(ctx.exception.code, code)
        self.assertIn("pack_err_" + code, i18n.STRINGS)

    def test_without_pack_only_synth(self):
        self.assertEqual(instrument.available_instruments(), ["synth"])
        for saved in ("", "piano", "khong-co"):
            self.assertEqual(instrument.Instrument(saved).name, "synth")

    def test_install_complete_instruments_only(self):
        path = self.make_zip({**self.notes("sounds/bell", 8), **self.notes("harp", 15), **self.notes("piano", 14),
                              "doc.txt": b"x"})
        self.assertEqual(sound_pack.install_pack(path), ["harp", "bell"])
        self.assertEqual(instrument.available_instruments(), ["harp", "bell", "synth"])
        self.assertEqual((self.sounds / "harp" / "14.mp3").read_bytes(), MP3 + bytes([14]))
        self.assertEqual(sorted(p.name for p in self.sounds.iterdir()), ["bell", "harp"])
        self.assertEqual(instrument.Instrument("bell").name, "bell")

    def test_reinstall_replaces(self):
        sound_pack.install_pack(self.make_zip(self.notes("harp", 15)))
        sound_pack.install_pack(self.make_zip(self.notes("harp", 15, b"ID3")))
        self.assertTrue((self.sounds / "harp" / "0.mp3").read_bytes().startswith(b"ID3"))

    def test_never_writes_outside(self):
        entries = {"../../evil/0.mp3": MP3, "/harp/0.mp3": MP3, "C:/harp/0.mp3": MP3, "harp/../../x.mp3": MP3,
                   "harp/99.mp3": MP3, "unknown/0.mp3": MP3}
        self.assert_error("empty", self.make_zip(entries))
        sound_pack.install_pack(self.make_zip({**entries, **self.notes("drum", 8)}))
        files = {p.relative_to(self.tmp).as_posix() for p in self.tmp.rglob("*") if p.is_file()}
        self.assertEqual(files, {"goi.zip"} | {f"app/sounds/drum/{i}.mp3" for i in range(8)})

    def test_bad_packs(self):
        broken = self.tmp / "hong.zip"
        broken.write_bytes(b"khong phai zip")
        self.assert_error("not_zip", broken)
        self.assert_error("not_zip", self.tmp / "khong-co.zip")
        self.assert_error("empty", self.make_zip(self.notes("harp", 15, b"MZ exe")))
        self.assert_error("too_big", self.make_zip({"harp/0.mp3": MP3 + bytes(sound_pack.MAX_FILE)}))

    def test_write_error(self):
        self.sounds.parent.mkdir(parents=True)
        self.sounds.write_bytes(b"")    # chỗ của thư mục đang là 1 file
        self.assert_error("write", self.make_zip(self.notes("harp", 15)))

    def test_build_then_install(self):
        source = self.tmp / "goc"
        for name, data in {**self.notes("harp", 15), **self.notes("drum", 8), **self.notes("piano", 3)}.items():
            (source / name).parent.mkdir(parents=True, exist_ok=True)
            (source / name).write_bytes(data)
        out = self.tmp / "ra.zip"
        self.assertEqual(sound_pack.build_pack(source, out), ["harp", "drum"])
        self.assertEqual(sound_pack.install_pack(out), ["harp", "drum"])

    def test_every_instrument_has_label(self):
        for name in instrument.INSTRUMENT_IDS:
            self.assertIn("inst_" + name, i18n.STRINGS)

    def test_missing_instruments(self):
        self.assertEqual(len(sound_pack.missing_instruments()), len(instrument.INSTRUMENT_IDS) - 1)
        sound_pack.install_pack(self.make_zip(self.notes("harp", 15)))
        self.assertNotIn("harp", sound_pack.missing_instruments())
        self.assertNotIn("synth", sound_pack.missing_instruments())


class SoundPackServerTest(PackCase):
    """Ký offline → máy chủ phát hành → app kiểm chữ ký, tải, cài."""

    def setUp(self):
        super().setUp()
        self.key = Ed25519PrivateKey.generate()
        self.releases_dir, self.sounds_json = self.tmp / "releases", self.tmp / "sounds.json"
        app = license_server.App(None, Ed25519PrivateKey.generate(), releases_dir=self.releases_dir,
                                 update_path=self.tmp / "update.json", omr_path=self.tmp / "omr.json",
                                 sounds_path=self.sounds_json, payments_dir=self.tmp / "payments",
                                 payment_path=self.tmp / "payment.json")
        server = ThreadingHTTPServer(("127.0.0.1", 0), license_server.make_handler(
            app, license_server.RateLimiter(), trust_proxy=False))
        self.url = f"http://127.0.0.1:{server.server_address[1]}"
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

    def publish(self, version="1.0", key=None) -> Path:
        src = self.make_zip({**self.notes("harp", 15), **self.notes("drum", 8)})
        releases.publish_sounds(src, releases.sign_sounds(key or self.key, src, version), self.releases_dir,
                                self.sounds_json)
        return src

    def client(self) -> sound_pack.SoundPack:
        pub = self.key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
        return sound_pack.SoundPack(server_url=self.url, public_key=base64.b64encode(pub).decode(),
                                    base_dir=self.tmp / "app", download_dir=self.tmp / "downloads")

    def assert_update_error(self, code: str):
        with self.assertRaises(UpdateError) as ctx:
            self.client().fetch()
        self.assertEqual(ctx.exception.code, code)
        self.assertEqual(instrument.available_instruments(), ["synth"])

    def test_fetch(self):
        size = self.publish().stat().st_size
        seen = []
        self.assertEqual(self.client().fetch(lambda done, total: seen.append((done, total))), ["harp", "drum"])
        self.assertEqual(seen[-1], (size, size))
        self.assertEqual(instrument.available_instruments(), ["harp", "drum", "synth"])
        self.assertEqual(list((self.tmp / "downloads").iterdir()), [])  # cài xong không để lại file tải

    def test_fetch_refuses(self):
        self.assert_update_error("no_pack")
        self.publish(key=Ed25519PrivateKey.generate())      # ký bằng khoá lạ
        self.assert_update_error("bad_signature")
        self.publish()
        stored = self.releases_dir / "SkyAutoPlayer-Sounds-1.0.zip"
        stored.write_bytes(stored.read_bytes()[:-1] + b"x")  # file trên máy chủ bị tráo
        self.assert_update_error("bad_file")

    def test_other_manifest_refused(self):
        src = self.make_zip(self.notes("harp", 15))
        with self.assertRaises(releases.ReleaseError):
            releases.publish_sounds(src, releases.sign_omr(self.key, src, "1.0"), self.releases_dir, self.sounds_json)
        other = self.tmp / "khac.zip"
        with zipfile.ZipFile(other, "w") as z:
            z.writestr("x", b"x")
        with self.assertRaises(releases.ReleaseError):
            releases.publish_sounds(other, releases.sign_sounds(self.key, src, "1.0"), self.releases_dir,
                                    self.sounds_json)
        self.assertFalse(self.sounds_json.exists())

    def test_withdraw_removes_file(self):
        self.publish()
        url = self.client().check().url
        self.assertTrue(releases.withdraw_sounds(self.releases_dir, self.sounds_json))
        self.assertEqual(list(self.releases_dir.iterdir()), [])
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(url, timeout=10)
        self.assertEqual(ctx.exception.code, 404)
        self.assert_update_error("no_pack")
        self.assertFalse(releases.withdraw_sounds(self.releases_dir, self.sounds_json))

    def test_messages_exist(self):
        for key in ("pack_err_network", "pack_err_none", "pack_err_download", "pack_err_write"):
            self.assertIn(key, i18n.STRINGS)


if __name__ == "__main__":
    unittest.main()

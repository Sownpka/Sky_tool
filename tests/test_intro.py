"""
Test intro lúc mở app (intro.py + assets/intro.webp dựng bằng installer/build_intro.py).

Chạy: python -m unittest tests.test_intro -v
"""

import sys
import time
import tkinter as tk
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PIL import Image  # noqa: E402

import app_config  # noqa: E402
import intro  # noqa: E402


def pump(root, until, timeout=8.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        root.update()
        if until():
            return True
        time.sleep(0.005)
    return False


class IntroAssetTest(unittest.TestCase):
    def test_asset_shape(self):
        path = app_config.resource_path(intro.ASSET)
        with Image.open(path) as im:
            self.assertEqual(im.format, "WEBP")
            self.assertEqual(im.size[0], im.size[1])
            self.assertGreaterEqual(im.size[0], 400)
            # đủ khung tới hết phần rời đi (mốc EXIT_MS + FADE_MS)
            self.assertGreaterEqual(im.n_frames, (intro.EXIT_MS + intro.FADE_MS) / 1000 * intro.FPS)
        self.assertLess(path.stat().st_size, 3_000_000)


class IntroPlayTest(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as exc:  # máy không có màn hình
            self.skipTest(str(exc))
        self.root.withdraw()

    def tearDown(self):
        self.root.destroy()

    def test_create_respects_setting_and_system(self):
        self.assertIsNone(intro.Intro.create(self.root, enabled=False))
        with mock.patch.object(intro, "animations_enabled", return_value=False):
            self.assertIsNone(intro.Intro.create(self.root))
        with mock.patch.object(intro, "ASSET", "assets/khong-co.webp"):
            self.assertIsNone(intro.Intro.create(self.root))

    def test_plays_through_and_reveals_once(self):
        it = intro.Intro.create(self.root)
        self.assertIsNotNone(it)
        reveals = []
        with mock.patch.object(intro, "EXIT_MS", 600), mock.patch.object(intro, "FADE_MS", 150):
            it._exit_at, it._fade = intro.EXIT_MS, intro.FADE_MS
            it.play(on_reveal=lambda: reveals.append(time.monotonic()))
            self.assertTrue(pump(self.root, lambda: it.done))
        self.assertEqual(len(reveals), 1)
        self.assertGreater(it._shown, 5)  # đã chạy qua nhiều khung chứ không đứng yên
        self.assertFalse(it.win.winfo_exists())

    def test_skip_ends_quickly(self):
        it = intro.Intro.create(self.root)
        reveals = []
        it.play(on_reveal=lambda: reveals.append(1))
        pump(self.root, lambda: False, timeout=0.3)
        start = time.monotonic()
        it.win.event_generate("<Escape>")
        self.assertTrue(pump(self.root, lambda: it.done, timeout=3))
        self.assertLess(time.monotonic() - start, 1.0)
        self.assertEqual(reveals, [1])

    def test_close_before_play_still_reveals(self):
        it = intro.Intro.create(self.root)
        reveals = []
        it._on_reveal = lambda: reveals.append(1)
        it.close()
        it.close()
        self.assertEqual(reveals, [1])


if __name__ == "__main__":
    unittest.main()

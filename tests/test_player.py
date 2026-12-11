"""
Test vòng phát (player.play_sheet): đổi tốc độ khi đang phát, tạm dừng khi cửa sổ Sky
không được chọn (can_send), dừng giữa lúc chờ — không gửi phím thật (press/release giả).

Chạy: python -m unittest tests.test_player -v
"""

import sys
import threading
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import player  # noqa: E402
import sky_window  # noqa: E402

TOL = 0.06  # sai số thời gian cho phép (giây) — máy test có thể bận


def make_events(times, key="y", duration=0.02):
    return [{"time": t, "duration": duration, "key": key} for t in times]


class Recorder:
    """press/release/on_event giả, ghi lại (thời điểm so với lúc bắt đầu, loại, phím)."""

    def __init__(self):
        self.t0 = None
        self.log = []
        self.lock = threading.Lock()

    def _add(self, kind, data):
        now = time.perf_counter()
        with self.lock:
            if self.t0 is None:
                self.t0 = now
            self.log.append((now - self.t0, kind, data))

    def press(self, key):
        self._add("press", key)

    def release(self, key):
        self._add("release", key)

    def on_event(self, kind, data):
        if kind == "start":
            self._add("start", None)
        elif kind in ("paused", "resumed"):
            self._add(kind, None)

    def times(self, kind):
        return [t for t, k, _ in self.log if k == kind]


class PlayerTest(unittest.TestCase):
    def setUp(self):
        player.reset_stop()

    def tearDown(self):
        player.reset_stop()
        player.set_speed(1.0)

    def play(self, events, rec, **kw):
        player.play_sheet(events, on_event=rec.on_event, press=rec.press, release=rec.release, **kw)

    def test_speed_scales_timing(self):
        rec = Recorder()
        self.play(make_events([0.0, 0.2, 0.4]), rec, speed=2.0)
        presses = rec.times("press")
        self.assertEqual(len(presses), 3)
        for got, want in zip(presses, [0.0, 0.1, 0.2]):
            self.assertAlmostEqual(got, want, delta=TOL)

    def test_change_speed_while_playing(self):
        rec = Recorder()
        events = make_events([0.0, 0.3, 0.6, 0.9])

        def speed_up_after_first():
            while not rec.times("press"):
                time.sleep(0.002)
            player.set_speed(3.0)

        threading.Thread(target=speed_up_after_first, daemon=True).start()
        self.play(events, rec, speed=1.0)
        presses = rec.times("press")
        self.assertEqual(len(presses), 4)
        # Sau nốt đầu tăng tốc ×3 → các nốt sau cách nhau ~0.1s thay vì 0.3s
        gaps = [b - a for a, b in zip(presses, presses[1:])]
        for gap in gaps:
            self.assertAlmostEqual(gap, 0.1, delta=TOL)
        self.assertEqual(player.get_speed(), 3.0)

    def test_set_speed_clamps(self):
        self.assertEqual(player.set_speed(100), player.MAX_SPEED)
        self.assertEqual(player.set_speed(0), player.MIN_SPEED)

    def test_pause_when_window_inactive(self):
        rec = Recorder()
        # Nốt dài 0.15s để đang giữ phím lúc mất focus → phải được nhả ngay
        events = [{"time": 0.0, "duration": 0.15, "key": "y"}, {"time": 0.2, "duration": 0.02, "key": "u"}]
        state = {"ok": True}

        def lose_focus_then_return():
            while not rec.times("press"):
                time.sleep(0.002)
            time.sleep(0.05)
            state["ok"] = False
            time.sleep(0.3)
            state["ok"] = True

        threading.Thread(target=lose_focus_then_return, daemon=True).start()
        self.play(events, rec, speed=1.0, can_send=lambda: state["ok"])

        kinds = [k for _, k, _ in rec.log]
        self.assertIn("paused", kinds)
        self.assertIn("resumed", kinds)
        paused_at = rec.times("paused")[0]
        resumed_at = rec.times("resumed")[0]
        # Phím "y" được nhả ngay khi tạm dừng (trước khi bị nhả theo nhịp ở 0.15s)
        y_release = next(t for t, k, d in rec.log if k == "release" and d == "y")
        self.assertLessEqual(y_release, paused_at + 0.01)
        self.assertLess(y_release, 0.15 - 0.03)
        # Không bấm phím nào trong lúc tạm dừng
        self.assertFalse([t for t in rec.times("press") if paused_at < t < resumed_at])
        # Đồng hồ bài đứng yên khi tạm dừng: "u" (0.2s trong bài) phát ~0.15s sau khi quay lại
        u_press = next(t for t, k, d in rec.log if k == "press" and d == "u")
        self.assertAlmostEqual(u_press - resumed_at, 0.2 - (paused_at - 0.0), delta=TOL)
        self.assertGreater(u_press, 0.3)

    def test_stop_while_paused(self):
        rec = Recorder()
        threading.Timer(0.15, player.stop).start()
        start = time.perf_counter()
        self.play(make_events([0.0, 0.1]), rec, can_send=lambda: False)
        self.assertLess(time.perf_counter() - start, 0.5)
        self.assertEqual(rec.times("press"), [])  # chưa từng được gửi phím

    def test_position_reaches_end(self):
        rec = Recorder()
        self.play(make_events([0.0, 0.1]), rec, speed=2.0)
        self.assertGreaterEqual(player.position(), 0.12 - 0.001)


class SkyWindowTest(unittest.TestCase):
    def test_looks_like_sky(self):
        self.assertTrue(sky_window.looks_like_sky("Sky.exe", ""))
        self.assertTrue(sky_window.looks_like_sky("", "Sky"))
        self.assertTrue(sky_window.looks_like_sky("unknown.exe", " Sky: Children of the Light "))
        self.assertFalse(sky_window.looks_like_sky("chrome.exe", "Sky - Google Chrome"))
        self.assertFalse(sky_window.looks_like_sky("python.exe", "Sky Auto Player"))

    def test_foreground_check_runs(self):
        # Trên máy test, cửa sổ đang chọn không phải Sky; chỉ cần gọi được, không ném lỗi
        self.assertIsInstance(sky_window.is_sky_foreground(), bool)


if __name__ == "__main__":
    unittest.main()

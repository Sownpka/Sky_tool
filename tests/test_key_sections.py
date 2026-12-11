"""Test tìm giai điệu kiểu skyline và dịch giọng theo đoạn (midi_converter.melody_indices / detect_key_sections)."""

import unittest

import midi_converter as mc

# Giai điệu Đô trưởng 16 nốt (C4..C5), lặp lại
C_TUNE = [60, 62, 64, 65, 67, 69, 71, 72, 71, 69, 67, 65, 64, 62, 60, 67]


def tune(start: float, seconds: float, shift: int = 0, step: float = 0.25) -> list[tuple[float, float, int]]:
    count = int(seconds / step)
    return [(round(start + k * step, 4), step, C_TUNE[k % len(C_TUNE)] + shift) for k in range(count)]


class MelodySkylineTest(unittest.TestCase):
    def test_bass_under_held_melody_is_not_melody(self):
        # Nốt giai điệu G5 giữ 2s, tay trái đánh C3 E3 G3 bên dưới
        notes = [(0.0, 2.0, 79), (0.5, 0.4, 48), (1.0, 0.4, 52), (1.5, 0.4, 55)]
        self.assertEqual(mc.melody_indices(notes), {0})

    def test_highest_of_chord_is_melody(self):
        notes = [(0.0, 0.5, 48), (0.0, 0.5, 64), (0.01, 0.5, 72), (0.5, 0.5, 74)]
        self.assertEqual(mc.melody_indices(notes), {2, 3})

    def test_descending_legato_melody_is_kept(self):
        # Mỗi nốt chồng nốt sau 50ms (< SKYLINE_HOLD) → vẫn là giai điệu dù đi xuống
        notes = [(k * 0.5, 0.55, 72 - 2 * k) for k in range(5)]
        self.assertEqual(mc.melody_indices(notes), set(range(5)))

    def test_lower_note_after_melody_ends_is_melody(self):
        # Không chia tay: tay phải nghỉ hẳn thì nốt thấp tiếp theo là nốt cao nhất đang nghe
        notes = [(0.0, 0.5, 76), (1.0, 0.5, 48)]
        self.assertEqual(mc.melody_indices(notes), {0, 1})


class KeySectionsTest(unittest.TestCase):
    def test_no_modulation_single_section(self):
        notes = tune(0.0, 30.0)
        self.assertEqual(mc.detect_key_sections(notes), [(0.0, 0)])

    def test_passing_accidentals_do_not_change_key(self):
        # Vài nốt F# lướt qua trong bài Đô trưởng → giữ 1 giọng
        notes = tune(0.0, 30.0)
        for k in (10, 40, 70, 100):
            notes[k] = (notes[k][0], notes[k][1], 66)
        self.assertEqual(len(mc.detect_key_sections(notes)), 1)

    def test_whole_step_modulation(self):
        # 20s Đô trưởng, nghỉ 0.75s, 20s Rê trưởng (cả giai điệu +2) → đoạn 2 dịch -2, cắt đúng chỗ nghỉ
        first = tune(0.0, 20.0)
        second = tune(20.75, 20.0, shift=2)
        sections = mc.detect_key_sections(first + second)
        self.assertEqual(sections, [(0.0, 0), (20.75, -2)])

    def test_build_sheet_records_key_changes(self):
        notes = tune(0.0, 20.0) + tune(20.75, 20.0, shift=2)
        sheet, summary = mc.build_sheet(notes, {}, compress_gaps=False)
        self.assertEqual(summary["snapped"], 0)
        self.assertEqual(summary["key_changes"], 1)
        self.assertEqual([(k["time"], k["transpose"]) for k in sheet["key_changes"]], [(0.0, 0), (20.75, -2)])
        self.assertTrue(all("flag" not in e for e in sheet["events"]))

    def test_one_key_and_manual_root_keep_old_behaviour(self):
        notes = tune(0.0, 20.0) + tune(20.75, 20.0, shift=2)
        for kwargs in ({"key_changes": False}, {"root_note_name": "C4"}):
            sheet, summary = mc.build_sheet(notes, {}, **kwargs)
            self.assertNotIn("key_changes", sheet)
            self.assertEqual(summary["key_changes"], 0)
            self.assertGreater(summary["snapped"], 0)

    def test_speed_scales_key_change_time(self):
        notes = tune(0.0, 20.0) + tune(20.75, 20.0, shift=2)
        sheet, _ = mc.build_sheet(notes, {}, speed=2.0, compress_gaps=False)
        self.assertEqual(sheet["key_changes"][1]["time"], 10.375)


if __name__ == "__main__":
    unittest.main()

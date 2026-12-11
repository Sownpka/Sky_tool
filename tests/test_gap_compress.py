"""Test rút ngắn khoảng ngân sau nốt dài (midi_converter.compress_long_gaps)."""

import unittest

import midi_converter as mc


def starts(mapped):
    return [round(m[0], 4) for m in mapped]


class CompressLongGapsTest(unittest.TestCase):
    def test_long_held_note_is_shortened(self):
        # 4 nốt đen 0.5s rồi 1 nốt giữ 3s → khoảng sau nốt dài rút về 2 × 0.5 = 1s
        mapped = [(0.0, 0.5, 0), (0.5, 0.5, 1), (1.0, 0.5, 2), (1.5, 3.0, 3), (4.5, 0.5, 4)]
        out, stats = mc.compress_long_gaps(mapped)
        self.assertEqual(starts(out), [0.0, 0.5, 1.0, 1.5, 2.5])
        self.assertEqual(stats, {"gaps_shortened": 1, "time_saved": 2.0})

    def test_real_rest_is_kept(self):
        # Nốt ngắn 0.2s rồi lặng tới 3s: chỉ phần ngân (0.2s) được tính, phần lặng giữ nguyên
        mapped = [(0.0, 0.5, 0), (0.5, 0.5, 1), (1.0, 0.2, 2), (4.0, 0.5, 3)]
        out, stats = mc.compress_long_gaps(mapped)
        self.assertEqual(starts(out), [0.0, 0.5, 1.0, 4.0])
        self.assertEqual(stats["gaps_shortened"], 0)

    def test_held_then_rest_keeps_only_the_rest(self):
        # Nốt giữ 3s rồi lặng 1s: phần ngân 3s → 1s, phần lặng 1s giữ → nốt sau ở 1.5 + 1 + 1
        mapped = [(0.0, 0.5, 0), (0.5, 0.5, 1), (1.0, 0.5, 2), (1.5, 3.0, 3), (5.5, 0.5, 4)]
        out, _ = mc.compress_long_gaps(mapped)
        self.assertEqual(starts(out)[-1], 3.5)

    def test_chord_moves_together(self):
        mapped = [(0.0, 0.5, 0), (0.5, 0.5, 1), (1.0, 3.0, 2), (1.01, 3.0, 4), (4.0, 0.5, 0), (4.01, 0.5, 7)]
        out, _ = mc.compress_long_gaps(mapped)
        self.assertEqual(starts(out), [0.0, 0.5, 1.0, 1.01, 2.0, 2.01])

    def test_steady_rhythm_untouched(self):
        mapped = [(i * 1.0, 1.0, i % 15) for i in range(8)]
        out, stats = mc.compress_long_gaps(mapped)
        self.assertEqual(starts(out), starts(mapped))
        self.assertEqual(stats["gaps_shortened"], 0)

    def test_min_limit_for_fast_songs(self):
        # Trung vị 0.1s → giới hạn 0.2s quá gắt, dùng mức tối thiểu MIN_GAP_LIMIT
        mapped = [(i * 0.1, 0.1, i % 15) for i in range(6)] + [(0.5, 2.0, 3), (2.5, 0.1, 4)]
        out, _ = mc.compress_long_gaps(mapped)
        self.assertAlmostEqual(out[-1][0], 0.5 + mc.MIN_GAP_LIMIT)

    def test_humanized_hands_offset_keeps_rhythm(self):
        # MIDI thu thật: tay phải trễ tay trái 35ms (> ONSET_TOLERANCE) → mỗi phách thành 2 lần bấm.
        # Nốt trắng 1s đều nhau không được bị nén.
        mapped = []
        for i in range(8):
            mapped += [(i * 1.0, 1.0, 0), (i * 1.0 + 0.035, 1.0, 7)]
        out, stats = mc.compress_long_gaps(mapped)
        self.assertEqual(starts(out), starts(mapped))
        self.assertEqual(stats["gaps_shortened"], 0)

    def test_trill_does_not_shrink_limit(self):
        # Nốt đen legato 0.5s xen 1 đoạn láy 0.05s: nốt đen giữ nguyên, nốt giữ 3s vẫn bị rút
        mapped = [(i * 0.5, 0.5, i % 5) for i in range(6)]
        mapped += [(3.0 + k * 0.05, 0.05, k % 2) for k in range(4)]
        mapped += [(3.2, 3.0, 4), (6.2, 0.5, 0)]
        out, stats = mc.compress_long_gaps(mapped)
        self.assertEqual(starts(out)[:6], starts(mapped)[:6])
        self.assertAlmostEqual(out[-1][0], 3.2 + 1.0)
        self.assertEqual(stats["gaps_shortened"], 1)

    def test_single_step(self):
        out, stats = mc.compress_long_gaps([(0.0, 3.0, 0), (0.0, 3.0, 2)])
        self.assertEqual(len(out), 2)
        self.assertEqual(stats["gaps_shortened"], 0)


if __name__ == "__main__":
    unittest.main()

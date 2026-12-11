"""Test logic Tập chơi phục vụ dòng nốt: đánh dấu nốt đã bấm (Chờ phím), nhóm nốt cần bấm (Theo nhịp)."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import practice  # noqa: E402

EVENTS = [
    {"time": 0.0, "key": "y"},
    {"time": 0.01, "key": "i"},     # cùng hợp âm với y
    {"time": 0.5, "key": "u"},
    {"time": 1.0, "key": "o"},
]


class WaitMarksTest(unittest.TestCase):
    def test_marks_follow_steps(self):
        s = practice.WaitSession.from_events(EVENTS)
        self.assertEqual([[n.key for n in step] for step in s.marks], [["y", "i"], ["u"], ["o"]])
        self.assertTrue(all(n.result is None for step in s.marks for n in step))

    def test_press_marks_hit(self):
        s = practice.WaitSession.from_events(EVENTS)
        self.assertEqual(s.press("i"), "hit")
        self.assertEqual([n.result for n in s.marks[0]], [None, "hit"])
        self.assertEqual(s.press("p"), "wrong")     # bấm sai không đánh dấu nốt nào
        self.assertEqual([n.result for n in s.marks[0]], [None, "hit"])
        self.assertEqual(s.press("y"), "step")
        self.assertEqual([n.result for n in s.marks[0]], ["hit", "hit"])
        self.assertIsNone(s.marks[1][0].result)


class TempoFocusTest(unittest.TestCase):
    def make(self):
        return practice.TempoSession.from_events(EVENTS, start=0.0, speed=1.0)

    def test_first_groups_before_start(self):
        s = self.make()
        cur, nxt = s.focus(0.0)
        self.assertEqual([n.key for n in cur], ["y", "i"])
        self.assertEqual([n.key for n in nxt], ["u"])

    def test_focus_moves_after_hits(self):
        s = self.make()
        lead = practice.LEAD_IN
        s.press("y", lead)
        s.press("i", lead + 0.01)
        cur, nxt = s.focus(lead + 0.02)
        self.assertEqual([n.key for n in cur], ["u"])
        self.assertEqual([n.key for n in nxt], ["o"])

    def test_late_note_leaves_focus(self):
        s = self.make()
        late = practice.LEAD_IN + 0.5 + practice.GOOD_WINDOW + 0.01   # quá vùng Tốt của nốt u
        cur, nxt = s.focus(late)
        self.assertEqual([n.key for n in cur], ["o"])
        self.assertEqual(nxt, [])

    def test_partial_chord_keeps_group(self):
        s = self.make()
        s.press("y", practice.LEAD_IN)
        cur, _ = s.focus(practice.LEAD_IN + 0.02)
        self.assertEqual([n.key for n in cur], ["i"])   # y đã chấm nằm trước _first_open

    def test_finished_has_no_focus(self):
        s = self.make()
        s.update(practice.LEAD_IN + 5)
        self.assertTrue(s.finished)
        self.assertEqual(s.focus(practice.LEAD_IN + 5), ([], []))


if __name__ == "__main__":
    unittest.main()

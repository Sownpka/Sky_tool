"""
Test phần đọc kết quả homr (OMR) trong score_importer: ô lấy đà đầu bài, chọn công cụ, lệnh chạy homr.
Không cần cài homr — tiến trình con được giả lập.
Chạy: python -m unittest tests.test_score_homr -v
"""

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import score_importer  # noqa: E402

# Giống cách homr xuất: divisions 2, ô 1 là ô lấy đà 2 phách (lặng móc đơn + 3 móc đơn ở tay phải) nhưng
# tay trái được ghi là dấu lặng tròn 4 phách (8 divisions) rồi backup về.
PICKUP_XML = b"""<?xml version="1.0" encoding="UTF-8"?>
<score-partwise version="4.0"><identification><encoding><software>homr</software></encoding></identification>
<part-list><score-part id="P1"><part-name>Piano</part-name></score-part></part-list>
<part id="P1">
<measure number="1"><attributes><divisions>2</divisions><staves>2</staves></attributes>
 <note><rest/><duration>1</duration><type>eighth</type><staff>1</staff></note>
 <backup><duration>1</duration></backup>
 <note><rest/><duration>8</duration><type>whole</type><staff>2</staff></note>
 <backup><duration>7</duration></backup>
 <note><pitch><step>E</step><octave>4</octave></pitch><duration>1</duration><type>eighth</type><staff>1</staff></note>
 <note><pitch><step>E</step><octave>4</octave></pitch><duration>1</duration><type>eighth</type><staff>1</staff></note>
 <note><pitch><step>E</step><octave>4</octave></pitch><duration>1</duration><type>eighth</type><staff>1</staff></note>
</measure>
<measure number="2">
 <note><pitch><step>E</step><octave>4</octave></pitch><duration>3</duration><type>quarter</type><dot/><staff>1</staff></note>
 <note><pitch><step>A</step><octave>4</octave></pitch><duration>1</duration><tie type="start"/><type>eighth</type><staff>1</staff></note>
 <note><pitch><step>A</step><octave>4</octave></pitch><duration>2</duration><tie type="stop"/><type>quarter</type><staff>1</staff></note>
 <note><pitch><step>F</step><alter>1</alter><octave>4</octave></pitch><duration>2</duration><type>quarter</type><staff>1</staff></note>
 <backup><duration>8</duration></backup>
 <note><pitch><step>G</step><octave>2</octave></pitch><duration>8</duration><type>whole</type><staff>2</staff></note>
</measure>
</part></score-partwise>"""


def _starts(score, staff):
    return [float(n[0]) for n in sorted(score.notes) if n[3][1] == staff]


class PickupMeasureTest(unittest.TestCase):
    def test_pickup_not_stretched_by_whole_rest(self):
        score = score_importer.parse_musicxml(PICKUP_XML)
        self.assertEqual(_starts(score, 1), [0.5, 1.0, 1.5, 2.0, 3.5, 5.0])  # ô 2 bắt đầu ở phách 2, không phải 4
        self.assertEqual(_starts(score, 2), [2.0])
        tied = [n for n in score.notes if n[2] == 69]
        self.assertEqual(len(tied), 1)  # A nối A = 1 lần bấm
        self.assertEqual(float(tied[0][1]), 1.5)
        self.assertEqual(float(score.length), 6.0)

    def test_rest_only_first_measure_keeps_length(self):
        """Ô đầu chỉ có dấu lặng tròn (cả 2 tay nghỉ cả ô) → vẫn giữ đủ 4 phách."""
        start = PICKUP_XML.index(b'<measure number="1">')
        end = PICKUP_XML.index(b'<measure number="2">')
        xml = (PICKUP_XML[:start] + b'<measure number="1"><attributes><divisions>2</divisions></attributes>'
               b'<note><rest/><duration>8</duration><type>whole</type><staff>1</staff></note>'
               b'<backup><duration>8</duration></backup>'
               b'<note><rest measure="yes"/><duration>8</duration><staff>2</staff></note></measure>'
               + PICKUP_XML[end:])
        score = score_importer.parse_musicxml(xml)
        self.assertEqual(_starts(score, 2), [4.0])

    def test_whole_rest_later_measure_unchanged(self):
        """Chỉ ô đầu được coi là ô lấy đà — dấu lặng tròn ở ô sau vẫn chiếm đủ ô."""
        xml = PICKUP_XML.replace(b'<measure number="2">', b'<measure number="2"><note><rest/><duration>8</duration>'
                                 b'<type>whole</type><staff>1</staff></note><backup><duration>8</duration></backup>')
        score = score_importer.parse_musicxml(xml)
        self.assertEqual(_starts(score, 2), [2.0])


class KeepRhythmTest(unittest.TestCase):
    """Bản nhạc mặc định KHÔNG rút ngắn khoảng ngân: nốt đen chấm dôi ở 186 BPM (0.48s) phải giữ nguyên."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.src = self.dir / "bai.musicxml"
        self.src.write_bytes(PICKUP_XML)

    def _beats(self, **kw):
        import json
        out = self.dir / "out.json"
        score_importer.convert_score(self.src, str(out), bpm=186, **kw)
        events = json.loads(out.read_text(encoding="utf-8"))["events"]
        t0 = min(e["time"] for e in events)
        return sorted({round((e["time"] - t0) * 186 / 60 + 0.5, 2) for e in events})

    def test_default_keeps_written_rhythm(self):
        self.assertEqual(self._beats(), [0.5, 1.0, 1.5, 2.0, 3.5, 5.0])

    def test_compress_gaps_opt_in_shifts_notes(self):
        beats = self._beats(compress_gaps=True)
        self.assertLess(beats[4], 3.5)  # A bị kéo sớm sau nốt đen chấm dôi


class EngineChoiceTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.image = self.dir / "trang.png"
        self.image.write_bytes(b"\x89PNG fake")

    def test_auto_prefers_homr(self):
        def fake_homr(image, out_dir):
            xml = out_dir / (image.stem + ".musicxml")
            xml.write_text("<score-partwise/>", encoding="utf-8")
            return xml

        reports = []
        with mock.patch.object(score_importer, "find_homr_python", return_value=sys.executable), \
                mock.patch.object(score_importer, "find_oemer_python", return_value=sys.executable), \
                mock.patch.object(score_importer, "find_audiveris", return_value=None), \
                mock.patch.object(score_importer, "_run_homr", side_effect=fake_homr) as homr, \
                mock.patch.object(score_importer, "_run_oemer") as oemer:
            results = score_importer.recognize(self.image, lambda k, a: reports.append((k, a)),
                                               cache_dir=self.dir / "cache")
            homr.assert_called_once()
            oemer.assert_not_called()
            self.assertTrue(results[0].parent.name.endswith("_homr"))
            self.assertIn(("omr_running", {"engine": "homr", "page": 1, "pages": 1}), reports)
            # lần 2: dùng lại kết quả đã lưu, không nhận dạng lại
            score_importer.recognize(self.image, lambda k, a: reports.append((k, a)), cache_dir=self.dir / "cache")
            homr.assert_called_once()
            self.assertEqual(reports[-1][0], "omr_cached")

    def test_homr_missing_raises(self):
        with mock.patch.object(score_importer, "find_homr_python", return_value=None):
            with self.assertRaises(score_importer.OmrUnavailable):
                score_importer.recognize(self.image, engine="homr", cache_dir=self.dir / "cache")

    def test_run_homr_command(self):
        def fake_run(cmd, cwd=None):
            (cwd / "trang.musicxml").write_text("<score-partwise/>", encoding="utf-8")

        with mock.patch.object(score_importer, "find_homr_python", return_value="py.exe"), \
                mock.patch.object(score_importer, "_run", side_effect=fake_run) as run:
            out = score_importer._run_homr(self.image, self.dir)
        self.assertEqual(out, self.dir / "trang.musicxml")
        self.assertEqual(run.call_args.args[0], ["py.exe", "-I", "-m", "homr.main", "--no-title", str(self.image)])
        self.assertEqual(run.call_args.kwargs["cwd"], self.dir)

    def test_run_homr_without_output(self):
        with mock.patch.object(score_importer, "_run"):
            with self.assertRaises(RuntimeError):
                score_importer._run_homr(self.image, self.dir)


if __name__ == "__main__":
    unittest.main()

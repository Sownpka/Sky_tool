"""
Test import sheet Sky (sky_importer): JSON thường, JSON mã hoá, báo lỗi dễ hiểu.

Chạy: python -m unittest tests.test_sky_importer -v
"""

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import i18n  # noqa: E402
import sky_importer  # noqa: E402
from midi_converter import DEFAULT_KEY_LAYOUT  # noqa: E402
from sky_importer import ENCRYPTED_MASK, SheetImportError  # noqa: E402

# Vector lấy từ test của Sky-Auto-Piano: giải mã ra [{"time":0,"key":"1Key0"}]
SAP_ENCRYPTED = [75, 89, -22, 98, 43, 90, 126, -21, 43, 24, 14, 22, 77, 56, 82, 57,
                 68, 19, 4, 93, 64, 123, 69, -31, 100, 97]


def encrypt(notes, padding: str = "") -> list[int]:
    """Mã hoá ngược với decode_encrypted_notes (để test round-trip, có rác đệm đuôi)."""
    text = json.dumps(notes, separators=(",", ":")) + padding
    return [ord(c) - ENCRYPTED_MASK[i % len(ENCRYPTED_MASK)] for i, c in enumerate(text)]


class SkyImporterTest(unittest.TestCase):
    def setUp(self):
        i18n.set_language("vi")
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def write(self, content, name="sheet.json", encoding="utf-8") -> str:
        path = self.dir / name
        if not isinstance(content, str):
            content = json.dumps(content)
        path.write_bytes(content.encode(encoding))
        return str(path)

    def run_import(self, content, **kw):
        out = self.dir / "out.json"
        summary = sky_importer.import_sky_sheet(self.write(content, **kw), str(out))
        return summary, json.loads(out.read_text(encoding="utf-8"))["events"]

    def assert_error(self, content, code):
        with self.assertRaises(SheetImportError) as ctx:
            sky_importer.import_sky_sheet(self.write(content), str(self.dir / "out.json"))
        self.assertEqual(ctx.exception.code, code)
        self.assertNotEqual(str(ctx.exception), "imp_err_" + code)  # có chuỗi i18n thật
        return ctx.exception

    # --- giải mã ---
    def test_decode_sap_vector(self):
        self.assertEqual(sky_importer.decode_encrypted_notes(SAP_ENCRYPTED), [{"time": 0, "key": "1Key0"}])

    def test_encrypted_sheet_flag(self):
        notes = [{"time": 0, "key": "1Key0"}, {"time": 500, "key": "1Key14"}]
        summary, events = self.run_import(
            [{"name": "Enc", "bpm": 90, "isEncrypted": True, "songNotes": encrypt(notes, "]junk")}])
        self.assertTrue(summary["encrypted"])
        self.assertEqual(summary["notes"], 2)
        self.assertEqual([e["key"] for e in events], [DEFAULT_KEY_LAYOUT[0], DEFAULT_KEY_LAYOUT[14]])
        self.assertEqual(events[1]["time"], 0.5)

    def test_encrypted_detected_without_flag(self):
        # Không có isEncrypted nhưng songNotes là mảng số → vẫn giải mã
        summary, events = self.run_import({"name": "x", "songNotes": SAP_ENCRYPTED})
        self.assertTrue(summary["encrypted"])
        self.assertEqual(len(events), 1)

    def test_encrypted_utf16_file(self):
        sheet = [{"name": "x", "isEncrypted": True, "songNotes": SAP_ENCRYPTED}]
        summary, _ = self.run_import("﻿" + json.dumps(sheet), encoding="utf-16-le")
        self.assertEqual(summary["notes"], 1)

    def test_decrypt_failed(self):
        self.assert_error([{"isEncrypted": True, "songNotes": [1, 2, 3]}], "decrypt_failed")
        self.assert_error([{"isEncrypted": True, "songNotes": [-500]}], "decrypt_failed")  # chr âm
        self.assert_error([{"isEncrypted": True, "songNotes": ["a", "b"]}], "decrypt_failed")

    # --- sheet thường + báo lỗi ---
    def test_plain_sheet_and_skipped_keys(self):
        summary, events = self.run_import([{"songNotes": [
            {"time": 0, "key": "Key3"}, {"time": "250", "key": "2Key4"},
            {"time": 300, "key": "1Key20"}, {"time": 400, "key": "Drum"}]}])
        self.assertFalse(summary["encrypted"])
        self.assertEqual(summary["notes"], 2)
        self.assertEqual(summary["skipped"], 2)
        self.assertEqual(events[1], {"time": 0.25, "duration": 0.1, "key": DEFAULT_KEY_LAYOUT[4]})

    def test_broken_json_reports_position(self):
        err = self.assert_error('[{"name": "x", "songNotes": [{"time": 0 "key": "1Key0"}]}]', "bad_json")
        self.assertIn("dòng 1", str(err))

    def test_structure_errors(self):
        self.assert_error([], "empty_array")
        self.assert_error([42], "no_song")
        self.assert_error({"name": "x"}, "no_song_notes")
        self.assert_error({"songNotes": "abc"}, "bad_song_notes")
        self.assert_error({"songNotes": [{"time": 0, "key": "1Key0"}, "oops"]}, "bad_note")
        err = self.assert_error({"songNotes": [{"time": -5, "key": "1Key0"}]}, "bad_note_time")
        self.assertIn("thứ 1", str(err))
        self.assert_error({"songNotes": []}, "no_notes")
        self.assert_error({"songNotes": [{"time": 0, "key": "Key99"}]}, "all_keys_bad")

    def test_english_message(self):
        i18n.set_language("en")
        err = self.assert_error({"name": "x"}, "no_song_notes")
        self.assertIn("songNotes", str(err))
        self.assertNotIn("không", str(err))

    def test_text_sheet_with_chord_bracket_still_works(self):
        summary, events = self.run_import("[A1C5] . B3", name="s.txt")
        self.assertEqual(summary["format"], "ký hiệu chữ")
        self.assertEqual(len(events), 3)


if __name__ == "__main__":
    unittest.main()

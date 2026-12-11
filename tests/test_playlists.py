"""
Test yêu thích + playlist (playlists.py): lưu / đọc lại, thứ tự, đổi tên / xoá bài, file hỏng.

Chạy: python -m unittest tests.test_playlists -v
"""

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from playlists import Collections, song_key  # noqa: E402


def songs(*names):
    return [{"path": f"C:/sheets/{n}.json", "title": n} for n in names]


class CollectionsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "playlists.json"

    def tearDown(self):
        self.tmp.cleanup()

    def reopen(self) -> Collections:
        return Collections(self.path)

    def test_favorites_persist_newest_first(self):
        c = Collections(self.path)
        self.assertTrue(c.toggle_favorite("C:/sheets/A.json"))
        c.set_favorite("D:/khac/B.json", True)  # khoá theo tên file, không theo thư mục
        c2 = self.reopen()
        self.assertEqual(c2.favorites, ["B.json", "A.json"])
        self.assertTrue(c2.is_favorite("A.json"))
        self.assertFalse(c2.toggle_favorite("A.json"))
        self.assertEqual(self.reopen().favorites, ["B.json"])

    def test_playlist_order_and_moves(self):
        c = Collections(self.path)
        p = c.create("  Nhạc   buồn  ")
        self.assertEqual(p["name"], "Nhạc buồn")
        for n in ("A", "B", "C"):
            self.assertTrue(c.add(p["id"], f"x/{n}.json"))
        self.assertFalse(c.add(p["id"], "y/B.json"))  # đã có
        self.assertTrue(c.move(p["id"], "C.json", -2))
        self.assertFalse(c.move(p["id"], "C.json", -1))  # đã ở đầu
        view = self.reopen().view_order(p["id"], songs("A", "B", "C", "D"))
        self.assertEqual([s["title"] for s in view], ["C", "A", "B"])
        self.assertEqual(c.playlists_with("B.json"), [p["id"]])
        self.assertTrue(c.remove(p["id"], "A.json"))
        self.assertEqual(self.reopen().get(p["id"])["songs"], ["C.json", "B.json"])

    def test_view_skips_missing_files(self):
        c = Collections(self.path)
        c.set_favorite("Gone.json", True)
        c.set_favorite("A.json", True)
        self.assertEqual([s["title"] for s in c.view_order("favorites", songs("A", "B"))], ["A"])
        self.assertEqual(len(c.view_order("all", songs("A", "B"))), 2)
        self.assertEqual(c.view_order("p_khong_co", songs("A")), [])
        self.assertIn("Gone.json", self.reopen().favorites)  # thiếu file tạm thời không làm mất

    def test_rename_and_forget_song(self):
        c = Collections(self.path)
        p = c.create("List", ["A.json", "B.json"])
        c.set_favorite("A.json", True)
        c.rename_song("A.json", "A2.json")
        self.assertEqual(c.get(p["id"])["songs"], ["A2.json", "B.json"])
        self.assertEqual(c.favorites, ["A2.json"])
        c.rename_song("A2.json", "B.json")  # đổi thành tên đã có → gộp, không trùng
        self.assertEqual(c.get(p["id"])["songs"], ["B.json"])
        c.forget_song("B.json")
        c2 = self.reopen()
        self.assertEqual(c2.get(p["id"])["songs"], [])
        self.assertEqual(c2.favorites, [])

    def test_rename_delete_and_validation(self):
        c = Collections(self.path)
        p = c.create("Một")
        with self.assertRaises(ValueError):
            c.create("   ")
        with self.assertRaises(ValueError):
            c.rename(p["id"], "")
        c.rename(p["id"], "Hai")
        self.assertEqual(self.reopen().get(p["id"])["name"], "Hai")
        c.delete(p["id"])
        self.assertIsNone(self.reopen().get(p["id"]))

    def test_corrupt_file_is_ignored(self):
        self.path.write_text("{hỏng", encoding="utf-8")
        c = Collections(self.path)
        self.assertEqual((c.favorites, c.playlists), ([], []))
        self.path.write_text(json.dumps({
            "favorites": ["A.json", 3, "A.json", ""],
            "playlists": [{"id": "p1", "name": "ok", "songs": ["A.json", None]}, {"id": "p1", "name": "trùng"},
                          {"id": "", "name": "không id"}, "rác"],
        }), encoding="utf-8")
        c = Collections(self.path)
        self.assertEqual(c.favorites, ["A.json"])
        self.assertEqual([(p["id"], p["songs"]) for p in c.playlists], [("p1", ["A.json"])])

    def test_song_key(self):
        self.assertEqual(song_key("C:\\Users\\x\\sheets\\Bài 1.json"), "Bài 1.json")


if __name__ == "__main__":
    unittest.main()

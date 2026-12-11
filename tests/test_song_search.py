"""
Test tìm bài trong Thư viện (song_search).

Chạy: python -m unittest tests.test_song_search -v
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import song_search  # noqa: E402

TITLES = [
    "bad_apple", "Bèo dạt mây trôi", "CanCan 天國與地獄序曲", "Cupid_-_FIFTY_FIFTY",
    "Doraemon_-ukm", "Fairy Tale", "Fairy_Tail_Main_Theme", "Happy Birthday MIDI",
    "Happy_Birthday_To_You__Tomoe_The_Bard", "I_Love_You_3000", "khi em lớn", "Khó vẽ nụ cười",
    "Lily_-_Alan_Walker", "Moonlight_Densetsu_Sailor_Moon", "Moonlight_Sonata_byStarkf",
    "Một Bước Yêu, Vạn Dặm Đau", "Naruto_-_Hokages_Funeral_by_Marcus_Bicca", "Noi_gio_len",
    "Nổi gió lên", "nơi này có anh", "phi điểu và ve sầu",
]


def search(query):
    return song_search.filter_rank(query, TITLES, lambda s: (s,))


class SongSearchTest(unittest.TestCase):
    def test_empty_query_keeps_all(self):
        self.assertEqual(search("  "), TITLES)

    def test_accents_and_case(self):
        self.assertEqual(search("beo dat")[0], "Bèo dạt mây trôi")
        self.assertEqual(search("MOT BUOC YEU")[0], "Một Bước Yêu, Vạn Dặm Đau")
        self.assertIn("Một Bước Yêu, Vạn Dặm Đau", search("dam dau"))  # Đ → d

    def test_separators_and_spaces(self):
        self.assertEqual(search("fifty fifty")[0], "Cupid_-_FIFTY_FIFTY")
        self.assertEqual(set(search("noi gio")[:2]), {"Noi_gio_len", "Nổi gió lên"})
        self.assertIn("Noi_gio_len", search("noigio"))

    def test_word_order(self):
        self.assertEqual(search("walker lily")[0], "Lily_-_Alan_Walker")

    def test_initials(self):
        self.assertEqual(search("bdmt")[0], "Bèo dạt mây trôi")

    def test_typos(self):
        self.assertIn("Moonlight_Sonata_byStarkf", search("moonlite sonata"))
        self.assertEqual(search("narutto")[0], "Naruto_-_Hokages_Funeral_by_Marcus_Bicca")
        self.assertIn("Happy Birthday MIDI", search("hapy birthday"))

    def test_ranking_prefers_closer_match(self):
        res = search("fairy tale")
        self.assertEqual(res[0], "Fairy Tale")
        self.assertIn("Fairy_Tail_Main_Theme", res)

    def test_cjk(self):
        self.assertEqual(search("天國")[0], "CanCan 天國與地獄序曲")

    def test_no_false_positive(self):
        self.assertEqual(search("xyzzy"), [])
        self.assertNotIn("bad_apple", search("moon"))

    def test_secondary_key_scores_lower(self):
        items = [("A song", "moonlight"), ("Moonlight", "")]
        res = song_search.filter_rank("moonlight", items, lambda s: s)
        self.assertEqual(res, [("Moonlight", ""), ("A song", "moonlight")])


if __name__ == "__main__":
    unittest.main()

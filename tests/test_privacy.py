"""
Test Chính sách quyền riêng tư: PRIVACY.md có đủ 2 bản (vi, en), 2 bản cùng số mục, app đọc đúng bản.

Chạy: python -m unittest tests.test_privacy -v
"""

import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import privacy_dialog  # noqa: E402

RAW = (ROOT / "PRIVACY.md").read_text(encoding="utf-8")


class PrivacyPolicyTest(unittest.TestCase):
    def test_both_languages_present(self):
        for lang in ("vi", "en"):
            self.assertIn(f"<!-- LANG:{lang} -->", RAW)
            self.assertIn(f"<!-- /LANG:{lang} -->", RAW)

    def test_sections_match_between_languages(self):
        vi = privacy_dialog.extract_section(RAW, "vi")
        en = privacy_dialog.extract_section(RAW, "en")
        heads = [re.findall(r"^### (\d+)\.", part, re.M) for part in (vi, en)]
        self.assertEqual(heads[0], heads[1])
        self.assertGreaterEqual(len(heads[0]), 8)

    def test_load_policy_picks_language_and_strips_markdown(self):
        vi = privacy_dialog.load_policy("vi")
        en = privacy_dialog.load_policy("en")
        self.assertIn("Dữ liệu chỉ nằm trên máy bạn", vi)
        self.assertNotIn("Data that stays on your computer", vi)
        self.assertIn("Data that stays on your computer", en)
        for text in (vi, en):
            self.assertNotIn("**", text)
            self.assertNotIn("<!--", text)
            self.assertNotIn("###", text)
            self.assertIn("• ", text)

    def test_mentions_every_server_field(self):
        """Mỗi dữ liệu máy chủ lưu (server/license_db.py) phải được nhắc trong chính sách."""
        en = privacy_dialog.load_policy("en").lower()
        for word in ("username", "password", "device id", "unlock codes", "sessions", "notes",
                     "payment screenshot", "payment order", "transfers", "sepay", "ip address", "cloudflare",
                     # thư viện cộng đồng (server/community.py)
                     "uploaded sheets", "likes", "reports", "comments", "ratings", "download count",
                     "song requests", "request votes", "creator page",
                     # chợ sheet (server/market.py)
                     "creator profile", "payout account", "marketplace orders", "sheet vault",
                     # báo lỗi (server/bug_reports.py)
                     "bug report content", "windows version",
                     "localstorage"):
            self.assertIn(word, en)

    def test_bug_report_retention_matches_server(self):
        sys.path.insert(0, str(ROOT / "server"))
        import bug_reports
        vi, en = privacy_dialog.load_policy("vi"), privacy_dialog.load_policy("en")
        for days in (bug_reports.KEEP_DONE_DAYS, bug_reports.KEEP_DAYS):
            self.assertIn(f"{days} ngày", vi)
            self.assertIn(f"{days} days", en)

    def test_missing_file_returns_empty(self):
        orig = privacy_dialog.POLICY_FILE
        privacy_dialog.POLICY_FILE = "NOPE_PRIVACY.md"
        try:
            self.assertEqual(privacy_dialog.load_policy("vi"), "")
        finally:
            privacy_dialog.POLICY_FILE = orig

    def test_bundled_in_build(self):
        build = (ROOT / "build.bat").read_text(encoding="utf-8")
        self.assertIn("--include-data-files=PRIVACY.md=PRIVACY.md", build)

    def test_installer_shows_policy(self):
        """Trình cài hiện đúng bản theo ngôn ngữ; RTF đủ chữ như PRIVACY.md."""
        sys.path.insert(0, str(ROOT / "installer"))
        import build_privacy_rtf as rtf
        iss = (ROOT / "installer" / "SkyAutoPlayer.iss").read_text(encoding="utf-8")
        self.assertIn("build_privacy_rtf.py", (ROOT / "installer" / "build_installer.bat").read_text(encoding="utf-8"))
        for lang in ("vi", "en"):
            self.assertRegex(iss, rf'Name: "{lang}";.*InfoBeforeFile: "\.\.\\dist\\privacy-{lang}\.rtf"')
            text = rtf.to_rtf(RAW, lang)
            self.assertTrue(text.isascii())
            self.assertEqual(text.count("{"), text.count("}"))
            plain = re.sub(r"\\u(-?\d+)\?", lambda m: chr(int(m[1]) % 65536), text)
            plain = " ".join(re.sub(r"\\[a-z]+-?\d* ?|[{}]", "", plain).replace("\\\\", "\\").split())
            policy = privacy_dialog.load_policy(lang).replace("• ", "")
            for line in policy.splitlines()[1:]:    # dòng đầu là tên ngôn ngữ
                self.assertTrue(" ".join(line.split()) in plain, f"{lang}: thiếu «{line}»")
        with self.assertRaises(ValueError):
            rtf.to_rtf("không có dấu LANG", "vi")


if __name__ == "__main__":
    unittest.main()

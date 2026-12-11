"""
Test chuyển trang PDF thành ảnh cho OMR (score_importer._pdf_pages_to_images), đặc biệt trường hợp
bản .exe: app không có PyMuPDF → phải chạy bằng Python của .venv-omr.

Cần PyMuPDF trong Python chạy test (để tạo PDF mẫu và đóng vai Python của .venv-omr).
Chạy: python -m unittest tests.test_score_pdf -v
"""

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import score_importer  # noqa: E402

fitz = score_importer._import_pymupdf()


def _make_pdf(path: Path, pages: int) -> None:
    with fitz.open() as doc:
        for i in range(pages):
            doc.new_page(width=200, height=200).insert_text((20, 100), f"Trang {i + 1}")
        doc.save(str(path))


@unittest.skipIf(fitz is None, "cần PyMuPDF (pip install pymupdf)")
class PdfPagesTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.pdf = self.dir / "bai nhac.pdf"  # có khoảng trắng: kiểm tra truyền tham số cho tiến trình con
        _make_pdf(self.pdf, 3)
        self.out = self.dir / "out"
        self.out.mkdir()

    def _check_pages(self, images):
        self.assertEqual([p.name for p in images], ["page_001.png", "page_002.png", "page_003.png"])
        for p in images:
            self.assertTrue(p.read_bytes().startswith(b"\x89PNG"))

    def test_in_process(self):
        self._check_pages(score_importer._pdf_pages_to_images(self.pdf, self.out))

    def test_packaged_uses_omr_python(self):
        """Bản .exe: không import được PyMuPDF → chạy bằng Python của công cụ OMR (ở đây: sys.executable)."""
        with mock.patch.object(score_importer, "_import_pymupdf", return_value=None), \
                mock.patch.object(score_importer, "omr_python", return_value=sys.executable), \
                mock.patch.object(score_importer, "_run", wraps=score_importer._run) as run:
            images = score_importer._pdf_pages_to_images(self.pdf, self.out)
        self._check_pages(images)
        self.assertEqual(run.call_args.args[0][:3], [sys.executable, "-I", "-c"])

    def test_no_pymupdf_anywhere(self):
        with mock.patch.object(score_importer, "_import_pymupdf", return_value=None), \
                mock.patch.object(score_importer, "omr_python", return_value=None):
            with self.assertRaises(score_importer.OmrUnavailable):
                score_importer._pdf_pages_to_images(self.pdf, self.out)

    def test_omr_python_without_pymupdf(self):
        """Python OMR thiếu thư viện đọc PDF → báo OmrUnavailable (hướng dẫn chạy lại setup_omr.bat)."""
        err = RuntimeError("OMR lỗi (mã 1):\nModuleNotFoundError: No module named 'pypdfium2'")
        with mock.patch.object(score_importer, "_import_pymupdf", return_value=None), \
                mock.patch.object(score_importer, "omr_python", return_value=sys.executable), \
                mock.patch.object(score_importer, "_run", side_effect=err):
            with self.assertRaises(score_importer.OmrUnavailable):
                score_importer._pdf_pages_to_images(self.pdf, self.out)

    def test_recognize_pdf_packaged(self):
        """recognize() với PDF ở bản .exe: render qua Python OMR rồi gọi oemer cho từng trang."""
        def fake_oemer(image, out_dir, on_retry=None):
            xml = out_dir / (image.stem + ".musicxml")
            xml.write_text("<score-partwise/>", encoding="utf-8")
            return xml

        with mock.patch.object(score_importer.app_config, "IS_PACKAGED", True), \
                mock.patch.object(score_importer, "_import_pymupdf", return_value=None), \
                mock.patch.object(score_importer, "find_audiveris", return_value=None), \
                mock.patch.object(score_importer, "find_homr_python", return_value=None), \
                mock.patch.object(score_importer, "find_oemer_python", return_value=sys.executable), \
                mock.patch.object(score_importer, "_run_oemer", side_effect=fake_oemer):
            results = score_importer.recognize(self.pdf, cache_dir=self.dir / "cache")
        self.assertEqual([p.name for p in results],
                         ["page_001.musicxml", "page_002.musicxml", "page_003.musicxml"])


class OmrSetupTest(unittest.TestCase):
    """Dò .venv-omr cạnh app và mở setup_omr.bat (nút «Cài công cụ đọc PDF»)."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        for p in (mock.patch.object(score_importer.app_config, "BASE_DIR", self.base),
                  mock.patch.object(score_importer.app_config, "IS_PACKAGED", True),
                  mock.patch.dict(score_importer.os.environ, {"SKY_OMR_PYTHON": ""})):
            p.start()
            self.addCleanup(p.stop)
        self.python = self.base / ".venv-omr" / "Scripts" / "python.exe"

    def test_half_installed_venv_is_ignored(self):
        """Mới tạo venv, chưa cài xong oemer → chưa coi là dùng được (tránh báo 'đã cài' quá sớm)."""
        self.assertIsNone(score_importer.find_oemer_python())
        self.python.parent.mkdir(parents=True)
        self.python.write_bytes(b"")
        self.assertIsNone(score_importer.find_oemer_python())
        pkg = self.base / ".venv-omr" / "Lib" / "site-packages" / "oemer"
        pkg.mkdir(parents=True)
        (pkg / "__init__.py").write_text("")
        self.assertEqual(score_importer.find_oemer_python(), str(self.python))

    def test_homr_venv_preferred(self):
        """.venv-omr có homr → dùng homr; chỉ có oemer (gói cũ) → oemer_only() để gợi ý cài lại."""
        self.python.parent.mkdir(parents=True)
        self.python.write_bytes(b"")
        site = self.base / ".venv-omr" / "Lib" / "site-packages"
        (site / "oemer").mkdir(parents=True)
        (site / "oemer" / "__init__.py").write_text("")
        with mock.patch.object(score_importer, "find_audiveris", return_value=None):
            self.assertEqual(score_importer.available_engines(), ["oemer"])
            self.assertTrue(score_importer.oemer_only())
            (site / "homr").mkdir()
            (site / "homr" / "__init__.py").write_text("")
            self.assertEqual(score_importer.find_homr_python(), str(self.python))
            self.assertEqual(score_importer.available_engines(), ["homr", "oemer"])
            self.assertFalse(score_importer.oemer_only())

    def test_launch_setup(self):
        with mock.patch.object(score_importer.os, "startfile", create=True) as start:
            self.assertFalse(score_importer.launch_omr_setup())
            start.assert_not_called()
            (self.base / "setup_omr.bat").write_text("@echo off")
            self.assertTrue(score_importer.launch_omr_setup())
            start.assert_called_once_with(str(self.base / "setup_omr.bat"))


if __name__ == "__main__":
    unittest.main()

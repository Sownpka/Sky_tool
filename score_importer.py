"""
score_importer.py
-----------------
Đọc bản nhạc (sheet piano) → sheet Sky, dùng chung thuật toán dịch giọng / nắn nốt của midi_converter.

Hỗ trợ:
  - MusicXML (.musicxml / .xml / .mxl) — xuất từ MuseScore, Finale, Sibelius, hoặc từ công cụ OMR
  - Ảnh (.png / .jpg ...) và PDF bản nhạc — nhận dạng bằng OMR (Optical Music Recognition):
      * homr (mặc định: gói omr-runtime tải về, hoặc .venv-omr theo requirements-omr.txt) — mỗi trang ảnh
        1 lần nhận dạng, ~20 giây/trang CPU, đọc đúng trường độ / dấu nối hơn hẳn oemer
      * Audiveris (nếu đã cài; đọc thẳng PDF nhiều trang — chưa test thật)
      * oemer (gói OMR cũ 1.x) — chỉ dùng khi không có homr; đọc sai trường độ nhiều, ~6 phút/trang
    Kết quả nhận dạng được cache theo nội dung file trong omr_cache/ nên convert lại (đổi root,
    track, tốc độ...) không phải nhận dạng lại.

OMR không hoàn hảo: nốt có thể sai/thiếu, nhất là với ảnh chụp mờ hoặc nghiêng — nên mở trang
"Sửa nốt" để nghe và sửa lại sau khi convert. Dấu nhắc lại (repeat) không được mở rộng.

Cách dùng:
    python main.py score ban_nhac.pdf
    python main.py score ban_nhac.png --bpm 90 --melody-only
    python main.py score ban_nhac.musicxml --track 0
"""

import argparse
import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import zipfile
from fractions import Fraction
from pathlib import Path
from typing import Callable
from xml.etree import ElementTree as ET

import app_config
import midi_converter
import omr_pack
from midi_converter import AUTO_ROOT

MUSICXML_EXTS = {".musicxml", ".xml", ".mxl"}
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff", ".webp"}
PDF_EXTS = {".pdf"}
SCORE_EXTS = MUSICXML_EXTS | IMAGE_EXTS | PDF_EXTS

DEFAULT_BPM = 100.0        # bản nhạc không ghi tempo (OMR thường không đọc được tempo)
PDF_RENDER_DPI = 220       # độ phân giải khi chuyển trang PDF thành ảnh cho oemer
OMR_TIMEOUT = 15 * 60      # giây / lần chạy công cụ OMR
OMR_CACHE_DIR = app_config.BASE_DIR / "omr_cache"

STEP_SEMITONES = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}

# Callback báo tiến độ cho GUI: (khoá chuỗi i18n, tham số)
Progress = Callable[[str, dict], None]


class OmrUnavailable(RuntimeError):
    """Không có công cụ OMR nào để đọc ảnh / PDF."""


def is_score_file(path: str | Path) -> bool:
    return Path(path).suffix.lower() in SCORE_EXTS


def needs_omr(path: str | Path) -> bool:
    return Path(path).suffix.lower() in IMAGE_EXTS | PDF_EXTS


# -----------------------------------------------------------------------------
# MusicXML
# -----------------------------------------------------------------------------

def read_musicxml_bytes(path: str | Path) -> bytes:
    """Nội dung XML của file .musicxml/.xml, hoặc file nhạc chính bên trong .mxl (zip)."""
    path = Path(path)
    if not zipfile.is_zipfile(path):
        return path.read_bytes()
    with zipfile.ZipFile(path) as zf:
        return _musicxml_in_zip(zf)


def musicxml_from_bytes(data: bytes) -> bytes:
    """Như read_musicxml_bytes, cho nội dung file đã đọc (.mxl = zip, còn lại là XML) — máy chủ convert trên web."""
    import io
    buf = io.BytesIO(data)
    if not zipfile.is_zipfile(buf):
        return data
    with zipfile.ZipFile(buf) as zf:
        return _musicxml_in_zip(zf)


MAX_MXL_MEMBER = 50 * 1024 * 1024   # file XML trong .mxl sau giải nén (chặn zip bomb)


def _musicxml_in_zip(zf: zipfile.ZipFile) -> bytes:
    def read(name: str) -> bytes:
        if zf.getinfo(name).file_size > MAX_MXL_MEMBER:
            raise ValueError("File .mxl quá lớn.")
        return zf.read(name)

    names = zf.namelist()
    if "META-INF/container.xml" in names:
        root = ET.fromstring(read("META-INF/container.xml"))
        for el in root.iter():
            if el.tag.split("}")[-1] == "rootfile" and el.get("full-path") in names:
                return read(el.get("full-path"))
    for name in names:
        if name.lower().endswith((".xml", ".musicxml")) and not name.startswith("META-INF"):
            return read(name)
    raise ValueError("File .mxl không chứa bản nhạc MusicXML.")


def _strip_ns(root: ET.Element):
    for el in root.iter():
        if isinstance(el.tag, str) and "}" in el.tag:
            el.tag = el.tag.split("}", 1)[1]


def _tempo_of(el: ET.Element) -> float | None:
    """Tempo (BPM nốt đen) từ <sound tempo> hoặc <metronome>."""
    sound = el if el.tag == "sound" else el.find("sound")
    if sound is not None and sound.get("tempo"):
        try:
            return float(sound.get("tempo"))
        except ValueError:
            pass
    metro = el.find("direction-type/metronome")
    if metro is not None:
        unit = (metro.findtext("beat-unit") or "quarter").strip()
        per_minute = metro.findtext("per-minute")
        factor = {"whole": 4, "half": 2, "quarter": 1, "eighth": 0.5, "16th": 0.25}.get(unit, 1)
        if metro.find("beat-unit-dot") is not None:
            factor *= 1.5
        try:
            return float(per_minute) * factor
        except (TypeError, ValueError):
            pass
    return None


class Score:
    """Bản nhạc đã đọc: nốt theo phách (nốt đen) + bảng tempo + tên các bè."""

    def __init__(self):
        # (bắt đầu, độ dài) tính bằng phách nốt đen, cao độ MIDI, track = (part, staff)
        self.notes: list[tuple[Fraction, Fraction, int, tuple[int, int]]] = []
        self.tempos: list[tuple[Fraction, float]] = []
        self.part_names: list[str] = []
        self.length = Fraction(0)  # độ dài bài (phách)

    def tracks(self) -> list[tuple[int, int]]:
        return sorted({n[3] for n in self.notes})

    def seconds(self, default_bpm: float = DEFAULT_BPM):
        """Hàm quy đổi phách → giây theo bảng tempo (không có tempo thì dùng default_bpm)."""
        changes = sorted(self.tempos) or [(Fraction(0), default_bpm)]
        if changes[0][0] > 0:
            changes.insert(0, (Fraction(0), changes[0][1]))
        segments = []  # (phách bắt đầu, giây bắt đầu, bpm)
        sec = 0.0
        for i, (beat, bpm) in enumerate(changes):
            if i:
                prev_beat, prev_sec, prev_bpm = segments[-1]
                sec = prev_sec + float(beat - prev_beat) * 60.0 / prev_bpm
            segments.append((beat, sec, max(bpm, 1.0)))

        def to_sec(beat: Fraction) -> float:
            seg = segments[0]
            for s in segments:
                if s[0] <= beat:
                    seg = s
                else:
                    break
            return seg[1] + float(beat - seg[0]) * 60.0 / seg[2]
        return to_sec


def parse_musicxml(data: bytes) -> Score:
    """Đọc MusicXML dạng score-partwise: nốt, hợp âm, nốt nối (tie), backup/forward, tempo."""
    root = ET.fromstring(data)
    _strip_ns(root)
    if root.tag == "score-timewise":
        raise ValueError("Chưa hỗ trợ MusicXML dạng score-timewise — hãy xuất lại dạng partwise.")
    if root.tag != "score-partwise":
        raise ValueError("File không phải bản nhạc MusicXML.")

    score = Score()
    names = {sp.get("id"): (sp.findtext("part-name") or "").strip() for sp in root.iter("score-part")}

    for part_idx, part in enumerate(root.findall("part")):
        score.part_names.append(names.get(part.get("id"), "") or f"Part {part_idx + 1}")
        divisions = Fraction(1)
        measure_start = Fraction(0)
        tied: dict[int, list] = {}  # cao độ → nốt đang nối (tie) chờ cộng độ dài
        for m_idx, measure in enumerate(part.findall("measure")):
            pos = measure_start
            measure_end = measure_start
            rest_end = measure_start  # điểm cuối dấu lặng cả ô của ô đầu (xem dưới)
            last_start = pos
            for el in measure:
                tag = el.tag
                if tag == "attributes":
                    div = el.findtext("divisions")
                    if div:
                        divisions = Fraction(div.strip())
                elif tag in ("direction", "sound"):
                    bpm = _tempo_of(el)
                    if bpm:
                        score.tempos.append((pos, bpm))
                elif tag == "backup":
                    pos -= Fraction(el.findtext("duration") or "0") / divisions
                    pos = max(pos, measure_start)
                elif tag == "forward":
                    pos += Fraction(el.findtext("duration") or "0") / divisions
                elif tag == "note":
                    if el.find("grace") is not None or el.find("cue") is not None:
                        continue  # nốt hoa mỹ / nốt nhắc không chiếm thời gian
                    dur = Fraction(el.findtext("duration") or "0") / divisions
                    is_chord = el.find("chord") is not None
                    start = last_start if is_chord else pos
                    pitch = el.find("pitch")
                    if pitch is not None and el.find("rest") is None:
                        try:
                            step = STEP_SEMITONES[(pitch.findtext("step") or "C").strip().upper()]
                            alter = round(float(pitch.findtext("alter") or 0))
                            midi = (int(pitch.findtext("octave") or 4) + 1) * 12 + step + alter
                        except (KeyError, ValueError):
                            midi = None
                        if midi is not None and 0 <= midi <= 127:
                            staff = int((el.findtext("staff") or "1").strip() or 1)
                            ties = {t.get("type") for t in el.findall("tie")}
                            ties |= {t.get("type") for t in el.findall("notations/tied")}
                            held = tied.get(midi)
                            if "stop" in ties and held is not None:
                                held[1] = start + dur - held[0]  # nốt nối: kéo dài nốt trước
                                if "start" not in ties:
                                    tied.pop(midi, None)
                            else:
                                note = [start, dur, midi, (part_idx, staff)]
                                score.notes.append(note)
                                if "start" in ties:
                                    tied[midi] = note
                    if not is_chord:
                        last_start = start
                        pos = start + dur
                    rest = el.find("rest")
                    if m_idx == 0 and rest is not None and (rest.get("measure") == "yes"
                                                            or (el.findtext("type") or "").strip() == "whole"):
                        # Ô lấy đà (thiếu phách) ở đầu bài: OMR (homr) ghi dấu lặng cả ô của tay kia thành
                        # dấu lặng tròn 4 phách → ô dài gấp đôi, cả bài trễ nhịp. Chỉ tính khi ô không có gì khác.
                        rest_end = max(rest_end, start + dur)
                        continue
                    measure_end = max(measure_end, start + dur, pos)
            if measure_end == measure_start:
                measure_end = rest_end
            # Ô nhịp kế tiếp bắt đầu ở điểm xa nhất của ô này (chịu được backup sai từ OMR)
            measure_start = measure_end
        score.length = max(score.length, measure_start)

    score.notes = [tuple(n) for n in score.notes]
    return score


def score_tracks(score: Score) -> list[dict]:
    """Danh sách bè (part + khoá) có nốt: [{"index", "name", "notes"}] — dùng cho GUI/CLI."""
    result = []
    for i, (part, staff) in enumerate(score.tracks()):
        staves = {s for p, s in score.tracks() if p == part}
        name = score.part_names[part] if part < len(score.part_names) else f"Part {part + 1}"
        if len(staves) > 1:
            name = f"{name} – staff {staff}"
        count = sum(1 for n in score.notes if n[3] == (part, staff))
        result.append({"index": i, "name": name, "notes": count})
    return result


def score_to_notes(scores: list[Score], track_index: int | None = None,
                   default_bpm: float = DEFAULT_BPM) -> list[tuple[float, float, int]]:
    """Nhiều trang bản nhạc nối tiếp nhau → [(start_sec, duration_sec, midi)]."""
    notes = []
    offset = 0.0
    for score in scores:
        to_sec = score.seconds(default_bpm)
        tracks = score.tracks()
        wanted = None
        if track_index is not None:
            if not 0 <= track_index < len(tracks):
                raise ValueError("Sai số thứ tự bè (track).")
            wanted = tracks[track_index]
        for start, dur, midi, track in score.notes:
            if wanted is not None and track != wanted:
                continue
            s = to_sec(start)
            e = to_sec(start + dur)
            notes.append((round(offset + s, 4), max(e - s, midi_converter.MIN_NOTE_DURATION), midi))
        offset += to_sec(score.length)
    return notes


# -----------------------------------------------------------------------------
# OMR: ảnh / PDF → MusicXML
# -----------------------------------------------------------------------------

def find_audiveris() -> str | None:
    """Đường dẫn chương trình Audiveris nếu đã cài (biến môi trường AUDIVERIS để chỉ định tay)."""
    candidates = [os.environ.get("AUDIVERIS", "")]
    candidates += [shutil.which(n) or "" for n in ("Audiveris", "audiveris", "Audiveris.bat")]
    for base in (os.environ.get("ProgramFiles", r"C:\Program Files"),
                 os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
                 os.environ.get("LOCALAPPDATA", "")):
        if base:
            candidates += [os.path.join(base, "Audiveris", "Audiveris.exe"),
                           os.path.join(base, "Audiveris", "bin", "Audiveris.bat")]
    return next((c for c in candidates if c and os.path.isfile(c)), None)


def _has_module(sites: list[Path], module: str) -> bool:
    return any((s / module / "__init__.py").is_file() for s in sites)


def find_omr_python(module: str) -> str | None:
    """
    Python có cài công cụ OMR `module` ("homr" hoặc "oemer"), theo thứ tự:
      1. biến môi trường SKY_OMR_PYTHON (chỉ khi chạy source — bản .exe bỏ qua, xem app_config.dev_override)
      2. gói dựng sẵn omr-runtime/ cạnh app (omr_pack.py — bản .exe tải từ máy chủ, không cần cài Python)
      3. môi trường ảo .venv-omr cạnh app (setup_omr.bat — cần Python 3.11–3.13 trên máy)
      4. chính Python đang chạy app, nếu đã pip install công cụ đó (chỉ khi chạy từ source)
    """
    custom = app_config.dev_override("SKY_OMR_PYTHON", "")
    if custom and os.path.isfile(custom):
        root = Path(custom).parent
        sites = [d / "Lib" / "site-packages" for d in (root, root.parent) if (d / "Lib" / "site-packages").is_dir()]
        if not sites or _has_module(sites, module):  # không đoán được thư mục thư viện → tin biến môi trường
            return custom
    pack = omr_pack.installed_python()
    if pack is not None and _has_module([pack.parent / "Lib" / "site-packages"], module):
        return str(pack)
    # .venv-omr chỉ tính khi đã có gói công cụ: setup_omr.bat cài nó SAU CÙNG, nên lúc đang cài dở
    # (mới có python.exe) app chưa nhận nhầm là dùng được
    venv = app_config.BASE_DIR / ".venv-omr"
    for python, site in ((venv / "Scripts" / "python.exe", venv / "Lib" / "site-packages"),
                         (venv / "bin" / "python", None)):
        if python.is_file():
            sites = [site] if site else list((venv / "lib").glob("python3*/site-packages"))
            if _has_module(sites, module):
                return str(python)
    if not app_config.IS_PACKAGED and importlib.util.find_spec(module) is not None:
        return sys.executable
    return None


def find_homr_python() -> str | None:
    return find_omr_python("homr")


def find_oemer_python() -> str | None:
    return find_omr_python("oemer")


def omr_python() -> str | None:
    """Python của công cụ OMR đang có (homr trước) — dùng cả để chuyển trang PDF thành ảnh."""
    return find_homr_python() or find_oemer_python()


def homr_available() -> bool:
    return find_homr_python() is not None


def oemer_available() -> bool:
    return find_oemer_python() is not None


def oemer_only() -> bool:
    """Chỉ có oemer (gói OMR cũ) — gợi ý cài lại gói mới có homr."""
    return oemer_available() and not homr_available() and not find_audiveris()


def omr_setup_script() -> Path | None:
    """setup_omr.bat cạnh app (trình cài đặt chép kèm), None nếu không có."""
    script = app_config.BASE_DIR / "setup_omr.bat"
    return script if script.is_file() else None


def launch_omr_setup() -> bool:
    """Mở setup_omr.bat trong cửa sổ console riêng (người dùng xem tiến độ, trả lời Y/N). False nếu không có file."""
    script = omr_setup_script()
    if script is None or not hasattr(os, "startfile"):
        return False
    os.startfile(str(script))  # .bat tự cd về thư mục của nó
    return True


ENGINE_NAMES = {"homr": "homr", "audiveris": "Audiveris", "oemer": "oemer"}


def available_engines() -> list[str]:
    """Công cụ OMR đang có, theo thứ tự ưu tiên: homr (đọc đúng nhịp nhất, ~20 giây/trang) → Audiveris → oemer."""
    engines = []
    if homr_available():
        engines.append("homr")
    if find_audiveris():
        engines.append("audiveris")
    if oemer_available():
        engines.append("oemer")
    return engines


def _file_hash(path: Path) -> str:
    h = hashlib.sha1()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()[:20]


def _run(cmd: list[str], cwd: Path | None = None) -> subprocess.CompletedProcess:
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)  # không bật cửa sổ console trên Windows
    proc = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, errors="replace",
                          timeout=OMR_TIMEOUT, creationflags=flags)
    if proc.returncode != 0:
        tail = (proc.stderr or proc.stdout or "").strip().splitlines()[-6:]
        raise RuntimeError("OMR lỗi (mã %d):\n%s" % (proc.returncode, "\n".join(tail)))
    return proc


# Bản .exe không nhúng PyMuPDF → chuyển trang PDF thành ảnh bằng Python của công cụ OMR: gói homr có
# sẵn pypdfium2 (phụ thuộc của homr), .venv-omr cũ của oemer có pymupdf. python -I -c <đoạn này> pdf thư_mục dpi
_PDF_RENDER_SCRIPT = r"""
import sys
from pathlib import Path
pdf, out_dir, dpi = sys.argv[1], Path(sys.argv[2]), int(sys.argv[3])
try:
    try:
        import pymupdf as fitz  # PyMuPDF >= 1.24 (ten moi)
    except ImportError:
        import fitz  # PyMuPDF ban cu
except ImportError:
    import pypdfium2 as pdfium
    doc = pdfium.PdfDocument(pdf)
    try:
        for i in range(len(doc)):
            doc[i].render(scale=dpi / 72).to_pil().save(str(out_dir / ("page_%03d.png" % (i + 1))))
    finally:
        doc.close()
else:
    with fitz.open(pdf) as doc:
        for i, page in enumerate(doc):
            page.get_pixmap(dpi=dpi).save(str(out_dir / ("page_%03d.png" % (i + 1))))
"""


def _import_pymupdf():
    """Module PyMuPDF trong chính app (chạy source), None nếu không có (bản .exe)."""
    try:
        import pymupdf as fitz  # PyMuPDF ≥ 1.24 (tên mới)
    except ImportError:
        try:
            import fitz  # PyMuPDF bản cũ
        except ImportError:
            return None
    return fitz


def _pdf_pages_to_images(pdf: Path, out_dir: Path) -> list[Path]:
    """
    Mỗi trang PDF → out_dir/page_NNN.png. Dùng PyMuPDF trong app nếu có (chạy source), không thì
    chạy bằng Python của công cụ OMR (omr-runtime / .venv-omr) — trường hợp bản .exe.
    """
    fitz = _import_pymupdf()
    if fitz is not None:
        with fitz.open(pdf) as doc:
            for i, page in enumerate(doc):
                page.get_pixmap(dpi=PDF_RENDER_DPI).save(str(out_dir / f"page_{i + 1:03d}.png"))
    else:
        python = omr_python()
        if not python:
            raise OmrUnavailable("Thiếu thư viện PyMuPDF để đọc PDF: pip install pymupdf")
        try:
            _run([python, "-I", "-c", _PDF_RENDER_SCRIPT, str(pdf), str(out_dir), str(PDF_RENDER_DPI)])
        except RuntimeError as exc:
            if "No module named" in str(exc):
                raise OmrUnavailable("Môi trường OMR thiếu thư viện đọc PDF — chạy lại setup_omr.bat.") from exc
            raise
    images = sorted(out_dir.glob("page_*.png"))
    if not images:
        raise ValueError("File PDF không có trang nào.")
    return images


def _run_homr(image: Path, out_dir: Path) -> Path:
    """
    Nhận dạng 1 ảnh bằng homr → out_dir/<tên ảnh>.musicxml. --no-title: bỏ đọc tiêu đề bằng OCR (app không
    dùng, đỡ tải thêm model). Model nhận dạng có sẵn trong gói; chạy source thì lần đầu homr tự tải từ GitHub.
    """
    _run([find_homr_python() or sys.executable, "-I", "-m", "homr.main", "--no-title", str(image)], cwd=out_dir)
    found = out_dir / (image.stem + ".musicxml")
    if not found.is_file():
        raise RuntimeError("homr không xuất được MusicXML cho " + image.name)
    return found


def _run_oemer(image: Path, out_dir: Path, on_retry: Callable[[], None] | None = None) -> Path:
    """
    Nhận dạng 1 ảnh bằng oemer. Lần chạy đầu oemer tự tải model (checkpoints) từ GitHub của dự án.
    Bước chỉnh nghiêng (deskew) của oemer đôi khi lỗi với ảnh vốn đã thẳng (scan / PDF) → thử lại
    1 lần với --without-deskew.
    """
    # -I: không đọc PYTHONPATH / thư viện riêng của người dùng (có thể xung đột với thư viện của oemer)
    cmd = [find_oemer_python() or sys.executable, "-I", "-m", "oemer.ete", str(image), "-o", str(out_dir)]
    try:
        _run(cmd)
    except RuntimeError:
        if on_retry is not None:
            on_retry()
        _run(cmd + ["--without-deskew"])
    found = sorted(out_dir.glob(image.stem + "*.musicxml")) or sorted(out_dir.glob("*.musicxml"))
    if not found:
        raise RuntimeError("oemer không xuất được MusicXML cho " + image.name)
    return found[-1]


def _run_audiveris(exe: str, source: Path, out_dir: Path) -> list[Path]:
    _run([exe, "-batch", "-export", "-output", str(out_dir), "--", str(source)])
    found = sorted(out_dir.rglob("*.mxl")) + sorted(out_dir.rglob("*.musicxml"))
    if not found:
        raise RuntimeError("Audiveris không nhận dạng được bản nhạc nào trong " + source.name)
    return found


def recognize(path: str | Path, progress: Progress | None = None, engine: str = "auto",
              cache_dir: Path | None = None) -> list[Path]:
    """
    Ảnh / PDF → danh sách file MusicXML (theo thứ tự trang). Kết quả cache theo nội dung file.
    engine: "auto" (công cụ đầu tiên của available_engines: homr → Audiveris → oemer) / "homr" / "audiveris" / "oemer".
    """
    path = Path(path)
    report = progress or (lambda _k, _a: None)
    audiveris = find_audiveris()
    if engine == "auto":
        engine = next(iter(available_engines()), "")
    if engine == "audiveris" and not audiveris:
        raise OmrUnavailable("Không tìm thấy Audiveris.")
    if engine == "homr" and not homr_available():
        raise OmrUnavailable("Chưa cài homr (xem requirements-omr.txt).")
    if engine == "oemer" and not oemer_available():
        raise OmrUnavailable("Chưa cài oemer.")
    if not engine:
        raise OmrUnavailable("Chưa có công cụ nhận dạng bản nhạc (homr, Audiveris hoặc oemer).")

    cache = (cache_dir or OMR_CACHE_DIR) / f"{_file_hash(path)}_{engine}"
    manifest = cache / "result.json"
    if manifest.exists():
        try:
            files = [cache / name for name in json.loads(manifest.read_text(encoding="utf-8"))]
            if files and all(f.exists() for f in files):
                report("omr_cached", {})
                return files
        except (OSError, ValueError):
            pass
    if cache.exists():
        shutil.rmtree(cache, ignore_errors=True)
    cache.mkdir(parents=True)

    if engine == "audiveris":
        report("omr_running", {"engine": "Audiveris", "page": 1, "pages": 1})
        results = _run_audiveris(audiveris, path, cache)
    else:
        if path.suffix.lower() in PDF_EXTS:
            report("omr_pdf", {})
            images = _pdf_pages_to_images(path, cache)
        else:
            images = [cache / ("page_001" + path.suffix.lower())]
            shutil.copyfile(path, images[0])
        results = []
        for i, img in enumerate(images):
            page = {"engine": ENGINE_NAMES[engine], "page": i + 1, "pages": len(images)}
            report("omr_running", page)
            if engine == "homr":
                results.append(_run_homr(img, cache))
            else:
                results.append(_run_oemer(img, cache, on_retry=lambda p=page: report("omr_retry", p)))

    manifest.write_text(json.dumps([str(f.relative_to(cache)) for f in results]), encoding="utf-8")
    return results


# -----------------------------------------------------------------------------
# API chính
# -----------------------------------------------------------------------------

def load_scores(path: str | Path, progress: Progress | None = None, engine: str = "auto") -> list[Score]:
    """Đọc file bản nhạc bất kỳ (MusicXML / ảnh / PDF) thành danh sách Score (1 / trang)."""
    path = Path(path)
    ext = path.suffix.lower()
    if ext in MUSICXML_EXTS:
        files = [path]
    elif ext in IMAGE_EXTS | PDF_EXTS:
        files = recognize(path, progress, engine)
    else:
        raise ValueError(f"Không hỗ trợ định dạng {ext}")
    scores = []
    for f in files:
        try:
            scores.append(parse_musicxml(read_musicxml_bytes(f)))
        except ET.ParseError as exc:
            raise ValueError(f"File MusicXML lỗi ({f.name}): {exc}") from exc
    if not any(s.notes for s in scores):
        raise ValueError("Không đọc được nốt nhạc nào từ bản nhạc.")
    return scores


def list_tracks(scores: list[Score]) -> list[dict]:
    """Bè của trang đầu (các trang của 1 bản nhạc có cùng bè)."""
    return score_tracks(scores[0]) if scores else []


def convert_score(
    path: str | Path,
    output_path: str,
    root_note_name: str = AUTO_ROOT,
    track_index: int | None = None,
    speed: float = 1.0,
    melody_only: bool = False,
    bpm: float | None = None,
    progress: Progress | None = None,
    scores: list[Score] | None = None,
    accomp: str = midi_converter.ACCOMP_SMART,
    compress_gaps: bool = False,
    key_changes: bool = True,
) -> dict:
    """
    Bản nhạc → sheet.json. bpm: tempo dùng khi bản nhạc không ghi tempo (mặc định DEFAULT_BPM).
    Truyền sẵn `scores` (từ load_scores) để khỏi đọc / nhận dạng lại.
    compress_gaps mặc định TẮT: bản nhạc ghi đúng trường độ, rút ngắn khoảng ngân sẽ làm lệch nhịp
    (vd nốt đen chấm dôi ở 186 BPM = 0.48s > ngưỡng 0.4s → nốt sau bị kéo sớm 1/4 phách).
    """
    path = Path(path)
    if scores is None:
        scores = load_scores(path, progress)
    notes = score_to_notes(scores, track_index, bpm or DEFAULT_BPM)
    return midi_converter.convert_notes(notes, output_path, {"source_score": path.name},
                                        root_note_name, speed, melody_only, accomp, compress_gaps,
                                        key_changes)


def main(argv: list[str] | None = None):
    parser = argparse.ArgumentParser(description="Convert bản nhạc (MusicXML / ảnh / PDF) thành sheet Sky")
    parser.add_argument("score_file", help="File .musicxml / .mxl / .pdf / .png / .jpg")
    parser.add_argument("-o", "--output", default=None, help="Đường dẫn file sheet.json xuất ra")
    parser.add_argument("--root", default=AUTO_ROOT, help="Nốt sẽ rơi vào phím Y (mặc định: auto)")
    parser.add_argument("--track", type=int, default=None, help="Chỉ lấy 1 bè (index, xem --list)")
    parser.add_argument("--speed", type=float, default=1.0, help="Hệ số tốc độ phát")
    parser.add_argument("--bpm", type=float, default=None,
                        help=f"Tempo khi bản nhạc không ghi tempo (mặc định {DEFAULT_BPM:g})")
    parser.add_argument("--melody-only", action="store_true", help="Chỉ giữ nốt cao nhất mỗi thời điểm")
    parser.add_argument("--engine", choices=["auto", "homr", "audiveris", "oemer"], default="auto",
                        help="Công cụ nhận dạng ảnh/PDF")
    parser.add_argument("--list", action="store_true", help="Chỉ liệt kê các bè rồi thoát")
    midi_converter.add_accomp_argument(parser)  # --keep-gaps vẫn nhận được nhưng bản nhạc mặc định đã giữ nhịp
    parser.add_argument("--compress-gaps", action="store_true",
                        help="Rút ngắn khoảng ngân sau nốt dài (mặc định tắt với bản nhạc để giữ đúng nhịp)")
    args = parser.parse_args(argv)

    def progress(key, kw):
        msgs = {"omr_pdf": "Đang chuyển trang PDF thành ảnh...",
                "omr_running": "Đang nhận dạng bản nhạc bằng {engine} (trang {page}/{pages})...",
                "omr_retry": "Trang {page}/{pages} lỗi khi chỉnh nghiêng — đang nhận dạng lại...",
                "omr_cached": "Dùng lại kết quả nhận dạng đã lưu."}
        print(msgs.get(key, key).format(**kw))

    try:
        scores = load_scores(args.score_file, progress, args.engine)
        if args.list:
            for tr in list_tracks(scores):
                print(f"  [{tr['index']}] {tr['name']} — {tr['notes']} nốt")
            return
        output = args.output or str(app_config.SHEETS_DIR / (Path(args.score_file).stem + ".json"))
        convert_score(args.score_file, output, args.root, args.track, args.speed,
                      args.melody_only, args.bpm, scores=scores, accomp=args.accomp,
                      compress_gaps=args.compress_gaps and not args.keep_gaps, key_changes=not args.one_key)
    except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as exc:
        print(f"Lỗi: {exc}")
        sys.exit(1)


if __name__ == "__main__":
    main()

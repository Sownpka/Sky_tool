"""
web_convert.py
--------------
Convert nhạc → sheet cho trang Convert trên web (#/convert), chạy trên máy chủ, chỉ creator đã xác minh dùng
được (market.MarketStore.tools_unlocked — kiểm ở market.MarketApi trước khi gọi vào đây; không cần mua gói nữa).
Giống trang Convert của app: file MIDI (.mid), MusicXML (.musicxml / .xml / .mxl), Everyone Piano (.eop); cùng tuỳ
chọn (track / bè, nốt rơi vào phím Y, tốc độ, tempo gốc của bản nhạc, chỉ lấy giai điệu, nốt đệm ngoài tầm, rút
ngắn khoảng ngân). Ảnh / PDF cần nhận dạng (OMR, vài phút CPU mỗi trang + thư viện nặng) → chỉ làm trong app.

Dùng đúng code của app: midi_converter.py, score_importer.py, eop_importer.py (+ app_config.py, omr_pack.py,
updater.py mà score_importer nhập kèm) của repo sky_tool — máy dev: thư mục cha của server/; bản triển khai: chép
các file đó vào cùng thư mục với license_server.py. Thư viện mido: deploy/Dockerfile. Thiếu → "convert_unavailable".

File gửi lên chỉ đọc trong bộ nhớ, không lưu lại.
"""

import base64
import binascii
import io
import sys
from pathlib import Path

from license_db import LicenseError

MAX_FILE = 2_000_000            # byte, sau khi giải base64 (MIDI / MusicXML / .mxl / .eop)
MAX_SOURCE_NOTES = 60_000       # nốt trong file trước khi convert (chống file bất thường làm chậm máy chủ)
MAX_EVENTS = 20_000             # = community.MAX_NOTES: sheet ra phải đăng được
ROOT_CHARS = set("ABCDEFG#0123456789")
ACCOMP = ("smart", "fold", "drop")
KINDS = ("midi", "score", "eop")

_mods = None


def modules():
    """(midi_converter, score_importer, eop_importer) của app, nạp 1 lần."""
    global _mods
    if _mods is not None:
        return _mods
    here = Path(__file__).resolve().parent
    if not (here / "midi_converter.py").is_file() and str(here.parent) not in sys.path:
        sys.path.append(str(here.parent))
    try:
        import eop_importer  # noqa: PLC0415 — nhập muộn: máy chủ vẫn chạy khi chưa có các file này / mido
        import midi_converter  # noqa: PLC0415
        import score_importer  # noqa: PLC0415
    except (ImportError, SystemExit):  # midi_converter thoát (sys.exit) khi thiếu mido
        raise LicenseError("convert_unavailable", 503) from None
    _mods = (midi_converter, score_importer, eop_importer)
    return _mods


def detect_kind(data: bytes, name: str) -> str:
    """Loại file theo nội dung (đuôi file chỉ để phân biệt khi nội dung mơ hồ)."""
    head = data[:16]
    if head.startswith(b"MThd"):
        return "midi"
    if head.startswith((b"%PDF", b"\x89PNG", b"\xff\xd8\xff", b"GIF8", b"BM", b"II*\x00", b"MM\x00*")) or (
            head.startswith(b"RIFF") and head[8:12] == b"WEBP"):
        raise LicenseError("omr_unsupported")  # ảnh / PDF: nhận dạng trong app
    if head.startswith(b"PK\x03\x04"):
        return "score"  # .mxl (MusicXML nén)
    text = data[:2048].lstrip(b"\xef\xbb\xbf \t\r\n")
    if text.startswith(b"<") or text.startswith(b"\xff\xfe<") or text.startswith(b"\xfe\xff\x00<"):
        return "score"
    _mc, _si, eop = modules()
    if eop.decrypt(data[:64]).startswith(eop.MAGIC):
        return "eop"
    ext = Path(name or "").suffix.lower()
    if ext in (".mid", ".midi"):
        raise LicenseError("bad_midi")
    raise LicenseError("bad_music_file")


def _options(body: dict) -> dict:
    track = body.get("track")
    if track is not None and (isinstance(track, bool) or not isinstance(track, int) or not 0 <= track < 1000):
        raise LicenseError("bad_request")
    root = body.get("root") or "auto"
    if not isinstance(root, str) or len(root) > 4 or (root != "auto" and not set(root.upper()) <= ROOT_CHARS):
        raise LicenseError("bad_root")
    accomp = body.get("accomp") or "smart"
    if accomp not in ACCOMP:
        raise LicenseError("bad_request")
    speed = body.get("speed", 1)
    if isinstance(speed, bool) or not isinstance(speed, (int, float)) or not 0.25 <= speed <= 4:
        raise LicenseError("bad_request")
    bpm = body.get("bpm")
    if bpm is not None and (isinstance(bpm, bool) or not isinstance(bpm, (int, float)) or not 10 <= bpm <= 400):
        raise LicenseError("bad_bpm")
    return {"track": track, "root": root, "accomp": accomp, "speed": float(speed), "bpm": bpm,
            "melody_only": bool(body.get("melody_only")), "compress_gaps": body.get("compress_gaps") is not False}


def _decode(body: dict) -> bytes:
    raw = body.get("file") or body.get("midi")   # "midi": tên trường cũ của Studio
    if not isinstance(raw, str) or not raw:
        raise LicenseError("bad_music_file")
    if len(raw) > MAX_FILE * 4 // 3 + 8:
        raise LicenseError("file_too_large", 413)
    try:
        data = base64.b64decode(raw, validate=True)
    except (binascii.Error, ValueError):
        raise LicenseError("bad_music_file") from None
    if len(data) > MAX_FILE:
        raise LicenseError("file_too_large", 413)
    if len(data) < 8:
        raise LicenseError("bad_music_file")
    return data


def _read(kind: str, data: bytes, track):
    """→ (danh sách track / bè, nốt [(start, dur, midi)] hoặc None nếu chỉ xem track, tên bài trong file, thông tin thêm)."""
    mc, si, eop = modules()
    if kind == "midi":
        mid = mc.mido.MidiFile(file=io.BytesIO(data), clip=True)
        tracks = mc.list_tracks_of(mid)
        if sum(t["notes"] for t in tracks) > MAX_SOURCE_NOTES:
            raise LicenseError("too_many_notes", 413)
        return tracks, (lambda: mc.extract_notes(mid, track)), "", {}
    if kind == "score":
        score = si.parse_musicxml(si.musicxml_from_bytes(data))
        if len(score.notes) > MAX_SOURCE_NOTES:
            raise LicenseError("too_many_notes", 413)
        return si.score_tracks(score), (lambda bpm: si.score_to_notes([score], track, bpm or si.DEFAULT_BPM)), "", {}
    info = eop.read_eop_bytes(data)
    if len(info["notes"]) > MAX_SOURCE_NOTES:
        raise LicenseError("too_many_notes", 413)
    extra = {"unmapped": info["unmapped"],
             "functions": {k: v for k, v in info["functions"].items() if k not in eop.TRANSPOSE_LABELS}}
    return [], (lambda: info["notes"]), info["title"], extra


def convert(body: dict) -> dict:
    """{file: base64, name, inspect, track, root, speed, bpm, melody_only, accomp, compress_gaps}
    → {kind, tracks, title, default_bpm} (inspect) hoặc thêm {events, summary}; events dạng sheet của app
    (có "flag" / "orig" cho nốt bị nắn / gập để Sửa nốt)."""
    data = _decode(body)
    opts = _options(body)
    kind = detect_kind(data, body.get("name") if isinstance(body.get("name"), str) else "")
    mc, si, _eop = modules()
    try:
        tracks, get_notes, title, extra = _read(kind, data, opts["track"])
    except LicenseError:
        raise
    except Exception:  # file hỏng / định dạng lạ (mido, XML, struct ném đủ loại lỗi)
        raise LicenseError("bad_midi" if kind == "midi" else "bad_music_file") from None
    out = {"kind": kind, "tracks": tracks, "title": title[:100], "default_bpm": si.DEFAULT_BPM}
    if body.get("inspect"):
        return out
    try:
        notes = get_notes(opts["bpm"]) if kind == "score" else get_notes()
    except ValueError:      # sai số thứ tự bè
        raise LicenseError("bad_request") from None
    except Exception:
        raise LicenseError("bad_midi" if kind == "midi" else "bad_music_file") from None
    if not notes:
        raise LicenseError("no_notes")
    try:
        sheet, summary = mc.build_sheet(notes, {}, opts["root"], opts["speed"], opts["melody_only"],
                                        opts["accomp"], opts["compress_gaps"])
    except ValueError:
        raise LicenseError("bad_root") from None
    if len(sheet["events"]) > MAX_EVENTS:
        raise LicenseError("too_many_notes", 413)
    return {**out, "events": sheet["events"], "summary": {**summary, **extra}}

"""
sky_importer.py
---------------
Convert file sheet Sky sang sheet.json của Sky Auto Player.

Hỗ trợ 2 định dạng:
  1. JSON (Sky Music Sheet Viewer / Sky Studio): [{"name":..., "bpm":..., "songNotes":[...]}]
     Cả bản mã hoá ("isEncrypted": true, songNotes là mảng số) — tự giải mã.
  2. Ký hiệu chữ (ABC 1-5), thường có dòng header "<DontCopyThisLine> ...":

        <DontCopyThisLine> 380 11 16 Tên bài hát
        B3 B5 C1 . C5 . C1 . B5 C1 . ...

     Mỗi token là 1 ô nhịp (grid step): A1..C5 là nốt, "." hoặc "-" là nghỉ,
     nhiều nốt viết dính nhau hoặc trong ngoặc ("[A1C3]", "A1C3") là hợp âm.
     Định dạng này KHÔNG chứa tempo, nên timing lấy từ tham số --bpm / --grid.

Cách dùng:
    python main.py import "path/to/sheet.txt" [-o sheets/output.json] [--bpm 120] [--grid 4]
"""

import argparse
import json
import math
import re
from pathlib import Path

from i18n import t
from midi_converter import DEFAULT_KEY_LAYOUT

# Ký hiệu chữ của Sky: 3 hàng A/B/C (trên→dưới) x 5 cột 1..5
# → index 0-14 khớp đúng thứ tự DEFAULT_KEY_LAYOUT
NOTE_ROWS = {"A": 0, "B": 1, "C": 2}
NOTE_TOKEN_RE = re.compile(r"([ABCabc])([1-5])")

# Thời gian giữ phím mặc định (giây) — Sky ngân nốt sẵn nên bấm ngắn là đủ
DEFAULT_HOLD = 0.1

# Phím trong JSON: "1Key7" / "Key7" (số trang phía trước tuỳ chọn)
SKY_KEY_RE = re.compile(r"^(?:\d+)?Key(\d+)$")

# Mặt nạ giải mã songNotes của sheet mã hoá (isEncrypted). Lấy từ Sky-Auto-Piano
# (src/common/sheetCodec.cjs, decodeEncryptedNotes) — MIT License, (c) 2024 HerokeyVN.
ENCRYPTED_MASK = (
    16, 34, 56, 18, 62, 19, -25, 55,
    15, 24, 30, 12, 30, 45, 39, -23,
    -10, 15, 45, -18, 37, -2, -21, 65,
    25, -4, -14, 43, 23, -4, -17, -17,
)


class SheetImportError(ValueError):
    """
    Lỗi import có mã (code) để test/GUI phân biệt; thông điệp lấy từ i18n
    (khoá "imp_err_<code>") nên hiện đúng ngôn ngữ người dùng đã chọn.
    Kế thừa ValueError để code cũ bắt ValueError vẫn chạy.
    """

    def __init__(self, code: str, **kwargs):
        self.code = code
        self.details = kwargs
        super().__init__(t("imp_err_" + code, **kwargs))


def _read_text(path: str) -> str:
    """Đọc file sheet, tự nhận diện encoding qua BOM (Sky hay xuất ra UTF-16)."""
    raw = Path(path).read_bytes()
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16")
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw.decode("utf-8-sig")
    for enc in ("utf-8", "utf-16", "cp1252"):
        try:
            return raw.decode(enc)
        except (UnicodeError, UnicodeDecodeError):
            continue
    raise SheetImportError("bad_encoding")


def _key_index_from_row_col(row: str, col: str) -> int:
    return NOTE_ROWS[row.upper()] * 5 + (int(col) - 1)


def _is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _is_encrypted(song: dict) -> bool:
    """Sheet mã hoá: cờ isEncrypted, hoặc songNotes là mảng số thay vì mảng object."""
    notes = song.get("songNotes")
    return song.get("isEncrypted") is True or (
        isinstance(notes, list) and bool(notes) and _is_number(notes[0]))


def decode_encrypted_notes(nums) -> list:
    """
    Giải mã songNotes của sheet mã hoá: mỗi số + ENCRYPTED_MASK[i % 32] = mã ký tự,
    ghép lại thành chuỗi JSON mảng nốt. Phần đuôi sau dấu "]" đầu tiên là rác đệm → bỏ.
    Lỗi (mảng không phải số, ra ký tự không hợp lệ, JSON hỏng) → SheetImportError.
    """
    if not isinstance(nums, list) or not all(_is_number(n) for n in nums):
        raise SheetImportError("decrypt_failed")
    try:
        text = "".join(chr(int(n) + ENCRYPTED_MASK[i % len(ENCRYPTED_MASK)])
                       for i, n in enumerate(nums))
        end = text.find("]")
        notes = json.loads(text[:end + 1] if end >= 0 else text)
    except (ValueError, OverflowError) as exc:
        raise SheetImportError("decrypt_failed") from exc
    if not isinstance(notes, list):
        raise SheetImportError("decrypt_failed")
    return notes


def _parse_json_sheet(data, fallback_name: str):
    """
    Parse định dạng JSON của Sky Music Sheet Viewer / Sky Studio (cả bản mã hoá).
    Trả về (tên, bpm, events, skipped) — skipped = các nốt bị bỏ vì phím lạ
    [(số thứ tự nốt, phím gốc), ...]; file hỏng cấu trúc thì báo lỗi kèm vị trí nốt.
    """
    if isinstance(data, list):
        if not data:
            raise SheetImportError("empty_array")
        data = data[0]
    if not isinstance(data, dict):
        raise SheetImportError("no_song")
    song = data
    bpm = song.get("bpm", 120)
    if not _is_number(bpm) or bpm <= 0:
        bpm = 120
    name = song.get("name") or fallback_name

    notes = song.get("songNotes")
    if notes is None:
        raise SheetImportError("no_song_notes")
    if not isinstance(notes, list):
        raise SheetImportError("bad_song_notes")
    if notes and _is_encrypted(song):
        notes = decode_encrypted_notes(notes)

    events = []
    skipped = []
    for i, note in enumerate(notes, start=1):
        if not isinstance(note, dict):
            raise SheetImportError("bad_note", n=i)
        time_ms = note.get("time", 0)
        if isinstance(time_ms, str):
            try:
                time_ms = float(time_ms)
            except ValueError:
                pass
        if not _is_number(time_ms) or not math.isfinite(time_ms) or time_ms < 0:
            raise SheetImportError("bad_note_time", n=i, value=note.get("time"))

        # Parse "1Key7" hoặc "Key7" → index 7 (số trang đứng trước "Key" bỏ qua)
        raw_key = str(note.get("key", "")).strip()
        match = SKY_KEY_RE.match(raw_key)
        idx = int(match.group(1)) if match else -1
        if not (0 <= idx < len(DEFAULT_KEY_LAYOUT)):
            skipped.append((i, raw_key))
            continue

        events.append({
            "time": round(time_ms / 1000, 4),
            "duration": DEFAULT_HOLD,
            "key": DEFAULT_KEY_LAYOUT[idx],
        })

    if not events and skipped:
        n, key = skipped[0]
        raise SheetImportError("all_keys_bad", n=n, bad_key=key or t("imp_err_empty_key"))
    return name, bpm, events, skipped


def _parse_text_sheet(raw: str, fallback_name: str, bpm: float, grid: int):
    """
    Parse định dạng ký hiệu chữ (A1..C5 + dấu "." nghỉ).

    bpm  : số phách/phút muốn phát
    grid : số ô nhịp trên 1 phách (4 = lưới nốt móc kép / 16th)
    """
    if bpm <= 0 or grid <= 0:
        raise SheetImportError("bad_bpm_grid")

    name = fallback_name
    note_lines = []
    for line in raw.splitlines():
        line = line.strip()
        if not line:
            continue
        if line.startswith("<") or "DontCopyThisLine" in line:
            # Header dạng: <DontCopyThisLine> 380 11 16 Tên bài
            # 3 số đầu là thống kê của tool xuất sheet (không phải tempo) → bỏ qua,
            # chỉ lấy phần tên bài phía sau.
            tail = re.sub(r"^<[^>]*>\s*", "", line)
            title = re.sub(r"^(?:\d+\s+)+", "", tail).strip()
            if title:
                name = title
            continue
        note_lines.append(line)

    step = 60.0 / bpm / grid  # thời lượng 1 ô nhịp (giây)
    hold = round(min(DEFAULT_HOLD, step * 0.9), 4)

    events = []
    slot = 0
    for line in note_lines:
        for token in line.split():
            codes = NOTE_TOKEN_RE.findall(token)
            if codes:
                time_s = round(slot * step, 4)
                for row, col in codes:
                    events.append({
                        "time": time_s,
                        "duration": hold,
                        "key": DEFAULT_KEY_LAYOUT[_key_index_from_row_col(row, col)],
                    })
                slot += 1
            elif set(token) <= {".", "-"}:
                slot += len(token)  # mỗi dấu chấm/gạch là 1 ô nghỉ
            # còn lại (vạch nhịp "|", ký tự lạ...) thì bỏ qua, không tính thời gian

    return name, bpm, events


def import_sky_sheet(input_path: str, output_path: str, bpm: float = 120, grid: int = 4) -> dict:
    """
    Import sheet Sky → sheet.json. Trả về tóm tắt
    {"output", "notes", "bpm", "format", "name", "encrypted", "skipped"}.
    skipped = số nốt bị bỏ vì phím lạ. Lỗi → SheetImportError (thông điệp dễ hiểu).
    """
    raw = _read_text(input_path).strip().lstrip("﻿")
    if not raw:
        raise SheetImportError("empty_file")

    fallback_name = Path(input_path).stem

    # Nhận diện định dạng: thử JSON trước, không được thì coi là ký hiệu chữ.
    # Lưu ý sheet ký hiệu chữ cũng có thể bắt đầu bằng "[" (hợp âm "[A1C5] ...");
    # còn "{" hoặc "[{" / "[]" chắc chắn là JSON → hỏng thì báo đúng chỗ hỏng.
    data = None
    if raw[0] in "[{":
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            if raw[0] == "{" or re.match(r"\[\s*[{\]]", raw):
                raise SheetImportError("bad_json", line=exc.lineno, col=exc.colno) from exc

    skipped = []
    encrypted = False
    if data is not None:
        song = data[0] if isinstance(data, list) and data else data
        encrypted = isinstance(song, dict) and _is_encrypted(song)
        name, out_bpm, events, skipped = _parse_json_sheet(data, fallback_name)
        fmt = "JSON"
    else:
        name, out_bpm, events = _parse_text_sheet(raw, fallback_name, bpm, grid)
        fmt = "ký hiệu chữ"

    if not events:
        raise SheetImportError("no_notes")
    if skipped:
        examples = ", ".join(f"#{n} «{k}»" for n, k in skipped[:3])
        print(f"  Bỏ qua {len(skipped)} nốt có phím không hợp lệ (vd: {examples}).")

    events.sort(key=lambda e: e["time"])

    output = {
        "source_sky": name,
        "bpm": out_bpm,
        "key_layout": DEFAULT_KEY_LAYOUT,
        "events": events,
    }

    Path(output_path).parent.mkdir(parents=True, exist_ok=True)
    Path(output_path).write_text(json.dumps(output, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"Đã import ({fmt}): {output_path} — {len(events)} nốt, BPM={out_bpm}")
    return {"output": str(output_path), "notes": len(events), "bpm": out_bpm, "format": fmt, "name": name,
            "encrypted": encrypted, "skipped": len(skipped)}


def main():
    parser = argparse.ArgumentParser(description="Import Sky sheet (.txt/.json) → sheet.json")
    parser.add_argument("sky_file", help="Đường dẫn file Sky sheet (.txt hoặc .json)")
    parser.add_argument("-o", "--output", default=None, help="Đường dẫn file sheet.json xuất ra")
    parser.add_argument("--bpm", type=float, default=120,
                        help="Tốc độ phát cho sheet ký hiệu chữ (mặc định 120, file JSON tự có bpm)")
    parser.add_argument("--grid", type=int, default=4,
                        help="Số ô nhịp trên 1 phách cho sheet ký hiệu chữ (mặc định 4 = nốt móc kép)")
    args = parser.parse_args()

    output = args.output or str(Path("sheets") / (Path(args.sky_file).stem + ".json"))
    try:
        import_sky_sheet(args.sky_file, output, bpm=args.bpm, grid=args.grid)
    except (OSError, ValueError) as exc:
        print(f"Lỗi: {exc}")
        raise SystemExit(1)


if __name__ == "__main__":
    main()

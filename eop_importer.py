"""
eop_importer.py
---------------
Đọc file .eop của phần mềm Everyone Piano (EOP) → sheet Sky.

Định dạng .eop không có tài liệu công khai; cấu trúc dưới đây được giải mã từ file thật:

  * Cả file bị XOR với khoá lặp 32 byte: key[k] = 0x71 + k // 4 + k % 4  (k = vị trí % 32).
    Sau khi giải XOR, file bắt đầu bằng chữ "EveryonePiano".
  * Header (u32 little-endian từ offset 0x10): ..., nhịp (tử/mẫu), tempo, ...,
    kích thước bảng phím (KEYMAP_SIZE_AT), kích thước phần sự kiện (EVENTS_SIZE_AT).
    Tiếp theo là tên bài / người soạn (mã hoá GBK hoặc Shift-JIS).
  * Bảng phím (nằm ngay trước phần sự kiện): mỗi bản ghi 42 byte
        u32 ?, u32 10, u32 scancode, u32 cờ, 16 byte nhãn (UTF-16, VD "K+"), 4 byte ?, hành động 6 byte
    hành động = 0x90 0x00 <nốt MIDI>        → phím chơi nốt đó
              = 0x90 <mã chức năng> 0x00     → phím chức năng (K± dịch giọng, LO±/RO± đổi quãng 8,
                                               LV±/RV± âm lượng, LS/RS ngân, Stop)
  * Phần sự kiện (cuối file): mỗi bản ghi 16 byte
        f64 thời điểm (mili giây), u8 0x90 (bấm) / 0x80 (nhả), u8 scancode, 6 byte 0
    Bản ghi có trạng thái khác (thường là bản cuối) đánh dấu hết bài.

Mỗi sự kiện là 1 lần bấm phím máy tính → tra bảng phím ra nốt MIDI → dùng chung thuật toán
dịch giọng / nắn nốt của midi_converter để ra sheet 15 phím.

Cách dùng:
    python main.py eop bai_hat.eop
    python main.py eop bai_hat.eop --melody-only --speed 0.9 -o sheets/ten.json
"""

import argparse
import struct
import sys
from pathlib import Path

import app_config
import midi_converter
from midi_converter import AUTO_ROOT

MAGIC = b"EveryonePiano"
KEYMAP_SIZE_AT = 0x28
EVENTS_SIZE_AT = 0x2C
TEMPO_AT = 0x1C
TITLE_AT = 0x134
KEY_RECORD = 42
EVENT_RECORD = 16
NOTE_ON, NOTE_OFF = 0x90, 0x80

# Phím chức năng (nhãn trong bảng phím) → số nửa cung dịch giọng cho các nốt bấm sau đó
TRANSPOSE_LABELS = {"K+": 1, "K-": -1}


def decrypt(data: bytes) -> bytes:
    key = bytes(0x71 + (k // 4) + (k % 4) for k in range(32))
    return bytes(b ^ key[i % 32] for i, b in enumerate(data))


def is_eop(path: str | Path) -> bool:
    return Path(path).suffix.lower() == ".eop"


def _read_title(plain: bytes) -> str:
    raw = plain[TITLE_AT:TITLE_AT + 64].split(b"\x00", 1)[0]
    for enc in ("gbk", "shift_jis", "utf-8"):
        try:
            return raw.decode(enc).strip()
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1").strip()


def _parse_keymap(plain: bytes, start: int, end: int) -> tuple[dict[int, int], dict[int, str]]:
    """Bảng phím → ({scancode: nốt MIDI}, {scancode: nhãn chức năng})."""
    # Tìm bản ghi đầu tiên: trường thứ 2 = 10 và lặp đều mỗi 42 byte
    first = None
    for pos in range(start, min(start + 256, end - KEY_RECORD)):
        if all(struct.unpack_from("<I", plain, pos + 4 + j * KEY_RECORD)[0] == 10 for j in range(3)):
            first = pos
            break
    if first is None:
        raise ValueError("Không tìm thấy bảng phím trong file .eop.")
    notes: dict[int, int] = {}
    funcs: dict[int, str] = {}
    pos = first
    while pos + KEY_RECORD <= end:
        tag, scancode = struct.unpack_from("<II", plain, pos + 4)
        if tag != 10:
            break
        label = plain[pos + 16:pos + 32].decode("utf-16-le", errors="ignore").split("\x00", 1)[0]
        status, func, note = plain[pos + 36], plain[pos + 37], plain[pos + 38]
        if status == NOTE_ON and func == 0 and 0 < note < 128:
            notes[scancode] = note
        elif status == NOTE_ON:
            funcs[scancode] = label or f"F{func}"
        pos += KEY_RECORD
    return notes, funcs


def read_eop(path: str | Path) -> dict:
    """
    Đọc file .eop → {"title", "tempo", "notes": [(start_sec, dur_sec, midi)], "unmapped", "functions"}.
    unmapped: số lần bấm phím không có trong bảng phím; functions: {nhãn: số lần bấm}.
    """
    return read_eop_bytes(Path(path).read_bytes())


def read_eop_bytes(data: bytes) -> dict:
    """Như read_eop, cho nội dung file đã đọc (máy chủ convert trên web: server/web_convert.py)."""
    plain = decrypt(data)
    if not plain.startswith(MAGIC):
        raise ValueError("File không phải bản nhạc Everyone Piano (.eop) hoặc là phiên bản chưa hỗ trợ.")
    keymap_size, events_size = struct.unpack_from("<II", plain, KEYMAP_SIZE_AT)
    if not (0 < events_size <= len(plain) and 0 < keymap_size <= len(plain) - events_size):
        raise ValueError("Header file .eop không hợp lệ.")
    events_start = len(plain) - events_size
    keymap, funcs = _parse_keymap(plain, events_start - keymap_size, events_start)

    notes = []
    held: dict[int, list[tuple[float, int]]] = {}  # scancode → [(thời điểm bấm, nốt)]
    unmapped = 0
    used_funcs: dict[str, int] = {}
    transpose = 0
    last_t = 0.0
    for off in range(events_start, len(plain) - EVENT_RECORD + 1, EVENT_RECORD):
        t_ms, = struct.unpack_from("<d", plain, off)
        status, key = plain[off + 8], plain[off + 9]
        if status not in (NOTE_ON, NOTE_OFF) or not 0 <= t_ms < 1e8:
            break  # bản ghi kết thúc bài
        t = t_ms / 1000.0
        last_t = max(last_t, t)
        if status == NOTE_ON:
            if key in keymap:
                held.setdefault(key, []).append((t, keymap[key] + transpose))
            elif key in funcs:
                label = funcs[key]
                used_funcs[label] = used_funcs.get(label, 0) + 1
                transpose += TRANSPOSE_LABELS.get(label, 0)
            else:
                unmapped += 1
        else:
            stack = held.get(key)
            if stack:
                start, note = stack.pop(0)
                notes.append((round(start, 4), max(t - start, midi_converter.MIN_NOTE_DURATION), note))
    for stack in held.values():  # phím bấm mà không có lúc nhả
        for start, note in stack:
            notes.append((round(start, 4), max(last_t - start, midi_converter.MIN_NOTE_DURATION), note))

    notes = [(s, d, n) for s, d, n in notes if 0 <= n <= 127]
    notes.sort(key=lambda n: (n[0], n[2]))
    tempo = struct.unpack_from("<I", plain, TEMPO_AT)[0]
    return {"title": _read_title(plain), "tempo": tempo, "notes": notes,
            "unmapped": unmapped, "functions": used_funcs}


def convert_eop(
    path: str | Path,
    output_path: str,
    root_note_name: str = AUTO_ROOT,
    speed: float = 1.0,
    melody_only: bool = False,
    accomp: str = midi_converter.ACCOMP_SMART,
    compress_gaps: bool = True,
    key_changes: bool = True,
) -> dict:
    """File .eop → sheet.json. Trả về tóm tắt như midi_converter.convert_midi (+ "unmapped", "functions")."""
    info = read_eop(path)
    if not info["notes"]:
        raise ValueError("File .eop không có nốt nhạc nào.")
    summary = midi_converter.convert_notes(info["notes"], output_path, {"source_eop": Path(path).name},
                                           root_note_name, speed, melody_only, accomp, compress_gaps,
                                           key_changes)
    if info["unmapped"]:
        print(f"  Bỏ qua {info['unmapped']} lần bấm phím không có trong bảng phím của file.")
    ignored = {k: v for k, v in info["functions"].items() if k not in TRANSPOSE_LABELS}
    if ignored:
        print("  Phím chức năng chưa hỗ trợ (bỏ qua): " + ", ".join(f"{k}×{v}" for k, v in ignored.items()))
    return {**summary, "unmapped": info["unmapped"], "functions": info["functions"]}


def main(argv: list[str] | None = None):
    parser = argparse.ArgumentParser(description="Convert bản nhạc Everyone Piano (.eop) thành sheet Sky")
    parser.add_argument("eop_file", help="File .eop")
    parser.add_argument("-o", "--output", default=None, help="Đường dẫn file sheet.json xuất ra")
    parser.add_argument("--root", default=AUTO_ROOT, help="Nốt sẽ rơi vào phím Y (mặc định: auto)")
    parser.add_argument("--speed", type=float, default=1.0, help="Hệ số tốc độ phát")
    parser.add_argument("--melody-only", action="store_true", help="Chỉ giữ giai điệu (tay phải)")
    midi_converter.add_accomp_argument(parser)
    args = parser.parse_args(argv)
    output = args.output or str(app_config.SHEETS_DIR / (Path(args.eop_file).stem + ".json"))
    try:
        convert_eop(args.eop_file, output, args.root, args.speed, args.melody_only, args.accomp,
                    not args.keep_gaps, not args.one_key)
    except (OSError, ValueError, struct.error) as exc:
        print(f"Lỗi: {exc}")
        sys.exit(1)


if __name__ == "__main__":
    main()

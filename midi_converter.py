"""
midi_converter.py
------------------
Chuyển file .mid thành "sheet" JSON gồm danh sách sự kiện (thời điểm, phím, thời lượng)
để player.py phát lại bằng cách giả lập bàn phím trong game Sky: CotL.

Sky (PC) dùng lưới 15 nốt (3 hàng x 5 cột), mặc định ánh xạ tới các phím:

    Hàng trên : Y U I O P   (C4 D4 E4 F4 G4)
    Hàng giữa : H J K L ;   (A4 B4 C5 D5 E5)
    Hàng dưới : N M , . /   (F5 G5 A5 B5 C6)

Lưới 15 phím có cao độ CỐ ĐỊNH là Đô trưởng từ C4 đến C6. Muốn chơi bài ở giọng
khác thì phải dịch giọng (transpose) cả bài về Đô trưởng. Script sẽ:
  1. Dò khoảng dịch giọng T (số nửa cung) tốt nhất cho CẢ BÀI:
       - ưu tiên nhiều nốt rơi đúng vào âm giai Đô trưởng nhất (ít nốt bị "phô")
       - rồi chọn quãng 8 để nhiều nốt (nhất là giai điệu = nốt cao nhất) nằm sẵn trong C4..C6
     Root truyền tay (VD "G3") nghĩa là nốt đó sẽ rơi vào phím Y → T = C4 - root.
     Root auto + bài chuyển giọng giữa chừng → mỗi đoạn dịch riêng (detect_key_sections).
  2. Dịch mọi nốt +T. Nốt ngoài C4..C6 được gập theo quãng 8 vào trong lưới;
     nốt lạc giọng (thăng/giáng) được nắn về nốt kề bên, hướng về nốt kế tiếp của giai điệu.
  3. Gộp nốt trùng phím cùng lúc, thu mọi nốt kéo dài về 1 lần nhấn ngắn (Sky không ngân theo
     thời gian giữ phím), xuất sheet.json.
"""

import argparse
import bisect
import json
import statistics
import sys
from collections import defaultdict
from pathlib import Path

# Console/pipe không phải UTF-8 (cp1252...) sẽ crash khi print tiếng Việt → thay ký tự lỗi thay vì crash
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(errors="replace")
    except AttributeError:  # stream là None (bản .exe không console) hoặc không hỗ trợ
        pass

try:
    import mido
except ImportError:
    print("Thiếu thư viện 'mido'. Chạy: pip install -r requirements.txt")
    sys.exit(1)


# Layout phím mặc định của Sky trên PC (3 hàng x 5 cột)
# Trong game: hàng trên = nốt THẤP nhất, hàng dưới = nốt CAO nhất, trái→phải = thấp→cao
# index 0 (y) = thấp nhất, index 14 (/) = cao nhất
DEFAULT_KEY_LAYOUT = [
    "y", "u", "i", "o", "p",   # hàng trên  — nốt thấp  (index 0-4)
    "h", "j", "k", "l", ";",   # hàng giữa              (index 5-9)
    "n", "m", ",", ".", "/",   # hàng dưới  — nốt cao   (index 10-14)
]

# Khoảng cách nửa cung của âm giai trưởng trong 1 quãng 8: 0 2 4 5 7 9 11
MAJOR_SCALE_STEPS = [0, 2, 4, 5, 7, 9, 11]

NOTE_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]

# Giá trị đặc biệt cho root: tự dò giọng
AUTO_ROOT = "auto"

# Kênh 10 (index 9) của General MIDI là bộ gõ — không phải cao độ, bỏ qua
DRUM_CHANNEL = 9

MIN_NOTE_DURATION = 0.05

# Phạm vi cao độ thật của lưới 15 phím trong game
SKY_LOW = 60    # C4 — phím Y
SKY_HIGH = 84   # C6 — phím /
C_MAJOR_PCS = frozenset(MAJOR_SCALE_STEPS)

# Khoảng dịch giọng được thử khi tự dò (±5 quãng 8 — đủ cho mọi file MIDI 0..127)
TRANSPOSE_RANGE = range(-60, 61)

# Cờ ghi trên event của sheet để trình sửa nốt biết nốt nào đã bị chỉnh khi convert
FLAG_SNAPPED = "snapped"  # nốt lạc giọng (thăng/giáng) đã bị nắn về nốt kề → dễ nghe sai nhất
FLAG_FOLDED = "folded"    # nốt ngoài C4..C6 đã bị gập quãng 8 vào lưới

# 2 nốt cùng phím cách nhau dưới ngưỡng này coi là 1 (trùng lặp sau khi gập/nắn nốt)
DEDUPE_WINDOW = 0.03
# Khoảng nhả phím tối thiểu trước khi bấm lại cùng phím, để game kịp nhận lần bấm mới
RELEASE_GAP = 0.02
# Phím trong Sky chỉ là 1 lần gảy, giữ lâu không ngân dài thêm → nốt kéo dài trong MIDI
# được thu về 1 lần nhấn ngắn (giống sheet cộng đồng, sky_importer.DEFAULT_HOLD)
TAP_DURATION = 0.1
# Nốt dài thu thành 1 lần nhấn thì khoảng nó từng ngân thành khoảng trống → nghe ngắt quãng.
# Khoảng ngân dài hơn GAP_FACTOR × khoảng cách phổ biến giữa 2 lần bấm (trung vị) được rút về mức đó,
# không dưới MIN_GAP_LIMIT giây (tính theo thời gian gốc, trước hệ số speed). Khoảng LẶNG thật
# (không còn nốt nào ngân, kể cả bass) giữ nguyên.
GAP_FACTOR = 2.0
MIN_GAP_LIMIT = 0.4
# Khoảng < mức này (2 tay lệch nhau ~35ms ở MIDI thu thật, nốt láy, hợp âm rải) không tính vào trung vị,
# nếu không trung vị bị kéo nhỏ → nén cả nhịp bình thường
BEAT_MIN_IOI = 0.1

# Xử lý nốt ĐỆM (không phải giai điệu) nằm ngoài C4..C6:
ACCOMP_SMART = "smart"  # gập vào lưới, nhưng bỏ nốt gập rơi chồng / sát / cao hơn giai điệu đang ngân
ACCOMP_FOLD = "fold"    # gập hết (như bản cũ) — giữ đủ hoà âm nhưng dễ nghe "lạc"
ACCOMP_DROP = "drop"    # bỏ hết nốt đệm ngoài tầm — gọn nhất, mất bớt bass
ACCOMP_MODES = (ACCOMP_SMART, ACCOMP_FOLD, ACCOMP_DROP)
CLASH_SEMITONES = 2     # nốt đệm cách nốt giai điệu ≤ 2 nửa cung (quãng 2) = chạm nhau, nghe chói
ONSET_TOLERANCE = 0.03  # 2 nốt bắt đầu lệch nhau < 30ms coi như cùng lúc
# Tìm giai điệu (melody_indices): nốt giai điệu trước còn ngân thêm ≥ mức này (giây) và cao hơn
# → nốt bấm lúc đó là đệm; chồng ít hơn (legato giữa 2 nốt giai điệu) thì không tính
SKYLINE_HOLD = 0.1

# Đổi giọng theo đoạn (detect_key_sections) — bài chuyển giọng giữa chừng thì mỗi đoạn dịch riêng
KEY_BLOCK_SECONDS = 2.0   # độ dài 1 khối khi dò giọng (điểm đổi giọng được dời về chỗ ngắt gần đó)
MELODY_KEY_WEIGHT = 3.0   # nốt giai điệu lạc giọng nặng gấp mấy lần nốt đệm (tai nghe rõ hơn)
KEY_CHANGE_COST = 10.0    # chi phí cố định mỗi lần đổi giọng (tính bằng "số nốt lạc" có trọng số)
KEY_JUMP_COST = 4.0       # + mỗi nửa cung cao độ bị "nhảy" ở chỗ đổi (dịch lệch 1–2 nửa cung = rẻ)

# Dịch quãng 8 theo đoạn cho giai điệu (melody_octave_shifts) — 0 đứng đầu để hoà thì giữ nguyên
OCTAVE_SHIFTS = (0, 12, -12, 24, -24)
FOLD_COST = 4.0           # 1 nốt giai điệu phải gập riêng (nhảy quãng 8 giữa câu)
SHIFT_CHANGE_COST = 3.0   # đổi mức dịch giữa 2 nốt liền nhau trong câu
PHRASE_BREAK_COST = 0.5   # đổi mức dịch ở chỗ nghỉ (hết câu)
PHRASE_GAP = 0.6          # khoảng lặng (giây) giữa 2 nốt giai điệu coi là hết câu
OFFSET_COST = 0.1         # mỗi quãng 8 dịch khỏi cao độ gốc, mỗi nốt


def build_scale_pitches(root_midi: int) -> list[int]:
    """
    Dựng danh sách 15 cao độ MIDI hợp lệ (2 quãng 8 âm giai trưởng + nốt bát độ cuối)
    bắt đầu từ root_midi. index 0 = nốt thấp nhất, index 14 = nốt cao nhất.
    """
    pitches = []
    for octave in range(2):
        for step in MAJOR_SCALE_STEPS:
            pitches.append(root_midi + 12 * octave + step)
    pitches.append(root_midi + 24)  # nốt bát độ cuối cùng, đủ 15 nốt
    return pitches


SKY_PITCHES = build_scale_pitches(SKY_LOW)  # C4 D4 ... C6 — cao độ của 15 phím trong game


def fold_into_range(pitch: int, low: int = SKY_LOW, high: int = SKY_HIGH) -> int:
    """Gập cao độ theo bội số quãng 8 cho tới khi nằm trong [low, high]."""
    while pitch < low:
        pitch += 12
    while pitch > high:
        pitch -= 12
    return pitch


def snap_to_scale(pitch: int, prev: int | None = None, toward: int | None = None) -> int:
    """
    Nắn 1 cao độ (đã nằm trong C4..C6) về nốt Đô trưởng kề bên.
    Nốt lạc giọng luôn cách đều 2 nốt kề (VD C# nằm giữa C và D), nên chọn theo ngữ cảnh:
      1. tránh trùng nốt trước (`prev`) / nốt sau (`toward`) → giai điệu không bị "đứng im"
         (VD F → G# → A: nắn G# về G thay vì A, khỏi thành A A)
      2. gần nốt sau hơn (nốt lướt thường "về" nốt kế tiếp)
      3. còn hoà → nốt dưới
    """
    if pitch % 12 in C_MAJOR_PCS:
        return pitch

    def cost(cand: int):
        repeats = (cand == prev) + (cand == toward)
        dist = abs(cand - toward) if toward is not None else 0
        return (repeats, dist, cand > pitch)

    return min((pitch - 1, pitch + 1), key=cost)


def pitch_to_index(pitch: int) -> int:
    """Cao độ thuộc lưới (C4..C6, Đô trưởng) → index 0..14 trong key_layout."""
    return SKY_PITCHES.index(pitch)


def note_name_to_midi(name: str) -> int:
    """VD: 'C4' -> 60, 'C#4' -> 61"""
    name = name.strip()
    i = 0
    while i < len(name) and (name[i].isalpha() or name[i] == "#"):
        i += 1
    note = name[:i].upper()
    octave = int(name[i:]) if i < len(name) else 4
    if note not in NOTE_NAMES:
        raise ValueError(f"Tên nốt không hợp lệ: {name}")
    return NOTE_NAMES.index(note) + (octave + 1) * 12


def midi_to_note_name(midi_note: int) -> str:
    """VD: 60 -> 'C4'"""
    return f"{NOTE_NAMES[midi_note % 12]}{midi_note // 12 - 1}"


# -----------------------------------------------------------------------------
# Đọc MIDI
# -----------------------------------------------------------------------------

def _build_tempo_map(mid: "mido.MidiFile") -> list[tuple[int, float, int]]:
    """
    Dựng bảng tempo [(tick bắt đầu, giây tương ứng, tempo)] từ mọi set_tempo
    trong file, để quy đổi tick → giây chính xác kể cả khi bài đổi tempo giữa chừng.
    """
    changes = []
    for track in mid.tracks:
        tick = 0
        for msg in track:
            tick += msg.time
            if msg.type == "set_tempo":
                changes.append((tick, msg.tempo))
    changes.sort(key=lambda c: c[0])

    segments = [(0, 0.0, 500000)]  # mặc định 120 BPM
    for tick, tempo in changes:
        seg_tick, seg_sec, seg_tempo = segments[-1]
        if tick == seg_tick:
            segments[-1] = (seg_tick, seg_sec, tempo)
            continue
        sec = seg_sec + mido.tick2second(tick - seg_tick, mid.ticks_per_beat, seg_tempo)
        segments.append((tick, sec, tempo))
    return segments


def _tick_to_seconds(tick: int, segments, ticks_per_beat: int, seg_ticks: list[int]) -> float:
    i = bisect.bisect_right(seg_ticks, tick) - 1
    seg_tick, seg_sec, tempo = segments[i]
    return seg_sec + mido.tick2second(tick - seg_tick, ticks_per_beat, tempo)


def extract_notes(mid: "mido.MidiFile", track_index: int | None = None) -> list[tuple[float, float, int]]:
    """Trả về danh sách nốt (start_sec, duration_sec, midi_note), đã sort theo start."""
    segments = _build_tempo_map(mid)
    seg_ticks = [s[0] for s in segments]
    tpb = mid.ticks_per_beat
    notes = []

    def add(start_tick: int, end_tick: int, note: int):
        start = _tick_to_seconds(start_tick, segments, tpb, seg_ticks)
        end = _tick_to_seconds(end_tick, segments, tpb, seg_ticks)
        notes.append((round(start, 4), max(end - start, MIN_NOTE_DURATION), note))

    for i, track in enumerate(mid.tracks):
        if track_index is not None and i != track_index:
            continue
        tick = 0
        open_notes: dict[tuple[int, int], int] = {}  # (channel, note) -> tick bắt đầu
        for msg in track:
            tick += msg.time
            if msg.type not in ("note_on", "note_off") or msg.channel == DRUM_CHANNEL:
                continue
            key = (msg.channel, msg.note)
            if msg.type == "note_on" and msg.velocity > 0:
                start_tick = open_notes.get(key)
                if start_tick is not None:
                    if start_tick == tick:
                        continue  # note_on trùng lặp cùng tick → bỏ bản sao
                    # Bấm lại nốt đang ngân (chưa có note_off) → kết thúc nốt cũ tại đây, không làm mất nốt
                    add(start_tick, tick, msg.note)
                open_notes[key] = tick
            elif key in open_notes:
                add(open_notes.pop(key), tick, msg.note)
        for (_channel, note), start_tick in open_notes.items():  # nốt không có note_off
            add(start_tick, max(tick, start_tick), note)

    notes.sort(key=lambda n: (n[0], n[2]))
    return notes


def list_tracks(midi_path: str) -> list[dict]:
    """Liệt kê các track có nốt nhạc: [{"index", "name", "notes"}] — dùng cho GUI."""
    return list_tracks_of(mido.MidiFile(midi_path))


def list_tracks_of(mid: "mido.MidiFile") -> list[dict]:
    """Như list_tracks, cho MidiFile đã mở (máy chủ đọc từ bytes: server/web_convert.py)."""
    result = []
    for i, track in enumerate(mid.tracks):
        count = sum(
            1 for msg in track
            if msg.type == "note_on" and msg.velocity > 0 and msg.channel != DRUM_CHANNEL
        )
        if count:
            result.append({"index": i, "name": (track.name or "").strip(), "notes": count})
    return result


def _keep_highest(notes: list[tuple[float, float, int]]) -> list[tuple[float, float, int]]:
    """Chỉ giữ giai điệu (xem melody_indices) — dùng cho tuỳ chọn "Chỉ lấy giai điệu"."""
    notes = sorted(notes, key=lambda n: (n[0], n[2]))
    return [notes[i] for i in sorted(melody_indices(notes))]


# -----------------------------------------------------------------------------
# Dịch giọng & ánh xạ vào lưới 15 phím
# -----------------------------------------------------------------------------

def melody_indices(notes: list[tuple[float, float, int]]) -> set[int]:
    """
    Ước lượng nốt giai điệu (index trong `notes`) kiểu "skyline", không chia tay trái / tay phải:
    mỗi lần bấm (các nốt bắt đầu lệch nhau < ONSET_TOLERANCE) lấy nốt CAO NHẤT, trừ khi lúc đó nốt
    giai điệu trước còn ngân thêm ≥ SKYLINE_HOLD và cao hơn → đó là nốt đệm chơi dưới nốt giai điệu
    đang giữ (tay trái đánh trong lúc tay phải giữ nốt), không phải giai điệu.
    Nốt giai điệu trước chỉ chồng một chút (legato) thì không chặn → giai điệu đi xuống vẫn được giữ.
    """
    order = sorted(range(len(notes)), key=lambda i: (notes[i][0], -notes[i][2]))
    melody: set[int] = set()
    held: list[tuple[float, int]] = []  # (lúc tắt, cao độ) của các nốt giai điệu có thể còn ngân
    k = 0
    while k < len(order):
        first = order[k]
        group_start = notes[first][0]
        top = first
        k += 1
        while k < len(order) and notes[order[k]][0] - group_start < ONSET_TOLERANCE:
            if notes[order[k]][2] > notes[top][2]:
                top = order[k]
            k += 1
        held = [h for h in held if h[0] - group_start >= SKYLINE_HOLD]
        if any(pitch > notes[top][2] for _end, pitch in held):
            continue
        melody.add(top)
        held.append((notes[top][0] + notes[top][1], notes[top][2]))
    return melody


def detect_transpose(notes: list[tuple[float, float, int]]) -> int:
    """
    Tìm số nửa cung T cần cộng vào mọi nốt để bài chơi đúng nhất trên lưới C4..C6 Đô trưởng.
    Tiêu chí (theo thứ tự ưu tiên):
      1. nhiều nốt thuộc Đô trưởng nhất sau khi dịch (đếm theo số nốt, không theo thời lượng
         để nốt bass/pad ngân dài không lấn át giai điệu)
      2. nhiều nốt GIAI ĐIỆU (xem melody_indices) nằm sẵn trong C4..C6 nhất
         → giai điệu không bị gập quãng 8 (bass/đệm bị gập thì đỡ "sai" hơn)
      3. nhiều nốt nói chung nằm trong C4..C6 nhất
      4. dịch ít nhất (giữ gần cao độ gốc)
    """
    if not notes:
        return 0
    top = melody_indices(notes)
    weight = [0] * 128      # số nốt theo cao độ
    weight_top = [0] * 128  # số nốt giai điệu theo cao độ
    for i, (_start, _duration, n) in enumerate(notes):
        weight[n] += 1
        weight_top[n] += i in top
    used = [p for p in range(128) if weight[p]]

    best_t, best_score = 0, None
    for t in TRANSPOSE_RANGE:
        in_key = sum(weight[p] for p in used if (p + t) % 12 in C_MAJOR_PCS)
        in_range = [p for p in used if SKY_LOW <= p + t <= SKY_HIGH]
        score = (in_key, sum(weight_top[p] for p in in_range), sum(weight[p] for p in in_range), -abs(t))
        if best_score is None or score > best_score:
            best_t, best_score = t, score
    return best_t


def detect_root_note(notes: list[tuple[float, float, int]]) -> str:
    """Root note (nốt sẽ rơi vào phím Y) ứng với khoảng dịch giọng tự dò."""
    return midi_to_note_name(SKY_LOW - detect_transpose(notes))


def _pc_distance(a: int, b: int) -> int:
    """Khoảng cách (nửa cung, 0..6) giữa 2 mức dịch giọng nếu được chọn quãng 8 gần nhau nhất."""
    d = (a - b) % 12
    return min(d, 12 - d)


def detect_key_sections(notes: list[tuple[float, float, int]], transpose: int | None = None,
                        melody: set[int] | None = None) -> list[tuple[float, int]]:
    """
    Bài chuyển giọng giữa chừng (J-pop hay nâng 1–2 nửa cung ở điệp khúc cuối...) mà chỉ dịch 1 mức
    cho cả bài thì cả đoạn sau thành lạc giọng → chia bài thành từng đoạn, mỗi đoạn dịch riêng.
      1. Chia bài thành khối ~KEY_BLOCK_SECONDS. Quy hoạch động chọn giọng (mức dịch theo 12 nửa cung)
         cho từng khối, tối thiểu: số nốt lạc giọng (giai điệu nặng MELODY_KEY_WEIGHT) + mỗi lần đổi
         giọng KEY_CHANGE_COST + KEY_JUMP_COST × số nửa cung cao độ bị lệch ở chỗ đổi. Nhờ vậy chuyển
         giọng thật (lệch 1–2 nửa cung, đổi cả loạt nốt) thì đổi, còn vài nốt thăng/giáng thoáng qua
         (sang giọng kề chỉ đỡ 1 nốt nhưng nhảy 5 nửa cung) thì không.
      2. Điểm đổi giọng dời trong 2 khối quanh chỗ đổi: ít nốt lạc nhất, hoà thì chọn khoảng lặng dài nhất.
      3. Quãng 8 của mỗi đoạn: gần mức dịch đoạn trước nhất (giai điệu không nhảy xa ở chỗ đổi).
    Trả về [(lúc bắt đầu đoạn, số nửa cung dịch)]. Không chuyển giọng → [(nốt đầu, transpose)].
    `transpose` = mức dịch cả bài (mặc định detect_transpose), `melody` = melody_indices(notes).
    """
    base = detect_transpose(notes) if transpose is None else transpose
    if not notes:
        return [(0.0, base)]
    melody = melody_indices(notes) if melody is None else melody
    weight = [MELODY_KEY_WEIGHT if i in melody else 1.0 for i in range(len(notes))]
    order = sorted(range(len(notes)), key=lambda i: (notes[i][0], notes[i][2]))

    def off(idxs, key: int) -> float:
        return sum(weight[i] for i in idxs if (notes[i][2] + key) % 12 not in C_MAJOR_PCS)

    blocks: list[list[int]] = []
    block_start = None
    for i in order:
        if block_start is None or notes[i][0] - block_start >= KEY_BLOCK_SECONDS:
            blocks.append([])
            block_start = notes[i][0]
        blocks[-1].append(i)

    home = base % 12
    keys = sorted(range(12), key=lambda k: (k != home, _pc_distance(k, home)))  # hoà → giữ giọng cả bài

    def change(a: int, b: int) -> float:
        return 0.0 if a == b else KEY_CHANGE_COST + KEY_JUMP_COST * _pc_distance(a, b)

    cost = {k: off(blocks[0], k) for k in keys}
    back: list[dict[int, int]] = []
    for block in blocks[1:]:
        new_cost, links = {}, {}
        for k in keys:
            prev = min(keys, key=lambda j: cost[j] + change(j, k))
            new_cost[k] = cost[prev] + change(prev, k) + off(block, k)
            links[k] = prev
        cost = new_cost
        back.append(links)
    k = min(keys, key=lambda j: cost[j])
    path = [k]
    for links in reversed(back):
        k = links[k]
        path.append(k)
    path.reverse()
    changes = [b for b in range(1, len(blocks)) if path[b] != path[b - 1]]
    if not changes:
        return [(notes[order[0]][0], base)]

    # Dời điểm đổi giọng: chỉ cắt ở lần bấm mới (cách lần bấm trước ≥ ONSET_TOLERANCE) → hợp âm không bị chia
    onsets = sorted({notes[i][0] for i in order})
    gap_before = {t: (t - p if p is not None else float("inf"))
                  for p, t in zip([None] + onsets[:-1], onsets)}
    sections = [(notes[order[0]][0], path[0])]
    for b in changes:
        old_key, new_key = path[b - 1], path[b]
        window = blocks[b - 1] + blocks[b]
        candidates = sorted({notes[i][0] for i in window
                             if notes[i][0] > sections[-1][0] and gap_before[notes[i][0]] >= ONSET_TOLERANCE})
        if not candidates:
            continue

        def cut_cost(cut: float):
            before = [i for i in window if notes[i][0] < cut]
            after = [i for i in window if notes[i][0] >= cut]
            return off(before, old_key) + off(after, new_key), -gap_before[cut]

        if new_key != sections[-1][1]:
            sections.append((min(candidates, key=cut_cost), new_key))
    if len(sections) == 1:
        return [(sections[0][0], base)]

    # Từ mức dịch theo 12 nửa cung → số nửa cung thật: đoạn giọng gốc dùng `base`, đoạn khác chọn quãng 8
    # gần đoạn trước nhất (lệch ±6 thì gần `base` hơn), không trôi quá 9 nửa cung khỏi `base`
    result = []
    prev_t = base
    for start, key in sections:
        if key == home and abs(prev_t - base) <= 6:
            t = base
        else:
            t = min((c for c in range(prev_t - 6, prev_t + 7) if c % 12 == key),
                    key=lambda c: (abs(c - prev_t), abs(c - base)))
            while abs(t - base) > 9:
                t -= 12 if t > base else -12
        result.append((start, t))
        prev_t = t
    return result


def _clashes_melody(start: float, pitch: int, melody: list[tuple[float, float, int]],
                    melody_starts: list[float], longest: float) -> bool:
    """Nốt (start, pitch) có chồng / sát (≤ CLASH_SEMITONES) / cao hơn nốt giai điệu đang ngân không."""
    lo = bisect.bisect_left(melody_starts, start - longest - ONSET_TOLERANCE)
    hi = bisect.bisect_right(melody_starts, start + ONSET_TOLERANCE)
    for m_start, m_end, m_pitch in melody[lo:hi]:
        if m_start - ONSET_TOLERANCE <= start < m_end and (abs(pitch - m_pitch) <= CLASH_SEMITONES
                                                             or pitch > m_pitch):
            return True
    return False


def melody_octave_shifts(seq: list[tuple[float, float, int]]) -> list[int]:
    """
    Chọn dịch quãng 8 cho TỪNG ĐOẠN giai điệu thay vì gập từng nốt riêng lẻ.
    seq = [(start, end, cao độ đã dịch giọng)] theo thời gian. Quy hoạch động trên các mức dịch
    OCTAVE_SHIFTS, tối thiểu: FOLD_COST cho mỗi nốt vẫn nằm ngoài C4..C6 (phải gập → giai điệu nhảy
    quãng 8) + chi phí đổi mức dịch giữa 2 nốt liền nhau (rẻ nếu có chỗ nghỉ ≥ PHRASE_GAP)
    + chút chi phí cho mức dịch khác 0 (giữ gần cao độ gốc).
    VD đoạn C4 B3 C4 G4 B3 → nâng cả đoạn thành C5 B4 C5 G5 B4 thay vì C4 B4 C4 G4 B4.
    """
    if not seq:
        return []

    def note_cost(pitch: int, shift: int) -> float:
        out = not SKY_LOW <= pitch + shift <= SKY_HIGH
        return (FOLD_COST if out else 0.0) + OFFSET_COST * abs(shift) / 12

    shifts = OCTAVE_SHIFTS
    cost = [note_cost(seq[0][2], s) for s in shifts]
    back: list[list[int]] = []
    for k in range(1, len(seq)):
        gap = seq[k][0] - seq[k - 1][1]
        change = PHRASE_BREAK_COST if gap >= PHRASE_GAP else SHIFT_CHANGE_COST
        new_cost, links = [], []
        for j, s in enumerate(shifts):
            prev = min(range(len(shifts)), key=lambda i: cost[i] + (0.0 if i == j else change))
            new_cost.append(cost[prev] + (0.0 if prev == j else change) + note_cost(seq[k][2], s))
            links.append(prev)
        cost = new_cost
        back.append(links)
    j = min(range(len(shifts)), key=lambda i: cost[i])
    path = [j]
    for links in reversed(back):
        j = links[j]
        path.append(j)
    path.reverse()
    return [shifts[j] for j in path]


def map_notes(notes: list[tuple[float, float, int]], transpose: int | list[tuple[float, int]],
              accomp: str = ACCOMP_SMART, melody_set: set[int] | None = None) -> tuple[list[tuple], dict]:
    """
    Dịch giọng + gập quãng 8 + nắn nốt lạc giọng → [(start, duration, index 0..14, flag, orig, đoạn)].
      transpose: số nửa cung dịch cả bài, hoặc danh sách đoạn [(lúc bắt đầu, số nửa cung)] của
        detect_key_sections (mỗi nốt dịch theo đoạn chứa lúc nó bắt đầu)
      flag: FLAG_SNAPPED (nốt lạc giọng đã bị nắn) / FLAG_FOLDED (bị gập quãng 8) / None
      orig: cao độ sau khi dịch giọng, trước khi gập/nắn — để trình sửa nốt cho biết nốt gốc
      đoạn: index đoạn giọng của nốt (0 khi chỉ có 1 mức dịch)
    accomp: cách xử lý nốt đệm ngoài tầm (ACCOMP_SMART / ACCOMP_FOLD / ACCOMP_DROP).
      Nốt giai điệu ngoài tầm thì luôn được gập (bỏ giai điệu là mất bài).
    melody_set: melody_indices(notes) nếu đã tính sẵn.
    Kèm thống kê {"folded", "snapped", "dropped": số nốt đệm bị bỏ}.
    """
    if accomp not in ACCOMP_MODES:
        raise ValueError(f"accomp phải là một trong {ACCOMP_MODES}")
    sections = [(float("-inf"), transpose)] if isinstance(transpose, int) else list(transpose)
    section_starts = [s[0] for s in sections]
    section = [max(bisect.bisect_right(section_starts, n[0]) - 1, 0) for n in notes]
    tp = [sections[k][1] for k in section]
    if melody_set is None:
        melody_set = melody_indices(notes)
    melody_order = sorted(melody_set, key=lambda i: (notes[i][0], notes[i][2]))
    phrase_shift = dict(zip(melody_order, melody_octave_shifts(
        [(notes[i][0], notes[i][0] + notes[i][1], notes[i][2] + tp[i]) for i in melody_order])))
    melody = sorted((notes[i][0], notes[i][0] + notes[i][1],
                     fold_into_range(notes[i][2] + tp[i] + phrase_shift[i])) for i in melody_order)
    melody_starts = [m[0] for m in melody]
    longest = max((m[1] - m[0] for m in melody), default=0.0)

    folded = snapped = dropped = 0
    shifted = []
    originals = []
    for i, (start, duration, n) in enumerate(notes):
        # Giai điệu: dịch theo cả đoạn trước, chỉ nốt nào vẫn ngoài tầm mới phải gập riêng
        p = n + tp[i] + phrase_shift.get(i, 0)
        q = fold_into_range(p)
        if q != p and i not in melody_set and accomp != ACCOMP_FOLD:
            if accomp == ACCOMP_DROP or _clashes_melody(start, q, melody, melody_starts, longest):
                dropped += 1
                continue
        folded += q != p
        shifted.append((start, duration, q))
        originals.append((p, section[i]))

    # Nốt giai điệu (cao nhất) ở thời điểm trước / sau — ngữ cảnh để nắn nốt lạc giọng.
    # Nốt trước lấy theo cao độ ĐÃ nắn (nếu nó cũng lạc giọng) để so trùng cho đúng.
    top_at: dict[float, int] = {}
    for start, _duration, p in shifted:
        top_at[start] = max(top_at.get(start, p), p)
    onsets = sorted(top_at)
    next_top = {onsets[k]: top_at[onsets[k + 1]] for k in range(len(onsets) - 1)}
    snapped_top: dict[float, int] = {}
    prev_top: dict[float, int] = {}
    for k, s in enumerate(onsets):
        prev = snapped_top[onsets[k - 1]] if k else None
        prev_top[s] = prev
        snapped_top[s] = snap_to_scale(top_at[s], prev, next_top.get(s))

    result = []
    for (start, duration, p), (orig, sec) in zip(shifted, originals):
        q = snap_to_scale(p, prev_top[start], next_top.get(start))
        snapped += q != p
        flag = FLAG_SNAPPED if q != p else FLAG_FOLDED if p != orig else None
        result.append((start, duration, pitch_to_index(q), flag, orig, sec))
    moved = sum(1 for s in phrase_shift.values() if s)
    return result, {"folded": folded, "snapped": snapped, "dropped": dropped, "phrase_shifted": moved}


def compress_long_gaps(mapped: list[tuple], factor: float = GAP_FACTOR,
                       min_limit: float = MIN_GAP_LIMIT) -> tuple[list[tuple], dict]:
    """
    Rút ngắn khoảng ngân dài giữa 2 lần bấm liền nhau: [(start, duration, ...)] → cùng dạng, start đã dời.
    Mỗi khoảng giữa 2 lần bấm (hợp âm = 1 lần) chia làm phần còn nốt ngân (theo duration gốc) và phần
    lặng. Phần ngân dài hơn giới hạn bị cắt về giới hạn; phần lặng giữ nguyên. Nốt cùng lần bấm dời chung.
    Trả về (mapped mới, {"gaps_shortened": số khoảng bị rút, "time_saved": số giây bớt được}).
    """
    stats = {"gaps_shortened": 0, "time_saved": 0.0}
    items = sorted(mapped, key=lambda m: m[0])
    steps: list[list[float]] = []  # [thời điểm bấm, lúc nốt ngân lâu nhất của lần bấm này tắt]
    step_of: list[int] = []
    for item in items:
        start, end = item[0], item[0] + item[1]
        if steps and start - steps[-1][0] < ONSET_TOLERANCE:
            steps[-1][1] = max(steps[-1][1], end)
        else:
            steps.append([start, end])
        step_of.append(len(steps) - 1)
    if len(steps) < 2:
        return items, stats

    iois = [b[0] - a[0] for a, b in zip(steps, steps[1:])]
    beats = [d for d in iois if d >= BEAT_MIN_IOI] or iois
    limit = max(factor * statistics.median(beats), min_limit)
    new_times = [steps[0][0]]
    sound_end = steps[0][1]
    for i, ioi in enumerate(iois):
        sound_end = max(sound_end, steps[i][1])  # nốt bấm từ trước mà còn ngân (VD bass giữ lâu) cũng tính
        sustained = min(ioi, max(0.0, sound_end - steps[i][0]))
        kept = min(sustained, limit)
        if sustained - kept > 1e-6:
            stats["gaps_shortened"] += 1
            stats["time_saved"] += sustained - kept
        new_times.append(new_times[-1] + kept + (ioi - sustained))

    out = [(item[0] + new_times[k] - steps[k][0], *item[1:]) for item, k in zip(items, step_of)]
    stats["time_saved"] = round(stats["time_saved"], 2)
    return out, stats


def build_events(mapped: list[tuple], speed: float = 1.0,
                 key_layout: list[str] = DEFAULT_KEY_LAYOUT) -> list[dict]:
    """
    Từ [(start, duration, index[, flag, orig])] → events của sheet:
      - gộp nốt cùng phím cách nhau < DEDUPE_WINDOW (VD 2 nốt hợp âm bị nắn/gập về cùng 1 phím)
      - mọi nốt thu về 1 lần nhấn ngắn (≤ TAP_DURATION) vì Sky không ngân nốt theo thời gian giữ phím
      - cùng phím được bấm lại sớm → cắt ngắn thêm để kịp nhả phím trước lần bấm mới
      - nốt bị nắn/gập được ghi thêm "flag" + "orig" (tên nốt gốc) để sửa tay trong app
    """
    rank = {FLAG_SNAPPED: 2, FLAG_FOLDED: 1, None: 0}
    by_key: dict[int, list[list]] = defaultdict(list)
    for item in sorted(mapped, key=lambda m: (m[0], m[2])):
        start, duration, idx = item[:3]
        flag, orig = (item[3], item[4]) if len(item) >= 5 else (None, None)
        start, end = start / speed, (start + duration) / speed
        lst = by_key[idx]
        if lst and start - lst[-1][0] < DEDUPE_WINDOW:
            prev = lst[-1]
            prev[1] = max(prev[1], end)
            # Gộp: có 1 nốt đúng sẵn ở phím này → phím đó không "lạc"; cả 2 đều bị cờ → giữ cờ nặng hơn
            if flag is None or prev[2] is None:
                prev[2] = prev[3] = None
            elif rank[flag] > rank[prev[2]]:
                prev[2], prev[3] = flag, orig
            continue
        lst.append([start, end, flag, orig])

    events = []
    for idx, lst in by_key.items():
        for k, (start, end, flag, orig) in enumerate(lst):
            end = min(end, start + TAP_DURATION)
            if k + 1 < len(lst):
                end = min(end, lst[k + 1][0] - RELEASE_GAP)
            duration = max(end - start, RELEASE_GAP)
            event = {"time": round(start, 4), "duration": round(duration, 4), "key": key_layout[idx]}
            if flag is not None:
                event["flag"] = flag
                event["orig"] = midi_to_note_name(orig)
            events.append(event)
    events.sort(key=lambda e: (e["time"], key_layout.index(e["key"])))
    return events


def convert_midi(
    midi_path: str,
    output_path: str,
    root_note_name: str = AUTO_ROOT,
    track_index: int | None = None,
    speed: float = 1.0,
    melody_only: bool = False,
    accomp: str = ACCOMP_SMART,
    compress_gaps: bool = True,
    key_changes: bool = True,
) -> dict:
    """
    Convert MIDI → sheet.json. accomp: cách xử lý nốt đệm ngoài tầm (xem map_notes).
    compress_gaps: rút ngắn khoảng ngân dài sau nốt dài (xem compress_long_gaps).
    key_changes: root auto thì dịch giọng theo từng đoạn khi bài chuyển giọng (xem detect_key_sections).
    Trả về tóm tắt {"output", "notes", "root_note", "transpose", "source_notes", "folded", "snapped"}.
    Ném ValueError nếu file không có nốt nào (hoặc sai track_index / root không hợp lệ).
    """
    if speed <= 0:
        raise ValueError("speed phải > 0")

    mid = mido.MidiFile(midi_path)
    notes = extract_notes(mid, track_index)
    if not notes:
        raise ValueError("Không tìm thấy nốt nhạc nào trong file MIDI (hoặc sai track index).")
    return convert_notes(notes, output_path, {"source_midi": Path(midi_path).name},
                         root_note_name, speed, melody_only, accomp, compress_gaps, key_changes)


def convert_notes(
    notes: list[tuple[float, float, int]],
    output_path: str,
    source: dict,
    root_note_name: str = AUTO_ROOT,
    speed: float = 1.0,
    melody_only: bool = False,
    accomp: str = ACCOMP_SMART,
    compress_gaps: bool = True,
    key_changes: bool = True,
) -> dict:
    """
    Danh sách nốt (start_sec, duration_sec, midi_note) → sheet.json. Dùng chung cho MIDI và
    bản nhạc MusicXML / ảnh / PDF (score_importer.py). `source` = field nguồn ghi vào sheet,
    VD {"source_midi": "bai.mid"}. Trả về tóm tắt như convert_midi.
    """
    output, summary = build_sheet(notes, source, root_note_name, speed, melody_only, accomp, compress_gaps,
                                  key_changes)
    Path(output_path).parent.mkdir(parents=True, exist_ok=True)
    Path(output_path).write_text(json.dumps(output, indent=2, ensure_ascii=False), encoding="utf-8")
    total = summary["source_notes"]
    print(f"Đã tạo sheet: {output_path} ({summary['notes']} nốt, root {summary['root_note']}, "
          f"dịch giọng {summary['transpose']:+d} nửa cung)")
    print(f"  Nốt phải gập quãng 8: {summary['folded']}/{total} ({summary['folded'] / total:.0%}) · "
          f"nốt lạc giọng bị nắn: {summary['snapped']}/{total} ({summary['snapped'] / total:.0%})")
    if summary["key_changes"]:
        print(f"  Bài chuyển giọng {summary['key_changes']} lần → dịch riêng từng đoạn: "
              + ", ".join(f"{fmt_seconds(k['time'])} {k['transpose']:+d}" for k in output["key_changes"]))
    if summary["dropped"]:
        print(f"  Bỏ {summary['dropped']} nốt đệm ngoài tầm (chạm giai điệu / chế độ bỏ)")
    if summary["gaps_shortened"]:
        print(f"  Rút ngắn {summary['gaps_shortened']} khoảng ngân dài sau nốt dài "
              f"(bớt {summary['time_saved']:g}s)")
    return {"output": str(output_path), **summary}


def build_sheet(
    notes: list[tuple[float, float, int]],
    source: dict,
    root_note_name: str = AUTO_ROOT,
    speed: float = 1.0,
    melody_only: bool = False,
    accomp: str = ACCOMP_SMART,
    compress_gaps: bool = True,
    key_changes: bool = True,
) -> tuple[dict, dict]:
    """
    Phần tính của convert_notes, không ghi file: → (sheet dict, tóm tắt {"notes", "root_note", "transpose",
    "source_notes", "folded", "snapped", "dropped", "phrase_shifted", "gaps_shortened", "time_saved",
    "key_changes": số lần đổi giọng}).
    key_changes (chỉ khi root auto): bài chuyển giọng thì mỗi đoạn dịch riêng (detect_key_sections) →
    sheet có thêm "key_changes": [{"time", "transpose", "root_note"}] (time theo thời gian phát).
    "transpose" / "root_note" của sheet = mức dịch của đoạn dài nhất (nhiều nốt nhất).
    Máy chủ dùng hàm này để convert trên web (server/web_convert.py).
    """
    if speed <= 0:
        raise ValueError("speed phải > 0")
    notes = sorted(notes, key=lambda n: (n[0], n[2]))
    if not notes:
        raise ValueError("Không có nốt nhạc nào để convert.")

    if melody_only:
        notes = _keep_highest(notes)

    melody = melody_indices(notes)
    if not root_note_name or root_note_name.strip().lower() == AUTO_ROOT:
        transpose = detect_transpose(notes)
        sections = detect_key_sections(notes, transpose, melody) if key_changes else [(notes[0][0], transpose)]
    else:
        transpose = SKY_LOW - note_name_to_midi(root_note_name)
        sections = [(notes[0][0], transpose)]

    mapped, stats = map_notes(notes, sections, accomp, melody)
    if len(sections) > 1:
        sizes = defaultdict(int)
        for item in mapped:
            sizes[item[5]] += 1
        transpose = sections[max(range(len(sections)), key=lambda k: sizes[k])][1]
    root_note_name = midi_to_note_name(SKY_LOW - transpose)
    gap_stats = {"gaps_shortened": 0, "time_saved": 0.0}
    if compress_gaps:
        mapped, gap_stats = compress_long_gaps(mapped)
        gap_stats["time_saved"] = round(gap_stats["time_saved"] / speed, 2)  # tính theo thời gian phát
    sheet_events = build_events(mapped, speed)

    output = {
        **source,
        "root_note": root_note_name,
        "transpose": transpose,
        "key_layout": DEFAULT_KEY_LAYOUT,
        "events": sheet_events,
    }
    if len(sections) > 1:
        # Lúc đổi giọng theo thời gian phát: nốt đầu tiên của đoạn (đã rút khoảng ngân, chia tốc độ)
        first = {}
        for item in mapped:
            first[item[5]] = min(first.get(item[5], item[0]), item[0])
        output["key_changes"] = [{"time": round(first[k] / speed, 4), "transpose": t,
                                  "root_note": midi_to_note_name(SKY_LOW - t)}
                                 for k, (_start, t) in enumerate(sections) if k in first]
    return output, {"notes": len(sheet_events), "root_note": root_note_name, "transpose": transpose,
                    "source_notes": len(notes), "key_changes": max(len(output.get("key_changes", [])) - 1, 0),
                    **stats, **gap_stats}


def fmt_seconds(sec: float) -> str:
    """Giây → m:ss."""
    return f"{int(sec // 60)}:{int(sec % 60):02d}"


def add_accomp_argument(parser: argparse.ArgumentParser):
    parser.add_argument("--accomp", choices=ACCOMP_MODES, default=ACCOMP_SMART,
                        help="Nốt đệm ngoài tầm C4..C6: smart = gập nhưng bỏ nốt chạm giai điệu (mặc định), "
                             "fold = gập hết, drop = bỏ hết")
    parser.add_argument("--keep-gaps", action="store_true",
                        help="Giữ nguyên khoảng ngân sau nốt dài (mặc định: rút ngắn cho đỡ ngắt quãng)")
    parser.add_argument("--one-key", action="store_true",
                        help="Dịch cả bài theo 1 giọng (mặc định: bài chuyển giọng thì dịch riêng từng đoạn)")


def main():
    parser = argparse.ArgumentParser(description="Convert file MIDI thành sheet cho Sky auto player")
    parser.add_argument("midi_file", help="Đường dẫn file .mid")
    parser.add_argument("-o", "--output", default=None, help="Đường dẫn file sheet.json xuất ra")
    parser.add_argument("--root", default=AUTO_ROOT,
                        help="Nốt sẽ rơi vào phím Y, VD C4 / G3 (mặc định: auto = tự dò giọng và quãng 8)")
    parser.add_argument("--track", type=int, default=None, help="Chỉ lấy 1 track cụ thể (index)")
    parser.add_argument("--speed", type=float, default=1.0, help="Hệ số tốc độ phát (2.0 = nhanh gấp đôi)")
    parser.add_argument("--melody-only", action="store_true",
                        help="Chỉ giữ giai điệu (tay phải), bỏ bass/hợp âm")
    add_accomp_argument(parser)
    args = parser.parse_args()

    output = args.output or str(Path("sheets") / (Path(args.midi_file).stem + ".json"))
    try:
        convert_midi(args.midi_file, output, args.root, args.track, args.speed, args.melody_only, args.accomp,
                     not args.keep_gaps, not args.one_key)
    except (OSError, ValueError) as exc:
        print(f"Lỗi: {exc}")
        sys.exit(1)


if __name__ == "__main__":
    main()

---
name: midi-analysis
description: "Phân tích cấu trúc MIDI, thiết kế/cải thiện thuật toán quantize 15 nốt Sky, xử lý tempo change, multi-track, auto root note detection. Dùng khi sky-converter cần hiểu sâu file MIDI, cải thiện midi_converter.py, hoặc giải quyết vấn đề ánh xạ nốt bị phô."
---

## Sky 15-nốt Grid — Kiến thức cốt lõi

```
Layout phím (cao → thấp):   Y  U  I  O  P    ← index 0-4 trong DEFAULT_KEY_LAYOUT
                             H  J  K  L  ;    ← index 5-9
                             N  M  ,  .  /    ← index 10-14
```

`build_scale_pitches(root_midi)` tạo danh sách **tăng dần** (thấp → cao):
- 7 nốt quãng 8 đầu: root, root+2, root+4, root+5, root+7, root+9, root+11
- 7 nốt quãng 8 hai: root+12, ..., root+23
- 1 nốt bát độ cuối: root+24 → tổng 15 nốt

Key layout và scale đều đánh số thấp→cao (index 0 = `y` = C4, 14 = `/` = C6) → map thẳng, không đảo.
Cao độ trong game cố định (`SKY_PITCHES` = C4..C6 Đô trưởng); "root" chỉ là cách dịch giọng bài vào lưới.

## Phân tích MIDI — Checklist

**Trước khi convert:**
1. Đếm số track và nốt mỗi track: `[msg for msg in track if msg.type in ('note_on','note_off')]`
2. Tìm range pitch: min/max MIDI note number → xác định bao nhiêu quãng 8
3. Phát hiện tempo change events: `msg.type == 'set_tempo'`
4. Kiểm tra orphan notes: note_on không có note_off tương ứng

Tempo change đã được xử lý bằng tempo map (`_build_tempo_map` / `_tick_to_seconds`).

## Dịch giọng (thay cho "chọn root")

`detect_transpose(notes)` thử mọi T trong -60..60 nửa cung, chấm điểm theo thứ tự:
1. số nốt thuộc Đô trưởng sau khi dịch (đếm theo nốt, không theo thời lượng)
2. số nốt giai điệu (nốt cao nhất mỗi thời điểm) nằm trong C4..C6
3. số nốt nói chung nằm trong C4..C6
4. |T| nhỏ nhất

Root truyền tay = nốt rơi vào phím Y → T = 60 - root (ép giọng + quãng 8 cố định).

## Ánh xạ nốt

- `fold_into_range`: nốt ngoài C4..C6 gập theo quãng 8 vào trong lưới
- `snap_to_scale(pitch, prev, toward)`: nốt lạc giọng (cách đều 2 nốt kề) → tránh trùng nốt trước/sau,
  rồi gần nốt kế tiếp, rồi nốt dưới
- `build_events`: gộp cùng phím trong 30ms, cắt nốt giữ phím đè lên lần bấm kế (chừa 20ms nhả phím)
- Thống kê `folded` / `snapped` trả về trong summary — `snapped` cao (>15%) nghĩa là bài nhiều nốt
  ngoài giọng (chromatic) hoặc đang gộp nhiều bè → gợi ý "Chỉ lấy giai điệu" / chọn 1 track

## Kiểm tra hồi quy

Dựng MIDI từ các sheet cộng đồng trong `sheets/` (đã đúng phím), dịch giọng ngẫu nhiên (kể cả ±2 quãng 8),
convert lại rồi so phím theo thời điểm (±20ms) → phải khớp ~100%.

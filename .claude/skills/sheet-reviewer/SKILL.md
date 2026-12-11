---
name: sheet-reviewer
description: "Đánh giá chất lượng sheet JSON Sky: xác minh ánh xạ phím (key layout), note coverage, timing anomaly, chord safety, duration floor. Dùng khi sky-qa cần phân tích sâu sheet.json hoặc verify output pipeline convert."
---

## Đọc Sheet JSON

```json
{
  "source_midi": "ten_bai.mid",
  "root_note": "C4",
  "key_layout": [...15 phím, cao→thấp...],
  "events": [
    {"time": 0.5, "duration": 0.3, "key": "y"},
    ...
  ]
}
```
`time` và `duration` đơn vị giây, tuyệt đối từ lúc bắt đầu phát.

## Checklist Review

### 1. Key Layout Verification

Lưu ý: DEFAULT_KEY_LAYOUT trong code đánh số **cao → thấp** (index 0 = `y` = nốt cao nhất):
```
index:  0  1  2  3  4  |  5  6  7  8  9  |  10  11  12  13  14
key:    y  u  i  o  p  |  h  j  k  l  ;  |   n   m   ,   .   /
pitch: ←─────────────────────────────────────────────────────→ (cao → thấp)
```
Nốt thấp nhất (root = C4) → phím `/`, nốt cao nhất (C6) → phím `y`.

**Kiểm tra:** Chạy qua events, thống kê distribution phím. Nếu 80%+ events dùng ≤5 phím → có thể root note không phù hợp với bài.

### 2. Note Coverage

```python
# Pseudo-check:
total_midi_notes = count(note_on với velocity > 0)
sheet_events = len(events)
miss_rate = 1 - sheet_events / total_midi_notes
# miss_rate > 30%: WARNING — xem lại root note hoặc track selection
```

### 3. Timing Anomaly

**Kiểm tra collision:** Cùng phím, keyDown trước khi keyUp của lần trước:
```python
for i, e in enumerate(events):
    same_key = [x for x in events[i+1:i+10] if x["key"] == e["key"]]
    if same_key and same_key[0]["time"] < e["time"] + e["duration"]:
        # WARNING: overlap trên phím e["key"]
```

**Kiểm tra interval nhỏ:** Events liên tiếp cách nhau < 50ms → chord hoặc rapid run → kiểm tra chord miss.

**Duration floor:** `min(duration) >= 0.05` — đã clamp trong converter, verify không có exception.

### 4. Chord Safety

Events cùng timestamp (tolerance ±5ms) = chord. Kiểm tra:
- Không có 2 keyDown cùng phím trong chord (duplicate)
- Số phím đồng thời: ≤3 là safe, 4-5 là có thể, >5 là WARNING

### 5. Bài dài

- `max(event["time"] + event["duration"])` = tổng thời lượng bài
- Nếu > 120s: flag cho player-team về timing drift risk

## Kết quả Báo cáo

```
[CRITICAL] Key layout sai → bài chơi sẽ lệch tông hoàn toàn
[CRITICAL] Events overlap trên phím X tại t=2.35s → miss note chắc chắn
[WARNING]  Miss rate 35% → root note C4 có thể không phù hợp, thử G3
[WARNING]  Bài dài 185s → kiểm tra timing drift khi test thực tế
[OK]       Duration floor ✓, chord safety ✓, note coverage 72%
```

---
name: orchestrate-sky
description: "Điều phối team agent cho dự án Sky Auto Player (D:\\my_project\\sky_tool). Dùng khi nhận BẤT KỲ yêu cầu nào liên quan sky_tool: 'convert MIDI', 'chuyển đổi', 'phát nhạc', 'debug timing', 'phím bị miss', 'quantize', 'root note', 'sheet JSON', 'pydirectinput', 'thêm tính năng', 'sửa lỗi', 'chạy lại', 'cải thiện', 'test lại', 'bài bị phô'. Cả yêu cầu mới lẫn tiếp nối công việc cũ."
---

## Team & Thực thi

**Chế độ:** Agent Team — Pipeline pattern  
**Team:** `sky-converter` → `sky-qa` → (feedback loop) và `sky-player` → `sky-qa`

| Agent | Skill | Nhiệm vụ |
|-------|-------|----------|
| sky-converter | midi-analysis | Chuyển đổi MIDI, cải thiện quantize |
| sky-player | timing-debug | Debug timing/input, cải thiện player |
| sky-qa | sheet-reviewer | Review chất lượng output, phát hiện bug |

## Phase 0: Kiểm tra Context

Trước khi làm bất cứ gì, kiểm tra:

```
D:\my_project\sky_tool\_workspace\ có tồn tại không?
```

- **Không có `_workspace/`** → Lần đầu chạy, bắt đầu từ Phase 1
- **Có `_workspace/`** + user yêu cầu tinh chỉnh/chạy lại → **Partial rerun**: đọc output cũ, chỉ chạy lại agent liên quan
- **Có `_workspace/`** + user cung cấp file MIDI mới → **New run**: đổi tên `_workspace/` thành `_workspace_prev/`, bắt đầu mới

## Phase 1: Phân tích Yêu cầu

Phân loại yêu cầu vào 1 trong 4 workflow:

| Workflow | Dấu hiệu | Agent chính |
|----------|----------|-------------|
| **Convert** | Có file .mid, muốn tạo sheet | sky-converter + sky-qa |
| **Debug Player** | Timing sai, phím miss, input không vào game | sky-player + sky-qa |
| **Feature** | Thêm tính năng mới (auto root, GUI, multi-track...) | converter/player tùy loại + sky-qa |
| **QA-only** | Review sheet có sẵn, kiểm tra code | sky-qa |

Nếu yêu cầu chưa rõ → hỏi user: file MIDI ở đâu? Root note muốn dùng? Vấn đề cụ thể gặp phải?

## Phase 2: Thành lập Team & Task

```
TeamCreate: sky-tool-team
Members: sky-converter, sky-player, sky-qa
```

**Convert workflow:**
```
Task 1: sky-converter — Convert file MIDI, tạo sheet JSON tại _workspace/
Task 2: sky-qa — Review sheet từ Task 1 [depends: Task 1]
Task 3: sky-converter — Tinh chỉnh nếu QA báo CRITICAL [depends: Task 2, conditional]
```

**Debug Player workflow:**
```
Task 1: sky-player — Phân tích vấn đề, đề xuất fix cho player.py
Task 2: sky-qa — Review logic thay đổi [depends: Task 1]
```

**Feature workflow:**
```
Task 1: (converter hoặc player tùy tính năng) — Implement
Task 2: sky-qa — Review implementation [depends: Task 1]
```

## Phase 3: Thực thi

- Agent nhận task → đọc file liên quan → làm việc với skill tương ứng
- Truyền dữ liệu qua **file** (`_workspace/`) cho output lớn, **SendMessage** cho trao đổi nhanh
- sky-qa luôn chạy sau khi converter hoặc player hoàn thành 1 chu kỳ
- Nếu sky-qa báo CRITICAL → vòng lặp sửa: converter/player nhận feedback, sửa, qa review lại (tối đa 2 vòng)

**Cấu trúc `_workspace/`:**
```
_workspace/
├── 01_converter_sheet.json     ← output từ sky-converter
├── 01_qa_report.md             ← báo cáo từ sky-qa
└── 02_converter_sheet.json     ← version sau khi sửa (nếu có)
```

## Phase 4: Tổng hợp & Báo cáo

Tổng hợp từ tất cả agents:
1. **Kết quả chính:** file sheet.json cuối cùng / code đã cập nhật
2. **Báo cáo QA:** tóm tắt [CRITICAL]/[WARNING]/[OK]
3. **Cần test thực tế:** liệt kê những gì chỉ verify được khi chạy game thực
4. **Đề xuất tiếp theo:** từ `CLAUDE.md > Việc tiếp theo`

## Xử lý Lỗi

- Agent không phản hồi sau 2 phút → tiến hành không có kết quả của agent đó, ghi rõ trong báo cáo
- Dữ liệu mâu thuẫn giữa agents → giữ cả hai phiên bản, ghi nguồn, để user quyết định
- File MIDI không tìm thấy → hỏi user đường dẫn chính xác, không đoán

## Lưu ý Quan trọng

- **Không tự xác nhận hoạt động trong game** — Sky auto player chỉ verify được khi có game thực
- Mọi thay đổi code đều ghi vào file trực tiếp (`midi_converter.py`, `player.py`)
- Comment, docstring, CLI message viết **tiếng Việt** (convention của project)
- Test thực tế: `python main.py convert <file.mid>` → xem output, sau đó `python main.py play sheets/<file>.json --delay 5`

## Test Scenarios

**Scenario 1 — Convert cơ bản:**
> "Convert file simple_song.mid thành sheet, dùng root C4"
→ sky-converter tạo sheet, sky-qa kiểm tra coverage và key layout, báo cáo tổng hợp

**Scenario 2 — Debug input:**
> "Chạy player.py nhưng phím không vào game Sky"
→ sky-player chạy timing-debug checklist, đề xuất fix (quyền admin, PAUSE=0, chord delay)

**Scenario 3 — Cải thiện quantize:**
> "Bài bị phô quá, muốn thêm auto-detect root note"
→ sky-converter đọc midi-analysis skill, implement --auto-root, sky-qa verify logic

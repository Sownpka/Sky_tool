---
name: timing-debug
description: "Debug timing phát nhạc trong game Sky, chẩn đoán pydirectinput DirectInput delivery, xử lý chord miss phím, timing drift bài dài và ESC hotkey. Dùng khi sky-player cần diagnose hoặc sửa player.py hoặc bất kỳ vấn đề timing/input nào."
---

## Tại sao pydirectinput?

Sky (Unity PC) dùng DirectInput để đọc bàn phím — không nhận `WM_KEYDOWN`/`PostMessage` thông thường mà `pyautogui` và `keyboard.press` gửi. `pydirectinput` gửi scan code qua `SendInput` với flag `KEYEVENTF_SCANCODE`, là cách duy nhất đáng tin cậy.

**Checklist khi input không vào game:**
1. Chạy terminal **as Administrator** (pydirectinput cần quyền này với nhiều game)
2. Cửa sổ Sky phải đang **focus** (foreground) — không minimize, không click ra ngoài
3. Thử `pydirectinput.keyPress("y")` một lần đơn lẻ trước khi test cả bài
4. Kiểm tra Sky có đang ở màn hình "đang chơi nhạc cụ" (instrument screen) không

## Timing Architecture

```python
# Cách hoạt động hiện tại:
actions = [(t, "down/up", key), ...]  # sorted by time
start_wall = time.perf_counter()

for t, kind, key in actions:
    target = start_wall + t
    while True:
        remaining = target - time.perf_counter()
        if remaining <= 0: break
        time.sleep(min(remaining, 0.01))  # spin-wait 10ms
    pydirectinput.keyDown(key) / keyUp(key)
```

**Ưu điểm:** Không tích lũy drift — mỗi event target đều absolute từ start_wall.
**Hạn chế:** Sleep 10ms có thể overshoot 2-5ms trên Windows (scheduler resolution ~15ms).

## Diagnose Timing Drift

**Bài dài >2 phút:** Nếu user báo bài bị "chậm dần" hoặc "nhanh dần" về cuối:
1. Drift hiện tại không đáng kể vì dùng absolute scheduling (không cộng dồn)
2. Nếu vẫn drift: khả năng cao do `get_tempo()` trong converter không đúng (xem midi-analysis skill)
3. Thêm log để verify: in `actual_elapsed - expected_time` sau mỗi 100 events

## Chord Miss Phím

**Dấu hiệu:** Một số phím trong chord không âm thanh khi bấm cùng lúc.

**Nguyên nhân:** `pydirectinput.keyDown` gọi liên tiếp trong vòng lặp không có gap, game có thể miss scan code thứ 2 trở đi nếu buffer xử lý chưa kịp.

**Fix:**
```python
# Trong play_sheet(), khi xử lý nhiều "down" events cùng timestamp:
same_time_downs = [a for a in actions if a[0] == t and a[1] == "down"]
for _, _, key in same_time_downs:
    pydirectinput.keyDown(key)
    time.sleep(0.002)  # 2ms gap giữa các phím trong chord
```

## ESC Hotkey

`keyboard.wait("esc")` hoạt động globally (kể cả khi Sky đang focus) vì `keyboard` hook vào kernel-level keyboard driver. Nếu ESC không dừng được:
1. Kiểm tra quyền admin (keyboard lib cũng cần trên một số Windows config)
2. Thay bằng `keyboard.add_hotkey('esc', _stop_flag.set)` + `keyboard.wait()` — non-blocking
3. Fallback: hướng dẫn user Ctrl+C trong terminal

## Windows Scheduler Resolution

Windows mặc định timer resolution 15.625ms — `time.sleep(0.001)` thực ra sleep ~15ms. Fix:
```python
import ctypes
ctypes.windll.winmm.timeBeginPeriod(1)  # set 1ms resolution
# ... play ...
ctypes.windll.winmm.timeEndPeriod(1)   # restore sau khi xong
```
Thêm vào `play_sheet()` nếu timing không đủ chính xác.

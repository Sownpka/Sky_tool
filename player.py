"""
player.py
---------
Đọc file sheet.json (do midi_converter.py / sky_importer.py tạo ra) và tự động
bấm phím theo đúng timing để chơi nhạc trong game Sky: Children of the Light (PC).

Dùng pydirectinput thay vì pyautogui/keyboard.press vì nhiều game Unity
(bao gồm Sky) chỉ nhận input giả lập kiểu DirectInput (scan code) chứ
không nhận SendMessage/PostMessage thông thường.

Cách dùng:
    python player.py sheets/ten_bai_hat.json
    python player.py sheets/ten_bai_hat.json --delay 5   # đếm ngược 5s trước khi phát
    python player.py sheets/ten_bai_hat.json --loop       # lặp lại liên tục
    python player.py sheets/ten_bai_hat.json --speed 0.8  # phát chậm lại 80%

Nhấn ESC bất cứ lúc nào để dừng ngay lập tức (hotkey toàn cục, hoạt động
kể cả khi cửa sổ game đang được focus).
Chỉ gửi phím khi cửa sổ Sky đang được chọn (sky_window): chuyển sang cửa sổ khác thì
tạm dừng, quay lại game thì phát tiếp. Tắt bằng --any-window.
"""

import argparse
import json
import sys
import threading
import time
from pathlib import Path
from typing import Callable

import sky_window

# Console/pipe không phải UTF-8 (cp1252...) sẽ crash khi print tiếng Việt → thay ký tự lỗi thay vì crash
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(errors="replace")
    except AttributeError:  # stream là None (bản .exe không console) hoặc không hỗ trợ
        pass

try:
    import pydirectinput
    import keyboard
except ImportError:
    print("Thiếu thư viện. Chạy: pip install -r requirements.txt")
    sys.exit(1)

pydirectinput.PAUSE = 0  # tắt delay mặc định giữa các lệnh, ta tự quản lý timing

_stop_flag = threading.Event()

MIN_SPEED, MAX_SPEED = 0.1, 4.0
_speed = 1.0     # tốc độ hiện tại — đổi được khi đang phát (set_speed), vòng phát đọc lại liên tục
_position = 0.0  # vị trí trong bài (giây, theo thời gian của sheet) của lần phát hiện tại
GUARD_POLL = 0.05  # đang tạm dừng chờ cửa sổ game: kiểm tra lại mỗi 50ms

# Callback nhận sự kiện khi phát: (loại, dữ liệu)
#   ("start", perf_counter lúc bắt đầu vòng phát)  — mỗi lần bắt đầu (kể cả khi --loop)
#   ("down", key) / ("up", key)
#   ("paused", None) / ("resumed", None) — can_send() báo không được gửi phím / được gửi lại
EventCallback = Callable[[str, object], None]


def stop():
    """Yêu cầu dừng phát (an toàn khi gọi từ bất kỳ thread nào)."""
    _stop_flag.set()


def set_speed(speed: float) -> float:
    """Đổi tốc độ phát (kể cả khi đang phát, áp dụng ngay, không lệch nhịp). Trả về tốc độ đã kẹp."""
    global _speed
    _speed = min(max(float(speed), MIN_SPEED), MAX_SPEED)
    return _speed


def get_speed() -> float:
    return _speed


def position() -> float:
    """Vị trí đang phát trong bài (giây theo sheet, chưa chia tốc độ) — cho thanh tiến độ."""
    return _position


def reset_stop():
    _stop_flag.clear()


def is_stopped() -> bool:
    return _stop_flag.is_set()


def _listen_for_stop():
    keyboard.wait("esc")
    _stop_flag.set()
    print("\n[ESC] Đã dừng phát nhạc.")


def load_sheet(path: str) -> list[dict]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    events = data.get("events", [])
    if not events:
        raise ValueError("Sheet rỗng, không có nốt nào để phát.")
    return events


def sheet_duration(events: list[dict]) -> float:
    """Tổng thời lượng bài (giây) = thời điểm nhả phím muộn nhất."""
    return max((e["time"] + e["duration"] for e in events), default=0.0)


def sheet_info(path: str | Path) -> dict:
    """Thông tin tóm tắt của 1 sheet để hiển thị trong thư viện."""
    path = Path(path)
    data = json.loads(path.read_text(encoding="utf-8"))
    events = data.get("events", [])
    return {
        "path": str(path),
        "title": path.stem,
        "source": (data.get("source_midi") or data.get("source_score") or data.get("source_eop")
                   or data.get("source_sky") or ""),
        "root_note": data.get("root_note"),
        "notes": len(events),
        "duration": sheet_duration(events),
        "flagged": sum(1 for e in events if e.get("flag") == "snapped"),  # nốt lạc giọng chưa sửa
        # Số bài trên thư viện cộng đồng nếu tải từ đó (community_client) — thích ở Thư viện gửi lên máy chủ
        "community_id": data["source_community"] if isinstance(data.get("source_community"), int) else None,
    }


def play_sheet(
    events: list[dict],
    loop: bool = False,
    speed: float = 1.0,
    on_event: EventCallback | None = None,
    press: Callable[[str], None] | None = None,
    release: Callable[[str], None] | None = None,
    can_send: Callable[[], bool] | None = None,
):
    """
    Phát sheet. Hàm chặn (blocking) cho tới khi phát xong hoặc bị stop().
    speed: 1.0 = đúng tốc độ, 0.5 = chậm một nửa, 2.0 = nhanh gấp đôi; đổi giữa chừng bằng set_speed().
    press/release: hàm bấm/nhả phím — mặc định gửi phím vào game bằng pydirectinput;
    chế độ nghe thử truyền hàm phát âm thanh vào đây thay thế.
    can_send: hàm kiểm tra có được gửi phím không (vd sky_window.is_sky_foreground). Trả False →
    nhả hết phím, dừng đồng hồ bài ("paused") và chờ; True lại → phát tiếp đúng chỗ ("resumed").
    Luôn nhả tất cả phím đang giữ trước khi thoát để tránh kẹt phím trong game.

    Đồng hồ tính theo thời gian của bài: mỗi vòng cộng (thời gian thật trôi qua × tốc độ hiện tại),
    nên đổi tốc độ hay tạm dừng giữa chừng không làm lệch các nốt phía sau.
    """
    global _position
    if speed <= 0:
        raise ValueError("speed phải > 0")
    set_speed(speed)
    if press is None and release is None:
        press, release = pydirectinput.keyDown, pydirectinput.keyUp
    press = press or (lambda _k: None)
    release = release or (lambda _k: None)

    # Build danh sách hành động (press / release) đã sort theo thời gian trong bài.
    # "up" sort trước "down" ở cùng timestamp để nốt lặp lại liên tiếp không bị nuốt.
    actions = []
    for e in events:
        actions.append((e["time"], 1, e["key"]))
        actions.append((e["time"] + e["duration"], 0, e["key"]))
    actions.sort(key=lambda a: (a[0], a[1]))

    held: dict[str, int] = {}  # key -> số nốt đang giữ phím đó (hợp âm/chồng nốt)
    clock = {"song": 0.0, "wall": time.perf_counter(), "paused": False}

    def emit(kind, data):
        if on_event is not None:
            on_event(kind, data)

    def tick():
        global _position
        now = time.perf_counter()
        if not clock["paused"]:
            clock["song"] += (now - clock["wall"]) * _speed
            _position = clock["song"]
        clock["wall"] = now

    def release_all():
        for key in list(held):
            release(key)
            emit("up", key)
        held.clear()

    def guard_ok() -> bool:
        """Kiểm tra can_send; không được thì tạm dừng tới khi được (hoặc bị stop) → False nếu bị stop."""
        if can_send is None or can_send():
            return not _stop_flag.is_set()
        tick()
        clock["paused"] = True
        release_all()
        emit("paused", None)
        while not can_send():
            if _stop_flag.is_set():
                return False
            time.sleep(GUARD_POLL)
        tick()
        clock["paused"] = False
        emit("resumed", None)
        return not _stop_flag.is_set()

    try:
        while True:
            clock.update(song=0.0, wall=time.perf_counter(), paused=False)
            _position = 0.0
            emit("start", clock["wall"])
            for t, is_down, key in actions:
                while True:
                    if not guard_ok():
                        return
                    tick()
                    remaining = (t - clock["song"]) / _speed  # giây thật còn phải chờ
                    if remaining <= 0:
                        break
                    time.sleep(min(remaining, 0.01))
                if is_down:
                    if held.get(key, 0) > 0:
                        # Phím đang giữ từ nốt trước → nhả ra bấm lại để game phát nốt mới
                        release(key)
                    press(key)
                    emit("down", key)
                    held[key] = held.get(key, 0) + 1
                else:
                    count = held.get(key, 0)
                    if count <= 1:
                        held.pop(key, None)
                        if count == 1:
                            release(key)
                            emit("up", key)
                    else:
                        held[key] = count - 1
            if not loop or _stop_flag.is_set():
                break
            print("Phát lại từ đầu (--loop)... nhấn ESC để dừng.")
    finally:
        release_all()


def countdown(seconds: int):
    print(f"Chuẩn bị phát sau {seconds}s — hãy chuyển sang cửa sổ game Sky ngay bây giờ!")
    for i in range(seconds, 0, -1):
        print(f"  {i}...")
        time.sleep(1)


def main():
    parser = argparse.ArgumentParser(description="Tự động chơi nhạc trong Sky: CotL từ file sheet.json")
    parser.add_argument("sheet_file", help="Đường dẫn file sheet.json")
    parser.add_argument("--delay", type=int, default=5, help="Số giây đếm ngược trước khi bắt đầu (mặc định 5)")
    parser.add_argument("--loop", action="store_true", help="Lặp lại bài hát liên tục")
    parser.add_argument("--speed", type=float, default=1.0, help="Tốc độ phát (mặc định 1.0)")
    parser.add_argument("--any-window", action="store_true",
                        help="Gửi phím vào cả cửa sổ không phải Sky (mặc định: chỉ khi Sky đang được chọn)")
    args = parser.parse_args()

    try:
        events = load_sheet(args.sheet_file)
    except (OSError, ValueError) as exc:
        print(f"Không đọc được sheet: {exc}")
        sys.exit(1)

    stop_thread = threading.Thread(target=_listen_for_stop, daemon=True)
    stop_thread.start()

    countdown(args.delay)
    print("Bắt đầu phát! (Nhấn ESC để dừng)")

    def on_event(kind, _data):
        if kind == "paused":
            print("  Cửa sổ Sky không được chọn — tạm dừng, bấm vào game để phát tiếp.")
        elif kind == "resumed":
            print("  Phát tiếp.")

    guard = None if args.any_window else sky_window.is_sky_foreground
    play_sheet(events, loop=args.loop, speed=args.speed, on_event=on_event, can_send=guard)
    print("Đã phát xong.")


if __name__ == "__main__":
    main()

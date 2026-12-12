"""
intro.py
--------
Intro lúc mở app: phát lại assets/intro.webp (dựng sẵn bằng installer/build_intro.py — cùng kịch bản với intro
của trang web: bay xuyên mây, logo hiện ra, sao lóe, vệt sáng quét, hạt sáng vàng) trong 1 cửa sổ không viền
giữa màn hình, rồi mờ dần để lộ cửa sổ chính.

    intro = Intro.create(root)     # None nếu không phát (tắt trong cài đặt / Windows tắt hiệu ứng / thiếu file)
    ... dựng giao diện (cửa sổ intro đứng yên ở khung đầu) ...
    intro.play(on_reveal)          # phát; tới lúc rời đi gọi on_reveal() (hiện cửa sổ chính) rồi mờ dần

Bỏ qua: bấm vào intro, Esc / Enter / Space. Khung giải mã trên 1 luồng phụ (từ lúc play); luồng giao diện chỉ dựng PhotoImage
cho khung cần hiện (theo đồng hồ thật — máy chậm thì bỏ bớt khung chứ không chậm lại).
"""

import ctypes
import math
import threading
import time
import tkinter as tk

import app_config
from i18n import t

ASSET = "assets/intro.webp"
FPS = 30
EXIT_MS = 2700        # bắt đầu rời đi (cùng mốc với bản web)
FADE_MS = 550         # mờ dần
SKIP_FADE_MS = 300    # bấm bỏ qua → mờ nhanh hơn
SKIP_SHOW_MS = 500    # nút «Bỏ qua» hiện sau
DECODE_AHEAD = 6      # giải mã trước tối đa bấy nhiêu khung (giải mã dồn 1 mạch giành CPU của luồng giao diện)
MAX_WAIT_MS = 4000    # giải mã quá chậm → bỏ intro, không giữ người dùng lại


def _timer_period(begin: bool):
    """Bộ hẹn giờ Windows mặc định ~15.6 ms → after(15) thành ~31 ms, khung hình lệch nhịp. Trong lúc intro chạy
    xin độ chính xác 1 ms (timeBeginPeriod), xong trả lại (timeEndPeriod)."""
    try:
        winmm = ctypes.windll.winmm
        (winmm.timeBeginPeriod if begin else winmm.timeEndPeriod)(1)
    except (AttributeError, OSError):
        pass


def animations_enabled() -> bool:
    """Windows «Hiệu ứng hoạt hình» (Settings › Accessibility › Visual effects) đang bật?"""
    try:
        value = ctypes.c_bool(True)
        # SPI_GETCLIENTAREAANIMATION = 0x1042
        if ctypes.windll.user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(value), 0):
            return bool(value.value)
    except (AttributeError, OSError):
        pass
    return True


class Intro:
    @classmethod
    def create(cls, root, enabled: bool = True):
        path = app_config.resource_path(ASSET)
        if not enabled or not path.exists() or not animations_enabled():
            return None
        try:
            return cls(root, path)
        except Exception:  # file hỏng / thiếu thư viện ảnh → mở app bình thường
            return None

    def __init__(self, root, path):
        from PIL import Image, ImageTk
        from PIL import WebPImagePlugin  # noqa: F401 — import thẳng để bản build (Nuitka) đóng gói kèm
        self._ImageTk = ImageTk
        self.root = root
        src = Image.open(path)
        self.count = getattr(src, "n_frames", 1)
        first = src.convert("RGB")
        src.close()
        self.size = first.size
        self._frames: list = [first] + [None] * (self.count - 1)
        self._path = path
        self._decoded = 1
        self._lock = threading.Lock()
        self._stop = False

        self.win = tk.Toplevel(root)
        self.win.overrideredirect(True)
        self.win.attributes("-topmost", True)
        w, h = self.size
        x = (self.win.winfo_screenwidth() - w) // 2
        y = (self.win.winfo_screenheight() - h) // 2
        self.win.geometry(f"{w}x{h}+{x}+{y}")
        self.cv = tk.Canvas(self.win, width=w, height=h, highlightthickness=0, bd=0, bg="#0a2763",
                            cursor="hand2")
        self.cv.pack()
        self._photo = ImageTk.PhotoImage(first, master=self.win)
        self._img = self.cv.create_image(0, 0, anchor="nw", image=self._photo)
        self._skip = self._make_skip(w, h)
        self.cv.bind("<Button-1>", lambda _e: self.skip())
        for key in ("<Escape>", "<Return>", "<space>"):
            self.win.bind(key, lambda _e: self.skip())
        self._shown = 0
        self._start = None
        self._exit_at = EXIT_MS
        self._fade = FADE_MS
        self._on_reveal = None
        self._revealed = False
        self._timer = False
        self.done = False
        self.win.update()  # hiện ngay khung đầu trong lúc app dựng giao diện

    # ---------------------------------------------------------------- giải mã

    def _decode(self):
        from PIL import Image
        try:
            with Image.open(self._path) as src:
                for i in range(1, self.count):
                    while not self._stop and i > self._shown + DECODE_AHEAD:
                        time.sleep(0.004)
                    if self._stop:
                        return
                    src.seek(i)
                    frame = src.convert("RGB")
                    with self._lock:
                        self._frames[i] = frame
                        self._decoded = i + 1
        except Exception:
            with self._lock:
                self.count = self._decoded  # phát tới khung cuối giải mã được

    # ---------------------------------------------------------------- phát

    def _make_skip(self, w, h):
        text = t("intro_skip")
        tid = self.cv.create_text(0, 0, text=text, fill="#dfe8fa", font=("Segoe UI", 10), anchor="center")
        x1, y1, x2, y2 = self.cv.bbox(tid)  # đo khi đang hiện (chữ ẩn không có bbox), ẩn ở dưới
        self.cv.itemconfigure(tid, state="hidden")
        pw, ph = (x2 - x1) / 2 + 14, (y2 - y1) / 2 + 6
        cx, cy = w - 18 - pw, h - 16 - ph
        r = ph
        pts = [cx - pw + r, cy - ph, cx + pw - r, cy - ph, cx + pw, cy - ph, cx + pw, cy - ph + r, cx + pw,
               cy + ph - r, cx + pw, cy + ph, cx + pw - r, cy + ph, cx - pw + r, cy + ph, cx - pw, cy + ph,
               cx - pw, cy + ph - r, cx - pw, cy - ph + r, cx - pw, cy - ph]
        pill = self.cv.create_polygon(pts, smooth=True, fill="#163c86", outline="#6f8fca", state="hidden")
        self.cv.coords(tid, cx, cy)
        self.cv.tag_raise(tid)
        return (pill, tid)

    def play(self, on_reveal=None):
        self._on_reveal = on_reveal
        # giải mã từ lúc phát (không tranh CPU với lúc app dựng giao diện); nhanh gấp ~4 lần tốc độ phát
        threading.Thread(target=self._decode, name="intro-decode", daemon=True).start()
        _timer_period(True)
        self._timer = True
        self._start = time.perf_counter()
        self.win.focus_force()
        self._tick()

    def skip(self):
        if self._start is None or self.done:
            return
        now = self._elapsed()
        if now < self._exit_at:
            self._exit_at = now
            self._fade = SKIP_FADE_MS

    def _elapsed(self) -> float:
        return (time.perf_counter() - self._start) * 1000

    def _tick(self):
        if self.done:
            return
        try:
            now = self._elapsed()
            with self._lock:
                decoded, count = self._decoded, self.count
            want = min(int(now / 1000 * FPS), count - 1)
            if want >= decoded:  # giải mã chưa kịp: giữ khung đang hiện
                if decoded < count and now > MAX_WAIT_MS:
                    self.skip()
                want = decoded - 1
            if want != self._shown:
                with self._lock:
                    frame = self._frames[want]
                self._photo = self._ImageTk.PhotoImage(frame, master=self.win)
                self.cv.itemconfigure(self._img, image=self._photo)
                self._shown = want
                with self._lock:  # khung đã qua không cần nữa → trả bộ nhớ
                    for i in range(max(0, want - 3)):
                        self._frames[i] = None
            state = "normal" if SKIP_SHOW_MS < now < self._exit_at else "hidden"
            for item in self._skip:
                self.cv.itemconfigure(item, state=state)
            if now >= self._exit_at:
                if not self._revealed:
                    self._revealed = True
                    if self._on_reveal:
                        self._on_reveal()
                    self.win.lift()
                p = min(1.0, (now - self._exit_at) / self._fade)
                ease = 4 * p ** 3 if p < 0.5 else 1 - (-2 * p + 2) ** 3 / 2
                self.win.attributes("-alpha", max(0.0, 1 - ease))
                if p >= 1:
                    self.close()
                    return
            # Hẹn ngay sau mốc của khung KẾ TIẾP cần hiện (tính theo khung đang hiện, không theo giờ lúc vẽ xong:
            # tick chạy sát mốc, vẽ xong đã lố sang mốc sau → hẹn theo giờ sẽ nhảy cóc 1 khung). Đang mờ dần thì
            # vẫn cập nhật độ mờ đều tay.
            delay = math.ceil((self._shown + 1) * 1000 / FPS + 1 - self._elapsed())
            if now >= self._exit_at:
                delay = min(delay, 16)
            self.win.after(max(1, delay), self._tick)
        except tk.TclError:  # cửa sổ đã bị đóng
            self.close()

    def close(self):
        if self.done:
            return
        self.done = True
        self._stop = True
        if self._timer:
            self._timer = False
            _timer_period(False)
        if not self._revealed:
            self._revealed = True
            if self._on_reveal:
                self._on_reveal()
        try:
            self.win.destroy()
            self.root.focus_force()
        except tk.TclError:
            pass
        self._frames = []

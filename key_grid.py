"""
key_grid.py
-----------
Lưới 3x5 phím có hoạt ảnh (vẽ trên 1 tk.Canvas, ~60 khung hình/giây khi có chuyển động).

Cảm giác bấm lấy cảm hứng từ nhạc cụ trong Sky:
  - Bấm  : phím sáng NGAY lập tức (vẽ luôn, không chờ khung hình kế), lún nhẹ xuống,
           1 vòng sáng lan ra ngoài và vài hạt sáng bay lên.
  - Giữ  : phím giữ nguyên độ sáng và độ lún tới khi nhả.
  - Nhả  : độ sáng tắt dần (đuôi ~0.4s), phím bật lại bằng lò xo. Bấm rất nhanh (nốt ngắn,
           gõ liên tục) vẫn luôn thấy trọn 1 nhịp sáng + 1 vòng sóng cho mỗi lần bấm.
  - Gợi ý (trang Tập chơi): set_guides() tô phím cần bấm; kiểu "tempo" vẽ vòng thu nhỏ dần
           về phím (tới sát mép phím = đúng lúc bấm), kiểu "wait" cho phím cần bấm nhịp thở nhẹ.

Dùng tk.Canvas thay vì 15 CTkLabel vì mỗi lần CTkLabel.configure(fg_color=...) phải vẽ lại cả
widget → chậm và khựng khi nhiều nốt liên tiếp; đổi màu / toạ độ item trên Canvas rẻ hơn nhiều.
Lưu ý: CTkFrame dùng sẵn tên self._canvas / self._draw → ở đây dùng self._cv / self._paint.
"""

import math
import random
import time
import tkinter as tk
import tkinter.font as tkfont

import customtkinter as ctk

from midi_converter import DEFAULT_KEY_LAYOUT
from ui_common import C, FONT_FAMILY, font, mix_hex, round_rect

FRAME_MS = 15               # ~60 khung hình/giây
GAP_RATIO = 0.19            # khoảng cách giữa 2 phím / cạnh phím
MARGIN_RATIO = 0.34         # lề quanh lưới để vòng sóng, quầng sáng không bị cắt
CORNER_RATIO = 0.27         # bo góc phím vuông
DO_INDEXES = {0, 7, 14}     # 3 nốt "Đô" — hình tròn lồng thoi để dễ định vị
# Hình vẽ nét mảnh trên mỗi phím như trong game (giống trang web): Đô = tròn lồng thoi, còn lại xen kẽ thoi / tròn
KEY_SHAPES = ("both", "dia", "cir", "dia", "cir", "cir", "dia", "both", "dia", "cir", "cir", "dia", "cir", "dia", "both")
GLYPH_CIRCLE = 0.29         # bán kính vòng tròn / cạnh phím
GLYPH_DIAMOND = 0.36        # nửa đường chéo hình thoi / cạnh phím
GLYPH_DIAMOND_DO = 0.395    # thoi của nốt Đô to hơn chút → vòng tròn lấn nhẹ ra cạnh thoi

MIN_FLASH = 0.07            # nốt cực ngắn vẫn sáng trọn ít nhất chừng này giây
DECAY_TAU = 0.15            # tốc độ tắt dần sau khi nhả (giây)
PRESS_SCALE = 0.9           # độ lún khi đang giữ
SPRING_K = 900.0            # độ cứng lò xo bật phím
SPRING_DAMP = 2 * 0.5 * math.sqrt(SPRING_K)
PRESS_KICK = -3.2           # cú "nhún" lúc bấm → gõ nhanh vẫn thấy phím lún

RIPPLE_LIFE = 0.55
RIPPLE_GROW = 0.62          # vòng sóng nở thêm bao nhiêu lần cạnh phím
RIPPLES_PER_KEY = 3
MOTES_PER_PRESS = 3
MAX_MOTES = 54


def _clamp01(f: float) -> float:
    return 0.0 if f <= 0 else 1.0 if f >= 1 else f


def _mix(a: str, b: str, f: float) -> str:
    f = _clamp01(f)
    if f <= 0.0:
        return a
    if f >= 1.0:
        return b
    return mix_hex(a, b, f)


def _glow_mix(base: str, glow: str, core: str, e: float) -> str:
    """
    Màu phím ở độ sáng e. Không trộn thẳng base → glow (xanh trộn vàng ra xám đục) mà đi qua
    1 tông sáng nhạt ở giữa → lúc tắt dần trông như ánh sáng tan ra.
    """
    if e <= 0.0:
        return base
    mid = _mix(base, core, 0.36)
    return _mix(base, mid, e * 2) if e < 0.5 else _mix(mid, glow, (e - 0.5) * 2)


def _ease_out(p: float) -> float:
    return 1 - (1 - p) ** 3


class _Key:
    __slots__ = ("key", "row", "col", "is_do", "shape", "held", "peak", "press_t", "release_t",
                 "e", "glow", "sc", "v", "items", "cx", "cy", "dirty")

    def __init__(self, idx: int, key: str):
        self.key = key
        self.row, self.col = divmod(idx, 5)
        self.is_do = idx in DO_INDEXES
        self.shape = KEY_SHAPES[idx]
        self.held = False
        self.peak = 0.0          # độ sáng lúc bấm (1 = bấm thật, <1 = nháy báo)
        self.press_t = 0.0
        self.release_t = 0.0
        self.e = 0.0             # độ sáng hiện tại 0..1
        self.glow = None         # màu sáng riêng cho lần bấm này (tuple sáng/tối) hoặc None
        self.sc = 1.0            # tỉ lệ kích thước (lò xo)
        self.v = 0.0
        self.items: dict[str, int] = {}
        self.cx = self.cy = 0.0
        self.dirty = True


class KeyGrid(ctk.CTkFrame):
    """Lưới 15 phím giống trong game: ô vuông có hình tròn / thoi. Bấm / kéo chuột để chơi (lướt phím)."""

    def __init__(self, master, size: int = 54, on_press=None, hint: str = "", label_size: int = 15,
                 bg=None):
        super().__init__(master, fg_color="transparent")
        self._size_raw = size
        self._label_raw = label_size
        self._on_press = on_press
        self._bg_tuple = bg or C["card"]
        self._keys = {k: _Key(i, k) for i, k in enumerate(DEFAULT_KEY_LAYOUT)}
        self._ripples: list[list] = []   # [item, _Key, t0, màu sáng]
        self._motes: list[list] = []     # [item, x, y, vx, vy, t0, life, r, màu]
        self._guides: dict[str, float] = {}
        self._guide_style = "wait"
        self._loop_id = None
        self._last_frame = 0.0
        self._mouse_key: str | None = None

        self._cv = tk.Canvas(self, highlightthickness=0, bd=0)
        self._cv.grid(row=0, column=0)
        if hint:
            ctk.CTkLabel(self, text=hint, font=font(11), text_color=C["muted"]).grid(
                row=1, column=0, pady=(0, 0))
        if on_press is not None:
            self._cv.configure(cursor="hand2")
            self._cv.bind("<ButtonPress-1>", self._on_mouse_down)
            self._cv.bind("<B1-Motion>", self._on_mouse_drag)
            self._cv.bind("<ButtonRelease-1>", self._on_mouse_up)
        self._load_palette()
        self._layout()

    # ------------------------------------------------------------ public API

    def press(self, key: str, color=None, fx: bool = True):
        """Phím bắt đầu được giữ: sáng ngay, lún xuống, vòng sóng + hạt sáng (fx)."""
        k = self._keys.get(key)
        if k is None:
            return
        now = time.perf_counter()
        k.held = True
        k.peak = 1.0
        k.e = 1.0
        k.press_t = now
        k.glow = color
        k.v += PRESS_KICK
        if fx:
            self._spawn_ripple(k, now)
            self._spawn_motes(k, now)
        self._paint(k, now)  # vẽ ngay để không trễ thêm 1 khung hình
        self._ensure_loop()

    def release(self, key: str):
        k = self._keys.get(key)
        if k is None or not k.held:
            return
        k.held = False
        k.release_t = time.perf_counter()
        self._ensure_loop()

    def tap(self, key: str, color=None, fx: bool = True):
        """Bấm rồi nhả ngay (vẫn sáng trọn MIN_FLASH rồi tắt dần)."""
        self.press(key, color, fx)
        self.release(key)

    def flash(self, key: str, color=None, level: float = 0.75):
        """Nháy báo (vd. nốt bị trượt): sáng lên rồi tắt dần, không lún, không hạt sáng."""
        k = self._keys.get(key)
        if k is None:
            return
        now = time.perf_counter()
        if not k.held:
            k.peak = max(level, k.e)
            k.e = k.peak
            k.press_t = k.release_t = now
            k.glow = color
        self._spawn_ripple(k, now, color)
        self._paint(k, now)
        self._ensure_loop()

    def set_lit(self, key: str, lit: bool):
        """Tương thích kiểu cũ: True = press, False = release."""
        if lit:
            self.press(key)
        else:
            self.release(key)

    def release_all(self):
        for k in self._keys.values():
            if k.held:
                self.release(k.key)

    def clear(self):
        """Nhả hết phím (tắt dần, không tắt phụt) và bỏ gợi ý."""
        self.release_all()
        self.set_guides({})

    def set_guides(self, levels: dict[str, float], style: str = "wait"):
        """
        Gợi ý phím cần bấm (trang Tập chơi). levels: phím → 0..1.
          style "wait" : 1 = phím cần bấm bây giờ (thở nhẹ + viền), <1 = phím của bước kế (mờ)
          style "tempo": mức độ sắp tới; vòng gợi ý thu dần về mép phím khi level → 1
        """
        levels = {k: _clamp01(v) for k, v in levels.items() if v > 0 and k in self._keys}
        if levels == self._guides and style == self._guide_style:
            return
        for key in set(levels) | set(self._guides):
            self._keys[key].dirty = True
        self._guides = levels
        self._guide_style = style
        self._ensure_loop()

    def set_size(self, size: int, label_size: int | None = None):
        """Đổi cỡ phím (chưa nhân DPI) — vẽ lại cả lưới, chỉ khi cỡ thật sự đổi."""
        label_size = self._label_raw if label_size is None else label_size
        if size == self._size_raw and label_size == self._label_raw:
            return
        self._size_raw = size
        self._label_raw = label_size
        self._layout()

    @staticmethod
    def grid_extent(size: float) -> tuple[float, float]:
        """(rộng, cao) của cả lưới (gồm lề cho vòng sóng) với cỡ phím size."""
        gap, margin = size * GAP_RATIO, size * MARGIN_RATIO
        return 5 * size + 4 * gap + 2 * margin, 3 * size + 2 * gap + 2 * margin

    def is_held(self, key: str) -> bool:
        k = self._keys.get(key)
        return k is not None and k.held

    # ------------------------------------------------------------ chuột

    def _key_at(self, x: float, y: float) -> str | None:
        pitch = self._s + self._gap
        col = math.floor((x - self._margin + self._gap / 2) / pitch)
        row = math.floor((y - self._margin + self._gap / 2) / pitch)
        if 0 <= row < 3 and 0 <= col < 5:
            return DEFAULT_KEY_LAYOUT[row * 5 + col]
        return None

    def _on_mouse_down(self, ev):
        key = self._key_at(ev.x, ev.y)
        self._mouse_key = key
        if key is not None:
            self._on_press(key)

    def _on_mouse_drag(self, ev):
        """Giữ chuột lướt qua các phím → lần lượt bấm từng phím (như lướt dây đàn)."""
        key = self._key_at(ev.x, ev.y)
        if key == self._mouse_key:
            return
        if self._mouse_key is not None:
            self.release(self._mouse_key)
        self._mouse_key = key
        if key is not None:
            self._on_press(key)

    def _on_mouse_up(self, _ev):
        if self._mouse_key is not None:
            self.release(self._mouse_key)
        self._mouse_key = None

    # ------------------------------------------------------------ màu & bố cục

    def _load_palette(self):
        r = self._apply_appearance_mode
        self._p = {name: r(C[name]) for name in (
            "key", "key_do", "key_edge", "key_glow", "key_core", "key_text_lit", "muted", "accent",
            "accent_soft")}
        self._p["bg"] = r(self._bg_tuple)
        self._glow_cache: dict = {}

    def _glow_pair(self, color) -> tuple[str, str]:
        """(màu sáng, màu lõi) cho 1 lần bấm."""
        if color is None:
            return self._p["key_glow"], self._p["key_core"]
        pair = self._glow_cache.get(color)
        if pair is None:
            glow = self._apply_appearance_mode(color)
            pair = (glow, mix_hex(glow, "#FFFFFF", 0.6))
            self._glow_cache[color] = pair
        return pair

    def _layout(self):
        """Tạo (lại) toàn bộ item trên canvas theo kích thước đã nhân hệ số DPI."""
        cv = self._cv
        cv.delete("all")
        self._ripples.clear()
        self._motes.clear()
        s = self._apply_widget_scaling(self._size_raw)
        self._s = s
        self._k = s / 54  # hệ số so với cỡ phím chuẩn (để nét vẽ / hạt sáng to nhỏ theo)
        self._gap = s * GAP_RATIO
        self._margin = s * MARGIN_RATIO
        w = 5 * s + 4 * self._gap + 2 * self._margin
        h = 3 * s + 2 * self._gap + 2 * self._margin
        cv.configure(width=w, height=h, bg=self._p["bg"])
        self._font = tkfont.Font(family=FONT_FAMILY, weight="bold",
                                 size=-round(self._apply_widget_scaling(self._label_raw) * 1.25))
        for k in self._keys.values():
            k.cx = self._margin + k.col * (s + self._gap) + s / 2
            k.cy = self._margin + k.row * (s + self._gap) + s / 2
        bg = self._p["bg"]
        # Thứ tự lớp: quầng sáng → (vòng sóng) → thân phím → lõi → hình tròn/thoi → chữ → vòng gợi ý → hạt sáng
        for k in self._keys.values():
            k.items["halo"] = self._shape(k, fill=bg, outline="", state="hidden")
        self._body_layer = None
        for k in self._keys.values():
            k.items["body"] = self._shape(k, fill=self._idle(k), outline=self._p["key_edge"],
                                          width=max(1.0, self._k))
            if self._body_layer is None:
                self._body_layer = k.items["body"]
        # Lõi sáng luôn tròn (2 lớp) → giống ánh sáng toả từ tâm phím
        for name in ("core_outer", "core"):
            for k in self._keys.values():
                k.items[name] = self._circle(k, fill=bg, outline="", state="hidden")
        gw = max(1.0, 1.5 * self._k)
        for k in self._keys.values():
            if k.shape != "cir":
                k.items["dia"] = cv.create_polygon(self._diamond(k, 1.0), fill="", outline=bg, width=gw,
                                                   joinstyle="miter")
            if k.shape != "dia":
                k.items["ring"] = self._circle(k, GLYPH_CIRCLE * 2, fill="", outline=bg, width=gw)
        for k in self._keys.values():
            k.items["text"] = cv.create_text(k.cx, k.cy, text=k.key.upper(), font=self._font,
                                             fill=self._p["muted"])
        for k in self._keys.values():
            k.items["guide"] = self._shape(k, fill="", outline=bg, state="hidden",
                                           width=2.4 * self._k)
            k.dirty = True
        now = time.perf_counter()
        for k in self._keys.values():
            self._paint(k, now)

    def _idle(self, _k: _Key) -> str:
        return self._p["key"]

    def _diamond(self, k: _Key, scale: float) -> list[float]:
        r = self._s * (GLYPH_DIAMOND_DO if k.shape == "both" else GLYPH_DIAMOND) * scale
        return [k.cx, k.cy - r, k.cx + r, k.cy, k.cx, k.cy + r, k.cx - r, k.cy]

    def _shape(self, k: _Key, scale: float = 1.0, **kw) -> int:
        half = self._s / 2 * scale
        return self._cv.create_polygon(round_rect(k.cx, k.cy, half, half, self._s * CORNER_RATIO * scale),
                                       smooth=True, **kw)

    def _circle(self, k: _Key, scale: float = 1.0, **kw) -> int:
        half = self._s / 2 * scale
        return self._cv.create_oval(k.cx - half, k.cy - half, k.cx + half, k.cy + half, **kw)

    def _place_circle(self, item: int, k: _Key, scale: float):
        half = self._s / 2 * scale
        self._cv.coords(item, k.cx - half, k.cy - half, k.cx + half, k.cy + half)

    def _place(self, item: int, k: _Key, scale: float):
        half = self._s / 2 * scale
        self._cv.coords(item, *round_rect(k.cx, k.cy, half, half, self._s * CORNER_RATIO * scale))

    # Hai hook của CustomTkinter: đổi chế độ sáng/tối và đổi hệ số DPI → vẽ lại canvas
    def _set_appearance_mode(self, mode_string):
        super()._set_appearance_mode(mode_string)
        if hasattr(self, "_cv"):
            self._load_palette()
            self._layout()

    def _set_scaling(self, *args, **kwargs):
        super()._set_scaling(*args, **kwargs)
        if hasattr(self, "_cv"):
            self._layout()

    # ------------------------------------------------------------ hiệu ứng

    def _spawn_ripple(self, k: _Key, now: float, color=None):
        mine = [r for r in self._ripples if r[1] is k]
        if len(mine) >= RIPPLES_PER_KEY:
            self._cv.delete(mine[0][0])
            self._ripples.remove(mine[0])
        glow, _core = self._glow_pair(color if color is not None else k.glow)
        item = self._shape(k, fill="", outline=glow, width=3 * self._k)
        self._cv.tag_lower(item, self._body_layer)
        self._ripples.append([item, k, now, glow])

    def _spawn_motes(self, k: _Key, now: float):
        _glow, core = self._glow_pair(k.glow)
        s, kk = self._s, self._k
        for _ in range(MOTES_PER_PRESS):
            if len(self._motes) >= MAX_MOTES:
                old = self._motes.pop(0)
                self._cv.delete(old[0])
            x = k.cx + random.uniform(-0.32, 0.32) * s
            y = k.cy - random.uniform(0.05, 0.35) * s
            r = random.uniform(1.5, 3.0) * kk
            item = self._cv.create_oval(x - r, y - r, x + r, y + r, fill=core, outline="")
            self._motes.append([item, x, y, random.uniform(-14, 14) * kk, -random.uniform(40, 85) * kk,
                                now, random.uniform(0.5, 0.85), r, core])

    # ------------------------------------------------------------ vòng hoạt ảnh

    def _ensure_loop(self):
        if self._loop_id is None:
            self._last_frame = time.perf_counter()
            self._loop_id = self.after(FRAME_MS, self._frame)

    def _frame(self):
        self._loop_id = None
        if not self._cv.winfo_exists():
            return
        now = time.perf_counter()
        dt = min(now - self._last_frame, 0.05)
        self._last_frame = now
        busy = bool(self._guides)
        for k in self._keys.values():
            if self._step(k, now, dt):
                busy = True
                self._paint(k, now)
            elif k.dirty or k.key in self._guides:
                self._paint(k, now)
        busy |= self._step_ripples(now)
        busy |= self._step_motes(now, dt)
        if busy:
            self._loop_id = self.after(FRAME_MS, self._frame)

    def _step(self, k: _Key, now: float, dt: float) -> bool:
        """Cập nhật độ sáng + lò xo của 1 phím. Trả về True nếu phím còn đang chuyển động."""
        moving = False
        if k.held:
            k.e = k.peak
        elif k.e > 0:
            start = max(k.release_t, k.press_t + MIN_FLASH)
            k.e = k.peak if now <= start else k.peak * math.exp(-(now - start) / DECAY_TAU)
            if k.e < 0.006:
                k.e = 0.0
                k.glow = None
            moving = True
        target = PRESS_SCALE if k.held else 1.0
        if abs(k.sc - target) > 0.0008 or abs(k.v) > 0.01:
            for _ in range(2):  # 2 bước con cho lò xo ổn định
                h = dt / 2
                k.v += (SPRING_K * (target - k.sc) - SPRING_DAMP * k.v) * h
                k.sc += k.v * h
            moving = True
        elif k.sc != target:
            k.sc, k.v = target, 0.0
            moving = True
        return moving

    def _paint(self, k: _Key, now: float):
        k.dirty = False
        p, cv, it = self._p, self._cv, k.items
        e = k.e
        glow, core = self._glow_pair(k.glow)
        g = self._guides.get(k.key, 0.0)
        base, edge, text = self._idle(k), p["key_edge"], p["muted"]
        guide_scale = 0.0
        if g > 0:
            if self._guide_style == "tempo":
                # Còn xa: ngả dần sang accent_soft (không bị đục); sát giờ bấm mới chuyển sang vàng
                base = _mix(base, p["accent_soft"], min(1.0, g * 1.4))
                if g > 0.72:
                    base = _mix(base, p["accent"], (g - 0.72) / 0.28)
                edge = _mix(edge, p["accent"], 0.4 + 0.6 * g)
                text = p["key_text_lit"] if g > 0.86 else p["accent"]
                guide_scale = 1.04 + 0.8 * (1 - g)
            elif g >= 0.99:
                breathe = 0.5 + 0.5 * math.sin(now * 5.5)
                base = _mix(base, p["accent"], 0.78 + 0.22 * breathe)
                edge = p["accent"]
                text = p["key_text_lit"]
                guide_scale = 1.1 + 0.05 * breathe
            else:
                base = _mix(base, p["accent"], 0.22 * min(g / 0.35, 1.0))
                edge = _mix(edge, p["accent"], 0.6)
                text = p["accent"]
        fill = _glow_mix(base, glow, core, e)
        sc = k.sc
        self._place(it["body"], k, sc)
        cv.itemconfigure(it["body"], fill=fill, outline=_mix(edge, glow, e))
        if e > 0.01:
            inner = 0.56  # phím vuông có góc → lõi to hơn hình tròn nội tiếp chút cho cân
            self._place_circle(it["core_outer"], k, sc * (inner + 0.22 * e))
            cv.itemconfigure(it["core_outer"], fill=_mix(fill, core, 0.45 * e), state="normal")
            self._place_circle(it["core"], k, sc * (inner - 0.16 + 0.12 * e))
            cv.itemconfigure(it["core"], fill=_mix(fill, core, 0.92 * e), state="normal")
            self._place(it["halo"], k, sc * 1.12)
            cv.itemconfigure(it["halo"], fill=_mix(p["bg"], glow, 0.2 * e), state="normal")
        else:
            for name in ("core_outer", "core", "halo"):
                cv.itemconfigure(it[name], state="hidden")
        label = _mix(text, p["key_text_lit"], min(1.0, e * 1.6))
        cv.itemconfigure(it["text"], fill=label)
        glyph = _mix(label, fill, 0.4)   # hình tròn / thoi theo màu chữ nhưng nhạt hơn
        if "dia" in it:
            cv.coords(it["dia"], *self._diamond(k, sc))
            cv.itemconfigure(it["dia"], outline=glyph)
        if "ring" in it:
            self._place_circle(it["ring"], k, sc * GLYPH_CIRCLE * 2)
            cv.itemconfigure(it["ring"], outline=glyph)
        if guide_scale > 0:
            self._place(it["guide"], k, guide_scale)
            strength = 0.3 + 0.7 * g if self._guide_style == "tempo" else 0.85
            cv.itemconfigure(it["guide"], outline=_mix(p["bg"], p["accent"], strength), state="normal")
        else:
            cv.itemconfigure(it["guide"], state="hidden")

    def _step_ripples(self, now: float) -> bool:
        alive = []
        for r in self._ripples:
            item, k, t0, glow = r
            p = (now - t0) / RIPPLE_LIFE
            if p >= 1:
                self._cv.delete(item)
                continue
            self._place(item, k, 1.0 + RIPPLE_GROW * _ease_out(p))
            self._cv.itemconfigure(item, outline=_mix(glow, self._p["bg"], p ** 0.75),
                                   width=max(0.6, 3.2 * self._k * (1 - p)))
            alive.append(r)
        self._ripples = alive
        return bool(alive)

    def _step_motes(self, now: float, dt: float) -> bool:
        alive = []
        for m in self._motes:
            item, x, y, vx, vy, t0, life, r, color = m
            p = (now - t0) / life
            if p >= 1:
                self._cv.delete(item)
                continue
            x += vx * dt
            y += vy * dt
            m[1], m[2], m[4] = x, y, vy * (1 - 1.2 * dt)  # chậm dần như bụi sáng trôi
            rr = r * (1 - 0.55 * p)
            self._cv.coords(item, x - rr, y - rr, x + rr, y + rr)
            self._cv.itemconfigure(item, fill=_mix(color, self._p["bg"], p ** 1.4))
            alive.append(m)
        self._motes = alive
        return bool(alive)

    def destroy(self):
        if self._loop_id is not None:
            try:
                self.after_cancel(self._loop_id)
            except Exception:
                pass
            self._loop_id = None
        super().destroy()

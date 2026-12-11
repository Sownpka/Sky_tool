"""
note_lane.py
------------
Dòng nốt rơi dọc của trang Tập chơi — giống «Dòng nốt» trên web nhưng xoay dọc:

  - 15 làn, trái → phải theo thứ tự phím Y U I O P · H J K L ; · N M , . / (thấp → cao),
    3 làn nốt Đô (Y, K, /) tô đậm hơn, vạch mảnh ngăn 3 hàng phím.
  - Nốt rơi từ trên xuống vạch bấm; dưới vạch là vùng đã qua (tô mờ) rồi tới hàng tên phím,
    nằm ngay trên lưới phím.
  - Nhóm nốt cần bấm: làn tô vàng, nốt vàng có quầng sáng; nhóm kế tiếp: viền vàng.
    Đã chấm: Chuẩn / đúng = xanh lá, Tốt = vàng, Trượt = đỏ.
  - Lời nhắn (Chuẩn!, Trượt, Đã xong…) hiện ở góc trên dòng nốt.

Nốt là đối tượng bất kỳ có .time, .key, .result (practice.TempoNote).
Vẽ trên 1 tk.Canvas: lớp nền (làn, vùng đã qua) chỉ vẽ lại khi đổi cỡ / chế độ sáng tối;
nốt, làn đang sáng, tên phím, lời nhắn (tag "dyn") vẽ lại mỗi lần render().
Lưu ý: CTkFrame dùng sẵn tên self._canvas / self._draw → ở đây dùng self._cv / self._paint_dyn.
"""

import tkinter as tk
import tkinter.font as tkfont
from bisect import bisect_left

import customtkinter as ctk

from midi_converter import DEFAULT_KEY_LAYOUT
from ui_common import C, FONT_FAMILY, mix_hex, round_rect

DO_INDEXES = {0, 7, 14}
PAST_RATIO = 0.16     # phần làn dưới vạch bấm (nốt vừa qua), như trên web
LANE_MAX = 46         # bề rộng 1 làn tối đa → cửa sổ rộng thì dòng nốt nằm giữa, không bị loãng
LABEL_H = 22          # hàng tên phím ở đáy
NOTE_H = 18           # chiều cao tối thiểu 1 nốt
PX_PER_SEC = 80       # dòng nốt thấp (cửa sổ nhỏ) → nhìn trước ít giây hơn để nốt không dính chùm
MIN_AHEAD = 1.2
KEY_INDEX = {k: i for i, k in enumerate(DEFAULT_KEY_LAYOUT)}


class NoteLane(ctk.CTkFrame):
    def __init__(self, master, height: int = 120, bg=None):
        super().__init__(master, fg_color="transparent")
        self._bg_tuple = bg or C["stage"]
        self._height_raw = height
        self._notes: list = []
        self._times: list[float] = []
        self._view: tuple | None = None          # (giờ đang ở vạch bấm, số giây nhìn trước, nhóm cần bấm, nhóm kế)
        self._message: tuple[str, object] = ("", None)
        self._geo = None
        self._fonts: dict[int, tkfont.Font] = {}
        self._cv = tk.Canvas(self, highlightthickness=0, bd=0, width=1,
                             height=self._apply_widget_scaling(height))
        self._cv.pack(fill="both", expand=True)
        self._cv.bind("<Configure>", lambda _e: self._layout())
        self._load_palette()

    # ------------------------------------------------------------ public API

    def set_notes(self, notes):
        """Đổi danh sách nốt (sắp theo thời gian). Gọi render() sau đó để vẽ."""
        self._notes = sorted(notes, key=lambda n: n.time)
        self._times = [n.time for n in self._notes]

    def render(self, view: float, ahead: float, cur=(), nxt=()):
        """
        Vẽ khung nhìn: nốt có time = view nằm đúng vạch bấm, view + ahead ở mép trên
        (dòng nốt thấp thì tự nhìn trước ít hơn, tối thiểu MIN_AHEAD giây).
        """
        self._view = (view, max(ahead, 0.1), tuple(cur), tuple(nxt))
        self._paint_dyn()

    def set_message(self, text: str, color=None):
        if (text, color) == self._message:
            return
        self._message = (text, color)
        self._paint_dyn()

    # ------------------------------------------------------------ vẽ

    def _load_palette(self):
        r = self._apply_appearance_mode
        self._p = {name: r(C[name]) for name in (
            "card", "card2", "border", "text", "muted", "accent", "on_accent", "success", "danger",
            "key_glow", "key_text_lit")}
        self._p["bg"] = r(self._bg_tuple)
        self._p["lane"] = self._p["card"]
        self._p["lane_do"] = self._p["card2"]

    def _font(self, px: float) -> tkfont.Font:
        size = max(7, round(px))
        f = self._fonts.get(size)
        if f is None:
            f = self._fonts[size] = tkfont.Font(family=FONT_FAMILY, weight="bold", size=-size)
        return f

    def _layout(self):
        """Lớp nền: làn, vùng đã qua, viền. Gọi khi đổi cỡ / chế độ sáng tối / DPI."""
        cv = self._cv
        w, h = cv.winfo_width(), cv.winfo_height()
        cv.delete("all")
        cv.configure(bg=self._p["bg"])
        if w < 60 or h < 50:
            self._geo = None
            return
        sc = self._apply_widget_scaling
        lane_w = min((w - sc(4)) / 15, sc(LANE_MAX))
        x0 = (w - 15 * lane_w) / 2
        floor = h - sc(LABEL_H)
        hit_y = floor * (1 - PAST_RATIO)
        self._geo = (x0, lane_w, hit_y, floor)
        p = self._p
        shade = p["muted"]
        for i in range(15):
            xa = x0 + i * lane_w
            base = p["lane_do"] if i in DO_INDEXES else p["lane"]
            cv.create_rectangle(xa, 0, xa + lane_w, hit_y, fill=base, width=0)
            cv.create_rectangle(xa, hit_y, xa + lane_w, floor, fill=mix_hex(base, shade, 0.12), width=0)
        for i in (5, 10):   # ngăn 3 hàng phím: Y…P | H…; | N…/
            x = x0 + i * lane_w
            cv.create_line(x, 0, x, floor, fill=p["border"], width=1)
        cv.create_rectangle(x0, 0, x0 + 15 * lane_w, floor, outline=p["border"], width=1)
        self._paint_dyn()

    def _lane_colors(self, i: int) -> tuple[str, str]:
        base = self._p["lane_do"] if i in DO_INDEXES else self._p["lane"]
        return base, mix_hex(base, self._p["muted"], 0.12)

    def _paint_dyn(self):
        cv = self._cv
        cv.delete("dyn")
        if self._geo is None:
            return
        x0, lane_w, hit_y, floor = self._geo
        p = self._p
        sc = self._apply_widget_scaling
        view, ahead, cur, nxt = self._view or (0.0, 4.0, (), ())
        cur_ids = {id(n) for n in cur}
        nxt_ids = {id(n) for n in nxt}
        hot = {KEY_INDEX[n.key] for n in cur if n.result is None and n.key in KEY_INDEX}
        soon = {KEY_INDEX[n.key] for n in nxt if n.key in KEY_INDEX} - hot
        glow = p["key_glow"]

        # Làn của nốt cần bấm: tô vàng nhạt cả làn để mắt dò ngay ra phím
        for i in hot:
            xa = x0 + i * lane_w
            top, past = self._lane_colors(i)
            cv.create_rectangle(xa, 0, xa + lane_w, hit_y, fill=mix_hex(top, glow, 0.24), width=0, tags="dyn")
            cv.create_rectangle(xa, hit_y, xa + lane_w, floor, fill=mix_hex(past, glow, 0.24), width=0,
                                tags="dyn")
        cv.create_rectangle(x0, hit_y - sc(1), x0 + 15 * lane_w, hit_y + sc(1), fill=p["accent"], width=0,
                            tags="dyn")

        # Nốt trong khung nhìn
        ahead = min(ahead, max(MIN_AHEAD, hit_y / sc(PX_PER_SEC)))
        scale = hit_y / ahead
        pw = min(lane_w - sc(5), sc(34))
        ph = max(sc(NOTE_H), 0.08 * scale)
        radius = min(sc(6), ph / 2.2)
        font = self._font(min(sc(13), ph * 0.72, pw * 0.62))
        lo = bisect_left(self._times, view - (floor - hit_y + ph) / scale)
        focus = []
        for n in self._notes[lo:]:
            y = hit_y - (n.time - view) * scale
            if y < -ph:
                break
            i = KEY_INDEX.get(n.key)
            if i is None:
                continue
            kind = "cur" if id(n) in cur_ids else "next" if id(n) in nxt_ids else "rest"
            if kind == "rest":
                self._note(n, i, y, kind, pw, ph, radius, font)
            else:
                focus.append((n, i, y, kind))
        for n, i, y, kind in reversed(focus):   # nốt cần bấm vẽ sau cùng, nằm trên nốt khác
            self._note(n, i, y, kind, pw, ph, radius, font)
        # Phần nốt lấn xuống dưới đáy dòng nốt → che bằng hàng tên phím
        cv.create_rectangle(0, floor + 1, cv.winfo_width(), cv.winfo_height(), fill=p["bg"], width=0, tags="dyn")

        # Tên phím ở đáy
        for i, key in enumerate(DEFAULT_KEY_LAYOUT):
            on = i in hot or i in soon
            cv.create_text(x0 + (i + 0.5) * lane_w, floor + sc(LABEL_H) / 2, text=key.upper(),
                           fill=p["text"] if i in hot else p["accent"] if i in soon else p["muted"],
                           font=self._font(sc(13) if on else sc(11.5)), tags="dyn")

        text, color = self._message
        if text:
            big = len(text) <= 16
            item = cv.create_text(x0 + 15 * lane_w - sc(12), sc(10), text=text, anchor="ne",
                                  fill=self._apply_appearance_mode(color) if color else p["accent"],
                                  font=self._font(sc(19) if big else sc(13)), tags="dyn")
            bx1, by1, bx2, by2 = cv.bbox(item)
            pad = sc(8)
            back = cv.create_polygon(round_rect((bx1 + bx2) / 2, (by1 + by2) / 2, (bx2 - bx1) / 2 + pad,
                                                (by2 - by1) / 2 + pad * 0.5, sc(8)),
                                     smooth=True, fill=p["card"], outline=p["border"], tags="dyn")
            cv.tag_lower(back, item)

    def _note(self, n, i: int, y: float, kind: str, pw: float, ph: float, radius: float, font):
        cv = self._cv
        p = self._p
        sc = self._apply_widget_scaling
        cx = self._geo[0] + (i + 0.5) * self._geo[1]
        cy = y
        lane = self._lane_colors(i)[0 if y <= self._geo[2] else 1]
        res = n.result
        fill = (p["success"] if res in ("perfect", "hit") else p["key_glow"] if res == "good"
                else p["danger"] if res == "miss" else p["key_glow"] if kind == "cur" else p["accent"])
        if res and res != "miss":
            fill = mix_hex(fill, lane, 0.45)        # đã bấm: nhạt đi, không giành mắt với nốt sắp tới
        elif kind == "rest" and not res:
            fill = mix_hex(fill, lane, 0.22)
        if kind == "cur" and not res:
            g = sc(4)
            cv.create_polygon(round_rect(cx, cy, pw / 2 + g, ph / 2 + g, radius + g), smooth=True,
                              fill=mix_hex(p["key_glow"], lane, 0.55), outline="", tags="dyn")
        outline, ow = "", 0
        if kind == "next" and not res:
            outline, ow = p["key_glow"], sc(2)
        cv.create_polygon(round_rect(cx, cy, pw / 2, ph / 2, radius), smooth=True, fill=fill,
                          outline=outline, width=ow, tags="dyn")
        if ph >= sc(12):
            cv.create_text(cx, cy, text=n.key.upper(), font=font, tags="dyn",
                           fill=p["key_text_lit"] if kind == "cur" and not res else p["on_accent"])

    # Hai hook của CustomTkinter: đổi chế độ sáng/tối và đổi hệ số DPI → vẽ lại canvas
    def _set_appearance_mode(self, mode_string):
        super()._set_appearance_mode(mode_string)
        if hasattr(self, "_cv"):
            self._load_palette()
            self._layout()

    def _set_scaling(self, *args, **kwargs):
        super()._set_scaling(*args, **kwargs)
        if hasattr(self, "_cv"):
            self._fonts.clear()
            self._cv.configure(height=self._apply_widget_scaling(self._height_raw))
            self._layout()

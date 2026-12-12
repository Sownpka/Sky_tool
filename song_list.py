"""
song_list.py
------------
Danh sách bài của trang Thư viện, vẽ trên 1 tk.Canvas thay cho CTkScrollableFrame + 1 CTkButton/bài.

Vì sao: mỗi CTkButton là 1 canvas riêng → 65 bài = 65 widget; tải lại danh sách ~0.7s, mỗi lần
chọn bài phải configure lại cả 65 nút (~150ms), gõ tìm kiếm phải grid lại từng nút. Ở đây chỉ vẽ
các dòng đang hiện trên màn hình (dùng lại 1 nhóm item cố định), nên số bài nhiều cỡ nào vẫn nhẹ.

  - Cuộn chuột mượt (trượt dần tới vị trí đích, ~60 khung hình/giây), kéo thanh cuộn được
  - Rê chuột tô sáng dòng, bài đang chọn tô màu nhấn; tên dài tự cắt "…"
  - move_selection(±1) cho phím mũi tên (gui gọi), chọn bài thì tự cuộn cho bài hiện trong khung
  - Ảnh bìa: dòng có "cover" (cover_cache.community_ref / title_ref) và SongList có covers=CoverCache →
    vẽ ảnh bo góc thay ô chữ cái khi ảnh tải xong; chưa có / không có ảnh thì vẫn là ô chữ cái
Lưu ý: CTkFrame / tkinter dùng sẵn tên self._canvas, _draw, _setup, _w → ở đây dùng _cv, _render, _rebuild, _vw.
"""

import time
import tkinter as tk
import tkinter.font as tkfont
from collections import OrderedDict

import customtkinter as ctk
from PIL import Image, ImageDraw, ImageTk

from ui_common import C, FONT_FAMILY, TILE_HUES, mix_hex, round_rect

FRAME_MS = 15
COVER_POLL_MS = 250   # hỏi bộ ảnh bìa có ảnh mới tải xong chưa
ROW_H = 56            # chiều cao 1 dòng (trước khi nhân DPI)
ROW_GAP = 2
PAD_X = 6             # lề trái/phải của nền dòng
TEXT_X = 12           # lề chữ trong dòng
TILE = 36             # ô chữ cái đầu bên trái mỗi dòng
BAR_W = 6             # thanh cuộn
SCROLL_ROWS = 1.6     # 1 nấc lăn chuột cuộn bao nhiêu dòng
SCROLL_EASE = 20.0    # càng lớn càng tới đích nhanh
PHOTO_ITEMS = 300     # số ảnh bìa đã dựng giữ lại (mỗi ảnh vài KB)


def rounded(im: Image.Image, side: int, radius: float) -> Image.Image:
    """Ảnh vuông → cỡ side×side, bo góc trong suốt (vẽ mặt nạ to gấp 4 rồi thu nhỏ cho mịn cạnh)."""
    out = im.convert("RGBA").resize((side, side), Image.LANCZOS)
    big = side * 4
    mask = Image.new("L", (big, big), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, big - 1, big - 1), radius=radius * 4, fill=255)
    alpha = Image.composite(out.getchannel("A"), Image.new("L", (side, side), 0),
                            mask.resize((side, side), Image.LANCZOS))
    out.putalpha(alpha)
    return out


class SongList(ctk.CTkFrame):
    def __init__(self, master, on_select, bg=None, covers=None):
        super().__init__(master, fg_color="transparent")
        self._on_select = on_select
        self._covers = covers               # cover_cache.CoverCache hoặc None (không có ảnh bìa)
        self._photos: OrderedDict = OrderedDict()  # (ref, cạnh px) → ImageTk.PhotoImage đã bo góc
        self._cover_job = None
        self._bg_tuple = bg or C["card"]
        self._items: list[dict] = []        # {"path", "title", "meta"} theo thứ tự hiển thị
        self._index: dict[str, int] = {}
        self._selected: str | None = None
        self._hover: int | None = None
        self._empty_text = ""
        self._offset = 0.0                  # vị trí cuộn hiện tại (px)
        self._target = 0.0                  # vị trí cuộn đích
        self._loop_id = None
        self._last_frame = 0.0
        self._drag_bar: float | None = None  # khoảng cách chuột → đầu thanh cuộn khi đang kéo
        self._slots: list[dict] = []        # nhóm item canvas dùng lại cho các dòng đang hiện
        self._fit_cache: dict[tuple, str] = {}
        self._vw = self._vh = 1

        self._cv = tk.Canvas(self, highlightthickness=0, bd=0, cursor="hand2")
        self._cv.pack(fill="both", expand=True)
        self._cv.bind("<Configure>", self._on_resize)
        self._cv.bind("<MouseWheel>", self._on_wheel)
        self._cv.bind("<Motion>", self._on_motion)
        self._cv.bind("<Leave>", self._on_leave)
        self._cv.bind("<ButtonPress-1>", self._on_click)
        self._cv.bind("<B1-Motion>", self._on_drag)
        self._cv.bind("<ButtonRelease-1>", self._on_release)
        self._rebuild()
        if self._covers is not None:
            self._cover_job = self.after(COVER_POLL_MS, self._poll_covers)

    # ------------------------------------------------------------ public API

    def set_items(self, items: list[dict]):
        """Thay danh sách (đã lọc). Giữ nguyên vị trí cuộn nếu còn hợp lệ."""
        self._items = items
        self._index = {it["path"]: i for i, it in enumerate(items)}
        self._hover = None
        self._target = self._clamp(self._target)
        self._offset = self._clamp(self._offset)
        self._render()

    def set_selected(self, path: str | None, reveal: bool = True):
        self._selected = path
        if reveal and path in self._index:
            self.reveal(self._index[path])
        self._render()

    def set_empty_text(self, text: str):
        self._empty_text = text
        self._render()

    def reveal(self, index: int):
        """Cuộn (mượt) vừa đủ để dòng index hiện trọn trong khung."""
        top = index * self._pitch
        bottom = top + self._row_h
        if top < self._target:
            self._scroll_to(top - self._pitch * 0.3)
        elif bottom > self._target + self._vh:
            self._scroll_to(bottom - self._vh + self._pitch * 0.3)

    def move_selection(self, delta: int):
        """Chọn bài kế trên/dưới trong danh sách đang hiện (phím mũi tên)."""
        if not self._items:
            return
        i = self._index.get(self._selected)
        i = 0 if i is None else max(0, min(len(self._items) - 1, i + delta))
        self._on_select(self._items[i]["path"])

    # ------------------------------------------------------------ màu & bố cục

    def _rebuild(self):
        r = self._apply_appearance_mode
        self._p = {name: r(C[name]) for name in ("text", "muted", "accent", "accent_soft", "card2", "border")}
        self._p["bg"] = r(self._bg_tuple)
        self._p["on_accent"] = r(C["on_accent"])
        # Ô chữ cái đầu: nền nhạt pha màu + chữ đậm cùng tông
        fade = r((0.86, 0.8))  # (sáng, tối)
        self._tiles = [(mix_hex(r(hue), self._p["bg"], fade), r(hue)) for hue in TILE_HUES]
        sc = self._apply_widget_scaling
        self._row_h = sc(ROW_H)
        self._pitch = self._row_h + sc(ROW_GAP)
        self._pad_x = sc(PAD_X)
        self._text_x = sc(TEXT_X)
        self._bar_w = sc(BAR_W)
        self._tile = sc(TILE)
        self._f_title = tkfont.Font(family=FONT_FAMILY, size=-round(sc(13) * 1.25))
        self._f_title_b = tkfont.Font(family=FONT_FAMILY, size=-round(sc(13) * 1.25), weight="bold")
        self._f_meta = tkfont.Font(family=FONT_FAMILY, size=-round(sc(12) * 1.25))
        self._f_tile = tkfont.Font(family=FONT_FAMILY, size=-round(sc(14) * 1.25), weight="bold")
        self._fit_cache.clear()
        self._photos.clear()  # cỡ ô đổi theo DPI
        cv = self._cv
        cv.delete("all")
        cv.configure(bg=self._p["bg"])
        self._slots = []
        self._empty = cv.create_text(0, 0, text="", fill=self._p["muted"], font=self._f_title,
                                     justify="center", state="hidden")
        self._bar = cv.create_polygon(0, 0, 0, 0, smooth=True, fill=self._p["border"], state="hidden")
        self._render()

    def _set_appearance_mode(self, mode_string):
        super()._set_appearance_mode(mode_string)
        if hasattr(self, "_cv"):
            self._rebuild()

    def _set_scaling(self, *args, **kwargs):
        super()._set_scaling(*args, **kwargs)
        if hasattr(self, "_cv"):
            self._rebuild()

    def _on_resize(self, ev):
        if (ev.width, ev.height) != (self._vw, self._vh):
            self._vw, self._vh = max(ev.width, 1), max(ev.height, 1)
            self._fit_cache.clear()
            self._target = self._clamp(self._target)
            self._offset = self._clamp(self._offset)
            self._render()

    # ------------------------------------------------------------ cuộn

    def _content_h(self) -> float:
        return max(0.0, len(self._items) * self._pitch - (self._pitch - self._row_h))

    def _clamp(self, y: float) -> float:
        return max(0.0, min(y, max(0.0, self._content_h() - self._vh)))

    def _scroll_to(self, y: float):
        self._target = self._clamp(y)
        if abs(self._target - self._offset) > 0.5 and self._loop_id is None:
            self._last_frame = time.perf_counter()
            self._loop_id = self.after(FRAME_MS, self._frame)

    def _frame(self):
        self._loop_id = None
        if not self._cv.winfo_exists():
            return
        now = time.perf_counter()
        dt = min(now - self._last_frame, 0.05)
        self._last_frame = now
        diff = self._target - self._offset
        if abs(diff) <= 0.5:
            self._offset = self._target
        else:
            self._offset += diff * min(1.0, dt * SCROLL_EASE)
            self._loop_id = self.after(FRAME_MS, self._frame)
        self._update_hover_from_pointer()
        self._render()

    def _on_wheel(self, ev):
        notches = ev.delta / 120
        self._scroll_to(self._target - notches * self._pitch * SCROLL_ROWS)
        return "break"

    def _bar_geom(self) -> tuple[float, float] | None:
        """(đầu, chiều dài) thanh cuộn, None nếu không cần cuộn."""
        total = self._content_h()
        if total <= self._vh + 1:
            return None
        length = max(self._vh * self._vh / total, self._row_h * 0.8)
        top = (self._vh - length) * (self._offset / (total - self._vh))
        return top, length

    def _on_bar(self, x: float) -> bool:
        return x >= self._vw - self._bar_w * 3 and self._bar_geom() is not None

    # ------------------------------------------------------------ chuột

    def _row_at(self, y: float) -> int | None:
        i = int((y + self._offset) // self._pitch)
        if 0 <= i < len(self._items) and (y + self._offset) - i * self._pitch <= self._row_h:
            return i
        return None

    def _on_motion(self, ev):
        hover = None if self._on_bar(ev.x) else self._row_at(ev.y)
        if hover != self._hover:
            self._hover = hover
            self._render()

    def _update_hover_from_pointer(self):
        """Khi đang cuộn, dòng dưới con trỏ thay đổi dù chuột đứng yên."""
        try:
            x = self._cv.winfo_pointerx() - self._cv.winfo_rootx()
            y = self._cv.winfo_pointery() - self._cv.winfo_rooty()
        except tk.TclError:
            return
        if 0 <= x < self._vw and 0 <= y < self._vh and self._hover is not None:
            self._hover = self._row_at(y)

    def _on_leave(self, _ev):
        if self._hover is not None:
            self._hover = None
            self._render()

    def _on_click(self, ev):
        geom = self._bar_geom()
        if geom is not None and self._on_bar(ev.x):
            top, length = geom
            if top <= ev.y <= top + length:
                self._drag_bar = ev.y - top
            else:  # bấm vào rãnh → nhảy tới đó
                self._drag_bar = length / 2
                self._drag_to(ev.y)
            return
        i = self._row_at(ev.y)
        if i is not None:
            self._on_select(self._items[i]["path"])

    def _on_drag(self, ev):
        if self._drag_bar is not None:
            self._drag_to(ev.y)

    def _drag_to(self, y: float):
        geom = self._bar_geom()
        if geom is None:
            return
        _top, length = geom
        span = self._vh - length
        frac = 0.0 if span <= 0 else (y - self._drag_bar) / span
        self._offset = self._target = self._clamp(frac * (self._content_h() - self._vh))
        self._render()

    def _on_release(self, _ev):
        self._drag_bar = None

    # ------------------------------------------------------------ vẽ

    def _fit(self, text: str, font: tkfont.Font, width: float) -> str:
        """Cắt chữ cho vừa width, thêm "…" (có cache theo nội dung + bề rộng)."""
        key = (text, str(font), int(width))
        hit = self._fit_cache.get(key)
        if hit is not None:
            return hit
        out = text
        if font.measure(text) > width:
            lo, hi = 0, len(text)
            while lo < hi:  # tìm kiếm nhị phân độ dài dài nhất còn vừa
                mid = (lo + hi + 1) // 2
                if font.measure(text[:mid] + "…") <= width:
                    lo = mid
                else:
                    hi = mid - 1
            out = text[:lo].rstrip() + "…"
        if len(self._fit_cache) > 4000:
            self._fit_cache.clear()
        self._fit_cache[key] = out
        return out

    @staticmethod
    def _initial(title: str) -> str:
        """Chữ cái / số đầu tiên của tên bài (bỏ ký tự đặc biệt), "♪" nếu không có."""
        ch = next((c for c in title if c.isalnum()), "")
        return ch.upper() if ch else "♪"

    def _tile_colors(self, title: str) -> tuple[str, str]:
        return self._tiles[sum(map(ord, title)) % len(self._tiles)]

    def _slot(self, n: int) -> dict:
        while len(self._slots) <= n:
            cv = self._cv
            slot = {
                "bg": cv.create_polygon(0, 0, 0, 0, smooth=True, fill="", outline="", state="hidden"),
                "tile": cv.create_polygon(0, 0, 0, 0, smooth=True, fill="", outline="", state="hidden"),
                "letter": cv.create_text(0, 0, text="", state="hidden"),
                "img": cv.create_image(0, 0, state="hidden"),
                "title": cv.create_text(0, 0, anchor="w", text="", state="hidden"),
                "meta": cv.create_text(0, 0, anchor="w", text="", state="hidden"),
            }
            cv.tag_raise(self._bar)
            self._slots.append(slot)
        return self._slots[n]

    def _render(self):
        cv, p = self._cv, self._p
        w, h = self._vw, self._vh
        used = 0
        if self._items:
            cv.itemconfigure(self._empty, state="hidden")
            first = max(0, int(self._offset // self._pitch))
            last = min(len(self._items), int((self._offset + h) // self._pitch) + 1)
            right = w - self._bar_w * 2.2  # chừa chỗ thanh cuộn
            tile_x = self._pad_x + self._text_x * 0.8
            tx = tile_x + self._tile + self._text_x
            text_w = right - tx - self._text_x
            for i in range(first, last):
                it = self._items[i]
                slot = self._slot(used)
                used += 1
                top = i * self._pitch - self._offset
                selected = it["path"] == self._selected
                if selected:
                    fill = p["accent_soft"]
                elif i == self._hover:
                    fill = p["card2"]
                else:
                    fill = ""
                cx = (self._pad_x + right) / 2
                cv.coords(slot["bg"], *round_rect(cx, top + self._row_h / 2, (right - self._pad_x) / 2,
                                                  self._row_h / 2, self._row_h * 0.2))
                cv.itemconfigure(slot["bg"], fill=fill, state="normal" if fill else "hidden")
                cy = top + self._row_h / 2
                tile_fill, tile_ink = (p["accent"], p["on_accent"]) if selected else self._tile_colors(it["title"])
                ht = self._tile / 2
                photo = self._cover_photo(it.get("cover"))
                if photo is not None:
                    cv.coords(slot["img"], tile_x + ht, cy)
                    cv.itemconfigure(slot["img"], image=photo, state="normal")
                    cv.itemconfigure(slot["tile"], state="hidden")
                    cv.itemconfigure(slot["letter"], state="hidden")
                else:
                    cv.itemconfigure(slot["img"], image="", state="hidden")
                    cv.coords(slot["tile"], *round_rect(tile_x + ht, cy, ht, ht, self._tile * 0.3))
                    cv.itemconfigure(slot["tile"], fill=tile_fill, state="normal")
                    cv.coords(slot["letter"], tile_x + ht, cy)
                    cv.itemconfigure(slot["letter"], text=self._initial(it["title"]), font=self._f_tile,
                                     fill=tile_ink, state="normal")
                f_title = self._f_title_b if selected else self._f_title
                cv.coords(slot["title"], tx, top + self._row_h * 0.35)
                cv.itemconfigure(slot["title"], text=self._fit(it["title"], f_title, text_w), font=f_title,
                                 fill=p["accent"] if selected else p["text"], state="normal")
                cv.coords(slot["meta"], tx, top + self._row_h * 0.7)
                cv.itemconfigure(slot["meta"], text=self._fit(it["meta"], self._f_meta, text_w),
                                 font=self._f_meta, fill=p["text"] if selected else p["muted"],
                                 state="normal")
        else:
            cv.coords(self._empty, w / 2, min(h / 2, self._row_h * 1.6))
            cv.itemconfigure(self._empty, text=self._empty_text, width=max(w - 40, 40), state="normal")
        for slot in self._slots[used:]:
            for item in slot.values():
                cv.itemconfigure(item, state="hidden")
        geom = self._bar_geom()
        if geom is None:
            cv.itemconfigure(self._bar, state="hidden")
        else:
            top, length = geom
            bw = self._bar_w
            color = p["muted"] if self._drag_bar is not None else p["border"]
            cv.coords(self._bar, *round_rect(w - bw * 1.3, top + length / 2, bw / 2, length / 2 - 2, bw / 2))
            cv.itemconfigure(self._bar, fill=color, state="normal")

    # ------------------------------------------------------------ ảnh bìa

    def _cover_photo(self, ref: str | None):
        """PhotoImage bo góc của ảnh bìa (cache theo cỡ ô), None nếu chưa có ảnh."""
        if not ref or self._covers is None:
            return None
        side = max(8, round(self._tile))
        key = (ref, side)
        photo = self._photos.get(key)
        if photo is not None:
            self._photos.move_to_end(key)
            return photo
        im = self._covers.image(ref)
        if im is None:
            return None
        photo = ImageTk.PhotoImage(rounded(im, side, side * 0.3), master=self._cv)
        self._photos[key] = photo
        while len(self._photos) > PHOTO_ITEMS:
            self._photos.popitem(last=False)
        return photo

    def _poll_covers(self):
        self._cover_job = None
        if not self.winfo_exists():
            return
        if self._covers.take_ready():
            self._render()
        self._cover_job = self.after(COVER_POLL_MS, self._poll_covers)

    def destroy(self):
        if self._cover_job is not None:
            try:
                self.after_cancel(self._cover_job)
            except Exception:
                pass
            self._cover_job = None
        if self._loop_id is not None:
            try:
                self.after_cancel(self._loop_id)
            except Exception:
                pass
            self._loop_id = None
        super().destroy()

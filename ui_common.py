"""
ui_common.py
------------
Thành phần giao diện dùng chung: bảng màu, font, biểu tượng, nút chọn (segmented), định dạng thời gian,
trộn màu. Lưới 15 phím có hoạt ảnh nằm ở key_grid.py.

Biểu tượng vẽ từ font biểu tượng có sẵn của Windows (Segoe Fluent Icons trên Win 11, Segoe MDL2 Assets
trên Win 10) bằng Pillow → nét đều, cùng cỡ, không phụ thuộc emoji. Thiếu font / Pillow thì icon() trả về
None và nút chỉ hiện chữ.
"""

import os
import tkinter as tk

import customtkinter as ctk

try:
    from PIL import Image, ImageDraw, ImageFont
except ImportError:  # pragma: no cover
    Image = ImageDraw = ImageFont = None

# Mỗi màu là (chế độ sáng, chế độ tối). Tông "bầu trời Sky": sáng = trời xanh ban ngày, tối = hoàng hôn tím chàm.
# accent (xanh trời) = chữ / viền / mục đang chọn; primary (vàng ánh nến) = nút hành động chính + phím sáng.
C = {
    "bg": ("#E8F3FF", "#10143A"),
    "sidebar": ("#F5FAFF", "#141A47"),
    "card": ("#FFFFFF", "#1B2256"),
    "card2": ("#EDF5FF", "#242C68"),
    "stage": ("#F2F8FF", "#151B4A"),       # nền lõm sau lưới phím
    "border": ("#D2E3F5", "#343E80"),
    "text": ("#172B4D", "#F4F6FF"),
    "muted": ("#5B7092", "#A6B0DC"),
    "accent": ("#1673D4", "#6CC6FF"),
    "accent_hover": ("#0F62B8", "#4FB4F5"),
    "accent_soft": ("#DCEBFF", "#25356F"),
    "on_accent": ("#FFFFFF", "#06223A"),
    "primary": ("#FFB627", "#FFC94A"),      # nút chính: vàng ánh nến
    "primary_hover": ("#F5A20F", "#FFB627"),
    "on_primary": ("#3A2200", "#3A2200"),
    "info": ("#7A5AE0", "#B9A2FF"),
    "info_soft": ("#ECE6FF", "#2F2A6B"),
    "danger": ("#D93A3A", "#FF7A7A"),
    "danger_hover": ("#BE2E2E", "#F05F5F"),
    "danger_soft": ("#FFE3E3", "#40234E"),
    "success": ("#0E8746", "#4FDB98"),
    "success_soft": ("#DCF5E7", "#173F4F"),
    "switch_off": ("#C3D5EA", "#3A4486"),   # rãnh công tắc lúc tắt
    "knob": ("#FFFFFF", "#F4F6FF"),         # nút tròn của công tắc / thanh trượt
    "key": ("#F1F7FF", "#222A66"),
    "key_do": ("#E1EDFC", "#2C357A"),
    "key_edge": ("#C6DAF0", "#414D96"),      # viền mảnh của phím lúc nghỉ
    "key_glow": ("#FFB21F", "#FFD36B"),      # màu phím khi sáng
    "key_core": ("#FFF8E1", "#FFFFFF"),      # lõi sáng ở giữa phím khi vừa bấm
    "key_text_lit": ("#3B2705", "#3B2705"),  # chữ trên phím đang sáng
}

# Màu ô chữ cái đầu trong danh sách bài (chọn theo tên bài)
TILE_HUES = [("#3D7BF0", "#7FAEFF"), ("#9A5CF0", "#C29BFF"), ("#0FA3B8", "#4FD8E8"),
             ("#F07A22", "#FFA762"), ("#1F9E5A", "#5EE0A0"), ("#E0457E", "#FF8DB8")]

FONT_FAMILY = "Segoe UI"
DO_INDEXES = {0, 7, 14}  # 3 nốt "Đô" của lưới — vẽ tròn để dễ định vị


def _patch_forced_redraws():
    """
    CustomTkinter 5.2.2: CTkOptionMenu._draw và CTkScrollbar._draw gọi canvas.update_idletasks() → mỗi lần
    vẽ lại (mỗi bước kéo dãn cửa sổ) ép Tk dàn lại + vẽ lại CẢ CỬA SỔ ngay lập tức, chồng lên nhau theo số
    ô chọn / thanh cuộn → kéo cửa sổ bị khựng (~260 ms/bước). Bỏ lệnh đó trong lúc _draw: Tk vẫn vẽ ở
    vòng idle kế tiếp như mọi widget khác.
    """
    def wrap(draw):
        if getattr(draw, "_sky_no_flush", False):
            return draw

        def _draw(self, *args, **kwargs):
            canvas = self._canvas
            canvas.update_idletasks = _noop  # che phương thức của lớp chỉ trong lúc vẽ
            try:
                return draw(self, *args, **kwargs)
            finally:
                del canvas.update_idletasks
        _draw._sky_no_flush = True
        return _draw

    for cls in (ctk.CTkOptionMenu, ctk.CTkScrollbar):
        cls._draw = wrap(cls._draw)


def _noop(*_args, **_kwargs):
    return None


_patch_forced_redraws()


def reduce_resize_repaint(window) -> bool:
    """
    Windows: Tk đăng ký lớp cửa sổ TkTopLevel / TkChild với CS_HREDRAW | CS_VREDRAW → mỗi bước kéo dãn
    cửa sổ, Windows bắt vẽ lại TOÀN BỘ widget con (~1 ms / widget CustomTkinter, cả trăm widget → khựng
    ~100 ms/bước) dù không widget nào đổi cỡ. Bỏ 2 cờ đó: phần mới lộ ra vẫn được vẽ, widget đổi cỡ vẫn
    tự vẽ lại (Tk xử lý <Configure> của từng widget). Cờ thuộc LỚP cửa sổ → gọi 1 lần sau khi cửa sổ hiện
    là đủ cho cả app. Trả False nếu không làm được (không phải Windows, lỗi API) — app vẫn chạy bình thường.
    """
    if os.name != "nt":
        return False
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        get_cls = getattr(user32, "GetClassLongPtrW", None) or user32.GetClassLongW  # Python 32-bit
        set_cls = getattr(user32, "SetClassLongPtrW", None) or user32.SetClassLongW
        get_cls.restype = ctypes.c_size_t
        get_cls.argtypes = [wintypes.HWND, ctypes.c_int]
        set_cls.restype = ctypes.c_size_t
        set_cls.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_size_t]
        get_parent = user32.GetParent
        get_parent.restype = wintypes.HWND
        get_parent.argtypes = [wintypes.HWND]
        gcl_style, redraw = -26, 0x0001 | 0x0002  # GCL_STYLE, CS_VREDRAW | CS_HREDRAW

        child = window.winfo_id()             # cửa sổ Tk của toplevel (lớp TkChild — chung mọi widget)
        wrapper = get_parent(child)           # khung ngoài do Tk tạo khi hiện cửa sổ (lớp TkTopLevel)
        if not child or not wrapper:
            return False  # cửa sổ chưa hiện → gọi lại sau
        for hwnd in (child, wrapper):
            style = get_cls(hwnd, gcl_style)
            if style & redraw:
                set_cls(hwnd, gcl_style, style & ~redraw)
        return True
    except Exception:
        return False


def font(size=13, weight="normal"):
    return ctk.CTkFont(family=FONT_FAMILY, size=size, weight=weight)


def fmt_time(seconds: float) -> str:
    seconds = max(0, int(round(seconds)))
    return f"{seconds // 60}:{seconds % 60:02d}"


def mix_hex(a: str, b: str, f: float) -> str:
    """Trộn 2 màu hex \"#RRGGBB\" theo tỉ lệ f (0 = a, 1 = b)."""
    a, b = a.lstrip("#"), b.lstrip("#")
    ch = [round(int(a[i:i + 2], 16) * (1 - f) + int(b[i:i + 2], 16) * f) for i in (0, 2, 4)]
    return "#" + "".join(f"{c:02X}" for c in ch)


def mix(c1: tuple, c2: tuple, f: float) -> tuple:
    """Trộn 2 màu (sáng, tối) theo tỉ lệ f (0 = c1, 1 = c2)."""
    f = min(max(f, 0.0), 1.0)
    return (mix_hex(c1[0], c2[0], f), mix_hex(c1[1], c2[1], f))


def round_rect(cx: float, cy: float, hw: float, hh: float, r: float) -> list[float]:
    """Toạ độ polygon (smooth=True) của hình chữ nhật bo góc tâm (cx, cy), nửa rộng hw, nửa cao hh."""
    x1, y1, x2, y2 = cx - hw, cy - hh, cx + hw, cy + hh
    return [x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r, x2, y2 - r, x2, y2,
            x2 - r, y2, x1 + r, y2, x1, y2, x1, y2 - r, x1, y1 + r, x1, y1]


# -----------------------------------------------------------------------------
# Biểu tượng
# -----------------------------------------------------------------------------

# tên → (mã trong Segoe Fluent Icons, mã trong Segoe MDL2 Assets)
ICONS = {
    "library": ("E8D6", "E8D6"),
    "practice": ("E7FC", "E7FC"),
    "editor": ("E70F", "E70F"),
    "convert": ("E8AB", "E8AB"),
    "import": ("E896", "E896"),
    "account": ("E77B", "E77B"),
    "play": ("F5B0", "E768"),
    "stop": ("EE95", "E71A"),
    "preview": ("E7F6", "E7F6"),
    "delete": ("E74D", "E74D"),
    "add": ("E710", "E710"),
    "folder": ("E838", "E838"),
    "refresh": ("E72C", "E72C"),
    "lock": ("E72E", "E72E"),
    "unlock": ("E785", "E785"),
    "search": ("E721", "E721"),
    "undo": ("E7A7", "E7A7"),
    "redo": ("E7A6", "E7A6"),
    "save": ("E74E", "E74E"),
    "zoom_in": ("E8A3", "E8A3"),
    "zoom_out": ("E71F", "E71F"),
    "prev": ("E76B", "E76B"),
    "next": ("E76C", "E76C"),
    "check": ("E73E", "E73E"),
    "info": ("E946", "E946"),
    "file": ("E8A5", "E8A5"),
    "copy": ("E8C8", "E8C8"),
    "logout": ("E7E8", "E7E8"),
    "moon": ("E708", "E708"),
    "globe": ("E774", "E774"),
    "speed": ("E916", "E916"),
    "timer": ("E823", "E823"),
    "loop": ("E8EE", "E8EE"),
    "combo": ("E945", "E945"),
    "star": ("E734", "E734"),
    "flag": ("E7C1", "E7C1"),
    "image": ("E8B9", "E8B9"),
    "note": ("EC4F", "EC4F"),
    "settings": ("E713", "E713"),
    "back": ("E97A", "E97A"),
    "list": ("E8FD", "E8FD"),
    "tune": ("E9E9", "E9E9"),
    "restart": ("E72C", "E72C"),
    "link": ("E8A7", "E8A7"),
    "update": ("E895", "E895"),
    "community": ("E716", "E716"),
    "heart": ("EB51", "EB51"),
    "heart_fill": ("EB52", "EB52"),
    "donate": ("EB51", "EB51"),
    "playlist": ("E8FD", "E8FD"),
    "upload": ("E898", "E898"),
    "download": ("E896", "E896"),
    "more": ("E712", "E712"),
    "market": ("E7BF", "E7BF"),
    "bug": ("EBE8", "EBE8"),
    "video": ("E714", "E714"),
}

_ICON_FONTS = (("SegoeIcons.ttf", 0), ("segmdl2.ttf", 1))
_RENDER = 64  # vẽ to rồi CTkImage thu nhỏ theo DPI → nét mịn
_icon_font = None  # (ImageFont, chỉ số cột mã) hoặc False nếu không có
_icon_cache: dict = {}


def _load_icon_font():
    global _icon_font
    if _icon_font is None:
        _icon_font = False
        if ImageFont is not None:
            fonts_dir = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")
            for name, col in _ICON_FONTS:
                path = os.path.join(fonts_dir, name)
                if os.path.exists(path):
                    try:
                        _icon_font = (ImageFont.truetype(path, round(_RENDER * 0.78)), col)
                        break
                    except OSError:
                        continue
    return _icon_font or None


def _glyph_image(ch: str, color: str, fnt) -> "Image.Image":
    img = Image.new("RGBA", (_RENDER, _RENDER), (0, 0, 0, 0))
    ImageDraw.Draw(img).text((_RENDER / 2, _RENDER / 2), ch, font=fnt, fill=color, anchor="mm")
    return img


def icon(name: str, size: int = 16, color=None):
    """CTkImage của biểu tượng `name` (xem ICONS), màu (sáng, tối). None nếu máy không có font biểu tượng."""
    color = color or C["text"]
    key = (name, size, color)
    if key in _icon_cache:
        return _icon_cache[key]
    loaded = _load_icon_font()
    img = None
    if loaded is not None and name in ICONS:
        fnt, col = loaded
        ch = chr(int(ICONS[name][col], 16))
        light, dark = (color, color) if isinstance(color, str) else color
        try:
            img = ctk.CTkImage(light_image=_glyph_image(ch, light, fnt),
                               dark_image=_glyph_image(ch, dark, fnt), size=(size, size))
        except Exception:  # glyph thiếu trong font cũ…
            img = None
    _icon_cache[key] = img
    return img


def switch(master, **kw):
    """Công tắc bật/tắt theo bảng màu của app (không chữ, nút tròn trắng dễ thấy ở cả 2 chế độ)."""
    kw.setdefault("text", "")
    kw.setdefault("width", 44)
    kw.setdefault("switch_width", 38)
    kw.setdefault("switch_height", 20)
    kw.setdefault("fg_color", C["switch_off"])
    kw.setdefault("progress_color", C["accent"])
    kw.setdefault("button_color", C["knob"])
    kw.setdefault("button_hover_color", C["knob"])
    return ctk.CTkSwitch(master, **kw)


# -----------------------------------------------------------------------------
# Khung cuộn
# -----------------------------------------------------------------------------

class AutoScrollFrame(ctk.CTkScrollableFrame):
    """CTkScrollableFrame chỉ hiện thanh cuộn khi nội dung dài hơn khung (cửa sổ nhỏ, form dài).
    Dùng thuộc tính nội bộ _parent_canvas / _scrollbar của CustomTkinter 5.2."""

    def __init__(self, master, **kw):
        kw.setdefault("fg_color", "transparent")
        kw.setdefault("corner_radius", 0)
        kw.setdefault("scrollbar_button_color", C["border"])
        kw.setdefault("scrollbar_button_hover_color", C["muted"])
        super().__init__(master, **kw)
        self._sky_pending = False
        self._parent_canvas.bind("<Configure>", self._sky_queue_check, add="+")
        self.bind("<Configure>", self._sky_queue_check, add="+")

    def _sky_queue_check(self, _event=None):
        if not self._sky_pending:
            self._sky_pending = True
            self.after_idle(self._sky_check)

    def _sky_check(self):
        self._sky_pending = False
        try:
            need = self.winfo_reqheight()
            have = self._parent_canvas.winfo_height()
        except Exception:  # widget đã bị huỷ
            return
        if need <= have + 1:
            if self._scrollbar.winfo_manager():
                self._scrollbar.grid_remove()
            self._parent_canvas.yview_moveto(0)
        elif not self._scrollbar.winfo_manager():
            self._scrollbar.grid()


# -----------------------------------------------------------------------------
# Chú thích khi rê chuột
# -----------------------------------------------------------------------------

class Tooltip:
    """Chú thích nhỏ hiện dưới widget khi rê chuột ~0.45s (cho nút chỉ có biểu tượng).
    text: chuỗi hoặc hàm trả chuỗi (đọc lúc hiện); chuỗi rỗng = không hiện."""

    DELAY_MS = 450

    def __init__(self, widget, text):
        self._w = widget
        self.text = text
        self._job = None
        self._tip = None
        # Gắn vào khung ngoài (tk.Frame) của widget CTk: <Enter>/<Leave> của khung ngoài nhận cả khi chuột
        # vào/ra qua canvas, chữ bên trong
        tk.Misc.bind(widget, "<Enter>", self._enter, "+")
        tk.Misc.bind(widget, "<Leave>", self._leave, "+")
        tk.Misc.bind(widget, "<ButtonPress>", self._hide, "+")
        tk.Misc.bind(widget, "<Destroy>", self._hide, "+")

    def _enter(self, _e=None):
        self._cancel()
        self._job = self._w.after(self.DELAY_MS, self._show)

    def _leave(self, _e=None):
        # Chuột chuyển từ khung ngoài vào canvas / chữ con cũng sinh <Leave> → còn trong vùng nút thì bỏ qua
        try:
            x, y = self._w.winfo_pointerxy()
            rx, ry = self._w.winfo_rootx(), self._w.winfo_rooty()
            if rx <= x < rx + self._w.winfo_width() and ry <= y < ry + self._w.winfo_height():
                return
        except tk.TclError:
            pass
        self._hide()

    def _cancel(self):
        if self._job is not None:
            try:
                self._w.after_cancel(self._job)
            except tk.TclError:
                pass
            self._job = None

    def _hide(self, _e=None):
        self._cancel()
        if self._tip is not None:
            try:
                self._tip.destroy()
            except tk.TclError:
                pass
            self._tip = None

    def _show(self):
        self._job = None
        text = self.text() if callable(self.text) else self.text
        if not text or self._tip is not None or not self._w.winfo_exists():
            return
        dark = 1 if ctk.get_appearance_mode().lower() == "dark" else 0
        tip = tk.Toplevel(self._w)
        tip.wm_overrideredirect(True)
        try:
            tip.attributes("-topmost", True)
        except tk.TclError:
            pass
        tk.Label(tip, text=text, bg=C["text"][dark], fg=C["card"][dark], padx=8, pady=4, justify="left",
                 font=(FONT_FAMILY, 9), wraplength=320).pack()
        tip.update_idletasks()
        w, h = tip.winfo_reqwidth(), tip.winfo_reqheight()
        x = self._w.winfo_rootx() + self._w.winfo_width() // 2 - w // 2
        y = self._w.winfo_rooty() + self._w.winfo_height() + 6
        x = max(4, min(x, self._w.winfo_screenwidth() - w - 4))
        if y + h > self._w.winfo_screenheight() - 4:
            y = self._w.winfo_rooty() - h - 6
        tip.geometry(f"+{x}+{y}")
        self._tip = tip


# -----------------------------------------------------------------------------
# Nút chọn
# -----------------------------------------------------------------------------

class Segmented(ctk.CTkSegmentedButton):
    """CTkSegmentedButton có màu chữ riêng cho mục đang chọn (bản gốc dùng chung 1 màu chữ →
    chữ trắng trên nền vàng rất khó đọc). Mặc định theo bảng màu của app."""

    def __init__(self, master, selected_text_color=None, **kw):
        self._sel_text = selected_text_color or C["on_accent"]
        self._unsel_text = kw.get("text_color", C["text"])
        kw.setdefault("text_color", self._unsel_text)
        kw.setdefault("font", font(12, "bold"))
        kw.setdefault("height", 32)
        kw.setdefault("corner_radius", 9)
        kw.setdefault("border_width", 3)
        kw.setdefault("fg_color", C["card2"])
        kw.setdefault("selected_color", C["accent"])
        kw.setdefault("selected_hover_color", C["accent_hover"])
        kw.setdefault("unselected_color", C["card2"])
        kw.setdefault("unselected_hover_color", C["border"])
        super().__init__(master, **kw)

    def _select_button_by_value(self, value: str):
        super()._select_button_by_value(value)
        if value in self._buttons_dict:
            self._buttons_dict[value].configure(text_color=self._sel_text)

    def _unselect_button_by_value(self, value: str):
        super()._unselect_button_by_value(value)
        if value in self._buttons_dict:
            self._buttons_dict[value].configure(text_color=self._unsel_text)

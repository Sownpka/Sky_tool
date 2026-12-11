"""
editor_page.py
--------------
Trang "Sửa nốt": xem sheet dạng piano roll (15 hàng = 15 phím, trục ngang = thời gian)
và sửa trực tiếp những nốt nghe sai sau khi convert MIDI.

  - Nốt lạc giọng (bị nắn khi convert) tô đỏ, nốt bị gập quãng 8 tô xanh; nút ◀ ▶ nhảy giữa các nốt lạc.
  - Chọn nốt rồi bấm phím Y…/ để đặt phím, ↑↓ lên/xuống 1 bậc, ←→ dời thời gian, kéo chuột để dời.
  - Nhấp đúp ô trống để thêm nốt, Del xoá, Enter "giữ nguyên" nốt lạc rồi sang nốt lạc kế.
  - Chế độ "Thêm nốt" (nút ✚ / Ctrl+N): gõ Y…/ để thêm nốt tại con trỏ (giữ nhiều phím = hợp âm),
    nhả phím thì con trỏ tiến 1 bước; nhấp ô trống thêm nốt; ←→ tiến/lùi 1 bước để chừa khoảng nghỉ.
  - Space nghe thử từ con trỏ (âm thanh trong app, không gửi phím vào game), Ctrl+Z / Ctrl+Y, Ctrl+S lưu.

Logic sửa nằm trong sheet_editor.py; file này chỉ lo hiển thị và nhận thao tác.
"""

import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import messagebox

import customtkinter as ctk

import player
from i18n import t
from midi_converter import DEFAULT_KEY_LAYOUT, FLAG_FOLDED, FLAG_SNAPPED
from sheet_editor import SheetDoc, key_index, key_note_name
from ui_common import C, DO_INDEXES, font, icon

ROWS = len(DEFAULT_KEY_LAYOUT)
RULER_H = 22
ROW_H = 24
PAD_X = 12
GUTTER_W = 72
NOTE_MIN_W = 8
TICK_MS = 30
ZOOM_MIN, ZOOM_MAX = 15.0, 600.0
NUDGE_SECONDS = 0.05
FINE_NUDGE_SECONDS = 0.01
STEP_CHOICES = (0.1, 0.2, 0.25, 0.5, 1.0)  # bước nhập của chế độ Thêm nốt (giây)

FOLDED_COLOR = ("#8A5CE6", "#B79BFF")

# Bit trạng thái phím bổ trợ trong sự kiện Tk
SHIFT_MASK = 0x0001
CTRL_MASK = 0x0004


def fmt_clock(seconds: float) -> str:
    seconds = max(seconds, 0.0)
    return f"{int(seconds // 60)}:{seconds % 60:05.2f}"


def fmt_ruler(seconds: float, step: float) -> str:
    """Nhãn thước thời gian: 1:05 (bước ≥ 1s) hoặc 1:05.5 (bước 0.5s)."""
    m, sec = divmod(seconds, 60)
    return f"{int(m)}:{sec:02.0f}" if step >= 1 else f"{int(m)}:{sec:04.1f}"


class EditorPage(ctk.CTkFrame):
    def __init__(self, master, app):
        super().__init__(master, fg_color="transparent")
        self.app = app
        self.selection: list[dict] = []
        self.cursor = 0.0
        self._items: dict[int, int] = {}          # id(event) -> canvas item
        self._item_event: dict[int, dict] = {}    # canvas item -> event
        self._drag: dict | None = None
        self._play_wall: float | None = None
        self._play_offset = 0.0
        self._play_done = True
        self._tick_id = None
        self.add_mode = False
        self._held: set[int] = set()       # keycode các phím nốt đang giữ (chế độ Thêm nốt)
        self._chord: list[dict] = []       # nốt vừa thêm của lần bấm hiện tại (hợp âm)
        self._chord_time = 0.0
        self._build()
        self.refresh()

    # ------------------------------------------------------------------ state

    @property
    def doc(self) -> SheetDoc | None:
        # Lưu trên app để không mất bản đang sửa khi giao diện dựng lại (đổi ngôn ngữ)
        return self.app._editor_doc

    @property
    def pxps(self) -> float:
        return self.app._editor_zoom

    @property
    def step(self) -> float:
        return self.app._editor_step

    @property
    def playing(self) -> bool:
        return not self._play_done

    def _dark(self) -> bool:
        return ctk.get_appearance_mode().lower() == "dark"

    def _c(self, color) -> str:
        if isinstance(color, str):
            return color
        return color[1] if self._dark() else color[0]

    # --------------------------------------------------------------------- UI

    def _build(self):
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)

        head = self.app._page_header(self, t("editor_title"), "", "editor")
        head.grid(row=0, column=0, sticky="ew", pady=(0, 12))
        self._song_label = head.sub
        tools = head.tools
        ghost, primary = self.app._ghost_button, self.app._primary_button
        self._step_menu = ctk.CTkOptionMenu(
            tools, values=[t("editor_step", s=f"{s:g}") for s in STEP_CHOICES], command=self._on_step,
            height=38, width=126, corner_radius=10, font=font(13), dropdown_font=font(13),
            fg_color=C["card2"], button_color=C["border"], button_hover_color=C["muted"],
            text_color=C["text"], dynamic_resizing=False, dropdown_fg_color=C["card"],
            dropdown_hover_color=C["card2"], dropdown_text_color=C["text"],
        )
        self._step_menu.set(t("editor_step", s=f"{self.step:g}"))
        has_icons = icon("undo") is not None
        self._add_btn = self._icon_btn(ghost(tools, t("editor_add_mode"), self.toggle_add_mode, "add",
                                             width=124, height=36), "add")
        self._add_btn.pack(side="left", padx=(0, 10))
        self._undo_btn = self._icon_btn(ghost(tools, "" if has_icons else "↶", self.undo, "undo",
                                              width=36, height=36), "undo")
        self._undo_btn.pack(side="left", padx=(0, 4))
        self._redo_btn = self._icon_btn(ghost(tools, "" if has_icons else "↷", self.redo, "redo",
                                              width=36, height=36), "redo")
        self._redo_btn.pack(side="left", padx=(0, 10))
        ghost(tools, t("practice_change_song"), lambda: self.app._show_page("library"), "library",
              width=104, height=36).pack(side="left", padx=(0, 8))
        self._save_btn = self._icon_btn(primary(tools, t("editor_save"), self.save, "save", width=96, height=36,
                                                font=font(13, "bold")), "save", primary=True)
        self._save_btn.pack(side="left")

        card = self.app._card(self)
        card.grid(row=1, column=0, sticky="nsew")
        card.grid_columnconfigure(0, weight=1)

        # Thanh công cụ
        bar = ctk.CTkFrame(card, fg_color="transparent")
        bar.grid(row=0, column=0, sticky="ew", padx=18, pady=(12, 6))
        bar.grid_columnconfigure(1, weight=1)
        # [◀] Còn N nốt lạc giọng [▶] — gọn để vừa cả khi cửa sổ ở kích thước nhỏ nhất
        nav = ctk.CTkFrame(bar, fg_color="transparent")
        nav.grid(row=0, column=0, sticky="w")
        self._prev_btn = self._icon_btn(ghost(nav, "" if has_icons else "◀", lambda: self.jump_flag(True),
                                              "prev", width=34), "prev")
        self._prev_btn.pack(side="left")
        self._flag_label = ctk.CTkLabel(nav, text="", font=font(13, "bold"), text_color=C["danger"])
        self._flag_label.pack(side="left", padx=10)
        self._next_btn = self._icon_btn(ghost(nav, "" if has_icons else "▶", lambda: self.jump_flag(False),
                                              "next", width=34), "next")
        self._next_btn.pack(side="left")

        actions = ctk.CTkFrame(bar, fg_color="transparent")
        actions.grid(row=0, column=2, sticky="e")
        self._accept_btn = self._icon_btn(ghost(actions, t("editor_accept"), self.accept_selection, "check",
                                                width=104), "check")
        self._accept_btn.pack(side="left", padx=(0, 4))
        self._delete_btn = self._icon_btn(ghost(actions, t("editor_delete"), self.delete_selection, "delete",
                                                width=72), "delete")
        self._delete_btn.pack(side="left", padx=(0, 10))
        self._play_btn = self._icon_btn(primary(actions, t("editor_play"), self.toggle_play, "play",
                                                width=150, height=34, font=font(13, "bold")), "play", primary=True)
        self._play_btn.pack(side="left")

        # Piano roll: cột nhãn phím cố định + canvas cuộn ngang
        roll = ctk.CTkFrame(card, fg_color="transparent")
        roll.grid(row=1, column=0, sticky="ew", padx=18)
        roll.grid_columnconfigure(1, weight=1)
        height = RULER_H + ROWS * ROW_H
        self._gutter = tk.Canvas(roll, width=GUTTER_W, height=height, highlightthickness=0, bd=0)
        self._gutter.grid(row=0, column=0, sticky="ns")
        self._roll = tk.Canvas(roll, height=height, highlightthickness=0, bd=0, takefocus=1,
                                 xscrollincrement=1)
        self._roll.grid(row=0, column=1, sticky="ew")
        self._hbar = ctk.CTkScrollbar(roll, orientation="horizontal", command=self._roll.xview,
                                      button_color=C["border"], button_hover_color=C["muted"])
        self._hbar.grid(row=1, column=1, sticky="ew", pady=(4, 0))
        self._roll.configure(xscrollcommand=self._hbar.set)

        cv = self._roll
        cv.bind("<Button-1>", self._on_press)
        cv.bind("<B1-Motion>", self._on_motion)
        cv.bind("<ButtonRelease-1>", self._on_release)
        cv.bind("<Double-Button-1>", self._on_double)
        cv.bind("<MouseWheel>", self._on_wheel)
        cv.bind("<KeyPress>", self._on_key)
        cv.bind("<KeyRelease>", self._on_key_release)
        cv.bind("<FocusOut>", lambda _e: self._end_chord())
        cv.bind("<Configure>", lambda _e: self._update_scrollregion())

        # Thông tin nốt đang chọn + chú thích + phím tắt
        self._info = ctk.CTkLabel(card, text="", font=font(13), text_color=C["text"],
                                  justify="left", anchor="w", wraplength=760, height=40)
        self._info.grid(row=2, column=0, sticky="ew", padx=22, pady=(6, 0))

        legend_row = ctk.CTkFrame(card, fg_color="transparent")
        legend_row.grid(row=3, column=0, sticky="ew", padx=(22, 18), pady=(2, 0))
        legend_row.grid_columnconfigure(0, weight=1)
        legend = ctk.CTkFrame(legend_row, fg_color="transparent")
        legend.grid(row=0, column=0, sticky="w")
        for color, text in ((C["accent"], t("editor_legend_ok")), (C["danger"], t("editor_legend_snapped")),
                            (FOLDED_COLOR, t("editor_legend_folded"))):
            ctk.CTkLabel(legend, text="", width=14, height=14, corner_radius=4, fg_color=color).pack(
                side="left", padx=(0, 6))
            ctk.CTkLabel(legend, text=text, font=font(12), text_color=C["muted"]).pack(side="left", padx=(0, 16))
        zoom = ctk.CTkFrame(legend_row, fg_color="transparent")
        zoom.grid(row=0, column=1, sticky="e")
        ghost(zoom, "" if has_icons else "−", lambda: self.zoom(1 / 1.25), "zoom_out", width=30, height=28).pack(
            side="left", padx=(0, 4))
        ghost(zoom, "" if has_icons else "+", lambda: self.zoom(1.25), "zoom_in", width=30, height=28).pack(
            side="left")

        self._hints = ctk.CTkLabel(card, text=t("editor_hints"), font=font(12), text_color=C["muted"],
                                   justify="left", anchor="w", wraplength=760)
        self._hints.grid(row=4, column=0, sticky="ew", padx=22, pady=(4, 10))

        def rewrap(ev):  # chữ xuống dòng theo bề ngang thật của khung
            width = max(ev.width - 48, 300)
            self._info.configure(wraplength=width)
            self._hints.configure(wraplength=width)
        card.bind("<Configure>", rewrap, add="+")

    # ------------------------------------------------------------ vòng đời

    def on_show(self):
        self.load_selected()
        self.refresh()
        self._roll.focus_set()

    def on_hide(self):
        self.stop_play()
        self._end_chord(advance=False)

    def load_selected(self) -> bool:
        """Mở bài đang chọn trong thư viện (hỏi lưu nếu bài đang sửa chưa lưu)."""
        song = self.app._selected
        if song is None:
            return False
        same = self.doc is not None and self.doc.path.resolve() == Path(song["path"]).resolve()
        if same and (self.doc.dirty or not self.doc.changed_on_disk()):
            return True  # đang sửa đúng bài này (file bị ghi đè mà có bản sửa chưa lưu → giữ bản sửa)
        if not same and not self.confirm_discard():
            return False
        try:
            self.app._editor_doc = SheetDoc(song["path"])
        except Exception as exc:
            messagebox.showerror(t("error"), t("read_failed", err=exc))
            return False
        self.selection = []
        self.cursor = 0.0
        self._roll.xview_moveto(0)
        first = self.doc.next_flagged(-1.0)
        if first is not None:  # mở bài → nhảy tới nốt lạc đầu tiên luôn
            self._select([first], play=False)
        return True

    def confirm_discard(self) -> bool:
        """Bài đang sửa có thay đổi chưa lưu → hỏi lưu. Trả False nếu người dùng huỷ."""
        doc = self.doc
        if doc is None or not doc.dirty:
            return True
        answer = messagebox.askyesnocancel(t("editor_unsaved_title"), t("editor_unsaved_ask", name=doc.title))
        if answer is None:
            return False
        if answer:
            return self.save()
        return True

    # -------------------------------------------------------------- vẽ

    def _x(self, seconds: float) -> float:
        return PAD_X + seconds * self.pxps

    def _time_at(self, x: float) -> float:
        return max((x - PAD_X) / self.pxps, 0.0)

    def _y(self, index: int) -> float:
        return RULER_H + (ROWS - 1 - index) * ROW_H  # phím cao ở trên

    def _index_at(self, y: float) -> int:
        row = int((y - RULER_H) // ROW_H)
        return ROWS - 1 - min(max(row, 0), ROWS - 1)

    def _total_width(self) -> float:
        duration = self.doc.duration if self.doc else 0.0
        return max(self._x(duration + 3.0), self._roll.winfo_width())

    def _update_scrollregion(self):
        self._roll.configure(scrollregion=(0, 0, self._total_width(), RULER_H + ROWS * ROW_H))

    def _note_fill(self, event: dict):
        flag = event.get("flag")
        if flag == FLAG_SNAPPED:
            return self._c(C["danger"])
        if flag == FLAG_FOLDED:
            return self._c(FOLDED_COLOR)
        return self._c(C["accent"])

    def _grid_step(self) -> float:
        for step in (0.5, 1, 2, 5, 10, 30):
            if step * self.pxps >= 55:
                return step
        return 60

    def refresh(self):
        """Vẽ lại toàn bộ + cập nhật nhãn/nút."""
        self._render()
        self._update_labels()

    def _render(self):
        cv, gut = self._roll, self._gutter
        bg = self._c(C["card"])
        cv.configure(bg=bg)
        gut.configure(bg=bg)
        cv.delete("all")
        gut.delete("all")
        self._items.clear()
        self._item_event.clear()
        self._update_scrollregion()
        width = self._total_width()
        height = RULER_H + ROWS * ROW_H

        # Hàng phím (ô Đô đậm hơn để dễ định vị) + nhãn ở cột trái
        for idx, key in enumerate(DEFAULT_KEY_LAYOUT):
            y = self._y(idx)
            base = C["key_do"] if idx in DO_INDEXES else (C["card2"] if idx % 2 else C["card"])
            cv.create_rectangle(0, y, width, y + ROW_H, fill=self._c(base), outline="")
            gut.create_rectangle(0, y, GUTTER_W, y + ROW_H, fill=self._c(base), outline="")
            gut.create_text(10, y + ROW_H / 2, text=key.upper(), anchor="w", fill=self._c(C["text"]),
                            font=("Segoe UI", 10, "bold"))
            gut.create_text(GUTTER_W - 8, y + ROW_H / 2, text=key_note_name(key), anchor="e",
                            fill=self._c(C["muted"]), font=("Segoe UI", 9))
        gut.create_line(GUTTER_W - 1, 0, GUTTER_W - 1, height, fill=self._c(C["border"]))

        # Thước thời gian + vạch lưới
        step = self._grid_step()
        n = 0
        grid_color, ruler_color = self._c(C["border"]), self._c(C["muted"])
        while True:
            sec = n * step
            x = self._x(sec)
            if x > width:
                break
            cv.create_line(x, RULER_H, x, height, fill=grid_color)
            cv.create_text(x + 3, RULER_H / 2, text=fmt_ruler(sec, step),
                           anchor="w", fill=ruler_color, font=("Segoe UI", 8))
            n += 1
        cv.create_line(0, RULER_H, width, RULER_H, fill=grid_color)

        # Nốt
        if self.doc is not None:
            sel = {id(e) for e in self.selection}
            outline_sel = self._c(C["text"])
            for e in self.doc.events:
                item = cv.create_rectangle(*self._note_box(e), fill=self._note_fill(e),
                                           outline=outline_sel if id(e) in sel else "",
                                           width=2 if id(e) in sel else 0, tags="note")
                self._items[id(e)] = item
                self._item_event[item] = e

        x = self._x(self.cursor)
        if self.add_mode:  # chế độ Thêm nốt: con trỏ đậm màu nhấn = chỗ nốt sắp gõ sẽ rơi vào
            cv.create_line(x, 0, x, height, fill=self._c(C["accent"]), width=2, tags="cursor")
        else:
            cv.create_line(x, 0, x, height, fill=self._c(C["text"]), dash=(4, 3), tags="cursor")
        self._render_playhead()

    def _note_box(self, e: dict) -> tuple[float, float, float, float]:
        x0 = self._x(e["time"])
        x1 = max(x0 + NOTE_MIN_W, self._x(e["time"] + e["duration"]))
        y = self._y(key_index(e["key"]))
        return x0, y + 3, x1, y + ROW_H - 3

    def _render_playhead(self):
        cv = self._roll
        cv.delete("playhead")
        if not self.playing or self._play_wall is None:
            return
        pos = self._play_offset + (time.perf_counter() - self._play_wall)
        x = self._x(pos)
        cv.create_line(x, 0, x, RULER_H + ROWS * ROW_H, fill=self._c(C["accent"]), width=2, tags="playhead")
        left = cv.canvasx(0)
        view = cv.winfo_width()
        if x > left + view * 0.85 or x < left:
            cv.xview_moveto(max(x - view * 0.15, 0) / self._total_width())

    def _restyle(self, events: list[dict]):
        """Cập nhật vị trí/màu riêng vài nốt (khi kéo) thay vì vẽ lại cả bài."""
        sel = {id(e) for e in self.selection}
        for e in events:
            item = self._items.get(id(e))
            if item is None:
                continue
            self._roll.coords(item, *self._note_box(e))
            self._roll.itemconfigure(item, fill=self._note_fill(e),
                                       outline=self._c(C["text"]) if id(e) in sel else "",
                                       width=2 if id(e) in sel else 0)

    def _move_cursor(self, seconds: float):
        self.cursor = max(seconds, 0.0)
        x = self._x(self.cursor)
        self._roll.coords("cursor", x, 0, x, RULER_H + ROWS * ROW_H)

    def _ensure_visible(self, seconds: float):
        cv = self._roll
        x = self._x(seconds)
        left, view = cv.canvasx(0), cv.winfo_width()
        if x < left + 30 or x > left + view - 60:
            cv.xview_moveto(max(x - view * 0.3, 0) / self._total_width())

    def _update_labels(self):
        doc = self.doc
        has_doc = doc is not None
        if not has_doc:
            self._song_label.configure(text=t("editor_no_song"))
            self._flag_label.configure(text="")
            self._info.configure(text=t("editor_no_song"))
        else:
            title = doc.title + ("  •  " + t("editor_unsaved") if doc.dirty else "")
            self._song_label.configure(text=f"{title}  ·  {t('notes_count', n=len(doc.events))}")
            snapped, folded = len(doc.flagged(FLAG_SNAPPED)), len(doc.flagged(FLAG_FOLDED))
            text = t("editor_flag_count", n=snapped) if snapped else t("editor_flag_none")
            if folded:
                text += "  ·  " + t("editor_folded_count", n=folded)
            self._flag_label.configure(text=text, text_color=C["danger"] if snapped else C["success"])
            self._info.configure(text=self._selection_text())

        def state(on: bool, btn, primary: bool = False):
            btn.configure(state="normal" if on else "disabled")
            if primary:
                btn.configure(fg_color=C["primary"] if on else C["card2"])
            self._paint_icon(btn, on)

        state(has_doc, self._add_btn)
        if self.add_mode:
            self._add_btn.configure(text=t("editor_add_mode_on"), fg_color=C["primary"],
                                    hover_color=C["primary_hover"], text_color=C["on_primary"],
                                    image=icon("add", 15, C["on_primary"]))
        else:
            self._add_btn.configure(text=t("editor_add_mode"), fg_color=C["card2"],
                                    hover_color=C["border"], text_color=C["text"])
        shown = bool(self._step_menu.winfo_manager())  # winfo_ismapped() sai khi trang đang ẩn
        if self.add_mode and not shown:
            self._step_menu.pack(side="left", padx=(0, 6), before=self._add_btn)
        elif not self.add_mode and shown:
            self._step_menu.pack_forget()
        self._hints.configure(text=t("editor_add_hints") if self.add_mode else t("editor_hints"))
        state(has_doc and doc.can_undo, self._undo_btn)
        state(has_doc and doc.can_redo, self._redo_btn)
        state(has_doc and doc.dirty, self._save_btn, primary=True)
        flagged = has_doc and bool(doc.flagged(None))
        state(flagged, self._prev_btn)
        state(flagged, self._next_btn)
        state(any(e.get("flag") for e in self.selection), self._accept_btn)
        state(bool(self.selection), self._delete_btn)
        state(has_doc and bool(doc.events) and not self.app._instrument.error, self._play_btn, primary=True)
        self._play_btn.configure(text=t("editor_stop") if self.playing else t("editor_play"))
        self._play_btn._sky_icon = "stop" if self.playing else "play"
        self._paint_icon(self._play_btn, self._play_btn.cget("state") == "normal")

    @staticmethod
    def _icon_btn(btn, name: str, primary: bool = False):
        """Ghi nhớ biểu tượng của nút để đổi màu theo trạng thái bật / tắt."""
        btn._sky_icon = name
        btn._sky_primary = primary
        return btn

    @staticmethod
    def _paint_icon(btn, on: bool):
        name = getattr(btn, "_sky_icon", None)
        if name is None:
            return
        color = (C["on_primary"] if btn._sky_primary else C["text"]) if on else C["muted"]
        btn.configure(image=icon(name, 15, color))

    def _selection_text(self) -> str:
        sel = self.selection
        if not sel:
            return t("editor_sel_none")
        if len(sel) > 1:
            return t("editor_sel_many", n=len(sel))
        e = sel[0]
        note = key_note_name(e["key"])
        text = t("editor_sel_one", k=e["key"].upper(), note=note, time=fmt_clock(e["time"]),
                 dur=f"{e['duration']:.2f}")
        if e.get("flag") == FLAG_SNAPPED:
            text += "\n" + t("editor_sel_snapped", orig=e.get("orig", "?"), note=note)
        elif e.get("flag") == FLAG_FOLDED:
            text += "\n" + t("editor_sel_folded", orig=e.get("orig", "?"), note=note)
        return text

    # ------------------------------------------------------------ chọn nốt

    def _select(self, events: list[dict], play: bool = True):
        self.selection = list(events)
        if events:
            first = min(events, key=lambda e: e["time"])
            self.cursor = first["time"]
            self._ensure_visible(first["time"])
            if play:
                self._sound(first["key"])
        self.refresh()

    def _sound(self, key: str):
        inst = self.app._instrument
        if self.playing:
            return
        if inst.ready:
            inst.play_key(key)
        elif not inst.error:
            threading.Thread(target=inst.prepare, daemon=True).start()

    def _hit(self, x: float, y: float) -> dict | None:
        for item in reversed(self._roll.find_overlapping(x - 1, y - 1, x + 1, y + 1)):
            event = self._item_event.get(item)
            if event is not None:
                return event
        return None

    # ------------------------------------------------------------ chuột

    def _on_press(self, ev):
        cv = self._roll
        cv.focus_set()
        if self.doc is None:
            return
        x, y = cv.canvasx(ev.x), cv.canvasy(ev.y)
        hit = self._hit(x, y)
        additive = bool(ev.state & (CTRL_MASK | SHIFT_MASK))
        if hit is not None:
            if additive:
                if any(e is hit for e in self.selection):
                    self.selection = [e for e in self.selection if e is not hit]
                else:
                    self.selection.append(hit)
            elif not any(e is hit for e in self.selection):
                self.selection = [hit]
            self.cursor = hit["time"]
            self._sound(hit["key"])
            originals = [(e, e["time"], key_index(e["key"])) for e in self.selection]
            self._drag = {"mode": "note", "x0": x, "y0": y, "originals": originals,
                          "steps": 0, "moved": False}
            self.refresh()
            return
        self._move_cursor(self._time_at(x))
        if y <= RULER_H:
            self._drag = None
            return
        if self.add_mode and not additive:
            # Chế độ Thêm nốt: nhấp ô trống = thêm nốt ở đó (kéo tiếp được để chỉnh vị trí)
            key = DEFAULT_KEY_LAYOUT[self._index_at(y)]
            event = self.doc.add(self._time_at(x), key, self.step)
            self.selection = [event]
            self.cursor = event["time"]
            self._sound(key)
            self._drag = {"mode": "note", "x0": x, "y0": y, "steps": 0, "moved": False, "fresh": True,
                          "originals": [(event, event["time"], key_index(key))]}
            self.refresh()
            return
        if not additive:
            self.selection = []
        self._drag = {"mode": "band", "x0": x, "y0": y, "base": list(self.selection)}
        self.refresh()

    def _on_motion(self, ev):
        drag = self._drag
        if drag is None or self.doc is None:
            return
        cv = self._roll
        x, y = cv.canvasx(ev.x), cv.canvasy(ev.y)
        if drag["mode"] == "note":
            if not drag["moved"] and abs(x - drag["x0"]) < 4 and abs(y - drag["y0"]) < 4:
                return  # rung tay khi nhấp, chưa tính là kéo
            if not drag["moved"]:
                if not drag.get("fresh"):  # nốt vừa thêm: add() đã checkpoint → hoàn tác 1 lần là mất nốt
                    self.doc.checkpoint()
                drag["moved"] = True
            dt = (x - drag["x0"]) / self.pxps
            steps = self._index_at(y) - self._index_at(drag["y0"])
            self.doc.apply_drag(drag["originals"], dt, steps)
            if steps != drag["steps"]:
                drag["steps"] = steps
                self._sound(drag["originals"][0][0]["key"])
            self._restyle([e for e, _t, _i in drag["originals"]])
        else:
            cv.delete("band")
            cv.create_rectangle(drag["x0"], drag["y0"], x, y, outline=self._c(C["accent"]),
                                dash=(3, 2), tags="band")
            drag["x1"], drag["y1"] = x, y

    def _on_release(self, _ev):
        drag, self._drag = self._drag, None
        if drag is None or self.doc is None:
            return
        if drag["mode"] == "note":
            if drag["moved"]:
                self.doc.finish_drag(drag["originals"])
            if drag.get("fresh"):  # vừa thêm bằng nhấp chuột → con trỏ sang bước kế, gõ tiếp được
                self._move_cursor(drag["originals"][0][0]["time"] + self.step)
            if drag["moved"] or drag.get("fresh"):
                self.refresh()
            return
        self._roll.delete("band")
        if "x1" in drag:
            box = (min(drag["x0"], drag["x1"]), min(drag["y0"], drag["y1"]),
                   max(drag["x0"], drag["x1"]), max(drag["y0"], drag["y1"]))
            picked = [self._item_event[i] for i in self._roll.find_overlapping(*box) if i in self._item_event]
            ids = {id(e) for e in drag["base"]}
            self.selection = drag["base"] + [e for e in picked if id(e) not in ids]
            self.refresh()

    def _on_double(self, ev):
        if self.doc is None:
            return
        x, y = self._roll.canvasx(ev.x), self._roll.canvasy(ev.y)
        if y <= RULER_H or self._hit(x, y) is not None:
            return
        key = DEFAULT_KEY_LAYOUT[self._index_at(y)]
        event = self.doc.add(self._time_at(x), key, self.step)
        self._select([event])

    def _on_wheel(self, ev):
        steps = -1 if ev.delta > 0 else 1
        if ev.state & CTRL_MASK:
            self.zoom(1.25 if steps < 0 else 1 / 1.25, anchor_x=ev.x)
        else:
            self._roll.xview_scroll(steps * 80, "units")
        return "break"

    def zoom(self, factor: float, anchor_x: float | None = None):
        cv = self._roll
        if anchor_x is None:
            anchor_x = cv.winfo_width() / 2
        anchor_time = self._time_at(cv.canvasx(anchor_x))
        self.app._editor_zoom = min(max(self.pxps * factor, ZOOM_MIN), ZOOM_MAX)
        self._render()
        cv.xview_moveto(max(self._x(anchor_time) - anchor_x, 0) / self._total_width())

    # ------------------------------------------------------------ bàn phím

    def _on_key(self, ev):
        doc = self.doc
        ctrl = bool(ev.state & CTRL_MASK)
        shift = bool(ev.state & SHIFT_MASK)
        sym = ev.keysym
        if ctrl:
            low = sym.lower()
            if low == "z":
                self.redo() if shift else self.undo()
            elif low == "y":
                self.redo()
            elif low == "s":
                self.save()
            elif low == "n":
                self.toggle_add_mode()
            elif low == "a" and doc is not None:
                self.selection = list(doc.events)
                self.refresh()
            return "break"
        if sym == "space":
            self.toggle_play()
            return "break"
        if sym == "Escape":
            if self.playing:
                self.stop_play()
            elif self.selection:
                self.selection = []
                self.refresh()
            elif self.add_mode:
                self.toggle_add_mode()
            return "break"
        if sym == "Insert":
            self.toggle_add_mode()
            return "break"
        if doc is None:
            return None
        if self.add_mode:
            handled = self._on_add_key(ev)
            if handled is not None:
                return handled
        if sym in ("Tab", "ISO_Left_Tab"):
            self.jump_flag(backward=shift)
            return "break"
        if sym == "Return":
            self.accept_selection()
            self.jump_flag(False)
            return "break"
        if sym in ("Delete", "BackSpace"):
            self.delete_selection()
            return "break"
        if sym in ("Up", "Down"):
            if doc.shift_key(self.selection, (1 if sym == "Up" else -1) * (7 if shift else 1)):
                self._sound(self.selection[0]["key"])
                self.refresh()
            return "break"
        if sym in ("Left", "Right"):
            if self.selection:
                step = FINE_NUDGE_SECONDS if shift else NUDGE_SECONDS
                doc.move(self.selection, step if sym == "Right" else -step)
                self.cursor = min(e["time"] for e in self.selection)
                self._ensure_visible(self.cursor)
                self.refresh()
            else:
                self._move_cursor(self.cursor + (1.0 if sym == "Right" else -1.0))
                self._ensure_visible(self.cursor)
            return "break"
        key = (ev.char or "").lower()
        if key in DEFAULT_KEY_LAYOUT:
            if self.selection:
                doc.set_key(self.selection, key)
                self.refresh()
            self._sound(key)
            return "break"
        return None

    # ------------------------------------------------------------ chế độ Thêm nốt

    def toggle_add_mode(self):
        if self.doc is None and not self.add_mode:
            return
        self._end_chord(advance=False)
        self.add_mode = not self.add_mode
        self.refresh()
        self._roll.focus_set()

    def _on_step(self, label: str):
        for s in STEP_CHOICES:
            if label == t("editor_step", s=f"{s:g}"):
                self.app._editor_step = s
        self._roll.focus_set()

    def _on_add_key(self, ev):
        """Phím trong chế độ Thêm nốt. Trả None nếu để xử lý như chế độ thường."""
        doc = self.doc
        sym = ev.keysym
        if sym in ("Left", "Right"):
            # Tiến / lùi 1 bước (chừa khoảng nghỉ); bỏ chọn để nốt gõ tiếp không bị nhầm là đang sửa
            self._end_chord(advance=False)
            self.selection = []
            self._move_cursor(self.cursor + (self.step if sym == "Right" else -self.step))
            self._ensure_visible(self.cursor)
            self.refresh()
            return "break"
        if sym == "BackSpace" and not self.selection:
            self._move_cursor(self.cursor - self.step)
            self._ensure_visible(self.cursor)
            return "break"
        key = (ev.char or "").lower()
        if key not in DEFAULT_KEY_LAYOUT:
            return None
        if ev.keycode in self._held:
            return "break"  # Windows tự lặp phím khi giữ → bỏ qua, không thêm nốt trùng
        if not self._held:  # phím đầu của lần bấm mới → hợp âm mới tại con trỏ
            self._chord = []
            self._chord_time = self.cursor
        self._held.add(ev.keycode)
        event = doc.add(self._chord_time, key, self.step)
        if not any(e is event for e in self._chord):
            self._chord.append(event)
        self.selection = list(self._chord)
        self._sound(key)
        self._ensure_visible(self._chord_time)
        self.refresh()
        return "break"

    def _on_key_release(self, ev):
        if ev.keycode in self._held:
            self._held.discard(ev.keycode)
            if not self._held:
                self._end_chord()

    def _end_chord(self, advance: bool = True):
        """Nhả hết phím: con trỏ tiến 1 bước sau hợp âm vừa gõ."""
        self._held.clear()
        if self._chord and advance:
            self._move_cursor(self._chord_time + self.step)
            self._ensure_visible(self.cursor)
        self._chord = []

    # ------------------------------------------------------------ thao tác

    def undo(self):
        if self.doc is not None and self.doc.undo():
            self.selection = []
            self._chord = []
            self.refresh()

    def redo(self):
        if self.doc is not None and self.doc.redo():
            self.selection = []
            self._chord = []
            self.refresh()

    def delete_selection(self):
        if self.doc is None or not self.selection:
            return
        start = min(e["time"] for e in self.selection)
        self.doc.delete(self.selection)
        self.selection = []
        self._chord = []
        self.cursor = start  # xoá nốt vừa gõ → con trỏ lùi về đúng chỗ đó để gõ lại
        self.refresh()

    def accept_selection(self):
        if self.doc is None:
            return
        self.doc.accept(self.selection)
        self.refresh()

    def jump_flag(self, backward: bool = False):
        doc = self.doc
        if doc is None:
            return
        anchor = self.selection[0]["time"] if len(self.selection) == 1 else self.cursor
        if not self.selection:
            anchor -= 1e-3  # chưa chọn gì: tính cả nốt nằm đúng ở con trỏ
        target = doc.next_flagged(anchor, backward) or doc.next_flagged(anchor, backward, kind=None)
        if target is not None:
            self._select([target])
        self._roll.focus_set()

    def save(self) -> bool:
        doc = self.doc
        if doc is None:
            return False
        try:
            doc.save()
        except OSError as exc:
            messagebox.showerror(t("error"), t("editor_save_failed", err=exc))
            return False
        self.app._load_library(select=str(doc.path))
        self.app.v_status.set(t("editor_saved", name=doc.title))
        self.refresh()
        return True

    # ------------------------------------------------------------ nghe thử

    def toggle_play(self):
        if self.playing:
            self.stop_play()
            return
        doc = self.doc
        if doc is None or self.app._instrument.error:
            return
        if self.app._playing:
            player.stop()  # đang phát ở thư viện → dừng trước rồi mới nghe ở đây
            self.after(200, self._start_play)
            return
        self._start_play()

    def _start_play(self):
        if self.app._playing or self.doc is None:
            return
        events = self.doc.events_from(self.cursor)
        if not events:
            return
        inst = self.app._instrument
        self._play_offset = self.cursor
        self._play_wall = None
        self._play_done = False
        player.reset_stop()

        def on_event(kind, data):
            if kind == "start":
                self._play_wall = data

        def run():
            try:
                if inst.ready or inst.prepare():
                    player.play_sheet(events, on_event=on_event, press=inst.play_key, release=lambda _k: None)
            except Exception:
                pass
            finally:
                self._play_done = True

        threading.Thread(target=run, daemon=True).start()
        self._update_labels()
        self._ensure_tick()

    def stop_play(self):
        if self.playing:
            player.stop()
            self.app._instrument.stop_all()

    def _ensure_tick(self):
        if self._tick_id is None:
            self._tick_id = self.after(TICK_MS, self._tick)

    def _tick(self):
        self._tick_id = None
        self._render_playhead()
        if self.playing:
            self._ensure_tick()
        else:
            self._roll.delete("playhead")
            self._update_labels()

    def destroy(self):
        self.stop_play()
        if self._tick_id is not None:
            try:
                self.after_cancel(self._tick_id)
            except Exception:
                pass
            self._tick_id = None
        super().destroy()


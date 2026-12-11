"""
practice_page.py
----------------
Trang "Tập chơi": người dùng tự bấm phím theo bài, lưới 15 phím sáng lên chỉ phím cần bấm.
Phía trên lưới là dòng nốt rơi dọc (note_lane.py): nốt rơi xuống vạch bấm, làn của nốt cần bấm sáng vàng.

  - Chờ phím : phím cần bấm sáng vàng, phím của bước kế tiếp sáng mờ; bài chờ tới khi bấm đúng.
  - Theo nhịp: phím sáng dần khi nốt tới gần, chấm Chuẩn / Tốt / Trượt theo độ lệch thời gian.

Không gửi phím nào vào game — chỉ phát âm thanh trong app (instrument.py).
Logic chấm điểm nằm trong practice.py; file này chỉ lo hiển thị.
"""

import math
import threading
import time

import customtkinter as ctk

import player
import practice
from i18n import t
from midi_converter import DEFAULT_KEY_LAYOUT
from key_grid import KeyGrid
from note_lane import NoteLane
from ui_common import C, Segmented, font, icon

TICK_MS = 16  # vòng gợi ý theo nhịp cần mượt (~60 lần/giây); hoạt ảnh phím do KeyGrid tự chạy
FEEDBACK_SECONDS = 0.7
MODES = ("wait", "tempo")
LANE_AHEAD_TEMPO = 3.0   # Theo nhịp: dòng nốt nhìn trước bao nhiêu giây thật
LANE_AHEAD_WAIT = 4.0    # Chờ phím / chưa tập: bao nhiêu giây của bài
LANE_EASE = 11.0         # Chờ phím: tốc độ dòng nốt trượt tới bước hiện tại (càng lớn càng nhanh)
# Cỡ phím tự theo chỗ trống của khung: phím to nhất có thể, dòng nốt chỉ giữ phần nhỏ còn lại
KEY_MIN, KEY_MAX = 56, 120
LANE_MIN = 120           # dòng nốt thấp nhất (px chưa nhân DPI, gồm hàng tên phím)
LANE_SHARE = 0.22        # … hoặc chừng này phần chiều cao khung nếu khung cao
SIDE_MIN = 150           # bề rộng tối thiểu của cột thống kê mỗi bên lưới phím


class PracticePage(ctk.CTkFrame):
    def __init__(self, master, app):
        super().__init__(master, fg_color="transparent")
        self.app = app
        self.session: practice.WaitSession | practice.TempoSession | None = None
        self._mode = app.v_practice_mode.get()
        self._feedback_until = 0.0
        self._tick_id = None
        self._events: list[dict] | None = None
        self._preview_path = None        # bài đang hiện sẵn trên dòng nốt khi chưa tập
        self._lane_view = 0.0            # giờ (của bài / lượt tập) đang nằm ở vạch bấm
        self._lane_sig = None            # Chờ phím: vẽ lại dòng nốt khi bước / phím đã bấm đổi
        self._last_tick = time.perf_counter()
        self._build()
        self.refresh_song()

    # ------------------------------------------------------------------ UI

    def _build(self):
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)

        head = self.app._page_header(self, t("practice_title"), "", "practice")
        head.grid(row=0, column=0, sticky="ew", pady=(0, 18))
        self._song_label = head.sub
        self.app._ghost_button(head.tools, t("practice_change_song"), lambda: self.app._show_page("library"),
                               "library", height=36).pack(side="left")

        card = self.app._card(self)
        card.grid(row=1, column=0, sticky="nsew")
        card.grid_columnconfigure(0, weight=1)
        card.grid_rowconfigure(2, weight=1)   # dòng nốt giãn theo chiều cao cửa sổ

        # Thanh điều khiển
        bar = ctk.CTkFrame(card, fg_color="transparent")
        bar.grid(row=0, column=0, sticky="ew", padx=22, pady=(20, 0))
        bar.grid_columnconfigure(2, weight=1)
        self._mode_labels = {"wait": t("mode_wait"), "tempo": t("mode_tempo")}
        self._mode_seg = Segmented(bar, values=list(self._mode_labels.values()), font=font(13, "bold"),
                                   height=36, command=self._on_mode)
        self._mode_seg.set(self._mode_labels[self._mode])
        self._mode_seg.grid(row=0, column=0, sticky="w")

        speed_box = ctk.CTkFrame(bar, fg_color="transparent")
        speed_box.grid(row=0, column=1, sticky="w", padx=(20, 0))
        self._speed_title = self.app._icon_label(speed_box, t("speed"), "speed")
        self._speed_title.pack(side="left", padx=(0, 10))
        self._speed_slider = ctk.CTkSlider(
            speed_box, from_=0.4, to=1.2, number_of_steps=16, width=150, height=16,
            variable=self.app.v_practice_speed, fg_color=C["border"],
            progress_color=C["accent"], button_color=C["accent"], button_hover_color=C["accent_hover"],
            command=lambda _v: self._update_speed_label(),
        )
        self._speed_slider.pack(side="left")
        self._speed_label = ctk.CTkLabel(speed_box, text="", font=font(12, "bold"), text_color=C["accent"], width=46)
        self._speed_label.pack(side="left", padx=(6, 0))
        self._update_speed_label()

        self._start_btn = self.app._primary_button(bar, t("practice_start"), self.start, "play", width=130)
        self._start_btn.grid(row=0, column=3, sticky="e")
        self._stop_btn = self.app._ghost_button(bar, t("stop"), self.stop, "stop", width=96, height=40)
        self._stop_btn.grid(row=0, column=4, sticky="e", padx=(8, 0))

        self._mode_hint = self.app._icon_label(card, "", "info", weight="normal", color=C["muted"])
        self._mode_hint.grid(row=1, column=0, sticky="w", padx=24, pady=(10, 0))
        # Nhạc cụ khi bấm phím (dùng chung biến với ô chọn ở Thư viện), cùng hàng với lời nhắc chế độ
        self.app._instrument_menu(card, width=150, bg="card2").grid(row=1, column=0, sticky="e", padx=22, pady=(10, 0))

        # Dòng nốt rơi dọc + lưới phím trên nền lõm (lời nhắn Chuẩn / Trượt hiện ở góc dòng nốt)
        stage = ctk.CTkFrame(card, fg_color=C["stage"], corner_radius=16, border_width=1,
                             border_color=C["border"])
        stage.grid(row=2, column=0, sticky="nsew", padx=22, pady=(12, 0))
        stage.grid_columnconfigure((0, 2), weight=1, uniform="side")
        stage.grid_rowconfigure(0, weight=1)
        self.lane = NoteLane(stage, height=90, bg=C["stage"])
        self.lane.grid(row=0, column=0, columnspan=3, sticky="nsew", padx=14, pady=(10, 0))
        self.grid_keys = KeyGrid(stage, size=56, on_press=self.on_key, label_size=18, bg=C["stage"])
        self.grid_keys.grid(row=1, column=1, pady=(0, 4))
        self._stage = stage
        self._fit_id = None
        stage.bind("<Configure>", self._schedule_fit, add="+")

        # Thống kê: 2 ô mỗi bên lưới phím (chỗ trống 2 bên) → dòng nốt có thêm chiều cao
        sides = []
        for col, padx in ((0, (14, 0)), (2, (0, 14))):
            side = ctk.CTkFrame(stage, fg_color="transparent")
            side.grid(row=1, column=col, sticky="ew", padx=padx)
            side.grid_columnconfigure(0, weight=1)
            sides.append(side)
        self._stat_values = {}
        self._stat_titles = {}
        stat_icons = {"progress": "list", "accuracy": "check", "combo": "combo", "extra": "flag"}
        for i, name in enumerate(("progress", "accuracy", "combo", "extra")):
            tile = ctk.CTkFrame(sides[i // 2], fg_color=C["card2"], corner_radius=12)
            tile.grid(row=i % 2, column=0, sticky="ew", pady=5)
            title = self.app._icon_label(tile, "", stat_icons[name], size=11, weight="normal", color=C["muted"])
            title.pack(pady=(7, 0))
            value = ctk.CTkLabel(tile, text="–", font=font(18, "bold"), text_color=C["text"], height=26)
            value.pack(pady=(0, 7))
            self._stat_titles[name] = title
            self._stat_values[name] = value

        self._progress = ctk.CTkProgressBar(card, height=8, corner_radius=4,
                                            progress_color=C["accent"], fg_color=C["card2"])
        self._progress.grid(row=5, column=0, sticky="ew", padx=26, pady=(12, 0))
        self._progress.set(0)

        ctk.CTkLabel(card, text=t("practice_keys_hint"), font=font(12), text_color=C["muted"]).grid(
            row=6, column=0, pady=(6, 10))

        self._apply_mode_texts()
        self._sync_buttons()
        self._render_stats()

    def _schedule_fit(self, _event=None):
        if self._fit_id is None:
            self._fit_id = self.after_idle(self._fit_keys)

    def _fit_keys(self):
        """Cỡ phím to nhất vừa khung: chừa LANE_MIN / LANE_SHARE cho dòng nốt và SIDE_MIN cho 2 cột thống kê."""
        self._fit_id = None
        sc = self._get_widget_scaling()
        w = self._stage.winfo_width() / sc
        h = self._stage.winfo_height() / sc
        if w < 100 or h < 100:
            return
        avail_h = h - 10 - 4 - 2                    # pady dòng nốt + lưới, viền khung
        key_h = avail_h - max(LANE_MIN, avail_h * LANE_SHARE)
        unit_w, unit_h = KeyGrid.grid_extent(1.0)
        size = min(key_h / unit_h, (w - 28 - 2 * SIDE_MIN) / unit_w)
        size = int(max(KEY_MIN, min(KEY_MAX, size)))
        self.grid_keys.set_size(size, round(size * 0.31))

    def _update_speed_label(self):
        self._speed_label.configure(text=f"{self.app.v_practice_speed.get():.2f}×")

    def _apply_mode_texts(self):
        tempo = self._mode == "tempo"
        gap = "  " if icon("info") else ""  # nhãn có biểu tượng bên trái → chừa khoảng cách
        self._mode_hint.configure(text=gap + t("mode_tempo_hint" if tempo else "mode_wait_hint"))
        state = "normal" if tempo else "disabled"
        self._speed_slider.configure(state=state,
                                     button_color=C["accent"] if tempo else C["muted"],
                                     progress_color=C["accent"] if tempo else C["border"])
        self._speed_title.configure(text_color=C["text"] if tempo else C["muted"])
        self._speed_label.configure(text_color=C["accent"] if tempo else C["muted"])
        self._stat_titles["progress"].configure(text=gap + t("stat_progress"))
        self._stat_titles["accuracy"].configure(text=gap + t("stat_accuracy"))
        self._stat_titles["combo"].configure(text=gap + t("stat_combo"))
        self._stat_titles["extra"].configure(text=gap + t("stat_judge" if tempo else "stat_wrong"))

    def _sync_buttons(self):
        has_song = self.app._selected is not None
        running = self.session is not None and not self.session.finished
        self._start_btn.configure(
            state="normal" if has_song else "disabled",
            fg_color=C["primary"] if has_song else C["card2"],
            text=t("practice_restart") if self.session is not None else t("practice_start"),
            image=icon("restart" if self.session is not None else "play", 15,
                       C["on_primary"] if has_song else C["muted"]),
        )
        self._stop_btn.configure(state="normal" if running else "disabled",
                                 image=icon("stop", 15, C["text"] if running else C["muted"]))

    # -------------------------------------------------------------- state

    def refresh_song(self):
        """Gọi khi mở trang: cập nhật bài đang chọn từ thư viện."""
        song = self.app._selected
        if song is None:
            self._song_label.configure(text=t("practice_no_song"))
        else:
            self._song_label.configure(
                text=f"{song['title']}  ·  {t('notes_count', n=song['notes'])}")
        if self.session is None:
            self._set_feedback(t("practice_free") if song else "", C["muted"], hold=True)
            self._show_preview()
        self._sync_buttons()

    def _show_preview(self):
        """Chưa tập: dòng nốt hiện sẵn đầu bài đang chọn (đứng yên)."""
        song = self.app._selected
        path = song["path"] if song else None
        if path != self._preview_path:
            self._preview_path = path
            notes = []
            if path is not None:
                try:
                    notes = [practice.TempoNote(e["time"], e["key"]) for e in player.load_sheet(path)]
                except Exception:
                    notes = []
            self.lane.set_notes(notes)
        self._lane_view = 0.0
        self._lane_sig = None
        self.lane.render(0.0, LANE_AHEAD_WAIT)

    def on_show(self):
        self.refresh_song()

    def on_hide(self):
        self.stop(silent=True)

    def _on_mode(self, label: str):
        mode = next(m for m, lb in self._mode_labels.items() if lb == label)
        if mode == self._mode:
            return
        self._mode = mode
        self._mode_seg.set(label)
        self.app.v_practice_mode.set(mode)
        self.stop(silent=True)
        self._apply_mode_texts()
        self._render_stats()

    def start(self):
        song = self.app._selected
        if song is None:
            return
        if self.app._playing:
            player.stop()  # đang phát/nghe thử ở thư viện → dừng để không chồng tiếng
        try:
            events = player.load_sheet(song["path"])
        except Exception as exc:
            self._set_feedback(t("read_failed", err=exc), C["danger"], hold=True)
            return
        if not self.app._instrument.ready and not self.app._instrument.error:
            threading.Thread(target=self.app._instrument.prepare, daemon=True).start()
        self._update_speed_label()
        if self._mode == "tempo":
            speed = max(float(self.app.v_practice_speed.get()), 0.1)
            self.session = practice.TempoSession.from_events(events, start=time.perf_counter(), speed=speed)
            self.lane.set_notes(self.session.notes)
            self._set_feedback(t("fb_get_ready"), C["muted"], hold=True)
        else:
            self.session = practice.WaitSession.from_events(events)
            self.lane.set_notes([n for step in self.session.marks for n in step])
            self._set_feedback("", C["muted"], hold=True)
        self._preview_path = None   # dòng nốt giữ nốt của lượt tập → dừng thì nạp lại bản xem trước
        self._lane_view = 0.0
        self._lane_sig = None
        self._last_tick = time.perf_counter()
        self.app.focus_set()
        self._sync_buttons()
        self._render_stats()
        self._ensure_tick()

    def stop(self, silent: bool = False):
        self.session = None
        self.grid_keys.clear()
        self._show_preview()
        self._progress.set(0)
        self._render_stats()
        self._sync_buttons()
        if not silent:
            self._set_feedback(t("status_stopped"), C["muted"], hold=True)

    @property
    def active(self) -> bool:
        return self.session is not None and not self.session.finished

    # -------------------------------------------------------------- input

    def on_key(self, key: str):
        """Phím được bấm (bàn phím hoặc chuột)."""
        if key not in DEFAULT_KEY_LAYOUT:
            return
        now = time.perf_counter()
        self.app.focus_set()
        self.app._instrument.play_key(key)
        session = self.session
        color = None  # None = màu sáng mặc định (chơi tự do)
        if session is not None and not session.finished:
            if isinstance(session, practice.WaitSession):
                result = session.press(key)
                if result == "wrong":
                    color = C["danger"]
                    self._set_feedback(t("fb_wrong"), C["danger"])
                elif result in ("hit", "step", "done"):
                    color = C["success"]
                    self._set_feedback(t("fb_hit"), C["success"])
            else:
                result = session.press(key, now)
                color = {"perfect": C["success"], "good": None, "wrong": C["danger"]}[result]
                text = {"perfect": t("fb_perfect"), "good": t("fb_good"), "wrong": t("fb_wrong")}[result]
                self._set_feedback(text, color or C["accent"])
        # Phím sáng ngay khi bấm và giữ sáng tới khi nhả (gui gọi release khi thả phím / chuột)
        self.grid_keys.press(key, color)
        self._render_stats()
        if self.session is not None and self.session.finished:
            self._finish()
        self._ensure_tick()

    # -------------------------------------------------------------- loop

    def _ensure_tick(self):
        if self._tick_id is None:
            self._tick_id = self.after(TICK_MS, self._tick)

    def _tick(self):
        self._tick_id = None
        now = time.perf_counter()
        session = self.session
        if isinstance(session, practice.TempoSession) and not session.finished:
            missed = session.update(now)
            for note in missed:
                self.grid_keys.flash(note.key, C["danger"], level=0.6)
            if missed:
                self._set_feedback(t("fb_miss"), C["danger"])
                self._render_stats()
            if session.finished:
                self._finish()
        if now > self._feedback_until and self._feedback_until > 0:
            self.lane.set_message("")
            self._feedback_until = 0.0
        self._render_keys(now)
        self._render_lane(now)
        if self.active or self._feedback_until:
            self._ensure_tick()

    def _render_lane(self, now: float):
        """Theo nhịp: dòng nốt chạy theo đồng hồ lượt tập. Chờ phím: trượt mượt tới bước hiện tại."""
        dt = min(max(now - self._last_tick, 0.0), 0.1)
        self._last_tick = now
        s = self.session
        if isinstance(s, practice.TempoSession):
            cur, nxt = [], []
            if not s.finished:   # xong bài: dòng nốt đứng yên ở chỗ vừa kết thúc
                self._lane_view = s.elapsed(now)
                cur, nxt = s.focus(now)
            self.lane.render(self._lane_view, LANE_AHEAD_TEMPO, cur, nxt)
        elif isinstance(s, practice.WaitSession) and s.steps:
            goal = s.steps[min(s.index, len(s.steps) - 1)].time
            moving = abs(goal - self._lane_view) > 0.002
            if moving:
                self._lane_view += (goal - self._lane_view) * (1 - math.exp(-dt * LANE_EASE))
            else:
                self._lane_view = goal
            sig = (s.index, len(s.pressed))
            if moving or sig != self._lane_sig:
                self._lane_sig = sig
                cur = s.marks[s.index] if not s.finished else []
                nxt = s.marks[s.index + 1] if s.index + 1 < len(s.marks) else []
                self.lane.render(self._lane_view, LANE_AHEAD_WAIT, cur, nxt)

    def _render_keys(self, now: float):
        """Đưa gợi ý phím cần bấm cho lưới; lưới tự vẽ (vòng thu nhỏ, nhịp thở) ở khung hình kế."""
        session = self.session
        if isinstance(session, practice.WaitSession) and not session.finished:
            guides = {key: 0.35 for key in session.next_keys()}
            guides.update({key: 1.0 for key in session.current_keys()})
            self.grid_keys.set_guides(guides, "wait")
        elif isinstance(session, practice.TempoSession) and not session.finished:
            self.grid_keys.set_guides(session.approach(now), "tempo")
        else:
            self.grid_keys.set_guides({})

    def _render_stats(self):
        s = self.session
        v = self._stat_values
        if s is None:
            for name in v:
                v[name].configure(text="–")
            return
        if isinstance(s, practice.WaitSession):
            v["progress"].configure(text=f"{s.done_notes}/{s.total_notes}")
            v["extra"].configure(text=str(s.wrong))
            self._progress.set(s.done_notes / s.total_notes if s.total_notes else 0)
        else:
            v["progress"].configure(text=f"{s.judged}/{s.total_notes}")
            v["extra"].configure(text=f"{s.perfect} · {s.good} · {s.miss}")
            self._progress.set(s.judged / s.total_notes if s.total_notes else 0)
        v["accuracy"].configure(text=f"{round(s.accuracy * 100)}%")
        v["combo"].configure(text=str(s.combo))

    def _finish(self):
        s = self.session
        self._render_stats()
        self._set_feedback(t("fb_done", acc=round(s.accuracy * 100), combo=s.best_combo), C["success"], hold=True)
        self._sync_buttons()

    def _set_feedback(self, text: str, color, hold: bool = False):
        self.lane.set_message(text, color)
        self._feedback_until = 0.0 if hold else time.perf_counter() + FEEDBACK_SECONDS
        if not hold:
            self._ensure_tick()

    def destroy(self):
        if self._fit_id is not None:
            try:
                self.after_cancel(self._fit_id)
            except Exception:
                pass
            self._fit_id = None
        if self._tick_id is not None:
            try:
                self.after_cancel(self._tick_id)
            except Exception:
                pass
            self._tick_id = None
        super().destroy()

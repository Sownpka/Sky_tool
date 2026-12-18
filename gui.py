"""
gui.py
------
Giao diện desktop (CustomTkinter) cho Sky Auto Player.

Năm trang:
  - Thư viện: danh sách bài trong sheets/, tìm kiếm, phát với lưới 15 phím sáng theo nốt
  - Tập chơi (practice_page.py): tự bấm phím theo bài, phím cần bấm sáng lên
  - Sửa nốt (editor_page.py): piano roll để sửa nốt lạc sau khi convert MIDI
  - Convert MIDI / bản nhạc (MusicXML, ảnh, PDF qua OMR — score_importer.py) / Everyone Piano .eop
    (eop_importer.py) → sheet
  - Import sheet Sky (.json / .txt ký hiệu A1..C5)
  - Tài khoản (account_page.py): đăng nhập Google (license_client.py, máy chủ trong server/). Chưa đăng nhập
    thì chỉ mở được trang Tài khoản (_login_required). Đã đăng nhập thì mọi tính năng mở (kể cả Convert, Sửa nốt);
    riêng bán sheet (đặt giá) chỉ creator đã xác minh, làm trên web (license_client.can_sell)

Tự cập nhật (updater.py + update_dialog.py): kiểm tra lúc mở app và vài giờ/lần → có bản mới thì hiện
hộp thoại + nút "Có bản mới" ở thanh bên.

Chạy: python gui.py   hoặc   python main.py gui
"""

import json
import os
import queue
import re
import shutil
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox

import customtkinter as ctk

import account_page
import app_config
import community_page
import bug_report_page
import donate_page
import market_page
import editor_page
import eop_importer
import i18n
import instrument
import license_client
import midi_converter
import omr_pack
import player
import playlists
import practice_page
import score_importer
import sky_importer
import sky_window
import sound_pack
import song_search
import trash
import update_dialog
import updater
from i18n import t
from midi_converter import DEFAULT_KEY_LAYOUT
from key_grid import KeyGrid
from song_list import SongList
import cover_cache
import intro
from ui_common import (C, AutoScrollFrame, Segmented, Tooltip, font, fmt_time, icon, reduce_resize_repaint,
                       switch)

try:
    import keyboard  # hotkey ESC toàn cục
except ImportError:  # pragma: no cover
    keyboard = None

try:
    from PIL import Image, ImageDraw
except ImportError:  # pragma: no cover
    Image = None


POLL_MS = 8  # nhận sự kiện phím từ luồng phát → sáng đèn gần như tức thì
PROGRESS_SECONDS = 0.05  # thanh tiến trình chỉ cần vẽ lại ~20 lần/giây
MUSIC_FILE_PATTERN = "*.mid *.midi *.eop *.musicxml *.mxl *.xml *.pdf *.png *.jpg *.jpeg *.bmp *.webp"
COUNTDOWN_CHOICES = ["0s", "3s", "5s", "10s"]
NEXT_SONG_GAP_MS = 1500  # «phát tiếp bài kế»: nghỉ giữa 2 bài
RESIZE_SETTLE_MS = 110  # kéo dãn cửa sổ: dừng tay chừng này thì mới dàn lại giao diện
OPEN_PAGES = ("account", "donate", "bugreport")  # mở được khi chưa đăng nhập (_login_required)
SPEED_MIN, SPEED_MAX, SPEED_STEP = 0.5, 1.5, 0.05  # thanh trượt tốc độ + phím tắt chậm/nhanh hơn
ROOT_CHOICES = [midi_converter.midi_to_note_name(n) for n in range(48, 72)]  # C3..B4


def safe_filename(name: str) -> str:
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", name).strip().rstrip(".")
    return name or "song"


# -----------------------------------------------------------------------------
# App
# -----------------------------------------------------------------------------

class SkyAutoPlayerApp(ctk.CTk):
    def __init__(self):
        self.settings = app_config.load_settings()
        i18n.set_language(app_config.load_language())
        ctk.set_appearance_mode(self.settings["appearance"])
        ctk.set_default_color_theme("blue")

        super().__init__(fg_color=C["bg"])
        self.title(f"{app_config.APP_NAME} {app_config.APP_VERSION}")
        self.geometry("1080x730")
        self.minsize(960, 690)
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self._set_window_icon()
        # Intro: cửa sổ chính ẩn trong lúc dựng giao diện (intro đứng ở khung đầu), dựng xong thì phát
        self.withdraw()
        self._intro = intro.Intro.create(self, enabled=bool(self.settings.get("show_intro", True)))

        app_config.SHEETS_DIR.mkdir(parents=True, exist_ok=True)

        self._queue: queue.Queue = queue.Queue()
        self._page = "library"

        # --- Trạng thái thư viện / phát (giữ nguyên khi đổi ngôn ngữ) ---
        self._songs: list[dict] = []
        self._selected: dict | None = None
        self._playing = False
        self._play_start: float | None = None
        self._play_duration = 0.0  # độ dài bài theo sheet (giây, chưa chia tốc độ)
        self._shown_total = ""
        self._last_progress = 0.0
        self._countdown_left: int | None = None

        self._search_text = ""
        # Yêu thích + playlist (lưu trên máy, playlists.py); mục đang xem: all / favorites / id playlist
        self._collections = playlists.Collections(app_config.PLAYLISTS_PATH)
        view = str(self.settings.get("library_view") or "all")
        self._library_view = view if view in ("all", "favorites") or self._collections.get(view) else "all"
        self.v_play_next = tk.BooleanVar(value=bool(self.settings.get("play_next", False)))
        self.v_play_next.trace_add("write", lambda *_a: None if self.v_play_next.get() else self._cancel_next())
        self._next_job = None  # after() của «phát tiếp bài kế» đang chờ
        self.v_delay = tk.StringVar(value=f"{self.settings['delay']}s")
        if self.v_delay.get() not in COUNTDOWN_CHOICES:
            self.v_delay.set("5s")
        self.v_speed = tk.DoubleVar(value=float(self.settings["speed"]))
        self.v_loop = tk.BooleanVar(value=bool(self.settings["loop"]))
        self.v_focus_guard = tk.BooleanVar(value=bool(self.settings.get("focus_guard", True)))
        self.v_status = tk.StringVar(value="")
        mode = self.settings.get("practice_mode")
        self.v_practice_mode = tk.StringVar(value=mode if mode in ("wait", "tempo") else "wait")
        self.v_practice_speed = tk.DoubleVar(value=float(self.settings.get("practice_speed", 0.8)))

        # --- Trạng thái form Convert ---
        self.v_midi = tk.StringVar()
        self.v_root = tk.StringVar(value=t("root_auto"))
        self.v_track = tk.StringVar(value=t("all_tracks"))
        self._track_options: list[tuple[str, int | None]] = []
        self.v_conv_speed = tk.DoubleVar(value=1.0)
        self.v_melody = tk.BooleanVar(value=False)
        self._accomp_mode = midi_converter.ACCOMP_SMART  # nốt đệm ngoài tầm: smart / fold / drop
        self.v_compress_gaps = tk.BooleanVar(value=True)  # rút ngắn khoảng ngân sau nốt dài
        self.v_conv_name = tk.StringVar()
        self._conv_result: tuple[str, str] | None = None  # (kind, text)
        self._conv_output: str | None = None
        self._converting = False

        # --- Trạng thái form Import ---
        self.v_sky = tk.StringVar()
        self.v_bpm = tk.StringVar(value="120")
        self.v_grid = tk.StringVar(value="4")
        self.v_imp_name = tk.StringVar()
        self._imp_result: tuple[str, str] | None = None
        self._imp_output: str | None = None
        self._importing = False

        # --- Trạng thái trang Sửa nốt (giữ khi dựng lại giao diện) ---
        self._editor_doc = None  # sheet_editor.SheetDoc đang sửa
        self._editor_zoom = 120.0  # pixel / giây
        self._editor_step = 0.25  # bước nhập (giây) của chế độ Thêm nốt = độ dài nốt mới
        self._conv_flagged = 0  # số nốt lạc của lần convert gần nhất → hiện nút "Sửa nốt lạc"
        self.v_score_bpm = tk.StringVar(value=f"{score_importer.DEFAULT_BPM:g}")
        # (file bản nhạc, công cụ OMR) → Score đã đọc / nhận dạng (khỏi OMR lại), xem _score_key
        self._score_cache: dict[tuple[str, str], list] = {}

        # --- Tài khoản (Cộng đồng / Sheet trả phí) ---
        self._license = license_client.get_client()
        self._license_refreshing = False
        self._gate_shown = False  # đang chặn ở trang Tài khoản vì chưa đăng nhập → đăng nhập xong về Thư viện

        # --- Tự cập nhật ---
        self._updater = updater.Updater()
        self._update_info: updater.UpdateInfo | None = None
        self._update_checking = False
        self._update_snoozed: str | None = None  # bản người dùng bấm "Để sau" (không hỏi lại tới lần mở app sau)
        self._update_dialog: update_dialog.UpdateDialog | None = None
        self._update_dialog_pending = False  # có bản mới lúc đang phát → mở hộp thoại khi phát xong

        self._hotkey_ok = self._register_hotkey()
        self._play_mode: str | None = None  # "game" | "preview" khi đang phát
        self._instrument = instrument.Instrument(str(self.settings.get("instrument") or ""))
        threading.Thread(target=self._instrument.prepare, daemon=True).start()  # chuẩn bị sẵn âm thanh
        # Nhạc cụ nghe thử: 1 biến dùng chung cho ô chọn ở Thư viện và Tập chơi (giá trị = tên hiển thị)
        self._instrument_labels = {name: t("inst_" + name) for name in instrument.available_instruments()}
        self._instrument_menus: list = []
        self._sounds_btn = None             # nút «Tải thêm nhạc cụ» ở khung phát (ẩn khi đã đủ tiếng)
        self._sounds_progress: int | None = None  # % đang tải gói tiếng, None = không tải
        self.v_instrument = tk.StringVar(value=self._instrument_labels[self._instrument.name])
        self._keys_down: dict[int, str] = {}  # keycode → phím lưới đang giữ (bỏ qua auto-repeat)
        self.bind_all("<KeyPress>", self._on_keypress, add="+")
        self.bind_all("<KeyRelease>", self._on_keyrelease, add="+")
        self.bind("<FocusOut>", lambda _e: self.after(60, self._check_focus_lost), add="+")

        self._build()
        self._load_library(select=self.settings.get("last_sheet") or None)
        self._note_version_change()
        if self._intro is not None:
            self._prepare_for_intro()
            self._intro.play(on_reveal=lambda: self.attributes("-alpha", 1.0))
        else:
            self._prepare_first_show()
            self.deiconify()
        self._start_loops()

    def _prepare_first_show(self):
        """Chỉnh màu thanh tiêu đề rồi báo CTk là cửa sổ đã có — BẮT BUỘC trước deiconify() đầu tiên, có intro hay không.
        Bình thường CTk làm việc này trong mainloop(): ẩn cửa sổ để đổi màu rồi hiện lại, nhưng đã gọi withdraw() trước
        đó (lúc dựng giao diện) thì nó KHÔNG hiện lại → app chạy ngầm, không thấy cửa sổ nào (máy tắt hiệu ứng hoạt
        hình của Windows hoặc tắt intro, bản 1.0.19–1.0.21)."""
        try:
            self._windows_set_titlebar_color(self._get_appearance_mode())
        except Exception:  # CTk đổi tên hàm nội bộ → chỉ mất thanh tiêu đề tối, cửa sổ vẫn hiện
            pass
        self._window_exists = True

    def _prepare_for_intro(self):
        """Làm hết việc nặng của lần hiện cửa sổ đầu tiên trong lúc intro còn đứng ở khung đầu, để lúc phát không khựng:
        - CustomTkinter chỉnh thanh tiêu đề rồi update() → vẽ lại mọi widget (~1 giây). Bình thường việc này nằm trong
          mainloop(), tức là ngay lúc intro bắt đầu chạy → gọi trước (_prepare_first_show).
        - Cửa sổ chính hiện sẵn nhưng trong suốt (Windows dựng + vẽ sẵn); tới lúc intro rời đi chỉ cần hiện rõ."""
        self._prepare_first_show()
        self.attributes("-alpha", 0.0)
        self.deiconify()
        self.update()

    def _start_loops(self):
        """Phím tắt + vòng lặp định kỳ — chạy cả khi có lẫn không có intro."""
        self.bind_all("<Control-f>", self._focus_search, add="+")
        self.bind_all("<Control-F>", self._focus_search, add="+")
        self.after(POLL_MS, self._poll)
        self.after(50, self._reduce_resize_repaint)
        self.after(800, self._license_tick)
        if self._updater.enabled:
            self.after(updater.FIRST_CHECK_MS, self._update_tick)

    # ------------------------------------------------------------------ setup

    def _set_window_icon(self):
        ico = app_config.resource_path("assets/icon.ico")
        if ico.exists():
            try:
                self.iconbitmap(str(ico))
                # CustomTkinter đặt lại icon mặc định sau ~200ms → đặt lại lần nữa
                self.after(300, lambda: self.iconbitmap(str(ico)))
            except tk.TclError:
                pass

    def _register_hotkey(self) -> bool:
        """
        Phím tắt toàn cục (dùng được cả khi đang ở trong game): ESC dừng, phát/dừng, chậm/nhanh hơn.
        Phím lấy từ settings (hotkey_play / hotkey_slower / hotkey_faster); phím nào sai cú pháp thì bỏ
        phím đó. Trả True nếu ít nhất ESC dùng được.
        """
        self._hotkeys: dict[str, str] = {}
        if keyboard is None:
            return False
        try:
            keyboard.add_hotkey("esc", self._on_hotkey_stop)
        except Exception:  # keyboard có thể lỗi quyền/hook trên vài máy
            return False
        for action in ("play", "slower", "faster"):
            combo = str(self.settings.get(f"hotkey_{action}") or "").strip().lower()
            if not combo:
                continue
            try:
                # Gọi từ thread của keyboard → chỉ đẩy vào queue, _poll xử lý trên luồng giao diện
                keyboard.add_hotkey(combo, lambda a=action: self._queue.put(("hotkey", a, None)))
                self._hotkeys[action] = combo
            except Exception:
                pass
        return True

    def _hotkey_label(self, action: str) -> str:
        combo = self._hotkeys.get(action, "")
        return "+".join(part.capitalize() if len(part) > 1 else part.upper() for part in combo.split("+")) or "—"

    def _on_hotkey_stop(self):
        # Gọi từ thread của thư viện keyboard → chỉ set cờ, UI cập nhật qua queue
        previews = [getattr(self, name, None) for name in ("_community", "_market")]
        if self._playing or any(page is not None and page.previewing for page in previews):
            player.stop()
        elif self._next_job is not None:
            self._queue.put(("cancel_next", None, None))  # huỷ bài kế trên luồng giao diện

    def _on_hotkey(self, action: str):
        if action == "play":
            if self._playing:
                player.stop()
            elif (self._page == "library" and not self._editor.playing
                    and not getattr(self._practice, "active", False)):
                self._play(from_hotkey=True)
        else:
            self._nudge_speed(-SPEED_STEP if action == "slower" else SPEED_STEP)

    def _nudge_speed(self, delta: float):
        """Phím tắt chậm/nhanh hơn: đổi thanh trượt, đang phát thì áp dụng ngay."""
        speed = round(min(max(self.v_speed.get() + delta, SPEED_MIN), SPEED_MAX), 2)
        self.v_speed.set(speed)
        self._on_speed_changed()
        if self._playing:
            self.v_status.set(t("status_speed", v=f"{speed:.2f}"))

    def _on_speed_changed(self):
        self._update_speed_label()
        if self._playing:
            player.set_speed(max(float(self.v_speed.get()), 0.1))

    def _instrument_menu(self, master, width: int = 170, bg: str = "card"):
        """Ô chọn nhạc cụ nghe thử. Chọn xong: nạp tiếng ở thread phụ, không đang phát thì gõ thử nốt Đô."""
        def chosen(label: str):
            if label in (t("pack_add"), t("pack_get")):
                self.v_instrument.set(self._instrument_labels[self._instrument.name])
                self._add_sound_pack() if label == t("pack_add") else self._download_sounds()
                return
            name = next((k for k, v in self._instrument_labels.items() if v == label), None)
            if name is not None:
                self._use_instrument(name)

        menu = ctk.CTkOptionMenu(
            master, values=self._instrument_values(), variable=self.v_instrument, command=chosen,
            width=width, height=28, corner_radius=8, font=font(12, "bold"), dropdown_font=font(12),
            fg_color=C[bg], button_color=C[bg], button_hover_color=C["border"], text_color=C["text"],
            dropdown_fg_color=C["card"], dropdown_text_color=C["text"], dropdown_hover_color=C["card2"],
            dynamic_resizing=False)
        self._instrument_menus = [m for m in self._instrument_menus if m.winfo_exists()] + [menu]
        return menu

    def _instrument_values(self) -> list:
        get = [t("pack_get")] if sound_pack.missing_instruments() else []
        return [*self._instrument_labels.values(), *get, t("pack_add")]

    def _use_instrument(self, name: str):
        inst = self._instrument

        def load():
            inst.set_instrument(name)
            if inst.prepare() and not self._playing:
                inst.play_key(instrument.DEFAULT_KEY_LAYOUT[0])
        threading.Thread(target=load, daemon=True).start()

    def _add_sound_pack(self):
        """Mục cuối của ô chọn nhạc cụ: cài gói tiếng .zip (sound_pack) rồi dùng luôn nhạc cụ đầu tiên trong gói."""
        path = filedialog.askopenfilename(parent=self, title=t("pack_pick"),
                                          filetypes=[(t("pack_files"), "*.zip")])
        if not path:
            return
        try:
            names = sound_pack.install_pack(path)
        except sound_pack.SoundPackError as exc:
            messagebox.showerror(t("error"), t("pack_err_" + exc.code))
            return
        self._sounds_installed(names)
        messagebox.showinfo(t("pack_files"), t("pack_done", n=len(names), names=", ".join(t("inst_" + n) for n in names)))

    def _sounds_installed(self, names: list):
        """Vừa cài gói tiếng: làm mới các ô chọn nhạc cụ, đang dùng tiếng tổng hợp (và không phát) thì đổi sang tiếng mới."""
        self._instrument.forget_samples()
        self._instrument_labels = {name: t("inst_" + name) for name in instrument.available_instruments()}
        for menu in self._instrument_menus:
            if menu.winfo_exists():
                menu.configure(values=self._instrument_values())
        current = self._instrument.name
        if current == "synth" and not self._playing:
            current = names[0]
        self.v_instrument.set(self._instrument_labels[current])
        if current != "synth":
            self._use_instrument(current)
        self._sync_sounds_btn()

    def _download_sounds(self):
        """«Tải thêm nhạc cụ»: lấy gói tiếng từ máy chủ ở thread phụ, % hiện ngay trên nút và ô chọn nhạc cụ."""
        if self._sounds_progress is not None:
            return
        self._show_sounds_progress(0)

        def run():
            last = [0]

            def progress(done, total):
                pct = int(done * 100 / total) if total else 100
                if pct != last[0]:
                    last[0] = pct
                    self._queue.put(("sounds_progress", pct, None))

            try:
                self._queue.put(("sounds_done", sound_pack.SoundPack().fetch(progress), None))
            except sound_pack.SoundPackError as exc:
                self._queue.put(("sounds_fail", "pack_err_" + exc.code, None))
            except updater.UpdateError as exc:
                self._queue.put(("sounds_fail", {
                    "network": "pack_err_network", "insecure_url": "pack_err_network", "no_pack": "pack_err_none",
                    "not_configured": "pack_err_none", "disk_full": "pack_err_write"}.get(exc.code, "pack_err_download"),
                    None))
            except Exception:  # không để luồng chết im lặng → nút kẹt ở «Đang tải»
                self._queue.put(("sounds_fail", "pack_err_write", None))

        threading.Thread(target=run, daemon=True).start()

    def _show_sounds_progress(self, pct: int):
        self._sounds_progress = pct
        self.v_instrument.set(t("pack_getting", pct=pct))
        self._sync_sounds_btn()

    def _sounds_finished(self, names: list | None, err_key: str | None):
        self._sounds_progress = None
        self.v_instrument.set(self._instrument_labels[self._instrument.name])
        if names:
            self._sounds_installed(names)
            if not self._playing:   # đang phát thì để yên dòng trạng thái phát
                self.v_status.set(t("pack_got", n=len(names)))
            return
        self._sync_sounds_btn()
        if self._playing:   # hộp thoại giành focus khỏi Sky → chỉ báo ở dòng trạng thái
            self.v_status.set(t(err_key))
        else:
            messagebox.showerror(t("error"), t(err_key))

    def _sync_sounds_btn(self):
        btn = self._sounds_btn
        if btn is None or not btn.winfo_exists():
            return
        missing = len(sound_pack.missing_instruments())
        if self._sounds_progress is not None:
            btn.configure(text=t("pack_getting", pct=self._sounds_progress), state="disabled")
        else:
            btn.configure(text=t("pack_get_btn", n=missing), state="normal")
        btn.grid() if missing or self._sounds_progress is not None else btn.grid_remove()

    def _note_version_change(self):
        """Lần đầu mở bản mới (sau khi tự cập nhật / cài đè) → báo ở dòng trạng thái thư viện."""
        last = str(self.settings.get("last_version") or "")
        if last == app_config.APP_VERSION:
            return
        # Đã có settings.json mà chưa có last_version = lên từ bản 1.0.0 (chưa ghi khoá này).
        # Cài mới lần đầu (chưa có settings.json) thì không báo.
        if last or app_config.SETTINGS_PATH.exists():
            self.v_status.set(t("updated_to", v=app_config.APP_VERSION))
        self.settings["last_version"] = app_config.APP_VERSION
        app_config.save_settings(self._collect_settings())

    def _focus_search(self, _event=None):
        """Ctrl+F: nhảy tới ô tìm bài (chỉ ở trang Thư viện, không chen vào lúc đang phát)."""
        if self._page != "library" or self._playing or not hasattr(self, "_search_entry"):
            return None
        self._search_entry.focus_set()
        self._search_entry.select_range(0, "end")
        return "break"

    def _clear_search(self, _event=None):
        """Esc trong ô tìm bài: xoá chữ đã gõ, trả focus về cửa sổ để dùng ↑/↓ chọn bài."""
        self._search_entry.delete(0, "end")
        self._on_search()
        self.focus_set()
        return "break"

    # ------------------------------------------------------------------ build

    def _build(self):
        """Dựng (hoặc dựng lại khi đổi ngôn ngữ) toàn bộ giao diện."""
        intro_win = self._intro.win if getattr(self, "_intro", None) is not None else None
        for child in self.winfo_children():
            if child is not intro_win:  # intro lúc mở app đang chạy: giữ lại
                child.destroy()

        # Toàn bộ giao diện nằm trong 1 khung "vỏ" kích thước cố định, chỉ đổi theo cửa sổ khi người dùng
        # ngừng kéo (_on_window_configure). Mỗi widget CustomTkinter là 1 canvas tự vẽ lại → dàn lại cả
        # trang ở MỖI bước kéo mất ~250 ms, cửa sổ giật khựng; giữ nguyên vỏ thì mỗi bước chỉ còn vài ms.
        self._shell = shell = ctk.CTkFrame(self, fg_color=C["bg"], corner_radius=0)
        shell.grid_propagate(False)
        shell.place(x=0, y=0)
        self._shell_size = None
        self._shell_want = None
        self._shell_job = None
        if self.winfo_width() > 1:  # dựng lại khi cửa sổ đã hiện → giữ cỡ hiện tại
            self._apply_shell_size((self.winfo_width(), self.winfo_height()))
        if not getattr(self, "_shell_bound", False):
            self.bind("<Configure>", self._on_window_configure, add="+")
            self._shell_bound = True

        shell.grid_columnconfigure(0, weight=0)
        shell.grid_columnconfigure(1, weight=0)
        shell.grid_columnconfigure(2, weight=1)
        shell.grid_rowconfigure(0, weight=1)

        self._build_sidebar()
        # Đường kẻ mảnh tách thanh bên với nội dung
        ctk.CTkFrame(shell, width=1, corner_radius=0, fg_color=C["border"]).grid(row=0, column=1, sticky="ns")

        self._pages_host = ctk.CTkFrame(shell, fg_color="transparent")
        self._pages_host.grid(row=0, column=2, sticky="nsew", padx=24, pady=(20, 20))
        self._pages_host.grid_columnconfigure(0, weight=1)
        self._pages_host.grid_rowconfigure(0, weight=1)

        self._community = community_page.CommunityPage(self._pages_host, self)
        self._market = market_page.MarketPage(self._pages_host, self)
        self._practice = practice_page.PracticePage(self._pages_host, self)
        self._editor = editor_page.EditorPage(self._pages_host, self)
        # Trang Tài khoản có thể dài (thông tin chuyển khoản, xin cấp lại) → đặt trong khung cuộn
        account_scroll = AutoScrollFrame(self._pages_host)
        account_scroll.grid_columnconfigure(0, weight=1)
        self._account = account_page.AccountPage(account_scroll, self)
        self._account.grid(row=0, column=0, sticky="nsew")
        self._pages = {
            "library": self._build_library_page(self._pages_host),
            "community": self._community,
            "market": self._market,
            "practice": self._practice,
            "editor": self._editor,
            "convert": self._build_convert_page(self._pages_host),
            "import": self._build_import_page(self._pages_host),
            "account": account_scroll,
            "donate": donate_page.DonatePage(self._pages_host, self),
            "bugreport": bug_report_page.BugReportPage(self._pages_host, self),
        }
        self._show_page(self._page)

    def _reduce_resize_repaint(self, tries: int = 20):
        """Bỏ cờ «vẽ lại cả cửa sổ khi đổi cỡ» của Windows (ui_common.reduce_resize_repaint) — cần cửa sổ
        đã hiện nên thử lại vài lần."""
        if not reduce_resize_repaint(self) and tries > 0:
            self.after(100, lambda: self._reduce_resize_repaint(tries - 1))

    def _on_window_configure(self, ev):
        """Cửa sổ đổi cỡ: chờ người dùng ngừng kéo RESIZE_SETTLE_MS rồi mới dàn lại giao diện 1 lần."""
        if ev.widget is not self or not hasattr(self, "_shell"):
            return
        size = (ev.width, ev.height)
        if size == self._shell_size:
            return
        self._shell_want = size
        if self._shell_job is not None:
            self.after_cancel(self._shell_job)
            self._shell_job = None
        if self._shell_size is None or min(self._shell_size) < 50:
            self._apply_shell_size()  # lần đầu hiện cửa sổ: dàn ngay, không chờ
        else:
            self._shell_job = self.after(RESIZE_SETTLE_MS, self._apply_shell_size)

    def _apply_shell_size(self, size=None):
        self._shell_job = None
        size = size or self._shell_want
        if not size or size == self._shell_size or not self._shell.winfo_exists():
            return
        self._shell_size = size
        # configure() của CTkFrame nhận cỡ chưa nhân hệ số DPI
        self._shell.configure(width=self._shell._reverse_widget_scaling(max(size[0], 1)),
                              height=self._shell._reverse_widget_scaling(max(size[1], 1)))

    def _build_sidebar(self):
        bar = ctk.CTkFrame(self._shell, width=236, corner_radius=0, fg_color=C["sidebar"])
        bar.grid(row=0, column=0, sticky="nsw")
        bar.grid_propagate(False)
        bar.grid_columnconfigure(0, weight=1)

        brand = ctk.CTkFrame(bar, fg_color="transparent")
        brand.grid(row=0, column=0, sticky="ew", padx=20, pady=(20, 18))
        logo = self._load_logo()
        if logo is not None:
            ctk.CTkLabel(brand, text="", image=logo).grid(row=0, column=0, rowspan=2, padx=(0, 12))
        else:
            ctk.CTkLabel(brand, text="♪", font=font(30, "bold"), text_color=C["accent"]).grid(
                row=0, column=0, rowspan=2, padx=(0, 12))
        ctk.CTkLabel(brand, text="Sky Auto Player", font=font(16, "bold"), height=22,
                     text_color=C["text"]).grid(row=0, column=1, sticky="sw")
        ctk.CTkLabel(brand, text=t("app_tagline"), font=font(12), height=18,
                     text_color=C["muted"]).grid(row=1, column=1, sticky="nw")

        ctk.CTkLabel(bar, text=t("nav_section").upper(), font=font(11, "bold"), height=18,
                     text_color=C["muted"]).grid(row=1, column=0, sticky="w", padx=26, pady=(0, 6))

        self._nav_items: dict[str, dict] = {}
        self._nav_specs = [(page, t("nav_" + page)) for page in
                           ("library", "community", "market", "practice", "editor", "convert", "import", "account",
                            "donate")]
        for i, (page, label) in enumerate(self._nav_specs):
            item = ctk.CTkFrame(bar, fg_color="transparent")
            item.grid(row=2 + i, column=0, sticky="ew", padx=12, pady=1)  # 9 mục vừa cửa sổ nhỏ nhất 960×690
            item.grid_columnconfigure(0, weight=1)
            btn = ctk.CTkButton(
                item, text=label, image=icon(page, 18, C["muted"]), compound="left", anchor="w",
                height=38, corner_radius=10, border_spacing=10, font=font(14), fg_color="transparent",
                text_color=C["text"], hover_color=C["card2"], cursor="hand2",
                command=lambda p=page: self._show_page(p),
            )
            btn.grid(row=0, column=0, sticky="ew")
            # Vạch nhấn bên trái mục đang mở
            mark = ctk.CTkFrame(item, width=4, height=20, corner_radius=2, fg_color=C["accent"],
                                bg_color=C["accent_soft"])
            self._nav_items[page] = {"item": item, "btn": btn, "mark": mark}
        self._refresh_nav()

        bar.grid_rowconfigure(20, weight=1)
        self._update_badge_host = ctk.CTkFrame(bar, fg_color="transparent", height=0)
        self._update_badge_host.grid(row=20, column=0, sticky="sew", padx=14, pady=(0, 8))
        self._update_badge_host.grid_columnconfigure(0, weight=1)
        self._render_update_badge()

        # Cài đặt nhanh: giao diện tối (ngôn ngữ cố định theo lúc cài — không có nút đổi)
        box = ctk.CTkFrame(bar, fg_color=C["card"], corner_radius=12, border_width=1, border_color=C["border"])
        box.grid(row=21, column=0, sticky="ew", padx=14, pady=(0, 12))
        box.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(box, text="  " + t("dark_mode"), image=icon("moon", 15, C["muted"]), compound="left",
                     font=font(12), text_color=C["text"], anchor="w").grid(
            row=0, column=0, sticky="w", padx=(12, 6), pady=10)
        self._dark_switch = switch(box, command=self._on_appearance)
        if ctk.get_appearance_mode().lower() == "dark":
            self._dark_switch.select()
        self._dark_switch.grid(row=0, column=1, sticky="e", padx=(0, 6), pady=10)
        ctk.CTkLabel(box, text="  " + t("intro_on_start"), image=icon("star", 15, C["muted"]),
                     compound="left", font=font(12), text_color=C["text"], anchor="w").grid(
            row=1, column=0, sticky="w", padx=(12, 6), pady=(0, 10))
        self._intro_switch = switch(box, command=self._on_intro_switch)
        if self.settings.get("show_intro", True):
            self._intro_switch.select()
        self._intro_switch.grid(row=1, column=1, sticky="e", padx=(0, 6), pady=(0, 10))

        bottom = ctk.CTkFrame(bar, fg_color="transparent")
        bottom.grid(row=22, column=0, sticky="ew", padx=22, pady=(0, 16))
        bottom.grid_columnconfigure(0, weight=1)
        # Nhà phát triển: «Phát triển bởi» + logo Fernxel (bản chữ sáng cho nền tối, chữ đậm cho nền sáng)
        # (số phiên bản cùng dòng để thanh bên vẫn vừa ở cỡ cửa sổ nhỏ nhất 960×690)
        ctk.CTkLabel(bottom, text=t("developed_by"), font=font(11), height=16,
                     text_color=C["muted"]).grid(row=0, column=0, sticky="w")
        ctk.CTkLabel(bottom, text=f"v{app_config.APP_VERSION}", font=font(11), height=16,
                     text_color=C["muted"]).grid(row=0, column=1, sticky="e")
        studio = self._load_studio_logo()
        ctk.CTkLabel(bottom, text="" if studio else app_config.DEVELOPER, image=studio, font=font(13, "bold"),
                     text_color=C["text"], height=37 if studio else 22).grid(row=1, column=0, sticky="w")
        # Báo lỗi + GitHub: 2 dòng chữ cạnh logo (không thêm mục thứ 10 vào thanh bên — đã vừa khít cửa sổ nhỏ nhất)
        links = ctk.CTkFrame(bottom, fg_color="transparent")
        links.grid(row=1, column=1, sticky="e")
        specs = [(t("nav_bugreport"), lambda _e: self._show_page("bugreport"))]
        if app_config.REPO_URL:
            specs.append(("GitHub ↗", lambda _e: self._open_url(app_config.REPO_URL)))
        for i, (text, action) in enumerate(specs):
            link = ctk.CTkLabel(links, text=text, font=font(11, "bold"), height=18, text_color=C["accent"],
                                cursor="hand2")
            link.grid(row=i, column=0, sticky="e")
            link.bind("<Button-1>", action)

    def _load_studio_logo(self):
        """Logo Fernxel (assets/fernxel-*.png, nền trong suốt) → CTkImage đổi theo giao diện sáng/tối."""
        paths = [app_config.resource_path(f"assets/fernxel-{mode}.png") for mode in ("light", "dark")]
        if Image is None or not all(p.exists() for p in paths):
            return None
        try:
            # CTkImage đòi 2 ảnh cùng cỡ → đưa cả hai về 2× cỡ hiển thị (nét trên màn hình HiDPI)
            size = (80, 37)
            light, dark = (Image.open(p).convert("RGBA").resize((size[0] * 2, size[1] * 2), Image.LANCZOS)
                           for p in paths)
            return ctk.CTkImage(light_image=light, dark_image=dark, size=size)
        except (OSError, ValueError):
            return None

    def _load_logo(self):
        png = app_config.resource_path("assets/icon.png")
        if Image is None or not png.exists():
            return None
        try:
            # Logo là ảnh vuông kín nền → thu nhỏ trước (vẽ ở 2× cho màn hình HiDPI) rồi bo góc
            side = 96
            img = Image.open(png).convert("RGBA").resize((side, side), Image.LANCZOS)
            mask = Image.new("L", (side, side), 0)
            ImageDraw.Draw(mask).rounded_rectangle((0, 0, side - 1, side - 1), radius=side // 4, fill=255)
            img.putalpha(mask)
            return ctk.CTkImage(light_image=img, dark_image=img, size=(44, 44))
        except OSError:
            return None

    def _login_required(self) -> bool:
        """Chưa đăng nhập → chỉ được ở trang Tài khoản / Ủng hộ (bản không cấu hình máy chủ thì không khoá)."""
        return self._license.configured and not self._license.logged_in

    def _show_page(self, page: str):
        if self._login_required():
            if page not in OPEN_PAGES:
                page = "account"
            self._gate_shown = True
        shown = getattr(self, "_page_shown", None)
        if shown != page and shown in ("practice", "editor", "community", "market"):
            self._pages[shown].on_hide()  # rời trang tập chơi / sửa nốt / cộng đồng → dừng phiên tập, nghe thử
        self._page = page
        self._page_shown = page
        if page in ("practice", "editor", "community", "market", "donate", "bugreport"):
            self._pages[page].on_show()
        for name, frame in self._pages.items():
            if name == page:
                frame.grid(row=0, column=0, sticky="nsew")
            else:
                frame.grid_forget()
        for name, entry in self._nav_items.items():
            active = name == page
            entry["active"] = active
            entry["btn"].configure(
                fg_color=C["accent_soft"] if active else "transparent",
                hover_color=C["accent_soft"] if active else C["card2"],
                text_color=C["accent"] if active else C["text"],
                image=icon(name, 18, C["accent"] if active else C["muted"]),
                font=font(14, "bold" if active else "normal"),
            )
            if active:
                entry["mark"].place(x=0, rely=0.5, anchor="w")
            else:
                entry["mark"].place_forget()

    def _refresh_nav(self):
        """Chưa đăng nhập: thanh bên chỉ còn mục Tài khoản."""
        gated = self._login_required()
        for page, entry in getattr(self, "_nav_items", {}).items():
            if not entry["item"].winfo_exists():
                continue
            if gated and page not in OPEN_PAGES:
                entry["item"].grid_remove()
            else:
                entry["item"].grid()

    # ------------------------------------------------------ tài khoản / license

    def _license_tick(self):
        """Kiểm tra phiên đăng nhập với máy chủ lúc mở app và mỗi 30 phút (luồng phụ, không chặn giao diện)."""
        self.after(license_client.REFRESH_SECONDS * 1000, self._license_tick)
        if self._license_refreshing or not self._license.logged_in:
            self._on_license_changed()
            return
        self._license_refreshing = True

        def run():
            try:
                self._license.refresh()
            except license_client.LicenseError:
                pass  # mất mạng: giữ phiếu cũ tới khi hết hạn
            self._queue.put(("license", None, None))

        threading.Thread(target=run, daemon=True).start()

    def _on_license_changed(self):
        """Gọi sau mỗi lần trạng thái tài khoản có thể đã đổi: khoá / mở app theo đăng nhập, dựng lại trang Tài khoản
        nếu đang mở (dòng trạng thái creator)."""
        self._refresh_nav()
        if self._login_required():
            if self._playing:
                player.stop()  # đăng xuất / phiên hết hạn giữa chừng → thôi bấm phím vào game
            self._gate_shown = True
            if self._page not in OPEN_PAGES:
                self._show_page("account")
        elif self._gate_shown:
            self._gate_shown = False
            self._show_page("library")  # vừa đăng nhập xong → vào app
        if self._page == "account" and not self._account._busy:
            self._account.render()

    # --------------------------------------------------------------- cập nhật app

    def _update_tick(self):
        """Hỏi máy chủ có bản mới không (luồng phụ): lúc mở app và mỗi vài giờ."""
        self.after(updater.CHECK_SECONDS * 1000, self._update_tick)
        if self._update_checking:
            return
        self._update_checking = True

        def run():
            try:
                info = self._updater.check()
            except updater.UpdateError:
                info = False  # mất mạng / lỗi: giữ nguyên trạng thái cũ
            self._queue.put(("update", info, None))

        threading.Thread(target=run, daemon=True).start()

    def _on_update_checked(self, info):
        self._update_checking = False
        if info is False:
            return
        self._update_info = info or None  # None: không còn bản mới (đã gỡ phát hành)
        self._render_update_badge()
        if info and (info.required or self._update_snoozed != info.version):
            if self._playing:
                # Đang phát / đếm ngược: hộp thoại sẽ giành focus khỏi Sky → phím gửi sai cửa sổ.
                # Chỉ hiện nút ở thanh bên, phát xong mới mở hộp thoại (_handle_play_end).
                self._update_dialog_pending = True
            else:
                self.open_update_dialog()

    def _render_update_badge(self):
        host = getattr(self, "_update_badge_host", None)
        if host is None or not host.winfo_exists():
            return
        for child in host.winfo_children():
            child.destroy()
        info = self._update_info
        if not info:
            return
        ctk.CTkButton(host, text=t("update_badge", v=info.version), image=icon("update", 15, C["accent"]),
                      compound="left", anchor="w", height=36, corner_radius=10, font=font(12, "bold"),
                      fg_color=C["accent_soft"], hover_color=C["card2"], text_color=C["accent"], cursor="hand2",
                      command=self.open_update_dialog).grid(row=0, column=0, sticky="ew")

    def open_update_dialog(self):
        if not self._update_info or not self.winfo_exists():
            return
        if self._playing:  # bấm nút "Có bản mới" lúc đang phát → để phát xong
            self._update_dialog_pending = True
            return
        dlg = self._update_dialog
        if dlg is not None and dlg.winfo_exists():
            dlg.lift()
            dlg.focus_force()
            return
        self._update_dialog = update_dialog.UpdateDialog(self, self._updater, self._update_info)

    def snooze_update(self, version: str):
        self._update_snoozed = version

    def prepare_for_update(self) -> bool:
        """Trước khi tải bản cập nhật: dừng phát nhạc, hỏi lưu bài đang sửa. False = người dùng huỷ."""
        if self._playing:
            player.stop()
        return self._editor.confirm_discard()

    def quit_for_update(self):
        """Trình cài đặt đã chạy → đóng app (không hỏi lại: đã hỏi lưu bài trước khi tải)."""
        self._shutdown()

    def request_quit(self) -> bool:
        """Đóng app như bấm X. False = người dùng huỷ (để lưu bài đang sửa) → app vẫn chạy."""
        if not self._editor.confirm_discard():
            return False
        self._shutdown()
        return True

    def open_url(self, url: str):
        self._open_url(url)

    def _card(self, master, **kw):
        return ctk.CTkFrame(master, corner_radius=16, fg_color=C["card"],
                            border_width=1, border_color=C["border"], **kw)

    def _page_header(self, master, title: str, desc: str | None = None, icon_name: str | None = None):
        """Tiêu đề trang: ô biểu tượng + tên trang + dòng phụ. Trả về frame có thêm thuộc tính
        .title_label, .sub (dòng phụ, đổi chữ được) và .tools (chỗ đặt nút bên phải)."""
        head = ctk.CTkFrame(master, fg_color="transparent")
        head.grid_columnconfigure(1, weight=1)
        img = icon(icon_name, 22, C["accent"]) if icon_name else None
        if img is not None:
            ctk.CTkLabel(head, text="", image=img, width=46, height=46, corner_radius=12,
                         fg_color=C["accent_soft"]).grid(row=0, column=0, rowspan=2, sticky="w", padx=(0, 14))
        head.title_label = ctk.CTkLabel(head, text=title, font=font(22, "bold"), text_color=C["text"],
                                        anchor="w", height=28)
        head.title_label.grid(row=0, column=1, sticky="sw")
        head.sub = ctk.CTkLabel(head, text=desc or "", font=font(13), text_color=C["muted"], anchor="w",
                                justify="left", wraplength=640, height=20)
        head.sub.grid(row=1, column=1, sticky="nw")
        head.tools = ctk.CTkFrame(head, fg_color="transparent", width=1, height=1)  # rỗng thì không chiếm chỗ
        head.tools.grid(row=0, column=2, rowspan=2, sticky="e", padx=(12, 0))
        return head

    def _primary_button(self, master, text, command, icon_name: str | None = None, **kw):
        return ctk.CTkButton(
            master, text=text, command=command, height=kw.pop("height", 40), corner_radius=10,
            image=icon(icon_name, 15, C["on_primary"]) if icon_name else None, compound="left",
            font=kw.pop("font", font(14, "bold")), fg_color=C["primary"], hover_color=C["primary_hover"],
            text_color=C["on_primary"], text_color_disabled=C["muted"], cursor="hand2", **kw,
        )

    def _ghost_button(self, master, text, command, icon_name: str | None = None, icon_color=None, **kw):
        return ctk.CTkButton(
            master, text=text, command=command, height=kw.pop("height", 34), corner_radius=10,
            image=icon(icon_name, 15, icon_color or C["text"]) if icon_name else None, compound="left",
            font=kw.pop("font", font(13)), fg_color=kw.pop("fg_color", C["card2"]),
            hover_color=kw.pop("hover_color", C["border"]), text_color=C["text"],
            text_color_disabled=C["muted"], cursor="hand2", **kw,
        )

    def _outline_button(self, master, text, command, color, icon_name: str | None = None, **kw):
        """Nút viền màu (Nghe thử / Dừng)."""
        return ctk.CTkButton(
            master, text=text, command=command, height=kw.pop("height", 46), corner_radius=10,
            image=icon(icon_name, 15, color) if icon_name else None, compound="left",
            font=font(13, "bold"), fg_color="transparent", border_width=2, border_color=color,
            text_color=color, hover_color=C["card2"], text_color_disabled=C["muted"], cursor="hand2", **kw,
        )

    def _section(self, master, row: int, text: str, icon_name: str, first: bool = False):
        """Tiêu đề nhóm trong form (chữ in hoa nhỏ màu nhấn), có đường kẻ phía trên nếu không phải nhóm đầu."""
        if not first:
            ctk.CTkFrame(master, height=1, corner_radius=0, fg_color=C["border"]).grid(
                row=row, column=0, columnspan=2, sticky="new", padx=22, pady=(16, 0))
        img = icon(icon_name, 14, C["accent"])
        ctk.CTkLabel(master, text=("  " if img else "") + text.upper(), image=img, compound="left",
                     font=font(11, "bold"), text_color=C["accent"], height=20).grid(
            row=row, column=0, columnspan=2, sticky="w", padx=22, pady=(20 if first else 32, 0))

    def _icon_label(self, master, text: str, icon_name: str, size: int = 12, weight: str = "bold",
                    color=None, icon_color=None):
        img = icon(icon_name, size + 2, icon_color or C["muted"])
        return ctk.CTkLabel(master, text=("  " if img else "") + text, image=img, compound="left",
                            font=font(size, weight), text_color=color or C["text"])

    def _file_row(self, master, row, label, var, browse_cmd):
        ctk.CTkLabel(master, text=label, font=font(13, "bold"), text_color=C["text"]).grid(
            row=row, column=0, sticky="w", padx=(22, 14), pady=(12, 2))
        box = ctk.CTkFrame(master, fg_color="transparent")
        box.grid(row=row, column=1, sticky="ew", padx=(0, 22), pady=(12, 2))
        box.grid_columnconfigure(0, weight=1)
        ctk.CTkEntry(box, textvariable=var, height=36, corner_radius=10, font=font(13),
                     fg_color=C["card2"], border_color=C["border"], text_color=C["text"]).grid(
            row=0, column=0, sticky="ew", padx=(0, 8))
        self._ghost_button(box, t("browse"), browse_cmd, "folder", width=104, height=36).grid(row=0, column=1)

    def _field_label(self, master, row, label):
        ctk.CTkLabel(master, text=label, font=font(13, "bold"), text_color=C["text"]).grid(
            row=row, column=0, sticky="w", padx=(22, 14), pady=(12, 2))

    def _hint(self, master, row, text):
        ctk.CTkLabel(master, text=text, font=font(12), text_color=C["muted"],
                     wraplength=560, justify="left").grid(
            row=row, column=1, sticky="w", padx=(0, 22), pady=(2, 0))

    # ------------------------------------------------------------- library UI

    def _build_library_page(self, host):
        page = ctk.CTkFrame(host, fg_color="transparent")
        page.grid_columnconfigure(0, weight=2, uniform="lib")  # khung phát rộng hơn danh sách
        page.grid_columnconfigure(1, weight=3, uniform="lib")
        page.grid_rowconfigure(1, weight=1)

        # Header
        head = self._page_header(page, t("library_title"), "", "library")
        head.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 14))
        self._count_label = head.sub
        tools = head.tools
        self._primary_button(tools, t("add_sheet"), self._add_sheet_file, "add", height=36,
                             font=font(13, "bold")).pack(side="left", padx=4)
        self._ghost_button(tools, t("open_folder"), self._open_sheets_folder, "folder", height=36).pack(
            side="left", padx=4)
        self._ghost_button(tools, "" if icon("refresh") else "⟳", lambda: self._load_library(), "refresh",
                           width=36, height=36).pack(side="left", padx=(4, 0))

        # Danh sách bài
        list_card = self._card(page)
        list_card.grid(row=1, column=0, sticky="nsew", padx=(0, 16))
        list_card.grid_columnconfigure(0, weight=1)
        list_card.grid_rowconfigure(2, weight=1)

        # Mục đang xem: Tất cả / Yêu thích / từng playlist / + Tạo playlist; nút ⋯ = đổi tên, xoá playlist
        views = ctk.CTkFrame(list_card, fg_color="transparent")
        views.grid(row=0, column=0, sticky="ew", padx=14, pady=(14, 0))
        views.grid_columnconfigure(0, weight=1)
        self._view_menu = ctk.CTkOptionMenu(
            views, values=[""], height=32, corner_radius=10, font=font(13, "bold"), dropdown_font=font(13),
            fg_color=C["card2"], button_color=C["card2"], button_hover_color=C["border"], text_color=C["text"],
            dropdown_fg_color=C["card"], dropdown_text_color=C["text"], dropdown_hover_color=C["card2"],
            command=self._on_view_menu, dynamic_resizing=False)
        self._view_menu.grid(row=0, column=0, sticky="ew")
        self._view_more = self._ghost_button(views, "" if icon("more") else "⋯", self._playlist_menu, "more",
                                             width=32, height=32)
        self._view_more.grid(row=0, column=1, padx=(6, 0))
        self._refresh_view_menu()

        # Ô tìm kiếm: khung bo góc chứa biểu tượng kính lúp + ô nhập không viền
        search = ctk.CTkFrame(list_card, fg_color=C["card2"], corner_radius=10, border_width=1,
                              border_color=C["border"])
        search.grid(row=1, column=0, sticky="ew", padx=14, pady=(10, 10))
        search.grid_columnconfigure(1, weight=1)
        search_img = icon("search", 15, C["muted"])
        ctk.CTkLabel(search, text="" if search_img else "⌕", image=search_img, width=18,
                     text_color=C["muted"]).grid(row=0, column=0, padx=(12, 0))
        self._search_entry = ctk.CTkEntry(
            search, placeholder_text=t("search_placeholder"), height=34, corner_radius=8, border_width=0,
            font=font(13), fg_color=C["card2"], text_color=C["text"], placeholder_text_color=C["muted"],
        )
        self._search_entry.grid(row=0, column=1, sticky="ew", padx=(4, 6), pady=2)
        if self._search_text:
            self._search_entry.insert(0, self._search_text)
        self._search_entry.bind("<KeyRelease>", self._on_search)
        self._search_entry.bind("<Escape>", self._clear_search)

        self._song_list = SongList(list_card, on_select=self._select_song,
                                   covers=cover_cache.get_cache(self._license))
        self._song_list.grid(row=2, column=0, sticky="nsew", padx=(8, 4), pady=(0, 10))

        # Khung phát
        self._build_player_card(page).grid(row=1, column=1, sticky="nsew")
        return page

    def _build_player_card(self, page):
        """
        Khung phát, từ trên xuống theo mức hay dùng:
          bài đang chọn (+ ♡) → thanh công cụ (Tập chơi · Sửa nốt ······ Playlist · Chia sẻ · Xoá)
          → lưới phím → tiến độ → Phát / Nghe thử / Dừng → trạng thái → Tuỳ chọn phát → lời nhắc.
        Toàn bộ nằm trong khung cuộn: cửa sổ thấp / hẹp thì cuộn xuống được, không bị cắt mất nút.
        """
        card = self._card(page)
        card.grid_columnconfigure(0, weight=1)
        card.grid_rowconfigure(0, weight=1)
        body = AutoScrollFrame(card, fg_color=C["card"])
        body.grid(row=0, column=0, sticky="nsew", padx=6, pady=8)
        body.grid_columnconfigure(0, weight=1)
        has_icons = icon("delete") is not None
        pad = 14

        # --- Bài đang chọn: ô "bìa" + tên + thông tin, ♡ Yêu thích bên phải
        top = ctk.CTkFrame(body, fg_color="transparent")
        top.grid(row=0, column=0, sticky="ew", padx=pad, pady=(8, 0))
        top.grid_columnconfigure(1, weight=1)
        art = icon("note", 24, C["accent"])
        ctk.CTkLabel(top, text="" if art else "♪", image=art, width=48, height=48, corner_radius=14,
                     fg_color=C["accent_soft"], font=font(24, "bold"), text_color=C["accent"]).grid(
            row=0, column=0, rowspan=2, sticky="w", padx=(0, 12))
        self._np_title = ctk.CTkLabel(top, text=t("no_song_selected"), font=font(17, "bold"),
                                      text_color=C["text"], wraplength=200, justify="left", anchor="w")
        self._np_title.grid(row=0, column=1, sticky="sw")
        self._np_meta = ctk.CTkLabel(top, text="", font=font(12), text_color=C["muted"], anchor="w", height=20)
        self._np_meta.grid(row=1, column=1, sticky="nw")
        self._fav_btn = self._ghost_button(top, "" if has_icons else t("fav_add"), self._toggle_favorite,
                                           "heart", width=38, height=38, fg_color="transparent",
                                           hover_color=C["card2"])
        self._fav_btn.grid(row=0, column=2, rowspan=2, sticky="e", padx=(8, 0))
        self._fav_tip = Tooltip(self._fav_btn, "")

        # --- Thanh công cụ: chuyển trang bên trái, thao tác với bài bên phải
        tools = ctk.CTkFrame(body, fg_color="transparent")
        tools.grid(row=1, column=0, sticky="ew", padx=pad, pady=(12, 0))
        tools.grid_columnconfigure(2, weight=1)
        self._practice_btn = self._ghost_button(tools, t("practice_open"), lambda: self._show_page("practice"),
                                                "practice", width=100)
        self._practice_btn.grid(row=0, column=0, sticky="w")
        self._edit_btn = self._ghost_button(tools, t("editor_open"), lambda: self._show_page("editor"),
                                            "editor", width=92)
        self._edit_btn.grid(row=0, column=1, sticky="w", padx=(6, 0))
        self._pl_btn = self._ghost_button(tools, "" if has_icons else t("playlist_add"), self._playlist_add_menu,
                                          "playlist", width=36)
        self._pl_btn.grid(row=0, column=3, sticky="e")
        self._pl_tip = Tooltip(self._pl_btn, t("playlist_add"))
        self._share_btn = self._ghost_button(tools, "" if has_icons else t("com_share"), self._share_selected,
                                             "upload", width=36)
        self._share_btn.grid(row=0, column=4, sticky="e", padx=(6, 0))
        Tooltip(self._share_btn, t("com_share"))
        self._delete_btn = self._ghost_button(tools, "" if has_icons else "🗑", self._delete_selected,
                                              "delete", icon_color=C["danger"], width=36,
                                              hover_color=C["danger_soft"])
        self._delete_btn.configure(text_color=C["danger"])
        self._delete_btn.grid(row=0, column=5, sticky="e", padx=(6, 0))
        Tooltip(self._delete_btn, t("delete_title"))
        # Khung hẹp: Tập chơi / Sửa nốt chỉ còn biểu tượng (chú thích khi rê chuột thay cho chữ)
        compact_tips = (Tooltip(self._practice_btn, ""), Tooltip(self._edit_btn, ""))

        # --- Lưới phím đặt trên nền lõm như "sân khấu"
        stage = ctk.CTkFrame(body, fg_color=C["stage"], corner_radius=14, border_width=1,
                             border_color=C["border"])
        stage.grid(row=2, column=0, sticky="ew", padx=pad, pady=(12, 0))
        stage.grid_columnconfigure(0, weight=1)
        self._key_grid = KeyGrid(stage, size=52, on_press=self._manual_note, hint=t("grid_hint"),
                                 bg=C["stage"])
        self._key_grid.grid(row=0, column=0, pady=(4, 8))

        # --- Tiến độ
        prog = ctk.CTkFrame(body, fg_color="transparent")
        prog.grid(row=3, column=0, sticky="ew", padx=pad + 2, pady=(12, 0))
        prog.grid_columnconfigure(1, weight=1)
        self._time_now = ctk.CTkLabel(prog, text="0:00", font=font(12), text_color=C["muted"], width=40, height=20)
        self._time_now.grid(row=0, column=0)
        self._progress = ctk.CTkProgressBar(prog, height=8, corner_radius=4,
                                            progress_color=C["accent"], fg_color=C["card2"])
        self._progress.grid(row=0, column=1, sticky="ew", padx=8)
        self._progress.set(0)
        self._time_total = ctk.CTkLabel(prog, text="0:00", font=font(12), text_color=C["muted"], width=40,
                                        height=20)
        self._time_total.grid(row=0, column=2)

        # --- Nút phát / nghe thử / dừng ngay dưới thanh tiến độ
        btns = ctk.CTkFrame(body, fg_color="transparent")
        btns.grid(row=4, column=0, sticky="ew", padx=pad, pady=(12, 0))
        btns.grid_columnconfigure(0, weight=5, uniform="btn")
        btns.grid_columnconfigure(1, weight=4, uniform="btn")
        btns.grid_columnconfigure(2, weight=3, uniform="btn")
        self._play_btn = self._primary_button(btns, t("play"), self._play, "play", height=44,
                                              font=font(13, "bold"))
        self._play_btn.grid(row=0, column=0, sticky="ew", padx=(0, 5))
        self._preview_btn = self._outline_button(btns, t("preview"), lambda: self._play(preview=True),
                                                 C["accent"], "preview", height=44)
        self._preview_btn.grid(row=0, column=1, sticky="ew", padx=5)
        self._stop_btn = self._outline_button(btns, t("stop"), self._stop, C["danger"], "stop", height=44)
        self._stop_btn.grid(row=0, column=2, sticky="ew", padx=(5, 0))

        # --- Trạng thái (đếm ngược, đang phát…); lúc rảnh chỗ đó hiện phím tắt (cùng chiều cao → không
        # xô lệch bố cục khi trạng thái hiện / mất)
        self._status_label = ctk.CTkLabel(body, textvariable=self.v_status, font=font(14, "bold"),
                                          text_color=C["accent"], wraplength=300, height=32)
        idle_text = (t("hotkey_short", play=self._hotkey_label("play"), slower=self._hotkey_label("slower"),
                       faster=self._hotkey_label("faster"))
                     if self._hotkey_ok else t("hotkey_unavailable"))
        self._idle_label = ctk.CTkLabel(body, text=idle_text, font=font(12), text_color=C["muted"],
                                        wraplength=300, height=32)
        old = getattr(self, "_status_trace", None)
        if old:
            self.v_status.trace_remove("write", old)
        self._status_trace = self.v_status.trace_add("write", lambda *_a: self._sync_status_line())
        self._sync_status_line()

        # --- Tuỳ chọn phát: mỗi dòng = tên bên trái, điều khiển bên phải
        opts = ctk.CTkFrame(body, fg_color=C["card2"], corner_radius=12)
        opts.grid(row=6, column=0, sticky="ew", padx=pad, pady=(4, 0))
        opts.grid_columnconfigure(1, weight=1)
        ctk.CTkLabel(opts, text=t("play_options").upper(), font=font(11, "bold"), text_color=C["accent"],
                     height=18).grid(row=0, column=0, columnspan=2, sticky="w", padx=14, pady=(10, 2))

        def label(row, key, icon_name, span=1):
            # span=2: tên dài (dòng công tắc / nhạc cụ) trải qua cả cột điều khiển, điều khiển đặt đè bên phải
            # → cột tên chỉ rộng bằng «Tốc độ» / «Đếm ngược», thanh trượt tốc độ không bị ép ngắn
            self._icon_label(opts, t(key), icon_name).grid(row=row, column=0, columnspan=span, sticky="w",
                                                           padx=(14, 10), pady=5)

        label(1, "speed", "speed")
        speed_box = ctk.CTkFrame(opts, fg_color="transparent")
        speed_box.grid(row=1, column=1, sticky="ew", padx=(0, 12), pady=5)
        speed_box.grid_columnconfigure(0, weight=1)
        ctk.CTkSlider(
            speed_box, from_=SPEED_MIN, to=SPEED_MAX, number_of_steps=round((SPEED_MAX - SPEED_MIN) / SPEED_STEP),
            variable=self.v_speed, height=16, width=80,
            progress_color=C["accent"], button_color=C["accent"], button_hover_color=C["accent_hover"],
            fg_color=C["border"], command=lambda _v: self._on_speed_changed(),
        ).grid(row=0, column=0, sticky="ew")
        self._speed_label = ctk.CTkLabel(speed_box, text="", font=font(12, "bold"), text_color=C["accent"],
                                         width=46, anchor="e")
        self._speed_label.grid(row=0, column=1, sticky="e", padx=(6, 0))
        self._update_speed_label()

        label(2, "countdown", "timer")
        Segmented(opts, values=COUNTDOWN_CHOICES, variable=self.v_delay, height=28,
                  fg_color=C["card"], unselected_color=C["card"]).grid(
            row=2, column=1, sticky="e", padx=(0, 12), pady=5)

        # Công tắc: lặp lại / phát tiếp bài kế (danh sách đang xem) / chỉ gửi phím khi Sky đang được chọn
        # (đổi giữa lúc phát thì áp dụng từ lần phát sau)
        for row, (key, icon_name, var) in enumerate((
                ("loop", "loop", self.v_loop),
                ("play_next", "playlist", self.v_play_next),
                ("focus_guard", "lock", self.v_focus_guard)), start=3):
            label(row, key, icon_name, span=2)
            switch(opts, variable=var, width=40).grid(row=row, column=1, sticky="e", padx=(0, 8), pady=5)

        # Nhạc cụ khi «Nghe thử» (và chơi bằng lưới phím / bàn phím)
        label(6, "instrument", "note", span=2)
        self._instrument_menu(opts, width=140).grid(row=6, column=1, sticky="e", padx=(0, 12), pady=(5, 12))
        # Bản cài chỉ có tiếng tổng hợp → mời tải gói tiếng ngay dưới ô nhạc cụ, đủ tiếng rồi thì ẩn
        self._sounds_btn = self._ghost_button(opts, t("pack_get"), self._download_sounds, "import", height=32,
                                              fg_color=C["card"])
        self._sounds_btn.grid(row=7, column=0, columnspan=2, sticky="ew", padx=12, pady=(0, 12))
        self._sync_sounds_btn()

        # --- Lời nhắc cách phát vào game (phím tắt đã hiện ở dòng trạng thái)
        tip = ctk.CTkLabel(body, text=t("player_tip"), font=font(12), text_color=C["muted"],
                           wraplength=300, justify="left", anchor="w")
        tip.grid(row=7, column=0, sticky="ew", padx=pad + 2, pady=(12, 10))

        state = {"w": None}

        def fit(ev):
            # Chỉ cấu hình lại khi bề rộng thật sự đổi (sự kiện <Configure> đến cả khi chỉ đổi chiều cao)
            width = round(card._reverse_widget_scaling(ev.width))
            if width == state["w"]:
                return
            state["w"] = width
            inner = width - 12 - 2 * pad - 16  # lề khung cuộn + lề 2 bên + chỗ thanh cuộn
            compact = has_icons and inner < 340
            if compact != state.get("compact"):
                state["compact"] = compact
                self._practice_btn.configure(text="" if compact else t("practice_open"),
                                             width=36 if compact else 100)
                self._edit_btn.configure(text="" if compact else t("editor_open"), width=36 if compact else 92)
                compact_tips[0].text = t("practice_open") if compact else ""
                compact_tips[1].text = t("editor_open") if compact else ""
            self._np_title.configure(wraplength=max(inner - 48 - 12 - 46, 120))
            self._status_label.configure(wraplength=max(inner, 200))
            self._idle_label.configure(wraplength=max(inner, 200))
            tip.configure(wraplength=max(inner - 4, 200))
        card.bind("<Configure>", fit, add="+")

        self._refresh_now_playing()
        self._sync_play_buttons()
        return card

    def _sync_status_line(self):
        """Dòng dưới nút phát: có trạng thái thì hiện trạng thái, không thì hiện phím tắt (cùng 1 chỗ)."""
        if not self._status_label.winfo_exists():
            return
        show, hide = ((self._status_label, self._idle_label) if self.v_status.get()
                      else (self._idle_label, self._status_label))
        hide.grid_remove()
        show.grid(row=5, column=0, sticky="ew", padx=14, pady=(6, 0))

    def _update_speed_label(self):
        self._speed_label.configure(text=f"{self.v_speed.get():.2f}×")
        if self._selected is not None and not self._playing:
            self._time_total.configure(text=fmt_time(self._selected["duration"] / max(self.v_speed.get(), 0.01)))

    # ---------------------------------------------------------- library logic

    def _load_library(self, select: str | None = None):
        keep = select or (self._selected["path"] if self._selected else None)
        songs = []
        for path in sorted(app_config.SHEETS_DIR.glob("*.json"), key=lambda p: p.stem.casefold()):
            try:
                info = player.sheet_info(path)
            except (OSError, ValueError, KeyError, TypeError):
                continue
            if info["notes"]:
                songs.append(info)
        self._songs = songs

        self._selected = None
        if keep:
            match = next((s for s in songs if Path(s["path"]) == Path(keep)), None)
            if match:
                self._selected = match
        self._apply_filter()
        self._highlight_selected()
        self._refresh_now_playing()
        self._sync_play_buttons()

    def _row_meta(self, info: dict) -> str:
        meta = f"{t('notes_count', n=info['notes'])}  ·  {fmt_time(info['duration'])}"
        if info.get("community_id") is not None:
            meta += "  ·  " + t("from_community")
        return ("♥  " + meta) if self._collections.is_favorite(info["path"]) else meta

    @staticmethod
    def _cover_ref(info: dict) -> str:
        """Ảnh bìa: bài tải từ cộng đồng → ảnh của sheet đó, bài khác → máy chủ tìm theo tên bài."""
        if info.get("community_id") is not None:
            return cover_cache.community_ref(info["community_id"])
        return cover_cache.title_ref(info["title"])

    def _on_search(self, _event=None):
        self._search_text = self._search_entry.get()
        self._apply_filter()

    def _visible_songs(self) -> list[dict]:
        """Các bài khớp ô tìm kiếm, bài khớp nhất lên đầu (xem song_search)."""
        songs = self._collections.view_order(self._library_view, self._songs)
        return song_search.filter_rank(
            self._search_text, songs,
            lambda s: (s["title"], Path(s["source"]).stem if s.get("source") else ""))

    def _apply_filter(self):
        if not hasattr(self, "_song_list"):
            return
        items = [{"path": info["path"], "title": info["title"], "meta": self._row_meta(info),
                  "cover": self._cover_ref(info)} for info in self._visible_songs()]
        self._song_list.set_items(items)
        if not self._songs:
            empty = t("library_empty")
        elif self._library_view == "all" or self._search_text.strip():
            empty = t("no_match")
        else:
            empty = t("fav_empty") if self._library_view == "favorites" else t("playlist_empty")
        self._song_list.set_empty_text(empty)
        if self._library_view == "all":
            self._count_label.configure(text=t("songs_count", n=len(self._songs)))
        else:
            in_view = len(self._collections.view_order(self._library_view, self._songs))
            self._count_label.configure(text=t("songs_in_view", n=in_view, total=len(self._songs)))

    def _select_song(self, path: str):
        if self._playing:
            return
        self._selected = next((s for s in self._songs if s["path"] == path), None)
        self.focus_set()
        self._highlight_selected()
        self._refresh_now_playing()
        self._sync_play_buttons()

    def _highlight_selected(self):
        if hasattr(self, "_song_list"):
            self._song_list.set_selected(self._selected["path"] if self._selected else None)

    def _refresh_now_playing(self):
        if not hasattr(self, "_np_title"):
            return
        s = self._selected
        if s is None:
            self._np_title.configure(text=t("no_song_selected"))
            self._np_meta.configure(text="")
            self._time_total.configure(text="0:00")
        else:
            self._np_title.configure(text=s["title"])
            parts = [t("notes_count", n=s["notes"]), fmt_time(s["duration"])]
            if s.get("root_note"):
                parts.append(t("root_label", root=s["root_note"]))
            if s.get("flagged"):
                parts.append(t("flagged_label", n=s["flagged"]))
            self._np_meta.configure(text="  ·  ".join(parts))
            self._time_total.configure(text=fmt_time(s["duration"] / max(self.v_speed.get(), 0.01)))
        if not self._playing:
            self._progress.set(0)
            self._time_now.configure(text="0:00")

    def _add_sheet_file(self):
        path = filedialog.askopenfilename(
            title=t("add_sheet"),
            filetypes=[("Sheet / MIDI / PDF", "*.json *.txt " + MUSIC_FILE_PATTERN), ("*", "*.*")],
        )
        if not path:
            return
        src = Path(path)
        is_score = score_importer.is_score_file(src) or eop_importer.is_eop(src)
        if src.suffix.lower() in (".mid", ".midi") or is_score:
            self._set_midi_file(path)
            self._show_page("convert")
            return
        dest = app_config.SHEETS_DIR / (safe_filename(src.stem) + ".json")
        try:
            is_player_sheet = False
            if src.suffix.lower() == ".json":
                try:
                    data = json.loads(src.read_text(encoding="utf-8"))
                    is_player_sheet = isinstance(data, dict) and bool(data.get("events"))
                except (ValueError, UnicodeDecodeError):
                    is_player_sheet = False
            if dest.exists() and not messagebox.askyesno(
                    t("overwrite_title"), t("overwrite_msg", name=dest.stem)):
                return
            if is_player_sheet:
                if src.resolve() != dest.resolve():
                    shutil.copyfile(src, dest)
            else:
                sky_importer.import_sky_sheet(str(src), str(dest))
        except Exception as exc:
            messagebox.showerror(t("error"), t("import_failed", err=exc))
            return
        self._load_library(select=str(dest))
        self.v_status.set(t("added_sheet", name=dest.stem))

    def _open_sheets_folder(self):
        try:
            os.startfile(app_config.SHEETS_DIR)  # type: ignore[attr-defined]
        except (AttributeError, OSError):
            pass

    def _open_url(self, url: str):
        import webbrowser
        webbrowser.open(url)

    # ------------------------------------------------------------- playback

    def _sync_play_buttons(self):
        if not hasattr(self, "_play_btn"):
            return
        can_play = self._selected is not None and not self._playing
        self._play_btn.configure(state="normal" if can_play else "disabled",
                                 fg_color=C["primary"] if can_play else C["card2"],
                                 image=icon("play", 15, C["on_primary"] if can_play else C["muted"]))
        can_preview = can_play and not self._instrument.error
        self._preview_btn.configure(state="normal" if can_preview else "disabled",
                                    border_color=C["accent"] if can_preview else C["border"],
                                    image=icon("preview", 15, C["accent"] if can_preview else C["muted"]))
        can_stop = self._playing or self._next_job is not None  # đang phát, hoặc đang chờ phát bài kế
        self._stop_btn.configure(state="normal" if can_stop else "disabled",
                                 border_color=C["danger"] if can_stop else C["border"],
                                 image=icon("stop", 15, C["danger"] if can_stop else C["muted"]))
        self._delete_btn.configure(state="normal" if can_play else "disabled",
                                   image=icon("delete", 15, C["danger"] if can_play else C["muted"]))
        self._sync_collection_buttons()

    def _delete_selected(self):
        """Xoá bài đang chọn: chuyển file sheet vào Thùng rác (hỏi trước), không được thì hỏi xoá hẳn."""
        song = self._selected
        if song is None or self._playing:
            return
        path = Path(song["path"])
        name = song["title"]
        doc = self._editor_doc
        editing = doc is not None and doc.path.resolve() == path.resolve()
        question = t("delete_confirm", name=name)
        if editing and doc.dirty:
            question += "\n\n" + t("delete_unsaved")
        if not messagebox.askyesno(t("delete_title"), question, icon="warning"):
            return
        try:
            trash.move_to_trash(path)
            done = t("deleted_trash", name=name)
        except FileNotFoundError:
            done = ""
        except OSError as exc:
            if not messagebox.askyesno(t("delete_title"), t("delete_permanent_confirm", name=name, err=exc),
                                       icon="warning"):
                return
            try:
                trash.delete_permanently(path)
            except OSError as exc2:
                messagebox.showerror(t("error"), t("delete_failed", err=exc2))
                return
            done = t("deleted_permanent", name=name)
        self._collections.forget_song(path)
        if editing:  # bài đang mở ở trang Sửa nốt → đóng luôn
            self._editor_doc = None
            self._editor.selection = []
        # Chọn bài kế bên trong danh sách đang hiện để xoá tiếp cho tiện
        visible = [s["path"] for s in self._visible_songs()]
        neighbor = None
        if song["path"] in visible:
            i = visible.index(song["path"])
            rest = visible[i + 1:] + visible[:i][::-1]
            neighbor = rest[0] if rest else None
        self._selected = None
        self._load_library(select=neighbor)
        self.v_status.set(done)

    def _play(self, preview: bool = False, from_hotkey: bool = False):
        """
        Phát bài đang chọn. from_hotkey: bấm phím tắt phát — nếu đang đứng trong Sky thì phát ngay,
        bỏ đếm ngược (đếm ngược chỉ để kịp chuyển sang game).
        """
        if self._playing or self._selected is None:
            return
        if self._community.previewing or self._market.previewing:  # đang nghe thử ở Cộng đồng / Sheet trả phí
            self._community.stop_preview()
            self._market.stop_preview()
            self.after(250, lambda: self._play(preview, from_hotkey))
            return
        path = self._selected["path"]
        if not Path(path).exists():
            messagebox.showerror(t("error"), t("file_not_found", path=path))
            self._load_library()
            return
        try:
            events = player.load_sheet(path)
        except Exception as exc:
            messagebox.showerror(t("error"), t("read_failed", err=exc))
            return

        in_sky = from_hotkey and sky_window.is_sky_foreground()
        delay = 0 if preview or in_sky else int(self.v_delay.get().rstrip("s") or 0)
        speed = max(float(self.v_speed.get()), 0.1)
        loop = bool(self.v_loop.get())
        # Chỉ chặn khi gửi phím vào game; nghe thử phát âm thanh trong app nên không cần
        guard = sky_window.is_sky_foreground if not preview and self.v_focus_guard.get() else None

        player.reset_stop()
        self._playing = True
        self._play_mode = "preview" if preview else "game"
        if not from_hotkey:
            self.focus_set()  # để gõ phím không lọt vào ô tìm kiếm
        self._play_start = None
        self._play_duration = player.sheet_duration(events)
        self._shown_total = fmt_time(self._play_duration / speed)
        self._time_total.configure(text=self._shown_total)
        self._key_grid.clear()
        self._sync_play_buttons()

        def on_event(kind, data):
            self._queue.put(("pe", kind, data))

        inst = self._instrument

        def run():
            result = "done"
            try:
                if preview and not inst.ready:
                    self._queue.put(("status", t("preparing_sound"), None))
                    if not inst.prepare():
                        result = "error"
                        self._queue.put(("error", t("sound_failed", err=inst.error), None))
                        return
                for i in range(delay, 0, -1):
                    if player.is_stopped():
                        result = "cancelled"
                        return
                    self._queue.put(("countdown", i, None))
                    end = time.perf_counter() + 1
                    while time.perf_counter() < end:
                        if player.is_stopped():
                            result = "cancelled"
                            return
                        time.sleep(0.02)
                self._queue.put(("countdown", 0, None))
                if preview:
                    # Chỉ phát âm thanh trong app, không gửi phím nào vào game
                    player.play_sheet(events, loop=loop, speed=speed, on_event=on_event,
                                      press=inst.play_key, release=lambda _k: None)
                else:
                    player.play_sheet(events, loop=loop, speed=speed, on_event=on_event, can_send=guard)
                if player.is_stopped():
                    result = "stopped"
            except Exception as exc:
                result = "error"
                self._queue.put(("error", t("play_failed", err=exc), None))
            finally:
                self._queue.put(("play_end", result, None))

        threading.Thread(target=run, daemon=True).start()

    def _stop(self):
        if not self._cancel_next():
            player.stop()

    def _handle_play_end(self, result: str):
        was_preview = self._play_mode == "preview"
        if self._play_mode == "preview" and result != "done":
            self._instrument.stop_all()
        self._play_mode = None
        self._playing = False
        self._play_start = None
        if self._update_dialog_pending:
            self._update_dialog_pending = False
            self.after(800, self.open_update_dialog)
        self._key_grid.clear()
        self._progress.set(1 if result == "done" else 0)
        if result != "done":
            self._time_now.configure(text="0:00")
        self.v_status.set({
            "done": t("status_done"),
            "stopped": t("status_stopped"),
            "cancelled": t("status_cancelled"),
        }.get(result, ""))
        self._status_label.configure(font=font(14, "bold"))
        self._sync_play_buttons()
        if result == "done" and self.v_play_next.get() and not self.v_loop.get():
            nxt = self._next_song()
            if nxt is not None:
                self.v_status.set(t("status_next", name=nxt["title"]))
                self._next_job = self.after(NEXT_SONG_GAP_MS, lambda: self._play_next(nxt, was_preview))
                self._sync_play_buttons()  # nút Dừng bấm được để huỷ bài kế

    def _next_song(self) -> dict | None:
        """Bài kế bài đang chọn trong danh sách đang hiện (hết danh sách thì thôi, không quay vòng)."""
        visible = self._visible_songs()
        paths = [s["path"] for s in visible]
        if self._selected is None or self._selected["path"] not in paths:
            return None
        i = paths.index(self._selected["path"])
        return visible[i + 1] if i + 1 < len(visible) else None

    def _cancel_next(self) -> bool:
        """Huỷ «phát tiếp bài kế» đang chờ (Dừng / ESC / tắt công tắc). Trả True nếu có gì để huỷ."""
        job, self._next_job = self._next_job, None
        if job is None:
            return False
        try:
            self.after_cancel(job)
        except (ValueError, tk.TclError):
            pass
        self.v_status.set(t("status_stopped"))
        self._sync_play_buttons()
        return True

    def _play_next(self, song: dict, preview: bool):
        self._next_job = None
        if (self._playing or self._page != "library" or not self.v_play_next.get()
                or not Path(song["path"]).exists()):
            self._sync_play_buttons()
            return
        self._select_song(song["path"])
        self._song_list.set_selected(song["path"])
        # Đang đứng trong Sky thì phát luôn, không thì đếm ngược như bấm Phát
        self._play(preview=preview, from_hotkey=True)

    # --------------------------------------------------- yêu thích / playlist

    def _view_choices(self) -> list[tuple[str, str]]:
        """(nhãn, mục) cho menu chọn mục xem. Nhãn playlist có số bài, trùng tên thì vẫn phân biệt được."""
        out = [(t("view_all"), "all"), (t("view_favorites"), "favorites")]
        for p in self._collections.playlists:
            out.append((t("view_playlist", name=p["name"], n=len(p["songs"])), p["id"]))
        out.append((t("playlist_new"), "+new"))
        seen = set()
        uniq = []
        for label, key in out:
            while label in seen:
                label += " "
            seen.add(label)
            uniq.append((label, key))
        return uniq

    def _refresh_view_menu(self):
        if not hasattr(self, "_view_menu") or not self._view_menu.winfo_exists():
            return
        if self._library_view not in ("all", "favorites") and not self._collections.get(self._library_view):
            self._library_view = "all"
        choices = self._view_choices()
        self._view_menu.configure(values=[c[0] for c in choices])
        self._view_menu.set(next(lb for lb, key in choices if key == self._library_view))
        is_playlist = self._library_view not in ("all", "favorites")
        self._view_more.configure(state="normal" if is_playlist else "disabled")

    def _on_view_menu(self, label: str):
        key = next((k for lb, k in self._view_choices() if lb == label), "all")
        if key == "+new":
            p = self._create_playlist()
            key = p["id"] if p else self._library_view
        self._set_view(key)

    def _set_view(self, key: str):
        self._library_view = key
        self.settings["library_view"] = key
        self._refresh_view_menu()
        self._apply_filter()
        self._highlight_selected()

    def _ask_playlist_name(self, title: str, initial: str = "") -> str:
        dlg = ctk.CTkInputDialog(title=title, text=t("playlist_name_prompt"), button_fg_color=C["primary"],
                                 button_hover_color=C["primary_hover"], button_text_color=C["on_primary"])
        if initial:
            dlg.after(50, lambda: (dlg._entry.insert(0, initial), dlg._entry.select_range(0, "end")))
        return (dlg.get_input() or "").strip()

    def _create_playlist(self, with_song: str | None = None) -> dict | None:
        name = self._ask_playlist_name(t("playlist_new_title"))
        if not name:
            return None
        try:
            p = self._collections.create(name, [with_song] if with_song else [])
        except ValueError:
            messagebox.showerror(t("error"), t("playlist_too_many"))
            return None
        self._refresh_view_menu()
        return p

    def _playlist_menu(self):
        """Nút ⋯ cạnh menu mục xem: đổi tên / xoá playlist đang xem."""
        p = self._collections.get(self._library_view)
        if p is None:
            return
        menu = tk.Menu(self, tearoff=0)
        menu.add_command(label=t("playlist_rename"), command=lambda: self._rename_playlist(p["id"]))
        menu.add_command(label=t("playlist_delete"), command=lambda: self._delete_playlist(p["id"]))
        btn = self._view_more
        menu.tk_popup(btn.winfo_rootx(), btn.winfo_rooty() + btn.winfo_height())

    def _rename_playlist(self, pid: str):
        p = self._collections.get(pid)
        if p is None:
            return
        name = self._ask_playlist_name(t("playlist_rename"), p["name"])
        if name:
            self._collections.rename(pid, name)
            self._refresh_view_menu()

    def _delete_playlist(self, pid: str):
        p = self._collections.get(pid)
        if p is None or not messagebox.askyesno(t("playlist_delete"), t("playlist_delete_confirm", name=p["name"]),
                                                icon="warning"):
            return
        self._collections.delete(pid)
        self._set_view("all")
        self._sync_collection_buttons()

    def _playlist_add_menu(self):
        """Nút «Playlist»: đánh dấu bài đang chọn có trong playlist nào; đang xem 1 playlist thì có thêm
        dời lên / dời xuống / bỏ khỏi playlist này."""
        song = self._selected
        if song is None:
            return
        menu = tk.Menu(self, tearoff=0)
        menu.keep_vars = []  # giữ tham chiếu BooleanVar tới khi menu đóng (không thì bị thu hồi, mất dấu ✓)
        for p in self._collections.playlists:
            var = tk.BooleanVar(value=self._collections.contains(p["id"], song["path"]))
            menu.keep_vars.append(var)
            menu.add_checkbutton(label=p["name"], variable=var,
                                 command=lambda pid=p["id"], v=var: self._set_in_playlist(pid, v.get()))
        if self._collections.playlists:
            menu.add_separator()
        menu.add_command(label=t("playlist_new_with"), command=self._new_playlist_with_selected)
        current = self._collections.get(self._library_view)
        if current is not None and self._collections.contains(current["id"], song["path"]):
            menu.add_separator()
            menu.add_command(label=t("playlist_move_up"), command=lambda: self._move_in_playlist(-1))
            menu.add_command(label=t("playlist_move_down"), command=lambda: self._move_in_playlist(1))
            menu.add_command(label=t("playlist_remove", name=current["name"]),
                             command=lambda: self._set_in_playlist(current["id"], False))
        self._pl_menu = menu
        btn = self._pl_btn
        menu.tk_popup(btn.winfo_rootx(), btn.winfo_rooty() + btn.winfo_height())

    def _set_in_playlist(self, pid: str, on: bool):
        song = self._selected
        if song is None:
            return
        if on:
            self._collections.add(pid, song["path"])
        else:
            self._collections.remove(pid, song["path"])
        self._after_collections_changed()

    def _new_playlist_with_selected(self):
        if self._selected is None:
            return
        p = self._create_playlist(with_song=self._selected["path"])
        if p:
            self.v_status.set(t("playlist_added", name=p["name"]))
            self._after_collections_changed()

    def _move_in_playlist(self, delta: int):
        if self._selected and self._collections.move(self._library_view, self._selected["path"], delta):
            self._apply_filter()
            self._highlight_selected()

    def _toggle_favorite(self):
        song = self._selected
        if song is None:
            return
        on = self._collections.toggle_favorite(song["path"])
        self._after_collections_changed()
        sid = song.get("community_id")
        if isinstance(sid, int) and self._license.logged_in:
            # bài tải từ cộng đồng + đã đăng nhập → thích / bỏ thích trên máy chủ luôn (luồng phụ)
            client = self._community.client

            def work():
                try:
                    res = client.like(sid, on)
                    self._queue.put(("community_like", (sid, on, res.get("likes")), None))
                except Exception:
                    pass  # mất mạng thì chỉ đổi Yêu thích trên máy
            threading.Thread(target=work, daemon=True).start()

    def _after_collections_changed(self):
        """Yêu thích / playlist vừa đổi → vẽ lại danh sách (♥, bài trong mục đang xem), menu, nút."""
        self._refresh_view_menu()
        self._apply_filter()
        self._highlight_selected()
        self._sync_collection_buttons()

    def _sync_collection_buttons(self):
        if not hasattr(self, "_fav_btn") or not self._fav_btn.winfo_exists():
            return
        song = self._selected
        has = song is not None
        fav = has and self._collections.is_favorite(song["path"])
        has_icons = icon("heart") is not None
        fav_text = t("fav_remove") if fav else t("fav_add")
        self._fav_btn.configure(state="normal" if has else "disabled",
                                text="" if has_icons else fav_text,
                                text_color=C["accent"] if fav else C["text"],
                                image=icon("heart_fill" if fav else "heart", 20,
                                           C["accent"] if fav else (C["muted"])))
        self._fav_tip.text = fav_text if has else ""
        in_lists = len(self._collections.playlists_with(song["path"])) if has else 0
        pl_text = t("playlist_add_n", n=in_lists) if in_lists else t("playlist_add")
        # Có biểu tượng: chỉ hiện số playlist chứa bài (nếu có) cạnh biểu tượng
        self._pl_btn.configure(state="normal" if has else "disabled",
                               text=(str(in_lists) if in_lists else "") if has_icons else pl_text,
                               width=36 if not in_lists else 48)
        self._pl_tip.text = pl_text
        shared = has and song.get("community_id") is not None
        self._share_btn.configure(state="normal" if has and not shared and not self._playing else "disabled")

    def _share_selected(self):
        if self._selected is not None:
            self._community.open_upload(Path(self._selected["path"]))

    # ------------------------------------------------------------ convert UI

    def _build_convert_page(self, host):
        page = AutoScrollFrame(host)  # form dài + kết quả nhiều dòng → cuộn được khi cửa sổ thấp
        page.grid_columnconfigure(0, weight=1)
        self._page_header(page, t("convert_title"), t("convert_desc"), "convert").grid(
            row=0, column=0, sticky="ew", pady=(0, 18))

        card = self._card(page)
        card.grid(row=1, column=0, sticky="ew")
        card.grid_columnconfigure(1, weight=1)

        # --- Nguồn ---
        self._section(card, 0, t("sec_source"), "file", first=True)
        self._file_row(card, 1, t("midi_file"), self.v_midi, self._browse_midi)

        self._field_label(card, 2, t("track"))
        self._track_menu = ctk.CTkOptionMenu(
            card, variable=self.v_track, values=[t("all_tracks")], height=36, corner_radius=10,
            font=font(13), dropdown_font=font(13), fg_color=C["card2"], button_color=C["border"],
            button_hover_color=C["muted"], text_color=C["text"], dynamic_resizing=False, width=360,
            dropdown_fg_color=C["card"], dropdown_hover_color=C["card2"], dropdown_text_color=C["text"],
        )
        self._track_menu.grid(row=2, column=1, sticky="w", padx=(0, 22), pady=(12, 2))
        self._refresh_track_menu()

        self._field_label(card, 3, t("root_note"))
        # Đổi ngôn ngữ: chuyển giá trị "Tự động" ↔ "Auto" cho khớp
        if self._is_auto_root(self.v_root.get()):
            self.v_root.set(t("root_auto"))
        ctk.CTkComboBox(
            card, variable=self.v_root, values=[t("root_auto")] + ROOT_CHOICES, height=36,
            corner_radius=10, font=font(13), dropdown_font=font(13), width=160,
            fg_color=C["card2"], border_color=C["border"], button_color=C["border"],
            button_hover_color=C["muted"], text_color=C["text"],
            dropdown_fg_color=C["card"], dropdown_hover_color=C["card2"], dropdown_text_color=C["text"],
        ).grid(row=3, column=1, sticky="w", padx=(0, 22), pady=(12, 2))
        self._hint(card, 4, t("root_hint"))

        # --- Tuỳ chọn ---
        self._section(card, 5, t("sec_options"), "tune")
        self._field_label(card, 6, t("speed"))
        sp = ctk.CTkFrame(card, fg_color="transparent")
        sp.grid(row=6, column=1, sticky="w", padx=(0, 22), pady=(12, 2))
        conv_speed_label = ctk.CTkLabel(sp, text="", font=font(13, "bold"), text_color=C["accent"], width=56)

        def upd(_v=None):
            conv_speed_label.configure(text=f"{self.v_conv_speed.get():.2f}×")
        ctk.CTkSlider(sp, from_=0.5, to=2.0, number_of_steps=30, variable=self.v_conv_speed, width=280,
                      height=16, progress_color=C["accent"], button_color=C["accent"], fg_color=C["border"],
                      button_hover_color=C["accent_hover"], command=upd).pack(side="left")
        conv_speed_label.pack(side="left", padx=(10, 0))
        upd()
        # Tempo gốc: chỉ hiện với bản nhạc (MusicXML/ảnh/PDF) — OMR thường không đọc được tempo
        self._bpm_box = ctk.CTkFrame(sp, fg_color="transparent")
        ctk.CTkLabel(self._bpm_box, text=t("score_bpm"), font=font(13, "bold"), text_color=C["text"]).pack(
            side="left", padx=(0, 8))
        ctk.CTkEntry(self._bpm_box, textvariable=self.v_score_bpm, width=64, height=32, corner_radius=8,
                     font=font(13), fg_color=C["card2"], border_color=C["border"], text_color=C["text"]).pack(
            side="left")
        ctk.CTkLabel(self._bpm_box, text="BPM", font=font(12), text_color=C["muted"]).pack(side="left", padx=(6, 0))
        self._update_score_fields()

        self._field_label(card, 7, t("melody_only"))
        mel = ctk.CTkFrame(card, fg_color="transparent")
        mel.grid(row=7, column=1, sticky="w", padx=(0, 22), pady=(12, 2))
        switch(mel, variable=self.v_melody, command=self._sync_accomp_state).pack(side="left")
        ctk.CTkLabel(mel, text=t("accomp_label"), font=font(13, "bold"), text_color=C["text"]).pack(
            side="left", padx=(24, 10))
        self._accomp_labels = {midi_converter.ACCOMP_SMART: t("accomp_smart"),
                               midi_converter.ACCOMP_FOLD: t("accomp_fold"),
                               midi_converter.ACCOMP_DROP: t("accomp_drop")}
        self._accomp_seg = Segmented(mel, values=list(self._accomp_labels.values()), command=self._on_accomp)
        self._accomp_seg.set(self._accomp_labels[self._accomp_mode])
        self._accomp_seg.pack(side="left")
        self._hint(card, 8, t("melody_hint") + " " + t("accomp_hint"))
        self._sync_accomp_state()

        self._field_label(card, 9, t("compress_gaps"))
        gaps = ctk.CTkFrame(card, fg_color="transparent")
        gaps.grid(row=9, column=1, sticky="w", padx=(0, 22), pady=(12, 2))
        switch(gaps, variable=self.v_compress_gaps).pack(side="left")
        self._hint(card, 10, t("compress_gaps_hint"))

        # --- Lưu ---
        self._section(card, 11, t("sec_output"), "save")
        self._field_label(card, 12, t("song_name"))
        ctk.CTkEntry(card, textvariable=self.v_conv_name, height=36, corner_radius=10, font=font(13),
                     fg_color=C["card2"], border_color=C["border"], text_color=C["text"]).grid(
            row=12, column=1, sticky="ew", padx=(0, 22), pady=(12, 2))
        self._hint(card, 13, t("song_name_hint"))

        actions = ctk.CTkFrame(card, fg_color="transparent")
        actions.grid(row=14, column=1, sticky="ew", padx=(0, 22), pady=(16, 0))
        self._convert_btn = self._primary_button(actions, t("convert_btn"), self._do_convert, "convert",
                                                 width=170)
        self._convert_btn.pack(side="left")
        self._conv_open_btn = self._ghost_button(
            actions, t("open_in_library"), lambda: self._open_in_library(self._conv_output), "library", height=40)
        self._conv_edit_btn = self._ghost_button(
            actions, t("edit_flagged"), lambda: self._open_in_editor(self._conv_output), "editor", height=40)
        self._conv_omr_btn = self._ghost_button(
            actions, t("omr_install_btn"), self._install_omr, "import", height=40)
        # Kết quả / tiến độ nằm hàng riêng dưới các nút → không bị cắt khi hiện đủ 3 nút
        self._conv_result_label = ctk.CTkLabel(card, text="", font=font(13), justify="left", anchor="w",
                                               wraplength=600)
        self._conv_result_label.grid(row=15, column=1, sticky="ew", padx=(0, 22), pady=(10, 18))
        self._render_conv_result()
        if self._converting:
            self._convert_btn.configure(state="disabled", text=t("converting"))
        return page

    def _on_accomp(self, label: str):
        self._accomp_mode = next(m for m, lb in self._accomp_labels.items() if lb == label)

    def _sync_accomp_state(self):
        """Chỉ lấy giai điệu thì không còn nốt đệm → tắt lựa chọn xử lý nốt đệm cho đỡ rối."""
        if hasattr(self, "_accomp_seg"):
            self._accomp_seg.configure(state="disabled" if self.v_melody.get() else "normal")

    def _is_auto_root(self, value: str) -> bool:
        v = value.strip().casefold()
        return not v or v in {pair.casefold() for pair in i18n.STRINGS["root_auto"]} or v == "auto"

    def _refresh_track_menu(self):
        labels = [label for label, _ in self._track_options] or [t("all_tracks")]
        self._track_menu.configure(values=labels)
        if self.v_track.get() not in labels:
            self.v_track.set(labels[0])

    def _browse_midi(self):
        path = filedialog.askopenfilename(
            title=t("pick_midi"),
            filetypes=[(t("filetype_music"), MUSIC_FILE_PATTERN), ("MIDI", "*.mid *.midi"), ("*", "*.*")])
        if path:
            self._set_midi_file(path)

    def _track_options_for(self, path: str) -> list[tuple[str, int | None]]:
        """Lựa chọn track/bè cho file MIDI hoặc bản nhạc (ảnh/PDF: chỉ có sau khi đã nhận dạng)."""
        options: list[tuple[str, int | None]] = [(t("all_tracks"), None)]
        try:
            if eop_importer.is_eop(path):
                return options  # file .eop không chia track
            if score_importer.is_score_file(path):
                scores = self._score_cache.get(self._score_key(path))
                if scores is None and not score_importer.needs_omr(path):
                    scores = score_importer.load_scores(path)
                    self._score_cache[self._score_key(path)] = scores
                tracks = score_importer.list_tracks(scores) if scores else []
            else:
                tracks = midi_converter.list_tracks(path)
            for tr in tracks:
                label = t("track_item", i=tr["index"], name=tr["name"] or t("track_unnamed"), n=tr["notes"])
                options.append((label, tr["index"]))
        except Exception:
            pass  # file lỗi sẽ báo khi bấm Convert
        return options

    @staticmethod
    def _score_key(path: str) -> tuple[str, str]:
        """Khoá cache bản nhạc: ảnh / PDF kèm công cụ OMR sẽ dùng → vừa cài homr (kể cả cài ngoài app khi app
        đang mở) thì nhận dạng lại, không dùng tiếp kết quả oemer cũ còn trong bộ nhớ."""
        if score_importer.needs_omr(path):
            return path, next(iter(score_importer.available_engines()), "")
        return path, ""

    def _omr_notice(self, path: str) -> tuple[str, str] | None:
        """Thông báo về công cụ nhận dạng khi chọn ảnh / PDF chưa nhận dạng."""
        if not score_importer.needs_omr(path) or self._score_key(path) in self._score_cache:
            return None
        engines = score_importer.available_engines()
        if not engines:
            return ("omr_missing", t("omr_missing"))
        hint = t("omr_hint", engine=score_importer.ENGINE_NAMES.get(engines[0], engines[0])) + "\n" + t("tracks_after_omr")
        if engines == ["oemer"]:  # gói OMR cũ / .venv-omr chỉ có oemer → mời cài lại để lên homr
            return ("omr_upgrade", t("omr_upgrade") + "\n" + hint)
        return ("info", hint)

    def _update_score_fields(self):
        if not hasattr(self, "_bpm_box"):
            return
        if score_importer.is_score_file(self.v_midi.get().strip()):
            self._bpm_box.pack(side="left", padx=(28, 0))
        else:
            self._bpm_box.pack_forget()

    def _set_midi_file(self, path: str):
        self.v_midi.set(path)
        # Bản nhạc (ảnh / PDF / MusicXML) ghi đúng trường độ → mặc định tắt «Rút ngắn khoảng ngân» (bật thì lệch
        # nhịp); MIDI / .eop mặc định bật. Chỉ đặt lại khi đổi loại file, để giữ lựa chọn tay của người dùng.
        is_score = score_importer.is_score_file(path)
        if is_score != getattr(self, "_gaps_for_score", False):
            self._gaps_for_score = is_score
            self.v_compress_gaps.set(not is_score)
        self.v_conv_name.set(safe_filename(Path(path).stem))
        self._conv_result = self._omr_notice(path)
        options = self._track_options_for(path)
        self._track_options = options
        self.v_track.set(options[0][0])
        if hasattr(self, "_track_menu"):
            self._refresh_track_menu()
            self._update_score_fields()
            self._render_conv_result()

    def _do_convert(self):
        midi_path = self.v_midi.get().strip()
        if not midi_path:
            messagebox.showwarning(t("missing_file"), t("choose_midi_first"))
            return
        if not Path(midi_path).exists():
            messagebox.showerror(t("error"), t("file_not_found", path=midi_path))
            return
        speed = float(self.v_conv_speed.get())
        if speed <= 0:
            messagebox.showerror(t("error"), t("speed_invalid"))
            return
        root = self.v_root.get().strip()
        root = midi_converter.AUTO_ROOT if self._is_auto_root(root) else root
        track_idx = dict(self._track_options).get(self.v_track.get())
        melody = bool(self.v_melody.get())
        accomp = self._accomp_mode
        gaps = bool(self.v_compress_gaps.get())
        is_score = score_importer.is_score_file(midi_path)
        bpm = None
        if is_score:
            try:
                bpm = float(self.v_score_bpm.get().strip().replace(",", "."))
            except ValueError:
                bpm = -1
            if bpm <= 0:
                messagebox.showerror(t("error"), t("bpm_invalid"))
                return
            if score_importer.needs_omr(midi_path) and self._score_key(midi_path) not in self._score_cache \
                    and not score_importer.available_engines():
                self._conv_result = ("omr_missing", t("omr_missing"))
                self._render_conv_result()
                return
            # Máy chỉ có oemer (gói / .venv-omr cũ): dòng nhắc lúc chọn file dễ bị bỏ qua vì bấm Convert là bị
            # thay bằng tiến độ → hỏi thẳng 1 lần mỗi phiên. Có = cài homr, Không = dùng oemer lần này.
            if score_importer.needs_omr(midi_path) and self._score_key(midi_path) not in self._score_cache \
                    and score_importer.oemer_only() and not getattr(self, "_omr_upgrade_declined", False):
                answer = messagebox.askyesnocancel(t("omr_upgrade_title"), t("omr_upgrade_ask"))
                if answer is None:
                    return
                if answer:
                    self._install_omr()
                    return
                self._omr_upgrade_declined = True
        name = safe_filename(self.v_conv_name.get() or Path(midi_path).stem)
        output = app_config.SHEETS_DIR / f"{name}.json"
        if output.exists() and not messagebox.askyesno(t("overwrite_title"), t("overwrite_msg", name=name)):
            return

        self._converting = True
        self._convert_btn.configure(state="disabled", text=t("converting"))

        score_key = self._score_key(midi_path)
        scores = self._score_cache.get(score_key)

        def progress(key, kw):
            self._queue.put(("convert_progress", t(key, **kw), None))

        def run():
            try:
                if eop_importer.is_eop(midi_path):
                    summary = eop_importer.convert_eop(midi_path, str(output), root, speed, melody, accomp,
                                                       gaps)
                elif is_score:
                    loaded = scores
                    if loaded is None:
                        loaded = score_importer.load_scores(midi_path, progress)
                        self._queue.put(("score_loaded", midi_path, (score_key, loaded)))
                    summary = score_importer.convert_score(midi_path, str(output), root, track_idx, speed,
                                                           melody, bpm, scores=loaded, accomp=accomp,
                                                           compress_gaps=gaps)
                else:
                    summary = midi_converter.convert_midi(midi_path, str(output), root, track_idx, speed,
                                                          melody, accomp, gaps)
                self._queue.put(("convert_ok", summary, name))
            except score_importer.OmrUnavailable:
                self._queue.put(("convert_omr_missing", t("omr_missing"), None))
            except Exception as exc:
                self._queue.put(("convert_fail", str(exc), None))

        threading.Thread(target=run, daemon=True).start()

    def _render_result(self, label, open_btn, result):
        if result is None:
            label.configure(text="")
            open_btn.pack_forget()
            return
        kind, text = result
        color = {"ok": C["success"], "info": C["muted"]}.get(kind, C["danger"])
        label.configure(text=text, text_color=color)
        if kind == "ok":
            open_btn.pack(side="left", before=label)
        else:
            open_btn.pack_forget()

    def _render_conv_result(self):
        result = self._conv_result
        if not result and score_importer.oemer_only():
            # Chưa chọn file / chưa có thông báo gì mà máy chỉ có công cụ đọc PDF cũ → mời cài bản mới ngay
            result = ("omr_upgrade", t("omr_upgrade"))
        kind, text = result if result else ("", "")
        color = {"ok": C["success"], "ok_info": C["success"], "info": C["muted"],
                 "omr_upgrade": C["muted"]}.get(kind, C["danger"])
        self._conv_result_label.configure(text=text, text_color=color)
        self._conv_open_btn.pack_forget()
        self._conv_edit_btn.pack_forget()
        self._conv_omr_btn.pack_forget()
        if kind == "ok":
            self._conv_open_btn.pack(side="left", padx=(10, 0))
            if self._conv_flagged:
                self._conv_edit_btn.pack(side="left", padx=(8, 0))
        elif kind in ("omr_missing", "omr_upgrade"):  # chưa có / gói cũ → nút cài ngay cạnh nút Convert
            self._conv_omr_btn.pack(side="left", padx=(10, 0))

    def _install_omr(self):
        """Cài công cụ đọc ảnh / PDF. Bản .exe: tải gói dựng sẵn từ máy chủ (omr_pack — không cần Python).
        Chạy source: setup_omr.bat trong cửa sổ riêng, rồi dò định kỳ tới khi app thấy được homr."""
        if getattr(self, "_omr_installing", False):
            return
        if omr_pack.use_pack():
            self._install_omr_pack()
            return
        if not score_importer.launch_omr_setup():
            self._conv_result = ("err", t("omr_setup_missing"))
            self._render_conv_result()
            return
        self._conv_result = ("info", t("omr_installing"))
        self._render_conv_result()
        self._omr_watch_until = time.monotonic() + 45 * 60
        if not getattr(self, "_omr_watching", False):
            self._omr_watching = True
            self.after(3000, self._watch_omr_install)

    def _watch_omr_install(self):
        if score_importer.homr_available():  # setup_omr.bat cài homr (oemer có sẵn từ trước thì chưa tính là xong)
            self._omr_watching = False
            path = self.v_midi.get().strip()
            notice = self._omr_notice(path) if path else None
            self._conv_result = ("ok_info", t("omr_installed") + ("\n" + notice[1] if notice else ""))
            self._render_conv_result()
            return
        if time.monotonic() > self._omr_watch_until:
            self._omr_watching = False
            return
        self.after(3000, self._watch_omr_install)

    def _install_omr_pack(self):
        self._omr_installing = True
        self._conv_result = ("info", t("omr_pack_checking"))
        self._render_conv_result()

        def report(key, **kw):
            self._queue.put(("omr_progress", t(key, **kw), None))

        def run():
            pack = omr_pack.OmrPack()
            info = None
            try:
                info = pack.check()
                mb = info.size / 1048576
                last = [-1]

                def on_download(done, total):
                    pct = int(done * 100 / total) if total else 100
                    if pct != last[0]:  # chỉ báo khi % đổi → không dội hàng nghìn tin vào hàng đợi
                        last[0] = pct
                        report("omr_pack_downloading", pct=pct, done=f"{done / 1048576:.0f}", total=f"{mb:.0f}")

                zip_file = pack.download(info, progress=on_download)
                last[0] = -1

                def on_extract(done, total):
                    pct = int(done * 100 / total) if total else 100
                    if pct != last[0]:
                        last[0] = pct
                        report("omr_pack_extracting", pct=pct)

                pack.install(zip_file, info, progress=on_extract)
                self._queue.put(("omr_done", None, None))
            except updater.UpdateError as exc:
                need = info.size * omr_pack.SPACE_FACTOR // 1048576 if info else 0
                self._queue.put(("omr_fail", exc.code, need))
            except Exception as exc:  # không để luồng chết im lặng
                self._queue.put(("omr_fail", str(exc), 0))

        threading.Thread(target=run, daemon=True).start()

    def _omr_error_text(self, code: str, need_mb: int) -> str:
        key = {"network": "omr_err_network", "no_pack": "omr_err_no_pack", "disk_full": "omr_err_disk_full",
               "in_use": "omr_err_in_use", "insecure_url": "omr_err_network", "not_configured": "omr_err_no_pack",
               "bad_file": "omr_err_bad", "bad_pack": "omr_err_bad", "bad_signature": "omr_err_bad",
               "bad_manifest": "omr_err_bad"}.get(code)
        return t("omr_pack_failed", err=t(key, mb=need_mb) if key else code)

    def _open_in_editor(self, output: str | None):
        if not output:
            return
        self._load_library(select=output)
        self._show_page("editor")

    def _open_in_library(self, output: str | None):
        self._load_library(select=output)
        self._show_page("library")

    # ------------------------------------------------------------- import UI

    def _build_import_page(self, host):
        page = AutoScrollFrame(host)
        page.grid_columnconfigure(0, weight=1)
        self._page_header(page, t("import_title"), t("import_desc"), "import").grid(
            row=0, column=0, sticky="ew", pady=(0, 18))

        card = self._card(page)
        card.grid(row=1, column=0, sticky="ew")
        card.grid_columnconfigure(1, weight=1)

        self._section(card, 0, t("sec_source"), "file", first=True)
        self._file_row(card, 1, t("sky_file"), self.v_sky, self._browse_sky)

        self._section(card, 2, t("sec_timing"), "timer")
        self._field_label(card, 3, t("bpm"))
        small = dict(height=36, corner_radius=10, font=font(13), width=100,
                     fg_color=C["card2"], border_color=C["border"], text_color=C["text"])
        ctk.CTkEntry(card, textvariable=self.v_bpm, **small).grid(
            row=3, column=1, sticky="w", padx=(0, 22), pady=(12, 2))
        self._field_label(card, 4, t("grid"))
        ctk.CTkEntry(card, textvariable=self.v_grid, **small).grid(
            row=4, column=1, sticky="w", padx=(0, 22), pady=(12, 2))
        self._hint(card, 5, t("text_only_hint"))

        self._section(card, 6, t("sec_output"), "save")
        self._field_label(card, 7, t("song_name"))
        ctk.CTkEntry(card, textvariable=self.v_imp_name, height=36, corner_radius=10, font=font(13),
                     fg_color=C["card2"], border_color=C["border"], text_color=C["text"]).grid(
            row=7, column=1, sticky="ew", padx=(0, 22), pady=(12, 2))
        self._hint(card, 8, t("song_name_hint"))

        actions = ctk.CTkFrame(card, fg_color="transparent")
        actions.grid(row=9, column=1, sticky="ew", padx=(0, 22), pady=(16, 22))
        self._import_btn = self._primary_button(actions, t("import_btn"), self._do_import, "import", width=160)
        self._import_btn.pack(side="left")
        self._imp_open_btn = self._ghost_button(
            actions, t("open_in_library"), lambda: self._open_in_library(self._imp_output), "library", height=40)
        self._imp_result_label = ctk.CTkLabel(actions, text="", font=font(13), justify="left",
                                              wraplength=420)
        self._imp_result_label.pack(side="left", padx=14)
        self._render_result(self._imp_result_label, self._imp_open_btn, self._imp_result)
        if self._importing:
            self._import_btn.configure(state="disabled", text=t("importing"))
        return page

    def _browse_sky(self):
        path = filedialog.askopenfilename(
            title=t("pick_sky"), filetypes=[("Sky sheet", "*.txt *.json"), ("*", "*.*")])
        if path:
            self.v_sky.set(path)
            self.v_imp_name.set(safe_filename(Path(path).stem))
            self._imp_result = None
            self._render_result(self._imp_result_label, self._imp_open_btn, None)

    def _do_import(self):
        sky_path = self.v_sky.get().strip()
        if not sky_path:
            messagebox.showwarning(t("missing_file"), t("choose_sky_first"))
            return
        if not Path(sky_path).exists():
            messagebox.showerror(t("error"), t("file_not_found", path=sky_path))
            return
        try:
            bpm = float(self.v_bpm.get().strip() or 120)
            grid = int(self.v_grid.get().strip() or 4)
            if bpm <= 0 or grid <= 0:
                raise ValueError
        except ValueError:
            messagebox.showwarning(t("error"), t("bpm_invalid"))
            return
        name = safe_filename(self.v_imp_name.get() or Path(sky_path).stem)
        output = app_config.SHEETS_DIR / f"{name}.json"
        if output.exists() and not messagebox.askyesno(t("overwrite_title"), t("overwrite_msg", name=name)):
            return

        self._importing = True
        self._import_btn.configure(state="disabled", text=t("importing"))

        def run():
            try:
                summary = sky_importer.import_sky_sheet(sky_path, str(output), bpm=bpm, grid=grid)
                self._queue.put(("import_ok", summary, name))
            except Exception as exc:
                self._queue.put(("import_fail", str(exc), None))

        threading.Thread(target=run, daemon=True).start()

    # -------------------------------------------------------- event polling

    def _poll(self):
        now = time.perf_counter()
        try:
            while True:
                kind, a, b = self._queue.get_nowait()
                if kind == "pe":
                    self._handle_player_event(a, b, now)
                elif kind == "license":
                    self._license_refreshing = False
                    self._on_license_changed()
                elif kind == "update":
                    self._on_update_checked(a)
                elif kind == "countdown":
                    self._countdown_left = a
                    if a > 0:
                        self.v_status.set(t("status_countdown", n=a))
                        self._status_label.configure(font=font(18, "bold"))
                    else:
                        self.v_status.set(t("status_previewing" if self._play_mode == "preview"
                                            else "status_playing"))
                        self._status_label.configure(font=font(14, "bold"))
                elif kind == "status":
                    self.v_status.set(a)
                elif kind == "hotkey":
                    self._on_hotkey(a)
                elif kind == "cancel_next":
                    self._cancel_next()
                elif kind == "community_like":
                    sid, on, likes = a
                    self._community.mark_liked(sid, on, likes)
                    self._market.mark_liked(sid, on, likes)
                elif kind == "play_end":
                    self._handle_play_end(a)
                elif kind == "error":
                    messagebox.showerror(t("error"), a)
                elif kind == "convert_ok":
                    self._converting = False
                    self._conv_output = a["output"]
                    total = max(a.get("source_notes", 0), 1)
                    snapped, folded = a.get("snapped", 0) / total, a.get("folded", 0) / total
                    msg = t("convert_ok", name=b, n=a["notes"], root=a["root_note"])
                    msg += "\n" + t("convert_quality", snapped=round(snapped * 100), folded=round(folded * 100))
                    if a.get("key_changes"):
                        msg += " · " + t("convert_key_changes", n=a["key_changes"])
                    if a.get("dropped"):
                        msg += " · " + t("convert_dropped", n=a["dropped"])
                    if a.get("gaps_shortened"):
                        msg += " · " + t("convert_gaps", n=a["gaps_shortened"], s=f"{a['time_saved']:g}")
                    if snapped > 0.15:  # quá nhiều nốt lạc giọng → nhắc người dùng cách cải thiện
                        msg += "\n" + t("convert_quality_warn")
                    self._conv_result = ("ok", msg)
                    self._conv_flagged = a.get("snapped", 0)
                    self._convert_btn.configure(state="normal", text=t("convert_btn"))
                    self._render_conv_result()
                    self._load_library()
                elif kind == "sounds_progress":
                    self._show_sounds_progress(a)
                elif kind == "sounds_done":
                    self._sounds_finished(a, None)
                elif kind == "sounds_fail":
                    self._sounds_finished(None, a)
                elif kind == "omr_progress":
                    self._conv_result = ("info", a)
                    self._render_conv_result()
                elif kind == "omr_done":
                    self._omr_installing = False
                    path = self.v_midi.get().strip()
                    notice = self._omr_notice(path) if path else None
                    self._conv_result = ("ok_info", t("omr_installed") + ("\n" + notice[1] if notice else ""))
                    self._render_conv_result()
                elif kind == "omr_fail":
                    self._omr_installing = False
                    self._conv_result = ("omr_missing", self._omr_error_text(a, b))  # nút cài hiện lại để thử lại
                    self._render_conv_result()
                elif kind == "convert_progress":
                    self._conv_result = ("info", a)
                    self._render_conv_result()
                elif kind == "score_loaded":
                    self._score_cache[b[0]] = b[1]
                    if self.v_midi.get().strip() == a:  # cập nhật danh sách bè sau khi nhận dạng xong
                        selected = dict(self._track_options).get(self.v_track.get())
                        self._track_options = self._track_options_for(a)
                        self._refresh_track_menu()
                        self.v_track.set(next((lb for lb, i in self._track_options if i == selected),
                                              self._track_options[0][0]))
                elif kind in ("convert_fail", "convert_omr_missing"):
                    self._converting = False
                    self._conv_result = ("omr_missing", a) if kind == "convert_omr_missing" \
                        else ("err", t("convert_failed", err=a))
                    self._convert_btn.configure(state="normal", text=t("convert_btn"))
                    self._render_conv_result()
                elif kind == "import_ok":
                    self._importing = False
                    self._imp_output = a["output"]
                    msg = t("import_ok", name=b, n=a["notes"])
                    if a.get("skipped"):
                        msg += t("import_ok_skipped", k=a["skipped"])
                    self._imp_result = ("ok", msg)
                    self._import_btn.configure(state="normal", text=t("import_btn"))
                    self._render_result(self._imp_result_label, self._imp_open_btn, self._imp_result)
                    self._load_library()
                elif kind == "import_fail":
                    self._importing = False
                    self._imp_result = ("err", t("import_failed", err=a))
                    self._import_btn.configure(state="normal", text=t("import_btn"))
                    self._render_result(self._imp_result_label, self._imp_open_btn, self._imp_result)
        except queue.Empty:
            pass

        if (self._playing and self._play_start is not None and self._play_duration > 0
                and now - self._last_progress >= PROGRESS_SECONDS):
            self._last_progress = now
            # Vị trí theo sheet (player tự tính khi đổi tốc độ / tạm dừng) → đổi ra giây thật
            pos = min(player.position(), self._play_duration)
            speed = max(player.get_speed(), 0.01)
            self._progress.set(pos / self._play_duration)
            text = fmt_time(pos / speed)
            if self._time_now.cget("text") != text:  # chỉ vẽ lại nhãn khi đổi giây
                self._time_now.configure(text=text)
            total = fmt_time(self._play_duration / speed)
            if total != self._shown_total:  # đổi tốc độ giữa chừng
                self._shown_total = total
                self._time_total.configure(text=total)

        self.after(POLL_MS, self._poll)

    def _handle_player_event(self, kind: str, data, now: float):
        if kind == "start":
            self._play_start = data
        elif kind == "down":
            self._key_grid.press(data)
        elif kind == "up":
            self._key_grid.release(data)
        elif kind == "paused":
            self.v_status.set(t("status_wait_sky"))
        elif kind == "resumed":
            self.v_status.set(t("status_playing"))

    # ------------------------------------------------------------ chơi tay

    def _manual_note(self, key: str):
        """Bấm 1 phím trên lưới (chuột hoặc bàn phím) → phát nốt trong app."""
        if self._play_mode == "game":
            return  # đang gửi phím vào game, không chen âm thanh
        if self._instrument.ready:
            self._instrument.play_key(key)
        elif not self._instrument.error:
            threading.Thread(target=self._instrument.prepare, daemon=True).start()
        self._key_grid.press(key)  # nhả khi thả phím / thả chuột

    def _on_keypress(self, event):
        if self._page not in ("library", "practice"):
            return
        focused = self.focus_get()
        if isinstance(focused, (tk.Entry, tk.Text)):
            return  # đang gõ vào ô nhập liệu
        if self._page == "library" and event.keysym == "Delete":
            self._delete_selected()
            return
        if self._page == "library" and event.keysym in ("Up", "Down"):
            if not self._playing:
                self._song_list.move_selection(-1 if event.keysym == "Up" else 1)
            return
        if self._page == "practice" and event.keysym == "Escape":
            if self._practice.active:
                self._practice.stop()
            return
        key = (event.char or "").lower()
        if key not in DEFAULT_KEY_LAYOUT or event.keycode in self._keys_down:
            return  # không phải phím lưới, hoặc là auto-repeat khi đang giữ
        self._keys_down[event.keycode] = key
        if self._page == "practice":
            self._practice.on_key(key)
        else:
            self._manual_note(key)

    def _on_keyrelease(self, event):
        # Nhả theo keycode: lúc nhả event.char có thể rỗng (bộ gõ tiếng Việt...) → không kẹt phím
        key = self._keys_down.pop(event.keycode, None)
        if key is not None:
            self._grid_release(key)

    def _grid_release(self, key: str):
        self._key_grid.release(key)
        self._practice.grid_keys.release(key)

    def _check_focus_lost(self):
        """Cửa sổ mất focus (Alt+Tab...) thì không nhận được KeyRelease → nhả hết phím đang giữ."""
        try:
            focused = self.focus_get()
        except (KeyError, tk.TclError):
            focused = None
        if focused is None and self._keys_down:
            for key in self._keys_down.values():
                self._grid_release(key)
            self._keys_down.clear()

    # ------------------------------------------------------ settings & close

    def _set_midi_file_labels_only(self, selected_track):
        """Dịch lại nhãn track sau khi đổi ngôn ngữ, giữ lựa chọn hiện tại."""
        path = self.v_midi.get()
        options = self._track_options_for(path)
        self._track_options = options
        self.v_track.set(next((lb for lb, idx in options if idx == selected_track), options[0][0]))

    def _on_appearance(self):
        mode = "dark" if self._dark_switch.get() else "light"
        ctk.set_appearance_mode(mode)
        self._editor.refresh()  # canvas tk không tự đổi màu theo chế độ sáng/tối
        self.settings["appearance"] = mode
        app_config.save_settings(self._collect_settings())

    def _on_intro_switch(self):
        self.settings["show_intro"] = bool(self._intro_switch.get())
        app_config.save_settings(self._collect_settings())

    def _collect_settings(self) -> dict:
        s = dict(self.settings)
        try:
            s["delay"] = int(self.v_delay.get().rstrip("s"))
        except ValueError:
            pass
        s["speed"] = round(float(self.v_speed.get()), 2)
        s["loop"] = bool(self.v_loop.get())
        s["focus_guard"] = bool(self.v_focus_guard.get())
        s["last_sheet"] = self._selected["path"] if self._selected else ""
        s["practice_mode"] = self.v_practice_mode.get()
        s["practice_speed"] = round(float(self.v_practice_speed.get()), 2)
        s["library_view"] = self._library_view
        s["play_next"] = bool(self.v_play_next.get())
        s["instrument"] = self._instrument.name
        return s

    def _on_close(self):
        if not self._editor.confirm_discard():
            return  # người dùng huỷ đóng app để lưu bản sửa
        self._shutdown()

    def _shutdown(self):
        player.stop()
        self._instrument.close()
        app_config.save_settings(self._collect_settings())
        if keyboard is not None and self._hotkey_ok:
            try:
                keyboard.unhook_all_hotkeys()
            except Exception:
                pass
        self.destroy()


def main():
    app = SkyAutoPlayerApp()
    app.mainloop()


if __name__ == "__main__":
    main()

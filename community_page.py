"""
community_page.py
-----------------
Trang "Cộng đồng" trong app: tìm / xếp sheet cộng đồng (máy chủ license, community_client), nghe thử ngay
trong app (instrument), tải về Thư viện, thích (gửi lên máy chủ + đánh dấu Yêu thích ở Thư viện nếu đã tải),
báo cáo, mở trang web. Đăng bài: upload_dialog() — gọi từ đây hoặc từ nút ở Thư viện.

Gọi máy chủ trong luồng phụ, kết quả về luồng giao diện qua hàng đợi riêng (giống account_page).
Nghe thử dùng player.play_sheet + instrument như trang Sửa nốt; rời trang (on_hide) là dừng.
Trang này chỉ hiện sheet miễn phí; sheet trả phí ở trang riêng market_page.MarketPage (lớp con của trang này —
các hàm _build_tools / _list_extra / _apply_list_extra / _render_extra / _detail_job / _download là chỗ lớp con
thay hành vi).
"""

import queue
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox

import customtkinter as ctk

import app_config
import player
from community_client import CommunityClient, CommunityError, events_to_sheet
from i18n import t
from key_grid import KeyGrid
from song_list import SongList
import cover_cache
from ui_common import C, Segmented, font, fmt_time, icon

POLL_MS = 60
SORTS = ("new", "top", "downloads")
REPORT_REASONS = ("wrong", "spam", "copyright", "other")


def error_text(exc: Exception) -> str:
    code = exc.code if isinstance(exc, CommunityError) else "server_error"
    text = t("com_err_" + code)
    return text if text != "com_err_" + code else t("com_err_unknown", code=code)


def fmt_date(ts) -> str:
    try:
        return time.strftime("%d/%m/%Y", time.localtime(int(ts)))
    except (TypeError, ValueError, OverflowError, OSError):
        return ""


class CommunityPage(ctk.CTkFrame):
    PAGE = "community"          # tên trang trong gui._pages
    PRICE = "free"              # lọc giá khi tìm trên máy chủ ("free" / "paid")
    TITLE_KEY, DESC_KEY, COUNT_KEY, ICON = "com_title", "com_desc", "com_count", "community"

    def __init__(self, master, app):
        super().__init__(master, fg_color="transparent")
        self.app = app
        self.client = CommunityClient(app._license)
        self._q: queue.Queue = queue.Queue()
        self._items: list[dict] = []          # meta các bài đã tải (theo thứ tự hiện)
        self._liked: set[int] = set()
        self._page = 0
        self._pages = 0
        self._total = 0
        self._loading = False
        self._error: str | None = None
        self._selected: dict | None = None
        self._events: dict[int, list] = {}    # id → events đã lấy (nghe thử)
        self._busy_ids: set[int] = set()      # đang tải về / thích
        self._message: tuple[str, str] | None = None  # (kind, text) ở khung chi tiết
        self._previewing: int | None = None
        self._pending_preview: int | None = None  # đã bấm Nghe thử, đang lấy nốt từ máy chủ
        self._preview_done = False
        self._loaded_once = False
        self._search_job = None
        sort = app.settings.get(self.PAGE + "_sort")
        self.v_sort = tk.StringVar(value=t("com_sort_" + (sort if sort in SORTS else "new")))

        self.grid_columnconfigure(0, weight=5, uniform="com")
        self.grid_columnconfigure(1, weight=6, uniform="com")
        self.grid_rowconfigure(1, weight=1)
        self._build()
        self.after(POLL_MS, self._poll)

    # ------------------------------------------------------------ dựng giao diện

    def _build(self):
        app = self.app
        head = app._page_header(self, t(self.TITLE_KEY), t(self.DESC_KEY), self.ICON)
        head.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 14))
        self._count_label = head.sub
        self._build_tools(head.tools)
        app._ghost_button(head.tools, t("com_open_web"), lambda: app._open_url(self.client.web_url), "link",
                          height=36).pack(side="left", padx=4)
        app._ghost_button(head.tools, "" if icon("refresh") else "⟳", self.reload, "refresh",
                          width=36, height=36).pack(side="left", padx=(4, 0))

        # --- danh sách ---
        left = app._card(self)
        left.grid(row=1, column=0, sticky="nsew", padx=(0, 16))
        left.grid_columnconfigure(0, weight=1)
        left.grid_rowconfigure(2, weight=1)
        search = ctk.CTkFrame(left, fg_color=C["card2"], corner_radius=10, border_width=1, border_color=C["border"])
        search.grid(row=0, column=0, sticky="ew", padx=14, pady=(14, 8))
        search.grid_columnconfigure(1, weight=1)
        img = icon("search", 15, C["muted"])
        ctk.CTkLabel(search, text="" if img else "⌕", image=img, width=18, text_color=C["muted"]).grid(
            row=0, column=0, padx=(12, 0))
        self._search = ctk.CTkEntry(search, placeholder_text=t("com_search"), height=34,
                                    corner_radius=8, border_width=0, font=font(13), fg_color=C["card2"],
                                    text_color=C["text"], placeholder_text_color=C["muted"])
        self._search.grid(row=0, column=1, sticky="ew", padx=(4, 6), pady=2)
        self._search.bind("<KeyRelease>", self._on_search_key)
        self._search.bind("<Return>", lambda _e: self.reload())
        Segmented(left, values=[t("com_sort_" + s) for s in SORTS], variable=self.v_sort, height=30,
                  command=lambda _v: self._on_sort()).grid(row=1, column=0, sticky="w", padx=14, pady=(0, 8))
        self._list = SongList(left, on_select=self._select, covers=cover_cache.get_cache(app._license))
        self._list.grid(row=2, column=0, sticky="nsew", padx=(8, 4))
        self._more_btn = app._ghost_button(left, t("com_more"), self._load_more, "next", height=32)
        self._list_status = ctk.CTkLabel(left, text="", font=font(12), text_color=C["muted"], wraplength=300)
        self._list_status.grid(row=4, column=0, sticky="ew", padx=14, pady=(4, 10))

        # --- chi tiết ---
        card = app._card(self)
        card.grid(row=1, column=1, sticky="nsew")
        card.grid_columnconfigure(0, weight=1)
        self._detail = card
        top = ctk.CTkFrame(card, fg_color="transparent")
        top.grid(row=0, column=0, sticky="ew", padx=22, pady=(18, 0))
        top.grid_columnconfigure(1, weight=1)
        art = icon(self.ICON, 24, C["accent"])
        ctk.CTkLabel(top, text="" if art else "✦", image=art, width=50, height=50, corner_radius=14,
                     fg_color=C["accent_soft"], font=font(24, "bold"), text_color=C["accent"]).grid(
            row=0, column=0, rowspan=2, sticky="w", padx=(0, 14))
        self._title = ctk.CTkLabel(top, text=t("com_none_selected"), font=font(17, "bold"), text_color=C["text"],
                                   wraplength=320, justify="left", anchor="w")
        self._title.grid(row=0, column=1, sticky="sw")
        self._meta = ctk.CTkLabel(top, text="", font=font(12), text_color=C["muted"], anchor="w", justify="left",
                                  wraplength=320)
        self._meta.grid(row=1, column=1, sticky="nw")
        self._desc = ctk.CTkTextbox(card, height=64, font=font(12), fg_color=C["card2"], text_color=C["text"],
                                    corner_radius=10, border_width=0, wrap="word", activate_scrollbars=True)
        self._desc.grid(row=1, column=0, sticky="ew", padx=22, pady=(12, 0))

        stage = ctk.CTkFrame(card, fg_color=C["stage"], corner_radius=14, border_width=1, border_color=C["border"])
        stage.grid(row=2, column=0, sticky="ew", padx=22, pady=(12, 0))
        stage.grid_columnconfigure(0, weight=1)
        self._grid = KeyGrid(stage, size=42, on_press=self._tap, bg=C["stage"])
        self._grid.grid(row=0, column=0, pady=6)

        row1 = ctk.CTkFrame(card, fg_color="transparent")
        row1.grid(row=3, column=0, sticky="ew", padx=22, pady=(12, 0))
        row1.grid_columnconfigure((0, 1), weight=1, uniform="cb")
        self._dl_btn = app._primary_button(row1, t("com_download"), self._download, "download", height=42,
                                           font=font(13, "bold"))
        self._dl_btn.grid(row=0, column=0, sticky="ew", padx=(0, 5))
        self._preview_btn = app._outline_button(row1, t("preview"), self._toggle_preview, C["accent"], "preview")
        self._preview_btn.grid(row=0, column=1, sticky="ew", padx=(5, 0))

        row2 = ctk.CTkFrame(card, fg_color="transparent")
        row2.grid(row=4, column=0, sticky="ew", padx=22, pady=(8, 0))
        self._like_btn = app._ghost_button(row2, t("com_like"), self._toggle_like, "heart", width=110)
        self._like_btn.pack(side="left", padx=(0, 6))
        self._web_btn = app._ghost_button(row2, t("com_view_web"), self._open_on_web, "link")
        self._web_btn.pack(side="left", padx=(0, 6))
        self._report_btn = app._ghost_button(row2, t("com_report"), self._report, "flag", icon_color=C["danger"],
                                             hover_color=C["danger_soft"])
        self._report_btn.configure(text_color=C["danger"])
        self._report_btn.pack(side="right")

        self._extra = ctk.CTkFrame(card, fg_color="transparent")  # chỗ lớp con thêm (trạng thái đơn mua…)
        self._extra.grid(row=5, column=0, sticky="ew", padx=22)
        self._extra.grid_columnconfigure(0, weight=1)
        self._msg = ctk.CTkLabel(card, text="", font=font(12), wraplength=360, justify="left", anchor="w")
        self._msg.grid(row=6, column=0, sticky="ew", padx=24, pady=(10, 12))
        card.bind("<Configure>", self._rewrap, add="+")
        self._render_list()
        self._render_detail()

    def _build_tools(self, tools):
        """Nút trên tiêu đề trang (trước «Trang web» và «Tải lại»)."""
        self.app._primary_button(tools, t("com_upload"), self.upload_from_file, "upload", height=36,
                                 font=font(13, "bold")).pack(side="left", padx=4)

    def _rewrap(self, ev):
        width = max(ev.width - 44 - 64, 160)
        self._title.configure(wraplength=width)
        self._meta.configure(wraplength=width)
        self._msg.configure(wraplength=max(ev.width - 48, 200))

    # ------------------------------------------------------------ vòng đời trang

    def on_show(self):
        if not self._loaded_once:
            self._loaded_once = True
            self.reload()

    def on_hide(self):
        self._pending_preview = None  # nốt về sau khi đã rời trang → không tự phát nữa
        self.stop_preview()

    @property
    def previewing(self) -> bool:
        return self._previewing is not None

    # ------------------------------------------------------------ luồng phụ

    def _run(self, kind: str, fn, *args):
        def work():
            try:
                self._q.put((kind, fn(*args), None))
            except Exception as exc:  # CommunityError hoặc lỗi bất ngờ → hiện thông báo
                self._q.put((kind, None, exc))
        threading.Thread(target=work, daemon=True).start()

    def _poll(self):
        try:
            while True:
                kind, data, exc = self._q.get_nowait()
                getattr(self, "_on_" + kind)(data, exc)
        except queue.Empty:
            pass
        if self._previewing is not None and self._preview_done:
            self._preview_finished()
        self.after(POLL_MS, self._poll)

    # ------------------------------------------------------------ danh sách

    def _sort_key(self) -> str:
        label = self.v_sort.get()
        return next((s for s in SORTS if t("com_sort_" + s) == label), "new")

    def _on_sort(self):
        self.app.settings[self.PAGE + "_sort"] = self._sort_key()
        self.reload()

    def _on_search_key(self, _ev=None):
        if self._search_job is not None:
            self.after_cancel(self._search_job)
        self._search_job = self.after(450, self.reload)

    def reload(self):
        self._search_job = None
        self._fetch(1)

    def _load_more(self):
        if not self._loading and self._page < self._pages:
            self._fetch(self._page + 1)

    def _fetch(self, page: int):
        self._loading = True
        self._error = None
        self._render_list()
        query, sort = self._search.get().strip(), self._sort_key()

        def work():
            res = self.client.search(query, sort, page, self.PRICE)
            # Máy chủ cũ (chưa có chợ sheet) bỏ qua tham số price → tự lọc lại theo giá ở đây
            paid = self.PRICE == "paid"
            res["items"] = [it for it in res.get("items", []) if bool(it.get("price")) == paid]
            ids = [it["id"] for it in res.get("items", [])]
            try:
                res["liked"] = sorted(self.client.liked(ids))
            except CommunityError:
                res["liked"] = []
            res.update(self._list_extra(ids, page))
            res["request"] = (query, sort, page)
            return res
        self._run("list", work)

    def _list_extra(self, ids: list, page: int) -> dict:
        """Chạy ở luồng phụ cùng lúc tải danh sách — lớp con lấy thêm dữ liệu (vd đơn đã mua)."""
        return {}

    def _apply_list_extra(self, res: dict, page: int):
        """Luồng giao diện: nhận dữ liệu của _list_extra."""

    def _on_list(self, res, exc):
        if exc is not None:
            self._loading = False
            self._error = error_text(exc)
            self._render_list()
            return
        query, sort, page = res["request"]
        if (query, sort) != (self._search.get().strip(), self._sort_key()):
            return  # người dùng đã gõ / đổi kiểu xếp tiếp → chờ kết quả lần sau
        self._loading = False
        items = res.get("items", [])
        self._items = items if page == 1 else self._items + [i for i in items
                                                              if i["id"] not in {x["id"] for x in self._items}]
        self._liked = set(res["liked"]) | (self._liked if page > 1 else set())
        self._page, self._pages, self._total = res.get("page", 1), res.get("pages", 1), res.get("total", 0)
        self._apply_list_extra(res, page)
        if self._selected is not None:
            self._selected = next((i for i in self._items if i["id"] == self._selected["id"]), self._selected)
        elif self._items:
            self._selected = self._items[0]
        self._render_list()
        self._render_detail()

    def _row_meta(self, it: dict) -> str:
        parts = [f"♥ {it['likes']}", f"⬇ {it['downloads']}", fmt_time(it["duration"])]
        parts.append(it["artist"] or "@" + it["uploader"])
        return "  ·  ".join(parts)

    def _render_list(self):
        self._list.set_items([{"path": f"c:{it['id']}", "title": it["title"], "meta": self._row_meta(it),
                               "cover": cover_cache.community_ref(it["id"])} for it in self._items])
        self._list.set_selected(f"c:{self._selected['id']}" if self._selected else None, reveal=False)
        empty = t("com_loading") if self._loading else (self._error or t("com_empty"))
        self._list.set_empty_text(empty)
        self._count_label.configure(text=t(self.COUNT_KEY, n=self._total) if self._total else "")
        if self._page < self._pages and not self._loading:
            self._more_btn.grid(row=3, column=0, sticky="ew", padx=14, pady=(6, 0))
        else:
            self._more_btn.grid_forget()
        status = self._error if (self._error and self._items) else (t("com_loading") if self._loading and
                                                                    self._items else "")
        self._list_status.configure(text=status, text_color=C["danger"] if self._error else C["muted"])

    def _select(self, path: str):
        try:
            sid = int(path.split(":", 1)[1])
        except (IndexError, ValueError):
            return
        if self._selected and self._selected["id"] == sid:
            return
        self.stop_preview()
        self._pending_preview = None
        self._selected = next((i for i in self._items if i["id"] == sid), None)
        self._message = None
        self._list.set_selected(path, reveal=False)
        self._render_detail()

    # ------------------------------------------------------------ chi tiết

    def _downloaded_path(self, sid: int) -> Path | None:
        for song in self.app._songs:
            if song.get("community_id") == sid:
                return Path(song["path"])
        return None

    def _render_detail(self):
        s = self._selected
        app = self.app
        self._desc.configure(state="normal")
        self._desc.delete("1.0", "end")
        if s is None:
            self._title.configure(text=t("com_none_selected"))
            self._meta.configure(text=t("com_hint"))
            self._desc.grid_remove()
        else:
            self._title.configure(text=s["title"])
            who = t("com_by", u=s["uploader"])
            parts = [s["artist"], who] if s["artist"] else [who]
            parts += [fmt_date(s["created_at"]), t("notes_count", n=s["notes"]), fmt_time(s["duration"]),
                      f"♥ {s['likes']}", f"⬇ {s['downloads']}"]
            self._meta.configure(text="  ·  ".join(p for p in parts if p))
            if s["description"]:
                self._desc.insert("1.0", s["description"])
                self._desc.grid()
            else:
                self._desc.grid_remove()
        self._desc.configure(state="disabled")

        has = s is not None
        busy = has and s["id"] in self._busy_ids
        local = self._downloaded_path(s["id"]) if has else None
        dl_text = t("com_open_library") if local else t("com_download")
        self._dl_btn.configure(text=dl_text, state="normal" if has and not busy else "disabled",
                               fg_color=C["primary"] if has and not busy else C["card2"],
                               image=icon("library" if local else "download", 15,
                                          C["on_primary"] if has and not busy else C["muted"]))
        can_preview = has and not app._instrument.error
        playing = has and self._previewing == s["id"]
        self._preview_btn.configure(text=t("stop") if playing else t("preview"),
                                    state="normal" if can_preview else "disabled",
                                    border_color=C["accent"] if can_preview else C["border"],
                                    image=icon("stop" if playing else "preview", 15,
                                               C["accent"] if can_preview else C["muted"]))
        liked = has and s["id"] in self._liked
        self._like_btn.configure(text=t("com_liked") if liked else t("com_like"),
                                 state="normal" if has and not busy else "disabled",
                                 text_color=C["accent"] if liked else C["text"],
                                 image=icon("heart_fill" if liked else "heart", 15,
                                            C["accent"] if liked else C["muted"]))
        for btn in (self._web_btn, self._report_btn):
            btn.configure(state="normal" if has else "disabled")
        self._render_extra(s)
        kind, text = self._message or ("", "")
        self._msg.configure(text=text, text_color={"ok": C["success"], "err": C["danger"]}.get(kind, C["muted"]))

    def _render_extra(self, s: dict | None):
        """Lớp con vẽ thêm vào khung self._extra / sửa nút sau khi _render_detail dựng xong."""

    def _say(self, kind: str, text: str):
        self._message = (kind, text)
        self._render_detail()

    def _open_on_web(self):
        if self._selected:
            self.app._open_url(self.client.sheet_url(self._selected["id"]))

    # ------------------------------------------------------------ tải về

    def _download(self):
        s = self._selected
        if s is None:
            return
        local = self._downloaded_path(s["id"])
        if local is not None:
            self.app._show_page("library")
            self.app._load_library(select=str(local))
            return
        self._busy_ids.add(s["id"])
        self._say("", t("com_downloading"))
        self._run("downloaded", lambda: (s, self._download_job(s)))

    def _download_job(self, s: dict) -> Path:
        """Luồng phụ: tải sheet về thư mục thư viện."""
        return self.client.download(s["id"], app_config.SHEETS_DIR)

    def _on_downloaded(self, data, exc):
        if exc is not None:
            self._busy_ids.clear()
            self._say("err", error_text(exc))
            return
        s, path = data
        self._busy_ids.discard(s["id"])
        s["downloads"] += 1
        if s["id"] in self._liked:  # đã thích trên cộng đồng → đánh dấu Yêu thích ở Thư viện
            self.app._collections.set_favorite(path, True)
        self.app._load_library()
        self._render_list()
        self._say("ok", t("com_downloaded", name=path.stem))

    # ------------------------------------------------------------ thích / báo cáo

    def _toggle_like(self):
        s = self._selected
        if s is None:
            return
        if not self.app._license.logged_in:
            self._ask_login(t("com_login_like"))
            return
        on = s["id"] not in self._liked
        self._busy_ids.add(s["id"])
        self._render_detail()
        self._run("liked", lambda: (s, self.client.like(s["id"], on)))

    def _on_liked(self, data, exc):
        if exc is not None:
            self._busy_ids.clear()
            self._say("err", error_text(exc))
            return
        s, res = data
        self._busy_ids.discard(s["id"])
        s["likes"] = res.get("likes", s["likes"])
        if res.get("liked"):
            self._liked.add(s["id"])
        else:
            self._liked.discard(s["id"])
        local = self._downloaded_path(s["id"])
        if local is not None:  # bài đã có trong Thư viện → Yêu thích đi theo nút thích
            self.app._collections.set_favorite(local, bool(res.get("liked")))
            self.app._after_collections_changed()
        self._message = None
        self._render_list()
        self._render_detail()

    def mark_liked(self, sid: int, on: bool, likes: int | None = None):
        """Thư viện bấm Yêu thích bài tải từ cộng đồng → cập nhật nút thích ở đây."""
        (self._liked.add if on else self._liked.discard)(sid)
        for it in self._items:
            if it["id"] == sid and likes is not None:
                it["likes"] = likes
        self._render_list()
        self._render_detail()

    def _report(self):
        s = self._selected
        if s is None:
            return
        if not self.app._license.logged_in:
            self._ask_login(t("com_login_report"))
            return
        ReportDialog(self, s, self._send_report)

    def _send_report(self, s: dict, reason: str, note: str):
        self._say("", t("com_sending"))
        self._run("reported", lambda: self.client.report(s["id"], reason, note))

    def _on_reported(self, _data, exc):
        if exc is not None:
            self._say("err", error_text(exc))
        else:
            self._say("ok", t("com_reported"))

    def _ask_login(self, why: str):
        if messagebox.askyesno(t("com_login_title"), why + "\n\n" + t("com_login_go")):
            self.app._show_page("account")

    # ------------------------------------------------------------ nghe thử

    def _tap(self, key: str):
        inst = self.app._instrument
        if self.app._play_mode == "game":
            return
        if inst.ready:
            inst.play_key(key)
        elif not inst.error:
            threading.Thread(target=inst.prepare, daemon=True).start()
        self._grid.tap(key)

    def _toggle_preview(self):
        s = self._selected
        if s is None:
            return
        if self._previewing is not None:
            self.stop_preview()
            return
        if self.app._playing or self.app._editor.playing:
            player.stop()  # đang phát ở thư viện / sửa nốt → dừng trước
            self.app._editor.stop_play()
            self.after(250, self._toggle_preview)
            return
        events = self._events.get(s["id"])
        if events is None:
            self._pending_preview = s["id"]
            self._say("", t("com_loading"))
            self._run("events", lambda: (s, self._detail_job(s)))
            return
        self._start_preview(s, events)

    def _detail_job(self, s: dict) -> dict:
        """Luồng phụ: lấy nốt để nghe thử."""
        return self.client.detail(s["id"])

    def _on_events(self, data, exc):
        pending, self._pending_preview = self._pending_preview, None
        if exc is not None:
            self._say("err", error_text(exc))
            return
        s, detail = data
        events = events_to_sheet(s, detail.get("events", []))["events"]
        self._events[s["id"]] = events
        self._message = None
        # Chỉ phát nếu vẫn đang chờ đúng bài này, vẫn ở trang Cộng đồng, và không có gì khác đang phát
        # (thư viện đang gửi phím vào Sky mà chen play_sheet thứ 2 thì đổi tốc độ / tiến độ của bài kia)
        if (pending == s["id"] and self._selected is not None and self._selected["id"] == s["id"]
                and self._previewing is None and self.app._page == self.PAGE
                and not self.app._playing and not self.app._editor.playing):
            self._start_preview(self._selected, events)
        else:
            self._render_detail()

    def _start_preview(self, s: dict, events: list):
        inst = self.app._instrument
        self._previewing = s["id"]
        self._preview_done = False
        player.reset_stop()

        def on_event(kind, data):
            if kind in ("down", "up"):
                self._q.put(("grid", (kind, data), None))

        def run():
            try:
                if inst.ready or inst.prepare():
                    player.play_sheet(events, on_event=on_event, press=inst.play_key, release=lambda _k: None)
            except Exception:
                pass
            finally:
                self._preview_done = True
        threading.Thread(target=run, daemon=True).start()
        self._render_detail()

    def _on_grid(self, data, _exc):
        kind, key = data
        if self._previewing is None:
            return
        (self._grid.press if kind == "down" else self._grid.release)(key)

    def stop_preview(self):
        if self._previewing is not None:
            player.stop()
            self.app._instrument.stop_all()

    def _preview_finished(self):
        self._previewing = None
        self._preview_done = False
        self._grid.clear()
        self._render_detail()

    # ------------------------------------------------------------ đăng bài

    def upload_from_file(self):
        """Nút «Đăng sheet»: chọn file sheet (mặc định trong thư mục sheets/) rồi mở hộp thoại đăng."""
        if not self.app._license.logged_in:
            self._ask_login(t("com_login_upload"))
            return
        path = filedialog.askopenfilename(title=t("com_upload"), initialdir=str(app_config.SHEETS_DIR),
                                          filetypes=[("Sheet", "*.json *.txt"), ("*", "*.*")])
        if path:
            self.open_upload(Path(path))

    def open_upload(self, path: Path):
        if not self.app._license.logged_in:
            self._ask_login(t("com_login_upload"))
            return
        UploadDialog(self.app, self.client, Path(path), self._on_uploaded_ui)

    def _on_uploaded_ui(self, meta: dict):
        self._loaded_once = True
        self._search.delete(0, "end")
        self.v_sort.set(t("com_sort_new"))
        self._selected = meta
        self.app._show_page("community")
        self.reload()
        self._say("ok", t("com_uploaded", name=meta["title"]))


class _Dialog(ctk.CTkToplevel):
    """Hộp thoại nhỏ dùng chung: modal, giữa cửa sổ chính, ESC = đóng."""

    def __init__(self, master, title: str, width: int = 460):
        super().__init__(master, fg_color=C["card"])
        self.title(title)
        self.resizable(False, False)
        self.transient(master.winfo_toplevel())
        self.grid_columnconfigure(0, weight=1)
        self.bind("<Escape>", lambda _e: self.destroy())
        self._dlg_w = width
        self.after(10, self._center)

    def _center(self):
        try:
            self.update_idletasks()
            root = self.master.winfo_toplevel()
            x = root.winfo_rootx() + (root.winfo_width() - self._dlg_w) // 2
            y = root.winfo_rooty() + 90
            self.geometry(f"+{max(x, 0)}+{max(y, 0)}")
            self.grab_set()
            self.focus_force()
        except tk.TclError:
            pass

    def label(self, row: int, text: str, pady=(12, 4)):
        ctk.CTkLabel(self, text=text, font=font(13, "bold"), text_color=C["text"], anchor="w").grid(
            row=row, column=0, sticky="ew", padx=22, pady=pady)

    def entry(self, row: int, value: str = "", limit: int = 100) -> ctk.CTkEntry:
        e = ctk.CTkEntry(self, width=self._dlg_w - 44, height=36, font=font(13), fg_color=C["card2"],
                         border_color=C["border"], text_color=C["text"])
        e.insert(0, value[:limit])
        e.grid(row=row, column=0, sticky="ew", padx=22)
        return e


class UploadDialog(_Dialog):
    """Đăng 1 file sheet lên cộng đồng: tên, ca sĩ, mô tả, xác nhận quyền chia sẻ."""

    def __init__(self, app, client: CommunityClient, path: Path, on_done):
        super().__init__(app, t("com_upload_title"))
        self.app, self.client, self.path, self.on_done = app, client, path, on_done
        self._q: queue.Queue = queue.Queue()
        ctk.CTkLabel(self, text=t("com_upload_title"), font=font(17, "bold"), text_color=C["text"], anchor="w").grid(
            row=0, column=0, sticky="ew", padx=22, pady=(20, 2))
        note = t("com_upload_file", name=path.name, user=app._license.username) + "\n" + (
            t("com_upload_sell_creator") if app._license.can_sell else t("com_upload_sell_no"))
        ctk.CTkLabel(self, text=note, font=font(12),
                     text_color=C["muted"], anchor="w", justify="left", wraplength=self._dlg_w - 44).grid(
            row=1, column=0, sticky="ew", padx=22)
        self.label(2, t("com_field_title"))
        self.e_title = self.entry(3, self._default_title())
        self.label(4, t("com_field_artist"))
        self.e_artist = self.entry(5, self._default_artist())
        self.label(6, t("com_field_desc"))
        self.e_desc = ctk.CTkTextbox(self, height=80, font=font(12), fg_color=C["card2"], border_width=1,
                                     border_color=C["border"], text_color=C["text"], wrap="word")
        self.e_desc.grid(row=7, column=0, sticky="ew", padx=22)
        self.v_rights = tk.BooleanVar(value=False)
        ctk.CTkCheckBox(self, text=t("com_rights"), variable=self.v_rights, font=font(12), text_color=C["text"],
                        fg_color=C["accent"], hover_color=C["accent_hover"], checkmark_color=C["on_accent"],
                        command=self._sync).grid(row=8, column=0, sticky="w", padx=22, pady=(14, 0))
        self._msg = ctk.CTkLabel(self, text="", font=font(12), text_color=C["danger"], anchor="w", justify="left",
                                 wraplength=self._dlg_w - 44)
        self._msg.grid(row=9, column=0, sticky="ew", padx=22, pady=(8, 0))
        btns = ctk.CTkFrame(self, fg_color="transparent")
        btns.grid(row=10, column=0, sticky="e", padx=22, pady=(10, 20))
        app._ghost_button(btns, t("cancel"), self.destroy).pack(side="left", padx=(0, 8))
        self._send_btn = app._primary_button(btns, t("com_upload_send"), self._submit, "upload", height=38)
        self._send_btn.pack(side="left")
        self._sync()
        self.after(100, lambda: self.e_title.focus_set())

    def _sheet(self) -> dict:
        try:
            import json
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(data, list):
                data = data[0] if data else {}
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError, UnicodeDecodeError):
            return {}

    def _default_title(self) -> str:
        data = self._sheet()
        return str(data.get("title") or data.get("name") or self.path.stem).replace("_", " ").strip()

    def _default_artist(self) -> str:
        data = self._sheet()
        return str(data.get("artist") or data.get("author") or "")

    def _sync(self):
        ok = self.v_rights.get()
        self._send_btn.configure(state="normal" if ok else "disabled", fg_color=C["primary"] if ok else C["card2"])

    def _submit(self):
        if not self.v_rights.get():
            return
        title, artist = self.e_title.get().strip(), self.e_artist.get().strip()
        desc = self.e_desc.get("1.0", "end").strip()
        if not title:
            self._msg.configure(text=t("com_err_bad_title"))
            return
        self._send_btn.configure(state="disabled", text=t("com_sending"))
        self._msg.configure(text="")

        def work():
            try:
                self._q.put((self.client.upload(self.path, title, artist, desc), None))
            except Exception as exc:
                self._q.put((None, exc))
        threading.Thread(target=work, daemon=True).start()
        self.after(POLL_MS, self._wait)

    def _wait(self):
        try:
            meta, exc = self._q.get_nowait()
        except queue.Empty:
            if self.winfo_exists():
                self.after(POLL_MS, self._wait)
            return
        if exc is not None:
            if not self.winfo_exists():
                return
            self._send_btn.configure(text=t("com_upload_send"))
            self._sync()
            self._msg.configure(text=error_text(exc))
            return
        self.destroy()
        self.on_done(meta)


class ReportDialog(_Dialog):
    def __init__(self, page: CommunityPage, sheet: dict, on_send):
        super().__init__(page.app, t("com_report_title"), width=420)
        self.sheet, self.on_send = sheet, on_send
        ctk.CTkLabel(self, text=t("com_report_title"), font=font(17, "bold"), text_color=C["text"], anchor="w").grid(
            row=0, column=0, sticky="ew", padx=22, pady=(20, 2))
        ctk.CTkLabel(self, text=sheet["title"], font=font(12), text_color=C["muted"], anchor="w").grid(
            row=1, column=0, sticky="ew", padx=22)
        self.v_reason = tk.StringVar(value=REPORT_REASONS[0])
        box = ctk.CTkFrame(self, fg_color="transparent")
        box.grid(row=2, column=0, sticky="ew", padx=22, pady=(12, 0))
        for i, r in enumerate(REPORT_REASONS):
            ctk.CTkRadioButton(box, text=t("com_reason_" + r), value=r, variable=self.v_reason, font=font(13),
                               text_color=C["text"], fg_color=C["accent"], hover_color=C["accent_hover"]).grid(
                row=i, column=0, sticky="w", pady=3)
        self.label(3, t("com_report_note"))
        self.e_note = self.entry(4, "", 300)
        btns = ctk.CTkFrame(self, fg_color="transparent")
        btns.grid(row=5, column=0, sticky="e", padx=22, pady=(16, 20))
        page.app._ghost_button(btns, t("cancel"), self.destroy).pack(side="left", padx=(0, 8))
        page.app._primary_button(btns, t("com_report_send"), self._submit_report, "flag", height=38).pack(side="left")

    def _submit_report(self):
        reason, note = self.v_reason.get(), self.e_note.get().strip()[:300]
        self.destroy()
        self.on_send(self.sheet, reason, note)

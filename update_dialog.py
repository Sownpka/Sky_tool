"""
update_dialog.py
----------------
Hộp thoại "Có bản cập nhật" (CustomTkinter): ghi chú bản mới, tải có thanh tiến trình, rồi chạy trình
cài đặt và đóng app (updater.py lo kiểm tra / tải / xác minh / chạy trình cài).

Tải ở luồng phụ → hàng đợi riêng của hộp thoại → _poll() cập nhật giao diện (Tk chỉ gọi từ luồng chính).
Bản bắt buộc (info.required): không có "Để sau" — chỉ cập nhật hoặc thoát app (huỷ thoát thì hộp thoại ở lại).
App chỉ mở hộp thoại khi KHÔNG đang phát vào game (hộp thoại giành focus khỏi Sky) — gui._on_update_checked.
"""

import queue
import threading

import customtkinter as ctk

import i18n
import updater
from i18n import t
from ui_common import C, font, icon

POLL_MS = 50


def error_text(code: str) -> str:
    key = f"update_err_{code}"
    return t(key) if key in i18n.STRINGS else t("update_err_unknown", code=code)


class UpdateDialog(ctk.CTkToplevel):
    def __init__(self, app, upd: updater.Updater, info: updater.UpdateInfo):
        super().__init__(app, fg_color=C["bg"])
        self.app = app
        self.updater = upd
        self.info = info
        self._queue: queue.Queue = queue.Queue()
        self._cancel: threading.Event | None = None
        self._busy = False  # đang tải / đang mở trình cài

        self.title(t("update_title"))
        self.resizable(False, False)
        self.transient(app)
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.grid_columnconfigure(0, weight=1)
        self._build()
        self._place_over(app)
        self.after(150, self._grab)
        self.after(POLL_MS, self._poll)

    # ------------------------------------------------------------------ dựng

    def _build(self):
        info = self.info
        head = ctk.CTkFrame(self, fg_color="transparent")
        head.grid(row=0, column=0, sticky="ew", padx=24, pady=(22, 6))
        head.grid_columnconfigure(1, weight=1)
        badge = ctk.CTkLabel(head, text="", image=icon("update", 22, C["accent"]), width=44, height=44,
                             corner_radius=12, fg_color=C["accent_soft"])
        badge.grid(row=0, column=0, rowspan=2, padx=(0, 14))
        ctk.CTkLabel(head, text=t("update_available", new=info.version), font=font(17, "bold"),
                     text_color=C["text"], anchor="w").grid(row=0, column=1, sticky="w")
        ctk.CTkLabel(head, text=t("update_current", cur=self.updater.current_version), font=font(12),
                     text_color=C["muted"], anchor="w").grid(row=1, column=1, sticky="w")

        row = 1
        if info.required:
            ctk.CTkLabel(self, text=t("update_required"), font=font(12, "bold"), text_color=C["danger"],
                         fg_color=C["danger_soft"], corner_radius=8, wraplength=420, justify="left",
                         anchor="w").grid(row=row, column=0, sticky="ew", padx=24, pady=(8, 0), ipadx=10, ipady=6)
            row += 1

        notes = info.notes_for(i18n.get_language())
        if notes:
            ctk.CTkLabel(self, text=t("update_notes").upper(), font=font(11, "bold"), text_color=C["muted"],
                         anchor="w").grid(row=row, column=0, sticky="w", padx=26, pady=(14, 4))
            box = ctk.CTkTextbox(self, width=440, height=min(60 + 18 * notes.count("\n"), 190), font=font(13),
                                 fg_color=C["card"], border_width=1, border_color=C["border"],
                                 text_color=C["text"], corner_radius=10, wrap="word")
            box.insert("1.0", notes)
            box.configure(state="disabled")
            box.grid(row=row + 1, column=0, sticky="ew", padx=24)
            row += 2

        if not self.updater.can_install:
            ctk.CTkLabel(self, text=t("update_portable"), font=font(12), text_color=C["muted"], wraplength=440,
                         justify="left", anchor="w").grid(row=row, column=0, sticky="ew", padx=26, pady=(12, 0))
            row += 1

        self._progress = ctk.CTkProgressBar(self, height=8, corner_radius=4, progress_color=C["accent"],
                                            fg_color=C["card2"])
        self._progress.set(0)
        self._progress_row = row
        self._status = ctk.CTkLabel(self, text="", font=font(12), text_color=C["muted"], wraplength=440,
                                    justify="left", anchor="w")
        self._status.grid(row=row + 1, column=0, sticky="ew", padx=26, pady=(8, 0))
        self._status.grid_remove()  # chỉ hiện khi có chữ (_set_status)

        btns = ctk.CTkFrame(self, fg_color="transparent")
        btns.grid(row=row + 2, column=0, sticky="e", padx=24, pady=(12, 20))
        self._secondary = ctk.CTkButton(
            btns, text=t("update_quit" if info.required else "update_later"), width=110, height=38,
            corner_radius=10, font=font(13), fg_color="transparent", border_width=1, border_color=C["border"],
            text_color=C["text"], hover_color=C["card2"], command=self._on_secondary)
        self._secondary.grid(row=0, column=0, padx=(0, 10))
        primary_text = t("update_now") if self.updater.can_install else t("update_get_installer")
        self._primary = ctk.CTkButton(
            btns, text=primary_text, image=icon("download", 16, C["on_primary"]), compound="left", width=160,
            height=38, corner_radius=10, font=font(13, "bold"), fg_color=C["primary"], hover_color=C["primary_hover"],
            text_color=C["on_primary"], command=self._on_primary)
        self._primary.grid(row=0, column=1)

    def _place_over(self, app):
        self.update_idletasks()
        w, h = self.winfo_reqwidth(), self.winfo_reqheight()
        x = app.winfo_rootx() + max((app.winfo_width() - w) // 2, 0)
        y = app.winfo_rooty() + max((app.winfo_height() - h) // 3, 0)
        self.geometry(f"+{x}+{y}")

    def _grab(self):
        try:
            self.grab_set()  # chặn thao tác cửa sổ chính khi đang hỏi / đang tải
            self.focus_force()
        except Exception:  # cửa sổ chưa hiện xong → bỏ qua, không bắt buộc
            pass

    # -------------------------------------------------------------- thao tác

    def _on_primary(self):
        if self._busy:
            return
        if not self.updater.can_install:
            self.app.open_url(self.info.url)  # bản rời / chạy source → tải trình cài bằng trình duyệt
            if not self.info.required:  # bản bắt buộc: giữ hộp thoại tới khi cài bản mới hoặc thoát app
                self._close()
            return
        if not self.app.prepare_for_update():
            return  # người dùng huỷ để lưu bài đang sửa
        self._start_download()

    def _on_secondary(self):
        if self._busy:
            if self._cancel is not None:
                self._cancel.set()  # đang tải → nút này là "Huỷ"
            return
        if self.info.required:
            # Thoát app (đóng luôn hộp thoại). Người dùng huỷ để lưu bài → hộp thoại vẫn ở lại, không bỏ qua được
            try:
                self.grab_release()  # để hộp thoại "lưu bài?" của trình Sửa nốt bấm được
            except Exception:
                pass
            if not self.app.request_quit() and self.winfo_exists():
                self._grab()
        else:
            self.app.snooze_update(self.info.version)
            self._close()

    def _on_close(self):
        self._on_secondary()

    def _close(self):
        try:
            self.grab_release()
        except Exception:
            pass
        self.destroy()

    # ------------------------------------------------------------------ tải

    def _start_download(self):
        self._busy = True
        self._cancel = threading.Event()
        self._primary.configure(state="disabled")
        self._secondary.configure(text=t("update_cancel"))
        self._progress.grid(row=self._progress_row, column=0, sticky="ew", padx=26, pady=(14, 0))
        self._progress.set(0)
        self._set_status(t("update_downloading", done="0.0", total=f"{self.info.size / 1048576:.1f}"))
        cancel = self._cancel

        def run():
            try:
                path = self.updater.download(self.info, lambda d, n: self._queue.put(("progress", d, n)), cancel)
            except updater.UpdateError as exc:
                self._queue.put(("fail", exc.code, None))
            else:
                self._queue.put(("done", path, None))

        threading.Thread(target=run, daemon=True).start()

    def _poll(self):
        if not self.winfo_exists():
            return
        latest = None
        try:
            while True:
                kind, a, b = self._queue.get_nowait()
                if kind == "progress":
                    latest = (a, b)
                elif kind == "done":
                    latest = None  # đã tải xong → đừng vẽ đè dòng "Đang mở trình cài đặt"
                    self._on_downloaded(a)
                elif kind == "fail":
                    latest = None
                    self._on_failed(a)
        except queue.Empty:
            pass
        if latest and self._busy:
            done, total = latest
            self._progress.set(done / total if total else 0)
            self._set_status(t("update_downloading", done=f"{done / 1048576:.1f}", total=f"{total / 1048576:.1f}"))
        if self.winfo_exists():
            self.after(POLL_MS, self._poll)

    def _on_downloaded(self, path):
        self._progress.set(1)
        self._set_status(t("update_starting"))
        self._secondary.configure(state="disabled")
        try:
            self.updater.install(self.info, path, i18n.get_language())
        except updater.UpdateError as exc:
            self._secondary.configure(state="normal")
            self._on_failed(exc.code)
            return
        # Trình cài đặt chờ app đóng hẳn rồi mới cài → đóng app ngay (đã hỏi lưu bài trước khi tải)
        self.after(400, self.app.quit_for_update)

    def _on_failed(self, code: str):
        self._busy = False
        self._cancel = None
        self._progress.grid_forget()
        self._primary.configure(state="normal", text=t("update_retry"))
        self._secondary.configure(text=t("update_quit" if self.info.required else "update_later"))
        self._set_status("" if code == "cancelled" else error_text(code), error=code != "cancelled")

    def _set_status(self, text: str, error: bool = False):
        self._status.configure(text=text, text_color=C["danger"] if error else C["muted"])
        if text:
            self._status.grid()
        else:
            self._status.grid_remove()

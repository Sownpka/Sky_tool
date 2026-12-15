"""
bug_report_page.py
------------------
Trang «Báo lỗi»: mô tả + ảnh / video đính kèm + cách liên hệ (tuỳ chọn), gửi về máy chủ (bug_report.py). Cùng tính
năng với #/report trên web. Mở được cả khi chưa đăng nhập; lối vào ở cuối thanh bên (gui._build_sidebar).

Nội dung đang gõ giữ trên app._bug_draft để không mất khi dựng lại giao diện (đổi cỡ, giao diện tối...).
Gửi ở luồng phụ; luồng đó chỉ ghi vào self._box, vòng _wait() trên luồng giao diện đọc ra.
"""

import threading
from pathlib import Path
from tkinter import filedialog

import customtkinter as ctk

import app_config
import bug_report
from bug_report import BugReportClient
from community_client import CommunityError
from i18n import t
from ui_common import C, AutoScrollFrame, font, icon

POLL_MS = 100


def error_text(code: str) -> str:
    for prefix in ("bug_err_", "com_err_"):
        text = t(prefix + code)
        if text != prefix + code:
            return text
    return t("bug_err_unknown", code=code)


def fmt_size(size: int) -> str:
    return f"{size / 1048576:.1f} MB" if size >= 1048576 else f"{max(1, size // 1024)} KB"


class BugReportPage(AutoScrollFrame):
    def __init__(self, master, app):
        super().__init__(master)
        self.app = app
        self.client = BugReportClient(app._license)
        if not hasattr(app, "_bug_draft"):
            app._bug_draft = {"text": "", "contact": "", "files": []}
        self._draft = app._bug_draft
        self._box: dict | None = None  # đang gửi: {"progress", "result" | "error"}
        self.grid_columnconfigure(0, weight=1)
        app._page_header(self, t("bug_title"), t("bug_desc"), "bug").grid(row=0, column=0, sticky="ew", pady=(0, 18))
        self._card = app._card(self)
        self._card.grid(row=1, column=0, sticky="new")
        self._card.grid_columnconfigure(0, weight=1)
        self._build_form()

    def on_show(self):
        """Đăng nhập / đăng xuất từ lần mở trước → dòng «Gửi kèm» đổi theo."""
        if self._box is None and hasattr(self, "_meta") and self._meta.winfo_exists():
            self._meta.configure(text=self._meta_text())

    # ------------------------------------------------------------ dựng form

    def _clear(self):
        for child in self._card.winfo_children():
            child.destroy()

    def _field(self, row, text):
        ctk.CTkLabel(self._card, text=text, font=font(13, "bold"), text_color=C["text"], anchor="w").grid(
            row=row, column=0, sticky="w", padx=24, pady=(18, 4))

    def _hint(self, row, text):
        label = ctk.CTkLabel(self._card, text=text, font=font(12), text_color=C["muted"], wraplength=590,
                             justify="left", anchor="w")
        label.grid(row=row, column=0, sticky="w", padx=24, pady=(4, 0))
        return label

    def _meta_text(self) -> str:
        lic = self.app._license
        who = t("bug_meta_user", user=lic.username) if lic.logged_in else t("bug_meta_guest")
        return t("bug_meta", version=app_config.APP_VERSION, system=bug_report.system_info() or "-", who=who)

    def _build_form(self):
        self._clear()
        self._field(0, t("bug_field_text"))
        self._text = ctk.CTkTextbox(self._card, height=104, font=font(13), fg_color=C["card2"], border_width=1,
                                    border_color=C["border"], text_color=C["text"], wrap="word", corner_radius=10)
        self._text.grid(row=1, column=0, sticky="ew", padx=24)
        self._text.insert("1.0", self._draft["text"])
        self._text.bind("<KeyRelease>", lambda _e: self._save())
        self._hint(2, t("bug_text_hint"))

        self._field(3, t("bug_field_files"))
        row = ctk.CTkFrame(self._card, fg_color="transparent")
        row.grid(row=4, column=0, sticky="ew", padx=24)
        row.grid_columnconfigure(1, weight=1)
        self._add_btn = self.app._ghost_button(row, t("bug_add_files"), self._pick, "image", height=36)
        self._add_btn.grid(row=0, column=0, sticky="w")
        ctk.CTkLabel(row, text=t("bug_files_hint", n=bug_report.MAX_FILES, mb=bug_report.MAX_VIDEO // 1048576),
                     font=font(12), text_color=C["muted"], anchor="w", justify="left", wraplength=420).grid(
            row=0, column=1, sticky="w", padx=(12, 0))
        self._files = ctk.CTkFrame(self._card, fg_color="transparent", height=1)
        self._files.grid(row=5, column=0, sticky="ew", padx=24)
        self._files.grid_columnconfigure(0, weight=1)

        self._field(6, t("bug_field_contact"))
        self._contact = ctk.CTkEntry(self._card, height=38, font=font(13), fg_color=C["card2"], border_width=1,
                                     border_color=C["border"], text_color=C["text"],
                                     placeholder_text=t("bug_contact_placeholder"),
                                     placeholder_text_color=C["muted"])
        self._contact.grid(row=7, column=0, sticky="ew", padx=24)
        if self._draft["contact"]:
            self._contact.insert(0, self._draft["contact"])
        self._contact.bind("<KeyRelease>", lambda _e: self._save())

        self._meta = self._hint(8, self._meta_text())
        self._msg = ctk.CTkLabel(self._card, text="", font=font(13), text_color=C["danger"], wraplength=590,
                                 justify="left", anchor="w", height=1)
        self._msg.grid(row=9, column=0, sticky="w", padx=24, pady=(10, 0))
        btns = ctk.CTkFrame(self._card, fg_color="transparent")
        btns.grid(row=10, column=0, sticky="ew", padx=24, pady=(8, 24))
        btns.grid_columnconfigure(1, weight=1)
        self._send_btn = self.app._primary_button(btns, t("bug_send"), self._submit, "upload", width=150)
        self._send_btn.grid(row=0, column=0, sticky="w")
        self._bar = ctk.CTkProgressBar(btns, height=8, progress_color=C["accent"], fg_color=C["card2"])
        self._bar.set(0)
        self._render_files()

    def _save(self):
        self._draft["text"] = self._text.get("1.0", "end").strip()
        self._draft["contact"] = self._contact.get().strip()

    # ------------------------------------------------------------ file đính kèm

    def _pick(self):
        patterns = (" ".join("*" + e for e in exts) for exts in (bug_report.IMAGE_EXTS + bug_report.VIDEO_EXTS,
                                                                  bug_report.IMAGE_EXTS, bug_report.VIDEO_EXTS))
        both, images, videos = patterns
        paths = filedialog.askopenfilenames(title=t("bug_add_files"), filetypes=[
            (t("bug_type_both"), both), (t("bug_type_image"), images), (t("bug_type_video"), videos)])
        self.add_files(paths)

    def add_files(self, paths):
        self._msg.configure(text="")
        for path in map(Path, paths or ()):
            if path in self._draft["files"]:
                continue
            if len(self._draft["files"]) >= bug_report.MAX_FILES:
                self._msg.configure(text=error_text("bug_too_many_files"), text_color=C["danger"])
                break
            code = bug_report.check_file(path)
            if code:
                self._msg.configure(text=f"{path.name}: {error_text(code)}", text_color=C["danger"])
                continue
            self._draft["files"].append(path)
        self._render_files()

    def _remove_file(self, path: Path):
        if self._box is None and path in self._draft["files"]:
            self._draft["files"].remove(path)
            self._render_files()

    def _render_files(self):
        for child in self._files.winfo_children():
            child.destroy()
        for i, path in enumerate(self._draft["files"]):
            line = ctk.CTkFrame(self._files, fg_color=C["card2"], corner_radius=10)
            line.grid(row=i, column=0, sticky="ew", pady=(8, 0))
            line.grid_columnconfigure(1, weight=1)
            kind = "image" if bug_report.kind_of(path) == "image" else "video"
            ctk.CTkLabel(line, text="", image=icon(kind, 16, C["accent"])).grid(row=0, column=0, padx=(12, 8), pady=8)
            name = path.name if len(path.name) <= 60 else path.name[:40] + "…" + path.name[-16:]
            try:
                size = fmt_size(path.stat().st_size)
            except OSError:
                size = "?"
            ctk.CTkLabel(line, text=f"{name}   ({size})", font=font(12), text_color=C["text"], anchor="w").grid(
                row=0, column=1, sticky="w")
            self.app._ghost_button(line, t("bug_remove_file"), lambda p=path: self._remove_file(p), "delete", height=26,
                                   width=80, fg_color=C["card"], font=font(12)).grid(row=0, column=2, padx=8, pady=6)
        if not self._draft["files"]:
            self._files.configure(height=1)

    # ------------------------------------------------------------ gửi

    def _submit(self):
        if self._box is not None:
            return
        self._save()
        text = self._draft["text"]
        if len(text) < bug_report.MIN_DESCRIPTION:
            self._msg.configure(text=error_text("bug_too_short"), text_color=C["danger"])
            self._text.focus_set()
            return
        if len(text) > bug_report.MAX_DESCRIPTION:
            self._msg.configure(text=t("bug_err_too_long", n=bug_report.MAX_DESCRIPTION), text_color=C["danger"])
            return
        box = self._box = {"progress": 0.0}
        contact, files = self._draft["contact"], list(self._draft["files"])
        self._send_btn.configure(state="disabled", text=t("bug_sending"))
        self._add_btn.configure(state="disabled")
        self._msg.configure(text="")
        if files:
            self._bar.grid(row=0, column=1, sticky="ew", padx=(16, 0))

        def run():
            try:
                box["result"] = self.client.send(text, contact, files, lambda x: box.__setitem__("progress", x))
            except CommunityError as exc:
                box["error"] = exc.code
            except Exception as exc:  # không để luồng chết im lặng: nút gửi sẽ kẹt mãi
                box["error"] = type(exc).__name__

        threading.Thread(target=run, daemon=True).start()
        self.after(POLL_MS, self._wait)

    def _wait(self):
        box = self._box
        if box is None or not self.winfo_exists():
            return
        if "result" in box:
            self._box = None
            self._draft.update(text="", contact=self._draft["contact"], files=[])
            self._render_done(box["result"])
        elif "error" in box:
            self._box = None
            self._bar.grid_forget()
            self._send_btn.configure(state="normal", text=t("bug_send"))
            self._add_btn.configure(state="normal")
            self._msg.configure(text=error_text(box["error"]), text_color=C["danger"])
        else:
            self._bar.set(box["progress"])
            self.after(POLL_MS, self._wait)

    def _render_done(self, result: dict):
        self._clear()
        ctk.CTkLabel(self._card, text=t("bug_done_title", id=result["id"]), font=font(17, "bold"),
                     text_color=C["text"], anchor="w").grid(row=0, column=0, sticky="w", padx=24, pady=(24, 0))
        self._hint(1, t("bug_done_text"))
        if result["failed"]:
            lines = [t("bug_done_failed")] + [f"• {p.name}: {error_text(code)}" for p, code in result["failed"]]
            ctk.CTkLabel(self._card, text="\n".join(lines), font=font(12), text_color=C["danger"], anchor="w",
                         justify="left", wraplength=590).grid(row=2, column=0, sticky="w", padx=24, pady=(12, 0))
        self.app._ghost_button(self._card, t("bug_again"), self._build_form, "bug").grid(
            row=3, column=0, sticky="w", padx=24, pady=(16, 24))

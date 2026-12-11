"""
privacy_dialog.py
-----------------
Hiện Chính sách quyền riêng tư (PRIVACY.md đóng gói kèm app) trong một cửa sổ đọc được ngay,
không cần mạng hay trình xem Markdown. Chỉ hiện bản đúng ngôn ngữ đã chọn lúc cài
(đoạn giữa <!-- LANG:vi --> … <!-- /LANG:vi --> trong PRIVACY.md).
"""

import re
from pathlib import Path

import customtkinter as ctk

import app_config
import i18n
from i18n import t
from ui_common import C, font, icon

POLICY_FILE = "PRIVACY.md"


def policy_path() -> Path:
    """File đóng gói kèm exe (build.bat --include-data-files), chạy source thì nằm ở gốc repo."""
    return app_config.resource_path(POLICY_FILE)


def extract_section(markdown: str, lang: str) -> str:
    """Lấy phần của 1 ngôn ngữ; không có dấu LANG (file cũ / lỗi) thì trả cả file."""
    m = re.search(rf"<!--\s*LANG:{lang}\s*-->(.*?)<!--\s*/LANG:{lang}\s*-->", markdown, re.S)
    return m.group(1) if m else markdown


def to_plain(markdown: str) -> str:
    """Markdown đơn giản → chữ thường dễ đọc: bỏ chú thích HTML, #, **, `; gạch đầu dòng thành •."""
    text = re.sub(r"<!--.*?-->", "", markdown, flags=re.S)
    lines = []
    for line in text.splitlines():
        line = re.sub(r"^#{1,6}\s*", "", line)
        line = re.sub(r"^(\s*)- ", r"\1• ", line)
        line = line.replace("**", "").replace("`", "")
        lines.append(line.rstrip())
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip() + "\n"


def load_policy(lang: str | None = None) -> str:
    """Nội dung chính sách theo ngôn ngữ; đọc file lỗi thì trả "" (nơi gọi báo không mở được)."""
    try:
        raw = policy_path().read_text(encoding="utf-8")
    except OSError:
        return ""
    return to_plain(extract_section(raw, lang or i18n.get_language()))


class PrivacyDialog(ctk.CTkToplevel):
    def __init__(self, app):
        super().__init__(app, fg_color=C["bg"])
        self.title(t("privacy_title"))
        self.transient(app)
        self.geometry("640x560")
        self.minsize(420, 320)
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)

        head = ctk.CTkFrame(self, fg_color="transparent")
        head.grid(row=0, column=0, sticky="ew", padx=20, pady=(18, 8))
        ctk.CTkLabel(head, text="  " + t("privacy_title"), image=icon("lock", 18, C["accent"]), compound="left",
                     font=font(17, "bold"), text_color=C["text"]).pack(side="left")

        box = ctk.CTkTextbox(self, wrap="word", font=font(13), fg_color=C["card"], text_color=C["text"],
                             corner_radius=12, border_width=1, border_color=C["border"])
        box.grid(row=1, column=0, sticky="nsew", padx=20)
        box.insert("1.0", load_policy() or t("privacy_missing"))
        box.configure(state="disabled")

        ctk.CTkButton(self, text=t("privacy_close"), command=self.destroy, width=120, height=36, corner_radius=10,
                      font=font(13, "bold"), fg_color=C["primary"], hover_color=C["primary_hover"],
                      text_color=C["on_primary"]).grid(row=2, column=0, sticky="e", padx=20, pady=14)
        self.after(100, self._front)

    def _front(self):
        try:
            self.lift()
            self.focus_force()
        except Exception:  # cửa sổ đã đóng
            pass


_dialog: PrivacyDialog | None = None


def show(app) -> None:
    """Mở hộp thoại (chỉ 1 cái; đang mở thì đưa lên trên)."""
    global _dialog
    if _dialog is not None and _dialog.winfo_exists():
        _dialog._front()
        return
    _dialog = PrivacyDialog(app)

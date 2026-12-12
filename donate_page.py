"""
donate_page.py
--------------
Trang «Ủng hộ»: mã QR VietQR + tài khoản nhận tiền để ủng hộ nhà phát triển, cùng trang #/donate trên web.

Thông tin lấy từ máy chủ (GET /api/donate → server/payments.donate_info, đọc data/payment.json) nên không nằm
trong mã nguồn công khai và đổi được không cần phát hành app. QR không kèm số tiền (người ủng hộ tự nhập), nội dung
CK cố định "UNGHO SKY" → webhook SePay ghi là tiền ủng hộ, không lẫn vào giao dịch cần xử lý.
Mở được cả khi chưa đăng nhập (gui._login_required cho qua trang này). Gọi máy chủ ở luồng phụ.
"""

import threading

import customtkinter as ctk

from account_page import qr_image
from community_client import CommunityClient, CommunityError
from i18n import t
from ui_common import C, AutoScrollFrame, font, icon

QR_SIDE = 200


class DonatePage(AutoScrollFrame):
    def __init__(self, master, app):
        super().__init__(master)
        self.app = app
        self.client = CommunityClient(app._license)
        self._info: dict | None = None
        self._error = ""
        self._loading = False
        self._qr = None  # (chuỗi QR, CTkImage) — giữ tham chiếu, khỏi vẽ lại mỗi lần dựng
        self.grid_columnconfigure(0, weight=1)
        app._page_header(self, t("donate_title"), t("donate_desc"), "heart").grid(
            row=0, column=0, sticky="ew", pady=(0, 18))
        self._card = app._card(self)
        self._card.grid(row=1, column=0, sticky="new")
        self._card.grid_columnconfigure(1, weight=1)
        self._render()

    def on_show(self):
        if self._info is None and not self._loading:
            self._load()

    # ------------------------------------------------------------ tải

    def _load(self):
        self._loading = True
        self._error = ""
        self._render()
        box: dict = {}

        def run():
            try:
                box["info"] = self.client.donate_info()
            except CommunityError as exc:
                box["error"] = exc.code
            self.after(0, lambda: self._loaded(box))

        threading.Thread(target=run, daemon=True).start()

    def _loaded(self, box: dict):
        if not self.winfo_exists():
            return
        self._loading = False
        self._info = box.get("info")
        code = box.get("error", "")
        self._error = "" if self._info else (t("donate_unavailable") if code in ("", "donate_unavailable", "http_404")
                                             else t("donate_network"))
        self._render()

    # ------------------------------------------------------------ vẽ

    def _render(self):
        for child in self._card.winfo_children():
            child.destroy()
        thanks = (self._info or {}).get("message") or t("donate_thanks")
        heart = icon("heart_fill", 22, C["accent"])
        ctk.CTkLabel(self._card, text="" if heart else "♥", image=heart, width=46, height=46, corner_radius=14,
                     fg_color=C["accent_soft"], font=font(18, "bold"), text_color=C["accent"]).grid(
            row=0, column=0, sticky="nw", padx=(24, 14), pady=(24, 0))
        ctk.CTkLabel(self._card, text=thanks, font=font(13), text_color=C["text"], wraplength=520, justify="left",
                     anchor="w").grid(row=0, column=1, sticky="w", padx=(0, 24), pady=(24, 0))
        if self._loading:
            self._note(1, t("loading_short"))
        elif self._error:
            self._note(1, self._error, C["danger"])
            self.app._ghost_button(self._card, t("donate_retry"), self._load, "refresh", width=120).grid(
                row=2, column=1, sticky="w", pady=(10, 24))
        elif self._info:
            self._render_info(self._info)
        self._card.grid_rowconfigure(99, minsize=22)

    def _note(self, row, text, color=None):
        ctk.CTkLabel(self._card, text=text, font=font(12), text_color=color or C["muted"], wraplength=520,
                     justify="left").grid(row=row, column=1, sticky="w", padx=(0, 24), pady=(12, 0))

    def _render_info(self, info: dict):
        body = ctk.CTkFrame(self._card, fg_color=C["card2"], corner_radius=14)
        body.grid(row=1, column=0, columnspan=2, sticky="ew", padx=24, pady=(18, 0))
        body.grid_columnconfigure(1, weight=1)
        if info.get("qr"):
            if not self._qr or self._qr[0] != info["qr"]:
                self._qr = (info["qr"], qr_image(info["qr"], QR_SIDE))
            if self._qr[1] is not None:
                tile = ctk.CTkFrame(body, fg_color="#ffffff", corner_radius=12)
                tile.grid(row=0, column=0, sticky="nw", padx=16, pady=16)
                ctk.CTkLabel(tile, text="", image=self._qr[1]).pack(padx=10, pady=(10, 0))
                ctk.CTkLabel(tile, text=t("account_pay_scan"), font=font(12, "bold"),
                             text_color="#1f2430").pack(pady=(2, 8))
        fields = ctk.CTkFrame(body, fg_color="transparent")
        fields.grid(row=0, column=1, sticky="nw", padx=(4, 16), pady=16)
        fields.grid_columnconfigure(1, weight=1)
        rows = [(t("account_pay_bank"), info.get("bank"), False),
                (t("account_pay_number"), info.get("account_number"), True),
                (t("account_pay_name"), info.get("account_name"), False),
                (t("account_pay_content"), info.get("content"), True)]
        r = 0
        for label, value, copyable in rows:
            if not value:
                continue
            ctk.CTkLabel(fields, text=label, font=font(12), text_color=C["muted"], anchor="w").grid(
                row=r, column=0, sticky="w", padx=(0, 12), pady=3)
            ctk.CTkLabel(fields, text=value, font=font(13, "bold"), text_color=C["text"], anchor="w").grid(
                row=r, column=1, sticky="w", pady=3)
            if copyable:
                btn = self.app._ghost_button(fields, t("account_copy"), None, "copy", width=80, height=26,
                                             fg_color=C["card"])
                btn.configure(command=lambda v=value, b=btn: self._copy(v, b))
                btn.grid(row=r, column=2, sticky="e", padx=(8, 0), pady=3)
            r += 1
        ctk.CTkLabel(fields, text=t("donate_amount_hint"), font=font(12), text_color=C["muted"], wraplength=360,
                     justify="left", anchor="w").grid(row=r, column=0, columnspan=3, sticky="w", pady=(10, 0))
        links = info.get("links") or []
        if links:
            line = ctk.CTkFrame(self._card, fg_color="transparent")
            line.grid(row=2, column=0, columnspan=2, sticky="w", padx=24, pady=(14, 0))
            ctk.CTkLabel(line, text=t("donate_other"), font=font(12), text_color=C["muted"]).pack(side="left",
                                                                                                padx=(0, 8))
            for link in links:
                self.app._ghost_button(line, link["name"] + " ↗", lambda u=link["url"]: self.app.open_url(u),
                                       width=10, height=30).pack(side="left", padx=(0, 8))

    def _copy(self, text, btn):
        self.clipboard_clear()
        self.clipboard_append(text)
        btn.configure(text=t("account_copied"))
        self.after(1500, lambda: btn.winfo_exists() and btn.configure(text=t("account_copy")))

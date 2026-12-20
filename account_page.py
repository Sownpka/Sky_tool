"""
account_page.py
---------------
Trang "Tài khoản": đăng nhập bằng Google (lần đầu: tạo tài khoản mới / gắn tài khoản cũ), đăng xuất, «Đăng xuất mọi
máy» (xoá mọi phiên của tài khoản trên máy chủ — khi nghi lộ phiên / dùng máy lạ quên đăng xuất).
Phải đăng nhập mới dùng được app (gui._login_required: chưa đăng nhập thì chỉ còn trang này). Thẻ đã đăng nhập có
dòng trạng thái creator: chỉ creator đã xác minh mới bán được sheet (đặt giá trên web). fmt_vnd / qr_image dùng chung với market_page (mua sheet trả phí).

Gọi máy chủ trong luồng phụ (license_client), kết quả đưa về luồng giao diện qua hàng đợi riêng.
"""

import queue
import threading
import tkinter as tk
from tkinter import messagebox
from urllib.parse import urlsplit

import customtkinter as ctk

import app_config
import privacy_dialog
from i18n import t
from license_client import LicenseError
from ui_common import C, Segmented, font, icon

POLL_MS = 60
QR_SIZE = 184  # cạnh mã QR trên màn hình (px)


def fmt_vnd(amount) -> str:
    """50000 → '50.000 đ'."""
    try:
        return f"{int(amount):,}".replace(",", ".") + " đ"
    except (TypeError, ValueError, OverflowError):
        return str(amount)


def qr_image(payload: str, size: int = QR_SIZE):
    """Mã QR (segno) → CTkImage nền trắng có viền trắng 2 ô. Thiếu segno / lỗi → None (chỉ hiện chữ)."""
    try:
        import segno
        from PIL import Image
        qr = segno.make(payload, error="m", micro=False)
    except Exception:
        return None
    rows = [list(r) for r in qr.matrix]
    border = 2
    n = len(rows) + 2 * border
    img = Image.new("L", (n, n), 255)
    px = img.load()
    for y, row in enumerate(rows):
        for x, dark in enumerate(row):
            if dark:
                px[x + border, y + border] = 0
    scale = max(2, (size * 2) // n)  # ảnh gấp đôi để màn hình phóng to (DPI cao) vẫn nét
    img = img.resize((n * scale, n * scale), Image.NEAREST).convert("RGB")
    return ctk.CTkImage(light_image=img, dark_image=img, size=(size, size))


def error_text(exc: Exception) -> str:
    code = exc.code if isinstance(exc, LicenseError) else "server_error"
    text = t("lic_err_" + code)
    return text if text != "lic_err_" + code else t("lic_err_unknown", code=code)


class AccountPage(ctk.CTkFrame):
    def __init__(self, master, app):
        super().__init__(master, fg_color="transparent")
        self.app = app
        self.client = app._license
        self._q: queue.Queue = queue.Queue()
        self._busy = False
        self._message: tuple[str, str] | None = None  # (kind, text)
        # Google chưa gắn tài khoản: {"link", "email", "suggested"} → chọn tạo mới / gắn tài khoản cũ
        self._google_link: dict | None = None
        self._link_tab = "new"
        self._google_cancel: threading.Event | None = None  # đang chờ đăng nhập trên trình duyệt
        self.v_user = tk.StringVar(value=self.client.username)
        self.v_pw = tk.StringVar()
        self._entries: list = []  # (StringVar, tên trace) của các ô nhập đang hiện

        self.grid_columnconfigure(0, weight=1)
        self.app._page_header(self, t("account_title"), t("account_desc"), "account").grid(
            row=0, column=0, sticky="ew", pady=(0, 18))
        self._card = self.app._card(self)
        self._card.grid(row=1, column=0, sticky="new")
        self._card.grid_columnconfigure(1, weight=1)
        self.render()

    # ------------------------------------------------------------ hiển thị

    def render(self):
        # CTkEntry (5.2.2) không tự gỡ trace khỏi StringVar khi bị huỷ → set() sau đó gọi vào ô đã chết
        for var, name in self._entries:
            try:
                var.trace_remove("write", name)
            except (tk.TclError, ValueError):
                pass
        self._entries = []
        for child in self._card.winfo_children():
            child.destroy()
        if not self.client.configured:
            ctk.CTkLabel(self._card, text=t("account_not_configured"), font=font(13),
                         text_color=C["muted"], wraplength=600, justify="left").grid(
                row=0, column=0, columnspan=2, sticky="w", padx=24, pady=24)
            return
        if self.client.logged_in:
            self._render_signed_in()
        else:
            self._render_sign_in()
        self._card.grid_rowconfigure(99, minsize=22)  # lề dưới thẻ

    def _entry(self, row, label, var, show=None, placeholder=None):
        ctk.CTkLabel(self._card, text=label, font=font(13, "bold"), text_color=C["text"]).grid(
            row=row, column=0, sticky="w", padx=(24, 14), pady=(12, 0))
        entry = self._make_entry(self._card, var, show=show, placeholder=placeholder, height=36,
                                 fg_color=C["card2"])
        entry.grid(row=row, column=1, sticky="ew", padx=(0, 24), pady=(12, 0))
        return entry

    def _make_entry(self, master, var, show=None, placeholder=None, **kw):
        """Ô nhập giữ giá trị trong `var` qua các lần dựng lại.
        Có placeholder thì không gắn textvariable (CTkEntry 5.2.2 không hiện placeholder khi có textvariable)
        mà tự chép giá trị qua lại."""
        common = dict(corner_radius=10, font=font(13), border_color=C["border"], text_color=C["text"], **kw)
        if placeholder:
            entry = ctk.CTkEntry(master, placeholder_text=placeholder, show=show or "", **common)
            if var.get():
                entry.insert(0, var.get())
            entry.bind("<KeyRelease>", lambda _e: var.set(entry.get()), add="+")
            entry.bind("<<Paste>>", lambda _e: entry.after(1, lambda: var.set(entry.get())), add="+")
            return entry
        entry = ctk.CTkEntry(master, textvariable=var, show=show or "", **common)
        name = getattr(entry, "_textvariable_callback_name", None)
        if name:
            self._entries.append((var, name))
        return entry

    def _message_label(self, row):
        kind, text = self._message or ("", "")
        if not text:
            return  # không có thông báo thì không chừa dòng trống
        color = {"ok": C["success"], "info": C["muted"]}.get(kind, C["danger"])
        ctk.CTkLabel(self._card, text=text, font=font(12), text_color=color, wraplength=560,
                     justify="left").grid(row=row, column=0, columnspan=2, sticky="w", padx=24, pady=(10, 0))

    def _render_sign_in(self):
        if self._google_link is not None:
            self._render_new_or_link()
            return
        ctk.CTkLabel(self._card, text=t("account_gate_title"), font=font(15, "bold"), text_color=C["text"],
                     wraplength=560, justify="left").grid(row=0, column=0, columnspan=2, sticky="w",
                                                          padx=24, pady=(22, 0))
        ctk.CTkLabel(self._card, text=t("account_google_hint"), font=font(13), text_color=C["muted"],
                     wraplength=560, justify="left").grid(row=1, column=0, columnspan=2, sticky="w",
                                                          padx=24, pady=(6, 4))
        line = ctk.CTkFrame(self._card, fg_color="transparent")
        line.grid(row=2, column=0, columnspan=2, sticky="w", padx=24, pady=(14, 0))
        waiting = self._busy and self._google_cancel is not None
        btn = self.app._primary_button(line, t("account_working") if self._busy else t("account_google_btn"),
                                       self._google_start, "account", width=240)
        btn.pack(side="left")
        if self._busy:
            btn.configure(state="disabled")
        if waiting:
            self.app._ghost_button(line, t("account_cancel"), self._google_stop, width=90).pack(side="left",
                                                                                                padx=(10, 0))
            ctk.CTkLabel(self._card, text=t("account_google_waiting"), font=font(12), text_color=C["muted"]).grid(
                row=3, column=0, columnspan=2, sticky="w", padx=24, pady=(10, 0))
        self._message_label(4)
        self._privacy_row(5, note=self._shared_note())
        self._contact_label(6)

    def _render_new_or_link(self):
        """Google chưa gắn tài khoản nào: tạo tài khoản mới (chọn tên) hoặc gắn tài khoản cũ (tên + mật khẩu cũ)."""
        who = self._google_link
        top = ctk.CTkFrame(self._card, fg_color="transparent")
        top.grid(row=0, column=0, columnspan=2, sticky="ew", padx=24, pady=(22, 4))
        ctk.CTkLabel(top, text=t("account_google_as", email=who.get("email") or "?"), font=font(14, "bold"),
                     text_color=C["text"]).pack(side="left")
        other = self.app._ghost_button(top, t("account_other_google"), self._google_restart, "refresh", width=190,
                                       height=30)
        other.pack(side="right")
        labels = {"new": t("account_new_tab"), "link": t("account_link_tab")}
        seg = Segmented(self._card, values=list(labels.values()), font=font(13, "bold"), height=36,
                        command=lambda v: self._switch_tab("new" if v == labels["new"] else "link"))
        seg.set(labels[self._link_tab])
        seg.grid(row=1, column=0, columnspan=2, sticky="w", padx=24, pady=(12, 4))
        hint = t("account_new_hint") if self._link_tab == "new" else t("account_link_hint")
        ctk.CTkLabel(self._card, text=hint, font=font(12), text_color=C["muted"], wraplength=560,
                     justify="left").grid(row=2, column=0, columnspan=2, sticky="w", padx=24, pady=(4, 0))
        first = self._entry(3, t("account_username"), self.v_user)
        last = first
        if self._link_tab == "link":
            last = self._entry(4, t("account_password"), self.v_pw, show="•")
            first.bind("<Return>", lambda _e: last.focus_set())
        last.bind("<Return>", lambda _e: self._submit_account())
        text = t("account_working") if self._busy else (
            t("account_register_btn") if self._link_tab == "new" else t("account_link_btn"))
        btn = self.app._primary_button(self._card, text, self._submit_account,
                                       "account" if self._link_tab == "new" else "link", width=180)
        btn.grid(row=5, column=1, sticky="w", pady=(18, 0))
        if self._busy:
            btn.configure(state="disabled")
            other.configure(state="disabled")
        self._message_label(6)
        self._privacy_row(7, consent=self._link_tab == "new", note=self._shared_note())
        self._contact_label(8)

    @staticmethod
    def _shared_note() -> str:
        """Chú thích: tài khoản app = tài khoản trang web cộng đồng (cùng máy chủ license)."""
        url = app_config.WEB_URL or app_config.LICENSE_SERVER_URL  # tên miền trang web (sky.hxnos.com), không phải API
        site = urlsplit(url).netloc or url
        return t("account_shared_web", site=site)

    def _privacy_row(self, row, master=None, consent=False, padx=24, columnspan=2, note: str | None = None):
        """Dòng liên kết «Chính sách quyền riêng tư» (mở hộp thoại); consent: kèm câu đồng ý khi đăng ký."""
        line = ctk.CTkFrame(master or self._card, fg_color="transparent")
        line.grid(row=row, column=0, columnspan=columnspan, sticky="w", padx=padx, pady=(8, 0))
        if note:
            ctk.CTkLabel(line, text=note, font=font(12), text_color=C["muted"], wraplength=560,
                         justify="left").pack(side="top", anchor="w")
        if consent:
            ctk.CTkLabel(line, text=t("privacy_consent"), font=font(12), text_color=C["muted"]).pack(side="left")
        link = ctk.CTkButton(line, text=t("privacy_link"), command=lambda: privacy_dialog.show(self.app),
                             fg_color="transparent", hover_color=C["card2"], text_color=C["accent"],
                             font=font(12, "bold"), width=10, height=24, corner_radius=6, cursor="hand2")
        link.pack(side="left", padx=(4 if consent else 0, 0), anchor="w")

    def _render_signed_in(self):
        top = ctk.CTkFrame(self._card, fg_color="transparent")
        top.grid(row=0, column=0, columnspan=2, sticky="ew", padx=24, pady=(22, 0))
        top.grid_columnconfigure(1, weight=1)
        avatar = icon("account", 24, C["accent"])
        ctk.CTkLabel(top, text="" if avatar else self.client.username[:1].upper(), image=avatar, width=52,
                     height=52, corner_radius=14, fg_color=C["accent_soft"], font=font(20, "bold"),
                     text_color=C["accent"]).grid(row=0, column=0, sticky="w", padx=(0, 14))
        names = ctk.CTkFrame(top, fg_color="transparent")
        names.grid(row=0, column=1, sticky="w")
        ctk.CTkLabel(names, text=t("account_signed_in", name=self.client.username), font=font(15, "bold"),
                     text_color=C["text"], height=24).pack(anchor="w")
        creator = self.client.can_sell
        line = ctk.CTkFrame(names, fg_color="transparent")
        line.pack(anchor="w")
        ctk.CTkLabel(line, text=t("account_creator_yes") if creator else t("account_creator_no"), font=font(12),
                     text_color=C["success"] if creator else C["muted"], height=18).pack(side="left")
        web = (app_config.WEB_URL or self.client.server_url).rstrip("/")
        link = ctk.CTkLabel(line, text=t("account_creator_manage") if creator else t("account_creator_apply"),
                            font=font(12, "bold"), text_color=C["accent"], height=18, cursor="hand2")
        link.pack(side="left", padx=(8, 0))
        link.bind("<Button-1>", lambda _e: self.app.open_url(web + "/#/creator"))
        out = self.app._ghost_button(top, t("account_logout"), self._logout, "logout", width=110)
        out.grid(row=0, column=2)
        if self._busy:
            out.configure(state="disabled")
        self._message_label(1)
        info = ctk.CTkFrame(self._card, fg_color=C["card2"], corner_radius=12)
        info.grid(row=2, column=0, columnspan=2, sticky="ew", padx=24, pady=(18, 0))
        info.grid_columnconfigure(1, weight=1)
        info_img = icon("info", 16, C["muted"])
        if info_img is not None:
            ctk.CTkLabel(info, text="", image=info_img, width=18).grid(row=0, column=0, sticky="nw",
                                                                     padx=(14, 0), pady=(13, 0))
        ctk.CTkLabel(info, text=self._shared_note(), font=font(12),
                     text_color=C["muted"], wraplength=600, justify="left").grid(
            row=0, column=1, sticky="w", padx=(10, 14), pady=(12, 0))
        self._contact_label(1, info, column=1, padx=(10, 14))
        info.grid_rowconfigure(2, minsize=12)
        sec = ctk.CTkFrame(self._card, fg_color="transparent")
        sec.grid(row=3, column=0, columnspan=2, sticky="ew", padx=24, pady=(14, 0))
        sec.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(sec, text=t("account_logout_all_hint"), font=font(12), text_color=C["muted"],
                     wraplength=440, justify="left").grid(row=0, column=0, sticky="w", padx=(0, 12))
        everywhere = self.app._ghost_button(sec, t("account_logout_all"), self._logout_all, "lock")
        everywhere.grid(row=0, column=1, sticky="e")
        if self._busy:
            everywhere.configure(state="disabled")
        self._privacy_row(4)

    def _contact_label(self, row, master=None, column=0, padx=24):
        if app_config.LICENSE_CONTACT:
            ctk.CTkLabel(master or self._card, text=t("account_contact", contact=app_config.LICENSE_CONTACT),
                         font=font(12, "bold"), text_color=C["accent"], wraplength=600, justify="left").grid(
                row=row, column=column, columnspan=2, sticky="w", padx=padx, pady=(8, 0))

    def _switch_tab(self, tab):
        self._link_tab = tab
        self._message = None
        self.render()

    # ------------------------------------------------------------- thao tác

    def _run(self, fn, on_ok):
        """Chạy fn() ở luồng phụ; xong thì on_ok() (thành công) hoặc hiện lỗi, trên luồng giao diện."""
        if self._busy:
            return
        self._busy = True
        self._message = None
        self.render()

        def worker():
            try:
                fn()
                self._q.put((True, None))
            except Exception as exc:  # LicenseError hoặc lỗi bất ngờ → hiện thông báo
                self._q.put((False, exc))

        threading.Thread(target=worker, daemon=True).start()
        self.after(POLL_MS, lambda: self._poll(on_ok))

    def _poll(self, on_ok):
        try:
            ok, exc = self._q.get_nowait()
        except queue.Empty:
            self.after(POLL_MS, lambda: self._poll(on_ok))
            return
        self._busy = False
        self._google_cancel = None
        if ok:
            on_ok()
        else:
            code = exc.code if isinstance(exc, LicenseError) else ""
            self._message = None if code == "cancelled" else ("err", error_text(exc))
            if code == "link_expired":
                self._google_link = None  # mã gắn hết hạn → đăng nhập Google lại từ đầu
        self.render()
        self.app._on_license_changed()

    def _signed_in(self):
        self._google_link = None
        self.v_pw.set("")
        self._message = None
        top = self.winfo_toplevel()  # trình duyệt đang ở trên → đưa app lên lại
        top.deiconify()
        top.lift()
        top.focus_force()

    def _google_start(self):
        """Mở trình duyệt đăng nhập Google, chờ ở luồng phụ (bấm Huỷ để thôi chờ)."""
        cancel = threading.Event()
        box: dict = {}

        def fn():
            box["link"] = self.client.google_sign_in(cancel=cancel)

        def done():
            link = box.get("link")
            if link is None:
                self._signed_in()
                return
            self._google_link = link
            self._link_tab = "new"
            self.v_user.set(link.get("suggested") or "")
            self.v_pw.set("")
            self._message = None
            top = self.winfo_toplevel()
            top.lift()
            top.focus_force()

        self._google_cancel = cancel
        self._run(fn, done)

    def _google_stop(self):
        if self._google_cancel is not None:
            self._google_cancel.set()

    def _google_restart(self):
        self._google_link = None
        self._message = None
        self._google_start()

    def _submit_account(self):
        link = (self._google_link or {}).get("link") or ""
        user, pw = self.v_user.get().strip(), self.v_pw.get()
        if self._link_tab == "new":
            if not user:
                self._message = ("err", t("account_fill_name"))
                self.render()
                return
            fn = lambda: self.client.google_register(link, user)  # noqa: E731
        else:
            if not user or not pw:
                self._message = ("err", t("account_fill_all"))
                self.render()
                return
            fn = lambda: self.client.google_link(link, user, pw)  # noqa: E731
        self._run(fn, self._signed_in)

    def _logout(self):
        self._run(self.client.logout, lambda: None)

    def _logout_all(self):
        if self._busy or not messagebox.askyesno(t("account_logout_all"), t("account_logout_all_confirm"),
                                                 icon="warning", parent=self.winfo_toplevel()):
            return
        done = {}

        def fn():
            done["n"] = self.client.logout_all()

        def ok():
            self._message = ("ok", t("account_logout_all_done", n=done.get("n", 0)))

        self._run(fn, ok)

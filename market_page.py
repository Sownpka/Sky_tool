"""
market_page.py
--------------
Trang "Sheet trả phí" trong app: sheet cộng đồng mà creator (đã được chủ app duyệt, server/market.py) đặt giá.
Lớp con của community_page.CommunityPage — cùng danh sách / nghe thử / thích / báo cáo, khác ở chỗ:
  - chỉ tìm sheet có giá (price="paid"), mỗi dòng hiện giá + «Đã mua»;
  - chưa mua: nghe thử được vài giây đầu (máy chủ chỉ trả phần đầu), nút chính = «Mua · giá» → BuyDialog;
  - đã mua (hoặc là người đăng): nghe đủ bài, tải về Thư viện qua /api/market/file;
  - đơn đang giữ tiền (held): còn hạn khiếu nại → «Sheet ổn» (confirm, tiền chuyển cho creator) hoặc khiếu nại
    trên web (#/orders — cần lý do + tài khoản nhận hoàn tiền, làm trên web cho đủ chỗ).

BuyDialog: tạo đơn (client.buy) → mã QR VietQR + tài khoản của web + nội dung CK "SKM…" → hỏi trạng thái đơn
mỗi PAY_POLL_SECONDS giây (tối đa PAY_POLL_MINUTES phút, chỉ khi hộp thoại đang mở). Tiền về (webhook SePay hoặc
chủ app xác nhận) → đơn "held" → tự tải sheet về Thư viện. «Tôi đã chuyển khoản» = báo chủ app đối chiếu.
"""

import queue
import threading
import time
from tkinter import messagebox

import customtkinter as ctk

import app_config
from account_page import fmt_vnd, qr_image
from community_client import OWNED, CommunityError
from community_page import POLL_MS, CommunityPage, _Dialog, error_text, fmt_date
from i18n import t
from license_client import PAY_POLL_MINUTES, PAY_POLL_SECONDS
from ui_common import C, font, fmt_time, icon

PREVIEW_SECONDS = 15  # giống market.PREVIEW_SECONDS phía máy chủ (chỉ để hiện chữ)


class MarketPage(CommunityPage):
    PAGE = "market"
    PRICE = "paid"
    TITLE_KEY, DESC_KEY, COUNT_KEY, ICON = "mk_title", "mk_desc", "mk_count", "market"

    def _build(self):
        self._orders: dict[int, dict] = {}   # số bài → đơn mua mới nhất của tài khoản này
        self._token_seen = None
        super()._build()
        box = self._extra
        self._status = ctk.CTkLabel(box, text="", font=font(12), text_color=C["muted"], justify="left",
                                    anchor="w", wraplength=360)
        self._status.grid(row=0, column=0, sticky="ew", pady=(10, 0))
        self._order_row = ctk.CTkFrame(box, fg_color="transparent")
        self._confirm_btn = self.app._ghost_button(self._order_row, t("mk_confirm"), self._confirm, "check",
                                                   icon_color=C["success"])
        self._confirm_btn.pack(side="left", padx=(0, 6))
        self._dispute_btn = self.app._ghost_button(self._order_row, t("mk_dispute"),
                                                   lambda: self.app._open_url(self.client.orders_url), "link")
        self._dispute_btn.pack(side="left")
        self._render_extra(self._selected)

    def _build_tools(self, tools):
        self.app._ghost_button(tools, t("mk_orders"), lambda: self.app._open_url(self.client.orders_url),
                               "list", height=36).pack(side="left", padx=4)

    def _rewrap(self, ev):
        super()._rewrap(ev)
        self._status.configure(wraplength=max(ev.width - 48, 200))

    # ------------------------------------------------------------ vòng đời / danh sách

    def on_show(self):
        # Vừa đăng nhập / đổi tài khoản ở trang Tài khoản → tải lại để biết bài nào đã mua
        if self._loaded_once and self.app._license.token != self._token_seen:
            self.reload()
        super().on_show()

    def reload(self):
        self._token_seen = self.app._license.token
        super().reload()

    def _list_extra(self, ids: list, page: int) -> dict:
        try:
            return {"orders": self.client.sheet_orders()}
        except CommunityError:
            return {}

    def _apply_list_extra(self, res: dict, page: int):
        if "orders" in res:
            self._orders = res["orders"]

    def _order(self, sid: int) -> dict | None:
        return self._orders.get(sid)

    def _mine(self, s: dict) -> bool:
        return bool(self.app._license.logged_in and s.get("uploader") == self.app._license.username)

    def _owned(self, s: dict) -> bool:
        order = self._order(s["id"])
        return self._mine(s) or bool(order and order.get("status") in OWNED)

    def _row_meta(self, it: dict) -> str:
        price = t("mk_owned_short") if self._owned(it) else fmt_vnd(it.get("price") or 0)
        return "  ·  ".join([price, f"♥ {it['likes']}", fmt_time(it["duration"]),
                             it["artist"] or "@" + it["uploader"]])

    # ------------------------------------------------------------ chi tiết

    def _render_extra(self, s):
        if not hasattr(self, "_status"):
            return  # đang dựng trang (super()._build gọi _render_detail trước khi có khung trạng thái)
        self._order_row.grid_forget()
        if s is None:
            self._status.configure(text="")
            return
        order = self._order(s["id"])
        status = order.get("status") if order else None
        owned = self._owned(s)
        local = self._downloaded_path(s["id"])
        busy = s["id"] in self._busy_ids
        if not owned and not local:
            label = t("mk_continue_pay" if status == "pending" else "mk_buy", price=fmt_vnd(s.get("price") or 0))
            self._dl_btn.configure(text=label)
            if not busy:
                self._dl_btn.configure(image=icon("market", 15, C["on_primary"]))
        parts = []
        color = C["muted"]
        if s.get("verified"):
            parts.append(t("mk_verified", u=s["uploader"]))
        if self._mine(s):
            parts.append(t("mk_yours"))
        elif status == "held" and order.get("creator"):
            parts.append(t("mk_held", date=fmt_date(order.get("release_at"))))
            color = C["text"]
            self._order_row.grid(row=1, column=0, sticky="w", pady=(6, 0))
            self._confirm_btn.configure(state="disabled" if busy else "normal")
        elif status == "disputed":
            parts.append(t("mk_disputed"))
            color = C["danger"]
        elif status in ("released", "paid_out"):
            parts.append(t("mk_bought", date=fmt_date(order.get("paid_at"))))
        elif status == "pending":
            parts.append(t("mk_pending_claimed" if order.get("claimed_at") else "mk_pending"))
            color = C["text"]
        elif not owned:
            parts.append(t("mk_preview_hint", n=PREVIEW_SECONDS))
            if not self.app._license.logged_in:
                parts.append(t("mk_login_hint"))
        self._status.configure(text="\n".join(parts), text_color=color)

    # ------------------------------------------------------------ nghe thử / tải về / mua

    def _detail_job(self, s: dict) -> dict:
        if self._owned(s):
            return self.client.full_detail(s["id"])  # đã mua → nghe đủ bài
        return self.client.detail(s["id"])           # chưa mua → máy chủ chỉ trả vài giây đầu

    def _download_job(self, s: dict):
        return self.client.download(s["id"], app_config.SHEETS_DIR, paid=True)

    def _download(self):
        s = self._selected
        if s is None:
            return
        if self._owned(s) or self._downloaded_path(s["id"]) is not None:
            super()._download()
            return
        if not self.app._license.logged_in:
            self._ask_login(t("mk_login_buy"))
            return
        self.stop_preview()
        BuyDialog(self, s, self._on_paid)

    def _on_paid(self, s: dict, order: dict):
        """BuyDialog: tiền đã về → ghi nhận đơn, bỏ nốt nghe thử (chỉ vài giây) và tải bài về Thư viện."""
        self._orders[s["id"]] = order
        self._events.pop(s["id"], None)
        if self._selected is not None and self._selected["id"] == s["id"]:
            self._render_list()
            super()._download()
        else:
            self._render_list()
            self._render_detail()

    def _on_order_changed(self, s: dict, order: dict | None):
        """BuyDialog đóng khi chưa trả (đơn chờ / đã huỷ) → nút đổi «Tiếp tục thanh toán» / «Mua»."""
        if order is None or order.get("status") == "cancelled":
            self._orders.pop(s["id"], None)
        else:
            self._orders[s["id"]] = order
        self._render_detail()

    def _confirm(self):
        s = self._selected
        order = self._order(s["id"]) if s else None
        if not order:
            return
        if not messagebox.askyesno(t("mk_confirm"), t("mk_confirm_ask", u=order.get("creator") or "")):
            return
        self._busy_ids.add(s["id"])
        self._render_detail()
        self._run("confirmed", lambda: (s, self.client.confirm(order["id"])))

    def _on_confirmed(self, data, exc):
        if exc is not None:
            self._busy_ids.clear()
            self._say("err", error_text(exc))
            return
        s, order = data
        self._busy_ids.discard(s["id"])
        self._orders[s["id"]] = order
        self._say("ok", t("mk_confirmed"))


class BuyDialog(_Dialog):
    """Mua 1 sheet: tạo đơn → QR + thông tin chuyển khoản → chờ tiền về → báo trang tải về."""

    def __init__(self, page: MarketPage, sheet: dict, on_paid):
        super().__init__(page.app, t("mk_buy_title"), width=480)
        self.page, self.app, self.client = page, page.app, page.client
        self.sheet, self.on_paid = sheet, on_paid
        self.order: dict | None = None
        self._q: queue.Queue = queue.Queue()
        self._busy = False
        self._poll_until = time.monotonic() + PAY_POLL_MINUTES * 60
        self._poll_job = None
        self._qr = None
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.bind("<Escape>", lambda _e: self.close())

        ctk.CTkLabel(self, text=t("mk_buy_title"), font=font(17, "bold"), text_color=C["text"], anchor="w").grid(
            row=0, column=0, sticky="ew", padx=22, pady=(20, 2))
        ctk.CTkLabel(self, text=t("mk_buy_sheet", title=sheet["title"], u=sheet["uploader"],
                                  price=fmt_vnd(sheet.get("price") or 0)),
                     font=font(12), text_color=C["muted"], anchor="w", justify="left",
                     wraplength=self._dlg_w - 44).grid(row=1, column=0, sticky="ew", padx=22)
        self._body = ctk.CTkFrame(self, fg_color=C["accent_soft"], corner_radius=12)
        self._body.grid(row=2, column=0, sticky="ew", padx=22, pady=(12, 0))
        self._body.grid_columnconfigure(1, weight=1)
        self._msg = ctk.CTkLabel(self, text="", font=font(12), anchor="w", justify="left",
                                 wraplength=self._dlg_w - 44)
        self._msg.grid(row=3, column=0, sticky="ew", padx=22, pady=(8, 0))
        btns = ctk.CTkFrame(self, fg_color="transparent")
        btns.grid(row=4, column=0, sticky="ew", padx=22, pady=(10, 20))
        btns.grid_columnconfigure(1, weight=1)
        self._cancel_btn = self.app._ghost_button(btns, t("mk_cancel_order"), self._cancel, "delete",
                                                  icon_color=C["danger"])
        self._cancel_btn.configure(text_color=C["danger"])
        self._cancel_btn.grid(row=0, column=0, sticky="w")
        self.app._ghost_button(btns, t("mk_close"), self.close).grid(row=0, column=2, padx=(0, 8))
        self._claim_btn = self.app._primary_button(btns, t("mk_claim"), self._claim, "check", height=38)
        self._claim_btn.grid(row=0, column=3)
        self._say("", t("mk_creating"))
        self._sync_buttons()
        self._run("created", lambda: self.client.buy(sheet["id"]))
        self.after(POLL_MS, self._drain)

    # ------------------------------------------------------------ luồng phụ

    def _run(self, kind, fn):
        self._busy = True
        self._sync_buttons()

        def work():
            try:
                self._q.put((kind, fn(), None))
            except Exception as exc:
                self._q.put((kind, None, exc))
        threading.Thread(target=work, daemon=True).start()

    def _drain(self):
        if not self.winfo_exists():
            return
        try:
            while True:
                kind, data, exc = self._q.get_nowait()
                self._busy = False
                getattr(self, "_on_" + kind)(data, exc)
                if not self.winfo_exists():
                    return
        except queue.Empty:
            pass
        self.after(POLL_MS, self._drain)

    def _say(self, kind: str, text: str):
        self._msg.configure(text=text, text_color={"ok": C["success"], "err": C["danger"]}.get(kind, C["muted"]))

    def _sync_buttons(self):
        pending = bool(self.order and self.order.get("status") == "pending")
        can = pending and not self._busy
        claimed = pending and self.order.get("claimed_at")
        self._claim_btn.configure(state="normal" if can and not claimed else "disabled",
                                  text=t("mk_claimed") if claimed else t("mk_claim"),
                                  fg_color=C["primary"] if can and not claimed else C["card2"])
        self._cancel_btn.configure(state="normal" if can else "disabled")

    # ------------------------------------------------------------ đơn

    def _on_created(self, order, exc):
        if exc is not None:
            self._say("err", error_text(exc))
            if isinstance(exc, CommunityError) and exc.code == "already_bought":
                self.page.reload()  # đã mua ở web / máy khác → tải lại để hiện «Tải về»
            return
        self._set_order(order)
        self._schedule_poll()

    def _set_order(self, order: dict):
        self.order = order
        if order.get("status") in OWNED:
            self._finish()
            return
        self._render_payment()
        self._sync_buttons()
        if order.get("status") == "pending":
            self._say("", t("mk_waiting_claimed") if order.get("claimed_at") else
                      t("mk_waiting_auto") if (order.get("payment") or {}).get("auto") else t("mk_waiting"))
        elif order.get("status") == "cancelled":
            self._say("err", t("mk_order_cancelled"))
        else:
            self._say("err", t("mk_order_status", status=order.get("status")))

    def _render_payment(self):
        for w in self._body.winfo_children():
            w.destroy()
        pay = (self.order or {}).get("payment")
        if not pay:
            ctk.CTkLabel(self._body, text=t("mk_pay_missing"), font=font(12), text_color=C["danger"],
                         wraplength=self._dlg_w - 76, justify="left").grid(row=0, column=0, columnspan=3,
                                                                           sticky="w", padx=16, pady=12)
            return
        r = 0
        if pay.get("qr"):
            if not self._qr or self._qr[0] != pay["qr"]:
                self._qr = (pay["qr"], qr_image(pay["qr"]))
            if self._qr[1] is not None:
                tile = ctk.CTkFrame(self._body, fg_color="#ffffff", corner_radius=12)
                tile.grid(row=r, column=0, columnspan=3, pady=(12, 4))
                ctk.CTkLabel(tile, text="", image=self._qr[1]).pack(padx=10, pady=(10, 0))
                ctk.CTkLabel(tile, text=t("account_pay_scan"), font=font(12, "bold"), text_color="#1f2430").pack(
                    pady=(2, 8))
                r += 1
        fields = [(t("account_pay_bank"), pay.get("bank"), False),
                  (t("account_pay_number"), pay.get("account_number"), True),
                  (t("account_pay_name"), pay.get("account_name"), False),
                  (t("account_pay_amount"), fmt_vnd(pay.get("amount")), False),
                  (t("account_pay_content"), pay.get("content"), True)]
        for label, value, copyable in fields:
            if not value:
                continue
            ctk.CTkLabel(self._body, text=label, font=font(12), text_color=C["muted"]).grid(
                row=r, column=0, sticky="w", padx=(16, 12), pady=(8 if r == 0 else 0, 0))
            ctk.CTkLabel(self._body, text=value, font=font(13, "bold"), text_color=C["text"]).grid(
                row=r, column=1, sticky="w", pady=(8 if r == 0 else 0, 0))
            if copyable:
                btn = self.app._ghost_button(self._body, t("account_copy"), None, "copy", width=80, height=26,
                                             fg_color=C["card"])
                btn.configure(command=lambda v=value, b=btn: self._copy(v, b))
                btn.grid(row=r, column=2, sticky="e", padx=(8, 16), pady=1)
            r += 1
        ctk.CTkLabel(self._body, text=t("account_pay_warning"), font=font(12, "bold"), text_color=C["danger"],
                     wraplength=self._dlg_w - 76, justify="left").grid(row=r, column=0, columnspan=3, sticky="w",
                                                                      padx=16, pady=(6, 0))
        ctk.CTkLabel(self._body, text=t("mk_escrow"), font=font(12), text_color=C["muted"],
                     wraplength=self._dlg_w - 76, justify="left").grid(row=r + 1, column=0, columnspan=3,
                                                                      sticky="w", padx=16, pady=(6, 12))

    def _copy(self, text, btn):
        self.clipboard_clear()
        self.clipboard_append(text)
        btn.configure(text=t("account_copied"))
        self.after(1500, lambda: btn.winfo_exists() and btn.configure(text=t("account_copy")))

    def _schedule_poll(self):
        if self._poll_job is not None:
            self.after_cancel(self._poll_job)
        self._poll_job = None
        if self.order and self.order.get("status") == "pending" and time.monotonic() < self._poll_until:
            self._poll_job = self.after(PAY_POLL_SECONDS * 1000, self._poll_order)

    def _poll_order(self):
        self._poll_job = None
        if self._busy or not self.order:
            self._schedule_poll()
            return
        self._run("polled", lambda: self.client.order(self.order["id"]))

    def _on_polled(self, order, exc):
        if exc is None:
            self._set_order(order)
        elif isinstance(exc, CommunityError) and exc.code == "network":
            pass  # mất mạng tạm thời: hỏi lại lần sau
        else:
            self._say("err", error_text(exc))
        self._schedule_poll()

    def _claim(self):
        if self.order and not self._busy:
            self._run("claimed", lambda: self.client.claim(self.order["id"]))

    def _on_claimed(self, order, exc):
        if exc is not None:
            self._say("err", error_text(exc))
            self._sync_buttons()
            return
        self._set_order(order)
        self._schedule_poll()

    def _cancel(self):
        if self.order and not self._busy:
            self._run("cancelled", lambda: self.client.cancel(self.order["id"]))

    def _on_cancelled(self, order, exc):
        if exc is not None:
            self._say("err", error_text(exc))
            self._sync_buttons()
            return
        self.order = order
        self.close()

    def _finish(self):
        """Tiền đã về (đơn held…) → đóng hộp thoại, trang Sheet trả phí tải bài về Thư viện."""
        if self._poll_job is not None:
            self.after_cancel(self._poll_job)
            self._poll_job = None
        order, sheet = self.order, self.sheet
        self.destroy()
        self.on_paid(sheet, order)

    def close(self):
        if self._poll_job is not None:
            self.after_cancel(self._poll_job)
            self._poll_job = None
        order, sheet = self.order, self.sheet
        self.destroy()
        self.page._on_order_changed(sheet, order)

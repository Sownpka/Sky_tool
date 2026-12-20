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

import math
import queue
import threading
import time
from tkinter import messagebox

import customtkinter as ctk

import app_config
from account_page import fmt_vnd, qr_image
from community_client import OWNED, CommunityError, holds_money, orders_by_sheet
from community_page import POLL_MS, CommunityPage, _Dialog, error_text, fmt_date
from i18n import t
from license_client import PAY_POLL_MINUTES, PAY_POLL_SECONDS
from ui_common import AutoScrollFrame, C, font, fmt_time, icon

PREVIEW_SECONDS = 15  # giống market.PREVIEW_SECONDS phía máy chủ (chỉ để hiện chữ)


def _num(value) -> float | None:
    """Số hữu hạn từ máy chủ; vắng / bool / chữ / NaN / vô cực → None (coi như không có)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    return float(value)


def _money(value) -> int:
    """Số tiền máy chủ gửi (có thể vắng / sai kiểu / không hữu hạn) → số nguyên ≥ 0 (không có → 0)."""
    n = _num(value)
    return 0 if n is None else max(int(n), 0)


def _missing(order: dict) -> int:
    """Còn thiếu theo máy chủ (amount_missing), không có thì giá - đã nhận. Chỉ để tham khảo: nơi cần tiền
    thật (QR, số chép) dùng _pay_amounts và bỏ qua khi số không khớp."""
    if _num(order.get("amount_missing")) is not None:
        return _money(order["amount_missing"])
    return max(_money(order.get("amount")) - _money(order.get("amount_received")), 0)


def _cancel_after(order: dict) -> float | None:
    n = _num(order.get("cancel_after"))
    return n if n and n > 0 else None


def _rejected_at(order: dict) -> float | None:
    """Lúc chủ app từ chối lời báo chuyển khoản; giá trị không dùng được (NaN, chữ, bool, âm…) → coi như không có."""
    n = _num(order.get("claim_rejected_at"))
    return n if n and n > 0 and fmt_date(n) else None


def _keeps_notice(order: dict) -> bool:
    """Đơn đã huỷ mà người mua vẫn cần thấy: bị từ chối lời báo chuyển khoản, hoặc web còn giữ tiền."""
    return order.get("status") == "cancelled" and (_rejected_at(order) is not None or holds_money(order))


def order_can_get(order: dict) -> bool:
    """Tải được sheet của đơn ngay: can_download (máy chủ mới); máy chủ cũ không gửi → theo trạng thái đơn."""
    if not isinstance(order.get("sheet_id"), int) or order.get("kind") not in ("sheet", "bounty"):
        return False
    flag = order.get("can_download")
    return bool(flag) if flag is not None else order.get("status") in OWNED


ORDER_STATUS = {"pending": "mk_st_pending", "held": "mk_st_held", "disputed": "mk_st_disputed",
                "released": "mk_st_bought", "paid_out": "mk_st_bought", "done": "mk_st_done",
                "refund": "mk_st_refund", "refunded": "mk_st_refunded", "cancelled": "mk_st_cancelled"}


def order_status(order: dict) -> str:
    status = order.get("status")
    if status == "pending" and order.get("claimed_at"):
        return t("mk_st_claimed")
    if status == "held" and order.get("kind") == "bounty" and order.get("sheet_id") is None:
        return t("mk_st_open")
    key = ORDER_STATUS.get(status) if isinstance(status, str) else None
    return t(key) if key else t("mk_order_status", status=str(status)[:40])


def pay_label(order: dict) -> str:
    """Chữ nút «Thanh toán tiếp»: kèm số CÒN phải chuyển; không chắc số nào thì không ghi số.
    Đã báo chuyển khoản mà web chưa nhận đồng nào → «Xem đơn…», không mời trả lại cả giá."""
    got, missing = _pay_amounts(order)
    if got <= 0 and order.get("claimed_at"):
        return t("mk_view_order")
    amount = missing if got > 0 else _money(order.get("amount"))
    return t("mk_continue_pay", price=fmt_vnd(amount)) if amount else t("mk_continue_pay_plain")


def _pay_amounts(order: dict) -> tuple[int, int | None]:
    """(đã nhận, còn thiếu) của đơn chờ. Chưa nhận gì → (0, None). Đã nhận mà số không khớp
    (nhận + thiếu ≠ giá đơn, thiếu ≤ 0 hoặc vắng) → (đã nhận, None): không tin số nào, không QR, không số tiền."""
    got = _money(order.get("amount_received"))
    if got <= 0:
        return 0, None
    missing, total = _money(order.get("amount_missing")), _money(order.get("amount"))
    if missing > 0 and got + missing == total:
        return got, missing
    return got, None


def fmt_when(ts) -> str:
    n = _num(ts)
    if n is None:
        return ""
    try:
        return time.strftime("%H:%M %d/%m/%Y", time.localtime(int(n)))
    except (ValueError, OverflowError, OSError):
        return ""


def _crc16(data: bytes) -> int:
    crc = 0xFFFF
    for byte in data:
        crc ^= byte << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) if crc & 0x8000 else (crc << 1)
            crc &= 0xFFFF
    return crc


def qr_with_amount(payload: str, amount: int) -> str | None:
    """Chuỗi VietQR (EMVCo TLV) của máy chủ → cùng mã nhưng số tiền = amount, tính lại CRC.
    Đơn đã trả một phần: máy chủ vẫn ghi cả giá đơn, app chỉ xin phần còn thiếu. Hỏng định dạng → None
    (thà không hiện QR còn hơn QR sai số tiền)."""
    if amount <= 0 or not payload.isascii() or len(payload) < 8:
        return None
    if f"{_crc16(payload[:-4].encode('ascii')):04X}" != payload[-4:].upper():
        return None  # mã máy chủ gửi đã sai CRC: không ký lại
    fields: list[list[str]] = []
    pos = 0
    try:
        while pos < len(payload):
            tag, length = payload[pos:pos + 2], int(payload[pos + 2:pos + 4])
            value = payload[pos + 4:pos + 4 + length]
            if len(value) != length or not tag.isdigit():
                return None
            fields.append([tag, value])
            pos += 4 + length
    except ValueError:
        return None
    if not fields or fields[-1][0] != "63":
        return None
    fields.pop()
    fields = [f for f in fields if f[0] != "54"]
    for f in fields:
        if f[0] == "01":
            f[1] = "12"  # QR động (có số tiền)
    at = next((i for i, f in enumerate(fields) if f[0] == "58"), None)
    if at is None:
        return None
    fields.insert(at, ["54", str(int(amount))])
    body = "".join(f"{tag}{len(value):02d}{value}" for tag, value in fields) + "6304"
    return body + f"{_crc16(body.encode('ascii')):04X}"


class MarketPage(CommunityPage):
    PAGE = "market"
    PRICE = "paid"
    TITLE_KEY, DESC_KEY, COUNT_KEY, ICON = "mk_title", "mk_desc", "mk_count", "market"

    ORDERS_STEP = 30  # số đơn vẽ mỗi lần trong «Đơn đã mua» (nhiều widget quá thì chậm)

    _account_token = ""                  # tài khoản mà dữ liệu đơn đang hiện thuộc về
    _buy = None                          # BuyDialog mở gần nhất
    _orders_box = None                   # khung «Đơn đã mua» (dựng lần đầu mở)
    _orders_open = False
    _history: list[dict] | None = None   # None = chưa tải được lần nào
    _history_loading = False
    _history_error: str | None = None
    _history_msg = ("", "")
    _history_seq = 0                     # câu trả lời của lần hỏi cũ hơn thì bỏ
    _history_limit = ORDERS_STEP

    def _build(self):
        self._account_token = self.app._license.token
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
        self.app._ghost_button(tools, t("mk_orders"), self.open_orders, "list", height=36).pack(side="left", padx=4)

    def _rewrap(self, ev):
        super()._rewrap(ev)
        self._status.configure(wraplength=max(ev.width - 48, 200))

    # ------------------------------------------------------------ vòng đời / danh sách

    def on_show(self):
        # Vừa đăng nhập / đổi tài khoản ở trang Tài khoản → tải lại để biết bài nào đã mua
        self._check_account()
        if self._loaded_once and self.app._license.token != self._token_seen:
            self.reload()
        elif self._loaded_once and self._orders_open:
            self.load_orders()
        super().on_show()

    def reload(self):
        self._token_seen = self.app._license.token
        super().reload()
        if self._orders_open:
            self.load_orders()

    def _poll(self):
        self._check_account()
        super()._poll()

    def _run(self, kind: str, fn, *args):
        """Đơn vừa xác nhận / nốt nghe thử đi kèm tài khoản đã hỏi (_on_for_account): về muộn sau khi đổi tài khoản
        thì bỏ. Các việc khác tự kiểm tra hoặc không chứa dữ liệu riêng của tài khoản."""
        if kind not in ("confirmed", "events"):
            super()._run(kind, fn, *args)
            return
        token = self.app._license.token

        def work():
            try:
                return token, kind, fn(*args), None
            except Exception as exc:
                return token, kind, None, exc
        super()._run("for_account", work)

    def _on_for_account(self, answer, _exc):
        token, kind, data, exc = answer
        if token == self.app._license.token:
            getattr(self, "_on_" + kind)(data, exc)
        elif kind == "confirmed":  # bỏ câu trả lời, nhưng trả lại nút đang khoá
            if data is None:
                self._busy_ids.clear()
            else:
                self._busy_ids.discard(data[0]["id"])
            self._render_detail()

    def _check_account(self):
        """Đăng nhập / đăng xuất / đổi tài khoản → xoá ngay mọi thứ của tài khoản trước; câu trả lời về muộn bị bỏ."""
        token = self.app._license.token
        if token == self._account_token:
            return
        self._account_token = token
        self._orders = {}
        self._pending_preview = None
        self._events.clear()  # có thể là đủ nốt của bài tài khoản trước đã mua
        self._message = None
        self._history, self._history_error, self._history_msg = None, None, ("", "")
        self._history_loading = False
        self._history_seq += 1
        self._history_limit = self.ORDERS_STEP
        self._render_list()
        self._render_detail()
        if self._orders_open:
            self.load_orders()

    def _list_extra(self, ids: list, page: int) -> dict:
        token = self.app._license.token
        try:
            return {"orders": self.client.sheet_orders(), "orders_token": token}
        except CommunityError:
            return {}

    def _apply_list_extra(self, res: dict, page: int):
        if "orders" in res and res.get("orders_token") == self.app._license.token:
            self._orders = res["orders"]

    def _order(self, sid: int) -> dict | None:
        return self._orders.get(sid)

    def _mine(self, s: dict) -> bool:
        return bool(self.app._license.logged_in and s.get("uploader") == self.app._license.username)

    def _owned(self, s: dict) -> bool:
        order = self._order(s["id"])
        return self._mine(s) or bool(order and order.get("status") in OWNED)

    def _can_get(self, s: dict) -> bool:
        """Tải được sheet trả phí này ngay: của mình, hoặc có đơn tải được."""
        order = self._order(s["id"])
        return self._mine(s) or bool(order and order_can_get(order))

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
            label = pay_label(order) if status == "pending" else t("mk_buy", price=fmt_vnd(s.get("price") or 0))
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
            parts += self._part_lines(order)
            if order.get("claimed_at") and _cancel_after(order):
                parts.append(t("mk_cancel_after", when=fmt_when(_cancel_after(order))))
        elif status == "cancelled":
            parts += self._cancelled_lines(order)
            color = C["danger"]
            parts.append(t("mk_preview_hint", n=PREVIEW_SECONDS))
        elif not owned:
            if status in ("refund", "refunded"):
                parts.append(order_status(order))
                color = C["text"]
            parts.append(t("mk_preview_hint", n=PREVIEW_SECONDS))
            if not self.app._license.logged_in:
                parts.append(t("mk_login_hint"))
        if owned and not local and not self._can_get(s):
            # Đơn còn nhưng sheet không tải được (bị gỡ / ẩn): không cho bấm tải, không mở hộp thoại mua
            parts.append(t("mk_unavailable"))
            self._dl_btn.configure(state="disabled", fg_color=C["card2"],
                                   image=icon("download", 15, C["muted"]))
        self._status.configure(text="\n".join(parts), text_color=color)

    @staticmethod
    def _part_lines(order: dict) -> list[str]:
        """Đơn chờ đã nhận một phần tiền: số đã nhận + số còn thiếu (chỉ khi amount_received > 0)."""
        got, missing = _pay_amounts(order)
        if got <= 0:
            return []
        if missing is None:  # số không khớp: không hiện số cần chuyển
            return [t("mk_part_unclear", got=fmt_vnd(got))]
        lines = [t("mk_part_paid", got=fmt_vnd(got), missing=fmt_vnd(missing))]
        if order.get("claimed_at"):
            lines.append(t("mk_part_claimed"))
        return lines

    @staticmethod
    def _cancelled_lines(order: dict) -> list[str]:
        """Đơn đã huỷ vẫn hiện khi bị từ chối lời báo chuyển khoản hoặc web còn giữ một phần tiền."""
        lines = []
        rejected = _rejected_at(order)
        if rejected is not None:
            lines.append(t("mk_claim_rejected", date=fmt_date(rejected)))
            note = str(order.get("note") or "").strip()[:200]
            if note:
                lines.append(t("mk_claim_rejected_reason", note=note))
            lines.append(t("mk_can_rebuy"))
        got = _money(order.get("amount_received"))
        if got > 0:
            lines.append(t("mk_cancelled_held", got=fmt_vnd(got)))
        return lines or [t("mk_order_cancelled")]

    # ------------------------------------------------------------ nghe thử / tải về / mua

    def _detail_job(self, s: dict) -> dict:
        if self._owned(s) and self._can_get(s):
            return self.client.full_detail(s["id"])  # đã mua → nghe đủ bài
        return self.client.detail(s["id"])           # chưa mua → máy chủ chỉ trả vài giây đầu

    def _download_job(self, s: dict):
        return self.client.download(s["id"], app_config.SHEETS_DIR, paid=True)

    def _download(self):
        s = self._selected
        if s is None or s["id"] in self._busy_ids:
            return  # bấm đúp: đang tải rồi thì thôi
        if self._downloaded_path(s["id"]) is not None:
            super()._download()  # đã có trong Thư viện → mở Thư viện
            return
        if self._owned(s):
            if self._can_get(s):
                super()._download()
            else:
                self._say("err", t("mk_unavailable"))  # không đặt đơn mới từ đây
            return
        if not self.app._license.logged_in:
            self._ask_login(t("mk_login_buy"))
            return
        order = self._order(s["id"])
        if order and order.get("status") == "pending":
            self._open_buy(s, order_id=order["id"])
            return
        warned = ()
        if order and holds_money(order):
            if not messagebox.askyesno(t("mk_rebuy_title"),
                                       t("mk_rebuy_held", got=fmt_vnd(_money(order["amount_received"])))):
                return
            warned = (order.get("id"),)
        self._open_buy(s, warned=warned)

    def _open_buy(self, s: dict, order_id: int | None = None, warned=()):
        """order_id: mở lại đúng đơn đó (không bao giờ tạo đơn); None: mua mới. warned: đơn giữ tiền đã cảnh báo."""
        if isinstance(self._buy, ctk.CTkToplevel) and self._buy.winfo_exists():
            return  # bấm đúp
        self.stop_preview()
        self._buy = BuyDialog(self, s, self._on_paid, order_id=order_id, warned=warned)

    def _on_paid(self, s: dict, order: dict):
        """BuyDialog: tiền đã về → ghi nhận đơn, bỏ nốt nghe thử (chỉ vài giây) và tải bài về Thư viện."""
        self._orders[s["id"]] = order
        self._events.pop(s["id"], None)
        self._render_list()
        if self._orders_open:
            self.load_orders()
            if order_can_get(order) and self._downloaded_path(s["id"]) is None:
                self._order_download(order)
            else:
                self._render_detail()
        elif self._selected is not None and self._selected["id"] == s["id"] and self._can_get(s):
            super()._download()
        else:
            self._render_detail()

    def _on_order_changed(self, s: dict, order: dict | None):
        """BuyDialog đóng khi chưa trả (đơn chờ / đã huỷ) → nút đổi «Tiếp tục thanh toán» / «Mua».
        None = chưa đặt đơn nào: giữ nguyên những gì đang biết."""
        if order is not None:
            known = self._orders.get(s["id"])
            same = known is not None and known.get("id") == order.get("id")
            cancelled = order.get("status") == "cancelled"
            if cancelled and not _keeps_notice(order):
                if same:
                    del self._orders[s["id"]]
            elif same or known is None or orders_by_sheet([{**order, "kind": "sheet", "sheet_id": s["id"]},
                                                           {**known, "kind": "sheet", "sheet_id": s["id"]}]
                                                          )[s["id"]].get("id") == order.get("id"):
                self._orders[s["id"]] = order
            if cancelled or self._orders_open:
                self.load_orders()  # có thể còn đơn cũ hơn mà web đang giữ tiền
        self._render_detail()

    # ------------------------------------------------------------ «Đơn đã mua»

    def open_orders(self):
        """Danh sách mọi đơn của tài khoản, kể cả sheet đã ẩn / không còn bán — không phụ thuộc danh sách công khai."""
        self._pending_preview = None
        self.stop_preview()
        if self._orders_box is None:
            self._build_orders()
        if not self._orders_open:
            self._orders_open = True
            self._orders_hidden = self.grid_slaves(row=1)
            for w in self._orders_hidden:
                w.grid_remove()
            self._orders_box.grid(row=1, column=0, columnspan=2, sticky="nsew")
        self._history_msg = ("", "")
        self.load_orders()

    def close_orders(self):
        if not self._orders_open:
            return
        self._orders_open = False
        self._orders_box.grid_remove()
        for w in self._orders_hidden:
            w.grid()
        self._render_detail()

    def _build_orders(self):
        app = self.app
        box = self._orders_box = app._card(self)
        box.grid_columnconfigure(0, weight=1)
        box.grid_rowconfigure(2, weight=1)
        head = ctk.CTkFrame(box, fg_color="transparent")
        head.grid(row=0, column=0, sticky="ew", padx=18, pady=(14, 6))
        head.grid_columnconfigure(1, weight=1)
        app._ghost_button(head, t("mk_orders_back"), self.close_orders, "prev", width=90).grid(row=0, column=0)
        ctk.CTkLabel(head, text=t("mk_orders"), font=font(16, "bold"), text_color=C["text"], anchor="w").grid(
            row=0, column=1, sticky="ew", padx=14)
        app._ghost_button(head, t("mk_orders_web"), lambda: app._open_url(self.client.orders_url), "link").grid(
            row=0, column=2, padx=(0, 8))
        self._orders_refresh = app._ghost_button(head, "" if icon("refresh") else "⟳", self.load_orders, "refresh",
                                                 width=36)
        self._orders_refresh.grid(row=0, column=3)
        self._orders_msg = ctk.CTkLabel(box, text="", font=font(12), anchor="w", justify="left", wraplength=600)
        self._orders_msg.grid(row=1, column=0, sticky="ew", padx=20)
        self._orders_scroll = AutoScrollFrame(box)
        self._orders_scroll.grid(row=2, column=0, sticky="nsew", padx=(14, 6), pady=(4, 14))
        self._orders_scroll.grid_columnconfigure(0, weight=1)
        self._orders_labels: list = []
        self._orders_wrap = 600
        box.bind("<Configure>", self._rewrap_orders, add="+")

    def _rewrap_orders(self, ev):
        self._orders_wrap = max(ev.width - 320, 200)
        for label in self._orders_labels:
            label.configure(wraplength=self._orders_wrap)
        self._orders_msg.configure(wraplength=max(ev.width - 48, 200))

    def load_orders(self):
        """Hỏi lại đơn ở luồng phụ → _on_orders_loaded (cập nhật cả trang bán lẫn «Đơn đã mua»)."""
        self._history_seq += 1
        seq, token = self._history_seq, self.app._license.token
        self._history_loading = bool(token)
        self._history_error = None
        if token:
            def work():
                try:
                    return seq, token, self.client.orders(), None
                except Exception as exc:  # lỗi đi kèm seq / token để biết còn cần không
                    return seq, token, None, exc
            self._run("orders_loaded", work)
        self._render_orders()

    def _on_orders_loaded(self, data, _exc):
        seq, token, orders, exc = data
        if seq != self._history_seq or token != self.app._license.token:
            return  # đã hỏi lại hoặc đổi tài khoản
        self._history_loading = False
        if exc is not None:
            self._history_error = error_text(exc)
        else:
            self._history = orders
            self._orders = orders_by_sheet(orders)
            self._render_list()
            self._render_detail()
        self._render_orders()

    def _order_lines(self, order: dict) -> list[str]:
        """Dòng chữ dưới tên của 1 đơn (chữ thường, kể cả lý do do máy chủ gửi)."""
        status, sid = order.get("status"), order.get("sheet_id")
        price = _money(order.get("amount"))
        lines = [order_status(order)]
        if price:
            lines[0] += "  ·  " + t("mk_order_price", price=fmt_vnd(price))
        if status == "pending":
            lines += self._part_lines(order)
            if order.get("claimed_at") and _cancel_after(order):
                lines.append(t("mk_cancel_after", when=fmt_when(_cancel_after(order))))
        elif _keeps_notice(order):
            best = self._orders.get(sid) or {}
            skip = t("mk_can_rebuy") if sid is None or best.get("status") in OWNED else None
            lines += [x for x in self._cancelled_lines(order) if x != skip]
        elif status in OWNED and sid is not None and not order_can_get(order):
            lines.append(t("mk_unavailable"))
        return lines

    def _render_orders(self):
        if self._orders_box is None or not self._orders_open:
            return
        box = self._orders_scroll
        top = box._parent_canvas.yview()[0]
        for w in box.winfo_children():
            w.destroy()
        self._orders_labels = []
        logged_in = self.app._license.logged_in
        kind, text = self._history_msg
        if logged_in and self._history:
            # đã có danh sách: trạng thái tải / lỗi hiện phía trên, không xoá danh sách
            if self._history_error:
                kind, text = "err", self._history_error
            elif self._history_loading and not text:
                text = t("com_loading")
        self._orders_msg.configure(text=text, text_color={"ok": C["success"], "err": C["danger"]}.get(kind, C["muted"]))
        self._orders_refresh.configure(state="normal" if logged_in and not self._history_loading else "disabled")
        if not logged_in:
            self._orders_note(t("mk_orders_login"), t("mk_orders_login_btn"),
                              lambda: self.app._show_page("account"), "account")
            return
        if not self._history:
            if self._history_loading:
                self._orders_note(t("com_loading"))
            elif self._history_error:
                self._orders_note(self._history_error, t("mk_orders_retry"), self.load_orders, "refresh", C["danger"])
            else:
                self._orders_note(t("mk_orders_empty"))
            return
        for i, order in enumerate(self._history[:self._history_limit]):
            self._order_card(i, order)
        if len(self._history) > self._history_limit:
            self.app._ghost_button(box, t("com_more"), self._more_orders, "next").grid(row=self._history_limit,
                                                                                       column=0, pady=10)
        self.after_idle(lambda: box.winfo_exists() and box._parent_canvas.yview_moveto(top))

    def _more_orders(self):
        self._history_limit += self.ORDERS_STEP
        self._render_orders()

    def _orders_note(self, text: str, btn: str = "", command=None, btn_icon: str | None = None, color=None):
        ctk.CTkLabel(self._orders_scroll, text=text, font=font(13), text_color=color or C["muted"],
                     wraplength=self._orders_wrap).grid(row=0, column=0, pady=(40, 10))
        if btn:
            self.app._ghost_button(self._orders_scroll, btn, command, btn_icon).grid(row=1, column=0)

    def _order_card(self, row: int, order: dict):
        card = ctk.CTkFrame(self._orders_scroll, fg_color=C["card2"], corner_radius=12)
        card.grid(row=row, column=0, sticky="ew", padx=(0, 8), pady=4)
        card.grid_columnconfigure(0, weight=1)
        title = ctk.CTkLabel(card, text=self._order_title(order), font=font(13, "bold"), text_color=C["text"],
                             anchor="w", justify="left", wraplength=self._orders_wrap)
        title.grid(row=0, column=0, sticky="ew", padx=14, pady=(8, 0))
        body = ctk.CTkLabel(card, text="\n".join(self._order_lines(order)), font=font(12), anchor="w", justify="left",
                            text_color=C["danger"] if _keeps_notice(order) else C["muted"],
                            wraplength=self._orders_wrap)
        body.grid(row=1, column=0, sticky="ew", padx=14, pady=(0, 8))
        self._orders_labels += [title, body]
        sid = order.get("sheet_id")
        if order.get("status") == "pending" and order.get("kind") == "sheet" and sid is not None:
            btn = self.app._primary_button(card, pay_label(order), lambda: self._order_continue(order), "market",
                                           height=34, font=font(13, "bold"))
        elif order_can_get(order):
            local, busy = self._downloaded_path(sid) is not None, sid in self._busy_ids
            btn = self.app._ghost_button(
                card, t("com_open_library") if local else t("com_downloading") if busy else t("com_download"),
                lambda: self._order_download(order), "library" if local else "download", fg_color=C["card"])
            btn.configure(state="disabled" if busy else "normal")
        else:
            return
        btn.grid(row=0, column=1, rowspan=2, padx=12, pady=8)

    @staticmethod
    def _order_title(order: dict) -> str:
        return " ".join(str(order.get("title") or "").split())[:120] or t("mk_order_untitled", id=order.get("id"))

    def _order_continue(self, order: dict):
        """«Thanh toán tiếp»: hộp thoại hỏi lại đơn rồi chỉ mở đúng đơn này."""
        self._history_msg = ("", "")
        self._open_buy({"id": order["sheet_id"], "title": self._order_title(order),
                        "uploader": order.get("creator") or "", "price": order.get("amount")}, order_id=order["id"])

    def _order_download(self, order: dict):
        sid = order.get("sheet_id")
        if sid in self._busy_ids or not order_can_get(order):
            return
        local = self._downloaded_path(sid)
        if local is not None:
            self.app._show_page("library")
            self.app._load_library(select=str(local))
            return
        self._busy_ids.add(sid)
        token = self.app._license.token

        def work():
            try:
                return sid, token, self._download_job({"id": sid}), None
            except Exception as exc:
                return sid, token, None, exc
        self._run("order_downloaded", work)
        self._history_msg = ("", "")
        self._render_orders()
        self._render_detail()

    def _on_order_downloaded(self, data, _exc):
        sid, token, path, exc = data
        self._busy_ids.discard(sid)
        if path is not None:
            self.app._load_library()
        if token == self.app._license.token:
            self._history_msg = (("err", error_text(exc)) if exc is not None else
                                 ("ok", t("com_downloaded", name=path.stem)))
        self._render_list()
        self._render_detail()
        self._render_orders()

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
    """Mua 1 sheet: hỏi lại các đơn → tạo đơn (hoặc mở lại đơn đang chờ) → QR + thông tin chuyển khoản → chờ tiền về
    → báo trang tải về. Có order_id: chỉ mở đúng đơn đó, không bao giờ tạo đơn. Đơn đang chờ luôn mở theo số đơn, vì
    buy() của máy chủ huỷ đơn chờ khi giá đã đổi, dù người mua có thể đã chuyển tiền cho đơn đó."""

    def __init__(self, page: MarketPage, sheet: dict, on_paid, order_id: int | None = None, warned=()):
        super().__init__(page.app, t("mk_buy_title"), width=480)
        self.page, self.app, self.client = page, page.app, page.client
        self.sheet, self.on_paid = sheet, on_paid
        self.order: dict | None = None
        self._order_id, self._warned = order_id, set(warned)
        self._token = page.app._license.token
        self._show_pay = False  # đơn đã báo chuyển khoản: người mua bấm xem lại thông tin chuyển khoản
        self._unsure = False  # lệnh đổi đơn chưa có trả lời tốt → đóng hộp thoại thì trang phải hỏi lại đơn
        self._q: queue.Queue = queue.Queue()
        self._busy = False
        self._poll_until = time.monotonic() + PAY_POLL_MINUTES * 60
        self._poll_job = None
        self._qr = None
        self._qr_shown = False
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.bind("<Escape>", lambda _e: self.close())

        ctk.CTkLabel(self, text=t("mk_buy_title"), font=font(17, "bold"), text_color=C["text"], anchor="w").grid(
            row=0, column=0, sticky="ew", padx=22, pady=(20, 2))
        self._sub = ctk.CTkLabel(self, text="", font=font(12), text_color=C["muted"], anchor="w", justify="left",
                                 wraplength=self._dlg_w - 44)
        self._sub.grid(row=1, column=0, sticky="ew", padx=22)
        self._render_sheet(sheet.get("price"))
        self._body = ctk.CTkFrame(self, fg_color=C["accent_soft"], corner_radius=12)
        self._body.grid(row=2, column=0, sticky="ew", padx=22, pady=(12, 0))
        self._body.grid_columnconfigure(1, weight=1)
        self._body.grid_remove()  # chỉ hiện khi có đơn đang chờ tiền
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
        self._say("", t("mk_checking"))
        self._sync_buttons()
        self._run("looked", lambda: self.client.orders())
        self.after(POLL_MS, self._drain)

    def _render_sheet(self, amount):
        """Dòng phụ: tên sheet + giá của đơn (giá sheet có thể đã khác giá lúc đặt đơn)."""
        s = self.sheet
        text = t("mk_order_sheet", title=s["title"], u=s["uploader"]) if s.get("uploader") else s["title"]
        self._sub.configure(text=f"{text} · {fmt_vnd(_money(amount))}" if _money(amount) else text)

    # ------------------------------------------------------------ luồng phụ

    def _run(self, kind, fn):
        self._busy = True
        if kind in ("created", "claimed", "cancelled"):
            self._unsure = True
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
        if self.app._license.token != self._token:
            self.close()  # đổi tài khoản / hết phiên: đơn này không còn là của người đang dùng
            return
        try:
            while True:
                kind, data, exc = self._q.get_nowait()
                self._busy = False
                if exc is None and kind in ("created", "claimed", "cancelled"):
                    self._unsure = False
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
        wait = claimed and (_cancel_after(self.order) or 0) > time.time()  # báo nhầm: chưa huỷ được
        self._cancel_btn.configure(state="normal" if can and not wait else "disabled")

    # ------------------------------------------------------------ đơn

    def _on_looked(self, orders, exc):
        """Vừa hỏi lại các đơn: đã mua → dừng; đơn cần mở / đang chờ → hỏi đúng đơn đó; không có gì → mới đặt đơn."""
        if exc is not None:
            self._say("err", error_text(exc))
            return
        best = orders_by_sheet(orders).get(self.sheet["id"]) or {}
        if best.get("status") in OWNED and best.get("id") != self._order_id:
            self._say("ok", t("mk_already_bought"))
            self.page.reload()
            return
        if self._order_id is None and best.get("status") == "pending":
            self._order_id = best["id"]
        if self._order_id is not None:
            self._run("opened", lambda: self.client.order(self._order_id))
            return
        held = [o for o in orders if o.get("sheet_id") == self.sheet["id"] and holds_money(o)]
        if any(o.get("id") not in self._warned for o in held):
            got = sum(_money(o["amount_received"]) for o in held)
            go = messagebox.askyesno(t("mk_rebuy_title"), t("mk_rebuy_held", got=fmt_vnd(got)), parent=self)
            if not self.winfo_exists():
                return
            if not go or self.app._license.token != self._token:
                self.close()
                return
        self._say("", t("mk_creating"))
        self._run("created", lambda: self.client.buy(self.sheet["id"]))

    def _on_opened(self, order, exc):
        if exc is None and order.get("id") == self._order_id:
            self._set_order(order)
            self._schedule_poll()
        elif isinstance(exc, CommunityError) and exc.code == "not_found":
            self._say("err", t("mk_order_gone"))
            self.page.reload()
        else:
            self._say("err", error_text(exc or CommunityError("server_error")))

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
            text = (t("mk_waiting_claimed") if order.get("claimed_at") else
                    t("mk_waiting_auto") if (order.get("payment") or {}).get("auto") else t("mk_waiting"))
            extra = MarketPage._part_lines(order)
            if self._qr_shown and _pay_amounts(order)[0] > 0:
                extra.append(t("mk_part_qr"))
            if order.get("claimed_at") and _cancel_after(order):
                extra.append(t("mk_cancel_after", when=fmt_when(_cancel_after(order))))
            self._say("", "\n".join([text, *extra]))
        elif order.get("status") == "cancelled":
            self._say("err", "\n".join(MarketPage._cancelled_lines(order)))
        else:
            self._say("err", order_status(order))

    def _hide_pay(self) -> bool:
        """Đã báo chuyển khoản mà web chưa nhận đồng nào: hiện mã QR ngay thì dễ chuyển tiền lần nữa."""
        return bool(self.order.get("claimed_at")) and _pay_amounts(self.order)[0] <= 0 and not self._show_pay

    def _reveal_pay(self):
        self._show_pay = True
        self._render_payment()

    def _render_payment(self):
        self._qr_shown = False
        for w in self._body.winfo_children():
            w.destroy()
        order = self.order or {}
        hide = order.get("status") == "pending" and self._hide_pay()
        self._render_sheet(None if hide else order.get("amount"))
        if (self.order or {}).get("status") != "pending":
            self._body.grid_remove()  # đơn không chờ tiền: không để lại mã QR / số tài khoản nào
            return
        self._body.grid()
        pay = (self.order or {}).get("payment")
        if not pay:
            ctk.CTkLabel(self._body, text=t("mk_pay_missing"), font=font(12), text_color=C["danger"],
                         wraplength=self._dlg_w - 76, justify="left").grid(row=0, column=0, columnspan=3,
                                                                           sticky="w", padx=16, pady=12)
            return
        if hide:
            ctk.CTkLabel(self._body, text=t("mk_claimed_no_pay", content=pay.get("content") or ""),
                         font=font(13, "bold"), text_color=C["text"], wraplength=self._dlg_w - 76,
                         justify="left").grid(row=0, column=0, columnspan=3, sticky="w", padx=16, pady=(12, 6))
            self.app._ghost_button(self._body, t("mk_show_pay"), self._reveal_pay, "info", fg_color=C["card"]).grid(
                row=1, column=0, columnspan=3, sticky="w", padx=16, pady=(0, 12))
            return
        r = 0
        got, missing = _pay_amounts(self.order)
        amount = pay.get("amount")
        qr = pay.get("qr")
        if got > 0:  # đã trả một phần: số tiền + QR chỉ xin phần còn thiếu (máy chủ ghi cả giá đơn)
            amount = missing
            qr = qr_with_amount(qr, missing) if qr and missing else None
        if qr:
            if not self._qr or self._qr[0] != qr:
                self._qr = (qr, qr_image(qr))
            if self._qr[1] is not None:
                self._qr_shown = True
                tile = ctk.CTkFrame(self._body, fg_color="#ffffff", corner_radius=12)
                tile.grid(row=r, column=0, columnspan=3, pady=(12, 4))
                ctk.CTkLabel(tile, text="", image=self._qr[1]).pack(padx=10, pady=(10, 0))
                ctk.CTkLabel(tile, text=t("account_pay_scan"), font=font(12, "bold"), text_color="#1f2430").pack(
                    pady=(2, 8))
                r += 1
        fields = [(t("account_pay_bank"), pay.get("bank"), False),
                  (t("account_pay_number"), pay.get("account_number"), True),
                  (t("account_pay_name"), pay.get("account_name"), False)]
        if got > 0:
            fields.append((t("mk_part_received"), fmt_vnd(got), False))
            if missing is not None:  # số không khớp → không hiện / chép số tiền nào
                fields.append((t("mk_part_missing"), fmt_vnd(missing), str(missing)))
        else:
            fields.append((t("account_pay_amount"), fmt_vnd(amount), False))
        fields.append((t("account_pay_content"), pay.get("content"), True))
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
                text = copyable if isinstance(copyable, str) else value  # tiền: chép số trơn, không "20.000đ"
                btn.configure(command=lambda v=text, b=btn: self._copy(v, b))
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
        if self.app._license.token == self._token:
            self.on_paid(sheet, order)

    def close(self):
        if self._poll_job is not None:
            self.after_cancel(self._poll_job)
            self._poll_job = None
        order, sheet = self.order, self.sheet
        self.destroy()
        if self.app._license.token != self._token:
            return
        self.page._on_order_changed(sheet, order)
        if self._unsure:
            self.page.reload()

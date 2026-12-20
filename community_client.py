"""
community_client.py
-------------------
Phía app của thư viện sheet cộng đồng (máy chủ: server/community.py, cùng máy chủ license, dùng chung tài khoản).

    client = CommunityClient(license_client.get_client())
    page = client.search("bac bling", sort="top")         # {"items": [...], "page", "pages", "total"}
    detail = client.detail(12)                           # {"sheet": meta, "events": [[time, key_idx, dur]...]}
    path = client.download(12, app_config.SHEETS_DIR)    # lưu vào thư viện, trả đường dẫn file
    client.upload(path, title, artist, description)      # cần đăng nhập
    client.like(12, True) / client.report(12, "spam", "")    # thích / báo cáo cần đăng nhập

Sheet trả phí (chợ sheet, server/market.py — creator đã duyệt đặt giá; mọi hàm cần đăng nhập):
    client.search(price="paid")                          # chỉ sheet có giá ("free" = chỉ miễn phí, "" = tất cả)
    order = client.buy(12)                               # đơn mua: order["payment"] = tài khoản, nội dung CK, VietQR
    client.order(order["id"]) / client.claim(id) / client.cancel(id) / client.confirm(id)
    client.orders()                                      # đơn của tài khoản (mới nhất trước)
    client.full_detail(12) / client.download(12, folder, paid=True)   # đã mua (hoặc là người đăng)

Lỗi → CommunityError(code): mã của máy chủ ("duplicate", "not_logged_in"...) hoặc "network" / "insecure_url".
Gọi trong luồng phụ (mỗi hàm chặn tới khi máy chủ trả lời, tối đa TIMEOUT giây).
"""

import json
import math
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import app_config

TIMEOUT = 15
UPLOAD_TIMEOUT = 60
MAX_SHEET_FILE = 1_500_000      # máy chủ nhận tối đa 1.5 triệu ký tự
WEB_PATH = "/"                  # trang web cộng đồng nằm ở gốc máy chủ (bản thật: tên miền riêng app_config.WEB_URL)
KEY_LAYOUT = ["y", "u", "i", "o", "p", "h", "j", "k", "l", ";", "n", "m", ",", ".", "/"]


# Trạng thái đơn mua sheet còn hiệu lực: người mua tải được sheet (giống market.OWNED phía máy chủ)
OWNED = ("held", "disputed", "released", "paid_out")


class CommunityError(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def safe_name(name: str) -> str:
    """Tên bài → tên file hợp lệ trên Windows (giống gui.safe_filename)."""
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', " ", name or "").strip().rstrip(". ")
    return name[:80] or "sheet"


def events_to_sheet(meta: dict, events: list) -> dict:
    """[[time, key_index, duration], ...] của máy chủ → sheet đúng định dạng app."""
    return {
        "title": meta.get("title", ""),
        "artist": meta.get("artist", ""),
        "source_community": meta.get("id"),
        "uploader": meta.get("uploader", ""),
        "root_note": "C4",
        "key_layout": KEY_LAYOUT,
        "events": [{"time": float(t), "duration": float(d), "key": KEY_LAYOUT[int(k)]}
                   for t, k, d in events if 0 <= int(k) < len(KEY_LAYOUT)],
    }


class CommunityClient:
    def __init__(self, license, server_url: str | None = None):
        self.license = license  # license_client.LicenseClient: token + mã thiết bị
        self.server_url = (server_url if server_url is not None else license.server_url).rstrip("/")

    @property
    def configured(self) -> bool:
        return bool(self.server_url)

    @property
    def _web_base(self) -> str:
        # Máy chủ thật → tên miền web riêng; máy chủ thử (localhost) phục vụ web ở chính gốc của nó
        if app_config.WEB_URL and self.server_url == app_config.LICENSE_SERVER_URL.rstrip("/"):
            return app_config.WEB_URL.rstrip("/")
        return self.server_url

    @property
    def web_url(self) -> str:
        return self._web_base + WEB_PATH

    def sheet_url(self, sheet_id: int) -> str:
        return f"{self._web_base}/#/sheet/{int(sheet_id)}"

    @property
    def orders_url(self) -> str:
        return f"{self._web_base}/#/orders"

    # ---------------------------------------------------------------- HTTP

    def _request(self, path: str, body: dict | None = None, timeout: float = TIMEOUT):
        if not self.configured:
            raise CommunityError("not_configured")
        parsed = urllib.parse.urlparse(self.server_url)
        local = parsed.hostname in ("localhost", "127.0.0.1", "::1")
        if parsed.scheme != "https" and not (parsed.scheme == "http" and local):
            raise CommunityError("insecure_url")  # có gửi token đăng nhập → chỉ qua https
        data = None if body is None else json.dumps(body).encode("utf-8")
        req = urllib.request.Request(self.server_url + path, data=data, method="GET" if body is None else "POST",
                                     headers={"Content-Type": "application/json",
                                              "User-Agent": f"SkyAutoPlayer/{app_config.APP_VERSION}"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read()
        except urllib.error.HTTPError as exc:
            try:
                err = json.loads(exc.read() or b"{}")
            except ValueError:
                err = {}
            code = str(err.get("error") or f"http_{exc.code}")
            if code == "not_logged_in" and body and body.get("token"):
                self.license.session_expired()
            raise CommunityError(code) from None
        except (urllib.error.URLError, OSError):
            raise CommunityError("network") from None
        try:
            out = json.loads(raw or b"{}")
        except ValueError:
            raise CommunityError("server_error") from None
        if isinstance(out, dict) and out.get("ok") is False:
            raise CommunityError(str(out.get("error") or "server_error"))
        return out

    def _need_login(self) -> str:
        token = self.license.token
        if not token:
            raise CommunityError("not_logged_in")
        return token

    # ---------------------------------------------------------------- đọc

    def search(self, q: str = "", sort: str = "new", page: int = 1, price: str = "") -> dict:
        """price: "" = tất cả, "free" = chỉ sheet miễn phí, "paid" = chỉ sheet trả phí."""
        qs = urllib.parse.urlencode({k: v for k, v in (("q", q.strip()), ("sort", sort), ("page", page),
                                                       ("price", price)) if v})
        return self._request("/api/community/sheets?" + qs)

    def detail(self, sheet_id: int) -> dict:
        return self._request(f"/api/community/sheets/{int(sheet_id)}")

    def liked(self, ids: list[int]) -> set[int]:
        """Bài nào trong ids tài khoản này đã thích. Chưa đăng nhập → rỗng (thích cần tài khoản)."""
        if not ids or not self.license.token:
            return set()
        return set(self._request("/api/community/liked", {"token": self.license.token,
                                                          "ids": list(ids)[:200]}).get("ids", []))

    def download(self, sheet_id: int, folder: Path, paid: bool = False) -> Path:
        """Tải sheet về thư mục thư viện. Đã tải bài này rồi (cùng source_community) thì ghi đè file cũ;
        trùng tên với bài khác thì thêm " (2)", " (3)"... paid=True: sheet trả phí đã mua (cần đăng nhập)."""
        if paid:
            resp = self._request("/api/market/file", {"token": self._need_login(), "id": int(sheet_id)})
            data = resp.get("data") if isinstance(resp, dict) else None
        else:
            data = self._request(f"/api/community/sheets/{int(sheet_id)}/file")
        if not isinstance(data, dict) or not isinstance(data.get("events"), list):
            raise CommunityError("server_error")
        folder = Path(folder)
        folder.mkdir(parents=True, exist_ok=True)
        existing = find_downloaded(folder, data.get("source_community"))
        if existing is not None:
            dest = existing
        else:
            base = safe_name(str(data.get("title") or f"sheet {sheet_id}"))
            dest = folder / f"{base}.json"
            n = 2
            while dest.exists():
                dest = folder / f"{base} ({n}).json"
                n += 1
        tmp = dest.with_name(dest.name + ".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, dest)
        return dest

    def donate_info(self) -> dict:
        """Trang Ủng hộ: {bank, account_number, account_name, content, qr, message, links} (GET /api/donate)."""
        resp = self._request("/api/donate")
        info = resp.get("donate") if isinstance(resp, dict) else None
        if not isinstance(info, dict):
            raise CommunityError("donate_unavailable")
        return info

    def mine(self) -> dict:
        return self._request("/api/community/mine", {"token": self._need_login()})

    # ---------------------------------------------------------------- ghi

    def upload(self, path, title: str, artist: str = "", description: str = "") -> dict:
        """Đăng 1 sheet trong thư viện lên cộng đồng → meta của bài vừa đăng."""
        token = self._need_login()
        path = Path(path)
        try:
            if path.stat().st_size > MAX_SHEET_FILE * 4:
                raise CommunityError("sheet_too_large")
            content = read_sheet_text(path.read_bytes())
        except OSError:
            raise CommunityError("bad_sheet") from None
        if len(content) > MAX_SHEET_FILE:
            raise CommunityError("sheet_too_large")
        resp = self._request("/api/community/upload", {"token": token, "title": title, "artist": artist,
                                                       "description": description, "content": content},
                             timeout=UPLOAD_TIMEOUT)
        return resp["sheet"]

    def like(self, sheet_id: int, like: bool) -> dict:
        return self._request("/api/community/like", {"token": self._need_login(), "id": int(sheet_id),
                                                     "like": bool(like)})

    def report(self, sheet_id: int, reason: str, note: str = "") -> None:
        self._request("/api/community/report", {"token": self._need_login(), "id": int(sheet_id),
                                                "reason": reason, "note": note})

    def delete(self, sheet_id: int) -> None:
        self._request("/api/community/delete", {"token": self._need_login(), "id": int(sheet_id)})

    # ---------------------------------------------------------------- sheet trả phí (chợ sheet)

    def _market(self, name: str, **body):
        return self._request("/api/market/" + name, {"token": self._need_login(), **body})

    def full_detail(self, sheet_id: int) -> dict:
        """Đủ nốt của sheet trả phí đã mua / của mình (detail() chỉ trả vài giây đầu để nghe thử)."""
        return self._market("sheet", id=int(sheet_id))

    def orders(self) -> list[dict]:
        """Đơn của tài khoản (mua sheet, thưởng xin sheet, gói), mới nhất trước. Đơn đã huỷ chỉ có khi bị từ chối lời báo chuyển khoản
        hoặc web còn giữ một phần tiền (máy chủ cũ: không có)."""
        items = self._market("orders").get("items", [])
        return [o for o in items if isinstance(o, dict)] if isinstance(items, list) else []

    def sheet_orders(self) -> dict[int, dict]:
        """Đơn đáng kể nhất theo số bài (orders_by_sheet). Chưa đăng nhập → rỗng."""
        return orders_by_sheet(self.orders()) if self.license.token else {}

    def buy(self, sheet_id: int) -> dict:
        """Tạo (hoặc dùng lại) đơn mua sheet → order, kèm order["payment"] = thông tin chuyển khoản."""
        return self._market("buy", sheet_id=int(sheet_id))["order"]

    def order(self, order_id: int) -> dict:
        return self._market("order", id=int(order_id))["order"]

    def claim(self, order_id: int) -> dict:
        """«Tôi đã chuyển khoản» → chủ app đối chiếu (khi máy chủ chưa tự nhận tiền)."""
        return self._market("claim", id=int(order_id))["order"]

    def cancel(self, order_id: int) -> dict:
        return self._market("cancel", id=int(order_id))["order"]

    def confirm(self, order_id: int) -> dict:
        """Người mua xác nhận sheet ổn → tiền chuyển cho creator (không khiếu nại được nữa)."""
        return self._market("confirm", id=int(order_id))["order"]


def holds_money(order: dict) -> bool:
    """Đơn đã huỷ mà web còn giữ một phần tiền của người mua (máy chủ cũ không gửi amount_received → False)."""
    got = order.get("amount_received")
    return (order.get("status") == "cancelled" and isinstance(got, (int, float)) and not isinstance(got, bool)
            and math.isfinite(got) and got >= 1)


def orders_by_sheet(orders: list[dict]) -> dict[int, dict]:
    """{sheet_id: đơn} từ danh sách mới nhất trước: giữ đơn mới nhất, trừ khi đơn cũ hơn còn hiệu lực (OWNED);
    đơn huỷ không giữ tiền cũng nhường chỗ cho đơn cũ hơn đang chờ / còn giữ tiền."""
    out: dict[int, dict] = {}
    for order in orders:
        sid = order.get("sheet_id")
        if order.get("kind") not in ("sheet", "bounty") or not isinstance(sid, int):
            continue
        best = out.get(sid)
        if (best is None or (best.get("status") not in OWNED and order.get("status") in OWNED)
                or (best.get("status") == "cancelled" and not holds_money(best)
                    and (order.get("status") == "pending" or holds_money(order)))):
            out[sid] = order
    return out


def read_sheet_text(raw: bytes) -> str:
    """Nội dung file sheet → chữ. Sky hay xuất UTF-16 (có hoặc không BOM) — giống sky_importer._read_text."""
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16")
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw.decode("utf-8-sig")
    if len(raw) >= 4 and raw[1] == 0 and raw[3] == 0:
        return raw.decode("utf-16-le", errors="replace")
    for enc in ("utf-8", "cp1252"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    raise CommunityError("bad_sheet")


def find_downloaded(folder: Path, sheet_id) -> Path | None:
    """File trong thư viện đã tải từ bài cộng đồng sheet_id (trường source_community), không có → None."""
    if sheet_id is None:
        return None
    for path in Path(folder).glob("*.json"):
        try:
            with open(path, encoding="utf-8") as f:
                head = f.read(4096)  # source_community nằm ở đầu file (do máy chủ ghi)
        except (OSError, UnicodeDecodeError):
            continue
        if '"source_community"' not in head:
            continue
        try:
            if json.loads(path.read_text(encoding="utf-8")).get("source_community") == sheet_id:
                return path
        except (OSError, ValueError, AttributeError):
            continue
    return None

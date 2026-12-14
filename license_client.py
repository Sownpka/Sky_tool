"""
license_client.py
-----------------
Phía app của hệ thống tài khoản (máy chủ: server/license_server.py).

Từ 2026-12-12: phải đăng nhập mới vào được app (gui khoá mọi trang trừ Tài khoản khi logged_in = False). Đăng nhập
rồi thì mọi tính năng mở (Convert, Sửa nốt). Chỉ creator đã xác minh mới bán được sheet (đặt giá — làm trên web,
máy chủ kiểm ở market.check_price); app hiện trạng thái đó (can_sell). Cờ creator lấy từ POST /api/market/me
(creator.status == "approved") lúc đăng nhập + mỗi lần refresh(), lưu trong license.json để dùng offline.
Phần phiếu mở khoá, code, nâng cấp bên dưới còn giữ cho máy chủ + test (tài khoản cũ đã mua vẫn còn dữ liệu),
giao diện app không dùng tới.

Máy chủ trả về một "phiếu" (lease) ký Ed25519: {tài khoản, mã thiết bị, hết hạn}. App kiểm chữ ký bằng
public key nhúng sẵn (app_config.LICENSE_PUBLIC_KEY) nên:
  - sửa file license.json không tự mở khoá được;
  - máy chủ tạm tắt thì app vẫn dùng được tới khi phiếu hết hạn (mặc định 3 ngày);
  - code bị thu hồi (đổi thiết bị) → lần kiểm tra online kế tiếp app khoá lại.

Nâng cấp tài khoản: khách chuyển khoản theo thông tin máy chủ trả về (resp["payment"]: số tài khoản, số tiền,
nội dung = mã đơn riêng của máy này, chuỗi QR VietQR). Máy chủ bật thanh toán tự động (payment["auto"]) thì
tiền về là máy chủ tự mở khoá — trang Tài khoản hỏi lại mỗi PAY_POLL_SECONDS giây. Dự phòng: gửi ảnh chuyển
khoản (submit_upgrade) → chủ app duyệt → tài khoản mở khoá vĩnh viễn trên máy này.

Đăng nhập bằng Google (google_sign_in): app mở trình duyệt tới máy chủ (/auth/google/start), Google xong thì
trình duyệt quay về một cổng tạm trên 127.0.0.1 của app kèm vé dùng 1 lần; app đổi vé + verifier bí mật (như PKCE)
lấy phiên. Google chưa gắn tài khoản → tạo tài khoản mới (google_register) hoặc gắn tài khoản cũ bằng tên + mật
khẩu cũ một lần (google_link). Không còn đăng nhập bằng mật khẩu (máy chủ trả google_only).

Mã thiết bị = SHA-256 của MachineGuid Windows (đổi khi cài lại Windows → phải xin code mới).
Trạng thái đăng nhập lưu ở %APPDATA%\\SkyAutoPlayer\\license.json (không nằm cạnh .exe, để chép
thư mục app sang máy khác không mang theo phiên đăng nhập). Token phiên trong file được mã hoá bằng DPAPI của
Windows (khoá gắn với tài khoản Windows đang dùng — "token_dpapi"): chép file sang máy / người dùng Windows khác
không giải mã được → coi như chưa đăng nhập. File cũ còn token dạng chữ thường → lần đọc đầu tự ghi lại bản mã hoá.
"""

import base64
import hashlib
import json
import os
import secrets
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid
import webbrowser
try:
    import ctypes
except ImportError:  # pragma: no cover
    ctypes = None
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlparse

import app_config

REFRESH_SECONDS = 30 * 60  # GUI kiểm tra lại với máy chủ mỗi 30 phút
PENDING_REFRESH_SECONDS = 60  # đang chờ duyệt yêu cầu cấp lại → kiểm tra dày hơn để mở khoá sớm
PAY_POLL_SECONDS = 5          # đang xem mã QR thanh toán tự động → hỏi máy chủ dày để mở khoá ngay khi tiền về
PAY_POLL_MINUTES = 20         # ... trong tối đa bấy nhiêu phút mỗi lần mở trang Tài khoản
TIMEOUT = 10
UPLOAD_TIMEOUT = 60
MAX_SOURCE_IMAGE = 30 * 1024 * 1024  # file ảnh người dùng chọn
MAX_UPLOAD_IMAGE = 2_500_000         # sau khi nén (máy chủ nhận tối đa 3 MB)
IMAGE_MAX_SIDE = 1800                # ảnh chụp màn hình điện thoại vẫn đọc rõ chữ
CLOCK_SKEW = 10 * 60  # chấp nhận lệch đồng hồ 10 phút
SIGN_IN_TIMEOUT = 5 * 60  # chờ người dùng đăng nhập Google trên trình duyệt
# Trang hiện trong trình duyệt sau khi Google trả về app (không có dữ liệu người dùng → viết thẳng HTML)
_DONE_PAGE = ("<!doctype html><meta charset=utf-8><title>Sky Auto Player</title>"
              "<body style='font:16px system-ui,sans-serif;text-align:center;padding:64px'>"
              "<h2>{title}</h2><p>{text}</p></body>")
_DONE_TEXT = {True: ("Đã đăng nhập Google / Signed in with Google",
                     "Quay lại Sky Auto Player — có thể đóng tab này. / Return to Sky Auto Player — you can close this tab."),
              False: ("Chưa đăng nhập được / Sign-in didn't finish",
                      "Quay lại Sky Auto Player để thử lại. / Return to Sky Auto Player to try again.")}


class LicenseError(Exception):
    """`code`: mã lỗi máy đọc (từ máy chủ, hoặc 'network', 'insecure_url', 'not_configured'...)."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


_dev_override = app_config.dev_override  # biến môi trường SKY_* chỉ có tác dụng khi chạy source


class _Blob(ctypes.Structure if ctypes else object):
    _fields_ = [("cbData", ctypes.c_ulong), ("pbData", ctypes.POINTER(ctypes.c_char))] if ctypes else []


_DPAPI_ENTROPY = b"SkyAutoPlayer/license-token/v1"
_CRYPTPROTECT_UI_FORBIDDEN = 0x1


def _dpapi(data: bytes, protect: bool) -> bytes | None:
    """CryptProtectData / CryptUnprotectData (phạm vi người dùng Windows hiện tại). Lỗi / không phải Windows → None."""
    if sys.platform != "win32" or ctypes is None:
        return None
    try:
        crypt32, kernel32 = ctypes.windll.crypt32, ctypes.windll.kernel32
        buf = ctypes.create_string_buffer(data, len(data))
        ent = ctypes.create_string_buffer(_DPAPI_ENTROPY, len(_DPAPI_ENTROPY))
        src = _Blob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
        entropy = _Blob(len(_DPAPI_ENTROPY), ctypes.cast(ent, ctypes.POINTER(ctypes.c_char)))
        out = _Blob()
        fn = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
        ok = fn(ctypes.byref(src), None, ctypes.byref(entropy), None, None, _CRYPTPROTECT_UI_FORBIDDEN,
                ctypes.byref(out))
        if not ok:
            return None
        try:
            return ctypes.string_at(out.pbData, out.cbData)
        finally:
            kernel32.LocalFree(out.pbData)
    except (AttributeError, OSError, ValueError):
        return None


def protect_token(token: str) -> str | None:
    """Mã hoá token để ghi file (base64). None = máy không có DPAPI → nơi gọi ghi token chữ thường như trước."""
    blob = _dpapi(token.encode("utf-8"), True) if token else None
    return base64.b64encode(blob).decode("ascii") if blob else None


def unprotect_token(value) -> str:
    """Giải mã token đã lưu; sai máy / sai người dùng Windows / hỏng → "" (chưa đăng nhập)."""
    if not isinstance(value, str) or not value:
        return ""
    try:
        blob = _dpapi(base64.b64decode(value, validate=True), False)
        return blob.decode("utf-8") if blob else ""
    except (ValueError, UnicodeDecodeError):
        return ""


def _default_store() -> Path:
    base = os.environ.get("APPDATA") or str(Path.home())
    return Path(base) / "SkyAutoPlayer" / "license.json"


def machine_device_id() -> str:
    guid = ""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography", 0,
                            winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as key:
            guid = str(winreg.QueryValueEx(key, "MachineGuid")[0])
    except (ImportError, OSError):
        pass
    if not guid:
        guid = f"node-{uuid.getnode():012x}"
    return hashlib.sha256(("sky-auto-player:" + guid).encode("utf-8")).hexdigest()[:32]


class LicenseClient:
    def __init__(self, server_url: str | None = None, public_key: str | None = None,
                 store_path: Path | None = None, device_id: str | None = None):
        self.server_url = (server_url if server_url is not None else
                           _dev_override("SKY_LICENSE_SERVER", app_config.LICENSE_SERVER_URL)).rstrip("/")
        self._pubkey_b64 = public_key if public_key is not None else \
            _dev_override("SKY_LICENSE_PUBKEY", app_config.LICENSE_PUBLIC_KEY)
        self.store_path = Path(store_path or _dev_override("SKY_LICENSE_STORE", str(_default_store())))
        self.device_id = device_id or machine_device_id()
        self._lock = threading.RLock()
        self.username = ""
        self._token = ""
        self._lease: dict | None = None
        # Yêu cầu cấp lại gần nhất của máy này: {"status": "pending"|"rejected", "created_at", ...} hoặc None
        self.request: dict | None = None
        # Yêu cầu nâng cấp gần nhất của tài khoản: {"status": "pending"|"rejected", "reason", ...} hoặc None
        self.upgrade: dict | None = None
        # Thông tin chuyển khoản: {"bank", "account_number", "account_name", "amount", "content", "qr", "auto"}
        # hoặc None
        self.payment: dict | None = None
        # Tài khoản đã mua / kích hoạt trên máy khác → không mời trả tiền nữa, chỉ "Xin cấp lại cho máy này"
        self.purchased = False
        # Creator đã xác minh → được bán sheet. Nhớ giá trị lần hỏi máy chủ gần nhất.
        self.creator = False
        self._needs_resave = False
        self._load()
        if self._needs_resave:
            self._save()

    # ------------------------------------------------------------- trạng thái

    @property
    def configured(self) -> bool:
        return bool(self.server_url and self._pubkey_b64)

    @property
    def logged_in(self) -> bool:
        return bool(self._token)

    @property
    def can_sell(self) -> bool:
        """Bán sheet (đặt giá) chỉ dành cho creator đã xác minh (đang đăng nhập)."""
        return bool(self._token) and self.creator

    @property
    def token(self) -> str:
        """Phiên đăng nhập hiện tại (thư viện cộng đồng dùng chung tài khoản — community_client)."""
        return self._token

    def session_expired(self) -> None:
        """Máy chủ báo phiên hết hạn (vd từ API cộng đồng) → đăng xuất ở máy này, giữ tên tài khoản."""
        self._clear()

    @property
    def request_pending(self) -> bool:
        return bool(self.request and self.request.get("status") == "pending")

    @property
    def upgrade_pending(self) -> bool:
        return bool(self.upgrade and self.upgrade.get("status") == "pending")

    @property
    def payment_auto(self) -> bool:
        """Máy chủ đã bật thanh toán tự động: tiền về đúng nội dung là tự mở khoá."""
        return bool(self.payment and self.payment.get("auto"))

    @property
    def waiting_approval(self) -> bool:
        """Đang chờ chủ app duyệt (cấp lại hoặc nâng cấp) → GUI kiểm tra dày hơn."""
        return self.request_pending or self.upgrade_pending

    def is_unlocked(self) -> bool:
        with self._lock:
            return self._lease_info(self._lease) is not None

    def lease_expires(self) -> float | None:
        with self._lock:
            info = self._lease_info(self._lease)
            return float(info["exp"]) if info else None

    def _lease_info(self, lease) -> dict | None:
        """Kiểm phiếu: đúng chữ ký, đúng tài khoản, đúng thiết bị, còn hạn. Sai → None."""
        if not lease or not self._pubkey_b64 or not self.username:
            return None
        try:
            from cryptography.exceptions import InvalidSignature
            from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
            pub = Ed25519PublicKey.from_public_bytes(base64.b64decode(self._pubkey_b64))
            payload = base64.b64decode(lease["payload"])
            pub.verify(base64.b64decode(lease["sig"]), payload)
            data = json.loads(payload)
        except (ImportError, InvalidSignature, KeyError, TypeError, ValueError):
            return None
        now = time.time()
        if data.get("d") != self.device_id or str(data.get("u", "")).lower() != self.username.lower():
            return None
        if not (data.get("iat", 0) - CLOCK_SKEW <= now <= data.get("exp", 0)):
            return None  # hết hạn, hoặc đồng hồ máy bị chỉnh lùi về trước lúc cấp phiếu
        return data

    # ---------------------------------------------------------------- lưu file

    def _load(self):
        try:
            data = json.loads(self.store_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if isinstance(data, dict) and data.get("server") == self.server_url:
            self.username = str(data.get("username") or "")
            if "token_dpapi" in data:
                self._token = unprotect_token(data.get("token_dpapi"))
            else:
                self._token = str(data.get("token") or "")
                if self._token and protect_token(self._token):
                    self._needs_resave = True  # file cũ: token chữ thường → ghi lại bản mã hoá ngay
            self._lease = data.get("lease") if isinstance(data.get("lease"), dict) else None
            self.request = data.get("request") if isinstance(data.get("request"), dict) else None
            self.upgrade = data.get("upgrade") if isinstance(data.get("upgrade"), dict) else None
            self.payment = data.get("payment") if isinstance(data.get("payment"), dict) else None
            self.purchased = bool(data.get("purchased"))
            self.creator = bool(data.get("creator")) and bool(self._token)

    def _save(self):
        enc = protect_token(self._token) if self._token else None
        data = {"server": self.server_url, "username": self.username,
                **({"token_dpapi": enc} if enc else {"token": self._token}),
                "lease": self._lease, "request": self.request, "upgrade": self.upgrade, "payment": self.payment,
                "purchased": self.purchased, "creator": self.creator}
        try:
            self.store_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.store_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
            os.replace(tmp, self.store_path)
        except OSError:
            pass

    def _apply(self, resp: dict, token: str | None = None):
        with self._lock:
            if token is not None:
                self._token = token
            self.username = str(resp.get("username") or self.username)
            lease = resp.get("lease")
            self._lease = lease if resp.get("licensed") and self._lease_info(lease) else None
            req = resp.get("request")
            self.request = req if isinstance(req, dict) and not self._lease else None
            upg, pay = resp.get("upgrade"), resp.get("payment")
            self.upgrade = upg if isinstance(upg, dict) and not self._lease else None
            self.payment = pay if isinstance(pay, dict) and not self._lease else None
            self.purchased = bool(resp.get("purchased")) and not self._lease
            self._save()

    def _clear(self, keep_username: bool = True):
        with self._lock:
            self._token = ""
            self._lease = None
            self.request = None
            self.upgrade = None
            self.payment = None
            self.purchased = False
            self.creator = False
            if not keep_username:
                self.username = ""
            self._save()

    # -------------------------------------------------------------------- HTTP

    def _check_url(self) -> None:
        if not self.configured:
            raise LicenseError("not_configured")
        parsed = urlparse(self.server_url)
        local = parsed.hostname in ("localhost", "127.0.0.1", "::1")
        if parsed.scheme != "https" and not (parsed.scheme == "http" and local):
            raise LicenseError("insecure_url")  # không gửi phiên đăng nhập qua http thường

    def _post(self, route: str, body: dict, timeout: float = TIMEOUT) -> dict:
        self._check_url()
        req = urllib.request.Request(
            self.server_url + route, data=json.dumps(body).encode("utf-8"), method="POST",
            headers={"Content-Type": "application/json",
                     "User-Agent": f"SkyAutoPlayer/{app_config.APP_VERSION}"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read() or b"{}")
        except urllib.error.HTTPError as exc:
            try:
                data = json.loads(exc.read() or b"{}")
            except ValueError:
                data = {}
            raise LicenseError(str(data.get("error") or f"http_{exc.code}")) from None
        except (urllib.error.URLError, OSError, ValueError):
            raise LicenseError("network") from None
        if not isinstance(data, dict) or not data.get("ok"):
            raise LicenseError(str((data or {}).get("error") or "server_error"))
        return data

    # ------------------------------------------------------------ thao tác

    def google_sign_in(self, open_browser=None, cancel: threading.Event | None = None,
                       timeout: float = SIGN_IN_TIMEOUT) -> dict | None:
        """Đăng nhập bằng Google qua trình duyệt (chặn tới khi xong — gọi ở luồng phụ).
        Trả None = đã đăng nhập; {"link", "email", "suggested"} = Google chưa gắn tài khoản nào → gọi
        google_register(link, tên) hoặc google_link(link, tên cũ, mật khẩu cũ).
        Lỗi: LicenseError('cancelled' | 'timeout' | mã máy chủ, vd 'not_configured', 'google_failed')."""
        self._check_url()
        verifier = secrets.token_urlsafe(48)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode()
        result: dict = {}
        got = threading.Event()

        class Callback(BaseHTTPRequestHandler):
            def do_GET(self):
                path, _, query = self.path.partition("?")
                q = {k: v[0] for k, v in parse_qs(query).items() if v}
                if path != "/callback" or not (q.get("ticket") or q.get("error")) or got.is_set():
                    self.send_response(404)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                result.update(ticket=q.get("ticket", ""), error=q.get("error", ""))
                title, text = _DONE_TEXT[bool(result["ticket"])]
                raw = _DONE_PAGE.format(title=title, text=text).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("Referrer-Policy", "no-referrer")
                self.end_headers()
                self.wfile.write(raw)
                got.set()

            def log_message(self, *_args):
                pass

        server = HTTPServer(("127.0.0.1", 0), Callback)
        threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.2}, daemon=True).start()
        try:
            url = f"{self.server_url}/auth/google/start?" + urlencode(
                {"client": "app", "port": server.server_address[1], "challenge": challenge})
            if not (open_browser or webbrowser.open)(url) and open_browser is None:
                raise LicenseError("no_browser")
            deadline = time.monotonic() + timeout
            while not got.wait(0.2):
                if cancel is not None and cancel.is_set():
                    raise LicenseError("cancelled")
                if time.monotonic() > deadline:
                    raise LicenseError("timeout")
        finally:
            server.shutdown()
            server.server_close()
        if result.get("error"):
            raise LicenseError(result["error"])
        resp = self._post("/api/auth/google", {"ticket": result["ticket"], "verifier": verifier,
                                               "device_id": self.device_id})
        if resp.get("need_account"):
            return {"link": str(resp.get("link") or ""), "email": str(resp.get("email") or ""),
                    "suggested": str(resp.get("suggested") or "")}
        self._apply(resp, token=resp.get("token", ""))
        self._check_creator_quiet()
        return None

    def google_register(self, link: str, username: str) -> None:
        """Google chưa gắn tài khoản → tạo tài khoản mới tên `username`."""
        resp = self._post("/api/auth/google-register", {"link": link, "username": username,
                                                        "device_id": self.device_id})
        self._apply(resp, token=resp.get("token", ""))
        self._check_creator_quiet()

    def google_link(self, link: str, username: str, password: str) -> None:
        """Gắn Google vào tài khoản cũ (tên + mật khẩu cũ, chỉ cần một lần)."""
        resp = self._post("/api/auth/google-link", {"link": link, "username": username, "password": password,
                                                    "device_id": self.device_id})
        self._apply(resp, token=resp.get("token", ""))
        self._check_creator_quiet()

    def activate(self, code: str) -> None:
        if not self._token:
            raise LicenseError("not_logged_in")
        resp = self._post("/api/activate", {"token": self._token, "code": code, "device_id": self.device_id})
        self._apply(resp)

    def request_device(self, note: str = "") -> None:
        """Xin cấp lại quyền cho máy này (đã kích hoạt code trên máy khác / cài lại Windows).
        Chủ app duyệt trên máy chủ → lần kiểm tra kế tiếp app tự mở khoá."""
        if not self._token:
            raise LicenseError("not_logged_in")
        resp = self._post("/api/request_device", {"token": self._token, "device_id": self.device_id,
                                                  "note": note})
        self._apply(resp)

    def submit_upgrade(self, image_path, note: str = "") -> None:
        """Gửi ảnh chuyển khoản để nâng cấp tài khoản (vĩnh viễn). Chủ app duyệt → app tự mở khoá.
        Gửi lại thì thay ảnh cũ đang chờ."""
        if not self._token:
            raise LicenseError("not_logged_in")
        data = prepare_image(image_path)
        resp = self._post("/api/upgrade", {"token": self._token, "device_id": self.device_id, "note": note,
                                           "image": base64.b64encode(data).decode("ascii")},
                          timeout=UPLOAD_TIMEOUT)
        self._apply(resp)

    def refresh(self) -> None:
        """Hỏi lại máy chủ. Mất mạng → giữ phiếu cũ (còn hạn thì vẫn mở khoá) và báo 'network'."""
        if not self._token:
            return
        try:
            resp = self._post("/api/status", {"token": self._token, "device_id": self.device_id})
        except LicenseError as exc:
            if exc.code in ("not_logged_in", "account_disabled"):
                self._clear()
            raise
        self._apply(resp)
        self._check_creator_quiet()  # phiên hết hạn thì check_creator đã đăng xuất; mất mạng → giữ cờ cũ

    def check_creator(self) -> bool:
        """Hỏi máy chủ tài khoản có phải creator đã xác minh không (POST /api/market/me → creator.status).
        Phiên hết hạn → đăng xuất và báo lỗi; mất mạng / máy chủ chưa có chợ sheet → giữ giá trị cũ, báo lỗi."""
        token = self._token
        if not token:
            return False
        try:
            resp = self._post("/api/market/me", {"token": token})
        except LicenseError as exc:
            if exc.code in ("not_logged_in", "account_disabled"):
                self._clear()
            raise
        with self._lock:
            if self._token == token:  # không ghi đè nếu vừa đăng xuất / đổi tài khoản trong lúc chờ
                creator = resp.get("creator")
                self.creator = isinstance(creator, dict) and creator.get("status") == "approved"
                self._save()
        return self.creator

    def _check_creator_quiet(self) -> None:
        """Sau khi đăng nhập: lấy cờ creator, lỗi thì bỏ qua (lần refresh sau hỏi lại)."""
        try:
            self.check_creator()
        except LicenseError:
            pass

    def logout(self) -> None:
        token = self._token
        self._clear()
        if token:
            try:
                self._post("/api/logout", {"token": token})
            except LicenseError:
                pass  # đã xoá phiên ở máy này; máy chủ tự hết hạn phiên sau

    def logout_all(self) -> int:
        """«Đăng xuất mọi máy»: máy chủ xoá mọi phiên của tài khoản (cả máy này). Trả về số phiên đã xoá.
        Phải gửi được lên máy chủ mới đăng xuất (mất mạng → báo lỗi, giữ phiên để người dùng thử lại);
        phiên đã hết hạn sẵn → coi như xong, chỉ đăng xuất máy này."""
        token = self._token
        if not token:
            raise LicenseError("not_logged_in")
        try:
            resp = self._post("/api/logout-all", {"token": token})
        except LicenseError as exc:
            if exc.code not in ("not_logged_in", "account_disabled"):
                raise
            resp = {}
        self._clear()
        return int(resp.get("sessions") or 0)


def prepare_image(path) -> bytes:
    """Đọc ảnh chuyển khoản, xoay đúng chiều, thu nhỏ cạnh dài về IMAGE_MAX_SIDE, nén JPEG.
    Lỗi (không phải ảnh, quá lớn...) → LicenseError('bad_image' / 'image_too_large')."""
    import io
    try:
        size = Path(path).stat().st_size
    except OSError:
        raise LicenseError("bad_image") from None
    if size > MAX_SOURCE_IMAGE:
        raise LicenseError("image_too_large")
    try:
        from PIL import Image, ImageOps
    except ImportError:
        raise LicenseError("bad_image") from None
    try:
        with Image.open(path) as img:
            img = ImageOps.exif_transpose(img)
            if img.mode in ("RGBA", "LA", "P"):
                img = img.convert("RGBA")
                bg = Image.new("RGB", img.size, (255, 255, 255))
                bg.paste(img, mask=img.getchannel("A"))
                img = bg
            else:
                img = img.convert("RGB")
            img.thumbnail((IMAGE_MAX_SIDE, IMAGE_MAX_SIDE))
            for quality in (85, 70, 55):
                buf = io.BytesIO()
                img.save(buf, "JPEG", quality=quality, optimize=True)
                if buf.tell() <= MAX_UPLOAD_IMAGE:
                    return buf.getvalue()
    except (OSError, ValueError, Image.DecompressionBombError):
        raise LicenseError("bad_image") from None
    raise LicenseError("image_too_large")


_client: LicenseClient | None = None


def get_client() -> LicenseClient:
    global _client
    if _client is None:
        _client = LicenseClient()
    return _client


def require_login_cli() -> None:
    """Lệnh CLI: phải đăng nhập (trong app) trước. Hỏi lại máy chủ nếu được, mất mạng thì dùng phiên đã lưu."""
    client = get_client()
    if not client.configured:
        return  # bản tự build không có máy chủ tài khoản → không khoá
    try:
        client.refresh()
    except LicenseError:
        pass
    if not client.logged_in:
        sys.exit("Cần đăng nhập: mở app Sky Auto Player → trang Tài khoản → Đăng nhập bằng Google.")

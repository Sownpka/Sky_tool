"""
google_auth.py
--------------
Đăng nhập bằng Google cho web và app (OpenID Connect, luồng authorization code chạy ở máy chủ — trình duyệt
không tải script nào của Google, CSP trang web giữ nguyên).

Luồng (web và app giống nhau, chỉ khác chỗ nhận vé):
  1. Client tạo `verifier` ngẫu nhiên, giữ kín, gửi `challenge` = base64url(SHA-256(verifier)) (như PKCE):
       GET /auth/google/start?client=web&challenge=<c>
       GET /auth/google/start?client=app&port=<cổng 127.0.0.1 của app>&challenge=<c>
     → máy chủ nhớ `state` (STATE_TTL) rồi chuyển sang trang chọn tài khoản của Google.
  2. Google trả về GET /auth/google/callback?code=&state= → máy chủ đổi `code` lấy id_token (gọi thẳng
     oauth2.googleapis.com qua HTTPS bằng client_secret, nên tin được nội dung — OIDC Core 3.1.3.7), cấp
     một vé dùng 1 lần (TICKET_TTL) rồi chuyển trình duyệt về:
       web: /#/login?ticket=<vé>          app: http://127.0.0.1:<cổng>/callback?ticket=<vé>
     Lỗi / người dùng bấm Huỷ → cùng chỗ đó với ?error=<mã>.
  3. Client đổi vé: POST /api/auth/google {ticket, verifier} (license_server.py). Vé chỉ dùng được kèm đúng
     verifier, nên vé lộ (lịch sử trình duyệt, ai đó gửi link cho nạn nhân) cũng vô dụng.
  4. Google chưa gắn tài khoản nào → máy chủ trả mã `link` (LINK_TTL) để tạo tài khoản mới (chọn tên) hoặc gắn
     vào tài khoản cũ (nhập tên + mật khẩu cũ một lần).

Cấu hình: data/google_oauth.json (xem google_oauth.example.json, server/README.md «Đăng nhập bằng Google»):
  {"client_id": "...apps.googleusercontent.com", "client_secret": "...",
   "redirect_uri": "https://sky.hxnos.com/auth/google/callback"}
Đọc lại mỗi lần dùng (sửa không cần khởi động lại). Vé / state chỉ giữ trong bộ nhớ: khởi động lại máy chủ giữa
chừng thì người dùng bấm đăng nhập lại.
"""

import base64
import hashlib
import hmac
import json
import re
import secrets
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
ISSUERS = ("https://accounts.google.com", "accounts.google.com")
STATE_TTL = 600    # từ lúc bấm nút tới lúc Google trả về
TICKET_TTL = 300   # từ lúc Google trả về tới lúc client đổi vé
LINK_TTL = 900     # chọn tên / nhập mật khẩu cũ
MAX_PENDING = 5000
CHALLENGE_RE = re.compile(r"^[A-Za-z0-9_\-]{43}$")
TOKEN_RE = re.compile(r"^[A-Za-z0-9_\-]{20,100}$")
VERIFIER_RE = re.compile(r"^[A-Za-z0-9_\-.~]{43,128}$")
CLIENTS = ("web", "app")


class GoogleError(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def challenge_for(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def load_config(path: Path) -> dict | None:
    """Đọc data/google_oauth.json. Thiếu trường / redirect_uri lạ → None (coi như chưa bật)."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    cfg = {k: str(data.get(k) or "").strip() for k in ("client_id", "client_secret", "redirect_uri")}
    if not all(cfg.values()):
        return None
    u = urlsplit(cfg["redirect_uri"])
    local = u.hostname in ("localhost", "127.0.0.1")
    if not (u.scheme == "https" or (u.scheme == "http" and local)) or u.path != "/auth/google/callback":
        return None
    return cfg


def _b64url_json(part: str) -> dict:
    raw = base64.urlsafe_b64decode(part + "=" * (-len(part) % 4))
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError
    return data


def check_claims(claims: dict, client_id: str, now: float | None = None) -> dict:
    """Kiểm id_token (đã nhận thẳng từ Google qua HTTPS) → {sub, email, picture}.
    picture = URL ảnh đại diện Google (scope "profile"); máy chủ tải ảnh về để làm avatar trên web (media.py)."""
    now = time.time() if now is None else now
    aud = claims.get("aud")
    auds = aud if isinstance(aud, list) else [aud]
    if claims.get("iss") not in ISSUERS or client_id not in auds:
        raise GoogleError("google_failed")
    if not isinstance(claims.get("exp"), (int, float)) or claims["exp"] < now - 60:
        raise GoogleError("google_failed")
    sub = claims.get("sub")
    if not isinstance(sub, str) or not re.fullmatch(r"[0-9A-Za-z_\-]{1,255}", sub):
        raise GoogleError("google_failed")
    email = claims.get("email") if claims.get("email_verified") in (True, "true") else ""
    email = email.strip()[:254] if isinstance(email, str) else ""
    picture = claims.get("picture")
    picture = picture.strip() if isinstance(picture, str) and picture.startswith("https://") and \
        len(picture) <= 2048 else ""
    return {"sub": sub, "email": email, "picture": picture}


def exchange_code(cfg: dict, code: str) -> dict:
    """Đổi authorization code lấy id_token ở Google → {sub, email, picture}. Lỗi → GoogleError('google_failed')."""
    body = urlencode({"code": code, "client_id": cfg["client_id"], "client_secret": cfg["client_secret"],
                      "redirect_uri": cfg["redirect_uri"], "grant_type": "authorization_code"}).encode()
    req = urllib.request.Request(TOKEN_URL, data=body, method="POST",
                                 headers={"Content-Type": "application/x-www-form-urlencoded",
                                          "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read() or b"{}")
        parts = str(data.get("id_token") or "").split(".")
        if len(parts) != 3:
            raise ValueError
        claims = _b64url_json(parts[1])
    except (urllib.error.URLError, OSError, ValueError, AttributeError):
        raise GoogleError("google_failed") from None
    return check_claims(claims, cfg["client_id"])


class _Store:
    """Từ điển có hạn dùng, an toàn nhiều luồng; quá MAX_PENDING thì bỏ mục cũ nhất."""

    def __init__(self, ttl: int):
        self.ttl = ttl
        self._items: dict[str, tuple[float, dict]] = {}
        self._lock = threading.Lock()

    def put(self, value: dict) -> str:
        key = secrets.token_urlsafe(32)
        now = time.monotonic()
        with self._lock:
            for k in [k for k, (exp, _) in self._items.items() if exp < now]:
                del self._items[k]
            while len(self._items) >= MAX_PENDING:
                del self._items[next(iter(self._items))]
            self._items[key] = (now + self.ttl, value)
        return key

    def get(self, key, pop: bool = False) -> dict | None:
        if not isinstance(key, str) or not TOKEN_RE.match(key):
            return None
        with self._lock:
            item = self._items.pop(key, None) if pop else self._items.get(key)
        if not item or item[0] < time.monotonic():
            return None
        return item[1]

    def drop(self, key) -> None:
        with self._lock:
            self._items.pop(key, None)


class GoogleAuth:
    def __init__(self, config_path: Path, exchange=exchange_code, auth_url: str = AUTH_URL):
        self.config_path = Path(config_path)
        self.exchange = exchange
        self.auth_url = auth_url
        self._states = _Store(STATE_TTL)
        self._tickets = _Store(TICKET_TTL)
        self._links = _Store(LINK_TTL)

    def config(self) -> dict | None:
        return load_config(self.config_path)

    # ------------------------------------------------------------- chuyển hướng

    @staticmethod
    def _back(client: str, port, **params) -> str:
        """Chỗ trình duyệt quay về sau khi xong (vé hoặc lỗi)."""
        if client == "app" and port:
            return f"http://127.0.0.1:{port}/callback?" + urlencode(params)
        return "/#/login?" + urlencode(params)

    @staticmethod
    def _parse_start(query: str) -> tuple[str, int | None, str]:
        q = {k: v[0] for k, v in parse_qs(query or "").items() if v}
        client = q.get("client") if q.get("client") in CLIENTS else "web"
        port = None
        if client == "app":
            try:
                port = int(q.get("port") or "")
            except ValueError:
                port = None
            if port is None or not 1024 <= port <= 65535:
                raise GoogleError("bad_request")
        challenge = q.get("challenge") or ""
        if not CHALLENGE_RE.match(challenge):
            raise GoogleError("bad_request")
        return client, port, challenge

    def start(self, query: str) -> str:
        """GET /auth/google/start → URL trang đăng nhập Google (hoặc quay về client kèm lỗi)."""
        try:
            client, port, challenge = self._parse_start(query)
        except GoogleError as exc:
            return self._back("web", None, error=exc.code)
        cfg = self.config()
        if cfg is None:
            return self._back(client, port, error="not_configured")
        state = self._states.put({"client": client, "port": port, "challenge": challenge})
        return self.auth_url + "?" + urlencode({
            "client_id": cfg["client_id"], "redirect_uri": cfg["redirect_uri"], "response_type": "code",
            "scope": "openid email profile", "state": state, "prompt": "select_account"})

    def callback(self, query: str) -> str:
        """GET /auth/google/callback → URL quay về client kèm vé (hoặc lỗi)."""
        q = {k: v[0] for k, v in parse_qs(query or "").items() if v}
        st = self._states.get(q.get("state"), pop=True)
        if st is None:
            return self._back("web", None, error="expired")
        client, port = st["client"], st["port"]
        if q.get("error"):
            return self._back(client, port, error="cancelled" if q["error"] == "access_denied" else "google_failed")
        cfg = self.config()
        if cfg is None:
            return self._back(client, port, error="not_configured")
        code = q.get("code") or ""
        if not code or len(code) > 2048:
            return self._back(client, port, error="google_failed")
        try:
            who = self.exchange(cfg, code)
        except GoogleError as exc:
            return self._back(client, port, error=exc.code)
        ticket = self._tickets.put({**who, "challenge": st["challenge"]})
        return self._back(client, port, ticket=ticket)

    # ---------------------------------------------------------------- đổi vé

    def redeem(self, ticket, verifier) -> dict:
        """Vé + verifier → {sub, email, picture}. Vé dùng 1 lần (sai verifier cũng mất vé)."""
        item = self._tickets.get(ticket, pop=True)
        if item is None:
            raise GoogleError("bad_ticket")
        if not isinstance(verifier, str) or not VERIFIER_RE.match(verifier) or \
                not hmac.compare_digest(challenge_for(verifier), item["challenge"]):
            raise GoogleError("bad_ticket")
        return {"sub": item["sub"], "email": item["email"], "picture": item.get("picture", "")}

    def new_link(self, who: dict) -> str:
        return self._links.put({"sub": who["sub"], "email": who["email"], "picture": who.get("picture", "")})

    def link(self, key) -> dict:
        who = self._links.get(key)
        if who is None:
            raise GoogleError("link_expired")
        return who

    def drop_link(self, key) -> None:
        self._links.drop(key)


def suggest_username(email: str) -> str:
    """Tên gợi ý từ email (phần trước @, chỉ giữ ký tự hợp lệ của USERNAME_RE)."""
    base = re.sub(r"[^A-Za-z0-9_.\-]", "", (email or "").split("@")[0])[:24]
    return base if len(base) >= 3 else ""

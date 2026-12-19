"""
license_db.py
-------------
Cơ sở dữ liệu (SQLite) + logic tài khoản / code mở khoá cho máy chủ license Sky Auto Player.

Dùng chung cho license_server.py (API) và admin.py (công cụ cấp/thu hồi code của chủ app).

Quy tắc:
  - Mỗi tài khoản có tối đa 1 code đang hiệu lực (status = active).
  - Code được cấp cho đúng 1 tài khoản; lần kích hoạt đầu tiên gắn code vào thiết bị đó.
  - Code đã gắn thiết bị không kích hoạt được trên thiết bị khác.
  - Đổi thiết bị: chủ app cấp code mới cho tài khoản (admin.py issue) → code cũ bị thu hồi,
    thiết bị cũ mất quyền ở lần kiểm tra kế tiếp (hoặc khi phiếu ký offline hết hạn).
  - Hoặc khách bấm "Xin cấp lại cho máy này" trong app (chỉ tài khoản đã từng kích hoạt code) → yêu cầu
    chờ duyệt; chủ app duyệt (admin.py approve) → máy đó được mở khoá luôn, code cũ bị thu hồi.
  - Nâng cấp tài khoản (mua vĩnh viễn): khách chuyển khoản rồi gửi ảnh chuyển khoản từ app → yêu cầu
    nâng cấp chờ duyệt; chủ app xem ảnh rồi duyệt (admin.py upgrade-approve) → tài khoản được mở khoá
    vĩnh viễn trên máy đã gửi (đổi máy sau này thì dùng "Xin cấp lại cho máy này", không phải trả lại).
  - Thanh toán tự động (payments.py): mỗi tài khoản + máy có 1 mã đơn ("SKY" + 8 ký tự) làm nội dung CK.
    Webhook ngân hàng báo tiền về, nội dung có mã đơn, đủ tiền → mở khoá vĩnh viễn máy đó như khi duyệt ảnh.
    Giao dịch không khớp được ghi lại (pay_transactions) để chủ app gán tay (admin.py pay-assign).

Mật khẩu băm bằng scrypt; code và token phiên chỉ lưu dạng băm SHA-256 (lộ DB cũng không lộ code).
"""

import base64
import hashlib
import hmac
import json
import re
import secrets
import sqlite3
import threading
import time
from pathlib import Path

import payments  # nhận diện tiền ủng hộ trong nội dung CK (chỉ thư viện chuẩn)

USERNAME_RE = re.compile(r"^[A-Za-z0-9_.\-]{3,32}$")
MAX_NOTE = 200
MIN_PASSWORD = 6
MAX_PASSWORD = 128
DELETED_PW = "deleted"   # pw_hash của dòng users còn lại sau khi creator đã bán sheet xoá tài khoản (không đăng nhập được)
# Phiên đăng nhập: hết hạn SESSION_DAYS ngày sau lúc đăng nhập (dù vẫn dùng), hoặc sớm hơn nếu bỏ không quá
# SESSION_IDLE_DAYS ngày (mỗi lần dùng được gia hạn, ghi DB tối đa 1 lần / SESSION_RENEW_SECONDS)
SESSION_DAYS = 30
SESSION_IDLE_DAYS = 14
SESSION_RENEW_SECONDS = 86400
CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # bỏ I, O, 0, 1 cho khỏi đọc nhầm
CODE_GROUPS = 4
CODE_GROUP_LEN = 5
ORDER_PREFIX = "SKY"   # nội dung CK = ORDER_PREFIX + mã đơn, liền nhau (ngân hàng hay bỏ / đổi dấu cách)
ORDER_CODE_LEN = 8

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id          INTEGER PRIMARY KEY,
    username    TEXT NOT NULL UNIQUE COLLATE NOCASE,
    pw_hash     TEXT NOT NULL,
    created_at  INTEGER NOT NULL,
    disabled    INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS sessions (
    token_hash  TEXT PRIMARY KEY,
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at  INTEGER NOT NULL,
    expires_at  INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS licenses (
    id            INTEGER PRIMARY KEY,
    code_hash     TEXT NOT NULL UNIQUE,
    code_hint     TEXT NOT NULL,
    user_id       INTEGER REFERENCES users(id) ON DELETE CASCADE,  -- NULL = code miễn phí chưa ai dùng
    device_id     TEXT,
    status        TEXT NOT NULL DEFAULT 'active',
    note          TEXT NOT NULL DEFAULT '',
    created_at    INTEGER NOT NULL,
    activated_at  INTEGER,
    revoked_at    INTEGER
);
CREATE INDEX IF NOT EXISTS idx_licenses_user ON licenses(user_id, status);
CREATE TABLE IF NOT EXISTS device_requests (
    id          INTEGER PRIMARY KEY,
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    device_id   TEXT NOT NULL,
    note        TEXT NOT NULL DEFAULT '',
    status      TEXT NOT NULL DEFAULT 'pending',
    created_at  INTEGER NOT NULL,
    decided_at  INTEGER
);
CREATE INDEX IF NOT EXISTS idx_requests_user ON device_requests(user_id, status);
CREATE TABLE IF NOT EXISTS upgrades (
    id          INTEGER PRIMARY KEY,
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    device_id   TEXT NOT NULL,
    image       TEXT NOT NULL,              -- tên file ảnh chuyển khoản trong thư mục payments/
    note        TEXT NOT NULL DEFAULT '',
    status      TEXT NOT NULL DEFAULT 'pending',  -- pending | approved | rejected | replaced
    reason      TEXT NOT NULL DEFAULT '',   -- lý do từ chối (hiện cho khách)
    created_at  INTEGER NOT NULL,
    decided_at  INTEGER
);
CREATE INDEX IF NOT EXISTS idx_upgrades_user ON upgrades(user_id, status);
CREATE TABLE IF NOT EXISTS pay_orders (
    id          INTEGER PRIMARY KEY,
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    device_id   TEXT NOT NULL,
    code        TEXT NOT NULL UNIQUE,              -- mã đơn trong nội dung CK (sau tiền tố SKY)
    status      TEXT NOT NULL DEFAULT 'pending',   -- pending | paid
    created_at  INTEGER NOT NULL,
    paid_at     INTEGER
);
CREATE INDEX IF NOT EXISTS idx_pay_orders_user ON pay_orders(user_id, device_id, status);
CREATE TABLE IF NOT EXISTS pay_transactions (
    id          INTEGER PRIMARY KEY,
    provider    TEXT NOT NULL,                     -- sepay
    tx_id       TEXT NOT NULL,                     -- mã giao dịch phía cổng (chống ghi 2 lần khi gửi lại)
    amount      INTEGER NOT NULL,
    content     TEXT NOT NULL DEFAULT '',          -- nội dung CK
    reference   TEXT NOT NULL DEFAULT '',          -- mã tham chiếu ngân hàng
    order_id    INTEGER REFERENCES pay_orders(id) ON DELETE SET NULL,
    user_id     INTEGER REFERENCES users(id) ON DELETE CASCADE,
    result      TEXT NOT NULL,                     -- paid | unmatched | underpaid | already
    received_at INTEGER NOT NULL,
    resolved_at INTEGER,                           -- chủ app đã xử lý giao dịch không khớp
    note        TEXT NOT NULL DEFAULT '',
    UNIQUE (provider, tx_id)
);
CREATE INDEX IF NOT EXISTS idx_pay_tx_user ON pay_transactions(user_id);
"""


class LicenseError(Exception):
    """Lỗi nghiệp vụ trả về cho client: `code` là mã máy đọc, client tự dịch ra câu thông báo."""

    def __init__(self, code: str, status: int = 400):
        super().__init__(code)
        self.code = code
        self.status = status


# ---------------------------------------------------------------- băm / sinh mã

def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    n, r, p = 2 ** 14, 8, 1
    digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=n, r=r, p=p, dklen=32)
    return "scrypt${}${}${}${}${}".format(
        n, r, p, base64.b64encode(salt).decode(), base64.b64encode(digest).decode())


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, n, r, p, salt_b64, digest_b64 = stored.split("$")
        if algo != "scrypt":
            return False
        salt = base64.b64decode(salt_b64)
        expected = base64.b64decode(digest_b64)
        digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=int(n), r=int(r), p=int(p),
                                dklen=len(expected))
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(digest, expected)


_DUMMY_HASH: list[str] = []


def _dummy_hash() -> str:
    if not _DUMMY_HASH:
        _DUMMY_HASH.append(hash_password(secrets.token_hex(8)))
    return _DUMMY_HASH[0]


def sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def normalize_code(code: str) -> str:
    """'sky-abcde fghij…' → 'ABCDEFGHIJ…' (bỏ tiền tố SKY, gạch, khoảng trắng; viết hoa)."""
    s = re.sub(r"[^A-Za-z0-9]", "", code or "").upper()
    if s.startswith("SKY") and len(s) == 3 + CODE_GROUPS * CODE_GROUP_LEN:
        s = s[3:]
    return s


def generate_code() -> str:
    raw = "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_GROUPS * CODE_GROUP_LEN))
    groups = [raw[i:i + CODE_GROUP_LEN] for i in range(0, len(raw), CODE_GROUP_LEN)]
    return "SKY-" + "-".join(groups)


def find_order_codes(content: str) -> list[str]:
    """Các mã đơn có thể có trong nội dung CK. Ngân hàng hay chèn / bỏ dấu cách, gạch, chấm và thêm chữ
    trước sau ("MBVCB.123.SKYAB2C3D4E.CT tu ...") → bỏ hết ký tự không phải chữ / số rồi lấy 8 ký tự sau
    mỗi chỗ có "SKY"."""
    flat = re.sub(r"[^A-Z0-9]", "", (content or "").upper())
    codes = []
    for m in re.finditer(ORDER_PREFIX, flat):
        code = flat[m.end():m.end() + ORDER_CODE_LEN]
        if len(code) == ORDER_CODE_LEN and code not in codes:
            codes.append(code)
    return codes


def valid_device_id(device_id) -> bool:
    return isinstance(device_id, str) and bool(re.fullmatch(r"[0-9a-f]{32,64}", device_id))


# ------------------------------------------------------------------------ DB

class LicenseDB:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()  # sqlite3 + nhiều luồng HTTP → tuần tự hoá ghi cho đơn giản
        self._conn = sqlite3.connect(str(self.path), check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON")
        self._conn.execute("PRAGMA journal_mode = WAL")
        self._conn.executescript(SCHEMA)
        self._migrate_licenses_nullable_user()
        self._migrate_google()
        self._clamp_sessions()

    def _clamp_sessions(self):
        """Phiên tạo trước khi rút hạn (60 ngày) → đưa về hạn mới. Chạy lại vô hại."""
        now = int(time.time())
        self._conn.execute("UPDATE sessions SET expires_at = MIN(expires_at, created_at + ?, ?)",
                           (SESSION_DAYS * 86400, now + SESSION_IDLE_DAYS * 86400))

    def _migrate_google(self):
        """Đăng nhập bằng Google (google_auth.py): users.google_sub (mã tài khoản Google, duy nhất) + email.
        Tài khoản tạo bằng Google có pw_hash = '' (không đăng nhập bằng mật khẩu được). Chạy lại vô hại."""
        c = self._conn
        cols = {r["name"] for r in c.execute("PRAGMA table_info(users)")}
        if "google_sub" not in cols:
            c.execute("ALTER TABLE users ADD COLUMN google_sub TEXT")
        if "email" not in cols:
            c.execute("ALTER TABLE users ADD COLUMN email TEXT NOT NULL DEFAULT ''")
        c.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_users_google ON users(google_sub)")

    def _migrate_licenses_nullable_user(self):
        """DB cũ: licenses.user_id NOT NULL → dựng lại bảng cho phép NULL (code miễn phí). Chạy lại vô hại."""
        c = self._conn
        col = next((r for r in c.execute("PRAGMA table_info(licenses)") if r["name"] == "user_id"), None)
        if not col or not col["notnull"]:
            return
        c.execute("PRAGMA foreign_keys = OFF")
        try:
            c.execute("BEGIN IMMEDIATE")
            try:
                c.execute("ALTER TABLE licenses RENAME TO licenses_old")
                c.execute("DROP INDEX IF EXISTS idx_licenses_user")
                for stmt in SCHEMA.split(";"):
                    if "licenses" in stmt and ("CREATE TABLE" in stmt or "CREATE INDEX" in stmt):
                        c.execute(stmt)
                c.execute("INSERT INTO licenses (id, code_hash, code_hint, user_id, device_id, status, note, "
                          "created_at, activated_at, revoked_at) SELECT id, code_hash, code_hint, user_id, "
                          "device_id, status, note, created_at, activated_at, revoked_at FROM licenses_old")
                c.execute("DROP TABLE licenses_old")
                c.execute("COMMIT")
            except BaseException:
                c.execute("ROLLBACK")
                raise
        finally:
            c.execute("PRAGMA foreign_keys = ON")

    def close(self):
        self._conn.close()

    def _tx(self):
        db = self

        class _Tx:
            def __enter__(self_inner):
                db._lock.acquire()
                db._conn.execute("BEGIN IMMEDIATE")
                return db._conn

            def __exit__(self_inner, exc_type, exc, tb):
                try:
                    db._conn.execute("ROLLBACK" if exc_type else "COMMIT")
                finally:
                    db._lock.release()
                return False

        return _Tx()

    # ------------------------------------------------------------- tài khoản

    def register(self, username: str, password: str) -> str:
        username = (username or "").strip()
        if not USERNAME_RE.match(username):
            raise LicenseError("bad_username")
        if not isinstance(password, str) or not (MIN_PASSWORD <= len(password) <= MAX_PASSWORD):
            raise LicenseError("bad_password")
        pw_hash = hash_password(password)
        with self._tx() as c:
            if c.execute("SELECT 1 FROM users WHERE username = ?", (username,)).fetchone():
                raise LicenseError("username_taken", 409)
            cur = c.execute("INSERT INTO users (username, pw_hash, created_at) VALUES (?, ?, ?)",
                            (username, pw_hash, int(time.time())))
            return self._new_session(c, cur.lastrowid)

    def login(self, username: str, password: str) -> str:
        row = self._conn.execute("SELECT id, pw_hash, disabled FROM users WHERE username = ?",
                                 ((username or "").strip(),)).fetchone()
        # Vẫn chạy scrypt khi không có tài khoản để thời gian phản hồi như nhau
        stored = row["pw_hash"] if row else _dummy_hash()
        ok = verify_password(password if isinstance(password, str) else "", stored)
        if not row or not ok:
            raise LicenseError("bad_login", 401)
        if row["disabled"]:
            raise LicenseError("account_disabled", 403)
        with self._tx() as c:
            return self._new_session(c, row["id"])

    # ------------------------------------------------- đăng nhập bằng Google

    def google_login(self, sub: str, email: str = "") -> str | None:
        """Tài khoản đã gắn Google này → phiên mới (cập nhật email). Chưa gắn → None."""
        with self._tx() as c:
            row = c.execute("SELECT id, disabled FROM users WHERE google_sub = ?", (sub,)).fetchone()
            if not row:
                return None
            if row["disabled"]:
                raise LicenseError("account_disabled", 403)
            if email:
                c.execute("UPDATE users SET email = ? WHERE id = ?", (email, row["id"]))
            return self._new_session(c, row["id"])

    def google_register(self, sub: str, email: str, username: str) -> str:
        """Tạo tài khoản mới gắn Google (không có mật khẩu)."""
        username = (username or "").strip()
        if not USERNAME_RE.match(username):
            raise LicenseError("bad_username")
        with self._tx() as c:
            if c.execute("SELECT 1 FROM users WHERE google_sub = ?", (sub,)).fetchone():
                raise LicenseError("google_linked", 409)
            if c.execute("SELECT 1 FROM users WHERE username = ?", (username,)).fetchone():
                raise LicenseError("username_taken", 409)
            cur = c.execute("INSERT INTO users (username, pw_hash, created_at, google_sub, email) "
                            "VALUES (?, '', ?, ?, ?)", (username, int(time.time()), sub, email or ""))
            return self._new_session(c, cur.lastrowid)

    def google_link(self, sub: str, email: str, username: str, password: str) -> str:
        """Gắn Google vào tài khoản cũ: kiểm tên + mật khẩu cũ đúng một lần, sau đó chỉ đăng nhập bằng Google."""
        row = self._conn.execute("SELECT id, pw_hash, disabled FROM users WHERE username = ?",
                                 ((username or "").strip(),)).fetchone()
        stored = row["pw_hash"] if row and row["pw_hash"] else _dummy_hash()  # thời gian phản hồi như nhau
        ok = verify_password(password if isinstance(password, str) else "", stored)
        if not row or not row["pw_hash"] or not ok:
            raise LicenseError("bad_login", 401)
        if row["disabled"]:
            raise LicenseError("account_disabled", 403)
        with self._tx() as c:
            if c.execute("SELECT 1 FROM users WHERE google_sub = ?", (sub,)).fetchone():
                raise LicenseError("google_linked", 409)
            cur = c.execute("UPDATE users SET google_sub = ?, email = ? WHERE id = ? AND google_sub IS NULL",
                            (sub, email or "", row["id"]))
            if cur.rowcount != 1:
                raise LicenseError("account_linked", 409)  # tài khoản này đã gắn Google khác
            return self._new_session(c, row["id"])

    def google_unlink(self, username: str) -> bool:
        """admin.py google-unlink: gỡ Google khỏi tài khoản (khách gắn nhầm) → khách gắn lại được."""
        with self._tx() as c:
            return c.execute("UPDATE users SET google_sub = NULL WHERE username = ? AND google_sub IS NOT NULL",
                             (username,)).rowcount == 1

    def free_username(self, base: str) -> str:
        """Tên gợi ý chưa ai dùng: base, base1, base2… ('' nếu base không hợp lệ)."""
        if not USERNAME_RE.match(base or ""):
            return ""
        for i in range(0, 50):
            name = base if i == 0 else f"{base[:29]}{i}"
            if not self._conn.execute("SELECT 1 FROM users WHERE username = ?", (name,)).fetchone():
                return name
        return ""

    def _new_session(self, c, user_id: int) -> str:
        token = secrets.token_urlsafe(32)
        now = int(time.time())
        c.execute("DELETE FROM sessions WHERE expires_at < ?", (now,))
        c.execute("INSERT INTO sessions (token_hash, user_id, created_at, expires_at) VALUES (?, ?, ?, ?)",
                  (sha256(token), user_id, now, now + SESSION_IDLE_DAYS * 86400))
        return token

    def logout(self, token: str) -> None:
        with self._tx() as c:
            c.execute("DELETE FROM sessions WHERE token_hash = ?", (sha256(token or ""),))

    def logout_all(self, token: str) -> int:
        """«Đăng xuất mọi máy»: xoá mọi phiên của tài khoản đang giữ token (kể cả phiên này). Trả về số phiên đã xoá.
        App ở máy khác bị đăng xuất ở lần hỏi máy chủ kế tiếp (≤ 30 phút, license_client.REFRESH_SECONDS)."""
        user = self.user_for_token(token)
        with self._tx() as c:
            return c.execute("DELETE FROM sessions WHERE user_id = ?", (user["id"],)).rowcount

    def _session_row(self, token) -> sqlite3.Row | None:
        if not isinstance(token, str) or not token:
            return None
        return self._conn.execute(
            "SELECT s.token_hash, s.created_at, s.expires_at, u.id, u.username, u.disabled "
            "FROM sessions s JOIN users u ON u.id = s.user_id "
            "WHERE s.token_hash = ? AND s.expires_at > ?", (sha256(token), int(time.time()))).fetchone()

    def session_user_id(self, token) -> int | None:
        """Mã tài khoản của phiên còn hạn (không gia hạn, không báo lỗi) — để giới hạn tần suất theo tài khoản."""
        row = self._session_row(token)
        return row["id"] if row else None

    def user_for_token(self, token: str) -> sqlite3.Row:
        row = self._session_row(token)
        if not row:
            raise LicenseError("not_logged_in", 401)
        if row["disabled"]:
            raise LicenseError("account_disabled", 403)
        self._renew_session(row)
        return row

    def _renew_session(self, row) -> None:
        """Phiên đang dùng → dời hạn bỏ không thêm SESSION_IDLE_DAYS (không quá SESSION_DAYS từ lúc đăng nhập).
        Không chờ khoá: nơi gọi có thể đang giữ khoá DB (khoá không vào lại được) → bỏ qua, lần sau gia hạn."""
        now = int(time.time())
        new_exp = min(row["created_at"] + SESSION_DAYS * 86400, now + SESSION_IDLE_DAYS * 86400)
        if new_exp <= row["expires_at"] or \
                row["expires_at"] - now > SESSION_IDLE_DAYS * 86400 - SESSION_RENEW_SECONDS:
            return  # không dời được nữa (chạm hạn 30 ngày), hoặc đã gia hạn trong ngày
        if not self._lock.acquire(blocking=False):
            return
        try:
            self._conn.execute("UPDATE sessions SET expires_at = ? WHERE token_hash = ? AND expires_at < ?",
                               (new_exp, row["token_hash"], new_exp))
        finally:
            self._lock.release()

    # ---------------------------------------------------------------- code

    def active_license(self, user_id: int):
        return self._conn.execute(
            "SELECT * FROM licenses WHERE user_id = ? AND status = 'active' ORDER BY id DESC LIMIT 1",
            (user_id,)).fetchone()

    def is_licensed(self, user_id: int, device_id: str) -> bool:
        lic = self.active_license(user_id)
        return bool(lic and lic["device_id"] and hmac.compare_digest(lic["device_id"], device_id))

    def activate(self, user_id: int, code: str, device_id: str) -> None:
        if not valid_device_id(device_id):
            raise LicenseError("bad_device")
        norm = normalize_code(code)
        if len(norm) != CODE_GROUPS * CODE_GROUP_LEN:
            raise LicenseError("bad_code")
        with self._tx() as c:
            lic = c.execute("SELECT * FROM licenses WHERE code_hash = ?", (sha256(norm),)).fetchone()
            if not lic:
                raise LicenseError("bad_code")
            if lic["user_id"] is None:  # code miễn phí: người kích hoạt đầu tiên giữ code
                if lic["status"] != "active":
                    raise LicenseError("code_revoked", 403)
                if c.execute("SELECT 1 FROM licenses WHERE user_id = ? AND status = 'active' LIMIT 1",
                             (user_id,)).fetchone():
                    raise LicenseError("code_account_has_license", 409)
                c.execute("UPDATE licenses SET user_id = ?, device_id = ?, activated_at = ? WHERE id = ?",
                          (user_id, device_id, int(time.time()), lic["id"]))
                return
            if lic["user_id"] != user_id:
                raise LicenseError("code_other_account", 403)
            if lic["status"] != "active":
                raise LicenseError("code_revoked", 403)
            if lic["device_id"] and lic["device_id"] != device_id:
                raise LicenseError("code_other_device", 403)
            if not lic["device_id"]:
                c.execute("UPDATE licenses SET device_id = ?, activated_at = ? WHERE id = ?",
                          (device_id, int(time.time()), lic["id"]))

    # ------------------------------------------------ yêu cầu cấp lại (đổi máy)

    def request_device(self, user_id: int, device_id: str, note: str = "") -> None:
        """Khách xin cấp lại quyền cho thiết bị này. Mỗi tài khoản giữ tối đa 1 yêu cầu đang chờ
        (gửi lại thì thay bằng thiết bị / lời nhắn mới nhất)."""
        if not valid_device_id(device_id):
            raise LicenseError("bad_device")
        note = (note if isinstance(note, str) else "").strip()[:MAX_NOTE]
        now = int(time.time())
        with self._tx() as c:
            lic = c.execute("SELECT device_id FROM licenses WHERE user_id = ? AND status = 'active' "
                            "ORDER BY id DESC LIMIT 1", (user_id,)).fetchone()
            if lic and lic["device_id"] == device_id:
                raise LicenseError("already_unlocked", 409)
            if not c.execute("SELECT 1 FROM licenses WHERE user_id = ? AND activated_at IS NOT NULL LIMIT 1",
                             (user_id,)).fetchone():
                raise LicenseError("no_code_yet", 403)  # chưa từng kích hoạt code → phải mua code
            pending = c.execute("SELECT id FROM device_requests WHERE user_id = ? AND status = 'pending'",
                                (user_id,)).fetchone()
            if pending:
                c.execute("UPDATE device_requests SET device_id = ?, note = ?, created_at = ? WHERE id = ?",
                          (device_id, note, now, pending["id"]))
            else:
                c.execute("INSERT INTO device_requests (user_id, device_id, note, created_at) VALUES (?, ?, ?, ?)",
                          (user_id, device_id, note, now))

    def latest_request(self, user_id: int, device_id: str) -> dict | None:
        """Yêu cầu gần nhất của thiết bị này (để app hiện 'đang chờ duyệt' / 'bị từ chối')."""
        row = self._conn.execute(
            "SELECT status, created_at, decided_at FROM device_requests WHERE user_id = ? AND device_id = ? "
            "ORDER BY id DESC LIMIT 1", (user_id, device_id)).fetchone()
        if not row or row["status"] == "approved":
            return None
        return {"status": row["status"], "created_at": row["created_at"], "decided_at": row["decided_at"]}

    def pending_requests(self):
        return self._conn.execute(
            "SELECT u.username, r.device_id, r.note, r.created_at, "
            "(SELECT l.device_id FROM licenses l WHERE l.user_id = u.id AND l.status = 'active' "
            " ORDER BY l.id DESC LIMIT 1) AS old_device "
            "FROM device_requests r JOIN users u ON u.id = r.user_id WHERE r.status = 'pending' "
            "ORDER BY r.created_at").fetchall()

    def approve_request(self, username: str, note: str = "", device: str | None = None) -> str:
        """Duyệt yêu cầu đang chờ: thu hồi code cũ, cấp quyền gắn sẵn vào thiết bị đã yêu cầu.
        Có `device`: chỉ duyệt nếu yêu cầu đang chờ đúng mã thiết bị đó (kiểm tra trong cùng giao dịch),
        không thì LicenseError("request_changed"). Trả về mã thiết bị được cấp."""
        user = self.find_user(username)
        if not user:
            raise LicenseError("no_such_user", 404)
        now = int(time.time())
        norm = normalize_code(generate_code())  # code ẩn: khách không cần nhập, chỉ giữ đúng cấu trúc bảng
        with self._tx() as c:
            req = c.execute("SELECT id, device_id FROM device_requests WHERE user_id = ? AND status = 'pending'",
                            (user["id"],)).fetchone()
            if not req:
                raise LicenseError("no_pending_request", 404)
            if device is not None and req["device_id"] != device:
                raise LicenseError("request_changed", 409)
            c.execute("UPDATE licenses SET status = 'revoked', revoked_at = ? "
                      "WHERE user_id = ? AND status = 'active'", (now, user["id"]))
            c.execute("INSERT INTO licenses (code_hash, code_hint, user_id, device_id, note, created_at, "
                      "activated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                      (sha256(norm), norm[-4:], user["id"], req["device_id"], note or "cấp lại theo yêu cầu",
                       now, now))
            c.execute("UPDATE device_requests SET status = 'approved', decided_at = ? WHERE id = ?",
                      (now, req["id"]))
            return req["device_id"]

    def reject_request(self, username: str, device: str | None = None) -> None:
        user = self.find_user(username)
        if not user:
            raise LicenseError("no_such_user", 404)
        with self._tx() as c:
            sql = "UPDATE device_requests SET status = 'rejected', decided_at = ? WHERE user_id = ? AND status = 'pending'"
            args = [int(time.time()), user["id"]]
            if device is not None:
                sql += " AND device_id = ?"
                args.append(device)
            cur = c.execute(sql, args)
            if not cur.rowcount:
                if device is not None and c.execute(
                        "SELECT 1 FROM device_requests WHERE user_id = ? AND status = 'pending'",
                        (user["id"],)).fetchone():
                    raise LicenseError("request_changed", 409)
                raise LicenseError("no_pending_request", 404)

    # ------------------------------------------------- nâng cấp (chuyển khoản)

    def submit_upgrade(self, user_id: int, device_id: str, image: str, note: str = "") -> str | None:
        """Khách gửi ảnh chuyển khoản để nâng cấp tài khoản. Mỗi tài khoản giữ tối đa 1 yêu cầu đang chờ:
        gửi lại thì yêu cầu cũ chuyển 'replaced' (giữ id mới để admin duyệt đúng ảnh đã xem).
        Trả về tên file ảnh của yêu cầu bị thay (để xoá), hoặc None."""
        if not valid_device_id(device_id):
            raise LicenseError("bad_device")
        note = (note if isinstance(note, str) else "").strip()[:MAX_NOTE]
        now = int(time.time())
        with self._tx() as c:
            lic = c.execute("SELECT device_id FROM licenses WHERE user_id = ? AND status = 'active' "
                            "ORDER BY id DESC LIMIT 1", (user_id,)).fetchone()
            if lic and lic["device_id"] == device_id:
                raise LicenseError("already_unlocked", 409)
            if lic and lic["device_id"]:
                raise LicenseError("already_upgraded", 409)  # đã mua, đang dùng ở máy khác → xin cấp lại
            old = c.execute("SELECT id, image FROM upgrades WHERE user_id = ? AND status = 'pending'",
                            (user_id,)).fetchone()
            if old:
                c.execute("UPDATE upgrades SET status = 'replaced', decided_at = ? WHERE id = ?", (now, old["id"]))
            c.execute("INSERT INTO upgrades (user_id, device_id, image, note, created_at) VALUES (?, ?, ?, ?, ?)",
                      (user_id, device_id, image, note, now))
            return old["image"] if old else None

    def latest_upgrade(self, user_id: int) -> dict | None:
        """Yêu cầu nâng cấp gần nhất của tài khoản (để app hiện 'đang chờ duyệt' / 'bị từ chối')."""
        row = self._conn.execute(
            "SELECT status, reason, created_at, decided_at FROM upgrades WHERE user_id = ? AND status != 'replaced' "
            "ORDER BY id DESC LIMIT 1", (user_id,)).fetchone()
        if not row or row["status"] == "approved":
            return None
        return {"status": row["status"], "reason": row["reason"], "created_at": row["created_at"],
                "decided_at": row["decided_at"]}

    def pending_upgrades(self):
        return self._conn.execute(
            "SELECT g.id, u.username, g.device_id, g.image, g.note, g.created_at, "
            "(SELECT o.code FROM pay_orders o WHERE o.user_id = g.user_id AND o.device_id = g.device_id "
            " ORDER BY o.id DESC LIMIT 1) AS order_code "
            "FROM upgrades g JOIN users u ON u.id = g.user_id WHERE g.status = 'pending' "
            "ORDER BY g.created_at").fetchall()

    def _pending_upgrade(self, c, username: str, upgrade_id: int | None):
        user = self.find_user(username)
        if not user:
            raise LicenseError("no_such_user", 404)
        row = c.execute("SELECT id, device_id, image FROM upgrades WHERE user_id = ? AND status = 'pending'",
                        (user["id"],)).fetchone()
        if not row:
            raise LicenseError("no_pending_upgrade", 404)
        if upgrade_id is not None and row["id"] != upgrade_id:
            raise LicenseError("upgrade_changed", 409)  # khách vừa gửi ảnh khác sau khi admin xem
        return user, row

    def approve_upgrade(self, username: str, note: str = "", upgrade_id: int | None = None) -> str:
        """Duyệt nâng cấp: tài khoản được mở khoá vĩnh viễn, gắn vào máy đã gửi ảnh (code cũ chưa dùng,
        nếu có, bị thu hồi). Có `upgrade_id`: chỉ duyệt nếu yêu cầu đang chờ đúng id đó.
        Tài khoản đã có quyền gắn máy (license active có device_id) → LicenseError("already_upgraded").
        Trả về mã thiết bị được mở khoá."""
        now = int(time.time())
        with self._tx() as c:
            user, row = self._pending_upgrade(c, username, upgrade_id)
            if self._has_device_license(c, user["id"]):
                raise LicenseError("already_upgraded", 409)  # như submit_upgrade: đã mua rồi, không cấp đè
            self._grant_permanent(c, user["id"], row["device_id"], note or "nâng cấp (chuyển khoản)", now)
            return row["device_id"]

    def has_device_license(self, user_id: int) -> bool:
        """Tài khoản đã mua / đã kích hoạt (có quyền đang gắn 1 máy nào đó)."""
        return self._has_device_license(self._conn, user_id)

    @staticmethod
    def _has_device_license(c, user_id: int) -> bool:
        lic = c.execute("SELECT device_id FROM licenses WHERE user_id = ? AND status = 'active' "
                        "ORDER BY id DESC LIMIT 1", (user_id,)).fetchone()
        return bool(lic and lic["device_id"])

    @staticmethod
    def _grant_permanent(c, user_id: int, device_id: str, note: str, now: int) -> None:
        """Mở khoá vĩnh viễn tài khoản trên `device_id` (trong giao dịch `c` đang mở): thu hồi code cũ chưa
        dùng, cấp code ẩn đã gắn máy, đóng yêu cầu nâng cấp (ảnh) đang chờ và đơn thanh toán của máy đó."""
        norm = normalize_code(generate_code())  # code ẩn: khách không cần nhập
        c.execute("UPDATE licenses SET status = 'revoked', revoked_at = ? "
                  "WHERE user_id = ? AND status = 'active'", (now, user_id))
        c.execute("INSERT INTO licenses (code_hash, code_hint, user_id, device_id, note, created_at, "
                  "activated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                  (sha256(norm), norm[-4:], user_id, device_id, note, now, now))
        c.execute("UPDATE upgrades SET status = 'approved', decided_at = ? WHERE user_id = ? AND status = 'pending'",
                  (now, user_id))
        c.execute("UPDATE pay_orders SET status = 'paid', paid_at = ? "
                  "WHERE user_id = ? AND device_id = ? AND status = 'pending'", (now, user_id, device_id))

    @staticmethod
    def grant_web_license(c, user_id: int, note: str, now: int) -> None:
        """Mua gói trên web (market.py): quyền vĩnh viễn CHƯA gắn máy (device_id NULL, activated_at đã đặt —
        khác code `issue` chưa kích hoạt). Lần đầu app hỏi trạng thái bằng tài khoản đó thì tự gắn máy
        (claim_web_license). Thu hồi code cũ chưa dùng (nếu có), trong giao dịch `c` đang mở."""
        norm = normalize_code(generate_code())  # code ẩn: khách không cần nhập
        c.execute("UPDATE licenses SET status = 'revoked', revoked_at = ? "
                  "WHERE user_id = ? AND status = 'active'", (now, user_id))
        c.execute("INSERT INTO licenses (code_hash, code_hint, user_id, device_id, note, created_at, activated_at) "
                  "VALUES (?, ?, ?, NULL, ?, ?, ?)", (sha256(norm), norm[-4:], user_id, note, now, now))

    def claim_web_license(self, user_id: int, device_id: str) -> bool:
        """Gói mua trên web chưa gắn máy → gắn vào máy đang hỏi (lần đầu mở app). Trả True nếu vừa gắn."""
        if not valid_device_id(device_id):
            return False
        with self._tx() as c:
            return bool(c.execute("UPDATE licenses SET device_id = ? WHERE user_id = ? AND status = 'active' "
                                  "AND device_id IS NULL AND activated_at IS NOT NULL",
                                  (device_id, user_id)).rowcount)

    def reject_upgrade(self, username: str, reason: str = "", upgrade_id: int | None = None) -> None:
        reason = (reason or "").strip()[:MAX_NOTE]
        with self._tx() as c:
            _user, row = self._pending_upgrade(c, username, upgrade_id)
            c.execute("UPDATE upgrades SET status = 'rejected', reason = ?, decided_at = ? WHERE id = ?",
                      (reason, int(time.time()), row["id"]))

    # ------------------------------------------------- thanh toán tự động

    def payment_order(self, user_id: int, device_id: str) -> str:
        """Mã đơn (không kèm tiền tố) của tài khoản trên máy này; chưa có thì tạo. Mỗi tài khoản + máy giữ 1
        đơn đang chờ, dùng mãi tới khi trả xong (nội dung CK không đổi giữa các lần mở app)."""
        if not valid_device_id(device_id):
            raise LicenseError("bad_device")
        sql = "SELECT code FROM pay_orders WHERE user_id = ? AND device_id = ? AND status = 'pending'"
        row = self._conn.execute(sql, (user_id, device_id)).fetchone()
        if row:
            return row["code"]
        with self._tx() as c:
            row = c.execute(sql, (user_id, device_id)).fetchone()
            if row:
                return row["code"]
            for _ in range(8):
                code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(ORDER_CODE_LEN))
                if c.execute("SELECT 1 FROM pay_orders WHERE code = ?", (code,)).fetchone():
                    continue  # trùng mã (rất hiếm) → sinh mã khác
                c.execute("INSERT INTO pay_orders (user_id, device_id, code, created_at) VALUES (?, ?, ?, ?)",
                          (user_id, device_id, code, int(time.time())))
                return code
        raise LicenseError("server_error", 500)

    def record_payment(self, provider: str, tx_id: str, amount: int, content: str, reference: str,
                       price: int) -> dict:
        """Ghi 1 giao dịch tiền vào (webhook) và mở khoá nếu khớp đơn. Cổng gửi lại cùng `tx_id` → không làm
        gì thêm (result "duplicate"). Trả về {"result", "username", "order", "id"}; result:
          paid      — khớp đơn, đủ tiền → đã mở khoá máy của đơn
          unmatched — không thấy mã đơn trong nội dung CK
          underpaid — thiếu tiền (so với `price`)
          already   — tài khoản đã mở khoá từ trước (trả 2 lần) → chủ app hoàn tiền / bỏ qua
          donation  — không có mã đơn, nội dung là tiền ủng hộ (payments.DONATE_CONTENT) → không cần xử lý
        """
        now = int(time.time())
        with self._tx() as c:
            dup = c.execute("SELECT id FROM pay_transactions WHERE provider = ? AND tx_id = ?",
                            (provider, tx_id)).fetchone()
            if dup:
                return {"result": "duplicate", "username": None, "order": None, "id": dup["id"]}
            order = None
            for code in find_order_codes(content):
                order = c.execute("SELECT * FROM pay_orders WHERE code = ?", (code,)).fetchone()
                if order:
                    break
            if order is None:
                result = "donation" if payments.is_donation(content) else "unmatched"
            elif order["status"] != "pending" or self._has_device_license(c, order["user_id"]):
                result = "already"
            elif amount < price:
                result = "underpaid"
            else:
                self._grant_permanent(c, order["user_id"], order["device_id"],
                                      f"thanh toán tự động ({provider} #{tx_id})", now)
                result = "paid"
            cur = c.execute(
                "INSERT INTO pay_transactions (provider, tx_id, amount, content, reference, order_id, user_id, "
                "result, received_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (provider, tx_id, int(amount), (content or "")[:300], (reference or "")[:64],
                 order["id"] if order else None, order["user_id"] if order else None, result, now))
            username = None
            if order:
                user = c.execute("SELECT username FROM users WHERE id = ?", (order["user_id"],)).fetchone()
                username = user["username"] if user else None
            return {"result": result, "username": username, "order": order["code"] if order else None,
                    "id": cur.lastrowid}

    def payment_transactions(self, unresolved_only: bool = True, limit: int = 50):
        """Giao dịch đã nhận, mới nhất trước. unresolved_only: chỉ giao dịch không khớp chưa xử lý."""
        sql = ("SELECT t.id, t.provider, t.tx_id, t.amount, t.content, t.reference, t.result, t.received_at, "
               "t.resolved_at, t.note, u.username, o.code AS order_code FROM pay_transactions t "
               "LEFT JOIN users u ON u.id = t.user_id LEFT JOIN pay_orders o ON o.id = t.order_id")
        if unresolved_only:
            sql += " WHERE t.result NOT IN ('paid', 'donation') AND t.resolved_at IS NULL"
        return self._conn.execute(sql + " ORDER BY t.id DESC LIMIT ?", (int(limit),)).fetchall()

    def assign_payment(self, tx_row_id: int, username: str, note: str = "") -> str:
        """Chủ app gán tay 1 giao dịch không khớp (khách ghi sai nội dung / thiếu ít tiền) cho tài khoản: mở
        khoá máy của đơn đang chờ gần nhất của tài khoản đó. Trả về mã thiết bị được mở khoá."""
        user = self.find_user(username)
        if not user:
            raise LicenseError("no_such_user", 404)
        now = int(time.time())
        with self._tx() as c:
            tx = c.execute("SELECT * FROM pay_transactions WHERE id = ?", (tx_row_id,)).fetchone()
            if not tx:
                raise LicenseError("no_such_payment", 404)
            if tx["result"] == "paid" or tx["resolved_at"] is not None:
                raise LicenseError("payment_already_used", 409)
            if self._has_device_license(c, user["id"]):
                raise LicenseError("already_upgraded", 409)
            order = c.execute("SELECT * FROM pay_orders WHERE user_id = ? AND status = 'pending' "
                              "ORDER BY id DESC LIMIT 1", (user["id"],)).fetchone()
            if not order:
                raise LicenseError("no_pending_order", 404)
            self._grant_permanent(c, user["id"], order["device_id"],
                                  note or f"gán tay giao dịch {tx['provider']} #{tx['tx_id']}", now)
            c.execute("UPDATE pay_transactions SET result = 'paid', order_id = ?, user_id = ?, resolved_at = ?, "
                      "note = ? WHERE id = ?", (order["id"], user["id"], now, (note or "")[:MAX_NOTE], tx_row_id))
            return order["device_id"]

    def resolve_payment(self, tx_row_id: int, note: str = "") -> None:
        """Đánh dấu đã xử lý xong 1 giao dịch không khớp (đã hoàn tiền / bỏ qua)."""
        with self._tx() as c:
            cur = c.execute("UPDATE pay_transactions SET resolved_at = ?, note = ? "
                            "WHERE id = ? AND result != 'paid' AND resolved_at IS NULL",
                            (int(time.time()), (note or "")[:MAX_NOTE], tx_row_id))
            if not cur.rowcount:
                raise LicenseError("no_such_payment", 404)

    # ------------------------------------------------------- việc của admin

    def find_user(self, username: str):
        return self._conn.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()

    def issue(self, username: str, note: str = "") -> str:
        """Cấp code mới cho tài khoản; thu hồi code cũ (nếu có). Trả về code (chỉ hiện 1 lần)."""
        user = self.find_user(username)
        if not user:
            raise LicenseError("no_such_user", 404)
        code = generate_code()
        norm = normalize_code(code)
        now = int(time.time())
        with self._tx() as c:
            c.execute("UPDATE licenses SET status = 'revoked', revoked_at = ? "
                      "WHERE user_id = ? AND status = 'active'", (now, user["id"]))
            c.execute("INSERT INTO licenses (code_hash, code_hint, user_id, note, created_at) "
                      "VALUES (?, ?, ?, ?, ?)", (sha256(norm), norm[-4:], user["id"], note, now))
        return code

    def create_code(self, note: str = "") -> tuple:
        """Tạo code miễn phí chưa gắn tài khoản. Trả (id, code, hint, created_at); chỉ lưu băm."""
        code = generate_code()
        norm = normalize_code(code)
        now = int(time.time())
        with self._tx() as c:
            cur = c.execute("INSERT INTO licenses (code_hash, code_hint, user_id, note, created_at) "
                            "VALUES (?, ?, NULL, ?, ?)", (sha256(norm), norm[-4:], note, now))
            return cur.lastrowid, code, norm[-4:], now

    def revoke_code(self, code_id: int) -> None:
        with self._tx() as c:
            lic = c.execute("SELECT status FROM licenses WHERE id = ?", (code_id,)).fetchone()
            if not lic:
                raise LicenseError("no_such_code", 404)
            if lic["status"] == "revoked":
                raise LicenseError("code_already_revoked", 409)
            c.execute("UPDATE licenses SET status = 'revoked', revoked_at = ? WHERE id = ?",
                      (int(time.time()), code_id))

    def revoke(self, username: str) -> int:
        user = self.find_user(username)
        if not user:
            raise LicenseError("no_such_user", 404)
        with self._tx() as c:
            cur = c.execute("UPDATE licenses SET status = 'revoked', revoked_at = ? "
                            "WHERE user_id = ? AND status = 'active'", (int(time.time()), user["id"]))
            return cur.rowcount

    def set_disabled(self, username: str, disabled: bool) -> None:
        user = self.find_user(username)
        if not user:
            raise LicenseError("no_such_user", 404)
        with self._tx() as c:
            c.execute("UPDATE users SET disabled = ? WHERE id = ?", (1 if disabled else 0, user["id"]))
            if disabled:
                c.execute("DELETE FROM sessions WHERE user_id = ?", (user["id"],))

    def delete_user(self, username: str) -> dict:
        """
        Xoá hẳn tài khoản theo yêu cầu của khách (chính sách quyền riêng tư): tài khoản, phiên đăng nhập,
        code đã gắn, yêu cầu cấp lại, yêu cầu nâng cấp, đơn + giao dịch thanh toán, sheet đã đăng lên cộng đồng + lượt thích / báo cáo /
        bình luận / chấm điểm, báo lỗi đã gửi khi đăng nhập
        (ON DELETE CASCADE). Creator đã bán sheet: xem _anonymize_creator. Trả về số dòng đã xoá theo
        bảng, "images" = tên file ảnh chuyển khoản và "bug_files" = file đính kèm báo lỗi để nơi gọi xoá file
        trong payments/ và bug_reports/; "sheets_kept" = số sheet giữ lại cho người mua.
        """
        with self._tx() as c:
            user = c.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
            if not user:
                raise LicenseError("no_such_user", 404)
            uid = user["id"]
            # Bảng cộng đồng (community.py) chỉ có khi máy chủ đã chạy bản có thư viện cộng đồng
            existing = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
            counts = {table: c.execute(f"SELECT COUNT(*) FROM {table} WHERE user_id = ?", (uid,)).fetchone()[0]
                      if table in existing else 0
                      for table in ("sessions", "licenses", "device_requests", "upgrades", "pay_orders",
                                    "pay_transactions", "sheets", "sheet_likes", "sheet_reports", "sheet_comments",
                                    "sheet_ratings", "creators", "creator_vault", "bug_reports")}
            images = [r["image"] for r in c.execute("SELECT image FROM upgrades WHERE user_id = ?", (uid,))]
            bug_files = [r["name"] for r in c.execute(
                "SELECT f.name FROM bug_files f JOIN bug_reports b ON b.id = f.report_id WHERE b.user_id = ?",
                (uid,))] if "bug_files" in existing else []
            market = None
            kept = []
            if {"sheets", "market_orders"} <= existing:
                import market  # import muộn: market import license_db
                marks = ",".join("?" * len(market.OWNED))
                kept = c.execute(
                    "SELECT * FROM sheets s WHERE s.user_id = ? AND s.status != 'removed' AND EXISTS (SELECT 1 FROM "
                    "market_orders o WHERE o.sheet_id = s.id AND o.buyer_id IS NOT NULL AND o.buyer_id != ? "
                    f"AND o.status IN ({marks}))", (uid, uid, *market.OWNED)).fetchall()
                # Thôi bán: đơn chưa trả thì huỷ; đơn đã báo chuyển khoản để chủ app đối chiếu (tiền về → chờ hoàn)
                c.execute("UPDATE market_orders SET status = 'cancelled', updated_at = ? WHERE creator_id = ? "
                          "AND kind = 'sheet' AND status = 'pending' AND claimed_at IS NULL", (int(time.time()), uid))
            if kept or (market and self._owed(c, uid)):
                self._anonymize_creator(c, uid, kept, existing)
            else:
                c.execute("DELETE FROM users WHERE id = ?", (uid,))
            if market:
                market.clear_settled(c)
        counts["sheets"] -= len(kept)
        return {"username": user["username"], **counts, "sheets_kept": len(kept), "images": images,
                "bug_files": bug_files}

    @staticmethod
    def _owed(c, uid: int) -> int:
        return c.execute("SELECT COALESCE(SUM(amount), 0) FROM market_orders WHERE creator_id = ? "
                         "AND status IN ('held', 'disputed', 'released')", (uid,)).fetchone()[0]

    def creator_owed(self, username: str) -> int:
        """Tiền chợ sheet web còn giữ / chưa trả cho creator này (xem trước khi xoá tài khoản)."""
        user = self.find_user(username)
        has_market = self._conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'market_orders'").fetchone()
        return self._owed(self._conn, user["id"]) if user and has_market else 0

    @staticmethod
    def _anonymize_creator(c, uid: int, kept: list, existing: set) -> None:
        """Xoá tài khoản creator có sheet đã bán hoặc còn tiền chưa trả. sheets.user_id là NOT NULL + CASCADE nên không
        xoá dòng users mà đổi nó thành dòng trống (tên "deleted-…", không Google / email / mật khẩu, khoá). Mọi dữ
        liệu khác xử lý đúng như khi xoá: cột CASCADE → xoá dòng, cột SET NULL → bỏ gắn. Chỉ còn sheet đã bán (ẩn,
        không mô tả) và số tài khoản trống trong market_orders.creator_id để đối soát / trả tiền."""
        import community
        hide = [(community.AUTO_HIDDEN if community.open_to_buyers(c, s) else 1,
                 community.fold(f"{s['title']} {s['artist']}"), s["id"]) for s in kept]
        ids = [s["id"] for s in kept]
        for table in sorted(existing):
            for fk in c.execute(f"PRAGMA foreign_key_list({table})").fetchall():
                if fk["table"] != "users" or (table, fk["from"]) == ("market_orders", "creator_id"):
                    continue
                if fk["on_delete"] != "CASCADE":
                    c.execute(f"UPDATE {table} SET {fk['from']} = NULL WHERE {fk['from']} = ?", (uid,))
                elif table == "sheets":
                    c.execute(f"DELETE FROM sheets WHERE user_id = ? AND id NOT IN ({','.join('?' * len(ids))})",
                              (uid, *ids))
                else:
                    c.execute(f"DELETE FROM {table} WHERE {fk['from']} = ?", (uid,))
        c.executemany("UPDATE sheets SET status = 'hidden', reviewed = ?, search = ?, description = '' WHERE id = ?", hide)
        name = "deleted-" + secrets.token_hex(4)
        while c.execute("SELECT 1 FROM users WHERE username = ?", (name,)).fetchone():
            name = "deleted-" + secrets.token_hex(4)
        c.execute("UPDATE users SET username = ?, pw_hash = ?, created_at = ?, disabled = 1, google_sub = NULL, "
                  "email = '' WHERE id = ?", (name, DELETED_PW, int(time.time()), uid))

    def set_password(self, username: str, password: str) -> None:
        user = self.find_user(username)
        if not user:
            raise LicenseError("no_such_user", 404)
        if not (MIN_PASSWORD <= len(password) <= MAX_PASSWORD):
            raise LicenseError("bad_password")
        with self._tx() as c:
            c.execute("UPDATE users SET pw_hash = ? WHERE id = ?", (hash_password(password), user["id"]))
            c.execute("DELETE FROM sessions WHERE user_id = ?", (user["id"],))

    def list_users(self):
        return self._conn.execute(
            "SELECT u.username, u.created_at, u.disabled, u.google_sub, u.email, l.code_hint, l.device_id, "
            "l.activated_at, "
            "l.note FROM users u LEFT JOIN licenses l ON l.user_id = u.id AND l.status = 'active' "
            "ORDER BY u.created_at").fetchall()

    def license_history(self, username: str):
        user = self.find_user(username)
        if not user:
            raise LicenseError("no_such_user", 404)
        return self._conn.execute(
            "SELECT code_hint, device_id, status, note, created_at, activated_at, revoked_at "
            "FROM licenses WHERE user_id = ? ORDER BY id", (user["id"],)).fetchall()


# ------------------------------------------------------------ phiếu ký offline

def make_lease(signing_key, username: str, device_id: str, days: float) -> dict:
    """Phiếu xác nhận 'tài khoản X đã mở khoá trên thiết bị Y tới thời điểm exp', ký Ed25519.

    Client giữ phiếu để vẫn dùng được khi máy chủ tạm offline; hết hạn phải kiểm tra lại.
    """
    now = int(time.time())
    payload = json.dumps({"u": username, "d": device_id, "iat": now, "exp": now + int(days * 86400)},
                         separators=(",", ":"), sort_keys=True).encode("utf-8")
    sig = signing_key.sign(payload)
    return {"payload": base64.b64encode(payload).decode(), "sig": base64.b64encode(sig).decode()}

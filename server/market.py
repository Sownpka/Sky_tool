"""
market.py
---------
Creator, bán sheet, xin sheet có thưởng và giữ tiền trung gian (escrow) cho thư viện cộng đồng.
Dùng chung DB / tài khoản với license_db + community. Không thu phí: creator nhận đủ số tiền người mua trả.

Vai trò creator:
  - Tài khoản thường nộp hồ sơ (tên hiển thị, giới thiệu, link kênh / trang cá nhân, vài sheet mẫu đã đăng)
    → chủ app duyệt / từ chối trên trang #/admin (thẻ Creator). Duyệt rồi vẫn thu hồi được (revoked).
  - Creator đã duyệt: đặt giá cho sheet của mình (MIN_PRICE..MAX_PRICE, bội số PRICE_STEP; 0 = miễn phí),
    nhận thưởng của lời xin sheet, khai tài khoản ngân hàng để nhận tiền.
  - Creator đã mua gói (tài khoản đã mở khoá Convert + Sửa nốt trong app, hoặc mua trên web) → dùng Convert MIDI
    và Sửa nốt ngay trên web (#/studio). Mua gói trên web: license_db tạo quyền chưa gắn máy, app mở bằng tài khoản
    đó thì tự nhận máy (LicenseDB.claim_web_license).

Tiền đi qua tài khoản của web (data/payment.json — cùng tài khoản nhận tiền nâng cấp):
  1. Người mua tạo đơn (market_orders) → nội dung CK = ORDER_PREFIX + mã đơn (vd "SKMAB2C3D4E").
  2. Tiền về: webhook SePay dò mã (record_payment) hoặc chủ app bấm «Đã nhận tiền» → đơn "held" (web đang giữ).
     Mua sheet: người mua tải được ngay, có HOLD_DAYS ngày để «Xác nhận» hoặc «Khiếu nại».
     Thưởng xin sheet: chờ creator nộp sheet; nộp xong người xin có HOLD_DAYS ngày để nhận / khiếu nại.
  3. Xác nhận (hoặc hết HOLD_DAYS không khiếu nại) → "released": nợ creator. Chủ app chuyển khoản tay cho creator
     (thẻ Trả creator, có QR VietQR tới tài khoản creator) rồi bấm «Đã trả» → "paid_out".
  4. Khiếu nại → "disputed": chủ app quyết: trả creator (released), hoàn tiền (refund → refunded), hoặc với thưởng
     xin sheet: mở lại cho creator khác nộp (held).
  5. Đơn đã bấm «Tôi đã chuyển khoản» (claimed): đổi giá không huỷ đơn (giữ số tiền cũ), người mua chỉ huỷ được sau
     CLAIM_WAIT_SECONDS. Tiền về cho sheet không còn giao được (đã xoá / gỡ, creator đã xoá tài khoản) → "refund".
  6. Chuyển nhiều lần: các khoản của cùng 1 đơn cộng dồn (result "underpaid"), đủ giá thì đơn được trả. Phần dư ghi thành
     1 dòng riêng (provider "excess", result "overpaid"). Mọi khoản result != "paid" chưa resolved = tiền chủ app còn
     phải xử lý. Đơn đã có một phần tiền được giữ như đơn đã báo chuyển khoản.
  7. Chủ app từ chối lời báo chuyển khoản (reject_claim): đơn → cancelled, ghi giờ ở market_claim_rejections; tiền về sau vẫn nhận.
  Mua gói: tiền về là mở khoá luôn ("done"), không giữ.

Trạng thái đơn: pending (chờ CK) · held · disputed · released · paid_out · refund (chờ hoàn) · refunded ·
cancelled · done (gói).
"""

import json
import re
import secrets
import time

import payments
from license_db import CODE_ALPHABET, DELETED_PW, LicenseDB, LicenseError

ORDER_PREFIX = "SKM"   # nội dung CK; khác "SKY" của nâng cấp trong app để webhook phân biệt
ORDER_CODE_LEN = 8
MIN_PRICE = 5_000
MAX_PRICE = 2_000_000
PRICE_STEP = 1_000
MIN_BOUNTY = 10_000
MAX_BOUNTY = 5_000_000
HOLD_DAYS = 3
HOLD_SECONDS = HOLD_DAYS * 86400
PREVIEW_SECONDS = 15.0         # nghe thử ngoài danh sách (mọi bài); sheet bán: người chưa mua chỉ nghe / tập bấy nhiêu giây
MAX_NAME = 60
MAX_BIO = 1000
MAX_LINKS = 5
MAX_LINK = 200
MAX_SAMPLES = 5
MAX_REASON = 500
MAX_REFUND_INFO = 200
CLAIM_WAIT_SECONDS = 3 * 86400     # đã báo chuyển khoản: chừng này giây không thấy tiền → người mua huỷ được (bấm nhầm)
UNPAID_GUARD_SECONDS = 3 * 86400   # đơn chưa trả còn mới → creator chưa xoá được sheet
CLAIM_GUARD_SECONDS = 30 * 86400   # đơn đã báo chuyển khoản → chưa xoá được sheet (quá hạn coi như bỏ)
MAX_PENDING_ORDERS = 10        # đơn chờ CK cùng lúc / tài khoản (chống tạo rác)
CREATOR_STATUSES = ("pending", "approved", "rejected", "revoked")
OWNED = ("held", "disputed", "released", "paid_out")   # đơn còn hiệu lực: người mua có quyền tải sheet
LINK_RE = re.compile(r"^https?://[^\s<>\"']{3,200}$", re.I)

SCHEMA = """
CREATE TABLE IF NOT EXISTS creators (
    user_id        INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    status         TEXT NOT NULL DEFAULT 'pending',   -- pending | approved | rejected | revoked
    display_name   TEXT NOT NULL DEFAULT '',
    bio            TEXT NOT NULL DEFAULT '',
    links          TEXT NOT NULL DEFAULT '[]',        -- JSON ["https://..."]
    samples        TEXT NOT NULL DEFAULT '[]',        -- JSON [số sheet mẫu]
    bank_bin       TEXT NOT NULL DEFAULT '',
    bank_name      TEXT NOT NULL DEFAULT '',
    account_number TEXT NOT NULL DEFAULT '',
    account_name   TEXT NOT NULL DEFAULT '',
    reason         TEXT NOT NULL DEFAULT '',          -- lý do từ chối / thu hồi (creator thấy)
    created_at     INTEGER NOT NULL,
    updated_at     INTEGER NOT NULL,
    decided_at     INTEGER
);
CREATE TABLE IF NOT EXISTS market_payouts (
    id          INTEGER PRIMARY KEY,
    creator_id  INTEGER REFERENCES users(id) ON DELETE SET NULL,
    amount      INTEGER NOT NULL,
    note        TEXT NOT NULL DEFAULT '',
    created_at  INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS market_orders (
    id           INTEGER PRIMARY KEY,
    kind         TEXT NOT NULL,                       -- sheet | bounty | package
    code         TEXT NOT NULL UNIQUE,                -- mã đơn trong nội dung CK (sau tiền tố SKM)
    buyer_id     INTEGER REFERENCES users(id) ON DELETE SET NULL,
    creator_id   INTEGER REFERENCES users(id) ON DELETE SET NULL,   -- người nhận tiền
    sheet_id     INTEGER REFERENCES sheets(id) ON DELETE SET NULL,
    request_id   INTEGER REFERENCES sheet_requests(id) ON DELETE SET NULL,
    amount       INTEGER NOT NULL,
    title        TEXT NOT NULL DEFAULT '',            -- tên bài lúc tạo đơn (còn khi sheet bị xoá)
    status       TEXT NOT NULL DEFAULT 'pending',
    claimed_at   INTEGER,                             -- người mua bấm «Tôi đã chuyển khoản»
    paid_at      INTEGER,
    submitted_at INTEGER,                             -- thưởng xin sheet: lúc creator nộp sheet
    release_at   INTEGER,                             -- hết hạn khiếu nại → tự xác nhận
    released_at  INTEGER,
    payout_id    INTEGER REFERENCES market_payouts(id) ON DELETE SET NULL,
    dispute      TEXT NOT NULL DEFAULT '',            -- lý do khiếu nại / từ chối sheet nộp
    refund_info  TEXT NOT NULL DEFAULT '',            -- tài khoản nhận hoàn tiền (người mua tự ghi)
    note         TEXT NOT NULL DEFAULT '',            -- ghi chú của chủ app
    created_at   INTEGER NOT NULL,
    updated_at   INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_morders_buyer ON market_orders(buyer_id, status);
CREATE INDEX IF NOT EXISTS idx_morders_creator ON market_orders(creator_id, status);
CREATE INDEX IF NOT EXISTS idx_morders_sheet ON market_orders(sheet_id, buyer_id);
CREATE INDEX IF NOT EXISTS idx_morders_request ON market_orders(request_id);
CREATE INDEX IF NOT EXISTS idx_morders_status ON market_orders(status, release_at);
CREATE TABLE IF NOT EXISTS market_payments (
    id          INTEGER PRIMARY KEY,
    provider    TEXT NOT NULL,                        -- sepay | admin | excess (phần dư của 1 giao dịch)
    tx_id       TEXT NOT NULL,
    amount      INTEGER NOT NULL,
    content     TEXT NOT NULL DEFAULT '',
    reference   TEXT NOT NULL DEFAULT '',
    order_id    INTEGER REFERENCES market_orders(id) ON DELETE SET NULL,
    result      TEXT NOT NULL,                        -- paid | underpaid | already | overpaid | GONE (bên dưới)
    received_at INTEGER NOT NULL,
    resolved_at INTEGER,
    note        TEXT NOT NULL DEFAULT '',
    UNIQUE (provider, tx_id)
);
CREATE INDEX IF NOT EXISTS idx_mpay_order ON market_payments(order_id);
CREATE TABLE IF NOT EXISTS market_claim_rejections (
    order_id    INTEGER PRIMARY KEY REFERENCES market_orders(id) ON DELETE CASCADE,
    rejected_at INTEGER NOT NULL                      -- chủ app từ chối lời báo «Tôi đã chuyển khoản»
);
CREATE TABLE IF NOT EXISTS creator_vault (
    id          INTEGER PRIMARY KEY,
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title       TEXT NOT NULL,
    artist      TEXT NOT NULL DEFAULT '',
    source      TEXT NOT NULL DEFAULT '',             -- convert | studio | upload | community
    notes       INTEGER NOT NULL,
    duration    REAL NOT NULL,
    flagged     INTEGER NOT NULL DEFAULT 0,           -- số nốt lạc giọng còn cờ (cần nghe lại)
    events      TEXT NOT NULL,                        -- JSON [{time, duration, key[, flag, orig]}] dạng sheet của app
    created_at  INTEGER NOT NULL,
    updated_at  INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_vault_user ON creator_vault(user_id, updated_at);
"""
VAULT_LIMIT = 300               # sheet / kho creator
VAULT_SOURCES = ("convert", "studio", "upload", "community")
NOTE_NAME_RE = re.compile(r"^[A-G]#?-?\d$")

# Thưởng đang hiệu lực của 1 lời xin sheet q (dùng trong community._request_select)
BOUNTY_SQL = ("(SELECT b.{col} FROM market_orders b WHERE b.request_id = q.id AND b.kind = 'bounty' "
              "AND b.status IN ('held', 'disputed', 'released', 'paid_out') ORDER BY b.id DESC LIMIT 1)")


def find_codes(content: str) -> list[str]:
    """Mã đơn trong nội dung CK (ngân hàng hay chèn / bỏ dấu cách, gạch, chấm) — như license_db.find_order_codes."""
    flat = re.sub(r"[^A-Z0-9]", "", (content or "").upper())
    codes = []
    for m in re.finditer(ORDER_PREFIX, flat):
        code = flat[m.end():m.end() + ORDER_CODE_LEN]
        if len(code) == ORDER_CODE_LEN and code not in codes:
            codes.append(code)
    return codes


def _clean(value, limit: int, multiline: bool = False) -> str:
    import community  # tránh import vòng lúc nạp module
    return community.clean_text(value, limit, multiline)


def _int(value, error: str = "bad_request") -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 0 < value < 2 ** 31:
        raise LicenseError(error)
    return value


def check_amount(value, low: int, high: int, error: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high or value % PRICE_STEP:
        raise LicenseError(error)
    return value


# Đơn nhận đủ tiền nhưng không giao được → đơn "refund"; các khoản tiền của đơn ghi kết quả này
GONE = ("sheet_gone", "request_gone", "duplicate_order")
# Đơn o đã nhận một phần tiền (chủ app chưa hoàn)
_PART_PAID = ("EXISTS (SELECT 1 FROM market_payments p WHERE p.order_id = o.id AND p.result = 'underpaid' "
              "AND p.resolved_at IS NULL AND p.received_at > ?)")


def sheet_awaits_payment(c, sheet_id: int, now: int) -> bool:
    """Sheet có đơn đã báo chuyển khoản / đã nhận một phần tiền, hoặc đơn chưa trả còn mới (đơn bỏ quên lâu ngày thì
    không tính)."""
    old = now - CLAIM_GUARD_SECONDS
    return bool(c.execute("SELECT 1 FROM market_orders o WHERE o.sheet_id = ? AND o.status = 'pending' "
                          f"AND (o.created_at > ? OR o.claimed_at > ? OR {_PART_PAID}) LIMIT 1",
                          (sheet_id, now - UNPAID_GUARD_SECONDS, old, old)).fetchone())


def request_awaits_payment(c, request_id: int, now: int) -> bool:
    """Lời xin có đơn thưởng đã báo chuyển khoản / đã nhận một phần tiền (đơn chưa trả gì thì không tính)."""
    old = now - CLAIM_GUARD_SECONDS
    return bool(c.execute("SELECT 1 FROM market_orders o WHERE o.request_id = ? AND o.status = 'pending' "
                          f"AND (o.claimed_at > ? OR {_PART_PAID}) LIMIT 1", (request_id, old, old)).fetchone())


def clear_settled(c) -> None:
    """Người mua đã xoá tài khoản: đơn đã xong thì xoá lý do khiếu nại + tài khoản nhận hoàn tiền. Đơn còn giữ tiền /
    khiếu nại / chờ hoàn vẫn giữ, tới khi xong (gọi lại hàm này). Chạy lại vô hại."""
    c.execute("UPDATE market_orders SET dispute = '', refund_info = '' WHERE buyer_id IS NULL "
              "AND status NOT IN ('held', 'disputed', 'refund') AND (dispute != '' OR refund_info != '')")


class MarketStore:
    def __init__(self, db: LicenseDB, community_store, payment_path=None, clock=time.time):
        self.db = db
        self.community = community_store
        self.payment_path = payment_path
        self.clock = clock
        db._conn.executescript(SCHEMA)
        with db._tx() as c:
            clear_settled(c)  # đơn cũ của người đã xoá tài khoản trước khi có quy tắc này

    @property
    def _c(self):
        return self.db._conn

    def now(self) -> int:
        return int(self.clock())

    # ------------------------------------------------------------ tự xác nhận

    def tick(self) -> int:
        """Đơn đang giữ đã quá hạn khiếu nại → tự xác nhận (released). Gọi đầu mỗi request (rẻ, có index)."""
        now = self.now()
        with self.db._tx() as c:
            n = c.execute("UPDATE market_orders SET status = 'released', released_at = release_at, updated_at = ? "
                          "WHERE status = 'held' AND release_at IS NOT NULL AND release_at <= ?",
                          (now, now)).rowcount
            if n:
                clear_settled(c)
            return n

    # ------------------------------------------------------------ creator

    def creator_row(self, user_id: int):
        return self._c.execute("SELECT * FROM creators WHERE user_id = ?", (user_id,)).fetchone()

    def is_creator(self, user_id: int) -> bool:
        row = self.creator_row(user_id)
        return bool(row and row["status"] == "approved")

    @staticmethod
    def _creator(row, private: bool = False) -> dict | None:
        if row is None:
            return None
        out = {"status": row["status"], "display_name": row["display_name"], "bio": row["bio"],
               "links": json.loads(row["links"] or "[]")}
        if private:
            out.update({"samples": json.loads(row["samples"] or "[]"), "reason": row["reason"],
                        "created_at": row["created_at"], "decided_at": row["decided_at"],
                        "bank": {"bank_bin": row["bank_bin"], "bank_name": row["bank_name"],
                                 "account_number": row["account_number"], "account_name": row["account_name"]}})
        return out

    def public_profile(self, user_id: int) -> dict | None:
        """Hồ sơ hiện trên trang người đăng — chỉ creator đã duyệt."""
        row = self.creator_row(user_id)
        return self._creator(row) if row and row["status"] == "approved" else None

    def apply(self, user_id: int, display_name, bio, links, samples) -> dict:
        """Nộp (lại) hồ sơ creator. Đang chờ thì sửa hồ sơ; đã duyệt thì báo already_creator."""
        name = _clean(display_name, MAX_NAME)
        bio = _clean(bio, MAX_BIO, multiline=True)
        if not name:
            raise LicenseError("bad_name")
        if len(bio) < 20:
            raise LicenseError("bio_too_short")
        if not isinstance(links, list) or not isinstance(samples, list):
            raise LicenseError("bad_request")
        clean_links = []
        for link in links[:MAX_LINKS]:
            link = _clean(link, MAX_LINK)
            if not link:
                continue
            if not LINK_RE.match(link):
                raise LicenseError("bad_link")
            clean_links.append(link)
        ids = []
        for sid in samples[:MAX_SAMPLES]:
            sid = _int(sid, "bad_sample")
            row = self._c.execute("SELECT user_id, status FROM sheets WHERE id = ?", (sid,)).fetchone()
            if not row or row["user_id"] != user_id or row["status"] != "public":
                raise LicenseError("bad_sample")
            if sid not in ids:
                ids.append(sid)
        if not clean_links and not ids:
            raise LicenseError("need_proof")  # cần ít nhất 1 link hoặc 1 sheet mẫu để chủ app xem
        now = self.now()
        with self.db._tx() as c:
            row = c.execute("SELECT status FROM creators WHERE user_id = ?", (user_id,)).fetchone()
            if row and row["status"] == "approved":
                raise LicenseError("already_creator", 409)
            if row and row["status"] == "revoked":
                raise LicenseError("creator_revoked", 403)
            args = (name, bio, json.dumps(clean_links, ensure_ascii=False), json.dumps(ids), now)
            if row:
                c.execute("UPDATE creators SET status = 'pending', display_name = ?, bio = ?, links = ?, samples = ?, "
                          "reason = '', updated_at = ?, decided_at = NULL WHERE user_id = ?", (*args, user_id))
            else:
                c.execute("INSERT INTO creators (display_name, bio, links, samples, created_at, updated_at, user_id) "
                          "VALUES (?, ?, ?, ?, ?, ?, ?)", (*args[:4], now, now, user_id))
        return self._creator(self.creator_row(user_id), private=True)

    def set_bank(self, user_id: int, bank_bin, bank_name, account_number, account_name) -> dict:
        """Tài khoản nhận tiền của creator (đang chờ duyệt hoặc đã duyệt)."""
        row = self.creator_row(user_id)
        if not row or row["status"] not in ("pending", "approved"):
            raise LicenseError("not_creator", 403)
        bin_code = re.sub(r"\D", "", bank_bin if isinstance(bank_bin, str) else "")
        number = re.sub(r"[^0-9A-Za-z]", "", account_number if isinstance(account_number, str) else "")[:30]
        holder = _clean(account_name, 100).upper()
        bank = _clean(bank_name, 100)
        if bin_code and len(bin_code) != 6:
            raise LicenseError("bad_bank")
        if not number or len(number) < 4 or not holder or not (bank or bin_code):
            raise LicenseError("bad_bank")
        with self.db._tx() as c:
            c.execute("UPDATE creators SET bank_bin = ?, bank_name = ?, account_number = ?, account_name = ?, "
                      "updated_at = ? WHERE user_id = ?", (bin_code, bank, number, holder, self.now(), user_id))
        return self._creator(self.creator_row(user_id), private=True)

    def decide_creator(self, username: str, status: str, reason: str = "") -> None:
        """Chủ app: approved (duyệt / khôi phục) | rejected (từ chối hồ sơ đang chờ) | revoked (thu hồi)."""
        if status not in ("approved", "rejected", "revoked"):
            raise LicenseError("bad_request")
        user = self.db.find_user(username)
        if not user:
            raise LicenseError("no_such_user", 404)
        with self.db._tx() as c:
            row = c.execute("SELECT status FROM creators WHERE user_id = ?", (user["id"],)).fetchone()
            if not row:
                raise LicenseError("no_such_creator", 404)
            allowed = {"approved": ("pending", "rejected", "revoked"), "rejected": ("pending",),
                       "revoked": ("approved",)}[status]
            if row["status"] not in allowed:
                raise LicenseError("creator_changed", 409)
            c.execute("UPDATE creators SET status = ?, reason = ?, decided_at = ?, updated_at = ? WHERE user_id = ?",
                      (status, _clean(reason, MAX_REASON), self.now(), self.now(), user["id"]))

    def creator_list(self, status: str = "pending") -> list:
        where = "WHERE c.status = ?" if status in CREATOR_STATUSES else ""
        rows = self._c.execute(
            "SELECT c.*, u.username, u.created_at AS joined, "
            "(SELECT COUNT(*) FROM sheets s WHERE s.user_id = c.user_id AND s.status = 'public') AS sheets "
            f"FROM creators c JOIN users u ON u.id = c.user_id {where} ORDER BY c.updated_at DESC LIMIT 200",
            (status,) if where else ()).fetchall()
        out = []
        for r in rows:
            item = {"username": r["username"], "joined": r["joined"], "sheets": r["sheets"],
                    **self._creator(r, private=True)}
            ids = item["samples"]
            if ids:
                marks = ",".join("?" * len(ids))
                item["sample_sheets"] = [dict(s) for s in self._c.execute(
                    f"SELECT id, title, artist, status FROM sheets WHERE id IN ({marks})", ids).fetchall()]
            else:
                item["sample_sheets"] = []
            out.append(item)
        return out

    # ------------------------------------------------------------ gói Convert + Sửa nốt (đã ngừng bán)

    def purchased(self, user_id: int) -> bool:
        """Tài khoản đã mua gói (đã kích hoạt code / nâng cấp trong app, hoặc mua trên web)."""
        return bool(self._c.execute("SELECT 1 FROM licenses WHERE user_id = ? AND status = 'active' "
                                    "AND activated_at IS NOT NULL LIMIT 1", (user_id,)).fetchone())

    def tools_unlocked(self, user_id: int) -> bool:
        """Convert / Studio / kho sheet trên web: mọi tài khoản đã đăng nhập (từ 2026-12-12). Bán sheet và nhận
        thưởng xin sheet vẫn chỉ creator đã xác minh (check_price, buy_sheet, submit_bounty)."""
        return True

    # ------------------------------------------------------------ giá sheet

    def check_price(self, user_id: int, price) -> int:
        """Giá khi đăng / sửa sheet: 0 = miễn phí; > 0 chỉ creator đã duyệt, trong khoảng cho phép."""
        if price in (None, 0):
            return 0
        if not self.is_creator(user_id):
            raise LicenseError("not_creator", 403)
        return check_amount(price, MIN_PRICE, MAX_PRICE, "bad_price")

    def owns(self, user_id: int | None, sheet_row) -> bool:
        """Được tải / nghe đủ sheet: sheet miễn phí, người đăng, hoặc đã mua (đơn còn hiệu lực)."""
        if not sheet_row["price"]:
            return True
        if user_id is None:
            return False
        return sheet_row["user_id"] == user_id or self.bought(user_id, sheet_row["id"])

    def bought(self, user_id: int, sheet_id: int) -> bool:
        """Có đơn còn hiệu lực cho sheet này (không tính người đăng / sheet miễn phí)."""
        marks = ",".join("?" * len(OWNED))
        return bool(self._c.execute(
            f"SELECT 1 FROM market_orders WHERE buyer_id = ? AND sheet_id = ? AND kind IN ('sheet', 'bounty') "
            f"AND status IN ({marks}) LIMIT 1", (user_id, sheet_id, *OWNED)).fetchone())

    def readable_sheet(self, user_id: int, sheet_id):
        """Sheet kèm nốt để nghe đủ / tải. Bài bị ẩn vì báo cáo hoặc creator đã xoá tài khoản: người đã mua vẫn tải
        được; bài chủ app ẩn / gỡ thì không ai tải được."""
        row = self.community.get(sheet_id, include_hidden=True, events=True)
        if row["status"] != "public" and not (self.bought(user_id, row["id"]) and self.community.open_to_buyers(row)):
            raise LicenseError("not_found", 404)
        if not self.owns(user_id, row):
            raise LicenseError("payment_required", 402)
        return row

    def owned_ids(self, user_id: int, ids) -> list:
        if not isinstance(ids, list):
            raise LicenseError("bad_request")
        ids = [i for i in ids[:200] if isinstance(i, int) and not isinstance(i, bool)]
        if not ids:
            return []
        marks = ",".join("?" * len(ids))
        own = ",".join("?" * len(OWNED))
        rows = self._c.execute(
            f"SELECT DISTINCT sheet_id FROM market_orders WHERE buyer_id = ? AND sheet_id IN ({marks}) "
            f"AND status IN ({own})", [user_id, *ids, *OWNED]).fetchall()
        return sorted(r["sheet_id"] for r in rows)

    def has_sales(self, sheet_id: int) -> bool:
        marks = ",".join("?" * len(OWNED))
        return bool(self._c.execute(f"SELECT 1 FROM market_orders WHERE sheet_id = ? AND status IN ({marks}) LIMIT 1",
                                    (sheet_id, *OWNED)).fetchone())

    # ------------------------------------------------------------ đơn

    def _new_code(self, c) -> str:
        for _ in range(8):
            code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(ORDER_CODE_LEN))
            if not c.execute("SELECT 1 FROM market_orders WHERE code = ?", (code,)).fetchone():
                return code
        raise LicenseError("server_error", 500)

    def _check_pending_limit(self, c, buyer_id: int):
        n = c.execute("SELECT COUNT(*) FROM market_orders WHERE buyer_id = ? AND status = 'pending'",
                      (buyer_id,)).fetchone()[0]
        if n >= MAX_PENDING_ORDERS:
            raise LicenseError("too_many_orders", 429)

    def _insert(self, c, **fields) -> int:
        now = self.now()
        fields.update(code=self._new_code(c), created_at=now, updated_at=now)
        cols = ", ".join(fields)
        return c.execute(f"INSERT INTO market_orders ({cols}) VALUES ({', '.join('?' * len(fields))})",
                         tuple(fields.values())).lastrowid

    def buy_sheet(self, buyer_id: int, sheet_id) -> dict:
        with self.db._tx() as c:   # đọc sheet trong giao dịch: đổi giá / xoá sheet cùng lúc không chen vào giữa được
            sheet = self.community.get(sheet_id, include_hidden=True)
            bought = self.bought(buyer_id, sheet["id"])
            claimed = None if bought else c.execute(
                "SELECT o.id FROM market_orders o WHERE o.buyer_id = ? AND o.sheet_id = ? AND o.kind = 'sheet' "
                f"AND o.status = 'pending' AND (o.claimed_at IS NOT NULL OR {_PART_PAID}) ORDER BY o.id DESC LIMIT 1",
                (buyer_id, sheet["id"], 0)).fetchone()
            if not claimed:
                self._check_for_sale(buyer_id, sheet, bought)
            row = claimed or c.execute(
                "SELECT id, amount FROM market_orders WHERE buyer_id = ? AND sheet_id = ? AND kind = 'sheet' "
                "AND status = 'pending' ORDER BY id DESC LIMIT 1", (buyer_id, sheet["id"])).fetchone()
            if claimed or (row and row["amount"] == sheet["price"]):
                # dùng lại đơn đang chờ (nội dung CK không đổi); đã báo CK / trả một phần → giữ cả số tiền cũ dù giá đã đổi
                order_id = row["id"]
            else:
                if row:  # creator đã đổi giá → huỷ đơn cũ, tạo đơn theo giá mới
                    c.execute("UPDATE market_orders SET status = 'cancelled', updated_at = ? WHERE id = ?",
                              (self.now(), row["id"]))
                self._check_pending_limit(c, buyer_id)
                order_id = self._insert(c, kind="sheet", buyer_id=buyer_id, creator_id=sheet["user_id"],
                                        sheet_id=sheet["id"], amount=sheet["price"], title=sheet["title"])
        return self.order_for(buyer_id, order_id)

    def _check_for_sale(self, buyer_id: int, sheet, bought: bool) -> None:
        if sheet["status"] != "public":
            raise LicenseError("not_found", 404)
        if not sheet["price"]:
            raise LicenseError("not_for_sale")
        if sheet["user_id"] == buyer_id:
            raise LicenseError("own_sheet")
        if not self.is_creator(sheet["user_id"]) or not sheet["preview_ok"]:
            raise LicenseError("seller_unavailable", 409)   # creator bị thu hồi / sheet chưa cho nghe thử
        if bought:
            raise LicenseError("already_bought", 409)

    def buy_package(self, buyer_id: int) -> dict:
        """Ngừng bán gói Convert + Sửa nốt (2026-12-11) — app và công cụ web miễn phí. Đơn gói cũ đã trả tiền
        vẫn được record_payment xử lý như trước."""
        raise LicenseError("package_discontinued", 410)

    def add_bounty(self, buyer_id: int, request_id, amount) -> dict:
        """Gắn thưởng vào lời xin sheet của chính mình (chưa có sheet, chưa có thưởng). Đơn thưởng đã báo chuyển khoản
        hoặc đã nhận một phần tiền: trả lại đúng đơn đó, giữ số tiền cũ (như buy_sheet)."""
        amount = check_amount(amount, MIN_BOUNTY, MAX_BOUNTY, "bad_bounty")
        with self.db._tx() as c:
            req = self.community._get_request(request_id)
            if req["user_id"] != buyer_id:
                raise LicenseError("not_found", 404)
            rows = c.execute(f"SELECT o.id, o.status, (o.claimed_at IS NOT NULL OR {_PART_PAID}) AS locked "
                             "FROM market_orders o WHERE o.request_id = ? AND o.kind = 'bounty' "
                             "AND o.status IN ('pending', 'held', 'disputed', 'released', 'paid_out') ORDER BY o.id DESC",
                             (0, req["id"])).fetchall()
            locked = [r["id"] for r in rows if r["status"] == "pending" and r["locked"]]
            if any(r["status"] != "pending" for r in rows):
                raise LicenseError("bounty_exists", 409)
            if locked:
                order_id = locked[0]
            else:
                if req["sheet_id"]:
                    raise LicenseError("request_filled", 409)
                for r in rows:  # đổi số tiền khi chưa trả → huỷ đơn cũ
                    c.execute("UPDATE market_orders SET status = 'cancelled', updated_at = ? WHERE id = ?",
                              (self.now(), r["id"]))
                self._check_pending_limit(c, buyer_id)
                order_id = self._insert(c, kind="bounty", buyer_id=buyer_id, request_id=req["id"], amount=amount,
                                        title=req["title"])
        return self.order_for(buyer_id, order_id)

    def active_bounty(self, request_id: int):
        return self._c.execute("SELECT * FROM market_orders WHERE request_id = ? AND kind = 'bounty' AND status IN "
                               "('held', 'disputed', 'released', 'paid_out') ORDER BY id DESC LIMIT 1",
                               (request_id,)).fetchone()

    def submit_bounty(self, creator_id: int, request_id, sheet_id) -> dict:
        """Creator nộp sheet của mình cho lời xin sheet có thưởng → người xin có HOLD_DAYS ngày nhận / khiếu nại."""
        if not self.is_creator(creator_id):
            raise LicenseError("not_creator", 403)
        req = self.community._get_request(request_id)
        sheet = self.community.get(sheet_id)
        if sheet["user_id"] != creator_id:
            raise LicenseError("not_your_sheet", 403)
        if req["user_id"] == creator_id:
            raise LicenseError("own_request")
        now = self.now()
        with self.db._tx() as c:
            order = c.execute("SELECT * FROM market_orders WHERE request_id = ? AND kind = 'bounty' AND status = 'held' "
                              "ORDER BY id DESC LIMIT 1", (req["id"],)).fetchone()
            if not order:
                raise LicenseError("no_bounty", 404)
            if order["creator_id"] is not None:
                raise LicenseError("bounty_taken", 409)
            c.execute("UPDATE market_orders SET creator_id = ?, sheet_id = ?, submitted_at = ?, release_at = ?, "
                      "dispute = '', updated_at = ? WHERE id = ?",
                      (creator_id, sheet["id"], now, now + HOLD_SECONDS, now, order["id"]))
            c.execute("UPDATE sheet_requests SET sheet_id = ?, filled_by = ?, filled_at = ? WHERE id = ?",
                      (sheet["id"], creator_id, now, req["id"]))
        return self.community._request(self.community._get_request(req["id"]))

    def _own_order(self, c, user_id: int, order_id):
        order_id = _int(order_id, "not_found")
        row = c.execute("SELECT * FROM market_orders WHERE id = ?", (order_id,)).fetchone()
        if not row or row["buyer_id"] != user_id:
            raise LicenseError("not_found", 404)
        return row

    def claim(self, user_id: int, order_id) -> dict:
        """Người mua bấm «Tôi đã chuyển khoản» → chủ app thấy đơn cần đối chiếu. Bấm lại giữ giờ báo lần đầu
        (không kéo dài hạn huỷ đơn / hạn xoá sheet)."""
        with self.db._tx() as c:
            row = self._own_order(c, user_id, order_id)
            if row["status"] != "pending":
                raise LicenseError("order_changed", 409)
            c.execute("UPDATE market_orders SET claimed_at = COALESCE(claimed_at, ?), updated_at = ? WHERE id = ?",
                      (self.now(), self.now(), row["id"]))
        return self.order_for(user_id, row["id"])

    def confirm(self, user_id: int, order_id) -> dict:
        """Người mua xác nhận sheet ổn → tiền chuyển sang «chờ trả creator»."""
        with self.db._tx() as c:
            row = self._own_order(c, user_id, order_id)
            if row["status"] != "held" or row["creator_id"] is None or row["kind"] == "package":
                raise LicenseError("order_changed", 409)
            c.execute("UPDATE market_orders SET status = 'released', released_at = ?, updated_at = ? WHERE id = ?",
                      (self.now(), self.now(), row["id"]))
        return self.order_for(user_id, row["id"])

    def dispute(self, user_id: int, order_id, reason, refund_info) -> dict:
        """Khiếu nại trong hạn (sheet sai / không như mô tả; thưởng: sheet nộp không đúng bài) → chủ app xử lý."""
        reason = _clean(reason, MAX_REASON, multiline=True)
        if len(reason) < 5:
            raise LicenseError("need_reason")
        with self.db._tx() as c:
            row = self._own_order(c, user_id, order_id)
            if row["status"] != "held" or row["creator_id"] is None or row["kind"] == "package":
                raise LicenseError("order_changed", 409)
            c.execute("UPDATE market_orders SET status = 'disputed', dispute = ?, refund_info = ?, updated_at = ? "
                      "WHERE id = ?", (reason, _clean(refund_info, MAX_REFUND_INFO), self.now(), row["id"]))
        return self.order_for(user_id, row["id"])

    def cancel(self, user_id: int, order_id, refund_info=None) -> dict:
        """Huỷ đơn chưa trả (pending → cancelled), hoặc rút thưởng chưa ai nộp sheet (held → refund, chờ hoàn).
        Đã báo chuyển khoản → order_claimed; bấm nhầm thì CLAIM_WAIT_SECONDS sau lúc báo huỷ được. Huỷ rồi mà tiền
        mới về thì record_payment vẫn nhận."""
        with self.db._tx() as c:
            row = self._own_order(c, user_id, order_id)
            if row["status"] == "pending":
                if row["claimed_at"] is not None and self.now() < row["claimed_at"] + CLAIM_WAIT_SECONDS:
                    raise LicenseError("order_claimed", 409)
                c.execute("UPDATE market_orders SET status = 'cancelled', updated_at = ? WHERE id = ?",
                          (self.now(), row["id"]))
            elif row["status"] == "held" and row["kind"] == "bounty" and row["creator_id"] is None:
                info = _clean(refund_info, MAX_REFUND_INFO)
                if len(info) < 8:
                    raise LicenseError("need_refund_info")
                c.execute("UPDATE market_orders SET status = 'refund', refund_info = ?, updated_at = ? WHERE id = ?",
                          (info, self.now(), row["id"]))
            else:
                raise LicenseError("order_changed", 409)
        return self.order_for(user_id, row["id"])

    # ------------------------------------------------------------ hiển thị đơn

    def payment_block(self, order) -> dict | None:
        """Thông tin chuyển khoản của đơn đang chờ: tài khoản của web + số tiền + nội dung (mã đơn) + chuỗi VietQR."""
        if order["status"] != "pending":
            return None
        cfg = payments.load_config(self.payment_path) if self.payment_path else None
        if not cfg or not str(cfg.get("account_number") or "").strip():
            return None
        info = {k: str(cfg.get(k) or "").strip()[:100] for k in ("bank", "account_number", "account_name")}
        info["amount"] = order["amount"]
        info["content"] = ORDER_PREFIX + order["code"]
        bin_code = payments.bank_bin(cfg)
        info["qr"] = payments.vietqr_payload(bin_code, info["account_number"], order["amount"], info["content"]) \
            if bin_code else ""
        info["auto"] = bool(payments.sepay_key(cfg))
        return info

    def _order(self, row, viewer_id: int | None = None) -> dict:
        names = {}
        for col in ("buyer_id", "creator_id"):
            if row[col] is not None:
                u = self._c.execute("SELECT username FROM users WHERE id = ?", (row[col],)).fetchone()
                names[col] = u["username"] if u else None
        out = {"id": row["id"], "kind": row["kind"], "amount": row["amount"], "title": row["title"],
               "status": row["status"], "sheet_id": row["sheet_id"], "request_id": row["request_id"],
               "buyer": names.get("buyer_id"), "creator": names.get("creator_id"),
               "created_at": row["created_at"], "paid_at": row["paid_at"], "claimed_at": row["claimed_at"],
               "submitted_at": row["submitted_at"], "release_at": row["release_at"],
               "released_at": row["released_at"], "dispute": row["dispute"], "note": row["note"]}
        if viewer_id is not None and viewer_id == row["buyer_id"]:
            out["payment"] = self.payment_block(row)
            out["refund_info"] = row["refund_info"]
            out.update(self._received(row))
            claimed = row["status"] == "pending" and row["claimed_at"] is not None
            out["cancel_after"] = row["claimed_at"] + CLAIM_WAIT_SECONDS if claimed else None
            out["claim_rejected_at"] = self._rejected_at(row["id"]) if row["status"] == "cancelled" else None
            out["can_download"] = self._can_download(row)
        return out

    def _rejected_at(self, order_id: int) -> int | None:
        row = self._c.execute("SELECT rejected_at FROM market_claim_rejections WHERE order_id = ?", (order_id,)).fetchone()
        return row["rejected_at"] if row else None

    def _can_download(self, order) -> bool:
        """Người mua tải được ngay qua /api/market/file (kể cả khi sheet không còn trong danh sách công khai)."""
        if order["status"] not in OWNED or order["sheet_id"] is None:
            return False
        row = self._c.execute("SELECT id, status, reviewed FROM sheets WHERE id = ?", (order["sheet_id"],)).fetchone()
        return bool(row and self.community.open_to_buyers(row))

    def _part_sum(self, order_id: int) -> int:
        return self._c.execute("SELECT COALESCE(SUM(amount), 0) FROM market_payments WHERE order_id = ? "
                               "AND result = 'underpaid' AND resolved_at IS NULL", (order_id,)).fetchone()[0]

    def _received(self, order) -> dict:
        """Tiền đã về nhưng chưa đủ (đơn chờ / đã huỷ; khoản chủ app đã xử lý thì thôi tính). Đơn khác → None."""
        if order["status"] not in ("pending", "cancelled"):
            return {"amount_received": None, "amount_missing": None}
        got = self._part_sum(order["id"])
        return {"amount_received": got,
                "amount_missing": max(order["amount"] - got, 0) if order["status"] == "pending" else None}

    def order_for(self, user_id: int, order_id) -> dict:
        self.tick()
        row = self._c.execute("SELECT * FROM market_orders WHERE id = ?", (_int(order_id, "not_found"),)).fetchone()
        if not row or user_id not in (row["buyer_id"], row["creator_id"]):
            raise LicenseError("not_found", 404)
        return self._order(row, user_id)

    def purchases(self, user_id: int) -> list:
        self.tick()
        # Đơn đã huỷ chỉ hiện khi người mua cần biết: bị từ chối lời báo CK, hoặc web còn giữ một phần tiền
        rows = self._c.execute("SELECT o.* FROM market_orders o WHERE o.buyer_id = ? AND (o.status != 'cancelled' "
                               f"OR o.id IN (SELECT order_id FROM market_claim_rejections) OR {_PART_PAID}) ORDER BY o.id DESC LIMIT 200",
                               (user_id, 0)).fetchall()
        return [self._order(r, user_id) for r in rows]

    def sales(self, user_id: int) -> dict:
        """Đơn creator được nhận tiền + tổng theo trạng thái."""
        self.tick()
        rows = self._c.execute("SELECT * FROM market_orders WHERE creator_id = ? AND status NOT IN "
                               "('pending', 'cancelled') ORDER BY id DESC LIMIT 300", (user_id,)).fetchall()
        totals = {k: 0 for k in ("held", "disputed", "released", "paid_out", "refunded")}
        for r in self._c.execute("SELECT status, COALESCE(SUM(amount), 0) AS n FROM market_orders "
                                 "WHERE creator_id = ? GROUP BY status", (user_id,)):
            key = "refunded" if r["status"] in ("refund", "refunded") else r["status"]
            if key in totals:
                totals[key] += r["n"]
        return {"items": [self._order(r) for r in rows], "totals": totals}

    def bounty_for_request(self, request_id: int, viewer_id: int | None) -> dict | None:
        """Thưởng của 1 lời xin sheet (kèm số đơn nếu người xem là người xin — để nhận / khiếu nại)."""
        row = self.active_bounty(request_id)
        if not row:
            return None
        state = ("open" if row["status"] == "held" and row["creator_id"] is None else
                 "submitted" if row["status"] == "held" else row["status"])
        out = {"amount": row["amount"], "state": state, "release_at": row["release_at"]}
        if viewer_id is not None and viewer_id == row["buyer_id"]:
            out["order_id"] = row["id"]
        return out

    # ------------------------------------------------------------ tiền về

    def _mark_paid(self, c, order, now: int, note: str, total: int) -> str:
        """Đơn đã nhận đủ tiền (trong giao dịch `c`): sheet → held (+ hạn khiếu nại), thưởng → held (chờ nộp sheet),
        gói → mở khoá ngay (done). Trả "paid", "already" (tài khoản đã có gói từ trước → cần hoàn tiền) hoặc 1 mã GONE
        (không giao được nữa / mua trùng → chờ hoàn tiền, chủ app thấy trong đơn cần xử lý). total = tiền đã nhận."""
        if order["kind"] == "package":
            if c.execute("SELECT 1 FROM licenses WHERE user_id = ? AND status = 'active' AND activated_at IS NOT NULL",
                         (order["buyer_id"],)).fetchone():
                c.execute("UPDATE market_orders SET status = 'refund', paid_at = ?, note = ?, updated_at = ? "
                          "WHERE id = ?", (now, "đã có gói từ trước — hoàn tiền", now, order["id"]))
                return "already"
            LicenseDB.grant_web_license(c, order["buyer_id"], f"mua trên web ({note})", now)
            c.execute("UPDATE market_orders SET status = 'done', paid_at = ?, updated_at = ? WHERE id = ?",
                      (now, now, order["id"]))
            return "paid"
        gone = self._undeliverable(c, order)
        if gone:
            why = {"sheet_gone": "sheet không còn", "request_gone": "lời xin sheet không còn",
                   "duplicate_order": "đã trả bằng đơn khác"}[gone]
            c.execute("UPDATE market_orders SET status = 'refund', paid_at = ?, note = ?, updated_at = ? WHERE id = ?",
                      (now, f"{why} — hoàn {total}đ, người mua liên hệ chủ app", now, order["id"]))
            return gone
        release = now + HOLD_SECONDS if order["kind"] == "sheet" else None
        c.execute("UPDATE market_orders SET status = 'held', paid_at = ?, release_at = ?, updated_at = ?, "
                  "note = CASE WHEN id IN (SELECT order_id FROM market_claim_rejections) THEN '' ELSE note END WHERE id = ?",
                  (now, release, now, order["id"]))
        return "paid"

    def _undeliverable(self, c, order) -> str:
        """Mã GONE nếu nhận tiền xong cũng không giao được, hoặc người mua đã có bằng đơn khác (vd đơn cũ bị huỷ, đặt lại
        đơn mới rồi cả 2 khoản cùng về — không trả creator 2 lần). Giao được → ""."""
        if order["kind"] == "sheet":
            if not self._deliverable(c, order):
                return "sheet_gone"
            return "duplicate_order" if self.bought(order["buyer_id"], order["sheet_id"]) else ""
        if order["request_id"] is None:
            return "request_gone"
        return "duplicate_order" if self.active_bounty(order["request_id"]) else ""

    def _deliverable(self, c, order) -> bool:
        """Trả tiền xong người mua có tải được không: sheet còn, không bị chủ app ẩn / gỡ, creator còn tài khoản."""
        row = c.execute("SELECT s.id, s.status, s.reviewed, u.pw_hash FROM sheets s JOIN users u ON u.id = s.user_id "
                        "WHERE s.id = ?", (order["sheet_id"],)).fetchone()
        return bool(row and row["pw_hash"] != DELETED_PW and self.community.open_to_buyers(row))

    def record_payment(self, provider: str, tx_id: str, amount: int, content: str, reference: str = "") -> dict | None:
        """Webhook báo tiền vào: nội dung có mã SKM… → xử lý ở đây và trả kết quả; không có mã → None (để
        license_server chuyển sang luồng nâng cấp trong app). Cổng gửi lại cùng tx_id → "duplicate"."""
        codes = find_codes(content)
        if not codes:
            return None
        now = self.now()
        with self.db._tx() as c:
            dup = c.execute("SELECT id FROM market_payments WHERE provider = ? AND tx_id = ?",
                            (provider, tx_id)).fetchone()
            if dup:
                return {"result": "duplicate", "order": None}
            order = None
            for code in codes:
                order = c.execute("SELECT * FROM market_orders WHERE code = ?", (code,)).fetchone()
                if order:
                    break
            if order is None:
                return None  # có chữ SKM nhưng không phải đơn nào → để luồng cũ ghi "unmatched"
            excess = 0
            if order["status"] not in ("pending", "cancelled"):
                result = "already"
            else:
                total = self._part_sum(order["id"]) + int(amount)   # cộng các lần chuyển trước của đơn này
                if total < order["amount"]:
                    result = "underpaid"
                else:
                    result = self._mark_paid(c, order, now, f"{provider} #{tx_id}", total)
                    c.execute("UPDATE market_payments SET result = ? WHERE order_id = ? AND result = 'underpaid' "
                              "AND resolved_at IS NULL", (result, order["id"]))
                    if result == "paid":
                        excess = total - order["amount"]
            insert = ("INSERT INTO market_payments (provider, tx_id, amount, content, reference, order_id, result, "
                      "received_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)")
            rest = ((content or "")[:300], (reference or "")[:64], order["id"])
            c.execute(insert, (provider, tx_id, int(amount), *rest, result, now))
            if excess:  # chuyển dư → dòng riêng để chủ app thấy số cần hoàn
                c.execute(insert, ("excess", f"{provider}:{tx_id}", excess, *rest, "overpaid", now))
            return {"result": result, "order": order["code"]}

    # ------------------------------------------------------------ chủ app

    def admin_orders(self, status: str = "") -> list:
        self.tick()
        if status == "attention":   # chờ CK đã báo chuyển, khiếu nại, chờ hoàn tiền, có khoản tiền chưa xử lý
            where = ("WHERE (o.status = 'pending' AND o.claimed_at IS NOT NULL) OR o.status IN ('disputed', 'refund') "
                     "OR o.id IN (SELECT order_id FROM market_payments WHERE result != 'paid' AND resolved_at IS NULL)")
        elif status:
            where = "WHERE o.status = ?"
        else:
            where = ""
        rows = self._c.execute(f"SELECT o.* FROM market_orders o {where} ORDER BY o.updated_at DESC LIMIT 300",
                               (status,) if where == "WHERE o.status = ?" else ()).fetchall()
        out = []
        for r in rows:
            item = self._order(r)
            item["code"] = ORDER_PREFIX + r["code"]
            item["refund_info"] = r["refund_info"]
            item["claim_rejected_at"] = self._rejected_at(r["id"])
            item["unresolved_amount"] = self._c.execute(  # tiền của đơn chủ app còn phải xử lý (thiếu / dư / trả trùng)
                "SELECT COALESCE(SUM(amount), 0) FROM market_payments WHERE order_id = ? AND result != 'paid' "
                "AND resolved_at IS NULL", (r["id"],)).fetchone()[0]
            out.append(item)
        return out

    def admin_mark_paid(self, order_id: int, note: str = "") -> str:
        """Chủ app đối chiếu sao kê, xác nhận đơn đã nhận đủ tiền (khi chưa bật SePay / khách ghi sai nội dung).
        Khoản thiếu đã tự khớp trước đó vẫn để «chưa xử lý»: máy chủ không biết nó nằm trong số đủ này hay là tiền thừa."""
        now = self.now()
        with self.db._tx() as c:
            order = c.execute("SELECT * FROM market_orders WHERE id = ?", (order_id,)).fetchone()
            if not order:
                raise LicenseError("not_found", 404)
            if order["status"] not in ("pending", "cancelled"):
                raise LicenseError("order_changed", 409)
            result = self._mark_paid(c, order, now, "chủ app xác nhận", order["amount"])
            c.execute("INSERT INTO market_payments (provider, tx_id, amount, content, order_id, result, received_at, "
                      "note) VALUES ('admin', ?, ?, '', ?, ?, ?, ?)",
                      (f"order-{order_id}-{now}-{secrets.token_hex(3)}", order["amount"], order_id, result, now,
                       _clean(note, 200)))
            if note:
                c.execute("UPDATE market_orders SET note = ? WHERE id = ?", (_clean(note, 200), order_id))
            return result

    def admin_resolve(self, order_id: int, action: str, note: str = "") -> None:
        """Khiếu nại: release (trả creator) | refund (hoàn người mua) | reopen (thưởng: mở lại cho người khác nộp).
        Đơn chờ hoàn (refund): refunded = đã hoàn tiền xong.
        Đơn chờ, đã báo chuyển khoản: reject_claim = không thấy tiền → huỷ đơn (hết chờ cho cả người mua lẫn creator; người
        mua thấy claim_rejected_at + note). Đã nhận một phần tiền → order_part_paid: hoàn / xử lý khoản đó trước."""
        now = self.now()
        note = _clean(note, 200)
        with self.db._tx() as c:
            order = c.execute("SELECT * FROM market_orders WHERE id = ?", (order_id,)).fetchone()
            if not order:
                raise LicenseError("not_found", 404)
            st = order["status"]
            if action == "release" and st == "disputed":
                c.execute("UPDATE market_orders SET status = 'released', released_at = ?, note = ?, updated_at = ? "
                          "WHERE id = ?", (now, note, now, order_id))
            elif action == "refund" and st in ("disputed", "held"):
                c.execute("UPDATE market_orders SET status = 'refund', note = ?, updated_at = ? WHERE id = ?",
                          (note, now, order_id))
                self._unfill(c, order)
            elif action == "reopen" and st == "disputed" and order["kind"] == "bounty":
                c.execute("UPDATE market_orders SET status = 'held', creator_id = NULL, sheet_id = NULL, "
                          "submitted_at = NULL, release_at = NULL, note = ?, updated_at = ? WHERE id = ?",
                          (note, now, order_id))
                self._unfill(c, order)
            elif action == "refunded" and st == "refund":
                c.execute("UPDATE market_orders SET status = 'refunded', note = ?, updated_at = ? WHERE id = ?",
                          (note or order["note"], now, order_id))
                marks = ",".join("?" * len(GONE))   # các khoản của đơn này nằm trong số vừa hoàn
                c.execute("UPDATE market_payments SET resolved_at = ?, note = ? WHERE order_id = ? "
                          f"AND resolved_at IS NULL AND result IN ({marks})", (now, note, order_id, *GONE))
            elif action == "reject_claim" and st == "pending" and order["claimed_at"] is not None:
                if self._part_sum(order_id):
                    raise LicenseError("order_part_paid", 409)
                c.execute("UPDATE market_orders SET status = 'cancelled', note = ?, updated_at = ? WHERE id = ?",
                          (note or "chủ app chưa thấy tiền về", now, order_id))
                c.execute("INSERT INTO market_claim_rejections (order_id, rejected_at) VALUES (?, ?)", (order_id, now))
            else:
                raise LicenseError("order_changed", 409)
            clear_settled(c)

    @staticmethod
    def _unfill(c, order):
        """Thưởng bị huỷ / mở lại → bỏ gắn sheet đã nộp khỏi lời xin."""
        if order["kind"] == "bounty" and order["request_id"] and order["sheet_id"]:
            c.execute("UPDATE sheet_requests SET sheet_id = NULL, filled_by = NULL, filled_at = NULL "
                      "WHERE id = ? AND sheet_id = ?", (order["request_id"], order["sheet_id"]))

    def payouts_due(self) -> list:
        """Tiền đã xác nhận, chưa trả — gộp theo creator, kèm tài khoản nhận + chuỗi VietQR để chủ app chuyển."""
        self.tick()
        rows = self._c.execute(
            "SELECT o.creator_id, u.username, COUNT(*) AS n, SUM(o.amount) AS total, GROUP_CONCAT(o.id) AS ids, "
            "c.bank_bin, c.bank_name, c.account_number, c.account_name FROM market_orders o "
            "JOIN users u ON u.id = o.creator_id LEFT JOIN creators c ON c.user_id = o.creator_id "
            "WHERE o.status = 'released' GROUP BY o.creator_id ORDER BY total DESC").fetchall()
        out = []
        for r in rows:
            content = f"SKY Sheets {r['username']}"
            qr = payments.vietqr_payload(r["bank_bin"], r["account_number"], r["total"], content) \
                if r["bank_bin"] and r["account_number"] else ""
            out.append({"username": r["username"], "count": r["n"], "total": r["total"],
                        "ids": sorted(int(i) for i in (r["ids"] or "").split(",") if i),
                        "bank": {"bank_bin": r["bank_bin"] or "", "bank_name": r["bank_name"] or "",
                                 "account_number": r["account_number"] or "", "account_name": r["account_name"] or ""},
                        "content": content, "qr": qr})
        return out

    def admin_payout(self, username: str, ids, note: str = "") -> dict:
        """Chủ app đã chuyển tiền cho creator → các đơn released đó thành paid_out (1 lần trả)."""
        user = self.db.find_user(username)
        if not user:
            raise LicenseError("no_such_user", 404)
        if not isinstance(ids, list) or not ids:
            raise LicenseError("bad_request")
        ids = sorted({_int(i) for i in ids[:500]})
        now = self.now()
        with self.db._tx() as c:
            marks = ",".join("?" * len(ids))
            rows = c.execute(f"SELECT id, amount FROM market_orders WHERE id IN ({marks}) AND creator_id = ? "
                             f"AND status = 'released'", (*ids, user["id"])).fetchall()
            if len(rows) != len(ids):
                raise LicenseError("order_changed", 409)
            total = sum(r["amount"] for r in rows)
            pid = c.execute("INSERT INTO market_payouts (creator_id, amount, note, created_at) VALUES (?, ?, ?, ?)",
                            (user["id"], total, _clean(note, 200), now)).lastrowid
            c.execute(f"UPDATE market_orders SET status = 'paid_out', payout_id = ?, updated_at = ? "
                      f"WHERE id IN ({marks})", (pid, now, *ids))
        return {"id": pid, "total": total}

    def admin_payments(self) -> list:
        """Giao dịch chợ chưa khớp (thiếu / dư tiền, trả trùng, không giao được) chưa xử lý."""
        rows = self._c.execute("SELECT p.*, o.code FROM market_payments p LEFT JOIN market_orders o ON o.id = p.order_id "
                               "WHERE p.result != 'paid' AND p.resolved_at IS NULL ORDER BY p.id DESC LIMIT 200").fetchall()
        return [{"id": r["id"], "provider": r["provider"], "amount": r["amount"], "content": r["content"],
                 "result": r["result"], "order_id": r["order_id"], "code": ORDER_PREFIX + r["code"] if r["code"] else "",
                 "received_at": r["received_at"]} for r in rows]

    def admin_payment_resolve(self, payment_id: int, note: str = "") -> None:
        with self.db._tx() as c:
            if not c.execute("UPDATE market_payments SET resolved_at = ?, note = ? WHERE id = ? AND resolved_at IS NULL",
                             (self.now(), _clean(note, 200), payment_id)).rowcount:
                raise LicenseError("no_such_payment", 404)

    def overview(self) -> dict:
        self.tick()
        c = self._c
        one = lambda sql, *a: c.execute(sql, a).fetchone()[0]  # noqa: E731
        return {
            "creators_pending": one("SELECT COUNT(*) FROM creators WHERE status = 'pending'"),
            "creators": one("SELECT COUNT(*) FROM creators WHERE status = 'approved'"),
            "claimed": one("SELECT COUNT(*) FROM market_orders WHERE status = 'pending' AND claimed_at IS NOT NULL"),
            "disputed": one("SELECT COUNT(*) FROM market_orders WHERE status = 'disputed'"),
            "refund": one("SELECT COUNT(*) FROM market_orders WHERE status = 'refund'"),
            "held": one("SELECT COALESCE(SUM(amount), 0) FROM market_orders WHERE status IN ('held', 'disputed')"),
            "due": one("SELECT COALESCE(SUM(amount), 0) FROM market_orders WHERE status = 'released'"),
            "paid_out": one("SELECT COALESCE(SUM(amount), 0) FROM market_orders WHERE status = 'paid_out'"),
            "payments": one("SELECT COUNT(*) FROM market_payments WHERE result != 'paid' AND resolved_at IS NULL"),
        }


class Vault:
    """Kho sheet riêng (bản nháp convert / sửa nốt, sheet chưa muốn đăng) — mọi tài khoản đã đăng nhập dùng được
    (từ 2026-12-12, trước đó chỉ creator). Chỉ chủ kho đọc / ghi được."""

    def __init__(self, store: MarketStore):
        self.s = store

    @property
    def _c(self):
        return self.s.db._conn

    def _check(self, user_id: int, write: bool):
        """Mọi tài khoản đã đăng nhập (MarketApi đã kiểm token) — giữ chỗ nếu sau này cần khoá lại."""
        if not self.s.tools_unlocked(user_id):
            raise LicenseError("tools_locked", 403)

    @staticmethod
    def clean_events(events) -> list:
        """Event người dùng gửi → dạng chuẩn của app; sai phím / số → bỏ nốt đó; ngoài giới hạn → lỗi."""
        import community
        if not isinstance(events, list):
            raise LicenseError("bad_sheet")
        if len(events) > community.MAX_NOTES:
            raise LicenseError("too_many_notes", 413)
        out = []
        for e in events:
            if not isinstance(e, dict) or e.get("key") not in community.KEY_INDEX:
                continue
            t, d = e.get("time"), e.get("duration", community.DEFAULT_HOLD)
            if not community._num(t) or not 0 <= t <= community.MAX_DURATION:
                continue
            d = min(max(float(d), 0.02), 2.0) if community._num(d) else community.DEFAULT_HOLD
            ev = {"time": round(float(t), 4), "duration": round(d, 4), "key": e["key"]}
            if e.get("flag") in ("snapped", "folded") and isinstance(e.get("orig"), str) and NOTE_NAME_RE.match(e["orig"]):
                ev["flag"], ev["orig"] = e["flag"], e["orig"]
            out.append(ev)
        if not out:
            raise LicenseError("too_few_notes")
        out.sort(key=lambda ev: (ev["time"], community.KEY_INDEX[ev["key"]]))
        return out

    @staticmethod
    def _meta(row) -> dict:
        return {"id": row["id"], "title": row["title"], "artist": row["artist"], "source": row["source"],
                "notes": row["notes"], "duration": row["duration"], "flagged": row["flagged"],
                "created_at": row["created_at"], "updated_at": row["updated_at"]}

    def _own(self, user_id: int, vault_id):
        vault_id = _int(vault_id, "not_found")
        row = self._c.execute("SELECT * FROM creator_vault WHERE id = ? AND user_id = ?", (vault_id, user_id)).fetchone()
        if not row:
            raise LicenseError("not_found", 404)
        return row

    def list(self, user_id: int, q="") -> dict:
        import community
        self._check(user_id, False)
        where, args = ["user_id = ?"], [user_id]
        for word in community._like_words(q if isinstance(q, str) else "")[:8]:
            where.append("(title || ' ' || artist) LIKE ? ESCAPE '\\'")
            args.append(word.replace(" ", "%"))
        rows = self._c.execute(f"SELECT * FROM creator_vault WHERE {' AND '.join(where)} ORDER BY updated_at DESC, id DESC",
                               args).fetchall()
        total = self._c.execute("SELECT COUNT(*) FROM creator_vault WHERE user_id = ?", (user_id,)).fetchone()[0]
        return {"items": [self._meta(r) for r in rows], "total": total, "limit": VAULT_LIMIT}

    def get(self, user_id: int, vault_id) -> dict:
        self._check(user_id, False)
        row = self._own(user_id, vault_id)
        return {**self._meta(row), "events": json.loads(row["events"])}

    def save(self, user_id: int, vault_id, title, artist, source, events) -> dict:
        """vault_id = None → thêm bài mới; có số → ghi đè bài đó (của chính mình)."""
        import community
        self._check(user_id, True)
        title = _clean(title, community.MAX_TITLE)
        if not title:
            raise LicenseError("bad_title")
        artist = _clean(artist, community.MAX_ARTIST)
        source = source if source in VAULT_SOURCES else "studio"
        evs = self.clean_events(events)
        duration = round(max(e["time"] + e["duration"] for e in evs), 3)
        flagged = sum(1 for e in evs if e.get("flag") == "snapped")
        data = json.dumps(evs, separators=(",", ":"), ensure_ascii=False)
        now = self.s.now()
        with self.s.db._tx() as c:
            if vault_id:
                row = self._own(user_id, vault_id)
                c.execute("UPDATE creator_vault SET title = ?, artist = ?, notes = ?, duration = ?, flagged = ?, events = ?, "
                          "updated_at = ? WHERE id = ?", (title, artist, len(evs), duration, flagged, data, now, row["id"]))
                new_id = row["id"]
            else:
                if c.execute("SELECT COUNT(*) FROM creator_vault WHERE user_id = ?", (user_id,)).fetchone()[0] >= VAULT_LIMIT:
                    raise LicenseError("vault_full", 409)
                new_id = c.execute("INSERT INTO creator_vault (user_id, title, artist, source, notes, duration, flagged, "
                                   "events, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                                   (user_id, title, artist, source, len(evs), duration, flagged, data, now, now)).lastrowid
        return self._meta(self._own(user_id, new_id))

    def delete(self, user_id: int, vault_id) -> None:
        self._check(user_id, False)
        row = self._own(user_id, vault_id)
        with self.s.db._tx() as c:
            c.execute("DELETE FROM creator_vault WHERE id = ?", (row["id"],))


def preview_events(events: list) -> list:
    """Sheet bán, người chưa mua: chỉ PREVIEW_SECONDS giây đầu (tính từ nốt đầu tiên)."""
    if not events:
        return []
    end = events[0][0] + PREVIEW_SECONDS
    return [e for e in events if e[0] < end]


# ------------------------------------------------------------------ API

class MarketApi:
    """Các route POST /api/market/... (license_server chuyển vào đây)."""

    def __init__(self, db: LicenseDB, community_api, payment_path=None):
        self.db = db
        self.community = community_api.store
        self.store = MarketStore(db, self.community, payment_path)
        self.vault = Vault(self.store)

    def me(self, user) -> dict:
        s = self.store
        row = s.creator_row(user["id"])
        cfg = payments.load_config(s.payment_path) if s.payment_path else None
        return {"username": user["username"], "creator": s._creator(row, private=True),
                "purchased": s.purchased(user["id"]), "tools": s.tools_unlocked(user["id"]),
                "payments": bool(cfg and str(cfg.get("account_number") or "").strip()),
                "limits": {"min_price": MIN_PRICE, "max_price": MAX_PRICE, "min_bounty": MIN_BOUNTY,
                           "max_bounty": MAX_BOUNTY, "step": PRICE_STEP, "hold_days": HOLD_DAYS,
                           "preview_seconds": PREVIEW_SECONDS}}

    def post(self, route: str, body: dict) -> dict:
        s = self.store
        user = self.db.user_for_token(body.get("token"))
        uid = user["id"]
        s.tick()
        name = route[len("/api/market/"):]
        if name == "me":
            return self.me(user)
        if name == "apply":
            return {"creator": s.apply(uid, body.get("display_name"), body.get("bio"), body.get("links") or [],
                                       body.get("samples") or [])}
        if name == "bank":
            return {"creator": s.set_bank(uid, body.get("bank_bin"), body.get("bank_name"),
                                          body.get("account_number"), body.get("account_name"))}
        if name == "buy":
            return {"order": s.buy_sheet(uid, body.get("sheet_id"))}
        if name == "buy-package":
            return {"order": s.buy_package(uid)}
        if name == "bounty":
            return {"order": s.add_bounty(uid, body.get("request_id"), body.get("amount"))}
        if name == "bounty-submit":
            return {"request": s.submit_bounty(uid, body.get("request_id"), body.get("sheet_id"))}
        if name == "order":
            return {"order": s.order_for(uid, body.get("id"))}
        if name == "orders":
            return {"items": s.purchases(uid)}
        if name == "sales":
            return s.sales(uid)
        if name == "claim":
            return {"order": s.claim(uid, body.get("id"))}
        if name == "confirm":
            return {"order": s.confirm(uid, body.get("id"))}
        if name == "dispute":
            return {"order": s.dispute(uid, body.get("id"), body.get("reason"), body.get("refund_info"))}
        if name == "cancel":
            return {"order": s.cancel(uid, body.get("id"), body.get("refund_info"))}
        if name == "owned":
            return {"ids": s.owned_ids(uid, body.get("ids"))}
        if name == "vault-list":
            return self.vault.list(uid, body.get("q") or "")
        if name == "vault-get":
            return {"sheet": self.vault.get(uid, body.get("id"))}
        if name == "vault-save":
            return {"sheet": self.vault.save(uid, body.get("id"), body.get("title"), body.get("artist"),
                                             body.get("source"), body.get("events"))}
        if name == "vault-delete":
            self.vault.delete(uid, body.get("id"))
            return {}
        if name == "convert":   # Convert MIDI trên máy chủ (web_convert.py): mọi tài khoản đã đăng nhập
            if not s.tools_unlocked(uid):
                raise LicenseError("tools_locked", 403)
            import web_convert
            return web_convert.convert(body)
        if name in ("sheet", "file"):
            row = s.readable_sheet(uid, body.get("id"))
            import community
            meta = self.community._meta(row)
            events = json.loads(row["events"])
            if name == "sheet":
                return {"sheet": meta, "key_layout": community.KEY_LAYOUT, "events": events, "owned": True}
            self.community.count_download(meta["id"])
            if body.get("format") == "skystudio":
                return {"filename": f"{meta['title']}.skystudio.json", "data": community.skystudio_sheet(meta, events)}
            return {"filename": f"{meta['title']}.json", "data": community.app_sheet(meta, events)}
        raise LicenseError("not_found", 404)


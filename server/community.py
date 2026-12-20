"""
community.py
------------
Thư viện sheet cộng đồng trên máy chủ license: người dùng đăng sheet Sky, ai cũng xem / nghe thử / tải về.
Dùng chung DB (licenses.db) và tài khoản với license_db, nên xoá tài khoản (admin.py delete-user) cũng xoá
luôn bài đã đăng, lượt thích và báo cáo của tài khoản đó (ON DELETE CASCADE) — trừ sheet đã có người mua: giữ lại
(ẩn, bỏ tên người đăng + mô tả, thôi bán) để người mua vẫn tải được.

Quy tắc:
  - Tài khoản đã đăng nhập mới được đăng bài (tối đa MAX_UPLOADS_PER_DAY bài / 24 giờ). Xem, tải thì không cần.
  - Bài hiện ngay. Ai thấy sai / rác / vi phạm bản quyền thì bấm Báo cáo; đủ REPORT_HIDE tài khoản khác nhau
    (mỗi tài khoản đã tạo ≥ REPORTER_MIN_AGE) báo cáo → bài tự ẩn (status = hidden) chờ chủ app xem:
    `admin.py community-show` (hiện lại, xoá báo cáo, đánh dấu đã duyệt → không tự ẩn lại nữa) hoặc
    `community-remove` (gỡ hẳn, giữ dấu để không đăng lại đúng bài đó được).
  - Người đăng tự xoá bài ĐANG BỊ ẨN → bài chuyển thành "removed" (giữ dấu), để không né được việc bị ẩn bằng
    cách xoá rồi đăng lại. Giới hạn đăng bài / ngày đếm theo nhật ký đăng (upload_log), xoá bài không được trả lại.
  - Thích và báo cáo: bắt buộc đăng nhập (mã thiết bị của app giả được → không đủ tin để xếp hạng / ẩn bài).
  - Bình luận và chấm điểm (1–5 sao): bắt buộc đăng nhập. Mỗi tài khoản 1 điểm / bài (chấm lại = sửa điểm, 0 = bỏ),
    không tự chấm bài của mình. Bình luận tối đa MAX_COMMENTS_PER_DAY / 24 giờ; người viết hoặc người đăng bài xoá
    được, chủ app xoá bằng `admin.py community-comment-delete`.
  - Không đăng trùng: cùng chuỗi nốt (băm SHA-256) với bài đã có thì báo "duplicate" kèm số bài.
  - Thể loại (CATEGORIES) do người đăng chọn; độ khó tự tính từ mật độ nốt (nốt / giây, xem difficulty_of).
  - Creator / bán sheet / thưởng xin sheet: market.py. Sheet có giá (cột price > 0, chỉ creator đã duyệt đặt được):
    GET chi tiết chỉ trả market.PREVIEW_SECONDS giây đầu, GET file → 402; người đã mua tải qua /api/market/file.
    Bán sheet bắt buộc creator đồng ý cho nghe thử (cột preview_ok = 1, lỗi "preview_consent" nếu thiếu).
  - Nghe thử ngoài danh sách: GET /api/community/sheets/<id>/preview → market.PREVIEW_SECONDS giây đầu của MỌI bài
    (bài miễn phí luôn được; bài bán chỉ khi preview_ok).
    Sheet đã có người mua không xoá được (has_sales), đang có đơn chờ tiền thì tạm chưa xoá được (has_orders).
    Lời xin sheet đang có thưởng: gắn sheet qua market (bounty-submit).
  - Yêu cầu bài (sheet_requests): tài khoản đăng tên bài muốn có sheet (tối đa MAX_REQUESTS_PER_DAY / 24 giờ),
    người khác bỏ phiếu (+1). Người yêu cầu hoặc người đăng sheet gắn 1 sheet công khai vào → "đã có sheet".
    Sheet gắn vào bị ẩn / xoá thì yêu cầu tự mở lại. Người yêu cầu tự xoá được; chủ app xoá bằng
    `admin.py community-request-delete`.

Định dạng nhận khi đăng (trường "content" = nội dung file dạng chữ):
  - sheet của app: {"events": [{"time", "duration", "key"}...]}  (key trong KEY_LAYOUT)
  - sheet Sky Studio / Sky Music: [{"songNotes": [{"time": ms, "key": "1Key7"}...]}] — cả bản mã hoá
Lưu lại dạng chuẩn của app; tải về được dạng app hoặc dạng Sky Studio (format=skystudio).
"""

import hashlib
import json
import math
import re
import time
import unicodedata
from urllib.parse import parse_qs

from license_db import DELETED_PW, LicenseDB, LicenseError

KEY_LAYOUT = ["y", "u", "i", "o", "p", "h", "j", "k", "l", ";", "n", "m", ",", ".", "/"]  # = midi_converter
KEY_INDEX = {k: i for i, k in enumerate(KEY_LAYOUT)}
SKY_KEY_RE = re.compile(r"^(?:\d{1,4})?Key(\d{1,3})$")
# Mặt nạ giải mã songNotes của sheet mã hoá (isEncrypted) — giống sky_importer.ENCRYPTED_MASK, lấy từ
# Sky-Auto-Piano (src/common/sheetCodec.cjs) — MIT License, (c) 2024 HerokeyVN.
ENCRYPTED_MASK = (
    16, 34, 56, 18, 62, 19, -25, 55,
    15, 24, 30, 12, 30, 45, 39, -23,
    -10, 15, 45, -18, 37, -2, -21, 65,
    25, -4, -14, 43, 23, -4, -17, -17,
)

DEFAULT_HOLD = 0.1
MIN_NOTES = 5
MAX_NOTES = 20000
MAX_DURATION = 30 * 60          # giây
MAX_CONTENT = 1_500_000         # ký tự nội dung file
MAX_BODY = MAX_CONTENT * 2 + 8192  # JSON có thể escape (\uXXXX) → để rộng
MAX_TITLE = 100
MAX_ARTIST = 100
MAX_DESCRIPTION = 1000
MAX_REPORT_NOTE = 300
MAX_UPLOADS_PER_DAY = 20
REPORT_HIDE = 3                 # số tài khoản báo cáo khác nhau → tự ẩn bài
REPORTER_MIN_AGE = 86400        # tài khoản mới tạo chưa đủ 24 giờ: báo cáo vẫn ghi nhưng không tính vào tự ẩn
PAGE_SIZE = 30
MAX_COMMENT = 1000
MAX_COMMENTS_PER_DAY = 60
COMMENT_PAGE = 20
RATING_PRIOR = (3.0, 2)         # xếp «Điểm cao»: coi như mỗi bài có sẵn 2 lượt chấm 3 sao → bài 1 lượt 5 sao không vượt
MAX_LIKED_QUERY = 200
MAX_REQUEST_TITLE = 100
MAX_REQUEST_NOTE = 300
MAX_REQUESTS_PER_DAY = 5
REQUEST_PAGE = 30
# Thể loại người đăng chọn (mặc định "other"); trang web giữ bảng tên hiển thị cùng thứ tự
CATEGORIES = ("sky", "original", "game", "anime", "film", "vpop", "kpop", "jpop", "cpop", "pop", "classical",
              "folk", "vocaloid", "meme", "holiday", "hymn", "kids", "practice", "other")
# Độ khó theo mật độ nốt (nốt / giây): < 2.5 dễ, < 4.5 vừa, < 7 khó, còn lại cực khó
DIFFICULTY_NPS = (("easy", 2.5), ("normal", 4.5), ("hard", 7.0), ("extreme", math.inf))
_NPS = "(s.notes * 1.0 / MAX(s.duration, 1.0))"
SORTS = {
    "new": "s.created_at DESC, s.id DESC",
    "top": "likes DESC, s.downloads DESC, s.id DESC",
    "downloads": "s.downloads DESC, likes DESC, s.id DESC",
    "comments": "comments DESC, likes DESC, s.id DESC",
    "old": "s.created_at ASC, s.id ASC",
    "az": "s.title COLLATE NOCASE ASC, s.id ASC",
    "easy": f"{_NPS} ASC, s.id DESC",
    "hard": f"{_NPS} DESC, s.id DESC",
    "cheap": "s.price ASC, s.id DESC",        # Chợ: giá thấp / cao trước
    "pricey": "s.price DESC, s.id DESC",
    "rated": (f"(COALESCE(rating, 0) * ratings + {RATING_PRIOR[0] * RATING_PRIOR[1]}) / (ratings + {RATING_PRIOR[1]}) "
              "DESC, ratings DESC, s.id DESC"),
}
# Cột sheets.reviewed: 0 = chưa duyệt, 1 = chủ app đã quyết (cho hiện lại / tự tay ẩn), 2 = máy chủ ẩn (đủ báo cáo, hoặc
# creator xoá tài khoản) → người đã mua vẫn tải được
AUTO_HIDDEN = 2
REPORT_REASONS = ("wrong", "spam", "copyright", "other")

SCHEMA = """
CREATE TABLE IF NOT EXISTS sheets (
    id          INTEGER PRIMARY KEY,
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title       TEXT NOT NULL,
    artist      TEXT NOT NULL DEFAULT '',
    description TEXT NOT NULL DEFAULT '',
    search      TEXT NOT NULL DEFAULT '',     -- tên + ca sĩ + người đăng, bỏ dấu, viết thường (tìm kiếm)
    notes       INTEGER NOT NULL,
    duration    REAL NOT NULL,
    events      TEXT NOT NULL,                -- JSON [[time, key_index, duration], ...]
    sha         TEXT NOT NULL,                -- băm chuỗi nốt → chặn đăng trùng
    status      TEXT NOT NULL DEFAULT 'public',  -- public | hidden (bị báo cáo, chờ xem) | removed (chủ app gỡ)
    downloads   INTEGER NOT NULL DEFAULT 0,
    reviewed    INTEGER NOT NULL DEFAULT 0,   -- 1 = chủ app đã duyệt → không tự ẩn nữa; 2 = AUTO_HIDDEN
    created_at  INTEGER NOT NULL,
    updated_at  INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS upload_log (
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at  INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_upload_log ON upload_log(user_id, created_at);
CREATE INDEX IF NOT EXISTS idx_sheets_status ON sheets(status, created_at);
CREATE INDEX IF NOT EXISTS idx_sheets_user ON sheets(user_id);
CREATE INDEX IF NOT EXISTS idx_sheets_sha ON sheets(sha);
CREATE TABLE IF NOT EXISTS sheet_likes (
    sheet_id    INTEGER NOT NULL REFERENCES sheets(id) ON DELETE CASCADE,
    voter       TEXT NOT NULL,                -- "u:<id tài khoản>" hoặc "d:<băm mã thiết bị>"
    user_id     INTEGER REFERENCES users(id) ON DELETE CASCADE,
    created_at  INTEGER NOT NULL,
    PRIMARY KEY (sheet_id, voter)
);
CREATE INDEX IF NOT EXISTS idx_likes_voter ON sheet_likes(voter);
CREATE TABLE IF NOT EXISTS sheet_reports (
    id          INTEGER PRIMARY KEY,
    sheet_id    INTEGER NOT NULL REFERENCES sheets(id) ON DELETE CASCADE,
    voter       TEXT NOT NULL,
    user_id     INTEGER REFERENCES users(id) ON DELETE CASCADE,
    reason      TEXT NOT NULL,
    note        TEXT NOT NULL DEFAULT '',
    created_at  INTEGER NOT NULL,
    UNIQUE (sheet_id, voter)
);
CREATE TABLE IF NOT EXISTS sheet_comments (
    id          INTEGER PRIMARY KEY,
    sheet_id    INTEGER NOT NULL REFERENCES sheets(id) ON DELETE CASCADE,
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    body        TEXT NOT NULL,
    created_at  INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_comments_sheet ON sheet_comments(sheet_id, id);
CREATE INDEX IF NOT EXISTS idx_comments_user ON sheet_comments(user_id, created_at);
CREATE TABLE IF NOT EXISTS sheet_ratings (
    sheet_id    INTEGER NOT NULL REFERENCES sheets(id) ON DELETE CASCADE,
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    stars       INTEGER NOT NULL CHECK (stars BETWEEN 1 AND 5),
    created_at  INTEGER NOT NULL,
    updated_at  INTEGER NOT NULL,
    PRIMARY KEY (sheet_id, user_id)
);
CREATE INDEX IF NOT EXISTS idx_ratings_user ON sheet_ratings(user_id);
CREATE TABLE IF NOT EXISTS sheet_requests (
    id          INTEGER PRIMARY KEY,
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title       TEXT NOT NULL,
    artist      TEXT NOT NULL DEFAULT '',
    note        TEXT NOT NULL DEFAULT '',
    search      TEXT NOT NULL DEFAULT '',     -- tên + ca sĩ, bỏ dấu (tìm kiếm, chặn trùng)
    sheet_id    INTEGER REFERENCES sheets(id) ON DELETE SET NULL,  -- sheet đáp ứng (NULL = chưa có)
    filled_by   INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at  INTEGER NOT NULL,
    filled_at   INTEGER
);
CREATE INDEX IF NOT EXISTS idx_requests_user ON sheet_requests(user_id, created_at);
CREATE TABLE IF NOT EXISTS request_votes (
    request_id  INTEGER NOT NULL REFERENCES sheet_requests(id) ON DELETE CASCADE,
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at  INTEGER NOT NULL,
    PRIMARY KEY (request_id, user_id)
);
CREATE INDEX IF NOT EXISTS idx_request_votes_user ON request_votes(user_id);
"""

_LIKES = "(SELECT COUNT(*) FROM sheet_likes l WHERE l.sheet_id = s.id)"
_RATING = "(SELECT AVG(r.stars) FROM sheet_ratings r WHERE r.sheet_id = s.id)"
_RATINGS = "(SELECT COUNT(*) FROM sheet_ratings r WHERE r.sheet_id = s.id)"
_COMMENTS = "(SELECT COUNT(*) FROM sheet_comments c WHERE c.sheet_id = s.id)"
# Yêu cầu q "đã có sheet" khi sheet gắn vào còn công khai (sheet bị ẩn / xoá → tự mở lại)
_FILLED = "EXISTS (SELECT 1 FROM sheets fs WHERE fs.id = q.sheet_id AND fs.status = 'public')"
_VOTES = "(SELECT COUNT(*) FROM request_votes v WHERE v.request_id = q.id)"
# Cột cho danh sách / thông tin bài — KHÔNG lấy cột events (lớn), trừ khi cần nốt
_META_COLS = ("s.id, s.user_id, s.title, s.artist, s.description, s.category, s.notes, s.duration, s.status, "
              "s.downloads, s.reviewed, s.price, s.preview_ok, s.created_at, s.updated_at")
# Người đăng là creator đã được chủ app duyệt (market.py)
_VERIFIED = "EXISTS (SELECT 1 FROM creators cr WHERE cr.user_id = s.user_id AND cr.status = 'approved')"
# Lời xin sheet q có thưởng (web đang giữ tiền, hoặc đã trao) → không gắn / bỏ gắn / xoá tay được
_BOUNTY_LOCK = ("EXISTS (SELECT 1 FROM market_orders b WHERE b.request_id = q.id AND b.kind = 'bounty' "
                "AND b.status IN ('held', 'disputed', 'refund', 'released', 'paid_out'))")


# ------------------------------------------------------------------ tiện ích

def market_bounty(col: str) -> str:
    """Cột `col` của thưởng đang hiệu lực (bảng market_orders, market.py) của lời xin q."""
    return ("(SELECT b.%s FROM market_orders b WHERE b.request_id = q.id AND b.kind = 'bounty' "
            "AND b.status IN ('held', 'disputed', 'released', 'paid_out') ORDER BY b.id DESC LIMIT 1)" % col)


def fold(text: str) -> str:
    """Bỏ dấu tiếng Việt, viết thường, gộp khoảng trắng — để tìm "bac bling" ra "Bắc Bling"."""
    text = (text or "").replace("đ", "d").replace("Đ", "D")
    text = unicodedata.normalize("NFD", text)
    text = "".join(ch for ch in text if unicodedata.category(ch) != "Mn")
    text = re.sub(r"[_\-.()\[\]]+", " ", text.casefold())
    return " ".join(text.split())


def clean_text(value, limit: int, multiline: bool = False) -> str:
    """Chuỗi người dùng nhập: bỏ ký tự điều khiển (giữ xuống dòng nếu multiline), cắt bớt khoảng trắng."""
    if not isinstance(value, str):
        return ""
    allowed = "\n" if multiline else ""
    value = "".join(ch for ch in value if ch in allowed or unicodedata.category(ch)[0] != "C")
    if multiline:
        value = re.sub(r"\n{3,}", "\n\n", value.replace("\r", ""))
    else:
        value = " ".join(value.split())
    return value.strip()[:limit]


def difficulty_of(notes: int, duration: float) -> str:
    nps = notes / max(duration, 1.0)
    return next(name for name, limit in DIFFICULTY_NPS if nps < limit)


def clean_category(value) -> str:
    return value if isinstance(value, str) and value in CATEGORIES else "other"


def _like_words(q: str) -> list:
    """Từ khoá tìm kiếm (bỏ dấu, tối đa 8 từ) → mẫu LIKE '%từ%' đã thoát ký tự đặc biệt (dùng ESCAPE '\\')."""
    return ["%" + w.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%" for w in fold(q).split()[:8]]


def _num(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _decode_encrypted(nums) -> list:
    if not isinstance(nums, list) or not all(_num(n) for n in nums):
        raise LicenseError("bad_sheet")
    try:
        text = "".join(chr(int(n) + ENCRYPTED_MASK[i % len(ENCRYPTED_MASK)]) for i, n in enumerate(nums))
        end = text.find("]")
        notes = json.loads(text[:end + 1] if end >= 0 else text)
    except (ValueError, OverflowError):
        raise LicenseError("bad_sheet") from None
    if not isinstance(notes, list):
        raise LicenseError("bad_sheet")
    return notes


def parse_sheet(content: str) -> tuple[list, str]:
    """
    Nội dung file sheet (chữ) → (events [[time, key_index, duration]...] đã sắp xếp, tên bài trong file).
    Sai định dạng → LicenseError("bad_sheet" / "too_few_notes" / "too_many_notes" / "too_long").
    """
    if not isinstance(content, str) or not content.strip():
        raise LicenseError("bad_sheet")
    if len(content) > MAX_CONTENT:
        raise LicenseError("sheet_too_large", 413)
    try:
        data = json.loads(content.lstrip("﻿"))
    except ValueError:
        raise LicenseError("bad_sheet") from None
    name = ""
    events = []
    if isinstance(data, list):
        data = data[0] if data else None
    if isinstance(data, dict) and isinstance(data.get("events"), list):  # sheet của app
        name = str(data.get("title") or data.get("name") or "")
        for ev in data["events"]:
            key = ev.get("key") if isinstance(ev, dict) else None
            if not isinstance(key, str) or key not in KEY_INDEX or not _num(ev.get("time")):
                continue
            dur = ev.get("duration")
            dur = min(max(float(dur), 0.02), 2.0) if _num(dur) else DEFAULT_HOLD
            events.append([float(ev["time"]), KEY_INDEX[ev["key"]], dur])
    elif isinstance(data, dict) and "songNotes" in data:              # Sky Studio / Sky Music
        name = str(data.get("name") or "")
        notes = data.get("songNotes")
        if not isinstance(notes, list):
            raise LicenseError("bad_sheet")
        if notes and (data.get("isEncrypted") is True or _num(notes[0])):
            notes = _decode_encrypted(notes)
        for note in notes:
            if not isinstance(note, dict):
                continue
            ms = note.get("time")
            if isinstance(ms, str):
                try:
                    ms = float(ms)
                except ValueError:
                    continue
            m = SKY_KEY_RE.match(str(note.get("key", "")).strip())
            if not _num(ms) or not m or not 0 <= int(m.group(1)) < len(KEY_LAYOUT):
                continue
            events.append([ms / 1000.0, int(m.group(1)), DEFAULT_HOLD])
    else:
        raise LicenseError("bad_sheet")

    events = [[round(max(t, 0.0), 4), k, round(d, 4)] for t, k, d in events]
    events.sort(key=lambda e: (e[0], e[1]))
    # Bỏ nốt trùng hẳn (cùng lúc, cùng phím)
    events = [e for i, e in enumerate(events) if i == 0 or e[:2] != events[i - 1][:2]]
    if len(events) < MIN_NOTES:
        raise LicenseError("too_few_notes")
    if len(events) > MAX_NOTES:
        raise LicenseError("too_many_notes", 413)
    if events[-1][0] > MAX_DURATION:
        raise LicenseError("too_long")
    return events, clean_text(name, MAX_TITLE)


def events_sha(events: list) -> str:
    """Băm chuỗi nốt (dời về 0, làm tròn 10 ms) — cùng bài đăng lại / đổi tên vẫn bị nhận ra."""
    start = events[0][0]
    raw = ";".join(f"{round((t - start) * 100)}:{k}" for t, k, _d in events)
    return hashlib.sha256(raw.encode("ascii")).hexdigest()


def duration_of(events: list) -> float:
    return round(max(t + d for t, _k, d in events), 3) if events else 0.0


def app_sheet(meta: dict, events: list) -> dict:
    """Sheet đúng định dạng app (sheets/*.json) để tải về."""
    return {
        "title": meta["title"],
        "artist": meta.get("artist", ""),
        "source_community": meta["id"],
        "uploader": meta.get("uploader", ""),
        "root_note": "C4",
        "key_layout": KEY_LAYOUT,
        "events": [{"time": t, "duration": d, "key": KEY_LAYOUT[k]} for t, k, d in events],
    }


def skystudio_sheet(meta: dict, events: list) -> list:
    """Sheet dạng Sky Studio (dùng được với các app / trang chơi nhạc Sky khác)."""
    return [{
        "name": meta["title"],
        "author": meta.get("artist", ""),
        "transcribedBy": meta.get("uploader", ""),
        "isComposed": True,
        "bpm": 120,
        "bitsPerPage": 16,
        "pitchLevel": 0,
        "isEncrypted": False,
        "songNotes": [{"time": round(t * 1000), "key": f"1Key{k}"} for t, k, _d in events],
    }]


def voter_for(db: LicenseDB, body: dict) -> tuple[str, int]:
    """Người thích / báo cáo = tài khoản đang đăng nhập. Không nhận theo mã thiết bị: mã đó do app tự gửi, giả được
    → gửi mã ngẫu nhiên là thích không giới hạn, làm hỏng xếp hạng «Được thích»."""
    user = db.user_for_token(body.get("token"))
    return f"u:{user['id']}", user["id"]


def open_to_buyers(c, row) -> bool:
    """Người đã mua còn tải được sheet không: bài công khai hoặc bị máy chủ ẩn. Chủ app ẩn / gỡ → không. Bài ẩn từ
    trước khi có AUTO_HIDDEN (reviewed = 0) không ghi ai ẩn: đủ REPORT_HIDE báo cáo mới coi là tự ẩn, còn lại chặn."""
    if row["status"] != "hidden":
        return row["status"] == "public"
    if row["reviewed"]:
        return row["reviewed"] == AUTO_HIDDEN
    return c.execute("SELECT COUNT(*) FROM sheet_reports WHERE sheet_id = ?",
                     (row["id"],)).fetchone()[0] >= REPORT_HIDE


# ------------------------------------------------------------------ dữ liệu

class CommunityStore:
    def __init__(self, db: LicenseDB):
        self.db = db
        db._conn.executescript(SCHEMA)
        cols = {r["name"] for r in db._conn.execute("PRAGMA table_info(sheets)")}
        if "reviewed" not in cols:  # DB của bản đầu tiên
            db._conn.execute("ALTER TABLE sheets ADD COLUMN reviewed INTEGER NOT NULL DEFAULT 0")
        if "category" not in cols:  # DB trước khi có thể loại
            db._conn.execute("ALTER TABLE sheets ADD COLUMN category TEXT NOT NULL DEFAULT 'other'")
        if "price" not in cols:  # DB trước khi có chợ sheet: 0 = miễn phí
            db._conn.execute("ALTER TABLE sheets ADD COLUMN price INTEGER NOT NULL DEFAULT 0")
        if "preview_ok" not in cols:  # creator đồng ý cho nghe thử (bắt buộc khi bán). Sheet bán từ trước đã luôn
            # có phần nghe thử công khai → coi như đã đồng ý; muốn thôi thì đặt giá 0 rồi bỏ chọn
            db._conn.execute("ALTER TABLE sheets ADD COLUMN preview_ok INTEGER NOT NULL DEFAULT 0")
            db._conn.execute("UPDATE sheets SET preview_ok = 1 WHERE price > 0")
        import market  # bảng creators / market_orders mà SQL ở đây đọc tới (import muộn: market import community)
        db._conn.executescript(market.SCHEMA)

    @property
    def _c(self):
        return self.db._conn

    @staticmethod
    def _meta(row, with_status: bool = False) -> dict:
        out = {"id": row["id"], "title": row["title"], "artist": row["artist"],
               "description": row["description"], "uploader": row["uploader"], "notes": row["notes"],
               "category": row["category"], "difficulty": difficulty_of(row["notes"], row["duration"]),
               "duration": row["duration"], "likes": row["likes"], "downloads": row["downloads"],
               "rating": round(row["rating"], 2) if row["rating"] is not None else None,
               "ratings": row["ratings"], "comments": row["comments"], "price": row["price"],
               "preview_ok": bool(row["preview_ok"]),
               "verified": bool(row["verified"]),
               "created_at": row["created_at"], "updated_at": row["updated_at"]}
        if with_status:
            out["status"] = row["status"]
        return out

    def _select(self, where: str = "", order: str = "s.id", events: bool = False) -> str:
        cols = _META_COLS + (", s.events" if events else "")
        return (f"SELECT {cols}, u.username AS uploader, {_LIKES} AS likes, {_RATING} AS rating, "
                f"{_RATINGS} AS ratings, {_COMMENTS} AS comments, {_VERIFIED} AS verified FROM sheets s "
                f"JOIN users u ON u.id = s.user_id {where} ORDER BY {order}")

    # ------------------------------------------------------------ đọc

    def _page(self, where: list, args: list, order: str, page) -> dict:
        cond = "WHERE " + " AND ".join(where)
        total = self._c.execute(f"SELECT COUNT(*) FROM sheets s JOIN users u ON u.id = s.user_id {cond}",
                                args).fetchone()[0]
        pages = max(1, math.ceil(total / PAGE_SIZE))
        try:
            page = min(max(int(page), 1), pages)
        except (TypeError, ValueError, OverflowError):
            page = 1
        rows = self._c.execute(self._select(cond, order) + " LIMIT ? OFFSET ?",
                               args + [PAGE_SIZE, (page - 1) * PAGE_SIZE]).fetchall()
        return {"items": [self._meta(r) for r in rows], "page": page, "pages": pages, "total": total}

    def search(self, q: str = "", sort: str = "new", page: int = 1, uploader: str = "", category: str = "",
               difficulty: str = "", price: str = "") -> dict:
        where = ["s.status = 'public'"]
        args: list = []
        if price == "free":
            where.append("s.price = 0")
        elif price == "paid":
            where.append("s.price > 0")
        for word in _like_words(q):
            where.append("s.search LIKE ? ESCAPE '\\'")
            args.append(word)
        if uploader:
            where.append("u.username = ?")
            args.append(uploader)
        if category in CATEGORIES:
            where.append("s.category = ?")
            args.append(category)
        names = [n for n, _limit in DIFFICULTY_NPS]
        if difficulty in names:
            i = names.index(difficulty)
            where.append(f"{_NPS} >= ?")
            args.append(DIFFICULTY_NPS[i - 1][1] if i else 0.0)
            if math.isfinite(DIFFICULTY_NPS[i][1]):
                where.append(f"{_NPS} < ?")
                args.append(DIFFICULTY_NPS[i][1])
        return self._page(where, args, SORTS.get(sort, SORTS["new"]), page)

    def favorites(self, voter: str, page=1) -> dict:
        """Thư viện: các bài tài khoản đã thích (còn công khai), mới thích trước."""
        join = "JOIN sheet_likes f ON f.sheet_id = s.id AND f.voter = ?"
        total = self._c.execute(f"SELECT COUNT(*) FROM sheets s {join} WHERE s.status = 'public'",
                                (voter,)).fetchone()[0]
        pages = max(1, math.ceil(total / PAGE_SIZE))
        try:
            page = min(max(int(page), 1), pages)
        except (TypeError, ValueError, OverflowError):
            page = 1
        # _select nối JOIN users trước phần where → đặt JOIN sheet_likes vào đầu phần where
        sql = self._select(f"{join} WHERE s.status = 'public'", "f.created_at DESC, s.id DESC")
        rows = self._c.execute(sql + " LIMIT ? OFFSET ?", (voter, PAGE_SIZE, (page - 1) * PAGE_SIZE)).fetchall()
        return {"items": [self._meta(r) for r in rows], "page": page, "pages": pages, "total": total}

    def stats(self) -> dict:
        """Số liệu trang chủ: tổng bài, người đăng, lượt tải, điểm trung bình, số bài theo thể loại."""
        c = self._c
        row = c.execute("SELECT COUNT(*) AS n, COUNT(DISTINCT user_id) AS creators, COALESCE(SUM(downloads), 0) AS dl "
                        "FROM sheets WHERE status = 'public'").fetchone()
        rating = c.execute("SELECT AVG(r.stars) AS avg, COUNT(*) AS n FROM sheet_ratings r "
                           "JOIN sheets s ON s.id = r.sheet_id WHERE s.status = 'public'").fetchone()
        cats = c.execute("SELECT category, COUNT(*) AS n FROM sheets WHERE status = 'public' GROUP BY category").fetchall()
        open_requests = c.execute(f"SELECT COUNT(*) FROM sheet_requests q WHERE NOT {_FILLED}").fetchone()[0]
        return {"sheets": row["n"], "creators": row["creators"], "downloads": row["dl"],
                "rating": round(rating["avg"], 2) if rating["avg"] is not None else None, "ratings": rating["n"],
                "categories": {r["category"]: r["n"] for r in cats}, "open_requests": open_requests}

    def creator(self, username: str) -> dict:
        """Trang người đăng: tên, ngày tham gia, tổng bài / thích / tải / điểm của các bài công khai."""
        user = self._c.execute("SELECT id, username, created_at FROM users WHERE username = ?",
                               (username,)).fetchone()
        if not user:
            raise LicenseError("not_found", 404)
        row = self._c.execute(
            "SELECT COUNT(*) AS n, COALESCE(SUM(s.downloads), 0) AS dl, "
            "COALESCE(SUM((SELECT COUNT(*) FROM sheet_likes l WHERE l.sheet_id = s.id)), 0) AS likes, "
            "(SELECT AVG(r.stars) FROM sheet_ratings r JOIN sheets s2 ON s2.id = r.sheet_id "
            " WHERE s2.user_id = ? AND s2.status = 'public') AS rating "
            "FROM sheets s WHERE s.user_id = ? AND s.status = 'public'", (user["id"], user["id"])).fetchone()
        return {"username": user["username"], "joined": user["created_at"], "sheets": row["n"],
                "downloads": row["dl"], "likes": row["likes"],
                "rating": round(row["rating"], 2) if row["rating"] is not None else None}

    def get(self, sheet_id, include_hidden: bool = False, events: bool = False):
        try:
            sheet_id = int(sheet_id)
        except (TypeError, ValueError, OverflowError):
            raise LicenseError("not_found", 404) from None
        row = self._c.execute(self._select("WHERE s.id = ?", events=events), (sheet_id,)).fetchone()
        if not row or (row["status"] != "public" and not include_hidden):
            raise LicenseError("not_found", 404)
        return row

    def open_to_buyers(self, row) -> bool:
        return open_to_buyers(self._c, row)

    def detail(self, sheet_id) -> tuple[dict, list]:
        row = self.get(sheet_id, events=True)
        return self._meta(row), json.loads(row["events"])

    def count_download(self, sheet_id: int) -> None:
        with self.db._tx() as c:
            c.execute("UPDATE sheets SET downloads = downloads + 1 WHERE id = ?", (sheet_id,))

    def by_user(self, user_id: int) -> list:
        rows = self._c.execute(self._select("WHERE s.user_id = ? AND s.status != 'removed'",
                                            "s.created_at DESC, s.id DESC"), (user_id,)).fetchall()
        return [self._meta(r, with_status=True) for r in rows]

    def liked(self, voter: str, ids) -> list:
        if not isinstance(ids, list):
            raise LicenseError("bad_request")
        ids = [int(i) for i in ids[:MAX_LIKED_QUERY] if isinstance(i, int) and not isinstance(i, bool)]
        if not ids:
            return []
        marks = ",".join("?" * len(ids))
        rows = self._c.execute(f"SELECT sheet_id FROM sheet_likes WHERE voter = ? AND sheet_id IN ({marks})",
                               [voter, *ids]).fetchall()
        return sorted(r["sheet_id"] for r in rows)

    # ------------------------------------------------------------ ghi

    def upload(self, user_id: int, title, artist, description, content, category=None, limit: bool = True,
               price: int = 0, preview: bool = False) -> dict:
        """Đăng 1 bài. limit=False: bỏ giới hạn MAX_UPLOADS_PER_DAY (admin đăng hàng loạt trên web).
        price: giá (đồng) đã kiểm bằng market.MarketStore.check_price, 0 = miễn phí.
        preview: creator đồng ý cho nghe thử — bắt buộc khi price > 0."""
        if price and not preview:
            raise LicenseError("preview_consent")
        events, file_name = parse_sheet(content)
        title = clean_text(title, MAX_TITLE) or file_name
        if not title:
            raise LicenseError("bad_title")
        artist = clean_text(artist, MAX_ARTIST)
        description = clean_text(description, MAX_DESCRIPTION, multiline=True)
        sha = events_sha(events)
        now = int(time.time())
        with self.db._tx() as c:
            dup = c.execute("SELECT id, status FROM sheets WHERE sha = ? ORDER BY id LIMIT 1", (sha,)).fetchone()
            if dup:
                raise LicenseError("removed_sheet" if dup["status"] == "removed" else "duplicate", 409)
            recent = c.execute("SELECT COUNT(*) FROM upload_log WHERE user_id = ? AND created_at > ?",
                               (user_id, now - 86400)).fetchone()[0]
            if limit and recent >= MAX_UPLOADS_PER_DAY:
                raise LicenseError("upload_limit", 429)
            uploader = c.execute("SELECT username FROM users WHERE id = ?", (user_id,)).fetchone()["username"]
            cur = c.execute(
                "INSERT INTO sheets (user_id, title, artist, description, category, search, notes, duration, events, "
                "sha, created_at, updated_at, price, preview_ok) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (user_id, title, artist, description, clean_category(category), fold(f"{title} {artist} {uploader}"),
                 len(events),
                 duration_of(events), json.dumps(events, separators=(",", ":")), sha, now, now, int(price or 0),
                 int(bool(preview))))
            new_id = cur.lastrowid
            c.execute("DELETE FROM upload_log WHERE created_at < ?", (now - 2 * 86400,))
            c.execute("INSERT INTO upload_log (user_id, created_at) VALUES (?, ?)", (user_id, now))
        return self._meta(self.get(new_id))

    def _own(self, user_id: int, sheet_id):
        row = self.get(sheet_id, include_hidden=True)  # cột reviewed / status có trong _META_COLS
        if row["status"] == "removed" or row["user_id"] != user_id:
            raise LicenseError("not_found", 404)
        return row

    def edit(self, user_id: int, sheet_id, title, artist, description, category=None, price=None,
             preview=None) -> dict:
        """price: None = giữ giá cũ; số (đã kiểm bằng market.check_price) = đặt giá mới.
        preview: None = giữ; True / False = đồng ý / thôi cho nghe thử. Sheet có giá bắt buộc preview."""
        row = self._own(user_id, sheet_id)
        new_price = row["price"] if price is None else int(price)
        new_preview = bool(row["preview_ok"]) if preview is None else bool(preview)
        if new_price and not new_preview:
            raise LicenseError("preview_consent")
        title = clean_text(title, MAX_TITLE)
        if not title:
            raise LicenseError("bad_title")
        artist = clean_text(artist, MAX_ARTIST)
        description = clean_text(description, MAX_DESCRIPTION, multiline=True)
        with self.db._tx() as c:
            c.execute("UPDATE sheets SET title = ?, artist = ?, description = ?, category = ?, search = ?, "
                      "updated_at = ?, price = ?, preview_ok = ? WHERE id = ?",
                      (title, artist, description, row["category"] if category is None else clean_category(category),
                       fold(f"{title} {artist} {row['uploader']}"), int(time.time()),
                       new_price, int(new_preview), row["id"]))
        return self._meta(self.get(row["id"], include_hidden=True), with_status=True)

    def delete_own(self, user_id: int, sheet_id) -> None:
        import market
        now = int(time.time())
        with self.db._tx() as c:
            row = self._own(user_id, sheet_id)
            if c.execute("SELECT 1 FROM market_orders WHERE sheet_id = ? AND status IN "
                         "('held', 'disputed', 'released', 'paid_out') LIMIT 1", (row["id"],)).fetchone():
                raise LicenseError("has_sales", 409)  # đã có người mua → giữ bài để họ vẫn tải được
            if market.sheet_awaits_payment(c, row["id"], now):
                raise LicenseError("has_orders", 409)  # tiền có thể đang trên đường về
            c.execute("UPDATE market_orders SET status = 'cancelled', updated_at = ? WHERE sheet_id = ? "
                      "AND status = 'pending'", (now, row["id"]))  # đơn bỏ quên; tiền về muộn → chờ hoàn (market)
            if row["status"] == "hidden":
                # Đang bị ẩn vì báo cáo → giữ dấu (removed) để không xoá rồi đăng lại né việc bị ẩn
                c.execute("UPDATE sheets SET status = 'removed', updated_at = ? WHERE id = ?",
                          (now, row["id"]))
            else:
                c.execute("DELETE FROM sheets WHERE id = ?", (row["id"],))

    def like(self, voter: str, user_id, sheet_id, like: bool) -> dict:
        row = self.get(sheet_id)
        with self.db._tx() as c:
            if like:
                c.execute("INSERT OR IGNORE INTO sheet_likes (sheet_id, voter, user_id, created_at) "
                          "VALUES (?, ?, ?, ?)", (row["id"], voter, user_id, int(time.time())))
            else:
                c.execute("DELETE FROM sheet_likes WHERE sheet_id = ? AND voter = ?", (row["id"], voter))
            likes = c.execute("SELECT COUNT(*) FROM sheet_likes WHERE sheet_id = ?", (row["id"],)).fetchone()[0]
        return {"id": row["id"], "liked": bool(like), "likes": likes}

    def report(self, voter: str, user_id, sheet_id, reason, note) -> bool:
        """Ghi báo cáo (mỗi tài khoản 1 lần / bài). Trả True nếu bài vừa bị tự ẩn: đủ REPORT_HIDE tài khoản đã tạo
        ≥ REPORTER_MIN_AGE, và bài chưa được chủ app duyệt hiện lại."""
        row = self.get(sheet_id)
        if reason not in REPORT_REASONS:
            raise LicenseError("bad_reason")
        if user_id is not None and user_id == row["user_id"]:
            raise LicenseError("own_sheet")
        with self.db._tx() as c:
            c.execute("INSERT OR IGNORE INTO sheet_reports (sheet_id, voter, user_id, reason, note, created_at) "
                      "VALUES (?, ?, ?, ?, ?, ?)",
                      (row["id"], voter, user_id, reason, clean_text(note, MAX_REPORT_NOTE), int(time.time())))
            n = c.execute("SELECT COUNT(*) FROM sheet_reports r JOIN users u ON u.id = r.user_id "
                          "WHERE r.sheet_id = ? AND u.created_at <= ?",
                          (row["id"], int(time.time()) - REPORTER_MIN_AGE)).fetchone()[0]
            if n >= REPORT_HIDE and not row["reviewed"]:
                c.execute("UPDATE sheets SET status = 'hidden', reviewed = ? WHERE id = ? AND status = 'public' "
                          "AND reviewed = 0", (AUTO_HIDDEN, row["id"]))
                return True
        return False

    # ------------------------------------------------------------ chấm điểm

    def _rating_of(self, sheet_id: int) -> dict:
        row = self._c.execute("SELECT AVG(stars) AS avg, COUNT(*) AS n FROM sheet_ratings WHERE sheet_id = ?",
                              (sheet_id,)).fetchone()
        return {"rating": round(row["avg"], 2) if row["avg"] is not None else None, "ratings": row["n"]}

    def rate(self, user_id: int, sheet_id, stars) -> dict:
        """Chấm 1–5 sao (chấm lại = sửa điểm), 0 = bỏ điểm. Không chấm bài của chính mình."""
        row = self.get(sheet_id)
        if not isinstance(stars, int) or isinstance(stars, bool) or not 0 <= stars <= 5:
            raise LicenseError("bad_stars")
        if user_id == row["user_id"]:
            raise LicenseError("own_sheet")
        now = int(time.time())
        with self.db._tx() as c:
            if stars:
                c.execute("INSERT INTO sheet_ratings (sheet_id, user_id, stars, created_at, updated_at) "
                          "VALUES (?, ?, ?, ?, ?) ON CONFLICT (sheet_id, user_id) "
                          "DO UPDATE SET stars = excluded.stars, updated_at = excluded.updated_at",
                          (row["id"], user_id, stars, now, now))
            else:
                c.execute("DELETE FROM sheet_ratings WHERE sheet_id = ? AND user_id = ?", (row["id"], user_id))
        return {"id": row["id"], "stars": stars, **self._rating_of(row["id"])}

    def my_ratings(self, user_id: int, ids) -> dict:
        """{số bài: số sao} của tài khoản cho các bài hỏi (bài chưa chấm thì không có trong kết quả)."""
        if not isinstance(ids, list):
            raise LicenseError("bad_request")
        ids = [int(i) for i in ids[:MAX_LIKED_QUERY] if isinstance(i, int) and not isinstance(i, bool)]
        if not ids:
            return {}
        marks = ",".join("?" * len(ids))
        rows = self._c.execute(f"SELECT sheet_id, stars FROM sheet_ratings WHERE user_id = ? AND sheet_id IN ({marks})",
                               [user_id, *ids]).fetchall()
        return {str(r["sheet_id"]): r["stars"] for r in rows}

    # ------------------------------------------------------------ bình luận

    @staticmethod
    def _comment(row) -> dict:
        return {"id": row["id"], "user": row["username"], "body": row["body"], "created_at": row["created_at"]}

    def comments(self, sheet_id, before=None) -> dict:
        """Bình luận mới nhất trước, COMMENT_PAGE mỗi lần; before = số bình luận cuối đã có → trang tiếp."""
        row = self.get(sheet_id)
        args: list = [row["id"]]
        cond = ""
        if before is not None:
            try:
                before = int(before)
            except (TypeError, ValueError, OverflowError):
                raise LicenseError("bad_request") from None
            cond = " AND c.id < ?"
            args.append(before)
        rows = self._c.execute("SELECT c.id, c.body, c.created_at, u.username FROM sheet_comments c "
                               f"JOIN users u ON u.id = c.user_id WHERE c.sheet_id = ?{cond} "
                               "ORDER BY c.id DESC LIMIT ?", args + [COMMENT_PAGE + 1]).fetchall()
        return {"items": [self._comment(r) for r in rows[:COMMENT_PAGE]], "more": len(rows) > COMMENT_PAGE}

    def add_comment(self, user_id: int, sheet_id, body) -> dict:
        row = self.get(sheet_id)
        body = clean_text(body, MAX_COMMENT, multiline=True)
        if not body:
            raise LicenseError("empty_comment")
        now = int(time.time())
        with self.db._tx() as c:
            recent = c.execute("SELECT COUNT(*) FROM sheet_comments WHERE user_id = ? AND created_at > ?",
                               (user_id, now - 86400)).fetchone()[0]
            if recent >= MAX_COMMENTS_PER_DAY:
                raise LicenseError("comment_limit", 429)
            new_id = c.execute("INSERT INTO sheet_comments (sheet_id, user_id, body, created_at) VALUES (?, ?, ?, ?)",
                               (row["id"], user_id, body, now)).lastrowid
        r = self._c.execute("SELECT c.id, c.body, c.created_at, u.username FROM sheet_comments c "
                            "JOIN users u ON u.id = c.user_id WHERE c.id = ?", (new_id,)).fetchone()
        return self._comment(r)

    def delete_comment(self, user_id: int, comment_id) -> None:
        """Người viết, hoặc người đăng bài có bình luận đó, xoá được."""
        try:
            comment_id = int(comment_id)
        except (TypeError, ValueError, OverflowError):
            raise LicenseError("not_found", 404) from None
        row = self._c.execute("SELECT c.id, c.user_id, s.user_id AS owner FROM sheet_comments c "
                              "JOIN sheets s ON s.id = c.sheet_id WHERE c.id = ?", (comment_id,)).fetchone()
        if not row or user_id not in (row["user_id"], row["owner"]):
            raise LicenseError("not_found", 404)
        with self.db._tx() as c:
            c.execute("DELETE FROM sheet_comments WHERE id = ?", (row["id"],))

    # ------------------------------------------------------------ yêu cầu bài

    def _request_select(self, where: str = "", order: str = "q.id DESC") -> str:
        return (f"SELECT q.id, q.user_id, q.title, q.artist, q.note, q.created_at, q.filled_at, q.filled_by, "
                f"u.username, {_VOTES} AS votes, CASE WHEN {_FILLED} THEN q.sheet_id END AS sheet_id, "
                f"(SELECT fs.title FROM sheets fs WHERE fs.id = q.sheet_id) AS sheet_title, "
                f"(SELECT fu.username FROM sheets fs JOIN users fu ON fu.id = fs.user_id WHERE fs.id = q.sheet_id) "
                f"AS sheet_uploader, {market_bounty('amount')} AS bounty, {market_bounty('status')} AS bounty_status, "
                f"{market_bounty('creator_id')} AS bounty_creator, {market_bounty('release_at')} AS bounty_release "
                f"FROM sheet_requests q JOIN users u ON u.id = q.user_id {where} ORDER BY {order}")

    @staticmethod
    def _request(row) -> dict:
        sheet = ({"id": row["sheet_id"], "title": row["sheet_title"], "uploader": row["sheet_uploader"]}
                 if row["sheet_id"] else None)
        bounty = None
        if row["bounty"]:
            state = row["bounty_status"]
            if state == "held":
                state = "open" if row["bounty_creator"] is None else "submitted"
            bounty = {"amount": row["bounty"], "state": state,
                      "release_at": row["bounty_release"] if state == "submitted" else None}
        return {"id": row["id"], "title": row["title"], "artist": row["artist"], "note": row["note"],
                "user": row["username"], "votes": row["votes"], "created_at": row["created_at"],
                "filled_at": row["filled_at"] if sheet else None, "sheet": sheet, "bounty": bounty}

    def _get_request(self, request_id):
        try:
            request_id = int(request_id)
        except (TypeError, ValueError, OverflowError):
            raise LicenseError("not_found", 404) from None
        row = self._c.execute(self._request_select("WHERE q.id = ?"), (request_id,)).fetchone()
        if not row:
            raise LicenseError("not_found", 404)
        return row

    def requests(self, status: str = "open", sort: str = "top", q: str = "", page=1) -> dict:
        """Danh sách yêu cầu: open (chưa có sheet) | done | all; sort top (nhiều phiếu) | new."""
        where, args = [], []
        if status == "open":
            where.append(f"NOT {_FILLED}")
        elif status == "done":
            where.append(_FILLED)
        elif status == "bounty":   # đang có thưởng, chưa ai nộp sheet
            where.append(f"{market_bounty('status')} = 'held' AND {market_bounty('creator_id')} IS NULL")
        for word in _like_words(q):
            where.append("q.search LIKE ? ESCAPE '\\'")
            args.append(word)
        cond = ("WHERE " + " AND ".join(where)) if where else ""
        total = self._c.execute(f"SELECT COUNT(*) FROM sheet_requests q {cond}", args).fetchone()[0]
        pages = max(1, math.ceil(total / REQUEST_PAGE))
        try:
            page = min(max(int(page), 1), pages)
        except (TypeError, ValueError, OverflowError):
            page = 1
        order = ("q.id DESC" if sort == "new" else "COALESCE(bounty, 0) DESC, votes DESC, q.id DESC"
                 if sort == "bounty" else "votes DESC, q.id DESC")
        rows = self._c.execute(self._request_select(cond, order) + " LIMIT ? OFFSET ?",
                               args + [REQUEST_PAGE, (page - 1) * REQUEST_PAGE]).fetchall()
        return {"items": [self._request(r) for r in rows], "page": page, "pages": pages, "total": total}

    def add_request(self, user_id: int, title, artist, note) -> dict:
        title = clean_text(title, MAX_REQUEST_TITLE)
        if not title:
            raise LicenseError("bad_title")
        artist = clean_text(artist, MAX_ARTIST)
        note = clean_text(note, MAX_REQUEST_NOTE, multiline=True)
        search = fold(f"{title} {artist}")
        now = int(time.time())
        with self.db._tx() as c:
            dup = c.execute(f"SELECT q.id FROM sheet_requests q WHERE q.search = ? AND NOT {_FILLED} LIMIT 1",
                            (search,)).fetchone()
            if dup:
                raise LicenseError("request_exists", 409)
            recent = c.execute("SELECT COUNT(*) FROM sheet_requests WHERE user_id = ? AND created_at > ?",
                               (user_id, now - 86400)).fetchone()[0]
            if recent >= MAX_REQUESTS_PER_DAY:
                raise LicenseError("request_limit", 429)
            new_id = c.execute("INSERT INTO sheet_requests (user_id, title, artist, note, search, created_at) "
                               "VALUES (?, ?, ?, ?, ?, ?)", (user_id, title, artist, note, search, now)).lastrowid
            c.execute("INSERT INTO request_votes (request_id, user_id, created_at) VALUES (?, ?, ?)",
                      (new_id, user_id, now))  # người yêu cầu tự tính 1 phiếu
        return self._request(self._get_request(new_id))

    def vote_request(self, user_id: int, request_id, vote: bool) -> dict:
        row = self._get_request(request_id)
        with self.db._tx() as c:
            if vote:
                c.execute("INSERT OR IGNORE INTO request_votes (request_id, user_id, created_at) VALUES (?, ?, ?)",
                          (row["id"], user_id, int(time.time())))
            else:
                c.execute("DELETE FROM request_votes WHERE request_id = ? AND user_id = ?", (row["id"], user_id))
            votes = c.execute("SELECT COUNT(*) FROM request_votes WHERE request_id = ?", (row["id"],)).fetchone()[0]
        return {"id": row["id"], "voted": bool(vote), "votes": votes}

    def my_votes(self, user_id: int, ids) -> list:
        if not isinstance(ids, list):
            raise LicenseError("bad_request")
        ids = [int(i) for i in ids[:MAX_LIKED_QUERY] if isinstance(i, int) and not isinstance(i, bool)]
        if not ids:
            return []
        marks = ",".join("?" * len(ids))
        rows = self._c.execute(f"SELECT request_id FROM request_votes WHERE user_id = ? AND request_id IN ({marks})",
                               [user_id, *ids]).fetchall()
        return sorted(r["request_id"] for r in rows)

    def fill_request(self, user_id: int, request_id, sheet_id) -> dict:
        """Gắn sheet công khai vào yêu cầu (sheet_id = 0 → bỏ gắn). Người yêu cầu gắn được mọi sheet; người khác
        chỉ gắn được sheet của chính mình. Bỏ gắn: người yêu cầu hoặc người đã gắn."""
        row = self._get_request(request_id)
        if self._c.execute(f"SELECT {_BOUNTY_LOCK} FROM sheet_requests q WHERE q.id = ?", (row["id"],)).fetchone()[0]:
            raise LicenseError("bounty_request", 409)  # lời xin có thưởng: creator nộp sheet qua /api/market/bounty-submit
        if not sheet_id:
            if user_id not in (row["user_id"], row["filled_by"]):
                raise LicenseError("not_found", 404)
            with self.db._tx() as c:
                c.execute("UPDATE sheet_requests SET sheet_id = NULL, filled_by = NULL, filled_at = NULL WHERE id = ?",
                          (row["id"],))
            return self._request(self._get_request(row["id"]))
        if row["sheet_id"]:
            raise LicenseError("request_filled", 409)
        sheet = self.get(sheet_id)
        if user_id not in (row["user_id"], sheet["user_id"]):
            raise LicenseError("not_your_sheet", 403)
        with self.db._tx() as c:
            c.execute("UPDATE sheet_requests SET sheet_id = ?, filled_by = ?, filled_at = ? WHERE id = ?",
                      (sheet["id"], user_id, int(time.time()), row["id"]))
        return self._request(self._get_request(row["id"]))

    def delete_request(self, user_id: int, request_id) -> None:
        import market
        now = int(time.time())
        with self.db._tx() as c:
            row = self._get_request(request_id)
            if row["user_id"] != user_id:
                raise LicenseError("not_found", 404)
            if market.request_awaits_payment(c, row["id"], now):
                raise LicenseError("bounty_active", 409)  # đã báo chuyển khoản / trả một phần: tiền đang trên đường về
            if c.execute(f"SELECT {_BOUNTY_LOCK} FROM sheet_requests q WHERE q.id = ?", (row["id"],)).fetchone()[0]:
                raise LicenseError("bounty_active", 409)  # web đang giữ tiền thưởng → rút thưởng trước
            c.execute("UPDATE market_orders SET status = 'cancelled', updated_at = ? WHERE request_id = ? "
                      "AND status = 'pending'", (now, row["id"]))
            c.execute("DELETE FROM sheet_requests WHERE id = ?", (row["id"],))

    def admin_requests(self, limit: int = 50) -> list:
        return self._c.execute(self._request_select() + " LIMIT ?", (int(limit),)).fetchall()

    def admin_delete_request(self, request_id: int) -> None:
        with self.db._tx() as c:
            if not c.execute("DELETE FROM sheet_requests WHERE id = ?", (int(request_id),)).rowcount:
                raise LicenseError("no_such_request", 404)

    # ------------------------------------------------------------ chủ app (admin.py)

    def admin_list(self, status: str | None = None, reported: bool = False) -> list:
        where = []
        args: list = []
        if status:
            where.append("s.status = ?")
            args.append(status)
        if reported:
            where.append("EXISTS (SELECT 1 FROM sheet_reports r WHERE r.sheet_id = s.id)")
        cond = ("WHERE " + " AND ".join(where)) if where else ""
        sql = (f"SELECT s.id, s.title, s.artist, s.status, s.notes, s.downloads, s.created_at, "
               f"u.username AS uploader, {_LIKES} AS likes, "
               f"(SELECT COUNT(*) FROM sheet_reports r WHERE r.sheet_id = s.id) AS reports "
               f"FROM sheets s JOIN users u ON u.id = s.user_id {cond} ORDER BY s.id DESC")
        return self._c.execute(sql, args).fetchall()

    def admin_reports(self, sheet_id: int) -> list:
        return self._c.execute("SELECT voter, reason, note, created_at FROM sheet_reports WHERE sheet_id = ? "
                               "ORDER BY id", (sheet_id,)).fetchall()

    def admin_set_status(self, sheet_id: int, status: str) -> str:
        """public (hiện lại — xoá hết báo cáo để không tự ẩn lại ngay) / hidden (ẩn tay: người đã mua
        cũng không tải được) / removed. Creator đã xoá tài khoản: hiện lại = chỉ mở cho người đã mua (hidden, không bán),
        đang mở sẵn → owner_deleted. Trả trạng thái thật sau khi đổi."""
        with self.db._tx() as c:
            row = self.get(sheet_id, include_hidden=True)
            if status == "public" and c.execute("SELECT 1 FROM users WHERE id = ? AND pw_hash = ?",
                                                (row["user_id"], DELETED_PW)).fetchone():
                if self.open_to_buyers(row):
                    raise LicenseError("owner_deleted", 409)
                c.execute("UPDATE sheets SET status = 'hidden', reviewed = ?, updated_at = ? WHERE id = ?",
                          (AUTO_HIDDEN, int(time.time()), row["id"]))
                return "hidden"
            c.execute("UPDATE sheets SET status = ?, updated_at = ? WHERE id = ?", (status, int(time.time()),
                                                                                 int(sheet_id)))
            if status == "hidden":
                c.execute("UPDATE sheets SET reviewed = 1 WHERE id = ?", (int(sheet_id),))
            if status == "public":  # đã duyệt: báo cáo sau này vẫn ghi (admin xem được) nhưng không tự ẩn nữa
                c.execute("UPDATE sheets SET reviewed = 1 WHERE id = ?", (int(sheet_id),))
                c.execute("DELETE FROM sheet_reports WHERE sheet_id = ?", (int(sheet_id),))
        return status

    def admin_delete(self, sheet_id: int) -> None:
        self.get(sheet_id, include_hidden=True)
        with self.db._tx() as c:
            c.execute("DELETE FROM sheets WHERE id = ?", (int(sheet_id),))

    def admin_comments(self, sheet_id: int | None = None, username: str | None = None, limit: int = 50) -> list:
        """Bình luận mới nhất (lọc theo bài / người viết) — kèm tên bài để chủ app biết ở đâu."""
        where, args = [], []
        if sheet_id is not None:
            where.append("c.sheet_id = ?")
            args.append(int(sheet_id))
        if username:
            where.append("u.username = ?")
            args.append(username)
        cond = ("WHERE " + " AND ".join(where)) if where else ""
        return self._c.execute("SELECT c.id, c.sheet_id, s.title, u.username, c.body, c.created_at "
                               "FROM sheet_comments c JOIN users u ON u.id = c.user_id "
                               f"JOIN sheets s ON s.id = c.sheet_id {cond} ORDER BY c.id DESC LIMIT ?",
                               args + [int(limit)]).fetchall()

    def admin_delete_comment(self, comment_id: int) -> None:
        with self.db._tx() as c:
            if not c.execute("DELETE FROM sheet_comments WHERE id = ?", (int(comment_id),)).rowcount:
                raise LicenseError("no_such_comment", 404)


# ------------------------------------------------------------------ API

class CommunityApi:
    """Các route /api/community/... — license_server chuyển request vào đây."""

    def __init__(self, db: LicenseDB):
        self.db = db
        self.store = CommunityStore(db)
        self.market = None  # market.MarketStore — license_server gắn vào sau (giá sheet, hồ sơ creator)

    def _price(self, user_id: int, value):
        return self.market.check_price(user_id, value) if self.market is not None else 0

    def get(self, route: str, query: str) -> tuple[dict | list, str | None]:
        """GET → (dữ liệu, tên file tải về hoặc None). Lỗi → LicenseError."""
        qs = {k: v[0] for k, v in parse_qs(query or "", keep_blank_values=True).items()}
        if route == "/api/community/sheets":
            try:
                page = int(qs.get("page") or 1)
            except ValueError:
                page = 1
            return self.store.search(qs.get("q", "")[:100], qs.get("sort", "new"), page,
                                     qs.get("uploader", "")[:32], qs.get("category", ""),
                                     qs.get("difficulty", ""), qs.get("price", "")), None
        if route == "/api/community/stats":
            return self.store.stats(), None
        if route == "/api/community/requests":
            return self.store.requests(qs.get("status", "open"), qs.get("sort", "top"), qs.get("q", "")[:100],
                                       qs.get("page") or 1), None
        m = re.fullmatch(r"/api/community/requests/(\d{1,9})", route)
        if m:
            return {"request": self.store._request(self.store._get_request(m.group(1)))}, None
        m = re.fullmatch(r"/api/community/creators/([A-Za-z0-9_.\-]{1,32})", route)
        if m:
            creator = self.store.creator(m.group(1))
            if self.market is not None:
                user = self.db.find_user(creator["username"])
                creator["profile"] = self.market.public_profile(user["id"]) if user else None
            return {"creator": creator}, None
        m = re.fullmatch(r"/api/community/sheets/(\d{1,9})/comments", route)
        if m:
            return self.store.comments(m.group(1), qs.get("before") or None), None
        m = re.fullmatch(r"/api/community/sheets/(\d{1,9})/preview", route)
        if m:  # nghe thử ngoài danh sách (Khám phá / Chợ): vài giây đầu của bài, thời gian tính lại từ 0
            import market
            meta, events = self.store.detail(m.group(1))
            if meta["price"] and not meta["preview_ok"]:
                raise LicenseError("preview_off", 403)
            clip = market.preview_events(events)
            start = clip[0][0] if clip else 0.0
            clip = [[round(t - start, 4), k, d] for t, k, d in clip]
            return {"id": meta["id"], "key_layout": KEY_LAYOUT, "events": clip,
                    "seconds": market.PREVIEW_SECONDS}, None
        m = re.fullmatch(r"/api/community/sheets/(\d{1,9})(/file)?", route)
        if m:
            meta, events = self.store.detail(m.group(1))
            if meta["price"]:  # sheet bán: nghe thử / tập vài giây đầu, tải đủ qua /api/market/file
                if m.group(2):
                    raise LicenseError("payment_required", 402)
                import market
                clip = market.preview_events(events) if meta["preview_ok"] else []
                return {"sheet": meta, "key_layout": KEY_LAYOUT, "events": clip, "preview": True}, None
            if not m.group(2):
                return {"sheet": meta, "key_layout": KEY_LAYOUT, "events": events}, None
            self.store.count_download(meta["id"])
            if qs.get("format") == "skystudio":
                return skystudio_sheet(meta, events), f"{meta['title']}.skystudio.json"
            return app_sheet(meta, events), f"{meta['title']}.json"
        raise LicenseError("not_found", 404)

    def post(self, route: str, body: dict) -> dict:
        s = self.store
        if route == "/api/community/upload":
            user = self.db.user_for_token(body.get("token"))
            price = self._price(user["id"], body.get("price"))
            return {"sheet": s.upload(user["id"], body.get("title"), body.get("artist"),
                                      body.get("description"), body.get("content"), body.get("category"),
                                      price=price, preview=body.get("preview") is True)}
        if route == "/api/community/edit":
            user = self.db.user_for_token(body.get("token"))
            price = self._price(user["id"], body.get("price")) if "price" in body else None
            preview = body.get("preview") is True if "preview" in body else None
            return {"sheet": s.edit(user["id"], body.get("id"), body.get("title"), body.get("artist"),
                                    body.get("description"), body.get("category"), price, preview)}
        if route == "/api/community/delete":
            user = self.db.user_for_token(body.get("token"))
            s.delete_own(user["id"], body.get("id"))
            return {}
        if route == "/api/community/mine":
            user = self.db.user_for_token(body.get("token"))
            return {"username": user["username"], "items": s.by_user(user["id"])}
        if route == "/api/community/like":
            voter, uid = voter_for(self.db, body)
            return s.like(voter, uid, body.get("id"), bool(body.get("like", True)))
        if route == "/api/community/liked":
            voter, _uid = voter_for(self.db, body)
            return {"ids": s.liked(voter, body.get("ids"))}
        if route == "/api/community/rate":
            user = self.db.user_for_token(body.get("token"))
            return s.rate(user["id"], body.get("id"), body.get("stars"))
        if route == "/api/community/rated":
            user = self.db.user_for_token(body.get("token"))
            return {"ratings": s.my_ratings(user["id"], body.get("ids"))}
        if route == "/api/community/comment":
            user = self.db.user_for_token(body.get("token"))
            return {"comment": s.add_comment(user["id"], body.get("id"), body.get("body"))}
        if route == "/api/community/comment-delete":
            user = self.db.user_for_token(body.get("token"))
            s.delete_comment(user["id"], body.get("id"))
            return {}
        if route == "/api/community/report":
            voter, uid = voter_for(self.db, body)
            s.report(voter, uid, body.get("id"), body.get("reason"), body.get("note"))
            return {}
        if route == "/api/community/favorites":
            voter, _uid = voter_for(self.db, body)
            return s.favorites(voter, body.get("page") or 1)
        if route == "/api/community/request-new":
            user = self.db.user_for_token(body.get("token"))
            return {"request": s.add_request(user["id"], body.get("title"), body.get("artist"), body.get("note"))}
        if route == "/api/community/request-vote":
            user = self.db.user_for_token(body.get("token"))
            return s.vote_request(user["id"], body.get("id"), bool(body.get("vote", True)))
        if route == "/api/community/request-voted":
            user = self.db.user_for_token(body.get("token"))
            return {"ids": s.my_votes(user["id"], body.get("ids"))}
        if route == "/api/community/request-fill":
            user = self.db.user_for_token(body.get("token"))
            return {"request": s.fill_request(user["id"], body.get("id"), body.get("sheet_id"))}
        if route == "/api/community/request-delete":
            user = self.db.user_for_token(body.get("token"))
            s.delete_request(user["id"], body.get("id"))
            return {}
        raise LicenseError("not_found", 404)

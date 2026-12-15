"""
bug_reports.py
--------------
Báo lỗi từ app và trang web: mô tả + ảnh / video đính kèm. KHÔNG cần đăng nhập (người không mở nổi app vẫn báo
được qua web); đang đăng nhập thì báo lỗi gắn với tài khoản để chủ app liên hệ lại.

Gửi theo 2 bước, để mô tả không mất khi mạng rớt giữa lúc tải video lên:
    POST /api/bug-report        {description, contact, source: app|web, area: app|web, app_version, system, token?}
                                  (source = gửi từ đâu, area = lỗi ở đâu: người không mở được app báo qua web)
                                → {id, upload_key}
    POST /api/bug-report/file   thân = nội dung file (nhị phân, không base64), header X-Report-Id, X-Upload-Key,
                                X-File-Name (percent-encode) → {files}
upload_key chỉ dùng được UPLOAD_WINDOW giây, chỉ để thêm file vào đúng báo lỗi đó (không đọc lại được gì); máy chủ
chỉ lưu bản băm. Khoá nằm ở header, không nằm trên đường dẫn → không lọt vào nhật ký truy cập.

File đính kèm: ghi thẳng ra đĩa theo từng khúc (không nạp cả video vào RAM), loại file xác định bằng chữ ký đầu file,
tên do máy chủ đặt. Chỉ trang admin xem được, qua đường dẫn ký có hạn (file_ticket) gắn với IP của admin.

Thời gian giữ (PRIVACY.md — đổi thì sửa cả 2 bản + sky_web/site/docs.js): KEEP_DAYS ngày từ lúc gửi, hoặc
KEEP_DONE_DAYS ngày sau khi đánh dấu đã xử lý. prune() chạy định kỳ trong license_server.main().
"""

import hashlib
import hmac
import os
import secrets
import shutil
import sqlite3
import time
from pathlib import Path

from license_db import LicenseDB, LicenseError

KEEP_DAYS = 180
KEEP_DONE_DAYS = 30
UPLOAD_WINDOW = 2 * 3600              # giây được thêm file sau khi gửi mô tả (mạng chậm, video lớn)
MIN_DESCRIPTION, MAX_DESCRIPTION = 10, 4000
MAX_CONTACT = 200
MAX_FILES = 5
MAX_IMAGE = 10 * 1024 * 1024
MAX_VIDEO = 90 * 1024 * 1024          # Cloudflare chặn yêu cầu > 100 MB
MAX_REPORT_BYTES = 150 * 1024 * 1024  # tổng file của 1 báo lỗi
MAX_TOTAL_BYTES = 5 * 1024 ** 3       # tổng mọi báo lỗi đang giữ (ổ đĩa home server)
MIN_FREE_BYTES = 2 * 1024 ** 3        # ổ đĩa còn ít hơn chừng này thì thôi nhận file
CHUNK = 256 * 1024
TICKET_SECONDS = 30 * 60
PAGE = 20
STATUSES = ("open", "done")
MIME = {"jpg": "image/jpeg", "png": "image/png", "webp": "image/webp", "gif": "image/gif",
        "mp4": "video/mp4", "mov": "video/quicktime", "webm": "video/webm", "mkv": "video/x-matroska",
        "avi": "video/x-msvideo"}
IMAGE_EXTS = ("jpg", "png", "webp", "gif")
# "Nhãn" ftyp của ảnh HEIC / AVIF (cùng khuôn với MP4 nhưng không phải video; trình duyệt admin không mở được HEIC)
_FTYP_IMAGES = (b"heic", b"heix", b"heim", b"heis", b"hevc", b"hevx", b"mif1", b"msf1", b"avif", b"avis")

SCHEMA = """
CREATE TABLE IF NOT EXISTS bug_reports (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id      INTEGER REFERENCES users(id) ON DELETE CASCADE,   -- NULL: gửi khi chưa đăng nhập
    source       TEXT NOT NULL,
    area         TEXT NOT NULL,
    description  TEXT NOT NULL,
    contact      TEXT NOT NULL DEFAULT '',
    app_version  TEXT NOT NULL DEFAULT '',
    system       TEXT NOT NULL DEFAULT '',
    status       TEXT NOT NULL DEFAULT 'open',
    upload_hash  TEXT NOT NULL,
    created_at   INTEGER NOT NULL,
    done_at      INTEGER
);
CREATE INDEX IF NOT EXISTS idx_bug_reports_status ON bug_reports(status, id);
CREATE TABLE IF NOT EXISTS bug_files (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    report_id  INTEGER NOT NULL REFERENCES bug_reports(id) ON DELETE CASCADE,
    name       TEXT NOT NULL UNIQUE,      -- tên trên đĩa, máy chủ đặt
    label      TEXT NOT NULL DEFAULT '',  -- tên gốc, chỉ để hiện
    ext        TEXT NOT NULL,
    size       INTEGER NOT NULL,
    created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_bug_files_report ON bug_files(report_id);
"""


def sniff(head: bytes) -> str | None:
    """Đuôi file theo chữ ký đầu file (None = không phải ảnh / video nhận được). Không tin tên file khách gửi."""
    if head.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if head[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    if head[:4] == b"RIFF":
        return {b"WEBP": "webp", b"AVI ": "avi"}.get(head[8:12])
    if head[4:8] == b"ftyp":
        brand = head[8:12]
        if brand in _FTYP_IMAGES:
            return None
        return "mov" if brand == b"qt  " else "mp4"
    if head[4:8] in (b"moov", b"mdat", b"wide"):  # QuickTime kiểu cũ, không có ftyp
        return "mov"
    if head.startswith(b"\x1a\x45\xdf\xa3"):
        return "webm" if b"webm" in head[:64] else "mkv"
    return None


def _text(value, limit: int) -> str:
    """Chuỗi khách gửi: bỏ ký tự điều khiển (trừ xuống dòng, tab), cắt độ dài."""
    if not isinstance(value, str):
        return ""
    value = value.replace("\r\n", "\n").replace("\r", "\n")
    return "".join(ch for ch in value if ch in "\n\t" or ch.isprintable()).strip()[:limit]


def _line(value, limit: int) -> str:
    return " ".join(_text(value, limit * 2).split())[:limit]


def _sha(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


class BugReportStore:
    def __init__(self, db: LicenseDB, files_dir: Path, clock=time.time):
        self.db = db
        self.dir = Path(files_dir)
        self.clock = clock
        self._secret = secrets.token_bytes(32)  # ký đường dẫn xem file; khởi động lại máy chủ = đường dẫn cũ hết hạn
        with db._lock:
            db._conn.executescript(SCHEMA)

    @property
    def _c(self):
        return self.db._conn

    # ------------------------------------------------------------ khách gửi

    def create(self, body: dict) -> dict:
        description = _text(body.get("description"), MAX_DESCRIPTION)
        if len(description) < MIN_DESCRIPTION:
            raise LicenseError("bug_too_short")
        source = body.get("source")
        if source not in ("app", "web"):
            raise LicenseError("bad_request")
        area = body.get("area") if body.get("area") in ("app", "web") else source
        # Phiên hết hạn / không có → vẫn nhận, coi như người chưa đăng nhập
        user_id = self.db.session_user_id(body.get("token")) if body.get("token") else None
        key = secrets.token_urlsafe(24)
        with self.db._tx() as c:
            cur = c.execute("INSERT INTO bug_reports (user_id, source, area, description, contact, app_version, system, "
                            "upload_hash, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                            (user_id, source, area, description, _line(body.get("contact"), MAX_CONTACT),
                             _line(body.get("app_version"), 40), _line(body.get("system"), 300), _sha(key),
                             int(self.clock())))
        return {"id": cur.lastrowid, "upload_key": key}

    def _open_for_upload(self, report_id, key) -> int:
        try:
            rid = int(report_id)
        except (TypeError, ValueError):
            raise LicenseError("bug_upload_denied", 403) from None
        if not 0 < rid < 2 ** 31:
            raise LicenseError("bug_upload_denied", 403)
        row = self._c.execute("SELECT upload_hash, created_at FROM bug_reports WHERE id = ?", (rid,)).fetchone()
        ok = hmac.compare_digest(row["upload_hash"] if row else "0" * 64, _sha(key if isinstance(key, str) else ""))
        if not row or not ok or self.clock() - row["created_at"] > UPLOAD_WINDOW:
            raise LicenseError("bug_upload_denied", 403)
        return rid

    def _check_room(self, c, report_id: int, size: int) -> None:
        n, used = c.execute("SELECT COUNT(*), COALESCE(SUM(size), 0) FROM bug_files WHERE report_id = ?",
                            (report_id,)).fetchone()
        if n >= MAX_FILES:
            raise LicenseError("bug_too_many_files")
        if used + size > MAX_REPORT_BYTES:
            raise LicenseError("bug_file_too_large", 413)
        total = c.execute("SELECT COALESCE(SUM(size), 0) FROM bug_files").fetchone()[0]
        if total + size > MAX_TOTAL_BYTES:
            raise LicenseError("bug_storage_full", 507)

    def add_file(self, report_id, key, label: str, stream, length: int) -> dict:
        """Đọc đúng `length` byte từ stream ghi ra đĩa. Lỗi giữa chừng thì không để lại file."""
        rid = self._open_for_upload(report_id, key)
        if length < 100:
            raise LicenseError("bug_bad_file")
        if length > MAX_VIDEO:
            raise LicenseError("bug_file_too_large", 413)
        self._check_room(self._c, rid, length)
        self.dir.mkdir(parents=True, exist_ok=True)
        if shutil.disk_usage(self.dir).free - length < MIN_FREE_BYTES:
            raise LicenseError("bug_storage_full", 507)
        head = _read_exact(stream, min(64, length))
        ext = sniff(head)
        if ext is None:
            raise LicenseError("bug_bad_file")
        if ext in IMAGE_EXTS and length > MAX_IMAGE:
            raise LicenseError("bug_file_too_large", 413)
        name = f"{rid}-{secrets.token_hex(12)}.{ext}"
        part, final = self.dir / (name + ".part"), self.dir / name
        try:
            with open(part, "wb") as f:
                f.write(head)
                left = length - len(head)
                while left > 0:
                    chunk = _read_exact(stream, min(CHUNK, left))
                    f.write(chunk)
                    left -= len(chunk)
            os.replace(part, final)
            with self.db._tx() as c:
                self._check_room(c, rid, length)  # kiểm lại: có thể gửi nhiều file cùng lúc
                c.execute("INSERT INTO bug_files (report_id, name, label, ext, size, created_at) "
                          "VALUES (?, ?, ?, ?, ?, ?)",
                          (rid, name, _line(label, 120), ext, length, int(self.clock())))
                count = c.execute("SELECT COUNT(*) FROM bug_files WHERE report_id = ?", (rid,)).fetchone()[0]
        except sqlite3.IntegrityError:  # báo lỗi vừa bị xoá trong lúc đang tải lên
            self._unlink(part, final)
            raise LicenseError("bug_upload_denied", 403) from None
        except BaseException:
            self._unlink(part, final)
            raise
        return {"files": count}

    @staticmethod
    def _unlink(*paths) -> None:
        for path in paths:
            try:
                Path(path).unlink()
            except OSError:
                pass

    # ------------------------------------------------------------ chủ app

    def open_count(self) -> int:
        return self._c.execute("SELECT COUNT(*) FROM bug_reports WHERE status = 'open'").fetchone()[0]

    def listing(self, status: str = "open", page: int = 1) -> dict:
        cond, args = ("WHERE b.status = ?", [status]) if status in STATUSES else ("", [])
        total = self._c.execute(f"SELECT COUNT(*) FROM bug_reports b {cond}", args).fetchone()[0]
        pages = max(1, -(-total // PAGE))
        page = min(max(page if isinstance(page, int) and not isinstance(page, bool) else 1, 1), pages)
        rows = self._c.execute(
            "SELECT b.id, b.source, b.area, b.description, b.contact, b.app_version, b.system, b.status, b.created_at, "
            f"b.done_at, u.username, u.email FROM bug_reports b LEFT JOIN users u ON u.id = b.user_id {cond} "
            "ORDER BY b.id DESC LIMIT ? OFFSET ?", args + [PAGE, (page - 1) * PAGE]).fetchall()
        return {"items": [{**dict(r), "files": self.files(r["id"])} for r in rows],
                "page": page, "pages": pages, "total": total}

    def get(self, report_id: int) -> dict:
        row = self._c.execute("SELECT b.id, b.source, b.area, b.description, b.contact, b.app_version, b.system, b.status, "
                              "b.created_at, b.done_at, u.username, u.email FROM bug_reports b "
                              "LEFT JOIN users u ON u.id = b.user_id WHERE b.id = ?", (report_id,)).fetchone()
        if not row:
            raise LicenseError("no_such_bug", 404)
        return {**dict(row), "files": self.files(report_id)}

    def files(self, report_id: int) -> list:
        rows = self._c.execute("SELECT id, name, label, ext, size FROM bug_files WHERE report_id = ? ORDER BY id",
                               (report_id,)).fetchall()
        return [{"id": r["id"], "name": r["name"], "label": r["label"], "size": r["size"], "mime": MIME[r["ext"]],
                 "kind": "image" if r["ext"] in IMAGE_EXTS else "video"} for r in rows]

    def set_status(self, report_id: int, status: str) -> None:
        if status not in STATUSES:
            raise LicenseError("bad_request")
        with self.db._tx() as c:
            done_at = int(self.clock()) if status == "done" else None
            if not c.execute("UPDATE bug_reports SET status = ?, done_at = ? WHERE id = ?",
                             (status, done_at, report_id)).rowcount:
                raise LicenseError("no_such_bug", 404)

    def delete(self, report_id: int) -> int:
        """Xoá báo lỗi + file đính kèm. Trả về số file đã xoá."""
        with self.db._tx() as c:
            names = [r["name"] for r in c.execute("SELECT name FROM bug_files WHERE report_id = ?", (report_id,))]
            if not c.execute("DELETE FROM bug_reports WHERE id = ?", (report_id,)).rowcount:
                raise LicenseError("no_such_bug", 404)
        self.remove_files(names)
        return len(names)

    def remove_files(self, names) -> None:
        for name in names:
            if name and os.path.basename(name) == name:
                self._unlink(self.dir / name)

    def prune(self) -> int:
        """Xoá báo lỗi hết hạn giữ + file không còn trong DB (tải dở, tài khoản đã xoá). Trả về số báo lỗi đã xoá."""
        now = int(self.clock())
        old = [r["id"] for r in self._c.execute(
            "SELECT id FROM bug_reports WHERE created_at < ? OR (status = 'done' AND done_at < ?)",
            (now - KEEP_DAYS * 86400, now - KEEP_DONE_DAYS * 86400)).fetchall()]
        for rid in old:
            try:
                self.delete(rid)
            except LicenseError:
                pass  # vừa bị xoá ở nơi khác
        if self.dir.is_dir():
            known = {r["name"] for r in self._c.execute("SELECT name FROM bug_files").fetchall()}
            for path in self.dir.iterdir():
                try:  # chừa file đang tải lên / vừa ghi xong chưa kịp vào DB
                    if path.name not in known and path.is_file() and now - path.stat().st_mtime > UPLOAD_WINDOW:
                        path.unlink()
                except OSError:
                    pass
        return len(old)

    # ------------------------------------------------------------ xem file (trang admin)

    def _sign(self, file_id: int, exp: int, ip: str) -> str:
        return hmac.new(self._secret, f"{file_id}|{exp}|{ip}".encode("utf-8"), hashlib.sha256).hexdigest()[:40]

    def file_ticket(self, file_id: int, ip: str) -> str:
        """Phần cuối của /api/bug-file/<vé>: thẻ <img> / <video> không gửi được phiên admin trong body nên dùng vé."""
        exp = int(self.clock()) + TICKET_SECONDS
        return f"{file_id}.{exp}.{self._sign(file_id, exp, ip)}"

    def open_ticket(self, ticket: str, ip: str) -> dict | None:
        """Vé → {path, mime, name, size}; vé sai / hết hạn / IP khác / file đã xoá → None."""
        parts = ticket.split(".")
        if len(parts) != 3 or not all(p.isascii() and p.isdigit() and len(p) <= 12 for p in parts[:2]):
            return None
        file_id, exp = int(parts[0]), int(parts[1])
        if not hmac.compare_digest(self._sign(file_id, exp, ip).encode(), parts[2].encode("utf-8")) \
                or exp < self.clock():
            return None
        row = self._c.execute("SELECT name, ext, size FROM bug_files WHERE id = ?", (file_id,)).fetchone()
        if not row:
            return None
        return {"path": self.dir / row["name"], "mime": MIME[row["ext"]], "name": f"bug-{row['name']}",
                "size": row["size"]}


def _read_exact(stream, size: int) -> bytes:
    data = stream.read(size)
    if not data or len(data) < size:
        raise ConnectionResetError("khách ngắt kết nối giữa chừng")
    return data


def parse_range(header: str | None, size: int) -> tuple[int, int] | None:
    """Range: bytes=a-b → (a, b) kể cả b; không có / không hợp lệ → None (trả cả file). Safari cần Range mới phát video."""
    if not header or not header.startswith("bytes=") or "," in header or size <= 0:
        return None
    first, dash, last = header[6:].strip().partition("-")
    if not dash or not all(p == "" or (p.isascii() and p.isdigit() and len(p) < 16) for p in (first, last)):
        return None
    if first == "":
        if not last or int(last) == 0:
            return None
        return max(0, size - int(last)), size - 1
    start, end = int(first), min(int(last), size - 1) if last else size - 1
    return (start, end) if start <= end else None

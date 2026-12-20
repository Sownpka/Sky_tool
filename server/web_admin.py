"""
web_admin.py
------------
API cho trang quản trị trên web (sky_web: #/admin): kiểm duyệt cộng đồng, duyệt nâng cấp / cấp lại máy,
số liệu tổng quan và đăng nhiều sheet một lúc (không tính giới hạn đăng bài / ngày).

Bảo mật — phải qua CẢ HAI lớp:
  1. Đăng nhập tài khoản thường trên web (token phiên), và tài khoản phải có trong data/web_admins.json.
  2. Nhập mã admin riêng của tài khoản đó. Mã do `admin.py web-admin-add <tài_khoản>` tạo ngẫu nhiên, chỉ hiện
     1 lần; máy chủ chỉ lưu bản băm scrypt và gắn với id tài khoản (xoá tài khoản rồi đăng ký lại đúng tên
     cũng không dùng được mã cũ).
  → được một phiên admin (admin_token) chỉ nằm trong RAM: hết hạn sau SESSION_IDLE giây không dùng hoặc
    SESSION_MAX giây kể từ lúc vào, gắn với IP lúc vào, khởi động lại máy chủ = đăng xuất hết.
  Mỗi request gửi cả token + admin_token; máy chủ kiểm lại tài khoản còn trong danh sách, chưa bị khoá.
  Nhập sai mã MAX_FAILS lần trong FAIL_WINDOW → tài khoản bị chặn vào trang admin LOCK_SECONDS (cộng thêm giới
  hạn theo IP ở license_server.RATE_LIMITS). Mọi lần vào / nhập sai / thao tác ghi vào data/admin_audit.log.
  Chưa ai trong danh sách → mọi route /api/admin/... trả 404 như không tồn tại.

API (POST, JSON; trừ login, mọi route cần {token, admin_token}):
    /api/admin/login          {token, key}                     → {admin_token, username, idle, max}
    /api/admin/logout         {}                               → {}
    /api/admin/overview       {}                               → {users, sheets, community, pending}
    /api/admin/sheets         {status, reported, q, page}      → {items, page, pages, total}
    /api/admin/sheet-reports  {id}                             → {items: [{user, reason, note, created_at}]}
    /api/admin/sheet-status   {id, status: public|hidden|removed} → {status: trạng thái thật sau khi đổi}
    /api/admin/sheet-delete   {id}                             → {}
    /api/admin/comments       {sheet_id, user}                 → {items}
    /api/admin/comment-delete {id}                             → {}
    /api/admin/requests       {}                               → {items}
    /api/admin/request-delete {id}                             → {}
    /api/admin/devices        {}                               → {items}  (xin cấp lại máy đang chờ)
    /api/admin/device-approve {username, device}               → {device}
    /api/admin/device-reject  {username, device}               → {}
    /api/admin/upgrades       {}                               → {items}  (nâng cấp đang chờ)
    /api/admin/upgrade-image  {id}                             → {image: "data:image/...;base64,..."}
    /api/admin/upgrade-approve {username, id, note}            → {device}
    /api/admin/upgrade-reject {username, id, reason}           → {}
    /api/admin/upload         {title, artist, description, category, content} → {sheet}
Báo lỗi (bug_reports.py):
    /api/admin/bug-reports    {status: open|done|"", page}     → {items: [{…, files: [{url, kind, mime, label, size}]}],
                                                                 page, pages, total}
    /api/admin/bug-status     {id, status: open|done}          → {}
    /api/admin/bug-delete     {id}                             → {files}  (xoá cả ảnh / video đính kèm)
Chợ sheet (market.py):
    /api/admin/creators       {status: pending|approved|rejected|revoked|""} → {items}  (hồ sơ creator)
    /api/admin/creator-decide {username, status: approved|rejected|revoked, reason} → {}
    /api/admin/market-orders  {status: attention|pending|held|disputed|released|paid_out|refund|refunded|""} → {items}
    /api/admin/market-paid    {id, note}                       → {result}  (đã đối chiếu sao kê: đơn nhận đủ tiền)
    /api/admin/market-resolve {id, action: release|refund|reopen|refunded|reject_claim, note} → {}
    /api/admin/payouts        {}                               → {items}  (tiền chờ trả, gộp theo creator)
    /api/admin/payout         {username, ids, note}            → {id, total}  (đã chuyển tiền cho creator)
    /api/admin/market-payments {}                              → {items}  (tiền vào chưa khớp: thiếu / trả trùng)
    /api/admin/market-payment-resolve {id, note}               → {}
"""

import base64
import hmac
import json
import math
import secrets
import sys
import threading
import time
from pathlib import Path

import community
from license_db import LicenseDB, LicenseError, hash_password, sha256, verify_password

SESSION_IDLE = 30 * 60          # phiên admin hết hạn sau 30 phút không thao tác
SESSION_MAX = 4 * 3600          # và tối đa 4 giờ kể từ lúc nhập mã
MAX_SESSIONS = 20
MAX_FAILS = 5                   # nhập sai mã bấy nhiêu lần trong FAIL_WINDOW → chặn LOCK_SECONDS
FAIL_WINDOW = 15 * 60
LOCK_SECONDS = 15 * 60
ADMIN_PAGE = 50
MAX_LIST = 200
SHEET_STATUSES = ("public", "hidden", "removed")
IMAGE_MIME = {"jpg": "image/jpeg", "png": "image/png"}


# ------------------------------------------------------------------ danh sách admin (admin.py quản lý)

def load_admins(path: Path) -> dict:
    """{tên viết thường: {"user_id", "hash", "created_at"}}. File hỏng / không có → {} (tắt trang admin)."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {k: v for k, v in data.items()
            if isinstance(v, dict) and isinstance(v.get("user_id"), int) and isinstance(v.get("hash"), str)}


def _save_admins(path: Path, admins: dict) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(admins, ensure_ascii=False, indent=1), encoding="utf-8")
    try:
        tmp.chmod(0o600)
    except OSError:
        pass
    tmp.replace(path)


def add_admin(path: Path, db: LicenseDB, username: str) -> str:
    """Thêm (hoặc đổi mã) admin web cho tài khoản. Trả về mã mới — chỉ hiện 1 lần, máy chủ chỉ giữ bản băm."""
    user = db.find_user(username)
    if not user:
        raise LicenseError("no_such_user", 404)
    key = secrets.token_urlsafe(24)
    admins = load_admins(path)
    admins[user["username"].lower()] = {"user_id": user["id"], "hash": hash_password(key),
                                        "created_at": int(time.time())}
    _save_admins(path, admins)
    return key


def remove_admin(path: Path, username: str) -> bool:
    admins = load_admins(path)
    if admins.pop((username or "").lower(), None) is None:
        return False
    _save_admins(path, admins)
    return True


# ------------------------------------------------------------------ API

def _int(value) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not (0 < value < 2 ** 31):
        raise LicenseError("bad_request")
    return value


def _str(value, limit: int = 200) -> str:
    return value.strip()[:limit] if isinstance(value, str) else ""


class AdminApi:
    def __init__(self, db: LicenseDB, store: community.CommunityStore, admins_path: Path, audit_path: Path,
                 payments_dir: Path, clock=time.time, market_store=None, bugs=None):
        self.db = db
        self.store = store
        self.market = market_store
        self.bugs = bugs
        self.admins_path = Path(admins_path)
        self.audit_path = Path(audit_path)
        self.payments_dir = Path(payments_dir)
        self.clock = clock
        self._sessions: dict[str, dict] = {}     # sha256(admin_token) → {user_id, username, ip, start, seen}
        self._fails: dict[int, list] = {}        # user_id → [thời điểm nhập sai]
        self._locked: dict[int, float] = {}      # user_id → chặn tới lúc
        self._lock = threading.Lock()
        self._dummy = hash_password(secrets.token_hex(8))  # chạy scrypt cả khi không phải admin (thời gian như nhau)

    @property
    def _c(self):
        return self.db._conn

    # ------------------------------------------------------------ nhật ký

    def audit(self, ip: str, user: str, action: str, **detail) -> None:
        line = {"t": int(self.clock()), "ip": ip, "user": user, "action": action, **detail}
        try:
            self.audit_path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.audit_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(line, ensure_ascii=False) + "\n")
        except OSError as exc:
            print(f"[web_admin] không ghi được nhật ký: {exc}", file=sys.stderr)

    # ------------------------------------------------------------ đăng nhập / phiên

    def _login(self, body: dict, ip: str) -> dict:
        user = self.db.user_for_token(body.get("token"))
        now = self.clock()
        uid = user["id"]
        with self._lock:
            if self._locked.get(uid, 0) > now:
                self.audit(ip, user["username"], "login_locked")
                raise LicenseError("admin_locked", 429)
        entry = load_admins(self.admins_path).get(user["username"].lower())
        is_admin = bool(entry) and entry["user_id"] == uid
        key = body.get("key")
        ok = verify_password(key if isinstance(key, str) else "", entry["hash"] if is_admin else self._dummy)
        if not (is_admin and ok):
            with self._lock:
                fails = [t for t in self._fails.get(uid, []) if now - t < FAIL_WINDOW] + [now]
                self._fails[uid] = fails
                if len(fails) >= MAX_FAILS:
                    self._locked[uid] = now + LOCK_SECONDS
                    self._fails.pop(uid, None)
            self.audit(ip, user["username"], "login_fail")
            raise LicenseError("admin_denied", 403)
        token = secrets.token_urlsafe(32)
        with self._lock:
            self._fails.pop(uid, None)
            for k in [k for k, s in self._sessions.items() if self._expired(s, now)]:
                del self._sessions[k]
            while len(self._sessions) >= MAX_SESSIONS:  # bỏ phiên cũ nhất
                del self._sessions[min(self._sessions, key=lambda k: self._sessions[k]["start"])]
            self._sessions[sha256(token)] = {"user_id": uid, "username": user["username"], "ip": ip,
                                             "start": now, "seen": now}
        self.audit(ip, user["username"], "login")
        return {"admin_token": token, "username": user["username"], "idle": SESSION_IDLE, "max": SESSION_MAX}

    @staticmethod
    def _expired(sess: dict, now: float) -> bool:
        return now - sess["seen"] > SESSION_IDLE or now - sess["start"] > SESSION_MAX

    def _session(self, body: dict, ip: str) -> dict:
        token = body.get("admin_token")
        if not isinstance(token, str) or not token:
            raise LicenseError("admin_session", 401)
        key = sha256(token)
        now = self.clock()
        with self._lock:
            sess = self._sessions.get(key)
            if not sess or self._expired(sess, now) or not hmac.compare_digest(sess["ip"], ip):
                self._sessions.pop(key, None)
                raise LicenseError("admin_session", 401)
        try:
            user = self.db.user_for_token(body.get("token"))
        except LicenseError:
            with self._lock:
                self._sessions.pop(key, None)
            raise
        entry = load_admins(self.admins_path).get(user["username"].lower())
        if user["id"] != sess["user_id"] or not entry or entry["user_id"] != user["id"]:
            with self._lock:
                self._sessions.pop(key, None)
            raise LicenseError("admin_session", 401)
        with self._lock:
            sess["seen"] = now
        return {**sess, "key": key}

    # ------------------------------------------------------------ đọc

    def overview(self) -> dict:
        c, now = self._c, int(self.clock())
        users = c.execute("SELECT COUNT(*) AS n, COALESCE(SUM(created_at > ?), 0) AS week, "
                          "COALESCE(SUM(disabled), 0) AS disabled FROM users", (now - 7 * 86400,)).fetchone()
        by_status = {r["status"]: r["n"] for r in
                     c.execute("SELECT status, COUNT(*) AS n FROM sheets GROUP BY status").fetchall()}
        sheets = c.execute("SELECT COALESCE(SUM(created_at > ?), 0) AS day, COALESCE(SUM(downloads), 0) AS dl "
                           "FROM sheets", (now - 86400,)).fetchone()
        reported = c.execute("SELECT COUNT(DISTINCT sheet_id) FROM sheet_reports r JOIN sheets s ON s.id = r.sheet_id "
                             "WHERE s.status != 'removed'").fetchone()[0]
        comments = c.execute("SELECT COUNT(*) AS n, COALESCE(SUM(created_at > ?), 0) AS day FROM sheet_comments",
                             (now - 86400,)).fetchone()
        open_requests = c.execute(f"SELECT COUNT(*) FROM sheet_requests q WHERE NOT {community._FILLED}").fetchone()[0]
        return {
            "users": {"total": users["n"], "week": users["week"], "disabled": users["disabled"]},
            "sheets": {"public": by_status.get("public", 0), "hidden": by_status.get("hidden", 0),
                       "removed": by_status.get("removed", 0), "day": sheets["day"], "downloads": sheets["dl"]},
            "community": {"reported": reported, "comments": comments["n"], "comments_day": comments["day"],
                          "open_requests": open_requests},
            "pending": {"devices": len(self.db.pending_requests()), "upgrades": len(self.db.pending_upgrades()),
                        "bugs": self.bugs.open_count() if self.bugs is not None else 0},
            "market": self.market.overview() if self.market is not None else None,
        }

    def sheets(self, status="", reported=False, q="", page=1) -> dict:
        where, args = [], []
        if status in SHEET_STATUSES:
            where.append("s.status = ?")
            args.append(status)
        if reported:
            where.append("EXISTS (SELECT 1 FROM sheet_reports r WHERE r.sheet_id = s.id)")
        for word in community._like_words(_str(q, 100)):
            where.append("s.search LIKE ? ESCAPE '\\'")
            args.append(word)
        cond = ("WHERE " + " AND ".join(where)) if where else ""
        total = self._c.execute(f"SELECT COUNT(*) FROM sheets s {cond}", args).fetchone()[0]
        pages = max(1, math.ceil(total / ADMIN_PAGE))
        page = min(max(page if isinstance(page, int) and not isinstance(page, bool) else 1, 1), pages)
        order = "reports DESC, s.id DESC" if reported else "s.id DESC"
        rows = self._c.execute(
            f"SELECT s.id, s.title, s.artist, s.status, s.reviewed = 1 AS reviewed, s.notes, s.downloads, "
            f"s.created_at, u.username AS uploader, {community._LIKES} AS likes, "
            f"(SELECT COUNT(*) FROM sheet_reports r WHERE r.sheet_id = s.id) AS reports "
            f"FROM sheets s JOIN users u ON u.id = s.user_id {cond} ORDER BY {order} LIMIT ? OFFSET ?",
            args + [ADMIN_PAGE, (page - 1) * ADMIN_PAGE]).fetchall()
        return {"items": [dict(r) for r in rows], "page": page, "pages": pages, "total": total}

    def reports(self, sheet_id: int) -> list:
        rows = self._c.execute("SELECT u.username AS user, r.reason, r.note, r.created_at FROM sheet_reports r "
                               "LEFT JOIN users u ON u.id = r.user_id WHERE r.sheet_id = ? ORDER BY r.id",
                               (sheet_id,)).fetchall()
        return [dict(r) for r in rows]

    def upgrade_image(self, upgrade_id: int) -> str:
        row = self._c.execute("SELECT image FROM upgrades WHERE id = ? AND status = 'pending'",
                              (upgrade_id,)).fetchone()
        if not row:
            raise LicenseError("no_pending_upgrade", 404)
        name = row["image"] or ""
        ext = name.rsplit(".", 1)[-1].lower()
        if Path(name).name != name or ext not in IMAGE_MIME:
            raise LicenseError("not_found", 404)
        try:
            raw = (self.payments_dir / name).read_bytes()
        except OSError:
            raise LicenseError("not_found", 404) from None
        return f"data:{IMAGE_MIME[ext]};base64," + base64.b64encode(raw).decode()

    # ------------------------------------------------------------ định tuyến

    def handle(self, route: str, body: dict, ip: str) -> dict:
        if not load_admins(self.admins_path):
            raise LicenseError("not_found", 404)
        if route == "/api/admin/login":
            return self._login(body, ip)
        sess = self._session(body, ip)
        who = sess["username"]
        s, db = self.store, self.db

        if route == "/api/admin/logout":
            with self._lock:
                self._sessions.pop(sess["key"], None)
            self.audit(ip, who, "logout")
            return {}
        if route == "/api/admin/overview":
            return self.overview()
        if route == "/api/admin/sheets":
            return self.sheets(body.get("status") or "", bool(body.get("reported")), body.get("q"),
                               body.get("page") or 1)
        if route == "/api/admin/sheet-reports":
            return {"items": self.reports(_int(body.get("id")))}
        if route == "/api/admin/sheet-status":
            sheet_id, status = _int(body.get("id")), body.get("status")
            if status not in SHEET_STATUSES:
                raise LicenseError("bad_request")
            status = s.admin_set_status(sheet_id, status)
            self.audit(ip, who, "sheet_status", id=sheet_id, status=status)
            return {"status": status}
        if route == "/api/admin/sheet-delete":
            sheet_id = _int(body.get("id"))
            s.admin_delete(sheet_id)
            self.audit(ip, who, "sheet_delete", id=sheet_id)
            return {}
        if route == "/api/admin/comments":
            sheet_id = body.get("sheet_id")
            rows = s.admin_comments(_int(sheet_id) if sheet_id else None, _str(body.get("user"), 32) or None,
                                    MAX_LIST)
            return {"items": [{"id": r["id"], "sheet_id": r["sheet_id"], "title": r["title"], "user": r["username"],
                               "body": r["body"], "created_at": r["created_at"]} for r in rows]}
        if route == "/api/admin/comment-delete":
            comment_id = _int(body.get("id"))
            s.admin_delete_comment(comment_id)
            self.audit(ip, who, "comment_delete", id=comment_id)
            return {}
        if route == "/api/admin/requests":
            return {"items": [s._request(r) for r in s.admin_requests(MAX_LIST)]}
        if route == "/api/admin/request-delete":
            request_id = _int(body.get("id"))
            s.admin_delete_request(request_id)
            self.audit(ip, who, "request_delete", id=request_id)
            return {}
        if route == "/api/admin/devices":
            return {"items": [dict(r) for r in db.pending_requests()]}
        if route == "/api/admin/device-approve":
            username, device = _str(body.get("username"), 32), _str(body.get("device"), 64)
            if not username or not device:
                raise LicenseError("bad_request")
            device = db.approve_request(username, "", device)
            self.audit(ip, who, "device_approve", target=username, device=device)
            return {"device": device}
        if route == "/api/admin/device-reject":
            username, device = _str(body.get("username"), 32), _str(body.get("device"), 64)
            if not username or not device:
                raise LicenseError("bad_request")
            db.reject_request(username, device)
            self.audit(ip, who, "device_reject", target=username, device=device)
            return {}
        if route == "/api/admin/upgrades":
            return {"items": [{"id": r["id"], "username": r["username"], "device_id": r["device_id"],
                               "note": r["note"], "created_at": r["created_at"],
                               "transfer_content": "SKY" + r["order_code"] if r["order_code"]
                               else f"SKY {r['username']}"} for r in db.pending_upgrades()]}
        if route == "/api/admin/upgrade-image":
            return {"image": self.upgrade_image(_int(body.get("id")))}
        if route == "/api/admin/upgrade-approve":
            username, upgrade_id = _str(body.get("username"), 32), _int(body.get("id"))
            device = db.approve_upgrade(username, _str(body.get("note")), upgrade_id)
            self.audit(ip, who, "upgrade_approve", target=username, id=upgrade_id)
            return {"device": device}
        if route == "/api/admin/upgrade-reject":
            username, upgrade_id = _str(body.get("username"), 32), _int(body.get("id"))
            db.reject_upgrade(username, _str(body.get("reason")), upgrade_id)
            self.audit(ip, who, "upgrade_reject", target=username, id=upgrade_id)
            return {}
        if route.startswith("/api/admin/bug-") and self.bugs is not None:
            return self._bugs(route[len("/api/admin/"):], body, ip, who)
        if route == "/api/admin/upload":
            sheet = s.upload(sess["user_id"], body.get("title"), body.get("artist"), body.get("description"),
                             body.get("content"), body.get("category"), limit=False)
            self.audit(ip, who, "upload", id=sheet["id"])
            return {"sheet": sheet}
        if route.startswith("/api/admin/") and self.market is not None:
            return self._market(route[len("/api/admin/"):], body, ip, who)
        raise LicenseError("not_found", 404)

    def _bugs(self, name: str, body: dict, ip: str, who: str) -> dict:
        if name == "bug-reports":
            status = body.get("status")
            out = self.bugs.listing(status if isinstance(status, str) else "open", body.get("page") or 1)
            for item in out["items"]:
                for f in item["files"]:
                    del f["name"]
                    f["url"] = "/api/bug-file/" + self.bugs.file_ticket(f["id"], ip)
            return out
        report_id = _int(body.get("id"))
        if name == "bug-status":
            self.bugs.set_status(report_id, body.get("status"))
            self.audit(ip, who, "bug_status", id=report_id, status=body.get("status"))
            return {}
        if name == "bug-delete":
            files = self.bugs.delete(report_id)
            self.audit(ip, who, "bug_delete", id=report_id)
            return {"files": files}
        raise LicenseError("not_found", 404)

    def _market(self, name: str, body: dict, ip: str, who: str) -> dict:
        m = self.market
        if name == "creators":
            status = body.get("status")
            return {"items": m.creator_list(status if isinstance(status, str) else "pending")}
        if name == "creator-decide":
            username, status = _str(body.get("username"), 32), body.get("status")
            if not username:
                raise LicenseError("bad_request")
            m.decide_creator(username, status, _str(body.get("reason"), 500))
            self.audit(ip, who, "creator_" + str(status), target=username)
            return {}
        if name == "market-orders":
            status = body.get("status")
            return {"items": m.admin_orders(status if isinstance(status, str) else "")}
        if name == "market-paid":
            order_id = _int(body.get("id"))
            result = m.admin_mark_paid(order_id, _str(body.get("note")))
            self.audit(ip, who, "market_paid", id=order_id, result=result)
            return {"result": result}
        if name == "market-resolve":
            order_id, action = _int(body.get("id")), body.get("action")
            if action not in ("release", "refund", "reopen", "refunded", "reject_claim"):
                raise LicenseError("bad_request")
            m.admin_resolve(order_id, action, _str(body.get("note")))
            self.audit(ip, who, "market_" + action, id=order_id)
            return {}
        if name == "payouts":
            return {"items": m.payouts_due()}
        if name == "payout":
            username = _str(body.get("username"), 32)
            res = m.admin_payout(username, body.get("ids"), _str(body.get("note")))
            self.audit(ip, who, "payout", target=username, id=res["id"], total=res["total"])
            return res
        if name == "market-payments":
            return {"items": m.admin_payments()}
        if name == "market-payment-resolve":
            pay_id = _int(body.get("id"))
            m.admin_payment_resolve(pay_id, _str(body.get("note")))
            self.audit(ip, who, "market_payment_resolve", id=pay_id)
            return {}
        raise LicenseError("not_found", 404)

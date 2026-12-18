"""
license_server.py
-----------------
Máy chủ license cho Sky Auto Player: tài khoản (đăng nhập bằng Google — google_auth.py) và kích hoạt code
mở khoá (Convert + Sửa nốt). Chỉ dùng thư viện chuẩn Python + `cryptography` (ký phiếu Ed25519).

Chạy (trên home server):
    python admin.py init                      # lần đầu: tạo khoá ký, in public key cho app
    python license_server.py --port 8787      # mặc định chỉ nghe 127.0.0.1

Đưa ra Internet qua reverse proxy có HTTPS (Cloudflare Tunnel, Caddy, nginx) — app từ chối gửi
phiên đăng nhập qua http:// trừ khi máy chủ là localhost. Xem server/README.md.

Đăng nhập bằng Google (google_auth.py — luồng chi tiết ở đầu file đó; cấu hình data/google_oauth.json):
    GET  /auth/google/start?client=web|app&challenge=<c>[&port=<cổng app>]  → chuyển sang Google
    GET  /auth/google/callback  (Google gọi về)  → /#/login?ticket=… (web) | http://127.0.0.1:<cổng>/callback?ticket=…
    POST /api/auth/google          {ticket, verifier, device_id}
         → {token, username, licensed, lease, …}  hoặc  {need_account: true, link, email, suggested}
    POST /api/auth/google-register {link, username, device_id}            → {token, username, licensed, lease, …}
    POST /api/auth/google-link     {link, username, password, device_id}  → như trên (gắn Google vào tài khoản cũ,
                                                                             mật khẩu cũ chỉ dùng đúng lần này)
    /api/register, /api/login (tên + mật khẩu) đã tắt → 410 google_only.
API (POST, JSON):
    /api/status    {token, device_id}                    → {username, licensed, lease}
    /api/activate  {token, code, device_id}              → {username, licensed: true, lease}
    /api/request_device {token, device_id, note}         → {username, licensed, lease, request}
                   (xin cấp lại cho thiết bị này — chủ app duyệt bằng `admin.py approve`)
    /api/upgrade   {token, device_id, image (base64 JPEG/PNG ≤ 3 MB), note}
                                                         → {username, licensed, lease, request, upgrade, payment}
                   (nâng cấp vĩnh viễn: gửi ảnh chuyển khoản — chủ app duyệt bằng `admin.py upgrade-approve`)
Mọi phản hồi trạng thái có thêm "request": yêu cầu cấp lại gần nhất của thiết bị (đang chờ / bị từ chối),
"upgrade": yêu cầu nâng cấp gần nhất của tài khoản, và khi chưa mở khoá thì "payment": thông tin chuyển khoản
lấy từ data/payment.json (xem server/README.md), null nếu chưa cấu hình. "payment" gồm bank, account_number,
account_name, amount, content (= mã đơn riêng của tài khoản + máy, vd "SKYAB2C3D4E"), "qr" (chuỗi VietQR, ""
nếu chưa đặt bank_bin) và "auto" (true = đã bật webhook SePay, tiền về là tự mở khoá — xem payments.py).
    /api/logout    {token}                               → {}
    /api/logout-all {token}                              → {sessions: số phiên đã xoá}  («Đăng xuất mọi máy»,
                   xoá cả phiên đang gửi)
Phiên đăng nhập: hết hạn 30 ngày sau lúc đăng nhập, hoặc sau 14 ngày không dùng (license_db.SESSION_*).
Từ 2026-12-11 app miễn phí (App.free_tools, mặc định bật): /api/status trả licensed + lease cho mọi tài khoản đã
đăng nhập trên máy hợp lệ, /api/upgrade luôn trả already_unlocked. Phần code / nâng cấp còn lại cho test luồng cũ.
    /api/pay/sepay  webhook SePay (header "Authorization: Apikey <sepay_api_key>")  → {"success": true, result}
Lỗi: HTTP 4xx + {"ok": false, "error": "<mã>"}.

Cập nhật app (GET, xem releases.py — phát hành bằng `admin.py release`):
    /api/update                → {"ok": true, "update": {payload, sig} | null}  (bản tin ký Ed25519)
    /api/donate                → {"ok": true, "donate": {bank, account_number, account_name, content, qr, message,
                                  links}} — trang Ủng hộ (payments.donate_info); chưa cấu hình → 404 donate_unavailable
    /api/omr                   → {"ok": true, "pack": {payload, sig} | null}  (gói đọc ảnh / PDF, "t": "omr")
    /api/sounds                → {"ok": true, "pack": {payload, sig} | null}  (gói tiếng nhạc cụ, "t": "sounds")
    /download/<tên file>       → file trong data/releases/ (chỉ tên đúng mẫu releases.FILE_RE / OMR_ / SOUNDS_FILE_RE)

Thư viện sheet cộng đồng (community.py — tài khoản dùng chung):
    GET  /api/community/sheets?q=&sort=new|top|rated|downloads|comments|old|az|easy|hard&page=&uploader=
         &category=<community.CATEGORIES>&difficulty=easy|normal|hard|extreme  → {items, page, pages, total}
    GET  /api/community/stats                     → {sheets, creators, downloads, rating, ratings, categories, open_requests}
    GET  /api/community/creators/<tên>            → {creator: {username, joined, sheets, downloads, likes, rating}}
    GET  /api/community/requests?status=open|done|all&sort=top|new&q=&page=  → {items, page, pages, total}
    POST /api/community/favorites {token, page}                             → {items, page, pages, total} (bài đã thích)
    POST /api/community/request-new    {token, title, artist, note}        → {request}
    POST /api/community/request-vote   {token, id, vote}                   → {id, voted, votes}
    POST /api/community/request-voted  {token, ids}                        → {ids}
    POST /api/community/request-fill   {token, id, sheet_id (0 = bỏ gắn)}  → {request}
    POST /api/community/request-delete {token, id}                         → {}  (người yêu cầu)
    GET  /api/community/sheets/<id>               → {sheet, key_layout, events}  (nghe thử, không tính lượt tải)
    GET  /api/community/sheets/<id>/file[?format=skystudio]  → file sheet tải về (tính 1 lượt tải)
    POST /api/community/upload {token, title, artist, description, category, content}  → {sheet}
    POST /api/community/edit   {token, id, title, artist, description, category}       → {sheet}
    POST /api/community/delete {token, id} · /api/community/mine {token}     → {username, items}
    POST /api/community/like   {token, id, like}                             → {id, liked, likes}
    POST /api/community/liked  {token, ids}                                  → {ids}
    POST /api/community/report {token, id, reason: wrong|spam|copyright|other, note} → {}
    GET  /api/community/sheets/<id>/comments[?before=<số bình luận>]  → {items: [{id, user, body, created_at}], more}
    POST /api/community/comment        {token, id, body}                    → {comment}
    POST /api/community/comment-delete {token, id: số bình luận}            → {}  (người viết hoặc người đăng bài)
    POST /api/community/rate   {token, id, stars: 1..5 | 0 = bỏ}            → {id, stars, rating, ratings}
    POST /api/community/rated  {token, ids}                                 → {ratings: {"<id>": sao}}
Chợ sheet (market.py — creator, bán sheet, thưởng xin sheet, tiền giữ trung gian; mọi route cần token):
    POST /api/market/me                                 → {creator, purchased, tools, payments, package_price, limits}
    POST /api/market/apply {display_name, bio, links, samples}  → {creator}  (nộp hồ sơ creator, admin duyệt)
    POST /api/market/bank  {bank_bin, bank_name, account_number, account_name}  → {creator}
    POST /api/market/buy {sheet_id} · buy-package {} · bounty {request_id, amount}  → {order} (kèm "payment": QR)
    POST /api/market/order {id} · orders {} · sales {}   → {order} · {items} · {items, totals}
    POST /api/market/claim|confirm {id} · dispute {id, reason, refund_info} · cancel {id, refund_info}  → {order}
    POST /api/market/bounty-submit {request_id, sheet_id}  → {request}  (creator nộp sheet cho lời xin có thưởng)
    POST /api/market/owned {ids} → {ids} · sheet {id} → {sheet, events} · file {id, format} → {filename, data}
    POST /api/market/convert {file: base64 ≤ 2 MB (MIDI / MusicXML / .mxl / .eop), name, inspect, track, root, speed,
                              bpm, melody_only, accomp, compress_gaps}
                                                        → {kind, tracks, title, events, summary}  (web_convert.py, cần gói)
    POST /api/market/vault-list {q} · vault-get {id} · vault-save {id?, title, artist, source, events} · vault-delete {id}
                                                        (kho sheet riêng của mỗi tài khoản, chỉ chủ kho thấy)
    Sheet có giá: GET /api/community/sheets/<id> chỉ trả market.PREVIEW_SECONDS giây đầu ("preview": true),
    GET .../file → 402 payment_required (người đã mua tải qua /api/market/file).
Trang web cộng đồng (repo riêng sky_web/site — xem find_web_dir): GET /  và  /static/<file>.
Ảnh trên web (media.py, phục vụ từ máy chủ này nên CSP vẫn img-src 'self'):
    GET /api/avatar/<tên>  → ảnh đại diện Google (tải lúc đăng nhập)    GET /api/cover/<id sheet>  → ảnh bìa tự tìm
    GET /api/cover-find?t=<tên bài>&a=<nghệ sĩ>  → ảnh bìa theo tên (bài trong máy của app, không có trên máy chủ)
    Chưa có ảnh → 404 (web / app hiện ô chữ cái).
Báo lỗi (bug_reports.py — không cần đăng nhập):
    POST /api/bug-report {description, contact, source, app_version, system, token?}  → {id, upload_key}
    POST /api/bug-report/file   (thân = file ảnh / video; header X-Report-Id, X-Upload-Key, X-File-Name) → {files}
    GET  /api/bug-file/<vé>     → ảnh / video đính kèm, chỉ trang admin có vé (hạn 30 phút, gắn IP)
Trang quản trị trên web (#/admin): POST /api/admin/... — xem web_admin.py (tài khoản trong data/web_admins.json
+ mã admin riêng, `admin.py web-admin-add`).
"""

import argparse
import base64
import binascii
import json
import os
import re
import secrets
import shutil
import sys
import threading
import time
from collections import defaultdict, deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote

from cryptography.hazmat.primitives import serialization

import bug_reports
import community
import google_auth
import media
import market
import payments
import releases
import web_admin
from license_db import ORDER_PREFIX, USERNAME_RE, LicenseDB, LicenseError, make_lease, valid_device_id

DATA_DIR = Path(os.environ.get("SKY_LICENSE_DATA", Path(__file__).resolve().parent / "data"))
DB_PATH = DATA_DIR / "licenses.db"
KEY_PATH = DATA_DIR / "signing_key.pem"
LEASE_DAYS = float(os.environ.get("SKY_LEASE_DAYS", "3"))  # app dùng offline tối đa bấy nhiêu ngày
PAYMENTS_DIR = DATA_DIR / "payments"   # ảnh chuyển khoản khách gửi lên
PAYMENT_PATH = DATA_DIR / "payment.json"  # thông tin tài khoản nhận tiền (chủ app tự điền)
RELEASES_DIR = DATA_DIR / "releases"      # file cài đặt các bản cập nhật
UPDATE_PATH = DATA_DIR / "update.json"    # bản tin cập nhật đang phát hành (admin.py release)
OMR_PATH = DATA_DIR / "omr.json"          # bản tin gói đọc ảnh / PDF (admin.py omr-release)
SOUNDS_PATH = DATA_DIR / "sounds.json"    # bản tin gói tiếng nhạc cụ (admin.py sounds-release)
ADMINS_PATH = DATA_DIR / "web_admins.json"  # admin trang web + bản băm mã admin (admin.py web-admin-add)
AUDIT_PATH = DATA_DIR / "admin_audit.log"   # nhật ký thao tác trên trang admin
GOOGLE_PATH = DATA_DIR / "google_oauth.json"  # client OAuth Google (google_oauth.example.json)
AVATARS_DIR = DATA_DIR / "avatars"  # ảnh đại diện Google, tải lúc đăng nhập (media.py)
COVERS_DIR = DATA_DIR / "covers"
BUGS_DIR = DATA_DIR / "bug_reports"  # ảnh / video đính kèm báo lỗi (bug_reports.py, tự xoá khi hết hạn giữ)
COVER_FIND_MAX = 120  # ký tự tối đa của tên bài / nghệ sĩ khi tìm ảnh theo tên
COVER_SWEEP = 30 * 60  # giây giữa 2 lần quét tìm sẵn ảnh bìa    # ảnh bìa bài hát máy chủ tự tìm (media.py)
MAX_BODY = 4096
BUG_FILE_ROUTE = "/api/bug-report/file"  # thân nhị phân, đọc theo luồng (không qua json.loads)
UPLOAD_STALL_SECONDS = 60  # đang tải file lên mà đứng im bấy lâu thì ngắt
MAX_IMAGE = 3 * 1024 * 1024  # ảnh sau khi giải base64; app đã thu nhỏ + nén JPEG trước khi gửi
MAX_UPLOAD_BODY = MAX_IMAGE * 4 // 3 + 8192
# Route nhận body lớn → giới hạn riêng + mã lỗi khi vượt
BODY_LIMITS = {"/api/upgrade": (MAX_UPLOAD_BODY, "image_too_large"),
               "/api/community/upload": (community.MAX_BODY, "sheet_too_large"),
               "/api/admin/upload": (community.MAX_BODY, "sheet_too_large"),
               "/api/pay/sepay": (16384, "bad_request"),
               "/api/bug-report": (32768, "request_too_large"),
               "/api/market/apply": (16384, "bad_request"),
               "/api/market/convert": (2_800_000, "file_too_large"),
               "/api/market/vault-save": (3_000_000, "sheet_too_large")}


def find_web_dir() -> Path:
    """
    Thư mục trang web cộng đồng (tĩnh — mã nguồn ở repo riêng sky_web, thư mục site/). Tìm theo thứ tự:
      1. biến môi trường SKY_WEB_DIR
      2. web/ cạnh file này — bản triển khai trên home server (~/server/sky-license/app/web/)
      3. sky_web/site nằm cạnh repo sky_tool — máy dev (D:\\my_project\\minh_tao\\sky_web)
    Không thấy đâu thì trả web/ (trang web trả 404, API vẫn chạy).
    """
    env = os.environ.get("SKY_WEB_DIR")
    if env:
        return Path(env).resolve()
    here = Path(__file__).resolve().parent
    for cand in (here / "web", here.parent.parent / "sky_web" / "site"):
        if (cand / "index.html").is_file():
            return cand
    return here / "web"


WEB_DIR = find_web_dir()   # trang web cộng đồng (tĩnh)
# Tên miền chính của trang web (vd sky.hxnos.com). Đặt rồi thì mở trang chủ ở tên miền khác (license.hxnos.com)
# được chuyển hướng 301 sang đây; API và /static/ vẫn chạy ở mọi tên miền (app đã phát hành gọi license.hxnos.com).
WEB_HOST = os.environ.get("SKY_WEB_HOST", "").strip().lower()
STATIC_RE = re.compile(r"^[a-z0-9_\-]{1,40}\.(js|css|svg|png|ico|webmanifest)$")
# Tiếng mẫu nhạc cụ cho nghe thử trên web: sounds/<nhạc cụ>/<số nốt>.mp3 (thư mục con duy nhất được phục vụ)
SOUND_RE = re.compile(r"^sounds/[a-z0-9_]{1,24}/[0-9]{1,2}\.mp3$")
STATIC_TYPES = {"js": "text/javascript; charset=utf-8", "css": "text/css; charset=utf-8",
                "svg": "image/svg+xml", "png": "image/png", "ico": "image/x-icon",
                "webmanifest": "application/manifest+json", "mp3": "audio/mpeg"}
# Trang web chỉ chạy script / style của chính nó, không nhúng được vào trang khác
WEB_HEADERS = {
    "Content-Security-Policy": "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
                               "connect-src 'self'; media-src 'self'; object-src 'none'; base-uri 'none'; "
                               "form-action 'self'; frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "X-Frame-Options": "DENY",
}
# Ngôn ngữ mặc định của web theo nước: sau Cloudflare (--trust-proxy), index.html được ghi mã nước của header
# CF-IPCountry vào <meta name="sky-country">, app.js đọc ngay lúc tải (VN → tiếng Việt, nước khác → tiếng Anh).
# Không lưu lại ở đâu. XX = không rõ, T1 = Tor → để trống (app.js theo ngôn ngữ trình duyệt).
WEB_COUNTRY_TAG = b'<meta name="sky-country" content="">'
COUNTRY_RE = re.compile(r"^[A-Z]{2}$")
IMAGE_TYPES = ((b"\xff\xd8\xff", "jpg"), (b"\x89PNG\r\n\x1a\n", "png"))

# Giới hạn số lần gọi mỗi RATE_WINDOW giây. Route cần đăng nhập (ACCOUNT_ROUTES): con số dưới đây tính THEO TÀI
# KHOẢN, còn theo IP được nới × SHARED_IP_FACTOR — nhiều người dùng chung 1 IP (mạng di động CGNAT, ký túc xá, quán
# net) không chặn lẫn nhau. Route còn lại (đăng nhập, kích hoạt code, tải file, ảnh...) chỉ tính theo IP.
RATE_WINDOW = 600  # giây
SHARED_IP_FACTOR = 10
RATE_LIMITS = {"/api/login": 20, "/api/register": 5, "/api/activate": 10, "/api/request_device": 5,
               "/api/status": 240, "/api/logout": 60, "/api/logout-all": 10,
               "/auth/google": 30, "/api/auth/google": 30, "/api/auth/google-register": 10,
               "/api/auth/google-link": 10, "/api/avatar": 1200, "/api/cover": 1200,
               "/api/cover-find": 300,  # tìm theo tên bất kỳ → gọi Deezer/iTunes: chặt hơn
               "/api/upgrade": 5, "/api/pay/sepay": 600, "/api/update": 120, "/api/omr": 30,
               "/api/sounds": 30, "/download": 10,
               "/api/donate": 120,
               "/api/bug-report": 10, BUG_FILE_ROUTE: 40, "/api/bug-file": 1200,
               "/api/community/upload": 10, "/api/community/edit": 30, "/api/community/delete": 30,
               "/api/community/like": 120, "/api/community/liked": 120, "/api/community/report": 20,
               "/api/community/mine": 60, "/api/community/get": 600, "/api/community/file": 120,
               "/api/community/comment": 30, "/api/community/comment-delete": 60, "/api/community/rate": 120,
               "/api/community/rated": 120, "/api/community/comments": 600, "/api/community/favorites": 60,
               "/api/community/request-new": 10, "/api/community/request-vote": 120,
               "/api/community/request-voted": 120, "/api/community/request-fill": 30,
               "/api/community/request-delete": 30,
               # chợ sheet (market.py): đọc rộng, tạo đơn / nộp hồ sơ chặt hơn
               **{f"/api/market/{r}": 120 for r in ("me", "order", "orders", "sales", "owned", "sheet")},
               **{f"/api/market/{r}": 30 for r in ("bank", "claim", "confirm", "dispute", "cancel", "bounty-submit",
                                                   "file")},
               **{f"/api/market/{r}": 10 for r in ("apply", "buy", "buy-package", "bounty")},
               "/api/market/convert": 120,
               **{f"/api/market/vault-{r}": 300 for r in ("list", "get", "save", "delete")},
               # trang admin: vào (nhập mã) chặt; các route khác đã cần phiên admin, để rộng cho đăng hàng loạt
               "/api/admin/login": 10,
               **{f"/api/admin/{r}": 600 for r in (
                   "logout", "overview", "sheets", "sheet-reports", "sheet-status", "sheet-delete", "comments",
                   "comment-delete", "requests", "request-delete", "devices", "device-approve", "device-reject",
                   "upgrades", "upgrade-image", "upgrade-approve", "upgrade-reject", "upload", "creators",
                   "creator-decide", "market-orders", "market-paid", "market-resolve", "payouts", "payout",
                   "market-payments", "market-payment-resolve", "bug-reports", "bug-status", "bug-delete")}}
# Route POST xác định người gọi bằng body["token"] (phiên đăng nhập). Không gồm: dò code / gửi yêu cầu (activate,
# request_device, upgrade — giữ chặt theo IP), vào trang admin (/api/admin/login: dò mã admin) và webhook.
ACCOUNT_ROUTES = frozenset(
    r for r in RATE_LIMITS
    if r in ("/api/status", "/api/logout", "/api/logout-all")
    or r.startswith(("/api/market/", "/api/community/", "/api/admin/")) and r != "/api/admin/login"
) - {"/api/community/get", "/api/community/file", "/api/community/comments"}  # 3 route GET công khai


def load_signing_key(path: Path = KEY_PATH):
    if not path.exists():
        sys.exit(f"Chưa có khoá ký {path} — chạy `python admin.py init` trước.")
    return serialization.load_pem_private_key(path.read_bytes(), password=None)


class RateLimiter:
    """Cửa sổ trượt RATE_WINDOW giây. `who` = IP, hoặc "u:<mã tài khoản>" khi giới hạn theo tài khoản."""

    def __init__(self):
        self._hits: dict[tuple[str, str], deque] = defaultdict(deque)
        self._lock = threading.Lock()

    def allow(self, who: str, route: str, factor: int = 1) -> bool:
        limit = RATE_LIMITS.get(route)
        if not limit:
            return True
        limit *= factor
        now = time.monotonic()
        with self._lock:
            q = self._hits[(who, route)]
            while q and now - q[0] > RATE_WINDOW:
                q.popleft()
            if len(q) >= limit:
                return False
            q.append(now)
            if len(self._hits) > 20000:  # dọn IP / tài khoản không gọi trong cả cửa sổ
                for key in [k for k, v in self._hits.items() if not v or now - v[-1] > RATE_WINDOW]:
                    del self._hits[key]
            return True

    def allow_ip(self, ip: str, route: str) -> bool:
        """Giới hạn theo IP: route cần đăng nhập được nới (đã có giới hạn theo tài khoản phía sau)."""
        return self.allow(ip, route, SHARED_IP_FACTOR if route in ACCOUNT_ROUTES else 1)

    def allow_account(self, user_id: int | None, route: str) -> bool:
        """Giới hạn theo tài khoản (token hợp lệ). Không có tài khoản → máy chủ sẽ trả not_logged_in, cho qua."""
        if user_id is None or route not in ACCOUNT_ROUTES:
            return True
        return self.allow(f"u:{user_id}", route)


class App:
    """Logic từng route; tách khỏi HTTP handler để dễ test."""

    def __init__(self, db: LicenseDB, signing_key, lease_days: float = LEASE_DAYS,
                 payments_dir: Path = PAYMENTS_DIR, payment_path: Path = PAYMENT_PATH,
                 releases_dir: Path = RELEASES_DIR, update_path: Path = UPDATE_PATH, omr_path: Path = OMR_PATH,
                 admins_path: Path = ADMINS_PATH, audit_path: Path = AUDIT_PATH,
                 google: google_auth.GoogleAuth | None = None, free_tools: bool = True,
                 avatars_dir: Path = AVATARS_DIR, covers_dir: Path = COVERS_DIR, warm_covers: bool = False,
                 bugs_dir: Path = BUGS_DIR, sounds_path: Path = SOUNDS_PATH):
        self.db = db
        # Tìm sẵn ảnh bìa (bài mới đăng / sửa tên, và cả thư viện lúc khởi động — warm_up_covers). Chỉ main() bật:
        # test dựng App không gọi mạng ra ngoài
        self.warm_covers = warm_covers
        self.avatars = media.AvatarStore(avatars_dir)
        self.covers = media.CoverStore(covers_dir)
        # Từ 2026-12-11 Convert + Sửa nốt miễn phí: mọi tài khoản đăng nhập trên máy hợp lệ đều "licensed" →
        # bản app cũ (≤ 1.0.17, còn khoá) đăng nhập là tự mở khoá, không còn hiện mã QR mời trả tiền.
        # False = hành vi cũ (bán code / nâng cấp) — chỉ test luồng cũ dùng.
        self.free_tools = free_tools
        self.google = google or google_auth.GoogleAuth(GOOGLE_PATH)
        self.key = signing_key
        self.lease_days = lease_days
        self.payments_dir = Path(payments_dir)
        self.payment_path = Path(payment_path)
        self.releases_dir = Path(releases_dir)
        self.update_path = Path(update_path)
        self.omr_path = Path(omr_path)
        self.sounds_path = Path(sounds_path)
        self.community = community.CommunityApi(db) if db is not None else None  # test dựng App không DB
        self.market = market.MarketApi(db, self.community, self.payment_path) if db is not None else None
        if self.market is not None:
            self.community.market = self.market.store
        self.bugs = bug_reports.BugReportStore(db, bugs_dir) if db is not None else None
        self.admin = (web_admin.AdminApi(db, self.community.store, admins_path, audit_path, self.payments_dir,
                                         market_store=self.market.store, bugs=self.bugs)
                      if db is not None else None)

    def payment_info(self, user_id: int, username: str, device_id: str) -> dict | None:
        """Thông tin chuyển khoản hiện trong app. Đọc lại file mỗi lần để chủ app sửa không cần khởi động lại.
        Nội dung CK = mã đơn riêng của tài khoản trên máy này (webhook dò mã đó để tự mở khoá)."""
        data = payments.load_config(self.payment_path)
        if data is None:
            return None
        info = {k: str(data.get(k) or "").strip()[:100] for k in ("bank", "account_number", "account_name")}
        if not info["account_number"]:
            return None
        info["amount"] = payments.price(data)
        if valid_device_id(device_id):
            info["content"] = ORDER_PREFIX + self.db.payment_order(user_id, device_id)
        else:
            info["content"] = f"SKY {username}"  # không có mã máy → không tạo đơn, chủ app đối chiếu tay
        bin_code = payments.bank_bin(data)
        info["qr"] = payments.vietqr_payload(bin_code, info["account_number"], info["amount"], info["content"]) \
            if bin_code else ""
        info["auto"] = bool(payments.sepay_key(data)) and valid_device_id(device_id)
        return info

    def sepay_webhook(self, body: dict, headers) -> dict:
        """SePay báo có giao dịch → ghi lại, khớp mã đơn + đủ tiền thì mở khoá. Trả {"success": true} cho mọi
        giao dịch đã ghi nhận (kể cả không khớp) để SePay không gửi lại; sai khoá → 401."""
        cfg = payments.load_config(self.payment_path)
        key = payments.sepay_key(cfg)
        if not key:
            raise LicenseError("not_found", 404)  # chưa bật thanh toán tự động
        if not payments.check_sepay_auth(headers.get("Authorization") if headers else None, key):
            raise LicenseError("unauthorized", 401)
        tx = payments.parse_sepay(body)
        if tx is None:
            raise LicenseError("bad_request")
        if tx["id"] == "0":
            return {"success": True, "result": "test"}  # nút «Gửi thử» của SePay: dữ liệu mẫu, không ghi
        if tx["direction"] != "in" or not payments.same_account(cfg.get("account_number", ""), tx["account"]):
            return {"success": True, "result": "ignored"}  # tiền ra, hoặc tài khoản khác cùng gắn SePay
        # Đơn chợ sheet (nội dung có mã SKM…: mua sheet / thưởng xin sheet / gói mua trên web)
        res = (self.market.store.record_payment("sepay", tx["id"], tx["amount"], tx["content"], tx["reference"])
               if self.market is not None else None)
        if res is not None:
            sys.stderr.write(f"[pay] sepay #{tx['id']} {tx['amount']}đ → chợ {res['result']}\n")
            return {"success": True, "result": res["result"]}
        res = self.db.record_payment("sepay", tx["id"], tx["amount"], tx["content"], tx["reference"],
                                     payments.price(cfg))
        sys.stderr.write(f"[pay] sepay #{tx['id']} {tx['amount']}đ → {res['result']}"
                         f"{' (' + res['username'] + ')' if res['username'] else ''}\n")
        return {"success": True, "result": res["result"]}

    def _save_image(self, raw) -> str:
        """Kiểm ảnh (chỉ xem chữ ký đầu file JPEG/PNG, không giải mã ảnh) rồi lưu với tên do máy chủ đặt."""
        if not isinstance(raw, str) or not raw:
            raise LicenseError("bad_image")
        if len(raw) > MAX_UPLOAD_BODY:
            raise LicenseError("image_too_large", 413)
        try:
            data = base64.b64decode(raw, validate=True)
        except (binascii.Error, ValueError):
            raise LicenseError("bad_image") from None
        if len(data) > MAX_IMAGE:
            raise LicenseError("image_too_large", 413)
        ext = next((e for magic, e in IMAGE_TYPES if data.startswith(magic)), None)
        if not ext or len(data) < 100:
            raise LicenseError("bad_image")
        self.payments_dir.mkdir(parents=True, exist_ok=True)
        name = time.strftime("%Y%m%d-%H%M%S") + f"-{secrets.token_hex(6)}.{ext}"
        (self.payments_dir / name).write_bytes(data)
        return name

    def _remove_image(self, name: str | None):
        if name and Path(name).name == name:
            try:
                (self.payments_dir / name).unlink()
            except OSError:
                pass

    def _state(self, user_id: int, username: str, device_id: str, token: str | None = None) -> dict:
        licensed = valid_device_id(device_id) and (self.free_tools or self.db.is_licensed(user_id, device_id))
        if not licensed and valid_device_id(device_id) and self.db.claim_web_license(user_id, device_id):
            licensed = True  # gói mua trên web (market.py), app mở lần đầu bằng tài khoản này → gắn máy này
        out = {"username": username, "licensed": licensed,
               "lease": make_lease(self.key, username, device_id, self.lease_days) if licensed else None}
        out["request"] = None if licensed or not valid_device_id(device_id) else \
            self.db.latest_request(user_id, device_id)
        out["upgrade"] = None if licensed else self.db.latest_upgrade(user_id)
        # Đã mua (đang gắn máy khác) → không mời trả tiền lần nữa; app chỉ hiện «Xin cấp lại cho máy này»
        out["purchased"] = not licensed and self.db.has_device_license(user_id)
        out["payment"] = None if licensed or out["purchased"] else self.payment_info(user_id, username, device_id)
        if token:
            out["token"] = token
        return out

    def _google(self, route: str, body: dict, device_id: str) -> dict:
        """Đổi vé Google lấy phiên; Google chưa gắn tài khoản → mã `link` để tạo mới / gắn tài khoản cũ."""
        try:
            if route == "/api/auth/google":
                who = self.google.redeem(body.get("ticket"), body.get("verifier"))
                token = self.db.google_login(who["sub"], who["email"])
                if token is None:
                    suggested = self.db.free_username(google_auth.suggest_username(who["email"]))
                    return {"need_account": True, "link": self.google.new_link(who), "email": who["email"],
                            "suggested": suggested}
            elif route in ("/api/auth/google-register", "/api/auth/google-link"):
                link = body.get("link")
                who = self.google.link(link)
                if route == "/api/auth/google-register":
                    token = self.db.google_register(who["sub"], who["email"], body.get("username"))
                else:
                    token = self.db.google_link(who["sub"], who["email"], body.get("username"),
                                                body.get("password"))
                self.google.drop_link(link)
            else:
                raise LicenseError("not_found", 404)
        except google_auth.GoogleError as exc:
            raise LicenseError(exc.code, 401) from None
        user = self.db.user_for_token(token)
        self.avatars.save_async(user["id"], who.get("picture", ""))  # ảnh Google mới nhất làm avatar trên web
        return self._state(user["id"], user["username"], device_id, token)

    COVER_ROUTES = ("/api/community/upload", "/api/community/edit", "/api/admin/upload")

    def _cover_hint(self, out, route: str):
        """Bài vừa đăng / sửa tên → tìm sẵn ảnh bìa ngay (không chờ, không đổi kết quả trả về)."""
        if self.warm_covers and route in self.COVER_ROUTES and isinstance(out, dict) and \
                isinstance(out.get("sheet"), dict) and out["sheet"].get("status", "public") == "public":
            self.covers.prefetch([(out["sheet"].get("title"), out["sheet"].get("artist"))])
        return out

    def warm_up_covers(self) -> int:
        """Lúc khởi động: xếp hàng tìm ảnh bìa cho mọi bài công khai chưa tìm. Trả về số bài đã xếp."""
        if self.community is None:
            return 0
        with self.db._lock:
            rows = self.db._conn.execute("SELECT title, artist FROM sheets WHERE status = 'public' "
                                         "ORDER BY id DESC").fetchall()
        return self.covers.prefetch((r["title"], r["artist"]) for r in rows)

    def avatar(self, username: str) -> tuple[bytes, str] | None:
        """GET /api/avatar/<tên> → ảnh đại diện (tài khoản bị khoá / chưa có ảnh → None)."""
        if not USERNAME_RE.match(username or "") or self.db is None:
            return None
        with self.db._lock:  # trang tải hàng chục ảnh cùng lúc → đọc DB tuần tự (1 kết nối sqlite dùng chung)
            user = self.db.find_user(username)
        if not user or user["disabled"]:
            return None
        return self.avatars.get(user["id"])

    def cover(self, sheet_id: str) -> tuple[bytes, str] | None:
        """GET /api/cover/<id> → ảnh bìa tự tìm theo tên bài + nghệ sĩ của sheet công khai."""
        if self.community is None or not sheet_id.isdigit():
            return None
        try:
            with self.db._lock:  # như avatar(): nhiều yêu cầu ảnh cùng lúc
                row = self.community.store.get(sheet_id)
                title, artist = row["title"], row["artist"] or ""
        except LicenseError:
            return None
        return self._cover_of(title, artist)  # có thể chờ tìm ảnh vài giây: ngoài khoá

    def cover_find(self, query: str) -> tuple[bytes, str] | None:
        """GET /api/cover-find?t=&a= → ảnh bìa theo tên bài (thư viện trong máy của app)."""
        q = parse_qs(query, max_num_fields=4)
        title = (q.get("t") or [""])[0].strip()[:COVER_FIND_MAX]
        artist = (q.get("a") or [""])[0].strip()[:COVER_FIND_MAX]
        return self._cover_of(title, artist) if title else None

    def _cover_of(self, title: str, artist: str):
        """(bytes, kiểu) nếu có ảnh; "pending" nếu chưa tìm xong (đang tìm / lỗi mạng sẽ tìm lại); None nếu không có."""
        hit = self.covers.get(title, artist)
        if hit:
            return hit
        return "pending" if media.searchable(title, artist) and self.covers.cached(title, artist) is None else None

    def handle(self, route: str, body: dict, ip: str = "", headers=None) -> dict:
        if route == "/api/pay/sepay":
            return self.sepay_webhook(body, headers)
        if route.startswith("/api/admin/"):
            if self.admin is None:
                raise LicenseError("not_found", 404)
            return self._cover_hint(self.admin.handle(route, body, ip), route)
        if route.startswith("/api/market/"):
            if self.market is None:
                raise LicenseError("not_found", 404)
            return self.market.post(route, body)
        if route.startswith("/api/community/"):
            if self.community is None:
                raise LicenseError("not_found", 404)
            return self._cover_hint(self.community.post(route, body), route)
        if route == "/api/bug-report":
            if self.bugs is None:
                raise LicenseError("not_found", 404)
            return self.bugs.create(body)
        device_id = body.get("device_id") or ""
        if route in ("/api/register", "/api/login"):
            raise LicenseError("google_only", 410)  # chỉ còn đăng nhập bằng Google
        if route.startswith("/api/auth/google"):
            return self._google(route, body, device_id)
        if route == "/api/status":
            user = self.db.user_for_token(body.get("token"))
            return self._state(user["id"], user["username"], device_id)
        if route == "/api/activate":
            user = self.db.user_for_token(body.get("token"))
            self.db.activate(user["id"], body.get("code") or "", device_id)
            return self._state(user["id"], user["username"], device_id)
        if route == "/api/request_device":
            user = self.db.user_for_token(body.get("token"))
            self.db.request_device(user["id"], device_id, body.get("note") or "")
            return self._state(user["id"], user["username"], device_id)
        if route == "/api/upgrade":
            user = self.db.user_for_token(body.get("token"))
            if not valid_device_id(device_id):
                raise LicenseError("bad_device")
            if self.free_tools or self.db.is_licensed(user["id"], device_id):
                raise LicenseError("already_unlocked", 409)  # miễn phí: không nhận ảnh chuyển khoản nữa
            image = self._save_image(body.get("image"))
            try:
                replaced = self.db.submit_upgrade(user["id"], device_id, image, body.get("note") or "")
            except Exception:
                self._remove_image(image)
                raise
            self._remove_image(replaced)  # ảnh cũ chưa ai duyệt, đã được thay bằng ảnh mới
            return self._state(user["id"], user["username"], device_id)
        if route == "/api/logout":
            self.db.logout(body.get("token") or "")
            return {}
        if route == "/api/logout-all":
            return {"sessions": self.db.logout_all(body.get("token"))}
        raise LicenseError("not_found", 404)


def content_disposition(filename: str) -> str:
    """Tên file tải về: bản ASCII (trình duyệt cũ) + bản UTF-8 (tên tiếng Việt), bỏ ký tự cấm trong tên file."""
    from urllib.parse import quote
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', " ", filename).strip() or "sheet.json"
    stem, dot, ext = name.rpartition(".")
    stem = re.sub(r"[^A-Za-z0-9_\-]", "", community.fold(stem if dot else name).replace(" ", "_")) or "sheet"
    ascii_name = f"{stem}.{ext}" if dot and re.fullmatch(r"[A-Za-z0-9]{1,10}", ext) else stem + ".json"
    return f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(name)}"


class _CountingReader:
    """Đếm số byte thân yêu cầu đã đọc, để biết còn bao nhiêu phải đọc bỏ khi từ chối."""

    def __init__(self, raw):
        self.raw, self.count = raw, 0

    def read(self, size: int) -> bytes:
        data = self.raw.read(size)
        self.count += len(data)
        return data


def make_handler(app: App, limiter: RateLimiter, trust_proxy: bool):
    class Handler(BaseHTTPRequestHandler):
        server_version = "SkyLicense/1.0"
        sys_version = ""

        def _client_ip(self) -> str:
            # Chỉ tin CF-Connecting-IP (Cloudflare ghi đè, khách không tự đặt được). KHÔNG dùng X-Forwarded-For: khách
            # tự gửi header đó → mỗi yêu cầu 1 "IP" giả là lách hết giới hạn. Thiếu header → IP kết nối (cloudflared).
            if trust_proxy:
                ip = (self.headers.get("CF-Connecting-IP") or "").strip()
                if ip and len(ip) <= 45:
                    return ip
            return self.client_address[0]

        def _send(self, status: int, data: dict):
            raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(raw)

        def _send_raw(self, status: int, raw: bytes, ctype: str, headers: dict | None = None):
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(raw)))
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(raw)

        def _send_web(self, name: str):
            """Trang web cộng đồng: index.html ở "/", file tĩnh ở /static/<tên> (chỉ tên đúng STATIC_RE / SOUND_RE)."""
            if name != "index.html" and not STATIC_RE.match(name) and not SOUND_RE.match(name):
                self._send(404, {"ok": False, "error": "not_found"})
                return
            try:
                raw = (WEB_DIR / name).read_bytes()
            except OSError:
                self._send(404, {"ok": False, "error": "not_found"})
                return
            if name == "index.html" and trust_proxy:
                cc = (self.headers.get("CF-IPCountry") or "").strip().upper()
                if COUNTRY_RE.match(cc) and cc not in ("XX", "T1"):
                    raw = raw.replace(WEB_COUNTRY_TAG, b'<meta name="sky-country" content="%s">' % cc.encode())
            ext = name.rsplit(".", 1)[-1]
            ctype = "text/html; charset=utf-8" if ext == "html" else STATIC_TYPES[ext]
            cache = "no-cache" if ext in ("html", "js", "css") else "public, max-age=86400"
            self._send_raw(200, raw, ctype, {**WEB_HEADERS, "Cache-Control": cache})

        def _community_get(self, route: str, query: str):
            kind = ("/api/community/file" if route.endswith("/file") else
                    "/api/community/comments" if route.endswith("/comments") else "/api/community/get")
            if not limiter.allow(self._client_ip(), kind):
                self._send(429, {"ok": False, "error": "rate_limited"})
                return
            try:
                if app.community is None:
                    raise LicenseError("not_found", 404)
                data, filename = app.community.get(route, query)
            except LicenseError as exc:
                self._send(exc.status, {"ok": False, "error": exc.code})
                return
            except Exception as exc:
                self.log_error("Lỗi xử lý %s: %r", route, exc)
                self._send(500, {"ok": False, "error": "server_error"})
                return
            if filename is None:
                self._send(200, {"ok": True, **data})
                return
            raw = json.dumps(data, ensure_ascii=False, indent=1).encode("utf-8")
            self._send_raw(200, raw, "application/json; charset=utf-8", {
                "Content-Disposition": content_disposition(filename), "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff"})

        def _send_media(self, route: str, query: str = ""):
            """Ảnh đại diện / ảnh bìa (media.py). Không có ảnh → 404, web hiện ô chữ cái."""
            kind, _, name = route[len("/api/"):].partition("/")
            if not limiter.allow(self._client_ip(), "/api/" + kind):
                self._send(429, {"ok": False, "error": "rate_limited"})
                return
            name = unquote(name)
            try:
                if kind == "cover-find":
                    hit = app.cover_find(query)
                else:
                    hit = app.avatar(name) if kind == "avatar" else app.cover(name)
            except Exception as exc:
                self.log_error("Lỗi ảnh %s: %r", route, exc)
                hit = None
            if not isinstance(hit, tuple):
                # avatar: cache ngắn (người chưa đăng nhập Google lại); ảnh bìa: có thể đang tìm → không cache.
                # X-Cover cho app biết nên hỏi lại sau ("pending") hay nhớ là không có ảnh ("none")
                headers = {"Cache-Control": "public, max-age=600" if kind == "avatar" else "no-store"}
                if kind != "avatar":
                    headers["X-Cover"] = "pending" if hit == "pending" else "none"
                self._send_raw(404, b"", "text/plain", headers)
                return
            raw, ctype = hit
            self._send_raw(200, raw, ctype, {"Cache-Control": "public, max-age=86400",
                                             "X-Content-Type-Options": "nosniff"})

        def _redirect_to_web_host(self, query: str) -> bool:
            """Trang chủ mở ở tên miền khác WEB_HOST → 301 sang WEB_HOST (trình duyệt tự giữ phần #/...)."""
            host = (self.headers.get("Host") or "").rsplit(":", 1)[0].strip().lower()
            if not WEB_HOST or not host or host == WEB_HOST or host in ("localhost", "127.0.0.1", "[::1]"):
                return False
            self.send_response(301)
            self.send_header("Location", f"https://{WEB_HOST}/" + (f"?{query}" if query else ""))
            self.send_header("Content-Length", "0")
            self.send_header("Cache-Control", "public, max-age=3600")
            self.end_headers()
            return True

        def _google_redirect(self, route: str, query: str):
            """Đăng nhập bằng Google: /auth/google/start → Google → /auth/google/callback → về web / app."""
            if not limiter.allow(self._client_ip(), "/auth/google"):
                self._send(429, {"ok": False, "error": "rate_limited"})
                return
            try:
                fn = app.google.start if route == "/auth/google/start" else app.google.callback
                location = fn(query)
            except Exception as exc:
                self.log_error("Lỗi xử lý %s: %r", route, exc)
                location = "/#/login?error=google_failed"
            self.send_response(302)
            self.send_header("Location", location)
            self.send_header("Content-Length", "0")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.end_headers()

        def do_GET(self):
            route, _, query = self.path.partition("?")
            if route in ("/auth/google/start", "/auth/google/callback"):
                self._google_redirect(route, query)
            elif route in ("/", "/index.html"):
                if not self._redirect_to_web_host(query):
                    self._send_web("index.html")
            elif route.startswith("/static/"):
                self._send_web(route[len("/static/"):])
            elif route.startswith("/api/community/"):
                self._community_get(route, query)
            elif route.startswith(("/api/avatar/", "/api/cover/")) or route == "/api/cover-find":
                self._send_media(route, query)
            elif route == "/health":
                self._send(200, {"ok": True})
            elif route == "/api/update":
                if not limiter.allow(self._client_ip(), route):
                    self._send(429, {"ok": False, "error": "rate_limited"})
                    return
                self._send(200, {"ok": True, "update": releases.read_update(app.update_path)})
            elif route in ("/api/omr", "/api/sounds"):
                if not limiter.allow(self._client_ip(), route):
                    self._send(429, {"ok": False, "error": "rate_limited"})
                    return
                self._send(200, {"ok": True, "pack": releases.read_update(
                    app.omr_path if route == "/api/omr" else app.sounds_path)})
            elif route == "/api/donate":   # trang Ủng hộ (app + web): tài khoản nhận tiền + QR, không cần đăng nhập
                if not limiter.allow(self._client_ip(), route):
                    self._send(429, {"ok": False, "error": "rate_limited"})
                    return
                info = payments.donate_info(payments.load_config(app.payment_path))
                if info is None:
                    self._send(404, {"ok": False, "error": "donate_unavailable"})
                else:
                    self._send(200, {"ok": True, "donate": info})
            elif route.startswith("/api/bug-file/"):
                self._send_bug_file(route[len("/api/bug-file/"):])
            elif route.startswith("/download/"):
                self._send_release(route[len("/download/"):])
            else:
                self._send(404, {"ok": False, "error": "not_found"})

        def _send_release(self, name: str):
            path = releases.release_file(app.releases_dir, name)
            if path is None:
                self._send(404, {"ok": False, "error": "not_found"})
                return
            if not limiter.allow(self._client_ip(), "/download"):
                self._send(429, {"ok": False, "error": "rate_limited"})
                return
            try:
                f = open(path, "rb")
            except OSError:
                self._send(404, {"ok": False, "error": "not_found"})
                return
            with f:
                size = os.fstat(f.fileno()).st_size
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Length", str(size))
                self.send_header("Content-Disposition", f'attachment; filename="{name}"')
                # Tên file gắn phiên bản, nội dung không bao giờ đổi → proxy (Cloudflare) cache được
                self.send_header("Cache-Control", "public, max-age=86400")
                self.end_headers()
                try:
                    shutil.copyfileobj(f, self.wfile, 256 * 1024)
                except (BrokenPipeError, ConnectionResetError):
                    pass  # app huỷ tải / mất mạng giữa chừng

        def _send_bug_file(self, ticket: str):
            """Ảnh / video đính kèm báo lỗi cho trang admin. Có Range để tua video."""
            if not limiter.allow(self._client_ip(), "/api/bug-file"):
                self._send(429, {"ok": False, "error": "rate_limited"})
                return
            hit = app.bugs.open_ticket(ticket, self._client_ip()) if app.bugs is not None else None
            try:
                f = open(hit["path"], "rb") if hit else None
            except OSError:
                f = None
            if f is None:
                self._send(404, {"ok": False, "error": "not_found"})
                return
            with f:
                size = os.fstat(f.fileno()).st_size
                part = bug_reports.parse_range(self.headers.get("Range"), size)
                start, end = part or (0, size - 1)
                self.send_response(206 if part else 200)
                self.send_header("Content-Type", hit["mime"])
                self.send_header("Content-Length", str(end - start + 1))
                self.send_header("Accept-Ranges", "bytes")
                if part:
                    self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
                self.send_header("Content-Disposition", f'inline; filename="{hit["name"]}"')
                # File do người lạ gửi: không cho trình duyệt đoán kiểu, không chạy gì, không lưu cache ở Cloudflare
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Content-Security-Policy", "default-src 'none'; sandbox")
                self.send_header("Cache-Control", "private, no-store")
                self.end_headers()
                f.seek(start)
                left = end - start + 1
                try:
                    while left > 0:
                        chunk = f.read(min(256 * 1024, left))
                        if not chunk:
                            break
                        self.wfile.write(chunk)
                        left -= len(chunk)
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                    pass  # trình duyệt tua chỗ khác / đóng trang

        def _drain(self, length: int):
            """Đọc bỏ phần thân còn lại: đóng kết nối khi khách đang gửi dở thì khách chỉ thấy «lỗi mạng», không thấy mã lỗi."""
            left = min(length, bug_reports.MAX_VIDEO)
            try:
                while left > 0:
                    chunk = self.rfile.read(min(256 * 1024, left))
                    if not chunk:
                        break
                    left -= len(chunk)
            except OSError:
                pass

        def _bug_file_upload(self, length: int):
            self.connection.settimeout(UPLOAD_STALL_SECONDS)
            body = _CountingReader(self.rfile)
            try:
                if app.bugs is None:
                    raise LicenseError("not_found", 404)
                if not limiter.allow(self._client_ip(), BUG_FILE_ROUTE):
                    raise LicenseError("rate_limited", 429)
                out = app.bugs.add_file(self.headers.get("X-Report-Id"), self.headers.get("X-Upload-Key"),
                                        unquote(self.headers.get("X-File-Name") or ""), body, length)
            except LicenseError as exc:
                self._drain(length - body.count)
                self._send(exc.status, {"ok": False, "error": exc.code})
                return
            except (TimeoutError, ConnectionError) as exc:
                self.log_error("Tải file báo lỗi đứt giữa chừng: %r", exc)
                self.close_connection = True
                return
            except Exception as exc:
                self.log_error("Lỗi xử lý %s: %r", BUG_FILE_ROUTE, exc)
                self._drain(length - body.count)
                self._send(500, {"ok": False, "error": "server_error"})
                return
            self._send(200, {"ok": True, **out})

        def do_POST(self):
            route = self.path.split("?", 1)[0]
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = -1
            if route == BUG_FILE_ROUTE and length >= 0:
                self._bug_file_upload(length)
                return
            limit, too_large = BODY_LIMITS.get(route, (MAX_BODY, "request_too_large"))
            if length < 0 or length > limit:
                self._send(413, {"ok": False, "error": too_large if length > 0 else "bad_request"})
                return
            if not limiter.allow_ip(self._client_ip(), route):
                self._send(429, {"ok": False, "error": "rate_limited"})
                return
            try:
                body = json.loads(self.rfile.read(length) or b"{}")
                if not isinstance(body, dict):
                    raise ValueError
            except ValueError:
                self._send(400, {"ok": False, "error": "bad_request"})
                return
            if route in ACCOUNT_ROUTES and app.db is not None and \
                    not limiter.allow_account(app.db.session_user_id(body.get("token")), route):
                self._send(429, {"ok": False, "error": "rate_limited"})
                return
            try:
                result = app.handle(route, body, self._client_ip(), self.headers)
            except LicenseError as exc:
                self._send(exc.status, {"ok": False, "error": exc.code})
                return
            except Exception as exc:  # không để lộ chi tiết lỗi ra ngoài
                self.log_error("Lỗi xử lý %s: %r", route, exc)
                self._send(500, {"ok": False, "error": "server_error"})
                return
            self._send(200, {"ok": True, **result})

        def log_message(self, fmt, *args):
            # Không ghi body (có mật khẩu); dòng request bỏ phần ?… (vé / code đăng nhập Google nằm ở đó)
            text = fmt % args
            if self.path.startswith("/auth/google/"):
                text = text.replace(self.path, self.path.split("?", 1)[0] + "?***")
            elif self.path.startswith("/api/bug-file/"):
                text = text.replace(self.path, "/api/bug-file/***")  # vé xem file đính kèm báo lỗi
            sys.stderr.write("[%s] %s %s\n" % (self.log_date_time_string(), self._client_ip(), text))

    return Handler


def main():
    for stream in (sys.stdout, sys.stderr):  # console Windows (cp1252) không in được tiếng Việt
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description="Máy chủ license Sky Auto Player")
    ap.add_argument("--host", default="127.0.0.1", help="địa chỉ nghe (mặc định 127.0.0.1, sau reverse proxy)")
    ap.add_argument("--port", type=int, default=8787)
    ap.add_argument("--trust-proxy", action="store_true",
                    help="lấy IP thật từ header CF-Connecting-IP (chỉ bật khi đứng sau Cloudflare)")
    args = ap.parse_args()

    app = App(LicenseDB(DB_PATH), load_signing_key(), warm_covers=True)
    def warm_loop():  # quét lại định kỳ: bài lỗi mạng lần trước (không ghi "không có") được tìm lại
        while True:
            try:
                n = app.warm_up_covers()
                if n:
                    print(f"Tìm sẵn ảnh bìa: {n} bài", flush=True)
            except Exception as e:  # lỗi DB tạm thời: lần quét sau thử lại
                print(f"Tìm sẵn ảnh bìa lỗi: {e!r}", flush=True)
            try:
                n = app.bugs.prune()
                if n:
                    print(f"Xoá báo lỗi hết hạn giữ: {n}", flush=True)
            except Exception as e:
                print(f"Dọn báo lỗi cũ lỗi: {e!r}", flush=True)
            time.sleep(COVER_SWEEP)
    threading.Thread(target=warm_loop, daemon=True).start()
    server = ThreadingHTTPServer((args.host, args.port), make_handler(app, RateLimiter(), args.trust_proxy))
    print(f"Máy chủ license chạy tại http://{args.host}:{args.port} (dữ liệu: {DATA_DIR})")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()

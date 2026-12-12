"""
cover_cache.py
--------------
Ảnh bìa bài hát cho danh sách bài (song_list.SongList): Thư viện và tab Cộng đồng.

Máy chủ tìm ảnh trên Deezer / iTunes (server/media.py), app chỉ hỏi máy chủ:
  bài cộng đồng, bài tải từ cộng đồng  → GET /api/cover/<id>
  bài khác trong máy                   → GET /api/cover-find?t=<tên bài>   (chỉ gửi tên bài)

    cache = cover_cache.get_cache(license)          # 1 bộ dùng chung cho cả app
    ref = cover_cache.community_ref(12)  /  cover_cache.title_ref("Lạc Trôi")
    img = cache.image(ref)       # PIL.Image vuông RGBA đã sẵn sàng, hoặc None (đang tải / không có ảnh)
    cache.take_ready()           # True nếu có ảnh mới tải xong kể từ lần hỏi trước → vẽ lại

Tải trên 1 luồng phụ; image() không bao giờ chặn (trừ lần đầu đọc ảnh đã lưu trên đĩa, vài ms).
Lưu đệm trong thư mục covers cạnh app: có ảnh giữ IMG_TTL, "không có ảnh" giữ NONE_TTL.
404 kèm X-Cover: "none" → không có ảnh (nhớ NONE_TTL); "pending" → máy chủ chưa tìm xong → hỏi lại sau RECHECK
giây, mỗi lần chờ gấp đôi (tối đa RECHECK_MAX). Máy chủ cũ không gửi X-Cover → hỏi lại 1 lần rồi coi là không có.
Lỗi mạng / máy chủ bận → không lưu gì, thử lại sau RETRY giây.
"""

import hashlib
import io
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import OrderedDict, deque
from pathlib import Path

import app_config

COVERS_DIR = app_config.BASE_DIR / "covers"
IMG_TTL = 30 * 86400
NONE_TTL = 86400
RECHECK = 20.0
RECHECK_MAX = 600.0
RETRY = 120.0
TIMEOUT = 12           # máy chủ chờ tìm ảnh tối đa ~4 giây
MAX_BYTES = 1_000_000
SIDE = 128             # cạnh ảnh giữ trong bộ nhớ (px) — ô trong danh sách ~36–54 px
MEM_ITEMS = 400
QUEUE_MAX = 600


def community_ref(sheet_id) -> str:
    return f"/api/cover/{int(sheet_id)}"


def title_ref(title: str, artist: str = "") -> str:
    q = {"t": (title or "").strip()[:120]}
    if artist:
        q["a"] = artist.strip()[:120]
    return "/api/cover-find?" + urllib.parse.urlencode(q)


def _url_ok(base: str) -> bool:
    p = urllib.parse.urlparse(base)
    return p.scheme == "https" or (p.scheme == "http" and p.hostname in ("localhost", "127.0.0.1", "::1"))


def _square(raw: bytes):
    """Byte ảnh → PIL.Image vuông SIDE×SIDE (cắt giữa). Ảnh hỏng → ValueError."""
    from PIL import Image
    try:
        with Image.open(io.BytesIO(raw)) as im:
            if im.format not in ("JPEG", "PNG", "WEBP"):
                raise ValueError("format")
            im.draft("RGB", (SIDE * 2, SIDE * 2))
            im = im.convert("RGBA")
    except (OSError, Image.DecompressionBombError) as exc:
        raise ValueError("bad image") from exc
    w, h = im.size
    s = min(w, h)
    im = im.crop(((w - s) // 2, (h - s) // 2, (w - s) // 2 + s, (h - s) // 2 + s))
    return im.resize((SIDE, SIDE), Image.LANCZOS)


class CoverCache:
    def __init__(self, server_url: str, folder: Path = COVERS_DIR, opener=None):
        self.server_url = (server_url or "").rstrip("/")
        self.folder = Path(folder)
        self._open = opener or self._http_get
        self._mem: OrderedDict[str, object] = OrderedDict()   # ref → PIL.Image
        self._none: dict[str, float] = {}       # ref → hết hạn "không có ảnh" (time.time)
        self._retry: dict[str, float] = {}      # ref → được hỏi lại máy chủ lúc (time.monotonic)
        self._seen404: dict[str, int] = {}      # ref → số lần máy chủ trả 404 "chưa xong"
        self._queue: deque[str] = deque()
        self._queued: set[str] = set()
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._ready = False
        self._worker = None
        self.enabled = bool(self.server_url) and _url_ok(self.server_url)

    # ---------------------------------------------------------------- luồng giao diện

    def image(self, ref: str):
        if not ref or not self.enabled:
            return None
        with self._lock:
            hit = self._mem.get(ref)
            if hit is not None:
                self._mem.move_to_end(ref)
                return hit
            if self._none.get(ref, 0) > time.time():
                return None
            if self._retry.get(ref, 0) > time.monotonic() or ref in self._queued:
                return None
        disk = self._from_disk(ref)
        if disk is not None:
            return disk or None
        self._enqueue(ref)
        return None

    def take_ready(self) -> bool:
        with self._lock:
            ready, self._ready = self._ready, False
        return ready

    # ---------------------------------------------------------------- lưu đệm

    def _key(self, ref: str) -> str:
        return hashlib.sha1(f"{self.server_url}|{ref}".encode("utf-8")).hexdigest()

    def _remember(self, ref: str, im):
        with self._lock:
            self._mem[ref] = im
            self._mem.move_to_end(ref)
            while len(self._mem) > MEM_ITEMS:
                self._mem.popitem(last=False)

    def _from_disk(self, ref: str):
        """PIL.Image nếu đã lưu, False nếu đã biết "không có ảnh", None nếu chưa biết / hết hạn."""
        key, now = self._key(ref), time.time()
        img, none = self.folder / f"{key}.img", self.folder / f"{key}.none"
        try:
            if img.exists() and now - img.stat().st_mtime < IMG_TTL:
                im = _square(img.read_bytes())
                self._remember(ref, im)
                return im
            if none.exists():
                until = none.stat().st_mtime + NONE_TTL
                if until > now:
                    with self._lock:
                        self._none[ref] = until
                    return False
        except (OSError, ValueError):
            pass
        return None

    def _write(self, ref: str, ext: str, raw: bytes):
        key = self._key(ref)
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            tmp = self.folder / f"{key}.{ext}.tmp"
            tmp.write_bytes(raw)
            tmp.replace(self.folder / f"{key}.{ext}")
            other = self.folder / f"{key}.{'none' if ext == 'img' else 'img'}"
            other.unlink(missing_ok=True)
        except OSError:
            pass  # thư mục app chỉ đọc → vẫn dùng được trong bộ nhớ

    # ---------------------------------------------------------------- luồng tải

    def _enqueue(self, ref: str):
        with self._lock:
            if ref in self._queued or len(self._queue) >= QUEUE_MAX:
                return
            self._queued.add(ref)
            self._queue.appendleft(ref)  # mới hỏi (dòng đang hiện) tải trước
            if self._worker is None or not self._worker.is_alive():
                self._worker = threading.Thread(target=self._run, name="cover-cache", daemon=True)
                self._worker.start()
        self._wake.set()

    def _http_get(self, url: str) -> tuple[int, bytes, str]:
        """(mã HTTP, byte ảnh, X-Cover)."""
        req = urllib.request.Request(url, headers={"User-Agent": f"SkyAutoPlayer/{app_config.APP_VERSION}",
                                                   "Accept": "image/*"})
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
                return resp.status, resp.read(MAX_BYTES + 1), ""
        except urllib.error.HTTPError as exc:
            return exc.code, b"", (exc.headers.get("X-Cover") or "") if exc.headers else ""

    def _run(self):
        while True:
            with self._lock:
                ref = self._queue.popleft() if self._queue else None
            if ref is None:
                self._wake.clear()
                if not self._wake.wait(60):
                    with self._lock:
                        if not self._queue:
                            self._worker = None
                            return
                continue
            try:
                self._fetch(ref)
            except Exception:
                self._retry_later(ref, RETRY)
            finally:
                with self._lock:
                    self._queued.discard(ref)

    def _retry_later(self, ref: str, delay: float):
        with self._lock:
            self._retry[ref] = time.monotonic() + delay
            self._ready = True  # dòng đó vẽ lại sẽ hỏi lại khi hết hạn

    def _fetch(self, ref: str):
        try:
            status, raw, *rest = self._open(self.server_url + ref)
        except (urllib.error.URLError, OSError, ValueError):
            self._retry_later(ref, RETRY)
            return
        state = rest[0] if rest else ""
        if status == 200 and 0 < len(raw) <= MAX_BYTES:
            try:
                im = _square(raw)
            except ValueError:
                status = 404
            else:
                self._write(ref, "img", raw)
                self._remember(ref, im)
                with self._lock:
                    self._seen404.pop(ref, None)
                    self._ready = True
                return
        if status == 404:
            with self._lock:
                tries = self._seen404.get(ref, 0)
                pending = state == "pending" or (state != "none" and tries == 0)
                if pending:
                    self._seen404[ref] = tries + 1
                else:
                    self._seen404.pop(ref, None)
            if pending:  # máy chủ còn đang tìm → hỏi lại, mỗi lần chờ lâu gấp đôi
                self._retry_later(ref, min(RECHECK * 2 ** tries, RECHECK_MAX))
                return
            self._write(ref, "none", b"")
            with self._lock:
                self._none[ref] = time.time() + NONE_TTL
            return
        self._retry_later(ref, RETRY)  # 429 / 5xx / ảnh quá lớn


_shared: CoverCache | None = None


def get_cache(license) -> CoverCache:
    """Bộ ảnh bìa dùng chung theo máy chủ của license_client (đổi máy chủ → bộ mới)."""
    global _shared
    url = (getattr(license, "server_url", "") or "").rstrip("/")
    if _shared is None or _shared.server_url != url:
        _shared = CoverCache(url)
    return _shared

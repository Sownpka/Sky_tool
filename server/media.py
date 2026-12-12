"""
media.py
--------
Ảnh cho trang web cộng đồng. Máy chủ tự tải về, lưu trong data/ rồi phục vụ từ chính tên miền của web, nên
CSP giữ nguyên (img-src 'self') và trình duyệt người xem không gọi tới Google / Deezer / Apple:

  GET /api/avatar/<tên>       → ảnh đại diện Google của tài khoản. Tải 1 lần mỗi khi đăng nhập bằng Google
                                (scope "profile", claim `picture`), lưu data/avatars/<id tài khoản>.
                                Chưa có ảnh → 404, web hiện ô chữ cái như cũ.
  GET /api/cover/<id sheet>   → ảnh bìa bài hát. Lần đầu có người xem, máy chủ tìm tên bài (+ nghệ sĩ) trên Deezer,
                                không ra thì iTunes, chọn kết quả khớp tên nhất (cover_score) rồi lưu
                                data/covers/<khoá>. Khoá = tên bài + nghệ sĩ đã chuẩn hoá, nên sửa tên là tìm lại và
                                nhiều sheet cùng bài dùng chung 1 ảnh. Không tìm thấy ảnh đủ khớp → 404 (ô chữ cái),
                                thử lại sau NONE_TTL.

Tìm ảnh chạy trên 1 luồng riêng, cách nhau ít nhất SEARCH_GAP giây (Deezer giới hạn 50 lần / 5 giây, iTunes
~20 lần / phút), người xem chờ tối đa COVER_WAIT giây rồi nhận 404; ảnh tìm xong vẫn được lưu cho lần sau.
Tìm sẵn (prefetch): máy chủ khởi động thì xếp hàng mọi bài công khai chưa tìm, bài mới đăng / sửa tên thì xếp hàng
ngay — để ảnh có sẵn trước khi ai mở trang. Người đang xem được ưu tiên hơn (PRIORITY_VIEW < PRIORITY_PREFETCH).
"""

import difflib
import hashlib
import json
import os
import queue
import re
import threading
import time
import unicodedata
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import quote, urlsplit

MAX_IMAGE = 600 * 1024          # ảnh tải về lớn hơn → bỏ
AVATAR_SIZE = 160               # cỡ ảnh đại diện xin Google (px)
COVER_WAIT = 4.0                # người xem chờ tìm ảnh bìa tối đa (giây)
SEARCH_GAP = 0.35               # khoảng cách tối thiểu giữa 2 lần gọi ra ngoài (giây)
NONE_TTL = 7 * 86400            # bài không tìm thấy ảnh: thử lại sau 7 ngày
MIN_TITLE_MATCH = 0.72          # độ khớp tên bài tối thiểu để nhận ảnh
PRIORITY_VIEW = 0               # có người đang chờ xem ảnh
PRIORITY_PREFETCH = 1           # tìm sẵn chạy nền
TIMEOUT = 5  # bình thường < 1 giây; mạng máy chủ đôi khi treo hẳn → bỏ sớm, lần quét sau tìm lại
USER_AGENT = "SkySheets/1.0 (+cover lookup)"
DEEZER_URL = "https://api.deezer.com/search?limit=10&q="
ITUNES_URL = "https://itunes.apple.com/search?media=music&entity=song&limit=10&term="
IMAGE_HOSTS = (".googleusercontent.com", ".dzcdn.net", ".deezer.com", ".mzstatic.com")
IMAGE_MAGIC = ((b"\xff\xd8\xff", "image/jpeg"), (b"\x89PNG\r\n\x1a\n", "image/png"))

# Chữ hay gặp trong tên sheet mà tên bài gốc không có (bỏ trước khi tìm)
NOISE_WORDS = {"sky", "cotl", "children", "of", "the", "light", "cover", "piano", "easy", "hard", "normal",
               "version", "ver", "full", "short", "sheet", "sheets", "music", "instrumental", "remix", "ost",
               "tv", "size", "edit", "arr", "arrangement", "tutorial", "auto", "player"}
BRACKETS_RE = re.compile(r"\([^)]*\)|\[[^\]]*\]|\{[^}]*\}|【[^】]*】|「[^」]*」|『[^』]*』|（[^）]*）")
FEAT_RE = re.compile(r"\b(feat|ft|featuring)\b.*$")


def sniff(raw: bytes) -> str | None:
    """Kiểu ảnh theo mấy byte đầu (chỉ nhận JPEG / PNG / WebP)."""
    for magic, ctype in IMAGE_MAGIC:
        if raw.startswith(magic):
            return ctype
    if raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        return "image/webp"
    return None


def fold(text: str) -> str:
    """Bỏ dấu, viết thường, chỉ giữ chữ / số, gộp khoảng trắng."""
    text = (text or "").replace("đ", "d").replace("Đ", "D")
    text = unicodedata.normalize("NFKD", text)
    text = "".join(ch for ch in text if unicodedata.category(ch) != "Mn").casefold()
    return " ".join(re.sub(r"[^\w]+", " ", text).replace("_", " ").split())


def clean_title(title: str) -> str:
    """Tên sheet → tên bài để tìm: bỏ phần trong ngoặc, feat., và chữ kiểu "sky cover piano easy"."""
    text = fold(BRACKETS_RE.sub(" ", title or ""))
    text = FEAT_RE.sub("", text)
    words = text.split()
    kept = [w for w in words if w not in NOISE_WORDS]
    return " ".join(kept if kept else words)


def searchable(title: str, artist: str) -> bool:
    """Tên quá ngắn ("a", "x1") dễ khớp nhầm bài khác → chỉ tìm khi có ≥ 3 chữ / số, hoặc có kèm nghệ sĩ."""
    letters = len(clean_title(title).replace(" ", ""))
    return letters >= 3 or (letters >= 1 and bool(fold(artist)))


def cover_key(title: str, artist: str) -> str:
    return hashlib.sha1((clean_title(title) + "|" + fold(artist)).encode("utf-8")).hexdigest()[:24]


def _similar(a: str, b: str) -> float:
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    ratio = difflib.SequenceMatcher(None, a, b).ratio()
    wa, wb = set(a.split()), set(b.split())
    overlap = len(wa & wb) / max(len(wa), 1)  # bao nhiêu chữ của tên cần tìm có trong kết quả
    if overlap == 1.0 and len(wb) <= len(wa) + 2:
        ratio = max(ratio, 0.9)  # kết quả chỉ thêm 1–2 chữ (ví dụ "... Theme") vẫn coi là khớp
    return ratio


def _artist_in_title(title: str, cand_artist: str) -> str:
    """Tên sheet có chứa trọn tên ca sĩ của kết quả (≥ 3 chữ) → phần tên còn lại; không thì ""."""
    fa, ft = fold(cand_artist), fold(title)
    if len(fa.replace(" ", "")) < 3 or f" {fa} " not in f" {ft} ":
        return ""
    rest = " ".join(f" {ft} ".replace(f" {fa} ", " ", 1).split())
    return rest if rest else ""


def cover_score(title: str, artist: str, cand_title: str, cand_artist: str) -> float:
    """Độ khớp của 1 kết quả tìm (0..1); tên bài dưới MIN_TITLE_MATCH → 0 (không nhận)."""
    want, got = clean_title(title), clean_title(cand_title)
    t = max(_similar(want, got), _similar(fold(title), fold(cand_title)))
    named = _artist_in_title(title, cand_artist) if not artist else ""
    if named:  # tên file kiểu "Cupid - FIFTY FIFTY": bỏ phần ca sĩ rồi so tên bài
        t = max(t, _similar(clean_title(named), got))
    if t < MIN_TITLE_MATCH:
        return 0.0
    if named:
        return 0.7 * t + 0.3  # đúng ca sĩ ghi trong tên
    if not artist:
        return t
    a = _similar(fold(artist), fold(cand_artist))
    if a < 0.5 and fold(cand_artist) and fold(artist) not in fold(cand_artist):
        return t * 0.6  # sai nghệ sĩ: vẫn có thể dùng (bài cùng tên) nhưng xếp sau bản đúng nghệ sĩ
    return 0.7 * t + 0.3 * max(a, 1.0 if fold(artist) in fold(cand_artist) else 0.0)


def _host_ok(url: str) -> bool:
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    host = (parts.hostname or "").lower()
    return parts.scheme == "https" and any(host.endswith(h) for h in IMAGE_HOSTS) and len(url) <= 2048


def fetch(url: str, limit: int = MAX_IMAGE) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "*/*"})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
        raw = resp.read(limit + 1)
    if len(raw) > limit:
        raise ValueError("too large")
    return raw


def fetch_json(url: str) -> dict:
    return json.loads(fetch(url, 2 * 1024 * 1024) or b"{}")


def _write(path: Path, raw: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp%d" % threading.get_ident())
    tmp.write_bytes(raw)
    os.replace(tmp, path)


def _read_image(path: Path) -> tuple[bytes, str] | None:
    try:
        raw = path.read_bytes()
    except OSError:
        return None
    ctype = sniff(raw)
    return (raw, ctype) if ctype else None


# ---------------------------------------------------------------- ảnh đại diện Google

def avatar_url(picture: str, size: int = AVATAR_SIZE) -> str:
    """URL ảnh Google (…=s96-c) → cùng ảnh cỡ `size`. URL lạ / không phải ảnh Google → ""."""
    if not isinstance(picture, str) or not _host_ok(picture) or \
            not urlsplit(picture).hostname.endswith(".googleusercontent.com"):
        return ""
    base = re.sub(r"=[swh]\d+[^/]*$", "", picture)
    return f"{base}=s{size}-c"


class AvatarStore:
    def __init__(self, folder: Path, fetcher=fetch):
        self.folder = Path(folder)
        self.fetch = fetcher

    def path(self, user_id: int) -> Path:
        return self.folder / f"{int(user_id)}.img"

    def get(self, user_id: int) -> tuple[bytes, str] | None:
        return _read_image(self.path(user_id))

    def save(self, user_id: int, picture: str) -> bool:
        """Tải ảnh Google về (lỗi mạng / không phải ảnh → giữ ảnh cũ, trả False)."""
        url = avatar_url(picture)
        if not url:
            return False
        try:
            raw = self.fetch(url)
        except (urllib.error.URLError, OSError, ValueError):
            return False
        if not sniff(raw):
            return False
        _write(self.path(user_id), raw)
        return True

    def save_async(self, user_id: int, picture: str) -> None:
        if avatar_url(picture):
            threading.Thread(target=self.save, args=(user_id, picture), daemon=True).start()

    def delete(self, user_id: int) -> None:
        try:
            self.path(user_id).unlink()
        except OSError:
            pass


# ---------------------------------------------------------------- ảnh bìa bài hát

def search_deezer(title: str, artist: str) -> list[tuple[str, str, str]]:
    """→ [(tên bài, nghệ sĩ, URL ảnh bìa)]"""
    q = clean_title(title) + (" " + fold(artist) if artist else "")
    data = fetch_json(DEEZER_URL + quote(q))
    out = []
    for item in data.get("data") or []:
        if not isinstance(item, dict):
            continue
        album = item.get("album") or {}
        url = album.get("cover_big") or album.get("cover_medium") or ""
        out.append((str(item.get("title") or ""), str((item.get("artist") or {}).get("name") or ""), str(url)))
    return out


def search_itunes(title: str, artist: str) -> list[tuple[str, str, str]]:
    q = clean_title(title) + (" " + fold(artist) if artist else "")
    data = fetch_json(ITUNES_URL + quote(q))
    out = []
    for item in data.get("results") or []:
        if not isinstance(item, dict):
            continue
        url = str(item.get("artworkUrl100") or "").replace("100x100bb", "300x300bb")
        out.append((str(item.get("trackName") or ""), str(item.get("artistName") or ""), url))
    return out


def best_cover(title: str, artist: str, results) -> str:
    """URL ảnh của kết quả khớp nhất (bằng điểm thì giữ thứ tự của dịch vụ tìm), không có → ""."""
    best, best_score = "", 0.0
    for cand_title, cand_artist, url in results:
        if not _host_ok(url):
            continue
        score = cover_score(title, artist, cand_title, cand_artist)
        if score > best_score + 1e-9:
            best, best_score = url, score
    return best


class CoverStore:
    def __init__(self, folder: Path, searchers=(search_deezer, search_itunes), fetcher=fetch,
                 gap: float = SEARCH_GAP):
        self.folder = Path(folder)
        self.searchers = searchers
        self.fetch = fetcher
        self.gap = gap
        self._jobs: queue.PriorityQueue = queue.PriorityQueue(maxsize=5000)
        self._pending: dict[str, tuple[threading.Event, int]] = {}  # khoá → (xong, độ ưu tiên đang xếp)
        self._seq = 0  # giữ thứ tự xếp hàng giữa các việc cùng độ ưu tiên
        self._lock = threading.Lock()
        self._worker = None
        self._last_call = 0.0

    def _img(self, key: str) -> Path:
        return self.folder / f"{key}.img"

    def _none(self, key: str) -> Path:
        return self.folder / f"{key}.none"

    def cached(self, title: str, artist: str) -> tuple[bytes, str] | None | bool:
        """Ảnh đã lưu → (bytes, kiểu); đã tìm mà không có (chưa hết NONE_TTL) → False; chưa tìm → None."""
        key = cover_key(title, artist)
        hit = _read_image(self._img(key))
        if hit:
            return hit
        try:
            if time.time() - self._none(key).stat().st_mtime < NONE_TTL:
                return False
        except OSError:
            pass
        return None

    def get(self, title: str, artist: str, wait: float = COVER_WAIT) -> tuple[bytes, str] | None:
        """Ảnh bìa cho bài này; chưa tìm thì xếp hàng tìm rồi chờ tối đa `wait` giây."""
        if not searchable(title, artist):
            return None
        hit = self.cached(title, artist)
        if hit is not None:
            return hit or None
        ev = self._enqueue(title, artist, PRIORITY_VIEW)
        if ev is None:
            return None
        if wait > 0:
            ev.wait(wait)
        hit = self.cached(title, artist)
        return hit or None

    def prefetch(self, items) -> int:
        """Xếp hàng tìm sẵn [(tên bài, nghệ sĩ)] chưa tìm (không chờ). Trả về số bài đã xếp."""
        queued = 0
        for title, artist in items:
            title, artist = str(title or ""), str(artist or "")
            if not searchable(title, artist) or self.cached(title, artist) is not None:
                continue
            with self._lock:
                already = cover_key(title, artist) in self._pending
            if not already and self._enqueue(title, artist, PRIORITY_PREFETCH) is not None:
                queued += 1
        return queued

    def idle(self, timeout: float = 10.0) -> bool:
        """Chờ luồng tìm làm hết hàng đợi (test / tắt máy chủ). True = đã hết việc."""
        end = time.monotonic() + timeout
        while self._jobs.unfinished_tasks and time.monotonic() < end:
            time.sleep(0.01)
        return not self._jobs.unfinished_tasks

    def _enqueue(self, title: str, artist: str, priority: int) -> threading.Event | None:
        key = cover_key(title, artist)
        with self._lock:
            ev, queued_prio = self._pending.get(key, (None, None))
            if ev is not None and priority >= queued_prio:
                return ev  # đã xếp hàng với độ ưu tiên bằng / cao hơn
            ev = ev or threading.Event()
            self._seq += 1
            try:
                # bài đang chờ tìm sẵn mà có người mở xem → xếp thêm 1 lần ở đầu hàng (lần sau thấy đã có thì bỏ qua)
                self._jobs.put_nowait((priority, self._seq, key, title, artist, ev))
            except queue.Full:
                return ev if queued_prio is not None else None
            self._pending[key] = (ev, priority)
            if self._worker is None or not self._worker.is_alive():
                self._worker = threading.Thread(target=self._run, daemon=True)
                self._worker.start()
        return ev

    def _throttle(self):
        delay = self._last_call + self.gap - time.monotonic()
        if delay > 0:
            time.sleep(delay)
        self._last_call = time.monotonic()

    def lookup(self, key: str, title: str, artist: str) -> bool:
        """Tìm + tải + lưu ảnh bìa (chạy trên luồng tìm). True = đã có ảnh."""
        searched_ok = False
        for search in self.searchers:
            self._throttle()
            try:
                url = best_cover(title, artist, search(title, artist))
                searched_ok = True
            except (urllib.error.URLError, OSError, ValueError, AttributeError, TypeError):
                continue  # dịch vụ này lỗi → thử dịch vụ sau
            if not url:
                continue
            self._throttle()
            try:
                raw = self.fetch(url)
            except (urllib.error.URLError, OSError, ValueError):
                continue
            if sniff(raw):
                _write(self._img(key), raw)
                return True
        if searched_ok:  # cả 2 đều lỗi mạng thì không ghi "không có", lần sau tìm lại
            _write(self._none(key), b"")
        return False

    def _run(self):
        while True:
            try:
                _prio, _seq, key, title, artist, ev = self._jobs.get(timeout=30)
            except queue.Empty:
                with self._lock:
                    if self._jobs.empty():
                        self._worker = None
                        return
                continue
            try:
                if self.cached(title, artist) is None:  # việc trùng (đã xếp lại ở đầu hàng) → đã có kết quả
                    self.lookup(key, title, artist)
            except Exception:  # không để 1 bài lỗi làm chết luồng tìm
                pass
            finally:
                with self._lock:
                    if self._pending.get(key, (None,))[0] is ev:
                        self._pending.pop(key, None)
                ev.set()
                self._jobs.task_done()

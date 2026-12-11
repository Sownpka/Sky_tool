"""
updater.py
----------
Tự cập nhật app đã cài (máy chủ: server/releases.py, phát hành bằng `admin.py release`).

  1. check(): hỏi máy chủ license GET /api/update → "bản tin cập nhật" ký Ed25519 OFFLINE trên máy build
     (installer/sign_update.py — khoá riêng, máy chủ không có). App kiểm bằng UPDATE_PUBLIC_KEY nhúng sẵn và chỉ
     nhận bản MỚI HƠN bản đang chạy (không cho hạ cấp).
  2. download(): tải file cài về %LOCALAPPDATA%\\SkyAutoPlayer\\updates, so kích thước + SHA-256 với bản tin.
  3. install(): kiểm lại SHA-256 rồi chạy trình cài đặt ở chế độ /SILENT /UPDATE=1 → GUI tự đóng;
     trình cài chờ app đóng hẳn, cài đè, rồi mở lại app (installer/SkyAutoPlayer.iss).

Chỉ tự cài được với bản đã cài bằng trình cài đặt (có unins000.exe cạnh .exe). Bản .exe rời / chạy source
thì chỉ báo có bản mới và mở link tải trình cài đặt.
"""

import base64
import hashlib
import json
import os
import subprocess
import sys
import threading
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urljoin, urlparse

import app_config

FIRST_CHECK_MS = 4000          # kiểm tra lần đầu sau khi mở app vài giây (không làm chậm lúc mở)
CHECK_SECONDS = 3 * 3600       # sau đó 3 giờ/lần khi app vẫn mở
TIMEOUT = 10
DOWNLOAD_TIMEOUT = 30          # giây chờ mỗi lần đọc khi tải
MAX_SETUP_SIZE = 300 * 1024 * 1024
CHUNK = 256 * 1024


class UpdateError(Exception):
    """`code`: 'network', 'insecure_url', 'bad_signature', 'bad_manifest', 'bad_file', 'cancelled',
    'not_installable', 'not_configured', 'launch_failed'."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def parse_version(text) -> tuple[int, ...] | None:
    """'1.2.0' → (1, 2). Giống server/releases.parse_version (1.1 == 1.1.0)."""
    parts = str(text or "").strip().split(".")
    if not 2 <= len(parts) <= 4 or not all(p.isdigit() and len(p) <= 4 for p in parts):
        return None
    nums = [int(p) for p in parts]
    while len(nums) > 1 and nums[-1] == 0:
        nums.pop()
    return tuple(nums)


@dataclass
class UpdateInfo:
    version: str
    url: str          # đường dẫn tuyệt đối tới file cài
    sha256: str
    size: int
    notes: dict = field(default_factory=dict)
    required: bool = False  # bản đang chạy cũ hơn "min" → bắt buộc cập nhật

    def notes_for(self, lang: str) -> str:
        other = "en" if lang == "vi" else "vi"
        return (self.notes.get(lang) or self.notes.get(other) or "").strip()


def _secure_url(url: str) -> bool:
    parsed = urlparse(url)
    local = parsed.hostname in ("localhost", "127.0.0.1", "::1")
    return parsed.scheme == "https" or (parsed.scheme == "http" and local)


def default_download_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA") or str(Path.home())
    return Path(base) / "SkyAutoPlayer" / "updates"


class Updater:
    def __init__(self, server_url: str | None = None, public_key: str | None = None,
                 current_version: str | None = None, download_dir: Path | None = None,
                 install_dir: Path | None = None):
        self.server_url = (server_url if server_url is not None else
                           app_config.dev_override("SKY_LICENSE_SERVER", app_config.LICENSE_SERVER_URL)).rstrip("/")
        # Khoá cập nhật RIÊNG (không phải khoá license): khoá bí mật chỉ ở máy build, không ở máy chủ
        self.public_key = public_key if public_key is not None else \
            app_config.dev_override("SKY_UPDATE_PUBKEY", app_config.UPDATE_PUBLIC_KEY)
        self.current_version = current_version or app_config.APP_VERSION
        self.download_dir = Path(download_dir or default_download_dir())
        self.install_dir = Path(install_dir or app_config.BASE_DIR)

    @property
    def enabled(self) -> bool:
        """Kiểm tra cập nhật: luôn bật ở bản .exe; chạy source thì chỉ khi đặt SKY_UPDATE_CHECK=1 (để test)."""
        if not (self.server_url and self.public_key):
            return False
        return app_config.IS_PACKAGED or os.environ.get("SKY_UPDATE_CHECK") == "1"

    @property
    def can_install(self) -> bool:
        """Bản do trình cài đặt cài (có trình gỡ cạnh .exe) mới tự cài đè được."""
        return (app_config.IS_PACKAGED or os.environ.get("SKY_UPDATE_CHECK") == "1") and \
            (self.install_dir / "unins000.exe").is_file()

    # ---------------------------------------------------------------- kiểm tra

    def check(self) -> UpdateInfo | None:
        """Bản mới hơn bản đang chạy, hoặc None (không có / đã mới nhất). Lỗi → UpdateError."""
        if not (self.server_url and self.public_key):
            raise UpdateError("not_configured")
        if not _secure_url(self.server_url):
            raise UpdateError("insecure_url")
        req = urllib.request.Request(self.server_url + "/api/update",
                                     headers={"User-Agent": f"SkyAutoPlayer/{self.current_version}"})
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
                data = json.loads(resp.read(64 * 1024) or b"{}")
        except (urllib.error.URLError, OSError, ValueError):
            raise UpdateError("network") from None
        if not isinstance(data, dict) or not data.get("ok"):
            raise UpdateError("network")
        manifest = data.get("update")
        if not manifest:
            return None
        return self.parse_manifest(manifest)

    def parse_manifest(self, manifest) -> UpdateInfo | None:
        payload = self._verify(manifest)
        current = parse_version(self.current_version) or (0,)
        version = parse_version(payload.get("v"))
        if version is None:
            raise UpdateError("bad_manifest")
        if version <= current:
            return None  # đã là bản mới nhất (hoặc bản tin cũ bị phát lại → không hạ cấp)
        url = urljoin(self.server_url + "/", str(payload.get("url") or ""))
        sha = str(payload.get("sha256") or "").lower()
        size = payload.get("size")
        if (not _secure_url(url) or len(sha) != 64 or any(c not in "0123456789abcdef" for c in sha)
                or not isinstance(size, int) or not 0 < size <= MAX_SETUP_SIZE):
            raise UpdateError("bad_manifest")
        notes = payload.get("notes") if isinstance(payload.get("notes"), dict) else {}
        min_version = parse_version(payload.get("min"))
        return UpdateInfo(version=str(payload["v"]), url=url, sha256=sha, size=size,
                          notes={k: str(v) for k, v in notes.items() if k in ("vi", "en")},
                          required=bool(min_version and current < min_version))

    def _verify(self, manifest, kind: str = "update") -> dict:
        try:
            from cryptography.exceptions import InvalidSignature
            from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
        except ImportError:
            raise UpdateError("bad_signature") from None
        try:
            pub = Ed25519PublicKey.from_public_bytes(base64.b64decode(self.public_key))
            payload = base64.b64decode(manifest["payload"])
            pub.verify(base64.b64decode(manifest["sig"]), payload)
            data = json.loads(payload)
        except InvalidSignature:
            raise UpdateError("bad_signature") from None
        except (KeyError, TypeError, ValueError):
            raise UpdateError("bad_manifest") from None
        # Bắt buộc đúng loại ("update" / "omr" — phòng khi lỡ dùng chung khoá với phiếu license hoặc lẫn bản tin)
        if not isinstance(data, dict) or data.get("t") != kind:
            raise UpdateError("bad_manifest")
        return data

    # -------------------------------------------------------------------- tải

    def setup_path(self, info: UpdateInfo) -> Path:
        return self.download_dir / f"SkyAutoPlayer-Setup-{info.version}.exe"

    def download(self, info: UpdateInfo, progress=None, cancel: threading.Event | None = None) -> Path:
        """Tải file cài (hoặc dùng lại file đã tải đúng SHA-256). progress(đã_tải, tổng) gọi từ luồng này."""
        dest = self.setup_path(info)
        if dest.is_file() and dest.stat().st_size == info.size and _sha256(dest) == info.sha256:
            if progress:
                progress(info.size, info.size)
            return dest
        self.download_dir.mkdir(parents=True, exist_ok=True)
        self._clean(keep=dest.name)
        return download_verified(info.url, dest, info.sha256, info.size, progress, cancel,
                                 f"SkyAutoPlayer/{self.current_version}")

    def _clean(self, keep: str):
        """Xoá file cài cũ / tải dở của các bản khác."""
        try:
            for p in self.download_dir.iterdir():
                if p.name != keep and p.name.startswith("SkyAutoPlayer-Setup-"):
                    _unlink(p)
        except OSError:
            pass

    # ------------------------------------------------------------------ cài đặt

    def install_command(self, setup: Path, lang: str) -> list[str]:
        # Không dùng /SUPPRESSMSGBOXES: nếu file đang bị khoá, người dùng còn thấy hộp "Thử lại" thay vì
        # trình cài tự huỷ. /UPDATE=1 → trình cài chờ app đóng hẳn rồi mở lại app sau khi cài xong.
        return [str(setup), "/SILENT", "/NORESTART", "/UPDATE=1", f"/LANG={lang}"]

    def install(self, info: UpdateInfo, setup: Path, lang: str) -> None:
        """Chạy trình cài đặt (tách khỏi app). Gọi xong thì app phải tự thoát ngay."""
        if not self.can_install:
            raise UpdateError("not_installable")
        if not setup.is_file() or setup.stat().st_size != info.size or _sha256(setup) != info.sha256:
            raise UpdateError("bad_file")  # file bị đổi sau khi tải
        flags = 0
        if sys.platform == "win32":
            flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
        try:
            subprocess.Popen(self.install_command(setup, lang), cwd=str(setup.parent), close_fds=True,
                             creationflags=flags)
        except OSError:
            raise UpdateError("launch_failed") from None


def download_verified(url: str, dest: Path, sha256: str, size: int, progress=None,
                      cancel: threading.Event | None = None, user_agent: str = "SkyAutoPlayer") -> Path:
    """Tải `url` về `dest` (qua file .part), chỉ giữ khi đúng kích thước + SHA-256 (đã lấy từ bản tin ký số).
    Dùng chung cho file cài bản cập nhật và gói đọc ảnh / PDF (omr_pack.py)."""
    part = dest.with_name(dest.name + ".part")
    h = hashlib.sha256()
    done = 0
    req = urllib.request.Request(url, headers={"User-Agent": user_agent})
    try:
        with urllib.request.urlopen(req, timeout=DOWNLOAD_TIMEOUT) as resp, open(part, "wb") as out:
            if not _secure_url(resp.geturl()):  # bị chuyển hướng sang http thường
                raise UpdateError("insecure_url")
            while True:
                if cancel is not None and cancel.is_set():
                    raise UpdateError("cancelled")
                chunk = resp.read(CHUNK)
                if not chunk:
                    break
                done += len(chunk)
                if done > size:
                    raise UpdateError("bad_file")
                h.update(chunk)
                out.write(chunk)
                if progress:
                    progress(done, size)
    except UpdateError:
        _unlink(part)
        raise
    except (urllib.error.URLError, OSError, ValueError):
        _unlink(part)
        raise UpdateError("network") from None
    if done != size or h.hexdigest() != sha256:
        _unlink(part)
        raise UpdateError("bad_file")
    os.replace(part, dest)
    return dest


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _unlink(path: Path):
    try:
        path.unlink()
    except OSError:
        pass

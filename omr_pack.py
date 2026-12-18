"""
omr_pack.py
-----------
Gói đọc ảnh / PDF bản nhạc (OMR) dựng sẵn — người dùng KHÔNG cần cài Python hay phần mềm nào khác.

Bản .exe không nhúng homr (nặng ~450 MB). Khi người dùng bấm «Cài công cụ đọc PDF» (trang Convert):
  1. check(): GET /api/omr trên máy chủ license → bản tin ký Ed25519 bằng KHOÁ CẬP NHẬT (ký offline trên máy
     build: installer/sign_update.py sign-omr), loại "t": "omr" → url / SHA-256 / kích thước gói.
  2. download(): tải zip về %LOCALAPPDATA%\\SkyAutoPlayer\\downloads, so kích thước + SHA-256 với bản tin.
  3. install(): giải nén (chặn ../, đường dẫn tuyệt đối, zip phình quá lớn) vào <thư mục app>/omr-runtime.new,
     rồi mới thay omr-runtime và ghi file đánh dấu .installed SAU CÙNG → giải nén dở không bao giờ bị coi là
     dùng được. score_importer chạy homr (gói 1.x cũ: oemer) bằng omr-runtime/python.exe (Python nhúng chính thức, có sẵn
     thư viện + model — installer/build_omr_pack.py).

Chạy source thì mặc định vẫn dùng setup_omr.bat (.venv-omr); đặt SKY_OMR_PACK=1 để thử cách tải gói.
"""

import json
import os
import shutil
import threading
import urllib.error
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from urllib.parse import urljoin

import app_config
import updater
from updater import UpdateError

PACK_DIR_NAME = "omr-runtime"
MARKER = ".installed"
MAX_PACK_SIZE = 1024 * 1024 * 1024          # file zip tối đa (khớp server/releases.MAX_OMR_SIZE)
MAX_UNPACKED = 4 * 1024 * 1024 * 1024       # tổng dung lượng sau giải nén (chặn zip bomb)
MAX_FILES = 60000
SPACE_FACTOR = 4                            # cần trống ~ (zip + giải nén) ≈ 4 × kích thước zip


@dataclass
class PackInfo:
    version: str
    url: str
    sha256: str
    size: int


def pack_dir(base: Path | None = None) -> Path:
    return Path(base or app_config.BASE_DIR) / PACK_DIR_NAME


def installed_python(base: Path | None = None) -> Path | None:
    """python.exe của gói đã cài xong (có file đánh dấu), None nếu chưa cài / cài dở."""
    d = pack_dir(base)
    python = d / "python.exe"
    return python if (d / MARKER).is_file() and python.is_file() else None


def installed_version(base: Path | None = None) -> str | None:
    try:
        return json.loads((pack_dir(base) / MARKER).read_text(encoding="utf-8")).get("v")
    except (OSError, ValueError, AttributeError):
        return None


def use_pack() -> bool:
    """Bản .exe luôn tải gói; chạy source chỉ khi SKY_OMR_PACK=1 (để test)."""
    return app_config.IS_PACKAGED or os.environ.get("SKY_OMR_PACK") == "1"


def default_download_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA") or str(Path.home())
    return Path(base) / "SkyAutoPlayer" / "downloads"


class OmrPack:
    """Kiểm bản tin + tải gói. sound_pack.SoundPack kế thừa, chỉ đổi các hằng số dưới đây và cách cài."""

    ROUTE = "/api/omr"
    KIND = "omr"                            # trường "t" trong bản tin ký số
    FILE_PREFIX = "SkyAutoPlayer-OMR"
    MAX_SIZE = MAX_PACK_SIZE
    SPACE_FACTOR = SPACE_FACTOR

    def __init__(self, server_url: str | None = None, public_key: str | None = None,
                 base_dir: Path | None = None, download_dir: Path | None = None):
        # Dùng chung máy chủ + khoá kiểm chữ ký với bản cập nhật (updater.Updater)
        self._up = updater.Updater(server_url=server_url, public_key=public_key)
        self.base_dir = Path(base_dir or app_config.BASE_DIR)
        self.download_dir = Path(download_dir or default_download_dir())

    # ------------------------------------------------------------------ kiểm tra

    def check(self) -> PackInfo:
        """Gói đang phát hành trên máy chủ. Không có gói → UpdateError('no_pack')."""
        up = self._up
        if not (up.server_url and up.public_key):
            raise UpdateError("not_configured")
        if not updater._secure_url(up.server_url):
            raise UpdateError("insecure_url")
        req = urllib.request.Request(up.server_url + self.ROUTE,
                                     headers={"User-Agent": f"SkyAutoPlayer/{up.current_version}"})
        try:
            with urllib.request.urlopen(req, timeout=updater.TIMEOUT) as resp:
                data = json.loads(resp.read(64 * 1024) or b"{}")
        except (urllib.error.URLError, OSError, ValueError):
            raise UpdateError("network") from None
        if not isinstance(data, dict) or not data.get("ok"):
            raise UpdateError("network")
        if not data.get("pack"):
            raise UpdateError("no_pack")
        return self.parse_manifest(data["pack"])

    def parse_manifest(self, manifest) -> PackInfo:
        payload = self._up._verify(manifest, self.KIND)
        version = str(payload.get("v") or "")
        url = urljoin(self._up.server_url + "/", str(payload.get("url") or ""))
        sha = str(payload.get("sha256") or "").lower()
        size = payload.get("size")
        if (updater.parse_version(version) is None or not updater._secure_url(url) or len(sha) != 64
                or any(c not in "0123456789abcdef" for c in sha)
                or not isinstance(size, int) or not 0 < size <= self.MAX_SIZE):
            raise UpdateError("bad_manifest")
        return PackInfo(version=version, url=url, sha256=sha, size=size)

    # ---------------------------------------------------------------------- tải

    def zip_path(self, info: PackInfo) -> Path:
        return self.download_dir / f"{self.FILE_PREFIX}-{info.version}.zip"

    def download(self, info: PackInfo, progress=None, cancel: threading.Event | None = None) -> Path:
        dest = self.zip_path(info)
        if dest.is_file() and dest.stat().st_size == info.size and updater._sha256(dest) == info.sha256:
            if progress:
                progress(info.size, info.size)
            return dest
        self._check_space(info.size * self.SPACE_FACTOR)
        self.download_dir.mkdir(parents=True, exist_ok=True)
        return updater.download_verified(info.url, dest, info.sha256, info.size, progress, cancel,
                                         f"SkyAutoPlayer/{self._up.current_version}")

    def _check_space(self, need: int):
        for where in (self.base_dir, self.download_dir):
            probe = where
            while not probe.exists() and probe != probe.parent:
                probe = probe.parent
            try:
                if shutil.disk_usage(probe).free < need:
                    raise UpdateError("disk_full")
            except OSError:
                pass

    # ----------------------------------------------------------------- cài đặt

    def install(self, zip_file: Path, info: PackInfo, progress=None) -> Path:
        """Giải nén gói (đã kiểm SHA-256 lúc tải) vào <app>/omr-runtime. Trả về python.exe."""
        target = pack_dir(self.base_dir)
        staging = target.with_name(PACK_DIR_NAME + ".new")
        old = target.with_name(PACK_DIR_NAME + ".old")
        for leftover in (staging, old):
            shutil.rmtree(leftover, ignore_errors=True)
        try:
            with zipfile.ZipFile(zip_file) as z:
                members = _safe_members(z)
                staging.mkdir(parents=True)
                for i, m in enumerate(members, 1):
                    z.extract(m, staging)
                    if progress and (i % 200 == 0 or i == len(members)):
                        progress(i, len(members))
        except UpdateError:
            shutil.rmtree(staging, ignore_errors=True)
            raise
        except (zipfile.BadZipFile, OSError, ValueError):
            shutil.rmtree(staging, ignore_errors=True)
            raise UpdateError("bad_pack") from None
        if not (staging / "python.exe").is_file():
            shutil.rmtree(staging, ignore_errors=True)
            raise UpdateError("bad_pack")
        try:
            if target.exists():
                os.replace(target, old)  # gói cũ đang chạy oemer → Windows không cho đổi tên → báo "in_use"
            os.replace(staging, target)
        except OSError:
            shutil.rmtree(staging, ignore_errors=True)
            raise UpdateError("in_use") from None
        shutil.rmtree(old, ignore_errors=True)
        # Đánh dấu SAU CÙNG: có file này mới coi là cài xong (installed_python)
        (target / MARKER).write_text(json.dumps({"v": info.version, "sha256": info.sha256}), encoding="utf-8")
        updater._unlink(zip_file)  # giải phóng ổ đĩa, gói đã giải nén
        return target / "python.exe"


def _safe_members(z: zipfile.ZipFile) -> list[zipfile.ZipInfo]:
    """Danh sách file trong zip, từ chối đường dẫn đi ra ngoài thư mục đích hoặc tổng dung lượng bất thường."""
    members = z.infolist()
    if not members or len(members) > MAX_FILES:
        raise UpdateError("bad_pack")
    total = 0
    for m in members:
        name = m.filename
        parts = PurePosixPath(name).parts
        if (not name or "\\" in name or ":" in name or name.startswith("/") or ".." in parts
                or name == MARKER or (parts and parts[0] == MARKER)):
            raise UpdateError("bad_pack")
        total += m.file_size
        if total > MAX_UNPACKED:
            raise UpdateError("bad_pack")
    return members

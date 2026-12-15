"""
bug_report.py
-------------
Phía app của «Báo lỗi» (máy chủ: server/bug_reports.py): gửi mô tả + ảnh / video. Không cần đăng nhập; đang đăng
nhập thì báo lỗi kèm tài khoản để nhà phát triển liên hệ lại.

    client = BugReportClient(license_client.get_client())
    result = client.send("Mở app không lên...", "fb.com/abc", [Path("loi.png"), Path("quay.mp4")], on_progress)
    result = {"id": 12, "failed": [(Path, mã lỗi), ...]}     # mô tả đã tới nơi; file nào hỏng thì nằm trong failed

Ảnh được thu nhỏ + nén lại trước khi gửi (license_client.prepare_image — bỏ luôn EXIF: vị trí, loại máy). Video gửi
nguyên file, đọc theo khúc nên không nạp hết vào RAM. Gọi trong luồng phụ. Lỗi → CommunityError(code).
"""

import io
import json
import platform
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import app_config
import license_client
from community_client import CommunityClient, CommunityError

IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif")
VIDEO_EXTS = (".mp4", ".mov", ".webm", ".mkv", ".avi", ".m4v")
MAX_FILES = 5                       # các số này = server/bug_reports.py
MAX_VIDEO = 90 * 1024 * 1024
MIN_DESCRIPTION, MAX_DESCRIPTION = 10, 4000
FILE_TIMEOUT = 120                  # giây đứng im tối đa khi đang gửi 1 file


def system_info() -> str:
    """Phiên bản Windows — thứ duy nhất về máy được gửi kèm (hiện cho người dùng thấy trước khi gửi)."""
    try:
        if sys.platform == "win32":
            v = sys.getwindowsversion()
            build = max(v.build, v.platform_version[2] if v.platform_version else 0)  # mỗi nguồn có lúc báo thấp hơn thật
            return f"Windows {11 if build >= 22000 else v.major} (build {build})"
        return platform.platform()[:100]
    except (OSError, AttributeError, ValueError):
        return ""


def kind_of(path) -> str | None:
    """"image" | "video" | None (không nhận), theo đuôi file. Máy chủ kiểm lại bằng nội dung."""
    ext = Path(path).suffix.lower()
    return "image" if ext in IMAGE_EXTS else "video" if ext in VIDEO_EXTS else None


def check_file(path) -> str | None:
    """Mã lỗi nếu file không gửi được, None nếu ổn — kiểm ngay lúc chọn để khỏi chờ tải lên mới biết."""
    kind = kind_of(path)
    if kind is None:
        return "bug_bad_file"
    try:
        size = Path(path).stat().st_size
    except OSError:
        return "bug_bad_file"
    if size > (license_client.MAX_SOURCE_IMAGE if kind == "image" else MAX_VIDEO):
        return "bug_file_too_large"
    return None if size >= 100 else "bug_bad_file"


class _Progress:
    """Luồng đọc cho urllib, báo số byte đã đưa lên mạng."""

    def __init__(self, raw, on_read):
        self.raw, self.on_read = raw, on_read

    def read(self, size=-1):
        data = self.raw.read(size if size and size > 0 else 64 * 1024)
        self.on_read(len(data))
        return data


class BugReportClient(CommunityClient):
    def send(self, description: str, contact: str, files, on_progress=None) -> dict:
        """on_progress(phần đã gửi 0..1) gọi từ luồng đang chạy. Lỗi ở bước mô tả → ném; lỗi từng file → failed."""
        files = [Path(f) for f in files]
        resp = self._request("/api/bug-report", {
            "description": description[:MAX_DESCRIPTION], "contact": contact, "source": "app",
            "app_version": app_config.APP_VERSION, "system": system_info(),
            "token": self.license.token or ""})
        report = on_progress or (lambda _x: None)
        ready, failed = [], []
        for path in files:
            try:
                ready.append((path, *self._prepare(path)))
            except CommunityError as exc:
                failed.append((path, exc.code))
        total = sum(size for _p, _d, size in ready) or 1
        base = 0
        for path, data, size in ready:
            sent = [0]

            def on_read(n, start=base, sent=sent):
                sent[0] += n
                report(min(1.0, (start + sent[0]) / total))
            try:
                with (io.BytesIO(data) if data is not None else open(path, "rb")) as f:
                    self._upload(resp, path.name, _Progress(f, on_read), size)
            except CommunityError as exc:
                failed.append((path, exc.code))
            except OSError:  # file bị xoá / khoá trong lúc gửi
                failed.append((path, "bug_bad_file"))
            base += size
            report(base / total)
        return {"id": resp.get("id"), "failed": failed}

    @staticmethod
    def _prepare(path: Path) -> tuple[bytes | None, int]:
        """Ảnh → JPEG đã nén; video → (None, cỡ file) để đọc thẳng từ đĩa."""
        code = check_file(path)
        if code:
            raise CommunityError(code)
        if kind_of(path) == "video":
            return None, path.stat().st_size
        try:
            data = license_client.prepare_image(path)
        except license_client.LicenseError as exc:
            raise CommunityError("bug_file_too_large" if exc.code == "image_too_large" else "bug_bad_file") from None
        return data, len(data)

    def _upload(self, report: dict, name: str, stream, size: int) -> None:
        # _request vừa chạy với cùng server_url nên địa chỉ đã được kiểm là https / localhost
        req = urllib.request.Request(self.server_url + "/api/bug-report/file", data=stream, method="POST", headers={
            "Content-Type": "application/octet-stream", "Content-Length": str(size),
            "X-Report-Id": str(report.get("id")), "X-Upload-Key": str(report.get("upload_key")),
            "X-File-Name": urllib.parse.quote(name[:100]),
            "User-Agent": f"SkyAutoPlayer/{app_config.APP_VERSION}"})
        try:
            with urllib.request.urlopen(req, timeout=FILE_TIMEOUT) as r:
                ok = bool(json.loads(r.read().decode("utf-8")).get("ok"))
        except urllib.error.HTTPError as exc:
            with exc:
                try:
                    code = json.loads(exc.read().decode("utf-8")).get("error")
                except (ValueError, OSError, AttributeError):
                    code = None
            raise CommunityError(code or f"http_{exc.code}") from None
        except (urllib.error.URLError, TimeoutError, ConnectionError, ValueError):
            raise CommunityError("network") from None
        if not ok:
            raise CommunityError("server_error")

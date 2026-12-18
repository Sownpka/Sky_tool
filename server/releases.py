"""
releases.py
-----------
Phát hành bản cập nhật cho app đã cài (máy chủ license giữ luôn file cài đặt).

KHOÁ KÝ BẢN CẬP NHẬT KHÔNG Ở TRÊN MÁY CHỦ. Bản tin được ký OFFLINE trên máy Windows build app
(installer/sign_update.py, khoá riêng — khác khoá ký phiếu license), app kiểm bằng UPDATE_PUBLIC_KEY nhúng sẵn.
Máy chủ / đường truyền bị chiếm cũng không ký được bản tin giả → không đẩy được file lạ xuống máy khách;
tệ nhất là phát lại một bản tin thật cũ hơn (app vẫn chỉ nhận bản MỚI HƠN bản đang chạy).

Bản tin (data/update.json) = {"payload": base64(JSON), "sig": base64(Ed25519)}, payload:
    {"t": "update", "v": phiên bản, "url": "/download/<tên file>?sha=<12 ký tự đầu SHA-256>", "sha256", "size",
     "notes": {"vi", "en"}, "min": phiên bản tối thiểu (bắt buộc cập nhật) hoặc "", "iat"}
"?sha=" làm mỗi nội dung có URL riêng → proxy (Cloudflare) không trả nhầm file cũ đã cache cùng tên.

Phát hành: `admin.py release <file cài> --manifest <update.json đã ký>` (publish_update.ps1 làm hộ):
máy chủ kiểm bản tin khớp file (phiên bản, tên, SHA-256, kích thước) rồi chép file vào data/releases/ và
ghi update.json y nguyên. Máy chủ chỉ phục vụ file có tên đúng mẫu FILE_RE (không đi ra ngoài thư mục được).

Gói đọc ảnh / PDF (OMR — installer/build_omr_pack.py): cùng cách làm, bản tin riêng data/omr.json có
"t": "omr" (app không nhầm với bản cập nhật), file SkyAutoPlayer-OMR-<v>.zip (OMR_FILE_RE). Phát hành bằng
`admin.py omr-release <zip> --manifest <omr.json đã ký>` (publish_omr_pack.ps1 làm hộ).
Gói OMR nặng (~260 MB) có thể nằm trên GitHub Releases của repo công khai thay vì máy chủ nhà: ký bản tin với
url = link GitHub (sign_update.py sign-omr --url), máy chủ chỉ giữ bản tin (`admin.py omr-release --manifest`,
không cần file). App vẫn kiểm chữ ký + kích thước + SHA-256 nên file trên GitHub bị tráo cũng không cài được.

Gói tiếng nhạc cụ cho nghe thử (sound_pack.py): bản tin data/sounds.json có "t": "sounds", file
SkyAutoPlayer-Sounds-<v>.zip (SOUNDS_FILE_RE), luôn để trên máy chủ này. Phát hành bằng
`admin.py sounds-release <zip> --manifest <sounds.json đã ký>` (publish_sound_pack.ps1 làm hộ);
`admin.py sounds-withdraw` gỡ cả bản tin lẫn file.
"""

import base64
import hashlib
import json
import os
import re
import shutil
import time
from pathlib import Path
from urllib.parse import urlsplit

VERSION_RE = re.compile(r"^\d{1,4}(\.\d{1,4}){1,3}$")
FILE_RE = re.compile(r"^SkyAutoPlayer-Setup-\d{1,4}(\.\d{1,4}){1,3}\.exe$")
OMR_FILE_RE = re.compile(r"^SkyAutoPlayer-OMR-\d{1,4}(\.\d{1,4}){1,3}\.zip$")
SOUNDS_FILE_RE = re.compile(r"^SkyAutoPlayer-Sounds-\d{1,4}(\.\d{1,4}){1,3}\.zip$")
# Link tải gói OMR trên GitHub Releases: https://github.com/<chủ>/<repo>/releases/download/<tag>/<tên gói>
GITHUB_OMR_URL_RE = re.compile(r"^https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/releases/download/"
                               r"[A-Za-z0-9][A-Za-z0-9_.+-]*/(SkyAutoPlayer-OMR-\d{1,4}(?:\.\d{1,4}){1,3}\.zip)$")
MAX_SETUP_SIZE = 300 * 1024 * 1024
MAX_OMR_SIZE = 1024 * 1024 * 1024
MAX_SOUNDS_SIZE = 50 * 1024 * 1024
MAX_NOTES = 4000
KEEP_RELEASES = 2  # giữ bản mới + 1 bản trước (app đang tải dở bản trước vẫn tải xong được)


class ReleaseError(Exception):
    pass


def parse_version(text) -> tuple[int, ...] | None:
    text = str(text or "").strip()
    if not VERSION_RE.match(text):
        return None
    parts = [int(p) for p in text.split(".")]
    while len(parts) > 1 and parts[-1] == 0:  # 1.1 == 1.1.0
        parts.pop()
    return tuple(parts)


def file_name(version: str) -> str:
    return f"SkyAutoPlayer-Setup-{version}.exe"


def omr_file_name(version: str) -> str:
    return f"SkyAutoPlayer-OMR-{version}.zip"


def sounds_file_name(version: str) -> str:
    return f"SkyAutoPlayer-Sounds-{version}.zip"


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def make_update(update_key, version: str, url: str, sha256: str, size: int, notes: dict,
                min_version: str = "") -> dict:
    """Ký bản tin bằng KHOÁ CẬP NHẬT (chỉ gọi trên máy build — sign_update.py / test)."""
    return _signed(update_key, {"t": "update", "v": version, "url": url, "sha256": sha256, "size": int(size),
                                "notes": notes, "min": min_version, "iat": int(time.time())})


def make_omr(update_key, version: str, url: str, sha256: str, size: int) -> dict:
    """Bản tin gói đọc ảnh / PDF, ký bằng khoá cập nhật (máy build / test)."""
    return _signed(update_key, {"t": "omr", "v": version, "url": url, "sha256": sha256, "size": int(size),
                                "iat": int(time.time())})


def make_sounds(update_key, version: str, url: str, sha256: str, size: int) -> dict:
    """Bản tin gói tiếng nhạc cụ, ký bằng khoá cập nhật (máy build / test)."""
    return _signed(update_key, {"t": "sounds", "v": version, "url": url, "sha256": sha256, "size": int(size),
                                "iat": int(time.time())})


def _signed(update_key, data: dict) -> dict:
    payload = json.dumps(data, separators=(",", ":"), sort_keys=True, ensure_ascii=False).encode("utf-8")
    return {"payload": base64.b64encode(payload).decode(), "sig": base64.b64encode(update_key.sign(payload)).decode()}


def read_update(update_path: Path) -> dict | None:
    """Bản tin đang phát hành ({payload, sig}) hoặc None. Đọc lại mỗi lần → phát hành không cần khởi động lại."""
    try:
        data = json.loads(Path(update_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if isinstance(data, dict) and isinstance(data.get("payload"), str) and isinstance(data.get("sig"), str):
        return {"payload": data["payload"], "sig": data["sig"]}
    return None


def current_info(update_path: Path) -> dict | None:
    """Nội dung (đã giải) bản tin đang phát hành — để admin xem, KHÔNG kiểm chữ ký."""
    data = read_update(update_path)
    if not data:
        return None
    try:
        return json.loads(base64.b64decode(data["payload"]))
    except ValueError:
        return None


def file_name_from_url(url: str) -> str:
    """Tên file cuối đường dẫn của url bản phát hành, bỏ ?query (vd ?sha=…) và #fragment."""
    return urlsplit(str(url or "")).path.rsplit("/", 1)[-1]


def release_file(releases_dir: Path, name: str) -> Path | None:
    """File cài / gói OMR / gói tiếng để tải về, chỉ khi tên đúng mẫu (chặn ../, đường dẫn tuyệt đối, file lạ)."""
    if not any(pattern.match(name or "") for pattern in (FILE_RE, OMR_FILE_RE, SOUNDS_FILE_RE)):
        return None
    path = Path(releases_dir) / name
    return path if path.is_file() else None


def _check_file(src: Path, magic: bytes, max_size: int, what: str) -> int:
    try:
        size = src.stat().st_size
        with open(src, "rb") as f:
            head = f.read(len(magic))
    except OSError:
        raise ReleaseError(f"Không đọc được file: {src}") from None
    if head != magic:
        raise ReleaseError(f"File không phải {what}.")
    if not 0 < size <= max_size:
        raise ReleaseError(f"File quá lớn (tối đa {max_size // 1024 // 1024} MB).")
    return size


def _check_setup_file(src: Path) -> int:
    return _check_file(src, b"MZ", MAX_SETUP_SIZE, "chương trình Windows (.exe)")


def _check_omr_file(src: Path) -> int:
    return _check_file(src, b"PK\x03\x04", MAX_OMR_SIZE, "file zip")


def _check_sounds_file(src: Path) -> int:
    return _check_file(src, b"PK\x03\x04", MAX_SOUNDS_SIZE, "file zip")


def _write_atomic(path: Path, text: str):
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def download_url(version: str, digest: str) -> str:
    return f"/download/{file_name(version)}?sha={digest[:12]}"


def omr_download_url(version: str, digest: str) -> str:
    return f"/download/{omr_file_name(version)}?sha={digest[:12]}"


def sounds_download_url(version: str, digest: str) -> str:
    return f"/download/{sounds_file_name(version)}?sha={digest[:12]}"


def external_omr_url_ok(url, version: str) -> bool:
    """url là link GitHub Releases đúng mẫu, tên file khớp phiên bản gói."""
    m = GITHUB_OMR_URL_RE.match(url if isinstance(url, str) else "")
    return bool(m) and m.group(1) == omr_file_name(version)


def sign(update_key, src, version: str, notes_vi: str = "", notes_en: str = "", required: bool = False) -> dict:
    """Bản tin đã ký cho file cài `src` (chạy trên máy build, có khoá cập nhật)."""
    if parse_version(version) is None:
        raise ReleaseError("Phiên bản phải có dạng số, vd 1.1.0")
    src = Path(src)
    size = _check_setup_file(src)
    digest = sha256_file(src)
    notes = {"vi": (notes_vi or "").strip()[:MAX_NOTES], "en": (notes_en or "").strip()[:MAX_NOTES]}
    return make_update(update_key, version, download_url(version, digest), digest, size, notes,
                       version if required else "")


def sign_omr(update_key, src, version: str, url: str | None = None) -> dict:
    """Bản tin đã ký cho gói OMR `src` (máy build). url = link GitHub Releases nếu gói để trên GitHub,
    None = máy chủ license tự phục vụ file (/download/...)."""
    if parse_version(version) is None:
        raise ReleaseError("Phiên bản phải có dạng số, vd 1.0")
    if url is not None and not external_omr_url_ok(url, version):
        raise ReleaseError(f"Link GitHub phải có dạng https://github.com/<chủ>/<repo>/releases/download/<tag>/"
                           f"{omr_file_name(version)}")
    src = Path(src)
    size = _check_omr_file(src)
    digest = sha256_file(src)
    return make_omr(update_key, version, url or omr_download_url(version, digest), digest, size)


def sign_sounds(update_key, src, version: str) -> dict:
    """Bản tin đã ký cho gói tiếng nhạc cụ `src` (máy build)."""
    if parse_version(version) is None:
        raise ReleaseError("Phiên bản phải có dạng số, vd 1.0")
    src = Path(src)
    size = _check_sounds_file(src)
    digest = sha256_file(src)
    return make_sounds(update_key, version, sounds_download_url(version, digest), digest, size)


def decode_manifest(manifest, kind: str = "update") -> dict:
    """Giải payload (KHÔNG kiểm chữ ký — máy chủ không giữ khoá cập nhật; app mới kiểm)."""
    try:
        data = json.loads(base64.b64decode(manifest["payload"], validate=True))
        base64.b64decode(manifest["sig"], validate=True)
    except (KeyError, TypeError, ValueError):
        raise ReleaseError("File bản tin (update.json) hỏng.") from None
    if not isinstance(data, dict) or data.get("t") != kind:
        what = {"update": "cập nhật", "omr": "gói đọc ảnh / PDF", "sounds": "gói tiếng nhạc cụ"}.get(kind, kind)
        raise ReleaseError(f"File bản tin không phải bản tin {what}.")
    return data


def publish(src, manifest: dict, releases_dir: Path, update_path: Path, force: bool = False) -> dict:
    """Phát hành file cài `src` kèm bản tin đã ký sẵn `manifest`. Trả về nội dung bản tin (đã giải)."""
    info = decode_manifest(manifest)
    version = str(info.get("v") or "")
    ver = parse_version(version)
    if ver is None:
        raise ReleaseError("Phiên bản trong bản tin không hợp lệ.")
    old = current_info(update_path)
    old_ver = parse_version((old or {}).get("v"))
    if old_ver is not None and ver <= old_ver and not force:
        raise ReleaseError(f"Đang phát hành {old['v']} — phiên bản mới phải lớn hơn (app chỉ cập nhật lên bản "
                           "mới hơn). Dùng --force nếu thật sự muốn thay.")
    src = Path(src)
    size = _check_setup_file(src)
    digest = sha256_file(src)
    if info.get("sha256") != digest or info.get("size") != size:
        raise ReleaseError("Bản tin không khớp file cài (SHA-256 / kích thước) — ký lại cho đúng file.")
    if info.get("url") != download_url(version, digest):
        raise ReleaseError("Đường dẫn tải trong bản tin không đúng mẫu.")

    releases_dir = Path(releases_dir)
    releases_dir.mkdir(parents=True, exist_ok=True)
    name = file_name(version)
    dest = releases_dir / name
    if src.resolve() != dest.resolve():
        tmp = releases_dir / (name + ".part")
        shutil.copyfile(src, tmp)
        os.replace(tmp, dest)
    _write_atomic(Path(update_path), json.dumps({"payload": manifest["payload"], "sig": manifest["sig"]}, indent=2))
    _prune(releases_dir, keep=name)
    return current_info(update_path)


def publish_omr(src, manifest: dict, releases_dir: Path, omr_path: Path) -> dict:
    """Phát hành gói OMR `src` kèm bản tin đã ký `manifest` (ghi data/omr.json). App luôn lấy gói đang phát
    hành khi người dùng bấm cài, nên không bắt phiên bản phải tăng.
    Bản tin trỏ tới GitHub Releases → không cần `src` (có thì vẫn so khớp), máy chủ không giữ file."""
    info = decode_manifest(manifest, "omr")
    version = str(info.get("v") or "")
    if parse_version(version) is None:
        raise ReleaseError("Phiên bản trong bản tin không hợp lệ.")
    if external_omr_url_ok(info.get("url"), version):
        if src is not None:
            src = Path(src)
            if info.get("sha256") != sha256_file(src) or info.get("size") != _check_omr_file(src):
                raise ReleaseError("Bản tin không khớp file gói (SHA-256 / kích thước) — ký lại cho đúng file.")
        _write_atomic(Path(omr_path), json.dumps({"payload": manifest["payload"], "sig": manifest["sig"]}, indent=2))
        return current_info(omr_path)
    if src is None:
        raise ReleaseError("Thiếu file gói (bản tin trỏ tới máy chủ này, không phải GitHub).")
    src = Path(src)
    _check_pack(src, info, _check_omr_file(src), omr_download_url)
    _store_pack(src, manifest, releases_dir, omr_path, omr_file_name(version), OMR_FILE_RE, "SkyAutoPlayer-OMR-")
    return current_info(omr_path)


def publish_sounds(src, manifest: dict, releases_dir: Path, sounds_path: Path) -> dict:
    """Phát hành gói tiếng nhạc cụ `src` kèm bản tin đã ký `manifest` (ghi data/sounds.json)."""
    info = decode_manifest(manifest, "sounds")
    version = str(info.get("v") or "")
    if parse_version(version) is None:
        raise ReleaseError("Phiên bản trong bản tin không hợp lệ.")
    src = Path(src)
    _check_pack(src, info, _check_sounds_file(src), sounds_download_url)
    _store_pack(src, manifest, releases_dir, sounds_path, sounds_file_name(version), SOUNDS_FILE_RE,
                "SkyAutoPlayer-Sounds-")
    return current_info(sounds_path)


def withdraw_sounds(releases_dir: Path, sounds_path: Path) -> bool:
    """Gỡ gói tiếng: app thôi thấy gói VÀ link tải cũ cũng hết dùng được (xoá mọi file gói tiếng)."""
    found = withdraw(sounds_path)
    releases_dir = Path(releases_dir)
    for p in (releases_dir.iterdir() if releases_dir.is_dir() else ()):
        if SOUNDS_FILE_RE.match(p.name):
            p.unlink()
            found = True
    return found


def _check_pack(src: Path, info: dict, size: int, url_of):
    digest = sha256_file(src)
    if info.get("sha256") != digest or info.get("size") != size:
        raise ReleaseError("Bản tin không khớp file gói (SHA-256 / kích thước) — ký lại cho đúng file.")
    if info.get("url") != url_of(str(info.get("v")), digest):
        raise ReleaseError("Đường dẫn tải trong bản tin không đúng mẫu.")


def _store_pack(src: Path, manifest: dict, releases_dir: Path, manifest_path: Path, name: str, pattern, prefix: str):
    """Chép gói vào releases/ rồi mới ghi bản tin; xoá các gói cùng loại quá cũ."""
    releases_dir = Path(releases_dir)
    releases_dir.mkdir(parents=True, exist_ok=True)
    dest = releases_dir / name
    if src.resolve() != dest.resolve():
        tmp = releases_dir / (name + ".part")
        shutil.copyfile(src, tmp)
        os.replace(tmp, dest)
    _write_atomic(Path(manifest_path), json.dumps({"payload": manifest["payload"], "sig": manifest["sig"]}, indent=2))
    _prune(releases_dir, keep=name, pattern=pattern, prefix=prefix)


def _prune(releases_dir: Path, keep: str, pattern=FILE_RE, prefix: str = "SkyAutoPlayer-Setup-"):
    files = sorted((p for p in releases_dir.iterdir() if pattern.match(p.name)),
                   key=lambda p: parse_version(p.name[len(prefix):-4]) or (0,), reverse=True)
    kept = [p for p in files if p.name == keep] + [p for p in files if p.name != keep][:KEEP_RELEASES - 1]
    for p in files:
        if p not in kept:
            try:
                p.unlink()
            except OSError:
                pass


def withdraw(update_path: Path) -> bool:
    """Ngừng phát hành (app thôi thấy bản cập nhật). File cài vẫn giữ trong releases/."""
    try:
        Path(update_path).unlink()
        return True
    except FileNotFoundError:
        return False

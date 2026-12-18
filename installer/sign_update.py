"""
sign_update.py
--------------
Ký bản tin cập nhật OFFLINE trên máy Windows build app (khoá cập nhật KHÔNG để trên máy chủ license).

    python installer/sign_update.py init      tạo khoá cập nhật (1 lần) + điền UPDATE_PUBLIC_KEY vào app_config.py
    python installer/sign_update.py pubkey    in khoá công khai
    python installer/sign_update.py sign dist/SkyAutoPlayer-Setup.exe --out update.json
                                    [--version 1.1.0] [--notes-file vi.txt] [--notes-en-file en.txt] [--required]
    python installer/sign_update.py sign-omr dist/SkyAutoPlayer-OMR-1.0.zip --version 1.0 --out omr.json
                                    ký gói đọc ảnh / PDF (cùng khoá; bản tin "t": "omr")
        thêm --url https://github.com/<chủ>/<repo>/releases/download/<tag>/SkyAutoPlayer-OMR-<v>.zip
                                    khi gói để trên GitHub Releases thay vì máy chủ
    python installer/sign_update.py sign-sounds dist/SkyAutoPlayer-Sounds.zip --version 1.0 --out sounds.json
                                    ký gói tiếng nhạc cụ (cùng khoá; bản tin "t": "sounds")

Khoá bí mật mặc định: %APPDATA%\\SkyAutoPlayer-release\\update_signing_key.pem (đổi bằng biến SKY_UPDATE_KEY).
SAO LƯU KHOÁ NÀY. Mất khoá thì các bản đã cài không nhận được bản cập nhật nào nữa (phải cài tay bản mới có
khoá mới). Lộ khoá thì người khác ký được bản cập nhật giả → giữ bí mật, đừng chép lên máy chủ hay repo.

publish_update.ps1 gọi `sign` rồi đẩy file cài + update.json lên máy chủ.
"""

import argparse
import base64
import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "server"))

from cryptography.hazmat.primitives import serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: E402

import releases  # noqa: E402

CONFIG_PATH = ROOT / "app_config.py"
CONFIG_RE = re.compile(r'^UPDATE_PUBLIC_KEY = "([^"]*)"', re.M)


def key_path() -> Path:
    custom = os.environ.get("SKY_UPDATE_KEY")
    if custom:
        return Path(custom)
    return Path(os.environ.get("APPDATA") or Path.home()) / "SkyAutoPlayer-release" / "update_signing_key.pem"


def load_key():
    path = key_path()
    if not path.exists():
        sys.exit(f"Chưa có khoá cập nhật {path} — chạy `python installer/sign_update.py init` trước.")
    return serialization.load_pem_private_key(path.read_bytes(), password=None)


def public_b64(key) -> str:
    raw = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return base64.b64encode(raw).decode()


def config_key() -> str:
    m = CONFIG_RE.search(CONFIG_PATH.read_text(encoding="utf-8"))
    if not m:
        sys.exit(f"Không thấy dòng UPDATE_PUBLIC_KEY = \"...\" trong {CONFIG_PATH}")
    return m.group(1)


def cmd_init(_args):
    path = key_path()
    if path.exists():
        key = load_key()
        print(f"Đã có khoá cập nhật: {path} (không tạo lại — tạo lại thì bản đã cài không nhận cập nhật nữa).")
    else:
        key = Ed25519PrivateKey.generate()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                           serialization.NoEncryption()))
        print(f"Đã tạo khoá cập nhật: {path}\n  → SAO LƯU file này (USB / két mật khẩu), GIỮ BÍ MẬT.")
    pub = public_b64(key)
    current = config_key()
    if current == pub:
        print("app_config.UPDATE_PUBLIC_KEY đã đúng khoá này.")
    elif current:
        sys.exit("app_config.UPDATE_PUBLIC_KEY đang là khoá KHÁC — không tự thay (bản đã cài sẽ từ chối mọi bản "
                 f"cập nhật ký bằng khoá mới). Khoá công khai của file khoá hiện tại:\n{pub}")
    else:
        text = CONFIG_PATH.read_text(encoding="utf-8")
        CONFIG_PATH.write_text(CONFIG_RE.sub(f'UPDATE_PUBLIC_KEY = "{pub}"', text, count=1), encoding="utf-8")
        print(f"Đã điền UPDATE_PUBLIC_KEY vào {CONFIG_PATH.name}: {pub}\n"
              "  → build lại app để bản cài có khoá này (bản đã cài trước đó chưa tự cập nhật được).")


def cmd_pubkey(_args):
    print(public_b64(load_key()))


def _read(path) -> str:
    if not path:
        return ""
    try:
        return Path(path).read_text(encoding="utf-8-sig")
    except OSError as exc:
        sys.exit(f"Không đọc được {path}: {exc}")


def cmd_sign(args):
    key = load_key()
    if public_b64(key) != config_key():
        sys.exit("Khoá cập nhật không khớp app_config.UPDATE_PUBLIC_KEY → app sẽ từ chối bản tin. "
                 "Kiểm tra SKY_UPDATE_KEY / chạy init.")
    import app_config
    version = args.version or app_config.APP_VERSION
    try:
        manifest = releases.sign(key, args.setup, version, _read(args.notes_file), _read(args.notes_en_file),
                                 required=args.required)
    except releases.ReleaseError as exc:
        sys.exit(str(exc))
    Path(args.out).write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    info = releases.decode_manifest(manifest)
    print(f"Đã ký bản tin {info['v']} ({info['size'] / 1048576:.1f} MB, sha256 {info['sha256'][:16]}…) → {args.out}")


def cmd_sign_omr(args):
    key = load_key()
    if public_b64(key) != config_key():
        sys.exit("Khoá cập nhật không khớp app_config.UPDATE_PUBLIC_KEY → app sẽ từ chối bản tin.")
    try:
        manifest = releases.sign_omr(key, args.pack, args.version, args.url)
    except releases.ReleaseError as exc:
        sys.exit(str(exc))
    Path(args.out).write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    info = releases.decode_manifest(manifest, "omr")
    print(f"Đã ký bản tin gói OMR {info['v']} ({info['size'] / 1048576:.0f} MB, sha256 {info['sha256'][:16]}…) "
          f"→ {args.out}")


def cmd_sign_sounds(args):
    key = load_key()
    if public_b64(key) != config_key():
        sys.exit("Khoá cập nhật không khớp app_config.UPDATE_PUBLIC_KEY → app sẽ từ chối bản tin.")
    try:
        manifest = releases.sign_sounds(key, args.pack, args.version)
    except releases.ReleaseError as exc:
        sys.exit(str(exc))
    Path(args.out).write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    info = releases.decode_manifest(manifest, "sounds")
    print(f"Đã ký bản tin gói tiếng {info['v']} ({info['size'] / 1048576:.1f} MB, sha256 {info['sha256'][:16]}…) "
          f"→ {args.out}")


def main():
    for stream in (sys.stdout, sys.stderr):  # console Windows (cp1252) không in được tiếng Việt
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description="Ký bản tin cập nhật Sky Auto Player (offline)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init").set_defaults(func=cmd_init)
    sub.add_parser("pubkey").set_defaults(func=cmd_pubkey)
    p = sub.add_parser("sign")
    p.add_argument("setup", help="file cài SkyAutoPlayer-Setup.exe")
    p.add_argument("--out", required=True, help="file bản tin đã ký (update.json)")
    p.add_argument("--version", help="mặc định = APP_VERSION trong app_config.py")
    p.add_argument("--notes-file", help="có gì mới (tiếng Việt), file UTF-8")
    p.add_argument("--notes-en-file", help="có gì mới (English), file UTF-8")
    p.add_argument("--required", action="store_true", help="bản cũ hơn bắt buộc cập nhật")
    p.set_defaults(func=cmd_sign)
    p = sub.add_parser("sign-omr", help="ký gói đọc ảnh / PDF (installer/build_omr_pack.py)")
    p.add_argument("pack", help="file SkyAutoPlayer-OMR-<v>.zip")
    p.add_argument("--version", required=True, help="phiên bản gói, vd 1.0 (khớp tên file)")
    p.add_argument("--out", required=True, help="file bản tin đã ký (omr.json)")
    p.add_argument("--url", help="link tải gói trên GitHub Releases (bỏ trống = máy chủ license phục vụ file)")
    p.set_defaults(func=cmd_sign_omr)
    p = sub.add_parser("sign-sounds", help="ký gói tiếng nhạc cụ (sound_pack.py)")
    p.add_argument("pack", help="file .zip gói tiếng")
    p.add_argument("--version", required=True, help="phiên bản gói, vd 1.0")
    p.add_argument("--out", required=True, help="file bản tin đã ký (sounds.json)")
    p.set_defaults(func=cmd_sign_sounds)
    args = ap.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()

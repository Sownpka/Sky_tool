"""
build_omr_pack.py
-----------------
Đóng gói "gói đọc ảnh / PDF bản nhạc" (OMR) cho người dùng KHÔNG cần cài Python hay phần mềm nào khác:
Python nhúng chính thức (python.org) + homr + thư viện + model nhận dạng, nén thành 1 file zip.
App tải gói này từ máy chủ license khi người dùng bấm «Cài công cụ đọc PDF» (omr_pack.py), giải nén vào
<thư mục app>/omr-runtime/ rồi chạy homr bằng python.exe trong đó.

    python installer/build_omr_pack.py [--version 2.0] [--out dist]
    → dist/SkyAutoPlayer-OMR-<version>.zip

Sau đó ký + đẩy lên máy chủ: .\\installer\\publish_omr_pack.ps1 (ký bằng khoá cập nhật, giống bản cập nhật).
Đổi phiên bản gói khi đổi Python / homr / thư viện (app đã cài gói cũ vẫn dùng gói cũ tới khi cài lại).
Gói 1.x chạy oemer; từ 2.0 chạy homr (đọc đúng nhịp hơn hẳn, ~20 giây/trang thay vì ~6 phút). App vẫn chạy
được gói 1.x (score_importer dò thư viện có trong gói) và gợi ý cài lại để lên homr.

Model homr (segnet + transformer encoder/decoder, bản CPU fp32) tải bằng chính lệnh `homr --init` của gói.
Bỏ bớt cho nhẹ: sympy/mpmath (onnxruntime chỉ dùng trong công cụ tối ưu model), __pycache__.
"""

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BUILD = ROOT / "build"

PY_VERSION = "3.11.9"
PY_TAG = "311"
PY_URL = f"https://www.python.org/ftp/python/{PY_VERSION}/python-{PY_VERSION}-embed-amd64.zip"
# SHA-256 của file trên (MD5 khớp bảng checksum ở python.org/downloads/release/python-3119/)
PY_SHA256 = "009d6bf7e3b2ddca3d784fa09f90fe54336d5b60f0e0f305c37f400bf83cfd3b"

HOMR = "homr==0.7.1"  # cùng bản với requirements-omr.txt
EXCLUDE_DIRS = {"__pycache__", "sympy", "mpmath"}
EXCLUDE_SUFFIX = {".pyc"}

# Kiểm gói chạy được: import đủ thư viện, có đủ model, chuyển 1 trang PDF thành ảnh (pypdfium2)
SMOKE = r"""
import os, sys, homr, onnxruntime, cv2, numpy, PIL, pypdfium2
import homr.main  # kéo theo rapidocr / mọi module homr cần khi nhận dạng
from homr.segmentation.config import segnet_path_onnx
from homr.transformer.configs import default_config
assert sys.version.startswith("%s"), sys.version
for model in (segnet_path_onnx, default_config.filepaths.encoder_path, default_config.filepaths.decoder_path):
    assert os.path.isfile(model), "thiếu model " + model
pdf = pypdfium2.PdfDocument.new(); pdf.new_page(200, 200)
img = pdf[0].render(scale=0.5).to_pil()
assert img.width > 0
print("ok", sys.version.split()[0], "onnxruntime", onnxruntime.__version__, "pypdfium2", pypdfium2.version.PYPDFIUM_INFO)
""" % PY_VERSION


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def fetch(url: str, dest: Path, expect_sha: str | None = None) -> Path:
    if dest.is_file() and (expect_sha is None or sha256(dest) == expect_sha):
        return dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    print("Tải", url)
    tmp = dest.with_name(dest.name + ".part")
    with urllib.request.urlopen(url, timeout=60) as resp, open(tmp, "wb") as out:
        shutil.copyfileobj(resp, out, 1 << 20)
    if expect_sha is not None and sha256(tmp) != expect_sha:
        tmp.unlink()
        sys.exit(f"SHA-256 không khớp: {url}")
    tmp.replace(dest)
    return dest


def run(cmd: list[str]):
    print(">", " ".join(cmd[:6]), "..." if len(cmd) > 6 else "")
    # PYTHONUTF8: pip cũ đọc requirements-omr.txt (chú thích tiếng Việt) theo bảng mã Windows → lỗi
    subprocess.run(cmd, check=True, env={**os.environ, "PYTHONUTF8": "1"})


def build(version: str, out_dir: Path) -> Path:
    cache = BUILD / "omr-pack-cache"
    stage = BUILD / "omr-pack"
    if stage.exists():
        shutil.rmtree(stage)
    stage.mkdir(parents=True)

    # 1. Python nhúng chính thức
    py_zip = fetch(PY_URL, cache / Path(PY_URL).name, PY_SHA256)
    with zipfile.ZipFile(py_zip) as z:
        z.extractall(stage)
    # python311._pth: thêm Lib\site-packages + bật "import site" (để đọc các file .pth của thư viện)
    (stage / f"python{PY_TAG}._pth").write_text(
        f"python{PY_TAG}.zip\n.\nLib\\site-packages\nimport site\n", encoding="ascii")
    site = stage / "Lib" / "site-packages"

    # 2. Thư viện: wheel cho đúng Windows 64-bit + CPython 3.11 (không phụ thuộc Python đang chạy script)
    pip = [sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "--no-compile",
           "--target", str(site), "--platform", "win_amd64", "--python-version", PY_VERSION[:4],
           "--implementation", "cp", "--only-binary=:all:"]
    run(pip + ["-r", str(ROOT / "requirements-omr.txt")])

    # 3. Model nhận dạng (lần đầu homr tự tải từ GitHub của dự án — đóng gói sẵn để người dùng không phải
    #    chờ tải thêm). Chạy bằng python của gói nên model nằm đúng chỗ homr tìm (trong thư mục homr/).
    run([str(stage / "python.exe"), "-I", "-m", "homr.main", "--init", "--no-title"])

    # 4. Bỏ phần không cần
    for p in sorted(stage.rglob("*"), key=lambda p: len(p.parts), reverse=True):
        if p.is_dir() and p.name in EXCLUDE_DIRS:
            shutil.rmtree(p, ignore_errors=True)
        elif p.is_file() and p.suffix in EXCLUDE_SUFFIX:
            p.unlink()
    for p in list(site.glob("sympy-*.dist-info")) + list(site.glob("mpmath-*.dist-info")):
        shutil.rmtree(p, ignore_errors=True)

    # 5. Chạy thử bằng chính python trong gói (cô lập: không đọc biến môi trường / thư viện của máy build)
    run([str(stage / "python.exe"), "-I", "-c", SMOKE])
    (stage / "pack.json").write_text(json.dumps({"v": version, "python": PY_VERSION, "homr": HOMR},
                                                indent=2), encoding="utf-8")

    # 6. Nén
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"SkyAutoPlayer-OMR-{version}.zip"
    tmp = out.with_name(out.name + ".part")
    files = sorted(p for p in stage.rglob("*") if p.is_file())
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for p in files:
            z.write(p, p.relative_to(stage).as_posix())
    tmp.replace(out)
    raw = sum(p.stat().st_size for p in files)
    print(f"Xong: {out} ({out.stat().st_size / 1048576:.0f} MB nén, {raw / 1048576:.0f} MB khi giải nén, "
          f"{len(files)} file)")
    return out


def main():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description="Đóng gói công cụ đọc ảnh / PDF (OMR) cho Sky Auto Player")
    ap.add_argument("--version", default="2.0", help="phiên bản gói (mặc định 2.0)")
    ap.add_argument("--out", default=str(ROOT / "dist"), help="thư mục ghi file zip")
    args = ap.parse_args()
    build(args.version, Path(args.out))


if __name__ == "__main__":
    main()

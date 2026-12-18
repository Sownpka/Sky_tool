"""
sound_pack.py
-------------
Gói tiếng nhạc cụ người dùng tự thêm cho nghe thử (bản cài chỉ có tiếng tổng hợp, xem instrument.py).

Gói = file .zip chứa <nhạc cụ>/<số>.mp3 (có thể nằm trong 1 thư mục "sounds/"); id nhạc cụ và số nốt theo
instrument.INSTRUMENTS. Cài = giải nén vào assets/sounds cạnh app. Chỉ ghi đúng những đường dẫn app tự dựng từ
id + số nốt, không dùng tên trong zip → file zip lạ không ghi được ra chỗ khác.

Lấy gói bằng 2 cách: «Tải thêm nhạc cụ» trong ô nhạc cụ (SoundPack: GET /api/sounds trên máy chủ license, bản tin
"t": "sounds" ký bằng khoá cập nhật, so kích thước + SHA-256 như omr_pack), hoặc chọn file .zip có sẵn trên máy.

Đóng gói từ thư mục tiếng mẫu trên máy (chạy từ source):
    python sound_pack.py assets/sounds dist/SkyAutoPlayer-Sounds.zip
Đưa lên máy chủ: installer/publish_sound_pack.ps1
"""

import re
import shutil
import sys
import zipfile
from pathlib import Path

import instrument
import omr_pack
import updater

ENTRY_RE = re.compile(r"(?:sounds/)?([a-z0-9_]{1,24})/([0-9]{1,2})\.mp3")
MAX_FILE = 1_000_000      # byte / nốt (tiếng mẫu thật ≤ ~100 KB)


class SoundPackError(Exception):
    """code: not_zip | empty | too_big | write — thông điệp i18n "pack_err_<code>"."""

    def __init__(self, code: str, detail: str = ""):
        super().__init__(detail or code)
        self.code = code


def _is_mp3(data: bytes) -> bool:
    return data[:3] == b"ID3" or (len(data) > 1 and data[0] == 0xFF and data[1] & 0xE0 == 0xE0)


def read_pack(path) -> dict:
    """{id nhạc cụ: [mp3 của nốt 0, 1, ...]} — chỉ gồm nhạc cụ đủ nốt và đúng kiểu file."""
    counts = {name: count for name, count in instrument.INSTRUMENTS if count}
    found: dict = {}
    try:
        with zipfile.ZipFile(path) as z:
            for info in z.infolist():
                match = ENTRY_RE.fullmatch(info.filename.replace("\\", "/"))
                if not match or int(match[2]) >= counts.get(match[1], 0):
                    continue
                if info.file_size > MAX_FILE:
                    raise SoundPackError("too_big", info.filename)
                data = z.read(info)     # zipfile dừng ở file_size đã khai + kiểm CRC
                if _is_mp3(data):
                    found.setdefault(match[1], {})[int(match[2])] = data
    except (zipfile.BadZipFile, NotImplementedError, RuntimeError, EOFError, OSError) as exc:
        raise SoundPackError("not_zip", str(exc)) from exc
    pack = {name: [notes[i] for i in range(counts[name])]
            for name, notes in found.items() if len(notes) == counts[name]}
    if not pack:
        raise SoundPackError("empty")
    return pack


def install_pack(path, dest=None) -> list:
    """Cài gói tiếng, trả về id các nhạc cụ đã cài (theo thứ tự INSTRUMENTS). Nhạc cụ đã có thì thay bằng bản trong gói."""
    pack = read_pack(path)
    dest = Path(dest or instrument.SOUNDS_DIR)
    try:
        for name, notes in pack.items():
            target, tmp = dest / name, dest / (name + ".new")
            if tmp.exists():
                shutil.rmtree(tmp)
            tmp.mkdir(parents=True)
            for i, data in enumerate(notes):
                (tmp / f"{i}.mp3").write_bytes(data)
            if target.exists():
                shutil.rmtree(target)
            tmp.rename(target)
    except OSError as exc:
        raise SoundPackError("write", str(exc)) from exc
    return [name for name in instrument.INSTRUMENT_IDS if name in pack]


class SoundPack(omr_pack.OmrPack):
    """Gói tiếng trên máy chủ: check() → fetch()."""

    ROUTE = "/api/sounds"
    KIND = "sounds"
    FILE_PREFIX = "SkyAutoPlayer-Sounds"
    MAX_SIZE = 50 * 1024 * 1024             # khớp server/releases.MAX_SOUNDS_SIZE
    SPACE_FACTOR = 3

    def fetch(self, progress=None, dest=None) -> list:
        """Tải gói đang phát hành rồi cài. Trả về id nhạc cụ đã cài; lỗi = UpdateError | SoundPackError."""
        info = self.check()
        path = self.download(info, progress)
        try:
            return install_pack(path, dest)
        finally:
            updater._unlink(path)


def missing_instruments() -> list:
    """Nhạc cụ chưa có tiếng mẫu trên máy (còn thì app mời tải)."""
    have = instrument.available_instruments()
    return [name for name in instrument.INSTRUMENT_IDS if name not in have]


def build_pack(source, out) -> list:
    """Đóng các nhạc cụ đủ nốt trong thư mục `source` thành gói .zip."""
    names = []
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for name in instrument.available_instruments(source):
            files = sorted(set(instrument.sample_files(name, source)), key=lambda p: int(p.stem))
            for path in files:
                z.write(path, f"{name}/{path.name}")
            if files:
                names.append(name)
    return names


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit("Cách dùng: python sound_pack.py <thư mục tiếng mẫu> <file .zip ra>")
    print("Đã đóng gói:", ", ".join(build_pack(Path(sys.argv[1]), sys.argv[2])))

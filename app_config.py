"""
app_config.py
-------------
Đường dẫn và cài đặt dùng chung cho Sky Auto Player.

Khi chạy từ source: thư mục gốc = thư mục chứa file này.
Khi chạy bản .exe (Nuitka standalone / onefile cũ, hoặc PyInstaller): thư mục gốc = thư mục chứa file .exe,
để thư mục sheets/, settings.json và lang.cfg nằm cạnh .exe cho người dùng dễ tìm.
"""

import json
import os
import sys
from pathlib import Path

APP_NAME = "Sky Auto Player"
DEVELOPER = "Fernxel Studio"  # nhà phát triển + vận hành (logo assets/fernxel-*.png)
APP_VERSION = "1.0.19"
REPO_URL = ""  # điền link GitHub sau khi public, GUI sẽ hiện nút "GitHub"

# --- Tài khoản / code mở khoá Convert + Sửa nốt (máy chủ: server/license_server.py) ---
# Địa chỉ máy chủ license, bắt buộc https:// (trừ localhost), vd "https://license.ten-mien.com"
LICENSE_SERVER_URL = "https://license.hxnos.com"
# Trang web cộng đồng (cùng máy chủ, tên miền riêng). Chạy máy chủ khác (SKY_LICENSE_SERVER) thì web nằm ở gốc máy chủ đó.
WEB_URL = "https://sky.hxnos.com"
# In ra bởi `python server/admin.py init` (hoặc `pubkey`). Để trống = chưa cấu hình → luôn khoá.
LICENSE_PUBLIC_KEY = "6QXq2ckje14x2anI6buoGDJ3u9VSYu+uXTu4/Vrk1Dg="
# Khoá công khai kiểm bản tin cập nhật app (updater.py). KHÁC khoá license: khoá bí mật tương ứng chỉ nằm trên máy
# build của chủ app (installer/sign_update.py init), không ở máy chủ → máy chủ bị chiếm cũng không đẩy được bản giả.
# Để trống = tắt tự cập nhật.
UPDATE_PUBLIC_KEY = "jMd92vfZYixsXsalBPijG0VwxHqHrhDVe+FEdjn8UDk="
# Hiện trên trang Tài khoản để khách biết mua code ở đâu (Zalo / Facebook / email...)
LICENSE_CONTACT = ""

# Bản phát hành (.exe) hay đang chạy source? Nuitka KHÔNG đặt sys.frozen (chỉ có __compiled__),
# nên mọi chỗ cần phân biệt phải dùng IS_PACKAGED, đừng tự xem sys.frozen.
IS_PACKAGED = "__compiled__" in globals() or bool(getattr(sys, "frozen", False))

if "__compiled__" in globals():
    # Nuitka: exe mà người dùng chạy = dirname(sys.argv[0]) (Nuitka đổi thành đường dẫn tuyệt đối);
    # file đóng gói kèm nằm cạnh module này — standalone: chính thư mục cài (= BASE_DIR),
    # onefile cũ: thư mục giải nén tạm.
    BASE_DIR = Path(sys.argv[0]).resolve().parent
    _BUNDLE_DIR = Path(__file__).resolve().parent
elif getattr(sys, "frozen", False):
    # PyInstaller (dự phòng)
    BASE_DIR = Path(sys.executable).resolve().parent
    _BUNDLE_DIR = Path(getattr(sys, "_MEIPASS", BASE_DIR))
else:
    BASE_DIR = Path(__file__).resolve().parent
    _BUNDLE_DIR = BASE_DIR

SHEETS_DIR = BASE_DIR / "sheets"
SETTINGS_PATH = BASE_DIR / "settings.json"
PLAYLISTS_PATH = BASE_DIR / "playlists.json"   # yêu thích + playlist (playlists.py)
# Ngôn ngữ do trình cài đặt ghi lúc cài (installer/SkyAutoPlayer.iss). App đọc 1 lần
# lúc mở, không còn nút đổi ngôn ngữ — muốn đổi thì cài lại và chọn ngôn ngữ khác.
LANG_PATH = BASE_DIR / "lang.cfg"
SUPPORTED_LANGUAGES = ("vi", "en")

DEFAULT_SETTINGS = {
    "language": "vi",
    "appearance": "dark",
    "show_intro": True,      # intro lúc mở app (intro.py), tắt ở thanh bên
    "delay": 5,
    "loop": False,
    "speed": 1.0,
    "focus_guard": True,  # chỉ gửi phím khi cửa sổ Sky đang được chọn (sky_window)
    # Phím tắt toàn cục (cú pháp thư viện keyboard). Tránh phím nốt Sky (y u i o p h j k l ; n m , . /)
    # vì phím tắt không bị chặn lại, game vẫn nhận phím đó.
    "hotkey_play": "f8",
    "hotkey_slower": "f7",
    "hotkey_faster": "f9",
    "last_sheet": "",
    "library_view": "all",   # mục đang xem ở Thư viện: all / favorites / id playlist
    "play_next": False,      # phát xong bài thì phát tiếp bài kế trong danh sách đang xem
    "instrument": "harp",    # nhạc cụ nghe thử (instrument.INSTRUMENTS)
    "community_sort": "new",
    "practice_mode": "wait",
    "practice_speed": 0.8,
    "last_version": "",  # bản đã chạy lần trước → mở bản mới thì báo "Đã cập nhật lên ..."
}


def dev_override(name: str, default: str) -> str:
    """Biến môi trường chỉ có tác dụng khi chạy source (để test với máy chủ local); bản .exe bỏ qua,
    để không ai trỏ được app sang máy chủ / khoá ký khác mà tự mở khoá hay đẩy bản cập nhật giả."""
    if IS_PACKAGED:
        return default
    return os.environ.get(name, default)


def resource_path(relative: str) -> Path:
    """Đường dẫn tới file đóng gói kèm (assets/...), dùng được cả khi chạy .exe."""
    return _BUNDLE_DIR / relative


def load_settings() -> dict:
    settings = dict(DEFAULT_SETTINGS)
    try:
        data = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            settings.update({k: v for k, v in data.items() if k in DEFAULT_SETTINGS})
    except (OSError, ValueError):
        pass
    return settings


def save_settings(settings: dict) -> None:
    try:
        SETTINGS_PATH.write_text(json.dumps(settings, indent=2, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass  # không lưu được cài đặt thì thôi, không chặn app


def load_language() -> str:
    """Ngôn ngữ giao diện = ngôn ngữ đã chọn lúc cài (lang.cfg cạnh app).

    Không có lang.cfg (chạy từ source hoặc bản portable cũ) thì lấy theo settings.json,
    cuối cùng mặc định 'vi'. App không còn nút đổi ngôn ngữ trong giao diện.
    """
    try:
        code = LANG_PATH.read_text(encoding="utf-8").strip().lower()
        if code in SUPPORTED_LANGUAGES:
            return code
    except OSError:
        pass
    code = str(load_settings().get("language", "vi")).lower()
    return code if code in SUPPORTED_LANGUAGES else "vi"

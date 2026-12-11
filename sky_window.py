"""
sky_window.py
-------------
Kiểm tra cửa sổ đang được chọn (foreground) có phải game Sky không, để player chỉ gửi
phím vào Sky — người dùng Alt+Tab sang cửa sổ khác thì tạm dừng, không gõ bừa vào đó.

Nhận diện: tên tiến trình "Sky.exe" (bản Steam / PC), hoặc tiêu đề cửa sổ đúng là "Sky".
Kết quả lưu theo handle cửa sổ nên gọi liên tục (mỗi vài ms trong vòng phát) vẫn nhẹ.
Không phải Windows (chạy test trên máy khác) → luôn coi là Sky để không chặn phát.
"""

import ctypes
import os
import sys
from ctypes import wintypes

SKY_EXE_NAMES = {"sky.exe"}
SKY_WINDOW_TITLES = {"sky", "sky: children of the light"}

_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000

_cache: tuple[int, bool] | None = None  # (hwnd, là Sky?)

if sys.platform == "win32":
    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _user32.GetForegroundWindow.restype = wintypes.HWND
    _user32.GetWindowThreadProcessId.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
    _user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    _user32.GetWindowTextW.argtypes = (wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
    _kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    _kernel32.OpenProcess.restype = wintypes.HANDLE
    _kernel32.QueryFullProcessImageNameW.argtypes = (
        wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD))
    _kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
else:
    _user32 = _kernel32 = None


def _process_name(hwnd) -> str:
    pid = wintypes.DWORD()
    _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    if not pid.value:
        return ""
    handle = _kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
    if not handle:
        return ""
    try:
        size = wintypes.DWORD(1024)
        buf = ctypes.create_unicode_buffer(size.value)
        if not _kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            return ""
        return os.path.basename(buf.value)
    finally:
        _kernel32.CloseHandle(handle)


def _window_title(hwnd) -> str:
    buf = ctypes.create_unicode_buffer(256)
    _user32.GetWindowTextW(hwnd, buf, len(buf))
    return buf.value


def looks_like_sky(exe_name: str, title: str) -> bool:
    return exe_name.lower() in SKY_EXE_NAMES or title.strip().lower() in SKY_WINDOW_TITLES


def is_sky_foreground() -> bool:
    """Cửa sổ đang được chọn có phải Sky không (an toàn khi gọi từ thread phát)."""
    global _cache
    if _user32 is None:
        return True
    try:
        hwnd = _user32.GetForegroundWindow()
        if not hwnd:
            return False  # đang chuyển cửa sổ / màn hình khoá
        key = int(hwnd)
        if _cache is not None and _cache[0] == key:
            return _cache[1]
        result = looks_like_sky(_process_name(hwnd), _window_title(hwnd))
        _cache = (key, result)
        return result
    except OSError:
        return True  # lỗi Windows API bất thường → không chặn người dùng

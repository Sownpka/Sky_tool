"""
trash.py
--------
Chuyển file vào Thùng rác (Recycle Bin) của Windows thay vì xoá hẳn, để người dùng khôi phục
được nếu lỡ tay. Dùng API SHFileOperationW của shell32 qua ctypes (không cần thư viện ngoài).
"""

import ctypes
import os
import sys
from pathlib import Path

FO_DELETE = 0x0003
FOF_SILENT = 0x0004          # không hiện hộp thoại tiến độ
FOF_NOCONFIRMATION = 0x0010  # app đã tự hỏi xác nhận
FOF_ALLOWUNDO = 0x0040       # vào Thùng rác thay vì xoá hẳn
FOF_NOERRORUI = 0x0400       # lỗi trả về mã, không bật hộp thoại của Windows


def trash_supported() -> bool:
    return sys.platform == "win32"


def move_to_trash(path: str | Path) -> None:
    """Chuyển 1 file vào Thùng rác. Ném OSError nếu không làm được (file vẫn còn nguyên)."""
    path = Path(path).resolve()
    if not path.exists():
        raise FileNotFoundError(str(path))
    if not trash_supported():
        raise OSError("Thùng rác chỉ hỗ trợ trên Windows.")

    from ctypes import wintypes

    class SHFILEOPSTRUCTW(ctypes.Structure):
        _fields_ = [
            ("hwnd", wintypes.HWND),
            ("wFunc", wintypes.UINT),
            ("pFrom", wintypes.LPCWSTR),
            ("pTo", wintypes.LPCWSTR),
            ("fFlags", ctypes.c_ushort),
            ("fAnyOperationsAborted", wintypes.BOOL),
            ("hNameMappings", ctypes.c_void_p),
            ("lpszProgressTitle", wintypes.LPCWSTR),
        ]

    # pFrom phải kết thúc bằng 2 ký tự NUL (danh sách đường dẫn)
    source = ctypes.create_unicode_buffer(str(path) + "\0")
    op = SHFILEOPSTRUCTW()
    op.wFunc = FO_DELETE
    op.pFrom = ctypes.cast(source, wintypes.LPCWSTR)
    op.fFlags = FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_SILENT | FOF_NOERRORUI
    result = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
    if result != 0 or op.fAnyOperationsAborted or path.exists():
        raise OSError(f"Không chuyển được vào Thùng rác (mã {result}): {path}")


def delete_permanently(path: str | Path) -> None:
    os.remove(path)

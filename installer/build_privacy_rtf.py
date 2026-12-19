"""
build_privacy_rtf.py
--------------------
PRIVACY.md → dist/privacy-vi.rtf, dist/privacy-en.rtf: trang «Chính sách quyền riêng tư» trình cài đặt hiện trước khi
cài (SkyAutoPlayer.iss, InfoBeforeFile) theo ngôn ngữ đã chọn. build_installer.bat tự chạy; chỉ dùng thư viện chuẩn.

    python installer/build_privacy_rtf.py [thư mục ra]
"""

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LANGS = ("vi", "en")


def section(markdown: str, lang: str) -> str:
    m = re.search(rf"<!--\s*LANG:{lang}\s*-->(.*?)<!--\s*/LANG:{lang}\s*-->", markdown, re.S)
    if not m:
        raise ValueError(f"PRIVACY.md thiếu phần LANG:{lang}")
    return re.sub(r"<!--.*?-->", "", m.group(1), flags=re.S)


def blocks(text: str) -> list:
    """[(kiểu, chữ)] với kiểu = "h2" | "h3" | "li" | "p"; nối lại các dòng bị ngắt trong file .md."""
    out, fresh = [], True
    for line in text.splitlines():
        line = line.strip()
        if not line:
            fresh = True
            continue
        head = re.match(r"(#{2,3})\s+(.*)", line)
        if head:
            out.append((f"h{len(head[1])}", head[2]))
            fresh = True
        elif line.startswith("- "):
            out.append(("li", line[2:]))
            fresh = False
        elif fresh:
            out.append(("p", line))
            fresh = False
        else:
            out[-1] = (out[-1][0], out[-1][1] + " " + line)
    return out


def escape(text: str) -> str:
    """Chữ thường → RTF thuần ASCII (\\uN là số 16 bit có dấu, kèm "?" cho trình đọc cũ)."""
    out = []
    for ch in text:
        if ch in "\\{}":
            out.append("\\" + ch)
        elif ord(ch) < 128:
            out.append(ch)
        else:
            data = ch.encode("utf-16-le")
            for i in range(0, len(data), 2):
                out.append(f"\\u{int.from_bytes(data[i:i + 2], 'little', signed=True)}?")
    return "".join(out)


def to_rtf(markdown: str, lang: str) -> str:
    styles = {"h2": r"\sa120\b\fs26 ", "h3": r"\sb160\sa80\b\fs21 ", "p": r"\sa100\fs18 ",
              "li": r"\fi-220\li220\sa60\fs18\bullet\tab "}
    body = []
    for kind, text in blocks(section(markdown, lang))[1:]:   # bỏ tiêu đề «Tiếng Việt» / «English»
        rich = re.sub(r"\*\*(.+?)\*\*", r"{\\b \1}", escape(text.replace("`", "")))
        tab = r"\tx220" if kind == "li" else ""
        body.append(r"{\pard" + tab + styles[kind] + rich + r"\par}")
    return (r"{\rtf1\ansi\ansicpg1252\deff0\uc1{\fonttbl{\f0\fswiss Segoe UI;}}\f0" + "\n" + "\n".join(body) + "\n}\n")


def build(out_dir: Path) -> list:
    markdown = (ROOT / "PRIVACY.md").read_text(encoding="utf-8")
    out_dir.mkdir(parents=True, exist_ok=True)
    paths = []
    for lang in LANGS:
        path = out_dir / f"privacy-{lang}.rtf"
        path.write_text(to_rtf(markdown, lang), encoding="ascii", newline="\r\n")
        paths.append(path)
    return paths


if __name__ == "__main__":
    for p in build(Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "dist"):
        print(p)

"""
Tìm bài trong Thư viện: khớp "nhạy" hơn so với tìm chuỗi con thông thường.

- Bỏ dấu tiếng Việt (đ → d), không phân biệt hoa/thường: "beo dat" ra "Bèo dạt mây trôi"
- Coi _ - . ( ) ... như khoảng trắng: "fifty fifty" ra "Cupid_-_FIFTY_FIFTY"
- Bỏ qua khoảng trắng: "noigio" ra "Noi_gio_len"
- Các từ gõ theo thứ tự bất kỳ: "walker lily" ra "Lily_-_Alan_Walker"
- Chữ cái đầu: "bdmt" ra "Bèo dạt mây trôi"
- Gõ sai 1–2 chữ: "moonlite", "narutto"
- Gõ cách chữ (dãy con): "mnlgh sonata"

score() trả về điểm (cao = khớp tốt hơn) hoặc None nếu không khớp; filter_rank() lọc và sắp xếp.
"""

from __future__ import annotations

import re
import unicodedata
from functools import lru_cache
from typing import Callable, Iterable, TypeVar

T = TypeVar("T")

_SEP = re.compile(r"[\W_]+")


@lru_cache(maxsize=4096)
def normalize(text: str) -> str:
    """Chữ thường, bỏ dấu, mọi ký tự không phải chữ/số thành 1 khoảng trắng."""
    text = text.replace("đ", "d").replace("Đ", "D")
    text = unicodedata.normalize("NFD", text)
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    text = unicodedata.normalize("NFC", text).casefold()
    return " ".join(_SEP.split(text)).strip()


@lru_cache(maxsize=4096)
def _prepare(text: str) -> tuple[str, tuple[str, ...], str, str]:
    norm = normalize(text)
    words = tuple(norm.split())
    return norm, words, "".join(words), "".join(w[0] for w in words)


def _max_typos(n: int) -> int:
    """Số chữ gõ sai cho phép theo độ dài từ: từ ngắn phải đúng hẳn."""
    if n >= 8:
        return 2
    if n >= 4:
        return 1
    return 0


def _distance(a: str, b: str, limit: int) -> int:
    """Khoảng cách Damerau–Levenshtein (có hoán đổi 2 chữ kề nhau), dừng sớm khi vượt limit."""
    if abs(len(a) - len(b)) > limit:
        return limit + 1
    prev2: list[int] = []
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i] + [0] * len(b)
        for j, cb in enumerate(b, 1):
            cost = 0 if ca == cb else 1
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + cost)
            if i > 1 and j > 1 and ca == b[j - 2] and a[i - 2] == cb:
                cur[j] = min(cur[j], prev2[j - 2] + 1)
        if min(cur) > limit:
            return limit + 1
        prev2, prev = prev, cur
    return prev[-1]


def _token_score(token: str, words: tuple[str, ...], compact: str, initials: str) -> float:
    """Điểm 0..3 của 1 từ gõ so với tên bài (0 = không khớp)."""
    best = 0.0
    typos = _max_typos(len(token))
    for w in words:
        if w == token:
            return 3.0
        if w.startswith(token):
            best = max(best, 2.6)
        elif token in w:
            best = max(best, 2.0)
        elif typos:
            # Sai chính tả: so với cả từ, hoặc với phần đầu từ (đang gõ dở)
            d = min(_distance(token, w, typos),
                    _distance(token, w[:len(token)], typos),
                    _distance(token, w[:len(token) + 1], typos))
            if d <= typos:
                best = max(best, 1.6 - 0.3 * d)
    if best:
        return best
    if len(token) >= 3 and token in compact:  # từ gõ dính liền 2 từ của tên: "noigio"
        return 1.8
    if len(token) >= 2 and token in initials:  # chữ cái đầu: "bdmt"
        return 1.5
    return 0.0


def _subsequence_span(query: str, text: str) -> int | None:
    """Độ dài đoạn ngắn nhất trong text chứa query là dãy con (gõ thiếu chữ), None nếu không có."""
    best = None
    start = text.find(query[0])
    while start != -1:
        pos = start
        for ch in query[1:]:
            pos = text.find(ch, pos + 1)
            if pos == -1:
                return best
        span = pos - start + 1
        if best is None or span < best:
            best = span
        start = text.find(query[0], start + 1)
    return best


def score(query: str, title: str) -> float | None:
    """Điểm khớp của query với title; None nếu không khớp. Query rỗng → 0 (khớp mọi bài)."""
    q_norm, q_words, q_compact, _ = _prepare(query)
    if not q_compact:
        return 0.0
    norm, words, compact, initials = _prepare(title)
    if not compact:
        return None

    # 1) Khớp nguyên cụm
    if norm == q_norm:
        return 1000.0
    if norm.startswith(q_norm):
        return 900.0
    if (" " + norm).find(" " + q_norm) != -1:
        return 820.0
    if q_norm in norm:
        return 760.0
    if q_compact in compact:
        return 700.0 if compact.startswith(q_compact) else 680.0
    if len(q_compact) >= 2 and initials.startswith(q_compact):
        return 650.0

    # 2) Từng từ khớp riêng (thứ tự bất kỳ, cho phép sai chính tả)
    tok = [_token_score(t, words, compact, initials) for t in q_words]
    if all(tok):
        return 400.0 + 60.0 * sum(tok) / len(tok)

    # 3) Gõ thiếu chữ: các chữ của query xuất hiện theo thứ tự, không quá rời rạc
    if len(q_compact) >= 3:
        span = _subsequence_span(q_compact, compact)
        if span is not None and span <= 2 * len(q_compact) + 2:
            return 200.0 + 100.0 * len(q_compact) / span
    return None


def filter_rank(query: str, items: Iterable[T], keys: Callable[[T], Iterable[str]]) -> list[T]:
    """
    Lọc items theo query và sắp xếp bài khớp tốt nhất lên đầu (giữ thứ tự gốc khi bằng điểm).
    keys(item) trả về các chuỗi để so — chuỗi đầu (tên bài) tính đủ điểm, các chuỗi sau
    (vd. tên file gốc) chỉ tính một nửa.
    """
    items = list(items)
    if not normalize(query):
        return items
    ranked = []
    for idx, item in enumerate(items):
        best = None
        for k, text in enumerate(keys(item)):
            if not text:
                continue
            s = score(query, text)
            if s is not None:
                s = s if k == 0 else s * 0.5
                best = s if best is None else max(best, s)
        if best is not None:
            ranked.append((-best, idx, item))
    ranked.sort(key=lambda r: (r[0], r[1]))
    return [r[2] for r in ranked]

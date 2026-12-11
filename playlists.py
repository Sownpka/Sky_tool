"""
playlists.py
------------
Yêu thích + playlist của Thư viện (logic, không phụ thuộc giao diện). Lưu trên máy, không cần đăng nhập:
file playlists.json cạnh app (app_config.PLAYLISTS_PATH), ghi file tạm rồi thay để không hỏng khi tắt ngang.

Bài được nhận theo TÊN FILE trong thư mục sheets/ (vd "Blue.json"), nên chép thư mục sheets + playlists.json
sang máy khác vẫn giữ nguyên. Bài bị xoá / đổi tên ngoài app thì vẫn nằm trong danh sách (không tự mất khi
tạm thời thiếu file) — giao diện chỉ hiện các bài còn file; xoá bài trong app thì gọi forget_song().

    {
      "version": 1,
      "favorites": ["Blue.json", ...],
      "playlists": [{"id": "p1a2b3", "name": "Nhạc buồn", "songs": ["Blue.json", ...]}, ...]
    }
"""

import json
import os
import secrets
from pathlib import Path

MAX_NAME = 60
MAX_PLAYLISTS = 200
MAX_SONGS = 2000


def song_key(path) -> str:
    """Khoá của 1 bài = tên file (không kèm thư mục)."""
    return Path(path).name


def _clean_name(name) -> str:
    return " ".join(str(name or "").split())[:MAX_NAME]


class Collections:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.favorites: list[str] = []
        self.playlists: list[dict] = []
        self.load()

    # ---------------------------------------------------------------- file

    def load(self) -> None:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        if not isinstance(data, dict):
            data = {}
        favs = data.get("favorites")
        self.favorites = list(dict.fromkeys(s for s in favs if isinstance(s, str) and s))[:MAX_SONGS] \
            if isinstance(favs, list) else []
        self.playlists = []
        seen = set()
        for p in data.get("playlists") or []:
            if not isinstance(p, dict) or len(self.playlists) >= MAX_PLAYLISTS:
                continue
            pid = str(p.get("id") or "")
            name = _clean_name(p.get("name"))
            if not pid or pid in seen or not name:
                continue
            seen.add(pid)
            songs = p.get("songs") if isinstance(p.get("songs"), list) else []
            songs = list(dict.fromkeys(s for s in songs if isinstance(s, str) and s))[:MAX_SONGS]
            self.playlists.append({"id": pid, "name": name, "songs": songs})

    def save(self) -> bool:
        data = {"version": 1, "favorites": self.favorites, "playlists": self.playlists}
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_name(self.path.name + ".tmp")
            tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, self.path)
            return True
        except OSError:
            return False

    # ---------------------------------------------------------------- yêu thích

    def is_favorite(self, song) -> bool:
        return song_key(song) in self.favorites

    def set_favorite(self, song, on: bool) -> None:
        key = song_key(song)
        if on and key not in self.favorites:
            self.favorites.insert(0, key)  # bài mới thích lên đầu
            del self.favorites[MAX_SONGS:]
        elif not on and key in self.favorites:
            self.favorites.remove(key)
        else:
            return
        self.save()

    def toggle_favorite(self, song) -> bool:
        on = not self.is_favorite(song)
        self.set_favorite(song, on)
        return on

    # ---------------------------------------------------------------- playlist

    def get(self, pid: str) -> dict | None:
        return next((p for p in self.playlists if p["id"] == pid), None)

    def create(self, name: str, songs=()) -> dict:
        name = _clean_name(name)
        if not name:
            raise ValueError("empty_name")
        if len(self.playlists) >= MAX_PLAYLISTS:
            raise ValueError("too_many")
        pid = "p" + secrets.token_hex(4)
        while self.get(pid):
            pid = "p" + secrets.token_hex(4)
        p = {"id": pid, "name": name, "songs": list(dict.fromkeys(song_key(s) for s in songs))[:MAX_SONGS]}
        self.playlists.append(p)
        self.save()
        return p

    def rename(self, pid: str, name: str) -> None:
        name = _clean_name(name)
        p = self.get(pid)
        if p is None:
            raise KeyError(pid)
        if not name:
            raise ValueError("empty_name")
        p["name"] = name
        self.save()

    def delete(self, pid: str) -> None:
        self.playlists = [p for p in self.playlists if p["id"] != pid]
        self.save()

    def contains(self, pid: str, song) -> bool:
        p = self.get(pid)
        return bool(p) and song_key(song) in p["songs"]

    def add(self, pid: str, song) -> bool:
        """Thêm bài vào cuối playlist. Đã có thì thôi (trả False)."""
        p = self.get(pid)
        key = song_key(song)
        if p is None or key in p["songs"] or len(p["songs"]) >= MAX_SONGS:
            return False
        p["songs"].append(key)
        self.save()
        return True

    def remove(self, pid: str, song) -> bool:
        p = self.get(pid)
        key = song_key(song)
        if p is None or key not in p["songs"]:
            return False
        p["songs"].remove(key)
        self.save()
        return True

    def move(self, pid: str, song, delta: int) -> bool:
        """Dời bài lên (delta < 0) / xuống trong playlist."""
        p = self.get(pid)
        key = song_key(song)
        if p is None or key not in p["songs"]:
            return False
        i = p["songs"].index(key)
        j = min(max(i + delta, 0), len(p["songs"]) - 1)
        if i == j:
            return False
        p["songs"].insert(j, p["songs"].pop(i))
        self.save()
        return True

    def playlists_with(self, song) -> list[str]:
        key = song_key(song)
        return [p["id"] for p in self.playlists if key in p["songs"]]

    # ---------------------------------------------------------------- bài đổi tên / xoá

    def rename_song(self, old, new) -> None:
        old, new = song_key(old), song_key(new)
        if old == new:
            return
        changed = False
        for lst in [self.favorites] + [p["songs"] for p in self.playlists]:
            if old in lst:
                i = lst.index(old)
                if new in lst:
                    lst.pop(i)
                else:
                    lst[i] = new
                changed = True
        if changed:
            self.save()

    def forget_song(self, song) -> None:
        key = song_key(song)
        changed = False
        for lst in [self.favorites] + [p["songs"] for p in self.playlists]:
            if key in lst:
                lst.remove(key)
                changed = True
        if changed:
            self.save()

    # ---------------------------------------------------------------- xem theo nhóm

    def view_order(self, view: str, songs: list[dict]) -> list[dict]:
        """Lọc + sắp xếp danh sách bài (dict có "path") theo mục đang xem:
        "all" (giữ nguyên), "favorites" (bài mới thích trước), hoặc id playlist (theo thứ tự playlist)."""
        if view == "all":
            return list(songs)
        if view == "favorites":
            order = self.favorites
        else:
            p = self.get(view)
            order = p["songs"] if p else []
        by_key = {song_key(s["path"]): s for s in songs}
        return [by_key[k] for k in order if k in by_key]

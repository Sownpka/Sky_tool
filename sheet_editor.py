"""
sheet_editor.py
---------------
Logic sửa sheet (không phụ thuộc UI) cho trang "Sửa nốt" (editor_page.py).

SheetDoc giữ danh sách event của 1 sheet và các thao tác sửa:
đổi phím, dời thời gian, thêm / xoá nốt, đánh dấu "giữ nguyên" nốt lạc, hoàn tác / làm lại, lưu.

Event là dict {"time", "duration", "key"[, "flag", "orig"]} như trong sheet.json.
"flag"/"orig" do midi_converter ghi cho nốt bị nắn (lạc giọng) hoặc gập quãng 8;
sửa phím hoặc bấm "giữ nguyên" sẽ xoá cờ của nốt đó.
Các thao tác nhận/ trả về chính object event (so sánh theo identity), không dùng index,
vì danh sách được sort lại theo thời gian sau mỗi lần dời nốt.
"""

import json
from pathlib import Path

from midi_converter import DEFAULT_KEY_LAYOUT, FLAG_SNAPPED, SKY_PITCHES, midi_to_note_name

MAX_UNDO = 200
DEFAULT_NOTE_DURATION = 0.25
MIN_DURATION = 0.02


def key_index(key: str) -> int:
    return DEFAULT_KEY_LAYOUT.index(key)


def key_note_name(key: str) -> str:
    """Tên nốt thật trong game của 1 phím, VD 'y' -> 'C4'."""
    return midi_to_note_name(SKY_PITCHES[key_index(key)])


def _clear_flag(event: dict):
    event.pop("flag", None)
    event.pop("orig", None)


class SheetDoc:
    """1 sheet đang mở để sửa."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.data: dict = json.loads(self.path.read_text(encoding="utf-8"))
        events = self.data.get("events") or []
        self.events: list[dict] = [dict(e) for e in events if e.get("key") in DEFAULT_KEY_LAYOUT]
        self._sort()
        self.dirty = False
        self._undo: list[list[dict]] = []
        self._redo: list[list[dict]] = []
        self._mtime = self._disk_mtime()

    def _disk_mtime(self) -> float | None:
        try:
            return self.path.stat().st_mtime
        except OSError:
            return None

    def changed_on_disk(self) -> bool:
        """File bị ghi đè từ bên ngoài (VD convert lại cùng tên) kể từ lúc mở / lưu."""
        return self._disk_mtime() != self._mtime

    # ---------------------------------------------------------------- info

    @property
    def title(self) -> str:
        return self.path.stem

    @property
    def duration(self) -> float:
        return max((e["time"] + e["duration"] for e in self.events), default=0.0)

    def flagged(self, kind: str | None = FLAG_SNAPPED) -> list[dict]:
        """Các nốt còn cờ (mặc định chỉ nốt lạc giọng), theo thời gian."""
        return [e for e in self.events if e.get("flag") and (kind is None or e["flag"] == kind)]

    def next_flagged(self, after: float, backward: bool = False, kind: str | None = FLAG_SNAPPED) -> dict | None:
        """Nốt lạc kế tiếp sau (hoặc trước) thời điểm `after`; hết thì quay vòng."""
        flagged = self.flagged(kind)
        if not flagged:
            return None
        if backward:
            earlier = [e for e in flagged if e["time"] < after - 1e-6]
            return earlier[-1] if earlier else flagged[-1]
        later = [e for e in flagged if e["time"] > after + 1e-6]
        return later[0] if later else flagged[0]

    def events_from(self, start: float) -> list[dict]:
        """Các event từ thời điểm `start`, dời về 0 — dùng để nghe thử từ giữa bài."""
        return [{"time": e["time"] - start, "duration": e["duration"], "key": e["key"]}
                for e in self.events if e["time"] >= start - 1e-6]

    # ---------------------------------------------------------------- undo

    def checkpoint(self):
        """Lưu trạng thái trước khi sửa (gọi 1 lần trước mỗi thao tác)."""
        self._undo.append([dict(e) for e in self.events])
        if len(self._undo) > MAX_UNDO:
            self._undo.pop(0)
        self._redo.clear()

    @property
    def can_undo(self) -> bool:
        return bool(self._undo)

    @property
    def can_redo(self) -> bool:
        return bool(self._redo)

    def undo(self) -> bool:
        if not self._undo:
            return False
        self._redo.append(self.events)
        self.events = self._undo.pop()
        self.dirty = True
        return True

    def redo(self) -> bool:
        if not self._redo:
            return False
        self._undo.append(self.events)
        self.events = self._redo.pop()
        self.dirty = True
        return True

    # ---------------------------------------------------------------- sửa

    def _sort(self):
        self.events.sort(key=lambda e: (e["time"], key_index(e["key"])))

    def _changed(self):
        self.dirty = True

    def set_key(self, events: list[dict], key: str):
        """Đặt phím cho các nốt (VD người dùng bấm phím K khi đang chọn nốt)."""
        if key not in DEFAULT_KEY_LAYOUT or not events:
            return
        self.checkpoint()
        for e in events:
            e["key"] = key
            _clear_flag(e)
        self._sort()
        self._changed()

    def shift_key(self, events: list[dict], steps: int) -> bool:
        """Dời cao độ theo bậc trên lưới (+1 = phím cao hơn). Không dời được nếu ra ngoài lưới."""
        if not events or not steps:
            return False
        targets = [key_index(e["key"]) + steps for e in events]
        if min(targets) < 0 or max(targets) >= len(DEFAULT_KEY_LAYOUT):
            return False
        self.checkpoint()
        for e, idx in zip(events, targets):
            e["key"] = DEFAULT_KEY_LAYOUT[idx]
            _clear_flag(e)
        self._sort()
        self._changed()
        return True

    def move(self, events: list[dict], dt: float):
        """Dời thời gian các nốt dt giây (không cho âm)."""
        if not events or not dt:
            return
        dt = max(dt, -min(e["time"] for e in events))
        self.checkpoint()
        for e in events:
            e["time"] = round(e["time"] + dt, 4)
        self._sort()
        self._changed()

    def apply_drag(self, originals: list[tuple[dict, float, int]], dt: float, steps: int):
        """
        Áp kết quả kéo chuột: originals = [(event, time ban đầu, index phím ban đầu)].
        Không tự checkpoint — trang UI gọi checkpoint() 1 lần khi bắt đầu kéo.
        """
        dt = max(dt, -min(t for _e, t, _i in originals))
        lo = min(i for _e, _t, i in originals)
        hi = max(i for _e, _t, i in originals)
        steps = max(-lo, min(steps, len(DEFAULT_KEY_LAYOUT) - 1 - hi))
        for e, t, i in originals:
            e["time"] = round(t + dt, 4)
            e["key"] = DEFAULT_KEY_LAYOUT[i + steps]
        self._changed()

    def finish_drag(self, originals: list[tuple[dict, float, int]]):
        """Kết thúc kéo: nốt đã đổi phím thì bỏ cờ lạc, sort lại theo thời gian."""
        for e, _t, i in originals:
            if key_index(e["key"]) != i:
                _clear_flag(e)
        self._sort()

    def note_at(self, time: float, key: str, tol: float = 1e-3) -> dict | None:
        """Nốt cùng phím nằm đúng thời điểm `time` (sai số tol giây), nếu có."""
        for e in self.events:
            if e["key"] == key and abs(e["time"] - time) <= tol:
                return e
        return None

    def add(self, time: float, key: str, duration: float = DEFAULT_NOTE_DURATION) -> dict:
        """Thêm 1 nốt; đã có nốt cùng phím đúng lúc đó thì trả về nốt cũ (không thêm trùng)."""
        if key not in DEFAULT_KEY_LAYOUT:
            raise ValueError(f"Phím không hợp lệ: {key!r}")
        time = round(max(time, 0.0), 4)
        existing = self.note_at(time, key)
        if existing is not None:
            return existing
        self.checkpoint()
        event = {"time": time, "duration": round(max(duration, MIN_DURATION), 4), "key": key}
        self.events.append(event)
        self._sort()
        self._changed()
        return event

    def delete(self, events: list[dict]):
        if not events:
            return
        self.checkpoint()
        ids = {id(e) for e in events}
        self.events = [e for e in self.events if id(e) not in ids]
        self._changed()

    def accept(self, events: list[dict]):
        """Giữ nguyên nốt (đã nghe thấy ổn) → bỏ cờ lạc giọng."""
        events = [e for e in events if e.get("flag")]
        if not events:
            return
        self.checkpoint()
        for e in events:
            _clear_flag(e)
        self._changed()

    # ---------------------------------------------------------------- lưu

    def save(self):
        self.data["events"] = [
            {k: (round(v, 4) if isinstance(v, float) else v) for k, v in e.items()} for e in self.events
        ]
        tmp = self.path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(self.data, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.path)  # ghi file tạm rồi thay → không hỏng sheet nếu lỗi giữa chừng
        self.dirty = False
        self._mtime = self._disk_mtime()

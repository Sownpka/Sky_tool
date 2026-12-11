"""
practice.py
-----------
Logic chế độ "Tập chơi" — người dùng tự bấm phím theo sheet, app hướng dẫn và chấm điểm.
Không phụ thuộc giao diện để dễ test; GUI chỉ gọi press()/update() và đọc trạng thái.

Hai chế độ:
  - WaitSession  ("Chờ phím"): bài dừng lại chờ tới khi bấm đúng các phím của bước hiện tại
                 (hợp âm = nhiều phím cùng 1 bước, bấm theo thứ tự nào cũng được).
  - TempoSession ("Theo nhịp"): bài chạy theo thời gian thật, mỗi nốt được chấm
                 Chuẩn / Tốt / Trượt theo độ lệch so với thời điểm đúng.
"""

from dataclasses import dataclass, field

CHORD_WINDOW = 0.03      # các nốt cách nhau < 30ms coi là cùng 1 hợp âm
PERFECT_WINDOW = 0.08    # lệch ≤ 80ms → Chuẩn
GOOD_WINDOW = 0.16       # lệch ≤ 160ms → Tốt; quá nữa → Trượt
LEAD_IN = 2.0            # giây chờ trước nốt đầu ở chế độ Theo nhịp (để kịp nhìn phím sáng)
LOOKAHEAD = 1.2          # phím bắt đầu sáng dần trước khi tới nốt bao nhiêu giây


@dataclass
class Step:
    time: float
    keys: list[str]


def group_steps(events: list[dict]) -> list[Step]:
    """Gom các nốt gần như cùng lúc thành 1 bước (hợp âm), bỏ phím trùng trong cùng bước."""
    steps: list[Step] = []
    for e in sorted(events, key=lambda e: e["time"]):
        if steps and e["time"] - steps[-1].time <= CHORD_WINDOW:
            if e["key"] not in steps[-1].keys:
                steps[-1].keys.append(e["key"])
        else:
            steps.append(Step(e["time"], [e["key"]]))
    return steps


# -----------------------------------------------------------------------------
# Chờ phím
# -----------------------------------------------------------------------------

@dataclass
class WaitSession:
    steps: list[Step]
    index: int = 0
    pressed: set = field(default_factory=set)   # phím đã bấm đúng trong bước hiện tại
    correct: int = 0
    wrong: int = 0
    combo: int = 0
    best_combo: int = 0
    # Nốt của từng bước cho dòng nốt (result "hit" khi đã bấm đúng) — cùng kiểu TempoNote để vẽ chung
    marks: list = field(default_factory=list)

    def __post_init__(self):
        if not self.marks:
            self.marks = [[TempoNote(s.time, k) for k in s.keys] for s in self.steps]

    @classmethod
    def from_events(cls, events: list[dict]) -> "WaitSession":
        return cls(group_steps(events))

    @property
    def total_notes(self) -> int:
        return sum(len(s.keys) for s in self.steps)

    @property
    def done_notes(self) -> int:
        return sum(len(s.keys) for s in self.steps[:self.index]) + len(self.pressed)

    @property
    def finished(self) -> bool:
        return self.index >= len(self.steps)

    @property
    def accuracy(self) -> float:
        tries = self.correct + self.wrong
        return self.correct / tries if tries else 1.0

    def current_keys(self) -> list[str]:
        """Phím còn phải bấm ở bước hiện tại."""
        if self.finished:
            return []
        return [k for k in self.steps[self.index].keys if k not in self.pressed]

    def next_keys(self) -> list[str]:
        """Phím của bước kế tiếp (hiển thị mờ để chuẩn bị trước)."""
        nxt = self.index + 1
        return list(self.steps[nxt].keys) if nxt < len(self.steps) else []

    def press(self, key: str) -> str:
        """Trả về "hit" (đúng), "step" (đúng và xong bước), "done" (xong bài), "wrong", "ignored"."""
        if self.finished:
            return "ignored"
        step = self.steps[self.index]
        if key in step.keys and key not in self.pressed:
            self.pressed.add(key)
            for note in self.marks[self.index]:
                if note.key == key:
                    note.result = "hit"
            self.correct += 1
            self.combo += 1
            self.best_combo = max(self.best_combo, self.combo)
            if len(self.pressed) == len(step.keys):
                self.index += 1
                self.pressed = set()
                return "done" if self.finished else "step"
            return "hit"
        if key in self.pressed:
            return "ignored"  # bấm lại phím vừa bấm đúng trong cùng hợp âm — không phạt
        self.wrong += 1
        self.combo = 0
        return "wrong"


# -----------------------------------------------------------------------------
# Theo nhịp
# -----------------------------------------------------------------------------

@dataclass
class TempoNote:
    time: float          # thời điểm đúng (giây, tính từ lúc bắt đầu, đã chia speed + LEAD_IN)
    key: str
    result: str | None = None   # "perfect" | "good" | "miss"


@dataclass
class TempoSession:
    notes: list[TempoNote]
    start: float = 0.0          # perf_counter lúc bắt đầu
    perfect: int = 0
    good: int = 0
    miss: int = 0
    wrong: int = 0              # bấm phím không có nốt nào gần đó
    combo: int = 0
    best_combo: int = 0
    _first_open: int = 0        # index nốt đầu tiên chưa chấm (tối ưu tìm kiếm)

    @classmethod
    def from_events(cls, events: list[dict], start: float, speed: float = 1.0) -> "TempoSession":
        notes = [TempoNote(e["time"] / speed + LEAD_IN, e["key"])
                 for e in sorted(events, key=lambda e: e["time"])]
        return cls(notes, start=start)

    @property
    def total_notes(self) -> int:
        return len(self.notes)

    @property
    def judged(self) -> int:
        return self.perfect + self.good + self.miss

    @property
    def finished(self) -> bool:
        return self.judged >= len(self.notes)

    @property
    def accuracy(self) -> float:
        if not self.judged:
            return 1.0
        return (self.perfect + 0.6 * self.good) / self.judged

    @property
    def duration(self) -> float:
        return (self.notes[-1].time + GOOD_WINDOW) if self.notes else 0.0

    def elapsed(self, now: float) -> float:
        return now - self.start

    def _advance_first_open(self):
        while self._first_open < len(self.notes) and self.notes[self._first_open].result:
            self._first_open += 1

    def focus(self, now: float) -> tuple[list[TempoNote], list[TempoNote]]:
        """
        (nhóm nốt cần bấm bây giờ, nhóm ngay sau) cho dòng nốt: nhóm = các nốt cách nhau ≤ CHORD_WINDOW,
        nhóm "bây giờ" = nhóm đầu tiên còn nốt chưa chấm và chưa quá vùng Tốt. Không có thì [].
        """
        t = self.elapsed(now)
        groups: list[list[TempoNote]] = []
        for note in self.notes[self._first_open:]:
            if groups and note.time - groups[-1][0].time <= CHORD_WINDOW:
                groups[-1].append(note)
                continue
            if len(groups) == 2:
                break
            if not groups and (note.result is not None or note.time < t - GOOD_WINDOW):
                continue  # nốt đã chấm / sắp bị chấm trượt không còn là nốt "cần bấm"
            groups.append([note])
        while len(groups) < 2:
            groups.append([])
        return groups[0], groups[1]

    def update(self, now: float) -> list[TempoNote]:
        """Đánh dấu Trượt cho các nốt đã quá hạn. Trả về danh sách nốt vừa bị trượt."""
        t = self.elapsed(now)
        missed = []
        for note in self.notes[self._first_open:]:
            if note.time - t > GOOD_WINDOW:
                break
            if note.result is None and t - note.time > GOOD_WINDOW:
                note.result = "miss"
                self.miss += 1
                self.combo = 0
                missed.append(note)
        self._advance_first_open()
        return missed

    def press(self, key: str, now: float) -> str:
        """Chấm 1 lần bấm phím: "perfect" | "good" | "wrong" (không có nốt nào của phím đó gần đây)."""
        t = self.elapsed(now)
        best, best_dt = None, None
        for note in self.notes[self._first_open:]:
            if note.time - t > GOOD_WINDOW:
                break
            if note.result is None and note.key == key:
                dt = abs(note.time - t)
                if dt <= GOOD_WINDOW and (best_dt is None or dt < best_dt):
                    best, best_dt = note, dt
        if best is None:
            self.wrong += 1
            self.combo = 0
            return "wrong"
        best.result = "perfect" if best_dt <= PERFECT_WINDOW else "good"
        if best.result == "perfect":
            self.perfect += 1
        else:
            self.good += 1
        self.combo += 1
        self.best_combo = max(self.best_combo, self.combo)
        self._advance_first_open()
        return best.result

    def approach(self, now: float) -> dict[str, float]:
        """
        Mức độ "sắp tới" của từng phím để GUI tô màu: 0 = còn xa (LOOKAHEAD giây), 1 = đúng lúc bấm.
        Chỉ tính nốt chưa chấm gần nhất của mỗi phím.
        """
        t = self.elapsed(now)
        levels: dict[str, float] = {}
        for note in self.notes[self._first_open:]:
            ahead = note.time - t
            if ahead > LOOKAHEAD:
                break
            if note.result is not None or note.key in levels:
                continue
            levels[note.key] = 1.0 if ahead <= 0 else max(0.0, 1.0 - ahead / LOOKAHEAD)
        return levels

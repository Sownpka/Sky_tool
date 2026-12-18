"""
instrument.py
-------------
Nhạc cụ ảo để nghe thử sheet ngay trong app (không gửi phím vào game).

"synth" = tiếng gảy dây tự tổng hợp bằng Python thuần, không cần file — nhạc cụ duy nhất có sẵn trong bản cài, cũng là
tiếng dự phòng khi file hỏng.
Nhạc cụ khác cần tiếng mẫu assets/sounds/<nhạc cụ>/<số>.mp3 (phát bằng pygame.mixer): người dùng tự cài bằng gói tiếng
.zip (sound_pack.py), hoặc còn lại từ bản cài ≤ 1.0.22. available_instruments() chỉ liệt kê nhạc cụ có đủ file.
Nhạc cụ 8 nốt (trống, chuông, handpan): phím 9..15 dùng nốt thứ 8.

Cao độ cố định giống trong game: lưới 15 phím là âm giai Đô trưởng 2 quãng 8,
phím đầu (Y) = C4. Root note của sheet chỉ ảnh hưởng lúc convert, không ảnh hưởng
âm thanh trong game, nên nghe thử cũng không dùng root.
"""

import io
import math
import os
import threading
import wave
from array import array

import app_config
from midi_converter import DEFAULT_KEY_LAYOUT, build_scale_pitches

os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")

MIXER_RATE = 44100          # tiếng mẫu là mp3 44.1 kHz stereo
MIXER_CHANNELS = 32
SAMPLE_RATE = 22050         # tiếng tổng hợp (mixer tự đổi sang MIXER_RATE khi nạp)
NOTE_SECONDS = 1.8          # nốt ngân tự nhiên, không phụ thuộc thời gian giữ phím
DECAY_TAU = 0.55            # tốc độ tắt dần của âm (giây)
ATTACK_SECONDS = 0.004
PEAK = 0.38                 # chừa headroom để nhiều nốt chồng nhau không bị rè
SAMPLE_VOLUME = 0.8         # tiếng mẫu to sẵn, hạ bớt cho nhiều nốt chồng nhau không rè
BASE_NOTE = 60              # C4

SOUNDS_DIR = app_config.resource_path("assets/sounds")
# (id, số nốt có file) — id = tên thư mục trong assets/sounds; tên hiển thị ở i18n: "inst_<id>"
INSTRUMENTS = [
    ("harp", 15), ("piano", 15), ("old_harp", 15), ("old_piano", 15), ("winter_piano", 15), ("guitar", 15),
    ("toy_ukulele", 15), ("pipa", 15), ("contrabass", 15), ("flute", 15), ("ocarina", 15), ("horn", 15),
    ("trumpet", 15), ("xylophone", 15), ("kalimba", 15), ("bell", 8), ("hand_pan", 8), ("drum", 8),
    ("dundun", 8), ("synth", 0),
]
INSTRUMENT_IDS = [name for name, _ in INSTRUMENTS]
DEFAULT_INSTRUMENT = "harp"

# (bậc hoạ âm, biên độ, hệ số tắt nhanh thêm) — hoạ âm cao tắt nhanh hơn như dây đàn thật
HARMONICS = [(1, 1.0, 0.0), (2, 0.42, 1.8), (3, 0.20, 3.5), (4, 0.09, 5.5), (5, 0.04, 8.0)]


def midi_to_freq(midi_note: int) -> float:
    return 440.0 * 2 ** ((midi_note - 69) / 12)


def synth_pluck(freq: float) -> bytes:
    """Tổng hợp 1 nốt gảy dây, trả về PCM 16-bit mono ở SAMPLE_RATE."""
    n = int(SAMPLE_RATE * NOTE_SECONDS)
    attack_n = max(1, int(SAMPLE_RATE * ATTACK_SECONDS))
    release_n = int(SAMPLE_RATE * 0.05)  # fade cuối để không bị "tách"
    two_pi = 2 * math.pi
    sin = math.sin
    # Tắt dần theo hàm mũ: nhân dồn 1 hệ số mỗi mẫu thay vì gọi exp() từng mẫu (nhanh hơn nhiều)
    partials = [(two_pi * freq * h / SAMPLE_RATE, amp, math.exp(-(1 / DECAY_TAU + extra) / SAMPLE_RATE))
                for h, amp, extra in HARMONICS if freq * h < SAMPLE_RATE / 2]
    norm = PEAK * 32767 / sum(a for _, a, _ in partials)
    omegas = [w for w, _, _ in partials]
    levels = [a for _, a, _ in partials]
    factors = [f for _, _, f in partials]
    count = len(partials)
    out = array("h", bytes(2 * n))
    for i in range(n):
        v = 0.0
        for k in range(count):
            v += levels[k] * sin(omegas[k] * i)
            levels[k] *= factors[k]
        if i < attack_n:
            v *= i / attack_n
        elif i > n - release_n:
            v *= (n - i) / release_n
        out[i] = int(v * norm)
    return out.tobytes()


def pcm_to_wav(pcm: bytes, rate: int = SAMPLE_RATE) -> io.BytesIO:
    """Bọc PCM 16-bit mono thành file WAV trong bộ nhớ → mixer tự đổi tần số / số kênh khi nạp."""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm)
    buf.seek(0)
    return buf


def sample_files(name: str, sounds_dir=None) -> list:
    """15 đường dẫn mp3 theo thứ tự phím của nhạc cụ (nhạc cụ 8 nốt lặp nốt cuối). [] nếu là synth / không rõ."""
    count = dict(INSTRUMENTS).get(name, 0)
    base = (sounds_dir or SOUNDS_DIR) / name
    return [base / f"{min(i, count - 1)}.mp3" for i in range(len(DEFAULT_KEY_LAYOUT))] if count else []


def available_instruments(sounds_dir=None) -> list:
    """Id các nhạc cụ dùng được trên máy này: có đủ tiếng mẫu, cộng "synth" (luôn có)."""
    return [name for name, _count in INSTRUMENTS
            if all(path.is_file() for path in set(sample_files(name, sounds_dir)))]


class Instrument:
    """Bộ 15 nốt dùng chung cho nghe thử và chơi tay. An toàn khi gọi từ nhiều thread."""

    def __init__(self, name: str = DEFAULT_INSTRUMENT):
        usable = available_instruments()
        self._name = next((n for n in (name, DEFAULT_INSTRUMENT) if n in usable), "synth")
        self._sounds: dict | None = None     # phím → Sound của nhạc cụ đang dùng
        self._cache: dict = {}               # id nhạc cụ → {phím: Sound}, nạp 1 lần
        self._mixer = None
        self._lock = threading.Lock()
        self.error: str | None = None        # lỗi mixer (không có thiết bị âm thanh, thiếu pygame…)

    @property
    def ready(self) -> bool:
        return self._sounds is not None

    @property
    def name(self) -> str:
        return self._name

    def _load(self, name: str) -> dict:
        """Nạp tiếng của 1 nhạc cụ (gọi khi đang giữ lock, mixer đã init). Thiếu / hỏng file → tiếng tổng hợp."""
        if name in self._cache:
            return self._cache[name]
        mixer = self._mixer
        sounds = None
        files = sample_files(name)
        if files:
            try:
                by_path = {}
                sounds = {}
                for key, path in zip(DEFAULT_KEY_LAYOUT, files):
                    if path not in by_path:
                        by_path[path] = mixer.Sound(str(path))
                        by_path[path].set_volume(SAMPLE_VOLUME)
                    sounds[key] = by_path[path]
            except Exception:
                sounds = None
        if sounds is None:
            if "synth" in self._cache:
                return self._cache["synth"]
            pitches = build_scale_pitches(BASE_NOTE)
            sounds = {key: mixer.Sound(file=pcm_to_wav(synth_pluck(midi_to_freq(pitch))))
                      for key, pitch in zip(DEFAULT_KEY_LAYOUT, pitches)}
            self._cache["synth"] = sounds
        self._cache[name] = sounds
        return sounds

    def prepare(self) -> bool:
        """Khởi tạo mixer và nạp tiếng nhạc cụ đang chọn (tiếng tổng hợp mất ~1-2s lần đầu). Gọi lại không tốn gì."""
        with self._lock:
            if self._sounds is not None:
                return True
            if self.error:
                return False
            try:
                if self._mixer is None:
                    import pygame.mixer as mixer
                    # Buffer 512 mẫu ở 44.1 kHz ≈ 12ms → bấm phím nghe tiếng gần như tức thì
                    mixer.pre_init(MIXER_RATE, -16, 2, 512)
                    mixer.init()
                    mixer.set_num_channels(MIXER_CHANNELS)
                    self._mixer = mixer
                self._sounds = self._load(self._name)
                return True
            except Exception as exc:  # không có thiết bị âm thanh, thiếu pygame...
                self.error = str(exc)
                return False

    def set_instrument(self, name: str) -> bool:
        """Đổi nhạc cụ. Mixer đã chạy thì nạp luôn (vài trăm ms lần đầu — gọi từ thread phụ). False = id lạ."""
        if name not in INSTRUMENT_IDS:
            return False
        with self._lock:
            self._name = name
            if self._mixer is None or self.error:
                return True          # nạp khi prepare()
            try:
                self._sounds = self._load(name)
            except Exception as exc:
                self.error = str(exc)
                self._sounds = None
        return True

    def forget_samples(self):
        """Quên tiếng mẫu đã nạp (vừa cài gói tiếng mới) — lần set_instrument() / prepare() sau nạp lại từ file."""
        with self._lock:
            self._cache = {k: v for k, v in self._cache.items() if k == "synth"}

    def play_key(self, key: str):
        sounds = self._sounds
        if sounds is None:
            return
        sound = sounds.get(key)
        if sound is None:
            return
        # find_channel(True): hết kênh trống thì "cướp" kênh cũ nhất, nốt mới luôn được phát
        channel = self._mixer.find_channel(True)
        if channel is not None:
            channel.play(sound)

    def stop_all(self, fade_ms: int = 150):
        if self._sounds is not None:
            self._mixer.fadeout(fade_ms)

    def close(self):
        if self._mixer is not None:
            try:
                self._mixer.quit()
            except Exception:
                pass
            self._sounds = None
            self._cache = {}
            self._mixer = None

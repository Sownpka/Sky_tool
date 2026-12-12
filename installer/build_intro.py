"""
build_intro.py
--------------
Dựng sẵn intro lúc mở app (intro.py phát lại) thành assets/intro.webp — ảnh động WebP, SIZE×SIZE, FPS khung/giây.

Cùng kịch bản với intro của trang web (sky_web/site/sky-intro.js): camera bay xuyên mây, logo hiện ra, ngôi sao
lóe sáng, vệt sáng quét qua, hạt sáng vàng. Phần mờ dần cuối cùng không nằm trong file: app làm mờ cả cửa sổ
(để lộ cửa sổ chính phía sau) và cho phép bấm bỏ qua giữa chừng.

Vẽ mây + hạt sáng bằng Pillow lúc chạy thì quá chậm cho 30 khung/giây, nên dựng 1 lần ở đây (cần numpy, chỉ
máy build cần). Dựng lại khi đổi logo:  python installer/build_intro.py
"""

import math
import random
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter

ROOT = Path(__file__).resolve().parent.parent
LOGO = ROOT / "assets" / "icon.png"
OUT = ROOT / "assets" / "intro.webp"

SIZE = 560                 # cạnh khung (px)
FPS = 30
END_MS = 3250              # = mốc rời đi (2700) + thời gian rời đi (550) của bản web
EXIT_MS = 2700
T_CLOUDS = 1300
T_LOGO = (300, 1350)
T_FLARE = (1000, 1850)
T_SWEEP = (1400, 2200)
STAGE = 0.8                # logo chiếm 80% cạnh khung (web: min(80vmin, 600px))
SEED = 7


# ---------------------------------------------------------------- tiện ích

def clamp(v, a, b):
    return a if v < a else b if v > b else v


def prog(t, a, b):
    return clamp((t - a) / (b - a), 0.0, 1.0)


def ease_out_cubic(p):
    return 1 - (1 - p) ** 3


def ease_in_out(p):
    return 4 * p ** 3 if p < 0.5 else 1 - (-2 * p + 2) ** 3 / 2


def ease_out_back(p):
    c = 1.4
    return 1 + (c + 1) * (p - 1) ** 3 + c * (p - 1) ** 2


def hex_rgb(h):
    return np.array([int(h[i:i + 2], 16) / 255 for i in (1, 3, 5)], dtype=np.float32)


def radial(size, stops, cx=None, cy=None, rx=None, ry=None):
    """Mảng float (size, size, 4) RGBA của gradient tròn/elip: stops = [(vị trí 0..1, (r,g,b) 0..1, alpha)]."""
    cx = size / 2 if cx is None else cx
    cy = size / 2 if cy is None else cy
    rx = size / 2 if rx is None else rx
    ry = rx if ry is None else ry
    yy, xx = np.mgrid[0:size, 0:size].astype(np.float32) + 0.5
    d = np.sqrt(((xx - cx) / rx) ** 2 + ((yy - cy) / ry) ** 2)
    pos = np.array([s[0] for s in stops], dtype=np.float32)
    out = np.zeros((size, size, 4), dtype=np.float32)
    for ch in range(3):
        out[..., ch] = np.interp(d, pos, [s[1][ch] for s in stops])
    out[..., 3] = np.interp(d, pos, [s[2] for s in stops])
    return out


def over(base, src, x, y, alpha=1.0):
    """Dán src (RGBA float, alpha thẳng) lên base (RGB float) tại góc (x, y), kiểu source-over."""
    _paste(base, src, x, y, alpha, "over")


def screen(base, src, x, y, alpha=1.0):
    _paste(base, src, x, y, alpha, "screen")


def add(base, src, x, y, alpha=1.0):
    _paste(base, src, x, y, alpha, "add")


def _paste(base, src, x, y, alpha, mode):
    h, w = src.shape[:2]
    x, y = int(round(x)), int(round(y))
    bx0, by0 = max(x, 0), max(y, 0)
    bx1, by1 = min(x + w, base.shape[1]), min(y + h, base.shape[0])
    if bx0 >= bx1 or by0 >= by1:
        return
    s = src[by0 - y:by1 - y, bx0 - x:bx1 - x]
    a = s[..., 3:4] * alpha
    b = base[by0:by1, bx0:bx1]
    if mode == "over":
        b[...] = b * (1 - a) + s[..., :3] * a
    elif mode == "screen":
        b[...] = 1 - (1 - b) * (1 - s[..., :3] * a)
    else:
        b[...] = np.minimum(b + s[..., :3] * a, 1.0)


def to_float(im: Image.Image):
    return np.asarray(im.convert("RGBA"), dtype=np.float32) / 255


def resized(arr, w, h):
    """Đổi cỡ mảng RGBA float (qua Pillow, alpha nhân trước để viền không bị viền tối)."""
    w, h = max(1, int(round(w))), max(1, int(round(h)))
    pm = arr.copy()
    pm[..., :3] *= pm[..., 3:4]
    im = Image.fromarray((pm * 255 + 0.5).astype(np.uint8), "RGBA").resize((w, h), Image.BILINEAR)
    out = np.asarray(im, dtype=np.float32) / 255
    a = out[..., 3:4]
    out[..., :3] = np.where(a > 1e-4, out[..., :3] / np.maximum(a, 1e-4), 0)
    return out


# ---------------------------------------------------------------- sprite

def cloud_sprite(seed, rng):
    S = 512
    sprite = np.zeros((S, S, 4), dtype=np.float32)  # alpha nhân trước
    n = 16 + (seed % 3) * 3
    for pas in range(2):
        col = (1.0, 1.0, 1.0) if pas else (205 / 255, 222 / 255, 1.0)
        a0, a1 = (0.9, 0.45) if pas else (0.75, 0.35)
        for _ in range(n):
            ang = rng.random() * math.pi * 2
            d = rng.random() * S * 0.22
            x = S / 2 + math.cos(ang) * d * 1.25
            y = S / 2 + math.sin(ang) * d * 0.6
            r = rng.uniform(S * 0.12, S * 0.24) * (0.8 if pas else 1)
            if pas:
                y -= S * 0.05
            blob = radial(S, [(0, col, a0), (0.55, col, a1), (1, col, 0.0), (99, col, 0.0)], x, y, r)
            a = blob[..., 3:4]
            sprite[..., :3] = sprite[..., :3] * (1 - a) + blob[..., :3] * a
            sprite[..., 3:4] = sprite[..., 3:4] * (1 - a) + a
    out = sprite.copy()
    a = out[..., 3:4]
    out[..., :3] = np.where(a > 1e-4, out[..., :3] / np.maximum(a, 1e-4), 0)
    return out


def spark_sprite():
    S = 64
    m = S / 2
    glow = radial(S, [(0, (1, 252 / 255, 235 / 255), 1.0), (0.15, (1, 232 / 255, 170 / 255), 0.75),
                      (0.45, (1, 214 / 255, 130 / 255), 0.12), (1, (1, 214 / 255, 130 / 255), 0.0),
                      (99, (1, 214 / 255, 130 / 255), 0.0)])
    # ngôi sao 4 cánh (đường cong lõm về tâm): |x|^0.5 + |y|^0.5 <= (m-4)^0.5
    yy, xx = np.mgrid[0:S, 0:S].astype(np.float32) + 0.5
    star = (np.sqrt(np.abs(xx - m)) + np.sqrt(np.abs(yy - m))) <= math.sqrt(m - 4)
    a = star[..., None] * 0.9
    glow[..., :3] = glow[..., :3] * (1 - a) + np.array([1, 250 / 255, 230 / 255]) * a
    glow[..., 3:4] = glow[..., 3:4] * (1 - a) + a
    return glow


def flare_sprite(size):
    """Ngôi sao lóe: quầng tròn + 2 vệt sáng ngang / dọc (bản web: .si-flare)."""
    warm = (1, 235 / 255, 190 / 255)
    g = radial(size, [(0, (1, 250 / 255, 235 / 255), 0.95), (0.30, (1, 226 / 255, 160 / 255), 0.45),
                      (0.70, (1, 210 / 255, 140 / 255), 0.0), (99, (1, 1, 1), 0.0)], rx=size * 0.23)
    h = radial(size, [(0, (1, 1, 1), 1.0), (0.35, warm, 0.6), (0.70, warm, 0.0), (99, warm, 0.0)],
               rx=size * 0.5, ry=size * 0.016)
    v = radial(size, [(0, (1, 1, 1), 1.0), (0.35, warm, 0.6), (0.70, warm, 0.0), (99, warm, 0.0)],
               rx=size * 0.016, ry=size * 0.5)
    out = np.zeros_like(g)
    for layer in (g, h, v):  # cộng kiểu screen
        a = layer[..., 3:4]
        out[..., :3] = 1 - (1 - out[..., :3] * out[..., 3:4]) * (1 - layer[..., :3] * a)
        out[..., 3:4] = 1 - (1 - out[..., 3:4]) * (1 - a)
        out[..., :3] = np.where(out[..., 3:4] > 1e-4, out[..., :3] / np.maximum(out[..., 3:4], 1e-4), 0)
    return out


def logo_mask(side):
    """Mặt nạ tròn của logo: đặc tới 82% bán kính rồi mờ dần tới mép (bản web: mask-image)."""
    yy, xx = np.mgrid[0:side, 0:side].astype(np.float32) + 0.5
    d = np.sqrt((xx - side / 2) ** 2 + (yy - side / 2) ** 2) / (side / 2)
    return np.clip((1.0 - d) / 0.18, 0, 1)


# ---------------------------------------------------------------- dựng khung

def build():
    rng = random.Random(SEED)
    S, R = SIZE, SIZE / 2
    bg = radial(S, [(0, hex_rgb("#3f7fd6"), 1), (0.38, hex_rgb("#2358b0"), 1), (0.72, hex_rgb("#123a86"), 1),
                    (1, hex_rgb("#0a2763"), 1), (99, hex_rgb("#0a2763"), 1)],
                cy=S * 0.45, rx=S * 0.74, ry=S * 0.78)[..., :3]

    sprites = [cloud_sprite(i, rng) for i in range(4)]
    clouds = []
    for i in range(26):
        ang, rad = rng.random() * math.pi * 2, math.sqrt(rng.random()) * 1.1
        clouds.append({"x": math.cos(ang) * rad * 1.4, "y": math.sin(ang) * rad * 0.9, "z": rng.uniform(0.45, 2.4),
                       "s": rng.uniform(1.1, 1.9), "img": sprites[i % 4], "flip": rng.random() < 0.5})
    clouds.sort(key=lambda c: -c["z"])
    for c in clouds:
        if c["flip"]:
            c["img"] = c["img"][:, ::-1].copy()

    stage = S * STAGE
    sx0 = sy0 = (S - stage) / 2
    logo_src = Image.open(LOGO).convert("RGBA")
    spark = spark_sprite()
    flare = flare_sprite(int(stage * 0.56))
    parts = []
    bw = stage

    def emit(x, y, vx, vy, life, size):
        parts.append({"x": x, "y": y, "vx": vx, "vy": vy, "t": 0.0, "life": life, "size": size,
                      "tw": rng.uniform(0, 6.28)})

    frames = []
    burst, spawn = False, 0.0
    dt = 1 / FPS
    n = int(END_MS / 1000 * FPS) + 1
    for f in range(n):
        t = f * 1000 / FPS
        frame = bg.copy()

        # mây: toạ độ 3D, camera bay tới trước
        if t < T_CLOUDS + 100:
            travel = ease_in_out(prog(t, 0, T_CLOUDS)) * 2.5
            for c in clouds:
                z = c["z"] - travel
                if z <= 0.12:
                    continue
                k = 1 / z
                size = R * c["s"] * k * 1.6
                px, py = S / 2 + c["x"] * R * k, S / 2 + c["y"] * R * k
                alpha = clamp((z - 0.12) / 0.45, 0, 1) * clamp((3 - z) / 0.8, 0, 1)
                if alpha <= 0 or size < 2:
                    continue
                x0, y0 = px - size / 2, py - size / 2
                # chỉ đổi cỡ phần sprite nằm trong khung (mây sát camera to gấp nhiều lần khung)
                sc = size / 512
                cx0, cy0 = max(0, int((0 - x0) / sc)), max(0, int((0 - y0) / sc))
                cx1, cy1 = min(512, int(math.ceil((S - x0) / sc))), min(512, int(math.ceil((S - y0) / sc)))
                if cx0 >= cx1 or cy0 >= cy1:
                    continue
                part = resized(c["img"][cy0:cy1, cx0:cx1], (cx1 - cx0) * sc, (cy1 - cy0) * sc)
                over(frame, part, x0 + cx0 * sc, y0 + cy0 * sc, alpha)
            haze = 1 - prog(t, 0, 700)
            if haze > 0:
                frame[...] = frame * (1 - haze * 0.85) + hex_rgb("#e6efff") * haze * 0.85

        # logo
        p_in = prog(t, *T_LOGO)
        e = ease_out_cubic(p_in)
        breathe = 1 + 0.012 * math.sin(max(0, t - T_LOGO[1]) / 520)
        scale = (1.22 - 0.22 * e) * (breathe if p_in >= 1 else 1)
        p_out = prog(t, EXIT_MS, END_MS)
        scale *= 1 + 0.08 * ease_in_out(p_out)
        flash = max(0, 1 - abs(t - 1250) / 380)
        blur = 16 * (1 - e) * (S / 600)
        if e > 0.003:
            side = int(round(stage * scale))
            im = logo_src.resize((side, side), Image.LANCZOS)
            if blur > 0.2:
                im = im.filter(ImageFilter.GaussianBlur(blur / 2))
            arr = to_float(im)
            arr[..., 3] *= logo_mask(side)
            if flash > 0:
                arr[..., :3] = np.minimum(arr[..., :3] * (1 + 0.28 * flash), 1)
            lx = S / 2 - side / 2
            ly = S / 2 - side / 2
            over(frame, arr, lx, ly, e)

            # vệt sáng quét qua (chỉ trong vùng logo)
            ps = prog(t, *T_SWEEP)
            if 0 < ps < 1:
                op = math.sin(ps * math.pi)
                band_w = side * 0.34
                bx = -1.4 * band_w + ps * 4.4 * band_w
                yy, xx = np.mgrid[0:side, 0:side].astype(np.float32) + 0.5
                xs = xx + (yy - side / 2) * math.tan(math.radians(18)) - bx  # skewX(-18deg)
                u = np.clip(xs / band_w, 0, 1)
                inside = (xs >= 0) & (xs <= band_w)
                ga = np.where(inside, 0.55 * (1 - np.abs(u - 0.5) * 2), 0) * logo_mask(side) * op
                sweep = np.zeros((side, side, 4), dtype=np.float32)
                sweep[..., :3] = (1, 244 / 255, 214 / 255)
                sweep[..., 3] = ga
                screen(frame, sweep, lx, ly)

        # ngôi sao lóe ở đỉnh logo + chùm hạt sáng
        pf = prog(t, *T_FLARE)
        fx, fy = sx0 + stage / 2, sy0 + stage * 0.076
        if 0 < pf < 1:
            up = ease_out_back(pf / 0.35) if pf < 0.35 else 1 - ease_in_out((pf - 0.35) / 0.65) * 0.9
            op = 1 if pf < 0.35 else 1 - (pf - 0.35) / 0.65
            side = int(round(flare.shape[0] * up * 1.25))
            if side > 2:
                im = Image.fromarray((flare * 255).astype(np.uint8), "RGBA").resize((side, side), Image.BILINEAR)
                im = im.rotate(-pf * 12, resample=Image.BILINEAR)
                screen(frame, to_float(im), fx - side / 2, fy - side / 2, op)
        if not burst and t >= T_FLARE[0] + 180:
            burst = True
            for _ in range(26):
                a2, v = rng.uniform(0, math.pi * 2), rng.uniform(40, 170) * (bw / 600)
                emit(fx, fy, math.cos(a2) * v, math.sin(a2) * v * 0.8 + 15, rng.uniform(0.7, 1.3),
                     rng.uniform(0.25, 0.6))
        if t > 1050:
            spawn += dt * 34
            while spawn > 1:
                spawn -= 1
                a3, rr = rng.uniform(0, math.pi * 2), bw * rng.uniform(0.36, 0.47)
                emit(S / 2 + math.cos(a3) * rr, S / 2 + math.sin(a3) * rr, rng.uniform(-8, 8),
                     -rng.uniform(14, 40) * (bw / 600), rng.uniform(1.2, 2.2), rng.uniform(0.18, 0.42))
        for q in list(parts):
            q["t"] += dt
            if q["t"] >= q["life"]:
                parts.remove(q)
                continue
            q["x"] += q["vx"] * dt
            q["y"] += q["vy"] * dt
            q["vx"] *= 0.985
            q["vy"] *= 0.985
            lf = q["t"] / q["life"]
            tw = 0.65 + 0.35 * math.sin(q["tw"] + q["t"] * 9)
            sz = 64 * q["size"] * (bw / 600) * (lf / 0.2 if lf < 0.2 else 1)
            if sz >= 2:
                add(frame, resized(spark, sz, sz), q["x"] - sz / 2, q["y"] - sz / 2, (1 - lf) * tw)

        frames.append(Image.fromarray((np.clip(frame, 0, 1) * 255 + 0.5).astype(np.uint8), "RGB"))
        print(f"\rkhung {f + 1}/{n}", end="", flush=True)
    print()
    return frames


def main():
    frames = build()
    frames[0].save(OUT, save_all=True, append_images=frames[1:], duration=round(1000 / FPS), loop=1,
                   quality=80, method=6)
    print(f"Đã ghi {OUT} ({OUT.stat().st_size // 1024} KB, {len(frames)} khung)")


if __name__ == "__main__":
    sys.exit(main())

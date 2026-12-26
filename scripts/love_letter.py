#!/usr/bin/env python3
"""
coded a love letter in Python.
Exact 1080x1920 @ 30fps (15.0s, 450 frames) procedural ASCII + 3D particle & rose animation
with self-referential scrolling source code panel (62/38 split).
"""

import keyword
import math
import multiprocessing as mp
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

# ---------------------------------------------------------------------------
# Master Canvas & Timeline Configuration
# ---------------------------------------------------------------------------
WIDTH = 1080
HEIGHT = 1920
FPS = 30
DURATION = 15.0
TOTAL_FRAMES = int(round(DURATION * FPS))  # 450 frames
OUTPUT_NAME = "recreated_video.mp4"

# Exact 62/38 Vertical Split
TOP_H = 1190
BOT_Y = 1190
HEADER_H = 88
CODE_VIEW_Y0 = BOT_Y + HEADER_H  # 1278
CODE_VIEW_H = 594
CODE_VIEW_Y1 = CODE_VIEW_Y0 + CODE_VIEW_H  # 1872

# Micro-ASCII Screen-Space Grid for Top Stage (180 x 132 cells -> 1080 x 1188)
CELL_W = 6
CELL_H = 9
GRID_W = WIDTH // CELL_W     # 180
GRID_H = TOP_H // CELL_H     # 132
GRID_PX_H = GRID_H * CELL_H  # 1188

# 2x Supersampled Z-Buffer Grid for 3D Rose, Stem, Leaves & Falling Petals
SS_W = GRID_W * 2  # 360
SS_H = GRID_H * 2  # 264

_CTX = {}


# ---------------------------------------------------------------------------
# Mathematical Easing & Utility Helpers
# ---------------------------------------------------------------------------
def clamp(x, lo=0.0, hi=1.0):
    return max(lo, min(hi, x))


def pos_pow(arr, exp):
    return np.power(np.maximum(arr, 0.0), exp)


def smoothstep(e0, e1, x):
    if e1 <= e0:
        return 1.0 if x >= e1 else 0.0
    t = np.clip((x - e0) / (e1 - e0), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def smootherstep(e0, e1, x):
    if e1 <= e0:
        return 1.0 if x >= e1 else 0.0
    t = np.clip((x - e0) / (e1 - e0), 0.0, 1.0)
    return t * t * t * (t * (t * 6.0 - 15.0) + 10.0)


def find_ffmpeg():
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception as exc:
        raise RuntimeError("FFmpeg not found. Install imageio-ffmpeg or add ffmpeg to PATH.") from exc


def load_font(candidates, size):
    search_dirs = [
        Path(r"C:\Windows\Fonts"),
        Path("/System/Library/Fonts"),
        Path("/System/Library/Fonts/Supplemental"),
        Path("/Library/Fonts"),
        Path("/usr/share/fonts/truetype/dejavu"),
        Path("/usr/share/fonts/truetype/liberation"),
        Path("/usr/share/fonts/TTF"),
    ]
    fallbacks = list(candidates) + [
        "Courier New.ttf",
        "Menlo.ttc",
        "DejaVuSansMono.ttf",
        "LiberationMono-Regular.ttf",
    ]
    for name in fallbacks:
        for d in search_dirs:
            p = d / name
            if p.exists():
                try:
                    return ImageFont.truetype(str(p), size)
                except Exception:
                    continue
        try:
            return ImageFont.truetype(name, size)
        except Exception:
            continue
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


# ---------------------------------------------------------------------------
# Pre-Baked Vectorized ASCII Glyph Atlases
# ---------------------------------------------------------------------------
def build_glyph_atlases():
    glyph_font = load_font(["consolab.ttf", "consola.ttf", "CascadiaMono.ttf", "courbd.ttf"], 11)

    def render_tile(ch):
        if ch == " ":
            return np.zeros((CELL_H, CELL_W), dtype=np.float32)
        im = Image.new("L", (CELL_W * 3, CELL_H * 3), 0)
        dr = ImageDraw.Draw(im)
        bbox = dr.textbbox((0, 0), ch, font=glyph_font)
        w = max(1, bbox[2] - bbox[0])
        h = max(1, bbox[3] - bbox[1])
        ox = (CELL_W * 3 - w) * 0.5 - bbox[0]
        oy = (CELL_H * 3 - h) * 0.5 - bbox[1]
        dr.text((ox, oy), ch, fill=255, font=glyph_font)
        arr = np.asarray(im, dtype=np.float32)
        ys, xs = np.where(arr > 14)
        if len(ys) == 0:
            return np.zeros((CELL_H, CELL_W), dtype=np.float32)
        cx = int(round(0.5 * (xs.min() + xs.max()) - CELL_W * 0.5))
        cy = int(round(0.5 * (ys.min() + ys.max()) - CELL_H * 0.5))
        cx = max(0, min(CELL_W * 2, cx))
        cy = max(0, min(CELL_H * 2, cy))
        tile = arr[cy : cy + CELL_H, cx : cx + CELL_W] / 255.0
        mx = float(tile.max())
        if mx > 0.05:
            # Boost stroke crispness so micro-ASCII glyphs stand out sharply against pure black
            tile = np.clip((tile / mx) * 1.18, 0.0, 1.0)
        return tile.astype(np.float32)

    # 1. Smooth 3D surface luminance ramp (12 levels, crisp dot-to-dense-glyph progression)
    ramp_chars = [" ", ".", ":", "-", "=", "+", "*", "o", "x", "%", "#", "@"]
    atlas_ramp = np.stack([render_tile(c) for c in ramp_chars], axis=0)

    # 2. Rich woven code/letter character bank for the ASCII envelope (6 buckets x 8 chars)
    buckets = [
        [".", ",", "'", ":", ".", ";", "-", "."],
        [":", ";", "-", "~", "/", "\\", "!", "|"],
        ["+", "=", "c", "e", "o", "r", "s", "v"],
        ["a", "d", "g", "h", "n", "p", "t", "u"],
        ["A", "E", "H", "K", "N", "R", "*", "%"],
        ["@", "#", "M", "W", "&", "$", "B", "@"],
    ]
    atlas_env = np.zeros((len(buckets), 8, CELL_H, CELL_W), dtype=np.float32)
    for bi, row in enumerate(buckets):
        for ci, ch in enumerate(row):
            atlas_env[bi, ci] = render_tile(ch)

    return atlas_ramp, atlas_env


def rasterize_ascii_grid(char_tiles, color_grid, underfill=0.0):
    """
    Convert (GRID_H, GRID_W, CELL_H, CELL_W) glyph masks and (GRID_H, GRID_W, 3) colors
    into a (TOP_H, WIDTH, 3) float32 image in ~2ms.
    """
    if underfill > 0.0:
        eff = np.clip(underfill + (1.0 - underfill) * char_tiles, 0.0, 1.0)
    else:
        eff = char_tiles
    active = (color_grid.max(axis=2) > 0.5)[:, :, None, None]
    eff = np.where(active, eff, 0.0)
    rgb = eff[..., None] * color_grid[:, :, None, None, :]
    img = rgb.transpose(0, 2, 1, 3, 4).reshape(GRID_PX_H, WIDTH, 3)
    if TOP_H > GRID_PX_H:
        out = np.zeros((TOP_H, WIDTH, 3), dtype=np.float32)
        out[:GRID_PX_H] = img
        return out
    return img


# ---------------------------------------------------------------------------
# Ambient Background: Twinkling Stars & Blurred Bokeh Rose Petals
# ---------------------------------------------------------------------------
def build_ambient_assets(rng):
    n_stars = 48
    stars = {
        "x": rng.uniform(35, WIDTH - 35, n_stars).astype(np.float32),
        "y": rng.uniform(45, TOP_H - 65, n_stars).astype(np.float32),
        "r": rng.uniform(0.9, 2.0, n_stars).astype(np.float32),
        "freq": rng.uniform(1.6, 3.8, n_stars).astype(np.float32),
        "phase": rng.uniform(0.0, 2.0 * math.pi, n_stars).astype(np.float32),
        "base": rng.uniform(0.32, 0.86, n_stars).astype(np.float32),
    }

    sprites = []
    sz = 64
    yy, xx = np.mgrid[0:sz, 0:sz].astype(np.float32)
    cx = cy = sz * 0.5
    for i in range(24):
        ang = (i / 24.0) * 2.0 * math.pi
        tilt = 0.48 + 0.48 * abs(math.cos(i * 0.85))
        ca, sa = math.cos(ang), math.sin(ang)
        dx = xx - cx
        dy = yy - cy
        rx = (ca * dx + sa * dy) / 14.5
        ry = (-sa * dx + ca * dy) / (11.5 * tilt)
        u = np.clip((rx + 1.0) * 0.5, 0.0, 1.0)
        w_prof = pos_pow(np.sin(np.pi * u), 0.72) * (0.75 + 0.35 * u)
        dist = np.abs(ry) / np.maximum(w_prof, 1e-3)
        mask = np.clip((1.0 - dist) * 3.5, 0.0, 1.0) * ((rx >= -1.0) & (rx <= 1.0))
        shade = np.clip(0.45 + 0.55 * u + 0.18 * ry, 0.25, 1.05)
        rgb = np.zeros((sz, sz, 4), dtype=np.uint8)
        rgb[..., 0] = np.clip(186.0 * shade, 0, 255).astype(np.uint8)
        rgb[..., 1] = np.clip(24.0 * pos_pow(shade, 1.3), 0, 255).astype(np.uint8)
        rgb[..., 2] = np.clip(44.0 * pos_pow(shade, 1.1), 0, 255).astype(np.uint8)
        rgb[..., 3] = np.clip(np.nan_to_num(mask) * 198.0, 0, 255).astype(np.uint8)
        pil_sp = Image.fromarray(rgb, mode="RGBA").filter(
            ImageFilter.GaussianBlur(radius=2.5 + (i % 3) * 0.85)
        )
        sprites.append(np.asarray(pil_sp, dtype=np.float32))

    n_petals = 20
    petals = {
        "x0": rng.uniform(30, WIDTH - 30, n_petals).astype(np.float32),
        "y0": rng.uniform(-TOP_H, TOP_H, n_petals).astype(np.float32),
        "vy": rng.uniform(42.0, 78.0, n_petals).astype(np.float32),
        "vx": rng.uniform(-10.0, 14.0, n_petals).astype(np.float32),
        "sway_a": rng.uniform(14.0, 34.0, n_petals).astype(np.float32),
        "sway_f": rng.uniform(0.8, 1.7, n_petals).astype(np.float32),
        "phase": rng.uniform(0.0, 2.0 * math.pi, n_petals).astype(np.float32),
        "spin": rng.uniform(1.8, 4.2, n_petals).astype(np.float32),
        "alpha": rng.uniform(0.45, 0.86, n_petals).astype(np.float32),
    }
    return stars, sprites, petals


def render_ambient_background(canvas, t, ctx):
    amb_w = float(smoothstep(1.12, 1.85, t))
    if amb_w <= 0.002:
        return

    stars = ctx["stars"]
    for i in range(len(stars["x"])):
        sx = int(round(float(stars["x"][i])))
        sy = int(round(float(stars["y"][i])))
        tw = 0.30 + 0.70 * ((0.5 + 0.5 * math.sin(t * float(stars["freq"][i]) + float(stars["phase"][i]))) ** 1.7)
        val = amb_w * float(stars["base"][i]) * tw
        r = int(math.ceil(float(stars["r"][i])) + 1)
        y0, y1 = max(0, sy - r), min(TOP_H, sy + r + 1)
        x0, x1 = max(0, sx - r), min(WIDTH, sx + r + 1)
        yy, xx = np.ogrid[y0:y1, x0:x1]
        d2 = ((xx - stars["x"][i]) ** 2 + (yy - stars["y"][i]) ** 2) / max(0.6, float(stars["r"][i]) ** 2)
        kern = np.exp(-d2 * 1.4)[..., None] * val
        col = np.array([210.0, 204.0, 200.0], dtype=np.float32)
        canvas[y0:y1, x0:x1] += kern * col

    sprites = ctx["bokeh_sprites"]
    petals = ctx["bokeh_petals"]
    span_y = TOP_H + 140.0
    for i in range(len(petals["x0"])):
        py = (float(petals["y0"][i]) + float(petals["vy"][i]) * t) % span_y - 70.0
        px = (
            float(petals["x0"][i])
            + float(petals["vx"][i]) * t
            + float(petals["sway_a"][i]) * math.sin(t * float(petals["sway_f"][i]) + float(petals["phase"][i]))
        ) % (WIDTH + 80.0) - 40.0
        sp_idx = int((t * float(petals["spin"][i]) + i * 3.7) % len(sprites))
        sp = sprites[sp_idx]
        sh, sw = sp.shape[:2]
        x0 = int(round(px - sw * 0.5))
        y0 = int(round(py - sh * 0.5))
        x1, y1 = x0 + sw, y0 + sh
        cx0, cy0 = max(0, x0), max(0, y0)
        cx1, cy1 = min(WIDTH, x1), min(TOP_H, y1)
        if cx1 <= cx0 or cy1 <= cy0:
            continue
        sub_sp = sp[cy0 - y0 : cy1 - y0, cx0 - x0 : cx1 - x0]
        a = (sub_sp[..., 3:4] / 255.0) * amb_w * float(petals["alpha"][i])
        canvas[cy0:cy1, cx0:cx1] = canvas[cy0:cy1, cx0:cx1] * (1.0 - a) + sub_sp[..., :3] * a


# ---------------------------------------------------------------------------
# Act I & II: Micro-ASCII Envelope, Splitting 3D Wax Heart & Rising Letter
# ---------------------------------------------------------------------------
def build_parchment_card(rng):
    w, h = 444, 340
    base = np.empty((h, w, 3), dtype=np.float32)
    base[..., 0] = 223.0
    base[..., 1] = 212.0
    base[..., 2] = 195.0

    # Multi-scale matte parchment fiber grain
    fine = rng.normal(0.0, 4.6, (h, w)).astype(np.float32)
    coarse_small = rng.normal(0.0, 5.8, (h // 6 + 2, w // 6 + 2)).astype(np.float32)
    coarse_pil = Image.fromarray(np.clip(128.0 + coarse_small * 4.0, 0, 255).astype(np.uint8))
    coarse = (np.asarray(coarse_pil.resize((w, h), Image.BILINEAR), dtype=np.float32) - 128.0) * 0.26
    horiz_fibers = rng.normal(0.0, 2.2, (h, w // 14 + 2)).astype(np.float32)
    hf_pil = Image.fromarray(np.clip(128.0 + horiz_fibers * 8.0, 0, 255).astype(np.uint8))
    hf = (np.asarray(hf_pil.resize((w, h), Image.BILINEAR), dtype=np.float32) - 128.0) * 0.16

    grain = (fine + coarse + hf)[..., None]
    card = np.clip(base + grain, 148.0, 238.0)

    # Crisp stippled/ASCII-like deckled 8px border around top, left, and right edges of card
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    edge_d = np.minimum(np.minimum(xx, w - 1 - xx), yy)
    stipple = rng.uniform(0.62, 1.02, (h, w)).astype(np.float32)
    border_shade = np.where(
        edge_d < 8.0,
        (0.58 + 0.048 * edge_d) * (0.82 + 0.18 * stipple),
        1.0 - 0.03 * np.exp(-((edge_d - 8.0) / 18.0)),
    )
    card *= np.clip(border_shade, 0.45, 1.02)[..., None]
    return np.clip(card, 0.0, 242.0).astype(np.float32)


def render_envelope_and_letter(canvas, t, ctx, return_mask=False):
    """
    Render Act I & Act II (0.0s -> 6.08s):
    - Crisp zero-underfill woven ASCII envelope with straight horizontal top pocket mouth
    - Glossy 3D crimson wax heart seal cracking & separating (0.0s -> 2.38s)
    - Matte parchment card rising cleanly out of straight pocket mouth + 3-line quote
    """
    if t >= 6.10:
        return None

    env_w = 528.0
    env_h = 340.0
    env_x0 = (WIDTH - env_w) * 0.5  # 276.0

    shift_u = float(smootherstep(2.15, 3.00, t))
    env_y0 = 462.0 + 146.0 * shift_u  # 462 -> 608
    env_y1 = env_y0 + env_h           # 802 -> 948

    flap_u = float(smootherstep(2.02, 2.62, t))
    theta = flap_u * math.pi
    cos_th = math.cos(theta)
    flap_tip_y = env_y0 + (188.0 * cos_th if cos_th >= 0.0 else 168.0 * cos_th)

    gx = (np.arange(GRID_W, dtype=np.float32) + 0.5) * CELL_W
    gy = (np.arange(GRID_H, dtype=np.float32) + 0.5) * CELL_H
    xx, yy = np.meshgrid(gx, gy)

    u = (xx - env_x0) / env_w
    v = (yy - env_y0) / env_h
    in_rect = (u >= 0.0) & (u <= 1.0) & (v >= 0.0) & (v <= 1.0)

    noise_idx = ctx["env_char_noise"]
    weave = ctx["env_weave"]
    atlas_env = ctx["atlas_env"]

    def ascii_layer_to_pixels(lum_grid, tint_grid, mask_grid):
        b_idx = np.clip((lum_grid * 5.99).astype(np.int32), 0, 5)
        tiles = atlas_env[b_idx, noise_idx]
        col = np.where(mask_grid[..., None], tint_grid * (0.28 + 0.86 * lum_grid[..., None]), 0.0)
        return rasterize_ascii_grid(tiles, col, underfill=0.0)

    stage = np.zeros((TOP_H, WIDTH, 3), dtype=np.float32)
    occ = np.zeros((TOP_H, WIDTH), dtype=bool)
    card_protect = np.zeros((TOP_H, WIDTH), dtype=bool)

    def composite_ascii(lum, tint, mask):
        if not np.any(mask):
            return
        px_img = ascii_layer_to_pixels(lum, tint, mask)
        pm = np.repeat(np.repeat(mask, CELL_H, axis=0), CELL_W, axis=1)
        if TOP_H > GRID_PX_H:
            pm_full = np.zeros((TOP_H, WIDTH), dtype=bool)
            pm_full[:GRID_PX_H] = pm
            pm = pm_full
        stage[pm] = px_img[pm]
        occ[pm] = True
        card_protect[pm] = False

    # 1. Open Top Triangular Flap Behind Card (when cos_th < 0, pointing upward above env_y0)
    if cos_th < 0.0:
        span_y = max(4.0, env_y0 - flap_tip_y)
        fu = np.clip((env_y0 - yy) / span_y, 0.0, 1.0)
        half_w = 0.5 * np.clip(1.0 - fu, 0.0, 1.0)
        # Overlap 14px below env_y0 so zero gap appears between open flap and front body
        in_open_flap = (yy <= env_y0 + 14.0) & (yy >= flap_tip_y) & (np.abs(u - 0.5) <= np.where(yy > env_y0, 0.5, half_w))
        edge_d = half_w - np.abs(u - 0.5)
        fl_lum = np.clip(0.58 + 0.14 * weave - 0.16 * fu, 0.15, 0.90)
        fl_lum = np.where((yy <= env_y0) & (edge_d < 0.024), fl_lum * 0.65, fl_lum)
        fl_tint = np.broadcast_to(np.array([196.0, 189.0, 177.0], dtype=np.float32), (GRID_H, GRID_W, 3)).copy()
        composite_ascii(fl_lum, fl_tint, in_open_flap)

    # 2. Rising Matte Parchment Letter Card + Typewriter Quote (emerges above straight horizontal env_y0!)
    if t >= 2.30:
        rise_ease = float(smootherstep(2.30, 3.16, t))
        card_tex = ctx["card_tex"].copy()
        ch, cw = card_tex.shape[:2]
        card_x0 = (WIDTH - cw) // 2  # 318
        # Smooth S-curve relative to env_y0: peeks ~24px at t=2.5s (tucked cleanly inside flap) -> 367px at t>=3.16s!
        card_y0 = int(round(env_y0 + 8.0 - 249.0 * rise_ease))

        card_u8 = np.clip(card_tex, 0, 255).astype(np.uint8)
        c_pil = Image.fromarray(card_u8)
        cdraw = ImageDraw.Draw(c_pil)
        cfont = ctx["card_font"]

        lines_spec = [
            ("si pudiera darte una cosa,", 2.96, 3.65, 70, (32, 23, 14)),
            ("te permitiria verte a ti misma",       3.82, 4.50, 121, (32, 23, 14)),
            ("tal y como yo te veo.",                  4.62, 5.04, 174, (158, 34, 36)),
        ]
        caret_pos = None
        caret_col = (32, 23, 14)

        if 2.74 <= t < 2.96:
            full_w = cfont.getlength(lines_spec[0][0])
            lx = (cw - full_w) * 0.5
            if math.sin((t - 2.74) * 18.0) > -0.2:
                caret_pos = (lx, lines_spec[0][3])

        for idx_l, (txt, ts, te, ly, col) in enumerate(lines_spec):
            if t < ts:
                continue
            full_w = cfont.getlength(txt)
            lx = (cw - full_w) * 0.5
            if t >= te:
                cdraw.text((lx, ly), txt, font=cfont, fill=col)
                if idx_l < 2 and t < lines_spec[idx_l + 1][1]:
                    caret_pos = (lx + full_w + 2.0, ly)
                    caret_col = col
                elif idx_l == 2 and t < 5.16:
                    if math.sin((t - te) * 18.0) > -0.1:
                        caret_pos = (lx + full_w + 2.0, ly)
                        caret_col = col
            else:
                prog = clamp((t - ts) / (te - ts), 0.0, 1.0)
                n_ch = max(1, int(math.floor(prog * len(txt) + 1e-5)))
                sub = txt[:n_ch]
                cdraw.text((lx, ly), sub, font=cfont, fill=col)
                caret_pos = (lx + cfont.getlength(sub) + 1.5, ly)
                caret_col = col

        if caret_pos is not None:
            cx_c, cy_c = caret_pos
            cdraw.rectangle([cx_c, cy_c + 2, cx_c + 2.2, cy_c + 23], fill=caret_col)

        card_rendered = np.asarray(c_pil, dtype=np.float32)

        # Subtle contact shadow right along the horizontal envelope mouth y = env_y0
        pocket_rel = np.arange(ch, dtype=np.float32) + card_y0 - env_y0
        mouth_shade = 1.0 - 0.14 * np.exp(-((pocket_rel + 3.0) / 11.0) ** 2)
        card_rendered *= mouth_shade[:, None, None]

        # Only visible above the full front rectangular envelope body (y < env_y0 + 4)
        y0_c = max(0, card_y0)
        y1_c = min(TOP_H, int(round(env_y0)) + 4, card_y0 + ch)
        if y1_c > y0_c:
            stage[y0_c:y1_c, card_x0 : card_x0 + cw] = card_rendered[y0_c - card_y0 : y1_c - card_y0]
            occ[y0_c:y1_c, card_x0 : card_x0 + cw] = True
            card_protect[y0_c:y1_c, card_x0 : card_x0 + cw] = True

    # 3. Full Rectangular Front ASCII Envelope Body (in_rect: straight horizontal top mouth at env_y0!)
    # Upper throat triangle (visible when top V-flap opens upward):
    v_left_diag = (0.55 / 0.50) * u
    v_right_diag = (0.55 / 0.50) * (1.0 - u)
    bot_edge_v = np.where(
        u < 0.44,
        1.0 - (0.53 / 0.44) * u,
        np.where(u > 0.56, 1.0 - (0.53 / 0.44) * (1.0 - u), 0.47),
    )
    in_bottom = in_rect & (v >= bot_edge_v)
    in_left = in_rect & (~in_bottom) & (u <= 0.50) & (v >= v_left_diag)
    in_right = in_rect & (~in_bottom) & (u > 0.50) & (v >= v_right_diag)
    in_upper_front = in_rect & (~in_bottom) & (~in_left) & (~in_right)

    dist_l = np.abs(v - v_left_diag)
    dist_r = np.abs(v - v_right_diag)
    dist_top_seams = np.minimum(dist_l, dist_r)
    dist_bot_seam = np.abs(v - bot_edge_v)

    # Subtle outer rectangular border highlight & dark crease seams
    rect_border_d = np.minimum(np.minimum(u, 1.0 - u), np.minimum(v, 1.0 - v))

    # Faint circular wax-seal impression shadow in center of front body
    seal_ring_r = np.sqrt(((u - 0.5) * 1.45) ** 2 + (v - 0.53) ** 2)
    seal_ghost = 1.0 - 0.24 * np.exp(-(((seal_ring_r - 0.14) / 0.035) ** 2))

    # Compose unified front envelope body luminance across all 4 quadrants of in_rect
    env_lum = np.zeros((GRID_H, GRID_W), dtype=np.float32)
    # Upper front panel (revealed when top flap lifts)
    up_l = 0.62 + 0.15 * weave - 0.12 * v
    up_l *= np.clip(0.22 + dist_top_seams / 0.028, 0.22, 1.0)
    up_l = np.where(v < 0.022, up_l * 0.72, up_l)  # crisp top horizontal mouth line
    # Left & right side flaps
    side_l = np.where(u <= 0.5, 0.72 - 0.16 * u, 0.67 - 0.16 * (1.0 - u)) + 0.16 * weave
    side_l *= np.clip(0.18 + dist_top_seams / 0.030, 0.18, 1.0)
    side_l *= np.clip(0.16 + dist_bot_seam / 0.032, 0.16, 1.0)
    # Bottom overlapping trapezoid flap
    bot_l = 0.68 + 0.10 * (v - 0.47) + 0.16 * weave - 0.14 * np.abs(u - 0.5)
    bot_l *= np.clip(0.20 + dist_bot_seam / 0.024, 0.20, 1.0)

    env_lum = np.where(in_upper_front, up_l, env_lum)
    env_lum = np.where(in_left | in_right, side_l, env_lum)
    env_lum = np.where(in_bottom, bot_l, env_lum)
    env_lum *= seal_ghost
    env_lum = np.where(rect_border_d < 0.012, np.maximum(env_lum, 0.74), env_lum)

    # Cast shadow from closed/opening top V-flap when cos_th > 0
    if cos_th > 0.0:
        span_f = max(4.0, flap_tip_y - env_y0)
        v_flap_line = (span_f / env_h) * (1.0 - 2.0 * np.abs(u - 0.5))
        under_shadow = (v > v_flap_line) & (v < v_flap_line + 0.058 * cos_th)
        env_lum = np.where(under_shadow, env_lum * (0.30 + 0.35 * (1.0 - cos_th)), env_lum)

    env_tint = np.broadcast_to(np.array([216.0, 209.0, 196.0], dtype=np.float32), (GRID_H, GRID_W, 3)).copy()
    composite_ascii(np.clip(env_lum, 0.05, 0.98), env_tint, in_rect)

    # 4. Closed / Opening Top V-Flap in Front (when cos_th >= 0)
    if cos_th >= 0.0:
        span_y = max(3.0, flap_tip_y - env_y0)
        fu = (yy - env_y0) / span_y
        half_w = 0.5 * np.clip(1.0 - fu, 0.0, 1.0)
        in_closed_flap = in_rect & (yy >= env_y0) & (yy <= flap_tip_y) & (np.abs(u - 0.5) <= half_w)
        edge_d = half_w - np.abs(u - 0.5)
        cf_lum = 0.78 - 0.14 * fu + 0.16 * weave - 0.08 * np.abs(u - 0.5)
        cf_lum *= np.clip(0.18 + edge_d / 0.026, 0.18, 1.0)
        cf_tint = np.broadcast_to(np.array([222.0, 215.0, 202.0], dtype=np.float32), (GRID_H, GRID_W, 3)).copy()
        composite_ascii(np.clip(cf_lum, 0.06, 0.99), cf_tint, in_closed_flap)

    # 5. Glossy 3D Crimson Wax Heart Seal + Crack, Separation & Wax Sparks (0.0s -> 2.36s)
    if t < 2.36:
        render_wax_heart_seal(stage, occ, t, env_y0, ctx)

    # 6. Disintegration Erosion Handoff (5.55s -> 6.08s)
    if t >= 5.55 and not return_mask:
        erode_map = ctx["erode_delay_map"]
        alive = (t - 5.55) < erode_map
        keep = occ & alive
        canvas[keep] = stage[keep]
        return card_protect & keep
    elif not return_mask:
        canvas[occ] = stage[occ]
        return card_protect

    return stage, occ


def render_wax_heart_seal(stage, occ, t, env_y0, ctx):
    """Flat 2D crimson ASCII heart seal on the center of the envelope (no 3D volume/specular)."""
    fade = 1.0 - float(smoothstep(2.02, 2.36, t))
    if fade <= 0.005:
        return

    pulse = (
        1.0
        + 0.024 * math.exp(-(((t - 0.52) / 0.11) ** 2))
        + 0.030 * math.exp(-(((t - 0.80) / 0.13) ** 2))
    )
    split_u = float(smootherstep(1.38, 2.30, t)) ** 1.55
    crack_glow = float(smoothstep(1.22, 1.40, t)) * (1.0 - float(smoothstep(1.55, 1.90, t)))

    cx0 = 540.0
    cy0 = env_y0 + 180.0

    gx = (np.arange(GRID_W, dtype=np.float32) + 0.5) * CELL_W
    gy = (np.arange(GRID_H, dtype=np.float32) + 0.5) * CELL_H
    xx, yy = np.meshgrid(gx, gy)

    noise_idx = ctx["env_char_noise"]
    weave = ctx["env_weave"]
    atlas_env = ctx["atlas_env"]

    for side in (-1, 1):
        dx_s = side * 148.0 * split_u
        dy_s = 10.0 * (split_u ** 2)
        ang = side * 0.13 * split_u
        ca, sa = math.cos(ang), math.sin(ang)

        px = xx - (cx0 + dx_s)
        py = yy - (cy0 + dy_s)
        rx = (ca * px + sa * py) / (50.0 * pulse)
        ry = (-sa * px + ca * py) / (46.5 * pulse)

        xh = rx * 1.15
        yh = -ry * 1.18 + 0.16
        f_val = (xh * xh + yh * yh - 1.0) ** 3 - (xh * xh) * (yh ** 3)

        seam_x = 0.045 * np.sin(yh * 8.5 + 0.4) + 0.022 * np.sin(yh * 19.0)
        in_half = (rx <= seam_x) if side == -1 else (rx > seam_x)
        if split_u > 0.002:
            gap = 0.014 + 0.018 * min(1.0, split_u * 6.0)
            in_half = (rx <= seam_x - gap) if side == -1 else (rx >= seam_x + gap)

        inside = (f_val < 0.0) & in_half
        if not np.any(inside):
            continue

        # Pure flat 2D heart: crisp 2D dark outline + solid flat 2D crimson fill & ASCII texture
        depth_2d = np.clip(-f_val, 0.0, 1.0)
        is_border = depth_2d < 0.085
        flat_lum = np.where(is_border, 0.25, np.clip(0.76 + 0.10 * weave, 0.55, 0.92))

        b_idx = np.clip((flat_lum * 5.6).astype(np.int32), 2, 5)
        tiles = atlas_env[b_idx, noise_idx]

        col = np.zeros((GRID_H, GRID_W, 3), dtype=np.float32)
        col[..., 0] = np.where(is_border, 68.0, 196.0)
        col[..., 1] = np.where(is_border,  8.0,  26.0)
        col[..., 2] = np.where(is_border, 14.0,  40.0)

        if crack_glow > 0.01:
            near_seam = np.abs(rx - seam_x) < 0.06
            col[near_seam & inside] += np.array([65.0, 16.0, 18.0], dtype=np.float32) * crack_glow

        # Solid flat 2D crimson backdrop + flat 2D ASCII glyphs (zero 3D normal/specular volume)
        px_glyphs = rasterize_ascii_grid(tiles, col, underfill=0.58)
        pm = np.repeat(np.repeat(inside, CELL_H, axis=0), CELL_W, axis=1)
        if TOP_H > GRID_PX_H:
            tmp = np.zeros((TOP_H, WIDTH), dtype=bool)
            tmp[:GRID_PX_H] = pm
            pm = tmp
        stage[pm] = stage[pm] * (1.0 - fade) + px_glyphs[pm] * fade
        occ[pm] = True

    if 1.30 <= t <= 2.15:
        sparks = ctx["heart_sparks"]
        dt = t - 1.30
        sp_a = (1.0 - clamp(dt / 0.85)) ** 1.5
        for i in range(len(sparks["vx"])):
            sx = int(round(cx0 + float(sparks["x0"][i]) + float(sparks["vx"][i]) * dt))
            sy = int(round(cy0 + float(sparks["y0"][i]) + float(sparks["vy"][i]) * dt + 130.0 * dt * dt))
            if 2 <= sx < WIDTH - 2 and 2 <= sy < TOP_H - 2:
                c = np.array([210.0, 38.0, 54.0], dtype=np.float32) * sp_a
                stage[sy - 1 : sy + 2, sx - 1 : sx + 2] = np.maximum(
                    stage[sy - 1 : sy + 2, sx - 1 : sx + 2], c
                )
                occ[sy - 1 : sy + 2, sx - 1 : sx + 2] = True


# ---------------------------------------------------------------------------
# Act III & IV: Sculptural Tiered 3D ASCII Rose, Stem & Trifoliate Leaves
# ---------------------------------------------------------------------------
def build_rose_templates():
    # Unclipped rectangular plane (u in [0, 1], v in [-1, 1]) for each stretched rotated rose petal!
    nu, nv = 72, 58
    u_r = np.linspace(0.0, 1.0, nu, dtype=np.float32)[:, None]
    v_r = np.linspace(-1.0, 1.0, nv, dtype=np.float32)[None, :]
    uu_r, vv_r = np.broadcast_arrays(u_r, v_r)

    # Slender pointed calyx sepal mesh (40 x 12)
    u_sep = np.linspace(0.0, 1.0, 40, dtype=np.float32)[:, None]
    v_sep = np.linspace(-1.0, 1.0, 12, dtype=np.float32)[None, :]
    uu_sep, vv_sep = np.broadcast_arrays(u_sep, v_sep)
    sep_mask = np.abs(vv_sep) <= pos_pow(1.0 - uu_sep, 0.85)

    # Detached falling petal mesh (48 x 40)
    u_p = np.linspace(0.0, 1.0, 48, dtype=np.float32)[:, None]
    v_p = np.linspace(-1.0, 1.0, 40, dtype=np.float32)[None, :]
    uu_p, vv_p = np.broadcast_arrays(u_p, v_p)
    w_fall = 0.30 + 0.70 * pos_pow(np.sin(np.pi * np.clip(0.08 + 0.84 * uu_p, 0.0, 1.0)), 0.55)
    in_petal = np.abs(vv_p) <= w_fall

    # Serrated leaflet grid (64 x 46)
    u_l = np.linspace(0.0, 1.0, 64, dtype=np.float32)[:, None]
    v_l = np.linspace(-1.0, 1.0, 46, dtype=np.float32)[None, :]
    uu_l, vv_l = np.broadcast_arrays(u_l, v_l)
    serr = 1.0 + 0.08 * np.sin(24.0 * np.pi * uu_l) * (uu_l > 0.10) * (uu_l < 0.95)
    leaf_w = pos_pow(np.sin(np.pi * pos_pow(uu_l, 0.74)), 0.85) * serr
    in_leaf = np.abs(vv_l) <= np.maximum(0.015, leaf_w)

    # Stem cylinder grid (240 x 28)
    s_st = np.linspace(0.0, 1.0, 240, dtype=np.float32)[:, None]
    ph_st = np.linspace(-math.pi, math.pi, 28, dtype=np.float32)[None, :]
    ss_st, pp_st = np.broadcast_arrays(s_st, ph_st)

    # 6 fine 4x3 micro-ASCII stipple patterns (dot -> colon -> plus -> cross -> hash)
    micro_pats = np.array([
        [[0, 0, 0], [0, 0, 0], [0, 0, 0], [0, 0, 0]],
        [[0, 0, 0], [0, 1, 0], [0, 0, 0], [0, 0, 0]],
        [[0, 0, 0], [0, 1, 0], [0, 1, 0], [0, 0, 0]],
        [[0, 1, 0], [1, 1, 1], [0, 1, 0], [0, 0, 0]],
        [[1, 0, 1], [0, 1, 0], [1, 0, 1], [0, 1, 0]],
        [[1, 1, 0], [1, 1, 1], [0, 1, 1], [1, 0, 1]],
    ], dtype=np.float32)

    return {
        "rect_u": uu_r,
        "rect_v": vv_r,
        "sep_u": uu_sep[sep_mask],
        "sep_v": vv_sep[sep_mask],
        "petal_u": uu_p,
        "petal_v": vv_p,
        "petal_mask": in_petal,
        "leaf_u": uu_l,
        "leaf_v": vv_l,
        "leaf_mask": in_leaf,
        "stem_s": ss_st,
        "stem_phi": pp_st,
        "micro_pats": micro_pats,
    }


def stem_spine(s, settle=1.0):
    """Organic S-curve spine of stem meeting the base of the Nylander rose cleanly."""
    top_y = 508.0 + 22.0 * settle
    y = 1148.0 - (1148.0 - top_y) * s
    x = 538.0 - (3.0 + 4.0 * settle) * s - (15.0 + 4.0 * settle) * np.sin(np.pi * pos_pow(s, 0.92))
    z = 6.0 * np.sin(np.pi * s)
    return x, y, z


def compute_rose_3d_points(t, ctx, for_particle_targets=False):
    tmpl = ctx["rose_tmpl"]
    pts_x, pts_y, pts_z = [], [], []
    cols_r, cols_g, cols_b = [], [], []
    lums = []

    if for_particle_targets:
        b = 0.0
        settle = 0.0
        rot_y = 1.95
    else:
        u_t = np.clip((t - 8.02) / (12.15 - 8.02), 0.0, 1.0)
        b = float((u_t * u_t * (3.0 - 2.0 * u_t)) ** 1.35)
        settle = float(smootherstep(8.20, 12.00, t))
        rot_y = 1.95 + 0.11 * max(0.0, t - 7.8)

    # 1. Curved Thorny Green Stem + Calyx Receptacle (grows 6.00s -> 7.25s)
    stem_grow = 1.0 if for_particle_targets else float(smootherstep(6.00, 7.25, t))
    if stem_grow > 0.01:
        ss = tmpl["stem_s"]
        pp = tmpl["stem_phi"]
        valid = ss <= stem_grow
        if np.any(valid):
            s_v = ss[valid]
            p_v = pp[valid]
            sx_c, sy_c, sz_c = stem_spine(s_v, settle=settle)
            fl_u = np.clip((s_v - 0.93) / 0.07, 0.0, 1.0)
            flare = 1.0 + 1.55 * pos_pow(fl_u, 1.6)
            rad = (10.2 - 2.0 * s_v) * flare
            for ts_pos, t_side in [(0.22, 1.0), (0.41, -1.0), (0.63, 1.0), (0.81, -1.0)]:
                th_ang = 0.0 if t_side > 0 else math.pi
                d_th = ((s_v - ts_pos) / 0.016) ** 2 + ((np.sin((p_v - th_ang) * 0.5) * 2.0) / 0.42) ** 2
                rad = rad + 5.2 * np.exp(-d_th)

            nx = np.cos(p_v)
            nz = np.sin(p_v)
            ny = np.full_like(nx, -0.10)
            px = sx_c + rad * nx
            py = sy_c
            pz = sz_c + rad * nz

            ndotl = np.clip(nx * (-0.52) + ny * (-0.42) + nz * 0.74, 0.0, 1.0)
            rim = pos_pow(np.clip(1.0 - np.abs(nz), 0.0, 1.0), 2.2) * (nx < 0.1)
            sh = np.clip(0.18 + 0.72 * ndotl + 0.25 * rim, 0.10, 1.0)

            pts_x.append(px)
            pts_y.append(py)
            pts_z.append(pz)
            cols_r.append(16.0 + 72.0 * sh)
            cols_g.append(38.0 + 116.0 * sh)
            cols_b.append(22.0 + 70.0 * sh)
            lums.append(sh)

    # 2. Two 3-Leaflet Compound Serrated Rose Leaves (unfurl 6.72s -> 7.72s)
    leaf_y_off = -12.0 * (1.0 - settle)
    leaf_specs = [
        (6.72, 7.46, 512.0, 808.0 + leaf_y_off, 428.0, 805.0 + leaf_y_off, [
            (428.0, 805.0 + leaf_y_off, 124.0, 36.0, math.radians(194.0),  0.15),
            (454.0, 790.0 + leaf_y_off,  88.0, 26.0, math.radians(126.0),  0.22),
            (468.0, 804.0 + leaf_y_off,  64.0, 19.5, math.radians(234.0), -0.12),
        ]),
        (6.92, 7.70, 524.0, 890.0 + leaf_y_off * 0.7, 618.0, 914.0 + leaf_y_off * 0.7, [
            (618.0, 914.0 + leaf_y_off * 0.7, 116.0, 34.5, math.radians(-26.0),  0.15),
            (588.0, 896.0 + leaf_y_off * 0.7,  80.0, 23.5, math.radians( 38.0),  0.20),
            (580.0, 906.0 + leaf_y_off * 0.7,  70.0, 20.5, math.radians(-72.0), -0.14),
        ]),
    ]

    uu_l = tmpl["leaf_u"][tmpl["leaf_mask"]]
    vv_l = tmpl["leaf_v"][tmpl["leaf_mask"]]

    for ts_l, te_l, ax0, ay0, ax1, ay1, leaflets in leaf_specs:
        unf = 1.0 if for_particle_targets else float(smootherstep(ts_l, te_l, t))
        if unf <= 0.02:
            continue
        pet_t = np.linspace(0.0, unf, 54, dtype=np.float32)[:, None]
        pet_w = np.linspace(-2.4, 2.4, 6, dtype=np.float32)[None, :]
        pt_b, pw_b = np.broadcast_arrays(pet_t, pet_w)
        px_p = ax0 + (ax1 - ax0) * pt_b
        py_p = ay0 + (ay1 - ay0) * pt_b - 7.0 * np.sin(np.pi * pt_b) + pw_b
        pz_p = np.full_like(px_p, 8.0)
        pts_x.append(px_p.ravel())
        pts_y.append(py_p.ravel())
        pts_z.append(pz_p.ravel())
        cols_r.append(np.full(px_p.size, 52.0, dtype=np.float32))
        cols_g.append(np.full(px_p.size, 102.0, dtype=np.float32))
        cols_b.append(np.full(px_p.size, 58.0, dtype=np.float32))
        lums.append(np.full(px_p.size, 0.52, dtype=np.float32))

        for bx, by, length, half_w, ang_deg, z_tilt in leaflets:
            sc = unf
            bx_s = ax0 + (bx - ax0) * sc
            by_s = ay0 + (by - ay0) * sc
            L = length * sc
            W = half_w * sc
            ca, sa = math.cos(ang_deg), math.sin(ang_deg)

            serr = 1.0 + 0.08 * np.sin(24.0 * np.pi * uu_l)
            blade_y = vv_l * W * pos_pow(np.sin(np.pi * pos_pow(uu_l, 0.74)), 0.85) * serr
            blade_x = uu_l * L
            arch = -12.0 * sc * ((uu_l - 0.35) ** 2 - 0.12)
            vfold = 6.5 * sc * np.abs(vv_l)
            vein = np.cos(20.0 * (uu_l - 0.34 * np.abs(vv_l)))
            vein_bump = 1.6 * (vein ** 2) * (np.abs(vv_l) > 0.06)

            wx = bx_s + ca * blade_x - sa * blade_y
            wy = by_s - sa * blade_x - ca * blade_y - arch * 0.45
            wz = 12.0 + z_tilt * blade_x + vfold + vein_bump

            nx_l = -0.25 * sa + 0.38 * np.sign(vv_l) * (-sa)
            ny_l = -0.55 - 0.25 * (uu_l - 0.4)
            nz_l = 0.76 - 0.22 * np.abs(vv_l)
            ndotl = np.clip(nx_l * (-0.45) + ny_l * (-0.52) + nz_l * 0.72, 0.0, 1.0)
            midrib = np.exp(-((vv_l / 0.08) ** 2)) * (uu_l < 0.92)
            vein_hl = 0.15 * (vein > 0.80) * (np.abs(vv_l) < 0.86) + 0.22 * midrib
            sh = np.clip(0.14 + 0.70 * ndotl + vein_hl, 0.08, 1.0)

            pts_x.append(wx)
            pts_y.append(wy)
            pts_z.append(wz)
            cols_r.append(16.0 + 74.0 * sh)
            cols_g.append(36.0 + 116.0 * sh)
            cols_b.append(20.0 + 68.0 * sh)
            lums.append(sh)

    # 3. Golden-Angle Stretched Rotated Rectangular Planes Rose + 5 Green Calyx Sepals
    #    Each petal is an UNCLIPPED curved rectangular plane (u in [0, 1], v in [-1, 1]) whose center
    #    arches high while its two rectangular corners sweep outward & downward (exact match to ORIG!)
    rose_appear = 1.0 if for_particle_targets else float(smootherstep(7.30, 7.95, t))
    if rose_appear > 0.01:
        head_cx, head_cy, head_cz = stem_spine(1.0, settle=settle)
        head_cx = float(head_cx) + 8.0
        head_cy = float(head_cy) + 20.0 * b

        uu = tmpl["rect_u"]
        vv = tmpl["rect_v"]
        nu = uu.shape[0]
        u_1d = np.linspace(0.0, 1.0, nu, dtype=np.float32)
        du = 1.0 / float(nu - 1)

        n_petals = 24
        golden = 2.39996323
        rot_planes = 0.82 + 0.11 * max(0.0, t - 7.8)
        pitch = math.radians(13.5 + 8.5 * b)
        cp, sp = math.cos(pitch), math.sin(pitch)
        sc_a = 0.78 + 0.22 * rose_appear

        step_pt = 4 if for_particle_targets else 1

        for k in range(n_petals):
            p = k / float(n_petals - 1)  # 0 = tight inner spiral core, 1 = wide outer stretched plane
            az = k * golden + rot_planes

            delay = 0.28 * (1.0 - p)
            op_raw = clamp((b - delay) / (1.0 - 0.18 * (1.0 - p)), 0.0, 1.0)
            op = (op_raw * op_raw * (3.0 - 2.0 * op_raw)) * (0.10 + 0.90 * (p ** 0.76))

            # Longitudinal curve from base u=0 to outer rim u=1:
            # Closed bud (op=0): wide round belly curving inward at top into a plump globular rosebud!
            L = (146.0 + 18.0 * p) * (1.0 - op) + (125.0 + 132.0 * (p ** 0.78)) * op
            early_dome = float(1.0 - smoothstep(0.0, 0.22, b))
            th_bud = (1.20 + 0.12 * p) - (1.48 + 0.56 * early_dome) * pos_pow(u_1d, 0.85)
            th_open = 0.26 + 1.12 * pos_pow(u_1d, 0.66) + 0.56 * pos_pow(np.clip((u_1d - 0.60) / 0.40, 0.0, 1.0), 1.65)
            th_1d = (1.0 - op) * th_bud + op * th_open

            dr = np.sin(th_1d) * L * du
            dy = np.cos(th_1d) * L * du
            r_1d = (12.0 + 28.0 * p * (0.45 + 0.55 * op)) + np.cumsum(dr) - dr[0]
            # Cascade vertical tier height so upper inner tiers crown proudly above outer stretched tiers!
            y_base = -4.0 + (24.0 * (1.0 - p) - 24.0 * p) * op
            y_1d = y_base + np.cumsum(dy) - dy[0]

            r_c = r_1d[:, None]
            y_c = y_1d[:, None]

            # Transverse stretched plane wrap (~74 deg per plane so overlapping planes criss-cross diagonally!)
            ang_span = (0.76 - 0.16 * op) * (0.38 + 0.62 * pos_pow(uu, 0.45)) * (0.68 + 0.40 * p)
            twist = (0.18 + 0.14 * op) * uu
            phi = az + vv * ang_span + twist

            # Saddle-arch of each stretched rectangular plane:
            # Middle (v=0) arches high while both rectangular corners (u->1, v=+-1) sweep outward & droop down!
            corner_droop = op * (52.0 * (0.22 + 0.78 * p)) * (vv * vv) * pos_pow(uu, 1.28)
            bud_dome = (1.0 - op) * 16.0 * (1.0 - 0.85 * vv * vv) * pos_pow(uu, 1.15)
            arch_lift = op * (26.0 * (0.25 + 0.75 * p)) * (1.0 - vv * vv) * np.sin(np.pi * pos_pow(uu, 0.85))

            r_3d = np.maximum(2.0, r_c + op * 18.0 * p * (vv * vv) * uu) * sc_a
            y_3d = (y_c + arch_lift + bud_dome - corner_droop) * sc_a

            lx = r_3d * np.cos(phi)
            lz = r_3d * np.sin(phi)
            ly = y_3d

            cy_cam = ly * cp - lz * sp
            cz_cam = ly * sp + lz * cp

            dx_u, dy_u, dz_u = np.gradient(lx, axis=0), np.gradient(cy_cam, axis=0), np.gradient(cz_cam, axis=0)
            dx_v, dy_v, dz_v = np.gradient(lx, axis=1), np.gradient(cy_cam, axis=1), np.gradient(cz_cam, axis=1)
            nx_n = dy_u * dz_v - dz_u * dy_v
            ny_n = dz_u * dx_v - dx_u * dz_v
            nz_n = dx_u * dy_v - dy_u * dx_v
            inv_l = 1.0 / np.sqrt(nx_n * nx_n + ny_n * ny_n + nz_n * nz_n + 1e-6)
            nx_n, ny_n, nz_n = nx_n * inv_l, ny_n * inv_l, nz_n * inv_l
            under = np.where(nz_n < 0.0, 0.34, 1.0)
            flip = np.where(nz_n < 0.0, -1.0, 1.0)
            nx_n, ny_n, nz_n = nx_n * flip, ny_n * flip, nz_n * flip

            ndotl = np.clip(nx_n * (-0.30) + ny_n * 0.58 + nz_n * 0.76, 0.0, 1.0) * under
            rim_u = pos_pow(np.clip((uu - 0.80) / 0.20, 0.0, 1.0), 1.35)
            rim_v = pos_pow(np.clip((np.abs(vv) - 0.82) / 0.18, 0.0, 1.0), 1.35) * (uu > 0.24)
            rim = np.clip(rim_u + 0.78 * rim_v, 0.0, 1.30)

            ao = (0.12 + 0.88 * pos_pow(uu, 0.90)) * (0.28 + 0.72 * pos_pow(p, 0.48))
            if b < 0.70:
                bud_light = np.clip(0.36 + 0.74 * (uu * 0.7 - (lx / 120.0) * 0.25 + (lz / 120.0) * 0.25), 0.18, 1.18)
                ao = ao * ((1.0 - b / 0.70) * bud_light + (b / 0.70))

            sh = np.clip(
                ((0.16 + 0.88 * ndotl) * ao + 0.62 * rim * (0.30 + 0.70 * p) * (0.35 + 0.65 * b)) * rose_appear,
                0.03,
                1.0,
            )

            wx_k = (head_cx + lx).ravel()[::step_pt]
            wy_k = (head_cy - cy_cam).ravel()[::step_pt]
            wz_k = (head_cz + cz_cam).ravel()[::step_pt]
            sh_k = sh.ravel()[::step_pt]

            pts_x.append(wx_k)
            pts_y.append(wy_k)
            pts_z.append(wz_k)
            cols_r.append(22.0 + 218.0 * pos_pow(sh_k, 0.82))
            cols_g.append(2.0 + 48.0 * pos_pow(sh_k, 1.55))
            cols_b.append(6.0 + 84.0 * pos_pow(sh_k, 1.28))
            lums.append(sh_k)

        # 5 slender green calyx sepals peeking beneath the stretched lower petals
        if not for_particle_targets and b > 0.22:
            uu_sm = tmpl["sep_u"]
            vv_sm = tmpl["sep_v"]
            sep_w = float(smoothstep(0.22, 0.85, b))
            for si in range(5):
                s_az = rot_planes + si * (2.0 * math.pi / 5.0) + 0.45
                sr = 14.0 + (102.0 * sep_w) * uu_sm
                sy_l = -10.0 - (40.0 * sep_w) * pos_pow(uu_sm, 1.15)
                sw = vv_sm * 8.5 * pos_pow(1.0 - uu_sm, 0.80)
                ca_s, sa_s = math.cos(s_az), math.sin(s_az)
                lx_s = sr * ca_s - sw * sa_s
                lz_s = sr * sa_s + sw * ca_s
                cy_s = sy_l * cp - lz_s * sp
                cz_s = sy_l * sp + lz_s * cp
                sh_s = np.clip(0.24 + 0.50 * (1.0 - uu_sm), 0.14, 0.82)
                pts_x.append(head_cx + lx_s)
                pts_y.append(head_cy - cy_s)
                pts_z.append(head_cz + cz_s)
                cols_r.append(14.0 + 56.0 * sh_s)
                cols_g.append(36.0 + 96.0 * sh_s)
                cols_b.append(18.0 + 54.0 * sh_s)
                lums.append(sh_s)

    # 4. Foreground Detached Falling Micro-ASCII Rose Petals (12.35s -> 15.00s)
    if not for_particle_targets and t >= 12.35:
        shed_specs = [
            (12.40,  105.0, 565.0, 68.0,  20.0, 2.2, 0.5),
            (13.05, -145.0, 575.0, 88.0, -34.0, 2.4, 1.9),
            (13.55,  112.0, 562.0, 74.0,  26.0, 2.1, 3.2),
        ]
        uu_s = tmpl["petal_u"][tmpl["petal_mask"]]
        vv_s = tmpl["petal_v"][tmpl["petal_mask"]]
        for t0_s, dx0, y0_s, vy_s, vx_s, sw_f, ph_s in shed_specs:
            if t < t0_s:
                continue
            dt = t - t0_s
            appear_s = float(smoothstep(0.0, 0.25, dt)) * (1.0 - float(smoothstep(2.40, 2.85, dt)))
            if appear_s <= 0.02:
                continue
            cx_s = 540.0 + dx0 + vx_s * dt + 22.0 * math.sin(dt * sw_f + ph_s)
            cy_s = y0_s + vy_s * dt
            if cy_s > TOP_H - 22:
                continue

            lx = (uu_s - 0.5) * 46.0
            ly = vv_s * 17.0 * pos_pow(np.sin(np.pi * np.clip(0.10 + 0.80 * uu_s, 0.0, 1.0)), 0.55)
            lz = 7.0 * (1.0 - vv_s * vv_s)

            roll = 0.35 * math.sin(dt * 2.6 + ph_s) + (0.25 if dx0 > 0 else -0.25)
            pitch_p = 0.42 + 0.28 * math.cos(dt * 2.2 + ph_s)
            cr_p, sr_p = math.cos(roll), math.sin(roll)
            cp_p, sp_p = math.cos(pitch_p), math.sin(pitch_p)

            rx1 = cr_p * lx - sr_p * ly
            ry1 = sr_p * lx + cr_p * ly
            ry2 = cp_p * ry1 - sp_p * lz
            rz2 = sp_p * ry1 + cp_p * lz

            sh_p = np.clip(0.24 + 0.58 * uu_s + 0.22 * (1.0 - np.abs(vv_s)), 0.16, 0.95) * appear_s
            pts_x.append(cx_s + rx1)
            pts_y.append(cy_s + ry2)
            pts_z.append(180.0 + rz2)
            cols_r.append(32.0 + 188.0 * pos_pow(sh_p, 0.88))
            cols_g.append(3.0 + 42.0 * pos_pow(sh_p, 1.45))
            cols_b.append(8.0 + 72.0 * pos_pow(sh_p, 1.25))
            lums.append(sh_p)

    if not pts_x:
        return None
    return (
        np.concatenate(pts_x),
        np.concatenate(pts_y),
        np.concatenate(pts_z),
        np.concatenate(cols_r),
        np.concatenate(cols_g),
        np.concatenate(cols_b),
        np.concatenate(lums),
    )


def render_rose_3d_ascii(canvas, t, ctx):
    """Fine 3x4 micro-ASCII Z-buffered renderer matching the exact ribbon texture of ORIG."""
    if t < 6.00:
        return
    res = compute_rose_3d_points(t, ctx, for_particle_targets=False)
    if res is None:
        return
    px, py, pz, cr, cg, cb, lum = res

    mcw, mch = 3, 4
    mgw = WIDTH // mcw   # 360
    mgh = TOP_H // mch   # 297
    mpx_h = mgh * mch    # 1188

    ix = (px / float(mcw)).astype(np.int32)
    iy = (py / float(mch)).astype(np.int32)
    valid = (ix >= 0) & (ix < mgw) & (iy >= 0) & (iy < mgh)
    if not np.any(valid):
        return

    ix = ix[valid]
    iy = iy[valid]
    pz = pz[valid]
    cr = cr[valid]
    cg = cg[valid]
    cb = cb[valid]
    lum = lum[valid]

    flat = iy * mgw + ix
    zbuf = np.full(mgh * mgw, -1e9, dtype=np.float32)
    np.maximum.at(zbuf, flat, pz)
    win = pz >= (zbuf[flat] - 1.2)
    fw = flat[win]

    r_g = np.zeros(mgh * mgw, dtype=np.float32)
    g_g = np.zeros(mgh * mgw, dtype=np.float32)
    b_g = np.zeros(mgh * mgw, dtype=np.float32)
    l_g = np.zeros(mgh * mgw, dtype=np.float32)
    occ = np.zeros(mgh * mgw, dtype=bool)

    r_g[fw] = cr[win]
    g_g[fw] = cg[win]
    b_g[fw] = cb[win]
    l_g[fw] = lum[win]
    occ[fw] = True

    col_2d = np.stack([r_g, g_g, b_g], axis=-1).reshape(mgh, mgw, 3)
    l_2d = l_g.reshape(mgh, mgw)
    occ_2d = occ.reshape(mgh, mgw)

    pats = ctx["rose_tmpl"]["micro_pats"]
    p_idx = np.where(occ_2d, np.clip((l_2d * 5.2 + 0.8).astype(np.int32), 1, 5), 0)
    tiles = np.clip(0.20 * occ_2d[:, :, None, None] + 0.84 * pats[p_idx], 0.0, 1.0)
    rose_px = (tiles[..., None] * col_2d[:, :, None, None, :]).transpose(0, 2, 1, 3, 4).reshape(mpx_h, WIDTH, 3)

    pm = np.repeat(np.repeat(occ_2d, mch, axis=0), mcw, axis=1)
    canvas[:mpx_h][pm] = rose_px[pm]


# ---------------------------------------------------------------------------
# Act III: Crisp High-Contrast 3D Cylindrical Vortex Particles (5.55s -> 8.10s)
# ---------------------------------------------------------------------------
def build_vortex_particles(rng, ctx):
    yy, xx = np.mgrid[0:TOP_H, 0:WIDTH].astype(np.float32)
    coarse = rng.uniform(0.0, 1.0, (TOP_H // 10 + 2, WIDTH // 10 + 2)).astype(np.float32)
    c_pil = Image.fromarray(np.clip(coarse * 255.0, 0, 255).astype(np.uint8))
    c_up = np.asarray(c_pil.resize((WIDTH, TOP_H), Image.BILINEAR), dtype=np.float32) / 255.0
    fine = rng.uniform(0.0, 1.0, (TOP_H, WIDTH)).astype(np.float32)
    dist_c = np.sqrt(((xx - 540.0) / 310.0) ** 2 + ((yy - 540.0) / 340.0) ** 2)
    erode_delay = np.clip(0.16 * dist_c + 0.22 * c_up + 0.10 * fine, 0.0, 0.48).astype(np.float32)
    ctx["erode_delay_map"] = erode_delay

    snap_img, snap_occ = render_envelope_and_letter(None, 5.54, ctx, return_mask=True)
    oy, ox = np.where(snap_occ & (snap_img.max(axis=2) > 18.0))

    n_part = 18000
    sel = rng.choice(len(ox), size=min(n_part, len(ox)), replace=False)
    sx = ox[sel].astype(np.float32)
    sy = oy[sel].astype(np.float32)
    scol = snap_img[oy[sel], ox[sel]].astype(np.float32)
    delay = erode_delay[oy[sel], ox[sel]]

    order_s = np.argsort(sy + rng.normal(0.0, 65.0, len(sy)))
    sx, sy, scol, delay = sx[order_s], sy[order_s], scol[order_s], delay[order_s]

    # Target points distributed along the ENTIRE vertical column (rosebud + leaves + stem)
    # so at t=7.3s the glowing ruby-pink & white column wraps all the way down the stem!
    t_pts = compute_rose_3d_points(7.85, ctx, for_particle_targets=True)
    tx_all, ty_all, tz_all, tr_all, tg_all, tb_all, _ = t_pts
    is_bud = ty_all < 530.0
    is_upper_stem = (ty_all >= 530.0) & (ty_all < 880.0)
    weights = np.where(is_bud, 1.45, np.where(is_upper_stem, 1.35, 0.75))
    weights /= weights.sum()
    tsel = rng.choice(len(tx_all), size=len(sx), replace=True, p=weights)
    order_t = np.argsort(ty_all[tsel] + rng.normal(0.0, 55.0, len(sx)))
    tsel = tsel[order_t]

    tx = tx_all[tsel].astype(np.float32)
    ty = ty_all[tsel].astype(np.float32)
    tz = tz_all[tsel].astype(np.float32)
    tcol = np.stack([tr_all[tsel], tg_all[tsel], tb_all[tsel]], axis=-1).astype(np.float32)

    # Assign each particle to one of 4 symmetric helical ribbons (0 & pi = vivid rose-pink,
    # pi/2 & 3pi/2 = warm blush-ivory): at t=6.5s they project into Left Pink | Center Ivory | Right Pink,
    # and by t=7.3s they rotate 90 deg into a glowing ruby core + white-pink sheath around the stem!
    n_p = len(sx)
    strand_id = rng.integers(0, 4, size=n_p, dtype=np.int32)
    strand_centers = np.array([0.0, 0.5 * math.pi, math.pi, 1.5 * math.pi], dtype=np.float32)
    ribbon_phi = strand_centers[strand_id] + rng.normal(0.0, 0.13, n_p).astype(np.float32)
    ribbon_r = rng.normal(216.0, 20.0, n_p).astype(np.float32)

    is_halo = rng.uniform(0.0, 1.0, n_p) < 0.22
    is_bright_core = rng.uniform(0.0, 1.0, n_p) < 0.42
    return {
        "sx": sx,
        "sy": sy,
        "scol": scol,
        "delay": delay,
        "tx": tx,
        "ty": ty,
        "tz": tz,
        "tcol": tcol,
        "strand_id": strand_id,
        "rib_phi": ribbon_phi,
        "rib_r": np.clip(ribbon_r, 145.0, 265.0),
        "omega": rng.normal(1.32 * math.pi, 0.10, n_p).astype(np.float32),
        "dur": rng.uniform(1.98, 2.26, n_p).astype(np.float32),
        "jit_y": rng.normal(0.0, 28.0, n_p).astype(np.float32),
        "col_y": rng.uniform(295.0, 885.0, n_p).astype(np.float32),
        "is_halo": is_halo,
        "is_bright": is_bright_core,
        "halo_rx": rng.normal(0.0, 155.0, n_p).astype(np.float32),
        "halo_ry": rng.normal(-20.0, 165.0, n_p).astype(np.float32),
    }


def render_vortex_particles(canvas, t, ctx):
    if t < 5.55 or t > 8.30:
        return

    p = ctx["particles"]
    dt = t - (5.55 + p["delay"])
    active = (dt >= 0.0) & (dt <= p["dur"] + 0.22)
    if not np.any(active):
        return

    u = np.clip(dt[active] / p["dur"][active], 0.0, 1.0)
    sx = p["sx"][active]
    sy = p["sy"][active]
    ty = p["ty"][active]
    tx = p["tx"][active]
    col_y = p["col_y"][active]
    scol = p["scol"][active]
    tcol = p["tcol"][active]
    strand_id = p["strand_id"][active]
    rib_phi = p["rib_phi"][active]
    rib_r = p["rib_r"][active]
    omega = p["omega"][active]
    halo = p["is_halo"][active]
    bright = p["is_bright"][active]

    enter_w = smootherstep(0.0, 0.20, u)
    lock_w = smootherstep(0.76, 1.0, u)
    late_tight = smootherstep(0.48, 0.85, u)
    funnel = pos_pow(1.0 - 0.89 * pos_pow(u, 1.24), 1.22) * (1.0 - 0.36 * late_tight)
    phi = rib_phi + 0.54 * math.pi + omega * u + 0.12 * (col_y - 580.0) / 300.0
    vortex_x = 540.0 + (rib_r * funnel) * np.cos(phi)

    px = (1.0 - enter_w) * sx + enter_w * ((1.0 - lock_w) * vortex_x + lock_w * tx)

    mid_y = 0.28 * sy + 0.72 * col_y + p["jit_y"][active] * np.sin(np.pi * u)
    py = (1.0 - enter_w) * sy + enter_w * ((1.0 - lock_w) * mid_y + lock_w * ty)

    if np.any(halo):
        spread = pos_pow(u, 0.70)
        px = np.where(halo, 540.0 + (vortex_x - 540.0) * 1.14 + p["halo_rx"][active] * spread, px)
        py = np.where(halo, mid_y + p["halo_ry"][active] * spread, py)

    pink_w = pos_pow(np.sin(np.pi * np.clip((u - 0.03) / 0.94, 0.0, 1.0)), 0.65)
    is_ivory_strand = (strand_id == 1) | (strand_id == 3)
    c_pink = np.array([255.0, 40.0, 94.0], dtype=np.float32)
    c_ivory = np.array([255.0, 224.0, 218.0], dtype=np.float32)
    late_ruby = smootherstep(0.42, 0.76, u)[:, None]
    c_pink_dyn = (1.0 - 0.48 * late_ruby) * c_pink + (0.48 * late_ruby) * np.array([255.0, 16.0, 62.0], dtype=np.float32)
    c_ivory_dyn = (1.0 - 0.68 * late_ruby) * c_ivory + (0.68 * late_ruby) * np.array([255.0, 68.0, 118.0], dtype=np.float32)
    swirl_col = np.where(is_ivory_strand[:, None], c_ivory_dyn, c_pink_dyn)

    base_col = (1.0 - lock_w[:, None]) * scol + lock_w[:, None] * (tcol * 1.5 + 24.0)
    col = (1.0 - 0.90 * pink_w[:, None]) * base_col + (0.90 * pink_w[:, None]) * swirl_col

    fade_end = np.where(
        halo,
        1.0 - smootherstep(0.52, 0.98, u),
        1.0 - smootherstep(0.80, 1.0, u),
    )
    fade_tail = 1.0 - np.clip((dt[active] - p["dur"][active]) / 0.20, 0.0, 1.0)
    strand_bal = np.where(is_ivory_strand, 0.66, 1.18) * (1.0 + 0.35 * late_tight)
    gain = np.where(bright, 1.90, 1.28) * np.where(halo, 0.92, 1.0) * strand_bal
    contrib = col * (fade_end * fade_tail * gain)[:, None]

    ix = np.round(px).astype(np.int32)
    iy = np.round(py).astype(np.int32)
    in_b = (ix >= 1) & (ix < WIDTH - 2) & (iy >= 1) & (iy < TOP_H - 2)
    ix, iy, contrib, bright_b = ix[in_b], iy[in_b], contrib[in_b], bright[in_b]

    acc = np.zeros_like(canvas)
    np.add.at(acc, (iy, ix), contrib * 1.45)
    np.add.at(acc, (iy, ix + 1), contrib * 0.80)
    np.add.at(acc, (iy + 1, ix), contrib * 0.80)
    if np.any(bright_b):
        b_ix, b_iy, b_c = ix[bright_b], iy[bright_b], contrib[bright_b] * 0.60
        np.add.at(acc, (b_iy + 1, b_ix + 1), b_c)

    # Hue-preserving max-channel tone-map (+ subtle hot-core highlight spill) so crimson never washes to gray-white!
    tot = canvas + acc
    m_ch = np.maximum(tot.max(axis=2, keepdims=True), 1e-4)
    mapped_m = 255.0 * (1.0 - np.exp(-m_ch / 215.0))
    hot_spill = np.maximum(0.0, m_ch - 340.0) * 0.14
    canvas[:] = np.clip(tot * (mapped_m / m_ch) + hot_spill, 0.0, 255.0)


# ---------------------------------------------------------------------------
# Bottom 38% Self-Referential Syntax-Highlighted Code Panel
# ---------------------------------------------------------------------------
_TOKEN_RE = re.compile(
    r'(#[^\n]*)|("""[\s\S]*?"""|\'\'\'[\s\S]*?\'\'\'|f?"(?:\\.|[^"\\])*"|f?\'(?:\\.|[^\'\\])*\')|(\b[A-Za-z_][A-Za-z0-9_]*\b)'
)
_PY_KEYWORDS = set(keyword.kwlist)


def build_code_panel_assets():
    header_font = load_font(["CascadiaMono.ttf", "consola.ttf", "cour.ttf"], 28)
    code_font = load_font(["consola.ttf", "CascadiaMono.ttf", "cour.ttf"], 15)

    hdr_pil = Image.new("RGB", (WIDTH, HEADER_H), (0, 0, 0))
    hdr_draw = ImageDraw.Draw(hdr_pil)
    hdr_draw.text((62, 20), "lujan.dev", font=header_font, fill=(234, 232, 230))
    hdr_draw.line([(62, HEADER_H - 12), (WIDTH - 62, HEADER_H - 12)], fill=(24, 23, 23), width=1)
    header_np = np.asarray(hdr_pil, dtype=np.uint8)

    src_text = Path(__file__).resolve().read_text(encoding="utf-8")
    raw_lines = src_text.splitlines()
    while raw_lines and not raw_lines[-1].strip():
        raw_lines.pop()

    total_lines = len(raw_lines)
    keep_n = min(total_lines, 185)
    vis_lines = raw_lines[-keep_n:]
    line_num_offset = 2236 - keep_n

    line_h = 21
    pad_top = 24
    pad_bot = CODE_VIEW_H
    sheet_h = pad_top + len(vis_lines) * line_h + pad_bot
    sheet_pil = Image.new("RGB", (WIDTH, sheet_h), (0, 0, 0))
    sdraw = ImageDraw.Draw(sheet_pil)

    margin_x = 62
    code_x = 154

    col_ln = (74, 69, 66)
    col_comment = (108, 102, 98)
    col_kw = (184, 122, 110)
    col_str = (188, 152, 122)
    col_default = (202, 198, 194)

    for idx, line in enumerate(vis_lines):
        ly = pad_top + idx * line_h
        lno = line_num_offset + idx + 1
        sdraw.text((margin_x, ly), f"{lno:4d}", font=code_font, fill=col_ln)

        disp = line[:94]
        pos = 0
        cx = float(code_x)
        for m in _TOKEN_RE.finditer(disp):
            if m.start() > pos:
                seg = disp[pos : m.start()]
                sdraw.text((cx, ly), seg, font=code_font, fill=col_default)
                cx += code_font.getlength(seg)
            tok = m.group(0)
            if m.group(1) is not None:
                c = col_comment
            elif m.group(2) is not None:
                c = col_str
            else:
                c = col_kw if tok in _PY_KEYWORDS else col_default
            sdraw.text((cx, ly), tok, font=code_font, fill=c)
            cx += code_font.getlength(tok)
            pos = m.end()
        if pos < len(disp):
            sdraw.text((cx, ly), disp[pos:], font=code_font, fill=col_default)

    sheet_np = np.asarray(sheet_pil, dtype=np.uint8)
    last_line_y = pad_top + (len(vis_lines) - 1) * line_h

    end_scroll = max(0, last_line_y - (CODE_VIEW_H - 78))
    start_scroll = max(0, end_scroll - 110 * line_h)
    max_scroll = max(0, sheet_h - CODE_VIEW_H)

    vig = np.ones(CODE_VIEW_H, dtype=np.float32)
    vig[:26] = np.linspace(0.0, 1.0, 26, dtype=np.float32)
    vig[-34:] = np.linspace(1.0, 0.0, 34, dtype=np.float32)

    return {
        "header": header_np,
        "header_h": HEADER_H,
        "sheet": sheet_np,
        "vignette": vig[:, None, None],
        "code_font": code_font,
        "line_h": line_h,
        "margin_x": margin_x,
        "code_x": code_x,
        "last_line_y": last_line_y,
        "num_lines": line_num_offset + len(vis_lines),
        "start_scroll": start_scroll,
        "end_scroll": end_scroll,
        "max_scroll": max_scroll,
    }


# ---------------------------------------------------------------------------
# Worker Initialization & Full Frame Synthesis
# ---------------------------------------------------------------------------
def init_worker(seed=42):
    if _CTX.get("ready"):
        return
    rng = np.random.default_rng(seed)

    title_font = load_font(["cour.ttf", "consola.ttf", "georgia.ttf"], 28)
    card_font = load_font(["cour.ttf", "consola.ttf"], 23)
    atlas_ramp, atlas_env = build_glyph_atlases()
    stars, bokeh_sprites, bokeh_petals = build_ambient_assets(rng)
    card_tex = build_parchment_card(rng)
    rose_tmpl = build_rose_templates()

    env_char_noise = rng.integers(0, 8, size=(GRID_H, GRID_W), dtype=np.int32)
    env_weave = (
        0.70 * rng.uniform(-1.0, 1.0, size=(GRID_H, GRID_W)).astype(np.float32)
        + 0.30 * np.sin(np.arange(GRID_W, dtype=np.float32)[None, :] * 1.9)
    )

    heart_sparks = {
        "x0": rng.uniform(-8.0, 8.0, 28).astype(np.float32),
        "y0": rng.uniform(-34.0, 34.0, 28).astype(np.float32),
        "vx": rng.uniform(-135.0, 135.0, 28).astype(np.float32),
        "vy": rng.uniform(-95.0, 45.0, 28).astype(np.float32),
    }

    _CTX.update({
        "title_font": title_font,
        "card_font": card_font,
        "atlas_ramp": atlas_ramp,
        "atlas_env": atlas_env,
        "stars": stars,
        "bokeh_sprites": bokeh_sprites,
        "bokeh_petals": bokeh_petals,
        "card_tex": card_tex,
        "rose_tmpl": rose_tmpl,
        "env_char_noise": env_char_noise,
        "env_weave": env_weave,
        "heart_sparks": heart_sparks,
        "code": build_code_panel_assets(),
    })
    _CTX["particles"] = build_vortex_particles(rng, _CTX)
    _CTX["ready"] = True


def render_frame_bytes(frame_idx):
    t = frame_idx / float(FPS)
    top_canvas = np.zeros((TOP_H, WIDTH, 3), dtype=np.float32)

    # 1. Ambient stars & drifting bokeh rose petals
    render_ambient_background(top_canvas, t, _CTX)

    # 2. Act I & II: ASCII envelope, splitting 3D wax heart & matte parchment letter
    card_mask = render_envelope_and_letter(top_canvas, t, _CTX, return_mask=False)

    # 3. Act III & IV: 3D parametric ASCII stem, trifoliate leaves, 5-tier rose & falling petals
    render_rose_3d_ascii(top_canvas, t, _CTX)

    # 4. Act III: Crisp high-contrast 3D helical vortex particles
    render_vortex_particles(top_canvas, t, _CTX)

    top_u8 = np.clip(np.nan_to_num(top_canvas), 0.0, 255.0).astype(np.uint8)
    top_img = Image.fromarray(top_u8, mode="RGB")

    # 5. Opening caption: "coded a love letter in Python." (0.00s -> 2.08s)
    if t < 2.10:
        title_a = 1.0 - float(smoothstep(1.48, 2.08, t))
        if title_a > 0.005:
            tdraw = ImageDraw.Draw(top_img)
            tfont = _CTX["title_font"]
            caption = "coded a love letter for Xiomara."
            tw = tfont.getlength(caption)
            c_val = int(round(196.0 * title_a))
            tdraw.text(((WIDTH - tw) * 0.5, 154), caption, font=tfont, fill=(c_val, int(c_val * 0.98), int(c_val * 0.96)))

    # 6. Thresholded Bright-Pass Dual-Radius Bloom (glows on luminous sparks & crimson highlights,
    #    keeping matte parchment card, dark typewriter ink, and micro-ASCII glyphs razor-sharp!)
    top_np = np.asarray(top_img, dtype=np.float32)
    emit_np = top_np.copy()
    if card_mask is not None and np.any(card_mask):
        emit_np[card_mask] *= 0.18  # Matte paper card does not self-emit neon bloom
    lum_max = emit_np.max(axis=2, keepdims=True)
    bright_pass = emit_np * pos_pow(np.clip((lum_max - 135.0) / 120.0, 0.0, 1.0), 1.55)
    bp_pil = Image.fromarray(np.clip(bright_pass, 0.0, 255.0).astype(np.uint8), mode="RGB")

    hold_w = float(smoothstep(12.20, 13.00, t))
    small_low = bp_pil.resize((WIDTH // 4, TOP_H // 4), Image.BILINEAR).filter(ImageFilter.GaussianBlur(radius=2.8))
    wide_low = bp_pil.resize((WIDTH // 8, TOP_H // 8), Image.BILINEAR).filter(ImageFilter.GaussianBlur(radius=5.2))
    b_small = np.asarray(small_low.resize((WIDTH, TOP_H), Image.BILINEAR), dtype=np.float32)
    b_wide = np.asarray(wide_low.resize((WIDTH, TOP_H), Image.BILINEAR), dtype=np.float32)

    bloom_gain = 1.0 + 0.30 * hold_w * (0.5 + 0.5 * math.sin((t - 12.65) * 1.85))
    composited_top = np.clip(
        top_np + bloom_gain * (0.70 * b_small + 0.38 * b_wide) * (1.0 - 0.65 * (top_np / 255.0)),
        0.0,
        255.0,
    ).astype(np.uint8)
    fade_edge = np.linspace(1.0, 0.0, 22, dtype=np.float32)[:, None, None]
    composited_top[-22:] = (composited_top[-22:].astype(np.float32) * fade_edge).astype(np.uint8)

    # -----------------------------------------------------------------------
    # Assemble Full 1080x1920 Frame (Exact 62/38 Split + Calm Scroll + Subtle Share Cue)
    # -----------------------------------------------------------------------
    code = _CTX["code"]
    frame = np.zeros((HEIGHT, WIDTH, 3), dtype=np.uint8)
    frame[:TOP_H] = composited_top
    frame[BOT_Y : BOT_Y + code["header_h"]] = code["header"]

    # Calm, smooth, readable scroll settling clearly onto '# some feelings stay.' by 12.7s
    scroll_u = float(np.clip(t / 12.7, 0.0, 1.0))
    scroll_ease = 1.0 - ((1.0 - scroll_u) ** 1.65)
    scroll_y = int(round(code["start_scroll"] + scroll_ease * (code["end_scroll"] - code["start_scroll"])))
    scroll_y = min(max(0, scroll_y), code["max_scroll"])

    code_slice = code["sheet"][scroll_y : scroll_y + CODE_VIEW_H].astype(np.float32) * code["vignette"]
    code_view_u8 = np.clip(code_slice, 0.0, 255.0).astype(np.uint8)

    # During final 1.5 seconds (13.45s -> 15.0s), softly type '# send this to them.'
    # right underneath '# some feelings stay.' as a minimal share cue
    if t >= 13.45:
        cue_text = "# send this to them."
        cue_u = float(np.clip((t - 13.45) / 1.15, 0.0, 1.0))
        n_chars = int(math.floor(cue_u * len(cue_text) + 1e-6))
        cue_y = (code["last_line_y"] + code["line_h"] + 4) - scroll_y
        if 30 < cue_y < CODE_VIEW_H - 28:
            c_img = Image.fromarray(code_view_u8)
            cdraw = ImageDraw.Draw(c_img)
            cfont = code["code_font"]
            # Subtle next line number
            lno_a = float(smoothstep(13.45, 13.68, t))
            lno_c = tuple(int(round(v * lno_a)) for v in (74, 69, 66))
            cdraw.text((code["margin_x"], cue_y), f"{code['num_lines'] + 1:4d}", font=cfont, fill=lno_c)
            typed = cue_text[:n_chars]
            # Soft warm sepia-ivory comment tint so it stays cohesive & minimal
            cue_col = (146, 132, 122)
            if typed:
                cdraw.text((code["code_x"], cue_y), typed, font=cfont, fill=cue_col)
            # Subtle blinking cursor while typing and one gentle blink after finishing
            blink = (math.sin((t - 13.45) * 9.5) > -0.25) or (n_chars < len(cue_text))
            if blink:
                cx_cur = code["code_x"] + cfont.getlength(typed) + 1.5
                cdraw.rectangle([cx_cur, cue_y + 13, cx_cur + 8.0, cue_y + 15], fill=(208, 192, 178))
            code_view_u8 = np.asarray(c_img, dtype=np.uint8)

    frame[CODE_VIEW_Y0:CODE_VIEW_Y1] = code_view_u8
    return frame.tobytes()


# ---------------------------------------------------------------------------
# Entry Point: Keyframe Preview or Full MP4 Encode (Silent Video)
# ---------------------------------------------------------------------------
def render_previews(out_dir):
    out_path = Path(out_dir)
    out_path.mkdir(parents=True, exist_ok=True)
    init_worker(42)
    preview_times = [0.0, 1.8, 2.5, 5.0, 6.5, 7.3, 8.2, 10.2, 12.8, 14.8]
    for pt in preview_times:
        f_idx = min(TOTAL_FRAMES - 1, int(round(pt * FPS)))
        raw = render_frame_bytes(f_idx)
        fname = out_path / f"preview_t{pt:04.1f}_f{f_idx:03d}.png"
        Image.frombytes("RGB", (WIDTH, HEIGHT), raw).save(fname)
        print(f"Saved {fname}")


def main():
    if "--preview" in sys.argv:
        idx = sys.argv.index("--preview")
        target = sys.argv[idx + 1] if idx + 1 < len(sys.argv) else "previews"
        render_previews(target)
        return

    t_start = time.time()
    ffmpeg_bin = find_ffmpeg()
    out_file = (Path(__file__).resolve().parent / OUTPUT_NAME).resolve()

    cmd = [
        ffmpeg_bin,
        "-y",
        "-f", "rawvideo",
        "-vcodec", "rawvideo",
        "-pix_fmt", "rgb24",
        "-s", f"{WIDTH}x{HEIGHT}",
        "-r", str(FPS),
        "-i", "-",
        "-an",
        "-c:v", "libx264",
        "-preset", "medium",
        "-crf", "16",
        "-b:v", "14M",
        "-maxrate", "18M",
        "-bufsize", "24M",
        "-pix_fmt", "yuv420p",
        "-movflags", "+faststart",
        "-color_primaries", "bt709",
        "-color_trc", "bt709",
        "-colorspace", "bt709",
        str(out_file),
    ]

    workers = max(1, min(8, (os.cpu_count() or 4) - 1))
    print(f"Rendering {TOTAL_FRAMES} frames ({WIDTH}x{HEIGHT} @ {FPS}fps, {DURATION:.1f}s) with {workers} workers...")

    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        with mp.Pool(processes=workers, initializer=init_worker, initargs=(42,)) as pool:
            for idx, frame_bytes in enumerate(pool.imap(render_frame_bytes, range(TOTAL_FRAMES))):
                proc.stdin.write(frame_bytes)
                if (idx + 1) % 45 == 0 or idx + 1 == TOTAL_FRAMES:
                    elapsed = time.time() - t_start
                    fps_eff = (idx + 1) / max(elapsed, 1e-6)
                    print(f"  Frame {idx + 1:3d}/{TOTAL_FRAMES}  ({elapsed:5.1f}s elapsed, {fps_eff:4.1f} fps)")
        proc.stdin.close()
        stderr_out = proc.stderr.read().decode("utf-8", errors="replace")
        ret = proc.wait()
        if ret != 0:
            raise RuntimeError(f"FFmpeg failed with exit code {ret}:\n{stderr_out}")
    except Exception:
        proc.kill()
        raise

    print(f"Finished: {out_file} ({time.time() - t_start:.1f}s)")


if __name__ == "__main__":
    main()

# some feelings stay.

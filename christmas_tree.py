#!/usr/bin/env python3
"""
christmas_tree.py - an animated 3D ASCII Christmas tree that builds itself.

Needs only numpy + the standard library. Targets Windows Terminal (VT / 24-bit
colour escape codes), but works in any modern ANSI terminal.

    python christmas_tree.py            # play once, then hold (Ctrl+C to quit)
    python christmas_tree.py --replay   # loop the build sequence forever
    python christmas_tree.py --stats    # print frame-time statistics on exit

Build sequence:  stars+ground -> tree rings -> star (grow, flash, glare)
                 -> curved gold garlands + ASCII balls (bottom to top) -> gifts pop up
                 -> MERRY CHRISTMAS -> idle.

Stability notes (why it doesn't flicker):
  * every point has ONE character assigned at creation; only colour/brightness animate
  * all animation is a pure function of elapsed time (perf_counter), never of frame count
  * depth resolution uses depth *bands* + a fixed per-point tie-break, so two points that
    share a cell don't swap places from frame to frame
  * frames are diffed against the previous one and written in a single stdout.write
"""
import argparse
import math
import os
import shutil
import sys
import time

import numpy as np

# =====================================================================
# TWEAKABLE CONSTANTS
# =====================================================================
# --- timeline (seconds). Each phase starts when the previous one ends. ---
T_INTRO = 1.2       # 1. empty scene: stars + ground plane only
T_RINGS = 9.5       # 2. tree builds ring by ring, bottom to top
T_STAR = 3.0        # 3. star grows, flashes, then glares (before any decoration)
T_DECOR = 7.0       # 4. garlands draw in bottom to top, red balls drop under them
T_GIFTS = 5.0       # 5. gifts pop up one at a time, back to front
T_MSG = 3.0         # 6. message types in         (total ~28.7 s, then hold)
T_HOLD = 8.0        # only used by --replay: idle time before restarting

# --- tree rings ---
N_RINGS = 28            # horizontal rings in the tree (25-35)
RING_OVERLAP = 0.6      # next ring starts when the previous one is 60% done
RING_FADE_S = 0.8       # how long one letter takes to fade dim -> full

# --- tree build animation ---
FLY_S = 0.9             # a letter flies in from a scattered spot and snaps into place in this time
FLASH_S = 0.5           # landing flash (bright white-green) decays over about this long
BURST_S = 0.7           # sparkle burst when a ring completes
ROT_FAST = 1.15         # rotation speed (rad/s) at the start of the build ...
ROT_CALM = 0.35         # ... easing down to this calm speed by the time the star appears

# --- garlands + balls ---
N_GARLANDS = 4          # up to 4 tilted garlands, evenly spaced (fewer on a short terminal)
GARLAND_CLEAR_ROWS = 4  # plain tree rows kept between one garland and the next, at every rotation angle
GARLAND_BOTTOM_BIAS = 0.45  # bottom gap is this much (fraction) larger than the top gap
GARLAND_MIN_CLEAR = 2   # ...but never fewer plain rows than this between two garlands
GARLAND_BOT_ROWS = 4    # lowest garland (and its hanging balls) stays this many rows above the tree base
GARLAND_TILT = math.radians(16)   # steepest tilt of a ring's plane (direction alternates garland to garland)
GARLAND_TILT_MIN = math.radians(6)  # ...flattened as needed so that every garland fits without touching
GARLAND_OFFSET = 0.18   # how far the ring floats outside the tree surface
GARLAND_ALTERNATE = 1   # tilt direction alternates; each garland slants the way it travels (zigzag wrap)
GARLAND_SEGMENTS = 18   # bright/dark gold segments around one ring (the twisted-tinsel pattern)
GARLAND_COLLAPSE_S = 0.7  # after wrapping, the 2-row tube settles into one thin sparkly line in this time
G_DRAW_S = 1.4          # a garland travels along its curve in this time; the next one starts as it ends
BALL_MIN_SPACING = 9    # columns between the 2 balls of a garland (a narrow one gets a single ball)
BALL_SPAN_S = 0.4       # the balls of one garland drop this far apart, right after it finishes travelling
BALL_DROP_S = 0.8       # one ball's drop + bounce

# --- gifts (dense shaded boxes) ---
GIFT_POP_S = 1.1        # gift pop length
GIFT_OVERSHOOT = 2.6    # easeOutBack strength for gifts
DENSE = "&%8#@"         # character ramp: dim -> bright (densest for the brightest cells)

# --- content ---
MESSAGE = "MERRY CHRISTMAS"
HANDLE = "@isha.codes"
N_TREE_POINTS = 8000
N_TRUNK_POINTS = 280
N_GROUND_POINTS = 1100
N_SNOW_PER_1000_CELLS = 8          # light snowfall
STARS_PER_1000_CELLS = 7
TREE_CHARS = "*^x%#."                # calm set so garlands/balls stand out
TARGET_FPS = 60
Z_TOL = 0.8                         # depth band: points within this depth tie-break by fixed id

# --- colours (r, g, b) ---
GREENS = [(14, 84, 34), (32, 140, 54), (74, 194, 84)]      # 3 shades
TRUNK_RGB = (122, 76, 40)
GARLAND_GOLD = (255, 214, 92)       # bright gold segment
GARLAND_GOLD_DARK = (178, 126, 22)  # dark gold segment
PALE_GOLD = (236, 206, 142)        # softer warm gold of the settled thin garland
STRING_GOLD = (150, 112, 30)        # dim gold string
CAP_GOLD = (232, 182, 50)
FLASH_RGB = (205, 255, 226)         # landing flash / scan ring: bright mint-white
SCAN_RGB = (150, 255, 214)
BALL_RED = (222, 34, 46)
BALL_RED_HOT = (255, 92, 98)
BALL_HIGHLIGHT = (255, 236, 236)
STAR_GOLD = (255, 205, 60)
STAR_FLASH = (255, 250, 210)
GROUND_RGB = (150, 172, 205)
SNOW_RGB = (235, 240, 255)
HUD_RGB = (100, 104, 116)
MSG_COLORS = [(255, 95, 95), (255, 215, 90), (120, 240, 140)]   # red, gold, green
MSG_BG = (92, 10, 22)                                           # dark red band

# gift colours: (body, ribbon) pairs
C_RED, C_GREEN, C_WHITE = (205, 38, 48), (36, 160, 74), (232, 232, 242)
C_BLUE, C_GOLD = (52, 98, 226), (222, 172, 40)
R_GOLD, R_RED, R_SILVER, R_GREEN = (255, 214, 92), (232, 44, 54), (214, 220, 236), (46, 190, 92)
# Five gifts on a circle on the ground around the tree base (they travel round with the tree): (box, ribbon).
GIFTS = [(C_RED, R_GOLD), (C_GREEN, R_RED), (C_BLUE, R_SILVER), (C_GOLD, R_RED), (C_WHITE, R_GREEN)]
GIFT_ORBIT_R = 6.8      # circle radius (the tree's base is 5.6): a little wider than the tree
GIFT_ORBIT_MIN = 5.0    # ...pulled in only if the front of the circle would run into the message band
GIFT_FRONT_X = (-0.9, -0.45, 0.0, 0.45, 0.9)   # pop-up spots across the FRONT arc (x as a fraction of the radius)
GIFT_PAUSE_S = 0.5      # after the last gift has popped: wait this long ...
GIFT_GLIDE_S = 1.5      # ... glide from the front arc to the evenly spaced circle (ease in-out) ...
GIFT_RAMP_S = 1.0       # ... then ease their travel speed from 0 up to the tree's rotation speed
GIFT_BACK_DIM = 0.55    # gifts behind the tree are drawn dimmer
# Hand-drawn sprites, every cell of a box filled; the look is carried by colour, the character is fixed per cell:
#   T top edge (lighter)   R box   r shadow (right column / bottom row)
#   y ribbon (2-col vertical band + 1-row horizontal band)   Y ribbon shadow   b bow loop   B bow knot
GIFT_POOL = "@#8%&"
GIFT_SPRITES = {
    "large": ["..bb..bb..",           # front of the circle
              "...bBBb...",
              "TTTTyyTTTT",
              "RRRRyyRRRr",
              "yyyyyyyyyy",
              "RRRRyyRRRr",
              "rrrrYYrrrr"],
    "small": ["..bb..",               # back of the circle
              ".bBBb.",
              "TTyyTT",
              "RRyyRr",
              "yyyyyy",
              "rrYYrr"],
}
GIFT_ROWS = 7           # tallest gift (the large box is 7 rows); the layout reserves this many rows

# --- 3D scene geometry & camera ---
TREE_H = 10.0
TREE_R = 5.6          # wider, fuller base
TREE_BULGE = 0.82     # <1 pushes the silhouette out toward the base
TIERS = 7
GROUND_Y = -1.2
GROUND_R = 9.8
CAM_D = 22.0
PITCH = 0.3           # camera ~17 degrees above the tree
ASPECT = 2.0          # terminal cells are ~2x taller than wide

# =====================================================================
# HELPERS
# =====================================================================
_clip = getattr(np, "_core", np.core).umath.clip      # same as np.clip, without the Python wrapper overhead
ESC = "\x1b"
TAU = 2 * math.pi


def smooth(x):
    """smoothstep easing, works on scalars and arrays"""
    x = _clip(x, 0.0, 1.0)
    return x * x * (3.0 - 2.0 * x)


def ease_soft(x):
    """gentle in/out: half smoothstep, half linear (keeps motion flowing)"""
    x = _clip(x, 0.0, 1.0)
    return 0.5 * smooth(x) + 0.5 * x


def ease_out_back(x, c1=1.70158):
    x = _clip(x, 0.0, 1.0)
    c3 = c1 + 1
    return 1 + c3 * (x - 1) ** 3 + c1 * (x - 1) ** 2


def prog(t, start, dur):
    return float(_clip((t - start) / dur, 0.0, 1.0))


def enable_vt():
    """Turn on ANSI/VT escape processing in the Windows console."""
    if os.name != "nt":
        return
    try:
        import ctypes
        k32 = ctypes.windll.kernel32
        h = k32.GetStdHandle(-11)
        mode = ctypes.c_uint32()
        if k32.GetConsoleMode(h, ctypes.byref(mode)):
            k32.SetConsoleMode(h, mode.value | 0x0001 | 0x0004)
    except Exception:
        os.system("")


def tree_radius(y, tiers=True):
    """Radius of the (fuller-than-a-cone) tree at height y."""
    t = _clip(np.asarray(y, float) / TREE_H, 0, 1)
    r = TREE_R * (1 - t) ** TREE_BULGE
    if tiers:
        r = r * (1 - 0.18 * ((t * TIERS) % 1.0))
    return r


def ring_u(ring, phi, n_rings):
    """0..1 schedule for a point on `ring` at sweep fraction `phi` (0..1 round the circle).
    Ring i starts when ring i-1 is RING_OVERLAP done; inside a ring the 'clock hand'
    sweeps 360 degrees over one ring-duration."""
    raw = ring * RING_OVERLAP + phi
    return raw / ((n_rings - 1) * RING_OVERLAP + 1.0)


def alloc_counts(weights, total):
    w = np.asarray(weights, float)
    exact = w / w.sum() * total
    cnt = np.floor(exact).astype(int)
    for i in np.argsort(-(exact - cnt))[: total - cnt.sum()]:
        cnt[i] += 1
    return cnt


# garland timing derived so the whole decorating phase fits T_DECOR
G_STEP = max(0.0, (T_DECOR - G_DRAW_S - BALL_SPAN_S - BALL_DROP_S) / max(1, N_GARLANDS - 1))

# phase start times, each starting where the previous ends
S_RINGS = T_INTRO
S_STAR = S_RINGS + T_RINGS
S_DECOR = S_STAR + T_STAR
S_GIFTS = S_DECOR + T_DECOR
S_MSG = S_GIFTS + T_GIFTS
T_TOTAL = S_MSG + T_MSG


class Batch:
    """Collects 3D point groups for one splat."""

    def __init__(self):
        self.P, self.CH, self.RGB, self.DK, self.UID, self.LIM = [], [], [], [], [], []

    def add(self, pos, ch, rgb, dk, uid, lim=None):
        m = len(pos)
        self.P.append(pos); self.CH.append(ch); self.RGB.append(rgb); self.UID.append(uid)
        self.DK.append(np.full(m, dk, float))
        self.LIM.append(np.full(m, 10 ** 6 if lim is None else lim))


def rot_angle(t):
    """Rotation angle at timeline time t: fast during the build, easing to ROT_CALM by the star."""
    T = S_STAR
    t = max(t, 0.0)
    x = min(t / T, 1.0)
    integral = t - T * (x ** 3 - x ** 4 / 2) if t <= T else T / 2        # integral of 1 - smoothstep
    return ROT_CALM * t + (ROT_FAST - ROT_CALM) * integral


def dda_cells(ix, iy, extras):
    """Vectorised line algorithm (DDA): connect consecutive projected samples with 1-cell steps.
    `extras` are per-sample arrays that get interpolated along the line. Returns x, y, extras."""
    dx, dy = np.diff(ix), np.diff(iy)
    n = np.maximum(np.maximum(np.abs(dx), np.abs(dy)), 1)
    seg = np.repeat(np.arange(len(dx)), n)
    k = np.arange(len(seg)) - np.repeat(np.cumsum(n) - n, n)
    t = (k + 1) / np.repeat(n, n)
    x = np.concatenate([[ix[0]], np.rint(ix[seg] + dx[seg] * t).astype(int)])
    y = np.concatenate([[iy[0]], np.rint(iy[seg] + dy[seg] * t).astype(int)])
    ex = [np.concatenate([[e[0]], e[seg] + (e[seg + 1] - e[seg]) * t]) for e in extras]
    return x, y, ex


def _lerp_col(a, b, t):
    return np.array(a, float) + (np.array(b, float) - np.array(a, float)) * float(_clip(t, 0, 1))


def make_ball_cells():
    """Tiny 3x2 dense sphere lit from the upper-left: pale highlight pixel up-left, dark lower edge.
    Returns [(dx, dy, char, rgb)] with dx relative to the centre column, dy to the top row."""
    W, H = 3, 2
    L = np.array([-0.55, -0.65, 0.52]); L /= np.linalg.norm(L)
    rad = W / 2 + 0.1
    cells = []
    for j in range(H):
        for i in range(W):
            x, y = (i + 0.5 - W / 2) / rad, (j + 0.5 - H / 2) * 2 / rad
            nrm = np.array([x, y, math.sqrt(max(0.05, 1 - x * x - y * y))])
            b = 0.06 + 0.94 * max(0.0, float(nrm @ L)) ** 0.9
            if b < 0.45:
                col = _lerp_col((70, 4, 12), BALL_RED, b / 0.45)
            elif b < 0.85:
                col = _lerp_col(BALL_RED, BALL_RED_HOT, (b - 0.45) / 0.4)
            else:
                col = _lerp_col(BALL_RED_HOT, BALL_HIGHLIGHT, (b - 0.85) / 0.15)
            cells.append((i - W // 2, j, DENSE[min(len(DENSE) - 1, int(b * len(DENSE)))], col))
    return cells


BALL_CELLS = make_ball_cells()


def make_gift_cells(kind, body, ribbon, dim=1.0):
    """Hand-drawn sprite -> grid[rows][cols] of None | (char code, rgb): two colours (box + ribbon), light
    shading in the same hue, every box cell filled with a fixed dense character."""
    body, rib = np.array(body, float), np.array(ribbon, float)
    rows = GIFT_SPRITES[kind]
    H, W = len(rows), len(rows[0])
    rng = np.random.default_rng(int(body.sum() * 3 + rib.sum() * 7) + 131 * len(kind))   # same sprite every run
    grid = []
    for cy, row in enumerate(rows):
        out = []
        for cx, c in enumerate(row):
            if c == ".":
                out.append(None)
                continue
            fx, fy = cx / max(1, W - 1), cy / max(1, H - 1)
            light = 1.06 - 0.14 * fx - 0.06 * fy
            if c == "R":
                col = body * light
            elif c == "T":
                col = body * light * 1.12 + 16
            elif c == "r":
                col = body * 0.6
            elif c == "y":
                col = rib * light
            elif c == "Y":
                col = rib * 0.62
            elif c == "b":
                col = rib * (1.0 - 0.08 * fx)
            else:                                           # B: bow knot
                col = rib * 0.8
            out.append((ord(GIFT_POOL[int(rng.integers(len(GIFT_POOL)))]), _clip(col * dim, 0, 255)))
        grid.append(out)
    return grid, (H // 2, W // 2)


# =====================================================================
# SCENE
# =====================================================================
class Scene:
    def __init__(self, cols, rows, seed=1225):
        self.cols, self.rows = cols, rows
        self.rng = np.random.default_rng(seed)
        self._build_layout()
        self._build_tree()
        self._build_decor_layout()
        self._build_gifts()
        self._build_ground()
        self._build_screen_space()

    # ---------- camera / layout ----------
    def _vproj(self, y, z=0.0):
        cp, sp = self.cp, self.sp
        return (y * cp + z * sp) / (z * cp - y * sp + CAM_D)

    def _row_of_y(self, y):
        return self.cy - self.f * y * self.cp / (CAM_D - y * self.sp)

    def _y_of_row(self, r):
        u = (self.cy - r) / self.f
        return u * CAM_D / (self.cp + u * self.sp)

    def _build_layout(self):
        self.cp, self.sp = math.cos(PITCH), math.sin(PITCH)
        v_top = self._vproj(TREE_H + 1.6)
        v0 = self._vproj(GROUND_Y)
        # tree base row: the gifts sit entirely below it
        # vertical layout, bottom up: HUD | empty | MERRY CHRISTMAS band | empty | gifts | trunk base ... star
        self.gift_bottom = self.rows - 5
        self.base_row = self.gift_bottom - GIFT_ROWS
        f_h = max(1.0, self.base_row - 1) / (v_top - v0)
        bw_max = self.cols * 0.5 - 3                            # tree stays on screen
        f_w = max(1.0, bw_max) * CAM_D / (ASPECT * TREE_R)
        self.f = max(8.0, min(f_h, f_w))
        self.cx = self.cols / 2.0
        self.cxi = int(round(self.cx))
        self.cy = self.base_row + self.f * v0
        self.bw = ASPECT * self.f * TREE_R / CAM_D             # tree base half-width in columns
        self.tip = (self.cxi, int(round(self.cy - self.f * self._vproj(TREE_H + 0.4))))

    def _project(self, pos, c, s):
        """pos (N,3) with per-point rotation cos/sin -> ix, iy, z2"""
        x1 = pos[:, 0] * c + pos[:, 2] * s
        z1 = -pos[:, 0] * s + pos[:, 2] * c
        y2 = pos[:, 1] * self.cp + z1 * self.sp
        z2 = z1 * self.cp - pos[:, 1] * self.sp + CAM_D
        ix = np.rint(self.cx + ASPECT * self.f * x1 / z2).astype(int)
        iy = np.rint(self.cy - self.f * y2 / z2).astype(int)
        return ix, iy, z2

    # ---------- tree (rings) + trunk ----------
    def _build_tree(self):
        rng = self.rng
        yc = (np.arange(N_RINGS) + 0.5) / N_RINGS * TREE_H
        dy = TREE_H / N_RINGS
        counts = np.maximum(6, alloc_counts(tree_radius(yc, False) + 0.25, N_TREE_POINTS))
        P, A, RING, PHI = [], [], [], []
        for i in range(N_RINGS):
            m = counts[i]
            phi = np.sort((np.arange(m) + rng.random(m)) / m)          # sorted -> sweep order
            ang = phi * TAU
            y = yc[i] + (rng.random(m) - 0.5) * dy
            r = tree_radius(y)
            inter = rng.random(m) < 0.28                               # fill so it isn't hollow
            r = np.where(inter, r * np.sqrt(rng.random(m)), r + rng.normal(0, 0.1, m))
            P.append(np.stack([r * np.cos(ang), y, r * np.sin(ang)], 1))
            A.append(np.stack([ang, inter.astype(float)], 1))
            RING.append(np.full(m, i)); PHI.append(phi)
        pos, aa = np.concatenate(P), np.concatenate(A)
        ring, phi = np.concatenate(RING), np.concatenate(PHI)
        n = len(pos)
        t = pos[:, 1] / TREE_H
        chars = np.frombuffer(TREE_CHARS.encode(), np.uint8)[rng.integers(0, len(TREE_CHARS), n)]
        pal = np.array(GREENS, float)
        rgb = pal[rng.integers(0, len(pal), n)] * (0.85 + 0.2 * t)[:, None]
        span = T_RINGS - FLY_S - FLASH_S                                # all landings + flashes fit in the phase
        onset = ease_soft(ring_u(ring, phi, N_RINGS)) * span
        # trunk appears with the very first rings
        m = N_TRUNK_POINTS
        ta = rng.random(m) * TAU
        ty = GROUND_Y + rng.random(m) * 2.0
        tr = 0.65 + rng.normal(0, 0.04, m)
        tpos = np.stack([tr * np.cos(ta), ty, tr * np.sin(ta)], 1)
        tchars = np.frombuffer(b"|#HI", np.uint8)[rng.integers(0, 4, m)]
        trgb = np.array(TRUNK_RGB, float) * (0.7 + 0.4 * rng.random(m))[:, None]
        self.t_pos = np.concatenate([pos, tpos])
        self.t_ch = np.concatenate([chars, tchars]).astype(np.uint8)        # fixed for life
        self.t_rgb = np.concatenate([rgb, trgb])
        self.t_ang = np.concatenate([aa[:, 0], ta])
        self.t_interior = np.concatenate([aa[:, 1] > 0.5, np.zeros(m, bool)])
        self.t_on = np.concatenate([onset, rng.random(m) * 0.8])
        self.t_uid = rng.random(n + m) * 0.99                               # fixed depth tie-break
        # fly-in: each letter starts at a scattered spot (outward, round the tree, above) and spirals in
        N = n + m
        self.t_r0 = np.hypot(self.t_pos[:, 0], self.t_pos[:, 2])
        self.t_a0 = np.arctan2(self.t_pos[:, 2], self.t_pos[:, 0])
        self.t_y0 = self.t_pos[:, 1]
        self.t_dr = 1.5 + rng.random(N) * 2.5
        self.t_da = 1.2 + rng.random(N) * 1.8
        self.t_dy = 0.6 + rng.random(N) * 2.2
        # ring timing: when each ring starts, when it is complete (for its sparkle burst), its edge cells
        idx = np.arange(N_RINGS)
        self.ring_start = ease_soft(ring_u(idx, 0.0, N_RINGS)) * span
        self.ring_end = ease_soft(ring_u(idx, 1.0, N_RINGS)) * span + FLY_S
        rr = tree_radius(yc, False) + 0.2
        ex = np.stack([np.concatenate([-rr, rr]), np.concatenate([yc, yc]), np.zeros(2 * N_RINGS)], 1)
        ixs, iys, _ = self._project(ex, 1.0, 0.0)
        self.ring_edges = [(int(ixs[i]), int(iys[i]), int(ixs[i + N_RINGS]), int(iys[i + N_RINGS])) for i in idx]
        # glowing scan ring (the "building edge"): fixed characters, positions animated
        k = 150
        self.sc_ang = (np.arange(k) + rng.random(k) * 0.5) / k * TAU
        self.sc_ch = np.frombuffer(b"*+", np.uint8)[np.arange(k) % 2]
        self.sc_uid = 1.0 + rng.random(k) * 0.99

    # ---------- garlands: tilted 3D rings on the cone ----------
    def _ring_front(self, yc, phase, theta, n=121):
        """Front half of a tilted ring (plane tilted GARLAND_TILT, direction alternating with k) hugging the
        cone, for tree rotation theta: continuous 1-cell line (DDA). Returns x, y(row), w (fade to the ends),
        a (ring angle in the tree frame, for the twist pattern), u (0..1 along the line)."""
        Rc = float(tree_radius(yc, False)) + GARLAND_OFFSET   # `phase` = tree-frame angle of the ring's high point
        psi = np.linspace(math.pi, TAU, n)                   # screen angle: z<0 is the side facing the camera
        a = psi + theta                                      # angle in the tree's own frame
        y = yc + math.tan(self.tilt) * Rc * np.cos(a - phase)
        r = tree_radius(y, False) + GARLAND_OFFSET
        pos = np.stack([r * np.cos(a), y, r * np.sin(a)], 1)
        ix, iy, _ = self._project(pos, math.cos(theta), math.sin(theta))
        w = smooth(np.abs(np.sin(psi)) / 0.42)
        x, row, (w, a, u) = dda_cells(ix, iy, [w, a, (psi - math.pi) / math.pi])
        return {"x": x, "y": row, "w": w, "a": a, "u": u}

    def _build_decor_layout(self):
        cols = self.cols
        self.tilt = GARLAND_TILT
        BIG = 10 ** 6
        TH = [i * TAU / 10 for i in range(10)]               # rotation angles the spacing is verified at
        cache = {}

        def ext(y, ph, ti):
            """per screen column: top-most / bottom-most row of the clearly visible part of the ring"""
            key = (round(float(y), 3), round(float(ph), 3), round(self.tilt, 4), ti)
            if key not in cache:
                A = self._ring_front(float(y), ph, TH[ti])
                m = (A["w"] >= 0.6) & (A["x"] >= 0) & (A["x"] < cols)
                lo = np.full(cols, BIG); hi = np.full(cols, -BIG)
                np.minimum.at(lo, A["x"][m], A["y"][m]); np.maximum.at(hi, A["x"][m], A["y"][m])
                cache[key] = (lo, hi, int(A["y"].max()), int(A["y"].min()))
            return cache[key]

        def timing(n):
            return min(G_DRAW_S, (T_DECOR - G_DRAW_S - BALL_SPAN_S - BALL_DROP_S) / max(1, n - 1))

        def phases(n):
            """Each ring is oriented so that, while it is being drawn, it slants the way it travels:
            garland 0 runs left->right rising, garland 1 right->left rising, and so on."""
            st = timing(n)
            return [rot_angle(S_DECOR + k * st) + (k % 2) * math.pi * GARLAND_ALTERNATE for k in range(n)]

        # lowest garland: high enough that its hanging balls stay above the tree base at every rotation
        y_bot = 7.0
        for y in np.arange(1.8, 7.0, 0.1):
            if max(ext(y, 0.0, ti)[2] for ti in range(len(TH))) <= self.base_row - GARLAND_BOT_ROWS:
                y_bot = float(y)
                break

        def top_for(tilt):                                   # highest garland: tree still wide enough, tilt inside it
            for y in np.arange(TREE_H - 1.5, y_bot, -0.1):
                Rc = float(tree_radius(y, False))
                if Rc >= 1.5 and y + math.tan(tilt) * Rc <= TREE_H - 0.8:
                    return float(y)
            return y_bot

        def spaced(n, y_top):
            """Garland heights, bottom to top. Rings are wider (and dip more) low on the tree, so the lower gaps
            get more room: the bottom gap is the largest and the gaps shrink gently towards the top."""
            if n == 1:
                return [y_bot]
            wts = [1 + GARLAND_BOTTOM_BIAS * (n - 2 - i) / max(1, n - 2) for i in range(n - 1)]
            cum = np.concatenate([[0.0], np.cumsum(wts)]) / sum(wts)
            return [float(y_bot + (y_top - y_bot) * c) for c in cum]

        def pick(n, clear, y_top):
            ys = spaced(n, y_top)
            ph = phases(n)
            if min(ext(ys[-1], ph[-1], ti)[3] for ti in range(len(TH))) < 1:
                return None
            for k in range(n - 1):
                for ti in range(len(TH)):                    # never cross or touch, at any rotation
                    lo_l = ext(ys[k], ph[k], ti)[0]; hi_u = ext(ys[k + 1], ph[k + 1], ti)[1]
                    both = (lo_l < BIG) & (hi_u > -BIG)
                    if not both.any():
                        continue
                    xs = np.nonzero(both)[0]
                    c = _clip((1 - np.abs(xs - self.cxi) / max(1.0, (xs[-1] - xs[0]) / 2.0)) / 0.5, 0, 1)
                    # full `clear` plain rows through the middle; where a zigzag pair converges at the ends only
                    # keep them clearly apart (never crossing or touching)
                    if np.any(lo_l[xs] - hi_u[xs] < 3 + (clear - 1) * c):
                        return None
            return ys, ph

        # as many garlands as fit (up to N_GARLANDS); for that count keep the steepest slant that still fits,
        # then the most plain rows between garlands
        chosen = None
        tilts = np.arange(GARLAND_TILT, GARLAND_TILT_MIN - 1e-6, -math.radians(2))
        for n in range(N_GARLANDS, 0, -1):
            for tilt in (tilts if n > 1 else [GARLAND_TILT]):
                self.tilt = float(tilt)
                y_top = top_for(self.tilt)
                for clear in range(GARLAND_CLEAR_ROWS, GARLAND_MIN_CLEAR - 1, -1):
                    chosen = pick(n, clear, y_top)
                    if chosen:
                        break
                if chosen:
                    break
            if chosen:
                break
        ys, ph = chosen if chosen else ([y_bot], phases(1))
        n = len(ys)
        step = timing(n)
        self.garlands = []
        for k, y in enumerate(ys):
            lo, hi, _, _ = ext(y, ph[k], 0)
            xs = np.nonzero(lo < BIG)[0]
            x0, width = (int(xs[0]), int(xs[-1] - xs[0])) if len(xs) else (0, 0)
            fr = (0.22, 0.72) if k % 2 == 0 else (0.28, 0.78)  # 2 balls, well apart, staggered between garlands
            if (k == n - 1 and n > 1) or width * (fr[1] - fr[0]) < BALL_MIN_SPACING:
                fr = (0.5,)                                  # the short top garland (or a narrow one): one ball
            d = 1 if k % 2 == 0 else -1                      # travel direction: +1 left->right, -1 right->left
            cols_ = [x0 + int(round(f * width)) for f in fr]
            cols_.sort(key=lambda c: c * d)                  # drop in travel order, right after the garland ends
            balls = [(c, k * step + G_DRAW_S + j * BALL_SPAN_S) for j, c in enumerate(cols_)]
            self.garlands.append({"y": float(y), "phase": ph[k], "dir": d, "start": k * step, "balls": balls})

    # ---------- gifts: two casual clusters left/right of the tree base + a small trail between them ----------
    def _build_gifts(self):
        # circle radius: as wide as GIFT_ORBIT_R, pulled in if its front would run below the gift rows
        R = GIFT_ORBIT_MIN
        for r in np.arange(GIFT_ORBIT_R, GIFT_ORBIT_MIN - 1e-6, -0.1):
            _, iy, _ = self._project(np.array([[0.0, GROUND_Y, -r]]), 1.0, 0.0)
            if iy[0] <= self.gift_bottom:
                R = float(r)
                break
        n = len(GIFTS)
        # angles in the camera frame (3*pi/2 = straight at the camera): pop-up spots on the front arc, then
        # evenly spread round the full 360 degrees (the gift in the middle of the front arc stays in front)
        self.g_R = R
        self.g_psi_front = 1.5 * math.pi + np.arcsin(np.array(GIFT_FRONT_X[:n], float))
        self.g_psi_circle = 1.5 * math.pi + (np.arange(n) - n // 2) * TAU / n
        self.g_t_glide = S_MSG + GIFT_PAUSE_S                # last gift finishes popping exactly at S_MSG
        step = (T_GIFTS - GIFT_POP_S) / max(1, n - 1)
        self.gifts = []
        for i, (body, rib) in enumerate(GIFTS):
            front, fa = make_gift_cells("large", body, rib)
            back, ba = make_gift_cells("small", body, rib, GIFT_BACK_DIM)
            def arrays(grid):                                # sprite -> (chars, colours, filled) arrays
                chs = np.array([[0 if c is None else c[0] for c in row] for row in grid], np.uint8)
                cls = np.array([[(0, 0, 0) if c is None else _clip(c[1], 0, 255) for c in row] for row in grid]).astype(np.uint8)
                return chs, cls, np.array([[c is not None for c in row] for row in grid])
            self.gifts.append({"front": (front, len(front[0]), len(front), fa, arrays(front)),
                               "back": (back, len(back[0]), len(back), ba, arrays(back)),
                               "rib": rib, "start": S_GIFTS + i * step})

    def _draw_gifts(self, ch, rgb, bg, t, theta, sparkles, back):
        """Gifts sit at fixed spots on the ground circle, rotate with the tree and always face the camera.
        back=True draws those behind the tree (before the tree, so it covers them); back=False the others."""
        if t < self.gifts[0]["start"]:
            return
        psi = self.g_psi_front.copy()
        e = float(smooth(prog(t, self.g_t_glide, GIFT_GLIDE_S)))        # front arc -> full circle, ease in-out
        psi += (self.g_psi_circle - self.g_psi_front) * e
        tau = t - (self.g_t_glide + GIFT_GLIDE_S)
        if tau > 0:                                          # then travel with the tree; speed eased up from 0
            x = min(tau / GIFT_RAMP_S, 1.0)
            run = GIFT_RAMP_S * (x ** 3 - x ** 4 / 2) if tau <= GIFT_RAMP_S else GIFT_RAMP_S / 2 + tau - GIFT_RAMP_S
            psi += ROT_CALM * run                            # anti-clockwise seen from above: front gifts go left -> right
        pos = np.stack([self.g_R * np.cos(psi), np.full(len(psi), GROUND_Y), self.g_R * np.sin(psi)], 1)
        ix, iy, z2 = self._project(pos, 1.0, 0.0)            # already in the camera frame
        z1 = pos[:, 2]                                       # > 0: far side of the tree
        for i in np.argsort(-z2):                            # back to front
            if (z1[i] >= 0) != back:
                continue
            g = self.gifts[i]
            cells, w, h, anchor, arr = g["back"] if back else g["front"]   # size changes only at the side edges
            d = {"cells": cells, "arr": arr, "w": w, "h": h, "anchor": anchor, "rib": g["rib"], "start": g["start"],
                 "x": int(ix[i]), "bottom": min(int(iy[i]), self.gift_bottom)}
            self._draw_gift(ch, rgb, bg, d, t, sparkles)

    # ---------- dotted ground ----------
    def _build_ground(self):
        rng = self.rng
        n = N_GROUND_POINTS
        r = GROUND_R * np.sqrt(rng.random(n))
        a = rng.random(n) * TAU
        self.gr_pos = np.stack([r * np.cos(a), np.full(n, GROUND_Y), r * np.sin(a)], 1)
        self.gr_ch = np.where(rng.random(n) < 0.3, ord("-"), ord(".")).astype(np.uint8)
        self.gr_fade = _clip(1 - (r / GROUND_R) ** 1.8, 0, 1)
        self.gr_uid = rng.random(n) - 1.0

    # ---------- stars + snow (screen space) ----------
    def _build_screen_space(self):
        rng = self.rng
        cells = self.cols * self.rows / 1000.0
        ns = max(10, int(cells * STARS_PER_1000_CELLS))
        self.s_x = rng.integers(0, self.cols, ns)
        self.s_y = rng.integers(0, max(1, self.rows - 6), ns)
        self.s_ph = rng.random(ns) * TAU
        self.s_f = 0.5 + rng.random(ns) * 1.5
        nf = max(8, int(cells * N_SNOW_PER_1000_CELLS))
        self.f_y0 = rng.random(nf) * (self.rows + 4)
        self.f_v = 1.5 + rng.random(nf) * 2.5            # rows / second (slow)
        self.f_amp = 0.5 + rng.random(nf) * 1.8
        self.f_fr = 0.3 + rng.random(nf) * 0.6
        self.f_ph = rng.random(nf) * TAU
        self.f_br = 0.55 + rng.random(nf) * 0.45
        self.f_big = rng.random(nf) < 0.3
        self.f_seed = rng.random(nf) * 100

    # =================================================================
    # RENDER  (pure function of t / clock: no per-frame state)
    # =================================================================
    def render(self, t, clock):
        """Return (char grid, fg rgb grid, bg rgb grid). t = timeline s, clock = global s."""
        cols, rows = self.cols, self.rows
        ch = np.zeros((rows, cols), np.uint8)
        rgb = np.zeros((rows, cols, 3), np.uint8)
        bg = np.zeros((rows, cols, 3), np.uint8)
        theta = rot_angle(t)
        intro = float(smooth(t / T_INTRO))

        # --- starry sky (twinkling) ---
        b = 0.5 + 0.5 * np.sin(clock * self.s_f * 2.2 + self.s_ph)
        sb = (0.25 + 0.75 * b) * intro
        ch[self.s_y, self.s_x] = np.where(b > 0.82, ord("+"), ord(".")).astype(np.uint8)
        rgb[self.s_y, self.s_x] = (np.array([200, 210, 255.0]) * sb[:, None]).astype(np.uint8)

        # --- ground plane (fades in during the intro). Keeps clear of the message rows ---
        G = Batch()
        gcol = np.array(GROUND_RGB, float) * (0.55 * self.gr_fade * intro)[:, None]
        G.add(self.gr_pos, self.gr_ch, gcol, 0.5, self.gr_uid, lim=self.base_row + 1)   # nothing behind the gifts
        self._splat(G, ch, rgb, bg, theta)

        # --- gifts behind the tree (drawn first so the tree covers them) ---
        sparkles = []
        self._draw_gifts(ch, rgb, bg, t, theta, sparkles, True)

        # --- PHASE 2: tree rings. Letters fly in on a spiral, snap into place and flash ---
        tt = t - S_RINGS
        T = Batch()
        if tt > T_RINGS + 1.0:                       # build finished and every flash has faded: letters just sit
            shade = np.where(self.t_interior, 0.6, 0.55 + 0.45 * (0.5 - 0.5 * np.sin(self.t_ang - theta)))
            T.add(self.t_pos, self.t_ch, self.t_rgb * shade[:, None], 1.0, self.t_uid)
            n_vis = len(self.t_ch)
        else:
            age = tt - self.t_on
            vis = age > 0
            a_ = age[vis]
            p = _clip(a_ / FLY_S, 0, 1)
            inv = (1 - p) ** 3                                       # ease-out: fast start, soft landing
            r_ = self.t_r0[vis] + self.t_dr[vis] * inv
            an = self.t_a0[vis] + self.t_da[vis] * inv ** 1.5
            pos = np.stack([r_ * np.cos(an), self.t_y0[vis] + self.t_dy[vis] * inv, r_ * np.sin(an)], 1)
            al = smooth(a_ / 0.2)
            fl = np.where(a_ < FLY_S, 0.9 * p ** 3, 0.9 * np.exp(-(a_ - FLY_S) / 0.16))[:, None]
            shade = np.where(self.t_interior[vis], 0.6, 0.55 + 0.45 * (0.5 - 0.5 * np.sin(self.t_ang[vis] - theta)))
            colr = (self.t_rgb[vis] * shade[:, None] * (1 - fl) + np.array(FLASH_RGB, float) * fl) * al[:, None]
            T.add(pos, self.t_ch[vis], colr, 1.0, self.t_uid[vis])
            n_vis = int(vis.sum())
        # glowing scan ring: the building edge, a little ahead of the letters
        if 0 < tt < T_RINGS:
            fi = float(np.interp(tt, self.ring_start, np.arange(N_RINGS)))
            yf = (fi + 0.5) / N_RINGS * TREE_H
            sa = float(smooth(tt / 0.6)) * float(smooth((T_RINGS - tt) / 0.8))
            for dyy, k_ in ((0.35, 1.0), (-0.1, 0.5)):
                y = min(yf + dyy, TREE_H - 0.1)
                rr = float(tree_radius(y, False)) + 0.35
                ang = self.sc_ang + clock * 1.3
                T.add(np.stack([rr * np.cos(ang), np.full(len(ang), y), rr * np.sin(ang)], 1),
                      self.sc_ch, np.tile(np.array(SCAN_RGB, float) * sa * k_, (len(ang), 1)), 0.1,
                      self.sc_uid + (0 if k_ == 1.0 else 1))
        self._splat(T, ch, rgb, bg, theta)
        n_letters = n_vis
        # ring-complete sparkle bursts, flying outward from each ring's left/right edge
        if tt > 0:
            for i in range(N_RINGS):
                q = (tt - self.ring_end[i]) / BURST_S
                if 0 <= q < 1:
                    lx, ly, rx, ry = self.ring_edges[i]
                    e = float(smooth(q)); f_ = (1 - q) ** 1.4
                    for sgn, x0, y0 in ((-1, lx, ly), (1, rx, ry)):
                        for j, (dx, dy) in enumerate(((2.0, -0.6), (3.2, 0.3), (1.2, -1.2))):
                            x = x0 + int(round(sgn * dx * e * 3)); y = y0 + int(round(dy * e * 2))
                            if 0 <= x < cols and 0 <= y < rows - 4:
                                ch[y, x] = ord("*+"[(i + j) % 2])
                                rgb[y, x] = _clip(np.array(FLASH_RGB, float) * f_, 0, 255).astype(np.uint8)

        # --- snowfall: position is a pure function of time (steady regardless of frame rate) ---
        span = rows + 4
        yy = self.f_y0 + self.f_v * clock
        cyc = np.floor(yy / span)
        fy = np.floor(yy % span - 2).astype(int)
        x0 = (np.sin(self.f_seed * 12.9898 + cyc * 78.233) * 43758.5453 % 1.0) * cols
        fx = np.rint(x0 + self.f_amp * np.sin(clock * self.f_fr * TAU + self.f_ph)).astype(int)
        m = (fx >= 0) & (fx < cols) & (fy >= 0) & (fy < rows - 4)
        ch[fy[m], fx[m]] = np.where(self.f_big[m], ord("*"), ord(".")).astype(np.uint8)
        rgb[fy[m], fx[m]] = (np.array(SNOW_RGB) * self.f_br[m, None]).astype(np.uint8)

        # --- PHASE 3: star (right after the tree, before any decoration) ---
        if t >= S_STAR:
            self._draw_star(ch, rgb, prog(t, S_STAR, T_STAR), t, clock)

        # --- PHASE 4: garlands wrap the tree, ASCII balls hang from them ---
        n_balls = 0
        if t >= S_DECOR:
            n_balls = self._draw_decor(ch, rgb, bg, t - S_DECOR, clock, theta)

        # --- PHASE 5: gifts pop up on the circle round the tree (front half) ---
        self._draw_gifts(ch, rgb, bg, t, theta, sparkles, False)
        for g, qs in sparkles:
            self._draw_sparkle(ch, rgb, g, qs)

        # --- PHASE 6: message ---
        if t >= S_MSG:
            self._draw_message(ch, rgb, bg, t, clock)

        # --- HUD ---
        deg = math.degrees(theta) % 360
        hud = f"{HANDLE}   rotation {deg:6.2f}\u00b0   lights {n_balls}   letters {n_letters:,}"
        for i, cc in enumerate(hud[: cols - 1]):
            ch[rows - 1, i] = ord(cc)
            rgb[rows - 1, i] = HUD_RGB
        return ch, rgb, bg

    # ---------- garlands (3D rings on the cone) + dense shaded balls ----------
    def _draw_decor(self, ch, rgb, bg, td, clock, theta):
        rows, cols = self.rows, self.cols
        lim = rows - 4
        n_balls = 0

        def put(x, y, c, color):
            if 0 <= x < cols and 0 <= y < lim:
                ch[y, x] = ord(c)
                rgb[y, x] = _clip(color, 0, 255).astype(np.uint8)
                bg[y, x] = 0

        arcs = [self._ring_front(g["y"], g["phase"], theta) for g in self.garlands]
        # 0 = thick tube (still wrapping) .. 1 = settled thin sparkly line
        coll = [float(smooth((td - g["start"] - G_DRAW_S) / GARLAND_COLLAPSE_S)) for g in self.garlands]
        # balls first (the garland is drawn over them). Each hangs just under the garland where it is now
        for A, g, cl in zip(arcs, self.garlands, coll):
            for bx, bstart in g["balls"]:
                if td < bstart:
                    continue
                m = (A["x"] == bx) & (A["w"] >= 0.5)
                if not m.any():
                    continue
                hi = int(A["y"][m].max())
                q = prog(td, bstart, BALL_DROP_S)
                eb = float(ease_out_back(q, 3.0))
                off = -int(round(5 * (1 - eb)))                          # drops from above with a bounce
                a = float(smooth(q * 6))
                if q > 0.2:
                    put(bx, hi + 2 + off, "|", np.array(STRING_GOLD, float) * float(smooth((q - 0.2) / 0.3)))
                if cl > 0.5 and q >= 1:                                  # the tube's lower row is gone: string reaches up
                    put(bx, hi + 1, "|", np.array(STRING_GOLD, float) * float(smooth((cl - 0.5) / 0.3)))
                for dx, dy, c, col in BALL_CELLS:
                    put(bx + dx, hi + 3 + dy + off, c, col * a)
                if q >= 0.5:
                    n_balls += 1

        def hsh(v, kk):                                                  # fixed pseudo-random 0..1 per ring segment
            return (np.sin(v * 12.9898 + kk * 78.233) * 43758.5453) % 1.0

        gold, gold_d = np.array(GARLAND_GOLD, float), np.array(GARLAND_GOLD_DARK, float)
        pale = np.array(PALE_GOLD, float)
        glint_rgb = np.array([255.0, 250, 225])
        for k, (g, A, cl) in enumerate(zip(self.garlands, arcs, coll)):
            reveal = float(ease_soft((td - g["start"]) / G_DRAW_S)) * 1.08
            if reveal <= 0:
                continue
            x, y, w, u = A["x"], A["y"], A["w"], A["u"]
            ud = u if g["dir"] > 0 else 1 - u                            # distance travelled along the wrap
            # the twist pattern is bound to the 3D ring: segment index follows the ring angle
            bright = np.floor(A["a"] / TAU * GARLAND_SEGMENTS).astype(int) % 2 == 0
            sh = (clock * 0.18 + k * 0.31) % 1.3 - 0.15
            boost = (0.35 * np.exp(-((u - sh) / 0.07) ** 2))[:, None]
            a = _clip((reveal - ud) / 0.06, 0, 1) * w
            face = 0.35 + 0.65 * w
            tube = np.where(bright[:, None], gold, gold_d)
            thin = np.where(bright[:, None], pale, pale * 0.82)
            base = tube * (1 - cl) + thin * cl                           # bright gold -> paler warm gold
            col = base + (np.array([255.0, 246, 200]) - base) * boost
            ok = a > 0.04
            # bright glint riding on the leading tip while the garland is travelling
            gfade = float(_clip((1.06 - reveal) / 0.05, 0, 1))
            gl = (np.exp(-((ud - (reveal - 0.025)) / 0.04) ** 2) * (ud <= reveal) * w * gfade)[:, None]
            tip = (gl[:, 0] > 0.7)
            # per-segment random values (bound to the ring): when a cell thins out, and the twinkle points
            seg_id = np.floor(A["a"] / TAU * 240)
            thr = 0.15 + 0.7 * hsh(seg_id, 1)
            thin_ch = np.where(bright, ord("~"), ord("-"))
            thin_ch = np.where(hsh(seg_id, 2) < 0.16, ord("."), thin_ch)
            ball_cols = {b[0] for b in g["balls"]}
            for dr, mul in ((1, 0.72), (0, 1.0)):                        # lower row first, then the top row
                alpha_r = 1.0 if dr == 0 else 1.0 - cl                   # the lower row melts into the top one
                if dr == 1 and cl > 0.95:
                    continue
                c_ = col * (face * mul * a * alpha_r * (1 - 0.18 * cl))[:, None]
                c_ = c_ * (1 - gl) + glint_rgb * gl * mul
                dense = np.where(bright, ord("@") if dr == 0 else ord("#"),
                                 ord("8") if dr == 0 else ord("%"))
                chars = np.where(cl > thr, thin_ch, dense) if dr == 0 else dense
                if dr == 0:
                    chars = np.where(tip, ord("*"), chars)
                    sid = np.floor(A["a"] / TAU * 160)                   # twinkles along the thin line
                    spark = (hsh(sid, 3) < 0.3) & (w > 0.5)
                    tw = _clip(np.sin(clock * (1.2 + 2.4 * hsh(sid, 4)) + TAU * hsh(sid, 5)), 0, 1) ** 4
                    tw = tw * spark * cl
                    sp_ch = np.where(tw > 0.75, ord("*"), np.where(tw > 0.45, ord("+"), 183))   # 183 = middle dot
                    on = tw > 0.2
                    chars = np.where(on, sp_ch, chars)
                    tint = (_clip(tw * 1.3, 0, 1) * on)[:, None]
                    c_ = c_ * (1 - tint) + np.array([255.0, 250, 225]) * tint
                chars = chars.astype(np.uint8)
                yy = y + dr
                m = (ok | (gl[:, 0] > 0.05)) & (x >= 0) & (x < cols) & (yy >= 0) & (yy < lim)
                if dr == 1 and cl > 0.5 and ball_cols:                   # ball strings reach up through here
                    m &= ~np.isin(x, list(ball_cols))
                ch[yy[m], x[m]] = chars[m]
                rgb[yy[m], x[m]] = _clip(c_[m], 0, 255).astype(np.uint8)
                bg[yy[m], x[m]] = 0
        return n_balls

    # ---------- gifts: pop up (easeOutBack) from a point, dense shaded boxes ----------
    def _draw_gift(self, ch, rgb, bg, g, t, sparkles):
        if t < g["start"]:
            return
        q = prog(t, g["start"], GIFT_POP_S)
        s = max(float(ease_out_back(q, GIFT_OVERSHOOT)), 0.0)
        W, H = g["w"], g["h"]
        dw, dh = max(1, int(round(W * s))), max(1, int(round(H * s)))
        cy_ = g["bottom"] - (H - 1) / 2.0                      # scale about the sprite centre
        left, top = g["x"] - dw // 2, int(round(cy_ - (dh - 1) / 2.0))
        chs, cols_, mask = g["arr"]                              # sprite as arrays (built once)
        sy = np.minimum(H - 1, ((np.arange(dh) + 0.5) * H / dh).astype(int))     # nearest-neighbour resample
        sx = np.minimum(W - 1, ((np.arange(dw) + 0.5) * W / dw).astype(int))
        ys = top + np.arange(dh)
        xs = left + np.arange(dw)
        ry = (ys >= 0) & (ys < self.rows - 4)
        rx = (xs >= 0) & (xs < self.cols)
        if ry.any() and rx.any():
            sy, sx, ys, xs = sy[ry], sx[rx], ys[ry], xs[rx]
            m = mask[np.ix_(sy, sx)]
            yy, xx = np.meshgrid(ys, xs, indexing="ij")
            ch[yy[m], xx[m]] = chs[np.ix_(sy, sx)][m]
            rgb[yy[m], xx[m]] = cols_[np.ix_(sy, sx)][m]
            bg[yy[m], xx[m]] = 0
        if t >= g["start"] + 0.3:
            qs = prog(t, g["start"] + 0.3, 1.0)
            if qs < 1:
                sparkles.append((g, qs))

    def _draw_sparkle(self, ch, rgb, g, qs):
        W, H = g["w"], g["h"]
        ax, ay = g["x"], g["bottom"] - H // 2
        e = float(smooth(qs))
        fade = (1 - qs) ** 1.5
        for k in range(12):
            a = k * TAU / 12 + 0.3
            x = ax + int(round((W / 2 + 1 + 4 * e) * math.cos(a)))
            y = ay - int(round((H / 2 + 1 + 2 * e) * math.sin(a)))
            if 0 <= x < self.cols and 0 <= y < self.rows - 4:
                ch[y, x] = ord("*+"[k % 2])
                mix = np.array([255, 245, 200.0]) if k % 2 == 0 else np.array(g["rib"], float)
                rgb[y, x] = _clip(mix * fade, 0, 255).astype(np.uint8)

    # ---------- depth-resolved splat ----------
    def _splat(self, B, ch, rgb, bg, theta):
        cols, rows = self.cols, self.rows
        pos = np.concatenate(B.P); chs = np.concatenate(B.CH); col = np.concatenate(B.RGB)
        dk = np.concatenate(B.DK); uid = np.concatenate(B.UID); lim = np.concatenate(B.LIM)
        ix, iy, z2 = self._project(pos, math.cos(theta), math.sin(theta))
        ok = (ix >= 0) & (ix < cols) & (iy >= 0) & (iy < rows - 1) & (iy < lim)
        ix, iy, z2, chs, col, uid, dk = ix[ok], iy[ok], z2[ok], chs[ok], col[ok], uid[ok], dk[ok]
        depth = _clip((z2 - (CAM_D - 7)) / 14.0, 0, 1)                 # 0 near .. 1 far -> dimmer
        col = _clip(col * (1 - 0.62 * depth * dk)[:, None], 0, 255)
        # far bands first; inside one depth band the fixed uid decides -> no frame-to-frame swapping.
        # (one float key: depth band * 4 dominates the uid, which lies in -1..2)
        order = np.argsort(np.floor(z2 / Z_TOL) * -4.0 + uid)
        iy, ix = iy[order], ix[order]
        ch[iy, ix] = chs[order]
        rgb[iy, ix] = col[order].astype(np.uint8)
        bg[iy, ix] = 0

    # ---------- star: grows, flashes, then a rotating pulsing glare ----------
    def _draw_star(self, ch, rgb, q, t, clock):
        cols, rows = self.cols, self.rows
        ax, ay = self.tip
        grow = float(smooth(q / 0.45))
        fl = math.sin(math.pi * float(_clip((q - 0.4) / 0.4, 0, 1)))        # flash 0..1..0
        calm = float(smooth((q - 0.8) / 0.2))
        pulse = 0.5 + 0.5 * math.sin((t - S_STAR) * 2.4)
        glare = fl + calm * (0.35 + 0.2 * pulse)
        ro, ri = 2.9 * grow, 1.1 * grow
        base, hot = np.array(STAR_GOLD, float), np.array(STAR_FLASH, float)
        brt = 1.0 if q < 1 else 0.85 + 0.15 * pulse
        colr = (base * (1 - fl) + hot * fl) * brt

        def put(x, y, c, color):
            if 0 <= x < cols and 0 <= y < rows - 1:
                ch[y, x] = ord(c)
                rgb[y, x] = _clip(color, 0, 255).astype(np.uint8)

        # slowly rotating rays, alternating long/short, length pulsing
        if glare > 0.03:
            rot = clock * 0.45
            for k in range(8):
                phi = rot + k * TAU / 8
                L = (3 + 11 * glare) * (1.0 if k % 2 == 0 else 0.6)
                dxn, dyn = math.cos(phi), math.sin(phi)
                deg = math.degrees(phi) % 180
                rc = "-" if (deg < 22.5 or deg >= 157.5) else ("/" if deg < 67.5 else ("|" if deg < 112.5 else "\\"))
                for i in range(3, int(L) + 1):
                    put(ax + int(round(i * dxn * ASPECT)), ay - int(round(i * dyn)), rc,
                        hot * (1 - i / (L + 1)) ** 1.3 * min(1.0, glare * 1.5))
        if grow <= 0.01:
            return
        for dy in range(-4, 5):
            for dx in range(-9, 10):
                px, py = dx / ASPECT, float(dy)
                r = math.hypot(px, py)
                if r > ro + 0.01:
                    continue
                a = math.atan2(-py, px)
                edge = ri + (ro - ri) * abs(math.cos(2.5 * (a - math.pi / 2))) ** 1.6
                if r <= edge:
                    k = r / max(edge, 1e-6)
                    c = "@" if k < 0.4 else ("#" if k < 0.75 else "*")
                    put(ax + dx, ay + dy, c, colr * (1.0 if c != "*" else 0.85))

    # ---------- message: dark red band, typed letters, then a shimmer ----------
    def _draw_message(self, ch, rgb, bg, t, clock):
        cols, rows = self.cols, self.rows
        row = max(0, rows - 3)
        n = len(MESSAGE)
        col0 = max(2, (cols - n) // 2)
        pm = float(smooth((t - S_MSG) / T_MSG))
        band = float(smooth((t - S_MSG) / 0.6))
        for x in range(max(0, col0 - 2), min(cols, col0 + n + 2)):      # band with 2 chars padding
            ch[row, x] = ord(" ")
            rgb[row, x] = 0
            bg[row, x] = (np.array(MSG_BG) * band).astype(np.uint8)
        typed = pm * n
        shimmer_on = float(smooth((t - (S_MSG + T_MSG)) / 0.8))
        sweep = (clock * 7.0) % (n + 14) - 7
        ci = 0
        for i, cc in enumerate(MESSAGE):
            if cc == " ":
                continue
            a = float(_clip(typed - i, 0, 1))
            color = np.array(MSG_COLORS[ci % 3], float)
            ci += 1
            if a <= 0 or col0 + i >= cols:
                continue
            color = color * (0.35 + 0.65 * a) + 255 * (1 - a) * 0.6          # white-hot as it lands
            boost = math.exp(-((i - sweep) / 2.2) ** 2) * 0.75 * shimmer_on   # sweeping shimmer
            color = color + (255 - color) * boost
            ch[row, col0 + i] = ord(cc)
            rgb[row, col0 + i] = _clip(color, 0, 255).astype(np.uint8)
        if pm < 1 and int(clock * 3) % 2 == 0 and col0 + int(typed) < cols:     # blinking cursor
            ch[row, col0 + int(typed)] = ord("_")
            rgb[row, col0 + int(typed)] = (230, 230, 230)


# =====================================================================
# OUTPUT: diff-based presenter, one stdout.write per frame
# =====================================================================
class Presenter:
    """Keeps the previous frame and only rewrites cells that changed."""

    def __init__(self):
        self.prev = None

    def reset(self):
        self.prev = None

    def frame(self, ch, rgb, bg):
        rows, cols = ch.shape
        # quantise colours a little (4 levels) so tiny shimmer changes don't resend every cell
        rgb = np.where((ch > 32)[:, :, None], (rgb >> 2) << 2, 0).astype(np.uint8)
        bg = ((bg >> 2) << 2).astype(np.uint8)
        ch = np.where(ch == 32, 0, ch)
        if self.prev is None:
            changed = np.ones((rows, cols), bool)
        else:
            pch, prgb, pbg = self.prev
            changed = (ch != pch) | (rgb != prgb).any(2) | (bg != pbg).any(2)
        self.prev = (ch, rgb, bg)
        head = ESC + "[?2026h" + ESC + "[0m"             # synchronized update; known colour state
        tail = ESC + "[0m" + ESC + "[?2026l"
        idx = np.flatnonzero(changed.ravel())
        if idx.size == 0:
            return head + tail
        # runs of changed cells, merging gaps of up to 4 cells in a row into one cursor jump
        brk = np.ones(idx.size, bool)
        brk[1:] = (idx[1:] // cols != idx[:-1] // cols) | (np.diff(idx) > 4)
        starts = idx[brk]
        ends = idx[np.append(brk[1:], True)]
        cover = np.zeros(rows * cols + 1, np.int32)
        cover[starts] += 1
        cover[ends + 1] -= 1
        cov = np.flatnonzero(np.cumsum(cover[:-1]) > 0)  # every cell that gets written, in screen order
        n = cov.size
        v = ch.ravel()[cov]
        fg = rgb.reshape(-1, 3)[cov].astype(np.int64)
        bk = bg.reshape(-1, 3)[cov].astype(np.int64)
        fgk = (fg[:, 0] << 16) | (fg[:, 1] << 8) | fg[:, 2]
        bgk = (bk[:, 0] << 16) | (bk[:, 1] << 8) | bk[:, 2]
        # escape sequences only where they change (state carries along the write order, spaces keep the fg)
        mv = np.full(n, "", dtype=object)
        st = np.searchsorted(cov, starts)
        mv[st] = [f"{ESC}[{int(i) // cols + 1};{int(i) % cols + 1}H" for i in starts]
        bgs = np.full(n, "", dtype=object)
        bch = np.flatnonzero(bgk != np.concatenate([[0], bgk[:-1]]))
        if bch.size:
            bgs[bch] = [f"{ESC}[49m" if not k else f"{ESC}[48;2;{r};{g};{b}m"
                        for k, (r, g, b) in zip(bgk[bch].tolist(), bk[bch].tolist())]
        fgs = np.full(n, "", dtype=object)
        nz = np.flatnonzero(v != 0)
        if nz.size:
            k = fgk[nz]
            fc = nz[k != np.concatenate([[-1], k[:-1]])]
            fgs[fc] = [f"{ESC}[38;2;{r};{g};{b}m" for r, g, b in fg[fc].tolist()]
        chars = np.where(v == 0, 32, v).astype("<u4").view("<U1").astype(object)
        return head + "".join((mv + bgs + fgs + chars).tolist()) + tail


def term_size():
    s = shutil.get_terminal_size((100, 40))
    return max(40, s.columns - 1), max(16, s.lines)


def main():
    ap = argparse.ArgumentParser(description="Animated 3D ASCII Christmas tree")
    ap.add_argument("--replay", action="store_true", help="restart the build sequence after it finishes")
    ap.add_argument("--fps", type=int, default=TARGET_FPS)
    ap.add_argument("--seed", type=int, default=1225)
    ap.add_argument("--stats", action="store_true", help="print frame-time statistics when quitting")
    args = ap.parse_args()

    enable_vt()
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    out = sys.stdout
    out.write(ESC + "[?1049h" + ESC + "[?25l" + ESC + "[2J" + ESC + "[H")   # alt screen, hide cursor, home
    out.flush()

    size = term_size()
    scene = Scene(*size, seed=args.seed)
    pres = Presenter()
    t0 = start = time.perf_counter()
    dt_frame = 1.0 / max(1, args.fps)
    next_tick = start
    stamps = []
    try:
        while True:
            now = time.perf_counter()
            if term_size() != size:                              # terminal resized
                size = term_size()
                scene = Scene(*size, seed=args.seed)
                pres.reset()
                out.write(ESC + "[2J")
            clock = now - start                                  # animation = f(elapsed time)
            t = now - t0
            if args.replay and t > T_TOTAL + T_HOLD:
                t0 = now
                t = 0.0
            ch, rgb, bg = scene.render(t, clock)
            out.write(pres.frame(ch, rgb, bg))                   # the single write for this frame
            out.flush()
            stamps.append(now)
            # fixed-rate pacing against absolute deadlines (no drift); busy-wait the last ms
            next_tick += dt_frame
            rem = next_tick - time.perf_counter()
            if rem > 0.002:
                time.sleep(rem - 0.0015)
            while time.perf_counter() < next_tick:
                pass
            if time.perf_counter() - next_tick > 3 * dt_frame:   # fell far behind: resync, don't burst
                next_tick = time.perf_counter()
    except KeyboardInterrupt:
        pass
    finally:                                                    # always restore the terminal
        out.write(ESC + "[0m" + ESC + "[?25h" + ESC + "[?1049l")
        out.flush()
    if args.stats and len(stamps) > 2:
        d = np.diff(stamps) * 1000
        print(f"frames {len(stamps)}  avg {d.mean():.1f} ms ({1000 / d.mean():.1f} fps)  "
              f"min {d.min():.1f}  p95 {np.percentile(d, 95):.1f}  max {d.max():.1f}  std {d.std():.2f}",
              file=sys.stderr)


if __name__ == "__main__":
    main()

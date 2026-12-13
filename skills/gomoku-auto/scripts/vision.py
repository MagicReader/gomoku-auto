"""Generic 15x15 Gomoku board vision module (pure Python + Pillow).

Detects a 15x15 Gomoku board anywhere on screen without app-specific UI coordinates,
classifies each intersection as empty (0), black (1), or white (2) while rejecting
hollow aiming reticles / star points / last-move markers, and detects board occlusion
or five-in-a-row terminal states.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from PIL import Image, ImageDraw

BOARD_SIZE = 15
EMPTY = 0
BLACK = 1
WHITE = 2


@dataclass
class GridGeometry:
    """Detected 15x15 grid geometry in original image pixel coordinates."""

    x0: float
    y0: float
    step_x: float
    step_y: float
    img_w: int
    img_h: int
    confidence: float
    occluded_ratio: float = 0.0
    bg_rgb: tuple[float, float, float] = (200.0, 160.0, 110.0)

    def cell_pixel(self, row: int, col: int) -> tuple[float, float]:
        return (self.x0 + col * self.step_x, self.y0 + row * self.step_y)

    def cell_norm(self, row: int, col: int) -> tuple[float, float]:
        px, py = self.cell_pixel(row, col)
        return (px / self.img_w, py / self.img_h)


@dataclass
class BoardAnalysis:
    """Result of analyzing a single screenshot."""

    found: bool
    board: list[list[int]] = field(
        default_factory=lambda: [[EMPTY] * BOARD_SIZE for _ in range(BOARD_SIZE)]
    )
    geometry: Optional[GridGeometry] = None
    black_count: int = 0
    white_count: int = 0
    winner: int = EMPTY  # 0=none, 1=black, 2=white
    winning_line: list[tuple[int, int]] = field(default_factory=list)
    is_full: bool = False
    is_occluded: bool = False
    reason: str = ""
    reticle_cell: Optional[tuple[int, int]] = None


def _luminance(r: int, g: int, b: int) -> float:
    return 0.299 * r + 0.587 * g + 0.114 * b


def _color_dist(c1: tuple[float, float, float], c2: tuple[float, float, float]) -> float:
    return math.sqrt(
        (c1[0] - c2[0]) ** 2 + (c1[1] - c2[1]) ** 2 + (c1[2] - c2[2]) ** 2
    )


def _saturation(r: int, g: int, b: int) -> float:
    mx = max(r, g, b)
    mn = min(r, g, b)
    return float(mx - mn)


def _smooth_1d(arr: list[float]) -> list[float]:
    n = len(arr)
    if n < 3:
        return list(arr)
    out = [0.0] * n
    out[0] = arr[0] + 0.5 * arr[1]
    out[-1] = arr[-1] + 0.5 * arr[-2]
    for i in range(1, n - 1):
        out[i] = 0.5 * arr[i - 1] + arr[i] + 0.5 * arr[i + 1]
    return out


def _sample_1d(arr: list[float], pos: float) -> float:
    idx = int(round(pos))
    if 0 <= idx < len(arr):
        return arr[idx]
    return 0.0


def _comb_score(profile: list[float], start: float, step: float) -> tuple[float, float]:
    """Evaluate a 15-line periodic comb on a 1D profile.

    Returns (score, coverage_ratio) where coverage_ratio is the fraction of the 15
    lines that exceed a meaningful local threshold, preventing 2 strong UI bars from
    beating a genuine 15-line grid.
    """
    n = len(profile)
    if start < 0 or start + 14 * step >= n - 1:
        return 0.0, 0.0

    vals = []
    for k in range(BOARD_SIZE):
        pos = start + k * step
        i0 = int(pos)
        frac = pos - i0
        v = profile[i0] * (1.0 - frac) + profile[min(n - 1, i0 + 1)] * frac
        vals.append(v)

    # Compute local baseline inside the comb span to penalize flat/noisy regions
    lo = max(0, int(start))
    hi = min(n, int(start + 14 * step) + 1)
    span = profile[lo:hi]
    if not span:
        return 0.0, 0.0
    mean_bg = sum(span) / len(span)

    # Cap individual line contribution so 1-2 ultra-strong borders can't dominate
    sorted_vals = sorted(vals)
    median_v = sorted_vals[BOARD_SIZE // 2]
    cap = max(median_v * 2.2, mean_bg * 2.5, 1.0)
    capped_sum = sum(min(v, cap) for v in vals)

    # Require lines to stand above the span average
    thresh = max(mean_bg * 1.15, 0.8)
    hits = sum(1 for v in vals if v > thresh)
    coverage = hits / BOARD_SIZE

    # Penalize heavily if fewer than 10 of 15 lines stand out
    if hits < 9:
        return 0.0, coverage

    # Bonus for contrast above span mean + strong coverage
    score = (capped_sum - BOARD_SIZE * mean_bg * 0.75) * (0.4 + 0.6 * coverage)
    return max(0.0, score), coverage


def _search_best_comb(
    profile: list[float],
    min_step: float,
    max_step: float,
    coarse_step: float = 0.5,
) -> tuple[float, float, float, float]:
    """Find best (start, step, score, coverage) for 15 evenly spaced lines."""
    n = len(profile)
    smooth = _smooth_1d(profile)

    best_score = -1.0
    best_start = 0.0
    best_step = min_step
    best_cov = 0.0

    step = min_step
    while step <= max_step + 1e-6:
        max_start = n - 1 - 14.0 * step
        if max_start >= 1:
            s_int = 1
            max_s_int = int(max_start)
            while s_int <= max_s_int:
                sc, cov = _comb_score(smooth, float(s_int), step)
                if sc > best_score:
                    best_score = sc
                    best_start = float(s_int)
                    best_step = step
                    best_cov = cov
                s_int += 2
        step += coarse_step

    if best_score <= 0:
        return 0.0, min_step, 0.0, 0.0

    # Medium refinement around best candidate
    c_start, c_step = best_start, best_step
    for ds_i in range(-12, 13):
        st = c_step + ds_i * 0.08
        if st < min_step or st > max_step:
            continue
        for dy_i in range(-8, 9):
            s0 = c_start + dy_i * 0.4
            sc, cov = _comb_score(smooth, s0, st)
            if sc > best_score:
                best_score = sc
                best_start = s0
                best_step = st
                best_cov = cov

    # Fine sub-pixel refinement
    c_start, c_step = best_start, best_step
    for ds_i in range(-8, 9):
        st = c_step + ds_i * 0.015
        if st < min_step or st > max_step:
            continue
        for dy_i in range(-6, 7):
            s0 = c_start + dy_i * 0.1
            sc, cov = _comb_score(smooth, s0, st)
            if sc > best_score:
                best_score = sc
                best_start = s0
                best_step = st
                best_cov = cov

    return best_start, best_step, best_score, best_cov


def _compute_horizontal_profile(
    gray_rows: list[bytes], x_lo: int, x_hi: int, d: int = 3
) -> list[float]:
    """Valley/ridge filter emphasizing thin horizontal grid lines (ignoring wide stones)."""
    h = len(gray_rows)
    prof = [0.0] * h
    span = max(1, x_hi - x_lo)
    stride = 2 if span > 260 else 1
    samples = max(1, len(range(x_lo, x_hi, stride)))

    for y in range(d, h - d):
        r_up = gray_rows[y - d]
        r_mid = gray_rows[y]
        r_dn = gray_rows[y + d]
        acc = 0.0
        for x in range(x_lo, x_hi, stride):
            m = r_mid[x]
            du = r_up[x] - m
            dd = r_dn[x] - m
            # Dark thin line (both neighbors brighter than center)
            if du > 2 and dd > 2:
                v = du if du < dd else dd
                acc += v if v < 45 else 45
            # Light thin line on dark board (both neighbors darker than center)
            elif du < -2 and dd < -2:
                v = -du if -du < -dd else -dd
                acc += v if v < 45 else 45
        prof[y] = acc / samples
    return prof


def _compute_vertical_profile(
    gray_rows: list[bytes], y_lo: int, y_hi: int, w: int, d: int = 3
) -> list[float]:
    """Valley/ridge filter emphasizing thin vertical grid lines (ignoring wide stones)."""
    prof = [0.0] * w
    span = max(1, y_hi - y_lo)
    stride = 2 if span > 260 else 1
    ys = range(max(0, y_lo), min(len(gray_rows), y_hi), stride)
    samples = max(1, len(ys))

    for x in range(d, w - d):
        xl = x - d
        xr = x + d
        acc = 0.0
        for y in ys:
            row = gray_rows[y]
            m = row[x]
            dl = row[xl] - m
            dr = row[xr] - m
            if dl > 2 and dr > 2:
                v = dl if dl < dr else dr
                acc += v if v < 45 else 45
            elif dl < -2 and dr < -2:
                v = -dl if -dl < -dr else -dr
                acc += v if v < 45 else 45
        prof[x] = acc / samples
    return prof


def detect_grid(img: Image.Image) -> Optional[GridGeometry]:
    """Automatically detect a 15x15 Gomoku grid in any screenshot."""
    orig_w, orig_h = img.size
    max_side = max(orig_w, orig_h)
    work_max = 640
    if max_side > work_max:
        scale = work_max / max_side
        w = max(1, int(round(orig_w * scale)))
        h = max(1, int(round(orig_h * scale)))
        work = img.resize((w, h), Image.Resampling.BILINEAR)
    else:
        scale = 1.0
        w, h = orig_w, orig_h
        work = img

    gray = work.convert("L")
    raw = gray.tobytes()
    gray_rows = [raw[y * w : (y + 1) * w] for y in range(h)]

    short_side = min(w, h)
    # A 15x15 board typically spans 55%..99% of the shorter screen dimension
    min_step = short_side * 0.50 / 14.0
    max_step = short_side * 0.99 / 14.0

    # Step 1: Horizontal lines across central 80% width
    x_margin = int(w * 0.08)
    prof_y = _compute_horizontal_profile(gray_rows, x_margin, w - x_margin, d=3)
    y0, step_y, score_y, cov_y = _search_best_comb(prof_y, min_step, max_step)
    if score_y <= 0.5:
        return None

    # Step 2: Vertical lines strictly within the detected vertical board span
    y_lo = max(0, int(y0))
    y_hi = min(h, int(y0 + 14.0 * step_y) + 1)
    prof_x = _compute_vertical_profile(gray_rows, y_lo, y_hi, w, d=3)
    x0, step_x, score_x, cov_x = _search_best_comb(
        prof_x, step_y * 0.94, step_y * 1.06, coarse_step=0.25
    )
    if score_x <= 0.5:
        return None

    # Step 3: Refine horizontal lines strictly inside [x0, x0 + 14*step_x]
    x_lo = max(0, int(x0))
    x_hi = min(w, int(x0 + 14.0 * step_x) + 1)
    prof_y2 = _compute_horizontal_profile(gray_rows, x_lo, x_hi, d=3)
    y0_ref, step_y_ref, score_y2, cov_y2 = _search_best_comb(
        prof_y2, step_x * 0.95, step_x * 1.05, coarse_step=0.2
    )
    if score_y2 > 0.5:
        y0, step_y, score_y, cov_y = y0_ref, step_y_ref, score_y2, cov_y2

    # Sanity check squareness
    aspect_err = abs(step_x - step_y) / max(step_x, step_y)
    if aspect_err > 0.06:
        return None

    # Map back to original pixel coordinates
    inv = 1.0 / scale
    orig_x0 = x0 * inv
    orig_y0 = y0 * inv
    orig_sx = step_x * inv
    orig_sy = step_y * inv

    rgb_img = img.convert("RGB")
    px = rgb_img.load()

    # Estimate interior board median color from central 10x10 squares (safe even if off by 1 cell)
    core_colors: list[tuple[int, int, int]] = []
    for r in range(2, BOARD_SIZE - 3):
        cy = int(round(orig_y0 + (r + 0.5) * orig_sy))
        if cy < 1 or cy >= orig_h - 1:
            continue
        for c in range(2, BOARD_SIZE - 3):
            cx = int(round(orig_x0 + (c + 0.5) * orig_sx))
            if cx < 1 or cx >= orig_w - 1:
                continue
            core_colors.append(px[cx, cy])
    if not core_colors:
        return None
    core_bg = (
        float(sorted(c[0] for c in core_colors)[len(core_colors) // 2]),
        float(sorted(c[1] for c in core_colors)[len(core_colors) // 2]),
        float(sorted(c[2] for c in core_colors)[len(core_colors) // 2]),
    )

    # Boundary-alignment check: prevent ±1 cell shift onto UI chrome outside the board.
    # For a true 15x15 grid, ALL 14x14 square centers (especially top/bottom rows and
    # left/right columns) must lie inside the board surface matching `core_bg`.
    def _strip_match_ratio(cand_x0: float, cand_y0: float) -> tuple[float, float]:
        """Return (all_squares_match, outer_ring_match) against core_bg."""
        all_ok = 0
        all_tot = 0
        edge_ok = 0
        edge_tot = 0
        for r in range(BOARD_SIZE - 1):
            cy = int(round(cand_y0 + (r + 0.5) * orig_sy))
            is_edge_r = r == 0 or r == BOARD_SIZE - 2
            for c in range(BOARD_SIZE - 1):
                cx = int(round(cand_x0 + (c + 0.5) * orig_sx))
                is_edge = is_edge_r or c == 0 or c == BOARD_SIZE - 2
                all_tot += 1
                if is_edge:
                    edge_tot += 1
                if 1 <= cx < orig_w - 1 and 1 <= cy < orig_h - 1:
                    if _color_dist(px[cx, cy], core_bg) < 42.0:
                        all_ok += 1
                        if is_edge:
                            edge_ok += 1
        return all_ok / max(1, all_tot), edge_ok / max(1, edge_tot)

    # Check if ±1 row or ±1 col shift fixes an off-board boundary while preserving comb lines
    smooth_y = _smooth_1d(prof_y2 if score_y2 > 0.5 else prof_y)
    smooth_x = _smooth_1d(prof_x)
    best_align_score = -1e9
    best_dx_c = 0
    best_dy_c = 0
    for dy_c in (-1, 0, 1):
        cand_y0_w = y0 + dy_c * step_y
        if cand_y0_w < 1 or cand_y0_w + 14.0 * step_y >= h - 1:
            continue
        cy_sc, _ = _comb_score(smooth_y, cand_y0_w, step_y)
        for dx_c in (-1, 0, 1):
            cand_x0_w = x0 + dx_c * step_x
            if cand_x0_w < 1 or cand_x0_w + 14.0 * step_x >= w - 1:
                continue
            cx_sc, _ = _comb_score(smooth_x, cand_x0_w, step_x)
            all_m, edge_m = _strip_match_ratio(cand_x0_w * inv, cand_y0_w * inv)
            # Strongly reward outer-ring squares matching the board wood color
            align_score = (cx_sc + cy_sc) * 0.4 + edge_m * 140.0 + all_m * 60.0
            if align_score > best_align_score:
                best_align_score = align_score
                best_dx_c = dx_c
                best_dy_c = dy_c

    if best_dx_c != 0 or best_dy_c != 0:
        x0 += best_dx_c * step_x
        y0 += best_dy_c * step_y
        orig_x0 = x0 * inv
        orig_y0 = y0 * inv

    # Estimate board background & occlusion using the 14x14 square centers
    # (square centers are 0.707*step from all intersections, so always uncovered by stones)
    sq_colors: list[tuple[int, int, int]] = []
    for r in range(BOARD_SIZE - 1):
        cy = int(round(orig_y0 + (r + 0.5) * orig_sy))
        if cy < 1 or cy >= orig_h - 1:
            continue
        for c in range(BOARD_SIZE - 1):
            cx = int(round(orig_x0 + (c + 0.5) * orig_sx))
            if cx < 1 or cx >= orig_w - 1:
                continue
            # 3x3 average at square center to smooth wood grain
            sr = sg = sb = 0
            for dy in (-1, 0, 1):
                for dx in (-1, 0, 1):
                    rr, gg, bb = px[cx + dx, cy + dy]
                    sr += rr
                    sg += gg
                    sb += bb
            sq_colors.append((sr // 9, sg // 9, sb // 9))

    if not sq_colors:
        return None

    med_r = sorted(c[0] for c in sq_colors)[len(sq_colors) // 2]
    med_g = sorted(c[1] for c in sq_colors)[len(sq_colors) // 2]
    med_b = sorted(c[2] for c in sq_colors)[len(sq_colors) // 2]
    bg_rgb = (float(med_r), float(med_g), float(med_b))

    # Measure fraction of square centers deviating significantly from board median color
    deviant = sum(1 for c in sq_colors if _color_dist(c, bg_rgb) > 48.0)
    occluded_ratio = deviant / len(sq_colors)

    # Combined confidence (0..1)
    comb_strength = min(1.0, (score_x + score_y) / 90.0)
    coverage = 0.5 * (cov_x + cov_y)
    confidence = max(0.0, min(1.0, 0.55 * coverage + 0.45 * comb_strength))

    return GridGeometry(
        x0=orig_x0,
        y0=orig_y0,
        step_x=orig_sx,
        step_y=orig_sy,
        img_w=orig_w,
        img_h=orig_h,
        confidence=confidence,
        occluded_ratio=occluded_ratio,
        bg_rgb=bg_rgb,
    )


def _local_background_rgb(
    px, geom: GridGeometry, row: int, col: int
) -> tuple[float, float, float]:
    """Estimate local board background from adjacent square centers (handles lighting gradients)."""
    samples = []
    for dr in (-0.5, 0.5):
        rr = row + dr
        if rr < 0 or rr > BOARD_SIZE - 1:
            continue
        for dc in (-0.5, 0.5):
            cc = col + dc
            if cc < 0 or cc > BOARD_SIZE - 1:
                continue
            cx = int(round(geom.x0 + cc * geom.step_x))
            cy = int(round(geom.y0 + rr * geom.step_y))
            if 1 <= cx < geom.img_w - 1 and 1 <= cy < geom.img_h - 1:
                c = px[cx, cy]
                # Only trust neighbor square if it looks like the board itself
                if _color_dist(c, geom.bg_rgb) < 55.0:
                    samples.append(c)
    if not samples:
        return geom.bg_rgb
    n = len(samples)
    return (
        sum(s[0] for s in samples) / n,
        sum(s[1] for s in samples) / n,
        sum(s[2] for s in samples) / n,
    )


def _classify_cell(
    px, geom: GridGeometry, row: int, col: int
) -> tuple[int, bool]:
    """Classify intersection (row, col) as EMPTY / BLACK / WHITE, and flag aiming reticle.

    Key insight:
    - Real black stones solidly fill BOTH the core and the mid ring (0.16..0.34 * step)
      with dark, low-saturation pixels (even when a red '+' last-move marker sits at center).
    - Real white stones solidly fill the mid ring (0.16..0.34 * step) with bright,
      low-saturation pixels (even when a red '+' last-move marker sits at center).
    - A hollow black aiming reticle has a wood-colored gap in the mid ring (0.16..0.30 * step)
      and a broken dark outer ring (~0.32..0.46 * step), so its mid-ring wood fraction stays high
      and its solid dark fill stays low!
    """
    cx, cy = geom.cell_pixel(row, col)
    step = 0.5 * (geom.step_x + geom.step_y)
    local_bg = _local_background_rgb(px, geom, row, col)
    bg_lum = _luminance(*local_bg)

    r_mid_in = 0.16 * step
    r_mid_out = 0.34 * step
    r_outer_in = 0.34 * step
    r_outer_out = 0.48 * step

    rad_i = max(3, int(math.ceil(r_outer_out)))
    px_stride = max(1, int(step // 28))
    icx = int(round(cx))
    icy = int(round(cy))

    mid_total = 0
    mid_black = 0
    mid_white = 0
    mid_bg = 0

    core_total = 0
    core_black = 0
    core_white = 0

    outer_total = 0
    outer_dark = 0

    # Adaptive luminance thresholds relative to local board background
    black_lum_thr = min(108.0, bg_lum - 42.0)
    # If board is very dark themed, fall back to absolute dark threshold
    if bg_lum < 90.0:
        black_lum_thr = 55.0

    # White stones (including 3D-shaded undersides) are bright/neutral gray-white
    # and distinct from colored wood/slate backgrounds.
    white_lum_thr = max(150.0, min(200.0, bg_lum - 25.0)) if _saturation(
        int(local_bg[0]), int(local_bg[1]), int(local_bg[2])
    ) > 35.0 else max(175.0, min(225.0, bg_lum + 15.0))

    for dy in range(-rad_i, rad_i + 1, px_stride):
        y = icy + dy
        if y < 0 or y >= geom.img_h:
            continue
        for dx in range(-rad_i, rad_i + 1, px_stride):
            x = icx + dx
            if x < 0 or x >= geom.img_w:
                continue
            dist = math.hypot(x - cx, y - cy)
            if dist > r_outer_out:
                continue

            r, g, b = px[x, y]
            lum = _luminance(r, g, b)
            sat = _saturation(r, g, b)
            d_bg = _color_dist((r, g, b), local_bg)

            is_bg = d_bg < 36.0
            # Real black stone pixels: dark AND neutral (not saturated brown/red)
            is_black = (lum < black_lum_thr) and (sat < 48.0) and (d_bg > 38.0)
            # Real white stone pixels: bright/light-gray AND neutral AND distinct from board
            is_white = (
                (lum > white_lum_thr and sat < 36.0 and d_bg > 24.0)
                or (lum > 205.0 and sat < 32.0 and d_bg > 15.0)
            )

            if dist <= r_mid_in:
                core_total += 1
                if is_black:
                    core_black += 1
                if is_white:
                    core_white += 1
            elif dist <= r_mid_out:
                mid_total += 1
                if is_black:
                    mid_black += 1
                if is_white:
                    mid_white += 1
                if is_bg:
                    mid_bg += 1
            else:
                outer_total += 1
                if lum < black_lum_thr and sat < 55.0 and d_bg > 40.0:
                    outer_dark += 1

    if mid_total == 0:
        return EMPTY, False

    mid_black_ratio = mid_black / mid_total
    mid_white_ratio = mid_white / mid_total
    mid_bg_ratio = mid_bg / mid_total
    core_black_ratio = core_black / max(1, core_total)
    core_white_ratio = core_white / max(1, core_total)
    outer_dark_ratio = outer_dark / max(1, outer_total)

    # Solid black stone: mid ring has almost no board background and is predominantly black
    # (tolerant to center last-move markers like red '+' covering up to ~30% of the stone)
    if mid_bg_ratio <= 0.18 and mid_black_ratio >= 0.45 and mid_white_ratio < 0.15:
        return BLACK, False

    # Solid white stone: mid ring has almost no board background and is predominantly white/gray
    if mid_bg_ratio <= 0.18 and mid_white_ratio >= 0.42 and mid_black_ratio < 0.15:
        return WHITE, False

    # Detect aiming reticle (hollow ring: dark core dot + dark outer ring + wood in mid ring)
    is_reticle = (
        mid_bg_ratio >= 0.22
        and outer_dark_ratio >= 0.18
        and (core_black_ratio >= 0.20 or mid_black_ratio >= 0.15)
    )
    return EMPTY, is_reticle


def check_winner(board: list[list[int]]) -> tuple[int, list[tuple[int, int]]]:
    """Check free-style five-in-a-row (>= 5 consecutive stones of same color)."""
    dirs = ((0, 1), (1, 0), (1, 1), (1, -1))
    for r in range(BOARD_SIZE):
        for c in range(BOARD_SIZE):
            color = board[r][c]
            if color == EMPTY:
                continue
            for dr, dc in dirs:
                # Only start from the beginning of a run
                pr, pc = r - dr, c - dc
                if 0 <= pr < BOARD_SIZE and 0 <= pc < BOARD_SIZE and board[pr][pc] == color:
                    continue
                line = [(r, c)]
                nr, nc = r + dr, c + dc
                while (
                    0 <= nr < BOARD_SIZE
                    and 0 <= nc < BOARD_SIZE
                    and board[nr][nc] == color
                ):
                    line.append((nr, nc))
                    nr += dr
                    nc += dc
                if len(line) >= 5:
                    return color, line
    return EMPTY, []


def analyze_image(
    img: Image.Image, cached_geom: Optional[GridGeometry] = None
) -> BoardAnalysis:
    """Analyze a screenshot and extract the 15x15 board state.

    If `cached_geom` is supplied, we still run `detect_grid` to verify the board is
    still visible (not replaced/covered by a popup), falling back to `cached_geom`
    only if sizes match and the detected grid agrees closely.
    """
    geom = detect_grid(img)
    if geom is None:
        return BoardAnalysis(found=False, reason="No 15x15 Gomoku grid detected on screen.")

    if geom.confidence < 0.42:
        return BoardAnalysis(
            found=False,
            geometry=geom,
            reason=f"Grid confidence too low ({geom.confidence:.2f}).",
        )

    is_occluded = geom.occluded_ratio > 0.22
    if is_occluded:
        return BoardAnalysis(
            found=True,
            geometry=geom,
            is_occluded=True,
            reason=f"Board appears occluded by popup/overlay ({geom.occluded_ratio:.0%} squares deviated).",
        )

    # Stabilize against tiny 1px jitter when cached geometry matches closely
    if (
        cached_geom is not None
        and cached_geom.img_w == geom.img_w
        and cached_geom.img_h == geom.img_h
        and abs(cached_geom.x0 - geom.x0) < geom.step_x * 0.25
        and abs(cached_geom.y0 - geom.y0) < geom.step_y * 0.25
        and abs(cached_geom.step_x - geom.step_x) < 1.5
    ):
        geom = GridGeometry(
            x0=cached_geom.x0,
            y0=cached_geom.y0,
            step_x=cached_geom.step_x,
            step_y=cached_geom.step_y,
            img_w=geom.img_w,
            img_h=geom.img_h,
            confidence=geom.confidence,
            occluded_ratio=geom.occluded_ratio,
            bg_rgb=geom.bg_rgb,
        )

    rgb = img.convert("RGB")
    px = rgb.load()

    board = [[EMPTY] * BOARD_SIZE for _ in range(BOARD_SIZE)]
    black_cnt = 0
    white_cnt = 0
    reticle_cell: Optional[tuple[int, int]] = None

    for r in range(BOARD_SIZE):
        for c in range(BOARD_SIZE):
            val, is_ret = _classify_cell(px, geom, r, c)
            board[r][c] = val
            if val == BLACK:
                black_cnt += 1
            elif val == WHITE:
                white_cnt += 1
            elif is_ret:
                reticle_cell = (r, c)

    winner, win_line = check_winner(board)
    is_full = (black_cnt + white_cnt) >= BOARD_SIZE * BOARD_SIZE

    return BoardAnalysis(
        found=True,
        board=board,
        geometry=geom,
        black_count=black_cnt,
        white_count=white_cnt,
        winner=winner,
        winning_line=win_line,
        is_full=is_full,
        is_occluded=False,
        reticle_cell=reticle_cell,
    )


def format_board_ascii(board: list[list[int]], highlight: Optional[tuple[int, int]] = None) -> str:
    cols = "   " + " ".join(f"{chr(65 + c)}" for c in range(BOARD_SIZE))
    lines = [cols]
    for r in range(BOARD_SIZE):
        row_chars = []
        for c in range(BOARD_SIZE):
            if highlight == (r, c):
                row_chars.append("*")
            elif board[r][c] == BLACK:
                row_chars.append("X")
            elif board[r][c] == WHITE:
                row_chars.append("O")
            else:
                row_chars.append(".")
        lines.append(f"{r + 1:2d} " + " ".join(row_chars))
    return "\n".join(lines)


def save_debug_overlay(
    img: Image.Image,
    analysis: BoardAnalysis,
    out_path: str | Path,
    target_move: Optional[tuple[int, int]] = None,
) -> None:
    """Save an annotated image showing detected grid, stones, reticle, and target move."""
    vis = img.convert("RGB").copy()
    draw = ImageDraw.Draw(vis)
    geom = analysis.geometry
    if geom is not None:
        # Draw grid lines
        x_end = geom.x0 + (BOARD_SIZE - 1) * geom.step_x
        y_end = geom.y0 + (BOARD_SIZE - 1) * geom.step_y
        for i in range(BOARD_SIZE):
            gx = geom.x0 + i * geom.step_x
            gy = geom.y0 + i * geom.step_y
            draw.line([(gx, geom.y0), (gx, y_end)], fill=(0, 255, 0), width=1)
            draw.line([(geom.x0, gy), (x_end, gy)], fill=(0, 255, 0), width=1)

        rad = max(3, int(round(0.28 * geom.step_x)))
        for r in range(BOARD_SIZE):
            for c in range(BOARD_SIZE):
                cx, cy = geom.cell_pixel(r, c)
                v = analysis.board[r][c]
                if v == BLACK:
                    draw.ellipse([cx - rad, cy - rad, cx + rad, cy + rad], outline=(255, 60, 60), width=2)
                elif v == WHITE:
                    draw.ellipse([cx - rad, cy - rad, cx + rad, cy + rad], outline=(40, 140, 255), width=2)

        if analysis.reticle_cell is not None:
            rr, cc = analysis.reticle_cell
            cx, cy = geom.cell_pixel(rr, cc)
            draw.rectangle([cx - rad, cy - rad, cx + rad, cy + rad], outline=(255, 220, 0), width=2)

        if target_move is not None:
            tr, tc = target_move
            cx, cy = geom.cell_pixel(tr, tc)
            r2 = max(5, int(round(0.38 * geom.step_x)))
            draw.ellipse([cx - r2, cy - r2, cx + r2, cy + r2], outline=(0, 255, 180), width=3)

    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    vis.save(out_path)

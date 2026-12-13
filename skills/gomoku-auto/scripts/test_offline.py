#!/usr/bin/env python3
"""Self-contained offline regression tests (zero external images or iPhone required)."""

from __future__ import annotations

import sys
import time
from pathlib import Path

from PIL import Image, ImageDraw

SCRIPTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS_DIR))

import engine
import runner
import vision


def _render_synthetic_board(
    stones: dict[tuple[int, int], int],
    bg_color: tuple[int, int, int] = (228, 186, 136),
    line_color: tuple[int, int, int] = (110, 78, 46),
    red_marker: tuple[int, int] | None = None,
    reticle_cell: tuple[int, int] | None = None,
    popup_overlay: bool = False,
) -> Image.Image:
    w, h = 480, 1024
    img = Image.new("RGB", (w, h), (150, 168, 152))
    draw = ImageDraw.Draw(img)

    step = 30
    x0 = 30
    y0 = 300
    x1 = x0 + 14 * step
    y1 = y0 + 14 * step

    # Board frame & interior
    draw.rectangle([x0 - 16, y0 - 16, x1 + 16, y1 + 16], fill=(195, 146, 94), outline=(120, 82, 44), width=3)
    draw.rectangle([x0 - 4, y0 - 4, x1 + 4, y1 + 4], fill=bg_color)

    # 15x15 grid lines
    for i in range(15):
        gx = x0 + i * step
        gy = y0 + i * step
        draw.line([(gx, y0), (gx, y1)], fill=line_color, width=1)
        draw.line([(x0, gy), (x1, gy)], fill=line_color, width=1)

    # Star points
    for sr, sc in ((3, 3), (3, 11), (7, 7), (11, 3), (11, 11)):
        cx, cy = x0 + sc * step, y0 + sr * step
        draw.ellipse([cx - 3, cy - 3, cx + 3, cy + 3], fill=line_color)

    # Stones
    rad = int(step * 0.44)
    for (r, c), color in stones.items():
        cx, cy = x0 + c * step, y0 + r * step
        if color == vision.BLACK:
            draw.ellipse([cx - rad, cy - rad, cx + rad, cy + rad], fill=(28, 28, 30), outline=(12, 12, 14))
        elif color == vision.WHITE:
            draw.ellipse([cx - rad, cy - rad, cx + rad, cy + rad], fill=(238, 240, 244), outline=(180, 185, 192))

    # Red '+' last-move marker
    if red_marker is not None:
        mr, mc = red_marker
        cx, cy = x0 + mc * step, y0 + mr * step
        draw.line([(cx - 6, cy), (cx + 6, cy)], fill=(220, 40, 40), width=2)
        draw.line([(cx, cy - 6), (cx, cy + 6)], fill=(220, 40, 40), width=2)

    # Hollow black aiming reticle (center dot + outer broken ring, wood visible in mid ring)
    if reticle_cell is not None:
        rr, rc = reticle_cell
        cx, cy = x0 + rc * step, y0 + rr * step
        draw.ellipse([cx - 3, cy - 3, cx + 3, cy + 3], fill=(20, 20, 20))
        draw.ellipse([cx - 12, cy - 12, cx + 12, cy + 12], outline=(20, 20, 20), width=3)

    if popup_overlay:
        draw.rectangle([w * 0.12, h * 0.36, w * 0.88, h * 0.64], fill=(248, 248, 248), outline=(180, 180, 180), width=2)

    return img


def run_tests() -> None:
    stones = {
        (3, 7): vision.WHITE,
        (3, 10): vision.WHITE,
        (4, 8): vision.BLACK,
        (4, 9): vision.BLACK,
        (4, 10): vision.WHITE,
        (5, 7): vision.WHITE,
        (5, 8): vision.BLACK,
        (5, 9): vision.BLACK,
        (5, 10): vision.BLACK,
        (6, 7): vision.BLACK,
        (6, 8): vision.BLACK,
        (6, 9): vision.WHITE,
        (6, 10): vision.BLACK,
        (7, 7): vision.BLACK,
        (7, 8): vision.WHITE,
        (8, 6): vision.BLACK,
        (8, 7): vision.WHITE,
        (8, 8): vision.WHITE,
        (9, 5): vision.WHITE,
        (9, 7): vision.WHITE,
    }

    print("[test] 1. Vision on wooden board with red '+' white stone & hollow reticle...")
    im1 = _render_synthetic_board(stones, red_marker=(9, 7), reticle_cell=None)
    im2 = _render_synthetic_board(stones, red_marker=(9, 7), reticle_cell=(9, 8))
    a1 = vision.analyze_image(im1)
    a2 = vision.analyze_image(im2)
    assert a1.found and not a1.is_occluded, a1.reason
    assert a2.found and not a2.is_occluded, a2.reason
    assert a1.black_count == 10 and a1.white_count == 10, f"got {a1.black_count}B/{a1.white_count}W"
    assert a1.board == a2.board, "Reticle must not be classified as a stone!"
    assert a1.board[9][7] == vision.WHITE, "White stone with red '+' must be detected!"
    assert a2.reticle_cell == (9, 8), f"Expected reticle at (9,8), got {a2.reticle_cell}"
    print("  PASS: 10B/10W exact match, red '+' detected, reticle ignored.")

    print("[test] 2. Vision on dark-navy board theme + popup occlusion detection...")
    im_dark = _render_synthetic_board(
        stones, bg_color=(42, 54, 82), line_color=(95, 112, 148), red_marker=(9, 7)
    )
    a_dark = vision.analyze_image(im_dark)
    assert a_dark.found and not a_dark.is_occluded
    assert a_dark.black_count == 10 and a_dark.white_count == 10

    im_pop = _render_synthetic_board(stones, popup_overlay=True)
    a_pop = vision.analyze_image(im_pop)
    assert (not a_pop.found) or a_pop.is_occluded
    print("  PASS: Dark theme exact match & popup occlusion detected.")

    print("[test] 3. Fallback & Rapfi (if installed) engine tests...")
    fb = engine.GomokuEngineManager(turn_time_ms=2000, force_fallback=True)
    fb.start()
    mv_fb = fb.get_best_move(a1.board, vision.BLACK)
    assert a1.board[mv_fb.row][mv_fb.col] == vision.EMPTY
    fb.close()
    print(f"  PASS: Fallback -> {chr(65 + mv_fb.col)}{mv_fb.row + 1} in {mv_fb.elapsed_sec:.2f}s")

    mgr = engine.GomokuEngineManager(turn_time_ms=3000, threads=4)
    started = mgr.start()
    mv = mgr.get_best_move(a1.board, vision.BLACK)
    assert a1.board[mv.row][mv.col] == vision.EMPTY
    # White-to-move alternating BOARD order regression test (win-in-1 at F5 or F10)
    w_board = [[vision.EMPTY] * vision.BOARD_SIZE for _ in range(vision.BOARD_SIZE)]
    for c, r in [(7, 5), (7, 6), (7, 7), (7, 8), (2, 2)]:
        w_board[r][c] = vision.BLACK
    for c, r in [(5, 5), (5, 6), (5, 7), (5, 8)]:
        w_board[r][c] = vision.WHITE
    mv_w = mgr.get_best_move(w_board, vision.WHITE)
    assert (mv_w.col, mv_w.row) in {(5, 4), (5, 9)}, f"Expected F5/F10, got {(mv_w.col, mv_w.row)}"
    mgr.close()
    print(f"  PASS: Primary ({started}) -> {chr(65 + mv.col)}{mv.row + 1}, White win-in-1 -> {chr(65 + mv_w.col)}{mv_w.row + 1}")

    print("[test] 4. Runner CLI, wait-next detection & ios_channel import...")
    args = runner.parse_args(["--dry-run", "--wait-next", "60", "--turn-time", "12"])
    assert args.dry_run and args.wait_next == 60.0 and args.turn_time == 12.0
    last_st = {"signature": runner._board_signature(a1.board), "stones": 20, "status": "win"}
    assert not runner._is_new_game_board(a1, last_st, saw_transition=False)
    empty_an = vision.BoardAnalysis(found=True, black_count=0, white_count=0)
    assert runner._is_new_game_board(empty_an, last_st, saw_transition=False)
    cls = runner._load_ios_session_class()
    assert cls is not None
    print("  PASS: CLI args, --wait-next filter & iOS channel verified.")


if __name__ == "__main__":
    t0 = time.perf_counter()
    run_tests()
    print(f"\nALL OFFLINE TESTS PASSED in {time.perf_counter() - t0:.2f}s!")

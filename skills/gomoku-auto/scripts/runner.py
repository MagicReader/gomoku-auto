#!/usr/bin/env python3
"""Automated iPhone Gomoku player reusing ios27-mcp's PersistentIOS27Session.

Runs a fast local closed loop:
  Screenshot -> Generic 15x15 Vision -> Rapfi (or fallback) AI -> Tap & Verify -> Stop on Endgame.
"""

from __future__ import annotations

import argparse
import asyncio
import io
import json
import sys
import time
from pathlib import Path
from typing import Optional

from PIL import Image

BOT_DIR = Path(__file__).resolve().parent
if str(BOT_DIR) not in sys.path:
    sys.path.insert(0, str(BOT_DIR))

from engine import GomokuEngineManager
from ios_channel import load_session_class
from vision import (
    BLACK,
    BOARD_SIZE,
    EMPTY,
    WHITE,
    BoardAnalysis,
    GridGeometry,
    analyze_image,
    check_winner,
    format_board_ascii,
    save_debug_overlay,
)


def _color_name(color: int) -> str:
    if color == BLACK:
        return "黑棋(Black)"
    if color == WHITE:
        return "白棋(White)"
    return "未知"


def _coord_str(row: int, col: int) -> str:
    return f"{chr(65 + col)}{row + 1}"


def _infer_turn(black_count: int, white_count: int) -> Optional[int]:
    """In standard Gomoku (Black moves first): equal counts -> Black's turn; B == W+1 -> White's turn."""
    diff = black_count - white_count
    if diff == 0:
        return BLACK
    if diff == 1:
        return WHITE
    return None


def _load_ios_session_class():
    return load_session_class()


LAST_STATE_PATH = BOT_DIR / "logs" / "last_game_state.json"


def _board_signature(board: list[list[int]]) -> str:
    return "".join(str(cell) for row in board for cell in row)


def _save_last_game_state(board: Optional[list[list[int]]], status: str) -> None:
    if board is None:
        return
    LAST_STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "signature": _board_signature(board),
        "stones": sum(1 for row in board for cell in row if cell != EMPTY),
        "status": status,
        "timestamp": time.time(),
    }
    LAST_STATE_PATH.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def _load_last_game_state() -> Optional[dict]:
    if not LAST_STATE_PATH.is_file():
        return None
    try:
        data = json.loads(LAST_STATE_PATH.read_text(encoding="utf-8"))
        # Only treat recent end-state (within 30 min) as the previous finished game
        if time.time() - float(data.get("timestamp", 0)) <= 1800:
            return data
    except Exception:
        pass
    return None


def _is_new_game_board(
    analysis: BoardAnalysis,
    last_state: Optional[dict],
    saw_transition: bool,
) -> bool:
    """Return True if `analysis` represents a genuinely playable new game (not the old finished screen)."""
    if not analysis.found or analysis.is_occluded or analysis.winner != EMPTY or analysis.is_full:
        return False

    stones = analysis.black_count + analysis.white_count
    sig = _board_signature(analysis.board)

    # Reject if identical to the last finished board (e.g. post-game review screen with '再来一局')
    if last_state is not None and sig == last_state.get("signature"):
        return False

    # A clean empty board or opening (0..2 stones) that differs from the old end board is always a new game
    if stones <= 2:
        return True

    # Mid-game / puzzle stage: require either a screen transition away from the old board
    # or fewer stones / different layout after a finished game
    if saw_transition:
        return True
    if last_state is not None and stones < int(last_state.get("stones", 0)):
        return True
    return last_state is None


async def _wait_for_next_game(
    session,
    wait_seconds: float,
    poll_interval: float,
) -> tuple[Optional[Image.Image], Optional[BoardAnalysis]]:
    """Poll the iPhone screen until a stable new game board appears, or return (None, None) on timeout."""
    last_state = _load_last_game_state()
    deadline = time.monotonic() + wait_seconds
    saw_transition = False
    stable_sig: Optional[str] = None
    stable_hits = 0

    print(
        f"[bot] 等待下一局开启（最多等待 {wait_seconds:.0f}s，检测到新开局将自动接管）...",
        flush=True,
    )

    while time.monotonic() < deadline:
        img = await _capture_pil(session)
        analysis = analyze_image(img, cached_geom=None)

        if not analysis.found or analysis.is_occluded or analysis.winner != EMPTY or analysis.is_full:
            saw_transition = True
            stable_sig = None
            stable_hits = 0
        else:
            sig = _board_signature(analysis.board)
            if last_state is not None and sig == last_state.get("signature"):
                # Still sitting on the previous game's post-match board
                stable_sig = None
                stable_hits = 0
            elif _is_new_game_board(analysis, last_state, saw_transition):
                if sig == stable_sig:
                    stable_hits += 1
                else:
                    stable_sig = sig
                    stable_hits = 1
                # Require 2 consecutive stable frames (~0.6s) to avoid triggering mid-transition animation
                if stable_hits >= 2:
                    print(
                        f"[bot] 检测到新一局已开启! (黑 {analysis.black_count} / 白 {analysis.white_count})",
                        flush=True,
                    )
                    return img, analysis
            else:
                stable_sig = None
                stable_hits = 0

        rem = deadline - time.monotonic()
        if rem <= 0:
            break
        await asyncio.sleep(min(max(0.4, poll_interval), rem))

    return None, None


async def _capture_pil(session, max_size: int = 1024, quality: int = 92) -> Image.Image:
    jpg_bytes, _, _, _ = await session.take_screenshot(max_size=max_size, quality=quality)
    return Image.open(io.BytesIO(jpg_bytes)).convert("RGB")


async def _execute_move_tap(
    session,
    nx: float,
    ny: float,
    confirm_mode: str,
    confirm_delay: float,
    reticle_already_on_target: bool,
) -> None:
    if confirm_mode == "single_tap" or reticle_already_on_target:
        await session.tap(nx, ny, hold=0.05)
    else:
        # First tap places aiming reticle, second tap confirms placement
        await session.tap(nx, ny, hold=0.05)
        await asyncio.sleep(confirm_delay)
        await session.tap(nx, ny, hold=0.05)


async def run_game(args: argparse.Namespace) -> dict:
    PersistentIOS27Session = _load_ios_session_class()
    session = PersistentIOS27Session(udid=args.udid)
    engine = GomokuEngineManager(
        turn_time_ms=int(args.turn_time * 1000),
        hard_timeout_sec=args.hard_timeout,
        threads=args.threads,
        max_memory_mb=args.max_memory,
        force_fallback=args.fallback,
    )

    log_dir = BOT_DIR / "logs"
    if args.save_debug:
        log_dir.mkdir(parents=True, exist_ok=True)

    summary = {
        "status": "unknown",
        "reason": "",
        "my_color": None,
        "moves_played": 0,
        "elapsed_sec": 0.0,
        "engine": "",
    }
    t_game_start = time.perf_counter()

    try:
        print("[bot] 正在连接 iPhone (复用 ios27-mcp 持久通道)...", flush=True)
        await session.ensure_connected(udid=args.udid)
        disp = await session.get_display_info()
        print(
            f"[bot] 已连接设备 {session.udid} | 分辨率 {int(disp['width'])}x{int(disp['height'])}",
            flush=True,
        )

        engine_name = engine.start()
        summary["engine"] = engine_name
        print(
            f"[bot] AI 引擎已就绪: {engine_name} | 单步思考预算 {args.turn_time:.1f}s (硬上限 {args.hard_timeout:.1f}s) | 落子模式: {args.confirm_mode}",
            flush=True,
        )

        cached_geom: Optional[GridGeometry] = None
        my_color: Optional[int] = None
        if args.color == "black":
            my_color = BLACK
        elif args.color == "white":
            my_color = WHITE

        # Wait for initial board (either immediate takeover or --wait-next watching mode)
        initial_analysis: Optional[BoardAnalysis] = None
        initial_img: Optional[Image.Image] = None
        if args.wait_next > 0:
            initial_img, initial_analysis = await _wait_for_next_game(
                session=session,
                wait_seconds=args.wait_next,
                poll_interval=max(0.6, args.poll_interval),
            )
            if initial_analysis is None or initial_img is None:
                summary["status"] = "wait_timeout"
                summary["reason"] = f"在 {args.wait_next:.0f}s 内未检测到新一局开启。"
                print(f"[bot] {summary['reason']}", flush=True)
                return summary
            cached_geom = initial_analysis.geometry
        else:
            for attempt in range(5):
                img = await _capture_pil(session)
                analysis = analyze_image(img, cached_geom=None)
                if analysis.found and not analysis.is_occluded:
                    initial_analysis = analysis
                    initial_img = img
                    cached_geom = analysis.geometry
                    break
                print(f"[bot] 第 {attempt + 1}/5 次寻找棋盘: {analysis.reason}", flush=True)
                await asyncio.sleep(0.5)

        if initial_analysis is None or initial_img is None or cached_geom is None:
            summary["status"] = "no_board"
            summary["reason"] = "未在当前手机屏幕上检测到有效的 15x15 五子棋盘，请先打开对局界面。"
            print(f"[bot] {summary['reason']}", flush=True)
            return summary

        if args.save_debug:
            save_debug_overlay(initial_img, initial_analysis, log_dir / "00_initial.png")

        # Empty-board safe turn probe for auto color + double_tap:
        # In PvP modes, a fresh 0/0 board may assign us White (waiting for Black's first move).
        # Wait briefly and probe H8 once; if a reticle appears we are Black, otherwise wait for Black's move.
        if (
            my_color is None
            and initial_analysis.black_count == 0
            and initial_analysis.white_count == 0
            and args.confirm_mode == "double_tap"
            and not args.dry_run
        ):
            print("[bot] 检测到空盘，正在确认先手方...", flush=True)
            probe_deadline = time.monotonic() + 35.0
            await asyncio.sleep(1.2)
            while time.monotonic() < probe_deadline:
                probe_img = await _capture_pil(session)
                probe_an = analyze_image(probe_img, cached_geom=cached_geom)
                if not probe_an.found or probe_an.is_occluded:
                    await asyncio.sleep(0.5)
                    continue
                cached_geom = probe_an.geometry
                if probe_an.black_count > 0 or probe_an.white_count > 0:
                    initial_img = probe_img
                    initial_analysis = probe_an
                    break
                # Still 0/0: single-tap H8 to see if our aiming reticle appears
                assert cached_geom is not None
                hx, hy = cached_geom.cell_norm(7, 7)
                await session.tap(hx, hy, hold=0.05)
                await asyncio.sleep(0.4)
                after_img = await _capture_pil(session)
                after_an = analyze_image(after_img, cached_geom=cached_geom)
                if after_an.found and not after_an.is_occluded:
                    if after_an.reticle_cell == (7, 7):
                        # Reticle appeared -> confirmed we are Black!
                        my_color = BLACK
                        initial_img = after_img
                        initial_analysis = after_an
                        break
                    if after_an.black_count > 0 or after_an.white_count > 0:
                        initial_img = after_img
                        initial_analysis = after_an
                        break
                # Neither reticle nor stone appeared -> opponent is Black (still thinking) or intro animation
                await asyncio.sleep(1.0)

        last_valid_board: Optional[list[list[int]]] = initial_analysis.board

        # Infer our color if auto
        color_auto_inferred = my_color is None
        if my_color is None:
            inferred = _infer_turn(initial_analysis.black_count, initial_analysis.white_count)
            if inferred is None:
                # Fallback heuristic if board parity is off by >1
                inferred = BLACK if initial_analysis.black_count <= initial_analysis.white_count else WHITE
                print(
                    f"[bot] 警告: 盘面黑白子数差异常 (黑{initial_analysis.black_count}/白{initial_analysis.white_count})，默认按 {_color_name(inferred)} 接管。",
                    flush=True,
                )
            my_color = inferred

        opp_color = WHITE if my_color == BLACK else BLACK
        summary["my_color"] = _color_name(my_color)
        print(
            f"[bot] 接管成功! 我方执 {_color_name(my_color)} | 当前盘面: 黑 {initial_analysis.black_count} 子, 白 {initial_analysis.white_count} 子"
            + (
                f" | 检测到瞄准框 {_coord_str(*initial_analysis.reticle_cell)}"
                if initial_analysis.reticle_cell
                else ""
            ),
            flush=True,
        )
        print(format_board_ascii(initial_analysis.board), flush=True)

        missing_streak = 0
        last_board_change_ts = time.monotonic()
        last_stone_total = initial_analysis.black_count + initial_analysis.white_count
        waiting_logged = False
        moves_played = 0

        # Reuse initial frame on first iteration
        pending_img: Optional[Image.Image] = initial_img
        pending_analysis: Optional[BoardAnalysis] = initial_analysis

        while True:
            if pending_img is not None and pending_analysis is not None:
                img = pending_img
                analysis = pending_analysis
                pending_img = None
                pending_analysis = None
            else:
                img = await _capture_pil(session)
                analysis = analyze_image(img, cached_geom=cached_geom)

            # 1. Check board visibility / popup occlusion
            if not analysis.found or analysis.is_occluded:
                missing_streak += 1
                if missing_streak >= 3:
                    log_dir.mkdir(parents=True, exist_ok=True)
                    img.save(log_dir / "endgame_last_frame.png")
                    summary["status"] = "ended_overlay"
                    summary["reason"] = f"检测到棋盘消失或出现结算弹窗 ({analysis.reason})，已自动停止。"
                    print(f"[bot] {summary['reason']}", flush=True)
                    break
                await asyncio.sleep(args.poll_interval)
                continue

            missing_streak = 0
            cached_geom = analysis.geometry

            # Guard against transient/glitched frames where stone count suddenly jumps abnormally
            stone_total = analysis.black_count + analysis.white_count
            if abs(stone_total - last_stone_total) > 4:
                print(
                    f"[bot] 警告: 检测到单帧子数异常跳变 ({last_stone_total} -> {stone_total})，忽略本帧并重新采样。",
                    flush=True,
                )
                await asyncio.sleep(0.4)
                continue

            last_valid_board = analysis.board

            # 2. Check terminal board states (5-in-a-row or draw)
            if analysis.winner != EMPTY:
                if analysis.winner == my_color:
                    summary["status"] = "win"
                    summary["reason"] = f"我方 {_color_name(my_color)} 五连获胜!"
                else:
                    summary["status"] = "loss"
                    summary["reason"] = f"对手 {_color_name(opp_color)} 五连获胜。"
                if args.save_debug:
                    save_debug_overlay(img, analysis, log_dir / "endgame_win.png")
                print(f"[bot] 终局: {summary['reason']}", flush=True)
                print(format_board_ascii(analysis.board), flush=True)
                break

            if analysis.is_full:
                summary["status"] = "draw"
                summary["reason"] = "棋盘已满，平局结束。"
                print(f"[bot] 终局: {summary['reason']}", flush=True)
                break

            if stone_total != last_stone_total:
                last_stone_total = stone_total
                last_board_change_ts = time.monotonic()

            # 3. Determine whose turn it is
            turn = _infer_turn(analysis.black_count, analysis.white_count)
            if turn != my_color:
                if not waiting_logged:
                    print(
                        f"[bot] 等待对手落子... (当前黑 {analysis.black_count} / 白 {analysis.white_count})",
                        flush=True,
                    )
                    waiting_logged = True
                if time.monotonic() - last_board_change_ts > args.wait_timeout:
                    summary["status"] = "timeout"
                    summary["reason"] = f"等待对手落子超过 {args.wait_timeout:.0f}s，自动退出。"
                    print(f"[bot] {summary['reason']}", flush=True)
                    break
                await asyncio.sleep(args.poll_interval)
                continue

            waiting_logged = False

            # 4. Our turn! Compute best move in worker thread so asyncio loop stays responsive
            t_move_start = time.perf_counter()
            move = await asyncio.to_thread(engine.get_best_move, analysis.board, my_color)
            geom = analysis.geometry
            assert geom is not None
            nx, ny = geom.cell_norm(move.row, move.col)
            coord = _coord_str(move.row, move.col)

            # Check if this move immediately wins (5-in-a-row)
            sim_board = [list(r) for r in analysis.board]
            sim_board[move.row][move.col] = my_color
            sim_winner, _ = check_winner(sim_board)

            if args.save_debug:
                save_debug_overlay(
                    img,
                    analysis,
                    log_dir / f"move_{moves_played + 1:02d}_{coord}.png",
                    target_move=(move.row, move.col),
                )

            if args.dry_run:
                print(
                    f"[bot][DRY-RUN] 推荐落子 {coord} (row={move.row}, col={move.col}) | "
                    f"思考 {move.elapsed_sec:.2f}s | 归一化坐标 ({nx:.4f}, {ny:.4f}) | {move.info}",
                    flush=True,
                )
                summary["status"] = "dry_run_ok"
                summary["reason"] = f"干跑完成，推荐落子 {coord}。"
                break

            # 5. Execute tap + verify placement (with up to 3 attempts)
            placed = False
            reticle_on_target = analysis.reticle_cell == (move.row, move.col)
            for tap_try in range(1, 4):
                await _execute_move_tap(
                    session=session,
                    nx=nx,
                    ny=ny,
                    confirm_mode=args.confirm_mode,
                    confirm_delay=args.confirm_delay,
                    reticle_already_on_target=reticle_on_target,
                )
                await asyncio.sleep(0.45)

                verify_img = await _capture_pil(session)
                verify_an = analyze_image(verify_img, cached_geom=cached_geom)

                # If our move immediately produced a visible 5-in-a-row win (even if victory UI shifted the board)
                if verify_an.found and not verify_an.is_occluded and verify_an.winner == my_color:
                    placed = True
                    moves_played += 1
                    last_valid_board = verify_an.board
                    summary["status"] = "win"
                    summary["reason"] = f"我方落子 {coord} 达成五连获胜!"
                    print(
                        f"[bot] 第 {moves_played} 手 [OK]: {_color_name(my_color)} 落子 {coord} | "
                        f"思考 {move.elapsed_sec:.2f}s | 总耗时 {time.perf_counter() - t_move_start:.2f}s | {move.info}",
                        flush=True,
                    )
                    print(f"[bot] 终局: {summary['reason']}", flush=True)
                    summary["moves_played"] = moves_played
                    return summary

                # If our move was a 5-in-a-row winner and the victory popup appeared immediately:
                if (not verify_an.found or verify_an.is_occluded) and sim_winner == my_color:
                    placed = True
                    moves_played += 1
                    last_valid_board = sim_board
                    summary["status"] = "win"
                    summary["reason"] = f"我方落子 {coord} 达成五连并触发结算界面，获胜!"
                    print(
                        f"[bot] 第 {moves_played} 手: {_color_name(my_color)} 落子 {coord} | "
                        f"思考 {move.elapsed_sec:.2f}s | 总耗时 {time.perf_counter() - t_move_start:.2f}s | {move.info}",
                        flush=True,
                    )
                    print(f"[bot] 终局: {summary['reason']}", flush=True)
                    summary["moves_played"] = moves_played
                    return summary

                if verify_an.found and not verify_an.is_occluded:
                    placed_val = verify_an.board[move.row][move.col]
                    if placed_val == my_color:
                        placed = True
                        color_auto_inferred = False
                        pending_img = verify_img
                        pending_analysis = verify_an
                        break
                    # Auto-correct color if tapping an empty cell placed the OPPOSITE color stone!
                    if color_auto_inferred and placed_val == opp_color:
                        my_color, opp_color = opp_color, my_color
                        color_auto_inferred = False
                        summary["my_color"] = _color_name(my_color)
                        print(
                            f"[bot] 落子校验发现 {coord} 实际落下的是 {_color_name(my_color)}，已自动修正我方颜色!",
                            flush=True,
                        )
                        placed = True
                        pending_img = verify_img
                        pending_analysis = verify_an
                        break
                    # Auto-correct color if our tap failed AND a new stone of our guessed color appeared elsewhere
                    if color_auto_inferred and placed_val == EMPTY:
                        new_my_elsewhere = any(
                            verify_an.board[r][c] == my_color and analysis.board[r][c] == EMPTY
                            for r in range(BOARD_SIZE)
                            for c in range(BOARD_SIZE)
                            if (r, c) != (move.row, move.col)
                        )
                        if new_my_elsewhere:
                            my_color, opp_color = opp_color, my_color
                            color_auto_inferred = False
                            summary["my_color"] = _color_name(my_color)
                            print(
                                f"[bot] 检测到对手落下了 {_color_name(opp_color)}，已自动修正我方为 {_color_name(my_color)}!",
                                flush=True,
                            )
                            pending_img = verify_img
                            pending_analysis = verify_an
                            break
                    # If first attempt only set the reticle on target, next try only needs 1 tap!
                    reticle_on_target = verify_an.reticle_cell == (move.row, move.col)
                    print(
                        f"[bot] 第 {tap_try}/3 次落子校验未检测到 {coord} 落子"
                        + ("（已瞄准，补点确认）" if reticle_on_target else "（重试点击）"),
                        flush=True,
                    )
                else:
                    # Board occluded on non-winning move: pass to main loop to confirm endgame popup
                    pending_img = verify_img
                    pending_analysis = verify_an
                    placed = True
                    break

            if placed:
                moves_played += 1
                total_step = time.perf_counter() - t_move_start
                print(
                    f"[bot] 第 {moves_played} 手 [OK]: {_color_name(my_color)} 落子 {coord} "
                    f"(row={move.row}, col={move.col}) | 思考 {move.elapsed_sec:.2f}s | 本步总耗时 {total_step:.2f}s | {move.info}",
                    flush=True,
                )
                last_board_change_ts = time.monotonic()
            else:
                print(
                    f"[bot] 本次落子 {coord} 未确认，将按最新盘面重新同步状态。",
                    flush=True,
                )
                await asyncio.sleep(0.4)

            if args.max_moves > 0 and moves_played >= args.max_moves:
                summary["status"] = "max_moves_reached"
                summary["reason"] = f"已达到设定的最大落子数 {args.max_moves}，停止托管。"
                print(f"[bot] {summary['reason']}", flush=True)
                break

        summary["moves_played"] = moves_played
        return summary

    except KeyboardInterrupt:
        summary["status"] = "interrupted"
        summary["reason"] = "用户手动中断。"
        print("\n[bot] 收到中断信号，已安全停止。", flush=True)
        return summary
    finally:
        if summary.get("status") in {"win", "loss", "draw", "ended_overlay", "timeout"}:
            _save_last_game_state(locals().get("last_valid_board"), str(summary.get("status")))
        summary["elapsed_sec"] = round(time.perf_counter() - t_game_start, 2)
        engine.close()
        await session.close()
        print(
            f"[bot] 会话结束 | 状态={summary['status']} | 我方已下 {summary['moves_played']} 手 | 总时长 {summary['elapsed_sec']}s",
            flush=True,
        )


def parse_args(argv: Optional[list[str]] = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="Automated iPhone Gomoku Bot (reusing ios27-mcp persistent channel)"
    )
    p.add_argument(
        "--color",
        choices=["auto", "black", "white"],
        default="auto",
        help="Our stone color (default: auto-infer from current board parity).",
    )
    p.add_argument(
        "--confirm-mode",
        choices=["double_tap", "single_tap"],
        default="double_tap",
        help="double_tap = 1st tap aims reticle, 2nd tap places stone (default); single_tap = direct placement.",
    )
    p.add_argument(
        "--confirm-delay",
        type=float,
        default=0.25,
        help="Delay in seconds between the two taps in double_tap mode (default: 0.25).",
    )
    p.add_argument(
        "--turn-time",
        type=float,
        default=12.0,
        help="Target AI thinking time per move in seconds, 8-15s recommended (default: 12.0).",
    )
    p.add_argument(
        "--hard-timeout",
        type=float,
        default=22.0,
        help="Strict hard timeout per move in seconds, keeping total move < 30s (default: 22.0).",
    )
    p.add_argument(
        "--threads",
        type=int,
        default=4,
        help="CPU threads for Rapfi (default: 4).",
    )
    p.add_argument(
        "--max-memory",
        type=int,
        default=256,
        help="Max transposition table memory in MB for Rapfi (default: 256).",
    )
    p.add_argument(
        "--poll-interval",
        type=float,
        default=0.5,
        help="Seconds between screenshots while waiting for opponent (default: 0.5).",
    )
    p.add_argument(
        "--wait-timeout",
        type=float,
        default=120.0,
        help="Stop if opponent makes no move for this many seconds (default: 120).",
    )
    p.add_argument(
        "--max-moves",
        type=int,
        default=0,
        help="Optional cap on number of moves to play (0 = play until endgame).",
    )
    p.add_argument("--udid", type=str, default=None, help="Optional iPhone UDID.")
    p.add_argument(
        "--fallback",
        action="store_true",
        help="Force pure-Python fallback engine instead of Rapfi.",
    )
    p.add_argument(
        "--dry-run",
        action="store_true",
        help="Analyze current screen and compute best move without tapping the phone.",
    )
    p.add_argument(
        "--save-debug",
        action="store_true",
        help="Save annotated debug overlay images in gomoku_bot/logs/.",
    )
    p.add_argument(
        "--wait-next",
        type=float,
        default=0.0,
        help="Wait up to N seconds for a new game board to start before taking over (0 = immediate).",
    )
    p.add_argument(
        "--json-summary",
        action="store_true",
        help="Print final JSON summary line at exit.",
    )
    return p.parse_args(argv)


def main(argv: Optional[list[str]] = None) -> int:
    args = parse_args(argv)
    summary = asyncio.run(run_game(args))
    if args.json_summary:
        print("SUMMARY_JSON:" + json.dumps(summary, ensure_ascii=False), flush=True)
    status = summary.get("status")
    if status == "wait_timeout":
        return 2
    return 0 if status in {"win", "loss", "draw", "ended_overlay", "dry_run_ok", "max_moves_reached"} else 1


if __name__ == "__main__":
    raise SystemExit(main())

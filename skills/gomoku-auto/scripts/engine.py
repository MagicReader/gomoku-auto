"""Gomoku AI Engine wrapper: Rapfi (Gomocup protocol) + pure-Python tactical fallback.

Supports mid-game takeover via Gomocup BOARD command, incremental TURN updates to
preserve transposition tables across turns, strict wall-clock timeouts (< 30s),
and seamless fallback to a built-in tactical/alpha-beta engine if Rapfi is absent.
"""

from __future__ import annotations

import os
import platform
import queue
import re
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from vision import BLACK, BOARD_SIZE, EMPTY, WHITE

DEFAULT_ENGINE_DIR = Path(__file__).resolve().parent / "engines" / "rapfi"
MOVE_LINE_RE = re.compile(r"^\s*(\d+)\s*,\s*(\d+)\s*$")


@dataclass
class EngineMove:
    row: int
    col: int
    elapsed_sec: float
    engine_name: str
    info: str = ""


def _coord_label(row: int, col: int) -> str:
    return f"{chr(65 + col)}{row + 1}"


def _find_rapfi_binary(engine_dir: Path = DEFAULT_ENGINE_DIR) -> Optional[Path]:
    env_bin = os.environ.get("RAPFI_BINARY")
    if env_bin:
        p = Path(env_bin).expanduser().resolve()
        if p.is_file():
            return p

    if not engine_dir.exists():
        return None

    sys_name = platform.system().lower()
    if sys_name == "windows":
        preferred = [
            "pbrain-rapfi-windows-avx2.exe",
            "pbrain-rapfi-windows-sse.exe",
            "pbrain-rapfi-windows-avxvnni.exe",
            "pbrain-rapfi-windows-avx512.exe",
        ]
        glob_pat = "*rapfi*windows*.exe"
    elif sys_name == "darwin":
        preferred = [
            "pbrain-rapfi-macos-apple-silicon",
            "pbrain-rapfi-macos-intel",
        ]
        glob_pat = "*rapfi*macos*"
    else:
        preferred = [
            "pbrain-rapfi-linux-clang-avx2",
            "pbrain-rapfi-linux-clang-sse",
            "pbrain-rapfi-linux-clang-avxvnni",
            "pbrain-rapfi-linux-clang-avx512",
        ]
        glob_pat = "*rapfi*linux*"

    for name in preferred:
        cand = engine_dir / name
        if cand.is_file():
            return cand
    for cand in sorted(engine_dir.glob(glob_pat)):
        if cand.is_file():
            return cand
    return None


class RapfiEngine:
    """Persistent Gomocup subprocess wrapper for Rapfi."""

    def __init__(
        self,
        binary_path: Optional[Path] = None,
        turn_time_ms: int = 12000,
        hard_timeout_sec: float = 22.0,
        threads: int = 4,
        max_memory_mb: int = 256,
        rule: int = 0,  # 0 = Free-style (无禁手)
    ) -> None:
        self.binary_path = binary_path or _find_rapfi_binary()
        self.turn_time_ms = max(500, min(20000, int(turn_time_ms)))
        self.hard_timeout_sec = max(5.0, min(26.0, float(hard_timeout_sec)))
        self.threads = max(1, int(threads))
        self.max_memory_bytes = max(32, int(max_memory_mb)) * 1024 * 1024
        self.rule = int(rule)

        self._proc: Optional[subprocess.Popen[str]] = None
        self._out_q: queue.Queue[Optional[str]] = queue.Queue()
        self._reader: Optional[threading.Thread] = None
        self._synced_board: Optional[list[list[int]]] = None
        self._my_color: Optional[int] = None

    @property
    def available(self) -> bool:
        return self.binary_path is not None and self.binary_path.is_file()

    def start(self) -> None:
        if not self.available or self.binary_path is None:
            raise FileNotFoundError("Rapfi Windows binary not found.")
        self.close()

        self._out_q = queue.Queue()
        self._proc = subprocess.Popen(
            [str(self.binary_path)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            cwd=str(self.binary_path.parent),
            text=True,
            bufsize=1,
        )

        def _pump() -> None:
            assert self._proc is not None and self._proc.stdout is not None
            try:
                for line in self._proc.stdout:
                    self._out_q.put(line.rstrip("\r\n"))
            finally:
                self._out_q.put(None)

        self._reader = threading.Thread(target=_pump, daemon=True)
        self._reader.start()

        self._send(f"START {BOARD_SIZE}")
        self._wait_for_ok(timeout=10.0)
        self._send(f"INFO rule {self.rule}")
        self._send(f"INFO thread_num {self.threads}")
        self._send(f"INFO max_memory {self.max_memory_bytes}")
        self._send(f"INFO timeout_turn {self.turn_time_ms}")
        self._send("INFO timeout_match 0")
        self._send("INFO time_left 2147483647")
        self._send("INFO game_type 1")
        self._synced_board = None

    def close(self) -> None:
        proc, self._proc = self._proc, None
        self._synced_board = None
        if proc is not None:
            try:
                if proc.poll() is None and proc.stdin is not None:
                    proc.stdin.write("END\n")
                    proc.stdin.flush()
                    proc.wait(timeout=1.5)
            except Exception:
                pass
            if proc.poll() is None:
                try:
                    proc.kill()
                    proc.wait(timeout=1.0)
                except Exception:
                    pass

    def _send(self, line: str) -> None:
        if self._proc is None or self._proc.stdin is None or self._proc.poll() is not None:
            raise RuntimeError("Rapfi process is not running.")
        self._proc.stdin.write(line + "\n")
        self._proc.stdin.flush()

    def _wait_for_ok(self, timeout: float = 10.0) -> None:
        deadline = time.monotonic() + timeout
        while True:
            rem = deadline - time.monotonic()
            if rem <= 0:
                raise TimeoutError("Timed out waiting for Rapfi OK response.")
            try:
                line = self._out_q.get(timeout=min(0.5, rem))
            except queue.Empty:
                continue
            if line is None:
                raise RuntimeError("Rapfi exited unexpectedly during startup.")
            s = line.strip()
            if s.upper().startswith("OK"):
                return
            if s.upper().startswith("ERROR"):
                raise RuntimeError(f"Rapfi startup error: {s}")

    def _read_move(self, timeout: float) -> tuple[int, int, str]:
        deadline = time.monotonic() + timeout
        last_info = ""
        while True:
            rem = deadline - time.monotonic()
            if rem <= 0:
                raise TimeoutError(f"Rapfi exceeded hard timeout ({timeout:.1f}s).")
            try:
                line = self._out_q.get(timeout=min(0.25, rem))
            except queue.Empty:
                continue
            if line is None:
                raise RuntimeError("Rapfi process exited before returning a move.")
            s = line.strip()
            if not s:
                continue
            if s.startswith("MESSAGE") or s.startswith("DEBUG"):
                if "depth" in s.lower() or "ev" in s.lower() or "mate" in s.lower() or "win" in s.lower():
                    last_info = s
                continue
            m = MOVE_LINE_RE.match(s)
            if m:
                col = int(m.group(1))
                row = int(m.group(2))
                return row, col, last_info
            if s.upper().startswith("ERROR"):
                raise RuntimeError(f"Rapfi error: {s}")

    def _diff_single_opp_move(
        self, board: list[list[int]], opp_color: int
    ) -> Optional[tuple[int, int]]:
        if self._synced_board is None:
            return None
        diffs: list[tuple[int, int, int, int]] = []
        for r in range(BOARD_SIZE):
            for c in range(BOARD_SIZE):
                old = self._synced_board[r][c]
                new = board[r][c]
                if old != new:
                    diffs.append((r, c, old, new))
        if len(diffs) == 1:
            r, c, old, new = diffs[0]
            if old == EMPTY and new == opp_color:
                return (r, c)
        return None

    def get_best_move(self, board: list[list[int]], my_color: int) -> EngineMove:
        if self._proc is None or self._proc.poll() is not None:
            self.start()

        opp_color = WHITE if my_color == BLACK else BLACK
        stone_count = sum(1 for r in range(BOARD_SIZE) for c in range(BOARD_SIZE) if board[r][c] != EMPTY)
        t0 = time.perf_counter()

        # Refresh per-turn timeout explicitly
        self._send(f"INFO timeout_turn {self.turn_time_ms}")
        self._send("INFO time_left 2147483647")

        used_incremental = False
        if stone_count == 0:
            self._send("RESTART")
            self._wait_for_ok(timeout=5.0)
            self._send(f"INFO timeout_turn {self.turn_time_ms}")
            self._send("BEGIN")
        elif self._my_color == my_color:
            opp_move = self._diff_single_opp_move(board, opp_color)
            if opp_move is not None:
                orow, ocol = opp_move
                self._send(f"TURN {ocol},{orow}")
                used_incremental = True

        if stone_count > 0 and not used_incremental:
            # Full board sync using Gomocup BOARD protocol:
            # Rapfi interprets BOARD entries as alternating move history (Black first, then White).
            # Always interleave Black, White, Black, White... with field 1=me, 2=opponent.
            blacks: list[tuple[int, int]] = []
            whites: list[tuple[int, int]] = []
            for r in range(BOARD_SIZE):
                for c in range(BOARD_SIZE):
                    v = board[r][c]
                    if v == BLACK:
                        blacks.append((c, r))
                    elif v == WHITE:
                        whites.append((c, r))

            black_field = 1 if my_color == BLACK else 2
            white_field = 1 if my_color == WHITE else 2

            self._send("BOARD")
            n_max = max(len(blacks), len(whites))
            for i in range(n_max):
                if i < len(blacks):
                    bc, br = blacks[i]
                    self._send(f"{bc},{br},{black_field}")
                if i < len(whites):
                    wc, wr = whites[i]
                    self._send(f"{wc},{wr},{white_field}")
            self._send("DONE")

        row, col, info = self._read_move(timeout=self.hard_timeout_sec)
        if not (0 <= row < BOARD_SIZE and 0 <= col < BOARD_SIZE) or board[row][col] != EMPTY:
            raise RuntimeError(f"Rapfi returned illegal/occupied move ({row}, {col}).")

        # Update synced board snapshot with our planned move
        new_synced = [list(r) for r in board]
        new_synced[row][col] = my_color
        self._synced_board = new_synced
        self._my_color = my_color

        return EngineMove(
            row=row,
            col=col,
            elapsed_sec=time.perf_counter() - t0,
            engine_name=self.binary_path.name if self.binary_path else "rapfi",
            info=info,
        )


# ---------------------------------------------------------------------------
# Pure-Python tactical fallback engine (zero external dependencies)
# ---------------------------------------------------------------------------

_DIRS = ((0, 1), (1, 0), (1, 1), (1, -1))


def _line_score_for_move(
    board: list[list[int]], r: int, c: int, color: int
) -> int:
    """Evaluate tactical pattern score created by placing `color` at (r, c)."""
    total = 0
    open_threes = 0
    fours = 0

    for dr, dc in _DIRS:
        # Count contiguous stones on both sides plus immediate open ends & 1-gap extensions
        cnt = 1
        open_ends = 0

        # Forward
        nr, nc = r + dr, c + dc
        while 0 <= nr < BOARD_SIZE and 0 <= nc < BOARD_SIZE and board[nr][nc] == color:
            cnt += 1
            nr += dr
            nc += dc
        f_open = 0 <= nr < BOARD_SIZE and 0 <= nc < BOARD_SIZE and board[nr][nc] == EMPTY
        f_ext = 0
        if f_open:
            open_ends += 1
            er, ec = nr + dr, nc + dc
            while 0 <= er < BOARD_SIZE and 0 <= ec < BOARD_SIZE and board[er][ec] == color:
                f_ext += 1
                er += dr
                ec += dc

        # Backward
        nr, nc = r - dr, c - dc
        while 0 <= nr < BOARD_SIZE and 0 <= nc < BOARD_SIZE and board[nr][nc] == color:
            cnt += 1
            nr -= dr
            nc -= dc
        b_open = 0 <= nr < BOARD_SIZE and 0 <= nc < BOARD_SIZE and board[nr][nc] == EMPTY
        b_ext = 0
        if b_open:
            open_ends += 1
            er, ec = nr - dr, nc - dc
            while 0 <= er < BOARD_SIZE and 0 <= ec < BOARD_SIZE and board[er][ec] == color:
                b_ext += 1
                er -= dr
                ec -= dc

        if cnt >= 5:
            return 10_000_000
        if cnt == 4:
            if open_ends == 2:
                total += 1_000_000
                fours += 2
            elif open_ends == 1:
                total += 45_000
                fours += 1
        elif cnt == 3:
            if open_ends == 2:
                total += 22_000
                open_threes += 1
            elif open_ends == 1:
                total += 2_000
        elif cnt == 2:
            if open_ends == 2:
                total += 1_200
            elif open_ends == 1:
                total += 180
        else:
            if open_ends == 2:
                total += 60

        # Split-four / jump-three threats (e.g. XX.XX or X.XX)
        best_split = cnt + max(f_ext, b_ext)
        if best_split >= 4 and max(f_ext, b_ext) > 0:
            total += 32_000
            fours += 1
        elif best_split == 3 and max(f_ext, b_ext) > 0 and open_ends >= 1:
            total += 9_000
            open_threes += 1

    # Fork bonuses (double-four, four-three, double-three)
    if fours >= 2:
        total += 800_000
    elif fours >= 1 and open_threes >= 1:
        total += 500_000
    elif open_threes >= 2:
        total += 180_000

    return total


def _generate_candidates(board: list[list[int]], radius: int = 2) -> list[tuple[int, int]]:
    has_stones = False
    cands: set[tuple[int, int]] = set()
    for r in range(BOARD_SIZE):
        for c in range(BOARD_SIZE):
            if board[r][c] != EMPTY:
                has_stones = True
                for dr in range(-radius, radius + 1):
                    nr = r + dr
                    if 0 <= nr < BOARD_SIZE:
                        for dc in range(-radius, radius + 1):
                            nc = c + dc
                            if 0 <= nc < BOARD_SIZE and board[nr][nc] == EMPTY:
                                cands.add((nr, nc))
    if not has_stones:
        return [(7, 7)]
    return list(cands)


class FallbackGomokuEngine:
    """Fast pure-Python tactical + alpha-beta fallback Gomoku engine."""

    def __init__(self, time_limit_sec: float = 5.0) -> None:
        self.time_limit_sec = max(1.0, min(18.0, float(time_limit_sec)))

    def close(self) -> None:
        pass

    def _eval_board(self, board: list[list[int]], my_color: int) -> int:
        opp_color = WHITE if my_color == BLACK else BLACK
        cands = _generate_candidates(board, radius=1)
        my_best = 0
        opp_best = 0
        my_sum = 0
        opp_sum = 0
        for r, c in cands:
            ms = _line_score_for_move(board, r, c, my_color)
            os_ = _line_score_for_move(board, r, c, opp_color)
            if ms > my_best:
                my_best = ms
            if os_ > opp_best:
                opp_best = os_
            my_sum += ms
            opp_sum += os_
        return (my_best * 3 + my_sum // 4) - (opp_best * 3 + opp_sum // 4)

    def _ordered_moves(
        self, board: list[list[int]], mover: int, limit: int = 12
    ) -> list[tuple[int, int, int]]:
        other = WHITE if mover == BLACK else BLACK
        scored = []
        for r, c in _generate_candidates(board, radius=2):
            atk = _line_score_for_move(board, r, c, mover)
            dfn = _line_score_for_move(board, r, c, other)
            center_bias = 14 - (abs(r - 7) + abs(c - 7))
            score = max(atk, int(dfn * 0.92)) + (atk + dfn) // 6 + center_bias
            scored.append((score, r, c))
        scored.sort(reverse=True)
        return scored[:limit]

    def get_best_move(self, board: list[list[int]], my_color: int) -> EngineMove:
        t0 = time.perf_counter()
        opp_color = WHITE if my_color == BLACK else BLACK
        cands = _generate_candidates(board, radius=2)
        if len(cands) == 1:
            r, c = cands[0]
            return EngineMove(r, c, time.perf_counter() - t0, "fallback-py", "opening")

        # 1. Immediate winning move
        for r, c in cands:
            if _line_score_for_move(board, r, c, my_color) >= 10_000_000:
                return EngineMove(r, c, time.perf_counter() - t0, "fallback-py", "win-in-1")

        # 2. Immediate block of opponent 5-in-a-row
        urgent_blocks = [
            (r, c)
            for r, c in cands
            if _line_score_for_move(board, r, c, opp_color) >= 10_000_000
        ]
        if urgent_blocks:
            best_b = max(
                urgent_blocks,
                key=lambda p: _line_score_for_move(board, p[0], p[1], my_color),
            )
            return EngineMove(
                best_b[0], best_b[1], time.perf_counter() - t0, "fallback-py", "must-block-4"
            )

        # 3. 3-ply alpha-beta with deadline
        deadline = t0 + self.time_limit_sec
        top_moves = self._ordered_moves(board, my_color, limit=12)
        best_r, best_c = top_moves[0][1], top_moves[0][2]
        best_val = -10**12

        def alphabeta(depth: int, alpha: int, beta: int, maximizing: bool) -> int:
            if time.perf_counter() >= deadline or depth == 0:
                return self._eval_board(board, my_color)
            mover = my_color if maximizing else opp_color
            moves = self._ordered_moves(board, mover, limit=8)
            if not moves:
                return 0
            if maximizing:
                val = -10**12
                for _, mr, mc in moves:
                    if _line_score_for_move(board, mr, mc, my_color) >= 10_000_000:
                        return 50_000_000 + depth
                    board[mr][mc] = my_color
                    val = max(val, alphabeta(depth - 1, alpha, beta, False))
                    board[mr][mc] = EMPTY
                    alpha = max(alpha, val)
                    if alpha >= beta:
                        break
                return val
            else:
                val = 10**12
                for _, mr, mc in moves:
                    if _line_score_for_move(board, mr, mc, opp_color) >= 10_000_000:
                        return -50_000_000 - depth
                    board[mr][mc] = opp_color
                    val = min(val, alphabeta(depth - 1, alpha, beta, True))
                    board[mr][mc] = EMPTY
                    beta = min(beta, val)
                    if alpha >= beta:
                        break
                return val

        alpha = -10**12
        for _, r, c in top_moves:
            if time.perf_counter() >= deadline:
                break
            board[r][c] = my_color
            val = alphabeta(2, alpha, 10**12, False)
            board[r][c] = EMPTY
            if val > best_val:
                best_val = val
                best_r, best_c = r, c
            if val > alpha:
                alpha = val

        return EngineMove(
            row=best_r,
            col=best_c,
            elapsed_sec=time.perf_counter() - t0,
            engine_name="fallback-py",
            info=f"eval={best_val}",
        )


class GomokuEngineManager:
    """Manages Rapfi as primary engine with automatic failover to FallbackGomokuEngine."""

    def __init__(
        self,
        turn_time_ms: int = 12000,
        hard_timeout_sec: float = 22.0,
        threads: int = 4,
        max_memory_mb: int = 256,
        force_fallback: bool = False,
    ) -> None:
        self.rapfi = RapfiEngine(
            turn_time_ms=turn_time_ms,
            hard_timeout_sec=hard_timeout_sec,
            threads=threads,
            max_memory_mb=max_memory_mb,
        )
        self.fallback = FallbackGomokuEngine(time_limit_sec=min(6.0, turn_time_ms / 1000.0))
        self.force_fallback = force_fallback
        self._rapfi_started = False

    def start(self) -> str:
        if not self.force_fallback and self.rapfi.available:
            try:
                self.rapfi.start()
                self._rapfi_started = True
                return f"Rapfi ({self.rapfi.binary_path.name})"
            except Exception as exc:
                print(f"[engine] Rapfi start failed ({exc}); using fallback engine.", flush=True)
        self._rapfi_started = False
        return "FallbackGomokuEngine (pure Python)"

    def get_best_move(self, board: list[list[int]], my_color: int) -> EngineMove:
        if self._rapfi_started:
            try:
                return self.rapfi.get_best_move(board, my_color)
            except Exception as exc:
                print(f"[engine] Rapfi move error ({exc}); retrying once / falling back.", flush=True)
                try:
                    self.rapfi.start()
                    return self.rapfi.get_best_move(board, my_color)
                except Exception as exc2:
                    print(f"[engine] Rapfi retry failed ({exc2}); switching to fallback.", flush=True)
                    self._rapfi_started = False
        return self.fallback.get_best_move(board, my_color)

    def close(self) -> None:
        self.rapfi.close()
        self.fallback.close()

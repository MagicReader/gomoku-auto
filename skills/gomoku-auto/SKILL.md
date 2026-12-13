---
name: gomoku-auto
description: >-
  Take over and autonomously play 15x15 free-style Gomoku games on a USB-connected iPhone.
  After each game finishes and reports the match summary, stays on standby for 1 minute to
  automatically detect and play the next game; if no new game starts within 1 minute, asks
  whether to keep waiting (auto-exits if no reply within 1 minute, or repeats on confirmation).
  Uses a persistent root-free iOS USB channel (pymobiledevice3 / ios27-mcp), generic 15x15
  computer vision (rejects aiming reticles & supports light/dark themes), and the Rapfi NNUE
  engine (<30s per move). Trigger when the user says "take over gomoku", "auto play gomoku",
  "接管五子棋", "自动下五子棋", or invokes `/gomoku-auto`.
---

# iPhone Gomoku Auto-Takeover & Continuous Standby

This skill takes over a live 15x15 free-style Gomoku match on an iPhone connected via USB and plays autonomously until endgame, then continuously waits for the next match in a 1-minute standby / prompt loop.

All scripts live in the `scripts/` directory alongside this `SKILL.md` (referred to below as `<SKILL_DIR>/scripts/`).

## Prerequisites & Channel Safety

1. Ensure Python dependencies are installed (`Pillow`, `pymobiledevice3`) and, for championship-level strength, that Rapfi has been downloaded once via:
   ```bash
   python -u <SKILL_DIR>/scripts/setup_rapfi.py
   ```
   (If Rapfi is not installed yet, the runner automatically falls back to its built-in pure-Python engine, or you may run `setup_rapfi.py` once before the first match.)
2. **Do not call `ios_*` MCP tools (`ios27-mcp`) concurrently** while `runner.py` is running — `runner.py` holds the persistent CoreDevice USB RSD tunnel directly.
3. Only run **one** `runner.py` background process at a time. Before launching a new wait/play task, terminate any existing `runner.py` background task first.

## Continuous Multi-Game State Machine

Follow these three stages strictly so the user gets immediate match reports and seamless multi-game takeover:

### Stage 1: Take Over the Current Game
Launch `runner.py` immediately (do not ask for confirmation or manually screenshot first):

```bash
python -u <SKILL_DIR>/scripts/runner.py --json-summary
```

- Run as a background/long-running command (e.g. notification timeout `180s`). Do not poll in a loop; wait for completion.
- If the user specified a stone color for this match (e.g. "I am White" / "我执白"), pass `--color white` (or `--color black`) **for this match only**. Reset to default `--color auto` in Stage 2 (`--wait-next`) because the next match may swap colors. Preserve general preferences like `--confirm-mode`, `--turn-time`, or `--threads`.

### Stage 2: Game Over -> Send Report -> Auto-Wait 1 Minute for Next Game
When Stage 1 (or a prior Stage 2 game) exits with `win`, `loss`, `draw`, or `ended_overlay`:

1. **In the same turn**, immediately start a 60-second **WAITING** watcher in the background:
   ```bash
   python -u <SKILL_DIR>/scripts/runner.py --wait-next 60 --json-summary
   ```
2. Send a concise match report to the user (result, engine, moves played, elapsed time, key mate sequence). If `status == "ended_overlay"` and the outcome is unclear, inspect `<SKILL_DIR>/scripts/logs/endgame_last_frame.png` first (without calling any `ios_*` MCP tool).
3. Tell the user that hosting remains active on standby for 1 minute and will auto-takeover if they start a new match.
4. Outcomes:
   - **New match starts within 60s**: `runner.py --wait-next 60` seamlessly detects the new board and plays the entire match in the same process, then exits at endgame -> loop back to **Stage 2**.
   - **No new match within 60s**: `runner.py` exits with `status: "wait_timeout"` (exit code `2`) -> proceed to **Stage 3**.

### Stage 3: 1-Minute Idle Prompt (1-Minute Reply Window)
When a **WAITING** task exits with `status: "wait_timeout"`:

1. **In the same turn**, start a 60-second **ASKING** grace-window watcher in the background:
   ```bash
   python -u <SKILL_DIR>/scripts/runner.py --wait-next 60 --json-summary
   ```
2. Ask the user clearly:
   > No new game was detected in the last 1 minute. **Would you like to keep waiting for the next game?**
   > Reply "continue" to wait another 1 minute (starting a new game on your iPhone at any time will also auto-takeover), reply "stop" to exit now, or I will exit automatically if there is no reply within 1 minute.
3. Outcomes:
   - **No user reply and no new game within 60s** (`ASKING` task exits with `wait_timeout`): **Do NOT restart `runner.py`**. Inform the user that hosting has exited cleanly.
   - **User replies affirmatively ("continue" / "继续") within 60s**: Kill the current `ASKING` background task, start a fresh 60-second **WAITING** task (`--wait-next 60`), and confirm you are waiting another 1 minute (repeats Stage 3 if still idle).
   - **User replies negatively ("stop" / "exit" / "退出")**: Kill the current `ASKING` background task and confirm exit.
   - **User starts a new game on iPhone during the 60s window**: The background `ASKING` watcher automatically takes over, finishes the game, and returns to **Stage 2**.

## CLI Reference

| Option | Default | Description |
| :--- | :--- | :--- |
| `--color auto\|black\|white` | `auto` | Stone color (`auto` infers from parity, probes empty 0/0 board, and auto-corrects on Move 1 if reversed) |
| `--confirm-mode double_tap\|single_tap` | `double_tap` | `double_tap` = 1st tap places aiming reticle, 2nd tap places stone; `single_tap` = direct tap |
| `--turn-time <sec>` | `12.0` | Target Rapfi search time per move (8-15s recommended; returns early on forced mate) |
| `--hard-timeout <sec>` | `22.0` | Strict wall-clock cap per move so end-to-end latency stays `< 30s` |
| `--threads <n>` | `4` | CPU threads allocated to Rapfi |
| `--wait-next <sec>` | `0` | Standby wait duration before timing out with `status=wait_timeout` (exit code `2`) |
| `--dry-run --save-debug` | off | Analyze current screen and log recommended move without tapping the device |
| `--fallback` | off | Force built-in pure-Python engine instead of Rapfi |

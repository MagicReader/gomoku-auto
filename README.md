# iOS Gomoku Auto-Takeover Skill (`gomoku-auto`)

An **Agent Skill** and standalone Python automation toolkit that takes over live **15×15 free-style Gomoku (Five-in-a-Row)** games on a USB-connected iPhone and plays autonomously at superhuman strength — with **strict `< 30s` per-move timing**, **generic multi-app computer vision**, and **continuous multi-game standby**.

Designed to follow the cross-agent **Agent Skills** layout (`skills/gomoku-auto/SKILL.md`), so **Antigravity, OpenAI Codex, Claude Code, DeepSeek Harness**, and other coding agents can install and operate it automatically.

---

## Key Features

- **Root-Free High-Speed iOS Control**: Connects over USB using `pymobiledevice3` CoreDevice (`UserspaceRsdTunnel` + DVT `Screenshot` + `IndigoHIDService`) — zero Xcode, zero WebDriverAgent, zero code signing (~50–300 ms per tap/screenshot). Also supports reusing an existing `ios27-mcp` installation via `IOS27_MCP_DIR`.
- **Generic Multi-App 15×15 Vision (`vision.py`)**:
  - Automatically locates any 15×15 Gomoku grid on screen using periodic valley/ridge line projections + board-boundary color validation (no hardcoded app coordinates).
  - Works across light wooden boards, dark-navy/slate themes, and arbitrary iPhone resolutions.
  - Accurately detects stones with last-move markers (e.g., red `+` crosshairs) while explicitly rejecting hollow aiming reticles (瞄准框) and star points.
  - Detects endgame victory/defeat modal overlays via 14×14 square-center color deviation.
- **Championship-Strength AI Engine (`engine.py`)**:
  - Wraps **[Rapfi](https://github.com/dhbloo/rapfi)** (`mix9svq` NNUE + Alpha-Beta + VCT/VCF via Gomocup protocol) with strict alternating `BOARD` sync for mid-game/puzzle takeovers and incremental `TURN` updates to preserve transposition tables.
  - Default **8–15s deep search budget** (`--turn-time 12`, `--hard-timeout 22`), returning in milliseconds once a forced mate (`+M3`..`+M35`) is found.
  - Built-in pure-Python tactical fallback engine if Rapfi is not installed.
- **Smart Turn & Tap Handling (`runner.py`)**:
  - Supports both **double-tap confirm** (1st tap places aiming reticle, 2nd tap places stone) and **single-tap direct placement**.
  - Automatic side detection (`--color auto`): probes empty `0/0` boards safely before Move 1 and auto-corrects stone color if the first tap places the opposite color.
  - Post-tap verification with safe retries.
- **Continuous Standby Loop (`--wait-next 60`)**:
  - After each game ends, immediately reports the match result and stays on standby for **1 minute** to automatically detect and play the next match.
  - If no new match starts within 1 minute, the agent asks whether to keep waiting — auto-exiting cleanly if there is no reply within 1 minute, or waiting another minute on confirmation.

---

## Repository Layout

```text
ios-gomoku-auto-skill/
├── README.md
├── LICENSE
├── requirements.txt
└── skills/
    └── gomoku-auto/
        ├── SKILL.md                  # Cross-agent skill specification & standby state machine
        └── scripts/
            ├── vision.py             # Generic 15x15 grid & stone/reticle/popup detector
            ├── engine.py             # Cross-platform Rapfi (Gomocup) + pure-Python fallback
            ├── ios_channel.py        # Persistent iOS USB RSD channel (or ios27-mcp reuse)
            ├── runner.py             # Autonomous match loop & --wait-next watcher
            ├── setup_rapfi.py        # One-command official Rapfi binary + NNUE downloader
            └── test_offline.py       # Self-contained offline test suite (no iPhone needed)
```

---

## Requirements & Dependencies

### 1. System & Hardware
- **OS**: Windows 10/11, macOS (Apple Silicon / Intel), or Linux.
- **CPU**: Pure CPU only (no GPU required). A 4-core AVX2 CPU (e.g., Intel i5-10310U) runs Rapfi at ~500K–2M nodes/sec using 4 threads and ≤ 256 MB RAM.
- **Python**: Python **3.10+** (tested on Python 3.12).
- **Archive extractor** (for Rapfi `.7z` setup): `tar` (built into Windows 10/11 & macOS), `7z`/`7zz`, or Python package `py7zr`.

### 2. iPhone Prerequisites
- iPhone connected to your computer via **USB cable** (and tapped **Trust This Computer**).
- **iOS Developer Mode** enabled on the iPhone (*Settings → Privacy & Security → Developer Mode*).
- Personalized **Developer Disk Image (DDI)** mounted (run once per iPhone reboot if not already mounted):
  ```bash
  python -m pymobiledevice3 mounter auto-mount
  ```
- On Windows, ensure **Apple Mobile Device Support / iTunes drivers** (`usbmuxd`) are installed so `pymobiledevice3` can see the USB device.

### 3. Python Dependencies
Installed from `requirements.txt`:
- `Pillow>=10.0.0` — fast image processing (zero OpenCV/NumPy dependency required)
- `pymobiledevice3>=4.0.0` — root-free CoreDevice USB tunnel, DVT screenshots, and Indigo HID touch injection

### 4. Optional `ios27-mcp` Integration
This skill works **completely standalone** using its built-in `ios_channel.py`. If you already run a local `ios27-mcp` server, you may optionally point `IOS27_MCP_DIR` to the folder containing `ios27-mcp/server.py` so `runner.py` reuses `PersistentIOS27Session` directly.

> **Important**: Never invoke `ios_*` MCP tools concurrently while `runner.py` is running — both share the same physical USB RSD tunnel.

---

## Manual Installation & Verification

```bash
# 1. Clone the repository
git clone https://github.com/MagicReader/ios-gomoku-auto-skill.git
cd ios-gomoku-auto-skill

# 2. Install Python dependencies
pip install -r requirements.txt

# 3. Download the official Rapfi NNUE engine (~37 MB, Windows/macOS/Linux binaries included)
python skills/gomoku-auto/scripts/setup_rapfi.py

# 4. Run self-contained offline verification tests (no iPhone needed)
python skills/gomoku-auto/scripts/test_offline.py

# 5. Optional: read-only dry-run against a live iPhone game (no taps sent)
python -u skills/gomoku-auto/scripts/runner.py --dry-run --save-debug
```

---

## Standalone CLI Usage

Open any 15×15 free-style Gomoku match on your iPhone, then run:

```bash
# Take over the current match immediately (auto color, double-tap confirm, 12s Rapfi search)
python -u skills/gomoku-auto/scripts/runner.py --json-summary

# Force your stone color for this match (black or white)
python -u skills/gomoku-auto/scripts/runner.py --color white --json-summary

# For apps that place a stone on a single tap (no aiming reticle)
python -u skills/gomoku-auto/scripts/runner.py --confirm-mode single_tap --json-summary

# Faster pacing & lower CPU load (3s/move, 2 threads)
python -u skills/gomoku-auto/scripts/runner.py --turn-time 3 --threads 2 --json-summary

# Wait up to 60 seconds for a new match to start, then auto-takeover and play it
python -u skills/gomoku-auto/scripts/runner.py --wait-next 60 --json-summary
```

### All CLI Options

| Flag | Default | Description |
| :--- | :--- | :--- |
| `--color auto\|black\|white` | `auto` | Stone color (`auto` infers from parity, probes empty `0/0` board, and auto-corrects on Move 1) |
| `--confirm-mode double_tap\|single_tap` | `double_tap` | `double_tap` = aim reticle then confirm; `single_tap` = direct placement |
| `--confirm-delay <sec>` | `0.25` | Pause between the two taps in `double_tap` mode |
| `--turn-time <sec>` | `12.0` | Target Rapfi search budget per move (exits early on forced mate) |
| `--hard-timeout <sec>` | `22.0` | Hard search deadline so total move time stays strictly `< 30s` |
| `--threads <n>` | `4` | CPU threads for Rapfi |
| `--max-memory <MB>` | `256` | Hash table memory cap in MB |
| `--wait-next <sec>` | `0` | Wait up to `N` seconds for a fresh match before returning `status=wait_timeout` (exit code `2`) |
| `--max-moves <n>` | `0` | Stop after playing `N` moves (`0` = play until endgame) |
| `--udid <udid>` | auto | Target iPhone UDID (optional when only one iPhone is plugged in) |
| `--fallback` | off | Force pure-Python fallback engine instead of Rapfi |
| `--dry-run` | off | Analyze current board and print recommended move without tapping |
| `--save-debug` | off | Save annotated grid/stone/target overlays to `scripts/logs/` |
| `--json-summary` | off | Emit `SUMMARY_JSON:{...}` on exit for programmatic agent parsing |

---

## Auto-Installing & Using Across AI Coding Agents

This repository follows the open **Agent Skills** directory standard (`skills/gomoku-auto/SKILL.md` + bundled `scripts/`).

### Option A: Universal One-Line Skill Installer (`skills` CLI)

Works across **Antigravity, Claude Code, Codex, Cursor, Windsurf, OpenCode**, and other compatible agents:

```bash
npx skills add MagicReader/ios-gomoku-auto-skill
```

Then install Python deps & Rapfi once:
```bash
pip install Pillow pymobiledevice3
python ~/.agents/skills/gomoku-auto/scripts/setup_rapfi.py
```

---

### Option B: Zero-Touch Prompt (Let Any Agent Auto-Install Itself)

Paste this prompt into **Codex, Claude Code, DeepSeek Harness, or Antigravity** and let the agent install everything automatically:

> Install the `gomoku-auto` skill from `https://github.com/MagicReader/ios-gomoku-auto-skill`:
> 1. Install `skills/gomoku-auto` into your skill directory (or clone the repo locally).
> 2. Run `pip install -r requirements.txt` and `python skills/gomoku-auto/scripts/setup_rapfi.py`.
> 3. Run `python skills/gomoku-auto/scripts/test_offline.py` to verify vision and Rapfi work.
> 4. Once verified, follow `skills/gomoku-auto/SKILL.md` to take over the Gomoku game currently open on my USB-connected iPhone.

---

### Option C: Per-Agent Setup Details

#### 1. Google Antigravity
- **Workspace install**: copy `skills/gomoku-auto/` into `<your-workspace>/.agents/skills/gomoku-auto/`.
- **Global install**: copy `skills/gomoku-auto/` into `~/.agents/skills/gomoku-auto/` (or run `npx skills add MagicReader/ios-gomoku-auto-skill`).
- **Usage**: Start a game on your iPhone and type `/gomoku-auto`, `"take over gomoku"`, or `"接管五子棋"`. Antigravity automatically manages the background task, sends per-game battle reports, waits 1 minute for the next game, and prompts before auto-exiting.

#### 2. OpenAI Codex CLI
- **Install**:
  ```bash
  git clone https://github.com/MagicReader/ios-gomoku-auto-skill.git /tmp/gomoku-skill
  mkdir -p ~/.codex/skills
  cp -r /tmp/gomoku-skill/skills/gomoku-auto ~/.codex/skills/gomoku-auto
  pip install -r /tmp/gomoku-skill/requirements.txt
  python ~/.codex/skills/gomoku-auto/scripts/setup_rapfi.py
  ```
  *(Codex also discovers workspace skills in `.agents/skills/gomoku-auto/`.)*
- **Usage**: Run `codex` and say: `Use $gomoku-auto to take over my iPhone Gomoku game` (or `接管五子棋`). Make sure Codex has shell execution enabled so it can run `runner.py` and manage the `--wait-next 60` loop.

#### 3. Anthropic Claude Code
- **Install**:
  ```bash
  git clone https://github.com/MagicReader/ios-gomoku-auto-skill.git /tmp/gomoku-skill
  mkdir -p ~/.claude/skills
  cp -r /tmp/gomoku-skill/skills/gomoku-auto ~/.claude/skills/gomoku-auto
  pip install -r /tmp/gomoku-skill/requirements.txt
  python ~/.claude/skills/gomoku-auto/scripts/setup_rapfi.py
  ```
  *(For project-only scope, copy into `.claude/skills/gomoku-auto/`.)*
- **Usage**: In Claude Code, invoke `/gomoku-auto` (or say `"take over gomoku"`). Allow Bash execution for `python -u ~/.claude/skills/gomoku-auto/scripts/runner.py ...`.

#### 4. DeepSeek Harness (and Custom OpenAI/Tool-Use Agent Harnesses)
DeepSeek-powered coding harnesses (such as OpenHands, Aider-style harnesses, Cline, Roo Code, or custom DeepSeek function-calling loops) can load this skill in two ways:
1. **Skill-directory harnesses** (supporting `.agents/skills/` or `.claude/skills/`): copy `skills/gomoku-auto/` into the harness's skills root, install `requirements.txt`, and run `setup_rapfi.py`.
2. **Custom Python / CLI DeepSeek harnesses**:
   - Clone this repo into your agent workspace.
   - Inject `skills/gomoku-auto/SKILL.md` into the agent's system prompt or skill loader, replacing `<SKILL_DIR>` with the absolute path to `skills/gomoku-auto`.
   - Expose a shell execution tool (`run_command` / `bash`) capable of running long-lived commands (timeout ≥ 180s) and parsing stdout `SUMMARY_JSON:{...}` lines.
   - Follow the 3-stage state machine in `SKILL.md`:
     - Run `runner.py --json-summary` -> on exit (`win`/`loss`/`draw`/`ended_overlay`), report result and immediately invoke `runner.py --wait-next 60 --json-summary`.
     - If exit code `2` (`status: "wait_timeout"`), prompt the user while launching one 60s grace-window watcher; if that also returns `wait_timeout` with no user reply, stop.

---

## Troubleshooting

- **`UserspaceRsdTunnel` fails to connect / DDI error**:
  - Unlock your iPhone, tap **Trust** if prompted, verify Developer Mode is enabled, and run:
    ```bash
    python -m pymobiledevice3 mounter auto-mount
    ```
  - Ensure no other process (such as an active `ios27-mcp` tool call) is concurrently holding the USB RSD tunnel.
- **Wrong tap behavior in a different Gomoku app**:
  - If the app places stones on a single click, pass `--confirm-mode single_tap`.
  - If double-tap confirmation fires too quickly before the aiming reticle renders, increase `--confirm-delay 0.35`.
- **Want to verify board recognition before letting it tap**:
  - Run `python -u skills/gomoku-auto/scripts/runner.py --dry-run --save-debug` and inspect `skills/gomoku-auto/scripts/logs/move_01_*.png`.
- **Rapfi binary not found**:
  - Run `python skills/gomoku-auto/scripts/setup_rapfi.py`, or set `RAPFI_BINARY=/path/to/pbrain-rapfi-...` explicitly.

---

## Credits & License

- **Skill & Automation Framework**: MIT License (see [LICENSE](LICENSE)).
- **Rapfi Gomoku Engine**: Downloaded separately from the official [dhbloo/rapfi](https://github.com/dhbloo/rapfi) releases under its own open-source license (GPL-3.0).
- **iOS Device Protocol**: Powered by [pymobiledevice3](https://github.com/doronz88/pymobiledevice3).

# ♟️ gomoku-auto

**An Agent Skill that lets your local AI coding agent take over and win 15×15 Gomoku games on your iPhone — game after game.**

Plug in your iPhone, open any 15×15 Gomoku game, and tell your agent `/gomoku-auto`. It reads the board, calculates moves with a world-champion neural-network engine, taps the screen for you, reports each result, and **immediately stays ready for your next game**.

> [!IMPORTANT]
> **iOS Compatibility**: Powered by Apple's official **CoreDevice** USB services (no jailbreak, no Xcode, no WebDriverAgent). **Verified on iOS 27**, and **theoretically compatible with iOS 17+**.
> Need older iOS (`< 17`) or **Android**? All device control is isolated in a single 5-method adapter — see [Extending to other phones](#-extending-to-other-phones).

---

## 🌟 Why this repo?

| Advantage | Why it matters |
| :--- | :--- |
| ⚡ **Fast integration in local coding agents** | Follows the open **Agent Skills** layout (`skills/gomoku-auto/SKILL.md`). Install in **one command** with `npx skills add` and use immediately in Antigravity, Claude Code, Codex, DeepSeek Harness, Cursor, and more. |
| 💸 **Local closed-loop execution (minimal tokens)** | Vision, Rapfi search, and touch input all run locally in `runner.py` instead of sending screenshots through the LLM every turn — zero context bloat, `< 30s` per move, rock-solid over long matches. |
| 🔁 **Seamless back-to-back games & auto-exit** | After each match, the agent reports the result and **automatically waits for your next game** — just tap *Play Again* on your phone with zero re-prompting. If idle with no new game and no reply, it **automatically exits** and releases the USB channel. |
| 👀 **Generic 15×15 board vision** | Works across different Gomoku apps and themes (wood, dark navy, etc.). Automatically ignores hollow aiming cursors, star points, and last-move markers, and detects endgame popups. |
| 🧠 **Superhuman engine + zero-setup fallback** | Uses **[Rapfi](https://github.com/dhbloo/rapfi)** (`mix9svq` NNUE + VCT/VCF, ~12s deep search / instant on forced mate). Automatically falls back to a built-in pure-Python engine if Rapfi isn't installed yet. |

**Rules supported:** 15×15 free-style Gomoku (5 or more in a row wins, no forbidden moves).

---

## 🚀 Quick Install

Install via the universal **Skills CLI** (works across Antigravity, Claude Code, Codex, Cursor, and other compatible local coding agents):

```bash
# 1. Install the skill into your local coding agent
npx skills add MagicReader/gomoku-auto

# 2. Install Python dependencies
pip install Pillow pymobiledevice3

# 3. Download the official Rapfi NNUE engine (~37 MB, Windows / macOS / Linux)
python -c "import pathlib, subprocess, sys; p = pathlib.Path.home() / '.agents/skills/gomoku-auto/scripts/setup_rapfi.py'; subprocess.run([sys.executable, str(p)], check=True)"
```

> [!TIP]
> If your agent installs skills into a different folder (e.g. `~/.claude/skills/` or `~/.codex/skills/`), simply ask your agent: *"Run `setup_rapfi.py` inside the `gomoku-auto` skill."*

---

## 🎮 Usage

1. Connect your iPhone via USB and open a 15×15 Gomoku match.
2. Tell your agent:

   ```text
   /gomoku-auto
   ```

3. **Continuous multi-game flow**:
   - The bot plays the current match to completion and sends a match report.
   - Without closing the session, it **stays on standby for 1 minute** — start a new game on your phone and it takes over immediately.
   - If **1 minute** passes with no new game, the agent asks if you want to keep waiting.
   - If you **do not reply within 1 minute** (and no new game starts), the program **automatically exits** cleanly; reply *"continue"* to wait another minute.

Optional natural-language instructions when starting:

| You say | Effect |
| :--- | :--- |
| `/gomoku-auto I'm white` | Forces White for the current game (auto-resets to `auto` for the next game) |
| `/gomoku-auto think 3s per move` | Faster pacing (`--turn-time 3`), lower CPU usage |
| `/gomoku-auto single tap app` | Switches from double-tap confirm to single-tap placement (`--confirm-mode single_tap`) |

---

## 📦 Dependencies

### Python packages (`requirements.txt`)

| Package | Role |
| :--- | :--- |
| [`Pillow`](https://pypi.org/project/pillow/) (`>=10.0.0`) | Fast screenshot analysis and 15×15 grid/stone recognition (no OpenCV or NumPy required) |
| [`pymobiledevice3`](https://github.com/doronz88/pymobiledevice3) (`>=4.0.0`) | Root-free CoreDevice USB tunnel (`UserspaceRsdTunnel`), DVT screenshots, and Indigo HID taps |

### External AI Engine

| Component | Role |
| :--- | :--- |
| [Rapfi](https://github.com/dhbloo/rapfi) | Championship Gomocup engine (`mix9svq` NNUE). Downloaded on demand via `setup_rapfi.py` (Windows AVX2/SSE, macOS Apple Silicon, Linux). Pure-Python fallback included if absent. |

### Host & iPhone Prerequisites

| Requirement | Details |
| :--- | :--- |
| **Python** | Python **3.10+** (verified on 3.12) |
| **Hardware** | Pure CPU (no GPU needed). 4+ CPU threads & ~256 MB RAM recommended for Rapfi. |
| **iPhone OS** | **iOS 27 verified** (CoreDevice channel theoretically supports **iOS 17+**) |
| **iPhone Setup** | Enable **Developer Mode** (*Settings → Privacy & Security → Developer Mode*), connect via USB, and trust this computer. |
| **Developer Disk Image** | Mount once per iPhone reboot: `python -m pymobiledevice3 mounter auto-mount` |
| **Windows Only** | Apple USB drivers (`usbmuxd` via iTunes or Apple Devices) |

---

## 🏗️ Skill & Script Architecture

### System Overview

```mermaid
flowchart TD
    User["You: /gomoku-auto"] --> Agent["Local Coding Agent"]
    Agent -->|"reads state machine"| Skill["SKILL.md"]
    Agent -->|"launches"| Runner["runner.py (Game Loop & Standby)"]

    Runner --> Channel["ios_channel.py (Device Adapter)"]
    Runner --> Vision["vision.py (15x15 Board Vision)"]
    Runner --> Engine["engine.py (Engine Manager)"]

    Channel <-->|"CoreDevice USB (iOS 17+ / 27)"| Phone["iPhone"]
    Channel -.->|"optional reuse"| MCP["ios27-mcp (IOS27_MCP_DIR)"]
    Engine <-->|"Gomocup BOARD/TURN"| Rapfi["Rapfi NNUE Engine"]
    Engine -.->|"auto fallback"| Fallback["Built-in Python Engine"]
    Setup["setup_rapfi.py"] -.->|"downloads official release"| Rapfi
```

### Per-Move Execution Loop (< 30s)

```mermaid
sequenceDiagram
    participant R as runner.py
    participant P as iPhone
    participant V as vision.py
    participant E as Rapfi

    R->>P: Capture screenshot (~0.2s)
    P-->>R: Screen image
    R->>V: Detect 15x15 grid, stones, reticles, popups (~0.3s)
    V-->>R: Board state & turn check
    R->>E: Sync BOARD / incremental TURN
    E-->>R: Best move (0.02s–12s, hard cap 22s)
    R->>P: Tap target (double-tap confirm or single-tap)
    R->>P: Verify stone placed & check 5-in-a-row
```

### Continuous Multi-Game Standby & Auto-Exit

```mermaid
flowchart LR
    Play["Play match"] --> End["Game over"]
    End --> Report["Send match report"]
    Report --> Wait["Standby 1 min (--wait-next 60)"]
    Wait -->|"New game detected"| Play
    Wait -->|"1 min idle"| Ask["Agent asks: Keep waiting?"]
    Ask -->|"User says continue"| Wait
    Ask -->|"New game on phone"| Play
    Ask -->|"No reply in 1 min / stop"| Exit["Auto-exit & release USB"]
```

### Skill Directory Structure

```text
skills/gomoku-auto/
├── SKILL.md                  # Agent instructions & continuous standby state machine
└── scripts/
    ├── runner.py             # Main closed loop: watch -> vision -> AI -> tap -> verify -> --wait-next
    ├── vision.py             # Generic 15x15 grid finder, stone/reticle classifier, popup & win detector
    ├── engine.py             # Cross-platform Rapfi (Gomocup) wrapper + pure-Python fallback engine
    ├── ios_channel.py        # Persistent CoreDevice USB channel (or optional ios27-mcp reuse)
    ├── setup_rapfi.py        # One-command official Rapfi binary & NNUE weight installer
    └── test_offline.py       # Self-contained offline test suite (no iPhone required)
```

---

## 🔌 Extending to Older iOS or Android

All device I/O is isolated in [`skills/gomoku-auto/scripts/ios_channel.py`](skills/gomoku-auto/scripts/ios_channel.py). To drive an older iOS device (`< 17`) or an **Android** phone via your own phone-control MCP or CLI (e.g. `adb`, WebDriverAgent, Scrcpy, Appium), implement a session class with these **5 methods**:

| Method | Responsibility |
| :--- | :--- |
| `ensure_connected()` | Establish connection to the phone |
| `get_display_info()` | Return `{"width": int, "height": int}` |
| `take_screenshot(max_size, quality)` | Return `(jpeg_bytes, mime, orig_w, orig_h)` |
| `tap(x, y, hold)` | Tap at normalized `0..1` screen coordinates |
| `close()` | Cleanly release the device connection |

Board detection, Rapfi search, tap verification, and continuous standby all continue working unchanged.

---

## 🧪 Offline Self-Test

Verify vision (wooden & dark themes, aiming reticle rejection, popup detection), Rapfi / fallback engines, and `--wait-next` filtering without plugging in an iPhone:

```bash
python -c "import pathlib, subprocess, sys; p = pathlib.Path.home() / '.agents/skills/gomoku-auto/scripts/test_offline.py'; subprocess.run([sys.executable, str(p)], check=True)"
```

---

## 📄 License

- **Skill & Automation Scripts**: [MIT License](LICENSE)
- **[Rapfi](https://github.com/dhbloo/rapfi)**: GPL-3.0 (downloaded separately via `setup_rapfi.py`)
- **[pymobiledevice3](https://github.com/doronz88/pymobiledevice3)**: GPL-3.0

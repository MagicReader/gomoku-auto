# ♟️ gomoku-auto

**Let your AI agent play Gomoku on your iPhone — and win.**

It reads the board from screenshots, picks moves with the [Rapfi](https://github.com/dhbloo/rapfi) engine, and taps the screen for you.

> [!IMPORTANT]
> **iPhone on iOS 27 only.** Device control uses Apple's native CoreDevice services over USB (the same channel Xcode uses) — no jailbreak, no Xcode, no WebDriverAgent.

---

## 🚀 Install

```bash
npx skills add MagicReader/gomoku-auto
pip install Pillow pymobiledevice3
python ~/.agents/skills/gomoku-auto/scripts/setup_rapfi.py
```

## 🎮 Use

1. Plug in your iPhone and open a Gomoku game.
2. Tell your agent: **`/gomoku-auto`**

That's it. It plays until the game ends, reports the result, then waits for your next game.

---

## 🔌 Older iOS or Android?

Swap in your own phone-control MCP or CLI. The bot only needs five methods from a device:

| Method | What it does |
| :--- | :--- |
| `ensure_connected()` | Connect to the phone |
| `get_display_info()` | Return screen `width` / `height` |
| `take_screenshot()` | Return a screenshot |
| `tap(x, y)` | Tap at normalized `0..1` coordinates |
| `close()` | Disconnect |

Implement these in [`ios_channel.py`](skills/gomoku-auto/scripts/ios_channel.py) and everything else works unchanged.

---

MIT License · Engine by [Rapfi](https://github.com/dhbloo/rapfi) (GPL-3.0)

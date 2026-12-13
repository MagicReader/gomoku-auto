#!/usr/bin/env python3
"""Download and extract the official Rapfi Gomocup engine + NNUE weights.

Fetches the latest `Rapfi-engine.7z` asset from https://github.com/dhbloo/rapfi/releases
and extracts it into `scripts/engines/rapfi/`.
"""

from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import sys
import urllib.request
from pathlib import Path

API_URL = "https://api.github.com/repos/dhbloo/rapfi/releases/latest"
SCRIPTS_DIR = Path(__file__).resolve().parent
ENGINE_ROOT = SCRIPTS_DIR / "engines"
RAPFI_DIR = ENGINE_ROOT / "rapfi"


def _find_extractor() -> tuple[str, list[str]]:
    if shutil.which("tar"):
        return "tar", ["tar", "-xf"]
    if shutil.which("7z"):
        return "7z", ["7z", "x", "-y"]
    if shutil.which("7zz"):
        return "7zz", ["7zz", "x", "-y"]
    return "", []


def main() -> int:
    RAPFI_DIR.mkdir(parents=True, exist_ok=True)
    print(f"[setup_rapfi] Querying latest release from {API_URL} ...", flush=True)

    req = urllib.request.Request(API_URL, headers={"User-Agent": "ios-gomoku-auto-skill"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        rel = json.loads(resp.read().decode("utf-8"))

    tag = rel.get("tag_name", "unknown")
    asset_url = None
    for asset in rel.get("assets", []):
        if asset.get("name") == "Rapfi-engine.7z":
            asset_url = asset.get("browser_download_url")
            break

    if not asset_url:
        print("[setup_rapfi] ERROR: Could not find Rapfi-engine.7z in latest release.", file=sys.stderr)
        return 1

    archive_path = ENGINE_ROOT / "Rapfi-engine.7z"
    print(f"[setup_rapfi] Downloading Rapfi {tag} from {asset_url} ...", flush=True)
    urllib.request.urlretrieve(asset_url, archive_path)
    print(f"[setup_rapfi] Downloaded {archive_path.stat().st_size / (1024 * 1024):.1f} MB.", flush=True)

    kind, base_cmd = _find_extractor()
    if kind == "tar":
        subprocess.run([*base_cmd, str(archive_path), "-C", str(RAPFI_DIR)], check=True)
    elif kind in {"7z", "7zz"}:
        subprocess.run([*base_cmd, f"-o{RAPFI_DIR}", str(archive_path)], check=True)
    else:
        try:
            import py7zr  # type: ignore

            with py7zr.SevenZipFile(archive_path, mode="r") as z:
                z.extractall(path=RAPFI_DIR)
        except ImportError:
            print(
                "[setup_rapfi] ERROR: Neither `tar`, `7z`, nor Python `py7zr` is available to extract .7z.\n"
                "Install 7-Zip or run `pip install py7zr` and re-run setup_rapfi.py.",
                file=sys.stderr,
            )
            return 1

    # Ensure executable permissions on Unix systems
    if os.name != "nt":
        for p in RAPFI_DIR.glob("pbrain-rapfi-*"):
            if not p.name.endswith(".exe"):
                p.chmod(p.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)

    try:
        archive_path.unlink()
    except OSError:
        pass

    print(f"[setup_rapfi] Rapfi {tag} installed successfully to {RAPFI_DIR}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

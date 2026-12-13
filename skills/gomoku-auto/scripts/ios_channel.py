"""Persistent root-free iOS USB channel (screenshots + Indigo HID taps).

Reuses an existing `ios27-mcp` installation if `IOS27_MCP_DIR` is configured,
otherwise provides an identical self-contained `PersistentIOSSession` powered by
`pymobiledevice3` (CoreDevice UserspaceRsdTunnel + DVT Screenshot + Indigo HID).
"""

from __future__ import annotations

import asyncio
import io
import os
import sys
import time
from contextlib import suppress
from pathlib import Path
from typing import Any, Optional

from PIL import Image


def load_session_class():
    """Return PersistentIOS27Session from ios27-mcp if configured, else built-in PersistentIOSSession."""
    mcp_dir = os.environ.get("IOS27_MCP_DIR")
    if mcp_dir:
        p = Path(mcp_dir).expanduser().resolve()
        if (p / "server.py").is_file():
            if str(p) not in sys.path:
                sys.path.insert(0, str(p))
            try:
                from server import PersistentIOS27Session  # type: ignore

                return PersistentIOS27Session
            except Exception:
                pass
    return PersistentIOSSession


class PersistentIOSSession:
    """Maintains a single persistent UserspaceRsdTunnel + CoreDevice/DVT session over USB."""

    def __init__(self, udid: Optional[str] = None) -> None:
        self.udid = udid or os.environ.get("IOS27_UDID") or None
        self._lock = asyncio.Lock()
        self._tunnel: Any = None
        self._rsd: Any = None
        self._hid: Any = None
        self._dvt: Any = None
        self._screenshot_svc: Any = None
        self._screen_size: Optional[tuple[float, float]] = None

    @property
    def connected(self) -> bool:
        return self._tunnel is not None and self._tunnel.rsd is not None and self._rsd is not None

    async def ensure_connected(self, udid: Optional[str] = None) -> Any:
        from pymobiledevice3.remote.userspace_tunnel import UserspaceRsdTunnel

        target = udid or self.udid
        if self.connected and (target is None or target == self.udid):
            return self._rsd

        await self.close()
        t0 = time.perf_counter()
        self.udid = target
        tunnel = UserspaceRsdTunnel(serial=target, autopair=True)
        rsd = await tunnel.aopen()
        self._tunnel = tunnel
        self._rsd = rsd
        self.udid = getattr(rsd, "udid", None) or target
        print(
            f"[ios] Userspace RSD tunnel connected in {time.perf_counter() - t0:.2f}s (udid={self.udid})",
            flush=True,
        )
        return rsd

    async def close(self) -> None:
        for attr in ("_screenshot_svc", "_dvt", "_hid"):
            svc = getattr(self, attr, None)
            setattr(self, attr, None)
            if svc is not None:
                with suppress(Exception):
                    await svc.__aexit__(None, None, None)
        tunnel, self._tunnel = self._tunnel, None
        self._rsd = None
        self._screen_size = None
        if tunnel is not None:
            with suppress(Exception):
                await tunnel.aclose()

    async def _get_hid(self) -> Any:
        from pymobiledevice3.remote.core_device.hid_service import IndigoHIDService

        rsd = await self.ensure_connected()
        if self._hid is None:
            svc = IndigoHIDService(rsd)
            await svc.__aenter__()
            self._hid = svc
        return self._hid

    async def _get_screenshot_svc(self) -> Any:
        from pymobiledevice3.services.dvt.instruments.dvt_provider import DvtProvider
        from pymobiledevice3.services.dvt.instruments.screenshot import Screenshot

        rsd = await self.ensure_connected()
        if self._dvt is None:
            dvt = DvtProvider(rsd)
            await dvt.__aenter__()
            self._dvt = dvt
        if self._screenshot_svc is None:
            sc = Screenshot(self._dvt)
            await sc.__aenter__()
            self._screenshot_svc = sc
        return self._screenshot_svc

    async def _get_screen_size(self) -> tuple[float, float]:
        from pymobiledevice3.remote.core_device.device_info import DeviceInfoService, select_display

        if self._screen_size is None:
            rsd = await self.ensure_connected()
            async with DeviceInfoService(rsd) as info:
                disp = select_display(await info.get_display_info())
            size = disp.get("nativeSize") or disp.get("currentMode", {}).get("size") or [1206.0, 2622.0]
            self._screen_size = (float(size[0]), float(size[1]))
        return self._screen_size

    async def _normalize_xy(self, x: float, y: float) -> tuple[float, float]:
        if x > 1.0 or y > 1.0:
            w, h = await self._get_screen_size()
            x = max(0.0, min(1.0, x / w))
            y = max(0.0, min(1.0, y / h))
        return float(x), float(y)

    async def run_with_retry(self, fn):
        async with self._lock:
            try:
                return await fn()
            except Exception:
                await self.close()
                return await fn()

    async def get_display_info(self) -> dict[str, Any]:
        from pymobiledevice3.remote.core_device.device_info import DeviceInfoService, select_display

        async def _op():
            rsd = await self.ensure_connected()
            async with DeviceInfoService(rsd) as info:
                raw = await info.get_display_info()
            disp = select_display(raw)
            size = disp.get("nativeSize") or [0, 0]
            self._screen_size = (float(size[0]), float(size[1]))
            return {
                "width": size[0],
                "height": size[1],
                "point_scale": disp.get("pointScale"),
            }

        return await self.run_with_retry(_op)

    async def tap(self, x: float, y: float, hold: float = 0.05) -> dict[str, Any]:
        async def _op():
            nx, ny = await self._normalize_xy(x, y)
            hid = await self._get_hid()
            await hid.tap(nx, ny, hold=hold)
            return {"tapped": [round(nx, 4), round(ny, 4)]}

        return await self.run_with_retry(_op)

    async def take_screenshot(
        self,
        max_size: int = 1024,
        quality: int = 92,
        save_path: Optional[str] = None,
    ) -> tuple[bytes, str, int, int]:
        async def _op():
            sc = await self._get_screenshot_svc()
            return await sc.get_screenshot()

        raw_bytes = await self.run_with_retry(_op)
        img = Image.open(io.BytesIO(raw_bytes))
        orig_w, orig_h = img.size

        if save_path:
            p = Path(save_path)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(raw_bytes)

        if max_size and max(img.size) > max_size:
            img.thumbnail((max_size, max_size), Image.Resampling.LANCZOS)

        buf = io.BytesIO()
        img.convert("RGB").save(buf, format="JPEG", quality=quality)
        return buf.getvalue(), "image/jpeg", orig_w, orig_h

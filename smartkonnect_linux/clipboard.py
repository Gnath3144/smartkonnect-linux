"""Bidirectional clipboard synchronization for Wayland (COSMIC/GNOME) and X11."""

from __future__ import annotations

import asyncio
import logging
import os
import shutil
import subprocess
from typing import Awaitable, Callable, Optional

log = logging.getLogger(__name__)


def _is_wayland() -> bool:
    return bool(os.environ.get("WAYLAND_DISPLAY"))


def read_local_clipboard() -> Optional[str]:
    """Read text from the Pop!_OS clipboard."""
    if _is_wayland() and shutil.which("wl-paste"):
        cmd = ["wl-paste", "--no-newline"]
    elif shutil.which("xclip"):
        cmd = ["xclip", "-o", "-selection", "clipboard"]
    else:
        return None
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=2, check=False)
        if proc.returncode == 0:
            return proc.stdout
    except subprocess.TimeoutExpired:
        pass
    return None


def write_local_clipboard(text: str) -> bool:
    """Write text to the Pop!_OS clipboard."""
    if _is_wayland() and shutil.which("wl-copy"):
        cmd = ["wl-copy"]
    elif shutil.which("xclip"):
        cmd = ["xclip", "-i", "-selection", "clipboard"]
    else:
        return False
    try:
        proc = subprocess.run(cmd, input=text, text=True, timeout=2, check=False)
        return proc.returncode == 0
    except subprocess.TimeoutExpired:
        return False


class ClipboardSyncService:
    """Polls local clipboard and broadcasts changes to connected devices."""

    def __init__(self, broadcast_fn: Callable[[dict], Awaitable[None]]) -> None:
        self.broadcast_fn = broadcast_fn
        self._last_text: Optional[str] = None
        self._running = False

    def apply_remote_clipboard(self, text: str, source_device: str) -> bool:
        if not text or text == self._last_text:
            return False
        self._last_text = text
        ok = write_local_clipboard(text)
        log.info("Applied remote clipboard (%d chars) from %s (ok=%s)", len(text), source_device, ok)
        return ok

    async def run(self, poll_interval: float = 0.8) -> None:
        self._running = True
        while self._running:
            text = await asyncio.to_thread(read_local_clipboard)
            if text and text != self._last_text:
                self._last_text = text
                await self.broadcast_fn({"channel": "clipboard", "text": text})
            await asyncio.sleep(poll_interval)

    def stop(self) -> None:
        self._running = False

"""Screen Mirroring, App Streaming, and Extended Display for Pop!_OS."""

from __future__ import annotations

import logging
import shutil
import subprocess
from typing import Dict, Optional

from .models import DeviceInfo

log = logging.getLogger(__name__)


class ScreenShareManager:
    """Manages scrcpy mirror, app-stream, and tablet extended-display sessions."""

    def __init__(self) -> None:
        self._sessions: Dict[str, subprocess.Popen] = {}

    def start_mirror(self, device: DeviceInfo, audio: bool = True, always_on_top: bool = False) -> bool:
        """Mirror the Motorola Phone or Lenovo Tablet screen onto Pop!_OS."""
        self.stop_session(device.device_id)
        if not shutil.which("scrcpy"):
            log.error("scrcpy is not installed.")
            return False

        target = device.adb_serial or (f"{device.ip_address}:5555" if device.ip_address else "")
        if not target:
            return False

        cmd = [
            "scrcpy",
            "-s",
            target,
            "--window-title",
            f"SmartKonnect - {device.name}",
        ]
        if not audio:
            cmd.append("--no-audio")
        if always_on_top:
            cmd.append("--always-on-top")

        proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        self._sessions[device.device_id] = proc
        return True

    def start_app_stream(self, device: DeviceInfo, package_name: str, resolution: str = "1080x1920/320") -> bool:
        """Launch a single Android app in its own virtual display window on Pop!_OS."""
        self.stop_session(f"{device.device_id}:{package_name}")
        if not shutil.which("scrcpy"):
            return False

        target = device.adb_serial or (f"{device.ip_address}:5555" if device.ip_address else "")
        if not target:
            return False

        cmd = [
            "scrcpy",
            "-s",
            target,
            f"--new-display={resolution}",
            f"--start-app={package_name}",
            "--window-title",
            f"{package_name} ({device.name})",
        ]
        proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        self._sessions[f"{device.device_id}:{package_name}"] = proc
        return True

    def stop_session(self, key: str) -> None:
        proc = self._sessions.pop(key, None)
        if proc and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()

    def stop_all(self) -> None:
        for key in list(self._sessions.keys()):
            self.stop_session(key)

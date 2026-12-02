"""Virtual Webcam Bridge: Phone/Tablet camera -> /dev/video10 (v4l2loopback)."""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
from typing import Optional

from .models import DeviceInfo

log = logging.getLogger(__name__)


class VirtualWebcamBridge:
    """Pipes Android camera feed (scrcpy or RTSP) into v4l2loopback (/dev/video10)."""

    def __init__(self, v4l2_device: str = "/dev/video10") -> None:
        self.v4l2_device = v4l2_device
        self._proc: Optional[subprocess.Popen] = None
        self.active_device_id: Optional[str] = None

    @property
    def is_running(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def start_from_device(self, device: DeviceInfo, facing: str = "back", size: str = "1920x1080") -> bool:
        """Start streaming camera from Motorola Phone or Lenovo Tablet to /dev/video10."""
        self.stop()

        if not os.path.exists(self.v4l2_device):
            log.error("Virtual camera device %s missing. Run install-linux-drivers.sh first.", self.v4l2_device)
            return False

        if device.adb_serial and shutil.which("scrcpy"):
            cmd = [
                "scrcpy",
                "-s",
                device.adb_serial,
                "--video-source=camera",
                f"--camera-facing={facing}",
                f"--camera-size={size}",
                f"--v4l2-sink={self.v4l2_device}",
                "--no-playback",
            ]
        elif device.ip_address and shutil.which("ffmpeg"):
            cmd = [
                "ffmpeg",
                "-re",
                "-i",
                f"rtsp://{device.ip_address}:8554/camera",
                "-f",
                "v4l2",
                "-pix_fmt",
                "yuv420p",
                self.v4l2_device,
            ]
        else:
            log.error("Neither scrcpy+ADB nor RTSP+ffmpeg available for %s", device.name)
            return False

        log.info("Starting virtual webcam: %s", " ".join(cmd))
        self._proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        self.active_device_id = device.device_id
        return True

    def stop(self) -> None:
        if self._proc and self._proc.poll() is None:
            self._proc.terminate()
            try:
                self._proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self._proc.kill()
        self._proc = None
        self.active_device_id = None

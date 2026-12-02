"""Desktop notification bridge for Pop!_OS (libnotify / notify-send)."""

from __future__ import annotations

import logging
import shutil
import subprocess

log = logging.getLogger(__name__)


def show_notification(title: str, body: str, app_name: str = "SmartKonnect for Linux") -> bool:
    """Display a native Pop!_OS desktop notification."""
    if shutil.which("notify-send"):
        proc = subprocess.run(
            ["notify-send", "-a", app_name, title, body],
            capture_output=True,
            check=False,
        )
        return proc.returncode == 0
    log.info("[%s] %s: %s", app_name, title, body)
    return False

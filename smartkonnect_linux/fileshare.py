"""Share Hub & Vault file sharing between Pop!_OS, Motorola Phone, and Lenovo Tablet."""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import List

from .models import DeviceInfo

log = logging.getLogger(__name__)


@dataclass
class TransferRecord:
    filename: str
    size_bytes: int
    source_device: str
    target_device: str
    local_path: str
    status: str = "completed"


class FileShareVault:
    """Manages ~/SmartKonnectVault, ADB file push/pull, and LAN HTTP file sharing."""

    def __init__(self, vault_dir: Optional[str] = None) -> None:
        self.vault_dir = Path(vault_dir or os.path.expanduser("~/SmartKonnectVault"))
        self.vault_dir.mkdir(parents=True, exist_ok=True)
        self.history: List[TransferRecord] = []

    def list_vault_files(self) -> List[dict]:
        items = []
        for entry in sorted(self.vault_dir.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True):
            if entry.is_file():
                items.append(
                    {
                        "name": entry.name,
                        "size": entry.stat().st_size,
                        "path": str(entry),
                    }
                )
        return items

    def send_file_to_device(self, local_path: str, device: DeviceInfo) -> TransferRecord:
        src = Path(local_path)
        if not src.exists():
            raise FileNotFoundError(local_path)

        size = src.stat().st_size
        # Copy into local Vault so all paired devices can also fetch via HTTP Share Hub
        vault_copy = self.vault_dir / src.name
        if src.resolve() != vault_copy.resolve():
            shutil.copy2(src, vault_copy)

        status = "staged_in_vault"
        if device.adb_serial and shutil.which("adb"):
            dest = f"/sdcard/Download/SmartKonnect/{src.name}"
            subprocess.run(
                ["adb", "-s", device.adb_serial, "shell", "mkdir", "-p", "/sdcard/Download/SmartKonnect"],
                capture_output=True,
                check=False,
            )
            proc = subprocess.run(
                ["adb", "-s", device.adb_serial, "push", str(src), dest],
                capture_output=True,
                text=True,
                check=False,
            )
            status = "delivered_adb" if proc.returncode == 0 else "staged_in_vault"

        rec = TransferRecord(
            filename=src.name,
            size_bytes=size,
            source_device="Pop!_OS",
            target_device=device.name,
            local_path=str(vault_copy),
            status=status,
        )
        self.history.append(rec)
        return rec

    def save_incoming_bytes(self, filename: str, data: bytes, source_device: str) -> TransferRecord:
        safe_name = os.path.basename(filename) or "received_file"
        dest = self.vault_dir / safe_name
        dest.write_bytes(data)
        rec = TransferRecord(
            filename=safe_name,
            size_bytes=len(data),
            source_device=source_device,
            target_device="Pop!_OS",
            local_path=str(dest),
            status="received",
        )
        self.history.append(rec)
        return rec

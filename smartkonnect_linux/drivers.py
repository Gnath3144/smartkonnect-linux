"""Pop!_OS kernel driver, subsystem, and dependency diagnostics."""

from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import dataclass
from typing import List


@dataclass
class DriverCheckResult:
    name: str
    windows_equivalent: str
    linux_subsystem: str
    ok: bool
    detail: str
    fix_hint: str = ""


def _cmd_exists(cmd: str) -> bool:
    return shutil.which(cmd) is not None


def _module_loaded(mod_name: str) -> bool:
    if os.path.exists("/proc/modules"):
        try:
            with open("/proc/modules", "r", encoding="utf-8") as fh:
                return any(line.split()[0] == mod_name for line in fh if line.strip())
        except OSError:
            return False
    return False


def check_all_drivers() -> List[DriverCheckResult]:
    """Inspect all Pop!_OS driver dependencies mapped from Windows SmartKonnect for Linux."""
    results: List[DriverCheckResult] = []

    # 1. Virtual Camera (RFCamera.sys -> v4l2loopback)
    v4l_dev = os.path.exists("/dev/video10")
    v4l_mod = _module_loaded("v4l2loopback")
    results.append(
        DriverCheckResult(
            name="Virtual Camera",
            windows_equivalent="RFCamera.sys / RFCameraMft0.dll",
            linux_subsystem="v4l2loopback (/dev/video10)",
            ok=v4l_dev or v4l_mod,
            detail="Active (/dev/video10)" if v4l_dev else ("Module loaded" if v4l_mod else "Not loaded"),
            fix_hint="sudo modprobe v4l2loopback devices=1 video_nr=10 card_label='SmartKonnect Virtual Camera' exclusive_caps=1",
        )
    )

    # 2. Virtual HID / Cross Control (lenovoDriverHid.dll / LenovoKbfilter.sys -> uinput)
    uinput_ok = os.path.exists("/dev/uinput") and os.access("/dev/uinput", os.R_OK | os.W_OK)
    results.append(
        DriverCheckResult(
            name="Cross Control HID",
            windows_equivalent="lenovoDriverHid.dll / LenovoKbfilter.sys",
            linux_subsystem="/dev/uinput + evdev",
            ok=uinput_ok,
            detail="Accessible (/dev/uinput)" if uinput_ok else "Missing or permission denied on /dev/uinput",
            fix_hint="sudo modprobe uinput && sudo usermod -aG input $USER",
        )
    )

    # 3. Screen Share & App Stream (lenovoDisplayUmode -> scrcpy + adb)
    scrcpy_ok = _cmd_exists("scrcpy") and _cmd_exists("adb")
    results.append(
        DriverCheckResult(
            name="Screen & App Stream",
            windows_equivalent="lenovoDisplayUmode1_2.dll",
            linux_subsystem="adb + scrcpy + PipeWire",
            ok=scrcpy_ok,
            detail="adb and scrcpy installed" if scrcpy_ok else "Missing adb or scrcpy",
            fix_hint="sudo apt install -y adb scrcpy",
        )
    )

    # 4. Virtual Audio (lenovoDriverAudio.sys -> PipeWire / snd-aloop)
    pw_ok = _cmd_exists("pactl") or _cmd_exists("pw-cli")
    results.append(
        DriverCheckResult(
            name="Audio Routing",
            windows_equivalent="lenovoDriverAudio.sys",
            linux_subsystem="PipeWire / PulseAudio",
            ok=pw_ok,
            detail="PipeWire/PulseAudio CLI available" if pw_ok else "Missing pactl / pw-cli",
            fix_hint="sudo apt install -y pipewire pipewire-pulse wireplumber pulseaudio-utils",
        )
    )

    # 5. Virtual Filesystem / Vault (RFDriveFs2.sys / dokan2.dll -> fuse3 / sshfs)
    fuse_ok = os.path.exists("/dev/fuse") and (_cmd_exists("fusermount3") or _cmd_exists("fusermount"))
    results.append(
        DriverCheckResult(
            name="Vault Virtual Drive",
            windows_equivalent="RFDriveFs2.sys / dokan2.dll",
            linux_subsystem="fuse3 / sshfs",
            ok=fuse_ok,
            detail="FUSE3 ready" if fuse_ok else "FUSE3 not available",
            fix_hint="sudo apt install -y fuse3 sshfs",
        )
    )

    # 6. Clipboard Sync (ClipBoard.dll -> wl-clipboard / xclip)
    clip_ok = _cmd_exists("wl-copy") or _cmd_exists("xclip")
    results.append(
        DriverCheckResult(
            name="Clipboard Sync",
            windows_equivalent="ClipBoard.dll",
            linux_subsystem="wl-clipboard / xclip",
            ok=clip_ok,
            detail="Clipboard bridge ready" if clip_ok else "Install wl-clipboard and xclip",
            fix_hint="sudo apt install -y wl-clipboard xclip",
        )
    )

    # 7. Discovery & Bluetooth (BtHci.exe / ludp.dll -> bluez + avahi-daemon)
    bt_mdns_ok = _cmd_exists("bluetoothctl") and _cmd_exists("avahi-browse")
    results.append(
        DriverCheckResult(
            name="mDNS & Bluetooth",
            windows_equivalent="BtHci.exe / ludp.dll",
            linux_subsystem="bluez + avahi-daemon",
            ok=bt_mdns_ok,
            detail="BlueZ & Avahi available" if bt_mdns_ok else "Missing bluez or avahi-utils",
            fix_hint="sudo apt install -y bluez avahi-daemon avahi-utils",
        )
    )

    return results


def enable_drivers_interactive() -> subprocess.CompletedProcess:
    """Run the bundled Pop!_OS driver installer via pkexec."""
    script = os.path.abspath(
        os.path.join(os.path.dirname(__file__), "..", "scripts", "install-linux-drivers.sh")
    )
    return subprocess.run(["pkexec", "bash", script], check=False)

"""Device discovery via mDNS (zeroconf), ADB (USB/Wi-Fi), and Bluetooth."""

from __future__ import annotations

import logging
import socket
import subprocess
from typing import Callable, Dict, List, Optional

from .models import DeviceInfo, DeviceType, EdgePosition

log = logging.getLogger(__name__)


def classify_device(model_name: str, manufacturer: str = "") -> DeviceType:
    text = f"{manufacturer} {model_name}".lower()
    if "lenovo" in text or "tab" in text or "pad" in text:
        return DeviceType.TABLET_LENOVO
    if "motorola" in text or "moto" in text or "razr" in text or "edge" in text:
        return DeviceType.PHONE_MOTOROLA
    return DeviceType.ANDROID_GENERIC


def discover_adb_devices() -> List[DeviceInfo]:
    """Enumerate connected Android devices via `adb devices -l`."""
    devices: List[DeviceInfo] = []
    try:
        proc = subprocess.run(
            ["adb", "devices", "-l"],
            capture_output=True,
            text=True,
            timeout=4,
            check=False,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return devices

    for line in proc.stdout.splitlines()[1:]:
        line = line.strip()
        if not line or "device" not in line.split():
            continue
        parts = line.split()
        serial = parts[0]
        if parts[1] != "device":
            continue
        model = serial
        for token in parts[2:]:
            if token.startswith("model:"):
                model = token.split(":", 1)[1].replace("_", " ")
        manufacturer = _adb_getprop(serial, "ro.product.manufacturer")
        dtype = classify_device(model, manufacturer)
        default_edge = (
            EdgePosition.LEFT
            if dtype == DeviceType.PHONE_MOTOROLA
            else EdgePosition.RIGHT if dtype == DeviceType.TABLET_LENOVO else EdgePosition.NONE
        )
        devices.append(
            DeviceInfo(
                device_id=f"adb:{serial}",
                name=model,
                device_type=dtype,
                adb_serial=serial,
                edge=default_edge,
                connected=True,
            )
        )
    return devices


def discover_usb_devices() -> List[DeviceInfo]:
    """Discover USB-connected Lenovo (17ef) and Motorola (22b8) devices via sysfs without ADB."""
    import pathlib

    usb_root = pathlib.Path("/sys/bus/usb/devices")
    if not usb_root.exists():
        return []

    devices: List[DeviceInfo] = []
    seen_serials: set[str] = set()
    for dev_dir in usb_root.iterdir():
        vendor_file = dev_dir / "idVendor"
        if not vendor_file.is_file():
            continue
        try:
            vendor = vendor_file.read_text(errors="ignore").strip().lower()
        except OSError:
            continue
        if vendor not in ("17ef", "22b8"):
            continue

        try:
            product = (dev_dir / "product").read_text(errors="ignore").strip()
        except OSError:
            product = "Lenovo Device" if vendor == "17ef" else "Motorola Device"
        try:
            serial = (dev_dir / "serial").read_text(errors="ignore").strip()
        except OSError:
            serial = dev_dir.name

        if not serial or serial in seen_serials:
            continue
        seen_serials.add(serial)

        manufacturer = "Lenovo" if vendor == "17ef" else "Motorola"
        dtype = classify_device(product, manufacturer)
        default_edge = EdgePosition.RIGHT if dtype == DeviceType.TABLET_LENOVO else EdgePosition.LEFT
        devices.append(
            DeviceInfo(
                device_id=f"usb-{serial}",
                name=product or manufacturer,
                device_type=dtype,
                adb_serial=serial,
                edge=default_edge,
                connected=True,
            )
        )
    return devices


def discover_all_devices() -> List[DeviceInfo]:
    """Merge ADB-discovered and non-ADB USB-discovered devices, deduplicating by serial."""
    merged: List[DeviceInfo] = []
    seen_serials: set[str] = set()
    for dev in discover_adb_devices() + discover_usb_devices():
        key = dev.adb_serial or dev.device_id
        if key in seen_serials:
            continue
        seen_serials.add(key)
        merged.append(dev)
    return merged


def _adb_getprop(serial: str, prop: str) -> str:
    try:
        proc = subprocess.run(
            ["adb", "-s", serial, "shell", "getprop", prop],
            capture_output=True,
            text=True,
            timeout=2,
            check=False,
        )
        return proc.stdout.strip()
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return ""


class MdnsAdvertiser:
    """Advertise Pop!_OS SmartKonnect for Linux hub over mDNS (_smartkonnect._tcp.local.)."""

    def __init__(self, port: int = 8765, host_name: Optional[str] = None) -> None:
        self.port = port
        self.host_name = host_name or socket.gethostname()
        self._zeroconf = None
        self._info = None

    def start(self) -> None:
        try:
            from zeroconf import ServiceInfo, Zeroconf
        except ImportError:
            log.warning("python3-zeroconf not installed; mDNS advertisement disabled.")
            return

        ip = self._local_ip()
        self._zeroconf = Zeroconf()
        self._info = ServiceInfo(
            "_smartkonnect._tcp.local.",
            f"{self.host_name}._smartkonnect._tcp.local.",
            addresses=[socket.inet_aton(ip)],
            port=self.port,
            properties={
                "platform": "popos-linux",
                "version": "1.0.0",
                "crosscontrol": "1",
                "webcam": "1",
                "clipboard": "1",
                "vault": "1",
            },
        )
        try:
            self._zeroconf.register_service(self._info)
            log.info("mDNS service advertised at %s:%s", ip, self.port)
        except Exception as exc:
            log.warning("mDNS registration failed: %s", exc)

    def stop(self) -> None:
        if self._zeroconf and self._info:
            try:
                self._zeroconf.unregister_service(self._info)
            except Exception:
                pass
            self._zeroconf.close()
            self._zeroconf = None

    @staticmethod
    def _local_ip() -> str:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.connect(("8.8.8.8", 80))
            return sock.getsockname()[0]
        except OSError:
            return "127.0.0.1"
        finally:
            sock.close()

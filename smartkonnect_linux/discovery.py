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


def discover_mdns_devices(timeout_sec: int = 2) -> List[DeviceInfo]:
    """Discover Motorola/Lenovo devices advertising _readyformdns._tcp over Wi-Fi."""
    try:
        proc = subprocess.run(
            ["avahi-browse", "-r", "-t", "-p", "_readyformdns._tcp"],
            capture_output=True,
            text=True,
            timeout=timeout_sec + 2,
            check=False,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return []

    devices: List[DeviceInfo] = []
    seen_names: set[str] = set()
    for line in proc.stdout.splitlines():
        if not line.startswith("=;"):
            continue
        parts = line.split(";")
        if len(parts) < 10:
            continue
        proto, ip_addr, port_str, txt_raw = parts[2], parts[7], parts[8], parts[9]
        if proto != "IPv4" or ip_addr.startswith("127."):
            continue

        txt: dict[str, str] = {}
        for token in txt_raw.split('" "'):
            token = token.strip().strip('"')
            if "=" in token:
                k, v = token.split("=", 1)
                txt[k] = v

        # Skip local PC advertisements (type=4, os=6)
        if txt.get("type") == "4" or txt.get("os") == "6":
            continue

        dev_name = txt.get("deviceName") or parts[3]
        if not dev_name or dev_name in seen_names:
            continue
        seen_names.add(dev_name)

        is_tablet = txt.get("type") == "2" or "tab" in dev_name.lower()
        dtype = DeviceType.TABLET_LENOVO if is_tablet else DeviceType.PHONE_MOTOROLA
        default_edge = EdgePosition.RIGHT if is_tablet else EdgePosition.LEFT
        try:
            port = int(port_str)
        except ValueError:
            port = 8765

        devices.append(
            DeviceInfo(
                device_id=txt.get("deviceId") or f"mdns-{dev_name}",
                name=dev_name,
                device_type=dtype,
                ip_address=ip_addr,
                port=port,
                edge=default_edge,
                connected=True,
            )
        )
    return devices


def discover_all_devices() -> List[DeviceInfo]:
    """Merge ADB, non-ADB USB, and Wi-Fi mDNS devices, deduplicating by serial/name."""
    merged: List[DeviceInfo] = []
    seen_keys: set[str] = set()
    for dev in discover_adb_devices() + discover_usb_devices() + discover_mdns_devices():
        key = dev.adb_serial or dev.name or dev.device_id
        if key in seen_keys:
            continue
        seen_keys.add(key)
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

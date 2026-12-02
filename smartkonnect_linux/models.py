"""Data models and SmartKonnect for Linux capability/topology definitions."""

from __future__ import annotations

from dataclasses import dataclass, field, asdict
from enum import Enum
from typing import Dict, List, Optional


class DeviceType(str, Enum):
    PC_LINUX = "pc_linux"
    PHONE_MOTOROLA = "phone_motorola"
    TABLET_LENOVO = "tablet_lenovo"
    ANDROID_GENERIC = "android_generic"


class EdgePosition(str, Enum):
    LEFT = "left"
    RIGHT = "right"
    TOP = "top"
    BOTTOM = "bottom"
    NONE = "none"


class ServiceCapability(int, Enum):
    """Service IDs mapped from SmartKonnect for Linux plugins.json."""
    WEBCAM = 3
    CLIPBOARD = 9
    APP_STREAM = 15
    APP_STREAM_AUDIO = 16
    APP_STREAM_INPUT = 21
    DRAG_DROP = 24
    VAULT_SYNC = 168
    VAULT_FS = 201
    SCREEN_SHARE = 202
    CROSS_CONTROL = 210


@dataclass
class DeviceInfo:
    device_id: str
    name: str
    device_type: DeviceType
    ip_address: str = ""
    port: int = 8765
    adb_serial: str = ""
    bluetooth_mac: str = ""
    screen_width: int = 1080
    screen_height: int = 2400
    edge: EdgePosition = EdgePosition.NONE
    connected: bool = False
    battery_percent: Optional[int] = None
    capabilities: List[int] = field(
        default_factory=lambda: [
            ServiceCapability.WEBCAM.value,
            ServiceCapability.CLIPBOARD.value,
            ServiceCapability.APP_STREAM.value,
            ServiceCapability.DRAG_DROP.value,
            ServiceCapability.VAULT_FS.value,
            ServiceCapability.SCREEN_SHARE.value,
            ServiceCapability.CROSS_CONTROL.value,
        ]
    )

    def to_dict(self) -> Dict:
        data = asdict(self)
        data["device_type"] = self.device_type.value
        data["edge"] = self.edge.value
        return data

    @classmethod
    def from_dict(cls, data: Dict) -> "DeviceInfo":
        return cls(
            device_id=data["device_id"],
            name=data["name"],
            device_type=DeviceType(data.get("device_type", DeviceType.ANDROID_GENERIC.value)),
            ip_address=data.get("ip_address", ""),
            port=int(data.get("port", 8765)),
            adb_serial=data.get("adb_serial", ""),
            bluetooth_mac=data.get("bluetooth_mac", ""),
            screen_width=int(data.get("screen_width", 1080)),
            screen_height=int(data.get("screen_height", 2400)),
            edge=EdgePosition(data.get("edge", EdgePosition.NONE.value)),
            connected=bool(data.get("connected", False)),
            battery_percent=data.get("battery_percent"),
            capabilities=list(data.get("capabilities", [])),
        )


@dataclass
class TopologyConfig:
    """Multi-device Cross Control topology centered on Pop!_OS.

    Example default:
      [Motorola Phone] <--LEFT-- [Pop!_OS PC] --RIGHT--> [Lenovo Tablet]
    Moving cursor past left edge of Pop!_OS enters Motorola Phone;
    moving cursor past right edge of Motorola Phone returns to Pop!_OS,
    and continuing past right edge of Pop!_OS enters Lenovo Tablet.
    """
    pc_width: int = 1920
    pc_height: int = 1080
    edge_devices: Dict[str, str] = field(default_factory=dict)  # EdgePosition.value -> device_id

    def assign_edge(self, edge: EdgePosition, device_id: str) -> None:
        # Remove device from any previous edge
        for k, v in list(self.edge_devices.items()):
            if v == device_id:
                del self.edge_devices[k]
        if edge != EdgePosition.NONE:
            self.edge_devices[edge.value] = device_id

    def device_at_edge(self, edge: EdgePosition) -> Optional[str]:
        return self.edge_devices.get(edge.value)

    @staticmethod
    def opposite_edge(edge: EdgePosition) -> EdgePosition:
        mapping = {
            EdgePosition.LEFT: EdgePosition.RIGHT,
            EdgePosition.RIGHT: EdgePosition.LEFT,
            EdgePosition.TOP: EdgePosition.BOTTOM,
            EdgePosition.BOTTOM: EdgePosition.TOP,
        }
        return mapping.get(edge, EdgePosition.NONE)

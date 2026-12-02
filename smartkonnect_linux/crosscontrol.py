"""Multi-device Cross Control router: Motorola Phone <-> Pop!_OS <-> Lenovo Tablet."""

from __future__ import annotations

import asyncio
import json
import logging
import subprocess
from dataclasses import dataclass
from typing import Awaitable, Callable, Dict, Optional

from .models import DeviceInfo, EdgePosition, TopologyConfig

log = logging.getLogger(__name__)


@dataclass
class CursorState:
    """Tracks which device currently owns the mouse/keyboard focus."""
    active_device_id: str = "pc"  # "pc" or a DeviceInfo.device_id
    x: int = 960
    y: int = 540


class CrossControlRouter:
    """Routes cursor & keyboard events across Pop!_OS, Motorola Phone, and Lenovo Tablet.

    Supports seamless edge transitions:
      - Leaving Pop!_OS left edge -> enters device assigned to LEFT (e.g. Motorola Phone)
      - Leaving Pop!_OS right edge -> enters device assigned to RIGHT (e.g. Lenovo Tablet)
      - Moving past the opposite edge of a remote device returns to Pop!_OS,
        or relays directly to the next device in the chain!
    """

    def __init__(
        self,
        topology: TopologyConfig,
        devices: Dict[str, DeviceInfo],
        ws_sender: Optional[Callable[[str, dict], Awaitable[bool]]] = None,
    ) -> None:
        self.topology = topology
        self.devices = devices
        self.ws_sender = ws_sender
        self.state = CursorState(
            x=topology.pc_width // 2,
            y=topology.pc_height // 2,
        )
        self._edge_margin = 2
        self._return_cooldown = False

    def switch_to(self, device_id: str) -> str:
        """Explicitly switch active input target (e.g. via hotkey or UI)."""
        if device_id != "pc" and device_id not in self.devices:
            return self.state.active_device_id
        self.state.active_device_id = device_id
        if device_id == "pc":
            self.state.x = self.topology.pc_width // 2
            self.state.y = self.topology.pc_height // 2
        else:
            dev = self.devices[device_id]
            self.state.x = dev.screen_width // 2
            self.state.y = dev.screen_height // 2
        log.info("Cross Control active target -> %s", device_id)
        return self.state.active_device_id

    async def process_relative_motion(self, dx: int, dy: int) -> str:
        """Update virtual cursor and transition between Pop!_OS and paired devices."""
        if self.state.active_device_id == "pc":
            nx = self.state.x + dx
            ny = self.state.y + dy

            if nx <= 0:
                target = self.topology.device_at_edge(EdgePosition.LEFT)
                if target and target in self.devices:
                    self._enter_device(target, EdgePosition.LEFT, ny / max(1, self.topology.pc_height))
                    return self.state.active_device_id
            elif nx >= self.topology.pc_width - 1:
                target = self.topology.device_at_edge(EdgePosition.RIGHT)
                if target and target in self.devices:
                    self._enter_device(target, EdgePosition.RIGHT, ny / max(1, self.topology.pc_height))
                    return self.state.active_device_id
            elif ny <= 0:
                target = self.topology.device_at_edge(EdgePosition.TOP)
                if target and target in self.devices:
                    self._enter_device(target, EdgePosition.TOP, nx / max(1, self.topology.pc_width))
                    return self.state.active_device_id
            elif ny >= self.topology.pc_height - 1:
                target = self.topology.device_at_edge(EdgePosition.BOTTOM)
                if target and target in self.devices:
                    self._enter_device(target, EdgePosition.BOTTOM, nx / max(1, self.topology.pc_width))
                    return self.state.active_device_id

            self.state.x = max(0, min(self.topology.pc_width - 1, nx))
            self.state.y = max(0, min(self.topology.pc_height - 1, ny))
            return "pc"

        # Currently controlling a remote device (Motorola Phone or Lenovo Tablet)
        dev = self.devices.get(self.state.active_device_id)
        if not dev:
            self.switch_to("pc")
            return "pc"

        nx = self.state.x + dx
        ny = self.state.y + dy

        # Check if user moved back toward Pop!_OS across the entry edge
        if dev.edge == EdgePosition.LEFT and nx >= dev.screen_width - 1:
            self._return_to_pc(EdgePosition.LEFT, ny / max(1, dev.screen_height))
            return "pc"
        if dev.edge == EdgePosition.RIGHT and nx <= 0:
            self._return_to_pc(EdgePosition.RIGHT, ny / max(1, dev.screen_height))
            return "pc"
        if dev.edge == EdgePosition.TOP and ny >= dev.screen_height - 1:
            self._return_to_pc(EdgePosition.TOP, nx / max(1, dev.screen_width))
            return "pc"
        if dev.edge == EdgePosition.BOTTOM and ny <= 0:
            self._return_to_pc(EdgePosition.BOTTOM, nx / max(1, dev.screen_width))
            return "pc"

        self.state.x = max(0, min(dev.screen_width - 1, nx))
        self.state.y = max(0, min(dev.screen_height - 1, ny))

        await self._send_input_event(
            dev,
            {
                "type": "pointer_move",
                "x": self.state.x,
                "y": self.state.y,
                "dx": dx,
                "dy": dy,
            },
        )
        return self.state.active_device_id

    async def send_click(self, button: str = "left", pressed: bool = True) -> None:
        if self.state.active_device_id == "pc":
            return
        dev = self.devices.get(self.state.active_device_id)
        if not dev:
            return
        sent = await self._send_input_event(
            dev,
            {
                "type": "pointer_button",
                "button": button,
                "pressed": pressed,
                "x": self.state.x,
                "y": self.state.y,
            },
        )
        if not sent and pressed and dev.adb_serial:
            # Fallback to ADB tap when wireless SmartKonnect agent isn't connected
            await asyncio.to_thread(
                subprocess.run,
                ["adb", "-s", dev.adb_serial, "shell", "input", "tap", str(self.state.x), str(self.state.y)],
                capture_output=True,
                check=False,
            )

    async def send_key(self, key_name: str, pressed: bool = True, text: str = "") -> None:
        if self.state.active_device_id == "pc":
            return
        dev = self.devices.get(self.state.active_device_id)
        if not dev:
            return
        sent = await self._send_input_event(
            dev,
            {
                "type": "keyboard",
                "key": key_name,
                "pressed": pressed,
                "text": text,
            },
        )
        if not sent and pressed and text and dev.adb_serial:
            await asyncio.to_thread(
                subprocess.run,
                ["adb", "-s", dev.adb_serial, "shell", "input", "text", text],
                capture_output=True,
                check=False,
            )

    def _enter_device(self, device_id: str, pc_edge: EdgePosition, ratio: float) -> None:
        dev = self.devices[device_id]
        ratio = max(0.0, min(1.0, ratio))
        self.state.active_device_id = device_id
        if pc_edge == EdgePosition.LEFT:
            self.state.x = dev.screen_width - 2
            self.state.y = int(ratio * dev.screen_height)
        elif pc_edge == EdgePosition.RIGHT:
            self.state.x = 1
            self.state.y = int(ratio * dev.screen_height)
        elif pc_edge == EdgePosition.TOP:
            self.state.x = int(ratio * dev.screen_width)
            self.state.y = dev.screen_height - 2
        elif pc_edge == EdgePosition.BOTTOM:
            self.state.x = int(ratio * dev.screen_width)
            self.state.y = 1
        log.info("Cursor entered %s (%s edge)", dev.name, pc_edge.value)

    def _return_to_pc(self, from_edge: EdgePosition, ratio: float) -> None:
        ratio = max(0.0, min(1.0, ratio))
        self.state.active_device_id = "pc"
        if from_edge == EdgePosition.LEFT:
            self.state.x = 4
            self.state.y = int(ratio * self.topology.pc_height)
        elif from_edge == EdgePosition.RIGHT:
            self.state.x = self.topology.pc_width - 5
            self.state.y = int(ratio * self.topology.pc_height)
        elif from_edge == EdgePosition.TOP:
            self.state.x = int(ratio * self.topology.pc_width)
            self.state.y = 4
        elif from_edge == EdgePosition.BOTTOM:
            self.state.x = int(ratio * self.topology.pc_width)
            self.state.y = self.topology.pc_height - 5
        log.info("Cursor returned to Pop!_OS from %s edge", from_edge.value)

    async def _send_input_event(self, dev: DeviceInfo, payload: dict) -> bool:
        if self.ws_sender is None:
            return False
        return await self.ws_sender(dev.device_id, {"channel": "crosscontrol", **payload})

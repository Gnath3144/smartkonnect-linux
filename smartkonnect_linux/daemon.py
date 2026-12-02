"""SmartKonnect for Linux background daemon (smartkonnectd)."""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Dict, Set

from .clipboard import ClipboardSyncService
from .crosscontrol import CrossControlRouter
from .discovery import MdnsAdvertiser, discover_all_devices, ensure_tls_cert
from .drivers import check_all_drivers
from .fileshare import FileShareVault
from .models import DeviceInfo, EdgePosition, TopologyConfig
from .notifications import show_notification
from .screenshare import ScreenShareManager
from .webcam import VirtualWebcamBridge

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
log = logging.getLogger("smartkonnectd")


class SmartKonnectDaemon:
    """Central hub coordinating Discovery, Cross Control, Clipboard, Webcam, Screen Share & Vault."""

    def __init__(self, host: str = "0.0.0.0", port: int = 8765) -> None:
        self.host = host
        self.port = port
        self.devices: Dict[str, DeviceInfo] = {}
        self.topology = TopologyConfig()
        self.ws_clients: Dict[str, object] = {}  # device_id -> websocket
        self.ui_clients: Set[object] = set()

        self.router = CrossControlRouter(self.topology, self.devices, ws_sender=self.send_to_device)
        self.clipboard = ClipboardSyncService(broadcast_fn=self.broadcast_to_devices)
        self.webcam = VirtualWebcamBridge()
        self.screenshare = ScreenShareManager()
        self.vault = FileShareVault()
        self.mdns = MdnsAdvertiser(port=port)

    async def send_to_device(self, device_id: str, payload: dict) -> bool:
        ws = self.ws_clients.get(device_id)
        if ws is None:
            return False
        try:
            await ws.send_str(json.dumps(payload))
            return True
        except Exception:
            return False

    async def broadcast_to_devices(self, payload: dict) -> None:
        msg = json.dumps(payload)
        for dev_id, ws in list(self.ws_clients.items()):
            try:
                await ws.send_str(msg)
            except Exception:
                self.ws_clients.pop(dev_id, None)

    def register_device(self, dev: DeviceInfo) -> None:
        self.devices[dev.device_id] = dev
        if dev.edge != EdgePosition.NONE:
            self.topology.assign_edge(dev.edge, dev.device_id)

    async def poll_adb_loop(self) -> None:
        while True:
            found = await asyncio.to_thread(discover_all_devices)
            for dev in found:
                if dev.device_id not in self.devices:
                    self.register_device(dev)
                    log.info("Discovered USB/ADB device: %s (%s)", dev.name, dev.device_type.value)
                    show_notification("Device Connected", f"{dev.name} connected via USB")
            await asyncio.sleep(5)

    async def start_http_ws_server(self) -> None:
        from aiohttp import web

        app = web.Application(client_max_size=512 * 1024 * 1024)

        async def handle_status(_request: web.Request) -> web.Response:
            return web.json_response(
                {
                    "active_cursor_device": self.router.state.active_device_id,
                    "topology": self.topology.edge_devices,
                    "devices": [d.to_dict() for d in self.devices.values()],
                    "webcam_running": self.webcam.is_running,
                    "vault_files": self.vault.list_vault_files(),
                    "drivers": [vars(r) for r in check_all_drivers()],
                }
            )

        async def handle_assign_edge(request: web.Request) -> web.Response:
            data = await request.json()
            dev_id = data["device_id"]
            edge = EdgePosition(data["edge"])
            if dev_id in self.devices:
                self.devices[dev_id].edge = edge
                self.topology.assign_edge(edge, dev_id)
                return web.json_response({"ok": True, "topology": self.topology.edge_devices})
            return web.json_response({"ok": False, "error": "device not found"}, status=404)

        async def handle_switch_cursor(request: web.Request) -> web.Response:
            data = await request.json()
            active = self.router.switch_to(data.get("device_id", "pc"))
            return web.json_response({"active_device_id": active})

        async def handle_upload(request: web.Request) -> web.Response:
            reader = await request.multipart()
            field = await reader.next()
            if field is None:
                return web.json_response({"ok": False}, status=400)
            filename = field.filename or "upload.bin"
            data = await field.read()
            source = request.headers.get("X-Device-Name", "Remote Device")
            rec = self.vault.save_incoming_bytes(filename, data, source)
            show_notification("File Received", f"{rec.filename} saved to SmartKonnectVault")
            return web.json_response({"ok": True, "path": rec.local_path})

        async def handle_ws(request: web.Request) -> web.WebSocketResponse:
            ws = web.WebSocketResponse()
            await ws.prepare(request)
            device_id = request.query.get("device_id", "")

            async for msg in ws:
                if msg.type != web.WSMsgType.TEXT:
                    continue
                payload = json.loads(msg.data)
                channel = payload.get("channel")
                if channel == "hello":
                    dev = DeviceInfo.from_dict(payload["device"])
                    dev.connected = True
                    device_id = dev.device_id
                    self.ws_clients[device_id] = ws
                    self.register_device(dev)
                    show_notification("Device Paired", f"{dev.name} joined SmartKonnect for Linux")
                elif channel == "clipboard":
                    self.clipboard.apply_remote_clipboard(payload.get("text", ""), device_id)
                elif channel == "notification":
                    show_notification(
                        payload.get("title", "Phone Notification"),
                        payload.get("body", ""),
                    )

            if device_id:
                self.ws_clients.pop(device_id, None)
            return ws

        app.router.add_get("/api/status", handle_status)
        app.router.add_post("/api/topology/edge", handle_assign_edge)
        app.router.add_post("/api/crosscontrol/switch", handle_switch_cursor)
        app.router.add_post("/api/vault/upload", handle_upload)
        app.router.add_get("/ws", handle_ws)

        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, self.host, self.port)
        await site.start()
        log.info("smartkonnectd listening on http://%s:%d", self.host, self.port)

    async def start_readyfor_tls_server(self, tls_port: int = 52020) -> None:
        import ssl
        from aiohttp import WSMsgType, web

        cert_path, key_path, fp = ensure_tls_cert()
        if not cert_path.is_file() or not key_path.is_file():
            log.warning("TLS cert not available; ReadyFor WSS listener disabled.")
            return

        ssl_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ssl_ctx.load_cert_chain(certfile=str(cert_path), keyfile=str(key_path))
        ssl_ctx.verify_mode = ssl.CERT_NONE

        async def handle_readyfor_ws(request: web.Request) -> web.StreamResponse:
            if request.headers.get("Upgrade", "").lower() != "websocket":
                return web.json_response({"status": "ok", "service": "smartkonnect-linux"})

            ws = web.WebSocketResponse()
            await ws.prepare(request)
            peer = request.remote
            log.info("ReadyFor WSS client connected from %s (path=%s)", peer, request.path)

            async for msg in ws:
                if msg.type == WSMsgType.TEXT:
                    log.info("ReadyFor WSS TEXT from %s: %s", peer, msg.data[:500])
                elif msg.type == WSMsgType.BINARY:
                    log.info("ReadyFor WSS BIN (%d bytes) from %s: %r", len(msg.data), peer, msg.data[:128])
            log.info("ReadyFor WSS client disconnected: %s", peer)
            return ws

        app = web.Application()
        app.router.add_get("/", handle_readyfor_ws)
        app.router.add_get("/{tail:.*}", handle_readyfor_ws)

        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, self.host, tls_port, ssl_context=ssl_ctx, reuse_address=True)
        await site.start()
        log.info("ReadyFor WSS server listening on wss://%s:%d/ (fp=%s)", self.host, tls_port, fp[:16])

    async def run_forever(self) -> None:
        self.mdns.start()
        await self.start_http_ws_server()
        await self.start_readyfor_tls_server()
        try:
            await asyncio.gather(
                self.poll_adb_loop(),
                self.clipboard.run(),
            )
        finally:
            self.clipboard.stop()
            self.webcam.stop()
            self.screenshare.stop_all()
            self.mdns.stop()


def main() -> None:
    daemon = SmartKonnectDaemon()
    try:
        asyncio.run(daemon.run_forever())
    except KeyboardInterrupt:
        log.info("smartkonnectd stopped.")


if __name__ == "__main__":
    main()

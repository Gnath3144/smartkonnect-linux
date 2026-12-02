"""WebKitGTK 6.0 Desktop UI hosting the original Smart Connect Vue frontend."""

from __future__ import annotations

import asyncio
import base64
import getpass
import hashlib
import json
import logging
import pathlib
import random
import secrets
import socket
import subprocess
import sys
import threading
import urllib.parse
import urllib.request
from typing import Any, Optional

from aiohttp import WSMsgType, web

from .discovery import discover_all_devices, ensure_tls_cert, get_or_create_pc_device_id
from .drivers import check_all_drivers
from .fileshare import FileShareVault
from .notifications import show_notification

DEFAULT_PORT = 48001
DAEMON_PORT = 8765
CONFIG_DIR = pathlib.Path.home() / ".config" / "smartkonnect-linux"
ACCOUNT_FILE = CONFIG_DIR / "account.json"
PAIRED_FILE = CONFIG_DIR / "paired_devices.json"

LENOVO_CLIENT_ID = "4d7271f56c7d5c0521e855395b20911265aaf256957dd3da11b288fc939ebd80"
LENOVO_REDIRECT_URI = "smartconnect:authcode"
LENOVO_TOKEN_URL = "https://passport.lenovo.com/v1.0/utility/lenovoid/oauth2/token"
LENOVO_ACCOUNT_URL = "https://passport.lenovo.com/interserver/authen/1.2/getaccountinfo"

DEFAULT_CAPS = {
    "1": 3, "13": 2, "15": 3, "2": 3, "20": 3,
    "202": 2, "205": 3, "206": 3, "22": 2, "26": 1,
    "3": 1, "5": 1, "9": 1,
}

logging.basicConfig(
    filename="/tmp/smartkonnect-ws.log",
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
log = logging.getLogger("smartkonnect-ui")

CEFQUERY_SHIM_JS = """
(function() {
  if (!window.cefQuery) {
    window.cefQuery = function(opts) {
      if (opts && opts.request === "token" && typeof opts.onSuccess === "function") {
        setTimeout(function() { opts.onSuccess("smartkonnect-local-token"); }, 0);
      } else if (opts && typeof opts.onSuccess === "function") {
        setTimeout(function() { opts.onSuccess("{}"); }, 0);
      }
      return 0;
    };
  }
})();
"""


def _find_html_dir() -> Optional[pathlib.Path]:
    candidates = [
        pathlib.Path("/usr/share/smartkonnect-linux/html"),
        pathlib.Path(__file__).resolve().parent.parent / "packaging" / "html",
    ]
    for path in candidates:
        if (path / "index.html").is_file():
            return path
    return None


def _get_lan_ip() -> str:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"


def _load_saved_account() -> Optional[dict[str, str]]:
    if ACCOUNT_FILE.is_file():
        try:
            acc = json.loads(ACCOUNT_FILE.read_text(encoding="utf-8"))
            username = acc.get("Username") or getpass.getuser()
            acc.setdefault("Nickname", username)
            acc.setdefault("firstname", username)
            acc.setdefault("lastname", "")
            acc.setdefault("avatar", acc.pop("Avatar", ""))
            return acc
        except Exception:
            pass
    return None


def _save_account(username: str, firstname: str = "", lastname: str = "") -> dict[str, str]:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    display_name = f"{firstname} {lastname}".strip() or username
    acc = {
        "Username": username,
        "Nickname": display_name,
        "firstname": firstname or username,
        "lastname": lastname,
        "UserId": f"linux-{username}",
        "Email": f"{username}@lenovo.local",
        "avatar": "",
    }
    ACCOUNT_FILE.write_text(json.dumps(acc, indent=2), encoding="utf-8")
    return acc


def _load_paired_devices_cache() -> dict[str, dict[str, Any]]:
    if PAIRED_FILE.is_file():
        try:
            return json.loads(PAIRED_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass

    # Seed non-secret device metadata from dual-boot Windows config if present
    win_cfg = pathlib.Path("/mnt/win/Users/gnath/AppData/Roaming/ReadyFor/configs/config.json")
    if win_cfg.is_file():
        try:
            raw = json.loads(win_cfg.read_text(encoding="utf-8"))
            paired = raw.get("paired_devices", {}).get("data", {})
            seeded: dict[str, dict[str, Any]] = {}
            for dev_id, info in paired.items():
                if info.get("unpaired"):
                    continue
                seeded[dev_id] = {
                    "deviceId": dev_id,
                    "realDeviceId": dev_id,
                    "deviceName": info.get("deviceName", info.get("model", "Device")),
                    "realName": info.get("realName", info.get("deviceName", "Device")),
                    "model": info.get("model", ""),
                    "sku": info.get("sku", ""),
                    "type": info.get("type", 1),
                    "os": info.get("os", 1),
                    "scType": info.get("scType", 3),
                    "sn": info.get("sn", ""),
                    "cap": info.get("cap", 7351),
                    "caps": info.get("caps", DEFAULT_CAPS),
                    "isPaired": True,
                }
            if seeded:
                CONFIG_DIR.mkdir(parents=True, exist_ok=True)
                PAIRED_FILE.write_text(json.dumps(seeded, indent=2), encoding="utf-8")
                return seeded
        except Exception:
            pass
    return {}


def _build_device_views() -> tuple[dict[str, Any], int, int]:
    discovered = discover_all_devices()
    paired_cache = _load_paired_devices_cache()

    views: dict[str, Any] = {}
    matched_ids: set[str] = set()

    for dev_id, cached in paired_cache.items():
        sn = cached.get("sn", "")
        cname = cached.get("deviceName", "").lower()
        cmodel = cached.get("model", "").lower()

        matches = [
            d for d in discovered
            if (sn and d.adb_serial == sn)
            or (cname and d.name.lower() == cname)
            or (cmodel and d.name.lower() == cmodel)
        ]
        for m in matches:
            matched_ids.add(m.device_id)

        is_online = len(matches) > 0
        usb_match = next((m for m in matches if m.adb_serial), None)
        mdns_match = next((m for m in matches if m.ip_address), None)
        channel = "USB" if usb_match else "Wi-Fi"

        views[dev_id] = {
            **cached,
            "onlineState": 1 if is_online else 0,
            "connectChannel": channel,
            "ip": mdns_match.ip_address if mdns_match else "",
            "battery": 100,
            "charging": is_online,
            "sku2": "",
        }

    for d in discovered:
        if d.device_id in matched_ids:
            continue
        serial = d.adb_serial or d.device_id
        is_tablet = "tablet" in d.device_type.value
        channel = "USB" if d.adb_serial else "Wi-Fi"
        views[d.device_id] = {
            "deviceId": d.device_id,
            "realDeviceId": d.device_id,
            "deviceName": d.name,
            "realName": d.name,
            "model": d.name,
            "type": 2 if is_tablet else 1,
            "os": 1,
            "scType": 3,
            "sn": serial,
            "ip": d.ip_address,
            "cap": 7351,
            "caps": DEFAULT_CAPS,
            "isPaired": True,
            "onlineState": 1,
            "connectChannel": channel,
            "battery": 100,
            "charging": True,
            "sku": "",
            "sku2": "",
        }

    count = len(views)
    return views, count, count


def _build_qr_payload() -> dict[str, Any]:
    lan_ip = _get_lan_ip()
    hostname = socket.gethostname()
    pin = f"{random.randint(100000, 999999)}"
    _, _, fp = ensure_tls_cert()
    pc_id = get_or_create_pc_device_id()
    return {
        "hostInfo": {
            "version": "3.0.0",
            "deviceId": pc_id,
            "deviceName": hostname,
            "ip": lan_ip,
            "ips": [lan_ip],
            "port": 52020,
            "wsPort": 52020,
            "pin": pin,
            "fp": fp,
            "type": 4,
            "os": 6,
            "cap": 10426,
        },
        "data": {
            "wsPort": 52020,
            "ip": lan_ip,
            "wsIp": lan_ip,
            "pin": pin,
            "fp": fp,
        },
    }


def _dispatch_feature(service_id: Optional[int], cmd: Optional[int], data: dict[str, Any]) -> None:
    """Execute native Linux subsystem actions when user clicks dashboard features."""
    log.info("DISPATCH FEATURE: service_id=%s cmd=%s data=%s", service_id, cmd, data)
    if service_id in (106, 205):  # Virtual Webcam
        subprocess.Popen(["scrcpy", "--video-source=camera", "--v4l2-sink=/dev/video10", "--no-playback"])
        show_notification("Smart Connect Webcam", "Starting virtual webcam on /dev/video10")
    elif service_id in (26, 16):  # Cross Control
        show_notification("Smart Connect Cross Control", "Cross Control cursor bridge active")
    elif service_id in (10, 202, 6, 7, 15):  # Screen Share / Mirror / App Stream
        subprocess.Popen(["scrcpy"])
    elif service_id in (168, 201, 105):  # Files / Vault
        vault = FileShareVault()
        subprocess.Popen(["xdg-open", str(vault.vault_dir)])
    elif service_id == 25:  # Device Status / PC Lock
        subprocess.Popen(["loginctl", "lock-session"])


class _LocalFrontendServer:
    """Serves the Smart Connect Vue SPA and handles the /readyfor/freerdp WebSocket."""

    def __init__(self, html_dir: pathlib.Path, port: int = DEFAULT_PORT, on_login=None) -> None:
        self.html_dir = html_dir
        self.port = port
        self.on_login = on_login
        self._thread: Optional[threading.Thread] = None
        self._ready = threading.Event()
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._runner: Optional[web.AppRunner] = None
        self._active_ws: Optional[web.WebSocketResponse] = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        self._ready.wait(timeout=5.0)

    def stop(self) -> None:
        if self._loop and self._runner:
            asyncio.run_coroutine_threadsafe(self._runner.cleanup(), self._loop)

    def push_account_login(self, username: str) -> None:
        acc = _save_account(username)
        if self._loop and self._active_ws and not self._active_ws.closed:
            asyncio.run_coroutine_threadsafe(self._push_account_and_devices(self._active_ws, acc), self._loop)

    async def _push_account_and_devices(self, ws: web.WebSocketResponse, acc: dict[str, str]) -> None:
        await self._send_vue(ws, 61, {"params": acc})  # CMD_VUE_ACCOUNT
        views, length, pair_length = _build_device_views()
        await self._send_vue(ws, 64, {"params": views})  # CMD_VUE_ACCOUNT_DEVICES
        await self._send_vue(
            ws,
            1,  # CMD_VUE_DEVICE_VIEW_UPDATE
            {"deviceViews": views, "length": length, "pairLength": pair_length},
        )

    def _run(self) -> None:
        self._loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self._loop)
        self._loop.run_until_complete(self._start_app())
        self._ready.set()
        try:
            self._loop.run_forever()
        finally:
            self._loop.close()

    async def _start_app(self) -> None:
        app = web.Application()
        app.router.add_get("/readyfor/freerdp", self._ws_handler)
        app.router.add_get("/coreapp.html", self._coreapp_handler)
        app.router.add_get("/", self._spa_handler)
        app.router.add_get("/{tail:.*}", self._spa_handler)

        self._runner = web.AppRunner(app)
        await self._runner.setup()
        site = web.TCPSite(self._runner, "127.0.0.1", self.port, reuse_address=True)
        await site.start()

    async def _spa_handler(self, request: web.Request) -> web.StreamResponse:
        rel = request.match_info.get("tail", "").lstrip("/")
        if rel:
            candidate = (self.html_dir / rel).resolve()
            if candidate.is_file() and candidate.is_relative_to(self.html_dir.resolve()):
                return web.FileResponse(candidate)
        return web.FileResponse(self.html_dir / "index.html")

    async def _coreapp_handler(self, _request: web.Request) -> web.FileResponse:
        return web.FileResponse(self.html_dir / "coreapp.html")

    async def _send_vue(self, ws: web.WebSocketResponse, cmd: int, data: dict[str, Any]) -> None:
        payload = {"serviceId": 100, "data": {"cmd": cmd, **data}}
        await ws.send_json(payload)

    async def _push_initial_state(self, ws: web.WebSocketResponse) -> None:
        await self._send_vue(
            ws,
            4,  # CMD_VUE_SETTINGS
            {
                "settings": {
                    "version": "9.0.4.003",
                    "versionCode": 90004003,
                    "deviceModel": socket.gethostname(),
                    "channel": "linux",
                    "debug": False,
                }
            },
        )
        await self._send_vue(ws, 24, {"state": 1})  # CMD_VUE_WIFI_STATE
        await self._send_vue(
            ws,
            6,  # CMD_VUE_BLUETOOTH_STATE
            {
                "state": 1,
                "central": 1,
                "peripheral": 1,
                "error": 0,
                "errorcode": 0,
                "last_errCode": 0,
                "build": 22631,
                "isAdmin": False,
            },
        )
        saved_acc = _load_saved_account()
        if saved_acc:
            await self._send_vue(ws, 61, {"params": saved_acc})
        views, length, pair_length = _build_device_views()
        if saved_acc:
            await self._send_vue(ws, 64, {"params": views})
        await self._send_vue(
            ws,
            1,  # CMD_VUE_DEVICE_VIEW_UPDATE
            {"deviceViews": views, "length": length, "pairLength": pair_length},
        )
        await self._send_vue(ws, 55, _build_qr_payload())  # CMD_VUE_REFRESH_QR_CODE

    async def _ws_handler(self, request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        self._active_ws = ws

        handshake_done = False
        async for msg in ws:
            if msg.type != WSMsgType.TEXT:
                continue
            try:
                payload = json.loads(msg.data)
            except json.JSONDecodeError:
                continue

            log.info("WS RECV: %s", payload)

            if not handshake_done and "token" in payload:
                handshake_done = True
                await ws.send_json({"localDeviceId": "popos-host"})
                await self._push_initial_state(ws)
                continue

            service_id = payload.get("serviceId")
            data = payload.get("data", {}) if isinstance(payload.get("data"), dict) else {}
            cmd = data.get("cmd", payload.get("cmd"))

            if service_id == 101 and cmd == 1:  # CMD_WEB_QRCODE_REFRESH
                await self._send_vue(ws, 55, _build_qr_payload())
            elif service_id == 28 and cmd == "login":  # SERVICE_ID_ACCOUNT -> login
                if self.on_login:
                    self.on_login()
            elif cmd == 52:  # CMD_WEBVIEW_GET_DEVICE_VIEW
                views, length, pair_length = _build_device_views()
                await self._send_vue(
                    ws,
                    1,
                    {"deviceViews": views, "length": length, "pairLength": pair_length},
                )
                await self._send_vue(ws, 55, _build_qr_payload())
            elif cmd == 51:  # CMD_WEBVIEW_CONNECT
                _dispatch_feature(data.get("serviceId"), cmd, data)
            elif cmd == 999:  # CMD_WEBVIEW_TRY_CONNECT (Refresh / Connect button)
                req_dev_id = data.get("deviceId") or data.get("realDeviceId") or ""
                views, length, pair_length = _build_device_views()
                if req_dev_id and req_dev_id in views:
                    views[req_dev_id]["onlineState"] = 1
                    views[req_dev_id]["charging"] = True
                    channel = views[req_dev_id].get("connectChannel", "Wi-Fi")
                    await self._send_vue(
                        ws,
                        3,  # CMD_VUE_CONNECT_CHANNEL
                        {
                            "deviceId": req_dev_id,
                            "realDeviceId": req_dev_id,
                            "serviceId": 8,
                            "connectChannel": channel,
                        },
                    )
                    await self._send_vue(
                        ws,
                        42,  # CMD_VUE_SYNC_DEVICE_STATUS
                        {
                            "deviceId": req_dev_id,
                            "deviceStatus": {
                                "onlineState": 1,
                                "battery": views[req_dev_id].get("battery", 100),
                                "charging": True,
                                "connectChannel": channel,
                            },
                        },
                    )
                await self._send_vue(
                    ws,
                    41,  # CMD_VUE_SYNC_ALL_DEVICE_STATUS
                    {
                        "deviceStatusMap": {
                            k: {
                                "onlineState": v.get("onlineState", 0),
                                "battery": v.get("battery", 100),
                                "charging": v.get("charging", False),
                            }
                            for k, v in views.items()
                        },
                        "deviceCapsMap": {k: v.get("caps", DEFAULT_CAPS) for k, v in views.items()},
                    },
                )
                await self._send_vue(
                    ws,
                    1,  # CMD_VUE_DEVICE_VIEW_UPDATE
                    {"deviceViews": views, "length": length, "pairLength": pair_length},
                )
            elif cmd == 59 and data.get("url"):  # CMD_WEBVIEW_OPEN_URL
                subprocess.Popen(["xdg-open", str(data["url"])])
            elif cmd in (69, 77):  # AppStream / Sync Screen
                subprocess.Popen(["scrcpy"])
            elif cmd == 63:  # Heartbeat
                pass

        return ws


def main() -> None:
    try:
        import gi

        gi.require_version("Gtk", "4.0")
        gi.require_version("Adw", "1")
        gi.require_version("WebKit", "6.0")
        from gi.repository import Adw, GLib, Gtk, WebKit
    except (ImportError, ValueError) as exc:
        print(
            f"GTK4 / WebKitGTK 6.0 Python bindings not available ({exc}).\n"
            "On Pop!_OS, run: sudo apt install -y gir1.2-webkit-6.0",
            file=sys.stderr,
        )
        sys.exit(1)

    html_dir = _find_html_dir()
    if html_dir is None:
        print(
            "Smart Connect HTML frontend assets not found.\n"
            "Expected /usr/share/smartkonnect-linux/html/index.html",
            file=sys.stderr,
        )
        sys.exit(1)

    server_holder: list[_LocalFrontendServer] = []
    win_holder: list[Gtk.ApplicationWindow] = []

    def handle_login_request() -> None:
        verifier = secrets.token_urlsafe(48)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode("ascii")
        auth_url = (
            "https://passport.lenovo.com/v1.0/utility/lenovoid/oauth2/authorize"
            f"?client_id={LENOVO_CLIENT_ID}&response_type=code"
            f"&redirect_uri={urllib.parse.quote(LENOVO_REDIRECT_URI, safe='')}"
            f"&code_challenge={challenge}&code_challenge_method=S256&state=smartkonnect"
        )

        def _exchange_code_and_login(code: str) -> None:
            username = getpass.getuser()
            try:
                body = urllib.parse.urlencode(
                    {
                        "grant_type": "authorization_code",
                        "client_id": LENOVO_CLIENT_ID,
                        "code": code,
                        "redirect_uri": LENOVO_REDIRECT_URI,
                        "code_verifier": verifier,
                    }
                ).encode("utf-8")
                req = urllib.request.Request(
                    LENOVO_TOKEN_URL,
                    data=body,
                    headers={
                        "Content-Type": "application/x-www-form-urlencoded",
                        "Accept": "application/json",
                        "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36",
                    },
                )
                with urllib.request.urlopen(req, timeout=8.0) as resp:
                    token_data = json.loads(resp.read().decode("utf-8"))
                access_token = token_data.get("access_token") or token_data.get("lpsust") or ""
                if access_token:
                    info_req = urllib.request.Request(
                        f"{LENOVO_ACCOUNT_URL}?lpsust={urllib.parse.quote(access_token)}&realm=lenovo.com"
                    )
                    with urllib.request.urlopen(info_req, timeout=8.0) as info_resp:
                        raw = info_resp.read().decode("utf-8", errors="ignore")
                        if "<Username>" in raw:
                            username = raw.split("<Username>", 1)[1].split("</Username>", 1)[0] or username
                        elif token_data.get("username"):
                            username = token_data["username"]
            except Exception as exc:
                log.warning("Lenovo ID token exchange fallback (%s)", exc)

            if server_holder:
                server_holder[0].push_account_login(username)

        def _show_auth_window() -> bool:
            parent = win_holder[0] if win_holder else None
            auth_win = Gtk.Window(
                transient_for=parent,
                modal=True,
                title="Sign in with Lenovo ID",
                default_width=520,
                default_height=680,
            )
            auth_view = WebKit.WebView()
            settings = auth_view.get_settings()
            settings.set_enable_javascript(True)
            settings.set_javascript_can_open_windows_automatically(True)

            def _on_decide_policy(_webview: WebKit.WebView, decision: WebKit.PolicyDecision, decision_type: WebKit.PolicyDecisionType) -> bool:
                if decision_type == WebKit.PolicyDecisionType.NAVIGATION_ACTION:
                    nav_action = decision.get_navigation_action()
                    uri = nav_action.get_request().get_uri()
                    if uri.startswith("smartconnect:"):
                        decision.ignore()
                        parsed = urllib.parse.urlparse(uri)
                        params = urllib.parse.parse_qs(parsed.query)
                        code = (params.get("code") or [""])[0]
                        auth_win.close()
                        if code:
                            threading.Thread(target=_exchange_code_and_login, args=(code,), daemon=True).start()
                        elif server_holder:
                            server_holder[0].push_account_login(getpass.getuser())
                        return True
                return False

            auth_view.connect("decide-policy", _on_decide_policy)
            auth_view.load_uri(auth_url)
            auth_win.set_child(auth_view)
            auth_win.present()
            return False

        GLib.idle_add(_show_auth_window)

    server = _LocalFrontendServer(html_dir, port=DEFAULT_PORT, on_login=handle_login_request)
    server_holder.append(server)
    server.start()

    class SmartConnectWindow(Gtk.ApplicationWindow):
        def __init__(self, app: Adw.Application) -> None:
            super().__init__(
                application=app,
                title="Smart Connect",
                default_width=1200,
                default_height=760,
            )

            ucm = WebKit.UserContentManager()
            ucm.add_script(
                WebKit.UserScript(
                    CEFQUERY_SHIM_JS,
                    WebKit.UserContentInjectedFrames.ALL_FRAMES,
                    WebKit.UserScriptInjectionTime.START,
                    None,
                    None,
                )
            )

            webview = WebKit.WebView(user_content_manager=ucm)
            settings = webview.get_settings()
            settings.set_enable_javascript(True)
            settings.set_javascript_can_open_windows_automatically(True)

            webview.load_uri(f"http://127.0.0.1:{DEFAULT_PORT}/")
            self.set_child(webview)

    class SmartConnectApp(Adw.Application):
        def __init__(self) -> None:
            super().__init__(application_id="dev.smartkonnect.Linux")

        def do_activate(self) -> None:
            win = self.get_active_window()
            if not win:
                win = SmartConnectWindow(self)
                win_holder.append(win)
            win.present()

    app = SmartConnectApp()
    try:
        app.run(sys.argv)
    finally:
        server.stop()


if __name__ == "__main__":
    main()

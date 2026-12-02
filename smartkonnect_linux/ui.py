"""WebKitGTK 6.0 Desktop UI hosting the original Smart Connect Vue frontend."""

from __future__ import annotations

import asyncio
import getpass
import json
import logging
import os
import pathlib
import random
import socket
import subprocess
import sys
import threading
import urllib.parse
import urllib.request
from typing import Any, Optional

from aiohttp import WSMsgType, web

from .discovery import discover_adb_devices
from .drivers import check_all_drivers

DEFAULT_PORT = 48001
DAEMON_PORT = 8765
LENOVO_CLIENT_ID = "4d7271f56c7d5c0521e855395b20911265aaf256957dd3da11b288fc939ebd80"
LENOVO_REDIRECT_URI = "smartconnect:authcode"
LENOVO_AUTH_URL = (
    "https://passport.lenovo.com/v1.0/utility/lenovoid/oauth2/authorize"
    f"?client_id={LENOVO_CLIENT_ID}&response_type=code"
    f"&redirect_uri={urllib.parse.quote(LENOVO_REDIRECT_URI, safe='')}&state=smartkonnect"
)
LENOVO_TOKEN_URL = "https://passport.lenovo.com/v1.0/utility/lenovoid/oauth2/token"
LENOVO_ACCOUNT_URL = "https://passport.lenovo.com/interserver/authen/1.2/getaccountinfo"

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


def _fetch_daemon_devices() -> list[dict[str, Any]]:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{DAEMON_PORT}/status", timeout=1.0) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            devices = data.get("devices", [])
            if devices:
                return devices
    except Exception:
        pass
    return [d.to_dict() for d in discover_adb_devices()]


def _build_device_views() -> tuple[dict[str, Any], int, int]:
    devices = _fetch_daemon_devices()
    views: dict[str, Any] = {}
    for d in devices:
        dev_id = d.get("device_id", "unknown")
        dev_type = d.get("device_type", "phone_motorola")
        is_tablet = "tablet" in dev_type
        views[dev_id] = {
            "deviceId": dev_id,
            "realDeviceId": dev_id,
            "deviceName": d.get("name", "Android Device"),
            "deviceType": 2 if is_tablet else 1,
            "isPaired": True,
            "onlineState": 1 if d.get("connected", True) else 0,
            "connectChannel": "USB" if d.get("adb_serial") else "Wi-Fi",
            "battery": 100,
            "charging": False,
            "sku": "",
            "sku2": "",
        }
    count = len(views)
    return views, count, count


def _build_qr_payload() -> dict[str, Any]:
    lan_ip = _get_lan_ip()
    hostname = socket.gethostname()
    pin = f"{random.randint(100000, 999999)}"
    return {
        "hostInfo": {
            "version": "3.0.0",
            "deviceId": "popos-host",
            "deviceName": hostname,
            "ip": lan_ip,
            "ips": [lan_ip],
            "port": DAEMON_PORT,
            "pin": pin,
            "os": "linux",
        },
        "data": {
            "wsPort": DAEMON_PORT,
            "wsIp": lan_ip,
            "pin": pin,
        },
    }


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
        if self._loop and self._active_ws and not self._active_ws.closed:
            asyncio.run_coroutine_threadsafe(
                self._send_vue(
                    self._active_ws,
                    61,  # CMD_VUE_ACCOUNT
                    {
                        "params": {
                            "Username": username,
                            "UserId": f"linux-{username}",
                            "Email": f"{username}@local",
                            "Avatar": "",
                        }
                    },
                ),
                self._loop,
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
        views, length, pair_length = _build_device_views()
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

            if service_id == 101 and cmd == 1:  # SERVICE_ID_WEB_QRCODE -> CMD_WEB_QRCODE_REFRESH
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
            elif cmd == 59 and data.get("url"):  # CMD_WEBVIEW_OPEN_URL
                subprocess.Popen(["xdg-open", str(data["url"])])
            elif cmd in (51, 69, 77):  # Connect / AppStream / Sync Screen
                subprocess.Popen(["scrcpy"])
            elif cmd == 63:  # CMD_WEBVIEW_HEARTBEAT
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
        def _exchange_code_and_login(code: str) -> None:
            username = getpass.getuser()
            try:
                body = urllib.parse.urlencode(
                    {
                        "grant_type": "authorization_code",
                        "client_id": LENOVO_CLIENT_ID,
                        "code": code,
                        "redirect_uri": LENOVO_REDIRECT_URI,
                    }
                ).encode("utf-8")
                req = urllib.request.Request(
                    LENOVO_TOKEN_URL,
                    data=body,
                    headers={"Content-Type": "application/x-www-form-urlencoded"},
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
            auth_view.load_uri(LENOVO_AUTH_URL)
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

"""GTK4 / libadwaita Desktop UI for SmartKonnect for Linux on Pop!_OS."""

from __future__ import annotations

import os
import subprocess
import sys

from .drivers import check_all_drivers, enable_drivers_interactive
from .discovery import discover_adb_devices
from .fileshare import FileShareVault


def main() -> None:
    try:
        import gi

        gi.require_version("Gtk", "4.0")
        gi.require_version("Adw", "1")
        from gi.repository import Adw, Gtk
    except (ImportError, ValueError) as exc:
        print(
            f"GTK4 / libadwaita Python bindings not available ({exc}).\n"
            "On Pop!_OS, run: sudo ./scripts/install-linux-drivers.sh",
            file=sys.stderr,
        )
        sys.exit(1)

    class SmartKonnectWindow(Adw.ApplicationWindow):
        def __init__(self, app: Adw.Application) -> None:
            super().__init__(application=app, title="SmartKonnect for Linux", default_width=920, default_height=620)
            self.vault = FileShareVault()

            toolbar_view = Adw.ToolbarView()
            header = Adw.HeaderBar()
            self.stack = Adw.ViewStack()
            switcher = Adw.ViewSwitcher(stack=self.stack, policy=Adw.ViewSwitcherPolicy.WIDE)
            header.set_title_widget(switcher)
            toolbar_view.add_top_bar(header)

            self.stack.add_titled_with_icon(self._build_devices_page(), "devices", "Devices", "phone-symbolic")
            self.stack.add_titled_with_icon(self._build_crosscontrol_page(), "crosscontrol", "Cross Control", "input-mouse-symbolic")
            self.stack.add_titled_with_icon(self._build_media_page(), "media", "Screen & Webcam", "camera-web-symbolic")
            self.stack.add_titled_with_icon(self._build_vault_page(), "vault", "Vault & Files", "folder-shared-symbolic")
            self.stack.add_titled_with_icon(self._build_drivers_page(), "drivers", "Drivers", "emblem-system-symbolic")

            toolbar_view.set_content(self.stack)
            self.set_content(toolbar_view)

        def _build_devices_page(self) -> Gtk.Widget:
            page = Adw.PreferencesPage()
            group = Adw.PreferencesGroup(
                title="Connected Devices",
                description="Motorola Phone, Lenovo Tablet, and Pop!_OS continuity hub",
            )
            devices = discover_adb_devices()
            if not devices:
                row = Adw.ActionRow(
                    title="No USB/ADB devices detected yet",
                    subtitle="Connect your Motorola Phone or Lenovo Tablet via USB or Wi-Fi (port 8765)",
                )
                group.add(row)
            else:
                for dev in devices:
                    row = Adw.ActionRow(
                        title=dev.name,
                        subtitle=f"Type: {dev.device_type.value} | Edge: {dev.edge.value} | Serial: {dev.adb_serial}",
                    )
                    group.add(row)
            page.add(group)
            return page

        def _build_crosscontrol_page(self) -> Gtk.Widget:
            page = Adw.PreferencesPage()
            group = Adw.PreferencesGroup(
                title="Multi-Device Cross Control",
                description="Move cursor seamlessly: Motorola Phone <-> Pop!_OS <-> Lenovo Tablet",
            )
            for label, sub in [
                ("Left Edge -> Motorola Phone", "Move cursor past left edge of Pop!_OS to control phone"),
                ("Right Edge -> Lenovo Tablet", "Move cursor past right edge of Pop!_OS to control tablet"),
                ("Clipboard Sync", "Automatic Wayland / X11 <-> Android clipboard sharing"),
            ]:
                row = Adw.ActionRow(title=label, subtitle=sub)
                switch = Gtk.Switch(active=True, valign=Gtk.Align.CENTER)
                row.add_suffix(switch)
                group.add(row)
            page.add(group)
            return page

        def _build_media_page(self) -> Gtk.Widget:
            page = Adw.PreferencesPage()
            group = Adw.PreferencesGroup(
                title="Screen Mirroring, App Stream & Virtual Webcam",
                description="Uses scrcpy + PipeWire + v4l2loopback (/dev/video10)",
            )
            mirror_row = Adw.ActionRow(
                title="Mirror Connected Device Screen",
                subtitle="Launch scrcpy window with PipeWire audio forwarding",
            )
            mirror_btn = Gtk.Button(label="Launch Mirror", valign=Gtk.Align.CENTER)
            mirror_btn.connect("clicked", lambda _b: subprocess.Popen(["scrcpy"]))
            mirror_row.add_suffix(mirror_btn)
            group.add(mirror_row)

            cam_row = Adw.ActionRow(
                title="Phone/Tablet as Pop!_OS Webcam",
                subtitle="Streams camera feed to /dev/video10 (SmartKonnect Virtual Camera)",
            )
            cam_btn = Gtk.Button(label="Start Webcam", valign=Gtk.Align.CENTER)
            cam_btn.connect(
                "clicked",
                lambda _b: subprocess.Popen(
                    ["scrcpy", "--video-source=camera", "--v4l2-sink=/dev/video10", "--no-playback"]
                ),
            )
            cam_row.add_suffix(cam_btn)
            group.add(cam_row)
            page.add(group)
            return page

        def _build_vault_page(self) -> Gtk.Widget:
            page = Adw.PreferencesPage()
            group = Adw.PreferencesGroup(
                title="SmartKonnect Vault",
                description=f"Shared folder: {self.vault.vault_dir}",
            )
            open_row = Adw.ActionRow(title="Open SmartKonnectVault Folder", subtitle=str(self.vault.vault_dir))
            open_btn = Gtk.Button(label="Open", valign=Gtk.Align.CENTER)
            open_btn.connect("clicked", lambda _b: subprocess.Popen(["xdg-open", str(self.vault.vault_dir)]))
            open_row.add_suffix(open_btn)
            group.add(open_row)

            for item in self.vault.list_vault_files()[:15]:
                group.add(Adw.ActionRow(title=item["name"], subtitle=f"{item['size']} bytes"))
            page.add(group)
            return page

        def _build_drivers_page(self) -> Gtk.Widget:
            page = Adw.PreferencesPage()
            group = Adw.PreferencesGroup(
                title="Pop!_OS Driver & Subsystem Health",
                description="Kernel modules & services mapped from Windows SmartKonnect for Linux",
            )
            install_row = Adw.ActionRow(
                title="Enable All Pop!_OS Drivers",
                subtitle="Installs v4l2loopback, uinput, pipewire, fuse3, adb, scrcpy, bluez, avahi",
            )
            install_btn = Gtk.Button(label="Run Setup", valign=Gtk.Align.CENTER)
            install_btn.add_css_class("suggested-action")
            install_btn.connect("clicked", lambda _b: enable_drivers_interactive())
            install_row.add_suffix(install_btn)
            group.add(install_row)

            for res in check_all_drivers():
                badge = "OK" if res.ok else "MISSING"
                group.add(
                    Adw.ActionRow(
                        title=f"[{badge}] {res.name} ({res.linux_subsystem})",
                        subtitle=f"Windows: {res.windows_equivalent} | {res.detail}",
                    )
                )
            page.add(group)
            return page

    class SmartKonnectApp(Adw.Application):
        def __init__(self) -> None:
            super().__init__(application_id="io.github.smartkonnect.Linux")

        def do_activate(self) -> None:
            win = SmartKonnectWindow(self)
            win.present()

    app = SmartKonnectApp()
    app.run(sys.argv)


if __name__ == "__main__":
    main()

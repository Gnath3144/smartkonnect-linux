# SmartKonnect for Linux (`smartkonnect-linux`)

> **Lenovo Smart Connect for Linux and Motorola devices — completely free for Linux devices. Try this GitHub repo and thank me later!**

A native Pop!_OS multi-device continuity suite inspired by Motorola / Lenovo Smart Connect, built after analyzing the local Smart Connect (`9.0.4.003.000`) installation (`plugins.json`, `html/assets/*`, and Windows kernel drivers).

## Feature & Driver Mapping (Windows -> Pop!_OS)

| SmartKonnect for Linux Feature | Windows Driver / Plugin | Pop!_OS Subsystem / Package |
|---|---|---|
| **Cross Control** (Phone <-> PC <-> Tablet cursor) | `lenovoDriverHid.dll`, `LenovoKbfilter.sys` | `/dev/uinput` + `evdev` + `ydotool` + WebSocket/ADB |
| **Virtual Webcam** | `RFCamera.sys`, `RFCameraMft0.dll`, `VirtualCameraPlugin.dll` | `v4l2loopback-dkms` (`/dev/video10`) + `scrcpy`/`ffmpeg` |
| **Screen Mirror & App Stream** | `lenovoDisplayUmode1_2.dll`, `AppStream.dll`, `ScreenSharePlugin.exe` | `scrcpy --new-display` + `adb` + `PipeWire` |
| **Audio Routing** | `lenovoDriverAudio.sys` | `pipewire`, `pipewire-pulse`, `snd-aloop` |
| **Share Hub & Vault** | `RFDriveFs2.sys`, `dokan2.dll`, `libnfs.dll`, `VaultPlugin.exe` | `fuse3`, `sshfs`, `~/SmartKonnectVault`, HTTP Share Hub |
| **Clipboard Sync** | `ClipBoard.dll` | `wl-clipboard` (Wayland/COSMIC) & `xclip` (X11) |
| **Discovery & Pairing** | `BtHci.exe`, `ludp.dll`, `Firewall.exe` | `avahi-daemon` (`_smartkonnect._tcp.local.`), `bluez`, `ufw` |
| **Desktop UI** | `libcef.dll` + Vue frontend (`window.jsbridge`) | Native **GTK4 / libadwaita** (`smartkonnect-ui`) |

## Multi-Distro Packages & Installation

### Pop!_OS / Ubuntu / Debian / Linux Mint (`.deb`)
```bash
cd smartkonnect-linux
sudo bash scripts/install-linux-drivers.sh
bash scripts/build-all-packages.sh
sudo dpkg -i build/smartkonnect-linux_1.0.0_all.deb
```
Distro-tagged `.deb` artifacts are also generated in `build/` (`ubuntu-24.04`, `debian-12`, `popos-24.04`, `linuxmint-22`).

### Fedora / Nobara / RHEL (`.rpm`)
```bash
sudo dnf install -y python3-gobject gtk4 libadwaita webkitgtk6.0 python3-evdev python3-zeroconf python3-aiohttp python3-websockets android-tools ffmpeg pipewire wireplumber fuse3 fuse-sshfs bluez avahi wl-clipboard xclip libnotify rpm-build
rpmbuild -bb packaging/smartkonnect-linux.spec
```

### Arch Linux / Manjaro / EndeavourOS (`PKGBUILD`)
```bash
cd packaging/arch
makepkg -si
```

### Universal Linux (`.tar.gz`)
```bash
tar -xzf build/smartkonnect-linux-1.0.0-linux.tar.gz
cd smartkonnect-linux-1.0.0-linux
./install.sh
```

Launch **Smart Connect** from your app launcher (or run `smartkonnect-ui`), and verify drivers with:
```bash
smartkonnect-cli drivers
```

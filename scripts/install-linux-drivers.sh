#!/usr/bin/env bash
# SmartKonnect for Linux — Kernel Driver & System Dependency Installer
# Maps Windows SmartKonnect for Linux drivers (RFCamera, RFDriveFs/Dokan, lenovoDisplayUmode,
# lenovoDriverAudio, lenovoDriverHid/LenovoKbfilter) to native Linux/Pop!_OS subsystems.

set -euo pipefail

if [[ "${EUID}" -ne 0 ]]; then
  echo "Please run as root (e.g. sudo $0)"
  exit 1
fi

echo "==> [1/6] Updating APT package index..."
apt-get update -y

echo "==> [2/6] Installing Pop!_OS / Ubuntu system & driver packages..."
DEBIAN_FRONTEND=noninteractive apt-get install -y \
  python3 python3-pip python3-venv python3-gi python3-gi-cairo \
  gir1.2-gtk-4.0 gir1.2-adw-1 gir1.2-webkit-6.0 gir1.2-notify-0.7 \
  python3-evdev python3-zeroconf python3-aiohttp python3-websockets \
  python3-pil python3-xlib python3-dbus \
  v4l2loopback-dkms v4l2loopback-utils v4l-utils ffmpeg \
  pipewire pipewire-pulse wireplumber pulseaudio-utils \
  gstreamer1.0-tools gstreamer1.0-plugins-base gstreamer1.0-plugins-good \
  gstreamer1.0-plugins-bad gstreamer1.0-libav \
  fuse3 sshfs nfs-common \
  adb scrcpy \
  bluez blueman avahi-daemon avahi-utils \
  wl-clipboard xclip xdotool ydotool \
  libnotify-bin

echo "==> [3/6] Configuring kernel modules (v4l2loopback, uinput, snd-aloop)..."
cat <<'EOF' > /etc/modules-load.d/smartkonnect-linux.conf
# Virtual camera (replaces RFCamera.sys)
v4l2loopback
# Virtual HID / Cross Control mouse & keyboard (replaces lenovoDriverHid.dll / LenovoKbfilter.sys)
uinput
# Virtual audio loopback (replaces lenovoDriverAudio.sys)
snd-aloop
EOF

cat <<'EOF' > /etc/modprobe.d/smartconnect-v4l2loopback.conf
options v4l2loopback devices=1 video_nr=10 card_label="SmartKonnect Virtual Camera" exclusive_caps=1
EOF

modprobe v4l2loopback devices=1 video_nr=10 card_label="SmartKonnect Virtual Camera" exclusive_caps=1 || true
modprobe uinput || true
modprobe snd-aloop || true

echo "==> [4/6] Configuring udev rules for /dev/uinput & Android USB (ADB)..."
cat <<'EOF' > /etc/udev/rules.d/99-smartkonnect-linux.rules
# Allow input group to inject Cross Control events via uinput and uhid
KERNEL=="uinput", MODE="0660", GROUP="input", OPTIONS+="static_node=uinput"
KERNEL=="uhid", MODE="0660", GROUP="input", OPTIONS+="static_node=uhid"
# Allow video group to write to SmartKonnect Virtual Camera
KERNEL=="video10", MODE="0660", GROUP="video"
# Motorola (22b8) and Lenovo (17ef) Android USB debugging permissions
SUBSYSTEM=="usb", ATTR{idVendor}=="22b8", MODE="0666", GROUP="plugdev"
SUBSYSTEM=="usb", ATTR{idVendor}=="17ef", MODE="0666", GROUP="plugdev"
EOF

udevadm control --reload-rules
udevadm trigger

TARGET_USER="${SUDO_USER:-$USER}"
if [[ -n "${TARGET_USER}" && "${TARGET_USER}" != "root" ]]; then
  echo "==> [5/6] Adding user '${TARGET_USER}' to input, video, and plugdev groups..."
  usermod -aG input,video,plugdev "${TARGET_USER}" || true
fi

echo "==> [6/6] Enabling Avahi (mDNS) & Bluetooth services and opening firewall ports..."
systemctl enable --now avahi-daemon || true
systemctl enable --now bluetooth || true

if command -v ufw >/dev/null 2>&1 && ufw status | grep -q "Status: active"; then
  # Discovery (mDNS + SmartKonnect for Linux UDP/TCP ports)
  ufw allow 5353/udp comment "SmartKonnect mDNS Discovery" || true
  ufw allow 8765:8775/tcp comment "SmartKonnect Control & File Hub" || true
  ufw allow 27183:27199/tcp comment "SmartKonnect Screen & Camera Stream" || true
fi

echo ""
echo "Driver & dependency setup complete!"
echo "NOTE: Log out and log back in (or reboot) for input/video group permissions to take effect."

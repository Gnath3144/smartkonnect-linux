Name:           smartkonnect-linux
Version:        1.0.0
Release:        1%{?dist}
Summary:        Lenovo Smart Connect for Linux and Motorola devices

License:        MIT
URL:            https://github.com/Gnath3144/smartkonnect-linux
BuildArch:      noarch

Requires:       python3 >= 3.10
Requires:       python3-gobject
Requires:       gtk4
Requires:       libadwaita
Requires:       webkitgtk6.0
Requires:       python3-evdev
Requires:       python3-zeroconf
Requires:       python3-aiohttp
Requires:       python3-websockets
Requires:       android-tools
Requires:       ffmpeg
Requires:       pipewire
Requires:       wireplumber
Requires:       fuse3
Requires:       fuse-sshfs
Requires:       bluez
Requires:       avahi
Requires:       wl-clipboard
Requires:       xclip
Requires:       libnotify

%description
Multi-device continuity suite for Linux (Pop!_OS, Ubuntu, Debian, Fedora, Arch)
supporting Motorola phones and Lenovo tablets: Cross Control cursor sharing,
virtual webcam (v4l2loopback), clipboard sync, file sharing / Vault, screen
mirroring, app streaming, and desktop notifications.

%install
mkdir -p %{buildroot}%{python3_sitelib}
cp -r smartkonnect_linux %{buildroot}%{python3_sitelib}/
mkdir -p %{buildroot}%{_bindir}
for entry in smartkonnect-daemon:daemon smartkonnect-ui:ui smartkonnect-cli:cli; do
  bin_name="${entry%%:*}"
  mod_name="${entry##*:}"
  cat <<EOF > %{buildroot}%{_bindir}/${bin_name}
#!/usr/bin/python3
from smartkonnect_linux.${mod_name} import main
if __name__ == "__main__":
    main()
EOF
  chmod 0755 %{buildroot}%{_bindir}/${bin_name}
done
install -Dm644 packaging/smartkonnect-linux.desktop %{buildroot}%{_datadir}/applications/smartkonnect-linux.desktop
install -Dm644 packaging/smartkonnect-daemon.service %{buildroot}%{_userunitdir}/smartkonnect-daemon.service

%files
%{python3_sitelib}/smartkonnect_linux
%{_bindir}/smartkonnect-daemon
%{_bindir}/smartkonnect-ui
%{_bindir}/smartkonnect-cli
%{_datadir}/applications/smartkonnect-linux.desktop
%{_userunitdir}/smartkonnect-daemon.service

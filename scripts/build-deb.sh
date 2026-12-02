#!/usr/bin/env bash
# Build smartkonnect-linux_1.0.0_all.deb on Pop!_OS / Ubuntu
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PKG_DIR="${ROOT_DIR}/build/smartkonnect-linux_1.0.0_all"

rm -rf "${PKG_DIR}"
mkdir -p "${PKG_DIR}/DEBIAN" \
  "${PKG_DIR}/usr/lib/python3/dist-packages" \
  "${PKG_DIR}/usr/bin" \
  "${PKG_DIR}/usr/share/applications" \
  "${PKG_DIR}/usr/lib/systemd/user" \
  "${PKG_DIR}/usr/share/smartkonnect-linux"

cp -r "${ROOT_DIR}/smartkonnect_linux" "${PKG_DIR}/usr/lib/python3/dist-packages/"
cp "${ROOT_DIR}/debian/control" "${PKG_DIR}/DEBIAN/control"
cp "${ROOT_DIR}/debian/postinst" "${PKG_DIR}/DEBIAN/postinst"
chmod 0755 "${PKG_DIR}/DEBIAN/postinst"

cp "${ROOT_DIR}/scripts/install-linux-drivers.sh" "${PKG_DIR}/usr/share/smartkonnect-linux/"
chmod 0755 "${PKG_DIR}/usr/share/smartkonnect-linux/install-linux-drivers.sh"
cp "${ROOT_DIR}/packaging/smartkonnect-linux.desktop" "${PKG_DIR}/usr/share/applications/"
cp "${ROOT_DIR}/packaging/smartkonnect-daemon.service" "${PKG_DIR}/usr/lib/systemd/user/"

for entry in smartkonnect-daemon:daemon smartkonnect-ui:ui smartkonnect-cli:cli; do
  bin_name="${entry%%:*}"
  mod_name="${entry##*:}"
  cat <<EOF > "${PKG_DIR}/usr/bin/${bin_name}"
#!/usr/bin/env python3
from smartkonnect_linux.${mod_name} import main
if __name__ == "__main__":
    main()
EOF
  chmod 0755 "${PKG_DIR}/usr/bin/${bin_name}"
done

dpkg-deb --build "${PKG_DIR}" "${ROOT_DIR}/build/smartkonnect-linux_1.0.0_all.deb"
echo "Built ${ROOT_DIR}/build/smartkonnect-linux_1.0.0_all.deb"

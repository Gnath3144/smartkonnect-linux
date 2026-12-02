#!/usr/bin/env bash
# Build multi-distro packages for SmartKonnect for Linux:
#   - Debian / Ubuntu / Pop!_OS / Linux Mint (.deb)
#   - Universal Linux tarball (.tar.gz + install.sh)
#   - Fedora / RHEL (.rpm, when rpmbuild is installed)
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VERSION="1.0.0"

echo "==> Building Debian / Ubuntu / Pop!_OS / Mint .deb packages..."
bash "${ROOT_DIR}/scripts/build-deb.sh"
for distro in ubuntu-24.04 debian-12 popos-24.04 linuxmint-22; do
  cp "${ROOT_DIR}/build/smartkonnect-linux_${VERSION}_all.deb" \
     "${ROOT_DIR}/build/smartkonnect-linux_${VERSION}_${distro}_all.deb"
done

echo "==> Building Universal Linux tarball..."
TAR_DIR="${ROOT_DIR}/build/smartkonnect-linux-${VERSION}-linux"
rm -rf "${TAR_DIR}"
mkdir -p "${TAR_DIR}"
cp -r "${ROOT_DIR}/smartkonnect_linux" "${ROOT_DIR}/packaging" "${ROOT_DIR}/scripts" \
      "${ROOT_DIR}/pyproject.toml" "${ROOT_DIR}/README.md" "${TAR_DIR}/"
rm -rf "${TAR_DIR}/packaging/html" "${TAR_DIR}/packaging/SmartConnect.ico"
cat <<'EOF' > "${TAR_DIR}/install.sh"
#!/usr/bin/env bash
set -euo pipefail
PREFIX="${PREFIX:-/usr/local}"
SITE_PKG=$(python3 -c "import site; print(site.getsitepackages()[0])")
sudo mkdir -p "${SITE_PKG}" "${PREFIX}/bin" "${PREFIX}/share/applications"
sudo cp -r smartkonnect_linux "${SITE_PKG}/"
for entry in smartkonnect-daemon:daemon smartkonnect-ui:ui smartkonnect-cli:cli; do
  bin_name="${entry%%:*}"
  mod_name="${entry##*:}"
  sudo tee "${PREFIX}/bin/${bin_name}" >/dev/null <<EOB
#!/usr/bin/python3
from smartkonnect_linux.${mod_name} import main
if __name__ == "__main__":
    main()
EOB
  sudo chmod 0755 "${PREFIX}/bin/${bin_name}"
done
sudo cp packaging/smartkonnect-linux.desktop "${PREFIX}/share/applications/"
echo "Installed SmartKonnect for Linux to ${PREFIX}"
EOF
chmod 0755 "${TAR_DIR}/install.sh"
tar -C "${ROOT_DIR}/build" -czf "${ROOT_DIR}/build/smartkonnect-linux-${VERSION}-linux.tar.gz" "smartkonnect-linux-${VERSION}-linux"

if command -v rpmbuild >/dev/null 2>&1; then
  echo "==> Building Fedora/RHEL .rpm..."
  rpmbuild -bb "${ROOT_DIR}/packaging/smartkonnect-linux.spec" || true
else
  echo "==> Skipping .rpm build (rpmbuild not installed; spec available at packaging/smartkonnect-linux.spec)"
fi

echo "==> Build outputs in ${ROOT_DIR}/build:"
ls -lh "${ROOT_DIR}/build/"*.deb "${ROOT_DIR}/build/"*.tar.gz

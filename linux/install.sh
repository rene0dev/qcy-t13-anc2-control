#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BIN_DIR="${HOME}/.local/bin"
APP_DIR="${HOME}/.local/share/applications"
HICOLOR_DIR="${HOME}/.local/share/icons/hicolor"
SVG_SRC="${SCRIPT_DIR}/assets/qcy-t13-anc2-control.svg"

mkdir -p "$BIN_DIR" "$APP_DIR" \
    "${HICOLOR_DIR}/scalable/apps" \
    "${HICOLOR_DIR}/64x64/apps" \
    "${HICOLOR_DIR}/128x128/apps" \
    "${HICOLOR_DIR}/256x256/apps"

cat > "${BIN_DIR}/qcy-t13-anc2-control" <<EOF
#!/usr/bin/env bash
exec python3 "${SCRIPT_DIR}/run.py" "\$@"
EOF
chmod +x "${BIN_DIR}/qcy-t13-anc2-control"

cp "$SVG_SRC" "${HICOLOR_DIR}/scalable/apps/qcy-t13-anc2-control.svg"

if [[ ! -f "${HICOLOR_DIR}/index.theme" && -f /usr/share/icons/hicolor/index.theme ]]; then
    cp /usr/share/icons/hicolor/index.theme "${HICOLOR_DIR}/index.theme"
fi

python3 - "$SVG_SRC" "$HICOLOR_DIR" <<'PY'
import os, sys
from PyQt6.QtGui import QIcon
from PyQt6.QtWidgets import QApplication

svg_path, hicolor_dir = sys.argv[1], sys.argv[2]
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
app = QApplication([])
icon = QIcon(svg_path)
if icon.isNull():
    raise SystemExit("Erro: falha ao carregar SVG da logo.")
for size in (64, 128, 256):
    out = os.path.join(hicolor_dir, f"{size}x{size}", "apps", "qcy-t13-anc2-control.png")
    pix = icon.pixmap(size, size)
    pix.save(out, "PNG")
PY

cat > "${APP_DIR}/qcy-t13-anc2-control.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=QCY T13 ANC2 Control
Comment=Controle BLE (bateria, ANC, Modo Jogo/Sono e EQ) para QCY T13 ANC2
Exec=${BIN_DIR}/qcy-t13-anc2-control
Icon=qcy-t13-anc2-control
Terminal=false
Categories=AudioVideo;Audio;Utility;
StartupWMClass=qcy-t13-anc2-control
EOF

if command -v gtk-update-icon-cache >/dev/null 2>&1 && [[ -f "${HICOLOR_DIR}/index.theme" ]]; then
    gtk-update-icon-cache -f -t "$HICOLOR_DIR" >/dev/null 2>&1 || true
fi
if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database "$APP_DIR" >/dev/null 2>&1 || true
fi
if command -v kbuildsycoca6 >/dev/null 2>&1; then
    kbuildsycoca6 --noincremental >/dev/null 2>&1 || true
fi

echo "Instalado com sucesso!"
echo "- Executável: ${BIN_DIR}/qcy-t13-anc2-control"
echo "- Atalho:     ${APP_DIR}/qcy-t13-anc2-control.desktop"
echo "- Ícones:     ${HICOLOR_DIR}/{scalable,64x64,128x128,256x256}/apps/qcy-t13-anc2-control.*"
echo ""
echo "Verificando dependências Python/BlueZ..."
python3 - <<'PY'
missing = []
for mod in ("PyQt6", "dbus", "gi"):
    try:
        __import__(mod)
    except Exception:
        missing.append(mod)
if missing:
    print("AVISO - Módulos faltando:", ", ".join(missing))
    print("No Arch Linux:   sudo pacman -S python-pyqt6 python-dbus python-gobject bluez bluez-utils")
    print("No Ubuntu/Debian: sudo apt install python3-pyqt6 python3-dbus python3-gi bluez")
    exit(1)
else:
    print("Todas as dependências Python estão instaladas!")
PY

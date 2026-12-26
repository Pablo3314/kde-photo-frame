#!/usr/bin/env bash
# Desinstalador de Marco de Fotos (sin privilegios de root).
#
# Uso:
#   ./uninstall.sh          Quita la aplicación, el lanzador, el widget, los accesos
#                           directos y el servicio. Conserva tus fotos importadas,
#                           la caché y la configuración.
#   ./uninstall.sh --purge  Además borra ~/.config/photoframe y todos los datos
#                           (~/.local/share/photoframe): álbumes, fotos, caché y
#                           credenciales de Google.
set -euo pipefail

PLASMOID_ID="org.pablo.photoframe"
DATA_HOME="${XDG_DATA_HOME:-$HOME/.local/share}"
CONFIG_HOME="${XDG_CONFIG_HOME:-$HOME/.config}"

INSTALL_DIR="$DATA_HOME/photoframe"
APP_DIR="$INSTALL_DIR/app"
BIN_DIR="$HOME/.local/bin"
PLASMOID_DIR="$DATA_HOME/plasma/plasmoids"
SYSTEMD_DIR="$CONFIG_HOME/systemd/user"
APPLICATIONS_DIR="$DATA_HOME/applications"
ICON_DIR="$DATA_HOME/icons/hicolor/scalable/apps"
CONFIG_DIR="$CONFIG_HOME/photoframe"

PURGE=0
for arg in "$@"; do
    case "$arg" in
        --purge) PURGE=1 ;;
        -h|--help)
            awk 'NR > 1 && /^#/ { sub(/^# ?/, ""); print; next } NR > 1 { exit }' "$0"
            exit 0
            ;;
        *)
            echo "Opción desconocida: $arg (usa --help)" >&2
            exit 2
            ;;
    esac
done

echo "==> Desinstalando Marco de Fotos"

# --------------------------------------------------------------- servicio
if command -v systemctl >/dev/null 2>&1; then
    systemctl --user disable --now photoframe.service >/dev/null 2>&1 || true
fi
rm -f "$SYSTEMD_DIR/photoframe.service"
if command -v systemctl >/dev/null 2>&1; then
    systemctl --user daemon-reload >/dev/null 2>&1 || true
fi

# ---------------------------------------------------------------- widget
if command -v kpackagetool6 >/dev/null 2>&1; then
    kpackagetool6 --type Plasma/Applet -r "$PLASMOID_ID" >/dev/null 2>&1 || true
fi
rm -rf "${PLASMOID_DIR:?}/$PLASMOID_ID"

# ---------------------------------------------------- app, lanzador, accesos
rm -rf "${APP_DIR:?}"
rm -f "$BIN_DIR/photoframe"
rm -f "$APPLICATIONS_DIR/photoframe.desktop" "$APPLICATIONS_DIR/photoframe-asistente.desktop"
rm -f "$ICON_DIR/photoframe.svg"
if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database "$APPLICATIONS_DIR" >/dev/null 2>&1 || true
fi

if [ "$PURGE" -eq 1 ]; then
    rm -rf "${INSTALL_DIR:?}" "${CONFIG_DIR:?}"
    echo "    Datos y configuración eliminados (--purge)."
else
    echo "    Se conservan tus datos en $INSTALL_DIR y la configuración en $CONFIG_DIR."
    echo "    Usa «./uninstall.sh --purge» si quieres borrarlos también."
fi

echo "==> Marco de Fotos desinstalado. Si el widget sigue en el escritorio, quítalo"
echo "    con clic derecho → Quitar (o reinicia Plasma)."

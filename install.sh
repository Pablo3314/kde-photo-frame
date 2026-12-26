#!/usr/bin/env bash
# Instalador de Marco de Fotos para KDE Plasma 6 (sin privilegios de root).
#
# Uso:
#   ./install.sh                 Instala la app, el lanzador, el widget de Plasma,
#                                los accesos directos y el servicio systemd de usuario.
#   ./install.sh --no-plasmoid   No instala/actualiza el widget de Plasma.
#   ./install.sh --no-service    No crea ni activa el servicio systemd.
#   ./install.sh --no-desktop    No crea los accesos directos del menú de aplicaciones.
#
# Variables opcionales:
#   PHOTOFRAME_PYTHON=/ruta/a/python3   Intérprete que ejecutará el servicio.
set -euo pipefail

APP_ID="photoframe"
PLASMOID_ID="org.pablo.photoframe"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PYTHON_BIN="${PHOTOFRAME_PYTHON:-python3}"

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

INSTALL_SERVICE=1
INSTALL_PLASMOID=1
INSTALL_DESKTOP=1

for arg in "$@"; do
    case "$arg" in
        --no-service|--no-systemd) INSTALL_SERVICE=0 ;;
        --no-plasmoid) INSTALL_PLASMOID=0 ;;
        --no-desktop) INSTALL_DESKTOP=0 ;;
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

echo "==> Marco de Fotos · instalación en el usuario actual"

# ------------------------------------------------------------ comprobaciones
if ! command -v "$PYTHON_BIN" >/dev/null 2>&1; then
    echo "Error: no se encontró el intérprete '$PYTHON_BIN'." >&2
    exit 1
fi

if ! "$PYTHON_BIN" -c "import requests, PIL" >/dev/null 2>&1; then
    echo "Error: faltan dependencias de Python (requests y Pillow)." >&2
    echo "  Debian/Ubuntu:  sudo apt install python3-requests python3-pil" >&2
    echo "  o con pip:      $PYTHON_BIN -m pip install --user -r \"$SCRIPT_DIR/requirements.txt\"" >&2
    exit 1
fi

if ! "$PYTHON_BIN" -c "import PySide6.QtQuick" >/dev/null 2>&1; then
    echo "Aviso: no se encontró PySide6 (QtQuick). El asistente y el widget de Plasma"
    echo "       funcionarán, pero la ventana a pantalla completa no se podrá abrir."
    echo "       Instálalo con:  sudo apt install python3-pyside6.qml"
    echo "       o con:          $PYTHON_BIN -m pip install --user PySide6"
fi

# ----------------------------------------------------------------- copia
echo "==> Copiando la aplicación en $APP_DIR"
mkdir -p "$APP_DIR" "$BIN_DIR"
for item in backend frame plasmoid assets; do
    if [ ! -d "$SCRIPT_DIR/$item" ]; then
        echo "Error: falta el directorio $SCRIPT_DIR/$item" >&2
        exit 1
    fi
    rm -rf "${APP_DIR:?}/$item"
    cp -a "$SCRIPT_DIR/$item" "$APP_DIR/$item"
done
find "$APP_DIR" -type d -name "__pycache__" -prune -exec rm -rf {} + 2>/dev/null || true
if [ -f "$SCRIPT_DIR/README.md" ]; then
    cp -a "$SCRIPT_DIR/README.md" "$APP_DIR/README.md"
fi
if [ -d "$SCRIPT_DIR/docs" ]; then
    rm -rf "${APP_DIR:?}/docs"
    cp -a "$SCRIPT_DIR/docs" "$APP_DIR/docs"
fi
"$PYTHON_BIN" -m compileall -q "$APP_DIR/backend" "$APP_DIR/frame" >/dev/null 2>&1 || true

# --------------------------------------------------------------- lanzador
echo "==> Creando el lanzador $BIN_DIR/photoframe"
cat > "$BIN_DIR/photoframe" <<EOF
#!/bin/sh
# Lanzador de Marco de Fotos (generado por install.sh)
APP_DIR="$APP_DIR"
export PYTHONPATH="\$APP_DIR\${PYTHONPATH:+:\$PYTHONPATH}"
exec "$PYTHON_BIN" -m backend "\$@"
EOF
chmod 755 "$BIN_DIR/photoframe"

# ---------------------------------------------------------------- icono
if [ -f "$SCRIPT_DIR/assets/photoframe.svg" ]; then
    mkdir -p "$ICON_DIR"
    cp -a "$SCRIPT_DIR/assets/photoframe.svg" "$ICON_DIR/photoframe.svg"
fi

# ------------------------------------------------------ accesos directos
if [ "$INSTALL_DESKTOP" -eq 1 ]; then
    echo "==> Creando accesos directos en $APPLICATIONS_DIR"
    mkdir -p "$APPLICATIONS_DIR"
    cat > "$APPLICATIONS_DIR/photoframe.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=Marco de Fotos
Name[en]=Photo Frame
Comment=Marco de fotos de Google Fotos a pantalla completa
Comment[en]=Fullscreen Google Photos photo frame
Exec="$BIN_DIR/photoframe" frame
Icon=photoframe
Terminal=false
Categories=Graphics;Photography;Viewer;
Keywords=fotos;google;marco;slideshow;plasma;
StartupNotify=true
EOF
    cat > "$APPLICATIONS_DIR/photoframe-asistente.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=Asistente de Marco de Fotos
Name[en]=Photo Frame Setup
Comment=Configura álbumes, aspecto y clima de Marco de Fotos
Comment[en]=Configure albums, appearance and weather for Photo Frame
Exec="$BIN_DIR/photoframe" setup
Icon=photoframe
Terminal=false
Categories=Settings;Graphics;
Keywords=fotos;google;marco;configuracion;
StartupNotify=true
EOF
    if command -v update-desktop-database >/dev/null 2>&1; then
        update-desktop-database "$APPLICATIONS_DIR" >/dev/null 2>&1 || true
    fi
fi

# -------------------------------------------------------------- widget
if [ "$INSTALL_PLASMOID" -eq 1 ]; then
    echo "==> Instalando el widget de Plasma ($PLASMOID_ID)"
    if command -v kpackagetool6 >/dev/null 2>&1; then
        if [ -d "$PLASMOID_DIR/$PLASMOID_ID" ]; then
            kpackagetool6 --type Plasma/Applet -u "$SCRIPT_DIR/plasmoid" >/dev/null 2>&1 \
                || kpackagetool6 --type Plasma/Applet -i "$SCRIPT_DIR/plasmoid" >/dev/null
        else
            kpackagetool6 --type Plasma/Applet -i "$SCRIPT_DIR/plasmoid" >/dev/null
        fi
        echo "    Widget instalado (reinicia Plasma o vuelve a añadirlo si ya lo tenías)."
    else
        echo "    Aviso: kpackagetool6 no está disponible; copiando el paquete a mano."
        rm -rf "${PLASMOID_DIR:?}/$PLASMOID_ID"
        mkdir -p "$PLASMOID_DIR"
        cp -a "$SCRIPT_DIR/plasmoid" "$PLASMOID_DIR/$PLASMOID_ID"
    fi
fi

# -------------------------------------------------------------- servicio
SERVICE_ACTIVE=0
if [ "$INSTALL_SERVICE" -eq 1 ]; then
    mkdir -p "$SYSTEMD_DIR"
    echo "==> Creando el servicio systemd de usuario ($SYSTEMD_DIR/photoframe.service)"
    cat > "$SYSTEMD_DIR/photoframe.service" <<EOF
[Unit]
Description=Marco de Fotos (servicio local para Google Fotos)
Documentation=file://$APP_DIR/README.md
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
WorkingDirectory=$APP_DIR
Environment=PYTHONPATH=$APP_DIR
Environment=PYTHONUNBUFFERED=1
Environment=PYTHONUTF8=1
ExecStart=$PYTHON_BIN -m backend serve
Restart=on-failure
RestartSec=3
NoNewPrivileges=yes
PrivateTmp=yes

[Install]
WantedBy=default.target
EOF
    if command -v systemctl >/dev/null 2>&1; then
        if systemctl --user daemon-reload >/dev/null 2>&1 \
            && systemctl --user enable photoframe.service >/dev/null 2>&1 \
            && systemctl --user restart photoframe.service >/dev/null 2>&1; then
            SERVICE_ACTIVE=1
            echo "    Servicio activado y en ejecución."
        else
            echo "    Aviso: no se pudo activar el servicio con systemctl --user."
            echo "    Actívalo manualmente con:"
            echo "      systemctl --user daemon-reload"
            echo "      systemctl --user enable --now photoframe.service"
        fi
    else
        echo "    Aviso: systemctl no está disponible. Arranca el servicio con:"
        echo "      photoframe serve"
    fi
fi

# ---------------------------------------------------------------- resumen
URL="http://127.0.0.1:8765"
echo
echo "==> Marco de Fotos instalado."
echo "    Aplicación:  $APP_DIR"
echo "    Datos:       $INSTALL_DIR  (biblioteca y caché)"
echo "    Config:      $CONFIG_DIR/config.json"
echo "    Lanzador:    $BIN_DIR/photoframe"
echo
if [ "$SERVICE_ACTIVE" -eq 1 ]; then
    if command -v curl >/dev/null 2>&1; then
        for _ in 1 2 3 4 5 6 7 8 9 10; do
            if curl -fsS --max-time 2 "$URL/healthz" >/dev/null 2>&1; then
                echo "    Servicio respondiendo en $URL"
                break
            fi
            sleep 0.5
        done
    fi
fi
cat <<EOF
    Pasos siguientes:
      1. Abre el asistente:      $URL
         (o ejecuta «photoframe setup» / «Asistente de Marco de Fotos»)
      2. Añade un álbum compartido público de Google Fotos o conecta la
         Picker API oficial (ver docs/GOOGLE_PICKER.md).
      3. Añade el widget «Marco de Fotos» al escritorio de Plasma
         (clic derecho en el escritorio → Añadir elementos → Gráficos).
      4. Para abrirlo a pantalla completa: botón ⛶ del widget, doble clic
         sobre él, «photoframe frame» o el acceso «Marco de Fotos».
EOF
if ! echo ":$PATH:" | grep -q ":$BIN_DIR:"; then
    echo
    echo "    Nota: $BIN_DIR no está en tu PATH. Añádelo o usa la ruta completa."
fi

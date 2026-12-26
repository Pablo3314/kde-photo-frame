# Marco de Fotos para KDE Plasma 6

**Repositorio oficial:** [github.com/Pablo3314/kde-photo-frame](https://github.com/Pablo3314/kde-photo-frame) · **Autor y mantenedor:** Pablo ([@Pablo3314](https://github.com/Pablo3314)) · **Licencia:** `GPL-3.0-or-later`

> Este es el repositorio **oficial** del proyecto. Todos los cambios, reportes de errores y *Pull Requests* son revisados y aprobados personalmente por Pablo ([@Pablo3314](https://github.com/Pablo3314)). Consulta [CONTRIBUTING.md](CONTRIBUTING.md) antes de colaborar.

Widget de **KDE Plasma 6** (`org.pablo.photoframe`) que se conecta a **Google Fotos** y ofrece un marco de fotos estilo Android: pase de diapositivas aleatorio con esquinas redondeadas, color de acento del sistema KDE, controles tipo reproductor de vídeo y vista a pantalla completa con reloj, fecha y clima.

## Características

- **Todo configurable desde el propio widget** (clic derecho → *Configurar Marco de Fotos…*):
  - **Fotos:** modo web (toda la galería sin descargarla), álbumes compartidos, Google Photos Picker API oficial y resumen con botón *Sincronizar todo*.
  - **Aspecto:** tiempo entre fotos, transición (fundido / *Ken Burns*), encuadre, orden aleatorio, reloj, fecha, formato 24 h, esquina del reloj, clima, información de la foto y oscurecimiento.
  - **Clima:** activación, detección aproximada por IP, coordenadas exactas, lugar y vista previa actual (vía Open-Meteo, sin clave de API).
  - **General:** dirección del servicio local (`backendUrl`), prueba de conexión, intervalo de resincronización y límite de caché de imágenes.
- **Doble clic para pantalla completa:** un doble clic sobre el widget o sobre su icono compacto en el panel abre el marco en una ventana propia a pantalla completa.
- **Encuadre inteligente sin bordes negros (`v1.1.0`):** recorta automáticamente cada foto al formato del widget (incluyendo cuadrado). Si **OpenCV** está instalado detecta caras frontales y centra el encuadre donde hay mayor densidad de caras o la más cercana; si no, usa un mapa de protagonismo (nitidez/bordes, saturación y tonos de piel) sin dependencias extra.
- **Actualizaciones automáticas opcionales:** en la pestaña **General → Actualizaciones** puedes ver la versión instalada del widget, buscar nuevas *releases* estables en GitHub y activar la actualización automática.
- **Tres formas de obtener fotos:**
  1. **Cuenta de Google (modo web):** accede a toda tu biblioteca privada sin bajarla al disco. Usa `QWebEngine` solo para iniciar sesión; luego se cierra y el marco sigue siendo QML nativo para gastar muy poca RAM. Detalles y advertencias en [docs/MODO_WEB.md](docs/MODO_WEB.md).
  2. **Álbumes compartidos:** añade enlaces públicos de Google Fotos («Cualquier persona con el enlace»). No requiere cuenta de Google.
  3. **Google Photos Picker (API oficial):** importa hasta 2000 fotos por sesión con el selector oficial de Google (guarda copia local). Guía paso a paso en [docs/GOOGLE_PICKER.md](docs/GOOGLE_PICKER.md).

## Requisitos

- KDE Plasma 6 / Qt 6
- Python 3.11+
- `requests` y `Pillow` (`requirements.txt`)
- `PySide6` (necesario para la ventana a pantalla completa; y `QtWebEngine` si se usa el modo web)

## Instalación rápida (copiar y pegar)

> **Importante:** si instalaste solo el archivo `.plasmoid` desde KDE Store y te aparece `Unit photoframe.service could not be found` o *«No se pudo conectar con el servicio local»*, ejecuta el comando de abajo para instalar el servicio completo.

### 1. Instalar todo (primera vez)

```bash
git clone https://github.com/Pablo3314/kde-photo-frame.git && cd kde-photo-frame && ./install.sh
```

### 2. Actualizar una instalación existente

```bash
cd kde-photo-frame && git pull && ./install.sh
```

### 3. Comprobar o reiniciar el servicio local

```bash
systemctl --user status photoframe
```

```bash
systemctl --user restart photoframe
```

### 4. Requisitos (si `./install.sh` avisa de que falta algo)

- **Debian / Ubuntu / KDE Neon:**
  ```bash
  sudo apt install git python3-requests python3-pil python3-pyside6.qml
  ```
- **Arch / EndeavourOS / Manjaro:**
  ```bash
  sudo pacman -S git python-requests python-pillow pyside6
  ```
- **Fedora:**
  ```bash
  sudo dnf install git python3-requests python3-pillow python3-pyside6
  ```

### 5. Opcional: activar detección real de caras (OpenCV)

Por defecto el encuadre inteligente ya funciona con Pillow puro. Si quieres activar además la detección de caras frontales con OpenCV:

- **Debian / Ubuntu / KDE Neon:**
  ```bash
  sudo apt install python3-opencv && systemctl --user restart photoframe
  ```
- **Arch / EndeavourOS / Manjaro:**
  ```bash
  sudo pacman -S python-opencv && systemctl --user restart photoframe
  ```
- **Fedora:**
  ```bash
  sudo dnf install python3-opencv && systemctl --user restart photoframe
  ```

### 6. Recargar el widget tras una actualización

Si el widget ya estaba añadido al escritorio y quieres recargarlo limpio sin quedarte con la consola bloqueada:

```bash
systemctl --user restart plasma-plasmashell
```

> **Consejo para el modo web:** al exportar tus cookies desde Firefox/Chrome con *Get cookies.txt LOCALLY*, pulsa **«Export All Cookies»** (no solo *Export* de la pestaña actual) para incluir las cookies de `photos.fife.usercontent.google.com`. Consulta todos los pasos en [docs/MODO_WEB.md](docs/MODO_WEB.md).

### 7. Enlace fijo para KDE Store / descargas

```text
https://github.com/Pablo3314/kde-photo-frame/releases/latest/download/org.pablo.photoframe.plasmoid
```

### 8. Ver registros si algo falla

```bash
journalctl --user -u photoframe -n 50 --no-pager
```

### Opciones opcionales de `./install.sh`

- `./install.sh --no-plasmoid` — no instala ni actualiza el widget de Plasma.
- `./install.sh --no-service` — no crea ni activa el servicio `systemd` de usuario.
- `./install.sh --no-desktop` — no crea accesos directos en el menú de aplicaciones.
- `PHOTOFRAME_PYTHON=/ruta/a/python3 ./install.sh` — usa un intérprete específico.

El instalador copia la aplicación a `~/.local/share/photoframe/app`, crea el lanzador `~/.local/bin/photoframe`, instala el widget `org.pablo.photoframe` y activa el servicio de usuario `photoframe` (arranca automáticamente en cada inicio de sesión).

## Uso

1. Añade el widget **Marco de Fotos** al escritorio o al panel de Plasma.
2. Haz clic derecho → **Configurar Marco de Fotos…**.
3. En la pestaña **Fotos**, elige una o varias fuentes:
   - **Modo web:** pulsa *Iniciar sesión…*, entra en tu cuenta de Google Fotos y pulsa *Guardar sesión y cerrar*.
   - **Álbumes compartidos:** pega la URL del álbum compartido y pulsa *Añadir álbum*.
   - **Picker API:** introduce tu `client_id` y `client_secret` de Google Cloud, guarda credenciales y pulsa *Elegir fotos e importar*.
4. Ajusta el intervalo aleatorio, la transición, el reloj y el clima en las pestañas **Aspecto** y **Clima**.

### Atajos en la ventana a pantalla completa

- `←` / `→`: foto anterior / siguiente
- `Espacio`: pausar / reanudar
- `F`: alternar pantalla completa
- `Esc`: cerrar la ventana
- Mover el ratón: mostrar controles

## Comandos CLI (`photoframe`)

```bash
photoframe status                 # Estado del servicio y fotos indexadas
photoframe sync                   # Sincronizar todas las fuentes
photoframe sync web               # Sincronizar solo el modo web
photoframe web status [--json]    # Estado del modo web
photoframe web login              # Abrir ventana de inicio de sesión
photoframe web sync               # Sincronizar biblioteca del modo web
photoframe web disconnect         # Borrar sesión y fotos del modo web
```

> [!WARNING]
> **Importante sobre las cookies del Modo Web:** Google rota periódicamente sus cookies temporales de seguridad (`__Secure-1PSIDTS`, `__Secure-3PSIDTS`, `SIDCC`), por lo que la sesión web **puede caducar** (especialmente si usas la misma cuenta en varios PCs o navegadores). Desde la **`v1.1.1`**, el servicio guarda automáticamente las cookies renovadas que devuelve Google (`Set-Cookie`) para alargar la sesión al máximo. Si prefieres olvidarte por completo de renovarla, usa un **álbum compartido público** (incluyendo álbumes dinámicos por caras/mascotas) o la **Google Photos Picker API oficial**.

## Privacidad y advertencias

- Las cookies de sesión del modo web se guardan en `~/.local/share/photoframe/web_session.json` con permisos `0600` y nunca se exponen en la API de configuración.
- El **modo web** utiliza la API web interna (no documentada) de Google Fotos porque Google restringió los permisos de la Library API en marzo de 2025. Puede dejar de funcionar si Google cambia su interfaz y debe usarse únicamente con tu propia cuenta teniendo en cuenta los términos de servicio de Google.

## Desinstalación

```bash
./uninstall.sh
```

También puedes consultar `uninstall.sh --help` para ver las opciones disponibles.

## Contribuciones y licencia

Las contribuciones son bienvenidas en el repositorio oficial [github.com/Pablo3314/kde-photo-frame](https://github.com/Pablo3314/kde-photo-frame). Todos los *Pull Requests* son revisados por **Pablo ([@Pablo3314](https://github.com/Pablo3314))** antes de fusionarse. Consulta [CONTRIBUTING.md](CONTRIBUTING.md) para más detalles.

Publicado bajo la licencia **GNU General Public License v3.0 or later** ([LICENSE](LICENSE)).

# Modo web de Google Fotos (sesión ligera con QWebEngine)

El modo web permite acceder a **toda tu biblioteca de Google Fotos** sin descargar la galería al ordenador y manteniendo un consumo de memoria muy bajo.

## Cómo funciona y por qué gasta poca RAM

En lugar de dejar un navegador Chromium/QWebEngine abierto todo el tiempo mostrando el pase de diapositivas:

1. **QWebEngine se usa solo para iniciar sesión.** Se abre una ventana temporal (`frame/weblogin.py`) con un perfil efímero (*off-the-record*) donde inicias sesión en tu cuenta de Google Fotos.
2. **Se guardan solo las cookies de sesión.** Cuando pulsas *«Guardar sesión y cerrar»*, la ventana se cierra y libera toda la memoria de Chromium.
3. **El pase de diapositivas sigue siendo QML nativo.** El servicio local consulta la lista de fotos mediante la API web interna de Google Fotos (RPC `lcxiM`) y guarda únicamente los metadatos en la biblioteca local (`library.json`).
4. **Las fotos se piden bajo demanda.** Solo se descarga la imagen que se está mostrando en cada momento (y las cacheadas hasta el límite configurado en *General → Caché de imágenes*).

De esta forma, durante el uso normal no hay ningún proceso de navegador en memoria.

## Almacenamiento y seguridad

- Las cookies de sesión y el *User-Agent* se guardan en:
  ```text
  ~/.local/share/photoframe/web_session.json
  ```
  (o en `$PHOTOFRAME_DATA_DIR/web_session.json` si se ha sobreescrito la variable).
- El archivo se crea de forma atómica con permisos **`0600`** (solo legible/escribible por tu usuario).
- El servicio local **nunca devuelve las cookies** en `/api/config` ni en `/api/state`, y el cliente solo las envía a los dominios de Google Fotos necesarios (`google.com`, `photos.google.com`, `*.googleusercontent.com`).
- Para revocar el acceso en local, pulsa **Desconectar** en la pestaña *Fotos* del widget (o ejecuta `photoframe web disconnect`): se borran `web_session.json` y las fotos del modo web de la biblioteca.

## Uso desde el widget de Plasma

1. Abre la configuración del widget *Marco de Fotos* → pestaña **Fotos**.
2. En **Cuenta de Google (modo web)**, pulsa **Iniciar sesión…**.
3. Inicia sesión en Google en la ventana que se abre hasta ver tus fotos.
4. Pulsa **Guardar sesión y cerrar**.
5. El marco empezará a leer la lista de fotos automáticamente y mostrará el progreso.

Cuando la sesión caduque, bastará con pulsar **Volver a iniciar sesión…**.

## Uso desde la línea de comandos (CLI)

```bash
# Ver el estado de la sesión y cuántas fotos hay indexadas
photoframe web status
photoframe web status --json

# Abrir la ventana de inicio de sesión
photoframe web login

# Forzar la sincronización de la lista de fotos
photoframe web sync

# Cerrar la sesión y borrar las cookies/fotos del modo web
photoframe web disconnect
```

## Requisitos adicionales

El modo web requiere `PySide6` con soporte para **QtWebEngine** (`QtWebEngineWidgets` / `QtWebChannel`) para mostrar la ventana de inicio de sesión.

## Limitaciones y advertencias importantes

- **API web interna no documentada:** Google cerró en marzo de 2025 los *scopes* `photoslibrary.*` de la API oficial para leer la biblioteca privada completa. Este modo usa la interfaz web interna de Google Fotos con tu propia sesión, por lo que **puede dejar de funcionar si Google cambia su frontend o protocolo**.
- **Términos de servicio:** úsalo únicamente con tu propia cuenta y ten en cuenta los términos de servicio de Google.
- **Inicio de sesión en navegador embebido:** Google puede ocasionalmente bloquear o pedir verificación adicional en navegadores embebidos. La ventana usa un *User-Agent* de Chrome estándar para minimizarlo, pero no puede garantizarse en todas las cuentas.
- **Solo fotos:** los vídeos se omiten durante el indexado.
- **Límites de seguridad del escaneo:** por defecto lee en páginas de 500 elementos (con pausa entre peticiones y reintentos ante errores temporales) hasta un tope de 50.000 fotos / 400 páginas.
- **Alternativas oficiales/públicas:** si prefieres no usar tu sesión web, puedes usar **álbumes compartidos** o **Google Photos Picker API** (ver [GOOGLE_PICKER.md](GOOGLE_PICKER.md)).

# Modo web de Google Fotos — Guía paso a paso muy detallada

> [!WARNING]
> **Aviso importante — las cookies pueden caducar:** Google rota con frecuencia las cookies temporales de seguridad (`__Secure-1PSIDTS`, `__Secure-3PSIDTS`, `SIDCC`). Si ves errores `HTTP 403` o *«La sesión de Google Fotos ha caducado»*, solo tienes que volver a importar un `cookies.txt` con **«Export All Cookies»**. A partir de la **`v1.1.1`**, el marco guarda automáticamente las cookies renovadas (`Set-Cookie`) que devuelve Google para que la sesión dure mucho más. Si no quieres volver a renovar cookies nunca, usa un **álbum compartido público** o la **Google Photos Picker API oficial**.

El **modo web** permite mostrar **toda tu biblioteca de Google Fotos** sin descargar la galería al ordenador y manteniendo un consumo mínimo de memoria RAM (no hay ningún navegador abierto mientras funciona el marco).

---

## ¿Por qué hay que importar las cookies desde tu navegador habitual?

1. **Google cerró en marzo de 2025** los permisos `photoslibrary.*` de su API oficial para leer toda la biblioteca privada.
2. **Google bloquea el inicio de sesión** en navegadores integrados (como `QWebEngine`) mostrando el aviso *«Es posible que este navegador o aplicación no sea seguro»*.
3. Tu navegador habitual (**Firefox, Chrome, Chromium, Brave, etc.**) sí inicia sesión normalmente, pero por seguridad protege las cookies `HttpOnly` para que ninguna aplicación externa pueda leerlas sin tu permiso explícito.

Por eso el marco abre tu **navegador predeterminado** y te permite importar las cookies de forma manual, una sola vez, guardándolas únicamente en tu equipo.

> **¿Prefieres no hacer este paso?** En la pestaña **Fotos** del widget tienes dos alternativas sin cookies:
> - **Álbum compartido público** (la más rápida: pegar un enlace).
> - **Google Photos Picker API** (OAuth oficial en tu navegador; ver [GOOGLE_PICKER.md](GOOGLE_PICKER.md)).

---

## Paso 0 — Inicia sesión en Google Fotos en tu navegador habitual

1. Abre **Marco de Fotos → Configuración del widget → pestaña Fotos**.
2. En **Cuenta de Google (modo web)**, pulsa **Iniciar sesión…**.
3. Se abrirá una ventana ligera y también se abrirá Google Fotos en tu **navegador predeterminado**.
4. Asegúrate de iniciar sesión con la cuenta de Google correcta y de que puedes ver tus fotos en `https://photos.google.com/`.

---

## Método A (el más fácil y recomendado): Importar archivo `cookies.txt`

Este método funciona con **Firefox, Chrome, Chromium, Brave, Edge y Vivaldi**.

### En Firefox
1. Instala la extensión **«Get cookies.txt LOCALLY»** (o cualquier exportador de cookies en formato Netscape que trabaje en local, sin subir datos a Internet).
2. Ve a la pestaña donde tienes abierto **`https://photos.google.com/`**.
3. Pulsa el icono de la extensión en la barra superior.
4. Asegúrate de elegir el formato **Netscape** (`cookies.txt`).
5. Pulsa **Export All Cookies** (**muy importante:** *no* pulses solo *Export* de la pestaña actual, porque Google Fotos sirve las imágenes desde `photos.fife.usercontent.google.com`, que usa su propia cookie `OSID`). Guarda el archivo (por ejemplo en `Descargas/cookies.txt`).
6. Vuelve a la ventana **Conectar Google Fotos** del marco.
7. Pulsa **Importar archivo cookies.txt…** y elige el archivo que acabas de descargar.
8. Pulsa **Guardar sesión y cerrar**.
9. **Importante:** borra el archivo `cookies.txt` de `Descargas` una vez importado (ya queda guardado en el servicio con permisos privados `0600`).

### En Chrome / Chromium / Brave / Edge
1. Instala una extensión local de exportación en formato Netscape (por ejemplo **«Get cookies.txt LOCALLY»**).
2. Abre **`https://photos.google.com/`** con tu sesión iniciada.
3. Pulsa el icono de la extensión → formato **Netscape** → **Export**.
4. En la ventana **Conectar Google Fotos** del marco, pulsa **Importar archivo cookies.txt…**, selecciona el archivo y pulsa **Guardar sesión y cerrar**.
5. Borra el archivo exportado de `Descargas`.

> **Nota de seguridad:** el *parser* solo lee las cookies cuyo dominio contiene `google.com` e ignora cualquier otro sitio web aunque esté en el archivo.

---

## Método B (sin instalar ninguna extensión): Copiar la cabecera `Cookie`

Si no quieres instalar ninguna extensión en tu navegador, puedes copiar la cabecera directamente desde las **Herramientas de desarrollador**:

### En Firefox
1. Con **`https://photos.google.com/`** abierto e iniciada tu sesión, pulsa **`F12`** (o `Ctrl + Shift + I`).
2. Arriba, abre la pestaña **Red** (*Network*).
3. Pulsa **`F5`** para recargar la página y ver cómo aparecen peticiones en la lista.
4. En el filtro de peticiones escribe `photos.google.com` o `batchexecute`.
5. Haz clic en la primera petición que vaya a **`photos.google.com`** (estado `200`).
6. En el panel de la derecha, abre **Cabeceras** (*Headers*) → baja hasta **Cabeceras de solicitud** (*Request Headers*).
7. Busca la línea que empieza por **`Cookie:`**.
8. Haz clic derecho sobre su valor → **Copiar valor** (o selecciona todo el texto después de `Cookie:` y pulsa `Ctrl + C`).
9. Vuelve a la ventana **Conectar Google Fotos** del marco, pega ese texto en el cuadro grande (`Ctrl + V`) y pulsa **Guardar sesión y cerrar**.

### En Chrome / Chromium / Brave / Edge
1. Con **`https://photos.google.com/`** abierto e iniciada tu sesión, pulsa **`F12`** (o `Ctrl + Shift + I`).
2. Abre la pestaña **Network** (*Red*).
3. Pulsa **`F5`** para recargar.
4. Haz clic en la primera petición a **`photos.google.com`** (o una petición `batchexecute` con estado `200`).
5. En el panel derecho, ve a **Headers** → **Request Headers**.
6. Busca la línea **`cookie:`**, haz clic derecho sobre el valor → **Copy value** (*Copiar valor*).
7. Pégalo en la ventana **Conectar Google Fotos** del marco y pulsa **Guardar sesión y cerrar**.

> **Consejo:** el cuadro de texto acepta tanto la línea con el prefijo (`Cookie: SID=...; HSID=...`) como solo el valor (`SID=...; HSID=...`), o incluso el contenido completo de un archivo `cookies.txt` o JSON.

---

## Qué ocurre después de guardar la sesión

1. El servicio local valida que estén las cookies de sesión de Google (`SID`, `SAPISID`, `APISID`, `HSID`, etc.).
2. Guarda las cookies en:
   ```text
   ~/.local/share/photoframe/web_session.json
   ```
   (o `$PHOTOFRAME_DATA_DIR/web_session.json`) de forma atómica y con permisos **`0600`** (solo legible por tu usuario).
3. Empieza a leer automáticamente la lista de fotos (solo los metadatos, **no** descarga la galería completa).
4. Podrás ver el progreso en **Configuración del widget → Fotos → Cuenta de Google (modo web)**.
5. Las imágenes se descargan bajo demanda a medida que se muestran en el marco.

---

## Cuándo renovar o desconectar la sesión

- **Si Google caduca la sesión:** verás un aviso en la pestaña **Fotos** (`La sesión de Google Fotos ha caducado`). Solo tienes que repetir el proceso con **Volver a iniciar sesión…**.
- **Si quieres borrar la sesión:** pulsa **Desconectar** en la pestaña **Fotos** (o ejecuta `photoframe web disconnect`). Se borrarán `web_session.json` y el índice de fotos del modo web.

---

## Comandos CLI (`photoframe`)

```bash
# Ver el estado de la sesión y cuántas fotos hay indexadas
photoframe web status
photoframe web status --json

# Abrir la ventana para conectar/importar la sesión
photoframe web login

# Forzar la sincronización de la lista de fotos
photoframe web sync

# Cerrar la sesión y borrar las cookies/fotos del modo web
photoframe web disconnect
```

---

## Solución de problemas frecuentes

- **«No se encontraron cookies de Google válidas»:** asegúrate de haber iniciado sesión en `photos.google.com` antes de exportar, y de copiar el **valor** de la cabecera `Cookie` (no otra cabecera como `User-Agent` o `Authorization`).
- **La sesión caduca enseguida:** exporta las cookies de `photos.google.com` (no de una pestaña de incógnito que vayas a cerrar justo después, ni desde un perfil distinto).
- **Faltan fotos en el índice:** Google omite los vídeos automáticamente (el marco solo muestra fotos). Si usas una cuenta muy grande, el escaneo lee en páginas de 500 elementos hasta un límite de seguridad de 50.000 fotos / 400 páginas.
- **Error de conexión con el servicio local:** comprueba que está activo con `systemctl --user status photoframe` o inícialo con `systemctl --user start photoframe`.

---

## Advertencias de seguridad y términos de servicio

- El servicio local **nunca devuelve tus cookies** en `/api/config` ni en `/api/state`, y solo las envía a dominios de Google (`google.com`, `photos.google.com`, `*.googleusercontent.com`).
- **No compartas nunca** tu archivo `cookies.txt`, tu cabecera `Cookie` ni `web_session.json`: dan acceso a tu cuenta de Google.
- **API web interna no documentada:** este modo utiliza la interfaz web interna de Google Fotos con tu propia sesión, por lo que puede dejar de funcionar si Google cambia su protocolo. Úsalo únicamente con tu propia cuenta y teniendo en cuenta los términos de servicio de Google.

# Conectar Google Fotos con la Picker API oficial

Marco de Fotos puede leer fotos de dos formas:

1. **Álbumes compartidos públicos** (sin cuenta ni claves): pega el enlace
   «Compartir → Crear enlace» de un álbum de Google Fotos en el asistente.
2. **Google Fotos Picker API** (cuenta propia del usuario): eliges tú qué fotos
   concretas se importan desde tu biblioteca privada. Es la única vía oficial
   que permite acceder a fotos que no hayas subido desde esta aplicación.

Esta guía explica cómo crear tus propias credenciales de Google para la segunda
opción. Solo tienes que hacerlo una vez.

## Por qué no se usa la Library API de siempre

El 31 de marzo de 2025 Google retiró los permisos `photoslibrary.*` de la
Library API para aplicaciones que no sean las propias apps de Google. Desde
entonces, la Library API solo permite leer contenido **creado por la propia
aplicación**, y la alternativa oficial para escoger fotos existentes de la
biblioteca es la **Photos Picker API**.

Consecuencias prácticas de la Picker API:

- Cada sesión de selección admite **como máximo 2000 elementos**.
- Las URLs de descarga que devuelve son temporales (unos 60 minutos), así que
  Marco de Fotos descarga una **copia local** de cada foto elegida y la guarda
  en `~/.local/share/photoframe/picker/`.
- Marco de Fotos solo importa imágenes; los vídeos y otros elementos se omiten.
- La Picker API no sirve para sincronizar toda la biblioteca automáticamente ni
  para álbumes que cambian con el tiempo: es una selección puntual que se repite
  cuando quieras añadir más fotos. Para álbumes que se actualizan solos, usa un
  álbum compartido público.

Referencia oficial: <https://developers.google.com/photos/picker>

## Paso a paso en Google Cloud Console

> Necesitas una cuenta de Google. El proyecto es tuyo y gratuito para uso
> personal; las credenciales se guardan solo en tu equipo.

### 1. Crear un proyecto

1. Entra en <https://console.cloud.google.com/> e inicia sesión.
2. Arriba a la izquierda, en el selector de proyectos, pulsa **Nuevo proyecto**.
3. Ponle un nombre (por ejemplo `Marco de Fotos`) y pulsa **Crear**.
4. Selecciona el proyecto recién creado.

### 2. Habilitar la Photos Picker API

1. En el menú lateral, ve a **APIs y servicios → Biblioteca**.
2. Busca **Photos Picker API** y ábrela.
3. Pulsa **Habilitar**.
4. Comprueba que aparece en **APIs y servicios → APIs y servicios habilitados**.

### 3. Configurar la pantalla de consentimiento de OAuth

1. Ve a **APIs y servicios → Pantalla de consentimiento de OAuth** (o
   **Google Auth Platform → Branding / Público** según la versión de la consola).
2. Tipo de usuario: **Externo**.
3. Rellena el nombre de la aplicación (`Marco de Fotos`), el correo de
   asistencia y el correo del desarrollador.
4. En **Público** (Audience), mantén el estado **Pruebas** (Testing) y añade tu
   propia cuenta de Google como **usuario de prueba**.
5. En **Acceso a datos** (Data Access) no hace falta añadir permisos a mano: el
   permiso `photospicker.mediaitems.readonly` se solicita al autorizar. Si la
   consola te obliga a declarar permisos, añade ese mismo.

> **Aviso importante sobre el estado «Pruebas»:** mientras la app esté en
> Testing, Google caduca el *refresh token* a los **7 días**. Si ves el mensaje
> «La autorización de Google caducó o fue revocada», abre el asistente, pulsa
> **Desconectar** en la sección de Google Fotos y vuelve a conectar. Para evitar
> renovarlo cada semana, publica la app (estado **Producción**): con el permiso
> de solo lectura de Picker normalmente no requiere verificación para uso
> personal, aunque Google puede mostrar un aviso de «aplicación no verificada»
> que se acepta desde **Configuración avanzada**. Publicar una app con permisos
> sensibles puede requerir un proceso de verificación si la usan terceros; para
> un uso estrictamente personal, lo más cómodo suele ser mantenerla en Pruebas y
> reconectar cuando haga falta.

### 4. Crear el cliente OAuth

1. Ve a **APIs y servicios → Credenciales**.
2. Pulsa **Crear credenciales → ID de cliente de OAuth**.
3. Tipo de aplicación: **Aplicación de escritorio** (Desktop app).
4. Ponle un nombre (por ejemplo `Marco de Fotos escritorio`) y pulsa **Crear**.
5. Copia el **ID de cliente** y el **Secreto del cliente**.

> Marco de Fotos usa un bucle de redirección local. Si la consola te deja
> indicar un URI de redirección, añade:
>
> `http://127.0.0.1:8765/oauth/callback`
>
> Si cambias el puerto del servicio en `config.json`, usa ese mismo puerto.

### 5. Pegar las credenciales en Marco de Fotos

1. Abre el asistente en <http://127.0.0.1:8765/> (o `photoframe setup`).
2. Ve a la pestaña **Fotos**, sección **Google Fotos (Picker API)**.
3. Pega el ID de cliente y el secreto, y pulsa **Guardar credenciales**.
4. Pulsa **Conectar con Google Fotos y elegir fotos**.

Se abrirá el navegador:

1. Google te pedirá autorizar el acceso de solo lectura. Acepta. Volverás a una
   página local de Marco de Fotos que confirma la autorización (puedes cerrar
   esa pestaña).
2. Se abrirá la ventana de **Google Fotos** para elegir fotos. Selecciona las que
   quieras (hasta 2000 por sesión) y pulsa **Listo**.
3. El asistente descargará las fotos, mostrará el progreso y las añadirá a la
   presentación.

Puedes repetir la selección cuando quieras: las fotos importadas se acumulan y
puedes verlas en el marco junto con las de tus álbumes compartidos. Para
eliminarlas, usa **Borrar fotos importadas** (no borra nada de tu cuenta de
Google). **Desconectar** elimina las credenciales guardadas en tu equipo.

## Qué guarda Marco de Fotos y dónde

| Archivo | Contenido | Permisos |
| --- | --- | --- |
| `~/.config/photoframe/config.json` | Álbumes, aspecto, clima y credenciales de cliente OAuth | `0600` |
| `~/.config/photoframe/credentials.json` | Tokens de acceso y *refresh* de Google | `0600` |
| `~/.local/share/photoframe/picker/` | Copias locales de las fotos importadas | carpeta `0700` |
| `~/.local/share/photoframe/library.json` | Índice de fotos y álbumes | `0600` |
| `~/.local/share/photoframe/cache/` | Copias redimensionadas para la presentación | carpeta `0700` |

Nada de esto sale de tu equipo salvo las peticiones necesarias a Google Fotos
(y, si activas el clima, a Open-Meteo). El servicio solo escucha en
`127.0.0.1`.

## Solución de problemas

- **«Access blocked: app has not completed the Google verification process»**:
  la app está en estado Pruebas y tu cuenta no figura como usuario de prueba.
  Añádela en la pantalla de consentimiento.
- **«La autorización de Google caducó o fue revocada»**: en modo Pruebas el
  token caduca a los 7 días. Desconecta y vuelve a conectar.
- **«Google no devolvió un refresh token»**: revoca el acceso anterior en
  <https://myaccount.google.com/permissions> y vuelve a conectar para forzar
  una nueva pantalla de consentimiento.
- **«Photos Picker API has not been used in project … or it is disabled»**:
  falta habilitar la API en el paso 2 (o las credenciales son de otro proyecto).
- **El navegador no se abre**: copia la URL que muestra el asistente en
  «Esperando autorización» y pégala manualmente; el flujo continúa igual.
- **Se alcanzó el límite de 2000 fotos**: repite la selección en varias tandas.
- **Las fotos importadas no aparecen en el marco**: pulsa **Reintentar** en el
  marco o espera al refresco periódico (cada minuto).

# Cómo contribuir

¡Gracias por tu interés en mejorar **Marco de Fotos para KDE Plasma 6**!

## Repositorio oficial y revisión de cambios

El repositorio **oficial** de este proyecto es:

- **https://github.com/Pablo3314/kde-photo-frame**
- **Autor y mantenedor:** Pablo ([@Pablo3314](https://github.com/Pablo3314))

Todos los cambios, *issues* y *Pull Requests* son **revisados y aprobados personalmente por el autor** antes de incorporarse a la rama `main`.

Si creas un *fork* o redistribuyes una versión modificada bajo los términos de la licencia **GPL-3.0-or-later**, por favor conserva el crédito al autor original e indica claramente que tu versión es una modificación no oficial.

## Cómo enviar cambios

1. Haz un *fork* del repositorio oficial y crea una rama nueva (`feat/...` o `fix/...`).
2. Realiza cambios enfocados y bien probados.
3. Antes de abrir el *Pull Request*, ejecuta las verificaciones locales:
   ```bash
   python3 -m unittest discover -s tests -t .
   python3 -m compileall -q backend frame tests
   qmllint plasmoid/contents/config/config.qml plasmoid/contents/ui/*.qml
   ```
4. Nunca incluyas cookies, tokens OAuth, archivos `web_session.json`, `credentials.json` ni capturas con datos privados.
5. Abre un *Pull Request* explicando claramente qué problema resuelve o qué mejora aporta.

## Licencia

Al enviar una contribución aceptas que se publique bajo la licencia **GPL-3.0-or-later** (consulta el archivo `LICENSE`).

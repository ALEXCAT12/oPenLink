# oPenLink

Convierte una tableta Huawei (probada en una **MatePad 11.5 / TXZ-W09**) en una tableta gráfica USB para Linux/Wayland, con lápiz real (presión, hover, inclinación y goma) y dos modos:

- **Pantalla negra** — la tablet queda negra y solo envía el lápiz. Es el modo de menor latencia, como una tableta gráfica normal: miras el portátil y dibujas en la tablet.
- **Espejo** — duplica el escritorio del portátil en la tablet a **120 fps** mediante H.264/VAAPI y MediaCodec nativo.

El AppImage actúa como **lanzador**: descubre apps gráficas instaladas (Krita, Blender, GIMP, Xournal++, Inkscape, MyPaint, Kdenlive, OBS…), permite añadirlas a mano y abre cada una aplicando su perfil (curva de presión y modo). La APK es un archivo **independiente**, no va dentro del AppImage.

## Requisitos

- Linux con Wayland/Hyprland, `wf-recorder`, `adb` y acceso a `/dev/uinput` (ACL o grupo `input` para tu usuario).
- Python 3.11+ con `PySide6` y `evdev` (ya empaquetados en el AppImage).
- Tablet Android/HarmonyOS con **Depuración USB** activa y cable USB.
- Para instalar la APK, permiso de instalación por ADB en la tablet (Huawei puede pedir confirmación; el daemon usa `pm install`).

## Instalación

1. Descarga los dos archivos del [release](../../releases):
   - `oPenLink-x86_64.AppImage` (parte Linux: daemon, GUI y lanzador).
   - `PenLink.apk` (app de la tablet).
2. Haz ejecutable el AppImage y cópialo donde quieras, p. ej. `~/Applications/oPenLink-x86_64.AppImage`.
3. Instala la APK en la tablet: desde la GUI pulsa **Instalar APK...** y elige el archivo, o:

   ```sh
   adb push PenLink.apk /data/local/tmp/PenLink.apk
   adb shell pm install -r -d /data/local/tmp/PenLink.apk
   ```

4. Conecta la tablet por USB y acepta el aviso de **confiar en esta PC**. La primera vez el daemon abre la app automáticamente.

## Uso

Abre `oPenLink` desde el lanzador de aplicaciones. La GUI tiene tres zonas:

- **Apps**: tarjetas de las apps reconocidas; **Abrir** las lanza con su perfil, **+** crea/edita el perfil.
- **Ajustes**: modo (negro/espejo), fps, QP, codificador, monitor, inactividad y opciones de arranque.
- **Perfiles** y **Logs**.

La ventana se puede cerrar: queda en la bandeja; haz clic en el icono para volver a abrirla.

```sh
oPenLink-x86_64.AppImage              # GUI
oPenLink-x86_64.AppImage --tray       # GUI oculta en bandeja
oPenLink-x86_64.AppImage --daemon     # solo daemon, sin interfaz
oPenLink-x86_64.AppImage --mode mirror --fps 120
```

El modo se puede cambiar **en caliente** desde la GUI o editando `~/.config/penlink/config.json`; el daemon vigila el archivo. Cada perfil puede forzar `black` o `mirror` al abrir esa app.

### Perfiles

`~/.config/penlink/profiles.json`. Ejemplo:

```json
{
  "krita": {
    "name": "Krita",
    "match": ["krita"],
    "gamma": 0.85,
    "enabled": true,
    "mode": "black",
    "exec": "krita"
  }
}
```

`gamma < 1` hace el trazo más sensible al apoyo suave; `gamma > 1` lo endurece. `mode: null` usa el modo global.

## Latencia

En modo espejo, con VAAPI a 120 fps y un frame en tránsito con crédito/ACK:

- transporte sobre `adb reverse`: ~3 ms;
- envío → renderizado en la tablet: ~5 ms;
- captura + codificación: del orden de 8–16 ms.

Total aproximado **20–30 ms**. No es comparable al 0 ms de un panel conectado por DisplayPort: aquí el escritorio se captura, codifica, transmite y decodifica. En modo negro solo viaja el lápiz y la latencia es menor.

## Arquitectura

Detalles del protocolo, uinput y decisiones de diseño: [`docs/ARQUITECTURA.md`](docs/ARQUITECTURA.md).

## Compilar desde el código

```sh
android/build.sh                       # genera dist/PenLink.apk
APPIMAGE_EXTRACT_AND_RUN=1 dist/build_appimage.sh   # genera dist/oPenLink-x86_64.AppImage
```

El build de Android usa `aapt2`, `javac`, `d8` y `apksigner`; no necesita Gradle. El toolchain se puede descargar en `~/.cache/penlink-build`.

## Resolución de problemas

- **La tablet aparece como `unauthorized`**: acepta el diálogo RSA en la tablet. Si reinició el servidor ADB, vuelve a aparecer.
- **El vídeo se queda en verde**: suele ser un decoder `secure` o `0x80001001`; la APK ya filtra decoders `secure` y usa configuración mínima de MediaCodec.
- **No pinta**: comprueba que el lápiz aparece como conectado en la GUI y que el modo no sea espejo con la imagen en pausa; revisa `~/penlink/logs/`.
- **`wf-recorder` no arranca**: VAAPI necesita `/dev/dri/renderD128`; hay fallback automático a `libx264`.

## Créditos

Ideas tomadas (sin copiar código) de KDE Connect (`digitizer`: eventos `active/touching/tool/x/y/pressure`), foldpen (`requestUnbufferedDispatch`, muestras históricas, retardo de `HOVER_EXIT`, `TIP_FLOOR`), ezdisplay/ZestPen (crédito/ACK y captura coalescida) y Weylus. Estilo visual inspirado en ArtCraft. Logo: Tux y pincel.

## Licencia

- **Parte Linux (AppImage/daemon/GUI): GNU GPL v3.0** — [`LICENSE-GPL-3.0.txt`](LICENSE-GPL-3.0.txt).
- **App Android (APK): GNU AGPL v3.0** — [`LICENSE-AGPL-3.0.txt`](LICENSE-AGPL-3.0.txt).

Los archivos fuente individuales llevan su cabecera SPDX correspondiente.

# Arquitectura de oPenLink

## Procesos

1. **AppImage (Python)** — daemon + GUI PySide6.
   - Descubre la tablet por ADB, configura `adb reverse` para los puertos 47654 (vídeo) y 47655 (lápiz).
   - Captura con `wf-recorder` (VAAPI preferido, `libx264` como fallback), ensambla access units H.264 y las sirve por TCP.
   - Recibe muestras del lápiz y las inyecta en un dispositivo `uinput`.
2. **APK (Java)** — app de pantalla completa en la tablet.
   - Cliente `VideoClient`: lee el flujo H.264 y lo decodifica con `MediaCodec` en un `SurfaceView`.
   - Cliente `PenClient`: envía `MotionEvent` del stylus por un socket TCP independiente.

## Puertos y protocolo

- `127.0.0.1:47654` (en la tablet, vía `adb reverse`): vídeo.
  - Handshake: magic `PNLK` + versión + JSON con `mode`, `w`, `h`, `fps`, `codec`, `sps`, `pps`, `avcc`.
  - Trama: `[u32 longitud][1 flags][u64 seq][AVCC…]`. `flags.bit0 = keyframe`, `0xFE` marca mensaje de control.
  - ACK de recepción: `[u32 2][0x7f][0x00]` — el servidor usa créditos (2 frames en vuelo) para no acumular imagen vieja.
  - ACK de render: `[u32 9][0x7e][u64 seq]` — permite medir latencia real.
- `127.0.0.1:47655`: lápiz.
  - Hello JSON: `{"t":"hello","w":…,"h":…,"model":…,"rect":[x,y,w,h]}`.
  - Paquete binario de **32 bytes** (little-endian): `u8 tipo`, `u8 herramienta`, `u16 botones`, 6×`f32` (x, y, presión, tiltX, tiltY, orientación), `u32 timestamp`.
  - Tipos: 1 hover, 2 contacto, 3 levantar, 4 salir de proximidad.
  - El servidor envía un byte de keepalive cada 2 s para detectar desconexiones.

## Modos

- **black**: el servidor no arranca el codificador. La APK oculta la superficie y manda coordenadas normalizadas a la pantalla completa; mapeo 1:1 directo.
- **mirror**: el servidor codifica y envía; la APK calcula el rectángulo de la imagen (letterbox 16:9) y manda coordenadas relativas a esa imagen. El cambio de modo viaja como mensaje de control y la APK se reconecta sin perder el lápiz.

## Captura y codificación

`wf-recorder` entrega Annex B por `/dev/stdout`. `h264.py` separa NALs, agrupa access units (AUD de x264 o una slice por frame en VAAPI) y genera `avcC` con SPS/PPS. El GOP es `fps/4` (0,25 s a 120 fps) para que un cliente nuevo espere poco al primer IDR; al conectar se envía solo el último IDR, nunca todo el GOP.

Opciones por defecto: `fps=120`, `qp=26`, `encoder=auto`, `idle_stop=20`.

## Lápiz

- `requestUnbufferedDispatch(SOURCE_CLASS_POINTER)` entrega cada `MotionEvent` sin esperar al vsync.
- Se envían **todas las muestras históricas** (`getHistoricalX/Y/Pressure/AxisValue`) y luego el punto actual.
- `ACTION_HOVER_EXIT` se retrasa 150–400 ms: Android lo emite justo antes de cada `ACTION_DOWN` y mandar la salida de proximidad en ese instante pierde el primer punto del trazo.
- El socket del lápiz se escribe en un **hilo propio** con cola de 1024 muestras (evita `NetworkOnMainThreadException`).

## Dispositivo uinput

`linux/penlink/tablet.py` crea un digitizador absoluto:

- `ABS_X/ABS_Y` con rango 0..32767 y resolución 100 unidades/mm; `ABS_PRESSURE` 0..16384; `ABS_TILT_X/Y` ±90; `ABS_DISTANCE`.
- `BTN_TOOL_PEN` / `BTN_TOOL_RUBBER`, `BTN_TOUCH`, `BTN_STYLUS`, `BTN_STYLUS2`.
- `INPUT_PROP_DIRECT`.

Dos detalles críticos, tomados de foldpen/KDE Connect:

1. La **proximidad** se emite en un `SYN_REPORT` propio con presión 0. Si el lápiz llega ya apoyado y se mete presión en el mismo evento, libinput toma ese valor como reposo y se pierde el inicio del trazo.
2. `libinput` decide contacto por `ABS_PRESSURE` (umbral de unos pocos %), no por `BTN_TOUCH`. Los apoyos suaves se elevan con `TIP_FLOOR = 0.06`.

## Perfiles

El daemon observa la ventana activa de Hyprland (`hyprctl activewindow -j`) y aplica la curva `gamma` del perfil que coincida con la clase. El lanzador guarda también el comando `exec` para abrir la app con su perfil. `~/.config/penlink/config.json` y `profiles.json` se escriben de forma atómica.

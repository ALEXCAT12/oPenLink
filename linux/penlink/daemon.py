# SPDX-License-Identifier: GPL-3.0-only
"""Daemon que conecta la tablet, el espejo y el lapiz."""
from __future__ import annotations

import json
import os
import sys
import threading
import time
from collections import deque
from pathlib import Path

from . import config as cfg
from .adb import Adb, active_window, desktop_bbox, target_geometry
from .encoder import Encoder
from .server import InputServer, VideoServer
from .tablet import VirtualTablet

PACKAGE = "io.penlink.app"


def find_apk() -> Path | None:
    """La APK es un archivo independiente; nunca va dentro del AppImage."""
    env = os.environ.get("PENLINK_APK")
    if env and Path(env).is_file():
        return Path(env)
    return None


class Daemon:
    def __init__(self, store: cfg.Store, log=None) -> None:
        self.store = store
        self.adb = Adb()
        self._log = log or (lambda msg: print(msg, flush=True))
        self.log_lines: deque[str] = deque(maxlen=300)
        self.lock = threading.RLock()
        self.stop_event = threading.Event()
        self.threads: list[threading.Thread] = []
        self.serial: str | None = None
        self.model = ""
        self.battery: int | None = None
        self.phase = "starting"
        self.error = ""
        self.profile_slug: str | None = None
        self.profile_name = ""
        self.window_class = ""
        self.window_title = ""
        self.tablet: VirtualTablet | None = None
        self.encoder: Encoder | None = None
        self.video: VideoServer | None = None
        self.input: InputServer | None = None
        self.geometry = (0, 0, 1920, 1080, "eDP-1")
        self.launched_for: str | None = None
        self.apk_missing_reported = False
        mode = str(self.store.get("mode", "black"))
        self.mode = mode if mode in cfg.MODES else "black"
        self.mirror_enabled = self.mode == "mirror"
        self._pen_lock = threading.RLock()
        self.pen_events = 0
        self._last_video = 0.0
        self._last_battery = 0.0
        self._last_lockcheck = 0.0
        self._last_launch_try = 0.0
        self._encoder_boot = 0.0
        self._apk_path = find_apk()
        self.started_at = time.time()

    # ------------------------------------------------------------------- estado
    def log(self, msg: str) -> None:
        stamp = time.strftime("%H:%M:%S")
        line = f"[{stamp}] {msg}"
        with self.lock:
            self.log_lines.append(line)
        self._log(line)

    def status(self) -> dict:
        with self.lock:
            video = self.video
            inp = self.input
            enc = self.encoder
            return {
                "adb_ok": self.adb.ok,
                "adb_error": self.adb.error,
                "serial": self.serial,
                "model": self.model,
                "battery": self.battery,
                "phase": self.phase,
                "error": self.error,
                "profile_slug": self.profile_slug,
                "profile_name": self.profile_name,
                "window_class": self.window_class,
                "window_title": self.window_title,
                "clients": video.count if video else 0,
                "video_fps": video.fps_now if video else 0.0,
                "video_mbps": video.mbps_now if video else 0.0,
                "enc_fps": enc.fps_now if enc else 0.0,
                "enc_mbps": enc.mbps_now if enc else 0.0,
                "pen_hz": inp.hz if inp else 0.0,
                "pen_connected": bool(inp and inp.connected),
                "encoder": enc.used if enc else None,
                "encoder_running": bool(enc and enc.running),
                "mirror_enabled": self.mirror_enabled,
                "mode": self.mode,
                "geometry": self.geometry[4],
                "resolution": f"{self.geometry[2]}x{self.geometry[3]}",
                "apk": str(self._apk_path) if self._apk_path else None,
                "uptime": int(time.time() - self.started_at),
            }

    # -------------------------------------------------------------------- inicio
    def start(self) -> None:
        if not self.adb.ok:
            self.error = self.adb.error or "adb no disponible"
            self.phase = "error"
            self.log(self.error)
            return
        self._setup_servers()
        self._spawn(self._watch_devices, "devices")
        self._spawn(self._watch_window, "window")
        self._spawn(self._watch_encoder, "encoder")
        self._spawn(self._watch_config, "config")
        self.phase = "waiting"
        self.log("oPenLink listo; esperando la tablet por USB")

    def _spawn(self, target, name: str) -> None:
        thread = threading.Thread(target=target, name=name, daemon=True)
        thread.start()
        self.threads.append(thread)

    def _setup_servers(self) -> None:
        self.video = VideoServer(
            cfg.VIDEO_PORT, self._ensure_encoder,
            lambda: self.geometry[2:4],
            get_mode=lambda: self.mode,
            on_control=self._on_control,
            log=self.log,
        )
        self.input = InputServer(cfg.INPUT_PORT, self._on_pen,
                                 self._on_hello, self._on_leave, self.log)
        try:
            self.video.start()
            self.input.start()
        except OSError as exc:
            self.error = f"no pude abrir los puertos: {exc}"
            self.phase = "error"
            self.log(self.error)

    def stop(self) -> None:
        self.stop_event.set()
        self.mirror_enabled = False
        if self.encoder:
            self.encoder.stop()
        if self.video:
            self.video.stop()
        if self.input:
            self.input.stop()
        if self.serial:
            self.adb.remove_reverse(self.serial, cfg.VIDEO_PORT)
            self.adb.remove_reverse(self.serial, cfg.INPUT_PORT)
        with self._pen_lock:
            if self.tablet:
                self.tablet.close()
                self.tablet = None
        self.phase = "stopped"

    # ------------------------------------------------------------------- encoder
    def _ensure_encoder(self, start: bool = False) -> Encoder | None:
        if self.mode != "mirror":
            return None
        with self.lock:
            if self.encoder and self.encoder.running:
                return self.encoder
            if not start:
                return self.encoder
            self.geometry = target_geometry(self.store.get("output"))
            enc = Encoder(
                output=self.geometry[4],
                fps=int(self.store.get("fps", 60)),
                qp=int(self.store.get("qp", 26)),
                encoder=str(self.store.get("encoder", "auto")),
                on_frame=self._on_frame,
                log=self.log,
            )
            self.encoder = enc
            self._encoder_boot = time.monotonic()
        self._apply_tablet_geometry()
        enc.start()
        return enc

    def _on_frame(self, msg: bytes, key: bool) -> None:
        if self.video:
            self.video.broadcast(msg, key)
        with self.lock:
            self._last_video = time.monotonic()
            if key and self.mode == "mirror" and self.phase != "mirroring":
                self.phase = "mirroring"

    def _apply_tablet_geometry(self) -> None:
        bbox = desktop_bbox()
        with self._pen_lock:
            if self.tablet:
                try:
                    self.tablet.close()
                except Exception:
                    pass
                self.tablet = None
        try:
            self.tablet = VirtualTablet(bbox)
        except Exception as exc:
            self.error = f"uinput: {exc}"
            self.log(self.error)

    # -------------------------------------------------------------------- lapiz
    def _on_control(self, data: dict) -> None:
        """Mensajes del APK: cambio de modo solicitado desde la tablet."""
        mode = data.get("mode")
        if mode in cfg.MODES and mode != self.mode:
            self.log(f"modo solicitado desde la tablet: {mode}")
            self.set_mode(mode)

    def _on_hello(self, info: dict) -> None:
        self.log(f"lapiz: {info.get('model', 'tablet')} "
                 f"{info.get('w')}x{info.get('h')} "
                 f"rect={info.get('rect')}")
        with self.lock:
            self.phase = "pen"
            self._last_video = time.monotonic()

    def _on_leave(self) -> None:
        with self._pen_lock:
            if self.tablet:
                try:
                    self.tablet.leave()
                except Exception:
                    pass

    def _on_pen(self, typ: int, tool: int, buttons: int, x: float, y: float,
                pressure: float, tilt_x: float, tilt_y: float,
                orient: float, ts: int) -> None:
        gamma = 1.0
        if self.store.get("app_switch", True):
            prof = self.store.profile_for(self.window_class)[1]
            gamma = float(prof.get("gamma", 1.0)) if prof else 1.0
        # los ejes llegan normalizados a la imagen (0..1) desde el APK
        u = min(max(float(x), 0.0), 1.0)
        v = min(max(float(y), 0.0), 1.0)
        p = min(max(float(pressure), 0.0), 1.0)
        if gamma != 1.0 and p > 0:
            p = p ** gamma
        touching = typ == 2
        if typ == 3:
            touching = False
            p = 0.0
        with self._pen_lock:
            if self.tablet:
                try:
                    self.tablet.emit(u, v, p, tilt_x, tilt_y, touching,
                                     buttons, tool == 2)
                except Exception as exc:
                    self.error = f"uinput: {exc}"
        self.pen_events += 1
        if self.pen_events % 60 == 1:
            self.log(f"lapiz: {self.pen_events} eventos · u={u:.3f} v={v:.3f} "
                     f"p={p:.3f} tipo={typ} presion={touching}")

    # ------------------------------------------------------------------ dispositivos
    def _watch_devices(self) -> None:
        while not self.stop_event.is_set():
            try:
                devices = self.adb.devices()
            except Exception:
                devices = []
            dev = devices[0] if devices else None
            if dev is None:
                if self.serial:
                    self.log("tablet desconectada")
                    self._drop_device()
                with self.lock:
                    if self.phase != "error":
                        self.phase = "waiting"
                self.stop_event.wait(2.0)
                continue
            serial = dev["serial"]
            if serial != self.serial:
                self._adopt_device(serial, dev.get("model", ""))
            now = time.monotonic()
            if now - self._last_battery > 30:
                self._last_battery = now
                level = self.adb.battery(serial)
                with self.lock:
                    self.battery = level
            # lanzamiento diferido: la tablet puede estar bloqueada al conectar
            if (self.store.get("auto_launch", True)
                    and self.launched_for != serial
                    and now - self._last_launch_try > 4):
                self._last_launch_try = now
                try:
                    asleep = not self.adb.is_awake(serial)
                    locked = self.adb.is_locked(serial)
                except Exception:
                    asleep, locked = True, True
                if not asleep and not locked:
                    self._launch_app(serial)
                elif asleep:
                    with self.lock:
                        if self.phase == "connected":
                            self.phase = "asleep"
            with self.lock:
                if self.phase in ("waiting", "connected", "asleep"):
                    if self.video and self.video.count:
                        self.phase = "mirroring"
                    elif self.launched_for == serial:
                        self.phase = "connected"
            self.stop_event.wait(2.0)

    def _adopt_device(self, serial: str, model: str) -> None:
        self.serial = serial
        self.model = model
        self.launched_for = None
        self.apk_missing_reported = False
        self.log(f"tablet conectada: {model or serial} ({serial})")
        try:
            self.adb.reverse(serial, cfg.VIDEO_PORT)
            self.adb.reverse(serial, cfg.INPUT_PORT)
            self.log(f"adb reverse: {cfg.VIDEO_PORT} y {cfg.INPUT_PORT}")
        except Exception as exc:
            self.error = f"adb reverse: {exc}"
            self.log(self.error)
        with self.lock:
            self.phase = "connected"
        self._apply_tablet_geometry()

    def _drop_device(self) -> None:
        if self.serial:
            self.adb.remove_reverse(self.serial, cfg.VIDEO_PORT)
            self.adb.remove_reverse(self.serial, cfg.INPUT_PORT)
        self.serial = None
        self.model = ""
        self.battery = None
        self.launched_for = None
        if self.encoder:
            self.encoder.stop()
        self._on_leave()
        with self._pen_lock:
            if self.tablet:
                try:
                    self.tablet.close()
                except Exception:
                    pass
                self.tablet = None

    def _launch_app(self, serial: str) -> None:
        try:
            if not self.adb.has_package(serial, PACKAGE):
                if not self.apk_missing_reported:
                    self.apk_missing_reported = True
                    self.log("la APK oPenLink no esta instalada en la tablet "
                             "(usá 'Instalar APK' y elegí el archivo)")
                return
            self.adb.launch(serial, PACKAGE)
            self.launched_for = serial
            self.log("app abierta en la tablet")
        except Exception as exc:
            self.error = f"no pude abrir la app: {exc}"
            self.log(self.error)

    # ------------------------------------------------------------------ ventana
    def _watch_window(self) -> None:
        while not self.stop_event.is_set():
            try:
                win = active_window() or {}
                cls = str(win.get("class", "") or "")
                title = str(win.get("title", "") or "")
            except Exception:
                cls, title = "", ""
            slug, prof = (None, {})
            if self.store.get("app_switch", True):
                slug, prof = self.store.profile_for(cls)
            with self.lock:
                if cls != self.window_class or slug != self.profile_slug:
                    self.window_class = cls
                    self.window_title = title
                    self.profile_slug = slug
                    self.profile_name = prof.get("name", "") if prof else ""
                    if slug:
                        self.log(f"perfil activo: {self.profile_name} ({cls})")
            self.stop_event.wait(0.6)

    # ------------------------------------------------------------------ config
    def _watch_config(self) -> None:
        """Permite cambiar de modo editando config.json o desde otra terminal."""
        try:
            last = cfg.CONFIG_PATH.stat().st_mtime
        except OSError:
            last = 0.0
        while not self.stop_event.is_set():
            self.stop_event.wait(1.0)
            try:
                mtime = cfg.CONFIG_PATH.stat().st_mtime
            except OSError:
                continue
            if mtime == last:
                continue
            last = mtime
            try:
                with cfg.CONFIG_PATH.open("r", encoding="utf-8") as fh:
                    data = json.load(fh)
            except (OSError, ValueError):
                continue
            mode = data.get("mode")
            if mode in cfg.MODES and mode != self.mode:
                self.log("cambio de modo detectado en la configuracion")
                self.set_mode(mode)

    # ------------------------------------------------------------------ encoder
    def _watch_encoder(self) -> None:
        idle = float(self.store.get("idle_stop", 20))
        while not self.stop_event.is_set():
            time.sleep(1.0)
            if self.mode != "mirror":
                continue
            enc = self.encoder
            if not enc or not enc.running:
                with self.lock:
                    if self.phase == "mirroring":
                        self.phase = "connected"
                continue
            if self.video and self.video.count == 0:
                last = max(self._last_video, self.video.last_client, self._encoder_boot)
                if idle > 0 and time.monotonic() - last > idle:
                    self.log("video: sin clientes, detengo el codificador")
                    enc.stop()
                    with self.lock:
                        self.phase = "connected"

    # ------------------------------------------------------------------ acciones
    def set_mode(self, mode: str) -> None:
        """'black' = tableta grafica normal; 'mirror' = duplicar pantalla."""
        if mode not in cfg.MODES:
            return
        changed = mode != self.mode
        self.mode = mode
        self.mirror_enabled = mode == "mirror"
        self.store.set("mode", mode)
        if mode == "black" and self.encoder:
            self.encoder.stop()
        if changed:
            self.log(f"modo: {'pantalla negra' if mode == 'black' else 'espejo'}")
        if self.video:
            self.video.broadcast_control({"t": "mode", "mode": mode})

    def launch(self) -> None:
        if not self.serial:
            self.log("no hay tablet conectada")
            return
        self._launch_app(self.serial)

    def stop_app(self) -> None:
        if self.encoder:
            self.encoder.stop()
        if self.serial:
            self.adb.force_stop(self.serial, PACKAGE)
        with self.lock:
            self.phase = "connected" if self.serial else "waiting"
        self.log("app detenida en la tablet")

    def stop_mirror(self) -> None:
        self.stop_app()

    def restart_encoder(self) -> None:
        if self.mode != "mirror":
            self.log("el modo negro no usa codificador de video")
            return
        if self.encoder:
            self.encoder.stop()
        self.encoder = None
        self._ensure_encoder(start=True)

    def install_apk(self, path: str) -> None:
        """Instala una APK elegida por el usuario (no va dentro del AppImage)."""
        if not self.serial:
            self.log("no hay tablet conectada")
            return
        if not path or not Path(path).is_file():
            self.log("archivo APK no valido")
            return
        try:
            self.log(f"instalando {Path(path).name} en la tablet...")
            self.adb.install(self.serial, path)
            self.log("APK instalada")
        except Exception as exc:
            self.error = str(exc)
            self.log(f"fallo al instalar: {exc}")

    def set_mirror(self, enabled: bool) -> None:
        self.set_mode("mirror" if enabled else "black")

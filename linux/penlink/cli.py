# SPDX-License-Identifier: GPL-3.0-only
"""Punto de entrada de oPenLink."""
from __future__ import annotations

import argparse
import fcntl
import os
import signal
import sys
import time
from pathlib import Path

from . import APP_NAME, __version__
from .config import Store
from .daemon import Daemon


def single_instance(marker: str = "gui") -> bool:
    """Devuelve True si somos la instancia principal.

    Si hay una GUI abierta le pedimos que se muestre; si solo hay un daemon
    sin interfaz, lo cerramos para que esta instancia pueda mostrar la ventana.
    """
    cache = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "penlink"
    cache.mkdir(parents=True, exist_ok=True)
    lock_path = cache / "penlink.lock"
    # "a+" para no borrar el PID del proceso que ya tiene el bloqueo
    fd = open(lock_path, "a+")

    for attempt in range(2):
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            fd.seek(0)
            fd.truncate()
            fd.write(f"{os.getpid()}\n{marker}\n")
            fd.flush()
            single_instance.fd = fd  # type: ignore[attr-defined]
            return True
        except OSError:
            pass

        old_marker = ""
        try:
            parts = (lock_path.read_text().strip().splitlines() + [""])[:2]
            pid = int(parts[0])
            old_marker = parts[1]
        except (OSError, ValueError):
            pid = 0

        if pid > 0:
            try:
                if old_marker == "headless":
                    # el daemon no tiene ventana: lo cerramos y tomamos el control
                    os.kill(pid, signal.SIGTERM)
                    for _ in range(30):
                        time.sleep(0.1)
                        try:
                            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                            fd.seek(0)
                            fd.truncate()
                            fd.write(f"{os.getpid()}\n{marker}\n")
                            fd.flush()
                            single_instance.fd = fd  # type: ignore[attr-defined]
                            return True
                        except OSError:
                            continue
                else:
                    os.kill(pid, signal.SIGUSR1)
            except OSError:
                pass
        return False
    return False


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="penlink",
        description="Usa una tablet Huawei como tableta grafica por USB.")
    parser.add_argument("--daemon", action="store_true",
                        help="sin interfaz: solo servidores y conexion")
    parser.add_argument("--tray", action="store_true",
                        help="arranca oculto en la bandeja del sistema")
    parser.add_argument("--fps", type=int, help="fotogramas por segundo (30-120)")
    parser.add_argument("--qp", type=int, help="calidad H.264 (menor = mejor)")
    parser.add_argument("--encoder", choices=["auto", "vaapi", "x264"],
                        help="codificador de video")
    parser.add_argument("--output", help="monitor de Hyprland (p.ej. eDP-1)")
    parser.add_argument("--mode", choices=["black", "mirror"],
                        help="black = tableta grafica, mirror = duplicar pantalla")
    parser.add_argument("--version", action="version",
                        version=f"{APP_NAME} {__version__}")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if not single_instance("headless" if args.daemon else "gui"):
        print(f"{APP_NAME} ya esta en marcha (ventana solicitada).")
        return 0

    store = Store()
    if args.fps:
        store.set("fps", max(5, min(args.fps, 120)))
    if args.qp:
        store.set("qp", max(16, min(args.qp, 40)))
    if args.encoder:
        store.set("encoder", args.encoder)
    if args.output is not None:
        store.set("output", args.output or None)
    if args.mode:
        store.set("mode", args.mode)

    daemon = Daemon(store)
    daemon.start()

    if args.daemon:
        stopping = False

        def stop(*_):
            nonlocal stopping
            stopping = True

        signal.signal(signal.SIGTERM, stop)
        signal.signal(signal.SIGINT, stop)
        signal.signal(signal.SIGUSR1, lambda *_: None)
        print(f"{APP_NAME} {__version__} en segundo plano. Ctrl+C para salir.")
        try:
            while not stopping:
                time.sleep(0.5)
        finally:
            daemon.stop()
            # Evita SIGBUS al desmontar el AppImage mientras Python finaliza.
            sys.stdout.flush()
            sys.stderr.flush()
            os._exit(0)

    try:
        from .gui import run_gui
    except Exception as exc:
        print(f"No pude cargar la interfaz: {exc}", file=sys.stderr)
        print("Usa --daemon para el modo sin interfaz.", file=sys.stderr)
        daemon.stop()
        return 1
    try:
        code = run_gui(store, daemon, start_hidden=args.tray)
    finally:
        daemon.stop()
        sys.stdout.flush()
        sys.stderr.flush()
        # El runtime AppImage desmonta FUSE al salir; Python finalizando desde
        # esa memoria mmap'd provoca SIGBUS. Salimos sin finalizacion.
        os._exit(int(code or 0))


if __name__ == "__main__":
    raise SystemExit(main())

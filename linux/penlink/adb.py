# SPDX-License-Identifier: GPL-3.0-only
"""Envoltorio de ADB y consultas al escritorio (Hyprland)."""
from __future__ import annotations

import json
import os
import shutil
import subprocess

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ADB_CANDIDATES = [
    os.environ.get("ADB"),
    shutil.which("adb"),
    os.path.expanduser("~/.local/share/android-platform-tools/platform-tools/adb"),
    "/usr/bin/adb",
]


def find_adb() -> str | None:
    for cand in ADB_CANDIDATES:
        if cand and os.path.isfile(cand) and os.access(cand, os.X_OK):
            return cand
    return None


class Adb:
    def __init__(self) -> None:
        self.path = find_adb()
        self.error = None
        if not self.path:
            self.error = "No encuentro adb (android-tools)."

    @property
    def ok(self) -> bool:
        return bool(self.path)

    def run(self, *args: str, timeout: float = 15, binary: bool = False) -> str | bytes:
        if not self.path:
            raise RuntimeError(self.error)
        proc = subprocess.run(
            [self.path, *args], capture_output=True, timeout=timeout,
            text=not binary,
        )
        if proc.returncode != 0:
            err = proc.stderr
            if isinstance(err, bytes):
                err = err.decode("utf-8", "replace")
            raise RuntimeError((err or "adb fallo").strip().splitlines()[-1][:300])
        return proc.stdout

    def devices(self) -> list[dict]:
        if not self.path:
            return []
        try:
            out = self.run("devices", "-l")
        except Exception:
            return []
        found = []
        for line in str(out).splitlines()[1:]:
            parts = line.split()
            if len(parts) < 2 or parts[1] != "device":
                continue
            serial = parts[0]
            model = ""
            for token in parts[2:]:
                if token.startswith("model:"):
                    model = token.split(":", 1)[1].replace("_", " ")
            found.append({"serial": serial, "model": model})
        return found

    def device(self, serial: str) -> dict | None:
        for dev in self.devices():
            if dev["serial"] == serial:
                return dev
        return None

    def shell(self, serial: str, *args: str, timeout: float = 12) -> str:
        return str(self.run("-s", serial, "shell", *args, timeout=timeout))

    def reverse(self, serial: str, local: int, remote: int | None = None) -> None:
        remote = local if remote is None else remote
        self.run("-s", serial, "reverse", f"tcp:{remote}", f"tcp:{local}", timeout=8)

    def reverse_list(self, serial: str) -> str:
        return str(self.run("-s", serial, "reverse", "--list", timeout=8))

    def remove_reverse(self, serial: str, remote: int) -> None:
        try:
            self.run("-s", serial, "reverse", "--remove", f"tcp:{remote}", timeout=6)
        except Exception:
            pass

    def is_locked(self, serial: str) -> bool:
        try:
            out = self.shell(serial, "dumpsys", "window", timeout=12)
        except Exception:
            return False
        return any(key in out for key in (
            "mDreamingLockscreen=true", "mShowingLockscreen=true",
            "isStatusBarKeyguard=true",
        ))

    def is_awake(self, serial: str) -> bool:
        try:
            out = self.shell(serial, "dumpsys", "power", timeout=12)
        except Exception:
            return False
        return "mWakefulness=Awake" in out

    def has_package(self, serial: str, package: str) -> bool:
        try:
            out = self.shell(serial, "pm", "list", "packages", package, timeout=15)
            return package in out
        except Exception:
            return False

    def install(self, serial: str, apk: str) -> None:
        # `adb install` abre el instalador de Huawei y puede bloquearse pidiendo
        # confirmacion. `pm install` instala directamente sin esa pantalla.
        remote = "/data/local/tmp/penlink-tmp.apk"
        self.run("-s", serial, "push", apk, remote, timeout=120)
        try:
            out = self.shell(serial, "pm", "install", "-r", "-d", remote, timeout=180)
            if "Success" not in out:
                raise RuntimeError(f"pm install: {out.strip()[-200:]}")
        finally:
            try:
                self.shell(serial, "rm", "-f", remote, timeout=10)
            except Exception:
                pass

    def launch(self, serial: str, package: str) -> None:
        self.shell(serial, "am", "start", "-n", f"{package}/.MainActivity", timeout=15)

    def force_stop(self, serial: str, package: str) -> None:
        try:
            self.shell(serial, "am", "force-stop", package, timeout=10)
        except Exception:
            pass

    def battery(self, serial: str) -> int | None:
        try:
            out = self.shell(serial, "dumpsys", "battery", timeout=10)
        except Exception:
            return None
        for line in out.splitlines():
            line = line.strip()
            if line.startswith("level:"):
                try:
                    return int(line.split(":", 1)[1])
                except ValueError:
                    return None
        return None

    def display_size(self, serial: str) -> tuple[int, int] | None:
        try:
            out = self.shell(serial, "wm", "size", timeout=10)
        except Exception:
            return None
        for line in out.splitlines():
            if "Override size" in line or "Physical size" in line:
                try:
                    size = line.split(":", 1)[1].strip().split()[0]
                    w, h = size.split("x")
                    return int(w), int(h)
                except (IndexError, ValueError):
                    continue
        return None


def hyprctl_json(args: list[str]):
    try:
        out = subprocess.run(["hyprctl", *args, "-j"], capture_output=True,
                             text=True, timeout=5)
        if out.returncode == 0 and out.stdout.strip():
            return json.loads(out.stdout)
    except Exception:
        pass
    return None


def active_window() -> dict | None:
    """Ventana activa de Hyprland (clase, titulo, direccion)."""
    data = hyprctl_json(["activewindow"])
    if isinstance(data, dict):
        return data
    return None


def monitors() -> list[dict]:
    data = hyprctl_json(["monitors"])
    return data if isinstance(data, list) else []


def desktop_bbox() -> tuple[int, int, int, int]:
    mons = monitors()
    if not mons:
        return 0, 0, 1920, 1080
    x0 = min(int(m.get("x", 0)) for m in mons)
    y0 = min(int(m.get("y", 0)) for m in mons)
    x1 = max(int(m.get("x", 0)) + int(m.get("width", 1920)) for m in mons)
    y1 = max(int(m.get("y", 0)) + int(m.get("height", 1080)) for m in mons)
    return x0, y0, x1 - x0, y1 - y0


def target_geometry(output: str | None = None) -> tuple[int, int, int, int, str]:
    mons = monitors()
    chosen = None
    if output:
        chosen = next((m for m in mons if m.get("name") == output), None)
    if chosen is None and mons:
        chosen = next((m for m in mons if m.get("focused")), mons[0])
    if chosen:
        return (int(chosen["x"]), int(chosen["y"]),
                int(chosen["width"]), int(chosen["height"]), chosen["name"])
    return 0, 0, 1920, 1080, "eDP-1"

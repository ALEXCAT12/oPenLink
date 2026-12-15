# SPDX-License-Identifier: GPL-3.0-only
"""Configuracion persistente y perfiles de aplicaciones."""
from __future__ import annotations

import copy
import json
import os
import threading
from pathlib import Path

APP_ID = "io.penlink"

# Puertos fijos: el APK los conoce y adb reverse los publica en el dispositivo.
VIDEO_PORT = 47654
INPUT_PORT = 47655

CONFIG_DIR = Path(os.environ.get("PENLINK_CONFIG", Path.home() / ".config" / "penlink"))
CONFIG_PATH = CONFIG_DIR / "config.json"
PROFILES_PATH = CONFIG_DIR / "profiles.json"

MODES = ("black", "mirror")

BASE_PROFILE = {
    "name": "",
    "match": [],
    "gamma": 1.0,
    "enabled": True,
    "mode": None,       # None = usar el modo global
    "exec": "",         # comando para el lanzador
}

DEFAULT_PROFILES = {
    "krita": {
        "name": "Krita",
        "match": ["krita"],
        "gamma": 0.85,
        "enabled": True,
    },
    "blender": {
        "name": "Blender",
        "match": ["blender"],
        "gamma": 1.0,
        "enabled": True,
    },
    "gimp": {
        "name": "GIMP",
        "match": ["gimp"],
        "gamma": 1.0,
        "enabled": True,
    },
    "xournalpp": {
        "name": "Xournal++",
        "match": ["xournalpp", "xournal++"],
        "gamma": 0.9,
        "enabled": True,
    },
    "inkscape": {
        "name": "Inkscape",
        "match": ["inkscape"],
        "gamma": 1.0,
        "enabled": True,
    },
    "mypaint": {
        "name": "MyPaint",
        "match": ["mypaint"],
        "gamma": 1.0,
        "enabled": True,
    },
    "kdenlive": {
        "name": "Kdenlive",
        "match": ["kdenlive"],
        "gamma": 1.0,
        "enabled": True,
    },
    "obs": {
        "name": "OBS Studio",
        "match": ["obs"],
        "gamma": 1.0,
        "enabled": True,
    },
    "davinci": {
        "name": "DaVinci Resolve",
        "match": ["resolve", "davinci"],
        "gamma": 1.0,
        "enabled": True,
    },
}

DEFAULT_CONFIG = {
    "version": 1,
    "fps": 60,
    "qp": 26,
    "encoder": "auto",
    "output": None,
    "auto_launch": True,
    "auto_start": False,
    "idle_stop": 20,
    "app_switch": True,
    "mode": "black",      # "black" = tableta grafica, "mirror" = duplicar pantalla
}


def _merge(base: dict, extra: dict) -> dict:
    out = copy.deepcopy(base)
    for key, value in extra.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _merge(out[key], value)
        else:
            out[key] = value
    return out


class Store:
    """Config + perfiles con guardado atomico y seguro entre hilos."""

    def __init__(self) -> None:
        self.lock = threading.RLock()
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        self.config = self._load(CONFIG_PATH, DEFAULT_CONFIG)
        self.profiles = self._load(PROFILES_PATH, DEFAULT_PROFILES)
        # los perfiles por defecto se completan sin pisar los del usuario
        self.profiles = _merge(DEFAULT_PROFILES, self.profiles)
        for slug, prof in self.profiles.items():
            self.profiles[slug] = _merge(BASE_PROFILE, prof)
        mode = self.config.get("mode", "black")
        if mode not in MODES:
            mode = "black"
        self.config["mode"] = mode
        self.save()

    @staticmethod
    def _load(path: Path, default: dict) -> dict:
        try:
            with path.open("r", encoding="utf-8") as fh:
                data = json.load(fh)
            if isinstance(data, dict):
                return data
        except (OSError, ValueError):
            pass
        return copy.deepcopy(default)

    def save(self) -> None:
        with self.lock:
            self._write(CONFIG_PATH, self.config)
            self._write(PROFILES_PATH, self.profiles)

    @staticmethod
    def _write(path: Path, data: dict) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        with tmp.open("w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2, ensure_ascii=False)
            fh.write("\n")
        os.replace(tmp, path)

    # ------------------------------------------------------------------ config
    def get(self, key: str, default=None):
        with self.lock:
            return self.config.get(key, default)

    def set(self, key: str, value) -> None:
        with self.lock:
            self.config[key] = value
            self._write(CONFIG_PATH, self.config)

    # ---------------------------------------------------------------- perfiles
    def profile_for(self, window_class: str | None) -> tuple[str, dict] | tuple[None, dict]:
        if not window_class:
            return None, {}
        needle = window_class.lower()
        with self.lock:
            for slug, prof in self.profiles.items():
                if not prof.get("enabled", True):
                    continue
                for match in prof.get("match", []):
                    if match and match.lower() in needle:
                        return slug, dict(prof)
        return None, {}

    def upsert_profile(self, slug: str, data: dict) -> None:
        with self.lock:
            self.profiles[slug] = data
            self._write(PROFILES_PATH, self.profiles)

    def delete_profile(self, slug: str) -> None:
        with self.lock:
            self.profiles.pop(slug, None)
            self._write(PROFILES_PATH, self.profiles)

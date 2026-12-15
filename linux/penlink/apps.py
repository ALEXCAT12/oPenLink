# SPDX-License-Identifier: GPL-3.0-only
"""Descubrimiento de aplicaciones graficas para el lanzador de oPenLink."""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

# (slug, nombre, coincidencias de clase, binarios, palabras clave de .desktop)
KNOWN_APPS = [
    ("krita", "Krita", ["krita"], ["krita"], ["krita"]),
    ("blender", "Blender", ["blender"], ["blender"], ["blender"]),
    ("gimp", "GIMP", ["gimp"], ["gimp"], ["gimp"]),
    ("xournalpp", "Xournal++", ["xournalpp", "xournal++"],
     ["xournalpp"], ["xournal"]),
    ("inkscape", "Inkscape", ["inkscape"], ["inkscape"], ["inkscape"]),
    ("mypaint", "MyPaint", ["mypaint"], ["mypaint"], ["mypaint"]),
    ("kdenlive", "Kdenlive", ["kdenlive"], ["kdenlive"], ["kdenlive"]),
    ("obs", "OBS Studio", ["obs"], ["obs", "obs-studio"], ["obs studio", "obs"]),
    ("davinci", "DaVinci Resolve", ["resolve", "davinci"],
     ["resolve", "davinci-resolve"], ["davinci", "resolve"]),
]

DESKTOP_DIRS = [
    Path("/usr/share/applications"),
    Path("/usr/local/share/applications"),
    Path.home() / ".local/share/applications",
]


def _parse_desktop(path: Path) -> dict:
    data = {}
    try:
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.startswith("[Desktop Entry]") or line.startswith("["):
                continue
            if "=" not in line:
                continue
            key, value = line.split("=", 1)
            if key in ("Name", "Exec", "TryExec", "Icon", "Categories"):
                data[key] = value.strip()
    except OSError:
        pass
    return data


def desktop_entries() -> list[dict]:
    entries = []
    seen = set()
    for folder in DESKTOP_DIRS:
        if not folder.is_dir():
            continue
        for path in folder.glob("*.desktop"):
            data = _parse_desktop(path)
            name = data.get("Name", "")
            if not name or data.get("NoDisplay") == "true":
                continue
            if name in seen:
                continue
            seen.add(name)
            entries.append({
                "name": name,
                "exec": data.get("Exec", ""),
                "icon": data.get("Icon", ""),
                "categories": data.get("Categories", ""),
                "desktop": path.name,
            })
    return entries


def installed_apps() -> list[dict]:
    """Apps conocidas instaladas, con comando de lanzamiento listo."""
    entries = desktop_entries()
    out = []
    for slug, name, matches, binaries, keywords in KNOWN_APPS:
        binary = next((b for b in binaries if shutil.which(b)), None)
        entry = None
        for item in entries:
            haystack = item["name"].lower()
            if any(word in haystack for word in keywords):
                entry = item
                break
        command = ""
        if entry and entry.get("exec"):
            command = _clean_exec(entry["exec"])
        elif binary:
            command = binary
        if not command:
            continue
        out.append({
            "slug": slug,
            "name": name,
            "match": list(matches),
            "exec": command,
            "icon": entry.get("icon", "") if entry else binary,
            "installed": True,
        })
    return out


def _clean_exec(exec_line: str) -> str:
    """Quita campos %F/%u y variables de un Exec de .desktop."""
    parts = exec_line.split()
    clean = []
    for part in parts:
        if part.startswith("%"):
            continue
        clean.append(part)
    return " ".join(clean)


def launch(command: str) -> tuple[bool, str]:
    """Lanza una app de escritorio en la sesion actual."""
    if not command.strip():
        return False, "sin comando"
    try:
        subprocess.Popen(command, shell=True, start_new_session=True,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True, ""
    except Exception as exc:
        return False, str(exc)

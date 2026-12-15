#!/usr/bin/env bash
# Lanzador de desarrollo (sin AppImage).
HERE="$(cd "$(dirname "$0")" && pwd)"
exec env PYTHONPATH="$HERE/linux${PYTHONPATH:+:$PYTHONPATH}" \
    python3 -m penlink "$@"

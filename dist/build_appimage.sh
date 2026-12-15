#!/usr/bin/env bash
# Construye oPenLink-x86_64.AppImage con Python, PySide6 y evdev.
# La APK es un archivo separado: se instala a mano desde la GUI.
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/.." && pwd)"
CACHE="${PENLINK_BUILD_CACHE:-$HOME/.cache/penlink-build}"
DIST="$ROOT/dist"
APPDIR="$DIST/AppDir"
PYVER="python3.14"
SYS_PY="/usr/lib/$PYVER"

command -v rsync >/dev/null || { echo "falta rsync" >&2; exit 1; }
echo "== AppDir =="
rm -rf "$APPDIR"
mkdir -p "$APPDIR/usr/bin" "$APPDIR/usr/lib" \
         "$APPDIR/usr/lib/$PYVER/site-packages"

cp /usr/bin/$PYVER "$APPDIR/usr/bin/$PYVER"
cp /usr/lib/libpython3.14.so.1.0 "$APPDIR/usr/lib/"
rsync -a --no-group --exclude 'site-packages' --exclude '__pycache__' \
      "$SYS_PY/" "$APPDIR/usr/lib/$PYVER/"
cp -a "$SYS_PY/site-packages/PySide6" "$APPDIR/usr/lib/$PYVER/site-packages/"
cp -a "$SYS_PY/site-packages/shiboken6" "$APPDIR/usr/lib/$PYVER/site-packages/"
cp -a "$HOME/.local/lib/$PYVER/site-packages/evdev" \
      "$APPDIR/usr/lib/$PYVER/site-packages/"
cp -a "$ROOT/linux/penlink" "$APPDIR/usr/lib/$PYVER/site-packages/"
cp "$DIST/penlink.png" "$APPDIR/penlink.png"
cp "$DIST/penlink.png" "$APPDIR/usr/lib/$PYVER/site-packages/penlink/penlink.png"

cat > "$APPDIR/AppRun" <<'EOF'
#!/bin/sh
HERE="$(dirname "$(readlink -f "$0")")"
export PYTHONHOME="$HERE/usr"
export PYTHONPATH="$HERE/usr/lib/python3.14/site-packages"
export LD_LIBRARY_PATH="$HERE/usr/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
export QT_PLUGIN_PATH="$HERE/usr/lib/python3.14/site-packages/PySide6/Qt/plugins"
exec "$HERE/usr/bin/python3.14" -m penlink "$@"
EOF
chmod +x "$APPDIR/AppRun"

cat > "$APPDIR/penlink.desktop" <<'EOF'
[Desktop Entry]
Type=Application
Name=oPenLink
GenericName=Tablet grafica Huawei
Comment=Usa una Huawei MatePad como tableta grafica por USB
Exec=AppRun
Icon=penlink
Categories=Utility;Graphics;
Terminal=false
StartupNotify=false
EOF

echo "== AppImage =="
TOOL="$CACHE/appimagetool"
if [ ! -x "$TOOL" ]; then
    echo "falta appimagetool en $CACHE" >&2
    exit 1
fi
cd "$DIST"
ARCH=x86_64 "$TOOL" AppDir oPenLink-x86_64.AppImage
chmod +x oPenLink-x86_64.AppImage
ls -lh oPenLink-x86_64.AppImage

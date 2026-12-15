#!/usr/bin/env bash
# Compila PenLink.apk sin Gradle: aapt2 + javac + d8 + apksigner.
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
CACHE="${PENLINK_BUILD_CACHE:-$HOME/.cache/penlink-build}"
SDK="${ANDROID_SDK_ROOT:-$CACHE}"

JDK="${JAVA_HOME:-}"
if [ -z "$JDK" ]; then
    JDK="$(ls -d "$CACHE"/jdk-17* 2>/dev/null | head -1)"
fi
BT="$(ls -d "$CACHE"/android-14 2>/dev/null | head -1)"
if [ -z "$BT" ]; then
    BT="$(ls -d "$SDK"/build-tools/* 2>/dev/null | head -1)"
fi
PLATFORM=""
for candidate in "$CACHE"/android-35 "$SDK"/platforms/android-35 "$SDK"/platforms/android-34; do
    if [ -f "$candidate/android.jar" ]; then PLATFORM="$candidate"; break; fi
done

if [ -z "$JDK" ] || [ ! -x "$JDK/bin/javac" ]; then
    echo "ERROR: falta el JDK 17 (define JAVA_HOME)" >&2
    exit 1
fi
if [ -z "$BT" ] || [ ! -x "$BT/aapt2" ]; then
    echo "ERROR: faltan las build-tools de Android" >&2
    exit 1
fi
if [ -z "$PLATFORM" ]; then
    echo "ERROR: falta android.jar (platform 34/35)" >&2
    exit 1
fi

export JAVA_HOME="$JDK"
export PATH="$JDK/bin:$BT:$PATH"

BUILD="$HERE/build"
rm -rf "$BUILD"
mkdir -p "$BUILD/classes" "$BUILD/dex"

echo "== iconos =="
python3 "$HERE/make_icon.py"

echo "== recursos =="
"$BT/aapt2" compile --dir "$HERE/res" -o "$BUILD/res.zip"
"$BT/aapt2" link -o "$BUILD/unsigned.apk" \
    -I "$PLATFORM/android.jar" \
    --manifest "$HERE/AndroidManifest.xml" \
    --min-sdk-version 26 --target-sdk-version 35 \
    --version-code 1 --version-name 1.0.0 \
    "$BUILD/res.zip"

echo "== java =="
mapfile -t SOURCES < <(find "$HERE/src" -name '*.java')
"$JDK/bin/javac" -encoding UTF-8 -source 17 -target 17 -Xlint:-options \
    -classpath "$PLATFORM/android.jar" -d "$BUILD/classes" "${SOURCES[@]}"

echo "== dex =="
mapfile -t CLASSES < <(find "$BUILD/classes" -name '*.class')
"$BT/d8" --release --min-api 26 --lib "$PLATFORM/android.jar" \
    --output "$BUILD/dex" "${CLASSES[@]}"

cp "$BUILD/unsigned.apk" "$BUILD/app.apk"
(cd "$BUILD/dex" && zip -q "$BUILD/app.apk" classes.dex)

echo "== firma =="
KS="$HERE/keystore/penlink.jks"
if [ ! -f "$KS" ]; then
    mkdir -p "$(dirname "$KS")"
    "$JDK/bin/keytool" -genkeypair -keystore "$KS" -alias penlink \
        -storepass penlink -keypass penlink -keyalg RSA -keysize 2048 \
        -validity 10000 -dname "CN=PenLink, O=PenLink" >/dev/null 2>&1
fi
"$BT/zipalign" -f 4 "$BUILD/app.apk" "$BUILD/aligned.apk"
"$BT/apksigner" sign --ks "$KS" --ks-pass pass:penlink --key-pass pass:penlink \
    --out "$BUILD/PenLink.apk" "$BUILD/aligned.apk"
"$BT/apksigner" verify --print-certs "$BUILD/PenLink.apk" | head -4

ls -lh "$BUILD/PenLink.apk"
cp "$BUILD/PenLink.apk" "$HERE/../dist/PenLink.apk"
echo "OK: $HERE/../dist/PenLink.apk"

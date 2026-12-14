#!/bin/sh
# Simple IPTV EPG - AIO Team / Pawel Pawelek
set -eu
PLUGIN_DIR="/usr/lib/enigma2/python/Plugins/Extensions/SimpleIPTV_EPG"
REPO_ARCHIVE="https://github.com/OliOli2013/SimpleIPTV_EPG/archive/refs/heads/main.zip"
umask 022
TEMP=$(mktemp -d /tmp/simpleiptvepg.XXXXXX)
WORK=''
cleanup() {
    if [ -n "$WORK" ]; then
        if [ -d "$WORK/old" ] && [ ! -e "$PLUGIN_DIR" ]; then
            mv "$WORK/old" "$PLUGIN_DIR" || return 1
        fi
        rm -rf "$WORK"
    fi
    rm -rf "$TEMP"
}
trap cleanup EXIT
trap 'exit 1' HUP INT TERM
[ -d /usr/lib/enigma2/python/Plugins/Extensions ] || { echo "Enigma2 not found"; exit 1; }
command -v python3 >/dev/null 2>&1 || { echo "Wymagany jest Python 3."; exit 1; }
# AIO Panel and the built-in updater use the same verified release as manual installs.
if command -v opkg >/dev/null 2>&1 || command -v dpkg >/dev/null 2>&1; then
    if command -v opkg >/dev/null 2>&1; then
        FORMAT=ipk
        EXPECTED=87106a0cb1b835f29720f574a3f2bf41b24f3a35615d873003a6c782957a89e0
    else
        FORMAT=deb
        EXPECTED=a0e440e8308c04f537b7dc67992370185153e1e124f46a2a2be71cdcfb92e769
    fi
    NAME="enigma2-plugin-extensions-simpleiptvepg_4.0.2-r1_all.$FORMAT"
    FILE="$TEMP/$NAME"
    URL="https://raw.githubusercontent.com/OliOli2013/SimpleIPTV_EPG/main/dist/$NAME"
    if command -v curl >/dev/null 2>&1; then
        curl -fLsS --connect-timeout 20 --max-time 180 -o "$FILE" "$URL"
    elif command -v wget >/dev/null 2>&1; then
        wget -T 45 -t 2 -O "$FILE" "$URL"
    else
        echo "Brak wget lub curl."; exit 1
    fi
    python3 - "$FILE" "$EXPECTED" <<'VERIFY'
import hashlib, sys
with open(sys.argv[1], "rb") as package:
    if hashlib.sha256(package.read()).hexdigest() != sys.argv[2]:
        sys.exit("Błędna suma SHA-256 pakietu. Instalacja przerwana.")
VERIFY
    if [ "$FORMAT" = ipk ]; then
        if ! opkg install "$FILE"; then
            echo "Instalacja IPK nie powiodła się. Sprawdź komunikat OPKG powyżej. Jeśli brakuje pakietów, odśwież indeks przez opkg update i ponów instalację."
            exit 1
        fi
    else
        dpkg -i "$FILE"
    fi
    echo "Simple IPTV EPG 4.0.2-r1. Uruchom ponownie GUI Enigma2."
    exit 0
fi
# Source-only images without either package manager.
command -v unzip >/dev/null 2>&1 || { echo "unzip not installed"; exit 1; }


if command -v wget >/dev/null 2>&1; then
    wget -q -O "$TEMP/code.zip" "$REPO_ARCHIVE"
elif command -v curl >/dev/null 2>&1; then
    curl -fLsS --connect-timeout 20 --max-time 180 -o "$TEMP/code.zip" "$REPO_ARCHIVE"
else
    echo "wget or curl required"; exit 1
fi
[ -s "$TEMP/code.zip" ] || { echo "Empty archive"; exit 1; }
unzip -q "$TEMP/code.zip" -d "$TEMP"
SRC="$TEMP/SimpleIPTV_EPG-main/src"
[ -s "$SRC/plugin.py" ] && [ -s "$SRC/worker.py" ] && [ -s "$SRC/epgimport_bridge.py" ] || { echo "Incomplete plugin source"; exit 1; }
WORK=$(mktemp -d "$(dirname "$PLUGIN_DIR")/.epg.XXXXXX")
mkdir "$WORK/new"
cp -a "$SRC"/. "$WORK/new/"
python3 - "$WORK/new" <<'VALIDATE'
import sys, os
for name in os.listdir(sys.argv[1]):
    if name.endswith('.py'):
        with open(os.path.join(sys.argv[1], name), 'rb') as f:
            compile(f.read(), name, 'exec')
VALIDATE
chmod 755 "$WORK/new"
if [ -d "$PLUGIN_DIR" ]; then mv "$PLUGIN_DIR" "$WORK/old"; fi
mv "$WORK/new" "$PLUGIN_DIR"
echo "Simple IPTV EPG installed. Restart Enigma2 GUI from its menu."

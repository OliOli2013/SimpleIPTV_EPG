#!/bin/sh
# Simple IPTV EPG - AIO Team / Pawel Pawelek
set -eu
PLUGIN_DIR="/usr/lib/enigma2/python/Plugins/Extensions/SimpleIPTV_EPG"
REPO_ARCHIVE="https://github.com/OliOli2013/SimpleIPTV_EPG/archive/refs/heads/main.zip"
PACKAGE=enigma2-plugin-extensions-simpleiptvepg
VERSION=4.1.0-r1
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
# Check the database AND files. OPKG may return success without installing an update.
opkg_current() {
    opkg status "$PACKAGE" > "$TEMP/status" 2>/dev/null || return 1
    python3 - "$TEMP/status" "$PACKAGE" "$VERSION" "$PLUGIN_DIR" <<'STATUS'
import os, sys
status, package, version, base = sys.argv[1:]
with open(status, encoding="utf-8", errors="replace") as stream:
    records = stream.read().split("\n\n")
for record in records:
    fields = dict(line.split(": ", 1) for line in record.splitlines() if ": " in line and not line.startswith(" "))
    state = fields.get("Status", "").split()
    if (fields.get("Package") == package and fields.get("Version") == version
            and state in (["install", "user", "installed"], ["install", "ok", "installed"])):
        break
else:
    sys.exit(1)
try:
    for name in ("plugin.py", "screens.py", "worker.py", "epgimport_bridge.py", "aio_identity.py", "aio_channels.py"):
        if not os.path.getsize(os.path.join(base, name)):
            sys.exit(1)
    with open(os.path.join(base, "constants.py"), encoding="utf-8") as stream:
        if ('PLUGIN_VERSION = "' + version + '"') not in stream.read().splitlines():
            sys.exit(1)
except OSError:
    sys.exit(1)
STATUS
}
# AIO Panel and the built-in updater use the same verified release as manual installs.
if command -v opkg >/dev/null 2>&1 || command -v dpkg >/dev/null 2>&1; then
    if command -v opkg >/dev/null 2>&1; then
        if opkg_current; then
            echo "Simple IPTV EPG $VERSION jest już zainstalowana. Uruchom ponownie GUI Enigma2."
            exit 0
        fi
        FORMAT=ipk
        EXPECTED=4f28349bd5de8c89a433f8c109f25d75b1854e489d07ea1560b6257a50ec87f7
    else
        FORMAT=deb
        EXPECTED=83c09cd62567017cad24e704db675adeb8fb60ff9b9070418717eb0f4519b39e
    fi
    NAME="${PACKAGE}_${VERSION}_all.$FORMAT"
    FILE="$TEMP/$NAME"
    # Send no receiver identifiers. The publisher verifies both mirrors using the same digest.
    URL="https://aio-iptv-projekt.pages.dev/pliki/$NAME"
    FALLBACK="https://raw.githubusercontent.com/OliOli2013/SimpleIPTV_EPG/main/dist/$NAME"
    fetch_package() {
        if command -v curl >/dev/null 2>&1; then
            curl -A "Enigma2-SimpleIPTVEPG/4.1.0" -fLsS --connect-timeout 15 --max-time 120 -o "$FILE" "$1"
        elif command -v wget >/dev/null 2>&1; then
            wget -U "Enigma2-SimpleIPTVEPG/4.1.0" -T 45 -t 2 -O "$FILE" "$1"
        else
            echo "Brak wget lub curl."; return 1
        fi
    }
    verify_package() {
        python3 - "$FILE" "$EXPECTED" <<'VERIFY'
import hashlib, sys
with open(sys.argv[1], "rb") as package:
    if hashlib.sha256(package.read()).hexdigest() != sys.argv[2]:
        sys.exit("Błędna suma SHA-256 pakietu.")
VERIFY
    }
    if ! fetch_package "$URL" || ! verify_package; then
        echo "Ponawiam pobieranie z GitHub."
        fetch_package "$FALLBACK"
        verify_package
    fi
    if [ "$FORMAT" = ipk ]; then
        if ! opkg install "$FILE"; then
            echo "Instalacja IPK nie powiodła się. Sprawdź komunikat OPKG powyżej. Jeśli brakuje pakietów, odśwież indeks przez opkg update i ponów instalację."
            exit 1
        fi
        if ! opkg_current; then
            echo "OPKG nie potwierdził wersji $VERSION w bazie i w plikach. Sprawdź opkg status $PACKAGE." >&2
            exit 1
        fi
    else
        dpkg -i "$FILE"
    fi
    echo "Simple IPTV EPG 4.1.0-r1. Uruchom ponownie GUI Enigma2."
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
[ -s "$SRC/plugin.py" ] && [ -s "$SRC/worker.py" ] && [ -s "$SRC/epgimport_bridge.py" ] && [ -s "$SRC/aio_identity.py" ] && [ -s "$SRC/aio_channels.py" ] || { echo "Incomplete plugin source"; exit 1; }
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

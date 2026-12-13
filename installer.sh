#!/bin/sh
# Simple IPTV EPG - AIO Team / Pawel Pawelek
set -eu
PLUGIN_DIR="/usr/lib/enigma2/python/Plugins/Extensions/SimpleIPTV_EPG"
REPO_ARCHIVE="https://github.com/OliOli2013/SimpleIPTV_EPG/archive/refs/heads/main.zip"
TEMP="/tmp/simpleiptvepg_install_$$"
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
command -v unzip >/dev/null 2>&1 || { echo "unzip not installed"; exit 1; }
command -v python3 >/dev/null 2>&1 || { echo "Simple IPTV EPG 4.x requires Python 3; no files were changed."; exit 1; }
mkdir -p "$TEMP"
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

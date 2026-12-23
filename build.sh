#!/bin/sh
set -eu
cd "$(dirname "$0")"
version=$(cat version)-r1
name=enigma2-plugin-extensions-simpleiptvepg
base=usr/lib/enigma2/python/Plugins/Extensions/SimpleIPTV_EPG
d=$(mktemp -d)
trap 'rm -rf "$d"' EXIT
mkdir -p "$d/data/$base" "$d/control" dist
cp src/*.py src/*.md src/*.png src/*.gz src/*.json src/*.txt src/version src/LICENSE "$d/data/$base/"
chmod 644 "$d/data/$base/"*
# OPKG resolves OpenEmbedded's split Python packages. DPKG uses python3.
export LC_ALL=C
# A constant mtime of zero can validate stale timestamp-based .pyc files
# on OpenPLi when a source changes but has exactly the same byte length.
epoch=$(python3 -c 'import json; print(int(json.load(open("release-info.json"))["source_date_epoch"]))')
test "$epoch" -gt 0
printf '2.0\n' > "$d/debian-binary"
tar --sort=name --format=gnu --owner=0 --group=0 --mtime="@$epoch" -C "$d/data" -czf "$d/data.tar.gz" ./usr
for ext in ipk deb; do
  if [ "$ext" = ipk ]; then
    depends="enigma2, python3-core, python3-compression, python3-difflib, python3-json, python3-netclient, python3-xml"
  else
    depends="enigma2, python3"
  fi
cat > "$d/control/control" <<EOF
Package: $name
Version: $version
Maintainer: Paweł Pawełek <aio-iptv@wp.pl>
Depends: $depends
Architecture: all
Section: extra
Priority: optional
Description: Simple IPTV EPG for Enigma2
 Matches IPTV schedules by region and platform and preserves existing EPG entries.
EOF
  tar --sort=name --format=gnu --owner=0 --group=0 --mtime=@0 -C "$d/control" -czf "$d/control.tar.gz" ./control
  (cd "$d" && ar rcD "package.$ext" debian-binary control.tar.gz data.tar.gz)
  cp "$d/package.$ext" "dist/${name}_${version}_all.$ext"
done
(cd dist && sha256sum "${name}_${version}_all."* > SHA256SUMS)
python3 - "$version" "$name" <<'PY'
import json,sys,hashlib
from pathlib import Path
from src.constants import PLUGIN_VERSION
version,name=sys.argv[1:]
assert PLUGIN_VERSION==version
d={'version': version,'channel':'stable','package':name}
for fmt in ('ipk','deb'):
    p=Path('dist')/(name+'_'+version+'_all.'+fmt)
    d[fmt]='https://raw.githubusercontent.com/OliOli2013/SimpleIPTV_EPG/main/'+str(p)
    d['sha256_'+fmt]=hashlib.sha256(p.read_bytes()).hexdigest()
Path('update.json').write_text(json.dumps(d,indent=2)+'\n')
PY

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
cat > "$d/control/control" <<EOF
Package: $name
Version: $version
Maintainer: Paweł Pawełek <aio-iptv@wp.pl>
Depends: enigma2, python3
Architecture: all
Section: extra
Priority: optional
Description: Simple IPTV EPG for Enigma2
 Matches IPTV schedules by region and platform and preserves existing EPG entries.
EOF
printf '2.0\n' > "$d/debian-binary"
for f in control data; do
  tar --sort=name --format=gnu --owner=0 --group=0 --mtime=@0 -C "$d/$f" -czf "$d/$f.tar.gz" .
done
(cd "$d" && ar rcD package.ipk debian-binary control.tar.gz data.tar.gz)
for ext in ipk deb; do cp "$d/package.ipk" "dist/${name}_${version}_all.$ext"; done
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

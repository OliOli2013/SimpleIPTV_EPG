import hashlib
import io
import json
from pathlib import Path
import subprocess
import tarfile
import unittest

from src.constants import PLUGIN_VERSION

ROOT = Path(__file__).resolve().parents[1]
BASE = 'usr/lib/enigma2/python/Plugins/Extensions/SimpleIPTV_EPG/'


class Packages(unittest.TestCase):
    def test_control_payload_and_digest(self):
        manifest = json.loads((ROOT / 'update.json').read_text())
        self.assertEqual(PLUGIN_VERSION, manifest['version'])
        payloads = []
        for fmt in ['ipk', 'deb']:
            path = ROOT / 'dist' / manifest[fmt].split('/')[-1]
            self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), manifest['sha256_'+fmt])
            def member(name):
                return subprocess.check_output(['ar', 'p', str(path), name])
            self.assertEqual(member('debian-binary'), b'2.0\n')
            with tarfile.open(fileobj=io.BytesIO(member('control.tar.gz')), mode='r:gz') as archive:
                fields = dict(line.split(': ', 1) for line in archive.extractfile('./control').read().decode().splitlines() if ': ' in line)
            self.assertEqual(fields['Package'], manifest['package'])
            self.assertEqual(fields['Version'], PLUGIN_VERSION)
            self.assertEqual(fields['Architecture'], 'all')
            deps = set(fields['Depends'].split(', '))
            if fmt == 'ipk':
                self.assertNotIn('python3', deps)
                self.assertTrue({'enigma2','python3-core','python3-json','python3-compression','python3-difflib','python3-netclient','python3-xml'} <= deps)
            else:
                self.assertEqual(deps, {'enigma2','python3'})
            payloads.append(member('data.tar.gz'))
        self.assertEqual(*payloads)
        with tarfile.open(fileobj=io.BytesIO(payloads[0]), mode='r:gz') as archive:
            names = set()
            for item in archive:
                if item.isdir():
                    continue
                self.assertTrue(item.isfile())
                self.assertTrue(item.name.startswith('./'+BASE))
                self.assertNotIn('..', item.name.split('/'))
                name = Path(item.name).name
                names.add(name)
                content = archive.extractfile(item).read()
                self.assertEqual(content, (ROOT/'src'/name).read_bytes())
                if name.endswith('.py'):
                    compile(content, name, 'exec')
            self.assertTrue({'plugin.py','worker.py','screens.py','aio_identity.py','aio_channels.py','version','channel_name_index.json.gz','stream_identity_index.json.gz'} <= names)

    def test_installer_matches_manifest_and_runs_native_manager(self):
        import os
        import tempfile
        manifest = json.loads((ROOT / 'update.json').read_text())
        script = (ROOT / 'installer.sh').read_text()
        # Run the real shell with local fixtures, without system changes or network.
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work)
            script = script.replace('/usr/lib/enigma2/python/Plugins/Extensions', work)
            plugin = folder / 'SimpleIPTV_EPG'
            plugin.mkdir()
            for name in ['plugin.py','worker.py','screens.py','epgimport_bridge.py','constants.py','aio_identity.py','aio_channels.py']:
                (plugin/name).write_bytes((ROOT/'src'/name).read_bytes())
            for name, body in {
                'curl': 'while test "$1" != -o; do shift; done\ncp "$FIXTURE" "$2"\n',
                'dpkg': 'echo "dpkg $1 $(basename "$2")" >> "$OUT"\n',
                'opkg': """if [ "$1" = status ]; then
    test "$2" = "$PACKAGE"
    test -f "$OUT"
    echo "Package: $PACKAGE"
    echo "Status: $STATUS"
    echo "Version: $MOCK_VERSION"
    exit 0
fi
echo "opkg $1 $(basename "$2")" >> "$OUT"
""",
            }.items():
                tool = folder / name
                tool.write_text('#!/bin/sh\nset -eu\n' + body)
                tool.chmod(0o755)
            for fmt, expected in [('ipk','opkg install'),('deb','dpkg -i')]:
                if fmt == 'deb':
                    (folder/'opkg').unlink()
                    script = script.replace('command -v opkg', 'command -v nonexistent_opkg')
                name = manifest[fmt].split('/')[-1]
                output = folder / (fmt+'.out')
                env = dict(os.environ,PATH=work+':'+os.environ['PATH'],OUT=str(output),FIXTURE=str(ROOT/'dist'/name),
                           PACKAGE=manifest['package'],MOCK_VERSION=manifest['version'],STATUS='install user installed')
                def launch(**overrides):
                    return subprocess.run(['sh','-c',script],env=dict(env, **overrides),capture_output=True,timeout=10)
                result = launch()
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(output.read_text().strip(), expected+' '+name)
                if fmt == 'ipk':
                    # A second launch is a no-op on both forms of installed state.
                    for state in ('install user installed', 'install ok installed'):
                        self.assertEqual(launch(STATUS=state, FIXTURE='missing').returncode, 0)
                    self.assertEqual(len(output.read_text().splitlines()), 1)
                    for override in ({'STATUS':'install ok unpacked'}, {'MOCK_VERSION':'0.0.1'}):
                        self.assertNotEqual(launch(**override).returncode, 0)
                    (plugin/'constants.py').write_text('PLUGIN_VERSION = "old"')
                    self.assertNotEqual(launch().returncode, 0)
                count = len(output.read_text().splitlines())
                failed = launch(FIXTURE=str(ROOT/'version'))
                self.assertNotEqual(failed.returncode,0)
                self.assertIn(b'SHA-256', failed.stderr)
                self.assertEqual(len(output.read_text().splitlines()), count)

    def test_upgrade_refreshes_timestamp_bytecode(self):
        import importlib.util
        import os
        import py_compile
        import tempfile
        manifest = json.loads((ROOT / 'update.json').read_text())
        info = json.loads((ROOT / 'release-info.json').read_text())
        self.assertEqual(info['tag'], (ROOT/'src'/'version').read_text().strip())
        self.assertEqual((ROOT/'src'/'README.md').read_bytes(), (ROOT/'README.md').read_bytes())
        sources = []
        for name in ('enigma2-plugin-extensions-simpleiptvepg_4.0.3-r1_all.ipk', manifest['ipk'].split('/')[-1]):
            data = subprocess.check_output(['ar','p',str(ROOT/'dist'/name),'data.tar.gz'])
            with tarfile.open(fileobj=io.BytesIO(data), mode='r:gz') as archive:
                item = archive.getmember('./' + BASE + 'constants.py')
                sources.append((item.mtime, archive.extractfile(item).read()))
        self.assertNotEqual(sources[0][0], sources[1][0])
        self.assertEqual(sources[1][0], info['source_date_epoch'])
        with tempfile.TemporaryDirectory() as work:
            path = Path(work)/'constants.py'
            for i,(stamp,content) in enumerate(sources):
                path.write_bytes(content)
                os.utime(path, (stamp, stamp))
                if i == 0:
                    py_compile.compile(str(path), doraise=True, invalidation_mode=py_compile.PycInvalidationMode.TIMESTAMP)
            spec = importlib.util.spec_from_file_location('upgrade_sample', str(path))
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            self.assertEqual(mod.PLUGIN_VERSION, manifest['version'])

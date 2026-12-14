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
            self.assertTrue({'plugin.py','worker.py','screens.py','version','channel_name_index.json.gz','stream_identity_index.json.gz'} <= names)

    def test_installer_matches_manifest_and_runs_native_manager(self):
        import os
        import tempfile
        manifest = json.loads((ROOT / 'update.json').read_text())
        script = (ROOT / 'installer.sh').read_text()
        # Run the real shell with local fixtures, without system changes or network.
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work)
            script = script.replace('/usr/lib/enigma2/python/Plugins/Extensions', work)
            for name in ['curl','dpkg','opkg']:
                tool = folder / name
                tool.write_text('#!/bin/sh\nset -eu\n' + (
                    'while test "$1" != -o; do shift; done\ncp "$FIXTURE" "$2"\n' if name == 'curl'
                    else 'echo "'+name+' $1 $(basename "$2")" >> "$OUT"\n'))
                tool.chmod(0o755)
            for fmt, expected in [('ipk','opkg install'),('deb','dpkg -i')]:
                if fmt == 'deb':
                    (folder/'opkg').unlink()
                    script = script.replace('command -v opkg', 'command -v nonexistent_opkg')
                name = manifest[fmt].split('/')[-1]
                output = folder / (fmt+'.out')
                env = dict(os.environ,PATH=work+':'+os.environ['PATH'],OUT=str(output),FIXTURE=str(ROOT/'dist'/name))
                subprocess.run(['sh','-c',script],env=env,check=True,capture_output=True)
                self.assertEqual(output.read_text().strip(), expected+' '+name)
                env['FIXTURE']=str(ROOT/'version')
                failed=subprocess.run(['sh','-c',script],env=env,capture_output=True)
                self.assertNotEqual(failed.returncode,0)
                self.assertIn(b'SHA-256', failed.stderr)
                self.assertEqual(len(output.read_text().splitlines()),1)

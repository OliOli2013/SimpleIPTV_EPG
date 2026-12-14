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

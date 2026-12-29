import gzip
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, Mock

from src import aio_channels, aio_identity, picons, epgcore, adaptive_epg, global_epg

REF = '4097:0:1:A:20:30:400:0:0:0:'
URL = 'https%3a//test.invalid/live/stream'
TITLE = 'Station [PL]'
SLOT = (10, 32, 48)
EDITION = 'Station.pl@South'
LOGO = (Path(__file__).parent.parent / 'src' / 'plugin.png').read_bytes()


class Database(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.index = aio_channels.Index()
        self.index.add(dict(id='Station.pl', name='Station', country='PL', aliases=[],
                            logos=['https://host.invalid/generic.png'],
                            feeds={'South': ['https://host.invalid/offline.png', 'https://host.invalid/south.png'],
                                   'North': ['https://host.invalid/north.png']}))
        self.index.add(dict(id='Station.de', name='Station', country='DE', aliases=[],
                            logos=['https://host.invalid/wrong.png'], feeds={}))
        self.item = dict(full_ref=REF+URL, name=TITLE, id_hints=[EDITION])
        self.profile = ('', '', 'PL', 'station', ('station.pl@south',), False)

    def test_bouquet_metadata_verification_and_no_stream_leak(self):
        path = self.root / 'userbouquet.aio_world_pl.tv'
        path.write_text('#NAME AIO\n#SERVICE ' + REF+URL + '\n#DESCRIPTION ' + TITLE + '\n')
        info = dict(version=1, bouquet=path.name, sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                    channels=[dict(id=EDITION, name=TITLE, ref=REF)])
        meta = Path(str(path)+'.aio.json')
        meta.write_text(json.dumps(info))
        self.assertEqual(epgcore._scan_from_files(str(self.root))[0][0]['id_hints'], [EDITION])
        info['channels'].append(dict(id='Station.pl@North', name=TITLE, ref=REF))
        meta.write_text(json.dumps(info))
        self.assertFalse(epgcore._scan_from_files(str(self.root))[0][0]['id_hints'])
        info['channels'].pop()
        meta.write_text(json.dumps(info))
        path.write_text(path.read_text()+'\n')
        self.assertFalse(epgcore._scan_from_files(str(self.root))[0][0]['id_hints'])

    def test_edition_wins_and_second_url_retries(self):
        with patch.object(picons, '_picon_dir', return_value=str(self.root)), \
             patch.object(aio_channels, 'load_index', return_value=self.index) as load, \
             patch.object(aio_channels, 'fetch_logo', side_effect=[OSError('unavailable'), LOGO]) as fetch:
            result = picons.install_picons([self.item], [])
            self.assertEqual(result['catalog'], 1)
            load.assert_called_once_with({'Station'}, ids={EDITION.lower()})
            self.assertEqual([x.args[0] for x in fetch.call_args_list],
                             ['https://host.invalid/offline.png','https://host.invalid/south.png'])
            self.assertEqual((self.root / picons._srp(REF+URL)).read_bytes(), LOGO)
            self.assertNotIn(URL, json.dumps(result))
            result = picons.install_picons([self.item], [])
            self.assertEqual(result['created'], 0)
            self.assertEqual(load.call_count, 1)

    def test_ambiguous_regional_countries_and_user_picons(self):
        with patch.object(picons, '_picon_dir', return_value=str(self.root)), \
             patch.object(aio_channels, 'load_index', return_value=self.index), \
             patch.object(aio_channels, 'fetch_logo') as fetch:
            for service in [dict(self.item, id_hints=['Station.de']), dict(self.item, id_hints=['Station.pl@Unknown']),
                            dict(self.item, name='Station', id_hints=[])]:
                result = picons.install_picons([service], [])
                self.assertEqual(result['missing_real_logo'], 1)
                self.assertNotIn(URL, json.dumps(result))
            fetch.assert_not_called()
            file = self.root / picons._srp(REF+URL)
            file.write_bytes(LOGO)
            before = file.stat().st_mtime_ns
            result = picons.install_picons([self.item], [], allow_catalog=False)
            self.assertEqual(file.stat().st_mtime_ns, before)
            self.assertEqual(result['covered'], 1)

    def test_local_override_and_guarded_mapping(self):
        generic = dict(self.item, id_hints=[])
        overrides = {TITLE: EDITION}
        entry = aio_identity.logo_profiles([generic], {REF+URL: {'Station.pl@North'}}, overrides)
        self.assertEqual(entry[REF+URL], (EDITION.lower(),'PL'))
        entry = aio_identity.logo_profiles([generic], {REF+URL: {EDITION}}, {})
        self.assertEqual(entry[REF+URL], (EDITION.lower(),'PL'))
        self.assertEqual(overrides, {TITLE: EDITION})

    def test_strict_xmltv_mapping(self):
        rows = {EDITION:['Station'],'Station.pl@North':['Station'], 'Station.de':['Station']}
        exact = aio_identity.strict_matches(rows, {SLOT:self.profile}, {})
        self.assertEqual(exact[SLOT][0], EDITION)
        self.assertFalse(aio_identity.strict_matches(rows, {SLOT:self.profile}, {SLOT:'Station.pl@North'}))
        self.assertFalse(aio_identity.strict_matches({'Station.pl':['Station']}, {SLOT:self.profile}, {}))
        profile = ('', '', 'PL', 'station', (), False)
        self.assertFalse(aio_identity.strict_matches(rows, {SLOT:profile}, {}))
        self.assertEqual(aio_identity.strict_matches(rows, {SLOT:profile}, {SLOT:EDITION})[SLOT][0], EDITION)
        self.assertFalse(aio_identity.strict_matches(rows, {SLOT:profile}, {SLOT:'Station.de'}))

    def test_polish_hd_and_tvp_regions(self):
        rows = {'AIO.PolsatNews2HD.pl':['Polsat News 2 HD'], 'TVP3Kielce.pl@SD':['TVP 3 Kielce'],
                'TVP3Warszawa.pl@SD':['TVP 3 Warszawa']}
        profiles = {1: ('','','PL','polsatnews2',['PolsatNews2.pl@HD'],False),
                    2: ('','','PL','polsatnews2',['PolsatNews2.pl@SD'],False),
                    3: ('','','','tvp3kielce',[],False), 4: ('','','','tvp3',[],False)}
        matched = aio_identity.strict_matches(rows, profiles, {})
        self.assertEqual({k:v[0] for k,v in matched.items()}, {1:'AIO.PolsatNews2HD.pl',3:'TVP3Kielce.pl@SD'})

    def test_guide_import_filtered_by_feed_and_time(self):
        path = self.root/'guide.xml.gz'
        with gzip.open(path,'wb') as out:
            out.write(('<tv><channel id="'+EDITION+'"><display-name>Station</display-name></channel>'
                       '<channel id="Station.pl@North"><display-name>Station</display-name></channel>'
                       '<programme channel="'+EDITION+'" start="20260101000000 +0000" '
                       'stop="20260101010000 +0000"><title>South news</title></programme>'
                       '<programme channel="Station.pl@North" start="20260101000000 +0000" '
                       'stop="20260101010000 +0000"><title>North news</title></programme></tv>').encode())
        outcome = adaptive_epg.pull('AIO_XMLTV','https://guide.invalid', {SLOT:self.profile}, {},
            Mock(return_value=(str(path),path.stat().st_size)),global_epg.programmes,
            str(self.root), 200000, 1, 1767225600, native_ids={})
        self.assertEqual(outcome[0], 'checked')
        self.assertEqual(outcome[1][SLOT][1], [(1767225600,3600,'South news','',0)])

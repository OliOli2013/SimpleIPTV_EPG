"""OpenPLi 10.0 EPG and local EPGImport compatibility checks, no live receiver."""
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from src import epgcore
from src.epgimport_bridge import discover_bmx_sources, import_bmx_mapping
from src.global_epg import programmes
from src.matchguard import filter_unsafe_refs
from src.native_epg import configured


REF = '4097:0:1:A:20:30:400:0:0:0:http%3a//test.invalid/live'


class PLiImport(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def test_default_channels_and_capitalization(self):
        (self.root/'bouquetmakerxtream.sources.xml').write_text(
            '<sources><source><url>https://guide.invalid/guide.xml</url></source></sources>')
        (self.root/'bouquetmakerxtream.channels.xml').write_text(
            '<channels><channel id="station.pl">1:0:1:000a:0020:0030:0400:0:0:0:</channel></channels>')
        service = dict(full_ref=REF, name='Station')
        slot = (10, 32, 48)
        result = configured({slot:service}, {slot:None}, root=str(self.root))
        self.assertEqual(result['PROVIDER_1'], ('https://guide.invalid/guide.xml', {slot:'station.pl'}))
        path = self.root/'guide.xml'
        path.write_text('<tv><programme channel="STATION.PL" start="20260101000000 +0000" '
                        'stop="20260101010000 +0000"><title>Show</title></programme></tv>')
        ids = {'station.pl'}
        data = programmes(str(path), ids, 1, now=1767225600, provider_ids=ids)
        self.assertEqual(data['station.pl'], [(1767225600,3600,'Show','',0)])
        self.assertFalse(programmes(str(path), ids, 1, now=1767225600))
        ids.add('Station.pl')
        self.assertFalse(programmes(str(path), ids, 1, now=1767225600, provider_ids=ids))

    def test_explicit_url_scope_and_local_channel_file(self):
        url = 'https://guide.invalid/xml'
        src = self.root/'other.sources.xml'
        src.write_text('<sources><source channels="local.xml"><url>'+url+'</url></source></sources>')
        local = self.root/'local.xml'
        local.write_text('<channels/>')
        self.assertEqual(discover_bmx_sources(str(self.root)), [])
        self.assertEqual(discover_bmx_sources(str(self.root), selected_url=url+'2'), [])
        rows = discover_bmx_sources(str(self.root), selected_url=url)
        self.assertEqual([x['channels'] for x in rows], [str(local)])
        local.unlink()
        local.symlink_to(Path(__file__).resolve())
        self.assertEqual(discover_bmx_sources(str(self.root), selected_url=url), [])

    def test_ambiguous_provider_slot_not_imported(self):
        path = self.root/'channels.xml'
        path.write_text('<channels><channel id="X">1:0:1:A:20:30:400:0:0:0:</channel></channels>')
        mapping, _ = import_bmx_mapping(str(path), [{'full_ref':REF}, {'full_ref':REF+'2'}])
        self.assertEqual(mapping, {})

    def test_namespace_and_player_numbers_do_not_mask_satellite(self):
        self.assertFalse(epgcore.is_iptv_ref('1:0:1:4097:5001:5002:8193:0:0:0:'))
        self.assertTrue(epgcore.is_iptv_ref('1:0:1:1:2:3:4:0:0:0:http%3a//example.invalid'))
        safe, stats = filter_unsafe_refs([
            dict(name='Alpha',full_ref=REF),
            dict(name='Beta',full_ref=REF.replace(':400:',':999:')),
            dict(name='Zero',full_ref=REF.replace(':A:20:30:',':0:0:0:'))])
        self.assertEqual(safe, [])
        self.assertEqual(stats['colliding_names'], 2)
        self.assertEqual(stats['zero_or_invalid'], 1)

    def test_sat_fallback_uses_minutes_and_both_descriptions(self):
        cache = Mock()
        cache.startTimeQuery.side_effect = AttributeError('no iterator')
        cache.lookupEvent.return_value = [(100,1800,'Show','Short','Long'), (4000,300,'Later','','')]
        api = SimpleNamespace(eEPGCache=SimpleNamespace(getInstance=lambda: cache), eServiceReference=str)
        with patch.dict(sys.modules, {'enigma':api}), patch.object(epgcore, 'log_message'):
            rows = epgcore._get_sat_epg_events_main('sat', 100, 3701)
        cache.lookupEvent.assert_called_once_with(['BDTSE',('sat',0,100,61)])
        self.assertEqual(rows, [(100,1800,'Show','Short Long',0)])

    def test_no_forced_local_ipk_on_update(self):
        with patch.object(epgcore, 'read_remote_version', return_value=''), patch.object(epgcore, 'run_command') as run:
            self.assertFalse(epgcore.safe_update_plugin()[0])
            run.assert_not_called()

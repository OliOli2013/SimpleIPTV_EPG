import unittest
from unittest.mock import patch
from src import identity_epg as epg
from src import adaptive_epg
from src.epgcore import is_newer_version
from src.constants import PLUGIN_VERSION


class MarketTests(unittest.TestCase):
    def setUp(self):
        self.row = dict(name='Example Channel [GB]',full_ref='4097:0:1:101:102:103:104:0:0:0:https%3a//example.invalid/live')
        self.key = epg.digest(epg.stream_parts(self.row))

    def test_same_market(self):
        for market in ('uk','UK','GB','ENG'):
            profile=epg.profile(self.row,{self.key:('example',market,'examplechannel')})
            self.assertEqual(profile[2], 'GB')
            self.assertFalse(profile[-1])
            self.assertIn('slot', epg.source_jobs({'slot':profile},{})['UK1'])

    def test_different_market_stays_blocked(self):
        profile=epg.profile(self.row,{self.key:('example','US','examplechannel')})
        self.assertTrue(profile[-1])
        self.assertFalse(epg.source_jobs({'slot':profile},{}))

    def test_sat_collision_stays_blocked(self):
        slot=adaptive_epg.triplet(self.row['full_ref'])
        with patch.object(adaptive_epg,'sat_triplets',return_value={slot}):
            result=adaptive_epg.collect({'iptv':[self.row]},dict(scope=[],records={}),all_iptv=True)
        self.assertEqual(result[3][slot],'sat_collision')

    def test_release_order(self):
        self.assertTrue(is_newer_version(PLUGIN_VERSION.split('-r')[0] + '-r2', PLUGIN_VERSION))
        self.assertTrue(is_newer_version(PLUGIN_VERSION, '4.0.3-r1'))
        self.assertTrue(is_newer_version(PLUGIN_VERSION, '4.0.2-r1'))
        self.assertTrue(is_newer_version(PLUGIN_VERSION, '4.0.1 beta 3'))
        self.assertTrue(is_newer_version('4.0.1 stable', '4.0.1-rc2'))
        self.assertFalse(is_newer_version('4.0.1-r1', PLUGIN_VERSION))
        self.assertFalse(is_newer_version('4.0.1-beta4', PLUGIN_VERSION))
        self.assertFalse(is_newer_version('unknown', PLUGIN_VERSION))

# -*- coding: utf-8 -*-
"""Local, versioned AIO bouquet identities; no playlist data leaves the tuner."""
from __future__ import absolute_import
from hashlib import sha256
import json
import os
import re
import unicodedata as U
from .compat import to_bytes, to_text, unquote

FEEDS = {
    'OVH': 'https://epg.ovh/pl.gz',
    'PL1': 'https://epgshare01.online/epgshare01/epg_ripper_PL1.xml.gz',
}
for code in ('RAKUTEN1','PLEX1','DELUXEMUSIC1','DE1','FR1','UK1','US2','CA2','IT1','ES1',
             'LT1','NL1','RO1','RO2','TR1','CZ1','SE1','NO1','CH1','BR1','MUSICBOX1'):
    FEEDS[code] = 'https://epgshare01.online/epgshare01/epg_ripper_%s.xml.gz' % code
for code in ('RU','CN','JP','BR','IN'):
    FEEDS['PW_'+code] = 'https://epg.pw/xmltv/epg_%s.xml.gz' % code



def key(name):
    value = U.normalize('NFKD', to_text(name).lower().replace(u'ł', 'l'))
    value = u''.join(c for c in value if not U.combining(c))
    value = re.sub(r'\b(?:fhd|uhd|hd|sd|hevc|4k|1080p|720p)\b','',value)
    return re.sub(r'[\W_]+', '', value, flags=re.UNICODE)


def token(ref, name):
    parts = to_text(ref).split(':',10)
    if len(parts) != 11 or parts[0] not in ('4097','5001','5002','8193','8739'):
        return ''
    tail = unquote(parts[10])
    if ':' in tail:
        url, label = tail.rsplit(':',1)
        if key(label) == key(name) and '//' in url:
            tail = url
    if '//' not in tail:
        return ''
    try:
        # Keep DVB identity as well as stream and name, in case the same URL
        # is re-labelled or reused by a different service.
        ident = '/'.join(str(int(parts[n],16)) for n in (3,4,5,6))
    except (ValueError,TypeError):
        return ''
    return sha256(to_bytes(ident + '\n' + tail + '\n' + key(name))).hexdigest()


def read_catalog():
    with open(os.path.join(os.path.dirname(__file__), 'aio_epg_catalog.json'), 'rb') as f:
        return json.loads(f.read().decode('utf-8'))


def lookup(services, catalog):
    return {entry['full_ref']: catalog.get(token(entry['full_ref'],entry['name']))
            for entry in services if token(entry['full_ref'],entry['name']) in catalog}


def useful_schedule(rows, labels):
    blocked = {key(x) for x in labels}
    blocked.update(('noprograminformation','noprogrammeinformation','brakprogramu',
                    'noepg','noprogram','noprogramme','offair','programniedostepny',
                    'breakinprogramming','break','noschedule','tobeannounced'))
    return [r for r in rows if key(r[2]) and key(r[2]) not in blocked]

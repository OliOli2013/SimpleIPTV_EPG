# -*- coding: utf-8 -*-
"""Resolve guide identities from live streams and XMLTV, without rewriting services."""
from __future__ import absolute_import
from collections import Counter, defaultdict
from hashlib import sha256
import gzip
import json
import os
import re
try:
    from urllib.parse import urlsplit
except ImportError:
    from urlparse import urlsplit

from .aio_catalog import FEEDS, key, token
from .compat import to_bytes, to_text, unquote

COUNTRY = dict((x,x) for x in 'PL US GB CA DE AT CH FR ES IT PT BR MX AR NL BE SE NO DK FI CZ SK UA RU LT LV EE JP CN HK IN TR RO RS HR BA AU NZ IE TH VN ZA IL GR BG HU IS KR MY TW PH SG ID AM AZ AL XK QA SA AE EG IR IQ TN LC CO EC VE UY CL PE KE NG MA'.split())
COUNTRY.update({'UK':'GB','ENG':'GB','USA':'US','POL':'PL','GER':'DE','DEU':'DE','FRA':'FR','ESP':'ES','CAN':'CA','TUR':'TR','INT': ''})
COUNTRY_FEEDS = dict((p, (p+'1',)) for p in 'DE ES IT FR TR CZ RO SE NO NL UA LT CH'.split())
COUNTRY_FEEDS.update({'PL':('OVH','PL1'),'US':('US2',),'GB':('UK1',),'CA':('CA2',),'RU':('PW_RU',),'CN':('PW_CN',),'JP':('PW_JP',),'BR':('PW_BR',),'IN':('PW_IN',)})
FEEDS = dict(FEEDS)
FEEDS['UA1'] = 'https://epgshare01.online/epgshare01/epg_ripper_UA1.xml.gz'
PLATFORMS = {'pluto':'PlutoTV', 'samsung':'SamsungTVPlus','plex':'Plex','rakuten':'RAKUTEN1'}
for platform in ('PlutoTV','SamsungTVPlus','Plex'):
    FEEDS[platform]='https://i.mjh.nz/%s/all.xml.gz' % platform

AIO_POLISH = {'userbouquet.aio_iptv_polska.tv', 'userbouquet.aio_iptv_informacyjne.tv',
              'userbouquet.aio_iptv_sport.tv', 'userbouquet.azman_tvp.tv'}
GROUP = re.compile(r'^userbouquet\.(?:aio_iptv_|aio_world_|aio_nowosci_iptv|azman_(?:muzyczne|rakuten_tv|tvp)|iptv_.*_aio_team\.tv)')
BRACKET = re.compile(r'\[\s*([^\[\]]+)\s*\]')
POL_PREFIX=re.compile(r'^\s*(?:PL|POLSKA)\s*[:|┃]\s*',re.I)
KNOWN_POLISH={key(n) for n in ('TVP 1','TVP 2','TVP Info','TVP Polonia','TVP Sport','TVP Kultura',
    'TVN','TVN 7','TVN 24','TVN 24 BIS','Polsat','Polsat 2','Polsat News','Polsat News 2',
    'Polsat Sport 1','Polsat Sport 2','Polsat Sport 3','Polsat Play','Polsat Cafe','TV Republika',
    'Kanał Zero','TV Puls','Puls 2','TV Trwam','Stopklatka','TV4','TVP ABC','Fokus TV')}
EXTERNAL_PREFIX=re.compile(r'^\s*([A-Z]{2,3})\s*[:|┃]\s*',re.I)
NO_MATCH = set(('tv','news','music','live','sports','sport','kids','cinema','movies','info','radio','iptv','television','film','action','comedy','jazz'))

def stream_parts(svc):
    ref = to_text(svc['full_ref']).split(':',10)
    if len(ref)!=11:
        return None
    # In a bouquet some streams wrap a second URL in a local proxy. Only use
    # the outer address, never send credentials or the stream to a guide host.
    tail = unquote(ref[10])
    first,sep,last=tail.rpartition(':')
    if sep and key(last)==key(svc['name']):
        tail=first
    try:
        p=urlsplit(tail)
        if p.scheme not in ('http','https','rtmp','rtsp') or not p.hostname:
            return None
        return p
    except (ValueError,TypeError):
        return None

def excluded(svc):
    name=svc.get('bouquet','')
    return ('kamer' in name or 'radio' in name or name.endswith('.radio'))

def market_and_label(name):
    regions=set()
    def brackets(m):
        label=m.group(1).strip().upper()
        if label in COUNTRY:
            if COUNTRY[label]:
                regions.add(COUNTRY[label])
            return ' '
        if label in ('PLUTO TV','SAMSUNG TV PLUS','PLEX','RAKUTEN TV'):
            return ' '
        return m.group(0)
    main=BRACKET.sub(brackets,name)
    if POL_PREFIX.match(main):
        regions.add('PL'); main=POL_PREFIX.sub('', main)
    return (next(iter(regions)) if len(regions)==1 else '',key(main),len(regions)>1)

def digest(p):
    # No wildcards or query stripping. Distinct feed or territory often uses
    # query arguments even when the path is shared.
    return sha256(to_bytes(p.geturl())).hexdigest()[:32]

def public_index():
    try:
        with gzip.open(os.path.join(os.path.dirname(__file__),'stream_identity_index.json.gz'),'rb') as f:
            return json.loads(f.read(5000000).decode('utf-8'))
    except (IOError,ValueError):
        return {}

def name_index():
    try:
        with gzip.open(os.path.join(os.path.dirname(__file__),'channel_name_index.json.gz'),'rb') as f:
            return json.loads(f.read(3500000).decode('utf-8'))
    except (IOError,ValueError):
        return {}

def canonical_market(value):
    code = to_text(value or '').strip().upper()
    return COUNTRY.get(code, code)


def profile(svc, index, external_names=None):
    name=to_text(svc['name'])
    c,label,conflict=market_and_label(name)
    p=stream_parts(svc)
    country=c
    platform=pid=''
    if p:
        host=p.hostname.lower()
        path=p.path
        if host=='jmp2.uk' or host=='pluto.tv' or host.endswith('.pluto.tv'):
            m=re.search(r'(?:^/plu-|/channel/)([0-9a-f]{24})(?:[./]|$)',path,re.I)
            if m:
                platform,pid='pluto',m[1].lower()
        if host=='jmp2.uk' and not platform:
            m=re.match(r'^/stvp-([A-Z]{2}[A-Z0-9]{6,24})(?:[./]|$)',path)
            if m:
                platform,pid='samsung',m[1]
        if not platform and (host=='rakuten.tv' or host.endswith('.rakuten.tv') or
                             svc.get('bouquet')=='userbouquet.azman_rakuten_tv.tv'):
            m=re.search(r'(?:^|[/_-])([a-z]{2})[-_]([a-z]{2})(?:[/_.-]|$)',path,re.I)
            if not m:
                m=re.search(r'(?<![a-z])([a-z]{2})([a-z]{2})(?=\.[a-z0-9]+$)',path,re.I)
            platform='rakuten'
            mk=re.search(r'(?:^|[-_])rakuten[-_]?([a-z]{2})(?:[-_./]|$)',host+' '+path,re.I)
            explicit=COUNTRY.get(mk.group(1).upper(),'') if mk else ''
            if not explicit and m and m.group(1).upper()==m.group(2).upper():
                explicit=COUNTRY.get(m.group(2).upper(),'')
            if not explicit and host.endswith('.fast.rakuten.tv'):
                explicit=COUNTRY.get(host.split('.')[0].split('-')[-1].upper(),'')
            if explicit:
                country=explicit
                conflict=conflict or bool(c and c!=country)
        if not platform and (host=='plex.tv' or host.endswith('.plex.tv')):
            m=re.search(r'(?<![\da-f])([\da-f]{24}-[\da-f]{24})(?![\da-f])',path,re.I)
            if m: platform,pid='plex',m[1].lower()
    if external_names is not None and not platform:
        prefix=EXTERNAL_PREFIX.match(name)
        if prefix and COUNTRY.get(prefix.group(1).upper()):
            prefix_market=COUNTRY[prefix.group(1).upper()]
            conflict=conflict or bool(country and country!=prefix_market)
            country=country or prefix_market
            label=market_and_label(name[prefix.end():])[1]
        tagged=set()
        for hint in svc.get('id_hints',[]):
            suffix=re.search(r'\.([a-zA-Z]{2})(?:@[^.]+)?$',hint)
            if suffix and COUNTRY.get(suffix.group(1).upper()):
                tagged.add(COUNTRY[suffix.group(1).upper()])
        if len(tagged)>1: conflict=True
        elif tagged:
            hint_market=next(iter(tagged))
            conflict=conflict or bool(country and country!=hint_market)
            country=country or hint_market
        if not country and label in KNOWN_POLISH:
            country='PL'
    official=index.get(digest(p)) if p else None
    ids=set(to_text(i).lower() for i in svc.get('id_hints',[]) if i)
    if official:
        canonical,market,official_label=official
        market=canonical_market(market)
        if platform=='rakuten':
            edition=canonical.partition('@')[2].lower()
            edition_market={'poland':'PL','germany':'DE','unitedkingdom':'GB','france':'FR',
                            'italy':'IT','spain':'ES','netherlands':'NL','sweden':'SE'}.get(edition,'')
            if edition_market:
                conflict=conflict or bool(country and country!=edition_market)
                country=country or edition_market
        elif not platform:
            if country and market and country!=market: conflict=True
            country=country or market
        # A regional feed must not use a national schedule merely because the
        # IPTV catalog describes both with the same base channel identifier.
        ids.add(canonical.lower())
        if not label: label=official_label
    if not country and not platform and external_names is not None and label and not conflict:
        if label in external_names:
            country=canonical_market(external_names[label])
    if not country and svc.get('bouquet') in AIO_POLISH:
        # In a Polish bouquet, country alone is still not an identity: we
        # require a unique full-name match in a Polish guide below.
        country='PL'
    if (svc.get('bouquet')=='userbouquet.azman_tvp.tv' and
            not re.match(r'^tvp(?:[0-9]|[a-z])',label)):
        country=c or (market if official else '')
    if label in NO_MATCH or len(label)<3:
        label=''
    # A regional sidecar and the public stream index must never disagree.
    from .aio_identity import station_id
    if station_id(ids) is None:
        conflict = True
    return (platform,pid,country,label,tuple(sorted(ids)),conflict)

def source_jobs(profiles, legacy):
    jobs=defaultdict(set)
    for identity,(platform,pid,market,label,ids,conflict) in profiles.items():
        if conflict: continue
        if platform and (pid or (platform=='rakuten' and market and label)):
            jobs[PLATFORMS[platform]].add(identity)
        if not platform and (label or ids):
            for source in COUNTRY_FEEDS.get(canonical_market(market), ()):
                jobs[source].add(identity)
    for identity, routes in legacy.items():
        # Legacy exceptions are fallback only and never override explicit
        # provider/edition evidence.
        if identity not in profiles or profiles[identity][-1] or profiles[identity][1]:
            continue
        for source,cid,_ in routes:
            if source in FEEDS: jobs[source].add(identity)
    return jobs

def match_source(source, channel_headers, profiles, legacy):
    by_id=defaultdict(set)
    by_name=defaultdict(set)
    for cid, names in channel_headers.items():
        by_id[cid.lower()].add(cid)
        if source=='RAKUTEN1':
            m=re.match(r'^([A-Z]{2})[.:]+(.+?)\.be$',cid)
            if not m: continue
            market=COUNTRY.get(m[1], '')
            for name in [m[2]]+names:
                by_name[(market,market_and_label(name)[1])].add(cid)
            continue
        for name in names:
            by_name[('',market_and_label(name)[1])].add(cid)
        # Some regional EPGShare packages omit display-name. Their channel
        # identity verbatim (before the source's country suffix) is a name.
        if not names and source not in ('PlutoTV','SamsungTVPlus','Plex','OVH'):
            m=re.match(r'^(.*)\.[a-z]{2}[0-9]*$',cid)
            if m: by_name[('',market_and_label(m[1])[1])].add(cid)
    result={}
    for identity,(platform,pid,market,label,ids,conflict) in profiles.items():
        if conflict: continue
        exact=set()
        weight=0
        if pid and PLATFORMS.get(platform)==source:
            exact=by_id.get(pid.lower(),set())
            weight=100
        elif platform=='rakuten' and source=='RAKUTEN1' and market and label:
            exact=by_name.get((market,label),set()); weight=80
        elif not platform and source in COUNTRY_FEEDS.get(market,()):
            for x in ids: exact.update(by_id.get(x,set()))
            weight=90
            if not exact and label and not any('@' in x for x in ids):
                exact=by_name.get(('',label),set()); weight=65
        if len(exact)==1:
            result[identity]=(next(iter(exact)),weight,[])
        elif not pid:
            matches=[(cid,labels) for sc,cid,labels in legacy.get(identity,()) if sc==source and cid in channel_headers]
            if len(matches)==1:
                result[identity]=(matches[0][0],70,matches[0][1])
    return result

def headers(path, deadline=None):
    """Read only the channel table; DTD XMLTV orders channels before programme."""
    import xml.etree.ElementTree as ET
    from .global_epg import local_tag, CLOCK, BoundedXML
    if not path.endswith('.gz'):
        opener=open
    else:
        opener=gzip.open
    result={}
    depth=0
    with opener(path,'rb') as f:
        for event,node in ET.iterparse(BoundedXML(f,deadline) if deadline is not None else f,events=('start','end')):
            if deadline and CLOCK()>=deadline: raise RuntimeError('header_timeout')
            if event=='start':
                depth+=1
                if depth==1:
                    if local_tag(node.tag)!='tv': raise ValueError('not_xmltv')
                    root=node
                if depth==2 and local_tag(node.tag)=='programme':
                    break
            else:
                if depth==2:
                    if local_tag(node.tag)=='channel' and node.get('id'):
                        result.setdefault(node.get('id'),[]).extend(
                            to_text(x.text) for x in node if local_tag(x.tag)=='display-name' and x.text)
                    root.remove(node)
                depth-=1
    return result

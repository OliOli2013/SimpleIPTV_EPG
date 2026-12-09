# -*- coding: utf-8 -*-
"""Use only configured provider guides that map to the selected IPTV services."""
from collections import defaultdict
import os
from xml.etree.ElementTree import ParseError

from .epgimport_bridge import discover_bmx_sources, import_bmx_mapping

def configured(targets, profiles, root='/etc/epgimport'):
    if not profiles: return {}
    # Scope the reference index to services already guarded by the caller
    # (no overlapping SAT service and no ambiguous IPTV triplet).
    index={targets[k]['full_ref']:k for k in profiles if k in targets}
    services=[targets[k] for k in profiles if k in targets]
    desired={}
    for source in discover_bmx_sources(root)[:24]:
        path=source['channels']
        try:
            if os.path.getsize(path)>8*1024*1024: continue
            mapped,_=import_bmx_mapping(path,services,allow_url_identity_fallback=False)
        except (ValueError,OSError,ParseError):
            continue
        candidates=desired.setdefault(source['url'],defaultdict(set))
        for xml_id,refs in mapped.items():
            for ref in refs:
                if ref in index and xml_id:
                    candidates[index[ref]].add(xml_id)
    winners=[]
    for url,candidates in desired.items():
        exact={k:next(iter(ids)) for k,ids in candidates.items() if len(ids)==1}
        if exact: winners.append((url,exact))
    winners.sort(key=lambda x:-len(x[1]))
    return {'PROVIDER_%s'%(i+1):item for i,item in enumerate(winners[:4])}

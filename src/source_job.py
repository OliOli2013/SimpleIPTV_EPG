# -*- coding: utf-8 -*-
"""Standalone XMLTV job. No Enigma2 imports or cache writes."""
import json
import os
import sys

from .adaptive_epg import pull
from .global_epg import download, programmes, CLOCK
from .identity_epg import FEEDS

def main(spec,out):
    with open(spec,'r',encoding='utf-8') as f: job=json.load(f)
    src=job['source']
    profiles={tuple(k):v for k,v in job['profiles']}
    legacy={tuple(k):v for k,v in job['legacy']}
    deadline=CLOCK()+max(1,float(job['period'])-1.0)
    native=job.get('native')
    url=native[0] if native else FEEDS[src]
    ids={tuple(k):v for k,v in native[1]} if native else None
    state,found,declared,size=pull(src,url,profiles,legacy,download,programmes,
                                   os.path.dirname(spec),int(job['allowance']),int(job['days']),
                                   int(job['now']),deadline=deadline,native_ids=ids)
    value=(state,[[k,quality,rows] for k,(quality,rows) in found.items()],list(declared),size)
    with open(out+'.part','w',encoding='utf-8') as f: json.dump(value,f,separators=(',',':'),ensure_ascii=False)
    os.replace(out+'.part',out)

if __name__=='__main__':
    main(*sys.argv[1:])

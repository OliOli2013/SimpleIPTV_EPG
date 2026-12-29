# -*- coding: utf-8 -*-
"""Adaptive IPTV programme resolver and conservative Enigma2 writer."""
from __future__ import absolute_import
from collections import Counter, defaultdict
import os
import time

from . import identity_epg as resolver
from .aio_catalog import token, useful_schedule, key
from .aio_import import triplet, sat_triplets, snapshot_main, add_main, unoccupied

PRIORITY=('OVH','PlutoTV','SamsungTVPlus','PL1','RAKUTEN1')
PLACEHOLDERS=('program not available','check back later','no information',
              'information unavailable','brak informacji','brak danych',
              'keine programminformationen','przerwa w nadawaniu','no listings available',
              'to be announced','coming up next','programming to be announced')
MIN_FUTURE=60
MAX_TRANSFER=115*1024*1024

def aio_member(svc,scope):
    return (resolver.GROUP.match(svc.get('bouquet','')) is not None or
            token(svc['full_ref'],svc['name']) in scope)

def collect(scan, catalog, root='/etc/enigma2', all_iptv=False):
    """Group by cache identity and reject collisions including unrelated services."""
    idx=resolver.public_index()
    scope=set(catalog['scope'])
    names=resolver.name_index() if all_iptv else None
    groups=defaultdict(list)
    no_identity=external_bad=0
    excluded=0
    for svc in scan.get('iptv',[]):
        full=svc['full_ref']
        idn=triplet(full)
        flag=resolver.excluded(svc)
        if flag: excluded+=1
        in_aio=aio_member(svc,scope)
        included=not flag and (all_iptv or in_aio)
        if idn: groups[idn].append((svc,included,flag,in_aio))
        elif included:
            no_identity+=1
            if not in_aio: external_bad+=1
    sat=sat_triplets(scan.get('sat_services',[]),root)
    targets={}; extracted={}; legacy={}; why={}
    for idn,group in groups.items():
        relevant=[s for s,b,_,_ in group if b]
        if not relevant: continue
        targets[idn]=dict(relevant[0],aio_scope=any(b and in_aio for _,b,_,in_aio in group))
        if idn in sat: why[idn]='sat_collision'; continue
        rows=[resolver.profile(s,idx,None if in_aio else names) for s,b,f,in_aio in group]
        # Two services with the same cache key may only share a write if all
        # of them agree on the edition (or on its authoritative provider ID).
        p=rows[0]
        if any(f for _,_,f,_ in group) or any(row[-1] for row in rows):
            why[idn]='edition_conflict'; continue
        if any(row!=p and not (p[1] and row[:2]==p[:2]) for row in rows[1:]):
            why[idn]='iptv_collision'; continue
        extracted[idn]=p
        old=[catalog['records'].get(token(s['full_ref'],s['name']),[]) for s in relevant]
        supported=[m for m in old if m]
        if supported and all(m==supported[0] for m in supported[1:]):
            legacy[idn]=supported[0]
    return targets,extracted,legacy,why,excluded,no_identity,external_bad

def select_rows(rows,labels,now):
    rows=useful_schedule(rows,list(labels)+list(PLACEHOLDERS))
    # A big label repeated through the whole schedule is often a “guide not
    # supplied” banner from the feed. Keep ordinary single upcoming shows.
    if len(rows)>=4 and len({key(r[2]) for r in rows})==1:
        return []
    return [r for r in rows if r[0]+r[1]>now+MIN_FUTURE and 60<=r[1]<=12*3600]

def pull(source,url,profiles,legacy,download,programmes,tmp,limit,days,now,deadline=None,native_ids=None):
    from .global_epg import CLOCK
    path=None; size=0
    try:
        wire=[0]
        extra={} if deadline is None else {'verify_expansion':False,'wire_counter':wire}
        path,info=download(url,tmp,seconds=30 if deadline is None else max(1,min(48,deadline-CLOCK()-6)),limit=limit,**extra)
        if not path: return info,{},set(),wire[0]
        size=info
        if source == 'AIO_XMLTV':
            from .aio_identity import strict_matches
            match = strict_matches(resolver.headers(path, deadline or CLOCK()+15), profiles, native_ids or {})
        elif native_ids is not None:
            match={ident:(cid,120,[]) for ident,cid in native_ids.items() if ident in profiles}
        elif source in ('PlutoTV','SamsungTVPlus','Plex'):
            # Provider IDs come from that provider's actual stream path. Many
            # FAST archives alternate channel and programme blocks, so a
            # header-only scan would silently read just the first channel.
            match={ident:(p[1],100,[]) for ident,p in profiles.items()
                   if p[1] and resolver.PLATFORMS.get(p[0])==source and not p[-1]}
        else:
            match=resolver.match_source(source,resolver.headers(path,deadline if deadline is not None else CLOCK()+12),profiles,legacy)
        if not match: return 'checked',{},set(),size
        ids = {m[0] for m in match.values()}
        options = {} if deadline is None else {'deadline':deadline}
        if native_ids is not None:
            options['provider_ids'] = ids
        current=programmes(path,ids,days,now=now,**options)
        found={}
        for ident,(cid,quality,labels) in match.items():
            rows=select_rows(current.get(cid,()),labels,now)
            if rows: found[ident]=(quality,rows)
        return 'checked',found,set(match),size
    except TimeoutError:
        return 'parse_deadline',{},set(),size
    except ValueError as exc:
        return ('xml_limit' if str(exc)=='xml_limit' else 'invalid_xml'),{},set(),size
    except Exception as e:
        return type(e).__name__,{},set(),size
    finally:
        if path:
            try: os.unlink(path)
            except OSError: pass

def merge_choices(choices, now):
    """Prefer higher-confidence feed. Fill uncovered time, never overlap."""
    selected=[]; contributed=Counter()
    for quality,source,rows in sorted(choices,key=lambda x:(-x[0],x[1] not in PRIORITY,x[1])):
        if selected:
            # Do not stitch different channel editions based just on similar
            # display names. Corroborate two actual slots before merging.
            a=sorted((r[0],key(r[2])) for r in selected)
            b=sorted((r[0],key(r[2])) for r in rows)
            seen=set()
            aligned={(ts//60,title) for ts,title in a}
            for ts,title in b:
                if title and any((ts//60+j,title) in aligned for j in (-1,0,1)):
                    seen.add((ts//60,title))
            if len(seen)<2:
                continue
        new=unoccupied(rows,[(r[0],r[0]+r[1],r[2]) for r in selected])
        selected.extend(new)
        contributed[source]+=len(new)
    return sorted(selected)[:240], contributed

def run(worker,cfg,callback,scan,catalog,root='/etc/enigma2'):
    from .constants import TMP_DIR
    from .global_epg import CLOCK, MAX_DOWNLOAD
    from .source_queue import fetch_all
    from .epgcore import save_epg_cache_main
    from .storage import save_report, update_state
    now=int(time.time())
    deadline=CLOCK()+280
    days=min(5,max(1,int(cfg.import_days.value or '3')))
    dedicated = cfg.source_select.value == 'AIO_XMLTV'
    all_iptv=cfg.source_select.value in ('AUTO_AIO', 'AIO_XMLTV')
    targets,profiles,legacy,why,excluded,no_identity,external_bad=collect(scan,catalog,root,all_iptv=all_iptv)
    jobs=resolver.source_jobs(profiles,legacy)
    native={}
    if dedicated:
        from .aio_identity import approved
        from .epgcore import load_overrides
        feeds = worker._selected_sources()
        if not feeds:
            error = 'Ustaw adres AIO XMLTV w ustawieniach źródła.'
            update_state(last_result='failed', last_error=error)
            return False, {'error': error}
        frozen = load_overrides()
        ids = {slot: approved(targets[slot], frozen) for slot in profiles}
        jobs = {'AIO_XMLTV': set(profiles)} if profiles else {}
        native = {'AIO_XMLTV': (feeds[0][1], ids)}
    elif all_iptv:
        from .native_epg import configured
        native=configured(targets,profiles)
        for src,(_url,ids) in native.items(): jobs[src]=set(ids)
    # Country feed priority after the largest shared sources. No full-world
    # EPGShare dump; a platform feed is fetched only if it represents channels.
    order=sorted(jobs,key=lambda p:(PRIORITY.index(p) if p in PRIORITY else (3 if p in native else len(PRIORITY)),
                                    -len(jobs[p]), p))
    first={}
    sorted_targets=sorted((idn,s['full_ref']) for idn,s in targets.items())
    for i in range(0,len(sorted_targets),24):
        try: first.update(worker.bridge.call(snapshot_main,sorted_targets[i:i+24],now,timeout=6))
        except Exception: pass
    options=defaultdict(list)
    checks=Counter(); matched=set(); status_by_source={}
    used=0
    for src,(state,found,declared,amount) in fetch_all(
            order,jobs,profiles,legacy,days,now,TMP_DIR,MAX_TRANSFER,MAX_DOWNLOAD,deadline,
            progress=lambda name:worker._log(callback,'EPG AUTO: '+name),native=native):
        status_by_source[src]=state
        matched.update(declared)
        checks[src]=len(found)
        used+=amount
        for idn,(rank,rows) in found.items():
            options[idn].append((rank,src,rows))
    outcomes={}; events_by_source=Counter(); batches=[]; count=0
    for idn,choices in sorted(options.items()):
        if idn not in first:
            why[idn]='query_failed'; continue
        rows,sources=merge_choices(choices,now)
        if not rows: continue
        events_by_source.update(sources)
        batches.append((idn,targets[idn]['full_ref'],rows))
        if len(batches)==6:
            try: outcomes.update(worker.bridge.call(add_main,batches,now,timeout=12))
            except Exception:
                for n,_,_ in batches: outcomes[n]=('query_failed',0)
            batches=[]
    if batches:
        try: outcomes.update(worker.bridge.call(add_main,batches,now,timeout=12))
        except Exception:
            for n,_,_ in batches: outcomes[n]=('query_failed',0)
    tally=Counter({'added':0,'completed':0,'already':0,'missing':0,'unknown':0})
    details=[]
    external=Counter({'without_reference':external_bad})
    for idn,svc in sorted(targets.items()):
        state,n=outcomes.get(idn,('',0));count+=n
        if state in ('added','completed'):
            tally[state]+=1
            reason=state
        elif first.get(idn):
            tally['already']+=1
            reason='already_present'
        elif idn not in first:
            tally['unknown']+=1
            reason='cache_unknown'
        else:
            tally['missing']+=1
            if why.get(idn): reason=why[idn]
            elif state in ('not_visible','query_failed'): reason=state
            elif any(idn in jobs[src] and status_by_source.get(src)!='checked' for src in jobs):
                reason='source_unavailable'
            elif idn in matched: reason='no_current_programmes'
            elif any(idn in ids for ids in jobs.values()): reason='no_confirmed_match'
            else: reason='no_identified_source'
        if not svc['aio_scope']:
            external['total']+=1
            if state in ('added','completed'): external[state]+=1
            elif first.get(idn): external['already']+=1
            elif idn not in first: external['unknown']+=1
            else: external['missing']+=1
        details.append({'name':svc['name'][:120],'status':reason,
                        'scope':'aio' if svc['aio_scope'] else 'external',
                        'change':state if state in ('added','completed') else None})
    ok=bool(targets)
    saved=None
    if count and cfg.save_epg_cache.value:
        try: saved=bool(worker.bridge.call(save_epg_cache_main,timeout=25))
        except Exception: saved=False
    status=('failed' if not ok else 'partial' if tally['missing'] or tally['unknown'] else 'success')
    report={'engine':'EPG AUTO 4.0','revision':catalog['revision'],'aio_team':not all_iptv,
            'adaptive':True,'external_bouquets':dict(external),
            'iptv_services':len(targets),'excluded_non_tv':excluded,'without_cache_identity':no_identity,
            'verified_channels':tally['added']+tally['completed'],'xml_service_refs':tally['added']+tally['completed'],
            'xml_events':count,'matched_available':len(options),'epg_delta':dict(tally),
            'source_coverage':[{'source':p,'state':status_by_source.get(p,'budget'),'with_programmes':checks[p],
                                'candidate_events':events_by_source[p]} for p in order],
            'missing_causes':dict(Counter(x['status'] for x in details if not x['change'] and x['status']!='already_present')),
            'channels':details,'epg_cache_saved':saved,'success':ok,'status':status,
            'bytes_downloaded':used,'duration_seconds':int(time.time())-now}
    if not ok: report['error']=('Wykryto %s wpisów IPTV bez użytecznej referencji EPG. Nie zmieniono bukietów.' % no_identity if no_identity
                             else 'Nie znaleziono kanałów TV IPTV w wybranym zakresie.')
    changes=dict(last_result=status,last_iptv=len(targets),last_xml_channels=report['verified_channels'],last_xml_events=count,
                 last_duration=report['duration_seconds'],last_error=report.get('error',''))
    if count: changes['last_success']=int(time.time())
    update_state(**changes)
    save_report(report)
    return ok,report

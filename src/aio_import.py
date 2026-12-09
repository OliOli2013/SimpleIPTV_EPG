# -*- coding: utf-8 -*-
"""One-click AIO Team importer. Never writes the bouquet or removes EPG."""
from __future__ import absolute_import
from bisect import bisect_right
from collections import defaultdict, Counter
import os
import re
import time
import threading

from .aio_catalog import FEEDS, key, read_catalog, token, useful_schedule
from .compat import to_text
from .epgcore import _import_events_main


def triplet(ref):
    p = ref.split(':', 10)
    if len(p) != 11:
        return None
    try:
        # eEPGCache::uniqueEPGKey does not include player type or namespace.
        n = tuple(int(p[i], 16) for i in (3, 4, 5))
        return n if all(0 <= x <= 65535 for x in n) and any(n) else None
    except (ValueError,TypeError):
        return None


def sat_triplets(entries, root='/etc/enigma2'):
    result = set(triplet(item['full_ref']) for item in entries)
    # A service can use a SAT cache triplet even if it is in lamedb only.
    for file in ('lamedb','lamedb5'):
        path = os.path.join(root,file)
        try:
            from io import open as textopen
            with textopen(path,'r',encoding='utf-8',errors='replace') as f:
                in_services = file == 'lamedb5'
                for line in f:
                    line=line.strip()
                    if line=='services':
                        in_services=True
                    elif file=='lamedb' and line=='end':
                        in_services=False
                    elif in_services:
                        m=re.match(r'^(?:s:)?([a-fA-F0-9]{1,4}):[a-fA-F0-9]{1,8}:([a-fA-F0-9]{1,4}):([a-fA-F0-9]{1,4}):[a-fA-F0-9]+:',line)
                        if m:
                            result.add(tuple(int(v,16) for v in m.groups()))
        except (IOError, OSError):
            pass
    return result - {None}


def query(cache, ref, begin, end):
    """Return all upcoming events in the interval, or raise on unknown state."""
    mins=max(1,(end-begin+59)//60)
    values=cache.lookupEvent(['BDT',(ref,0,begin,mins)])
    if not isinstance(values,(list,tuple)):
        raise ValueError('cache_lookup_unavailable')
    clean=[]
    for row in values:
        if len(row)!=3 or row[0] is None or row[1] is None:
            continue
        a,b,title=int(row[0]),int(row[1]),to_text(row[2]).strip()
        if b>0 and a<end and a+b>begin and title:
            clean.append((a,a+b,title))
    return sorted(clean)


def snapshot_main(requests, now):
    from enigma import eEPGCache
    cache=eEPGCache.getInstance()
    result={}
    if cache is None:
        return result
    for identity,ref in requests:
        try:
            # One day for coverage. A longer range is read before each write.
            result[identity]=any(b>now and a<now+86400 for a,b,_ in query(cache,ref,now-21600,now+86400))
        except Exception:
            pass
    return result


def unoccupied(events, existing):
    # Prefix maximum of end times handles nested overlapping cached events.
    starts, ends = [], []
    for a,b,_ in sorted(existing):
        starts.append(a)
        ends.append(max(b,ends[-1] if ends else b))
    selected=[]
    for event in sorted(events):
        a,b=event[0],event[0]+event[1]
        i=bisect_right(starts,b-1)-1
        if i>=0 and ends[i]>a:
            continue
        if selected and selected[-1][0]+selected[-1][1]>a:
            continue
        selected.append(event)
    return selected


def add_main(batch, now):
    from enigma import eEPGCache, eServiceReference
    cache=eEPGCache.getInstance()
    report={}
    if cache is None:
        return report
    for identity,ref,events in batch:
        try:
            before=query(cache,ref,min(now-21600,min(x[0] for x in events)),max(x[0]+x[1] for x in events)+1)
            live=[(a,b,t) for a,b,t in before if b>now]
            new=unoccupied(events,before)
            if not new:
                report[identity]=('already' if live else 'absent',0)
                continue
            _import_events_main({ref:new})
            # Read back actual newly empty slot, not just an API success code.
            placed=0
            for event in new:
                actual=cache.lookupEventTime(eServiceReference(ref),int(event[0])+1)
                if (actual is not None and abs(int(actual.getBeginTime())-event[0])<=1 and
                        to_text(actual.getEventName()).strip()==to_text(event[2]).strip()):
                    placed+=1
            if placed:
                report[identity]=('completed' if live else 'added',placed)
            else:
                report[identity]=('not_visible',0)
        except Exception:
            report[identity]=('query_failed',0)
    return report


def managed(scan, catalog):
    records,scope=catalog['records'],set(catalog['scope'])
    all_groups=defaultdict(list)
    for service in scan.get('iptv',[]):
        full=service['full_ref']; identity=triplet(full)
        if identity:
            t=token(full,service['name'])
            all_groups[identity].append((service,t))
    sat=sat_triplets(scan.get('sat_services',[]))
    chosen={}; reasons={}; members={}
    for identity,group in all_groups.items():
        relevant=[(x,t) for x,t in group if t in scope]
        if not relevant:
            continue
        members[identity]=relevant
        if identity in sat:
            reasons[identity]='sat_collision'
            continue
        candidates=[(x,records.get(t,[])) for x,t in relevant]
        allow=[(x,m) for x,m in candidates if m]
        if not allow:
            reasons[identity]='no_confirmed_match'
            continue
        x, picked=allow[0]
        winners=set((r[0],r[1]) for r in picked)
        if any(not (winners & set((r[0],r[1]) for r in found)) for _,found in allow[1:]):
            reasons[identity]='invalid_or_collision'
            continue
        known_names={key(s['name']) for s,_m in allow}
        # An unknown differently named sibling with the same triplet might
        # otherwise receive this station's EPG as a side effect.
        if any(key(s['name']) not in known_names and t not in records for s,t in group):
            reasons[identity]='invalid_or_collision'
            continue
        chosen[identity]=(x,picked)
    return members, chosen, reasons


def run(worker,cfg,callback,scan,catalog):
    from .constants import TMP_DIR
    from .global_epg import download, programmes, CLOCK, MAX_DOWNLOAD
    from .epgcore import save_epg_cache_main
    from .storage import save_report, update_state
    start=int(time.time())
    deadline=CLOCK()+270
    days=min(5,max(1,int(cfg.import_days.value or '3')))
    members,chosen,reasons=managed(scan,catalog)
    targets=[(k,v[0][0]['full_ref']) for k,v in sorted(members.items())]
    initial={}
    for j in range(0,len(targets),24):
        try: initial.update(worker.bridge.call(snapshot_main,targets[j:j+24],start,timeout=7))
        except Exception: pass
    sources=defaultdict(list)
    for identity,(svc,routes) in chosen.items():
        for source,cid,labels in routes:
            sources[source].append((identity,svc['full_ref'],cid,labels))
    priority=('OVH','RAKUTEN1','PL1')
    order=sorted(sources,key=lambda code:(priority.index(code) if code in priority else len(priority),-len(sources[code]),code))
    effect={}; attempts=[]; succeeded=set(); event_count={}; origin={}
    # Small concurrent batches prevent the first large country feeds from
    # consuming the whole job. Only this worker applies data, in priority order.
    used=0
    by_source={}
    transfer_budget=120 * 1024 * 1024
    next_index=0
    while next_index < len(order):
        jobs=[]
        for source in order[next_index:next_index+3]:
            url=FEEDS.get(source)
            todo=[x for x in sources[source] if x[0] not in succeeded]
            if not url or not todo:
                by_source[source]='not_needed' if not todo else 'no_url'
                continue
            if CLOCK()>=deadline or used>=transfer_budget:
                by_source[source]='budget'
                attempts.append({'source':source,'state':'budget','verified':0})
                continue
            jobs.append((source,url,todo))
        next_index+=3
        if not jobs:
            continue
        allowance=max(0,min(MAX_DOWNLOAD,(transfer_budget-used)//len(jobs)))
        results={}
        lock=threading.Lock()
        def fetch_one(source,url,todo):
            path=None
            size=0
            try:
                path,info=download(url,TMP_DIR,seconds=25,limit=allowance)
                if not path:
                    item=(info,{},0)
                else:
                    size=info
                    ids={x[2] for x in todo}
                    item=('checked',programmes(path,ids,days,now=start),size)
            except Exception as error:
                item=(type(error).__name__,{},size)
            finally:
                if path:
                    try: os.unlink(path)
                    except OSError: pass
            with lock:
                results[source]=item
        worker._log(callback,'AIO Team: sprawdzam %s' % ', '.join(x[0] for x in jobs))
        threads=[]
        for source,url,todo in jobs:
            t=threading.Thread(target=fetch_one,args=(source,url,todo))
            t.daemon=True
            t.start()
            threads.append(t)
        wait_end=min(deadline, CLOCK()+50)
        for t in threads:
            t.join(max(0,wait_end-CLOCK()))
        with lock:
            wave_results=dict(results)
        # Bind the per-wave result dict for already running threads before
        # beginning another wave. If a reader stuck, end further wave launches.
        overdue=any(t.is_alive() for t in threads)
        for source,url,todo in jobs:
            state,rows,size=wave_results.get(source,('download_timeout',{},0))
            by_source[source]=state
            used+=size
            batch=[]; count=0
            def handle(values):
                for effect_id,(state,events_count) in values.items():
                    effect[effect_id]=state
                    if events_count:
                        event_count[effect_id]=events_count
                        origin[effect_id]=source
                        succeeded.add(effect_id)
                return sum(1 for _k,(_st,n) in values.items() if n)
            def flush():
                try: return handle(worker.bridge.call(add_main,batch,start,timeout=12))
                except Exception: return 0
            for identity,ref,cid,labels in todo:
                if identity in succeeded:
                    continue
                valid=useful_schedule(rows.get(cid,[]),labels)
                if valid:
                    batch.append((identity,ref,valid))
                if len(batch)>=6:
                    count+=flush();batch[:]=[]
            if batch:
                count+=flush()
            attempts.append({'source':source,'state':state,'verified':count})
        if overdue:
            # Do not let a stuck worker accumulate unbounded concurrent IO.
            for code in order[next_index:]:
                by_source[code]='budget'
                attempts.append({'source':code,'state':'budget','verified':0})
            break
    totals=Counter()
    details=[]
    unique_names=[]
    for identity,entries in sorted(members.items()):
        changed=effect.get(identity)
        if changed in ('added','completed'):
            totals[changed]+=1
        elif identity not in initial:
            totals['unknown']+=1
        elif initial[identity]:
            totals['already']+=1
        else:
            totals['missing']+=1
        if changed in ('added','completed'):
            status=origin[identity]; unique_names.append(entries[0][0]['name'])
        elif initial.get(identity):
            status='already_present'
        elif identity in reasons:
            status=reasons[identity]
        elif changed in ('not_visible','query_failed'):
            status=changed
        elif identity in chosen and not any(
                by_source.get(src[0])=='checked' for src in chosen[identity][1]):
            status='source_unavailable'
        else:
            status='no_current_programmes'
        details.append({'name':entries[0][0]['name'][:120],'status':status,'change':changed if changed in ('added','completed') else None})
    totals.update({k:0 for k in ('added','completed','already','missing','unknown')})
    saved=None
    if succeeded and cfg.save_epg_cache.value:
        try: saved=bool(worker.bridge.call(save_epg_cache_main,timeout=25))
        except Exception: saved=False
    ok=bool(members)
    # Keep network error visible even when the previous guide was retained.
    status='partial' if ok and (totals['missing'] or totals['unknown']) else ('success' if ok else 'failed')
    report={'engine':'AIO Team 3.3.2','revision':catalog['revision'],'aio_team':True,'iptv_services':len(members),
            'verified_channels':len(succeeded),'xml_service_refs':len(succeeded),'xml_events':sum(event_count.values()),
            'matched_available':len(chosen),'epg_delta':dict(totals),'source_coverage':attempts,'channels':details,
            'missing_causes':dict(Counter(x['status'] for x in details if not x['change'] and x['status']!='already_present')),
            'matched_channel_names':unique_names[:30],'sat_collisions_protected':Counter(reasons.values())['sat_collision'],
            'epg_cache_saved':saved,'success':ok,'status':status,'duration_seconds':int(time.time())-start}
    if not ok: report['error']='Nie znaleziono referencji IPTV z obsługiwanych list AIO Team.'
    changes=dict(last_result=status,last_iptv=len(members),last_xml_channels=len(succeeded),last_xml_events=report['xml_events'],
                 last_duration=report['duration_seconds'],last_error=report.get('error',''))
    if succeeded: changes['last_success']=int(time.time())
    update_state(**changes)
    save_report(report)
    return ok,report

# -*- coding: utf-8 -*-
"""AIO EPG 3.3 beta: bounded regional reads, one IPTV-only import."""
from __future__ import absolute_import, print_function
from collections import Counter
import gzip
import json
import os
import re
import tempfile
import time
import xml.etree.ElementTree as ET

from .compat import Request, ensure_dir, to_text, urlopen
from .epgcore import EPGParser, compact_name, local_tag
from .epg_autopilot import country_assignments, country_feed_url, country_codes_from_name, COUNTRY_ALIASES, REGIONAL_EPG, ALTERNATE_COUNTRY_URLS

GLOBAL_COUNTRIES = 'AE AR AU BE BR CA CH CL CN CZ DE DK ES FI FR GB GR HK HR HU ID IE IN IT JP KR MX MY NL NO NZ PH PL PT RO RS SE SG SK TR TW UA UK US VN ZA'.split()
KNOWN = set(GLOBAL_COUNTRIES) | set(REGIONAL_EPG) | set(ALTERNATE_COUNTRY_URLS)
SHARE = 'https://epgshare01.online/epgshare01/epg_ripper_%s.xml.gz'
PW = 'https://epg.pw/xmltv/epg_%s.xml.gz'
PW_MARKETS = set('AU BR CA CN DE FR GB HK ID IN JP MY NZ PH RU SG TW US VN ZA'.split())
EXTRA_SHARE = dict((code, code + '1') for code in 'AE AR BR CH CL DK FI GR HK IE JP KR MX MY NO NZ PH SG TW ZA'.split())
EXACT_POLISH = set(compact_name(name) for name in (
    'TVP 1', 'TVP 2', 'TVP Info', 'TVP Polonia', 'TVP Sport', 'TVP Kultura',
    'TVN', 'TVN 7', 'TVN 24', 'TVN 24 BIS', 'TTV', 'Polsat', 'Polsat 2',
    'Polsat News', 'Polsat News 2', 'Polsat Sport 1', 'Polsat Sport 2',
    'Polsat Sport 3', 'Polsat Play', 'Polsat Cafe', 'TV Republika', 'Kanał Zero',
    'TV Puls', 'Puls 2', 'TV Trwam', 'Stopklatka', 'TV 4', 'AXN Polska'))
MAX_DOWNLOAD = 18 * 1024 * 1024
MAX_XML = 112 * 1024 * 1024
MAX_EVENTS = 35000
MAX_PER_CHANNEL = 240
MAX_FEEDS = 10
CACHE_MAX = 5 * 1024 * 1024
CACHE_FILE = '/etc/enigma2/simpleiptvepg_global_cache_v1.json'
CLOCK = getattr(time, 'monotonic', time.time)


def market(value):
    code = COUNTRY_ALIASES.get(value.upper(), value.upper())
    return code if code in KNOWN else ''


def markets(services):
    partners = country_assignments(services)
    result = {}
    for service in services:
        ref, name = service.get('full_ref', ''), service.get('name', '')
        hints = set()
        for hint in service.get('id_hints', ()):
            suffix = re.search(r'[._-]([a-zA-Z]{2,3})$', hint)
            if suffix and market(suffix.group(1)):
                hints.add(market(suffix.group(1)))
        # Explicit prefix/brackets and ID suffixes are stronger than aliases.
        tags = set(country_codes_from_name(name))
        for tag in re.findall(r'\[([^]]+)\]', name):
            tags.update(code for code in (market(x) for x in re.split(r'[/,|+\s]+', tag)) if code)
        pref = re.match(r'^\s*([A-Za-z]{2,3})\s*[:|]\s*', name)
        if pref and market(pref.group(1)):
            tags.add(market(pref.group(1)))
        chosen = tags or hints or set(partners.get(ref, ()))
        if not chosen and compact_name(name) in EXACT_POLISH:
            chosen = {'PL'}
        result[ref] = tuple(sorted(chosen))
    return result


def plan(services):
    tags = markets(services)
    totals = Counter(code for codes in tags.values() for code in codes)
    order = sorted(totals, key=lambda x: (-totals[x], x))[:7]
    main, alt = [], []
    for code in order:
        if code == 'PL':
            options = ['https://epg.ovh/pltv.gz', SHARE % 'PL1']
        else:
            pw_code = 'GB' if code == 'UK' else code
            options = [country_feed_url(code)]
            if code in EXTRA_SHARE:
                options.append(SHARE % EXTRA_SHARE[code])
            if pw_code in PW_MARKETS:
                options.append(PW % pw_code)
        options = [x for i,x in enumerate(options) if x and x not in options[:i]]
        if options:
            main.append(('AUTO_' + code, options[0], None, code))
            if len(options) > 1:
                alt.append(('ALT_' + code, options[1], None, code))
    # Lite is a small discovery fallback, not the worldwide archive.
    return (main + [('GLOBAL_LITE', 'https://epg.pw/xmltv/epg_lite.xml.gz', None, '')] + alt)[:MAX_FEEDS], tags


def download(url, directory, seconds=17, limit=MAX_DOWNLOAD, verify_expansion=True, wire_counter=None):
    """Fetch one source without sending bouquet data or exposing the URL in errors."""
    ensure_dir(directory)
    try:
        fs = os.statvfs(directory)
        limit = min(limit, max(0, fs.f_bavail * fs.f_frsize - 12 * 1024 * 1024))
    except (OSError, AttributeError):
        pass
    if limit < 128 * 1024:
        return None, 'low_disk_space'
    fd, path = tempfile.mkstemp(prefix='aioepg-', suffix='.xml', dir=directory)
    success = False
    response = None
    clock = CLOCK() + seconds
    try:
        if not url.startswith(('https://','http://')):
            return None, 'invalid_url'
        response = urlopen(Request(url, headers={'User-Agent':'SimpleIPTVEPG/3.3', 'Accept-Encoding':'identity'}), timeout=min(8, seconds))
        length = response.info().get('Content-Length')
        if length and length.isdigit() and int(length) > limit:
            return None, 'download_limit'
        size = 0
        with os.fdopen(fd, 'wb') as out:
            fd = None
            while True:
                read=getattr(response,'read1',response.read) if not verify_expansion else response.read
                block = read(64 * 1024)
                size += len(block)
                if wire_counter is not None: wire_counter[0]=min(size,limit)
                if size > limit:
                    return None, 'download_limit'
                if CLOCK() > clock:
                    return None, 'download_deadline'
                if not block:
                    break
                out.write(block)
        if size == 0:
            return None, 'empty_download'
        with open(path, 'rb') as f:
            zipped = f.read(2) == b'\x1f\x8b'
        if verify_expansion:
            opener = gzip.open if zipped else open
            remaining = MAX_XML
            with opener(path, 'rb') as reader:
                while True:
                    data = reader.read(64 * 1024)
                    remaining -= len(data)
                    if remaining < 0 or CLOCK() > clock + 15:
                        return None, 'xml_limit'
                    if not data:
                        break
        if zipped:
            os.rename(path, path + '.gz')
            path += '.gz'
        success = True
        return path, size
    except Exception as error:
        return None, ('http_%s' % error.code) if isinstance(getattr(error,'code',None),int) else type(error).__name__
    finally:
        if response is not None:
            response.close()
        if fd is not None:
            os.close(fd)
        if not success and os.path.exists(path):
            os.unlink(path)


class BoundedXML(object):
    def __init__(self, stream, deadline=None, max_bytes=MAX_XML):
        self.stream, self.deadline, self.left=stream, deadline, max_bytes

    def read(self, n):
        if self.deadline is not None and CLOCK()>=self.deadline:
            raise TimeoutError('parse_deadline')
        result=self.stream.read(min(n,self.left+1) if n>=0 else self.left+1)
        self.left-=len(result)
        if self.left<0: raise ValueError('xml_limit')
        return result


def programmes(path, ids, days, now=None, deadline=None, provider_ids=()):
    """Validate XML and collect only requested programmes; infer end from next show."""
    now = int(time.time()) if now is None else now
    cutoff = now + min(7, max(1, int(days))) * 86400
    parser = EPGParser(path)
    data, pending, unique = {}, {}, {}
    # OpenPLi EPGImport lowercases channel IDs. Keep exact matches first
    # and only fold unambiguous aliases from a local provider mapping.
    aliases = {}
    for value in ids:
        folded = value.lower()
        if folded in aliases or value not in provider_ids:
            aliases[folded] = None
        else:
            aliases[folded] = value
    total = [0]
    def push(cid, item, stop):
        start, _stop, title, description = item
        if start <= 0 or stop <= start or stop <= now or start > cutoff or not title:
            return
        dest = data.setdefault(cid, [])
        seen = unique.setdefault(cid, set())
        if start not in seen and len(dest) < MAX_PER_CHANNEL and total[0] < MAX_EVENTS:
            seen.add(start); total[0] += 1
            dest.append((start, stop - start, title[:240], description[:360], 0))
    opener = gzip.open if path.endswith('.gz') else open
    with opener(path, 'rb') as handle:
        context = ET.iterparse(BoundedXML(handle,deadline) if deadline is not None else handle, events=('start','end'))
        root = None
        depth = 0
        for action, node in context:
            if action == 'start':
                depth += 1
                if root is None:
                    root = node
                    if local_tag(root.tag) != 'tv':
                        raise ValueError('not_xmltv')
                continue
            if depth == 2:
                if local_tag(node.tag) == 'programme':
                    cid = to_text(node.get('channel')).strip()
                    if cid not in ids and provider_ids:
                        cid = aliases.get(cid.lower())
                    if cid in ids:
                        start = parser.parse_timestamp(node.get('start'))
                        stop = parser.parse_timestamp(node.get('stop'))
                        title = next((to_text(x.text).strip() for x in node if local_tag(x.tag) == 'title' and x.text), '')
                        desc = next((to_text(x.text).strip() for x in node if local_tag(x.tag) == 'desc' and x.text), '')
                        prev = pending.get(cid)
                        if prev and start > prev[0]:
                            if start - prev[0] <= 21600:
                                push(cid, prev, start)
                            pending.pop(cid, None)
                        item = (start, stop, title, desc)
                        if stop > start:
                            push(cid, item, stop)
                        elif start > 0 and not (node.get('stop') or '').strip():
                            pending[cid] = item
                root.remove(node)
            depth -= 1
    return dict((key, sorted(rows)) for key, rows in data.items() if rows)


def verified_now(payload):
    """Query the imported slot rather than counting a call without errors."""
    from enigma import eEPGCache, eServiceReference
    cache = eEPGCache.getInstance()
    result = {}
    if cache is None:
        return result
    for ref, row in payload:
        try:
            item = cache.lookupEventTime(eServiceReference(ref), int(row[0])+1)
            if item is not None:
                title = to_text(item.getEventName()).strip()
                begin = int(item.getBeginTime())
                if title == to_text(row[2]).strip() and abs(begin-int(row[0])) <= 60:
                    result[ref] = True
        except Exception:
            pass
    return result


def save_cache(path, mode, schedules, scope):
    # The cache contains no stream references, URLs, credentials or channel names
    # from bouquets. Channel keys are SHA-256 digests and values are public EPG.
    ensure_dir(os.path.dirname(path))
    fd, tmp = tempfile.mkstemp(prefix='.aio-epg-cache-', dir=os.path.dirname(path))
    try:
        with os.fdopen(fd, 'wb') as handle:
            handle.write(b'{"mode":'+json.dumps(mode).encode('ascii')+b',"scope":'+json.dumps(scope).encode('ascii')+b',"schedules":{')
            first = True
            for key, events in sorted(schedules.items()):
                part = json.dumps(key).encode('ascii') + b':' + json.dumps(events,ensure_ascii=True,separators=(',',':')).encode('ascii')
                if handle.tell() + len(part) + 10 > CACHE_MAX:
                    break
                if not first:
                    handle.write(b',')
                handle.write(part)
                first = False
            handle.write(b'}}')
        os.rename(tmp,path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def run(worker, cfg, callback):
    """One user job; independent XML, local schedule and optional SAT branches."""
    from .automapper import AutoMapper
    from .compat import to_bytes
    from .constants import TMP_DIR
    from .epgcore import (SafeEPGInjector, clone_sat_to_iptv, load_overrides,
                          save_epg_cache_main, scan_bouquet_services)
    from .epgimport_bridge import import_bmx_mapping
    from .matchguard import filter_unsafe_refs, guard_mapping, _identity
    from .storage import load_json, save_report, update_state
    import hashlib

    start = int(time.time())
    deadline = CLOCK() + 140
    log = lambda message: worker._log(callback, message)
    update_state(last_attempt=start, last_error='', last_result='running')
    log('AIO EPG Global: rozpoznawanie kanałów IPTV…')
    scan = scan_bouquet_services(main_call=worker.bridge.call)
    if cfg.source_select.value in ('AUTO_AIO','AIO_LISTS','AIO_XMLTV'):
        from .aio_catalog import read_catalog
        from .adaptive_epg import run as run_adaptive
        return run_adaptive(worker,cfg,callback,scan,read_catalog())
    services, sat = scan.get('iptv', []), scan.get('sat_services', [])
    from .aio_import import sat_triplets
    sat_keys = sat_triplets(sat)
    protected = set(x['full_ref'] for x in services if _identity(x['full_ref']) in sat_keys)
    active, guard = filter_unsafe_refs([x for x in services if x['full_ref'] not in protected])
    all_active = {x['full_ref']:x for x in active}
    mode = cfg.source_select.value
    if mode == 'AUTO_AIO':
        feeds, tags = plan(active)
        if not cfg.fill_missing.value:
            feeds = feeds[:1]
    else:
        feeds = [(key,url,native,'') for key,url,native in worker._selected_sources()][:MAX_FEEDS]
        if mode not in ('BMX_AUTO',) and not cfg.fill_missing.value:
            feeds = feeds[:1]
        tags = {}
    days = max(1,min(7,int(cfg.import_days.value or '3')))
    winning, verified, attempts, matched, seen = {}, {}, [], set(), set()
    frozen = load_overrides()
    max_total, used = 50 * 1024 * 1024, 0
    scope = ('global-v1' if mode=='AUTO_AIO' else
             hashlib.sha256(to_bytes('\n'.join(sorted(url for _k,url,_n,_c in feeds)))).hexdigest())
    xml_count, xml_events, sat_count, pending_verify, api_errors = 0, 0, 0, set(), 0

    def fingerprint(ref):
        return hashlib.sha256(to_bytes(ref)).hexdigest()

    def apply(rows, origin):
        count, events, errors = 0, 0, 0
        # Small batches on the GUI thread; keep tune/pilot responsive.
        batch = []
        size = 0
        def flush(items):
            injector = SafeEPGInjector(worker.bridge.call)
            for ref, schedule in items:
                for event in schedule:
                    injector.add_event(ref,event)
            result = injector.commit()
            probes = [(ref,schedule[0]) for ref,schedule in items]
            try:
                found = worker.bridge.call(verified_now,probes,timeout=12)
            except Exception:
                found = {}
            pending_verify.update(ref for ref,_ in items if ref not in found)
            for ref,schedule in items:
                if ref in found:
                    verified[ref] = origin
                    pending_verify.discard(ref)
                    if origin != 'SAT':
                        winning[fingerprint(ref)] = schedule
            return len(found),int(result.get('events',0)),int(result.get('errors',0))
        for ref,schedule in rows:
            if not schedule or ref in verified:
                continue
            if batch and size + len(schedule) > 420:
                a,b,c = flush(batch); count+=a;events+=b;errors+=c
                batch=[];size=0
            batch.append((ref,schedule));size+=len(schedule)
        if batch:
            a,b,c = flush(batch);count+=a;events+=b;errors+=c
        return count,events,errors

    def use_sat():
        if mode in ('CUSTOM','BMX_AUTO') or not cfg.clone_sat.value or not sat:
            return 0
        candidates = [x for x in active if x['full_ref'] not in verified]
        if not candidates:
            return 0
        class Collect(object):
            def __init__(self):
                self.rows = {}
                self.count = 0
            def add_event(self, ref, event):
                if self.count < MAX_EVENTS and event[0]+event[1] > start:
                    dest = self.rows.setdefault(ref,[])
                    if len(dest)<MAX_PER_CHANNEL:
                        dest.append(event)
                        self.count += 1
            def commit(self):
                pass
        collect = Collect()
        def sat_call(fn,*args,**kw):
            if CLOCK() > deadline:
                return []
            kw['timeout'] = min(3,kw.get('timeout',3))
            return worker.bridge.call(fn,*args,**kw)
        try:
            clone_sat_to_iptv(collect,candidates,sat,days_ahead=days,main_call=sat_call)
            return apply(sorted((k,sorted(v)) for k,v in collect.rows.items()),'SAT')[0]
        except Exception as error:
            log('SAT: %s' % type(error).__name__)
            return 0

    if cfg.prefer_sat.value:
        sat_count += use_sat()
    for source_id,url,native,code in feeds:
        if CLOCK() > deadline or used >= max_total or url in seen:
            continue
        todo = [x for x in active if x['full_ref'] not in verified and
                (not code or code in tags.get(x['full_ref'],()))]
        if not todo:
            continue
        seen.add(url)
        log('AIO EPG: sprawdzam %s (%s kanałów)' % (source_id,len(todo)))
        path, info = download(url,TMP_DIR,limit=min(MAX_DOWNLOAD,max_total-used))
        if not path:
            attempts.append({'source':source_id,'state':info,'verified':0})
            continue
        used += info
        try:
            official = import_bmx_mapping(native,todo)[0] if native else {}
            mapper = AutoMapper(sensitivity=cfg.mapping_sensitivity.value,overrides=frozen)
            # Guard name matching; do not let similarly named channels borrow a
            # different regional feed or a stale native mapping.
            fuzzy = guard_mapping(mapper.generate_mapping(todo,path)[0],todo,path,frozen)[0]
            gids = set(official)|set(fuzzy)
            for r in list(official.values())+list(fuzzy.values()):
                matched.update(r)
            events = programmes(path,gids,days,now=start,provider_ids=official)
            selected = {}
            ambiguous = set()
            for group in (official,fuzzy):
                candidates = {}
                for cid,refs in group.items():
                    if cid not in events:
                        continue
                    for ref in refs:
                        # IDs declaring another country cannot override the
                        # detected market (including in Global Lite).
                        suffix = re.search(r'[._-]([A-Za-z]{2,3})$',cid)
                        mk = market(suffix.group(1)) if suffix else ''
                        explicit = tags.get(ref,())
                        is_exact = any(to_text(h).lower()==cid.lower() for h in all_active[ref].get('id_hints',()))
                        if group is fuzzy and not is_exact and explicit and mk and mk not in explicit:
                            continue
                        candidates.setdefault(ref,[]).append(cid)
                for ref,ids in candidates.items():
                    if ref in selected or ref in ambiguous:
                        continue
                    if len(set(ids))!=1:
                        ambiguous.add(ref)
                    else:
                        selected[ref]=events[ids[0]]
            n,queued,failed=apply(sorted(selected.items()),source_id)
            xml_count+=n; xml_events+=queued;api_errors+=failed
            attempts.append({'source':source_id,'state':'checked' if selected else 'no_current_matching_programmes',
                             'matched':len(selected),'verified':n})
        except Exception as error:
            attempts.append({'source':source_id,'state':type(error).__name__,'verified':0})
        finally:
            try: os.unlink(path)
            except OSError: pass

    if not cfg.prefer_sat.value:
        sat_count += use_sat()
    cache_count = 0
    try:
        cached = load_json(CACHE_FILE,{}) if os.path.isfile(CACHE_FILE) and os.path.getsize(CACHE_FILE)<=CACHE_MAX else {}
        if cached.get('mode') == mode and cached.get('scope') == scope:
            values = cached.get('schedules',{})
            rows = []
            for ref in all_active:
                key = fingerprint(ref)
                if ref in verified or key not in values:
                    continue
                schedule = [tuple(row) for row in values[key] if row[0]+row[1] > start]
                if schedule:
                    rows.append((ref,schedule))
            cache_count,_,_=apply(rows,'LOCAL')
        if winning:
            save_cache(CACHE_FILE,mode,winning,scope)
    except Exception as error:
        log('Kopia lokalna: %s' % type(error).__name__)
    saved = None
    if verified and cfg.save_epg_cache.value:
        try: saved = bool(worker.bridge.call(save_epg_cache_main,timeout=25))
        except Exception: saved = False
    reason = ('Brak kanałów IPTV live' if not services else
              'Nie potwierdzono żadnej ramówki. Sprawdź Diagnostykę.')
    status = 'success' if verified and len(verified)==len(services) else ('partial' if verified else 'failed')
    def why(ref):
        if ref in verified: return verified[ref]
        if ref in protected: return 'sat_collision'
        if ref not in all_active: return 'invalid_or_collision'
        if ref in pending_verify: return 'not_visible'
        if ref in matched: return 'no_current_programmes'
        return 'no_confirmed_match'
    details = [{'name':x['name'][:120],'status':why(x['full_ref'])} for x in services[:2000]]
    report = {'engine':'AIO Global 3.3','iptv_services':len(services),
              'xml_service_refs':xml_count,'xml_events':xml_events,'sat_channels':sat_count,
              'cache_channels':cache_count,'verified_channels':len(verified),
              'verification':{'visible':len(verified)},'injector_errors':api_errors,
              'sat_collisions_protected':len(protected),'iptv_reference_guard':guard,
              'source_coverage':attempts,'matched_channel_names':[x['name'][:120] for x in services if x['full_ref'] in verified][:30],
              'channels':details,'status':status,'success':bool(verified),'epg_cache_saved':saved,
              'duration_seconds':int(time.time())-start}
    if not verified:
        report['error']=reason
    save_report(report)
    update = dict(last_result=status,last_error='' if verified else reason,
                  last_iptv=len(services),last_xml_channels=xml_count,last_xml_events=xml_events,
                  last_sat_channels=sat_count,last_duration=report['duration_seconds'])
    if verified: update['last_success']=int(time.time())
    update_state(**update)
    log('AIO EPG: potwierdzono %s/%s | XMLTV %s | SAT %s | kopia %s' %
        (len(verified),len(services),xml_count,sat_count,cache_count))
    return bool(verified),report

# -*- coding: utf-8 -*-
"""Local station identity. Never send provider URLs, bouquet names or IDs to an API."""
from collections import defaultdict
import hashlib
import json
import os
import re

from .compat import to_text
from .identity_epg import canonical_market, market_and_label, profile, public_index


ID = re.compile(r'^[A-Za-z0-9_+.-]+\.([A-Za-z]{2})(?:@([A-Za-z0-9_+.-]+))?$')
MAX_SIDE = 4 * 1024 * 1024

# The local AIO HD guide uses separate XMLTV IDs. Only bridge a confirmed
# Polish HD edition, never an SD service or a foreign edition of that brand.
HD_GUIDES = {
    '13ulica.pl': 'aio.13ulicahd.pl',
    'axnpoland.pl': 'aio.axnhd.pl',
    'cinemax2.pl': 'aio.cinemax2hd.pl',
    'nicktoons.pl': 'aio.nicktoonshd.pl',
    'polsatnews2.pl': 'aio.polsatnews2hd.pl',
    'scifi.pl': 'aio.scifihd.pl',
}
HD_LOGOS = {guide: station for station, guide in HD_GUIDES.items()}



def load_sidecar(path):
    """Untrusted sidecars are hints only. Reject stale or ambiguous records."""
    meta = path + '.aio.json'
    result = {}
    if not os.path.isfile(meta) or os.path.islink(meta) or os.path.islink(path):
        return result
    try:
        with open(meta, 'rb') as handle:
            raw = handle.read(MAX_SIDE + 1)
        if len(raw) > MAX_SIDE:
            return {}
        info = json.loads(raw.decode('utf-8'))
        if (not isinstance(info, dict) or info.get('version') != 1
                or info.get('bouquet') != os.path.basename(path)
                or not isinstance(info.get('channels'), list)):
            return {}
        digest = hashlib.sha256()
        with open(path, 'rb') as handle:
            for chunk in iter(lambda: handle.read(65536), b''):
                digest.update(chunk)
        if digest.hexdigest() != info.get('sha256'):
            return {}
        for record in info['channels']:
            if not isinstance(record, dict):
                continue
            cid = to_text(record.get('id')).strip()
            if len(cid) > 160 or not ID.fullmatch(cid):
                continue
            key = (to_text(record.get('ref')).upper(), to_text(record.get('name')).strip())
            previous = result.setdefault(key, cid)
            if cid.lower() != previous.lower():
                result[key] = ''
    except (OSError, ValueError, TypeError, RecursionError):
        return {}
    return result


def apply_sidecars(services, base):
    """Use a station only when both the service prefix and title still agree."""
    groups = defaultdict(list)
    for service in services:
        if service.get('bouquet'):
            groups[service['bouquet']].append(service)
    for filename, rows in groups.items():
        data = load_sidecar(os.path.join(base, filename))
        if not data:
            continue
        for service in rows:
            prefix = ':'.join(service['full_ref'].split(':', 10)[:10]).upper() + ':'
            cid = data.get((prefix, service['name'].strip()))
            if cid:
                if cid not in service['id_hints']:
                    service['id_hints'].append(cid)
                service['aio_id'] = cid
    return services


def approved(service, overrides):
    from .epgcore import compact_name
    name = service.get('name', '')
    return to_text(overrides.get(name) or overrides.get(compact_name(name))).strip()


def station_id(values, country=''):
    """Return one station@feed, or None for conflicting country, station or feed."""
    stations, feeds = set(), set()
    for value in values:
        cid = to_text(value).strip()
        match = ID.fullmatch(cid) if len(cid) <= 160 else None
        if not match:
            continue
        if country and canonical_market(match.group(1)) != canonical_market(country):
            return None
        stations.add(cid.partition('@')[0].lower())
        if match.group(2):
            feeds.add(match.group(2).lower())
    if len(stations) > 1 or len(feeds) > 1:
        return None
    if not stations:
        return ''
    return next(iter(stations)) + ('@' + next(iter(feeds)) if feeds else '')


def catalogue_title(title, country):
    """Remove a confirmed country marker only. Retain the city and +1."""
    if not country:
        return title
    def clean(m):
        return '' if canonical_market(m.group(1)) == country else m.group(0)
    value = re.sub(r'\[([A-Za-z]{2,3})\]', clean, title)
    return re.sub(r'^\s*([A-Za-z]{2,3})\s*[:|┃]\s*', clean, value).strip()


def logo_profiles(services, mappings, overrides):
    """Resolve locally; same title in two countries must not share a name picon."""
    idx = public_index()
    result = {}
    for service in services:
        ref = service['full_ref']
        _, _, country, _, ids, conflict = profile(service, idx, {})
        fixed = approved(service, overrides)
        # A manual ID from another XMLTV provider can be opaque; never use
        # such strings (which may be credentials) in a public catalogue.
        candidates = set(ids)
        if fixed and ID.fullmatch(fixed):
            candidates = {fixed}
        elif not service.get('aio_id'):
            candidates.update(mappings.get(ref, ()))
        cid = station_id(candidates, country)
        if fixed and ID.fullmatch(fixed):
            original = station_id(ids, country)
            if original is None or (original and station_id((cid, original), country) is None):
                conflict = True
        if cid in HD_LOGOS:
            cid = HD_LOGOS[cid]
        result[ref] = (None if conflict else cid, country)
    return result


def strict_matches(headers, profiles, manual):
    """Map only complete IDs, or a unique full title in a known country.

    Presence of a feed or a manual override prohibits fallback to a base
    station or a different feed. A bare ID never selects one of several feeds.
    """
    by_id, by_name = defaultdict(set), defaultdict(set)
    for key, names in headers.items():
        by_id[key.lower()].add(key)
        match = ID.fullmatch(key)
        if match and names:
            country = canonical_market(match.group(1))
            named_region, label, conflict = market_and_label(names[0])
            if not conflict and label and (not named_region or named_region == country):
                by_name[(country, label)].add(key)
    matched = {}
    for slot, (_, _, country, label, hints, conflict) in profiles.items():
        if conflict:
            continue
        cid = station_id(hints, country)
        if cid is None:
            continue
        fixed = manual.get(slot)
        if fixed:
            if station_id((cid, fixed), country) is None:
                continue
            if '@' in cid and fixed.lower() != cid:
                continue
            exact = by_id.get(fixed.lower(), ())
        elif cid:
            exact = by_id.get(cid, ())
            station, _, edition = cid.partition('@')
            if not exact and edition == 'hd' and station in HD_GUIDES:
                exact = by_id.get(HD_GUIDES[station], ())
        elif country and label:
            exact = by_name.get((country, label), ())
        elif label.startswith('tvp3') and len(label) > 4:
            exact = by_name.get(('PL', label), ())
        else:
            continue
        if len(exact) == 1:
            matched[slot] = (next(iter(exact)), 115 if fixed else 105 if cid else 70, [])
    return matched

# -*- coding: utf-8 -*-
"""IPTV-only picon completer. Never edits SAT references or existing logos.

PNG works without extra packages; Pillow is optional for JPEG and WebP.
"""
from collections import OrderedDict
import io
import os
import re
import struct
import tempfile
import xml.etree.ElementTree as ET

from . import aio_channels
from .aio_identity import catalogue_title, logo_profiles
from .compat import ensure_dir, to_text
from .epgcore import compact_name, local_tag, POLISH_MAP
from .picon_cleanup import cleanup_generated, is_generated_picon

PNG_HEADER = b'\x89PNG\r\n\x1a\n'
MAX_ICON = 2 * 1024 * 1024
MAX_LOGOS = 450
MAX_DOWNLOADS = 120                  # Protect flash; not a service cap for EPG.


def _picon_dir():
    # Reuse an existing directory; do not create a new unmounted /media path.
    paths = ('/media/usb/picon', '/media/hdd/picon', '/usr/share/enigma2/picon', '/picon')
    for path in paths:
        if os.path.isdir(path) and os.access(path, os.W_OK):
            return path
    target = '/usr/share/enigma2/picon'
    try:
        ensure_dir(target)
        return target if os.access(target, os.W_OK) else None
    except Exception:
        return None


def _snp(name):
    value = to_text(name).lower()
    # Country/provider flags are not part of the station's logo identity.
    # Unique-name checks below still prevent cross-brand SNP collisions.
    value = re.sub(r'\[[^\]]{1,50}\]', '', value)
    for key, replacement in POLISH_MAP.items():
        value = value.replace(key.lower(), replacement.lower())
    value = value.replace('canal+', 'canalplus').replace('c+', 'canalplus')
    return re.sub('[^a-z0-9]', '', value)


def _srp(ref):
    fields = to_text(ref).split(':', 10)
    if len(fields) != 11 or not fields[0].isdigit():
        return None
    if not all(re.match('^[0-9A-Fa-f]+$', x or '') for x in fields[1:10]):
        return None
    # All-zero IPTV tuple is shared by many channels: picon would be wrong.
    if not any(x.strip('0') for x in fields[3:7]):
        return None
    return '_'.join(fields[:10]).upper() + '.png'


def _normalized_image_bytes(blob):
    # Reject error pages, truncated PNGs and oversized remote images before
    # decoding them. Never pass downloaded content to a shell or a renderer.
    if not blob or len(blob) > MAX_ICON:
        return None
    if blob.startswith(PNG_HEADER):
        if (len(blob) < 57 or blob[12:16] != b'IHDR' or blob[-8:-4] != b'IEND'
                or b'IDAT' not in blob):
            return None
        width, height = struct.unpack('!II', blob[16:24])
        if 0 < width <= 4096 and 0 < height <= 4096 and width * height <= 4000000:
            return blob
        return None
    try:
        from PIL import Image
        with Image.open(io.BytesIO(blob)) as image:
            if image.format not in ('JPEG', 'WEBP', 'GIF') or image.width * image.height > 4000000:
                return None
            image.thumbnail((400, 240))
            out = io.BytesIO()
            image.convert('RGBA').save(out, 'PNG')
            return out.getvalue()
    except Exception:
        return None


def _write_new_png(destination, blob):
    """Exclusive creation: never alter an existing SAT / user picon."""
    if not blob or not blob.startswith(PNG_HEADER) or os.path.lexists(destination):
        return False
    try:
        descriptor = os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
        try:
            with os.fdopen(descriptor, 'wb') as target:
                target.write(blob)
        except Exception:
            try:
                os.unlink(destination)
            except Exception:
                pass
            raise
        return True
    except (IOError, OSError):
        return False


def _icon_map(xml_path, selected_ids):
    result = {}
    if not xml_path or not os.path.isfile(xml_path) or not selected_ids:
        return result
    import gzip
    opener = gzip.open if xml_path.lower().endswith('.gz') else open
    try:
        with opener(xml_path, 'rb') as handle:
            root = None
            channel_seen = False
            for kind, elem in ET.iterparse(handle, events=('start', 'end')):
                if root is None and kind == 'start':
                    root = elem
                if kind != 'end':
                    continue
                tag = local_tag(elem.tag)
                if tag == 'channel':
                    channel_seen = True
                    ident = elem.get('id')
                    if ident in selected_ids:
                        for child in elem:
                            if local_tag(child.tag) == 'icon':
                                url = to_text(child.get('src') or '')
                                if url:
                                    result[ident] = url
                                    break
                    elem.clear()
                elif tag == 'programme':
                    # Normal XMLTV lists channels before millions of programmes.
                    if channel_seen:
                        break
                    elem.clear()
                    if root is not None:
                        root.clear()
    except (ET.ParseError, IOError, OSError):
        return result
    return result


def _download_candidates(candidates, cache, attempted):
    for url, origin in candidates:
        if not url or not url.startswith('https://'):
            continue
        if url not in cache:
            if url in attempted or len(attempted) >= MAX_DOWNLOADS:
                continue
            attempted.add(url)
            try:
                blob = _normalized_image_bytes(aio_channels.fetch_logo(url, MAX_ICON))
            except (OSError, ValueError):
                blob = None
            if not blob:
                continue
            cache[url] = blob
            while len(cache) > 8:
                cache.popitem(last=False)
        return cache[url], origin
    return None, ''


def _missing(stats, name, reason):
    stats['missing_real_logo'] += 1
    if len(stats['missing']) < 1500:
        label = 'IPTV' if '://' in name or '%3a//' in name.lower() else name[:120]
        stats['missing'].append({'name': label, 'status': reason})


def cleanup_placeholder_picons(dry_run=True):
    """Opt-in purge of exact RC8 text placeholders, never genuine/user picons."""
    return cleanup_generated(_picon_dir(), dry_run=dry_run)


def _write_real_png(destination, blob):
    """Write new logo or safely replace an old plugin-generated placeholder."""
    if not blob or not blob.startswith(PNG_HEADER) or len(blob) > MAX_ICON:
        return ''
    if not os.path.lexists(destination):
        return 'created' if _write_new_png(destination, blob) else ''
    if not is_generated_picon(destination):
        return ''
    descriptor, temp = tempfile.mkstemp(prefix='.simpleepg-real-', suffix='.png',
                                       dir=os.path.dirname(destination))
    try:
        with os.fdopen(descriptor, 'wb') as out:
            out.write(blob)
        os.chmod(temp, 0o644)
        if not is_generated_picon(destination):
            return ''
        os.rename(temp, destination)
        return 'replaced'
    except (IOError, OSError):
        return ''
    finally:
        if os.path.exists(temp):
            try:
                os.unlink(temp)
            except OSError:
                pass


def install_picons(services, mappings, sat_services=None, allow_catalog=True, log_cb=None, max_new=MAX_LOGOS, overrides=None):
    """Real IPTV logos only. Never create text picons or overwrite user/SAT logos.

    RC8-generated text placeholders are considered *missing* and can be
    replaced atomically, without needing cleanup or blocking other plugins.
    """
    directory = _picon_dir()
    stats = {'directory': directory or '', 'created': 0, 'replaced': 0,
             'covered': 0, 'skipped': 0, 'missing_real_logo': 0,
             'existing_placeholders': 0, 'catalog': 0, 'xmltv': 0,
             'local_sat': 0, 'fallback': 0, 'low_space': False, 'missing': [],
             'catalog_unavailable': False}
    if not directory:
        for service in services:
            _missing(stats, service.get('name', ''), 'directory')
        return stats
    services = [entry for entry in services if entry.get('full_ref')]
    ref_to_ids, icon_by_ref = {}, {}
    for xml_path, mapping in mappings:
        images = _icon_map(xml_path, set(mapping or {}))
        for cid, refs in (mapping or {}).items():
            for ref in refs:
                ref_to_ids.setdefault(ref, set()).add(cid)
                if cid in images and ref not in icon_by_ref:
                    icon_by_ref[ref] = images[cid]
    profiles = logo_profiles(services, ref_to_ids, overrides or {})
    by_srp, by_snp = {}, {}
    for entry in services:
        identity = (compact_name(entry.get('name', '')), profiles[entry['full_ref']])
        key = _srp(entry['full_ref'])
        if key:
            by_srp.setdefault(key, set()).add(identity)
        snp = _snp(entry.get('name', ''))
        if snp:
            by_snp.setdefault(snp, set()).add(identity)
    local_sat, sat_names, sat_refs = {}, set(), set()
    for entry in sat_services or []:
        key = compact_name(entry.get('name'))
        picon = _srp(entry.get('full_ref', ''))
        sat_names.add(_snp(entry.get('name', '')))
        sat_refs.add(picon)
        if key and picon:
            candidate = os.path.join(directory, picon)
            if (os.path.isfile(candidate) and not os.path.islink(candidate)
                    and 0 < os.path.getsize(candidate) <= MAX_ICON
                    and not is_generated_picon(candidate)):
                local_sat.setdefault(key, candidate)
    # Load once per run, lazily after local aliases and SAT logos are tried.
    index = None
    wanted_names = {catalogue_title(x.get('name', ''), profiles[x['full_ref']][1]) for x in services}
    wanted_ids = {cid for cid, _ in profiles.values() if cid}
    fetched, attempted = OrderedDict(), set()
    for entry in services:
        ref, name = entry['full_ref'], entry.get('name') or ''
        cid, country = profiles[ref]
        key, snp, rp = compact_name(name), _snp(name), _srp(ref)
        targets = []
        if rp and rp not in sat_refs and len(by_srp.get(rp, ())) == 1:
            targets.append(rp)
        if snp and snp not in sat_names and len(snp) >= 3 and len(by_snp.get(snp, ())) == 1:
            targets.append(snp + '.png')
        if not targets:
            stats['skipped'] += 1
            _missing(stats, name, 'collision')
            continue
        targets = list(dict.fromkeys(targets))
        paths = [os.path.join(directory, target) for target in targets]
        missing = [path for path in paths if not os.path.lexists(path)]
        generated = [path for path in paths if is_generated_picon(path)]
        if generated:
            stats['existing_placeholders'] += 1
        if not missing and not generated:
            stats['covered'] += 1
            continue
        blob, origin = None, ''
        # Reuse a genuine picon for another alias of the same channel.
        for path in paths:
            if os.path.isfile(path) and not os.path.islink(path) and not is_generated_picon(path):
                try:
                    with open(path, 'rb') as reader:
                        candidate = reader.read(MAX_ICON + 1)
                    if candidate.startswith(PNG_HEADER) and len(candidate) <= MAX_ICON:
                        blob, origin = candidate, 'local_sat'
                        break
                except (IOError, OSError):
                    pass
        if not blob and cid is None:
            _missing(stats, name, 'conflict')
            continue
        if not blob and not cid and key in local_sat:
            try:
                with open(local_sat[key], 'rb') as reader:
                    blob = reader.read(MAX_ICON + 1)
                if not blob.startswith(PNG_HEADER) or len(blob) > MAX_ICON:
                    blob = None
                origin = 'local_sat'
            except (IOError, OSError):
                blob = None
        reason = 'no_logo'
        if not blob and allow_catalog:
            if index is None and not stats['catalog_unavailable']:
                try:
                    index = aio_channels.load_index(wanted_names, ids=wanted_ids)
                except (OSError, ValueError):
                    stats['catalog_unavailable'] = True
            options = []
            if icon_by_ref.get(ref):
                options.append((icon_by_ref[ref], 'xmltv'))
            if index is not None:
                item = index.find(catalogue_title(name, country), channel_id=cid, country=country)
                if item and not item.get('closed') and not item.get('replaced_by'):
                    options.extend((url, 'catalog') for url in item.get('logos', ())[:4])
                elif not options:
                    reason = 'no_match'
            elif not options:
                reason = 'catalog'
            blob, origin = _download_candidates(options, fetched, attempted)
            if options and not blob:
                reason = 'limit' if len(attempted) >= MAX_DOWNLOADS else 'download'
        elif not blob:
            reason = 'offline'
        if not blob:
            _missing(stats, name, reason)
            continue
        written = False
        for path in missing + generated:
            if stats['created'] + stats['replaced'] >= max_new:
                break
            try:
                disk = os.statvfs(directory)
                if disk.f_bavail * disk.f_frsize < (32 * 1024 * 1024 + len(blob)):
                    stats['low_space'] = True
                    break
            except (IOError, OSError):
                stats['low_space'] = True
                break
            result = _write_real_png(path, blob)
            if result:
                stats[result] += 1
                written = True
        if written:
            stats['covered'] += 1
            stats[origin] += 1
        else:
            _missing(stats, name, 'limit' if stats['created'] + stats['replaced'] >= max_new else 'directory')
    if stats['low_space'] and log_cb:
        log_cb('Picony: zatrzymano zapis z powodu małej ilości wolnego miejsca.')
    if log_cb:
        log_cb('Picony IPTV: +%s prawdziwych plików, %s zastąpionych atrap, '
               '%s usług bez prawdziwego logo, %s starych atrap wykryto; katalog: %s' % (
               stats['created'], stats['replaced'], stats['missing_real_logo'],
               stats['existing_placeholders'], directory))
    return stats

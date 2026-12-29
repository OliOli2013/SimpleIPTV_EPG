# -*- coding: utf-8 -*-
"""AIO Channel Database v1. Python 2.7/3, standard library only. Use off the UI thread."""
from __future__ import absolute_import, unicode_literals
import gzip
import io
import json
import os
import re
import socket
import ssl
import stat
import tempfile
import time
import unicodedata
try:
    from urllib.request import build_opener, HTTPSHandler, HTTPRedirectHandler, Request
    from urllib.parse import urlsplit
    string_type = str
except ImportError:
    from urllib2 import build_opener, HTTPSHandler, HTTPRedirectHandler, Request
    from urlparse import urlsplit
    string_type = unicode

BASE = 'https://raw.githubusercontent.com/OliOli2013/PanelAIO-Lists/main/database/v1/'
MAX_ARCHIVE = 6 * 1024 * 1024
MAX_DATA = 32 * 1024 * 1024


def _str(value):
    if isinstance(value, bytes):
        return value.decode('utf-8', 'replace')
    return string_type(value or '')


def _key(name):
    name = _str(name).strip().lower().replace('ł', 'l')
    name = re.sub(r'\s+\((?:\d{3,4}[ip]|hd|fhd|sd|uhd|4k)\)$', '', name)
    name = re.sub(r'\s+(?:hd|fhd|sd|uhd|4k)$', '', name)
    # Preserve +, channel numbers, country and local editions.
    return ''.join(x for x in unicodedata.normalize('NFKD', name) if x.isalnum() or x == '+')


def _public(url):
    try:
        parts = urlsplit(url)
        if (parts.scheme != 'https' or not parts.hostname or parts.username is not None
                or parts.port not in (443, None) or re.search(r'[\x00-\x20\\]', url)):
            raise ValueError('Unsafe URL')
        import ipaddress
        addrs = socket.getaddrinfo(parts.hostname, 443, 0, socket.SOCK_STREAM)
        if not addrs:
            raise ValueError('Unknown address')
        for result in addrs:
            ip = ipaddress.ip_address(_str(result[4][0]))
            if not ip.is_global or ip.is_multicast or ip.is_reserved or ip.is_loopback or ip.is_link_local:
                raise ValueError('Non-public address')
    except ImportError:
        # Legacy receivers without ipaddress only need the static database.
        if urlsplit(url).hostname != 'raw.githubusercontent.com':
            raise ValueError('No IP validation')
    except (socket.error, UnicodeError) as exc:
        raise IOError(str(exc))


class _Redirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _public(newurl)
        return HTTPRedirectHandler.redirect_request(self, req, fp, code, msg, headers, newurl)


def _get(url, limit, timeout):
    _public(url)
    if not hasattr(ssl, 'create_default_context'):
        raise IOError('TLS verification unavailable')
    opener = build_opener(HTTPSHandler(context=ssl.create_default_context()), _Redirect())
    try:
        stream = opener.open(Request(url, headers={'User-Agent':'AIO-ChannelDatabase/1'}), timeout=timeout)
        try:
            raw = stream.read(limit + 1)
        finally:
            stream.close()
    except Exception as exc:
        raise IOError('AIO download: ' + _str(exc))
    if not raw or len(raw) > limit:
        raise ValueError('Empty or oversized response')
    return raw


def fetch_logo(url, limit=2*1024*1024):
    return _get(url, min(int(limit), 4*1024*1024), 8)


def _read(name, parse, limit):
    root = os.path.join(tempfile.gettempdir(), 'aio-channel-db-v1-%d' % os.getuid())
    try:
        os.mkdir(root, 0o700)
    except OSError:
        pass
    local = None
    try:
        st = os.lstat(root)
        if stat.S_ISDIR(st.st_mode) and st.st_uid == os.getuid() and not st.st_mode & 0o077:
            local = os.path.join(root, name)
    except OSError:
        pass
    old = None
    if local and os.path.isfile(local) and not os.path.islink(local):
        try:
            age = time.time() - os.stat(local).st_mtime
            if 0 <= age < 7*86400:
                with open(local, 'rb') as f:
                    old = f.read(limit+1)
                if old and len(old) <= limit and age < 86400:
                    return parse(old)
        except Exception:
            old = None
    try:
        raw = _get(BASE + name, limit, 25)
        value = parse(raw)
    except Exception as exc:
        if old and len(old) <= limit:
            try:
                return parse(old)
            except Exception:
                pass
        raise IOError('AIO catalogue: ' + _str(exc))
    if local:
        temp = None
        try:
            with tempfile.NamedTemporaryFile(dir=root, delete=False) as f:
                temp = f.name
                f.write(raw)
            os.rename(temp, local)
        except OSError:
            if temp and os.path.exists(temp):
                try:
                    os.remove(temp)
                except OSError:
                    pass
    return value


class Index(object):
    def __init__(self):
        self.by_id = {}
        self.by_name = {}

    def add(self, row, keys=None):
        self.by_id[row['id'].lower()] = row
        for key in set(keys if keys is not None else [_key(s) for s in [row['name']] + row['aliases']]):
            if key:
                self.by_name.setdefault(key, []).append(row)

    def candidates(self, name):
        return list(self.by_name.get(_key(name), []))

    def find(self, name, channel_id='', country=''):
        cid, _, feed = _str(channel_id).strip().lower().partition('@')
        if cid:
            options = [self.by_id[cid]] if cid in self.by_id else []
        else:
            options = self.candidates(name)
        if country:
            options = [x for x in options if x['country'].upper() == country.upper()]
        if len(options) != 1:
            return None
        row = options[0]
        if feed:
            matches = [urls for f, urls in row['feeds'].items() if f.lower() == feed]
            if len(matches) != 1:
                return None
            row = dict(row, logos=matches[0]+[u for u in row['logos'] if u not in matches[0]])
        return row


def load_index(names, ids=()):
    wanted = set(_key(s) for s in names)
    wanted.discard('')
    keys = set(_str(x).strip().lower().split('@')[0] for x in ids)
    if not wanted and not keys:
        return Index()

    def parse(data):
        index = Index()
        size = count = 0
        with gzip.GzipFile(fileobj=io.BytesIO(data), mode='rb') as source:
            while True:
                line = source.readline(65537)
                if not line:
                    break
                size += len(line)
                if len(line) > 65536 or size > MAX_DATA:
                    raise ValueError('Oversized catalogue')
                # Precomputed keys keep the receiver from normalizing the entire directory.
                prefix, payload = line.decode('utf-8').rstrip('\n').split('\t', 1)
                tokens = prefix.split('|')
                count += 1
                if tokens[0] in keys or not wanted.isdisjoint(tokens[1:]):
                    row = json.loads(payload)
                    if row['id'].lower() != tokens[0] or not isinstance(row['logos'], list):
                        raise ValueError('Invalid data')
                    index.add(row, tokens[1:])
        if not count:
            raise ValueError('Empty catalogue')
        return index
    return _read('channels.tsv.gz', parse, MAX_ARCHIVE)


def playlists():
    def parse(data):
        result = json.loads(data.decode('utf-8'))
        if not isinstance(result, list) or not result:
            raise ValueError('Empty list')
        for x in result:
            if (x['kind'] not in ('countries', 'languages', 'categories')
                    or not re.match(r'^[a-z0-9_-]+\Z', x['code']) or not x['name']
                    or x['url'] != 'https://iptv-org.github.io/iptv/%s/%s.m3u' % (x['kind'], x['code'])):
                raise ValueError('Invalid playlist')
        return result
    return _read('playlists.json', parse, 512*1024)

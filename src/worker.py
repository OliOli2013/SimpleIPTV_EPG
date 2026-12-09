# -*- coding: utf-8 -*-
from __future__ import absolute_import, print_function

import hashlib
import os
import threading
import time

from twisted.internet import reactor

from .automapper import AutoMapper
from .compat import ensure_dir, spawn_thread, to_text
from .constants import MAPPING_FILE, REPORT_FILE, TMP_DIR
from .epgcore import (
    EPGParser, SafeEPGInjector, clone_sat_to_iptv, download_file,
    load_overrides, probe_url, safe_update_plugin, save_epg_cache_main,
    read_remote_version, is_newer_version, verify_epg_main,
    scan_bouquet_services, source_fingerprint, validate_xmltv_file,
)
from .epgimport_bridge import (
    discover_bmx_sources, import_bmx_mapping, channels_signature, combine_maps, safe_url,
)
from .logger import log_message
from .picons import install_picons
from .epg_autopilot import (choose_country_feeds, country_codes_from_name, country_assignments,
    dedupe_mapping, likely_unscheduled_count)
from .matchguard import filter_unsafe_refs, guard_mapping
from .settings import cfg
from .sources import SOURCE_MAP
from .storage import atomic_write_json, load_json, load_state, save_report, update_state

MAIN_THREAD_IDENT = threading.current_thread().ident


class MainThreadBridge(object):
    def call(self, func, *args, **kwargs):
        timeout = float(kwargs.pop("timeout", 60))
        if threading.current_thread().ident == MAIN_THREAD_IDENT:
            return func(*args, **kwargs)
        done = threading.Event()
        abandoned = threading.Event()
        box = {"result": None, "error": None}

        def invoke():
            if abandoned.is_set():
                return
            try:
                box["result"] = func(*args, **kwargs)
            except Exception as error:
                box["error"] = error
            finally:
                done.set()

        reactor.callFromThread(invoke)
        if not done.wait(timeout):
            abandoned.set()
            raise RuntimeError("Timeout waiting for Enigma2 main thread")
        if box["error"] is not None:
            raise box["error"]
        return box["result"]


class EPGWorker(object):
    def __init__(self):
        self.lock = threading.Lock()
        self.running = False
        self.task_name = ""
        self.bridge = MainThreadBridge()
        self.last_progress = ""
        self._recent_progress = ()
        self._progress_seq = 0

    def _log(self, callback, message):
        log_message(message)
        entry = to_text(message)
        self._recent_progress = (self._recent_progress + (entry,))[-15:]
        self._progress_seq += 1
        if to_text(message).startswith('POBIERANIE:'):
            self.last_progress = to_text(message)
        if callback:
            try:
                callback(to_text(message))
            except Exception:
                pass

    def progress_snapshot(self):
        return {'running': self.running, 'task': self.task_name,
                'seq': self._progress_seq, 'lines': list(self._recent_progress)}

    def _selected_sources(self):
        source_id = cfg.source_select.value
        if source_id == "BMX_AUTO":
            return [(item["id"], item["url"], item["channels"]) for item in discover_bmx_sources()]
        if source_id == "CUSTOM":
            url = to_text(cfg.custom_url.value).strip()
            if url.startswith("http://") or url.startswith("https://"):
                # Custom XMLTV can also use BMX channel mapping if the URL matches.
                matches = [item for item in discover_bmx_sources() if item['url'] == url]
                return [(source_id, url, matches[0]['channels'] if matches else None)]
            return []
        source = SOURCE_MAP.get(source_id) or SOURCE_MAP.get("AUTO_PL")
        return [(source_id, url, None) for url in (source.get("urls") or [])]

    def _download_source(self, callback):
        sources = self._selected_sources()
        if not sources:
            self._log(callback, "Nie ustawiono prawidłowego źródła XMLTV.")
            return None, None, None, None
        ensure_dir(TMP_DIR)
        for index, (source_id, url, channels) in enumerate(sources):
            suffix = ".xml.gz" if url.lower().split('?', 1)[0].endswith(".gz") else ".xml"
            target = os.path.join(TMP_DIR, "guide-%s%s" % (source_fingerprint(url), suffix))
            self._log(callback, "Źródło %s/%s: %s" % (index + 1, len(sources), safe_url(url)))
            if not download_file(url, target, timeout=240, retries=2,
                                 log_cb=lambda text: self._log(callback, text)):
                self._log(callback, "Pobieranie nie powiodło się – próbuję kolejnego źródła.")
                continue
            # Detect GZIP by bytes, not URL suffix (e.g. provider xmltv.php?user=).
            try:
                with open(target, "rb") as probe:
                    compressed = probe.read(2) == b"\x1f\x8b"
                desired = os.path.splitext(target)[0] if not compressed and target.endswith(".gz") else target
                if compressed and not target.endswith(".gz"):
                    desired = target + ".gz"
                if desired != target:
                    if os.path.exists(desired):
                        os.remove(desired)
                    os.rename(target, desired)
                    target = desired
            except Exception as error:
                self._log(callback, "Rozpoznawanie kompresji: %s" % error)
            valid, reason = validate_xmltv_file(target)
            if valid:
                self._log(callback, "XMLTV poprawny: %s" % safe_url(url))
                return target, source_id, url, channels
            self._log(callback, "Odrzucono nieprawidłowy XMLTV (%s)." % reason)
            try:
                os.remove(target)
            except Exception:
                pass
        return None, None, None, None

    def _mapping_cache(self, signature, source_url, sensitivity, channel_sig=""):
        payload = load_json(MAPPING_FILE, {})
        if not isinstance(payload, dict):
            return None, {}
        meta = payload.get("_meta") if isinstance(payload.get("_meta"), dict) else {}
        mapping = payload.get("mapping") if isinstance(payload.get("mapping"), dict) else None
        if not mapping:
            return None, meta
        if meta.get("services_signature") != signature:
            return None, meta
        if meta.get("source_hash") != source_fingerprint(source_url):
            return None, meta
        if meta.get("sensitivity") != sensitivity:
            return None, meta
        if meta.get("channel_signature", "") != channel_sig:
            return None, meta
        if meta.get("mapping_format") != 6:
            return None, meta
        return mapping, meta

    def _save_mapping(self, mapping, signature, source_id, source_url, sensitivity, stats, channel_sig=""):
        payload = {
            "_meta": {
                "services_signature": signature,
                "source_id": source_id,
                "source_url": safe_url(source_url),
                "source_hash": source_fingerprint(source_url),
                "mapping_format": 6,
                "channel_signature": channel_sig,
                "source_fingerprint": source_fingerprint(source_url),
                "sensitivity": sensitivity,
                "saved_at": int(time.time()),
                "groups": int(stats.get("groups", 0)),
                "matched_groups": int(stats.get("matched_groups", 0)),
                "xml_ids": int(stats.get("xml_ids", 0)),
            },
            "mapping": mapping,
        }
        atomic_write_json(payload, MAPPING_FILE)

    def _cleanup_xml(self, path):
        if cfg.keep_xml_cache.value:
            return
        try:
            if path and os.path.exists(path):
                os.remove(path)
        except Exception:
            pass

    def _acquire(self, task_name, callback):
        if not self.lock.acquire(False):
            self._log(callback, "Inne zadanie jest już wykonywane.")
            return False
        self.running = True
        self.task_name = task_name
        self._recent_progress = ()
        self._progress_seq += 1
        return True

    def _release(self):
        self.running = False
        self.task_name = ""
        self._progress_seq += 1
        try:
            self.lock.release()
        except Exception:
            pass

    def start_import(self, callback=None, done_callback=None, silent=False, force_mapping=False):
        if not self._acquire("import", callback):
            return False

        def runner():
            ok = False
            result = {}
            try:
                ok, result = self._run_import(callback, force_mapping=force_mapping)
            except Exception as error:
                result = {"error": to_text(error)}
                self._log(callback, "Błąd krytyczny importu: %s" % error)
                update_state(last_attempt=int(time.time()), last_error=to_text(error), last_result="failed")
            finally:
                if not cfg.keep_xml_cache.value:
                    self.clear_temp()
                self._release()
                if done_callback:
                    reactor.callFromThread(done_callback, ok, result, silent)
        spawn_thread(runner, name="SimpleIPTVEPG-import")
        return True

    def _run_import(self, callback, force_mapping=False):
        # Always compute fresh mappings; the local fallback stores only verified schedules.
        from .global_epg import run
        return run(self, cfg, callback)

    def start_picons(self, callback=None, done_callback=None):
        """Run IPTV logo repair independently of any XMLTV download."""
        if not self._acquire('picons', callback):
            return False

        def runner():
            ok, result = False, {}
            try:
                scan = scan_bouquet_services(main_call=self.bridge.call)
                services = scan.get('iptv', [])
                result = install_picons(services, [], sat_services=scan.get('sat_services', []),
                    allow_catalog=cfg.picons_online.value,
                    log_cb=lambda msg: self._log(callback, msg))
                ok = True
            except Exception as error:
                result = {'error': to_text(error)}
                self._log(callback, 'Picony IPTV: %s' % error)
            finally:
                self._release()
                if done_callback:
                    reactor.callFromThread(done_callback, ok, result, False)
        spawn_thread(runner, name='SimpleIPTVEPG-picons')
        return True

    def start_mapping(self, callback=None, done_callback=None, force=True):
        if not self._acquire("mapping", callback):
            return False

        def runner():
            ok = False
            result = {}
            xml_path = None
            try:
                scan = scan_bouquet_services(main_call=self.bridge.call)
                iptv = scan.get("iptv", [])
                if not iptv:
                    raise RuntimeError("Brak kanałów IPTV live")
                xml_path, source_id, source_url, native_channels_path = self._download_source(callback)
                if not xml_path:
                    raise RuntimeError("Nie udało się pobrać XMLTV")
                sensitivity = cfg.mapping_sensitivity.value or "balanced"
                mapper = AutoMapper(callback, sensitivity=sensitivity, overrides=load_overrides())
                sat_keys = set()
                for item in scan.get('sat_services', []):
                    fields = to_text(item.get('full_ref', '')).split(':', 10)
                    try:
                        if len(fields) == 11:
                            sat_keys.add(tuple(int(fields[i], 16) for i in (3, 4, 5, 6)))
                    except ValueError:
                        pass
                protected_iptv = []
                for item in iptv:
                    fields = to_text(item.get('full_ref', '')).split(':', 10)
                    try:
                        identity = tuple(int(fields[i], 16) for i in (3, 4, 5, 6)) if len(fields) == 11 else None
                    except ValueError:
                        identity = None
                    if not identity or identity not in sat_keys:
                        protected_iptv.append(item)
                protected_iptv, _refstats = filter_unsafe_refs(protected_iptv)
                fallback_map, stats = mapper.generate_mapping(protected_iptv, xml_path)
                fallback_map, _quality = guard_mapping(fallback_map, protected_iptv, xml_path, load_overrides())
                stats["safe_mapping"] = _quality
                native_map, native_stats = import_bmx_mapping(native_channels_path, protected_iptv)
                mapping = combine_maps(native_map, fallback_map)
                stats.update(native_stats)
                stats['xml_ids'] = len(mapping)
                if mapping:
                    self._save_mapping(mapping, scan.get("services_signature", ""), source_id, source_url, sensitivity, stats,
                                       channels_signature(native_channels_path))
                result = stats
                result["source_url"] = safe_url(source_url)
                save_report({"mapping_only": result})
                self._log(callback, "Mapowanie zakończone: %s/%s grup, XML ID: %s" % (
                    stats.get("matched_groups", 0), stats.get("groups", 0), stats.get("xml_ids", 0)))
                ok = bool(mapping)
            except Exception as error:
                result = {"error": to_text(error)}
                self._log(callback, "Błąd mapowania: %s" % error)
            finally:
                self._cleanup_xml(xml_path)
                self._release()
                if done_callback:
                    reactor.callFromThread(done_callback, ok, result, False)
        spawn_thread(runner, name="SimpleIPTVEPG-mapping")
        return True

    def start_probe(self, callback=None, done_callback=None):
        if not self._acquire("probe", callback):
            return False

        def runner():
            ok = False
            results = []
            try:
                for _source_id, url, _channels in self._selected_sources():
                    self._log(callback, "Test: %s" % safe_url(url))
                    good, message, latency = probe_url(url)
                    results.append({"url": safe_url(url), "ok": good, "message": message, "latency_ms": latency})
                    self._log(callback, "%s | %sms | %s" % ("OK" if good else "BŁĄD", latency, message))
                    if good:
                        ok = True
                        break
            finally:
                self._release()
                if done_callback:
                    reactor.callFromThread(done_callback, ok, {"sources": results}, False)
        spawn_thread(runner, name="SimpleIPTVEPG-probe")
        return True

    def start_version_check(self, callback=None, done_callback=None):
        if not self._acquire("version_check", callback):
            return False

        def runner():
            ok = False
            result = {}
            try:
                from .constants import PLUGIN_VERSION
                remote = read_remote_version()
                if not remote:
                    result = {"error": "Nie udało się odczytać wersji z repozytorium."}
                else:
                    newer = is_newer_version(remote, PLUGIN_VERSION)
                    ok = True
                    result = {"local": PLUGIN_VERSION, "remote": remote, "newer": newer}
                    self._log(callback, "Wersja lokalna: %s | repozytorium: %s" % (PLUGIN_VERSION, remote))
            except Exception as error:
                result = {"error": to_text(error)}
            finally:
                self._release()
                if done_callback:
                    reactor.callFromThread(done_callback, ok, result, False)
        spawn_thread(runner, name="SimpleIPTVEPG-version")
        return True

    def start_update(self, callback=None, done_callback=None):
        if not self._acquire("update", callback):
            return False

        def runner():
            ok = False
            result = {}
            try:
                ok, message = safe_update_plugin(log_cb=callback)
                result = {"message": message}
            except Exception as error:
                result = {"error": to_text(error)}
            finally:
                self._release()
                if done_callback:
                    reactor.callFromThread(done_callback, ok, result, False)
        spawn_thread(runner, name="SimpleIPTVEPG-update")
        return True

    def clear_mapping_cache(self):
        removed = 0
        for path in [MAPPING_FILE, REPORT_FILE]:
            try:
                if os.path.exists(path):
                    os.remove(path)
                    removed += 1
            except Exception:
                pass
        return removed

    def clear_temp(self):
        removed = 0
        try:
            if os.path.isdir(TMP_DIR):
                for name in os.listdir(TMP_DIR):
                    path = os.path.join(TMP_DIR, name)
                    if os.path.isfile(path):
                        try:
                            os.remove(path)
                            removed += 1
                        except Exception:
                            pass
        except Exception:
            pass
        return removed


GLOBAL_WORKER = EPGWorker()

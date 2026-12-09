# Neon Retro Manager — Headless RomGoGetter CE Controller
# Wraps engine/rgg_core.py (RomGoGetter Community Edition v0.18.3, MIT)
# Copyright (c) 2026 Shoko / Monkey85 — MIT License retained.

import copy
import csv
import ctypes
import html
import io
import json
import os
import queue as _queue
import re
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from collections import defaultdict
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, as_completed, wait

from engine import rgg_core as core

ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")
ARIA2C_PROG = re.compile(
    r"\[#\w+\s+([\d.]+[KMGT]?i?B?)/([\d.]+[KMGT]?i?B?)\((\d+)%\)"
    r"(?:.*?CN:(\d+))?(?:.*?SD:(\d+))?.*?DL:([\d.]+[KMGT]?i?B?)(?:.*?ETA:([\w:]+))?"
)


def _parse_aria2_bytes(s: str) -> int:
    s = (s or "").strip()
    for suffix, mult in (
        ("GiB", 1 << 30), ("MiB", 1 << 20), ("KiB", 1 << 10),
        ("GB", 10 ** 9), ("MB", 10 ** 6), ("KB", 10 ** 3), ("B", 1),
    ):
        if s.endswith(suffix):
            try:
                return int(float(s[:-len(suffix)]) * mult)
            except Exception:
                return 0
    try:
        return int(float(s))
    except Exception:
        return 0


def _format_aria2_speed(val) -> str | None:
    s = str(val or "").strip()
    if not s or s.lower() in ("0", "0m", "0k", "0b"):
        return None
    if re.fullmatch(r"\d+(?:\.\d+)?", s):
        return f"{int(float(s))}M"
    low = s.lower()
    for suf, out_suf in (("mib", "M"), ("mb", "M"), ("kib", "K"), ("kb", "K")):
        if low.endswith(suf):
            num = s[:-len(suf)].strip()
            if re.fullmatch(r"\d+(?:\.\d+)?", num):
                return f"{int(float(num))}{out_suf}"
    if re.fullmatch(r"\d+[KkMm]", s):
        return s.upper()
    return None


def _aria2c_set_suspended(proc, suspend: bool) -> bool:
    if os.name != "nt" or proc is None or proc.poll() is not None:
        return False
    kernel32 = ctypes.windll.kernel32
    ntdll = ctypes.windll.ntdll
    handle = kernel32.OpenProcess(0x0800, False, int(proc.pid))
    if not handle:
        return False
    try:
        fn = ntdll.NtSuspendProcess if suspend else ntdll.NtResumeProcess
        return fn(handle) == 0
    finally:
        kernel32.CloseHandle(handle)


DEFAULT_CUSTOM_EXCLUDES = [
    "Demo", "Cheat", "Kiosk", "Beta", "Alpha", "Proto", "Prototype", "Sample", "Update"
]

GEO_PRIORITY_REGIONS = [
    "USA", "World", "Europe", "UK", "Australia", "Canada",
    "Japan", "France", "Germany", "Spain", "Italy", "Korea", "China", "Brazil",
]

LANGUAGE_DISPLAY = {
    "En": "English", "Ja": "Japanese", "Fr": "French", "De": "German",
    "Es": "Spanish", "It": "Italian", "Nl": "Dutch", "Pt": "Portuguese",
    "Sv": "Swedish", "No": "Norwegian", "Da": "Danish", "Fi": "Finnish",
    "Ko": "Korean", "Zh": "Chinese", "Pl": "Polish", "Ru": "Russian",
}

COMPAT_STATUS_RANK = {
    "Perfect": 0, "Playable": 1, "Good": 1, "Ingame +": 2,
    "Runs": 2, "Gameplay": 2, "Ingame -": 3, "Ingame": 3,
    "Intro": 4, "Starts": 4, "Menu": 4, "Loads": 4,
    "Bootable": 5, "Loadable": 5, "Nothing": 6,
    "Unplayable": 6, "Won't Fix": 6, "Unknown": 7, "Not found": 99,
}


class RggSession:
    """Thread-safe headless RomGoGetter CE session with SSE event emission."""

    def __init__(self, emit_cb=None, on_file_completed=None, owned_lookup_cb=None):
        self.emit = emit_cb or (lambda event, data: None)
        self.on_file_completed = on_file_completed
        self.owned_lookup_cb = owned_lookup_cb
        self.lock = threading.RLock()

        self.settings = core.load_settings()
        self.groups = core.load_groups()
        self.dat_groups = core.load_dat_groups()

        # Setup / Analysis state
        self.urls = []
        self.dest_base = self.settings.get("dest_dir", "") or ""
        self.local_source = self.settings.get("local_source", "") or ""
        self.exclude_dir = ""
        self.use_vault_exclude = True
        self.setup_filter_mode = "No filter"
        self.custom_excludes = list(DEFAULT_CUSTOM_EXCLUDES)

        self.analysis_epoch = 0
        self.fetch_cancel = threading.Event()
        self.analyzing = False
        self.analysis_status = "Idle"
        self.raw_file_entries = []
        self.page_title = None
        self.dat_mode = False
        self.dat_path = ""
        self.dat_entries = []

        # Selection state (always default to None so scraping never auto-queues everything)
        self.mode = "None"
        self.region_filter = "All Regions"
        self.language_filter = "All Languages"
        self.available_regions = []
        self.available_languages = []
        self.rom_dict = {}
        self.summary = {}
        self._excl_titles_cache = []
        self._excl_cnorms = set()

        # Top-N state
        self.top_n_source = "IGDB"
        self.igdb_platforms = []
        self.ss_platforms = []
        self.moby_platforms = []
        self._igdb_token = ""

        # Compatibility state
        self.compat_cache = {}
        self.compat_results = []
        self.compat_status = "Idle"
        self.compat_fetching = False
        self.compat_selected_emu = next(iter(core.COMPAT_SOURCES.keys()))

        # Group Generator state
        self.gg_scanning = False
        self.gg_cancel = threading.Event()
        self.gg_results = []
        self.gg_status = "Idle"

        # Download state
        self.dl_running = False
        self.dl_paused = False
        self.dl_pause_event = threading.Event()
        self.dl_pause_event.set()
        self.dl_stop_event = threading.Event()
        self.dl_slots = {}
        self.dl_phase = ""
        self.dl_stats = {
            "total": 0, "done": 0, "skipped": 0, "failed": 0,
            "bytes_done": 0, "total_bytes": 0, "speed_bps": 0, "eta_s": 0, "issues": [],
        }
        self._aria2_procs = []
        self._aria2_session_dirs = set()
        self._completed_bytes = 0
        self._dl_start_time = 0.0
        self._last_dl_emit = 0.0
        self.logs = []

    def _log(self, msg: str, level: str = "INFO"):
        ts = time.strftime("%H:%M:%S")
        entry = {"time": ts, "level": level, "message": msg}
        with self.lock:
            self.logs.append(entry)
            if len(self.logs) > 400:
                self.logs = self.logs[-400:]
        self.emit("rgg_log", entry)

    def get_state_snapshot(self) -> dict:
        with self.lock:
            rows = []
            for key, data in self.rom_dict.items():
                sel = data.get("selected")
                inst0 = (data.get("instances") or [{}])[0]
                fname = sel["filename"] if sel else inst0.get("filename", key)
                size_str = sel["size"] if sel else inst0.get("size", "")
                direct_url = sel.get("direct_url") if sel else inst0.get("direct_url")
                rows.append({
                    "key": key,
                    "filename": fname,
                    "size": size_str,
                    "size_bytes": core.parse_size_bytes(size_str),
                    "selected": bool(sel),
                    "non_english": bool(data.get("non_english")),
                    "translated": bool(data.get("translated")),
                    "variants": len(data.get("instances") or []),
                    "url": direct_url or "",
                })
            return {
                "settings": dict(self.settings),
                "groups": dict(self.groups),
                "dat_groups": dict(self.dat_groups),
                "urls": list(self.urls),
                "dest_base": self.dest_base,
                "dest_resolved": self.get_dest_dir(),
                "local_source": self.local_source,
                "exclude_dir": self.exclude_dir,
                "use_vault_exclude": self.use_vault_exclude,
                "setup_filter_mode": self.setup_filter_mode,
                "custom_excludes": list(self.custom_excludes),
                "analyzing": self.analyzing,
                "analysis_status": self.analysis_status,
                "raw_count": len(self.raw_file_entries),
                "page_title": self.page_title or "",
                "mode": self.mode,
                "region_filter": self.region_filter,
                "language_filter": self.language_filter,
                "available_regions": list(self.available_regions),
                "available_languages": list(self.available_languages),
                "summary": dict(self.summary),
                "rows": rows,
                "compat_emulators": list(core.COMPAT_SOURCES.keys()),
                "compat_selected_emu": self.compat_selected_emu,
                "compat_status": self.compat_status,
                "compat_fetching": self.compat_fetching,
                "compat_results": list(self.compat_results),
                "gg_scanning": self.gg_scanning,
                "gg_status": self.gg_status,
                "gg_results": list(self.gg_results),
                "dl_running": self.dl_running,
                "dl_paused": self.dl_paused,
                "dl_slots": dict(self.dl_slots),
                "dl_phase": self.dl_phase,
                "dl_stats": dict(self.dl_stats),
                "ra_systems": list(core.RA_SYSTEM_DISPLAY),
                "aria2_available": bool(core.find_aria2c()),
            }

    # ── Settings & Groups ─────────────────────────────────────────────────────
    def update_settings(self, patch: dict):
        with self.lock:
            self.settings.update(patch or {})
            if "dest_dir" in patch:
                self.dest_base = patch["dest_dir"] or ""
            if "local_source" in patch:
                self.local_source = patch["local_source"] or ""
            if "mode" in patch:
                self.mode = patch["mode"]
            core.save_settings(self.settings)

    def save_group(self, name: str, urls: list):
        name = (name or "").strip()
        if not name:
            raise ValueError("Group name is required")
        clean_urls = [u.strip() for u in (urls or []) if u and u.strip()]
        with self.lock:
            self.groups[name] = "\n".join(clean_urls)
            core.save_groups(self.groups)

    def delete_group(self, name: str):
        with self.lock:
            if name in self.groups:
                del self.groups[name]
                core.save_groups(self.groups)

    def save_dat_group(self, name: str, urls: list):
        name = (name or "").strip()
        if not name:
            raise ValueError("DAT group name is required")
        with self.lock:
            self.dat_groups[name] = [u.strip() for u in (urls or []) if u and u.strip()]
            core.save_dat_groups(self.dat_groups)

    def delete_dat_group(self, name: str):
        with self.lock:
            if name in self.dat_groups:
                del self.dat_groups[name]
                core.save_dat_groups(self.dat_groups)

    # ── Destination Calculation ───────────────────────────────────────────────
    def destination_set_name(self) -> str:
        if not self.urls:
            return ""
        first = self.urls[0].split("#", 1)[0].rstrip("/\\")
        parsed = urllib.parse.urlsplit(first)
        if parsed.scheme in ("http", "https"):
            name = urllib.parse.unquote(parsed.path.rstrip("/").rsplit("/", 1)[-1])
        else:
            name = os.path.basename(first)
        name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(" .")
        return name if name and name not in (".", "..") else "ROMs"

    def get_dest_dir(self) -> str:
        base = os.path.expandvars(os.path.expanduser((self.dest_base or "").strip()))
        if not base:
            base = os.path.join(os.path.expanduser("~"), "Downloads", "NeonRetro")
        elif not os.path.isabs(base):
            base = os.path.join(os.path.expanduser("~"), "Downloads", "NeonRetro", base)
        name = self.destination_set_name() or "ROMs"
        if os.path.normcase(os.path.basename(os.path.normpath(base))) == os.path.normcase(name):
            return os.path.normpath(base)
        return os.path.normpath(os.path.join(base, name))

    # ── Group Generator ───────────────────────────────────────────────────────
    def start_group_scan(self, provider: str, root_url: str):
        root_url = (root_url or "").strip()
        if not root_url:
            raise ValueError("Root URL is required")
        if self.gg_scanning:
            return
        self.gg_cancel.clear()
        self.gg_scanning = True
        self.gg_results = []
        is_minerva = provider.lower().startswith("minerva") or core.is_minerva_url(root_url)
        start = (core._minerva_group_url(root_url) if is_minerva else core._group_canonical_url(root_url)) or root_url
        self.gg_status = f"Scanning {provider}: {start}..."
        self.emit("gg_progress", {"scanning": True, "status": self.gg_status, "count": 0})

        def _worker():
            found = []
            failures = []
            visited = 0
            results = {}
            try:
                seen = {start}
                pending = {}
                last_emit = 0.0

                def _crawl(u):
                    return core._minerva_group_listing(u) if is_minerva else core._group_directory_listing(u)

                with ThreadPoolExecutor(max_workers=6) as pool:
                    pending[pool.submit(_crawl, start)] = start
                    while pending:
                        if self.gg_cancel.is_set():
                            for fut in pending:
                                fut.cancel()
                            break
                        done, _ = wait(tuple(pending), timeout=0.3, return_when=FIRST_COMPLETED)
                        for fut in done:
                            url = pending.pop(fut)
                            visited += 1
                            try:
                                children, count = fut.result()
                                if is_minerva:
                                    depth = len([x for x in urllib.parse.urlsplit(url).path.split("/") if x])
                                    if depth >= 3 and (count or not children):
                                        results[url] = count
                                    for child in children:
                                        if child in seen:
                                            continue
                                        if not (start.endswith("/") or child.startswith(start.rstrip("/") + "/")):
                                            continue
                                        seen.add(child)
                                        child_depth = len([x for x in urllib.parse.urlsplit(child).path.split("/") if x])
                                        if child_depth >= 3:
                                            results[child] = 0
                                        else:
                                            pending[pool.submit(_crawl, child)] = child
                                    if count and not children and depth >= 2:
                                        results[url] = count
                                else:
                                    if count:
                                        results[url] = count
                                    for child in children:
                                        if start.rstrip("/") == "https://lolroms.com" and url == start:
                                            category = urllib.parse.unquote(urllib.parse.urlsplit(child).path.strip("/")).lower()
                                            if category in ("audio", "pokéhacks", "pokehacks", "mias"):
                                                continue
                                        if child not in seen and (start.endswith("/") or child.startswith(start.rstrip("/") + "/")):
                                            seen.add(child)
                                            pending[pool.submit(_crawl, child)] = child
                            except Exception as exc:
                                failures.append((url, str(exc)))
                        now = time.time()
                        if done and (now - last_emit >= 0.35):
                            last_emit = now
                            self.gg_status = f"{visited} visited | {len(results)} groups | {len(failures)} errors"
                            self.emit("gg_progress", {"scanning": True, "status": self.gg_status, "count": len(results)})

                current = dict(self.groups)
                existing_urls = {
                    val.strip(): gname
                    for gname, val in current.items()
                    if isinstance(val, str)
                }
                taken_names = set(current.keys())
                sorted_urls = sorted(
                    results.keys(),
                    key=lambda u: (core._minerva_group_name(u) if is_minerva else core._group_name_for_url(u, start)) or u,
                )
                for u in sorted_urls:
                    proposed = core._minerva_group_name(u) if is_minerva else core._group_name_for_url(u, start)
                    if not proposed:
                        continue
                    proposed = ("Minerva: " if is_minerva else "LoLRoms: ") + proposed
                    name = existing_urls.get(u, proposed)
                    if name not in current and name in taken_names:
                        suffix = 2
                        while f"{name} ({suffix})" in taken_names:
                            suffix += 1
                        name = f"{name} ({suffix})"
                    taken_names.add(name)
                    exists = (u in existing_urls) or (name in current)
                    found.append({
                        "name": name,
                        "url": u,
                        "selected": True,
                        "exists": exists,
                    })

                with self.lock:
                    self.gg_results = found
                    self.gg_status = (
                        f"Cancelled ({len(found)} groups, {len(failures)} errors)"
                        if self.gg_cancel.is_set()
                        else f"Found {len(found)} source directories ({visited} visited, {len(failures)} errors)"
                    )
            except Exception as e:
                self._log(f"Group Generator error: {e}", "ERROR")
                self.gg_status = f"Error: {e}"
            finally:
                self.gg_scanning = False
                self.emit("gg_progress", {
                    "scanning": False,
                    "status": self.gg_status,
                    "count": len(self.gg_results),
                })

        threading.Thread(target=_worker, daemon=True).start()

    def cancel_group_scan(self):
        self.gg_cancel.set()

    # ── Setup & Analysis ──────────────────────────────────────────────────────
    def _build_exclude_titles(self):
        titles = []
        cnorms = set()
        if self.exclude_dir and os.path.isdir(self.exclude_dir):
            for entry in os.scandir(self.exclude_dir):
                if entry.is_file():
                    stem = os.path.splitext(entry.name)[0]
                elif entry.is_dir():
                    stem = re.sub(
                        r"\.(?:parrot|sega|model2|model3|lindbergh|taito|namco)$",
                        "", entry.name, flags=re.IGNORECASE,
                    ).strip()
                    stem = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", stem)
                    stem = re.sub(r"([A-Za-z])([0-9])", r"\1 \2", stem)
                    stem = re.sub(r"([0-9])([A-Za-z])", r"\1 \2", stem)
                    stem = re.sub(r"\s{2,}", " ", stem).strip()
                else:
                    continue
                clean = re.sub(r"\s*\([^)]*\)", "", stem).strip()
                titles.append(clean)
                cnorms.add(core._cnorm(clean))

        if self.use_vault_exclude and self.owned_lookup_cb:
            try:
                for clean in self.owned_lookup_cb():
                    titles.append(clean)
                    cnorms.add(core._cnorm(clean))
            except Exception:
                pass

        self._excl_titles_cache = titles
        self._excl_cnorms = cnorms

    def _is_locally_owned(self, fname: str) -> bool:
        if not self._excl_titles_cache:
            return False
        rom_title = re.sub(r"\s*\([^)]*\)", "", os.path.splitext(fname)[0]).strip()
        rom_norm = core._cnorm(rom_title)
        if rom_norm in self._excl_cnorms:
            return True
        return any(core._cscore(rom_title, excl) >= 0.75 for excl in self._excl_titles_cache)

    def _filter_setup_entries(self, entries: list) -> list:
        if self.setup_filter_mode != "Custom" or not self.custom_excludes:
            return entries
        excl_low = [t.lower() for t in self.custom_excludes if t.strip()]
        out = []
        for e in entries:
            fname = e[0]
            parens = [p.lower() for p in core.REST_PAREN_PATTERN.findall(fname)]
            if any(ex in p for p in parens for ex in excl_low):
                continue
            out.append(e)
        return out

    def soft_reset(self):
        self.analysis_epoch += 1
        self.fetch_cancel.set()
        with self.lock:
            self.analyzing = False
            self.analysis_status = "Reset"
            self.raw_file_entries = []
            self.rom_dict = {}
            self.summary = {}
            self.available_regions = []
            self.available_languages = []
            self.compat_results = []
            self.compat_status = "Idle"
            self.mode = "None"
        core.invalidate_url_cache()
        self.emit("rgg_analysis_done", {"reset": True})

    def health_check(self, urls: list) -> list:
        headers = core.make_headers(self.settings.get("access") or None, self.settings.get("secret") or None)
        results = []
        for u in urls:
            u = u.strip()
            if not u:
                continue
            if os.path.isdir(u):
                results.append({"url": u, "ok": True, "status": "Local Dir"})
                continue
            try:
                req = urllib.request.Request(u, headers=headers, method="HEAD")
                with urllib.request.urlopen(req, timeout=8) as r:
                    results.append({"url": u, "ok": r.status < 400, "status": f"HTTP {r.status}"})
            except Exception as e:
                results.append({"url": u, "ok": False, "status": str(e)[:60]})
        return results

    def start_analysis(self, payload: dict):
        raw_urls = payload.get("urls") or []
        if isinstance(raw_urls, str):
            raw_urls = [u.strip() for u in raw_urls.splitlines() if u.strip()]
        self.urls = [u.strip() for u in raw_urls if u and u.strip()]
        self.dest_base = (payload.get("dest_base") or self.dest_base or "").strip()
        self.local_source = (payload.get("local_source") or "").strip()
        self.exclude_dir = (payload.get("exclude_dir") or "").strip()
        self.use_vault_exclude = bool(payload.get("use_vault_exclude", True))
        self.setup_filter_mode = payload.get("setup_filter_mode", self.setup_filter_mode)
        if "custom_excludes" in payload:
            self.custom_excludes = list(payload["custom_excludes"])
        if "mode" in payload:
            self.mode = payload["mode"]

        urls = [u for u in self.urls if not os.path.isdir(u)]
        dir_lines = [u for u in self.urls if os.path.isdir(u)]
        if not urls and not dir_lines and not self.local_source:
            raise ValueError("Enter at least one source URL or local directory.")

        self.analysis_epoch += 1
        epoch = self.analysis_epoch
        self.fetch_cancel.clear()
        self.analyzing = True
        self.analysis_status = "Fetching sources..."
        self._build_exclude_titles()
        self.emit("rgg_analysis_progress", {"analyzing": True, "status": self.analysis_status})

        access = (self.settings.get("access") or "").strip() or None
        secret = (self.settings.get("secret") or "").strip() or None

        def _worker():
            try:
                file_entries = []
                page_title = None
                total_urls = len(urls)
                results_by_idx = {}
                fetch_lock = threading.Lock()

                def fetch_one(idx, url):
                    if self.fetch_cancel.is_set():
                        return
                    for attempt in range(1, 4):
                        try:
                            entries, title = core.fetch_url_cached(url, access, secret)
                            with fetch_lock:
                                results_by_idx[idx] = (entries, title)
                                c = sum(len(r[0]) for r in results_by_idx.values())
                                done = len(results_by_idx)
                            self.analysis_status = f"Fetched {done}/{total_urls} ({c:,} files)"
                            self.emit("rgg_analysis_progress", {"analyzing": True, "status": self.analysis_status})
                            self._log(f"Fetched {len(entries)} files from {url}")
                            return
                        except Exception as ex:
                            self._log(f"Attempt {attempt}/3 failed for {url}: {ex}", "WARNING")
                            if attempt < 3:
                                time.sleep(1.5)

                if total_urls > 0:
                    with ThreadPoolExecutor(max_workers=min(total_urls, 8)) as ex:
                        futs = [ex.submit(fetch_one, i, u) for i, u in enumerate(urls, 1)]
                        for f in as_completed(futs):
                            f.result()

                    for i in sorted(results_by_idx.keys()):
                        entries, title = results_by_idx[i]
                        src_url = urls[i - 1]
                        if title and not page_title:
                            page_title = title
                        if not core.is_minerva_url(src_url) and not os.path.isfile(src_url):
                            base_u = src_url.split("#", 1)[0].rstrip("/")
                            for e in entries:
                                fn = e[0]
                                sz = e[1] if len(e) > 1 else ""
                                du = e[2] if len(e) > 2 else None
                                if not du:
                                    du = f"{base_u}/{urllib.parse.quote(fn, safe='')}"
                                file_entries.append((fn, sz, du))
                        else:
                            file_entries.extend(entries)

                for d_path in dir_lines + ([self.local_source] if self.local_source else []):
                    if os.path.isdir(d_path):
                        for root_d, _, files in os.walk(d_path):
                            for fn in files:
                                fp = os.path.join(root_d, fn)
                                try:
                                    sz = os.path.getsize(fp)
                                except Exception:
                                    sz = 0
                                file_entries.append((fn, core.format_size(sz), f"local://{fp}"))

                # Deduplicate & strip non-game files
                seen = set()
                deduped = []
                for e in file_entries:
                    if e[0] not in seen and os.path.splitext(e[0])[1].lower() not in core.NON_GAME_EXTS:
                        seen.add(e[0])
                        deduped.append(e)

                deduped = self._filter_setup_entries(deduped)
                if self.fetch_cancel.is_set() or epoch != self.analysis_epoch:
                    return

                with self.lock:
                    self.raw_file_entries = deduped
                    self.page_title = page_title
                    self._refresh_geo_choices_locked()
                    self._apply_filter_locked(self.mode)
                    self.analyzing = False
                    self.analysis_status = f"Ready — {len(deduped):,} ROM files indexed"
                self.emit("rgg_analysis_done", {"count": len(deduped), "summary": self.summary})
            except Exception as e:
                self._log(f"Analysis failed: {e}", "ERROR")
                with self.lock:
                    self.analyzing = False
                    self.analysis_status = f"Error: {e}"
                self.emit("rgg_analysis_done", {"error": str(e)})

        threading.Thread(target=_worker, daemon=True).start()

    def _refresh_geo_choices_locked(self):
        regs = set()
        langs = set()
        for entry in self.raw_file_entries:
            parsed = core.parse_rom_filename(entry[0])
            regs.update(parsed["countries"])
            langs.update(parsed["languages"])
        ordered_regs = [r for r in GEO_PRIORITY_REGIONS if r in regs] + sorted(regs - set(GEO_PRIORITY_REGIONS))
        ordered_langs = sorted(
            [LANGUAGE_DISPLAY.get(l, l) for l in langs],
            key=lambda s: (0 if s == "English" else 1, s),
        )
        self.available_regions = ["All Regions"] + ordered_regs
        self.available_languages = ["All Languages"] + ordered_langs

    def _geo_filter_entries(self, entries: list) -> list:
        reg = self.region_filter
        lang = self.language_filter
        if (not reg or reg == "All Regions") and (not lang or lang == "All Languages"):
            return entries
        lang_code = next((k for k, v in LANGUAGE_DISPLAY.items() if v == lang), lang)
        out = []
        for e in entries:
            parsed = core.parse_rom_filename(e[0])
            if reg and reg != "All Regions" and reg not in parsed["countries"]:
                continue
            if lang and lang != "All Languages" and lang_code not in parsed["languages"]:
                continue
            out.append(e)
        return out

    def apply_selection(self, mode: str = None, region_filter: str = None, language_filter: str = None):
        with self.lock:
            if mode is not None:
                self.mode = mode
            if region_filter is not None:
                self.region_filter = region_filter
            if language_filter is not None:
                self.language_filter = language_filter
            self._apply_filter_locked(self.mode)
        self.emit("rgg_selection_updated", {"summary": self.summary})

    def _apply_filter_locked(self, mode: str):
        entries = self._geo_filter_entries(self.raw_file_entries)
        use_1g1r = mode in ("1G1R", "1G1R (Best Region)")
        rom_dict = defaultdict(list)
        total_all_files = 0
        total_all_bytes = 0
        for item in entries:
            fname = item[0]
            size_str = item[1] if len(item) > 1 else ""
            direct_url = item[2] if len(item) > 2 else None
            parsed = core.parse_rom_filename(fname)
            parsed["size"] = size_str
            parsed["direct_url"] = direct_url
            rom_dict[parsed["title"]].append(parsed)
            total_all_files += 1
            total_all_bytes += core.parse_size_bytes(size_str)

        result = {}
        selected_count = 0
        selected_bytes = 0
        non_english_count = 0
        non_english_bytes = 0
        excluded_files = 0
        excluded_bytes = 0

        for title, instances in rom_dict.items():
            if use_1g1r:
                non_en = core.is_non_english(instances)
                is_trans = any(core.is_english_fan_translation(i) for i in instances)
                sel = core.select_best(instances)
                if sel and self._is_locally_owned(sel["filename"]):
                    excluded_files += 1
                    excluded_bytes += core.parse_size_bytes(sel["size"])
                    sel = None
                sel_entry = None
                if sel:
                    sel_entry = {"filename": sel["filename"], "size": sel["size"], "direct_url": sel.get("direct_url")}
                    selected_count += 1
                    selected_bytes += core.parse_size_bytes(sel["size"])
                elif non_en:
                    non_english_count += 1
                    non_english_bytes += max((core.parse_size_bytes(i["size"]) for i in instances), default=0)
                result[title] = {
                    "selected": sel_entry,
                    "non_english": non_en,
                    "translated": is_trans,
                    "instances": instances,
                }
            else:
                for inst in instances:
                    if not self._is_locally_owned(inst["filename"]):
                        sel_entry = (
                            None
                            if mode == "None"
                            else {"filename": inst["filename"], "size": inst["size"], "direct_url": inst.get("direct_url")}
                        )
                        if sel_entry:
                            selected_count += 1
                            selected_bytes += core.parse_size_bytes(inst["size"])
                        result[inst["filename"]] = {
                            "selected": sel_entry,
                            "non_english": False,
                            "translated": False,
                            "instances": [inst],
                        }
                    else:
                        excluded_files += 1
                        excluded_bytes += core.parse_size_bytes(inst["size"])

        self.rom_dict = result
        self.summary = {
            "total_titles": len(rom_dict),
            "total_files": total_all_files,
            "total_size": core.format_size(total_all_bytes),
            "selected_titles": selected_count,
            "selected_size": core.format_size(selected_bytes),
            "selected_bytes": selected_bytes,
            "non_english_titles": non_english_count,
            "non_english_size": core.format_size(non_english_bytes),
            "excluded_files": excluded_files,
            "excluded_size": core.format_size(excluded_bytes),
        }

    def toggle_rows(self, keys: list, selected: bool):
        with self.lock:
            for k in keys:
                d = self.rom_dict.get(k)
                if not d:
                    continue
                if selected and not d.get("selected"):
                    instances = d.get("instances") or [{}]
                    inst0 = (core.select_best(instances) if len(instances) > 1 else None) or instances[0]
                    d["selected"] = {
                        "filename": inst0.get("filename", k),
                        "size": inst0.get("size", ""),
                        "direct_url": inst0.get("direct_url"),
                    }
                elif not selected and d.get("selected"):
                    d["selected"] = None
            self._recompute_summary_locked()

    def _recompute_summary_locked(self):
        sel_count = 0
        sel_bytes = 0
        for d in self.rom_dict.values():
            if d.get("selected"):
                sel_count += 1
                sel_bytes += core.parse_size_bytes(d["selected"].get("size", ""))
        self.summary["selected_titles"] = sel_count
        self.summary["selected_bytes"] = sel_bytes
        self.summary["selected_size"] = core.format_size(sel_bytes)

    def apply_dat_xml(self, xml_path: str):
        entries, dat_name = core.parse_dat_file(xml_path)
        if not entries:
            raise ValueError("No ROM entries found in DAT file")
        wanted = {core._dat_match_key(e[0]): e for e in entries}
        with self.lock:
            for k, d in self.rom_dict.items():
                insts = d.get("instances") or []
                hit = next((i for i in insts if core._dat_match_key(i["filename"]) in wanted), None)
                if hit:
                    d["selected"] = {"filename": hit["filename"], "size": hit["size"], "direct_url": hit.get("direct_url")}
                else:
                    d["selected"] = None
            self._recompute_summary_locked()
        return {"dat_name": dat_name, "matched": self.summary.get("selected_titles", 0)}

    def export_dat_xml(self, scope: str = "selected") -> str:
        root_el = ET.Element("datafile")
        header = ET.SubElement(root_el, "header")
        ET.SubElement(header, "name").text = self.page_title or "Neon Retro Export"
        ET.SubElement(header, "description").text = "Exported by Neon Retro Manager (RomGoGetter CE)"
        with self.lock:
            for k, d in sorted(self.rom_dict.items()):
                sel = d.get("selected")
                if scope == "selected" and not sel:
                    continue
                if scope == "missing" and sel:
                    continue
                inst = sel or (d.get("instances") or [{}])[0]
                fname = inst.get("filename", k)
                sz = str(core.parse_size_bytes(inst.get("size", "")))
                game = ET.SubElement(root_el, "game", name=os.path.splitext(fname)[0])
                ET.SubElement(game, "rom", name=fname, size=sz)
        tree = ET.ElementTree(root_el)
        ET.indent(tree, space="  ")
        buf = io.BytesIO()
        tree.write(buf, encoding="utf-8", xml_declaration=True)
        return buf.getvalue().decode("utf-8")

    # ── Top-N Providers (IGDB / RA / Budget) ──────────────────────────────────
    def fetch_top_n(self, source: str, platform_name: str, top_n: int = 50, max_size_gb: float = 0.0):
        if not self.raw_file_entries:
            raise ValueError("Run GoGet! first to fetch the source file list.")
        titles_ranked = []
        if source == "RA":
            csv_url = "https://docs.google.com/spreadsheets/d/1Pc8uRu6ovS6n2u8XxHeUaBchEnev7HBLmduv56MsdiY/export?format=csv&gid=463627683"
            csv_data = core._fetch_html_cached(csv_url, {"User-Agent": "Mozilla/5.0"})
            rows = list(csv.DictReader(io.StringIO(csv_data)))
            matched = []
            for row in rows:
                con = (row.get("Console") or row.get("System") or row.get("Platform") or "").strip()
                if con == platform_name:
                    p_str = str(row.get("Total Players") or row.get("Players") or "0").replace(",", "").strip()
                    players = int(p_str) if p_str.isdigit() else 0
                    t = (row.get("Title") or row.get("Game") or row.get("Name") or "").strip()
                    if t:
                        matched.append((players, t))
            matched.sort(key=lambda x: -x[0])
            titles_ranked = [t for _, t in matched[:top_n]]
        elif source == "IGDB":
            cid = self.settings.get("igdb_client_id") or "p66yhx7xnqs08602qb4bxn0az5xa23"
            csec = self.settings.get("igdb_client_secret") or "glxj73ulac8yqxgzeuiadwx6zfvi8s"
            tok_url = f"https://id.twitch.tv/oauth2/token?client_id={cid}&client_secret={csec}&grant_type=client_credentials"
            req = urllib.request.Request(tok_url, method="POST")
            with urllib.request.urlopen(req, timeout=15) as r:
                tok = json.loads(r.read())["access_token"]
            pid = int(self.settings.get("igdb_platform_id") or 7)
            body = f"fields name,total_rating_count; where platforms = ({pid}) & total_rating_count > 5; sort total_rating_count desc; limit {min(500, top_n)};"
            ireq = urllib.request.Request(
                "https://api.igdb.com/v4/games",
                data=body.encode("utf-8"),
                headers={"Client-ID": cid, "Authorization": f"Bearer {tok}"},
                method="POST",
            )
            with urllib.request.urlopen(ireq, timeout=15) as r:
                titles_ranked = [g["name"] for g in json.loads(r.read()) if g.get("name")]

        budget_bytes = int(max_size_gb * (1024 ** 3)) if max_size_gb > 0 else 0
        used_bytes = 0
        matched_count = 0
        with self.lock:
            for d in self.rom_dict.values():
                d["selected"] = None
            for rank_title in titles_ranked:
                for k, d in self.rom_dict.items():
                    if d.get("selected"):
                        continue
                    inst = (d.get("instances") or [{}])[0]
                    fn = inst.get("filename", k)
                    if core._cscore(fn, rank_title) >= 0.72:
                        sz_b = core.parse_size_bytes(inst.get("size", ""))
                        if budget_bytes and (used_bytes + sz_b > budget_bytes):
                            continue
                        d["selected"] = {"filename": fn, "size": inst.get("size", ""), "direct_url": inst.get("direct_url")}
                        used_bytes += sz_b
                        matched_count += 1
                        break
            self._recompute_summary_locked()
        self.emit("rgg_selection_updated", {"summary": self.summary})
        return {"ranked": len(titles_ranked), "matched": matched_count}

    # ── Compatibility Matrix (9 Emulators) ────────────────────────────────────
    def start_compat_fetch(self, emu_label: str):
        if emu_label not in core.COMPAT_SOURCES:
            raise ValueError(f"Unknown emulator: {emu_label}")
        self.compat_selected_emu = emu_label
        if self.compat_fetching:
            return
        self.compat_fetching = True
        self.compat_status = f"Fetching {emu_label} compatibility DB..."
        self.emit("rgg_compat_progress", {"fetching": True, "status": self.compat_status})

        def _worker():
            try:
                if emu_label not in self.compat_cache:
                    fetch_fn = core.COMPAT_SOURCES[emu_label]["fetch"]
                    self.compat_cache[emu_label] = fetch_fn()
                compat_map = self.compat_cache[emu_label]

                with self.lock:
                    selected_items = [
                        (k, d["selected"]["filename"], d["selected"].get("size", ""))
                        for k, d in self.rom_dict.items()
                        if d.get("selected")
                    ]
                    if not selected_items:
                        selected_items = [
                            (k, (d.get("instances") or [{}])[0].get("filename", k), (d.get("instances") or [{}])[0].get("size", ""))
                            for k, d in list(self.rom_dict.items())[:500]
                        ]

                token_index = defaultdict(list)
                for norm in compat_map:
                    for tok in core._ctokenize(norm):
                        token_index[tok].append(norm)

                results = []
                for key, fname, size_str in selected_items:
                    title_clean = re.sub(r"\s*\([^)]*\)", "", os.path.splitext(fname)[0]).strip()
                    toks = core._ctokenize(title_clean)
                    cands = set()
                    for t in toks:
                        cands.update(token_index.get(t, []))
                    if not cands:
                        cands = compat_map.keys()
                    best_score, best_status, best_norm = 0.0, "Not found", ""
                    for cn in cands:
                        sc = core._cscore(title_clean, cn)
                        if sc > best_score:
                            best_score = sc
                            best_norm = cn
                            best_status = compat_map[cn][0]
                    if best_score < 0.6:
                        best_status, best_norm = "Not found", ""
                    results.append({
                        "key": key,
                        "filename": fname,
                        "size": size_str,
                        "status": best_status,
                        "matched": best_norm,
                        "rank": COMPAT_STATUS_RANK.get(best_status, 99),
                    })
                with self.lock:
                    self.compat_results = results
                    self.compat_status = f"Matched {sum(1 for r in results if r['status'] != 'Not found')}/{len(results)} titles"
            except Exception as e:
                self._log(f"Compatibility fetch failed: {e}", "ERROR")
                self.compat_status = f"Error: {e}"
            finally:
                self.compat_fetching = False
                self.emit("rgg_compat_progress", {"fetching": False, "status": self.compat_status})

        threading.Thread(target=_worker, daemon=True).start()

    def apply_compat_threshold(self, max_rank: int = 1):
        """Selects only ROMs whose compatibility rank <= max_rank (e.g. 1 = Perfect/Playable)."""
        allowed_keys = {r["key"] for r in self.compat_results if r["rank"] <= max_rank}
        with self.lock:
            for k, d in self.rom_dict.items():
                if k not in allowed_keys:
                    d["selected"] = None
                elif not d.get("selected"):
                    inst0 = (d.get("instances") or [{}])[0]
                    d["selected"] = {"filename": inst0.get("filename", k), "size": inst0.get("size", ""), "direct_url": inst0.get("direct_url")}
            self._recompute_summary_locked()
        self.emit("rgg_selection_updated", {"summary": self.summary})

    # ── Multi-Slot Download & Minerva Selective Torrent Engine ────────────────
    def _emit_dl_progress(self, force: bool = False):
        now = time.time()
        if not force and (now - self._last_dl_emit) < 0.25:
            return
        with self.lock:
            self._last_dl_emit = now
            active_bytes = sum(int(s.get("downloaded", 0) or 0) for s in self.dl_slots.values())
            active_speed = sum(int(s.get("speed_bps", 0) or 0) for s in self.dl_slots.values())
            bytes_done = self._completed_bytes + active_bytes
            elapsed = max(0.2, now - self._dl_start_time) if self._dl_start_time else 1.0
            speed_bps = active_speed if active_speed > 0 else (int(bytes_done / elapsed) if self.dl_running else 0)
            total_bytes = int(self.dl_stats.get("total_bytes", 0) or 0)
            rem = max(0, total_bytes - bytes_done)
            eta_s = int(rem / speed_bps) if (speed_bps > 0 and rem > 0) else 0
            self.dl_stats["bytes_done"] = bytes_done
            self.dl_stats["speed_bps"] = speed_bps
            self.dl_stats["eta_s"] = eta_s
            payload = {
                "running": self.dl_running,
                "paused": self.dl_paused,
                "phase": self.dl_phase,
                "slots": copy.deepcopy(self.dl_slots) if hasattr(self, "dl_slots") else {},
                "stats": dict(self.dl_stats),
            }
        self.emit("rgg_dl_progress", payload)

    def _set_dl_phase(self, text: str):
        with self.lock:
            self.dl_phase = text
        self._emit_dl_progress(force=True)

    def start_download(self, dest_override: str = None):
        if self.dl_running:
            return
        with self.lock:
            items = [
                dict(d["selected"]) for d in self.rom_dict.values() if d.get("selected")
            ]
        if not items:
            raise ValueError("No ROMs selected for download.")

        dest_dir = dest_override or self.get_dest_dir()
        os.makedirs(dest_dir, exist_ok=True)
        self.dl_stop_event.clear()
        self.dl_pause_event.set()
        self.dl_paused = False
        self.dl_running = True
        self.dl_slots = {}
        self.dl_phase = "Starting download engine..."
        self._completed_bytes = 0
        self._dl_start_time = time.time()
        self._last_dl_emit = 0.0
        total_est = sum(core.parse_size_bytes(it.get("size", "")) for it in items)
        self.dl_stats = {
            "total": len(items), "done": 0, "skipped": 0, "failed": 0,
            "bytes_done": 0, "total_bytes": total_est, "speed_bps": 0, "eta_s": 0,
            "issues": [], "dest_dir": dest_dir,
        }
        self._emit_dl_progress(force=True)

        minerva_urls = [u for u in self.urls if core.is_minerva_url(u)]
        minerva_items = []
        http_items = []
        for it in items:
            du = (it.get("direct_url") or "").strip()
            if minerva_urls and not (du.startswith("http://") or du.startswith("https://") or du.startswith("local://")):
                minerva_items.append(it)
            else:
                http_items.append(it)

        threading.Thread(
            target=self._run_download_coordinator,
            args=(minerva_urls, minerva_items, http_items, dest_dir),
            daemon=True,
        ).start()

    def _run_download_coordinator(self, minerva_urls: list, minerva_items: list, http_items: list, dest_dir: str):
        try:
            if minerva_items and minerva_urls:
                self._run_minerva_aria2(minerva_urls, minerva_items, dest_dir)
            if http_items and not self.dl_stop_event.is_set():
                self._run_http_pool(http_items, dest_dir)
        finally:
            with self.lock:
                self.dl_running = False
                self.dl_paused = False
                self.dl_slots = {}
                self.dl_phase = ""
            self._emit_dl_progress(force=True)

    def toggle_pause(self):
        if not self.dl_running:
            return
        self.dl_paused = not self.dl_paused
        if self.dl_paused:
            self.dl_pause_event.clear()
        else:
            self.dl_pause_event.set()
        with self.lock:
            procs = list(self._aria2_procs)
        for proc in procs:
            _aria2c_set_suspended(proc, self.dl_paused)
        self._log("Download paused." if self.dl_paused else "Download resumed.")
        self._emit_dl_progress(force=True)

    def stop_download(self):
        self.dl_stop_event.set()
        self.dl_pause_event.set()
        with self.lock:
            procs = list(self._aria2_procs)
        for proc in procs:
            try:
                _aria2c_set_suspended(proc, False)
                proc.terminate()
            except Exception:
                pass
        for proc in procs:
            try:
                proc.wait(timeout=1.0)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        self._log("Download stopped by user.", "WARNING")
        self._emit_dl_progress(force=True)

    def _run_http_pool(self, items: list, dest_dir: str):
        parallel = max(1, min(10, int(self.settings.get("parallel", 4))))
        retries = max(1, int(self.settings.get("retries", 3)))
        verify_mode = self.settings.get("verify_mode", "Size")
        headers = core.make_headers(self.settings.get("access") or None, self.settings.get("secret") or None)
        http_urls = [u.split("#", 1)[0].rstrip("/") + "/" for u in self.urls if not core.is_minerva_url(u) and not os.path.isdir(u)]
        base_url = http_urls[0] if http_urls else ""

        all_hashes = {}
        if verify_mode in ("Size", "Hash"):
            arch_urls = [bu for bu in http_urls if "archive.org" in bu.lower()]
            if arch_urls:
                self._set_dl_phase("Fetching Archive.org file hashes...")
            for bu in arch_urls:
                try:
                    all_hashes.update(core.fetch_file_hashes(bu, headers))
                except Exception:
                    pass
        self._set_dl_phase(f"Starting {len(items)} direct HTTP download(s)...")

        q_items = _queue.Queue()
        for it in items:
            q_items.put(it)

        def worker(slot_id: int):
            sid = str(slot_id)
            while not self.dl_stop_event.is_set():
                while not self.dl_pause_event.wait(timeout=0.2):
                    if self.dl_stop_event.is_set():
                        return
                try:
                    it = q_items.get_nowait()
                except _queue.Empty:
                    return

                fname = it["filename"]
                url = it.get("direct_url") or (base_url + urllib.parse.quote(fname, safe=""))
                dest_path = os.path.join(dest_dir, os.path.basename(fname))
                tmp_path = dest_path + ".part"
                expected = all_hashes.get(fname, {})
                expected_sz = expected.get("size") or core.parse_size_bytes(it.get("size", ""))

                # Pre-check existing destination per verify_mode
                skip_reason = None
                if os.path.exists(dest_path) and verify_mode != "Overwrite":
                    if verify_mode == "Name":
                        skip_reason = "exists (Name)"
                    elif verify_mode == "Size":
                        local_sz = os.path.getsize(dest_path)
                        if not expected_sz or local_sz == expected_sz:
                            skip_reason = "size ok"
                    elif verify_mode == "Hash":
                        if expected:
                            v_ok, _ = core.verify_file(dest_path, expected)
                            if v_ok:
                                skip_reason = "hash ok"
                        else:
                            skip_reason = "exists (no hash)"
                if skip_reason:
                    with self.lock:
                        self.dl_stats["skipped"] += 1
                        self.dl_stats["done"] += 1
                        self._completed_bytes += os.path.getsize(dest_path)
                    self._emit_dl_progress()
                    continue

                ok = False
                last_err = ""
                for attempt in range(1, retries + 1):
                    if self.dl_stop_event.is_set():
                        break
                    try:
                        if url.startswith("local://"):
                            src_p = url[len("local://"):]
                            sz = os.path.getsize(src_p)
                            with self.lock:
                                self.dl_slots[sid] = {
                                    "filename": fname, "downloaded": 0, "total": sz or 1,
                                    "speed_bps": 0, "eta": "", "status": "copying",
                                }
                            self._emit_dl_progress(force=True)
                            shutil.copy2(src_p, dest_path)
                            ok = True
                            break

                        resume_pos = os.path.getsize(tmp_path) if os.path.exists(tmp_path) else 0
                        req_h = dict(headers)
                        if core.is_lolroms_url(url):
                            req_h.update({
                                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
                                "Referer": "https://lolroms.com/",
                                "Accept": "*/*",
                            })
                        elif "vimm.net" in url.lower():
                            req_h.update({
                                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
                                "Referer": "https://vimm.net/",
                                "Accept": "*/*",
                            })
                        if resume_pos > 0:
                            req_h["Range"] = f"bytes={resume_pos}-"

                        req = urllib.request.Request(url, headers=req_h)
                        t_slot_start = time.time()
                        slot_bytes = 0
                        with urllib.request.urlopen(req, timeout=30) as resp:
                            cl = resp.headers.get("Content-Length")
                            total = (int(cl) + resume_pos) if (cl and cl.isdigit() and resp.status == 206) else (
                                int(cl) if (cl and cl.isdigit()) else expected_sz
                            )
                            downloaded = resume_pos if resp.status == 206 else 0
                            mode = "ab" if (resume_pos > 0 and resp.status == 206) else "wb"
                            with open(tmp_path, mode) as fh:
                                while not self.dl_stop_event.is_set():
                                    while not self.dl_pause_event.wait(timeout=0.2):
                                        if self.dl_stop_event.is_set():
                                            break
                                    if self.dl_stop_event.is_set():
                                        break
                                    chunk = resp.read(core.CHUNK_SIZE)
                                    if not chunk:
                                        break
                                    fh.write(chunk)
                                    downloaded += len(chunk)
                                    slot_bytes += len(chunk)
                                    el = max(0.2, time.time() - t_slot_start)
                                    spd = int(slot_bytes / el)
                                    with self.lock:
                                        self.dl_slots[sid] = {
                                            "filename": fname,
                                            "downloaded": downloaded,
                                            "total": total or downloaded or 1,
                                            "speed_bps": spd,
                                            "eta": core.format_eta((total - downloaded) / spd) if (total > downloaded and spd > 0) else "",
                                            "status": "downloading",
                                        }
                                    self._emit_dl_progress()

                        if self.dl_stop_event.is_set():
                            break
                        if verify_mode == "Hash" and expected:
                            v_ok, reason = core.verify_file(tmp_path, expected)
                            if not v_ok:
                                raise IOError(f"Hash mismatch: {reason}")
                        os.replace(tmp_path, dest_path)
                        ok = True
                        break
                    except urllib.error.HTTPError as he:
                        if he.code == 401 and "archive.org" in url.lower():
                            last_err = "Archive.org requires free S3 API keys (Emulators & Keys) for this locked item — try LoLROMs Direct HTTPS"
                            self._log(f"[Slot {slot_id}] {fname}: {last_err}", "WARNING")
                            break
                        last_err = str(he)
                        self._log(f"[Slot {slot_id}] {fname} attempt {attempt}/{retries} failed: {he}", "WARNING")
                        if attempt < retries and not self.dl_stop_event.is_set():
                            time.sleep(1.5)
                    except Exception as e:
                        last_err = str(e)
                        self._log(f"[Slot {slot_id}] {fname} attempt {attempt}/{retries} failed: {e}", "WARNING")
                        if attempt < retries and not self.dl_stop_event.is_set():
                            time.sleep(1.5)

                with self.lock:
                    if ok:
                        self.dl_stats["done"] += 1
                        if os.path.exists(dest_path):
                            self._completed_bytes += os.path.getsize(dest_path)
                    elif not self.dl_stop_event.is_set():
                        self.dl_stats["failed"] += 1
                        self.dl_stats["issues"].append(f"Failed: {fname}" + (f" ({last_err})" if last_err else ""))
                if ok and self.on_file_completed:
                    self._run_post_download_hook(sid, fname, dest_path)
                else:
                    with self.lock:
                        self.dl_slots.pop(sid, None)
                    self._emit_dl_progress(force=True)

        with ThreadPoolExecutor(max_workers=parallel) as ex:
            futs = [ex.submit(worker, i + 1) for i in range(parallel)]
            for f in as_completed(futs):
                f.result()

    def _run_post_download_hook(self, sid: str, fname: str, dest_path: str):
        def _progress_cb(phase: str, pct: float, detail: str = ""):
            with self.lock:
                cur = self.dl_slots.get(sid) or {}
                self.dl_phase = f"{phase}: {detail or fname} ({int(pct)}%)"
                self.dl_slots[sid] = {
                    "filename": detail or cur.get("filename") or fname,
                    "downloaded": cur.get("downloaded", 0),
                    "total": cur.get("total", 0),
                    "pct": pct,
                    "speed_bps": 0,
                    "status": phase,
                }
            self._emit_dl_progress(force=(phase != "Extracting ZIP"))

        try:
            try:
                self.on_file_completed(dest_path, progress_cb=_progress_cb)
            except TypeError:
                self.on_file_completed(dest_path)
        except Exception as cb_err:
            self._log(f"Post-download hook warning: {cb_err}", "WARNING")
        finally:
            with self.lock:
                self.dl_slots.pop(sid, None)
            self._emit_dl_progress(force=True)

    def _run_minerva_aria2(self, minerva_urls: list, items: list, dest_dir: str):
        aria2c = core.find_aria2c()
        if not aria2c:
            msg = "aria2c.exe missing in data/ — cannot download Minerva torrents."
            self._log(msg, "ERROR")
            with self.lock:
                self.dl_stats["issues"].append(msg)
                self.dl_stats["failed"] += len(items)
            self._emit_dl_progress(force=True)
            return

        verify_mode = self.settings.get("verify_mode", "Size")
        parallel = max(1, min(10, int(self.settings.get("parallel", 4))))
        retries = max(1, int(self.settings.get("retries", 3)))
        split = str(max(1, min(16, int(self.settings.get("aria2_split", 5)))))
        spd_limit = _format_aria2_speed(self.settings.get("aria2_speed", "0"))

        unmatched = {it["filename"]: it for it in items}
        to_download = []
        temp_torrents = []
        self._aria2_session_dirs = set()

        try:
            for idx, m_url in enumerate(minerva_urls):
                if self.dl_stop_event.is_set() or not unmatched:
                    break

                torrent_data = None
                torrent_tmp = None
                m_clean = m_url.strip()
                if os.path.isfile(m_clean):
                    html_dir = os.path.dirname(os.path.abspath(m_clean))
                    for fn in os.listdir(html_dir):
                        if fn.lower().endswith(".torrent"):
                            torrent_tmp = os.path.join(html_dir, fn)
                            with open(torrent_tmp, "rb") as f:
                                torrent_data = f.read()
                            break

                if torrent_data is None:
                    self._set_dl_phase("Resolving Minerva .torrent URL...")
                    t_url = core.minerva_torrent_url(m_clean)
                    if not t_url:
                        self._log(f"Could not determine Minerva torrent URL for: {m_clean}", "WARNING")
                        continue
                    self._log(f"Fetching Minerva torrent: {t_url}")
                    req = urllib.request.Request(
                        t_url,
                        headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:124.0) Gecko/20100101 Firefox/124.0"},
                    )
                    chunks = []
                    got_t = 0
                    last_t_emit = 0.0
                    with urllib.request.urlopen(req, timeout=60) as r:
                        cl = r.headers.get("Content-Length")
                        tot_t = int(cl) if (cl and cl.isdigit()) else 0
                        while not self.dl_stop_event.is_set():
                            buf = r.read(262144)
                            if not buf:
                                break
                            chunks.append(buf)
                            got_t += len(buf)
                            now_t = time.time()
                            if now_t - last_t_emit >= 0.3:
                                last_t_emit = now_t
                                if tot_t > 0:
                                    self._set_dl_phase(f"Downloading Minerva .torrent ({got_t / 1048576:.1f} / {tot_t / 1048576:.1f} MB)...")
                                else:
                                    self._set_dl_phase(f"Downloading Minerva .torrent ({got_t / 1048576:.1f} MB)...")
                    torrent_data = b"".join(chunks)
                    torrent_tmp = os.path.join(dest_dir, f"neon_minerva_{idx}.torrent")
                    with open(torrent_tmp, "wb") as f:
                        f.write(torrent_data)
                    temp_torrents.append(torrent_tmp)

                self._set_dl_phase(f"Indexing torrent metadata ({len(torrent_data) / 1048576:.1f} MB)...")
                id_map = core.torrent_file_id_map(torrent_data)
                suffix_entries = [
                    (fp, ent) for key, ent in id_map.items() for fp in (ent[1],) if key == ent[1]
                ]
                self._log(f"Torrent indexed {len(suffix_entries)} files; matching {len(unmatched)} selected item(s)")
                self._set_dl_phase(f"Matched {len(unmatched)} item(s) — launching aria2c...")

                for fname in list(unmatched.keys()):
                    it = unmatched[fname]
                    clean = html.unescape(fname)
                    dst = os.path.join(dest_dir, os.path.basename(clean))
                    if os.path.exists(dst) and verify_mode != "Overwrite":
                        with self.lock:
                            self.dl_stats["skipped"] += 1
                            self.dl_stats["done"] += 1
                            self._completed_bytes += os.path.getsize(dst)
                        unmatched.pop(fname, None)
                        continue

                    rel = (it.get("direct_url") or "").strip().lstrip("./")
                    entry = (
                        id_map.get(rel)
                        or id_map.get(fname)
                        or id_map.get(clean)
                    )
                    if not entry and rel:
                        norm_rel = "/" + rel.replace("\\", "/")
                        entry = next((ent for fp, ent in suffix_entries if ("/" + fp).endswith(norm_rel)), None)
                    if entry:
                        file_id, full_path, length = entry
                        to_download.append((file_id, os.path.basename(clean), full_path, length, torrent_tmp))
                        unmatched.pop(fname, None)

            for fname in sorted(unmatched.keys()):
                msg = f"Not found in torrent: {fname}"
                self._log(msg, "WARNING")
                with self.lock:
                    self.dl_stats["failed"] += 1
                    self.dl_stats["issues"].append(msg)

            if not to_download:
                self._emit_dl_progress(force=True)
                return

            with self.lock:
                self.dl_stats["total_bytes"] = self._completed_bytes + sum(x[3] for x in to_download)
            self._emit_dl_progress(force=True)

            q = _queue.Queue()
            for item in to_download:
                q.put(item)

            def _slot_worker(slot_id: int):
                sid = str(slot_id)
                while not self.dl_stop_event.is_set():
                    while not self.dl_pause_event.wait(timeout=0.2):
                        if self.dl_stop_event.is_set():
                            return
                    try:
                        file_id, clean_name, full_path, length, torrent_tmp = q.get_nowait()
                    except _queue.Empty:
                        return

                    thread_rel = f"thread_{file_id}"
                    thread_dir = os.path.join(dest_dir, thread_rel)
                    with self.lock:
                        self._aria2_session_dirs.add(thread_dir)
                    os.makedirs(thread_dir, exist_ok=True)

                    cmd = [
                        aria2c, "-c",
                        f"--select-file={file_id}",
                        "--seed-time=0",
                        "--file-allocation=none",
                        "--bt-max-peers=200",
                        "--enable-dht=true",
                        "--enable-peer-exchange=true",
                        "--bt-detach-seed-only=true",
                        f"--split={split}",
                        f"--max-connection-per-server={split}",
                        "--max-concurrent-downloads=1",
                        "--console-log-level=notice",
                        "--summary-interval=3600",
                        "-d", thread_rel,
                        "-T", torrent_tmp,
                    ]
                    if spd_limit:
                        cmd.append(f"--max-download-limit={spd_limit}")

                    ok = False
                    last_err = ""
                    for attempt in range(1, retries + 1):
                        while not self.dl_pause_event.wait(timeout=0.2):
                            if self.dl_stop_event.is_set():
                                break
                        if self.dl_stop_event.is_set():
                            break

                        with self.lock:
                            self.dl_slots[sid] = {
                                "filename": clean_name,
                                "downloaded": 0,
                                "total": length or 1,
                                "speed_bps": 0,
                                "peers": 0,
                                "seeds": 0,
                                "eta": "",
                                "status": "connecting",
                            }
                        self._emit_dl_progress(force=True)

                        rc = -1
                        out_tail = []
                        t_connect = time.time()
                        try:
                            proc = subprocess.Popen(
                                cmd,
                                stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT,
                                text=True,
                                bufsize=1,
                                cwd=dest_dir,
                                creationflags=0x08000000 if os.name == "nt" else 0,
                            )
                            with self.lock:
                                self._aria2_procs.append(proc)
                            if self.dl_paused:
                                _aria2c_set_suspended(proc, True)

                            for raw_line in proc.stdout:
                                line = ANSI_RE.sub("", raw_line).strip()
                                if not line:
                                    continue
                                out_tail.append(line)
                                if len(out_tail) > 20:
                                    out_tail.pop(0)
                                m = ARIA2C_PROG.search(line)
                                if m:
                                    dl_b = _parse_aria2_bytes(m.group(1))
                                    tot_b = _parse_aria2_bytes(m.group(2)) or length or 1
                                    peers = int(m.group(4) or 0)
                                    seeds = int(m.group(5) or 0)
                                    spd_b = _parse_aria2_bytes(m.group(6))
                                    eta_s = m.group(7) or ""
                                    if dl_b > 0 or spd_b > 0:
                                        slot_status = f"downloading • Peers:{peers} Seeds:{seeds}"
                                    elif seeds == 0 and (time.time() - t_connect) > 20:
                                        slot_status = f"0 seeds ({peers} peers) — slow/stalled, try Direct HTTP"
                                    else:
                                        slot_status = f"connecting • Peers:{peers} Seeds:{seeds}"
                                    with self.lock:
                                        self.dl_slots[sid] = {
                                            "filename": clean_name,
                                            "downloaded": min(dl_b, length) if length else dl_b,
                                            "total": length or tot_b or 1,
                                            "speed_bps": spd_b,
                                            "peers": peers,
                                            "seeds": seeds,
                                            "eta": eta_s,
                                            "status": slot_status,
                                        }
                                    self._emit_dl_progress()
                                elif "ERROR" in line:
                                    last_err = line
                                    self._log(f"[aria2c] {line}", "WARNING")

                            proc.wait()
                            with self.lock:
                                if proc in self._aria2_procs:
                                    self._aria2_procs.remove(proc)
                            rc = proc.returncode
                        except Exception as ex:
                            last_err = str(ex)
                            self._log(f"[Slot {slot_id}] aria2c error: {ex}", "WARNING")

                        if self.dl_stop_event.is_set():
                            break

                        if rc == 0:
                            found = None
                            fallback_base = os.path.basename(full_path)
                            for root_d, _, files in os.walk(thread_dir):
                                for fn in files:
                                    if fn.endswith(".aria2"):
                                        continue
                                    if fn == clean_name or fn == fallback_base:
                                        found = os.path.join(root_d, fn)
                                        break
                                if found:
                                    break
                            if found:
                                dst = os.path.join(dest_dir, clean_name)
                                staging = dst + f".aria2c-copy-{file_id}.tmp"
                                try:
                                    shutil.copy2(found, staging)
                                    actual_sz = os.path.getsize(staging)
                                    expected_sz = os.path.getsize(found)
                                    if actual_sz != expected_sz:
                                        raise OSError(f"Copy size mismatch ({actual_sz} != {expected_sz})")
                                    os.replace(staging, dst)
                                    shutil.rmtree(thread_dir, ignore_errors=True)
                                    with self.lock:
                                        self._completed_bytes += actual_sz
                                        self.dl_stats["done"] += 1
                                    if self.on_file_completed:
                                        self._run_post_download_hook(sid, clean_name, dst)
                                    else:
                                        with self.lock:
                                            self.dl_slots.pop(sid, None)
                                    self._log(f"[aria2c] Completed: {clean_name}")
                                    ok = True
                                    break
                                except Exception as copy_err:
                                    last_err = str(copy_err)
                                    if os.path.exists(staging):
                                        try:
                                            os.remove(staging)
                                        except Exception:
                                            pass
                            else:
                                last_err = "File not found in thread directory after aria2c exited 0"

                        if attempt < retries and not self.dl_stop_event.is_set():
                            self._log(f"[Slot {slot_id}] Retry {attempt}/{retries} for {clean_name}", "WARNING")
                            shutil.rmtree(thread_dir, ignore_errors=True)
                            os.makedirs(thread_dir, exist_ok=True)

                    if not ok:
                        shutil.rmtree(thread_dir, ignore_errors=True)
                        with self.lock:
                            self.dl_slots.pop(sid, None)
                            if not self.dl_stop_event.is_set():
                                self.dl_stats["failed"] += 1
                                err_detail = last_err or (out_tail[-1] if out_tail else "aria2c failed")
                                self.dl_stats["issues"].append(f"Failed: {clean_name} ({err_detail})")
                    self._emit_dl_progress(force=True)

            with ThreadPoolExecutor(max_workers=parallel) as ex:
                futs = [ex.submit(_slot_worker, i + 1) for i in range(parallel)]
                for f in as_completed(futs):
                    f.result()

        except Exception as e:
            self._log(f"aria2c error: {e}", "ERROR")
            with self.lock:
                self.dl_stats["issues"].append(str(e))
        finally:
            for tp in temp_torrents:
                try:
                    os.remove(tp)
                except Exception:
                    pass
            for td in list(self._aria2_session_dirs):
                try:
                    shutil.rmtree(td, ignore_errors=True)
                except Exception:
                    pass
            with self.lock:
                self._aria2_session_dirs.clear()
                self._aria2_procs.clear()

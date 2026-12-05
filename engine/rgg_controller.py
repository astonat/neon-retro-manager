# Neon Retro Manager — Headless RomGoGetter CE Controller
# Wraps engine/rgg_core.py (RomGoGetter Community Edition v0.18.3, MIT)
# Copyright (c) 2026 Shoko / Monkey85 — MIT License retained.

import csv
import io
import json
import os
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
from concurrent.futures import ThreadPoolExecutor, as_completed

from engine import rgg_core as core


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

        # Selection state
        self.mode = self.settings.get("mode", "1G1R")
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
        self.dl_stats = {
            "total": 0, "done": 0, "skipped": 0, "failed": 0,
            "bytes_done": 0, "speed_bps": 0, "eta_s": 0, "issues": [],
        }
        self._aria2_procs = []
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
        self.gg_status = f"Scanning {provider}: {root_url}..."
        self.emit("gg_progress", {"scanning": True, "status": self.gg_status, "count": 0})

        def _worker():
            found = []
            try:
                is_minerva = provider.lower().startswith("minerva") or core.is_minerva_url(root_url)
                if is_minerva:
                    links = core._minerva_group_listing(root_url)
                    for name, u in links:
                        if self.gg_cancel.is_set():
                            break
                        found.append({
                            "name": name or core._minerva_group_name(u),
                            "url": u,
                            "selected": True,
                            "exists": (name in self.groups),
                        })
                else:
                    links = core._group_directory_listing(root_url)
                    for name, u in links:
                        if self.gg_cancel.is_set():
                            break
                        gname = name or core._group_name_for_url(u, root_url)
                        found.append({
                            "name": gname,
                            "url": u,
                            "selected": True,
                            "exists": (gname in self.groups),
                        })
                with self.lock:
                    self.gg_results = found
                    self.gg_status = (
                        f"Cancelled ({len(found)} found)"
                        if self.gg_cancel.is_set()
                        else f"Found {len(found)} source directories"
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
                        if title and not page_title:
                            page_title = title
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
                    inst0 = (d.get("instances") or [{}])[0]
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
    def start_download(self, dest_override: str = None):
        if self.dl_running:
            return
        with self.lock:
            items = [
                d["selected"] for d in self.rom_dict.values() if d.get("selected")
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
        self.dl_stats = {
            "total": len(items), "done": 0, "skipped": 0, "failed": 0,
            "bytes_done": 0, "speed_bps": 0, "eta_s": 0, "issues": [],
            "dest_dir": dest_dir,
        }
        self.emit("rgg_dl_progress", {"running": True, "stats": self.dl_stats, "slots": self.dl_slots})

        minerva_urls = [u for u in self.urls if core.is_minerva_url(u)]
        if minerva_urls:
            threading.Thread(target=self._run_minerva_aria2, args=(minerva_urls, items, dest_dir), daemon=True).start()
        else:
            threading.Thread(target=self._run_http_pool, args=(items, dest_dir), daemon=True).start()

    def toggle_pause(self):
        if not self.dl_running:
            return
        self.dl_paused = not self.dl_paused
        if self.dl_paused:
            self.dl_pause_event.clear()
        else:
            self.dl_pause_event.set()
        self.emit("rgg_dl_progress", {"running": self.dl_running, "paused": self.dl_paused, "stats": self.dl_stats})

    def stop_download(self):
        self.dl_stop_event.set()
        self.dl_pause_event.set()
        for proc in list(self._aria2_procs):
            try:
                proc.terminate()
            except Exception:
                pass
        self._log("Download stopped by user.", "WARNING")

    def _run_http_pool(self, items: list, dest_dir: str):
        parallel = max(1, min(10, int(self.settings.get("parallel", 4))))
        retries = max(1, int(self.settings.get("retries", 3)))
        verify_mode = self.settings.get("verify_mode", "Size")
        headers = core.make_headers(self.settings.get("access") or None, self.settings.get("secret") or None)
        base_url = self.urls[0].split("#", 1)[0].rstrip("/") + "/" if self.urls else ""

        all_hashes = {}
        if base_url.startswith("http"):
            try:
                all_hashes = core.fetch_file_hashes(base_url, headers)
            except Exception:
                pass

        q_items = list(items)
        q_lock = threading.Lock()
        start_time = time.time()

        def worker(slot_id: int):
            while not self.dl_stop_event.is_set():
                self.dl_pause_event.wait()
                with q_lock:
                    if not q_items:
                        break
                    it = q_items.pop(0)

                fname = it["filename"]
                url = it.get("direct_url") or (base_url + urllib.parse.quote(fname))
                dest_path = os.path.join(dest_dir, os.path.basename(fname))
                tmp_path = dest_path + ".part"

                if os.path.exists(dest_path) and verify_mode != "Overwrite":
                    with self.lock:
                        self.dl_stats["skipped"] += 1
                        self.dl_stats["done"] += 1
                    continue

                ok = False
                for attempt in range(1, retries + 1):
                    if self.dl_stop_event.is_set():
                        break
                    try:
                        if url.startswith("local://"):
                            src_p = url[len("local://"):]
                            sz = os.path.getsize(src_p)
                            self.dl_slots[str(slot_id)] = {"filename": fname, "downloaded": 0, "total": sz, "status": "copying"}
                            shutil.copy2(src_p, dest_path)
                            ok = True
                            break

                        resume_pos = os.path.getsize(tmp_path) if os.path.exists(tmp_path) else 0
                        req_h = dict(headers)
                        if resume_pos > 0:
                            req_h["Range"] = f"bytes={resume_pos}-"
                        req = urllib.request.Request(url, headers=req_h)
                        with urllib.request.urlopen(req, timeout=30) as resp:
                            cl = resp.headers.get("Content-Length")
                            total = (int(cl) + resume_pos) if cl and cl.isdigit() else core.parse_size_bytes(it.get("size", ""))
                            downloaded = resume_pos
                            mode = "ab" if resume_pos > 0 and resp.status == 206 else "wb"
                            if mode == "wb":
                                downloaded = 0
                            with open(tmp_path, mode) as fh:
                                while not self.dl_stop_event.is_set():
                                    self.dl_pause_event.wait()
                                    chunk = resp.read(core.CHUNK_SIZE)
                                    if not chunk:
                                        break
                                    fh.write(chunk)
                                    downloaded += len(chunk)
                                    elapsed = max(0.2, time.time() - start_time)
                                    self.dl_slots[str(slot_id)] = {
                                        "filename": fname,
                                        "downloaded": downloaded,
                                        "total": total,
                                        "status": "downloading",
                                    }
                                    with self.lock:
                                        self.dl_stats["bytes_done"] += len(chunk)
                                        self.dl_stats["speed_bps"] = int(self.dl_stats["bytes_done"] / elapsed)
                                    self.emit("rgg_dl_progress", {"running": True, "slots": self.dl_slots, "stats": self.dl_stats})

                        if self.dl_stop_event.is_set():
                            break
                        expected = all_hashes.get(fname, {})
                        if verify_mode == "Hash" and expected:
                            v_ok, reason = core.verify_file(tmp_path, expected)
                            if not v_ok:
                                raise IOError(f"Hash mismatch: {reason}")
                        os.replace(tmp_path, dest_path)
                        ok = True
                        break
                    except Exception as e:
                        self._log(f"[Slot {slot_id}] {fname} attempt {attempt}/{retries} failed: {e}", "WARNING")
                        time.sleep(1.0)

                if ok:
                    with self.lock:
                        self.dl_stats["done"] += 1
                    if self.on_file_completed:
                        try:
                            self.on_file_completed(dest_path)
                        except Exception as cb_err:
                            self._log(f"Post-download hook warning: {cb_err}", "WARNING")
                elif not self.dl_stop_event.is_set():
                    with self.lock:
                        self.dl_stats["failed"] += 1
                        self.dl_stats["issues"].append(f"Failed: {fname}")
                self.dl_slots.pop(str(slot_id), None)

        try:
            with ThreadPoolExecutor(max_workers=parallel) as ex:
                futs = [ex.submit(worker, i + 1) for i in range(parallel)]
                for f in as_completed(futs):
                    f.result()
        finally:
            self.dl_running = False
            self.emit("rgg_dl_progress", {"running": False, "slots": {}, "stats": self.dl_stats})

    def _run_minerva_aria2(self, minerva_urls: list, items: list, dest_dir: str):
        aria2c = core.find_aria2c()
        if not aria2c:
            self.dl_stats["issues"].append("aria2c.exe missing in data/")
            self.dl_running = False
            self.emit("rgg_dl_progress", {"running": False, "stats": self.dl_stats})
            return

        selected_names = {it["filename"] for it in items}
        temp_torrents = []
        try:
            for idx, m_url in enumerate(minerva_urls):
                if self.dl_stop_event.is_set():
                    break
                t_url = core.minerva_torrent_url(m_url)
                if not t_url:
                    continue
                req = urllib.request.Request(t_url, headers={"User-Agent": "Mozilla/5.0"})
                with urllib.request.urlopen(req, timeout=60) as r:
                    t_data = r.read()
                subset_bytes = core.make_subset_torrent(t_data, selected_names)
                t_path = os.path.join(dest_dir, f"neon_minerva_{idx}.torrent")
                with open(t_path, "wb") as f:
                    f.write(subset_bytes)
                temp_torrents.append(t_path)

                split = str(self.settings.get("aria2_split", 5))
                speed = str(self.settings.get("aria2_speed", "0"))
                cmd = [
                    aria2c, "--seed-time=0", "--summary-interval=1",
                    f"--split={split}", f"--max-overall-download-limit={speed}",
                    f"--dir={dest_dir}", t_path,
                ]
                proc = subprocess.Popen(
                    cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                    text=True, creationflags=0x08000000 if os.name == "nt" else 0,
                )
                self._aria2_procs.append(proc)
                for line in proc.stdout:
                    if self.dl_stop_event.is_set():
                        proc.terminate()
                        break
                    line = line.strip()
                    if line:
                        self._log(f"[aria2c] {line}")
                        m_pct = re.search(r"\((\d+)%\)", line)
                        if m_pct:
                            self.dl_slots["aria2c"] = {
                                "filename": os.path.basename(t_path),
                                "downloaded": int(m_pct.group(1)),
                                "total": 100,
                                "status": "torrenting",
                            }
                            self.emit("rgg_dl_progress", {"running": True, "slots": self.dl_slots, "stats": self.dl_stats})
                proc.wait()
                if proc.returncode == 0:
                    self.dl_stats["done"] = len(items)
                    if self.on_file_completed:
                        for fn in selected_names:
                            fp = os.path.join(dest_dir, os.path.basename(fn))
                            if os.path.exists(fp):
                                self.on_file_completed(fp)
        except Exception as e:
            self._log(f"aria2c error: {e}", "ERROR")
            self.dl_stats["issues"].append(str(e))
        finally:
            for tp in temp_torrents:
                try:
                    os.remove(tp)
                except Exception:
                    pass
            self._aria2_procs.clear()
            self.dl_running = False
            self.dl_slots = {}
            self.emit("rgg_dl_progress", {"running": False, "slots": {}, "stats": self.dl_stats})

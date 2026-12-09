# Neon Retro Manager — Sidecar HTTP + SSE Server
import argparse
import copy
import datetime
import json
import os
import queue
import socket
import subprocess
import sys
import threading
import time
import urllib.parse
import zipfile
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

import psutil

# Ensure project root is on sys.path
if os.environ.get("NEON_APP_ROOT"):
    BASE_DIR = os.environ["NEON_APP_ROOT"]
    BUNDLE_DIR = getattr(sys, "_MEIPASS", BASE_DIR)
elif getattr(sys, "frozen", False):
    BASE_DIR = os.path.dirname(sys.executable)
    BUNDLE_DIR = getattr(sys, "_MEIPASS", BASE_DIR)
else:
    BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    BUNDLE_DIR = BASE_DIR

if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

from engine import rgg_core as core
from engine.rgg_controller import RggSession
from engine.ftp_manager import ANDROID_ADB_PATHS, AdbManager, CONSOLE_FTP_PRESETS, FtpManager
from engine.library_manager import (
    SYSTEM_CATALOG,
    FolderOrganizer,
    collect_owned_titles,
    compute_crc32,
    compute_md5,
    scan_multi_root_library,
)
from engine.emu_config import (
    EMULATOR_PROFILES,
    apply_emulator_settings,
    build_boxshelf_sync_map,
    detect_installed_emulators,
    export_playnite_extension,
    get_cover_bytes,
    launch_rom,
    render_emulator_config_output,
    sync_retrobat_gamelists,
)

DATA_DIR = os.environ.get("NEON_DATA_DIR") or os.path.join(BASE_DIR, "data")
NEON_CONFIG_FILE = os.path.join(DATA_DIR, "neon_config.json")
ORGANIZER_HISTORY_FILE = os.path.join(DATA_DIR, "organizer_history.json")
LOG_FILE = os.path.join(DATA_DIR, "neon_retro.log")
CACHE_DIR = os.path.join(DATA_DIR, "cover_cache")
WEB_DIR = os.path.join(BASE_DIR, "web") if os.path.isdir(os.path.join(BASE_DIR, "web")) else os.path.join(BUNDLE_DIR, "web")
ASSETS_DIR = os.path.join(BASE_DIR, "assets") if os.path.isdir(os.path.join(BASE_DIR, "assets")) else os.path.join(BUNDLE_DIR, "assets")

os.makedirs(DATA_DIR, exist_ok=True)
os.makedirs(CACHE_DIR, exist_ok=True)

DEFAULT_NEON_CONFIG = {
    "retrobat_root": "",
    "playnite_root": os.path.expandvars(r"%APPDATA%\Playnite"),
    "extra_rom_roots": [],
    "custom_console_paths": {},
    "organization_mode": "link_only",
    "auto_extract_zip": True,
    "delete_zip_after_extract": False,
    "auto_sync_boxshelf": True,
    "minimize_to_tray": False,
    "theme_preset": "leakbot",
    "neon_accent": "mono",
    "theme_density": "balanced",
    "theme_radius": "6",
    "grid_zoom": 230,
    "selected_emulators": {s["id"]: s["emulator"] for s in SYSTEM_CATALOG},
}


class NeonLogger:
    def __init__(self, log_path: str, emit_cb):
        self.log_path = log_path
        self.emit_cb = emit_cb
        self.history = []
        self.active_processes = {}
        self.error_count = 0
        self.lock = threading.Lock()

    def log(self, level: str, msg: str):
        ts = datetime.datetime.now().strftime("%H:%M:%S")
        lvl = level.upper()
        entry = {"time": ts, "level": lvl, "message": str(msg)}
        line = f"[{ts}] [{lvl:<8}] {entry['message']}"
        with self.lock:
            if lvl == "ERROR":
                self.error_count += 1
            self.history.append(entry)
            if len(self.history) > 500:
                self.history = self.history[-500:]
            try:
                with open(self.log_path, "a", encoding="utf-8") as f:
                    f.write(line + "\n")
            except Exception:
                pass
        self.emit_cb("log", entry)


class EventBus:
    def __init__(self):
        self.clients = []
        self.lock = threading.Lock()

    def subscribe(self) -> queue.Queue:
        q = queue.Queue(maxsize=500)
        with self.lock:
            self.clients.append(q)
        return q

    def unsubscribe(self, q: queue.Queue):
        with self.lock:
            if q in self.clients:
                self.clients.remove(q)

    def emit(self, event: str, data: dict):
        payload = f"event: {event}\ndata: {json.dumps(data)}\n\n".encode("utf-8")
        with self.lock:
            for q in self.clients:
                try:
                    q.put_nowait(payload)
                except queue.Full:
                    try:
                        q.get_nowait()
                        q.put_nowait(payload)
                    except Exception:
                        pass


event_bus = EventBus()
logger = NeonLogger(LOG_FILE, event_bus.emit)
CONFIG_LOCK = threading.RLock()


def load_neon_config() -> dict:
    merged = copy.deepcopy(DEFAULT_NEON_CONFIG)
    if os.path.exists(NEON_CONFIG_FILE):
        try:
            with open(NEON_CONFIG_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            for k, v in data.items():
                if isinstance(v, dict) and isinstance(merged.get(k), dict):
                    merged[k].update(v)
                else:
                    merged[k] = v
            return merged
        except Exception:
            pass
    save_neon_config(merged)
    return merged


def save_neon_config(cfg: dict):
    with CONFIG_LOCK:
        with open(NEON_CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump(cfg, f, indent=4)


neon_config = load_neon_config()
library_cache = scan_multi_root_library(neon_config)
organizer = FolderOrganizer(ORGANIZER_HISTORY_FILE)
ftp_mgr = FtpManager(os.path.join(DATA_DIR, "ftp_profiles.json"), emit_cb=event_bus.emit)
adb_mgr = AdbManager(emit_cb=event_bus.emit)


def _post_download_hook(dest_path: str, progress_cb=None):
    global library_cache
    if dest_path.lower().endswith(".zip") and neon_config.get("auto_extract_zip", True) and zipfile.is_zipfile(dest_path):
        try:
            dest_dir = os.path.dirname(dest_path)
            abs_dest = os.path.abspath(dest_dir)
            with zipfile.ZipFile(dest_path, "r") as zf:
                infos = zf.infolist()
                for mem in infos:
                    tp = os.path.abspath(os.path.join(abs_dest, mem.filename))
                    if not tp.startswith(abs_dest + os.sep) and tp != abs_dest:
                        raise ValueError(f"Blocked unsafe ZIP path: {mem.filename}")
                total_uncomp = sum(max(0, m.file_size) for m in infos if not m.is_dir()) or 1
                done_uncomp = 0
                last_emit = 0.0
                if progress_cb:
                    progress_cb("Extracting ZIP", 0, os.path.basename(dest_path))
                for mem in infos:
                    tp = os.path.abspath(os.path.join(abs_dest, mem.filename))
                    if mem.is_dir():
                        os.makedirs(tp, exist_ok=True)
                        continue
                    os.makedirs(os.path.dirname(tp), exist_ok=True)
                    with zf.open(mem, "r") as src_f, open(tp, "wb") as dst_f:
                        while True:
                            buf = src_f.read(262144)
                            if not buf:
                                break
                            dst_f.write(buf)
                            done_uncomp += len(buf)
                            now = time.time()
                            if progress_cb and (now - last_emit >= 0.1 or done_uncomp >= total_uncomp):
                                last_emit = now
                                pct = min(100, round((done_uncomp / total_uncomp) * 100, 1))
                                progress_cb("Extracting ZIP", pct, os.path.basename(mem.filename) or os.path.basename(dest_path))
            if neon_config.get("delete_zip_after_extract", False):
                if progress_cb:
                    progress_cb("Deleting ZIP", 100, os.path.basename(dest_path))
                try:
                    os.remove(dest_path)
                except Exception:
                    pass
        except Exception as exc:
            logger.log("WARNING", f"ZIP extraction skipped for {os.path.basename(dest_path)}: {exc}")
    if progress_cb:
        progress_cb("Syncing Library", 100, os.path.basename(dest_path))
    library_cache = scan_multi_root_library(neon_config)
    sync_retrobat_gamelists(library_cache)
    event_bus.emit("library_updated", {"total_roms": library_cache["total_roms"], "boxshelf_sync": build_boxshelf_sync_map(neon_config)})


def _rgg_emit(event: str, data: dict):
    if event == "rgg_log":
        logger.log(data.get("level", "INFO"), data.get("message", ""))
    event_bus.emit(event, data)


rgg_session = RggSession(
    emit_cb=_rgg_emit,
    on_file_completed=_post_download_hook,
    owned_lookup_cb=lambda: collect_owned_titles(library_cache),
)


def build_full_state() -> dict:
    rb_root = neon_config.get("retrobat_root", "")
    emulators = detect_installed_emulators(rb_root)
    try:
        cpu = round(psutil.cpu_percent(interval=None))
        ram = round(psutil.virtual_memory().percent)
    except Exception:
        cpu, ram = 0, 0
    with logger.lock:
        logs_copy = list(logger.history[-250:])
        err_cnt = logger.error_count
    return {
        "config": copy.deepcopy(neon_config),
        "systems": SYSTEM_CATALOG,
        "library": library_cache,
        "emulators": emulators,
        "emulator_profiles": list(EMULATOR_PROFILES.keys()),
        "rgg": rgg_session.get_state_snapshot(),
        "ftp": {
            "presets": CONSOLE_FTP_PRESETS,
            "profiles": ftp_mgr.profiles,
            "active_job": ftp_mgr.active_job,
        },
        "logs": logs_copy,
        "telemetry": {
            "cpu": cpu,
            "ram": ram,
            "total_roms": library_cache.get("total_roms", 0),
            "retrobat_ok": os.path.isdir(rb_root),
            "error_count": err_cnt,
            "emulators_installed": sum(1 for v in emulators.values() if v.get("installed")),
        },
    }


HTTP_SERVER = None


class NeonAPIHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=WEB_DIR, **kwargs)

    def log_message(self, format, *args):
        pass

    def _send_json(self, data, status=200):
        raw = json.dumps(data).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _send_bytes(self, raw: bytes, ctype: str, status=200):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "max-age=3600")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path == "/":
            self.path = "/index.html"
            return super().do_GET()
        if parsed.path.startswith("/assets/"):
            rel = parsed.path[len("/assets/"):].lstrip("/\\")
            fp = os.path.abspath(os.path.join(ASSETS_DIR, rel))
            if fp.startswith(os.path.abspath(ASSETS_DIR)) and os.path.isfile(fp):
                ext = os.path.splitext(fp)[1].lower()
                ct = {".svg": "image/svg+xml", ".png": "image/png", ".ico": "image/x-icon", ".jpg": "image/jpeg"}.get(ext, "application/octet-stream")
                with open(fp, "rb") as f:
                    return self._send_bytes(f.read(), ct)
            return self._send_json({}, status=404)
        if parsed.path == "/api/events":
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "keep-alive")
            self.end_headers()
            q = event_bus.subscribe()
            try:
                self.wfile.write(b"event: connected\ndata: {}\n\n")
                self.wfile.flush()
                while True:
                    try:
                        chunk = q.get(timeout=15)
                        self.wfile.write(chunk)
                        self.wfile.flush()
                    except queue.Empty:
                        self.wfile.write(b": keepalive\n\n")
                        self.wfile.flush()
            except Exception:
                pass
            finally:
                event_bus.unsubscribe(q)
            return
        if parsed.path == "/api/state":
            return self._send_json(build_full_state())
        if parsed.path == "/api/rgg/state":
            return self._send_json(rgg_session.get_state_snapshot())
        if parsed.path == "/api/rgg/direct-presets":
            return self._send_json({
                "ok": True,
                "lolroms": core.LOLROMS_PRESETS,
                "myrient": core.LOLROMS_PRESETS,
                "minerva": core.MINERVA_PRESETS,
                "vimm_systems": core.VIMM_SYSTEMS,
            })
        if parsed.path == "/api/adb/devices":
            res = adb_mgr.list_devices()
            return self._send_json({"ok": True, **res, "paths": ANDROID_ADB_PATHS, "active_job": adb_mgr.active_job})
        if parsed.path == "/api/boxshelf/sync_map":
            return self._send_json(build_boxshelf_sync_map(neon_config))
        if parsed.path == "/api/cover":
            qs = urllib.parse.parse_qs(parsed.query)
            raw = get_cover_bytes(
                CACHE_DIR,
                qs.get("title", [""])[0],
                qs.get("sys_id", [""])[0],
                qs.get("url", [""])[0],
            )
            return self._send_bytes(raw, "image/png")
        return super().do_GET()

    def do_POST(self):
        global neon_config, library_cache
        parsed = urllib.parse.urlparse(self.path)
        length = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(length).decode("utf-8")) if length > 0 else {}
        path = parsed.path

        try:
            # ── Appearance & General Config ──────────────────────────────────
            if path == "/api/config/save":
                for k, v in body.items():
                    if k in neon_config:
                        neon_config[k] = v
                save_neon_config(neon_config)
                if any(k in body for k in ("retrobat_root", "extra_rom_roots", "custom_console_paths", "selected_emulators")):
                    library_cache = scan_multi_root_library(neon_config)
                    event_bus.emit("library_updated", {"total_roms": library_cache["total_roms"], "boxshelf_sync": build_boxshelf_sync_map(neon_config)})
                return self._send_json({"ok": True, "config": neon_config})

            # ── RomGoGetter Endpoints ────────────────────────────────────────
            if path == "/api/rgg/settings":
                rgg_session.update_settings(body)
                return self._send_json({"ok": True})
            if path == "/api/rgg/group/save":
                rgg_session.save_group(body.get("name", ""), body.get("urls", []))
                return self._send_json({"ok": True, "groups": rgg_session.groups})
            if path == "/api/rgg/group/delete":
                rgg_session.delete_group(body.get("name", ""))
                return self._send_json({"ok": True, "groups": rgg_session.groups})
            if path == "/api/rgg/dat_group/save":
                rgg_session.save_dat_group(body.get("name", ""), body.get("urls", []))
                return self._send_json({"ok": True, "dat_groups": rgg_session.dat_groups})
            if path == "/api/rgg/dat_group/delete":
                rgg_session.delete_dat_group(body.get("name", ""))
                return self._send_json({"ok": True, "dat_groups": rgg_session.dat_groups})
            if path == "/api/rgg/gg/scan":
                rgg_session.start_group_scan(body.get("provider", "LoLRoms"), body.get("root_url", ""))
                return self._send_json({"ok": True})
            if path == "/api/rgg/gg/cancel":
                rgg_session.cancel_group_scan()
                return self._send_json({"ok": True})
            if path == "/api/rgg/gg/save_selected":
                items = body.get("items") or []
                saved = 0
                for it in items:
                    if it.get("selected") and it.get("name") and it.get("url"):
                        rgg_session.save_group(it["name"], [it["url"]])
                        saved += 1
                return self._send_json({"ok": True, "saved": saved, "groups": rgg_session.groups})
            if path == "/api/rgg/health":
                return self._send_json({"ok": True, "results": rgg_session.health_check(body.get("urls", []))})
            if path == "/api/rgg/direct-search":
                provider = (body.get("provider") or "archive").strip().lower()
                query = (body.get("query") or "").strip()
                system = (body.get("system") or "PS2").strip()
                if not query:
                    return self._send_json({"ok": False, "error": "Enter a search query"}, 400)
                if provider == "vimm":
                    results = core.search_vimm_vault(system, query)
                else:
                    results = core.search_archive_org(query)
                return self._send_json({"ok": True, "results": results})
            if path == "/api/rgg/analyze":
                rgg_session.start_analysis(body)
                return self._send_json({"ok": True})
            if path == "/api/rgg/reset":
                rgg_session.soft_reset()
                return self._send_json({"ok": True})
            if path == "/api/rgg/select":
                rgg_session.apply_selection(body.get("mode"), body.get("region"), body.get("language"))
                return self._send_json({"ok": True, "state": rgg_session.get_state_snapshot()})
            if path == "/api/rgg/toggle_rows":
                rgg_session.toggle_rows(body.get("keys", []), bool(body.get("selected", True)))
                return self._send_json({"ok": True, "summary": rgg_session.summary})
            if path == "/api/rgg/dat/apply":
                res = rgg_session.apply_dat_xml(body.get("path", ""))
                return self._send_json({"ok": True, **res})
            if path == "/api/rgg/dat/export":
                xml_str = rgg_session.export_dat_xml(body.get("scope", "selected"))
                out_path = body.get("path", "")
                if out_path:
                    with open(out_path, "w", encoding="utf-8") as f:
                        f.write(xml_str)
                return self._send_json({"ok": True, "xml": xml_str})
            if path == "/api/rgg/top_n":
                res = rgg_session.fetch_top_n(
                    body.get("source", "IGDB"),
                    body.get("platform", ""),
                    int(body.get("top_n", 50)),
                    float(body.get("max_size_gb", 0)),
                )
                return self._send_json({"ok": True, **res})
            if path == "/api/rgg/compat/fetch":
                rgg_session.start_compat_fetch(body.get("emulator", ""))
                return self._send_json({"ok": True})
            if path == "/api/rgg/compat/threshold":
                rgg_session.apply_compat_threshold(int(body.get("max_rank", 1)))
                return self._send_json({"ok": True, "summary": rgg_session.summary})
            if path == "/api/rgg/download/start":
                rgg_session.start_download(body.get("dest_dir"))
                return self._send_json({"ok": True})
            if path == "/api/rgg/download/pause":
                rgg_session.toggle_pause()
                return self._send_json({"ok": True, "paused": rgg_session.dl_paused})
            if path == "/api/rgg/download/stop":
                rgg_session.stop_download()
                return self._send_json({"ok": True})
            if path == "/api/rgg/download/open_dest":
                dest_dir = rgg_session.get_dest_dir()
                os.makedirs(dest_dir, exist_ok=True)
                if sys.platform == "win32":
                    os.startfile(dest_dir)
                return self._send_json({"ok": True, "path": dest_dir})

            # ── Library, Organizer & Emulators ───────────────────────────────
            if path == "/api/library/rescan":
                library_cache = scan_multi_root_library(neon_config)
                event_bus.emit("library_updated", {"total_roms": library_cache["total_roms"], "boxshelf_sync": build_boxshelf_sync_map(neon_config)})
                return self._send_json({"ok": True, "total_roms": library_cache["total_roms"]})
            if path == "/api/library/hash":
                fp = body.get("path", "")
                algo = body.get("algo", "crc32")
                if not os.path.isfile(fp):
                    return self._send_json({"ok": False, "error": "File not found"}, status=404)
                val = compute_md5(fp) if algo == "md5" else compute_crc32(fp)
                return self._send_json({"ok": True, "algo": algo, "hash": val})
            if path == "/api/library/launch":
                msg = launch_rom(neon_config, body.get("sys_id", ""), body.get("path", ""))
                return self._send_json({"ok": True, "message": msg})
            if path == "/api/library/open_folder":
                fp = body.get("path", "")
                target = os.path.dirname(fp) if os.path.isfile(fp) else fp
                if target and os.path.exists(target) and sys.platform == "win32":
                    os.startfile(target)
                return self._send_json({"ok": True})
            if path == "/api/retrobat/launch":
                rb_root = neon_config.get("retrobat_root", "")
                if not rb_root:
                    return self._send_json({"ok": False, "error": "Set your RetroBat folder in Folder Organizer first."}, status=400)
                rb_exe = os.path.join(rb_root, "retrobat.exe")
                if os.path.isfile(rb_exe):
                    subprocess.Popen([rb_exe], cwd=rb_root, creationflags=0)
                    return self._send_json({"ok": True})
                return self._send_json({"ok": False, "error": f"retrobat.exe not found in {rb_root}"})
            if path == "/api/retrobat/sync_gamelists":
                cnt = sync_retrobat_gamelists(library_cache)
                return self._send_json({"ok": True, "added": cnt})
            if path == "/api/playnite/install":
                rb_root = body.get("retrobat_root") or neon_config.get("retrobat_root", "")
                if not rb_root:
                    return self._send_json({"ok": False, "error": "Set your RetroBat folder in Folder Organizer first."}, status=400)
                ext_dir = export_playnite_extension(
                    body.get("playnite_root") or neon_config.get("playnite_root", ""),
                    rb_root,
                )
                return self._send_json({"ok": True, "path": ext_dir})
            if path == "/api/emu/preview":
                rb_root = neon_config.get("retrobat_root", "")
                if not rb_root:
                    return self._send_json({"ok": False, "error": "Set your RetroBat folder in Folder Organizer first."}, status=400)
                prof = {
                    "config_format": body.get("config_format", "ini"),
                    "config_rel_path": body.get("config_rel_path", ""),
                    "recommended_settings": body.get("recommended_settings", {}),
                }
                t, fmt, ex, prev = render_emulator_config_output(rb_root, prof)
                return self._send_json({"ok": True, "target_path": t, "format": fmt, "exists": ex, "preview": prev})
            if path == "/api/emu/apply":
                rb_root = neon_config.get("retrobat_root", "")
                if not rb_root:
                    return self._send_json({"ok": False, "error": "Set your RetroBat folder in Folder Organizer first."}, status=400)
                prof = {
                    "config_format": body.get("config_format", "ini"),
                    "config_rel_path": body.get("config_rel_path", ""),
                    "recommended_settings": body.get("recommended_settings", {}),
                }
                written = apply_emulator_settings(rb_root, prof)
                return self._send_json({"ok": True, "target_path": written})
            if path == "/api/organize/preview":
                rb_root = neon_config.get("retrobat_root", "")
                extra_roots = neon_config.get("extra_rom_roots") or []
                target_root = (
                    body.get("target_root")
                    or (os.path.join(rb_root, "roms") if rb_root else "")
                    or (extra_roots[0] if extra_roots else "")
                )
                if not target_root and not neon_config.get("custom_console_paths"):
                    raise ValueError("Set your RetroBat folder or add an Extra ROM Root in Folder Organizer first.")
                plan = organizer.preview_plan(
                    body.get("source_dirs", []),
                    target_root,
                    body.get("action", "move"),
                    bool(body.get("extract_zips", True)),
                    bool(body.get("dedup_1g1r", False)),
                    neon_config,
                )
                return self._send_json({"ok": True, "plan": plan})
            if path == "/api/organize/execute":
                res = organizer.execute_plan(body.get("plan_id", ""), body.get("items"))
                library_cache = scan_multi_root_library(neon_config)
                sync_retrobat_gamelists(library_cache)
                event_bus.emit("library_updated", {"total_roms": library_cache["total_roms"], "boxshelf_sync": build_boxshelf_sync_map(neon_config)})
                return self._send_json({"ok": True, **res})
            if path == "/api/organize/undo":
                res = organizer.undo_last()
                library_cache = scan_multi_root_library(neon_config)
                event_bus.emit("library_updated", {"total_roms": library_cache["total_roms"], "boxshelf_sync": build_boxshelf_sync_map(neon_config)})
                return self._send_json({"ok": True, **res})
            if path == "/api/logs/clear":
                with logger.lock:
                    logger.history.clear()
                    logger.error_count = 0
                return self._send_json({"ok": True})

            # ── Console FTP Endpoints ────────────────────────────────────────
            if path == "/api/ftp/list":
                res = ftp_mgr.list_dir(
                    body.get("host", ""), int(body.get("port") or 21),
                    body.get("user", "anonymous"), body.get("password", ""),
                    body.get("remote_path", "/"),
                )
                return self._send_json({"ok": True, **res})
            if path == "/api/ftp/mkdir":
                ftp_mgr.mkdir(
                    body.get("host", ""), int(body.get("port") or 21),
                    body.get("user", "anonymous"), body.get("password", ""),
                    body.get("remote_path", ""),
                )
                return self._send_json({"ok": True})
            if path == "/api/ftp/delete":
                ftp_mgr.delete_file(
                    body.get("host", ""), int(body.get("port") or 21),
                    body.get("user", "anonymous"), body.get("password", ""),
                    body.get("remote_path", ""), bool(body.get("is_dir", False)),
                )
                return self._send_json({"ok": True})
            if path == "/api/ftp/upload":
                jid = ftp_mgr.start_upload(
                    body.get("host", ""), int(body.get("port") or 21),
                    body.get("user", "anonymous"), body.get("password", ""),
                    body.get("local_paths", []), body.get("remote_dir", "/"),
                )
                return self._send_json({"ok": True, "job_id": jid})
            if path == "/api/ftp/download":
                jid = ftp_mgr.start_download(
                    body.get("host", ""), int(body.get("port") or 21),
                    body.get("user", "anonymous"), body.get("password", ""),
                    body.get("remote_file", ""), body.get("local_dir", ""),
                    int(body.get("size", 0)),
                )
                return self._send_json({"ok": True, "job_id": jid})
            if path == "/api/ftp/cancel":
                ftp_mgr.cancel_transfer()
                return self._send_json({"ok": True})
            if path == "/api/ftp/profile/save":
                profs = ftp_mgr.save_profile(body)
                return self._send_json({"ok": True, "profiles": profs})
            if path == "/api/ftp/profile/delete":
                profs = ftp_mgr.delete_profile(body.get("name", ""))
                return self._send_json({"ok": True, "profiles": profs})
            if path == "/api/adb/list":
                res = adb_mgr.list_dir(body.get("serial", ""), body.get("path", "/sdcard/ROMs"))
                return self._send_json({"ok": True, **res})
            if path == "/api/adb/mkdir":
                adb_mgr.mkdir(body.get("serial", ""), body.get("path", ""))
                return self._send_json({"ok": True})
            if path == "/api/adb/delete":
                adb_mgr.delete(body.get("serial", ""), body.get("path", ""))
                return self._send_json({"ok": True})
            if path == "/api/adb/push":
                jid = adb_mgr.push_files(body.get("serial", ""), body.get("local_paths", []), body.get("remote_dir", "/sdcard/ROMs"))
                return self._send_json({"ok": True, "job_id": jid})
            if path == "/api/adb/pull":
                jid = adb_mgr.pull_file(body.get("serial", ""), body.get("remote_file", ""), body.get("local_dir", ""), int(body.get("size", 0)))
                return self._send_json({"ok": True, "job_id": jid})
            if path == "/api/adb/cancel":
                adb_mgr.cancel_transfer()
                return self._send_json({"ok": True})
            if path == "/api/logs/open":
                if os.path.exists(LOG_FILE) and sys.platform == "win32":
                    subprocess.Popen(["notepad.exe", LOG_FILE], creationflags=0)
                return self._send_json({"ok": True})
            if path == "/api/shutdown":
                rgg_session.stop_download()
                threading.Timer(0.1, lambda: os._exit(0)).start()
                return self._send_json({"ok": True})
        except Exception as e:
            logger.log("ERROR", f"API {path}: {e}")
            return self._send_json({"ok": False, "error": str(e)}, status=400)

        return self._send_json({"ok": False, "error": f"Unknown endpoint: {path}"}, status=404)


def main():
    global HTTP_SERVER
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=0)
    args = parser.parse_args()

    HTTP_SERVER = ThreadingHTTPServer(("127.0.0.1", args.port), NeonAPIHandler)
    actual_port = HTTP_SERVER.server_address[1]
    print(f'NEON_ENGINE_READY {json.dumps({"port": actual_port})}', flush=True)
    logger.log("INFO", f"Neon Retro Engine ready on http://127.0.0.1:{actual_port}")
    try:
        HTTP_SERVER.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()

# Neon Retro Manager — Unified Multi-Root Library & Dual-Mode Organizer
import hashlib
import json
import os
import re
import shutil
import uuid
import zipfile
import zlib
from collections import defaultdict

from engine import rgg_core as core

# Unified 24+ Console Registry mapping RetroBat <-> Boxshelf <-> Playnite
SYSTEM_CATALOG = [
    {"id": "psx", "name": "PlayStation 1", "boxshelf_id": "ps1", "playnite": "Sony PlayStation", "exts": [".cue", ".chd", ".pbp", ".iso", ".bin", ".zip"], "emulator": "DuckStation", "candidates": ["DuckStation", "RetroArch"]},
    {"id": "ps2", "name": "PlayStation 2", "boxshelf_id": "ps2", "playnite": "Sony PlayStation 2", "exts": [".iso", ".chd", ".cso", ".gz", ".bin", ".zip"], "emulator": "PCSX2", "candidates": ["PCSX2"]},
    {"id": "ps3", "name": "PlayStation 3", "boxshelf_id": "ps3", "playnite": "Sony PlayStation 3", "exts": [".iso", ".pkg", ".bin", ".sfb", ".zip"], "emulator": "RPCS3", "candidates": ["RPCS3"]},
    {"id": "ps4", "name": "PlayStation 4", "boxshelf_id": "ps4", "playnite": "Sony PlayStation 4", "exts": [".pkg", ".bin"], "emulator": "ShadPS4", "candidates": ["ShadPS4"]},
    {"id": "psp", "name": "PSP", "boxshelf_id": "psp", "playnite": "Sony PSP", "exts": [".iso", ".cso", ".chd", ".pbp", ".zip"], "emulator": "PPSSPP", "candidates": ["PPSSPP"]},
    {"id": "psvita", "name": "PS Vita", "boxshelf_id": "vita", "playnite": "Sony PlayStation Vita", "exts": [".vpk", ".zip"], "emulator": "Vita3K", "candidates": ["Vita3K"]},
    {"id": "xbox", "name": "Xbox", "boxshelf_id": "xbox", "playnite": "Microsoft Xbox", "exts": [".iso", ".xiso", ".zip"], "emulator": "xemu", "candidates": ["xemu"]},
    {"id": "xbox360", "name": "Xbox 360", "boxshelf_id": "x360", "playnite": "Microsoft Xbox 360", "exts": [".iso", ".xex", ".god", ".zar", ".zip"], "emulator": "Xenia Canary", "candidates": ["Xenia Canary", "Xenia"]},
    {"id": "nes", "name": "NES", "boxshelf_id": "nes", "playnite": "Nintendo Entertainment System", "exts": [".nes", ".fds", ".unf", ".zip", ".7z"], "emulator": "Mesen", "candidates": ["Mesen", "RetroArch"]},
    {"id": "snes", "name": "Super Nintendo", "boxshelf_id": "snes", "playnite": "Super Nintendo Entertainment System", "exts": [".sfc", ".smc", ".zip", ".7z"], "emulator": "Snes9x", "candidates": ["Snes9x", "RetroArch"]},
    {"id": "n64", "name": "Nintendo 64", "boxshelf_id": "n64", "playnite": "Nintendo 64", "exts": [".z64", ".n64", ".v64", ".zip"], "emulator": "RMG / Mupen64Plus", "candidates": ["RMG / Mupen64Plus", "RetroArch"]},
    {"id": "gamecube", "name": "GameCube", "boxshelf_id": "gc", "playnite": "Nintendo GameCube", "exts": [".rvz", ".iso", ".gcm", ".ciso", ".gcz", ".zip"], "emulator": "Dolphin", "candidates": ["Dolphin"]},
    {"id": "wii", "name": "Wii", "boxshelf_id": "wii", "playnite": "Nintendo Wii", "exts": [".rvz", ".iso", ".wbfs", ".wia", ".ciso", ".zip"], "emulator": "Dolphin", "candidates": ["Dolphin"]},
    {"id": "wiiu", "name": "Wii U", "boxshelf_id": "wiiu", "playnite": "Nintendo Wii U", "exts": [".wua", ".wud", ".wux", ".rpx", ".tmd", ".zip"], "emulator": "Cemu", "candidates": ["Cemu"]},
    {"id": "switch", "name": "Nintendo Switch", "boxshelf_id": "sw", "playnite": "Nintendo Switch", "exts": [".nsp", ".xci", ".nsz", ".nro", ".zip"], "emulator": "Ryujinx", "candidates": ["Ryujinx", "Eden / Yuzu"]},
    {"id": "gb", "name": "Game Boy", "boxshelf_id": "gb", "playnite": "Nintendo Game Boy", "exts": [".gb", ".zip", ".7z"], "emulator": "RetroArch", "candidates": ["RetroArch", "Mesen"]},
    {"id": "gbc", "name": "Game Boy Color", "boxshelf_id": "gbc", "playnite": "Nintendo Game Boy Color", "exts": [".gbc", ".zip", ".7z"], "emulator": "RetroArch", "candidates": ["RetroArch", "Mesen"]},
    {"id": "gba", "name": "Game Boy Advance", "boxshelf_id": "gba", "playnite": "Nintendo Game Boy Advance", "exts": [".gba", ".zip", ".7z"], "emulator": "RetroArch", "candidates": ["RetroArch"]},
    {"id": "nds", "name": "Nintendo DS", "boxshelf_id": "nds", "playnite": "Nintendo DS", "exts": [".nds", ".dsi", ".zip", ".7z"], "emulator": "RetroArch", "candidates": ["RetroArch"]},
    {"id": "3ds", "name": "Nintendo 3DS", "boxshelf_id": "3ds", "playnite": "Nintendo 3DS", "exts": [".3ds", ".cci", ".cia", ".cxi", ".zip"], "emulator": "Azahar", "candidates": ["Azahar"]},
    {"id": "dreamcast", "name": "Dreamcast", "boxshelf_id": "dc", "playnite": "Sega Dreamcast", "exts": [".chd", ".cdi", ".gdi", ".cue", ".zip"], "emulator": "Flycast", "candidates": ["Flycast", "RetroArch"]},
    {"id": "megadrive", "name": "Mega Drive / Genesis", "boxshelf_id": "md", "playnite": "Sega Genesis", "exts": [".md", ".gen", ".bin", ".smd", ".zip", ".7z"], "emulator": "RetroArch", "candidates": ["RetroArch"]},
    {"id": "mastersystem", "name": "Master System", "boxshelf_id": "sms", "playnite": "Sega Master System", "exts": [".sms", ".zip", ".7z"], "emulator": "RetroArch", "candidates": ["RetroArch"]},
    {"id": "gamegear", "name": "Game Gear", "boxshelf_id": "gg", "playnite": "Sega Game Gear", "exts": [".gg", ".zip", ".7z"], "emulator": "RetroArch", "candidates": ["RetroArch"]},
    {"id": "saturn", "name": "Sega Saturn", "boxshelf_id": "saturn", "playnite": "Sega Saturn", "exts": [".chd", ".cue", ".iso", ".zip"], "emulator": "RetroArch", "candidates": ["RetroArch"]},
]

SYSTEM_BY_ID = {s["id"]: s for s in SYSTEM_CATALOG}

EXT_UNIQUE_HINTS = {
    ".nes": "nes", ".fds": "nes", ".sfc": "snes", ".smc": "snes",
    ".z64": "n64", ".n64": "n64", ".v64": "n64",
    ".gb": "gb", ".gbc": "gbc", ".gba": "gba", ".nds": "nds",
    ".3ds": "3ds", ".cci": "3ds", ".cia": "3ds",
    ".wbfs": "wii", ".wua": "wiiu", ".wud": "wiiu", ".wux": "wiiu", ".rpx": "wiiu",
    ".nsp": "switch", ".xci": "switch", ".nsz": "switch",
    ".xex": "xbox360", ".god": "xbox360", ".zar": "xbox360",
    ".vpk": "psvita", ".sms": "mastersystem", ".gg": "gamegear",
    ".md": "megadrive", ".gen": "megadrive", ".gdi": "dreamcast", ".cdi": "dreamcast",
}

SERIAL_HINTS = [
    (re.compile(r"\b(BLUS|BLES|BLJM|BCUS|BCES|NPUB|NPEB|NPJA)\d{5}\b", re.I), "ps3"),
    (re.compile(r"\b(SLUS|SLES|SCUS|SCES|SLPM|SLPS)[-_]?\d{5}\b", re.I), "ps2"),
    (re.compile(r"\b(CUSA|PPSA)\d{5}\b", re.I), "ps4"),
    (re.compile(r"\b(ULUS|ULES|UCUS|UCES|NPJH|NPUH)\d{5}\b", re.I), "psp"),
]

FOLDER_ALIASES = {
    "ps1": "psx", "playstation": "psx", "psx": "psx",
    "ps2": "ps2", "playstation 2": "ps2",
    "ps3": "ps3", "playstation 3": "ps3",
    "ps4": "ps4", "playstation 4": "ps4",
    "psp": "psp", "vita": "psvita", "psvita": "psvita",
    "xbox": "xbox", "xbox360": "xbox360", "x360": "xbox360", "xbox 360": "xbox360",
    "nes": "nes", "snes": "snes", "n64": "n64",
    "gc": "gamecube", "gcn": "gamecube", "gamecube": "gamecube",
    "wii": "wii", "wiiu": "wiiu", "wii u": "wiiu",
    "switch": "switch", "sw": "switch", "nsw": "switch",
    "gb": "gb", "gbc": "gbc", "gba": "gba", "nds": "nds", "3ds": "3ds",
    "dc": "dreamcast", "dreamcast": "dreamcast",
    "md": "megadrive", "megadrive": "megadrive", "genesis": "megadrive",
    "sms": "mastersystem", "mastersystem": "mastersystem",
    "gg": "gamegear", "gamegear": "gamegear", "saturn": "saturn",
}


def fmt_size(num_bytes: int) -> str:
    if num_bytes >= 1024 ** 3:
        return f"{num_bytes / (1024 ** 3):.2f} GB"
    if num_bytes >= 1024 ** 2:
        return f"{num_bytes / (1024 ** 2):.1f} MB"
    return f"{max(1, num_bytes // 1024)} KB"


def compute_crc32(filepath: str) -> str:
    crc = 0
    with open(filepath, "rb") as f:
        while chunk := f.read(65536):
            crc = zlib.crc32(chunk, crc)
    return f"{crc & 0xFFFFFFFF:08X}"


def compute_md5(filepath: str) -> str:
    h = hashlib.md5()
    with open(filepath, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest().lower()


_BOXSHELF_CFG_CACHE = {"path": "", "mtime": 0.0, "systems": {}}
_SKIP_SCAN_DIRS = {
    "update", "dlc", "images", "videos", "manuals", "covers", "media", "boxart",
    "bios", "ps2_bios", "ps2-bios-usa", "saves", "memcards", "cheats", "screenshots", "system",
}
_SKIP_UTILITY_RE = re.compile(r"(?:^|[_\-\s])bios(?:[_\-\s.]|$)|coverdl", re.I)


def _load_boxshelf_rom_dirs(sys_id: str) -> list:
    bs_id = SYSTEM_BY_ID.get(sys_id, {}).get("boxshelf_id")
    data_dir = os.environ.get("NEON_DATA_DIR") or ""
    if not bs_id or not data_dir:
        return []
    cfg_path = os.path.join(data_dir, "boxshelf", "config.json")
    if not os.path.isfile(cfg_path):
        return []
    try:
        mt = os.path.getmtime(cfg_path)
        if _BOXSHELF_CFG_CACHE["path"] != cfg_path or _BOXSHELF_CFG_CACHE["mtime"] != mt:
            with open(cfg_path, "r", encoding="utf-8") as f:
                raw = json.load(f)
            _BOXSHELF_CFG_CACHE["path"] = cfg_path
            _BOXSHELF_CFG_CACHE["mtime"] = mt
            _BOXSHELF_CFG_CACHE["systems"] = raw.get("systems") or {}
        sys_cfg = _BOXSHELF_CFG_CACHE["systems"].get(bs_id) or {}
        return [d for d in (sys_cfg.get("romDirs") or []) if d]
    except Exception:
        return []


def get_system_rom_dirs(config: dict, sys_id: str) -> list:
    dirs = []
    overrides = config.get("custom_console_paths", {})
    if overrides.get(sys_id):
        dirs.append(overrides[sys_id])
    rb_root = config.get("retrobat_root", "")
    if rb_root:
        dirs.append(os.path.join(rb_root, "roms", sys_id))
    for extra in config.get("extra_rom_roots", []):
        if extra:
            dirs.append(os.path.join(extra, sys_id))
    dirs.extend(_load_boxshelf_rom_dirs(sys_id))
    # Deduplicate preserving order
    seen = set()
    out = []
    for d in dirs:
        norm = os.path.normcase(os.path.abspath(d))
        if norm not in seen:
            seen.add(norm)
            out.append(d)
    return out


def scan_multi_root_library(config: dict) -> dict:
    """Scans RetroBat + extra_rom_roots + custom_console_paths + Boxshelf romDirs recursively (depth <= 3)."""
    result = {}
    total_roms = 0
    for sys_def in SYSTEM_CATALOG:
        sid = sys_def["id"]
        exts = tuple(sys_def["exts"])
        rom_dirs = get_system_rom_dirs(config, sid)
        roms = []
        updates = []
        dlcs = []
        seen_paths = set()

        for rdir in rom_dirs:
            if not os.path.isdir(rdir):
                continue
            rdir_abs = os.path.abspath(rdir)
            for sub_name, target_list in (("update", updates), ("dlc", dlcs)):
                sub_p = os.path.join(rdir_abs, sub_name)
                if os.path.isdir(sub_p):
                    try:
                        target_list.extend(os.listdir(sub_p))
                    except OSError:
                        pass

            for cur_root, dirnames, filenames in os.walk(rdir_abs):
                rel = os.path.relpath(cur_root, rdir_abs)
                depth = 0 if rel == "." else len(rel.split(os.sep))
                if depth >= 3:
                    dirnames[:] = []
                else:
                    kept_dirs = []
                    for dname in sorted(dirnames):
                        dlow = dname.lower()
                        if dlow in _SKIP_SCAN_DIRS or dlow.startswith(("thread_", ".")):
                            continue
                        full_d = os.path.join(cur_root, dname)
                        norm_d = os.path.normcase(os.path.abspath(full_d))
                        is_ps3_dir = os.path.isdir(os.path.join(full_d, "PS3_GAME"))
                        is_360_dir = os.path.isfile(os.path.join(full_d, "default.xex"))
                        is_wiiu_dir = os.path.isdir(os.path.join(full_d, "code"))
                        is_ps4_dir = os.path.isfile(os.path.join(full_d, "eboot.bin"))
                        if is_ps3_dir or is_360_dir or is_wiiu_dir or is_ps4_dir:
                            if norm_d not in seen_paths:
                                seen_paths.add(norm_d)
                                roms.append({
                                    "name": dname,
                                    "title": re.sub(r"\s*\([^)]*\)", "", dname).strip(),
                                    "path": full_d,
                                    "dir": rdir_abs,
                                    "size": 0,
                                    "size_label": "Folder",
                                    "is_folder": True,
                                })
                            continue
                        kept_dirs.append(dname)
                    dirnames[:] = kept_dirs

                cue_stems = {os.path.splitext(f)[0].lower() for f in filenames if f.lower().endswith(".cue")}
                for fname in sorted(filenames):
                    low = fname.lower()
                    if not low.endswith(exts):
                        continue
                    if low.endswith((".zip", ".7z")) and _SKIP_UTILITY_RE.search(fname):
                        continue
                    if low.endswith(".bin") and any(low.startswith(st) for st in cue_stems):
                        continue
                    full_p = os.path.join(cur_root, fname)
                    norm_p = os.path.normcase(os.path.abspath(full_p))
                    if norm_p in seen_paths or not os.path.isfile(full_p):
                        continue
                    seen_paths.add(norm_p)
                    try:
                        sz = os.path.getsize(full_p)
                    except OSError:
                        sz = 0
                    roms.append({
                        "name": fname,
                        "title": re.sub(r"\s*\([^)]*\)", "", os.path.splitext(fname)[0]).strip(),
                        "path": full_p,
                        "dir": rdir_abs,
                        "size": sz,
                        "size_label": fmt_size(sz),
                        "is_folder": False,
                    })

        total_roms += len(roms)
        result[sid] = {
            "id": sid,
            "name": sys_def["name"],
            "boxshelf_id": sys_def["boxshelf_id"],
            "rom_dirs": rom_dirs,
            "roms": roms,
            "updates": updates,
            "dlcs": dlcs,
        }

    return {"systems": result, "total_roms": total_roms}


def collect_owned_titles(library_scan: dict) -> list:
    titles = []
    for sys_data in (library_scan.get("systems") or {}).values():
        for r in sys_data.get("roms", []):
            if r.get("title"):
                titles.append(r["title"])
    return titles


# =====================================================================
# DUAL-MODE FOLDER ORGANIZER (DRY-RUN PREVIEW + EXECUTE + UNDO)
# =====================================================================
def classify_rom_file(filepath: str) -> str:
    """Returns predicted system id or 'ambiguous'."""
    name = os.path.basename(filepath)
    ext = os.path.splitext(name)[1].lower()
    if ext in EXT_UNIQUE_HINTS:
        return EXT_UNIQUE_HINTS[ext]
    for pat, sid in SERIAL_HINTS:
        if pat.search(name):
            return sid
    parent = os.path.basename(os.path.dirname(filepath)).lower().strip()
    if parent in FOLDER_ALIASES:
        return FOLDER_ALIASES[parent]
    return "ambiguous"


class FolderOrganizer:
    def __init__(self, history_path: str):
        self.history_path = history_path
        self.pending_plans = {}

    def preview_plan(
        self,
        source_dirs: list,
        target_root: str,
        action: str = "move",
        extract_zips: bool = True,
        dedup_1g1r: bool = False,
        config: dict = None,
    ) -> dict:
        plan_id = str(uuid.uuid4())[:8]
        items = []
        seen_target_names = set()
        candidates = []

        for sdir in source_dirs or []:
            if not sdir or not os.path.isdir(sdir):
                continue
            for root_d, _, files in os.walk(sdir):
                for fn in files:
                    ext = os.path.splitext(fn)[1].lower()
                    if ext in core.NON_GAME_EXTS or ext == ".part":
                        continue
                    fp = os.path.join(root_d, fn)
                    sys_id = classify_rom_file(fp)
                    try:
                        sz = os.path.getsize(fp)
                    except OSError:
                        sz = 0
                    candidates.append({
                        "src": fp,
                        "filename": fn,
                        "ext": ext,
                        "size": sz,
                        "size_label": fmt_size(sz),
                        "system_id": sys_id,
                    })

        # Optional 1G1R deduplication within ambiguous/grouped titles per system
        keep_set = None
        if dedup_1g1r:
            by_sys_title = defaultdict(list)
            for c in candidates:
                parsed = core.parse_rom_filename(c["filename"])
                parsed["_src"] = c["src"]
                by_sys_title[(c["system_id"], parsed["title"])].append(parsed)
            keep_set = set()
            for _, insts in by_sys_title.items():
                best = core.select_best(insts)
                if best:
                    keep_set.add(best["_src"])

        for c in candidates:
            sid = c["system_id"]
            if sid == "ambiguous":
                items.append({
                    **c,
                    "dest": "",
                    "status": "ambiguous",
                    "approved": False,
                    "reason": "Could not auto-detect console — pick console manually",
                })
                continue

            dirs = get_system_rom_dirs(config, sid) if config else []
            dest_dir = dirs[0] if dirs else (os.path.join(target_root, sid) if target_root else "")
            if not dest_dir:
                raise ValueError("No destination ROM root configured. Set your RetroBat folder or add an Extra ROM Root first.")
            dest_path = os.path.join(dest_dir, c["filename"])
            norm_dest = os.path.normcase(os.path.abspath(dest_path))

            if os.path.normcase(os.path.abspath(c["src"])) == norm_dest:
                continue

            is_dup = os.path.exists(dest_path) or norm_dest in seen_target_names
            if keep_set is not None and c["src"] not in keep_set:
                items.append({
                    **c,
                    "dest": dest_path,
                    "status": "skip_1g1r",
                    "approved": False,
                    "reason": "Skipped by 1G1R (better variant selected)",
                })
            elif is_dup:
                items.append({
                    **c,
                    "dest": dest_path,
                    "status": "duplicate",
                    "approved": False,
                    "reason": "Already exists in target folder",
                })
            else:
                seen_target_names.add(norm_dest)
                op = "extract" if (extract_zips and c["ext"] == ".zip") else action
                items.append({
                    **c,
                    "dest": dest_path,
                    "status": op,
                    "approved": True,
                    "reason": f"Ready to {op}",
                })

        plan = {
            "plan_id": plan_id,
            "action": action,
            "target_root": target_root,
            "items": items,
            "summary": {
                "total": len(items),
                "ready": sum(1 for i in items if i["approved"]),
                "duplicates": sum(1 for i in items if i["status"] == "duplicate"),
                "ambiguous": sum(1 for i in items if i["status"] == "ambiguous"),
                "total_bytes": sum(i["size"] for i in items if i["approved"]),
            },
        }
        self.pending_plans[plan_id] = plan
        return plan

    def execute_plan(self, plan_id: str, overrides: list = None) -> dict:
        plan = self.pending_plans.get(plan_id)
        if not plan:
            raise ValueError("Organize plan not found or expired")

        items = overrides if overrides is not None else plan["items"]
        executed = []
        errors = []
        for it in items:
            if not it.get("approved"):
                continue
            src = it["src"]
            dest = it["dest"]
            if not dest or not os.path.exists(src):
                continue
            if os.path.exists(dest):
                errors.append(f"Skipped existing: {dest}")
                continue
            try:
                dest_dir = os.path.dirname(dest)
                os.makedirs(dest_dir, exist_ok=True)
                op = it.get("status", plan["action"])
                if op == "extract" and zipfile.is_zipfile(src):
                    abs_dest = os.path.abspath(dest_dir)
                    with zipfile.ZipFile(src, "r") as zf:
                        for mem in zf.infolist():
                            tp = os.path.abspath(os.path.join(abs_dest, mem.filename))
                            if not tp.startswith(abs_dest + os.sep) and tp != abs_dest:
                                raise ValueError(f"Unsafe zip path: {mem.filename}")
                        zf.extractall(abs_dest)
                    executed.append({"op": "extract", "src": src, "dest": dest_dir})
                elif op == "copy":
                    shutil.copy2(src, dest)
                    executed.append({"op": "copy", "src": src, "dest": dest})
                else:
                    shutil.move(src, dest)
                    executed.append({"op": "move", "src": src, "dest": dest})
            except Exception as e:
                errors.append(f"{os.path.basename(src)}: {e}")

        if executed:
            self._append_history({"plan_id": plan_id, "ops": executed})
        return {"executed": len(executed), "errors": errors}

    def _append_history(self, record: dict):
        hist = []
        if os.path.exists(self.history_path):
            try:
                with open(self.history_path, "r", encoding="utf-8") as f:
                    hist = json.load(f)
            except Exception:
                hist = []
        hist.append(record)
        with open(self.history_path, "w", encoding="utf-8") as f:
            json.dump(hist[-20:], f, indent=2)

    def undo_last(self) -> dict:
        if not os.path.exists(self.history_path):
            return {"undone": 0, "message": "No organize history found"}
        with open(self.history_path, "r", encoding="utf-8") as f:
            hist = json.load(f)
        if not hist:
            return {"undone": 0, "message": "Organize history is empty"}
        last = hist.pop()
        undone = 0
        for op in reversed(last.get("ops", [])):
            if op["op"] == "move" and os.path.exists(op["dest"]) and not os.path.exists(op["src"]):
                os.makedirs(os.path.dirname(op["src"]), exist_ok=True)
                shutil.move(op["dest"], op["src"])
                undone += 1
        with open(self.history_path, "w", encoding="utf-8") as f:
            json.dump(hist, f, indent=2)
        return {"undone": undone}

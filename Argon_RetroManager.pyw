import os
import re
import sys
import io
import json
import time
import zlib
import copy
import socket
import shutil
import zipfile
import datetime
import subprocess
import urllib.parse
import webbrowser
import threading
import configparser
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from html.parser import HTMLParser
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

import psutil
import pystray
import requests
import yaml
from PIL import Image, ImageDraw

# =====================================================================
# 1. BASE PATHS, JOB OBJECT, ICON GENERATION & SINGLE INSTANCE
# =====================================================================
if getattr(sys, "frozen", False):
    BASE_DIR = os.path.dirname(sys.executable)
    BUNDLE_DIR = getattr(sys, "_MEIPASS", BASE_DIR)
else:
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))
    BUNDLE_DIR = BASE_DIR

CONFIG_FILE = os.path.join(BASE_DIR, "argon_retro_config.json")
SOURCES_FILE = os.path.join(BASE_DIR, "argon_sources.json")
LOG_FILE = os.path.join(BASE_DIR, "argon_retro.log")
CACHE_DIR = os.path.join(BASE_DIR, "cover_cache")
ICON_FILE = os.path.join(BASE_DIR, "argon_retro.ico")

_live_web = os.path.join(BASE_DIR, "web")
_bundled_web = os.path.join(BUNDLE_DIR, "web")
WEB_DIR = _live_web if os.path.isdir(_live_web) else _bundled_web

os.makedirs(CACHE_DIR, exist_ok=True)
os.makedirs(WEB_DIR, exist_ok=True)

HTTP_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
    )
}

_GLOBAL_JOB_HANDLE = None
MAIN_WEBVIEW_WINDOW = None
HTTP_SERVER = None


def set_windows_app_id():
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
                "Argon.RetroManager.Desktop.v3"
            )
        except Exception:
            pass


def setup_single_instance_and_job_object():
    """Terminates stale Argon_RetroManager.exe instances and binds children into one Windows Job Object."""
    global _GLOBAL_JOB_HANDLE
    my_pid = os.getpid()
    parent_pid = os.getppid()
    for proc in psutil.process_iter(["pid", "name"]):
        try:
            pname = (proc.info.get("name") or "").lower()
            pid = proc.info.get("pid")
            if pname == "argon_retromanager.exe" and pid not in (my_pid, parent_pid):
                for child in proc.children(recursive=True):
                    try:
                        child.kill()
                    except Exception:
                        pass
                proc.kill()
        except Exception:
            pass

    if sys.platform == "win32" and _GLOBAL_JOB_HANDLE is None:
        try:
            import ctypes
            from ctypes import wintypes

            class _JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
                _fields_ = [
                    ("PerProcessUserTimeLimit", ctypes.c_int64),
                    ("PerJobUserTimeLimit", ctypes.c_int64),
                    ("LimitFlags", wintypes.DWORD),
                    ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t),
                    ("ActiveProcessLimit", wintypes.DWORD),
                    ("Affinity", ctypes.c_size_t),
                    ("PriorityClass", wintypes.DWORD),
                    ("SchedulingClass", wintypes.DWORD),
                ]

            class _IO_COUNTERS(ctypes.Structure):
                _fields_ = [
                    ("ReadOperationCount", ctypes.c_uint64),
                    ("WriteOperationCount", ctypes.c_uint64),
                    ("OtherOperationCount", ctypes.c_uint64),
                    ("ReadTransferCount", ctypes.c_uint64),
                    ("WriteTransferCount", ctypes.c_uint64),
                    ("OtherTransferCount", ctypes.c_uint64),
                ]

            class _JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
                _fields_ = [
                    ("BasicLimitInformation", _JOBOBJECT_BASIC_LIMIT_INFORMATION),
                    ("IoInfo", _IO_COUNTERS),
                    ("ProcessMemoryLimit", ctypes.c_size_t),
                    ("JobMemoryLimit", ctypes.c_size_t),
                    ("PeakProcessMemoryUsed", ctypes.c_size_t),
                    ("PeakJobMemoryUsed", ctypes.c_size_t),
                ]

            k32 = ctypes.windll.kernel32
            k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
            k32.CreateJobObjectW.restype = wintypes.HANDLE
            k32.SetInformationJobObject.argtypes = [
                wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD
            ]
            k32.SetInformationJobObject.restype = wintypes.BOOL
            k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
            k32.AssignProcessToJobObject.restype = wintypes.BOOL
            k32.GetCurrentProcess.restype = wintypes.HANDLE

            h_job = k32.CreateJobObjectW(None, None)
            if h_job:
                info = _JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
                info.BasicLimitInformation.LimitFlags = 0x2000  # KILL_ON_JOB_CLOSE
                if k32.SetInformationJobObject(h_job, 9, ctypes.byref(info), ctypes.sizeof(info)):
                    k32.AssignProcessToJobObject(h_job, k32.GetCurrentProcess())
                    _GLOBAL_JOB_HANDLE = h_job
        except Exception:
            pass


def ensure_argon_icon() -> Image.Image:
    """Generates or loads a monochrome OLED disc icon for taskbar and tray."""
    if os.path.exists(ICON_FILE):
        try:
            return Image.open(ICON_FILE).convert("RGBA").resize((64, 64))
        except Exception:
            pass
    img = Image.new("RGBA", (128, 128), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.ellipse((6, 6, 122, 122), fill=(12, 12, 14, 255), outline=(255, 255, 255, 230), width=4)
    d.ellipse((24, 24, 104, 104), outline=(140, 140, 145, 160), width=2)
    d.ellipse((46, 46, 82, 82), fill=(255, 255, 255, 255))
    d.ellipse((57, 57, 71, 71), fill=(0, 0, 0, 255))
    try:
        img.save(ICON_FILE, format="ICO", sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (128, 128)])
    except Exception:
        pass
    return img.resize((64, 64))


# =====================================================================
# 2. THREAD-SAFE LOGGER
# =====================================================================
class ArgonLogger:
    def __init__(self, log_path: str):
        self.log_path = log_path
        self.history = []
        self.active_processes = {}
        self.error_count = 0
        self.lock = threading.Lock()

    def log(self, level: str, message: str):
        ts = datetime.datetime.now().strftime("%H:%M:%S")
        lvl = level.upper()
        entry = {"time": ts, "level": lvl, "message": str(message)}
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

    def start_process(self, proc_id: str, description: str):
        with self.lock:
            self.active_processes[proc_id] = description
        self.log("PROCESS", f"Started: {description}")

    def end_process(self, proc_id: str, status_msg: str = "Completed"):
        with self.lock:
            desc = self.active_processes.pop(proc_id, proc_id)
        self.log("PROCESS", f"Finished ({status_msg}): {desc}")


logger = ArgonLogger(LOG_FILE)


# =====================================================================
# 3. RETROBAT SYSTEMS, EMULATOR PROFILES & CONFIG DEFAULTS
# =====================================================================
EMULATOR_PROFILES = {
    "DuckStation": {
        "dirs": ["duckstation"],
        "exes": ["duckstation-qt-x64-ReleaseLTCG.exe", "duckstation.exe"],
        "config_rel_path": "emulators/duckstation/settings.ini",
        "config_format": "ini",
    },
    "PCSX2": {
        "dirs": ["pcsx2", "pcsx2-16"],
        "exes": ["pcsx2-qt.exe", "pcsx2.exe"],
        "config_rel_path": "emulators/pcsx2/inis/PCSX2.ini",
        "config_format": "ini",
    },
    "RPCS3": {
        "dirs": ["rpcs3"],
        "exes": ["rpcs3.exe"],
        "config_rel_path": "emulators/rpcs3/config/config.yml",
        "config_format": "yaml",
    },
    "xemu": {
        "dirs": ["xemu"],
        "exes": ["xemu.exe"],
        "config_rel_path": "emulators/xemu/xemu.toml",
        "config_format": "toml",
    },
    "Xenia Canary": {
        "dirs": ["xenia-canary", "xenia", "xenia-edge"],
        "exes": ["xenia_canary.exe", "xenia.exe", "xenia_edge.exe"],
        "config_rel_path": "emulators/xenia-canary/xenia-canary.config.toml",
        "config_format": "toml",
    },
    "Xenia": {
        "dirs": ["xenia", "xenia-canary"],
        "exes": ["xenia.exe", "xenia_canary.exe"],
        "config_rel_path": "emulators/xenia-canary/xenia-canary.config.toml",
        "config_format": "toml",
    },
    "Mesen": {
        "dirs": ["mesen"],
        "exes": ["Mesen.exe"],
        "config_rel_path": "emulators/mesen/settings.json",
        "config_format": "json",
    },
    "Snes9x": {
        "dirs": ["snes9x", "retroarch"],
        "exes": ["snes9x-x64.exe", "snes9x.exe", "retroarch.exe"],
        "config_rel_path": "emulators/snes9x/snes9x.conf",
        "config_format": "ini",
    },
    "RMG / Mupen64Plus": {
        "dirs": ["mupen64", "simple64", "gopher64", "project64"],
        "exes": ["RMG.exe", "simple64-gui.exe", "gopher64.exe", "Project64.exe"],
        "config_rel_path": "emulators/mupen64/mupen64plus.cfg",
        "config_format": "ini",
    },
    "Dolphin": {
        "dirs": ["dolphin-emu"],
        "exes": ["Dolphin.exe"],
        "config_rel_path": "emulators/dolphin-emu/User/Config/GFX.ini",
        "config_format": "ini",
    },
    "Cemu": {
        "dirs": ["cemu"],
        "exes": ["Cemu.exe"],
        "config_rel_path": "emulators/cemu/portable/settings.xml",
        "config_format": "json",
    },
    "Ryujinx": {
        "dirs": ["ryujinx", "eden", "citron", "sudachi", "yuzu"],
        "exes": ["Ryujinx.exe", "eden.exe", "citron.exe", "sudachi.exe", "yuzu.exe"],
        "config_rel_path": "emulators/ryujinx/Config.json",
        "config_format": "json",
    },
    "Eden / Yuzu": {
        "dirs": ["eden", "citron", "sudachi", "yuzu"],
        "exes": ["eden.exe", "citron.exe", "sudachi.exe", "yuzu.exe"],
        "config_rel_path": "emulators/eden/user/config/qt-config.ini",
        "config_format": "ini",
    },
}

RETROBAT_SYSTEMS = {
    "PlayStation 1": {
        "folder": "psx",
        "exts": (".cue", ".chd", ".pbp", ".iso", ".bin", ".zip"),
        "emulator": "DuckStation",
        "emulator_candidates": ["DuckStation"],
        "playnite_platform": "Sony PlayStation",
        "minerva_paths": ["https://minerva-archive.org/browse/Redump/Sony%20-%20PlayStation/"],
    },
    "PlayStation 2": {
        "folder": "ps2",
        "exts": (".iso", ".chd", ".cso", ".gz", ".bin", ".zip"),
        "emulator": "PCSX2",
        "emulator_candidates": ["PCSX2"],
        "playnite_platform": "Sony PlayStation 2",
        "minerva_paths": ["https://minerva-archive.org/browse/Redump/Sony%20-%20PlayStation%202/"],
    },
    "PlayStation 3": {
        "folder": "ps3",
        "exts": (".iso", ".pkg", ".bin", ".sfb", ".zip"),
        "emulator": "RPCS3",
        "emulator_candidates": ["RPCS3"],
        "playnite_platform": "Sony PlayStation 3",
        "minerva_paths": [
            "https://minerva-archive.org/browse/Redump/Sony%20-%20PlayStation%203/",
            "https://minerva-archive.org/browse/No-Intro/Sony%20-%20PlayStation%203%20(PSN)%20(Content)/",
            "https://minerva-archive.org/browse/No-Intro/Sony%20-%20PlayStation%203%20(PSN)%20(Updates)/",
            "https://minerva-archive.org/browse/No-Intro/Sony%20-%20PlayStation%203%20(PSN)%20(DLC)/",
        ],
    },
    "Xbox": {
        "folder": "xbox",
        "exts": (".iso", ".xiso", ".zip"),
        "emulator": "xemu",
        "emulator_candidates": ["xemu"],
        "playnite_platform": "Microsoft Xbox",
        "minerva_paths": ["https://minerva-archive.org/browse/Redump/Microsoft%20-%20Xbox/"],
    },
    "Xbox 360": {
        "folder": "xbox360",
        "exts": (".iso", ".xex", ".god", ".zar", ".zip"),
        "emulator": "Xenia Canary",
        "emulator_candidates": ["Xenia Canary", "Xenia"],
        "playnite_platform": "Microsoft Xbox 360",
        "minerva_paths": [
            "https://minerva-archive.org/browse/Redump/Microsoft%20-%20Xbox%20360/",
            "https://minerva-archive.org/browse/No-Intro/Microsoft%20-%20Xbox%20360%20(Digital)/",
            "https://minerva-archive.org/browse/No-Intro/Microsoft%20-%20Xbox%20360%20(Title%20Updates)/",
            "https://minerva-archive.org/browse/No-Intro/Microsoft%20-%20Xbox%20360%20(Marketplace)/",
        ],
    },
    "Nintendo Entertainment System": {
        "folder": "nes",
        "exts": (".nes", ".zip", ".7z"),
        "emulator": "Mesen",
        "emulator_candidates": ["Mesen"],
        "playnite_platform": "Nintendo Entertainment System",
        "minerva_paths": [
            "https://minerva-archive.org/browse/No-Intro/Nintendo%20-%20Nintendo%20Entertainment%20System%20(Headered)/"
        ],
    },
    "Super Nintendo": {
        "folder": "snes",
        "exts": (".sfc", ".smc", ".zip", ".7z"),
        "emulator": "Snes9x",
        "emulator_candidates": ["Snes9x"],
        "playnite_platform": "Super Nintendo Entertainment System",
        "minerva_paths": [
            "https://minerva-archive.org/browse/No-Intro/Nintendo%20-%20Super%20Nintendo%20Entertainment%20System/"
        ],
    },
    "Nintendo 64": {
        "folder": "n64",
        "exts": (".z64", ".n64", ".v64", ".zip"),
        "emulator": "RMG / Mupen64Plus",
        "emulator_candidates": ["RMG / Mupen64Plus"],
        "playnite_platform": "Nintendo 64",
        "minerva_paths": [
            "https://minerva-archive.org/browse/No-Intro/Nintendo%20-%20Nintendo%2064%20(BigEndian)/"
        ],
    },
    "GameCube": {
        "folder": "gamecube",
        "exts": (".iso", ".rvz", ".gcm", ".ciso", ".zip"),
        "emulator": "Dolphin",
        "emulator_candidates": ["Dolphin"],
        "playnite_platform": "Nintendo GameCube",
        "minerva_paths": [
            "https://minerva-archive.org/browse/Redump/Nintendo%20-%20GameCube%20-%20NKit%20RVZ%20[zstd-19-128k]/"
        ],
    },
    "Wii": {
        "folder": "wii",
        "exts": (".iso", ".rvz", ".wbfs", ".zip"),
        "emulator": "Dolphin",
        "emulator_candidates": ["Dolphin"],
        "playnite_platform": "Nintendo Wii",
        "minerva_paths": [
            "https://minerva-archive.org/browse/Redump/Nintendo%20-%20Wii%20-%20NKit%20RVZ%20[zstd-19-128k]/"
        ],
    },
    "Wii U": {
        "folder": "wiiu",
        "exts": (".wua", ".wud", ".wux", ".rpx", ".zip"),
        "emulator": "Cemu",
        "emulator_candidates": ["Cemu"],
        "playnite_platform": "Nintendo Wii U",
        "minerva_paths": ["https://minerva-archive.org/browse/Redump/Nintendo%20-%20Wii%20U%20-%20WUX/"],
    },
    "Nintendo Switch": {
        "folder": "switch",
        "exts": (".nsp", ".xci", ".nsz", ".zip"),
        "emulator": "Ryujinx",
        "emulator_candidates": ["Ryujinx", "Eden / Yuzu"],
        "playnite_platform": "Nintendo Switch",
        "minerva_paths": ["https://minerva-archive.org/browse/No-Intro/"],
    },
}

DEFAULT_CONFIG = {
    "retrobat_root": r"C:\RetroBat",
    "playnite_root": os.path.expandvars(r"%APPDATA%\Playnite"),
    "auto_extract_zip": True,
    "delete_zip_after_extract": False,
    "minimize_to_tray": False,
    "gui_port": 48930,
    "theme_preset": "leakbot",
    "theme_density": "balanced",
    "theme_radius": "6",
    "grid_zoom": 235,
    "custom_console_paths": {},
    "selected_emulators": {
        "psx": "DuckStation",
        "ps2": "PCSX2",
        "ps3": "RPCS3",
        "xbox": "xemu",
        "xbox360": "Xenia Canary",
        "nes": "Mesen",
        "snes": "Snes9x",
        "n64": "RMG / Mupen64Plus",
        "gamecube": "Dolphin",
        "wii": "Dolphin",
        "wiiu": "Cemu",
        "switch": "Ryujinx",
    },
}

DEFAULT_SOURCES = {
    "primary_scraper": "https://minerva-archive.org",
    "rom_repositories": [
        "https://minerva-archive.org/browse/Redump/Microsoft%20-%20Xbox%20360/",
        "https://minerva-archive.org/browse/Redump/Sony%20-%20PlayStation%203/",
        "https://minerva-archive.org/browse/Redump/Sony%20-%20PlayStation%202/",
        "https://minerva-archive.org/browse/Redump/Nintendo%20-%20GameCube%20-%20NKit%20RVZ%20[zstd-19-128k]/",
        "https://minerva-archive.org/browse/Redump/",
        "https://minerva-archive.org/browse/No-Intro/",
        "https://cdn.minerva-archive.org/",
    ],
    "update_dlc_repositories": [
        "https://minerva-archive.org/browse/No-Intro/Microsoft%20-%20Xbox%20360%20(Title%20Updates)/",
        "https://minerva-archive.org/browse/No-Intro/Microsoft%20-%20Xbox%20360%20(Marketplace)/",
        "https://minerva-archive.org/browse/No-Intro/Sony%20-%20PlayStation%203%20(PSN)%20(Updates)/",
        "https://minerva-archive.org/browse/No-Intro/Sony%20-%20PlayStation%203%20(PSN)%20(DLC)/",
    ],
    "torrent_repositories": [
        "https://cdn.minerva-archive.org/",
        "https://minerva-archive.org/browse/Redump/",
        "https://minerva-archive.org/browse/No-Intro/",
    ],
    "compatibility_sources": [
        {
            "name": "Xenia Manager Compatibility",
            "emulator": "Xenia Canary",
            "consoles": ["Xbox 360"],
            "url": "https://xenia-manager.github.io/compatibility",
            "api_url": "https://xenia-manager.github.io/database/data/game-compatibility/canary.json",
            "enabled": True,
        },
        {
            "name": "RPCS3 Official Compatibility",
            "emulator": "RPCS3",
            "consoles": ["PlayStation 3"],
            "url": "https://rpcs3.net/compatibility",
            "api_url": "https://rpcs3.net/compatibility?api=v1&g={query}",
            "enabled": True,
        },
        {
            "name": "EmuReady Multi-System Listings",
            "emulator": "Multi-Emulator",
            "consoles": [
                "PlayStation 2",
                "PlayStation 3",
                "Xbox 360",
                "GameCube",
                "Wii",
                "Wii U",
                "Nintendo Switch",
            ],
            "url": "https://www.emuready.com/listings",
            "api_url": "https://www.emuready.com/listings?search={query}",
            "enabled": True,
        },
    ],
    "catalog": [
        {
            "id": "4D5307D5",
            "title": "Gears of War",
            "console": "Xbox 360",
            "system_folder": "xbox360",
            "filename": "Gears of War (USA).iso",
            "latest_version": "TU6",
            "cover_url": "https://raw.githubusercontent.com/libretro-thumbnails/Microsoft_-_Xbox_360/master/Named_Boxarts/Gears%20of%20War%20(USA).png",
            "mirrors": [
                "https://minerva-archive.org/browse/Redump/Microsoft%20-%20Xbox%20360/",
                "https://cdn.minerva-archive.org/Minerva_Myrient%20-%20Redump%20-%20Microsoft%20-%20Xbox%20360.torrent",
            ],
            "torrent_magnet": "https://cdn.minerva-archive.org/Minerva_Myrient%20-%20Redump%20-%20Microsoft%20-%20Xbox%20360.torrent",
            "update": {
                "version": "TU6",
                "filename": "Gears_of_War_TU6.xex",
                "mirrors": [
                    "https://minerva-archive.org/browse/No-Intro/Microsoft%20-%20Xbox%20360%20(Title%20Updates)/"
                ],
            },
            "dlc": [
                {
                    "name": "Hidden Fronts Map Pack",
                    "filename": "Gears_of_War_Hidden_Fronts_DLC.god",
                    "mirrors": [
                        "https://minerva-archive.org/browse/No-Intro/Microsoft%20-%20Xbox%20360%20(Marketplace)/"
                    ],
                }
            ],
            "compatibility": {
                "Xenia Canary": {
                    "status": "Playable",
                    "source": "https://xenia-manager.github.io/compatibility",
                    "notes": "Runs smoothly on Xenia Canary (D3D12). Set render_target_path_d3d12 to rov to fix shadow rendering.",
                    "config_format": "toml",
                    "config_rel_path": "emulators/xenia-canary/xenia-canary.config.toml",
                    "recommended_settings": {
                        "GPU": {
                            "gpu": "d3d12",
                            "vsync": False,
                            "render_target_path_d3d12": "rov",
                        },
                        "CPU": {"break_on_unimplemented_instructions": False},
                    },
                }
            },
        },
        {
            "id": "BLUS30490",
            "title": "3D Dot Game Heroes",
            "console": "PlayStation 3",
            "system_folder": "ps3",
            "filename": "3D_Dot_Game_Heroes_BLUS30490.iso",
            "latest_version": "1.01",
            "cover_url": "https://raw.githubusercontent.com/libretro-thumbnails/Sony_-_PlayStation_3/master/Named_Boxarts/3D%20Dot%20Game%20Heroes%20(USA).png",
            "mirrors": [
                "https://minerva-archive.org/browse/Redump/Sony%20-%20PlayStation%203/",
                "https://cdn.minerva-archive.org/Minerva_Myrient%20-%20Redump%20-%20Sony%20-%20PlayStation%203.torrent",
            ],
            "torrent_magnet": "https://cdn.minerva-archive.org/Minerva_Myrient%20-%20Redump%20-%20Sony%20-%20PlayStation%203.torrent",
            "update": {
                "version": "1.01",
                "filename": "3D_Dot_Game_Heroes_Update_1.01.pkg",
                "mirrors": [
                    "https://minerva-archive.org/browse/No-Intro/Sony%20-%20PlayStation%203%20(PSN)%20(Updates)/"
                ],
            },
            "dlc": [],
            "compatibility": {
                "RPCS3": {
                    "status": "Playable",
                    "source": "https://rpcs3.net/compatibility",
                    "notes": "Runs at locked 60 FPS at 1440p/4K Resolution Scale. Enable Write Color Buffers to prevent bloom glitches.",
                    "config_format": "yaml",
                    "config_rel_path": "emulators/rpcs3/config/custom_configs/config_BLUS30490.yml",
                    "recommended_settings": {
                        "Video": {
                            "Renderer": "Vulkan",
                            "Resolution Scale": 200,
                            "Framelimit": 60,
                            "ZCULL Accuracy": "Approximate",
                            "Write Color Buffers": True,
                        },
                        "Core": {
                            "PPU Decoder": "Recompiler (LLVM)",
                            "SPU Decoder": "Recompiler (LLVM)",
                            "Preferred SPU Threads": 2,
                        },
                    },
                }
            },
        },
    ],
}

DATA_LOCK = threading.RLock()


def save_json_file(path, data):
    with DATA_LOCK:
        try:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=4)
        except Exception as e:
            logger.log("ERROR", f"Could not save {os.path.basename(path)}: {e}")


def load_config_file():
    merged = copy.deepcopy(DEFAULT_CONFIG)
    if os.path.exists(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            for k, v in data.items():
                if isinstance(v, dict) and isinstance(merged.get(k), dict):
                    merged[k].update(v)
                else:
                    merged[k] = v
            if merged.get("selected_emulators", {}).get("xbox360") == "Xenia":
                merged["selected_emulators"]["xbox360"] = "Xenia Canary"
            return merged
        except Exception as e:
            logger.log("ERROR", f"Failed to parse config: {e}")
    save_json_file(CONFIG_FILE, merged)
    return merged


def load_sources_file():
    merged = copy.deepcopy(DEFAULT_SOURCES)
    if os.path.exists(SOURCES_FILE):
        try:
            with open(SOURCES_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            merged.update(data)
            roms = merged.get("rom_repositories", [])
            is_stale = (
                "https://minerva-archive.org/Redump/" in roms
                or "https://archive.org/download/homebrew-collection-sample" in roms
                or not merged.get("compatibility_sources")
            )
            if is_stale:
                merged["primary_scraper"] = DEFAULT_SOURCES["primary_scraper"]
                merged["rom_repositories"] = copy.deepcopy(DEFAULT_SOURCES["rom_repositories"])
                merged["update_dlc_repositories"] = copy.deepcopy(DEFAULT_SOURCES["update_dlc_repositories"])
                merged["torrent_repositories"] = copy.deepcopy(DEFAULT_SOURCES["torrent_repositories"])
                merged["compatibility_sources"] = copy.deepcopy(DEFAULT_SOURCES["compatibility_sources"])
                # Remove broken legacy sample placeholder items while preserving user entries
                cat = [
                    g for g in merged.get("catalog", [])
                    if g.get("id") not in ("HB-PS3-001", "HB-GC-002")
                ]
                if not cat:
                    cat = copy.deepcopy(DEFAULT_SOURCES["catalog"])
                merged["catalog"] = cat
                save_json_file(SOURCES_FILE, merged)
                logger.log("INFO", "Upgraded legacy argon_sources.json to Minerva Archive v3 schema.")
            return merged
        except Exception as e:
            logger.log("ERROR", f"Failed to parse sources: {e}")
    save_json_file(SOURCES_FILE, merged)
    return merged


config = load_config_file()
sources_db = load_sources_file()
logger.log("INFO", "Argon RetroManager v3.0 initialized. Primary source: minerva-archive.org")


# =====================================================================
# 4. MINERVA-ARCHIVE.ORG & COMPATIBILITY SCRAPERS
# =====================================================================
class DirectoryLinkParser(HTMLParser):
    def __init__(self, base_url: str):
        super().__init__()
        self.base_url = base_url
        self.links = []
        self._current_href = None
        self._current_text = []

    def handle_starttag(self, tag, attrs):
        if tag.lower() == "a":
            for k, v in attrs:
                if k.lower() == "href" and v:
                    self._current_href = v
                    self._current_text = []

    def handle_data(self, data):
        if self._current_href is not None:
            self._current_text.append(data)

    def handle_endtag(self, tag):
        if tag.lower() == "a" and self._current_href is not None:
            text = "".join(self._current_text).strip()
            href = self._current_href.strip()
            nav_ignore = (
                "/", "/browse", "/browse/", "/search", "/search/",
                "/dashboard", "/contact", "/faq", "/dmca"
            )
            if (
                href
                and href not in nav_ignore
                and not href.startswith(("#", "javascript:", "mailto:", "?C=", "?sort="))
                and text not in (
                    "..", "Parent Directory", "Go to parent directory",
                    "Home", "Browse", "Search", "Dashboard", "Contact Us", "FAQ", "DMCA"
                )
            ):
                full_url = urllib.parse.urljoin(self.base_url, href)
                if "/rom?" in full_url and "name=" in full_url:
                    parsed_q = urllib.parse.parse_qs(urllib.parse.urlparse(full_url).query)
                    rom_param = parsed_q.get("name", [""])[0]
                    clean_name = os.path.basename(urllib.parse.unquote(rom_param))
                    display_title = text or clean_name
                else:
                    clean_name = os.path.basename(urllib.parse.unquote(full_url).rstrip("/"))
                    display_title = text or clean_name

                self.links.append({
                    "title": display_title,
                    "url": full_url,
                    "filename": clean_name or "archive_item.zip",
                })
            self._current_href = None
            self._current_text = []


def scrape_minerva_and_repos(
    search_query: str,
    target_url: str = "",
    console_name: str = "",
    include_all_repos: bool = False,
) -> list:
    proc_id = f"minerva_scrape_{int(time.time())}"
    logger.start_process(
        proc_id,
        f"Scraping Minerva Archive for '{search_query or 'Directory Index'}' ({console_name or 'All'})",
    )
    results = []
    seen_urls = set()
    urls_to_scan = []

    clean_target = target_url.strip()
    generic_roots = (
        "",
        "https://minerva-archive.org",
        "https://minerva-archive.org/",
        "https://minerva-archive.org/search",
        "https://minerva-archive.org/search/",
        "https://minerva-archive.org/browse",
        "https://minerva-archive.org/browse/",
    )

    if clean_target in generic_roots:
        if console_name and console_name in RETROBAT_SYSTEMS:
            urls_to_scan.extend(RETROBAT_SYSTEMS[console_name].get("minerva_paths", []))
        for u in sources_db.get("rom_repositories", []) + sources_db.get("update_dlc_repositories", []):
            if u not in urls_to_scan and u not in generic_roots:
                urls_to_scan.append(u)
        if "https://cdn.minerva-archive.org/" not in urls_to_scan:
            urls_to_scan.append("https://cdn.minerva-archive.org/")
    else:
        urls_to_scan.append(clean_target)
        if include_all_repos and console_name in RETROBAT_SYSTEMS:
            for p in RETROBAT_SYSTEMS[console_name].get("minerva_paths", []):
                if p not in urls_to_scan:
                    urls_to_scan.append(p)
            if "https://cdn.minerva-archive.org/" not in urls_to_scan:
                urls_to_scan.append("https://cdn.minerva-archive.org/")

    q_low = search_query.strip().lower()
    q_tokens = [t for t in re.split(r"\s+", q_low) if t]
    valid_game_exts = (
        ".iso", ".pkg", ".rvz", ".chd", ".xex", ".god", ".nsp", ".xci",
        ".nsz", ".wua", ".wux", ".wbfs", ".zip", ".7z", ".rar", ".torrent",
    )

    def _fetch_one(url):
        items = []
        try:
            logger.log("SCRAPER", f"Requesting index: {url}")
            resp = requests.get(url, headers=HTTP_HEADERS, timeout=12)
            if resp.status_code != 200:
                logger.log("WARNING", f"HTTP {resp.status_code} from {url}")
                return items
            parser = DirectoryLinkParser(url)
            parser.feed(resp.text)
            for item in parser.links:
                title = item["title"]
                link_url = item["url"]
                fname = item["filename"]
                unquoted = urllib.parse.unquote(link_url)
                haystack = f"{title} {unquoted} {fname}".lower()

                if q_tokens and not all(tok in haystack for tok in q_tokens):
                    if (
                        "cdn.minerva-archive.org" in url
                        and console_name
                        and console_name.lower() in haystack
                        and fname.lower().endswith(".torrent")
                    ):
                        pass
                    else:
                        continue

                low_u = unquoted.lower()
                is_rom_route = "/rom?" in low_u and "name=" in low_u
                if low_u.endswith(".torrent") or "magnet:?" in low_u:
                    category = "Minerva Torrent"
                elif any(k in low_u for k in ("(updates)", "(title updates)", "update", "patch", "tu_")):
                    category = "Update Patch"
                elif any(k in low_u for k in ("(dlc)", "(marketplace)", "dlc", "addon")):
                    category = "DLC Package"
                elif is_rom_route or low_u.endswith(valid_game_exts):
                    category = "Game ROM / ISO"
                elif "/browse/" in low_u or low_u.endswith("/"):
                    category = "Directory / Index"
                else:
                    continue

                items.append({
                    "title": title,
                    "url": link_url,
                    "category": category,
                    "filename": fname if "." in fname else f"{title}.zip",
                })
        except Exception as e:
            logger.log("ERROR", f"Scrape error on {url}: {e}")
        return items

    with ThreadPoolExecutor(max_workers=5) as pool:
        for batch in pool.map(_fetch_one, urls_to_scan[:8]):
            for it in batch:
                if it["url"] not in seen_urls:
                    seen_urls.add(it["url"])
                    results.append(it)

    if q_low and (clean_target in generic_roots or include_all_repos):
        try:
            ia_query = f'title:("{search_query.strip()}") AND mediatype:(software OR data)'
            if console_name:
                ia_query += f' AND "{console_name}"'
            ia_api = (
                f"https://archive.org/advancedsearch.php?q={urllib.parse.quote(ia_query)}"
                f"&fl[]=identifier,title&rows=12&page=1&output=json"
            )
            logger.log("SCRAPER", f"Querying Archive.org fallback for '{search_query.strip()}'...")
            r_ia = requests.get(ia_api, headers=HTTP_HEADERS, timeout=8)
            if r_ia.status_code == 200:
                for d in r_ia.json().get("response", {}).get("docs", []):
                    ident = d.get("identifier")
                    t_name = d.get("title", ident)
                    if ident:
                        dl_page = f"https://archive.org/download/{ident}/"
                        if dl_page not in seen_urls:
                            seen_urls.add(dl_page)
                            results.append({
                                "title": f"[Archive Mirror] {t_name}",
                                "url": dl_page,
                                "category": "Directory / Index",
                                "filename": f"{ident}.zip",
                            })
        except Exception as e:
            logger.log("WARNING", f"Archive.org search warning: {e}")

    logger.end_process(proc_id, f"Found {len(results)} items")
    return results


_xenia_db_cache = None
_xenia_db_lock = threading.Lock()


def _normalize_title(s: str) -> str:
    s = re.sub(r"\s*\(.*?\)\s*", " ", s or "")
    s = re.sub(r"[^a-zA-Z0-9\s]", " ", s).lower()
    return re.sub(r"\s+", " ", s).strip()


def scrape_live_compatibility(game_title: str, game_id: str = "", console_name: str = "") -> dict:
    global _xenia_db_cache
    proc_id = f"compat_{int(time.time())}"
    clean_title = re.sub(r"\s*\(.*?\)\s*", "", game_title).strip()
    norm_query = _normalize_title(clean_title)
    logger.start_process(proc_id, f"Scraping live compatibility for '{clean_title}' ({console_name})")

    discovered_profiles = {}
    compat_sources = sources_db.get("compatibility_sources", [])

    for src in compat_sources:
        if not src.get("enabled", True):
            continue

        src_name = src.get("name", "Source")
        emu_name = src.get("emulator", "Emulator")
        web_url = src.get("url", "")
        api_url = src.get("api_url", "")
        consoles = src.get("consoles", [])

        if console_name and consoles and console_name not in consoles:
            continue

        # 1. XENIA CANARY / MANAGER COMPATIBILITY
        if "xenia-manager.github.io" in web_url or "xenia" in emu_name.lower():
            try:
                with _xenia_db_lock:
                    if _xenia_db_cache is None:
                        json_endpoint = (
                            api_url
                            or "https://xenia-manager.github.io/database/data/game-compatibility/canary.json"
                        )
                        logger.log("SCRAPER", f"Fetching Xenia Manager DB: {json_endpoint}")
                        r = requests.get(json_endpoint, headers=HTTP_HEADERS, timeout=10)
                        if r.status_code == 200:
                            _xenia_db_cache = r.json()

                if isinstance(_xenia_db_cache, list):
                    matched_entry = None
                    # Exact ID match first, then exact normalized title, then full-word containment
                    for entry in _xenia_db_cache:
                        e_id = str(entry.get("id", "")).lower()
                        if game_id and game_id.lower() == e_id:
                            matched_entry = entry
                            break
                    if not matched_entry and norm_query:
                        for entry in _xenia_db_cache:
                            if _normalize_title(entry.get("title", "")) == norm_query:
                                matched_entry = entry
                                break
                    if not matched_entry and norm_query:
                        q_words = set(norm_query.split())
                        for entry in _xenia_db_cache:
                            e_words = set(_normalize_title(entry.get("title", "")).split())
                            if q_words and q_words.issubset(e_words):
                                matched_entry = entry
                                break

                    if matched_entry:
                        state_val = matched_entry.get("state", "Unknown")
                        issue_url = matched_entry.get("url", web_url)
                        gid = matched_entry.get("id", game_id or "X360")
                        logger.log(
                            "SCRAPER",
                            f"[Xenia Canary] Matched '{matched_entry.get('title')}' ({gid}) -> {state_val}",
                        )
                        discovered_profiles["Xenia Canary"] = {
                            "status": state_val,
                            "source": web_url,
                            "notes": f"Matched in {src_name} (Title ID: {gid}). Tracker: {issue_url}",
                            "config_format": "toml",
                            "config_rel_path": "emulators/xenia-canary/xenia-canary.config.toml",
                            "recommended_settings": {
                                "GPU": {"gpu": "d3d12", "vsync": False, "render_target_path_d3d12": "rov"},
                                "General": {"discord": False},
                            },
                        }
            except Exception as e:
                logger.log("ERROR", f"Xenia compatibility scrape failed: {e}")

        # 2. RPCS3 OFFICIAL COMPATIBILITY
        elif "rpcs3.net/compatibility" in web_url or emu_name.lower() == "rpcs3":
            try:
                q_term = (
                    game_id
                    if (game_id and len(game_id) >= 7 and not game_id.startswith(("HB-", "MIN-", "LOC-", "ARG-")))
                    else clean_title
                )
                query_encoded = urllib.parse.quote(q_term)
                target_api = f"https://rpcs3.net/compatibility?api=v1&g={query_encoded}"
                logger.log("SCRAPER", f"Querying RPCS3 API: {target_api}")
                r = requests.get(target_api, headers=HTTP_HEADERS, timeout=10)
                status_found = None
                matched_id = game_id
                notes_found = f"Queried {web_url}?g={query_encoded}"

                if r.status_code == 200:
                    try:
                        data = r.json()
                        results_map = data.get("results", {})
                        if isinstance(results_map, dict) and results_map:
                            first_id, info = next(iter(results_map.items()))
                            matched_id = first_id
                            status_found = info.get("status", "Playable")
                            date_upd = info.get("date", "")
                            notes_found = (
                                f"RPCS3 Official DB [{first_id}]: {info.get('title', clean_title)} "
                                f"— {status_found} (Updated: {date_upd})."
                            )
                    except Exception:
                        pass

                if status_found:
                    cfg_id = matched_id or "custom"
                    discovered_profiles["RPCS3"] = {
                        "status": status_found,
                        "source": web_url,
                        "notes": notes_found,
                        "config_format": "yaml",
                        "config_rel_path": f"emulators/rpcs3/config/custom_configs/config_{cfg_id}.yml",
                        "recommended_settings": {
                            "Video": {
                                "Renderer": "Vulkan",
                                "Resolution Scale": 200,
                                "Framelimit": 60,
                                "Write Color Buffers": True,
                            },
                            "Core": {
                                "PPU Decoder": "Recompiler (LLVM)",
                                "SPU Decoder": "Recompiler (LLVM)",
                            },
                        },
                    }
            except Exception as e:
                logger.log("ERROR", f"RPCS3 compatibility scrape failed: {e}")

        # 3. EMUREADY MULTI-SYSTEM LISTINGS (only report when page actually contains title + status)
        elif "emuready.com" in web_url:
            try:
                q_enc = urllib.parse.quote(clean_title)
                target_u = f"{web_url}?search={q_enc}"
                logger.log("SCRAPER", f"Querying EmuReady Listings: {target_u}")
                r = requests.get(target_u, headers=HTTP_HEADERS, timeout=8)
                if r.status_code == 200 and clean_title.lower() in r.text.lower():
                    status_found = None
                    for badge in ("Perfect", "Playable", "Great", "Good", "Ingame"):
                        if badge.lower() in r.text.lower():
                            status_found = badge
                            break
                    if status_found:
                        sys_meta = RETROBAT_SYSTEMS.get(console_name, {})
                        emu_key = sys_meta.get("emulator", "Dolphin")
                        prof = EMULATOR_PROFILES.get(emu_key, {})
                        discovered_profiles[emu_key] = {
                            "status": status_found,
                            "source": target_u,
                            "notes": f"Matched listing on EmuReady for '{clean_title}'.",
                            "config_format": prof.get("config_format", "ini"),
                            "config_rel_path": prof.get("config_rel_path", "emulators/custom.ini"),
                            "recommended_settings": {
                                "Settings": {"GFXBackend": "Vulkan", "VSync": "False"}
                            },
                        }
            except Exception as e:
                logger.log("WARNING", f"EmuReady query warning: {e}")

    logger.end_process(proc_id, f"{len(discovered_profiles)} profiles matched")
    return discovered_profiles


# =====================================================================
# 5. COVER ART CACHE & MONOCHROME OLED PLACEHOLDER
# =====================================================================
_cover_inflight_locks = {}
_cover_meta_lock = threading.Lock()


def get_cover_bytes(game_title: str, console_name: str, explicit_url: str = "") -> bytes:
    safe_name = "".join(c if c.isalnum() else "_" for c in f"{console_name}_{game_title}")[:120]
    cache_path = os.path.join(CACHE_DIR, f"{safe_name}.png")

    with _cover_meta_lock:
        lock = _cover_inflight_locks.setdefault(safe_name, threading.Lock())

    with lock:
        if os.path.exists(cache_path):
            try:
                with open(cache_path, "rb") as f:
                    return f.read()
            except Exception:
                pass

        urls_to_try = []
        if explicit_url and explicit_url.startswith("http"):
            urls_to_try.append(explicit_url)

        libretro_map = {
            "PlayStation 1": "Sony_-_PlayStation",
            "PlayStation 2": "Sony_-_PlayStation_2",
            "PlayStation 3": "Sony_-_PlayStation_3",
            "Xbox": "Microsoft_-_Xbox",
            "Xbox 360": "Microsoft_-_Xbox_360",
            "Nintendo Entertainment System": "Nintendo_-_Nintendo_Entertainment_System",
            "Super Nintendo": "Nintendo_-_Super_Nintendo_Entertainment_System",
            "Nintendo 64": "Nintendo_-_Nintendo_64",
            "GameCube": "Nintendo_-_GameCube",
            "Wii": "Nintendo_-_Wii",
            "Wii U": "Nintendo_-_Wii_U",
            "Nintendo Switch": "Nintendo_-_Switch",
        }
        repo_name = libretro_map.get(console_name)
        if repo_name and game_title:
            clean_title = re.sub(r"\s*\(.*?\)\s*", "", game_title).strip()
            encoded = urllib.parse.quote(clean_title)
            urls_to_try.append(
                f"https://raw.githubusercontent.com/libretro-thumbnails/{repo_name}/master/Named_Boxarts/{encoded}%20(USA).png"
            )
            urls_to_try.append(
                f"https://raw.githubusercontent.com/libretro-thumbnails/{repo_name}/master/Named_Boxarts/{encoded}.png"
            )

        for url in urls_to_try:
            try:
                r = requests.get(url, headers=HTTP_HEADERS, timeout=4)
                if r.status_code == 200 and len(r.content) > 256:
                    img = Image.open(io.BytesIO(r.content)).convert("RGBA")
                    buf = io.BytesIO()
                    img.save(buf, format="PNG")
                    raw = buf.getvalue()
                    with open(cache_path, "wb") as f:
                        f.write(raw)
                    return raw
            except Exception:
                continue

        # Sleek Monochrome OLED Fallback Cover
        size = (300, 400)
        placeholder = Image.new("RGBA", size, (8, 8, 10, 255))
        draw = ImageDraw.Draw(placeholder)
        draw.rectangle([(4, 4), (size[0] - 5, size[1] - 5)], outline=(45, 45, 52, 255), width=2)
        draw.ellipse((110, 120, 190, 200), outline=(220, 220, 220, 180), width=3)
        draw.ellipse((142, 152, 158, 168), fill=(255, 255, 255, 220))
        draw.text((22, 235), (console_name or "RETRO")[:28].upper(), fill=(160, 160, 165, 255))
        draw.text((22, 260), (game_title or "ROM")[:28], fill=(248, 248, 250, 255))
        buf = io.BytesIO()
        placeholder.save(buf, format="PNG")
        return buf.getvalue()


# =====================================================================
# 6. EMULATOR DETECTION, CONFIG INJECTION (YAML/TOML/INI/JSON) & LAUNCH
# =====================================================================
def detect_installed_emulators(retrobat_root: str) -> dict:
    emu_root = os.path.join(retrobat_root or "", "emulators")
    out = {}
    for name, prof in EMULATOR_PROFILES.items():
        found_dir = ""
        found_exe = ""
        for d in prof.get("dirs", []):
            cand_dir = os.path.join(emu_root, d)
            if os.path.isdir(cand_dir):
                found_dir = cand_dir
                for exe in prof.get("exes", []):
                    cand_exe = os.path.join(cand_dir, exe)
                    if os.path.isfile(cand_exe):
                        found_exe = cand_exe
                        break
                if found_exe:
                    break
        out[name] = {
            "installed": bool(found_exe or found_dir),
            "dir": found_dir,
            "exe_path": found_exe,
            "config_rel_path": prof.get("config_rel_path", ""),
            "config_format": prof.get("config_format", "ini"),
        }
    return out


def _deep_merge(base: dict, updates: dict) -> dict:
    res = copy.deepcopy(base) if isinstance(base, dict) else {}
    for k, v in (updates or {}).items():
        if isinstance(v, dict) and isinstance(res.get(k), dict):
            res[k] = _deep_merge(res[k], v)
        else:
            res[k] = v
    return res


def _format_toml_val(val) -> str:
    if isinstance(val, bool):
        return "true" if val else "false"
    if isinstance(val, (int, float)):
        return str(val)
    s = str(val)
    if s.lower() in ("true", "false"):
        return s.lower()
    if re.fullmatch(r"-?\d+(\.\d+)?", s):
        return s
    escaped = s.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def _update_toml_text(existing_text: str, settings: dict) -> str:
    lines = existing_text.splitlines() if existing_text else []
    for section, kv in (settings or {}).items():
        if not isinstance(kv, dict):
            continue
        sec_header = f"[{section}]"
        sec_idx = None
        next_sec_idx = len(lines)
        for i, line in enumerate(lines):
            stripped = line.strip()
            if stripped == sec_header:
                sec_idx = i
                for j in range(i + 1, len(lines)):
                    if lines[j].strip().startswith("["):
                        next_sec_idx = j
                        break
                break

        if sec_idx is None:
            if lines and lines[-1].strip() != "":
                lines.append("")
            lines.append(sec_header)
            for k, v in kv.items():
                lines.append(f"{k} = {_format_toml_val(v)}")
        else:
            for k, v in kv.items():
                formatted = f"{k} = {_format_toml_val(v)}"
                replaced = False
                pat = re.compile(rf"^\s*{re.escape(str(k))}\s*=")
                for j in range(sec_idx + 1, next_sec_idx):
                    if pat.match(lines[j]):
                        lines[j] = formatted
                        replaced = True
                        break
                if not replaced:
                    lines.insert(next_sec_idx, formatted)
                    next_sec_idx += 1
    return "\n".join(lines).rstrip() + "\n"


def render_emulator_config_output(retrobat_root: str, emu_profile: dict) -> tuple:
    fmt = emu_profile.get("config_format", "json").lower()
    rel_path = emu_profile.get("config_rel_path", "custom_config.json")
    settings = emu_profile.get("recommended_settings", {})
    target_path = os.path.join(retrobat_root, rel_path)
    exists = os.path.exists(target_path)

    if fmt in ("yaml", "yml"):
        existing = {}
        if exists:
            try:
                with open(target_path, "r", encoding="utf-8") as f:
                    existing = yaml.safe_load(f) or {}
            except Exception:
                existing = {}
        merged = _deep_merge(existing, settings)
        output_text = yaml.dump(merged, default_flow_style=False, sort_keys=False)

    elif fmt == "toml":
        existing_text = ""
        if exists:
            try:
                with open(target_path, "r", encoding="utf-8") as f:
                    existing_text = f.read()
            except Exception:
                existing_text = ""
        output_text = _update_toml_text(existing_text, settings)

    elif fmt == "ini":
        parser = configparser.ConfigParser()
        parser.optionxform = str
        if exists:
            try:
                parser.read(target_path, encoding="utf-8")
            except Exception:
                pass
        for section, kv in (settings or {}).items():
            if not parser.has_section(section):
                parser.add_section(section)
            if isinstance(kv, dict):
                for k, v in kv.items():
                    parser.set(section, str(k), str(v))
        buf = io.StringIO()
        parser.write(buf)
        output_text = buf.getvalue()

    else:
        existing = {}
        if exists:
            try:
                with open(target_path, "r", encoding="utf-8") as f:
                    existing = json.load(f)
            except Exception:
                existing = {}
        merged = _deep_merge(existing, settings)
        output_text = json.dumps(merged, indent=4)

    return target_path, fmt, exists, output_text


def apply_emulator_settings(retrobat_root: str, emu_profile: dict) -> str:
    target_path, _, _, output_text = render_emulator_config_output(retrobat_root, emu_profile)
    os.makedirs(os.path.dirname(target_path), exist_ok=True)
    with open(target_path, "w", encoding="utf-8") as f:
        f.write(output_text)
    logger.log("INFO", f"Injected emulator settings into: {target_path}")
    return target_path


# =====================================================================
# 7. RETROBAT SCANNING, GAMELIST & PLAYNITE BRIDGE
# =====================================================================
def get_console_rom_dir(system_folder: str) -> str:
    overrides = config.get("custom_console_paths", {})
    if system_folder in overrides and overrides[system_folder]:
        path = overrides[system_folder]
    else:
        path = os.path.join(config.get("retrobat_root", r"C:\RetroBat"), "roms", system_folder)
    os.makedirs(path, exist_ok=True)
    return path


def _fmt_size(num_bytes: int) -> str:
    if num_bytes >= 1024 ** 3:
        return f"{num_bytes / (1024 ** 3):.2f} GB"
    if num_bytes >= 1024 ** 2:
        return f"{num_bytes / (1024 ** 2):.1f} MB"
    return f"{max(1, num_bytes // 1024)} KB"


def scan_retrobat_library() -> dict:
    audit = {}
    total_roms = 0
    for cname, meta in RETROBAT_SYSTEMS.items():
        sfolder = meta["folder"]
        rom_dir = get_console_rom_dir(sfolder)
        upd_dir = os.path.join(rom_dir, "update")
        dlc_dir = os.path.join(rom_dir, "dlc")

        roms = []
        if os.path.exists(rom_dir):
            entries = os.listdir(rom_dir)
            cue_stems = {
                os.path.splitext(f)[0].lower()
                for f in entries
                if f.lower().endswith(".cue")
            }
            for f in sorted(entries):
                full_p = os.path.join(rom_dir, f)
                low = f.lower()
                if os.path.isfile(full_p) and low.endswith(meta["exts"]):
                    # Skip secondary .bin tracks when a .cue sheet is present
                    if low.endswith(".bin") and any(low.startswith(st) for st in cue_stems):
                        continue
                    try:
                        sz = os.path.getsize(full_p)
                    except Exception:
                        sz = 0
                    roms.append({
                        "name": f,
                        "path": full_p,
                        "size": sz,
                        "size_label": _fmt_size(sz),
                    })
                elif os.path.isdir(full_p) and f.lower() not in ("update", "dlc", "images", "videos", "manuals"):
                    # Detect extracted folder games (PS3 PS3_GAME, Xbox 360 default.xex, Wii U code/)
                    if (
                        os.path.isdir(os.path.join(full_p, "PS3_GAME"))
                        or os.path.isfile(os.path.join(full_p, "default.xex"))
                        or os.path.isdir(os.path.join(full_p, "code"))
                    ):
                        roms.append({
                            "name": f,
                            "path": full_p,
                            "size": 0,
                            "size_label": "Folder",
                        })

        updates = os.listdir(upd_dir) if os.path.isdir(upd_dir) else []
        dlcs = os.listdir(dlc_dir) if os.path.isdir(dlc_dir) else []
        total_roms += len(roms)
        audit[sfolder] = {
            "console": cname,
            "rom_dir": rom_dir,
            "roms": roms,
            "updates": updates,
            "dlcs": dlcs,
        }
    logger.log("INFO", f"RetroBat library scan complete: {total_roms} local ROM(s) indexed.")
    return audit


installed_audit_cache = scan_retrobat_library()


def indent_xml(elem, level=0):
    i = "\n" + level * "  "
    if len(elem):
        if not elem.text or not elem.text.strip():
            elem.text = i + "  "
        if not elem.tail or not elem.tail.strip():
            elem.tail = i
        for child in elem:
            indent_xml(child, level + 1)
        if not elem.tail or not elem.tail.strip():
            elem.tail = i
    else:
        if level and (not elem.tail or not elem.tail.strip()):
            elem.tail = i


def update_retrobat_gamelist(system_folder: str, game_entry: dict):
    rom_dir = get_console_rom_dir(system_folder)
    gamelist_path = os.path.join(rom_dir, "gamelist.xml")
    if os.path.exists(gamelist_path):
        try:
            root = ET.parse(gamelist_path).getroot()
        except Exception:
            root = ET.Element("gameList")
    else:
        root = ET.Element("gameList")

    rom_rel = f"./{game_entry['filename']}"
    for g in root.findall("game"):
        p = g.find("path")
        if p is not None and p.text == rom_rel:
            return

    game_el = ET.SubElement(root, "game")
    ET.SubElement(game_el, "path").text = rom_rel
    ET.SubElement(game_el, "name").text = game_entry["title"]
    ET.SubElement(game_el, "desc").text = (
        f"Source: Minerva Archive | Version: {game_entry.get('latest_version', '1.0')}"
    )
    indent_xml(root)
    ET.ElementTree(root).write(gamelist_path, encoding="utf-8", xml_declaration=True)
    logger.log("INFO", f"Updated RetroBat gamelist.xml for {game_entry['title']} ({system_folder})")


def compute_crc32(filepath: str) -> str:
    crc = 0
    with open(filepath, "rb") as f:
        while chunk := f.read(65536):
            crc = zlib.crc32(chunk, crc)
    return f"{crc & 0xFFFFFFFF:08X}"


def export_playnite_extension(playnite_root: str, retrobat_root: str) -> str:
    ext_dir = os.path.join(playnite_root, "Extensions", "ArgonRetroBatBridge")
    os.makedirs(ext_dir, exist_ok=True)

    manifest_yaml = {
        "Id": "Argon_RetroBat_Bridge",
        "Name": "Argon RetroBat & Emulator Sync Bridge",
        "Author": "Argon OLED Suite",
        "Version": "3.0.0",
        "Module": "ArgonBridge.psm1",
        "Type": "Script",
    }
    with open(os.path.join(ext_dir, "extension.yaml"), "w", encoding="utf-8") as f:
        yaml.dump(manifest_yaml, f)

    platform_map_lines = "\n".join(
        f'        "{meta["folder"]}" = "{meta["playnite_platform"]}"'
        for meta in RETROBAT_SYSTEMS.values()
    )
    escaped_roms_root = os.path.join(retrobat_root, "roms").replace('"', '`"')

    ps_script = f'''function global:GetMainMenuItems() {{
    param($menuArgs)
    $menuItem = New-Object Playnite.SDK.Plugins.ScriptMainMenuItem
    $menuItem.Description = "Sync Installed Games from Argon RetroBat Library"
    $menuItem.FunctionName = "Invoke-ArgonRetroBatSync"
    $menuItem.MenuSection = "@Argon OLED Suite"
    return $menuItem
}}

function global:Invoke-ArgonRetroBatSync() {{
    param($scriptMainMenuItemActionArgs)
    $romsRoot = "{escaped_roms_root}"
    if (-Not (Test-Path $romsRoot)) {{
        $PlayniteApi.Dialogs.ShowErrorMessage("RetroBat roms folder not found at: $romsRoot", "Argon Sync")
        return
    }}
    $platformMap = @{{
{platform_map_lines}
    }}
    $skipExts = @(".xml", ".txt", ".png", ".jpg", ".jpeg", ".json", ".m3u")
    $added = 0
    Get-ChildItem -Path $romsRoot -Directory | ForEach-Object {{
        $sysFolder = $_.Name.ToLower()
        $platName = $platformMap[$sysFolder]
        $files = Get-ChildItem -Path $_.FullName -File | Where-Object {{ $skipExts -notcontains $_.Extension.ToLower() }}
        $cueStems = @($files | Where-Object {{ $_.Extension.ToLower() -eq ".cue" }} | ForEach-Object {{ [System.IO.Path]::GetFileNameWithoutExtension($_.Name).ToLower() }})
        foreach ($f in $files) {{
            if ($f.Extension.ToLower() -eq ".bin" -and $cueStems.Count -gt 0) {{
                $fLow = $f.Name.ToLower()
                if ($cueStems | Where-Object {{ $fLow.StartsWith($_) }}) {{ continue }}
            }}
            $gameName = [System.IO.Path]::GetFileNameWithoutExtension($f.Name)
            $existing = $PlayniteApi.Database.Games | Where-Object {{ $_.Name -eq $gameName }}
            if (-Not $existing) {{
                $newGame = New-Object Playnite.SDK.Models.Game($gameName)
                $newGame.IsInstalled = $true
                $newGame.InstallDirectory = $f.DirectoryName
                if ($platName) {{
                    $plat = $PlayniteApi.Database.Platforms | Where-Object {{ $_.Name -eq $platName }} | Select-Object -First 1
                    if ($plat) {{ $newGame.PlatformIds = @($plat.Id) }}
                }}
                $PlayniteApi.Database.Games.Add($newGame)
                $added++
            }}
        }}
    }}
    $PlayniteApi.Dialogs.ShowMessage("Argon Sync Complete! Added $added new RetroBat titles to Playnite.", "Argon Bridge")
}}
'''
    with open(os.path.join(ext_dir, "ArgonBridge.psm1"), "w", encoding="utf-8") as f:
        f.write(ps_script)

    logger.log("INFO", f"Exported Playnite Bridge extension v3.0 to: {ext_dir}")
    return ext_dir


# =====================================================================
# 8. RESILIENT DOWNLOAD MANAGER (ATOMIC .PART, CANCEL & SAFE ZIP)
# =====================================================================
def find_fastest_mirror(mirror_urls: list) -> tuple:
    valid = [u for u in (mirror_urls or []) if isinstance(u, str) and u.startswith("http")]
    if not valid:
        return None, -1

    def _probe(url):
        start = time.time()
        try:
            resp = requests.head(url, headers=HTTP_HEADERS, timeout=4.0, allow_redirects=True)
            if resp.status_code in (403, 405):
                resp = requests.get(
                    url,
                    headers={**HTTP_HEADERS, "Range": "bytes=0-0"},
                    timeout=5.0,
                    stream=True,
                    allow_redirects=True,
                )
            latency = int((time.time() - start) * 1000)
            logger.log("INFO", f"Mirror probe {urllib.parse.urlparse(url).netloc}: {latency}ms (HTTP {resp.status_code})")
            if resp.status_code < 400:
                return latency, url
        except Exception as e:
            logger.log("WARNING", f"Mirror unreachable ({url[:48]}): {e}")
        return 999999, url

    with ThreadPoolExecutor(max_workers=min(4, len(valid))) as pool:
        results = list(pool.map(_probe, valid))
    results.sort(key=lambda x: x[0])
    best_lat, best_url = results[0]
    return best_url, (best_lat if best_lat < 999999 else -1)


class DownloadManager:
    def __init__(self):
        self.jobs = []
        self.cancel_flags = {}
        self.lock = threading.Lock()

    def list_jobs(self) -> list:
        with self.lock:
            return [dict(j) for j in self.jobs]

    def cancel(self, job_id: str):
        with self.lock:
            self.cancel_flags[job_id] = True
            for j in self.jobs:
                if j["id"] == job_id and j["status"] in ("queued", "probing", "downloading"):
                    j["status"] = "cancelling"

    def clear_finished(self):
        with self.lock:
            self.jobs = [
                j for j in self.jobs
                if j["status"] in ("queued", "probing", "downloading", "extracting", "cancelling")
            ]

    def cancel_all(self):
        with self.lock:
            for j in self.jobs:
                self.cancel_flags[j["id"]] = True

    def enqueue(self, title: str, mirrors: list, dest_folder: str, filename: str, gamelist_entry=None) -> str:
        job_id = f"dl_{int(time.time() * 1000)}_{len(self.jobs)}"
        job = {
            "id": job_id,
            "title": title,
            "filename": filename,
            "dest_folder": dest_folder,
            "status": "queued",
            "progress": 0.0,
            "speed_mbps": 0.0,
            "host": "",
            "error": "",
        }
        with self.lock:
            self.jobs.append(job)
            self.cancel_flags[job_id] = False
        threading.Thread(
            target=self._run_job,
            args=(job_id, mirrors, dest_folder, filename, gamelist_entry),
            daemon=True,
        ).start()
        return job_id

    def _update(self, job_id: str, **kwargs):
        with self.lock:
            for j in self.jobs:
                if j["id"] == job_id:
                    j.update(kwargs)
                    break

    def _run_job(self, job_id: str, mirrors: list, dest_folder: str, filename: str, gamelist_entry):
        global installed_audit_cache
        os.makedirs(dest_folder, exist_ok=True)
        dest_path = os.path.join(dest_folder, filename)
        part_path = dest_path + ".part"
        proc_id = job_id
        logger.start_process(proc_id, f"Downloading {filename}")
        self._update(job_id, status="probing")

        best_url, latency = find_fastest_mirror(mirrors)
        if not best_url:
            self._update(job_id, status="failed", error="No reachable mirrors found")
            logger.end_process(proc_id, "Failed - No mirror")
            return

        host = urllib.parse.urlparse(best_url).netloc
        self._update(job_id, status="downloading", host=f"{host} ({latency}ms)")

        try:
            start_t = time.time()
            with requests.get(best_url, headers=HTTP_HEADERS, stream=True, timeout=25) as r:
                r.raise_for_status()
                total = int(r.headers.get("content-length", 0))
                downloaded = 0
                with open(part_path, "wb") as f:
                    for chunk in r.iter_content(chunk_size=131072):
                        if self.cancel_flags.get(job_id):
                            raise InterruptedError("Cancelled by user")
                        if chunk:
                            f.write(chunk)
                            downloaded += len(chunk)
                            elapsed = max(time.time() - start_t, 0.1)
                            mb_s = (downloaded / (1024 * 1024)) / elapsed
                            prog = (downloaded / total) if total > 0 else 0.5
                            self._update(job_id, progress=min(prog, 0.99), speed_mbps=mb_s)

            os.replace(part_path, dest_path)

            if dest_path.lower().endswith(".zip") and config.get("auto_extract_zip", True) and zipfile.is_zipfile(dest_path):
                self._update(job_id, status="extracting")
                logger.log("PROCESS", f"Extracting {filename} into {dest_folder}...")
                abs_dest = os.path.abspath(dest_folder)
                with zipfile.ZipFile(dest_path, "r") as zf:
                    for member in zf.infolist():
                        target_member = os.path.abspath(os.path.join(abs_dest, member.filename))
                        if not target_member.startswith(abs_dest + os.sep) and target_member != abs_dest:
                            raise ValueError(f"Blocked unsafe ZIP path: {member.filename}")
                    zf.extractall(abs_dest)
                if config.get("delete_zip_after_extract", False):
                    try:
                        os.remove(dest_path)
                    except Exception:
                        pass

            if dest_path.lower().endswith(".torrent"):
                try:
                    os.startfile(dest_path)
                except Exception:
                    pass

            if gamelist_entry:
                update_retrobat_gamelist(gamelist_entry["system_folder"], gamelist_entry)

            installed_audit_cache = scan_retrobat_library()
            self._update(job_id, status="completed", progress=1.0)
            logger.end_process(proc_id, "Success")
        except InterruptedError:
            if os.path.exists(part_path):
                try:
                    os.remove(part_path)
                except Exception:
                    pass
            self._update(job_id, status="cancelled", error="Cancelled by user")
            logger.end_process(proc_id, "Cancelled")
        except Exception as e:
            if os.path.exists(part_path):
                try:
                    os.remove(part_path)
                except Exception:
                    pass
            self._update(job_id, status="failed", error=str(e))
            logger.end_process(proc_id, f"Error: {e}")
            logger.log("ERROR", f"Download failed from {best_url}: {e}")


download_mgr = DownloadManager()


# =====================================================================
# 9. LOCAL HTTP API & STATIC WEB SERVER
# =====================================================================
def build_state_payload() -> dict:
    rb_root = config.get("retrobat_root", r"C:\RetroBat")
    emulators = detect_installed_emulators(rb_root)
    total_roms = sum(len(v.get("roms", [])) for v in installed_audit_cache.values())
    with logger.lock:
        logs_copy = list(logger.history[-250:])
        procs_copy = dict(logger.active_processes)
        err_cnt = logger.error_count

    cfg_copy = copy.deepcopy(config)
    cfg_copy["_repo_presets"] = (
        sources_db.get("rom_repositories", [])
        + sources_db.get("update_dlc_repositories", [])
    )

    try:
        cpu_pct = round(psutil.cpu_percent(interval=None))
        ram_pct = round(psutil.virtual_memory().percent)
    except Exception:
        cpu_pct, ram_pct = 0, 0

    return {
        "config": cfg_copy,
        "systems": RETROBAT_SYSTEMS,
        "catalog": sources_db.get("catalog", []),
        "installed": installed_audit_cache,
        "emulators": emulators,
        "downloads": download_mgr.list_jobs(),
        "logs": logs_copy,
        "active_processes": procs_copy,
        "telemetry": {
            "cpu": cpu_pct,
            "ram": ram_pct,
            "total_roms": total_roms,
            "retrobat_ok": os.path.isdir(rb_root),
            "error_count": err_cnt,
        },
    }


def _pick_folder_native(initial_dir: str = "") -> str:
    """Opens a native Windows folder dialog using PowerShell/Shell or Tkinter."""
    if sys.platform == "win32":
        try:
            init = (initial_dir or config.get("retrobat_root", "C:\\")).replace("'", "''")
            ps = (
                "Add-Type -AssemblyName System.Windows.Forms; "
                "$d = New-Object System.Windows.Forms.FolderBrowserDialog; "
                f"if (Test-Path '{init}') {{ $d.SelectedPath = '{init}' }}; "
                "if ($d.ShowDialog() -eq 'OK') { Write-Output $d.SelectedPath }"
            )
            res = subprocess.run(
                ["powershell", "-NoProfile", "-STA", "-Command", ps],
                capture_output=True,
                text=True,
                creationflags=0x08000000,
                timeout=120,
            )
            chosen = (res.stdout or "").strip()
            if chosen:
                return chosen
        except Exception:
            pass
    try:
        import tkinter as tk
        from tkinter import filedialog
        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        chosen = filedialog.askdirectory(initialdir=initial_dir or None)
        root.destroy()
        return chosen or ""
    except Exception:
        return ""


def shutdown_cleanly():
    download_mgr.cancel_all()
    try:
        if HTTP_SERVER:
            threading.Thread(target=HTTP_SERVER.shutdown, daemon=True).start()
    except Exception:
        pass
    try:
        cur_proc = psutil.Process(os.getpid())
        for child in cur_proc.children(recursive=True):
            try:
                child.kill()
            except Exception:
                pass
    except Exception:
        pass
    os._exit(0)


class RetroAPIHandler(SimpleHTTPRequestHandler):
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

    def _send_bytes(self, raw: bytes, content_type: str, status=200):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Cache-Control", "max-age=3600")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path == "/":
            self.path = "/index.html"
            return super().do_GET()
        if parsed.path == "/favicon.ico":
            ensure_argon_icon()
            if os.path.exists(ICON_FILE):
                with open(ICON_FILE, "rb") as f:
                    return self._send_bytes(f.read(), "image/x-icon")
            return self._send_json({}, status=404)
        if parsed.path == "/api/state":
            return self._send_json(build_state_payload())
        if parsed.path == "/api/sources":
            return self._send_json(sources_db)
        if parsed.path == "/api/cover":
            qs = urllib.parse.parse_qs(parsed.query)
            title = qs.get("title", [""])[0]
            console = qs.get("console", [""])[0]
            url = qs.get("url", [""])[0]
            raw = get_cover_bytes(title, console, url)
            return self._send_bytes(raw, "image/png")
        return super().do_GET()

    def do_POST(self):
        global config, sources_db, installed_audit_cache
        parsed = urllib.parse.urlparse(self.path)
        length = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(length).decode("utf-8")) if length > 0 else {}
        cmd = parsed.path.replace("/api/", "")

        if cmd == "window_control":
            act = body.get("action", "")
            win = MAIN_WEBVIEW_WINDOW
            if act in ("hide_tray", "close_app") and not config.get("minimize_to_tray", False):
                threading.Timer(0.08, shutdown_cleanly).start()
                return self._send_json({"ok": True, "closing": True})
            if win is None:
                return self._send_json({"ok": True, "fallback_fullscreen": (act == "toggle_max")})
            try:
                if act == "minimize":
                    win.minimize()
                elif act == "toggle_max":
                    if getattr(win, "_is_maximized", False):
                        win.restore()
                        win._is_maximized = False
                    else:
                        win.maximize()
                        win._is_maximized = True
                elif act == "hide_tray":
                    win.hide()
                elif act == "toggle_on_top":
                    win.on_top = not bool(getattr(win, "on_top", False))
                    return self._send_json({"ok": True, "on_top": bool(win.on_top)})
            except Exception as e:
                logger.log("WARNING", f"Window control ({act}): {e}")
            return self._send_json({"ok": True, "on_top": bool(getattr(win, "on_top", False))})

        if cmd == "open_external":
            url = body.get("url", "")
            if url.startswith("http"):
                webbrowser.open(url)
            return self._send_json({"ok": True})

        if cmd == "save_appearance":
            for k in ("theme_preset", "theme_density", "theme_radius", "grid_zoom", "minimize_to_tray"):
                if k in body:
                    config[k] = body[k]
            save_json_file(CONFIG_FILE, config)
            return self._send_json({"ok": True})

        if cmd == "rescan_library":
            installed_audit_cache = scan_retrobat_library()
            total_roms = sum(len(v.get("roms", [])) for v in installed_audit_cache.values())
            return self._send_json({"ok": True, "total_roms": total_roms})

        if cmd == "auto_import_installed":
            proc_id = "auto_import_audit"
            logger.start_process(proc_id, "Auto-importing local RetroBat ROMs")
            existing_files = {g.get("filename", "").lower() for g in sources_db.get("catalog", [])}
            added = 0
            for cname, meta in RETROBAT_SYSTEMS.items():
                sf = meta["folder"]
                emu_name = config.get("selected_emulators", {}).get(sf) or meta["emulator"]
                rom_dir = get_console_rom_dir(sf)
                if not os.path.isdir(rom_dir):
                    continue
                for rfile in os.listdir(rom_dir):
                    if not rfile.lower().endswith(meta["exts"]):
                        continue
                    if rfile.lower() in existing_files:
                        continue
                    clean_title = os.path.splitext(rfile)[0]
                    compat = scrape_live_compatibility(clean_title, "", cname)
                    if not compat:
                        prof = EMULATOR_PROFILES.get(emu_name, {})
                        compat = {
                            emu_name: {
                                "status": "Playable",
                                "source": "Local RetroBat",
                                "notes": "Imported from local RetroBat installation.",
                                "config_format": prof.get("config_format", "ini"),
                                "config_rel_path": prof.get("config_rel_path", f"emulators/{sf}/{clean_title}.ini"),
                                "recommended_settings": {},
                            }
                        }
                    sources_db.setdefault("catalog", []).append({
                        "id": f"LOC-{sf.upper()}-{int(time.time()) % 10000}-{added + 1}",
                        "title": clean_title,
                        "console": cname,
                        "system_folder": sf,
                        "filename": rfile,
                        "latest_version": "1.0",
                        "cover_url": "",
                        "mirrors": meta.get("minerva_paths", []),
                        "torrent_magnet": "",
                        "update": None,
                        "dlc": [],
                        "compatibility": compat,
                    })
                    existing_files.add(rfile.lower())
                    added += 1
            save_json_file(SOURCES_FILE, sources_db)
            installed_audit_cache = scan_retrobat_library()
            logger.end_process(proc_id, f"Imported {added} ROM(s)")
            return self._send_json({"ok": True, "added": added})

        if cmd == "crc32":
            fp = body.get("path", "")
            if not fp or not os.path.isfile(fp):
                return self._send_json({"ok": False, "error": "File not found"}, status=404)
            proc_id = f"crc_{os.path.basename(fp)}"
            logger.start_process(proc_id, f"Computing CRC32 for {os.path.basename(fp)}")
            try:
                crc = compute_crc32(fp)
                size_mb = round(os.path.getsize(fp) / (1024 * 1024), 2)
                logger.end_process(proc_id, f"CRC32={crc}")
                return self._send_json({"ok": True, "crc32": crc, "size_mb": size_mb})
            except Exception as e:
                logger.end_process(proc_id, "Error")
                return self._send_json({"ok": False, "error": str(e)}, status=500)

        if cmd == "scrape_minerva":
            items = scrape_minerva_and_repos(
                body.get("query", ""),
                body.get("url", ""),
                body.get("console", ""),
                bool(body.get("include_all", False)),
            )
            return self._send_json({"ok": True, "items": items})

        if cmd == "download_scraped":
            item = body.get("item") or {}
            cname = body.get("console", "Xbox 360")
            sf = RETROBAT_SYSTEMS.get(cname, {}).get("folder", "xbox360")
            url = item.get("url", "")
            if "/rom?" in url:
                webbrowser.open(url)
                logger.log("INFO", f"Opened Minerva ROM page in browser: {url}")
                return self._send_json({"ok": True, "opened_browser": True})
            base_dir = get_console_rom_dir(sf)
            cat = item.get("category", "")
            dest_dir = (
                os.path.join(base_dir, "update")
                if "Update" in cat
                else (os.path.join(base_dir, "dlc") if "DLC" in cat else base_dir)
            )
            download_mgr.enqueue(item.get("title", "Download"), [url], dest_dir, item.get("filename", "rom.zip"))
            return self._send_json({"ok": True})

        if cmd == "add_scraped_to_catalog":
            item = body.get("item") or {}
            cname = body.get("console", "Xbox 360")
            sys_meta = RETROBAT_SYSTEMS.get(cname, {})
            sf = sys_meta.get("folder", "xbox360")
            emu_default = config.get("selected_emulators", {}).get(sf) or sys_meta.get("emulator", "Default")
            prof = EMULATOR_PROFILES.get(emu_default, {})
            clean_title = os.path.splitext(item.get("title", "New Game"))[0]
            new_entry = {
                "id": f"MIN-{int(time.time()) % 100000}",
                "title": clean_title,
                "console": cname,
                "system_folder": sf,
                "filename": item.get("filename", f"{clean_title}.zip"),
                "latest_version": "1.0",
                "cover_url": "",
                "mirrors": [item.get("url", "")],
                "torrent_magnet": item.get("url", "") if "Torrent" in item.get("category", "") else "",
                "update": None,
                "dlc": [],
                "compatibility": {
                    emu_default: {
                        "status": "Pending Scrape",
                        "source": "Minerva Archive",
                        "notes": "Imported from minerva-archive.org. Click 'Scrape Live' to pull compatibility data.",
                        "config_format": prof.get("config_format", "ini"),
                        "config_rel_path": prof.get("config_rel_path", f"emulators/{sf}.ini"),
                        "recommended_settings": {},
                    }
                },
            }
            sources_db.setdefault("catalog", []).append(new_entry)
            save_json_file(SOURCES_FILE, sources_db)
            logger.log("INFO", f"Added '{clean_title}' ({cname}) to catalog.")
            return self._send_json({"ok": True, "title": clean_title})

        if cmd == "download_game":
            gid = body.get("game_id")
            asset = body.get("asset_type", "game")
            game = next((g for g in sources_db.get("catalog", []) if g.get("id") == gid), None)
            if not game:
                return self._send_json({"ok": False, "error": "Game not found"}, status=404)
            rom_dir = get_console_rom_dir(game["system_folder"])

            def _handle_mirrors(title, mirrors, dest_dir, fname, gl_entry=None):
                direct = [m for m in mirrors if m.startswith("http") and not m.endswith("/")]
                if direct:
                    if any("/rom?" in m for m in direct):
                        webbrowser.open(direct[0])
                        return {"ok": True, "opened_browser": True}
                    download_mgr.enqueue(title, direct, dest_dir, fname, gl_entry)
                    return {"ok": True, "message": fname}
                dir_mirrors = [m for m in mirrors if m.endswith("/")]
                if dir_mirrors:
                    return {
                        "ok": True,
                        "redirect_scraper": True,
                        "url": dir_mirrors[0],
                        "query": title.split("(")[0].strip(),
                        "console": game.get("console", ""),
                    }
                return {"ok": False, "error": "No mirrors configured"}

            if asset == "game":
                return self._send_json(
                    _handle_mirrors(game["title"], game.get("mirrors", []), rom_dir, game["filename"], game)
                )
            elif asset == "update":
                upd = game.get("update")
                if not upd:
                    return self._send_json({"ok": False, "error": "No update patches listed"})
                return self._send_json(
                    _handle_mirrors(
                        f"{game['title']} Update",
                        upd.get("mirrors", []),
                        os.path.join(rom_dir, "update"),
                        upd["filename"],
                    )
                )
            elif asset == "dlc":
                dlcs = game.get("dlc", [])
                if not dlcs:
                    return self._send_json({"ok": False, "error": "No DLC listed"})
                for d in dlcs:
                    res = _handle_mirrors(
                        d["name"],
                        d.get("mirrors", []),
                        os.path.join(rom_dir, "dlc"),
                        d["filename"],
                    )
                    if res.get("redirect_scraper"):
                        return self._send_json(res)
                return self._send_json({"ok": True, "message": f"{len(dlcs)} DLC item(s)"})

        if cmd == "cancel_download":
            download_mgr.cancel(body.get("id", ""))
            return self._send_json({"ok": True})

        if cmd == "clear_downloads":
            download_mgr.clear_finished()
            return self._send_json({"ok": True})

        if cmd == "launch_game":
            gid = body.get("game_id")
            game = next((g for g in sources_db.get("catalog", []) if g.get("id") == gid), None)
            if not game:
                return self._send_json({"ok": False, "error": "Game not found"}, status=404)
            sf = game["system_folder"]
            rom_dir = get_console_rom_dir(sf)
            rom_path = os.path.join(rom_dir, game["filename"])
            rb_root = config.get("retrobat_root", r"C:\RetroBat")
            if not os.path.exists(rom_path):
                return self._send_json({"ok": False, "error": f"ROM not downloaded yet: {rom_path}"})
            emu_name = config.get("selected_emulators", {}).get(sf) or RETROBAT_SYSTEMS.get(game["console"], {}).get("emulator", "")
            emu_info = detect_installed_emulators(rb_root).get(emu_name, {})
            exe_path = emu_info.get("exe_path", "")
            if exe_path and os.path.isfile(exe_path):
                subprocess.Popen([exe_path, rom_path], cwd=os.path.dirname(exe_path), creationflags=0)
                logger.log("PROCESS", f"Launched {game['title']} via {emu_name}: {rom_path}")
                return self._send_json({"ok": True, "message": f"Launched via {emu_name}"})
            rb_exe = os.path.join(rb_root, "retrobat.exe")
            if os.path.isfile(rb_exe):
                subprocess.Popen([rb_exe], cwd=rb_root, creationflags=0)
                logger.log("PROCESS", f"Launched RetroBat frontend for {game['title']}")
                return self._send_json({"ok": True, "message": "Launched RetroBat frontend"})
            return self._send_json({"ok": False, "error": f"No emulator executable found for {emu_name}"})

        if cmd == "launch_retrobat":
            rb_root = config.get("retrobat_root", r"C:\RetroBat")
            rb_exe = os.path.join(rb_root, "retrobat.exe")
            if os.path.isfile(rb_exe):
                subprocess.Popen([rb_exe], cwd=rb_root, creationflags=0)
                logger.log("PROCESS", f"Launched RetroBat: {rb_exe}")
                return self._send_json({"ok": True})
            return self._send_json({"ok": False, "error": f"retrobat.exe not found in {rb_root}"})

        if cmd == "open_game_folder":
            gid = body.get("game_id")
            game = next((g for g in sources_db.get("catalog", []) if g.get("id") == gid), None)
            if game:
                rom_dir = get_console_rom_dir(game["system_folder"])
                if sys.platform == "win32":
                    os.startfile(rom_dir)
            return self._send_json({"ok": True})

        if cmd == "scrape_compatibility":
            gid = body.get("game_id")
            game = next((g for g in sources_db.get("catalog", []) if g.get("id") == gid), None)
            if not game:
                return self._send_json({"ok": False, "error": "Game not found"}, status=404)
            profiles = scrape_live_compatibility(game["title"], game.get("id", ""), game.get("console", ""))
            if profiles:
                game.setdefault("compatibility", {}).update(profiles)
                save_json_file(SOURCES_FILE, sources_db)
                return self._send_json({"ok": True, "count": len(profiles)})
            return self._send_json({"ok": False, "error": "No matching live compatibility profile found"})

        if cmd == "preview_emu_config":
            gid = body.get("game_id")
            emu = body.get("emulator")
            game = next((g for g in sources_db.get("catalog", []) if g.get("id") == gid), None)
            prof = (game or {}).get("compatibility", {}).get(emu)
            if not prof:
                return self._send_json({"ok": False, "error": "No compatibility profile found"})
            target, fmt, exists, preview = render_emulator_config_output(config.get("retrobat_root", r"C:\RetroBat"), prof)
            return self._send_json({"ok": True, "target_path": target, "format": fmt, "exists": exists, "preview": preview})

        if cmd == "apply_emu_config":
            gid = body.get("game_id")
            emu = body.get("emulator")
            game = next((g for g in sources_db.get("catalog", []) if g.get("id") == gid), None)
            prof = (game or {}).get("compatibility", {}).get(emu)
            if not prof:
                return self._send_json({"ok": False, "error": "No compatibility profile found"})
            try:
                written = apply_emulator_settings(config.get("retrobat_root", r"C:\RetroBat"), prof)
                return self._send_json({"ok": True, "target_path": written})
            except Exception as e:
                logger.log("ERROR", f"Config injection error: {e}")
                return self._send_json({"ok": False, "error": str(e)}, status=500)

        if cmd == "save_game":
            orig_id = body.get("orig_id", "")
            new_id = body.get("id", "").strip() or f"ARG-{int(time.time()) % 100000}"
            cname = body.get("console", "Xbox 360")
            sf = RETROBAT_SYSTEMS.get(cname, {}).get("folder", "xbox360")
            cat = sources_db.setdefault("catalog", [])
            existing = next((g for g in cat if g.get("id") == orig_id), None) if orig_id else None
            if existing:
                existing["id"] = new_id
                existing["title"] = body.get("title", existing["title"])
                existing["console"] = cname
                existing["system_folder"] = sf
                existing["filename"] = body.get("filename", existing["filename"])
                existing["latest_version"] = body.get("latest_version", "1.0")
                existing["cover_url"] = body.get("cover_url", "")
                existing["mirrors"] = body.get("mirrors", [])
            else:
                emu_def = config.get("selected_emulators", {}).get(sf) or RETROBAT_SYSTEMS.get(cname, {}).get("emulator", "Default")
                cat.append({
                    "id": new_id,
                    "title": body.get("title", "Untitled"),
                    "console": cname,
                    "system_folder": sf,
                    "filename": body.get("filename", "game.iso"),
                    "latest_version": body.get("latest_version", "1.0"),
                    "cover_url": body.get("cover_url", ""),
                    "mirrors": body.get("mirrors", []),
                    "torrent_magnet": "",
                    "update": None,
                    "dlc": [],
                    "compatibility": {
                        emu_def: {
                            "status": "Pending Scrape",
                            "source": "Manual Entry",
                            "notes": "Added manually.",
                            "config_format": EMULATOR_PROFILES.get(emu_def, {}).get("config_format", "ini"),
                            "config_rel_path": EMULATOR_PROFILES.get(emu_def, {}).get("config_rel_path", f"emulators/{sf}.ini"),
                            "recommended_settings": {},
                        }
                    },
                })
            save_json_file(SOURCES_FILE, sources_db)
            return self._send_json({"ok": True, "id": new_id})

        if cmd == "delete_game":
            gid = body.get("game_id")
            sources_db["catalog"] = [g for g in sources_db.get("catalog", []) if g.get("id") != gid]
            save_json_file(SOURCES_FILE, sources_db)
            return self._send_json({"ok": True})

        if cmd == "save_sources":
            sources_db = body
            save_json_file(SOURCES_FILE, sources_db)
            return self._send_json({"ok": True})

        if cmd == "reset_sources":
            sources_db = copy.deepcopy(DEFAULT_SOURCES)
            save_json_file(SOURCES_FILE, sources_db)
            return self._send_json({"ok": True})

        if cmd == "save_paths":
            for k in ("retrobat_root", "playnite_root", "auto_extract_zip", "delete_zip_after_extract", "custom_console_paths", "selected_emulators"):
                if k in body:
                    config[k] = body[k]
            save_json_file(CONFIG_FILE, config)
            installed_audit_cache = scan_retrobat_library()
            return self._send_json({"ok": True})

        if cmd == "install_playnite_plugin":
            pn = body.get("playnite_root", "").strip() or config.get("playnite_root", "")
            rb = body.get("retrobat_root", "").strip() or config.get("retrobat_root", "")
            if not pn:
                return self._send_json({"ok": False, "error": "Playnite AppData path is required"})
            try:
                ext_path = export_playnite_extension(pn, rb)
                return self._send_json({"ok": True, "path": ext_path})
            except Exception as e:
                return self._send_json({"ok": False, "error": str(e)}, status=500)

        if cmd == "pick_folder":
            chosen = _pick_folder_native(body.get("initial", ""))
            return self._send_json({"ok": bool(chosen), "path": chosen})

        if cmd == "clear_logs":
            with logger.lock:
                logger.history.clear()
                logger.error_count = 0
            logger.log("INFO", "Log console cleared by user.")
            return self._send_json({"ok": True})

        if cmd == "open_log_file":
            if os.path.exists(LOG_FILE) and sys.platform == "win32":
                subprocess.Popen(["notepad.exe", LOG_FILE], creationflags=0)
            return self._send_json({"ok": True})

        return self._send_json({"ok": False, "error": f"Unknown API endpoint: {cmd}"}, status=404)


# =====================================================================
# 10. FRAMELESS DESKTOP SHELL (PYWEBVIEW + TRAY + EDGE APP FALLBACK)
# =====================================================================
def find_available_port(preferred: int) -> int:
    for p in (preferred, 0):
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                s.bind(("127.0.0.1", p))
                return s.getsockname()[1]
        except OSError:
            continue
    return 48930


def open_desktop_app_fallback(url: str):
    edge_paths = [
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        shutil.which("msedge"),
        shutil.which("chrome"),
    ]
    for path in edge_paths:
        if path and os.path.exists(path):
            try:
                subprocess.Popen([path, f"--app={url}", "--window-size=1480,920"], creationflags=0)
                return
            except Exception:
                pass
    webbrowser.open(url)


def restore_or_open_window(app_url: str):
    if MAIN_WEBVIEW_WINDOW is not None:
        try:
            MAIN_WEBVIEW_WINDOW.show()
            MAIN_WEBVIEW_WINDOW.restore()
            return
        except Exception:
            pass
    open_desktop_app_fallback(app_url)


def main():
    global MAIN_WEBVIEW_WINDOW, HTTP_SERVER
    setup_single_instance_and_job_object()
    set_windows_app_id()
    tray_img = ensure_argon_icon()

    port = find_available_port(int(config.get("gui_port", 48930)))
    HTTP_SERVER = ThreadingHTTPServer(("127.0.0.1", port), RetroAPIHandler)
    threading.Thread(target=HTTP_SERVER.serve_forever, daemon=True).start()
    app_url = f"http://127.0.0.1:{port}/index.html"
    logger.log("INFO", f"Argon RetroManager Web UI serving at {app_url}")

    def _quit_tray(icon, item):
        try:
            icon.stop()
        except Exception:
            pass
        shutdown_cleanly()

    def _tray_rescan(icon, item):
        global installed_audit_cache
        installed_audit_cache = scan_retrobat_library()

    def _tray_launch_rb(icon, item):
        rb_root = config.get("retrobat_root", r"C:\RetroBat")
        rb_exe = os.path.join(rb_root, "retrobat.exe")
        if os.path.isfile(rb_exe):
            subprocess.Popen([rb_exe], cwd=rb_root, creationflags=0)

    tray_menu = pystray.Menu(
        pystray.MenuItem("Open Argon RetroManager", lambda icon, item: restore_or_open_window(app_url), default=True),
        pystray.MenuItem("Rescan RetroBat Library", _tray_rescan),
        pystray.MenuItem("Launch RetroBat", _tray_launch_rb),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Quit Argon RetroManager", _quit_tray),
    )
    tray = pystray.Icon("ArgonRetroManager", tray_img, "Argon RetroManager", tray_menu)
    threading.Thread(target=tray.run, daemon=True).start()

    try:
        import webview

        MAIN_WEBVIEW_WINDOW = webview.create_window(
            "Argon RetroManager",
            app_url,
            width=1480,
            height=920,
            min_size=(1120, 740),
            frameless=True,
            easy_drag=False,
            background_color="#000000",
        )

        def _on_closing():
            if config.get("minimize_to_tray", False):
                MAIN_WEBVIEW_WINDOW.hide()
                return False
            shutdown_cleanly()
            return True

        MAIN_WEBVIEW_WINDOW.events.closing += _on_closing
        webview.start()
        shutdown_cleanly()
    except ImportError:
        logger.log("WARNING", "pywebview not installed; falling back to Edge --app window.")
        open_desktop_app_fallback(app_url)
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            shutdown_cleanly()


if __name__ == "__main__":
    main()

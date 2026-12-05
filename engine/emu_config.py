# Neon Retro Manager — Emulator Detection, Config Injection, Covers & Playnite Bridge
import configparser
import copy
import io
import json
import os
import re
import subprocess
import threading
import urllib.parse
import xml.etree.ElementTree as ET

import requests
import yaml
from PIL import Image, ImageDraw

from engine.library_manager import SYSTEM_BY_ID, SYSTEM_CATALOG, get_system_rom_dirs

HTTP_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
    )
}

EMULATOR_PROFILES = {
    "DuckStation": {"dirs": ["duckstation"], "exes": ["duckstation-qt-x64-ReleaseLTCG.exe", "duckstation.exe"], "config_rel_path": "emulators/duckstation/settings.ini", "config_format": "ini"},
    "PCSX2": {"dirs": ["pcsx2", "pcsx2-16"], "exes": ["pcsx2-qt.exe", "pcsx2.exe"], "config_rel_path": "emulators/pcsx2/inis/PCSX2.ini", "config_format": "ini"},
    "RPCS3": {"dirs": ["rpcs3"], "exes": ["rpcs3.exe"], "config_rel_path": "emulators/rpcs3/config/config.yml", "config_format": "yaml"},
    "ShadPS4": {"dirs": ["shadps4"], "exes": ["shadPS4.exe", "shadps4.exe"], "config_rel_path": "emulators/shadps4/user/config.toml", "config_format": "toml"},
    "PPSSPP": {"dirs": ["ppsspp"], "exes": ["PPSSPPWindows64.exe", "PPSSPPWindows.exe"], "config_rel_path": "emulators/ppsspp/memstick/PSP/SYSTEM/ppsspp.ini", "config_format": "ini"},
    "Vita3K": {"dirs": ["vita3k"], "exes": ["Vita3K.exe"], "config_rel_path": "emulators/vita3k/config.yml", "config_format": "yaml"},
    "xemu": {"dirs": ["xemu"], "exes": ["xemu.exe"], "config_rel_path": "emulators/xemu/xemu.toml", "config_format": "toml"},
    "Xenia Canary": {"dirs": ["xenia-canary", "xenia", "xenia-edge"], "exes": ["xenia_canary.exe", "xenia.exe", "xenia_edge.exe"], "config_rel_path": "emulators/xenia-canary/xenia-canary.config.toml", "config_format": "toml"},
    "Xenia": {"dirs": ["xenia", "xenia-canary"], "exes": ["xenia.exe", "xenia_canary.exe"], "config_rel_path": "emulators/xenia-canary/xenia-canary.config.toml", "config_format": "toml"},
    "Mesen": {"dirs": ["mesen"], "exes": ["Mesen.exe"], "config_rel_path": "emulators/mesen/settings.json", "config_format": "json"},
    "Snes9x": {"dirs": ["snes9x", "retroarch"], "exes": ["snes9x-x64.exe", "snes9x.exe", "retroarch.exe"], "config_rel_path": "emulators/snes9x/snes9x.conf", "config_format": "ini"},
    "RMG / Mupen64Plus": {"dirs": ["mupen64", "simple64", "gopher64", "project64"], "exes": ["RMG.exe", "simple64-gui.exe", "gopher64.exe", "Project64.exe"], "config_rel_path": "emulators/mupen64/mupen64plus.cfg", "config_format": "ini"},
    "Dolphin": {"dirs": ["dolphin-emu"], "exes": ["Dolphin.exe"], "config_rel_path": "emulators/dolphin-emu/User/Config/GFX.ini", "config_format": "ini"},
    "Cemu": {"dirs": ["cemu"], "exes": ["Cemu.exe"], "config_rel_path": "emulators/cemu/portable/settings.xml", "config_format": "json"},
    "Ryujinx": {"dirs": ["ryujinx", "eden", "citron", "sudachi", "yuzu"], "exes": ["Ryujinx.exe", "eden.exe", "citron.exe", "sudachi.exe", "yuzu.exe"], "config_rel_path": "emulators/ryujinx/Config.json", "config_format": "json"},
    "Eden / Yuzu": {"dirs": ["eden", "citron", "sudachi", "yuzu"], "exes": ["eden.exe", "citron.exe", "sudachi.exe", "yuzu.exe"], "config_rel_path": "emulators/eden/user/config/qt-config.ini", "config_format": "ini"},
    "Azahar": {"dirs": ["azahar", "lime3ds", "citra"], "exes": ["azahar.exe", "lime3ds.exe", "citra-qt.exe"], "config_rel_path": "emulators/azahar/user/config/qt-config.ini", "config_format": "ini"},
    "Flycast": {"dirs": ["flycast", "retroarch"], "exes": ["flycast.exe", "retroarch.exe"], "config_rel_path": "emulators/flycast/emu.cfg", "config_format": "ini"},
    "RetroArch": {"dirs": ["retroarch"], "exes": ["retroarch.exe"], "config_rel_path": "emulators/retroarch/retroarch.cfg", "config_format": "ini"},
}


def detect_installed_emulators(retrobat_root: str) -> dict:
    if not retrobat_root or not os.path.isdir(retrobat_root):
        return {
            name: {
                "installed": False,
                "dir": "",
                "exe_path": "",
                "config_rel_path": prof.get("config_rel_path", ""),
                "config_format": prof.get("config_format", "ini"),
            }
            for name, prof in EMULATOR_PROFILES.items()
        }
    emu_root = os.path.join(retrobat_root, "emulators")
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


def build_boxshelf_sync_map(config: dict) -> dict:
    """Produces { systems: { <boxshelf_id>: { romDirs, emulator } } } for Boxshelf sync."""
    rb_root = config.get("retrobat_root", "")
    installed_emus = detect_installed_emulators(rb_root)
    sel_emus = config.get("selected_emulators", {})
    systems_payload = {}
    for sys_def in SYSTEM_CATALOG:
        sid = sys_def["id"]
        bs_id = sys_def["boxshelf_id"]
        rom_dirs = [d for d in get_system_rom_dirs(config, sid) if os.path.isdir(d)]
        emu_name = sel_emus.get(sid) or sys_def["emulator"]
        emu_exe = (installed_emus.get(emu_name) or {}).get("exe_path", "")
        if rom_dirs or emu_exe:
            systems_payload[bs_id] = {"romDirs": rom_dirs, "emulator": emu_exe}
    return {"retrobat_root": rb_root, "systems": systems_payload}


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


def update_toml_text(existing_text: str, settings: dict) -> str:
    lines = existing_text.splitlines() if existing_text else []
    for section, kv in (settings or {}).items():
        if not isinstance(kv, dict):
            continue
        sec_header = f"[{section}]"
        sec_idx = None
        next_sec_idx = len(lines)
        for i, line in enumerate(lines):
            if line.strip() == sec_header:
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
        output_text = yaml.dump(_deep_merge(existing, settings), default_flow_style=False, sort_keys=False)
    elif fmt == "toml":
        existing_text = ""
        if exists:
            try:
                with open(target_path, "r", encoding="utf-8") as f:
                    existing_text = f.read()
            except Exception:
                existing_text = ""
        output_text = update_toml_text(existing_text, settings)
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
        output_text = json.dumps(_deep_merge(existing, settings), indent=4)

    return target_path, fmt, exists, output_text


def apply_emulator_settings(retrobat_root: str, emu_profile: dict) -> str:
    target_path, _, _, output_text = render_emulator_config_output(retrobat_root, emu_profile)
    os.makedirs(os.path.dirname(target_path), exist_ok=True)
    with open(target_path, "w", encoding="utf-8") as f:
        f.write(output_text)
    return target_path


def launch_rom(config: dict, sys_id: str, rom_path: str) -> str:
    rb_root = config.get("retrobat_root", "")
    sys_def = SYSTEM_BY_ID.get(sys_id, {})
    emu_name = config.get("selected_emulators", {}).get(sys_id) or sys_def.get("emulator", "")
    emu_info = detect_installed_emulators(rb_root).get(emu_name, {})
    exe_path = emu_info.get("exe_path", "")
    if exe_path and os.path.isfile(exe_path):
        subprocess.Popen([exe_path, rom_path], cwd=os.path.dirname(exe_path), creationflags=0)
        return f"Launched via {emu_name}"
    rb_exe = os.path.join(rb_root, "retrobat.exe")
    if os.path.isfile(rb_exe):
        subprocess.Popen([rb_exe], cwd=rb_root, creationflags=0)
        return "Launched RetroBat frontend"
    raise FileNotFoundError(f"No emulator executable found for {emu_name or sys_id}")


def sync_retrobat_gamelists(library_scan: dict) -> int:
    updated = 0
    for sid, sdata in (library_scan.get("systems") or {}).items():
        roms = sdata.get("roms", [])
        if not roms or not sdata.get("rom_dirs"):
            continue
        rom_dir = sdata["rom_dirs"][0]
        if not os.path.isdir(rom_dir):
            continue
        gl_path = os.path.join(rom_dir, "gamelist.xml")
        if os.path.exists(gl_path):
            try:
                root = ET.parse(gl_path).getroot()
            except Exception:
                root = ET.Element("gameList")
        else:
            root = ET.Element("gameList")

        existing_paths = {
            g.find("path").text
            for g in root.findall("game")
            if g.find("path") is not None and g.find("path").text
        }
        changed = False
        for r in roms:
            rel = f"./{r['name']}"
            if rel not in existing_paths:
                gel = ET.SubElement(root, "game")
                ET.SubElement(gel, "path").text = rel
                ET.SubElement(gel, "name").text = r.get("title") or r["name"]
                ET.SubElement(gel, "desc").text = "Managed by Neon Retro Manager"
                changed = True
                updated += 1
        if changed:
            os.makedirs(rom_dir, exist_ok=True)
            ET.indent(root, space="  ")
            ET.ElementTree(root).write(gl_path, encoding="utf-8", xml_declaration=True)
    return updated


def export_playnite_extension(playnite_root: str, retrobat_root: str) -> str:
    ext_dir = os.path.join(playnite_root, "Extensions", "NeonRetroBatBridge")
    os.makedirs(ext_dir, exist_ok=True)
    with open(os.path.join(ext_dir, "extension.yaml"), "w", encoding="utf-8") as f:
        yaml.dump({
            "Id": "Neon_RetroBat_Bridge",
            "Name": "Neon Retro Manager & RetroBat Sync Bridge",
            "Author": "Neon Retro Suite",
            "Version": "4.0.0",
            "Module": "NeonBridge.psm1",
            "Type": "Script",
        }, f)

    platform_map_lines = "\n".join(
        f'        "{s["id"]}" = "{s["playnite"]}"' for s in SYSTEM_CATALOG
    )
    escaped_roms_root = os.path.join(retrobat_root, "roms").replace('"', '`"')
    ps_script = f'''function global:GetMainMenuItems() {{
    param($menuArgs)
    $menuItem = New-Object Playnite.SDK.Plugins.ScriptMainMenuItem
    $menuItem.Description = "Sync Installed Games from Neon Retro Library"
    $menuItem.FunctionName = "Invoke-NeonRetroSync"
    $menuItem.MenuSection = "@Neon Retro Manager"
    return $menuItem
}}

function global:Invoke-NeonRetroSync() {{
    param($scriptMainMenuItemActionArgs)
    $romsRoot = "{escaped_roms_root}"
    if (-Not (Test-Path $romsRoot)) {{
        $PlayniteApi.Dialogs.ShowErrorMessage("RetroBat roms folder not found at: $romsRoot", "Neon Sync")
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
    $PlayniteApi.Dialogs.ShowMessage("Neon Sync Complete! Added $added new titles to Playnite.", "Neon Retro Manager")
}}
'''
    with open(os.path.join(ext_dir, "NeonBridge.psm1"), "w", encoding="utf-8") as f:
        f.write(ps_script)
    return ext_dir


_cover_locks = {}
_cover_meta_lock = threading.Lock()
LIBRETRO_MAP = {
    "psx": "Sony_-_PlayStation",
    "ps2": "Sony_-_PlayStation_2",
    "ps3": "Sony_-_PlayStation_3",
    "ps4": "Sony_-_PlayStation_4",
    "psp": "Sony_-_PlayStation_Portable",
    "psvita": "Sony_-_PlayStation_Vita",
    "xbox": "Microsoft_-_Xbox",
    "xbox360": "Microsoft_-_Xbox_360",
    "nes": "Nintendo_-_Nintendo_Entertainment_System",
    "snes": "Nintendo_-_Super_Nintendo_Entertainment_System",
    "n64": "Nintendo_-_Nintendo_64",
    "gamecube": "Nintendo_-_GameCube",
    "wii": "Nintendo_-_Wii",
    "wiiu": "Nintendo_-_Wii_U",
    "switch": "Nintendo_-_Switch",
    "gb": "Nintendo_-_Game_Boy",
    "gbc": "Nintendo_-_Game_Boy_Color",
    "gba": "Nintendo_-_Game_Boy_Advance",
    "nds": "Nintendo_-_Nintendo_DS",
    "3ds": "Nintendo_-_Nintendo_3DS",
    "dreamcast": "Sega_-_Dreamcast",
    "megadrive": "Sega_-_Mega_Drive_-_Genesis",
    "mastersystem": "Sega_-_Master_System_-_Mark_III",
    "gamegear": "Sega_-_Game_Gear",
    "saturn": "Sega_-_Saturn",
}


def get_cover_bytes(cache_dir: str, title: str, sys_id: str = "", explicit_url: str = "") -> bytes:
    os.makedirs(cache_dir, exist_ok=True)
    safe_name = "".join(c if c.isalnum() else "_" for c in f"{sys_id}_{title}")[:120]
    cache_path = os.path.join(cache_dir, f"{safe_name}.png")
    with _cover_meta_lock:
        lock = _cover_locks.setdefault(safe_name, threading.Lock())
    with lock:
        if os.path.exists(cache_path):
            try:
                with open(cache_path, "rb") as f:
                    return f.read()
            except Exception:
                pass
        urls = []
        if explicit_url and explicit_url.startswith("http"):
            urls.append(explicit_url)
        repo = LIBRETRO_MAP.get(sys_id)
        if repo and title:
            clean = re.sub(r"\s*\(.*?\)\s*", "", title).strip()
            enc = urllib.parse.quote(clean)
            urls.append(f"https://raw.githubusercontent.com/libretro-thumbnails/{repo}/master/Named_Boxarts/{enc}%20(USA).png")
            urls.append(f"https://raw.githubusercontent.com/libretro-thumbnails/{repo}/master/Named_Boxarts/{enc}.png")
        for u in urls:
            try:
                r = requests.get(u, headers=HTTP_HEADERS, timeout=4)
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

        size = (300, 400)
        ph = Image.new("RGBA", size, (8, 8, 10, 255))
        d = ImageDraw.Draw(ph)
        d.rectangle([(4, 4), (size[0] - 5, size[1] - 5)], outline=(42, 42, 50, 255), width=2)
        d.ellipse((110, 120, 190, 200), outline=(0, 240, 255, 170), width=3)
        d.ellipse((142, 152, 158, 168), fill=(255, 255, 255, 220))
        d.text((22, 235), (sys_id or "RETRO").upper()[:24], fill=(160, 160, 165, 255))
        d.text((22, 260), (title or "ROM")[:28], fill=(248, 248, 250, 255))
        buf = io.BytesIO()
        ph.save(buf, format="PNG")
        return buf.getvalue()

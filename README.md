# Neon Retro Manager

Unified **ROM Curator, Library Organizer, Emulator Configurator, and 3D Boxshelf Suite** built on:
- **[Monkey85/RomGoGetter](https://github.com/Monkey85/RomGoGetter)** (`community-edition` v0.18.3, MIT) + `aria2c.exe` (GPL-2.0-or-later)
- **[sassiestrhihno/boxshelf-source](https://github.com/sassiestrhihno/boxshelf-source)** (v1.82.0-beta.14, GPL-3.0)
- **Monochrome OLED + Toggleable Neon Accent Desktop Shell** (Electron + Python sidecar)

---

## Features

1. **RomGoGetter CE Pipeline (100% Headless + Web UI)**
   - **Setup & Sources**: Archive.org (with S3 keys & hash verification), LoLROMs, Minerva Archive (with selective subset `.torrent` generation via `aria2c.exe`), and local directories; Saved URL Groups + Health Check + Soft Reset.
   - **Group Generator**: Automated directory crawling for LoLROMs / Apache indexes and Minerva Archive roots.
   - **Selection & 1G1R Curation**: Dynamic Region & Language filtering before 1G1R best-revision selection, custom tag exclusions (`Demo`, `Beta`, `Proto`, `Kiosk`, `Update`, etc.), DAT/FixDAT matching & XML export, and Top-N + Max-GB budget (`RetroAchievements` / `IGDB`).
   - **Live Compatibility Matrix (9 Emulators)**: `RPCS3`, `Eden`, `PCSX2`, `Azahar`, `CEMU`, `Xenia`, `TeknoParrot`, `Vita3K`, `PPSSPP`.
   - **Multi-Slot Downloader**: 1–10 parallel slots, pause/resume/stop, atomic `.part` resume, MD5/Size/Name verification, and automatic post-download `.zip` extraction + RetroBat/Boxshelf sync.

2. **Unified Installed Vault & Dual-Mode Folder Organizer**
   - **Link-Only Mode (Default)**: Non-destructively links `C:\RetroBat` + custom extra ROM roots + per-console overrides across 25 systems.
   - **Safe Dry-Run Organizer Wizard**: Previews `Move` / `Copy` / `Extract` / `1G1R Dedup` actions with collision protection and undo history (`data/organizer_history.json`).
   - **Emulator Detection & Bridges**: Auto-detects 19+ emulators, previews & safely injects `TOML`, `YAML` (deep-merge), `INI`, and `JSON` configs, syncs RetroBat `gamelist.xml`, and exports the Playnite `NeonBridge.psm1` plugin.

3. **Built-In 3D Boxshelf (`Ctrl+B`)**
   - Full interactive 3D box-art shelf, case/disc inspector, PDF manual reader, and 3D Museum embedded directly inside the same frameless window with automatic folder & emulator sync.

---

## Quick Start

```bat
:: Launch in dev mode
"Start Neon Retro Manager.bat"

:: Run Python unit tests
python -m unittest discover -s engine/tests -v

:: Build portable Windows distribution
"Build Neon Retro Manager.bat"
```

## License & Attributions
- Combined distribution is licensed under **GNU GPL v3.0** (`LICENSE`).
- Upstream MIT and GPL-2.0+ notices for **RomGoGetter**, **aria2**, and **Boxshelf** are preserved in `third_party/`.

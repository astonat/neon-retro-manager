# Capability Map: Neon Retro Manager

| Module id | Responsibility | Depends on |
|---|---|---|
| `brand-logo` | Custom Neon Retro Manager logo (`.png`, `.svg`, multi-size `.ico`) & OLED/Neon design tokens | — |
| `rgg-core` | Forked `Monkey85/RomGoGetter` CE v0.18.3 decoupled into a headless Python engine + REST/SSE API + `aria2c.exe` | — |
| `library-organizer` | Multi-root installed game scanner, dual-mode Link-Only + Dry-Run Organizer Wizard, unified console map, RetroBat `gamelist.xml`, Playnite bridge, Emulator Config Injector (TOML/YAML/INI/JSON) | `rgg-core` |
| `neon-shell` | Frameless Electron host shell, window controls (`📌`/`—`/`▢`/`✕`), system tray, Python sidecar lifecycle manager, unified config sync | `brand-logo`, `rgg-core`, `library-organizer` |
| `neon-ui` | Full Neon Retro Manager web workspace (RomGoGetter Setup, Group Generator, Selection/1G1R/DAT/Top-N, 9-Emulator Compatibility, Multi-Slot Downloads, Installed Vault & Organizer, Emulators & Bridges, Theme Engine, Logs, `Ctrl+K`) | `neon-shell` |
| `boxshelf-embed` | Embedded `sassiestrhihno/boxshelf-source` 3D Shelf, Case Inspector, Manual Reader & Museum mounted inside the Electron shell + automatic `romDirs`/emulator/post-download scan sync | `neon-shell`, `library-organizer` |
| `packaging` | End-to-end verification + portable Windows `Neon Retro Manager.exe` bundle (Electron + PyInstaller sidecar + `aria2c.exe` + GPL-3.0 / MIT notices) | `neon-ui`, `boxshelf-embed` |

Build order: `brand-logo`, `rgg-core` -> `library-organizer` -> `neon-shell` -> `neon-ui`, `boxshelf-embed` -> `packaging`

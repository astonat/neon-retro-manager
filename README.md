# Argon RetroManager

> **Automated Emulation Vault, ROM Scraper, BIOS Verifier & Multi-Source Library Curator**

Argon RetroManager is a specialized desktop curator built for retro gaming enthusiasts. It streamlines ROM collection management, automated cover art retrieval, BIOS auditing, and multi-source game updates into a unified desktop suite.

---

## 🎮 Key Features

- **Multi-Source Ingestion:** Automated scraping and cataloging via customizable community sources defined in `argon_sources.json`.
- **Intelligent Cover Art Cache:** Local caching pipeline (`cover_cache/`) preserving metadata, box art, and screen captures for offline library browsing.
- **Auditing & Integrity:** Verifies BIOS images, ROM checksums (MD5/SHA1), and identifies missing system assets for emulators (RetroBat, PCSX2, RPCS3, Fightcade, etc.).
- **Silent Windows Execution:** Native `.pyw` windowless runner with built-in logging (`argon_retro.log`) and one-click PyInstaller distribution via `build_exe.bat`.

---

## 📂 Architecture

```
C:\RetroManager
├── Argon_RetroManager.pyw     # Primary GUI entrypoint
├── argon_retro.ico             # Application icon
├── argon_sources.json          # Source scrapers & download indexers
├── requirements.txt            # Runtime dependencies
├── build_exe.bat               # PyInstaller compilation workflow
├── web/                        # Web view & local asset renderers
└── cover_cache/                # High-speed local image cache
```

---

## 🚀 Getting Started

```bash
# Clone the repository
git clone https://github.com/astonat/Argon-RetroManager.git
cd Argon-RetroManager

# Install dependencies
pip install -r requirements.txt

# Run RetroManager
python Argon_RetroManager.pyw
```

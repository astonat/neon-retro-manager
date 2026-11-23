# -*- mode: python ; coding: utf-8 -*-

a = Analysis(
    ['Argon_RetroManager.pyw'],
    pathex=[],
    binaries=[],
    datas=[('web', 'web'), ('argon_retro.ico', '.')],
    hiddenimports=['webview', 'pystray', 'psutil', 'yaml', 'PIL', 'requests'],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['customtkinter'],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='Argon_RetroManager',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=['argon_retro.ico'],
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='Argon_RetroManager',
)

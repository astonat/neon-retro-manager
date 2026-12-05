# -*- mode: python ; coding: utf-8 -*-
import os

ROOT = os.path.abspath(os.path.join(SPECPATH, '..'))

a = Analysis(
    [os.path.join(ROOT, 'engine', 'server.py')],
    pathex=[ROOT],
    binaries=[],
    datas=[
        (os.path.join(ROOT, 'web'), 'web'),
        (os.path.join(ROOT, 'assets'), 'assets'),
        (os.path.join(ROOT, 'data', 'aria2c.exe'), 'data'),
    ],
    hiddenimports=[
        'engine.rgg_core',
        'engine.rgg_controller',
        'engine.library_manager',
        'engine.emu_config',
        'psutil',
        'yaml',
        'PIL',
        'requests',
        'rapidfuzz',
        'cloudscraper',
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['tkinter', 'customtkinter'],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='neon-engine',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=True,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='neon-engine',
)

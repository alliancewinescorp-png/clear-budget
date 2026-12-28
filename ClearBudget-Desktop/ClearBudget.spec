# -*- mode: python ; coding: utf-8 -*-
from PyInstaller.utils.hooks import collect_all

_heif_datas, _heif_bins, _heif_hidden = collect_all('pillow_heif')

a = Analysis(
    ['main.py'],
    pathex=[],
    binaries=_heif_bins,
    datas=_heif_datas,
    hiddenimports=['cryptography.hazmat.primitives.ciphers.aead', 'http.server', 'socketserver', *_heif_hidden],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['urllib.request', 'urllib3', 'requests', 'ftplib', 'smtplib', 'poplib', 'imaplib', 'xmlrpc'],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='ClearBudget',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=['icon.ico'],
)

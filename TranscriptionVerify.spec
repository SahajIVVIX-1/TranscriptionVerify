# -*- mode: python ; coding: utf-8 -*-
# Pure desktop Transcription Verify (no WebEngine, no HTML).

import sys
from pathlib import Path

block_cipher = None

repo_root = Path.cwd()

a = Analysis(
    ['main.py'],
    pathex=['src', '.'],
    binaries=[],
    datas=[
        ('assets/fonts', 'assets/fonts'),
        ('assets/fonts', 'fonts'),
        ('samples', 'samples'),
    ],
    hiddenimports=[
        'transcription_verify',
        'transcription_verify.app_paths',
        'transcription_verify.core',
        'transcription_verify.core.img_ops',
        'transcription_verify.core.visual_match',
        'transcription_verify.core.engine',
        'transcription_verify.ui',
        'transcription_verify.ui.desktop_app',
        'transcription_verify.utils',
        'transcription_verify.utils.font_loader',
        # Legacy shims for backward compatibility
        'app_paths',
        'img_ops',
        'visual_match',
        'verify_transcription',
        'kakko_desktop',
        # Qt & Vision
        'PySide6.QtCore',
        'PySide6.QtGui',
        'PySide6.QtWidgets',
        'shiboken6',
        'cv2',
        'numpy',
        'PIL',
        'PIL.Image',
        'PIL.ImageFont',
        'PIL.ImageDraw',
        'PIL.ImageOps',
        'PIL.ImageEnhance',
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        'scipy',
        'skimage',
        'matplotlib',
        'IPython',
        'tkinter',
        '_tkinter',
        'PySide6.QtWebEngineCore',
        'PySide6.QtWebEngineWidgets',
        'PySide6.QtWebEngineQuick',
        'PySide6.QtWebChannel',
        'PySide6.QtQml',
        'PySide6.QtQuick',
        'PySide6.scripts',
    ],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='TranscriptionVerify',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name='TranscriptionVerify',
)

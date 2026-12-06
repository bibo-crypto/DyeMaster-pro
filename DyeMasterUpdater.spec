# -*- mode: python ; coding: utf-8 -*-
"""Small standalone updater; it must not import the full DyeMaster GUI."""
import os
import sys
from PyInstaller.utils.hooks import collect_submodules

sys.path.insert(0, os.path.join(SPECPATH, "tools"))
from make_version_info import write_version_info

VERSION_RESOURCE = str(write_version_info(
    os.path.join(SPECPATH, "version.txt"),
    os.path.join(SPECPATH, "updater_version_info.txt"),
))

analysis = Analysis(
    ["updater_main.py"],
    pathex=["."],
    binaries=[],
    datas=[],
    hiddenimports=collect_submodules("encodings"),
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter", "pandas", "numpy", "openpyxl", "requests"],
    noarchive=False,
)

pyz = PYZ(analysis.pure)
exe = EXE(
    pyz,
    analysis.scripts,
    analysis.binaries,
    analysis.datas,
    [],
    name="DyeMasterUpdater",
    console=False,
    debug=False,
    strip=False,
    upx=False,
    icon="icon.ico",
    version=VERSION_RESOURCE,
)

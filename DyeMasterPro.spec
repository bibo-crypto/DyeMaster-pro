# -*- mode: python ; coding: utf-8 -*-
#
# Build with:   pyinstaller DyeMasterPro.spec --clean
#
# Uses --onedir (NOT --onefile) so PyInstaller never extracts files into
# a temporary _MEIxxxxxx folder.  This eliminates the
# "Failed to load Python DLL" / "Failed to import encodings module" errors
# that occur when the updater renames/replaces the exe between runs.
#
import os
import sys
from PyInstaller.utils.hooks import collect_all, collect_submodules

# Windows VERSIONINFO (company/product/description/version) generated from version.txt, which
# BUILD.bat sets from the release tag.  An exe without it is scored as more suspicious by
# reputation/ML antivirus engines.  A failure here must not break the build.
sys.path.insert(0, os.path.join(SPECPATH, 'tools'))
try:
    from make_version_info import write_version_info
    VERSION_RESOURCE = str(write_version_info(os.path.join(SPECPATH, 'version.txt'),
                                              os.path.join(SPECPATH, 'version_info.txt')))
except Exception as exc:
    print(f"[spec] version resource skipped: {exc}")
    VERSION_RESOURCE = None

datas = [
    ('version.txt',  '.'),       # bundled inside the folder; updater replaces it
    ('icon.ico',     '.'),
]
binaries       = []
hiddenimports  = [
    'app.gui', 'tkinter', '_tkinter',
    'PIL', 'PIL._tkinter_finder',
    'cryptography.hazmat.primitives.asymmetric.ed25519',
    'xml.etree.ElementTree', 'pickle', 'logging', 'datetime',
]
hiddenimports += collect_submodules('app')
hiddenimports += collect_submodules('ui')

# Packages that ship data files / dynamic imports PyInstaller can miss.
# (pandas / numpy / openpyxl were removed: the code never imports them,
#  and they added ~100 MB to every build and update download.)
for pkg in ('PIL', 'reportlab', 'pdfplumber', 'pdfminer', 'pypdfium2'):
    try:
        tmp = collect_all(pkg)
    except Exception as exc:          # package not installed -> skip, don't fail the build
        print(f"[spec] collect_all({pkg}) skipped: {exc}")
        continue
    datas         += tmp[0]
    binaries      += tmp[1]
    hiddenimports += tmp[2]

a = Analysis(
    ['main.py'],
    pathex=['.'],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=['runtime_tk_hook.py'],
    excludes=['pytest', 'pandas', 'numpy', 'openpyxl', 'matplotlib'],
    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],                     # <-- empty: binaries go into COLLECT (onedir)
    exclude_binaries=True,  # <-- key: keeps DLLs beside the exe
    name='DyeMasterPro',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,              # UPX can break DLL loading on some systems
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    contents_directory='.',       # keep version.txt beside the EXE for CI/updater compatibility
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=['icon.ico'],
    version=VERSION_RESOURCE,
)

# COLLECT puts everything (exe + DLLs + data) into dist/DyeMasterPro/
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name='DyeMasterPro',
)

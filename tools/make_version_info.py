"""Generate the Windows VERSIONINFO resource text for the PyInstaller executable.

A packaged exe with no version resource (no company/product/description) is scored as more
suspicious by reputation/ML antivirus engines.  The values come from the release version only
(the GitHub release tag stays the single version authority); no new identity is invented.
"""
import re
import sys
from pathlib import Path

COMPANY = "DyeMaster Pro"
PRODUCT = "DyeMaster Pro"
DESCRIPTION = "DyeMaster Pro - textile dyeing management"
EXE_NAME = "DyeMasterPro.exe"


def numeric_version(version: str) -> tuple:
    """'1.3.2' -> (1, 3, 2, 0); anything non-numeric falls back to zeros."""
    parts = [int(p) for p in re.findall(r"\d+", str(version).split("-")[0])[:4]]
    return tuple((parts + [0, 0, 0, 0])[:4])


def build_version_info_text(version: str) -> str:
    nums = numeric_version(version)
    dotted = ".".join(str(n) for n in nums)
    return f"""# UTF-8
VSVersionInfo(
  ffi=FixedFileInfo(
    filevers={nums},
    prodvers={nums},
    mask=0x3f,
    flags=0x0,
    OS=0x40004,
    fileType=0x1,
    subtype=0x0,
    date=(0, 0)
  ),
  kids=[
    StringFileInfo([
      StringTable(
        '040904B0',
        [StringStruct('CompanyName', {COMPANY!r}),
         StringStruct('FileDescription', {DESCRIPTION!r}),
         StringStruct('FileVersion', {dotted!r}),
         StringStruct('InternalName', 'DyeMasterPro'),
         StringStruct('LegalCopyright', {('Copyright (c) ' + COMPANY)!r}),
         StringStruct('OriginalFilename', {EXE_NAME!r}),
         StringStruct('ProductName', {PRODUCT!r}),
         StringStruct('ProductVersion', {dotted!r})])
    ]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
"""


def write_version_info(version_file: Path, output: Path) -> Path:
    version = Path(version_file).read_text(encoding="utf-8").strip() if Path(version_file).exists() else "0.0.0"
    output = Path(output)
    output.write_text(build_version_info_text(version), encoding="utf-8")
    return output


if __name__ == "__main__":
    root = Path(__file__).resolve().parents[1]
    print(write_version_info(root / "version.txt", root / "version_info.txt"))
    sys.exit(0)

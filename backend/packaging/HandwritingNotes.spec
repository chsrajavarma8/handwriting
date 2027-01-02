# PyInstaller spec: one-folder, windowed build of Handwriting Notes.
# Build with build.ps1 at the repository root (it builds the frontend first).
# -*- mode: python -*-
import sys
from pathlib import Path

from PIL import Image, ImageDraw
from PyInstaller.utils.hooks import collect_submodules
from PyInstaller.utils.win32.versioninfo import (
    FixedFileInfo,
    StringFileInfo,
    StringStruct,
    StringTable,
    VarFileInfo,
    VarStruct,
    VSVersionInfo,
)

HERE = Path(SPECPATH).resolve()  # noqa: F821 - provided by PyInstaller
BACKEND = HERE.parent
ROOT = BACKEND.parent
FRONTEND = ROOT / "frontend" / "dist"
if not (FRONTEND / "index.html").is_file():
    raise SystemExit("frontend/dist is missing: run 'npm run build' in frontend/ first (build.ps1 does this).")

# The app icon is drawn in code (no image files in the repository).
WORK = ROOT / "build"
WORK.mkdir(exist_ok=True)
ICON = WORK / "app.ico"
big = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
d = ImageDraw.Draw(big)
d.rounded_rectangle((0, 0, 255, 255), radius=48, fill=(28, 46, 130, 255))
d.line([(56, 176), (100, 96), (124, 92), (120, 156), (148, 160), (176, 100), (196, 128), (210, 140)],
       fill="white", width=16, joint="curve")
big.save(ICON, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])

# Shown by Windows under Properties > Details.
sys.path.insert(0, str(BACKEND))
from handwriting_notes import APP_NAME, PUBLISHER, WEBSITE, __version__  # noqa: E402

numbers = tuple(int(x) for x in __version__.split(".")) + (0,)
VERSION = VSVersionInfo(
    ffi=FixedFileInfo(filevers=numbers, prodvers=numbers),
    kids=[
        StringFileInfo([StringTable("040904B0", [
            StringStruct("CompanyName", PUBLISHER),
            StringStruct("FileDescription", APP_NAME),
            StringStruct("ProductName", APP_NAME),
            StringStruct("LegalCopyright", f"© 2027 {PUBLISHER}"),
            StringStruct("Comments", WEBSITE),
            StringStruct("FileVersion", __version__),
            StringStruct("ProductVersion", __version__),
        ])]),
        VarFileInfo([VarStruct("Translation", [0x0409, 1200])]),
    ],
)

a = Analysis(  # noqa: F821
    [str(HERE / "launch.py")],
    pathex=[str(BACKEND)],
    datas=[(str(FRONTEND), "frontend")],
    hiddenimports=collect_submodules("uvicorn") + ["multipart", "python_multipart"],
    excludes=["tkinter", "matplotlib", "pytest", "IPython"],
    noarchive=False,
)
pyz = PYZ(a.pure)  # noqa: F821
exe = EXE(  # noqa: F821
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="Handwriting Notes",
    version=VERSION,
    console=False,  # no console window: logs go to %LOCALAPPDATA%\HandwritingNotes\logs\app.log
    icon=str(ICON),
    upx=False,
)
coll = COLLECT(exe, a.binaries, a.datas, name="Handwriting Notes", upx=False)  # noqa: F821

# Second target: one portable file that unpacks itself to a temp folder on launch (slower first start,
# but nothing to install or unzip). Result: dist\HandwritingNotes-Portable.exe
onefile = EXE(  # noqa: F821
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="HandwritingNotes-Portable",
    version=VERSION,
    console=False,
    icon=str(ICON),
    upx=False,
    runtime_tmpdir=None,
)

# Builds one "Month-end tagging.exe" with everything in it: pyinstaller windows/app.spec
import re
from pathlib import Path

from PyInstaller.utils.win32.versioninfo import (
    FixedFileInfo, StringFileInfo, StringStruct, StringTable, VarFileInfo, VarStruct, VSVersionInfo)

ROOT = Path(SPECPATH).parent
NAME = "Month-end tagging"
VERSION = re.search(r'__version__ = "(.+)"', (ROOT / "app" / "__init__.py").read_text())[1]
numbers = tuple(int(n) for n in VERSION.split(".")) + (0,)
about = VSVersionInfo(
    ffi=FixedFileInfo(filevers=numbers, prodvers=numbers),
    kids=[StringFileInfo([StringTable("040904B0", [
        StringStruct("FileDescription", NAME), StringStruct("ProductName", NAME),
        StringStruct("FileVersion", VERSION), StringStruct("ProductVersion", VERSION)])]),
        VarFileInfo([VarStruct("Translation", [1033, 1200])])])

work = Analysis(
    [str(ROOT / "windows" / "run.py")], pathex=[str(ROOT)],
    datas=[(str(ROOT / "app" / "static"), "app/static")],
    excludes=["tkinter", "pytest", "openpyxl", "PIL", "pandas", "matplotlib", "IPython", "setuptools", "numpy.f2py", "pyarrow.tests"])
# Parts of Arrow that reading and writing Parquet files does not need.
unused = re.compile(r"arrow_(flight|substrait)|_flight|_substrait|_gcsfs|_s3fs|_azurefs|_hdfs|\.(h|hpp|pxd|pyx|lib|cc)$", re.I)
work.binaries = [b for b in work.binaries if not ("pyarrow" in b[0].lower() and unused.search(b[0]))]
work.datas = [d for d in work.datas if not ("pyarrow" in d[0].lower() and unused.search(d[0]))]

# Shown while the .exe unpacks itself; app/__main__.py takes it away when the window is there.
splash = Splash(str(ROOT / "windows" / "splash.png"), binaries=work.binaries, datas=work.datas, always_on_top=False)
EXE(
    PYZ(work.pure), work.scripts, work.binaries, work.datas, splash, splash.binaries,
    name=NAME, icon=str(ROOT / "windows" / "icon.ico"), version=about, console=False, upx=False)

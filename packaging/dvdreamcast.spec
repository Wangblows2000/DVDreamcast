# PyInstaller: one folder with DVDreamcast (window) and dvdreamcast-cli (console). Use build_linux.sh / build_windows.ps1.
import os
from PyInstaller.utils.hooks import collect_submodules

root = os.path.dirname(SPECPATH)
data = os.path.join(root, "dvdreamcast", "data")
exes, parts = [], []
for script, name, console in (("launch_gui.py", "DVDreamcast", False), ("launch_cli.py", "dvdreamcast-cli", True)):
    a = Analysis([os.path.join(SPECPATH, script)], pathex=[root], datas=[(data, "dvdreamcast/data")],
                 hiddenimports=collect_submodules("dvdreamcast"), excludes=["tkinter", "pytest"])
    exes.append(EXE(PYZ(a.pure), a.scripts, [], exclude_binaries=True, name=name, console=console, upx=False))
    parts += [a.binaries, a.datas]
COLLECT(*exes, *parts, name="DVDreamcast", upx=False)

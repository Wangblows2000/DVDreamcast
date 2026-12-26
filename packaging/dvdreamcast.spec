# One folder, two programs sharing it: DVDreamcast (window) and dvdreamcast-cli (console).
# Run through assemble.py, which adds the ffmpeg/ folder and makes the archive.
import re
import sys
from pathlib import Path
from PyInstaller.utils.hooks import collect_submodules

root = Path(SPECPATH).parent
pkg = Path(SPECPATH)

datas = [(str(f), str(f.parent.relative_to(root))) for f in (root / "dvdreamcast" / "data").rglob("*")
         if f.is_file() and "__pycache__" not in f.parts]

used = {"QtCore", "QtGui", "QtWidgets"}
import PySide6
excludes = ["PySide6." + f.name.split(".")[0] for f in Path(PySide6.__file__).parent.glob("Qt*.*")
            if f.suffix in (".pyd", ".so") and f.name.split(".")[0] not in used]
excludes += ["tkinter", "unittest", "pydoc_data", "pytest", "_pytest", "IPython", "matplotlib", "scipy",
             "setuptools", "pip", "numpy.f2py", "numpy.distutils"]

# Qt files that widgets never load (software OpenGL, QML/Quick, PDF, on-screen keyboard, translations, ...)
UNUSED = re.compile(r"opengl32sw|d3dcompiler|(Qt6|libQt6)(Qml|Quick|Pdf|VirtualKeyboard|Multimedia|WebEngine|3D)"
                    r"|virtualkeyboard|imageformats[\\/](lib)?qpdf|[\\/]translations[\\/]|plugins[\\/](tls|networkinformation)[\\/]",
                    re.I)

entries = []
for script, name, console in (("launch_gui.py", "DVDreamcast", False), ("launch_cli.py", "dvdreamcast-cli", True)):
    a = Analysis([str(pkg / script)], pathex=[str(root)], datas=datas,
                 hiddenimports=collect_submodules("dvdreamcast"), excludes=excludes,
                 runtime_hooks=[str(pkg / "rthook_env.py")])
    a.binaries = [b for b in a.binaries if not UNUSED.search(b[0])]
    if sys.platform.startswith("linux"):
        # GTK theme glue would drag in this machine's GTK/glib (and require its glibc)
        a.binaries = [b for b in a.binaries if "libqgtk3" not in b[0]]
        # Desktop libraries (glib, fontconfig, X11, GL, libstdc++, ...) come from the user's system; only the
        # rarely installed X11 helpers, which build_linux.sh unpacks outside /usr, are bundled.
        a.binaries = [b for b in a.binaries if not b[1].startswith(("/usr/", "/lib/", "/lib64/"))]
    a.datas = [d for d in a.datas if not UNUSED.search(d[0])]
    exe = EXE(PYZ(a.pure), a.scripts, [], exclude_binaries=True, name=name, console=console, upx=False)
    entries += [exe, a.binaries, a.datas]

COLLECT(*entries, name="DVDreamcast", upx=False)

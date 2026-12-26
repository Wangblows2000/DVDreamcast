# Linux: programs we start (bundled ffmpeg, xdg-open, the web browser) must see the user's own library path,
# not the one PyInstaller set for this process.
import os, sys

if sys.platform.startswith("linux"):
    _orig = os.environ.pop("LD_LIBRARY_PATH_ORIG", None)
    if _orig is None:
        os.environ.pop("LD_LIBRARY_PATH", None)
    else:
        os.environ["LD_LIBRARY_PATH"] = _orig

"""PyInstaller build + bundled ffmpeg + smoke test + archive. Called by build_windows.ps1 / build_linux.sh."""
import argparse, os, shutil, subprocess, sys, tarfile, zipfile
from pathlib import Path

ap = argparse.ArgumentParser()
ap.add_argument("--work", required=True, help="folder for PyInstaller's work and output")
ap.add_argument("--ffmpeg-bin", required=True)
ap.add_argument("--ffmpeg-license", required=True)
ap.add_argument("--archive", required=True, help=".zip or .tar.gz to write")
args = ap.parse_args()

here = Path(__file__).resolve().parent
work = Path(args.work).resolve()
exe = ".exe" if os.name == "nt" else ""
app = work / "dist" / "DVDreamcast"

subprocess.run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--log-level", "WARN",
                "--workpath", str(work / "build"), "--distpath", str(work / "dist"),
                str(here / "dvdreamcast.spec")], check=True)

ff = app / "ffmpeg"
ff.mkdir(exist_ok=True)
for n in ("ffmpeg", "ffprobe"):
    shutil.copy2(Path(args.ffmpeg_bin) / (n + exe), ff / (n + exe))
shutil.copy2(args.ffmpeg_license, ff / "LICENSE.txt")
(ff / "SOURCE.txt").write_text(
    "ffmpeg and ffprobe are unmodified GPL builds from https://github.com/BtbN/FFmpeg-Builds\n"
    "FFmpeg source code: https://github.com/FFmpeg/FFmpeg\n"
    "They are separate programs that DVDreamcast runs.\n", encoding="utf-8")
start = "DVDreamcast.exe" if exe else "DVDreamcast (in a terminal: ./DVDreamcast)"
(app / "START HERE.txt").write_text(
    f"Unpack the whole folder, then start {start}.\n"
    f"Keep the files together. Command line: dvdreamcast-cli{exe} --help\n", encoding="utf-8")

# the package must work on its own: no DVDC_FFMPEG, no ffmpeg on PATH
env = {k: v for k, v in os.environ.items() if k not in ("DVDC_FFMPEG", "LD_LIBRARY_PATH", "PYTHONPATH")}
subprocess.run([str(app / ("dvdreamcast-cli" + exe)), "--version"], check=True, env=env)
assert any(app.rglob("player.bin")) or not (here.parent / "dvdreamcast" / "data" / "player.bin").exists()
if not any(app.rglob("player.bin")):
    print("WARNING: dvdreamcast/data/player.bin is missing from the source; this package cannot build discs.")

out = Path(args.archive).resolve()
out.parent.mkdir(parents=True, exist_ok=True)
tmp = work / out.name
files = sorted(app.rglob("*"))
if out.name.endswith(".zip"):
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for f in files:
            if f.is_file():
                z.write(f, Path("DVDreamcast") / f.relative_to(app))
else:
    with tarfile.open(tmp, "w:gz", compresslevel=6) as t:
        t.add(app, "DVDreamcast")
shutil.move(tmp, out)
size = sum(f.stat().st_size for f in files if f.is_file() and not f.is_symlink())
print(f"{out}: {out.stat().st_size / 1e6:.0f} MB ({size / 1e6:.0f} MB unpacked)")

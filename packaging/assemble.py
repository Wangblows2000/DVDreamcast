"""PyInstaller build + bundled ffmpeg + documents and licences + checks + archive. Called by build_windows.ps1 / build_linux.sh."""
import argparse, hashlib, importlib.metadata as md, mmap, os, platform, shutil, subprocess, sys, sysconfig, tarfile, zipfile
from pathlib import Path

ap = argparse.ArgumentParser()
ap.add_argument("--work", required=True, help="folder for PyInstaller's work and output")
ap.add_argument("--ffmpeg", required=True, help="folder made by get_ffmpeg.py")
ap.add_argument("--package-docs", help="folder PACKAGE/copyright with the licences of the bundled X11 libraries (Linux)")
ap.add_argument("--archive", required=True, help=".zip or .tar.gz to write")
args = ap.parse_args()

here = Path(__file__).resolve().parent
root = here.parent
work = Path(args.work).resolve()
ffmpeg = Path(args.ffmpeg).resolve()
windows = os.name == "nt"
exe = ".exe" if windows else ""
app = work / "dist" / "DVDreamcast"


FILM_TEST = """
from fractions import Fraction as F
from dvdreamcast.media import tools, video
print('ffmpeg for the package:', tools.find_ffmpeg(), flush=True)
fl, fps, *_ = video.field_filters('telecine', True, F(30000, 1001), {'repeat': 0, 'progressive': 0})
chain = video.filter_chain(video.VideoSpec(352, 240, fps, 24, 1000, '4:3', fl), 'NTSC')
tools.run(['-f', 'lavfi', '-i', 'testsrc2=s=720x480:r=24000/1001:d=1,telecine=pattern=23', '-vf', chain, '-frames:v', 20, '-f', 'null', '-'])
"""


def check_ffmpeg():
    """The pinned build, no DVD libraries, and everything the converter needs."""
    for n in ("ffmpeg", "ffprobe"):
        p = ffmpeg / "bin" / (n + exe)
        with open(p, "rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as m:
            bad = [s.decode() for s in (b"DVDCSS_METHOD", b"libdvdcss", b"--enable-libdvd") if m.find(s) >= 0]
        if bad:
            sys.exit(f"{p} contains a DVD library ({', '.join(bad)}). Use the build that get_ffmpeg.py downloads.")
    r = subprocess.run([str(ffmpeg / "bin" / ("ffmpeg" + exe)), "-hide_banner", "-filters"], capture_output=True, text=True, check=True)
    have = {x.split()[1] for x in r.stdout.splitlines() if len(x.split()) > 2}
    miss = {"cropdetect", "idet", "repeatfields"} - have
    if miss:
        sys.exit("ffmpeg lacks the filters " + ", ".join(sorted(miss)))
    # the converter's own check, then its longest filter chain (film with fixed 3:2 pulldown) on a second of test picture
    env = dict(os.environ, DVDC_FFMPEG=str(ffmpeg / "bin"))
    if subprocess.run([sys.executable, "-c", FILM_TEST], env=env, cwd=root).returncode:
        sys.exit("this ffmpeg cannot run the converter's filters, see above")


def licences():
    """licenses/ in the package: our collection plus the texts that belong to exactly the versions packed here."""
    out = app / "licenses"
    shutil.copytree(root / "dvdreamcast" / "data" / "licenses", out)
    for name in ("numpy", "Pillow", "pyinstaller"):
        d = md.distribution(name)
        files = [f for f in d.files or [] if ".dist-info/" in f.as_posix() and f.name.upper().startswith(("LICENSE", "COPYING"))]
        if not files:
            sys.exit(f"no licence text found for {name}")
        with open(out / f"{name}-LICENSE.txt", "w", encoding="utf-8") as o:
            for f in files:
                o.write(f"===== {name} {d.version}: {f.as_posix().split('.dist-info/')[1]} =====\n\n")
                o.write(Path(d.locate_file(f)).read_text(encoding="utf-8", errors="replace") + "\n\n")
    places = [Path(sys.base_prefix) / "LICENSE.txt", Path(sysconfig.get_path("stdlib")) / "LICENSE.txt"]
    text = next((p for p in places if p.is_file()), None)
    if text is None:
        sys.exit("no licence text found for Python")
    shutil.copy2(text, out / "Python-LICENSE.txt")
    for f in sorted(Path(args.package_docs).glob("*/copyright")) if args.package_docs else []:
        shutil.copy2(f, out / f"{f.parent.name}-copyright.txt")
    vs = "\n".join(f"  {n} {md.version(n)}" for n in ("numpy", "Pillow", "PySide6-Essentials", "shiboken6", "pyinstaller"))
    with open(out / "THIRD-PARTY-NOTICES.txt", "a", encoding="utf-8") as o:
        o.write(f"\nVersions in this package\n  Python {platform.python_version()}\n{vs}\n  ffmpeg: see ffmpeg/SOURCE.txt\n")


START = """DVDreamcast: turns a DVD-Video ISO image into a disc image for the Sega Dreamcast

START
  1. {unpack}
  2. {start}
  3. Follow the pages of the window. Nothing else has to be installed: ffmpeg is included.

WHICH DISC TYPE
  GDI  for drive emulators in the console (GDEMU, MODE) and for emulators. It cannot be burned to a CD-R.
  CDI  to burn on an 80 minute CD-R. The console must be able to start such discs (MIL-CD).

PLEASE KNOW
  - It has been tested in an emulator only. Nobody has tried it on a real console or with a burned CD-R yet.
  - Copy-protected DVDs are refused. The program does not remove protection.
  - Press B (Stop) on the console before you switch it off. Only then is your place in the film saved on the memory card.

MORE
  docs/USER_GUIDE.md     all steps, the buttons of the player, burning, problems and answers
  docs/LIMITATIONS.md    what the program cannot do
  LICENSE, licenses/     licences of DVDreamcast and of everything packed with it
  {cli}
  The .md files are plain text. Any text editor opens them.
"""


def documents():
    for f in ("LICENSE", "README.md"):                     # in the package the licence texts are in licenses/
        text = (root / f).read_text(encoding="utf-8").replace("dvdreamcast/data/licenses/", "licenses/")
        (app / f).write_text(text, encoding="utf-8")
    (app / "docs").mkdir(exist_ok=True)
    for f in (root / "docs").glob("*.md"):
        shutil.copy2(f, app / "docs" / f.name)
    text = START.format(
        unpack="Unpack the whole ZIP file first (right-click, \"Extract all\"). Do not start it from inside the ZIP." if windows else
               "Unpack the archive. Keep all files of the folder together.",
        start="Double-click DVDreamcast.exe. Windows may warn about an unknown publisher, because the program is not signed." if windows else
              "Start DVDreamcast, or in a terminal in this folder: ./DVDreamcast",
        cli=f"Command line: {'' if windows else './'}dvdreamcast-cli{exe} --help")
    (app / "START HERE.txt").write_text(text, encoding="utf-8", newline="\r\n" if windows else "\n")


def main():
    player = root / "dvdreamcast" / "data" / "player.bin"
    if not player.is_file():
        sys.exit("dvdreamcast/data/player.bin is missing: build the player first (docs/BUILDING.md)")
    check_ffmpeg()
    subprocess.run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--log-level", "WARN",
                    "--workpath", str(work / "build"), "--distpath", str(work / "dist"),
                    str(here / "dvdreamcast.spec")], check=True)
    ff = app / "ffmpeg"
    ff.mkdir(exist_ok=True)
    for n in ("ffmpeg", "ffprobe"):
        shutil.copy2(ffmpeg / "bin" / (n + exe), ff / (n + exe))
    for n in ("LICENSE.txt", "SOURCE.txt", "BUILD-INFO.txt"):
        shutil.copy2(ffmpeg / n, ff / n)
    licences()
    documents()

    # the package must work on its own: no DVDC_FFMPEG, no ffmpeg on PATH
    env = {k: v for k, v in os.environ.items() if k not in ("DVDC_FFMPEG", "LD_LIBRARY_PATH", "PYTHONPATH")}
    subprocess.run([str(app / ("dvdreamcast-cli" + exe)), "--version"], check=True, env=env)
    digest = hashlib.md5(player.read_bytes()).hexdigest()
    packed = [hashlib.md5(p.read_bytes()).hexdigest() for p in app.rglob("player.bin")]
    if packed != [digest]:
        sys.exit(f"the package holds another player.bin than the source: {packed}, expected {digest}")
    print("player.bin md5", digest)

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


if __name__ == "__main__":
    main()

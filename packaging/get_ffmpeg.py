"""Downloads the pinned ffmpeg for a package and unpacks it: get_ffmpeg.py FOLDER [--platform linux|win32]
Result: FOLDER/bin/ffmpeg and ffprobe, LICENSE.txt (GPL v3), BUILD-INFO.txt (the builder's own notes), SOURCE.txt.
Both builds have no DVD libraries: libdvdcss would be a tool against copy protection, which DVDreamcast must not contain.
Builds from BtbN/FFmpeg-Builds do contain it; do not go back to them. To change a version: new URL, new SHA-256, new source line."""
import argparse, hashlib, shutil, sys, tarfile, urllib.request, zipfile
from pathlib import Path

BUILDS = {
    "linux": dict(
        version="7.0.2", by="John Van Sickle, https://johnvansickle.com/ffmpeg/",
        url="https://johnvansickle.com/ffmpeg/releases/ffmpeg-7.0.2-amd64-static.tar.xz",
        sha256="abda8d77ce8309141f83ab8edf0596834087c52467f6badf376a6a2a4c87cf67",
        source="https://ffmpeg.org/releases/ffmpeg-7.0.2.tar.xz",
        members={"ffmpeg": "bin/ffmpeg", "ffprobe": "bin/ffprobe", "GPLv3.txt": "LICENSE.txt", "readme.txt": "BUILD-INFO.txt"}),
    "win32": dict(
        version="9.1 (essentials build)", by="Gyan Doshi, https://www.gyan.dev/ffmpeg/builds/",
        url="https://github.com/GyanD/codexffmpeg/releases/download/9.1/ffmpeg-9.1-essentials_build.zip",
        sha256="b9bbbb3acece000cbeec994f856649354e52c773807841e78908374b24d658fd",
        source="https://github.com/FFmpeg/FFmpeg/commit/74e4393595",
        members={"ffmpeg.exe": "bin/ffmpeg.exe", "ffprobe.exe": "bin/ffprobe.exe", "LICENSE": "LICENSE.txt",
                 "README.txt": "BUILD-INFO.txt"}),
}
SOURCE = """ffmpeg and ffprobe {version} in this folder are unmodified programs built by
{by}

Downloaded from   {url}
SHA-256           {sha256}
FFmpeg source     {source}
Libraries inside  names, versions and build options are in BUILD-INFO.txt

Licence: GNU General Public License version 3, see LICENSE.txt. DVDreamcast runs them as separate programs.
They contain no DVD libraries (libdvdcss, libdvdnav, libdvdread).
If you pass this package on, the GPL applies to you too: you must also offer the complete source code that belongs to
these programs, including the libraries.
"""


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("folder")
    ap.add_argument("--platform", choices=BUILDS, default="win32" if sys.platform == "win32" else "linux")
    args = ap.parse_args()
    b, out = BUILDS[args.platform], Path(args.folder).resolve()
    stamp = out / "SHA256"
    if stamp.is_file() and stamp.read_text().strip() == b["sha256"] and all((out / f).is_file() for f in b["members"].values()):
        return
    out.mkdir(parents=True, exist_ok=True)
    pack = out / b["url"].rsplit("/", 1)[1]
    if not pack.is_file():
        print("downloading", b["url"], flush=True)
        part = pack.with_name(pack.name + ".part")
        req = urllib.request.Request(b["url"], headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=60) as r, open(part, "wb") as f:
            shutil.copyfileobj(r, f, 1 << 20)
        part.replace(pack)
    with open(pack, "rb") as f:
        got = hashlib.file_digest(f, "sha256").hexdigest()
    if got != b["sha256"]:
        pack.unlink()
        sys.exit(f"{pack.name}: SHA-256 is {got}, expected {b['sha256']}. Nothing was unpacked.")
    left = dict(b["members"])
    if pack.suffix == ".zip":
        ar = zipfile.ZipFile(pack)
        names, opener = [i.filename for i in ar.infolist() if not i.is_dir()], ar.open
    else:
        ar = tarfile.open(pack)
        names, opener = [m.name for m in ar if m.isfile()], ar.extractfile
    with ar:
        for n in names:                                    # only the files named above, never by the archive's own path
            to = left.pop(n.rsplit("/", 1)[-1], None)
            if to:
                (out / to).parent.mkdir(exist_ok=True)
                with opener(n) as src, open(out / to, "wb") as dst:
                    shutil.copyfileobj(src, dst, 1 << 20)
                if to.startswith("bin/"):
                    (out / to).chmod(0o755)
    if left:
        sys.exit(f"{pack.name}: missing {', '.join(left)}")
    (out / "SOURCE.txt").write_text(SOURCE.format(**b), encoding="utf-8")
    stamp.write_text(b["sha256"] + "\n")
    print(f"ffmpeg {b['version']} is in {out}")


if __name__ == "__main__":
    main()

"""GDI writer: track01 (data, LBA 0), track02 (audio, LBA 450), track03 (data, LBA 45000).

Track 3 holds IP.BIN and the file system the boot ROM loads the player from. KallistiOS's /cd, however, reads the
table of contents of the LOW density area, so it mounts track 1. Track 1 therefore carries a second root directory
listing the same files at their track 3 positions (absolute LBAs): a program can simply open /cd/... on GDI and CDI.

Track 3 always spans the whole high density area like a pressed GD-ROM, with the player program at its end: a real console
does not load it from anywhere else (common.plan). With fill=True the media files lie right before it, at the outer edge.

The image file is always called disc.gdi: GDEMU accepts no other name, and only 8.3 names (gdemu.wordpress.com, "GDEMU
details"). The folder carries the name of the disc."""
from __future__ import annotations
import os, re, zlib
from pathlib import Path
from .common import (SEC, BOOT, DATA_START, GD_LBA, CHUNK, ImageError, Progress, plan, Entry, capacity, check_space,
                     image_bytes)
from .ipbin import make_ip
from .iso import write_track, metadata

GDI_NAME = "disc.gdi"
LOW_SECTORS = 300               # track 1, up to the 150-sector gap before LBA 450
AUDIO_SECTORS = 302
README = (b"This is a Sega Dreamcast GD-ROM image made with DVDreamcast.\r\n"
          b"The programme is in the high density area: play it in a Dreamcast (drive emulator) or a Dreamcast emulator.\r\n"
          b"It does not play in a computer or DVD player.\r\n")


def safe_stem(name: str) -> str:
    """A file name every system accepts, at most 64 characters; the end "(disc d of n)" of a set is never cut off."""
    stem = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", name).strip(" .")
    end = m[0] if (m := re.search(r" \(disc \d+ of \d+\)$", stem)) else ""
    stem = (stem[:len(stem) - len(end)][:64 - len(end)].rstrip(" .") + end).strip() or "disc"
    if re.fullmatch(r"(?i)(con|prn|aux|nul|com\d|lpt\d)(\..*)?", stem):
        stem = "_" + stem
    return stem


def _low_track(entries, title: str, volume: int) -> bytes:
    """Track 1: a README, plus the mirror directory of the track 3 files (their CRCs are known by now)."""
    readme = Entry("README.TXT", README, len(README))
    readme.rel, readme.crc = DATA_START, zlib.crc32(README)
    mirror = [readme]
    for e in entries:
        if e.name == readme.name:
            continue
        m = Entry(e.name, None, e.size)
        m.rel, m.crc = GD_LBA + e.rel, e.crc
        mirror.append(m)
    track = bytearray(LOW_SECTORS * SEC)
    track[:DATA_START * SEC] = metadata(mirror, 0, title, volume)
    track[DATA_START * SEC:DATA_START * SEC + len(README)] = README
    return bytes(track)


def make_gdi(files, out_dir, name, title, progress=None, cancel=None, *, disc=None, fill=False) -> Path:
    """Write out_dir/<name>/disc.gdi with its three tracks and return the .gdi path.
    The subfolder keeps the discs of a set apart and can be copied to a drive emulator's SD card as it is."""
    entries, used = plan(files, "gdi", fill=fill)
    ip = make_ip(title, True, disc)
    stem = safe_stem(name)
    folder = Path(out_dir) / stem
    content = sum(e.size for e in entries)
    prog = Progress(capacity("gdi"), progress, cancel)
    names = ["track01.bin", "track02.raw", "track03.bin", GDI_NAME]
    parts = [folder / (n + ".part") for n in names]
    try:
        folder.mkdir(parents=True, exist_ok=True)
        check_space(folder, image_bytes("gdi", content, fill=fill))
        prog.step(0, "Writing disc image")
        with open(parts[1], "wb") as f:
            f.write(bytes(2352 * AUDIO_SECTORS))
        with open(parts[2], "w+b", buffering=CHUNK) as f:
            write_track(f, entries, GD_LBA, title, used, ip, lambda b: b, SEC, prog,
                        lambda out, n: out.seek(n * SEC, 1))     # skipped sectors read as zeros
        with open(parts[0], "wb") as f:
            f.write(_low_track(entries, title, GD_LBA + used))
        with open(parts[3], "w", encoding="ascii", newline="\r\n") as f:
            f.write(f"3\n1 0 4 2048 track01.bin 0\n2 450 0 2352 track02.raw 0\n3 {GD_LBA} 4 2048 track03.bin 0\n")
        for p, n in zip(parts, names):
            os.replace(p, folder / n)
        if stem.lower() != "disc":                      # version 1.0.0 called it so; it would point to the new tracks
            (folder / f"{stem}.gdi").unlink(missing_ok=True)
    except OSError as e:
        raise ImageError(f"could not write the disc image: {e}") from e
    finally:
        for p in parts:
            try:
                p.unlink()
            except OSError:
                pass
    prog.step(0, "Disc image written")
    return folder / names[3]

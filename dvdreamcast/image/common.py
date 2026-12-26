"""Shared constants and helpers of the disc image writers."""
from __future__ import annotations
import io, os, re
from pathlib import Path

SEC = 2048
BOOT = "1ST_READ.BIN"
DATA_START = 64                 # first file sector inside a data track: 0-15 IP.BIN, 16.. descriptors + root directory
CHUNK = 512 * SEC               # streaming unit

GD_LBA = 45000                  # start of the GD-ROM high-density area
GD_END = 549150                 # first LBA past it
CD_DATA_LBA = 11702             # data session of a MIL-CD: 302 audio + 6750 lead-out + 4500 lead-in + 150 pregap
CD_PREGAP = 150
CD_POSTGAP = 150                # zero sectors after the file system (drives cannot reliably read a track's last sectors)


class ImageError(Exception):
    """A disc image cannot be built or read; the message is meant for the user."""


class Cancelled(ImageError):
    pass


def cd_end_lba(minutes: int) -> int:
    """First LBA past the recordable area of a CD-R (LBA 0 is at 00:02:00)."""
    if not 1 <= minutes <= 99:
        raise ImageError(f"CD-R length of {minutes} minutes is not possible (use 74 or 80)")
    return minutes * 60 * 75 - 150


def capacity(kind: str, minutes: int = 80) -> int:
    """Bytes available for files on one disc. Files fit exactly when sum(ceil(size/2048))*2048 <= capacity;
    1ST_READ.BIN is one of the files."""
    if kind == "gdi":
        return (GD_END - GD_LBA - DATA_START) * SEC
    if kind == "cdi":
        return (cd_end_lba(minutes) - CD_DATA_LBA - DATA_START - CD_POSTGAP) * SEC
    raise ImageError(f"unknown image type {kind!r} (use 'gdi' or 'cdi')")


def nsec(n: int) -> int:
    return (n + SEC - 1) // SEC


class Entry:
    def __init__(self, name, src, size):
        self.name, self.src, self.size = name, src, size
        self.rel = 0            # sector inside the data track
        self.crc = 0

    def open(self):
        if isinstance(self.src, bytes):
            return io.BytesIO(self.src)
        return open(self.src, "rb")


def plan(files, kind: str, minutes: int = 80, transform=None):
    """Check names and sizes, assign sectors. transform(name, src) may replace a source (boot file scrambling).
    Returns (entries in disc order, data track sectors used by IP.BIN, file system and files)."""
    entries, seen = [], set()
    for name, src in files:
        if not re.fullmatch(r"[A-Z0-9_]{1,8}(\.[A-Z0-9_]{0,3})?", name):
            raise ImageError(f"file name {name!r} cannot be used on the disc (8.3, upper case A-Z 0-9 _ only)")
        if name in seen:
            raise ImageError(f"file {name} is listed twice")
        seen.add(name)
        if isinstance(src, (bytearray, memoryview)):
            src = bytes(src)
        elif not isinstance(src, bytes):
            src = Path(src)
            if not src.is_file():
                raise ImageError(f"file to put on the disc is missing: {src}")
        if transform:
            src = transform(name, src)
        entries.append(Entry(name, src, len(src) if isinstance(src, bytes) else os.path.getsize(src)))
    if BOOT not in seen:
        raise ImageError(f"the player program ({BOOT}) is not in the file list")
    used = sum(nsec(e.size) for e in entries) * SEC
    cap = capacity(kind, minutes)
    if used > cap:
        raise ImageError(f"the content does not fit on one {'GD-ROM' if kind == 'gdi' else 'CD-R'}: "
                         f"{used / 1e6:.1f} MB needed, {cap / 1e6:.1f} MB available")
    cur = DATA_START
    for e in entries:
        e.rel = cur
        cur += nsec(e.size)
    return entries, cur


class Progress:
    def __init__(self, total, callback, cancel):
        self.total, self.done, self.cb, self.cancel = max(total, 1), 0, callback, cancel

    def step(self, n, message):
        if self.cancel is not None and self.cancel.is_set():
            raise Cancelled("cancelled")
        self.done += n
        if self.cb:
            self.cb(min(self.done / self.total, 1.0), message)

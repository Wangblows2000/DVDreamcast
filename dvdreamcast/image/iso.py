"""ISO9660 writer (level 1 names, root directory only) and the streaming data track writer.

Each file's CRC-32 is stored in the system use field of its directory record (entry "DV", 8 bytes), which readers
that do not know it skip; it lets validate_image() detect damaged contents without the source files."""
from __future__ import annotations
import re, struct, zlib
from .common import SEC, DATA_START, CHUNK, ImageError

DATE7 = bytes([100, 1, 1, 0, 0, 0, 0])              # fixed 2000-01-01: same input gives the same image
DATE17 = b"2000010100000000\0"
NODATE = b"0" * 16 + b"\0"
ROOT_LBA = 20
ROOT_MAX = DATA_START - ROOT_LBA


def _b16(v): return struct.pack("<H", v) + struct.pack(">H", v)
def _b32(v): return struct.pack("<I", v) + struct.pack(">I", v)
def _pad(s, n): return s.encode("ascii", "replace")[:n].ljust(n, b" ")


def volume_name(title: str) -> str:
    return re.sub(r"[^A-Z0-9_]+", "_", title.upper()).strip("_")[:32] or "DVDREAMCAST"


def _record(name: bytes, lba: int, size: int, isdir: bool, su: bytes = b"") -> bytes:
    body = name + (b"\0" if len(name) % 2 == 0 else b"") + su
    return (bytes([33 + len(body), 0]) + _b32(lba) + _b32(size) + DATE7 + bytes([2 if isdir else 0, 0, 0])
            + _b16(1) + bytes([len(name)]) + body)


def metadata(entries, base: int, title: str, sectors: int, system_area: bytes = b"") -> bytes:
    """The first DATA_START sectors of a data track that starts at LBA `base` and holds `sectors` sectors."""
    if len(system_area) > 16 * SEC:
        raise ImageError("boot sector data is larger than 16 sectors")

    def key(e):
        stem, _, ext = e.name.partition(".")
        return stem.ljust(8), ext.ljust(3)
    records = []
    for e in sorted(entries, key=key):
        ident = (e.name if "." in e.name else e.name + ".") + ";1"
        records.append(_record(ident.encode(), base + e.rel, e.size, False, b"DV\x08\x01" + struct.pack("<I", e.crc)))
    # root size first, "." and ".." need it
    used, secs = 68, 1
    for r in records:
        if used + len(r) > SEC:
            used, secs = 0, secs + 1
        used += len(r)
    if secs > ROOT_MAX:
        raise ImageError(f"too many files for one disc ({len(records)})")
    meta = bytearray(DATA_START * SEC)
    meta[:len(system_area)] = system_area
    dot = lambda n: _record(n, base + ROOT_LBA, secs * SEC, True)
    pos = ROOT_LBA * SEC
    for r in [dot(b"\0"), dot(b"\1")] + records:
        if pos % SEC + len(r) > SEC:            # records never cross a sector
            pos += SEC - pos % SEC
        meta[pos:pos + len(r)] = r
        pos += len(r)
    for lba, end in ((18, "<"), (19, ">")):     # path tables: the root only
        meta[lba * SEC:lba * SEC + 10] = struct.pack(end + "BBIH", 1, 0, base + ROOT_LBA, 1) + b"\0\0"
    pvd = bytearray(SEC)
    pvd[0:8] = b"\x01CD001\x01\x00"
    pvd[8:40] = _pad("SEGA SEGAKATANA", 32)
    pvd[40:72] = _pad(volume_name(title), 32)
    pvd[80:88] = _b32(sectors)
    pvd[120:124] = _b16(1)
    pvd[124:128] = _b16(1)
    pvd[128:132] = _b16(SEC)
    pvd[132:140] = _b32(10)
    pvd[140:144] = struct.pack("<I", base + 18)
    pvd[148:152] = struct.pack(">I", base + 19)
    pvd[156:190] = dot(b"\0")
    pvd[190:813] = b" " * 623
    pvd[574:702] = _pad("DVDREAMCAST", 128)
    pvd[813:881] = DATE17 + DATE17 + NODATE + NODATE
    pvd[881] = 1
    meta[16 * SEC:17 * SEC] = pvd
    meta[17 * SEC:17 * SEC + 7] = b"\xffCD001\x01"
    return bytes(meta)


def write_track(out, entries, base, title, sectors, system_area, encode, stored_size, progress,
                filler=None):
    """Stream one data track into `out` at its current position. encode(user_bytes) turns whole 2048-byte sectors
    into the stored form of stored_size bytes per sector. Files are written first (computing CRCs), then the
    metadata is written into the space reserved at the start. filler(out, n) skips n unused sectors; without it they are
    written as zeros."""
    empty = encode(bytes(CHUNK))

    def gap(n):
        while n:
            k = n if filler else min(CHUNK // SEC, n)
            if filler:
                filler(out, k)
            else:
                out.write(empty[:k * stored_size])
            progress.step(k * SEC, "Filling the disc")
            n -= k
    start = out.tell()
    out.write(bytes(DATA_START * stored_size))
    pos = DATA_START
    for e in entries:
        assert e.rel >= pos
        gap(e.rel - pos)
        pos = e.rel
        left, crc = e.size, 0
        with e.open() as f:
            while left:
                b = f.read(min(CHUNK, left))
                if not b:
                    raise ImageError(f"{e.name} became shorter while the image was written")
                left -= len(b)
                crc = zlib.crc32(b, crc)
                if len(b) % SEC:
                    if left:
                        raise ImageError(f"reading {e.name} failed (short read)")
                    b += bytes(SEC - len(b) % SEC)
                out.write(encode(b))
                pos += len(b) // SEC
                progress.step(len(b), f"Writing {e.name}")
            if f.read(1):
                raise ImageError(f"{e.name} grew while the image was written")
        e.crc = crc
    gap(sectors - pos)
    end = out.tell()
    out.truncate(end)                               # the last sectors may have been skipped only
    out.seek(start)
    out.write(encode(metadata(entries, base, title, sectors, system_area)))
    out.seek(end)

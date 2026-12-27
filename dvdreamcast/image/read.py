"""GDI and CDI readers and the image validator. Deliberately separate from the writers: only error types and
numeric constants are shared, the formats (and the CD error codes) are decoded on their own."""
from __future__ import annotations
import binascii, os, re, shlex, struct, zlib
from dataclasses import dataclass
from pathlib import Path
import numpy as np
from ..results import Check
from .common import ImageError, BOOT, GD_LBA, GD_END, GD_POSTGAP, CD_DATA_LBA, nsec

CDI_VERSIONS = (0x80000004, 0x80000005, 0x80000006)


@dataclass
class Track:
    number: int
    session: int
    lba: int                    # of index 1
    sectors: int
    size: int                   # stored bytes per sector
    mode: int                   # 0 audio, 1 mode 1 / user data only, 2 mode 2
    path: Path
    offset: int                 # file position of the sector at `lba`

    @property
    def audio(self):
        return self.mode == 0


def _parse_gdi(path: Path):
    try:
        lines = [l for l in path.read_text("ascii").splitlines() if l.strip()]
        count = int(lines[0])
        if count != len(lines) - 1:
            raise ValueError(f"{count} tracks announced, {len(lines) - 1} listed")
        tracks = []
        for line in lines[1:]:
            num, lba, ctrl, ssize, name, offset = shlex.split(line)
            tp = path.parent / name
            if not tp.is_file():
                raise ImageError(f"track file {name} is missing")
            size, ssize, offset = tp.stat().st_size, int(ssize), int(offset)
            if ssize not in (2048, 2352):
                raise ValueError(f"sector size {ssize}")
            if (size - offset) % ssize:
                raise ImageError(f"track file {name} is cut off (not a whole number of sectors)")
            tracks.append(Track(int(num), 0, int(lba), (size - offset) // ssize, ssize,
                                1 if int(ctrl) & 4 else 0, tp, offset))
        return tracks
    except (ValueError, IndexError, UnicodeDecodeError) as e:
        raise ImageError(f"not a valid GDI file: {e}") from e


class _Cursor:
    def __init__(self, b):
        self.b, self.p = b, 0

    def take(self, n):
        if self.p + n > len(self.b):
            raise ImageError("the CDI track table is damaged")
        self.p += n
        return self.b[self.p - n:self.p]

    def num(self, n):
        return int.from_bytes(self.take(n), "little")


def _parse_cdi(path: Path):
    """Track table as DiscJuggler 2.x-4.x stores it (field skipping as in cdirip / Flycast)."""
    length = path.stat().st_size
    with open(path, "rb") as f:
        if length < 8:
            raise ImageError("not a CDI image (too short)")
        f.seek(-8, 2)
        version, value = struct.unpack("<II", f.read(8))
        if version not in CDI_VERSIONS:
            raise ImageError("not a CDI image, or the file is cut off (no DiscJuggler trailer)")
        start = length - value if version == 0x80000006 else value
        if not 0 <= start < length - 8 or length - start > 1 << 20:
            raise ImageError("the CDI trailer is damaged")
        f.seek(start)
        c = _Cursor(f.read(length - start - 8))
    tracks, pos = [], 0
    mark = bytes([0, 0, 1, 0, 0, 0, 255, 255, 255, 255])
    for session in range(c.num(2)):
        for _ in range(c.num(2)):
            if c.num(4):
                c.take(8)
            if c.take(10) != mark or c.take(10) != mark:
                raise ImageError("the CDI track table is damaged (no track mark)")
            c.take(4)
            c.take(c.num(1) + 19)
            if c.num(4) == 0x80000000:
                c.take(8)
            c.take(2)
            pregap, sectors = c.num(4), c.num(4)
            c.take(6)
            mode = c.num(4)
            c.take(12)
            lba, total = c.num(4), c.num(4)
            c.take(16)
            code = c.num(4)
            c.take(29)
            if version != 0x80000004:
                c.take(5)
                if c.num(4) == 0xFFFFFFFF:
                    c.take(78)
            if code > 2 or total < pregap + sectors:
                raise ImageError("the CDI track table has impossible values")
            ssize = (2048, 2336, 2352)[code]
            if pos + total * ssize > start:
                raise ImageError("the CDI image is cut off: track data is missing")
            tracks.append(Track(len(tracks) + 1, session, lba, sectors, ssize, mode, path, pos + pregap * ssize))
            pos += total * ssize
        c.take(12 if version == 0x80000004 else 13)
    if pos != start:
        raise ImageError("the CDI track table does not match the file size")
    return tracks


class Image:
    """An opened image: its tracks and the ISO9660 file system of the data track the console boots from."""
    def __init__(self, path):
        self.path = Path(path)
        if not self.path.is_file():
            raise ImageError(f"image not found: {self.path}")
        ext = self.path.suffix.lower()
        if ext not in (".gdi", ".cdi"):
            raise ImageError("only .gdi and .cdi images can be read")
        self.kind = ext[1:]
        try:
            self.tracks = (_parse_gdi if ext == ".gdi" else _parse_cdi)(self.path)
        except OSError as e:
            raise ImageError(f"cannot read the image: {e}") from e
        data = [t for t in self.tracks if not t.audio]
        if self.kind == "gdi":
            data = [t for t in data if t.lba == GD_LBA]
        if not data:
            raise ImageError("the image has no data track to boot from")
        self.data = data[-1]

    def read(self, lba: int, count: int = 1, track: Track = None) -> bytes:
        """User data (2048 bytes per sector) of sectors in the boot data track (or `track`)."""
        t = track or self.data
        i = lba - t.lba
        if i < 0 or count < 0 or i + count > t.sectors:
            raise ImageError(f"sector {lba} is outside the data track (image cut off or damaged)")
        skip = {2048: 0, 2336: 8, 2352: 16 if t.mode == 1 else 24}[t.size]
        with open(t.path, "rb") as f:
            f.seek(t.offset + i * t.size)
            raw = f.read(count * t.size)
        if len(raw) != count * t.size:
            raise ImageError("the image is cut off")
        if t.size == 2048:
            return raw
        return np.frombuffer(raw, np.uint8).reshape(count, t.size)[:, skip:skip + 2048].tobytes()

    def chunks(self, lba: int, size: int, step: int = 512):
        for i in range(0, (size + 2047) // 2048, step):
            k = min(step, (size + 2047) // 2048 - i)
            yield self.read(lba + i, k)[:size - i * 2048]

    def files(self, track: Track = None) -> dict:
        """name -> (lba, size, crc32 or None), from the ISO9660 root directory. Checks the structure on the way.
        `track`: the GDI's track 1, whose mirror directory points into the boot data track."""
        here = track or self.data
        base = here.lba
        pvd = self.read(base + 16, 1, here)
        if pvd[:7] != b"\x01CD001\x01":
            raise ImageError("no ISO9660 file system (volume descriptor missing)")
        if self.read(base + 17, 1, here)[:6] != b"\xffCD001":
            raise ImageError("the ISO9660 volume descriptor terminator is missing")

        def both(b, off, n):
            le = int.from_bytes(b[off:off + n], "little")
            if le != int.from_bytes(b[off + n:off + 2 * n], "big"):
                raise ImageError("the file system is damaged (both-endian fields differ)")
            return le
        volume = both(pvd, 80, 4)
        if track is None and volume > here.sectors:
            raise ImageError(f"the data track is cut off: {volume} sectors expected, {self.data.sectors} present")
        if both(pvd, 128, 2) != 2048:
            raise ImageError("unexpected ISO9660 block size")
        root_lba, root_size = both(pvd, 158, 4), both(pvd, 166, 4)
        for off, fmt in ((140, "<I"), (148, ">I")):
            table = self.read(struct.unpack_from(fmt, pvd, off)[0], 1, here)
            if table[0] != 1 or struct.unpack_from(fmt, table, 2)[0] != root_lba:
                raise ImageError("the ISO9660 path table does not match the root directory")
        if not 0 < root_size <= 64 * 2048 or root_size % 2048:
            raise ImageError("the root directory size is wrong")
        data = self.read(root_lba, root_size // 2048, here)
        files, spans, o = {}, [(root_lba, root_lba + root_size // 2048, "the root directory")], 0
        while o < len(data):
            ln = data[o]
            if ln == 0:
                o = (o // 2048 + 1) * 2048
                continue
            r = data[o:o + ln]
            if ln < 34 or o % 2048 + ln > 2048 or 33 + r[32] > ln:
                raise ImageError("the root directory is damaged")
            o += ln
            name = r[33:33 + r[32]]
            if name in (b"\0", b"\1"):
                continue
            if r[25] & 2:
                raise ImageError("unexpected sub-directory on the disc")
            lba, size = both(r, 2, 4), both(r, 10, 4)
            name = name.decode("ascii", "replace").split(";")[0].rstrip(".")
            su = r[33 + r[32] + (1 - r[32] % 2):]
            crc = struct.unpack_from("<I", su, 4)[0] if su[:4] == b"DV\x08\x01" and len(su) >= 8 else None
            end = lba + (size + 2047) // 2048
            if name in files:
                raise ImageError(f"file {name} appears twice")
            if size and (lba < base + 18 or end > base + volume):
                raise ImageError(f"file {name} lies outside the disc (image cut off or damaged)")
            files[name] = (lba, size, crc)
            if size:
                spans.append((lba, end, name))
        spans.sort()
        for (_, end, a), (lba, _, b) in zip(spans, spans[1:]):
            if lba < end:
                raise ImageError(f"{a} and {b} overlap on the disc")
        return files

    def entry(self, name: str):
        files = self.files()
        if name not in files:
            raise ImageError(f"{name} is not on this disc")
        return files[name]


def list_files(path) -> list:
    """[(disc name, size)] in disc order."""
    files = Image(path).files()
    return [(n, v[1]) for n, v in sorted(files.items(), key=lambda kv: kv[1][0])]


def read_file(path, disc_name: str) -> bytes:
    """A whole file as stored on the disc (on a CDI, 1ST_READ.BIN is in its scrambled form)."""
    img = Image(path)
    lba, size, _ = img.entry(disc_name)
    return b"".join(img.chunks(lba, size))


def extract_file(path, disc_name: str, dest) -> None:
    """read_file() for large files: stream to `dest`."""
    img = Image(path)
    lba, size, _ = img.entry(disc_name)
    with open(dest, "wb") as f:
        for b in img.chunks(lba, size):
            f.write(b)


# ---- CD error codes, checked as codewords (ECMA-130 annex A) ----

def _crc16_table():
    t = np.arange(65536, dtype=np.uint32)
    for _ in range(16):
        t = (t >> 1) ^ np.where(t & 1, 0xD8018001, 0).astype(np.uint32)
    return t


def _words(majors, minors, mult, inc, parity_at):
    size = majors * minors
    rows = [[((m >> 1) * mult + (m & 1) + k * inc) % size for m in range(majors)] for k in range(minors)]
    rows += [[parity_at + m for m in range(majors)], [parity_at + majors + m for m in range(majors)]]
    return np.array(rows)


def _bad_sectors(raw: np.ndarray, edc_table, mul2, words) -> np.ndarray:
    """raw: (n, 2336). Boolean per sector: wrong EDC or wrong P/Q parity."""
    n = len(raw)
    edc = np.zeros(n, np.uint32)
    for w in np.ascontiguousarray(raw[:, :2060]).view("<u2").T:     # CRC over data + stored EDC leaves 0
        edc = (edc >> 16) ^ edc_table.take((edc ^ w) & 0xFFFF)
    bad = edc != 0
    block = np.zeros((n, 2340), np.uint8)
    block[:, 4:] = raw
    for code in words:
        s0 = np.zeros((n, code.shape[1]), np.uint8)
        s1 = s0.copy()
        for row in code:
            v = block.take(row, axis=1)
            s0 ^= v
            s1 = mul2.take(s1) ^ v
        bad |= s0.any(axis=1) | s1.any(axis=1)
    return bad


def _check_cd_codes(img: Image, cancel=None):
    table = _crc16_table()
    mul2 = np.array([((i << 1) ^ (0x11D if i & 0x80 else 0)) & 255 for i in range(256)], np.uint8)
    words = (_words(86, 24, 2, 86, 2064), _words(52, 43, 86, 88, 2236))
    t, good = img.data, b""                        # good: a checked block of equal sectors (the filling of a full disc)
    with open(t.path, "rb") as f:
        f.seek(t.offset)
        for i in range(0, t.sectors, 256):
            if cancel is not None and cancel.is_set():
                raise ImageError("cancelled")
            k = min(256, t.sectors - i)
            block = f.read(k * 2336)
            if block == good:
                continue
            raw = np.frombuffer(block, np.uint8).reshape(-1, 2336)
            bad = _bad_sectors(raw, table, mul2, words)
            if not bad.any() and block[:2336] * k == block:
                good = block
            if len(raw) != k or bad.any():
                at = t.lba + i + (int(np.argmax(bad)) if bad.any() else len(raw))
                raise ImageError(f"sector {at} is damaged (error detection code does not match)")


# ---- validator ----

def _layout(img: Image):
    tr = img.tracks
    if img.kind == "gdi":
        want = [(1, 0, False), (2, 450, True), (3, GD_LBA, False)]
        if [(t.number, t.lba, t.audio) for t in tr] != want:
            raise ImageError("track numbers, positions or types are not those of a GD-ROM image")
        if not 16 < tr[0].sectors <= 300:
            raise ImageError(f"track 1 has {tr[0].sectors} sectors (17 to 300 fit before the audio track)")
        if tr[1].size != 2352 or tr[1].sectors < 300:
            raise ImageError("track 2 must be at least 300 audio sectors")
        if tr[2].lba + tr[2].sectors != GD_END:
            raise ImageError(f"track 3 ends at {tr[2].lba + tr[2].sectors}, not at the end of the GD-ROM ({GD_END})")
        names = [img.path.name, *(Path(t.path).name for t in tr)]
        if names[0].lower() != "disc.gdi" or any(not re.fullmatch(r"[\w-]{1,8}\.\w{1,3}", n, re.ASCII) for n in names):
            raise ImageError("drive emulators need the image to be called disc.gdi, and short names for its tracks")
    else:
        if len(tr) != 2 or [t.session for t in tr] != [0, 1] or not tr[0].audio or tr[1].mode != 2:
            raise ImageError("not the audio session + data session layout of a self-booting disc")
        if tr[1].lba != CD_DATA_LBA or tr[1].size != 2336:
            raise ImageError("the data track is not where a self-booting disc needs it")
    return ", ".join(f"track {t.number} {'audio' if t.audio else 'data'} at {t.lba}, {t.sectors} sectors" for t in tr)


def _boot_sector(img: Image):
    ip = img.read(img.data.lba, 16)
    if ip[:16] != b"SEGA SEGAKATANA " or ip[16:32] != b"SEGA ENTERPRISES":
        raise ImageError("the Dreamcast boot sector (IP.BIN) is missing")
    if ip[0x20:0x24] != f"{binascii.crc_hqx(ip[0x40:0x50], 0xFFFF):04X}".encode():
        raise ImageError("the boot sector checksum is wrong")
    if ip[0x60:0x70].rstrip() != BOOT.encode():
        raise ImageError("the boot sector names another boot file")
    if not ip[0x30:0x38].strip():
        raise ImageError("the boot sector allows no region")
    for off, text in ((0x3704, b"For JAPAN,"), (0x3724, b"For USA and CANADA."), (0x3744, b"For EUROPE.")):
        if not ip[off:off + 32].startswith(text):
            raise ImageError("the boot sector region strings are damaged")
    if img.kind == "gdi" and ip[0x104:0x108] != struct.pack("<I", GD_LBA + 150)[:3] + b"\x41":
        raise ImageError("the boot sector track table is wrong")
    s = lambda a, b: ip[a:b].decode("ascii", "replace").strip()
    return f"{s(0x80, 0x100)}; {s(0x25, 0x30)}; regions {s(0x30, 0x38)}"


def validate_image(path, cancel=None) -> list:
    """Check an image. Never raises for a bad image: each problem is a failed Check."""
    checks = []

    def run(name, fn):
        try:
            checks.append(Check(name, True, fn() or ""))
            return True
        except (ImageError, OSError, struct.error, IndexError, ValueError) as e:
            checks.append(Check(name, False, str(e)))
            return False

    box = {}
    if not run("Image tracks", lambda: box.update(img=Image(path))):
        return checks
    img = box["img"]
    run("Track layout", lambda: _layout(img))
    run("Boot sector (IP.BIN)", lambda: _boot_sector(img))

    def filesystem():
        box["files"] = img.files()
        return f"{len(box['files'])} files"
    if not run("File system", filesystem):
        return checks
    files = box["files"]

    def boot():
        if not files.get(BOOT, (0, 0))[1]:
            raise ImageError(f"the player program {BOOT} is missing or empty")
        lba, size = files[BOOT][:2]
        if img.kind == "gdi" and lba + nsec(size) != GD_END - GD_POSTGAP:
            raise ImageError(f"the player program is at {lba}; a real console only starts it from the end of the disc")
        return f"{size} bytes at {lba}"
    run("Boot program", boot)

    def mirror():
        low = img.files(img.tracks[0])
        missing = sorted(n for n, v in files.items() if n != "README.TXT" and low.get(n) != v)
        if missing:
            raise ImageError(f"the low density directory (what the player sees as /cd) is wrong for {missing[0]}")
        return "track 1 lists the same files"
    if img.kind == "gdi":
        run("Player file access (/cd)", mirror)

    def contents():
        done = skipped = 0
        for name, (lba, size, crc) in files.items():
            if crc is None:
                skipped += 1
                continue
            got = 0
            for b in img.chunks(lba, size):
                if cancel is not None and cancel.is_set():
                    raise ImageError("cancelled")
                got = zlib.crc32(b, got)
            if got != crc:
                raise ImageError(f"{name} is damaged (checksum mismatch)")
            done += 1
        if skipped:
            raise ImageError(f"{skipped} files carry no checksum")
        return f"{done} files match their checksums"
    run("File contents", contents)
    if img.kind == "cdi":
        run("Sector error codes", lambda: _check_cd_codes(img, cancel) or f"{img.data.sectors} sectors correct")
    return checks

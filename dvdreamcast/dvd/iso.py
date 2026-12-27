"""Finds the files of VIDEO_TS in a disc image: ISO9660 first, UDF 1.02 (the file system of DVD-Video) as fallback."""
from __future__ import annotations
import os
import struct

from .errors import DvdError

SECTOR = 2048
MAX_FILES = 5000


class Image:
    """Read-only sector access to an ISO plus the table of its VIDEO_TS files: name -> [(lba, bytes), ...]."""

    def __init__(self, path, find_files: bool = True):
        self.path = str(path)
        self.volume_id = ""
        self.filesystem = ""
        self.files: dict[str, list[tuple[int, int]]] = {}
        self.others: list[str] = []                 # what else the disc holds beside the video (DVD-ROM content)
        try:
            self.f = open(self.path, "rb", buffering=0)
            self.size = os.fstat(self.f.fileno()).st_size
        except OSError as e:
            raise DvdError(f"The file cannot be opened: {self.path} ({e.strerror or e})") from e
        self.sectors = self.size // SECTOR
        if not find_files:
            return
        try:
            self._mount()
        except BaseException:
            self.close()
            raise

    def close(self):
        self.f.close()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()

    def read(self, lba: int, count: int = 1) -> bytes:
        """count sectors from lba; short at the end of the image, b'' outside."""
        if lba < 0 or count <= 0 or lba >= self.sectors:
            return b""
        try:
            self.f.seek(lba * SECTOR)
            want, parts = min(count, self.sectors - lba) * SECTOR, []
            while want:
                b = self.f.read(want)
                if not b:
                    break
                parts.append(b)
                want -= len(b)
        except OSError as e:
            raise DvdError(f"Reading the disc image failed at sector {lba}: {e.strerror or e}") from e
        return parts[0] if len(parts) == 1 else b"".join(parts)

    def _mount(self):
        if self.size < 17 * SECTOR:
            raise DvdError("The file is too small to be a disc image.")
        if self.read(0)[:12] == b"\0" + b"\xff" * 10 + b"\0":
            raise DvdError("This is a raw CD image (2352 bytes per sector), not a DVD ISO. Please use a plain .iso of the DVD.")
        for name, fn in (("ISO9660", self._iso9660), ("UDF", self._udf)):
            try:
                files = fn()
            except (struct.error, IndexError, ValueError, RecursionError):
                files = {}
            if any(n.endswith((".IFO", ".BUP")) for n in files):
                self.files, self.filesystem = files, name
                return
        raise DvdError("No DVD-Video was found in this file: it has no readable VIDEO_TS folder. "
                       "Only ISO images of DVD-Video discs can be converted.")

    # ---- ISO9660 ----
    def _iso9660(self):
        for lba in range(16, 48):
            d = self.read(lba)
            if d[1:6] != b"CD001" or d[0] == 255:
                return {}
            if d[0] == 1:
                break
        else:
            return {}
        self.volume_id = d[40:72].decode("ascii", "replace").strip(" \0")
        root = struct.unpack_from("<I", d, 158)[0], struct.unpack_from("<I", d, 166)[0]
        entries = self._iso_dir(*root)
        for name, (lba, size, isdir) in entries.items():
            if name == "VIDEO_TS" and isdir:
                self.others = _others(entries)
                entries = self._iso_dir(lba, size)
                break
        return {n: [(lba, size)] for n, (lba, size, isdir) in entries.items() if not isdir}

    def _iso_dir(self, lba, size):
        data, out, p = self.read(lba, min((size + SECTOR - 1) // SECTOR, 512)), {}, 0
        while p < len(data) and len(out) < MAX_FILES:
            n = data[p]
            if n < 34:                              # records never cross a sector: go on in the next one
                p = (p // SECTOR + 1) * SECTOR
                continue
            nl = data[p + 32]
            name = data[p + 33:p + 33 + nl].decode("latin-1").split(";")[0].rstrip(".").upper()
            if nl and name not in ("\0", "\1"):
                out[name] = (struct.unpack_from("<I", data, p + 2)[0], struct.unpack_from("<I", data, p + 10)[0],
                             bool(data[p + 25] & 2))
            p += n
        return out

    # ---- UDF 1.02 (type 1 partition, no sparing/metadata partitions: that is what DVD-Video uses) ----
    def _udf(self):
        avdp = next((d for d in (self.read(256), self.read(self.sectors - 1), self.read(self.sectors - 257))
                     if d[:2] == b"\2\0"), None)
        if avdp is None:
            return {}
        length, start = struct.unpack_from("<II", avdp, 16)
        part, fsd, bs = None, None, SECTOR
        for lba in range(start, start + min(length // SECTOR, 64)):
            d = self.read(lba)
            tag = struct.unpack_from("<H", d)[0]
            if tag == 5:
                part = struct.unpack_from("<I", d, 188)[0]
            elif tag == 6:
                bs = struct.unpack_from("<I", d, 212)[0]
                fsd = struct.unpack_from("<I", d, 252)[0]
                if not self.volume_id:
                    self.volume_id = _dstring(d[84:212])
            elif tag == 8:
                break
        if part is None or fsd is None or bs != SECTOR:
            return {}
        d = self.read(part + fsd)
        if struct.unpack_from("<H", d)[0] != 256:
            return {}
        entries = self._udf_dir(part, struct.unpack_from("<I", d, 404)[0])
        if "VIDEO_TS" in entries and entries["VIDEO_TS"][1]:
            self.others = _others(entries)
            entries = self._udf_dir(part, entries["VIDEO_TS"][0])
        return {n: x for n, (icb, isdir) in entries.items() if not isdir and (x := self._udf_extents(part, icb))}

    def _udf_extents(self, part, icb):
        """[(absolute lba, bytes)] of a file entry; embedded data (flag 3) is not used for files on DVD-Video."""
        d = self.read(part + icb)
        tag = struct.unpack_from("<H", d)[0]
        if tag not in (261, 266):
            return []
        base = 176 if tag == 261 else 216
        flags = struct.unpack_from("<H", d, 34)[0] & 7
        size = struct.unpack_from("<Q", d, 56)[0]
        lea, lad = struct.unpack_from("<II", d, base - 8)
        p, end, out = base + lea, min(base + lea + lad, SECTOR), []
        step = {0: 8, 1: 16}.get(flags)
        while step and p + step <= end and size > 0:
            n, pos = struct.unpack_from("<II", d, p)
            p += step
            n &= 0x3FFFFFFF
            if not n:
                break
            n = min(n, size)
            size -= n
            if out and out[-1][0] + out[-1][1] // SECTOR == part + pos and out[-1][1] % SECTOR == 0:
                out[-1] = (out[-1][0], out[-1][1] + n)
            else:
                out.append((part + pos, n))
        return out

    def _udf_dir(self, part, icb):
        d = self.read(part + icb)
        base = {261: 176, 266: 216}.get(struct.unpack_from("<H", d)[0])         # 266: extended file entry, UDF 2.x
        if base and struct.unpack_from("<H", d, 34)[0] & 7 == 3:                 # a small folder is stored in its own entry
            lea, lad = struct.unpack_from("<II", d, base - 8)
            data = d[base + lea:base + lea + lad]
        else:
            data = b"".join(self.read(lba, (min(n, 1 << 20) + SECTOR - 1) // SECTOR)[:n]
                            for lba, n in self._udf_extents(part, icb))
        out, p = {}, 0
        while p + 38 <= len(data) and len(out) < MAX_FILES:
            if struct.unpack_from("<H", data, p)[0] != 257:
                break
            chars, nl = data[p + 18], data[p + 19]
            loc = struct.unpack_from("<I", data, p + 24)[0]
            iu = struct.unpack_from("<H", data, p + 36)[0]
            if nl and not chars & 0x0C:             # not deleted, not the parent entry
                out[_cs0(data[p + 38 + iu:p + 38 + iu + nl]).upper()] = (loc, bool(chars & 2))
            p += (38 + iu + nl + 3) & ~3
        return out


def _others(names) -> list[str]:
    return sorted(n for n in names if n not in ("VIDEO_TS", "AUDIO_TS", "JACKET_P", "DESKTOP.INI", "THUMBS.DB") and n[:1] != ".")


def _cs0(b: bytes) -> str:
    return b[1:].decode("utf-16-be" if b[:1] == b"\x10" else "latin-1", "replace")


def _dstring(b: bytes) -> str:
    return _cs0(b[:min(b[-1], len(b) - 1)]).strip(" \0")

"""VOB data of a list of cells, read straight from the ISO (absolute sector ranges, see model.Cell)."""
from __future__ import annotations
import io

from .iso import SECTOR, Image


def iter_cells(iso_path, cells, block_sectors: int = 512):
    """Yields (cell index, first sector of the block, bytes) for all cells in playback order."""
    with Image(iso_path, find_files=False) as im:
        for i, c in enumerate(cells):
            lba = c.first_sector
            while lba <= c.last_sector:
                d = im.read(lba, min(block_sectors, c.last_sector - lba + 1))
                if not d:                          # truncated image: go on with the next cell
                    break
                yield i, lba, d
                lba += len(d) // SECTOR


class CellStream(io.RawIOBase):
    """The sectors of the cells as one readable, seekable stream (a program stream for ffmpeg)."""

    def __init__(self, iso_path, cells):
        super().__init__()
        self._im = Image(iso_path, find_files=False)
        self._parts, total = [], 0                 # (stream offset, first sector, bytes)
        for c in cells:
            n = max(0, min(c.last_sector + 1, self._im.sectors) - max(c.first_sector, 0)) * SECTOR
            if n:
                self._parts.append((total, c.first_sector, n))
                total += n
        self.length, self._pos, self._i = total, 0, 0

    def readable(self):
        return True

    def seekable(self):
        return True

    def tell(self):
        return self._pos

    def seek(self, offset, whence=0):
        self._pos = max(0, offset + (0, self._pos, self.length)[whence])
        self._i = 0
        return self._pos

    def readinto(self, buf):
        view, done = memoryview(buf).cast("B"), 0
        while done < len(view) and self._pos < self.length:
            while self._pos >= self._parts[self._i][0] + self._parts[self._i][2]:
                self._i += 1
            start, lba, n = self._parts[self._i]
            off = self._pos - start
            want = min(len(view) - done, n - off, 4 << 20)
            skip = off % SECTOR
            d = self._im.read(lba + off // SECTOR, (skip + want + SECTOR - 1) // SECTOR)[skip:skip + want]
            if not d:
                break
            view[done:done + len(d)] = d
            done += len(d)
            self._pos += len(d)
        return done

    def close(self):
        if not self.closed:
            self._im.close()
        super().close()


def open_cells(iso_path, cells) -> CellStream:
    """Binary file-like object yielding the VOB sectors of the given cells in order. Close it after use."""
    return CellStream(iso_path, cells)

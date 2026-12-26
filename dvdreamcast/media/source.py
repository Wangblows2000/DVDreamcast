"""DVD video objects as clean ffmpeg input.

A title is a chain of cells whose clocks restart at every VOB. ffmpeg only guesses at such jumps, so the navigation packs
(which state the exact presentation time of every video unit) are used to rewrite all time stamps onto one continuous title
clock: 0 = first picture. Only the packs of the wanted stream are passed on."""
from __future__ import annotations
import bisect, re, struct
from dataclasses import dataclass, field
import numpy as np
from ..dvd.reader import iter_cells, open_cells
from . import Cancelled, MediaError

SECTOR = 2048
BASE = 90000 * 10                       # added to all time stamps so that none is negative (audio may begin early)
JUMP = 45000                            # a step of more than 0.5 s between two units is a clock restart
VIDEO = 0xE0


@dataclass
class Timeline:
    """Title clock (90 kHz) of a list of cells."""
    cells: list
    units: list = field(default_factory=list)      # (cell index, first sector, offset: title time = stamp + offset)
    cell_start: list = field(default_factory=list) # exact title time of each cell, 90 kHz
    length: int = 0
    tail: int = 0                                  # from the start of the last unit with a picture to the end: how long it is held

    @property
    def seconds(self) -> float:
        return self.length / 90000

    def map_ms(self, ms: float) -> float:
        """Nominal title time (sum of the cells' stated durations, as in the DVD's tables) -> exact title time, ms."""
        t = 0
        for i, c in enumerate(self.cells):
            if ms < t + c.duration_ms or i == len(self.cells) - 1:
                end = (self.cell_start[i + 1] if i + 1 < len(self.cells) else self.length) / 90
                return min(self.cell_start[i] / 90 + (ms - t), end)
            t += c.duration_ms
        return ms


def scan(iso, cells, cancel=None) -> Timeline:
    """Read the navigation packs of the cells (jumping from unit to unit, so this takes no time)."""
    tl = Timeline(list(cells))
    t, off, prev_e, shown, stated, end = 0, None, None, 0, False, None
    with open_cells(iso, cells) as f:
        pos = 0
        for ci, c in enumerate(cells):
            tl.cell_start.append(t)
            lba, base = c.first_sector, pos
            while lba <= c.last_sector:
                if cancel is not None and cancel.is_set():
                    raise Cancelled()
                f.seek(base + (lba - c.first_sector) * SECTOR)
                s = f.read(SECTOR)
                if len(s) < SECTOR:
                    raise MediaError("The ISO ends in the middle of this title: the file is incomplete.")
                if s[0x26:0x2A] != b"\0\0\1\xbf" or s[0x400:0x404] != b"\0\0\1\xbf":
                    lba += 1
                    continue
                b, e = struct.unpack_from(">II", s, 0x39)
                ea, ref = struct.unpack_from(">II", s, 0x40F)
                # every VOB has its own clock: also a restart after a VOB shorter than JUMP is one
                fresh = lba == c.first_sector and ci > 0 and (cells[ci - 1].vob_id != c.vob_id or end != lba - 1)
                if off is None or fresh or abs(b - prev_e) > JUMP:
                    off = t - b                             # new clock: continue where the last unit ended
                if e <= b or e - b > 90000 * 3600:
                    e = b
                tl.units.append((ci, lba, off))
                if ref or not stated:                       # ref: end of the first key picture, 0 = a unit without pictures
                    shown, stated = b + off, stated or ref > 0
                t, prev_e = max(t, e + off), e
                lba += max(ea, 0) + 1 if ea <= c.last_sector - lba else 1
            pos += (c.last_sector - c.first_sector + 1) * SECTOR
            end = c.last_sector
    tl.length, tl.tail = t, t - shown
    if not tl.units:
        raise MediaError("No navigation data was found in this title; the DVD structure is damaged.")
    return tl


def _shift(a: np.ndarray, rows: np.ndarray, p: int, add: np.ndarray):
    """Add to the 33-bit time stamps at byte p of the given packs, in place."""
    b = a[rows, p:p + 5].astype(np.int64)
    v = ((b[:, 0] >> 1 & 7) << 30 | b[:, 1] << 22 | (b[:, 2] >> 1) << 15 | b[:, 3] << 7 | b[:, 4] >> 1) + add
    v = np.maximum(v, 0) & (1 << 33) - 1
    a[rows, p:p + 5] = np.stack([b[:, 0] & 0xF1 | (v >> 30 & 7) << 1, v >> 22 & 255, (v >> 15 & 127) << 1 | 1, v >> 7 & 255,
                                 (v & 127) << 1 | 1], 1).astype(np.uint8)


def packs(iso, tl: Timeline, stream: int, count: list | None = None, cancel=None):
    """Yields the packs of one stream (0xE0 video, 0xC0.. MPEG audio, 0x80.. / 0xA0.. private stream 1) with title time
    stamps (+ BASE). count: list whose first item is increased by the number of packs found."""
    keys = [(u[0], u[1]) for u in tl.units]
    offs = np.array([u[2] for u in tl.units], np.int64)
    for ci, lba, data in iter_cells(iso, tl.cells):
        if cancel is not None and cancel.is_set():
            raise Cancelled()
        n = len(data) // SECTOR
        a = np.frombuffer(data, np.uint8, n * SECTOR).reshape(n, SECTOR)
        ok = (a[:, 14] == 0) & (a[:, 15] == 0) & (a[:, 16] == 1)
        if stream >= 0xC0:
            ok &= a[:, 17] == stream
        else:
            ok &= (a[:, 17] == 0xBD) & (a[np.arange(n), np.minimum(23 + a[:, 22].astype(int), SECTOR - 1)] == stream)
        rows = np.flatnonzero(ok)
        if not len(rows):
            continue
        if count is not None:
            count[0] += len(rows)
        a = a[rows]                                          # a copy: writable
        # unit of each pack: the last one that starts at or before it
        lo = max(bisect.bisect_right(keys, (ci, lba)) - 1, 0)
        hi = max(bisect.bisect_right(keys, (ci, lba + n)), lo + 1)
        starts = np.array([k[1] if k[0] == ci else -1 for k in keys[lo:hi]])
        off = offs[lo:hi][np.maximum(np.searchsorted(starts, rows + lba, "right") - 1, 0)] + BASE
        fl = a[:, 21]
        for bit, p in ((0x80, 23), (0x40, 28)):
            r = np.flatnonzero(fl & bit)
            if len(r):
                _shift(a, r, p, off[r])
        yield a.tobytes()


_EXT = re.compile(rb"\x00\x00\x01\xb5([\x80-\x8f][\x00-\xff]{4})", re.S)


def picture_flags(iso, tl: Timeline, samples: int = 40) -> dict:
    """Interlacing flags of the coded pictures in evenly spread units: shares of progressive and repeat-field pictures."""
    prog = rep = field_ = total = 0
    cells = tl.cells
    step = max(1, len(tl.units) // samples)
    with open_cells(iso, cells) as f:
        base = np.cumsum([0] + [c.last_sector - c.first_sector + 1 for c in cells])
        for ci, lba, _ in tl.units[::step]:
            f.seek(int(base[ci] + lba - cells[ci].first_sector) * SECTOR)
            d = f.read(512 * SECTOR)
            es = b"".join(d[o + 23 + d[o + 22]:o + SECTOR] for o in range(0, len(d) - SECTOR + 1, SECTOR) if d[o + 17] == VIDEO)
            for m in _EXT.finditer(es):
                x = m[1]
                total += 1
                field_ += x[2] & 3 != 3
                rep += x[3] >> 1 & 1
                prog += x[4] >> 7
    return {"pictures": total, "progressive": prog / max(total, 1), "repeat": rep / max(total, 1), "field": field_ / max(total, 1)}

"""DVD subpictures (subtitles, menu button overlays): demultiplexer and decoder.

    for ev in spu.iter_events(iso, title.cells, sub.stream_id): ...      # times on the title's timeline, 0 = first frame
Lower level: iter_spu / iter_spu_multi (raw packets), decode_packet (one packet -> events with relative times).
"""
from __future__ import annotations
import struct
from dataclasses import dataclass

import numpy as np

from .iso import SECTOR
from .nav import is_nav
from .reader import iter_cells

JUMP = 45000                       # 0.5 s: larger steps between VOBUs of a cell are clock restarts


@dataclass
class SpuEvent:
    start_ms: int
    end_ms: int | None             # None only from decode_packet: "until replaced"
    x: int
    y: int
    w: int
    h: int
    pixels: np.ndarray             # uint8 [h, w], codes 0..3
    color: list[int]               # palette index of code 0..3
    contrast: list[int]            # 0 (transparent) .. 15 (opaque) of code 0..3
    forced: bool = False


def _pts(d, p):
    return (d[p] >> 1 & 7) << 30 | d[p + 1] << 22 | (d[p + 2] >> 1) << 15 | d[p + 3] << 7 | d[p + 4] >> 1


def iter_spu_multi(iso_path, cells, stream_ids=None):
    """(stream id 0x20..0x3f, pts_ms on the timeline of the cells, raw SPU packet) for the wanted (default: all) streams."""
    wanted = None if stream_ids is None else set(stream_ids)
    starts, t = [], 0
    for c in cells:
        starts.append(t * 90)
        t += c.duration_ms
    open_: dict[int, list] = {}                    # stream -> [pts_ms, bytearray]
    cur, offset, prev_e = -1, None, None           # offset: title time = pts + offset (90 kHz)
    for ci, _, data in iter_cells(iso_path, cells):
        n = len(data) // SECTOR
        a = np.frombuffer(data, np.uint8, n * SECTOR).reshape(n, SECTOR)
        if ci != cur:
            cur, offset, prev_e = ci, None, None
        # private stream 1 with a subpicture substream, or a navigation pack (system header at 14)
        hdr = np.minimum(23 + a[:, 22].astype(int), SECTOR - 1)
        sid = a[np.arange(n), hdr]
        hit = np.nonzero(((a[:, 17] == 0xBD) & (sid & 0xE0 == 0x20)) | ((a[:, 17] == 0xBB) & (a[:, 0x29] == 0xBF)))[0]
        for i in hit.tolist():
            s = data[i * SECTOR:(i + 1) * SECTOR]
            if s[17] == 0xBB:
                if is_nav(s):
                    b, e = struct.unpack_from(">II", s, 0x2D + 0x0C)
                    if offset is None:
                        offset = starts[ci] - b
                    elif prev_e is not None and abs(b - prev_e) > JUMP:
                        offset += prev_e - b
                    prev_e = e
                continue
            st, q = s[int(hdr[i])], int(hdr[i]) + 1
            if s[14:17] != b"\0\0\1" or wanted is not None and st not in wanted:
                continue
            end = min(20 + (s[18] << 8 | s[19]), SECTOR)
            if s[21] & 0x80:                       # a PTS starts a new packet
                pts = _pts(s, 23)
                if offset is None:
                    offset = starts[ci] - pts
                open_[st] = [round((pts + offset) / 90), bytearray()]
            buf = open_.get(st)
            if buf is None:
                continue
            buf[1] += s[q:end]
            size = buf[1][0] << 8 | buf[1][1] if len(buf[1]) > 1 else 0
            if len(buf[1]) > 1 and len(buf[1]) >= size:
                del open_[st]
                if size > 4:
                    yield st, buf[0], bytes(buf[1][:size])


def iter_spu(iso_path, cells, stream_id):
    """(pts_ms, raw SPU packet) of one substream."""
    for _, t, p in iter_spu_multi(iso_path, cells, (stream_id,)):
        yield t, p


def _rle(d: bytes, p: int, out: np.ndarray):
    """One field: runs of 2-bit codes in 4..16 bit units, byte aligned at each line end."""
    w, pos, end = out.shape[1], p * 2, len(d) * 2

    def nib():
        nonlocal pos
        if pos >= end:
            raise IndexError
        v = d[pos >> 1]
        pos += 1
        return v & 15 if not pos & 1 else v >> 4
    try:
        for row in out:
            x = 0
            while x < w:
                v = nib()
                if v < 4:
                    v = v << 4 | nib()
                    if v < 0x10:
                        v = v << 4 | nib()
                        if v < 0x40:
                            v = v << 4 | nib()
                n = v >> 2 or w - x                # 0 = to the end of the line
                if v & 3:
                    row[x:x + n] = v & 3
                x += n
            pos += pos & 1
    except IndexError:
        pass                                       # truncated data: the rest stays transparent


def decode_packet(pkt: bytes, start_ms: int = 0) -> list[SpuEvent]:
    """All display events of one SPU packet. Damaged packets give what is decodable, never an exception."""
    if len(pkt) < 4:
        return []
    q = pkt[2] << 8 | pkt[3]
    color, contrast, area, data = [0, 1, 2, 3], [0, 15, 15, 15], None, None
    forced = shown = False
    images: dict = {}
    out: list[SpuEvent] = []
    seen = set()

    def close(t):
        if out and out[-1].end_ms is None:
            out[-1].end_ms = t
            if t <= out[-1].start_ms:
                out.pop()

    def image():
        key = (area, data)
        if key not in images:
            x0, x1, y0, y1 = area
            a = np.zeros((y1 - y0 + 1, x1 - x0 + 1), np.uint8)
            _rle(pkt, data[0], a[0::2])
            _rle(pkt, data[1], a[1::2])
            images[key] = a
        return images[key]

    while q + 4 <= len(pkt) and q not in seen:
        seen.add(q)
        t = start_ms + round((pkt[q] << 8 | pkt[q + 1]) * 1024 / 90)
        nxt, p, changed = pkt[q + 2] << 8 | pkt[q + 3], q + 4, False
        while p < len(pkt):
            c, p = pkt[p], p + 1
            a = pkt[p:p + 6]
            if c in (0, 1):
                forced, shown, changed = forced or c == 0, True, True
            elif c == 2:
                shown, changed = False, True
            elif c in (3, 4) and len(a) >= 2:
                v = [a[1] & 15, a[1] >> 4, a[0] & 15, a[0] >> 4]
                if c == 3:
                    color = v
                else:
                    contrast = v
                changed, p = True, p + 2
            elif c == 5 and len(a) == 6:
                x0, x1 = a[0] << 4 | a[1] >> 4, (a[1] & 15) << 8 | a[2]
                y0, y1 = a[3] << 4 | a[4] >> 4, (a[4] & 15) << 8 | a[5]
                area = (x0, x1, y0, y1) if x0 <= x1 < 1024 and y0 <= y1 < 1024 else None
                changed, p = True, p + 6
            elif c == 6 and len(a) >= 4:
                data, changed, p = (a[0] << 8 | a[1], a[2] << 8 | a[3]), True, p + 4
            elif c == 7 and len(a) >= 2:           # CHG_COLCON (per-line colours): the base colours are used
                p += max(a[0] << 8 | a[1], 2)
            else:                                  # 0xFF end, or garbage
                break
        if changed:
            last = out[-1] if out and out[-1].end_ms is None else None
            if shown and area and data:
                img = image()
                if not last or last.pixels is not img or last.color != color or last.contrast != contrast:
                    close(t)
                    out.append(SpuEvent(t, None, area[0], area[2], img.shape[1], img.shape[0], img, list(color),
                                        list(contrast), forced))
                elif last:
                    last.forced = forced
            else:
                close(t)
        if nxt <= q:
            break
        q = nxt
    return out


def is_forced(pkt: bytes) -> bool:
    """True when the packet's first control sequence contains the forced start command (shown with subtitles off)."""
    p = (pkt[2] << 8 | pkt[3]) + 4 if len(pkt) > 4 else len(pkt)
    while p < len(pkt) and pkt[p] in (1, 2, 3, 4, 5, 6):
        p += (0, 1, 1, 3, 3, 7, 5)[pkt[p]]
    return p < len(pkt) and pkt[p] == 0


def crop(e: SpuEvent) -> SpuEvent | None:
    """Reduces the rectangle (often the full frame) to the visible pixels; None when nothing is visible."""
    vis = np.array([c > 0 for c in e.contrast])[e.pixels]
    ys, xs = np.nonzero(vis.any(1))[0], np.nonzero(vis.any(0))[0]
    if not len(ys):
        return None
    y0, y1, x0, x1 = int(ys[0]), int(ys[-1]) + 1, int(xs[0]), int(xs[-1]) + 1
    e.x, e.y, e.w, e.h, e.pixels = e.x + x0, e.y + y0, x1 - x0, y1 - y0, e.pixels[y0:y1, x0:x1]
    return e


def iter_events(iso_path, cells, stream_id, visible_only: bool = False):
    """Decoded events in time order; a new packet ends what the previous one left on screen.
    visible_only: rectangles are cropped to the visible pixels and invisible events dropped. Not for menus: the contrast of
    a button overlay is usually 0, only the highlight colours make it visible."""
    total = sum(c.duration_ms for c in cells)
    held: list[SpuEvent] = []
    for t, pkt in iter_spu(iso_path, cells, stream_id):
        evs = decode_packet(pkt, t)
        yield from _finish(held, evs[0].start_ms if evs else t)
        held = [c for e in evs if (c := crop(e))] if visible_only else evs
    yield from _finish(held, total)


def _finish(evs, limit):
    for e in evs:
        e.end_ms = limit if e.end_ms is None else min(e.end_ms, limit)
        e.start_ms = max(e.start_ms, 0)
        if e.end_ms > e.start_ms:
            yield e

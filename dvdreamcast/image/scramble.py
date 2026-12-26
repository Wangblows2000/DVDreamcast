"""The 1ST_READ.BIN scrambling of CD boot discs (same permutation as KallistiOS utils/scramble, after M. Comstedt).
The boot ROM undoes it when it loads a program from a CD; GD-ROM programs are stored as they are."""
from __future__ import annotations

MAXCHUNK = 2048 * 1024


def _slices(size: int):
    """Yield the source offset of each 32-byte slice, in the order it appears in the scrambled file."""
    seed, off, left, chunk = size & 0xFFFF, 0, size, MAXCHUNK
    while chunk >= 32:
        while left >= chunk:
            idx = list(range(chunk // 32))
            for i in range(len(idx) - 1, -1, -1):
                seed = (seed * 2109 + 9273) & 0x7FFF
                x = (((seed + 0xC000) & 0xFFFF) * i) >> 16
                idx[i], idx[x] = idx[x], idx[i]
                yield off + 32 * idx[i]
            off += chunk
            left -= chunk
        chunk >>= 1


def scramble(data: bytes) -> bytes:
    out = b"".join(data[o:o + 32] for o in _slices(len(data)))
    return out + data[len(out):]


def descramble(data: bytes) -> bytes:
    out, pos = bytearray(data), 0
    for o in _slices(len(data)):
        out[o:o + 32] = data[pos:pos + 32]
        pos += 32
    return bytes(out)

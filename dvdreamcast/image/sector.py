"""CD-ROM mode 2 form 1 encoding (ECMA-130: EDC and Reed-Solomon product code), vectorised over sectors with numpy.
Stored form is 2336 bytes: subheader (8), user data (2048), EDC (4), P parity (172), Q parity (104)."""
from __future__ import annotations
import numpy as np

SUBHEADER = (0, 0, 0x08, 0) * 2                     # file 0, channel 0, submode "data", coding 0
BATCH = 256


def _edc_tables():
    t = np.arange(256, dtype=np.uint32)
    for _ in range(8):
        t = (t >> 1) ^ np.where(t & 1, 0xD8018001, 0).astype(np.uint32)
    tabs = [t]
    for _ in range(3):
        tabs.append((tabs[-1] >> 8) ^ t[tabs[-1] & 255])
    return tabs


_EDC = _edc_tables()
_F = np.array([((i << 1) ^ (0x11D if i & 0x80 else 0)) & 255 for i in range(256)], dtype=np.uint8)
_B = np.zeros(256, dtype=np.uint8)
_B[np.arange(256) ^ _F] = np.arange(256)


def _indices(majors, minors, mult, inc):
    size = majors * minors
    return np.array([[((m >> 1) * mult + (m & 1) + k * inc) % size for m in range(majors)] for k in range(minors)])


_P = _indices(86, 24, 2, 86)
_Q = _indices(52, 43, 86, 88)


def _parity(block, index):
    a = np.zeros((len(block), index.shape[1]), dtype=np.uint8)
    b = a.copy()
    for row in index:
        d = block.take(row, axis=1)
        a = _F.take(a ^ d)
        b ^= d
    a = _B.take(_F.take(a) ^ b)
    return np.concatenate([a, a ^ b], axis=1)


def encode_mode2(data: bytes) -> bytes:
    """Whole 2048-byte sectors -> the same sectors as 2336-byte mode 2 form 1."""
    src = np.frombuffer(data, dtype=np.uint8).reshape(-1, 2048)
    out = []
    for i in range(0, len(src), BATCH):
        part = src[i:i + BATCH]
        s = np.zeros((len(part), 4 + 2336), dtype=np.uint8)     # 4 header bytes count as zero in mode 2
        s[:, 4:12] = SUBHEADER
        s[:, 12:2060] = part
        words = np.ascontiguousarray(s[:, 4:2060]).view("<u4").T
        edc = np.zeros(len(part), dtype=np.uint32)
        for w in words:
            x = edc ^ w
            edc = _EDC[3].take(x & 255) ^ _EDC[2].take((x >> 8) & 255) ^ _EDC[1].take((x >> 16) & 255) ^ _EDC[0].take(x >> 24)
        s[:, 2060:2064] = edc.astype("<u4")[:, None].view(np.uint8)
        s[:, 2064:2236] = _parity(s[:, :2064], _P)
        s[:, 2236:2340] = _parity(s[:, :2236], _Q)
        out.append(s[:, 4:].tobytes())
    return b"".join(out)

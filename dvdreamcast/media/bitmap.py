"""16-colour bitmaps of the player (dci_bitmap in player/include/dcfmt.h): scaling, quantising, run-length coding.

Images are float arrays (h, w, 4), PREMULTIPLIED r, g, b, a in 0..1, so averaging never darkens or fringes edges."""
from __future__ import annotations
import math, struct
import numpy as np

HEAD = struct.Struct("<HH16H")


def ycrcb_to_rgb(c: int) -> tuple[float, float, float]:
    """DVD subpicture palette entry 0x00YYCrCb (BT.601, limited range) -> r, g, b in 0..1."""
    y, cr, cb = ((c >> 16 & 255) - 16) / 219, ((c >> 8 & 255) - 128) / 224, ((c & 255) - 128) / 224
    return tuple(min(1.0, max(0.0, v)) for v in (y + 1.402 * cr, y - 0.344136 * cb - 0.714136 * cr, y + 1.772 * cb))


def _coverage(o0: int, o1: int, start: int, n: int, s: float) -> np.ndarray:
    """Matrix [output pixels o0..o1-1, n source pixels from position start]: share of each output pixel covered."""
    e = (start + np.arange(n + 1)) * s
    o = np.arange(o0, o1)[:, None]
    return (np.clip(np.minimum(e[1:], o + 1) - np.maximum(e[:-1], o), 0, None)).astype(np.float32)


def scale(src: np.ndarray, x: int, y: int, sx: float, sy: float, max_w: int, max_h: int):
    """Scale a premultiplied image that sits at source position (x, y) by (sx, sy) with area averaging, keeping its exact
    sub-pixel position. Returns (image, x, y) in the target space, clipped to max_w x max_h; None if nothing is left."""
    h, w = src.shape[:2]
    x0, y0 = max(0, math.floor(x * sx + 1e-6)), max(0, math.floor(y * sy + 1e-6))
    x1, y1 = min(max_w, math.ceil((x + w) * sx - 1e-6)), min(max_h, math.ceil((y + h) * sy - 1e-6))
    if x1 <= x0 or y1 <= y0:
        return None
    wy, wx = _coverage(y0, y1, y, h, sy), _coverage(x0, x1, x, w, sx)
    out = np.einsum("ij,jkc->ikc", wy, src, optimize=True)
    out = np.einsum("lk,ikc->ilc", wx, out, optimize=True)
    return np.clip(out, 0, 1), x0, y0


def trim(img: np.ndarray, x: int, y: int):
    """Cut fully transparent borders. (image, x, y) or None when nothing is visible."""
    a = img[..., 3] > 1 / 32
    rows, cols = np.flatnonzero(a.any(1)), np.flatnonzero(a.any(0))
    if not len(rows):
        return None
    return img[rows[0]:rows[-1] + 1, cols[0]:cols[-1] + 1], x + int(cols[0]), y + int(rows[0])


def quantise(img: np.ndarray) -> tuple[np.ndarray, list[int]]:
    """Premultiplied image -> (indices uint8, 16 ARGB4444 colours); index 0 is transparent, at most 15 others."""
    a = img[..., 3]
    vis = a > 1 / 32
    idx = np.zeros(a.shape, np.uint8)
    pal = [0] * 16
    if not vis.any():
        return idx, pal
    px = img[vis]
    al = px[:, 3:4]
    q = np.rint(np.concatenate([al, np.clip(px[:, :3] / al, 0, 1)], 1) * 15).astype(np.int32)
    q[:, 0] = np.maximum(q[:, 0], 1)
    code = q[:, 0] << 12 | q[:, 1] << 8 | q[:, 2] << 4 | q[:, 3]
    uniq, inv, cnt = np.unique(code, return_inverse=True, return_counts=True)
    inv = inv.reshape(-1)
    if len(uniq) > 15:                                  # weighted k-means in premultiplied space, farthest-point start
        c = np.stack([uniq >> 12, uniq >> 8 & 15, uniq >> 4 & 15, uniq & 15], 1) / 15.0
        c[:, 1:] *= c[:, :1]
        wt = cnt.astype(np.float64)
        cen = [c[wt.argmax()]]
        d = ((c - cen[0]) ** 2).sum(1)
        while len(cen) < 15:
            cen.append(c[(d * np.sqrt(wt)).argmax()])
            d = np.minimum(d, ((c - cen[-1]) ** 2).sum(1))
        cen = np.array(cen)
        for _ in range(8):
            near = ((c[:, None] - cen[None]) ** 2).sum(2).argmin(1)
            for k in range(15):
                m = near == k
                if m.any():
                    cen[k] = np.average(c[m], axis=0, weights=wt[m])
        near = ((c[:, None] - cen[None]) ** 2).sum(2).argmin(1)
        ca = np.maximum(cen[:, :1], 1 / 15)
        o = np.rint(np.concatenate([ca, np.clip(cen[:, 1:] / ca, 0, 1)], 1) * 15).astype(int)
        inv = near[inv]
        uniq = o[:, 0] << 12 | o[:, 1] << 8 | o[:, 2] << 4 | o[:, 3]
    idx[vis] = inv + 1
    pal[1:1 + len(uniq)] = [int(v) for v in uniq]
    return idx, pal


def encode(idx: np.ndarray, pal: list[int]) -> bytes:
    """Indices + palette -> dci_bitmap."""
    h, w = idx.shape
    if not (0 < w <= 640 and 0 < h <= 480) or idx.max(initial=0) > 15:
        raise ValueError(f"bitmap {w}x{h} is out of range")
    out = bytearray(HEAD.pack(w, h, 0, *pal[1:]))
    brk = np.ones((h, w), bool)                          # True where a run starts
    brk[:, 1:] = idx[:, 1:] != idx[:, :-1]
    pos = np.flatnonzero(brk)
    lens = np.diff(np.append(pos, h * w)).tolist()
    vals = idx.reshape(-1)[pos].tolist()
    for p, n, v in zip(pos.tolist(), lens, vals):
        if v == 0 and (p + n) % w == 0:
            out.append(0)
            continue
        while n >= 8:
            m = min(n, 135)
            out += bytes((0x80 | m - 8, v))
            n -= m
        if n:
            out.append(n << 4 | v)
    return bytes(out)


def decode(data: bytes) -> tuple[np.ndarray, list[int]]:
    """dci_bitmap -> (indices, palette). Raises ValueError on any damage (used by the verifiers)."""
    if len(data) < HEAD.size:
        raise ValueError("bitmap too short")
    w, h, *pal = HEAD.unpack_from(data)
    if not (0 < w <= 640 and 0 < h <= 480):
        raise ValueError(f"bitmap size {w}x{h}")
    if pal[0]:
        raise ValueError("palette entry 0 is not transparent")
    idx = np.zeros((h, w), np.uint8)
    p = HEAD.size
    try:
        for row in idx:
            x = 0
            while x < w:
                b = data[p]; p += 1
                if b == 0:
                    break
                if b < 16:
                    raise ValueError("bad run code")
                if b & 0x80:
                    n, v = (b & 127) + 8, data[p]; p += 1
                else:
                    n, v = b >> 4, b & 15
                if v > 15 or x + n > w:
                    raise ValueError("run crosses the row end")
                row[x:x + n] = v
                x += n
    except IndexError:
        raise ValueError("bitmap data ends early") from None
    if p != len(data):
        raise ValueError("extra data after the bitmap")
    return idx, pal


def make(img: np.ndarray, x: int, y: int):
    """Premultiplied picture-space image -> (x, y, w, h, dci_bitmap) or None when invisible."""
    t = trim(img, x, y)
    if t is None:
        return None
    img, x, y = t
    return x, y, img.shape[1], img.shape[0], encode(*quantise(img))


def to_rgba(data: bytes) -> np.ndarray:
    """dci_bitmap -> uint8 RGBA, for tests and previews."""
    idx, pal = decode(data)
    lut = np.array([[(c >> 8 & 15) * 17, (c >> 4 & 15) * 17, (c & 15) * 17, (c >> 12) * 17] for c in pal], np.uint8)
    return lut[idx]

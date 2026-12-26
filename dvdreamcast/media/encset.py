"""Encoder settings, derived from what the player can decode in real time (limits.py)."""
from __future__ import annotations
import functools
from fractions import Fraction
from . import limits

# The console's YUV converter takes full-range BT.601. MPEG-1 has no range flag and ffmpeg believes it is always limited
# range: without the relabelling at the end it would silently convert everything back.
SCALE_COLOUR = "out_range=pc:out_color_matrix=bt601"
TAIL = "setsar=1,format=yuv420p,setparams=range=tv"
STILL_FPS = Fraction(25)
MAX_SIZE = (limits.MAX_WIDTH, limits.MAX_HEIGHT)
# Video and sound together. The drive spins at constant speed (12x at the edge, about 5x = 750 KB/s at the start of a CD-R);
# 500 KB/s leaves a third of the slowest rate for seeks and retries. Estimated, not measured on a console.
MAX_TOTAL_KBPS = 4000
LONG_GOP_KBPS = 1200


@functools.lru_cache(200)
def best(fps: Fraction, aspect: str, profile: str) -> tuple[int, int, int, int, int]:
    """(width, height, average kbit/s, peak kbit/s, B pictures)"""
    return limits.max_format(fps, aspect if aspect in ("4:3", "16:9") else "4:3", profile)


def gop(fps: Fraction, b_frames: int, kbps: float = 1e9) -> int:
    """1 + n * (B B P) so that a closed GOP is used completely. About half a second; a second at low bitrates, where key
    frames eat up what the other pictures need (measured at 500 kbit/s: 1.6 to 3.8 VMAF points better at the same size).
    Not at high ones: a chunk is at least one GOP with all its sound tracks and must stay below DCV_MAX_CHUNK."""
    m = b_frames + 1
    return m * max(1, round(float(fps) * (1 if kbps <= LONG_GOP_KBPS else 0.5) / m)) + 1


def fit_size(w: int, h: int, fps: Fraction, aspect: str) -> tuple[int, int]:
    """Multiples of 16 within the player's limits; too many pixels per second are scaled down in proportion."""
    W, H, *_ = best(fps, aspect, "quality")
    f = min(1.0, (W * H / max(1, w * h)) ** 0.5)
    lim = lambda v, m: max(96, min(m, int(v * f + (8 if f < 1 else 0)) // 16 * 16))
    w, h = lim(w, MAX_SIZE[0]), lim(h, MAX_SIZE[1])
    while w * h > W * H:
        w, h = (w - 16, h) if w * H >= h * W else (w, h - 16)
    return w, h


def max_kbps(size, fps: Fraction, aspect: str, profile: str, other_kbps: float = 0) -> int:
    """Highest average video bitrate for this picture size next to the sound. What the player decodes at its largest size it
    also decodes with fewer pixels; but beyond about 1 bit per pixel a picture gains nothing."""
    W, H, k, *_ = best(fps, aspect, profile)
    px = size[0] * size[1]
    part = min(1.0, (px / (W * H)) ** 0.75)
    return int(max(200, min(max(k * part, min(k, px * float(fps) / 1000)), MAX_TOTAL_KBPS - other_kbps)))


def rate_control(kbps: int, fps: Fraction, aspect: str) -> tuple[int, int]:
    """(peak kbit/s, buffer kbit). The buffer holds at most a second, which keeps each chunk far below DCV_MAX_CHUNK."""
    peak = min(round(kbps * 1.8), max(best(fps, aspect, "quality")[3], kbps))
    return peak, min(peak, 3200)

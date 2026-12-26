"""Encoder settings derived from what the player can decode (limits.py)."""
from __future__ import annotations
from fractions import Fraction
try:
    from . import limits
except ImportError:
    limits = None

B_FRAMES = 2
MAX_KBPS = 1800
SIZE = {"4:3": (512, 384), "16:9": (512, 288)}
SCALE_COLOUR = "in_range=tv:out_range=pc:out_color_matrix=bt601"
ENCODER_ARGS: list = []


def gop(fps: Fraction) -> int:
    """About half a second, 1 + n * (B B P) so that a closed GOP is used completely."""
    m = B_FRAMES + 1
    return m * max(1, round(float(fps) / 2 / m)) + 1


def peak_kbps(kbps: int) -> int:
    return round(min(kbps * 1.6, max(MAX_KBPS * 1.4, kbps)))


def vbv_kbit(kbps: int) -> int:
    """One second at peak rate at most: keeps every chunk far below DCV_MAX_CHUNK."""
    return min(peak_kbps(kbps), 3200)


MAX_SIZE = (640, 480)
STILL_FPS = Fraction(25)
MAX_TOTAL_KBPS = 5000


def max_kbps(size, fps: Fraction, audio_kbps: float = 0) -> int:
    """Highest average video bitrate for this picture size next to the audio."""
    px = size[0] * size[1] * float(fps)
    full = SIZE["4:3"][0] * SIZE["4:3"][1] * 25
    return int(max(200, min(MAX_KBPS * max(0.4, min(1.0, (px / full) ** 0.75)), MAX_TOTAL_KBPS - audio_kbps)))

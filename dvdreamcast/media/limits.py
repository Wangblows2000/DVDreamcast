"""What the player can decode in real time. PROVISIONAL (lead, 26 Dec 21:35): replaced by the decoder agent's measured table."""
from fractions import Fraction
WIDTH_STEP = 16
MAX_WIDTH, MAX_HEIGHT = 640, 480
B_FRAMES = 2
_SIZES = {"4:3": (512, 384), "16:9": (512, 288)}          # at up to 25 pictures/s
_KBPS = {"quality": 1800, "balanced": 1600, "content": 1200}


def max_format(fps, aspect="4:3", profile="quality"):
    """(width, height, max average kbps, max peak kbps, b_frames) that plays without drops."""
    w, h = _SIZES[aspect]
    if Fraction(fps) > 26:
        w, h = (448, 336) if aspect == "4:3" else (448, 256)
    k = _KBPS[profile]
    return w, h, k, k * 2, B_FRAMES

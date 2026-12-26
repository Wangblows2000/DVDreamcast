"""How good a converted picture looks on the TV: which picture size suits a bitrate, and from where on more discs are needed.

score() is a formula fitted to 64 measurements (26 Dec 2026): 8 s clips (PAL animation, NTSC video, 16:9 animation at 30 and
24 pictures/s), encoded exactly as video.py does it at 250 to 1600 kbit/s, 320 to 576 pixels wide, decoded, enlarged to the
size on the TV (640x480, 16:9 640x360) with the console's bilinear filter and compared with the DVD's picture by VMAF
(0..100; about 40 poor, 60 fair, 80 good). Best width at each bitrate, VMAF there / VMAF at the console's largest size:
  kbit/s         250        350        500        700        1200
  PAL 4:3        320 46/-   384 60/-   448 72/70  448 81/80  512 89     - : the encoder gives up, "bitrate too low"
  NTSC 4:3       320 51/-   384 65/-   448 73/72  512 79     512 84     (the console plays 448 at most)
  16:9 30/s      320 35/-   384 51/-   512 64     448 74/74  512 84
  16:9 24/s      448 58/-   512 70     512 77     512 81     512 83
The size the formula picks is never more than 1 point below the measured best one. Its mean error is 3 points; it is on the
careful side by about 4 because no live-action film was among the clips and film grain needs more bits than animation.
"""
from __future__ import annotations
import numpy as np

SHOWN = {"4:3": 640 * 480, "16:9": 640 * 360}            # pixels of the picture on the TV
# Below this the picture is poor: blocks and smeared movement are plain to see. Maximum quality takes another disc only then.
ACCEPTABLE = 50.0
GOOD = 65.0
WORDS = ((78, "excellent"), (GOOD, "good"), (ACCEPTABLE, "fair"), (0, "poor"))
SHARP_A, SHARP_B, BPP, SLOPE = 0.641, 4.68, 0.0397, 0.949
MIN_BPP = 0.105                 # below this many bits per pixel the encoder cannot keep the bitrate in hard scenes


def score(size, kbps, fps: float, aspect: str = "4:3", source: int = 720 * 480):
    """0..100; kbps may be an array. source: pixels of the DVD's picture (nothing is lost against a small one)."""
    px, fps = size[0] * size[1], float(fps)
    share = min(1.0, px / min(source, SHOWN.get(aspect, SHOWN["4:3"])))
    bpp = np.asarray(kbps) * 1000 / (px * fps)
    # fewer pixels have more detail each, more pictures per second differ less: total bitrate counts, not bits per pixel
    x = (bpp * (px / 2e5) * (fps / 25) / BPP) ** SLOPE
    s = 100 * (1 - SHARP_A * (1 - share) ** SHARP_B) * x / (1 + x) * np.minimum(1, bpp / MIN_BPP)
    return float(s) if np.ndim(s) == 0 else s


def word(s: float) -> str:
    return next(w for v, w in WORDS if s >= v)

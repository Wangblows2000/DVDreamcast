"""What the player can decode in real time: the largest picture and the highest bitrate per frame rate and shape.

NO CONSOLE WAS MEASURED. The figures come from an emulator (Flycast) with a timing model of the SH-4 caches, memory and
store queues. Its cost of sending the picture to the graphics chip (about 8 ms for 512x384) is a pessimistic guess; without
it a picture takes about a quarter less. The decoder ran alone (player/tests/dec_bench.c, decode and upload together).

Method, 26 Dec 2026: 100 pictures of a hard scene (fast PAL animation; an NTSC extra and a second animation scene as checks),
scaled and encoded in two passes like media/video.py (2 B pictures, peak 1.8 x average), time of every picture taken.
  safe average: the mean time is about 80 % of a picture period; the rest is for sound, disc, subtitles and menus on top
  safe peak   : the clip five times in a row, 8 % added to every time, only 3 pictures decoded ahead: no picture late. The
                encoder's buffer (about 1 s) lets 4 hard seconds run a quarter above the peak; the peak is set below for that
kbit per picture -> mean / 95 % / longest ms, and the bitrate and share of the period at 25 or 29.97 pictures/s:
  512x384   70  29.4 36.0 37.5  1760 73 %       448x336   58  22.4 28.3 33.4  1741 67 %
           102  33.7 41.3 44.3  2560 84 %                 85  24.9 31.0 33.6  2551 75 %
           119  34.7 42.3 43.6  2974 87 %                112  27.1 34.2 35.5  3351 81 %
           135  35.3 43.2 45.6  3376 88 % late           145  29.7 37.3 38.7  4346 89 % late
           175  38.4 47.1 49.0  4379 96 % late  448x256   58  18.4 22.9 26.9  1745 55 %
  512x288   70  23.4 28.6 30.4  1762 58 %                145  24.2 30.6 33.2  4353 73 %
           102  27.0 33.5 37.6  2561 67 %       512x288 at 29.97:
           136  28.0 34.5 38.6  3388 70 %                102  27.0 33.5 37.6  3070 81 %
           176  31.1 37.6 41.1  4388 78 %                136  28.0 34.5 38.6  4061 84 %
  576x320  103  30.5 37.1 41.6  2565 76 %                176  31.1 37.6 41.1  5260 93 % late
           127  33.2 40.9 41.7  3170 83 %       576x432   70  35.1 41.4 43.2  1758 88 % at 25
At 23.976 the same pictures have 4 % more time. Fit over all sizes: ms = 0.13 * kilopixels + 0.07 * kbit, within 1.2 ms:
the picture size costs more than the bitrate.

Why these sizes: at 29.97 a 16:9 picture may have 512x288 instead of 448x256 (better at every rate tried, except in the hard
scene at 3 to 3.6 Mbit/s, where they are equal). 576x320 would also play at 23.976 and 25, but only up to about 2900 kbit/s:
slightly better at 1200 kbit/s, slightly worse at the top, and a hard film fills a disc less. 512x384 at 29.97 is too slow.

Bitrate that brings nothing: the encoder's finest quantiser is 2 (video.py, -qmin 2); a scene cannot use more than it needs
there. Measured per scene at 512x288 to 512x384: still or flat pictures 0.4 to 1.3 Mbit/s, ordinary scenes 1.7 to 3.8,
only fast detailed action 4.7 to 9 (17 scenes of two DVDs). So many films cannot use the highest rates: from about
2 Mbit/s on, expect the file to come out smaller than planned."""
from fractions import Fraction
WIDTH_STEP = 16
MAX_WIDTH, MAX_HEIGHT = 640, 480
B_FRAMES = 2
# up to this many pictures/s: shape -> width, height, safe average kbit/s, safe peak kbit/s. With a stereo track (350 kbit/s)
# all averages stay below 5 Mbit/s, what a CD-R is expected to deliver; encset.MAX_TOTAL_KBPS limits video + sound.
_TABLE = ((Fraction(49, 2), {"4:3": (512, 384, 2400, 2600), "16:9": (512, 288, 4200, 4400)}),
          (Fraction(26), {"4:3": (512, 384, 2200, 2400), "16:9": (512, 288, 4200, 4400)}),
          (Fraction(1000), {"4:3": (448, 336, 3000, 3300), "16:9": (512, 288, 3000, 3500)}))


def max_format(fps, aspect="4:3", profile="quality"):
    """(width, height, max average kbps, max peak kbps, b_frames) that plays without drops. The same for every profile:
    each fills its discs, they differ in the number of discs and in the lowest quality they accept (build/plan.py)."""
    w, h, k, peak = next(t for top, t in _TABLE if Fraction(fps) <= top)[aspect]
    return w, h, k, peak, B_FRAMES

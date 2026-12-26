"""Synthetic DVD video objects for the tests: ffmpeg's DVD multiplexer writes the packs, this module fills in the navigation
packs (unit times, unit lengths) that ffmpeg leaves empty and can restart the clock, so a file of sectors acts as an ISO."""
import struct
from dvdreamcast import model
from dvdreamcast.media import tools

SECTOR = 2048


def _get(d, p):
    return (d[p] >> 1 & 7) << 30 | d[p + 1] << 22 | (d[p + 2] >> 1) << 15 | d[p + 3] << 7 | d[p + 4] >> 1


def _put(d, p, v):
    d[p:p + 5] = bytes([d[p] & 0xF1 | (v >> 30 & 7) << 1, v >> 22 & 255, (v >> 15 & 127) << 1 | 1, v >> 7 & 255, (v & 127) << 1 | 1])


def vob(path, args, ticks, clock=0):
    """Encode with ffmpeg (args: inputs and codecs) and patch the navigation packs. ticks: length, 90 kHz."""
    tools.run([*args, "-f", "dvd", path])
    d = bytearray(path.read_bytes())
    n = len(d) // SECTOR
    nav = [i for i in range(n) if d[i * SECTOR + 17] == 0xBB and d[i * SECTOR + 0x26:i * SECTOR + 0x2A] == b"\0\0\1\xbf"]
    start = []
    for k, i in enumerate(nav):
        end = nav[k + 1] if k + 1 < len(nav) else n
        ps = [_get(d, j * SECTOR + 23) for j in range(i, end) if d[j * SECTOR + 17] == 0xE0 and d[j * SECTOR + 21] & 0x80]
        start.append(min(ps) if ps else None)
    assert start[0] is not None
    for k, i in enumerate(nav):
        end = nav[k + 1] if k + 1 < len(nav) else n
        e = start[k + 1] if k + 1 < len(nav) else start[0] + ticks
        struct.pack_into(">II", d, i * SECTOR + 0x39, start[k] + clock, e + clock)
        struct.pack_into(">I", d, i * SECTOR + 0x40F, end - i - 1)
    for j in range(n):
        o = j * SECTOR
        if d[o + 17] in (0xE0, 0xBD, 0xC0) and d[o + 21] & 0x80:
            _put(d, o + 23, _get(d, o + 23) + clock)
            if d[o + 21] & 0x40:
                _put(d, o + 28, _get(d, o + 28) + clock)
    return bytes(d)


def iso(path, vobs, ms):
    """Write the VOBs one after the other; returns model cells with the stated durations."""
    cells, at = [], 16
    with open(path, "wb") as f:
        f.write(bytes(at * SECTOR))
        for i, (v, t) in enumerate(zip(vobs, ms)):
            f.write(v)
            cells.append(model.Cell(at, at + len(v) // SECTOR - 1, t, i + 1, 1))
            at += len(v) // SECTOR
    return cells


FLASH = "lt(mod(t,2),0.04)"          # one frame (25 fps) every two seconds, together with a beep


def flash_vob(path, seconds, clock, channels=2, codec="ac3"):
    """White flash and beep every 2 s; left 1000 Hz, the others 500 Hz."""
    tone = "|".join(f"0.5*sin(2*PI*{1000 if c == 0 else 500}*t)*{FLASH}" for c in range(channels))
    layout = {1: "mono", 2: "stereo", 6: "5.1"}[channels]
    return vob(path, ["-f", "lavfi", "-i", f"color=black:s=720x576:r=25,drawbox=t=fill:color=white:enable='{FLASH}'",
                      "-f", "lavfi", "-i", f"aevalsrc='{tone}':s=48000:c={layout}", "-t", seconds,
                      "-c:v", "mpeg2video", "-b:v", "3M", "-g", 12, "-bf", 2, "-c:a", *([codec] if isinstance(codec, str) else codec), "-b:a", "768k" if channels > 2 and codec != "ac3" else "384k" if channels > 2 else "192k"], seconds * 90000, clock)

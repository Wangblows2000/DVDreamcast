"""Looks into the video data: scrambling, real frame flags, interlacing, menu motion and sound. ffmpeg only decodes a few
seconds per title; without a usable ffmpeg the flags alone decide."""
from __future__ import annotations
import logging
import re
import subprocess
import sys
import threading
from collections import Counter
from dataclasses import dataclass, field

import numpy as np

from .disc import VMGM, VTSM, VTST, Disc
from .iso import SECTOR
from .nav import is_nav
from .reader import open_cells

log = logging.getLogger("dvdreamcast")
NO_WINDOW = {"creationflags": 0x08000000} if sys.platform == "win32" else {}
FPS = {1: (24000, 1001), 2: (24, 1), 3: (25, 1), 4: (30000, 1001), 5: (30, 1)}


def scrambled(disc: Disc) -> bool:
    """True when packets carry the CSS scrambling bits (PES_scrambling_control)."""
    hit = seen = 0
    for loc in [(VMGM, 0)] + [(dom, n) for n in disc.vts for dom in (VTSM, VTST)]:
        for _, lba, count in disc._vobs(loc):
            step = max(count // 40, 16)
            for p in range(lba, lba + count, step):
                d = disc.im.read(p, min(16, lba + count - p))
                for o in range(0, len(d) - SECTOR + 1, SECTOR):
                    if d[o:o + 4] == b"\0\0\1\xba" and d[o + 14:o + 17] == b"\0\0\1" and \
                            (d[o + 17] == 0xBD or 0xC0 <= d[o + 17] <= 0xEF) and d[o + 20] >> 6 == 2:
                        seen += 1
                        hit += bool(d[o + 20] & 0x30)
    return hit >= 3 and hit * 50 >= seen


@dataclass
class Sample:
    pictures: int = 0
    progressive: int = 0
    rff: int = 0
    field_pics: int = 0
    width: int = 0
    height: int = 0
    aspect: int = 0                   # 2 = 4:3, 3 = 16:9
    fps: tuple = ()
    mpeg1: bool = False
    streams: Counter = field(default_factory=Counter)
    ac3: dict = field(default_factory=dict)        # substream -> (channels, sample rate)


def inspect(data: bytes, s: Sample) -> Sample:
    """Adds the picture and stream headers found in some VOB sectors."""
    es, payload = [], {}
    for o in range(0, len(data) - SECTOR + 1, SECTOR):
        d = data[o:o + SECTOR]
        if d[14:17] != b"\0\0\1":
            continue
        sid, q, end = d[17], min(23 + d[22], SECTOR - 4), min(20 + (d[18] << 8 | d[19]), SECTOR)
        if sid == 0xE0:
            es.append(d[q:end])
        elif sid == 0xBD:
            s.streams[d[q]] += 1
            if 0x80 <= d[q] <= 0x87 and d[q] not in s.ac3:
                payload.setdefault(d[q], []).append(d[q + 4:end])
        elif 0xC0 <= sid <= 0xDF:
            s.streams[sid] += 1
    v = b"".join(es)
    for m in re.finditer(b"\0\0\1([\xb3\xb5])", v):
        p = m.end()
        if p + 6 > len(v):
            break
        if m[1] == b"\xb3" and not s.width:
            s.width, s.height = v[p] << 4 | v[p + 1] >> 4, (v[p + 1] & 15) << 8 | v[p + 2]
            s.aspect, s.fps = v[p + 3] >> 4, FPS.get(v[p + 3] & 15, ())
        elif m[1] == b"\xb5" and v[p] >> 4 == 8:   # picture coding extension
            s.pictures += 1
            s.field_pics += v[p + 2] & 3 != 3
            s.rff += v[p + 3] >> 1 & 1
            s.progressive += v[p + 4] >> 7
    s.mpeg1 = bool(s.width and not s.pictures)
    for sub, parts in payload.items():
        a = b"".join(parts)
        i = a.find(b"\x0b\x77")
        if 0 <= i <= len(a) - 8 and a[i + 5] >> 3 <= 10:
            mode, x = a[i + 6] >> 5, (a[i + 6] << 8 | a[i + 7])
            skip = 3 + (2 if mode & 1 and mode != 1 else 0) + (2 if mode & 4 else 0) + (2 if mode == 2 else 0)
            s.ac3[sub] = ((2, 1, 2, 3, 3, 4, 4, 5)[mode] + (x >> (15 - skip) & 1), (48000, 44100, 32000, 48000)[a[i + 4] >> 6])
    return s


def sample_title(im, cells, points=5, sectors=600) -> list[bytes]:
    """Pieces of the cells that start at a navigation pack, spread over the title."""
    spans = [(c.first_sector, c.last_sector - c.first_sector + 1) for c in cells]
    total, out = sum(n for _, n in spans), []
    if total <= points * sectors:
        return [im.read(a, n) for a, n in spans]
    for k in range(points):
        off = int(total * (k + 0.5) / points)
        for a, n in spans:
            if off < n:
                d = im.read(a + off, min(sectors + 500, n - off))
                i = next((i for i in range(len(d) // SECTOR) if is_nav(d[i * SECTOR:(i + 1) * SECTOR])), None)
                if i is not None:
                    out.append(d[i * SECTOR:(i + sectors) * SECTOR])
                break
            off -= n
    return out


# ---- ffmpeg ----
_ffmpeg: str | None = None


def ffmpeg() -> str | None:
    global _ffmpeg
    if _ffmpeg is None:
        try:
            from ..media import tools
            _ffmpeg = str(tools.find_ffmpeg())
        except Exception as e:                     # analysis goes on without it, the build reports it properly
            log.warning("analysis without ffmpeg: %s", e)
            _ffmpeg = ""
    return _ffmpeg or None


def _run(args, feed, timeout=60):
    """(stdout, stderr) of ffmpeg reading the blocks of feed from stdin; ("", "") when it cannot run."""
    exe = ffmpeg()
    if not exe:
        return b"", ""
    try:
        pr = subprocess.Popen([exe, "-hide_banner", "-nostdin", "-nostats", *args], stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, **NO_WINDOW)
    except OSError as e:
        log.warning("ffmpeg cannot be started: %s", e)
        return b"", ""
    errs: list = []

    def pump():
        try:
            for b in feed:
                pr.stdin.write(b)
        except (OSError, ValueError):
            pass
        try:
            pr.stdin.close()
        except OSError:
            pass
    ts = [threading.Thread(target=pump, daemon=True), threading.Thread(target=lambda: errs.append(pr.stderr.read()), daemon=True)]
    timer = threading.Timer(timeout, pr.kill)
    timer.start()
    for t in ts:
        t.start()
    try:
        out = pr.stdout.read()
        pr.wait()
        for t in ts:
            t.join(5)
    finally:
        timer.cancel()
        pr.stdout.close()
    return out, (errs[0] if errs else b"").decode("utf-8", "replace")


@dataclass
class Idet:
    tff: int = 0
    bff: int = 0
    prog: int = 0
    undet: int = 0
    repeated: int = 0
    neither: int = 0
    crop: tuple = ()                  # w, h, x, y of the picture without black bars


def idet(pieces) -> Idet | None:
    # -reinit_filter 0: a change of the colour description must not restart the counts and the crop detection
    _, err = _run(["-reinit_filter", "0", "-f", "mpeg", "-i", "pipe:0", "-map", "0:v:0", "-vf", "idet,cropdetect=limit=24:round=2:reset=0",
                   "-fps_mode", "passthrough", "-f", "null", "-"], pieces)
    m = re.findall(r"Multi frame detection:\s*TFF:\s*(\d+)\s*BFF:\s*(\d+)\s*Progressive:\s*(\d+)\s*Undetermined:\s*(\d+)", err)
    r = re.findall(r"Repeated Fields:\s*Neither:\s*(\d+)\s*Top:\s*(\d+)\s*Bottom:\s*(\d+)", err)
    c = re.findall(r"crop=(\d+):(\d+):(\d+):(\d+)", err)
    if not m:
        return None
    n, t, b = map(int, r[-1]) if r else (0, 0, 0)
    return Idet(*map(int, m[-1]), t + b, n, tuple(map(int, c[-1])) if c else ())


def scan_type(s: Sample, i: Idet | None, pal: bool) -> tuple[str, bool]:
    """(scan, film_fps). The content (idet) decides; the flags are the fallback and reveal soft telecine."""
    n = max(s.pictures, 1)
    if s.mpeg1:
        return "progressive", False
    soft = not pal and s.rff / n > 0.3 and s.progressive / n > 0.7
    if i is None or i.tff + i.bff + i.prog < 10:
        if soft:
            return "telecine", True
        return ("progressive" if s.progressive / n > 0.95 else "mixed" if s.progressive / n > 0.4 else "interlaced"), False
    comb = (i.tff + i.bff) / (i.tff + i.bff + i.prog)
    if soft:
        return ("telecine", True) if comb < 0.1 else ("mixed", False)
    if not pal and i.repeated / max(i.repeated + i.neither, 1) > 0.25 and comb > 0.15:
        return "telecine", True                    # hard 3:2: every fifth top and bottom field repeats;
                                                   # real interlaced video never repeats a field
    return ("progressive" if comb < 0.05 else "interlaced" if comb > 0.6 else "mixed"), False


@dataclass
class MenuProbe:
    still: bool = True
    audible: bool = False
    black: bool = False


def menu(path, cells, has_audio: bool) -> MenuProbe:
    """Decodes a menu at postage-stamp size: does it move, is it black, does it make a sound. The first seconds nearly always
    tell; only when something is still open more is read (animated menus are minutes long, 100 MB are not unusual)."""
    size = sum(c.last_sector - c.first_sector + 1 for c in cells) * 2048
    r = _menu_part(path, cells, has_audio, 3 << 20)
    if size > 3 << 20 and (r.still or r.black or has_audio and not r.audible):
        r = _menu_part(path, cells, has_audio, 16 << 20)
    return r


def _menu_part(path, cells, has_audio: bool, max_bytes) -> MenuProbe:
    f = open_cells(path, cells)

    def feed():
        left = max_bytes
        while left > 0 and (b := f.read(min(left, 1 << 20))):
            left -= len(b)
            yield b
    args = ["-f", "mpeg", "-i", "pipe:0", "-map", "0:v:0", "-vf", "scale=60:48:flags=area,format=gray", "-fps_mode", "passthrough",
            "-f", "rawvideo", "pipe:1"]
    if has_audio:
        args += ["-map", "0:a:0?", "-af", "volumedetect", "-f", "null", "-"]
    try:
        out, err = _run(args, feed())
    finally:
        f.close()
    n = len(out) // 2880
    if not n:                                      # no picture decoded: assume there is something to see
        return MenuProbe(still=len(cells) == 0 or sum(c.duration_ms for c in cells) < 1500, audible=has_audio)
    a = np.frombuffer(out, np.uint8, n * 2880).reshape(n, 2880)
    lo, hi = a.min(0).astype(int), a.max(0).astype(int)
    vol = re.search(r"max_volume:\s*(-?[\d.]+) dB", err)
    return MenuProbe(int((hi - lo).max()) <= 6, bool(vol and float(vol[1]) > -50), int(hi.max()) <= 32)

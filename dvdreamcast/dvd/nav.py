"""Navigation packs: the sector that starts every VOBU (PCI: presentation times, button highlights; DSI: links)."""
from __future__ import annotations
import struct
from dataclasses import dataclass, field

PCI, DSI = 0x2D, 0x407                # data offsets inside the sector
NONE32 = 0xFFFFFFFF


def is_nav(s: bytes) -> bool:
    return len(s) >= 2048 and s[0x26:0x2A] == b"\0\0\1\xbf" and s[0x2C] == 0 and s[0x400:0x404] == b"\0\0\1\xbf" \
        and s[0x406] == 1


@dataclass
class HliButton:
    x0: int
    y0: int
    x1: int
    y1: int
    up: int                           # 1-based, 0 = none
    down: int
    left: int
    right: int
    auto: bool
    coln: int                         # 0 = no highlight, 1..3 colour set
    cmd: bytes


@dataclass
class Hli:
    status: int = 0                   # 1 new, 2 as before, 3 as before except the commands
    start: int = 0
    end: int = 0
    select_end: int = 0
    offset: int = 0                   # number of the first button as the user would type it
    selectable: int = 0
    force_select: int = 0             # 1-based, 0 none, 63 = keep
    force_action: int = 0
    colors: list = field(default_factory=list)     # 3 x (select u32, action u32): colour 3,2,1,0 contrast 3,2,1,0 nibbles
    buttons: list[HliButton] = field(default_factory=list)


@dataclass
class Nav:
    lbn: int
    s_ptm: int                        # 90 kHz
    e_ptm: int
    vobu_ea: int                      # last sector of this VOBU, relative
    vob_id: int
    cell_id: int
    ilvu: bool
    ilvu_first: bool
    ilvu_ea: int                      # last sector of this interleaved unit, relative
    ilvu_next: int                    # start of the next unit of the same angle, relative; NONE32 none
    has_video: bool
    next_vobu: int                    # next VOBU of the same cell (skips other angles), relative; NONE32 none
    hli: Hli | None


def _hli(d: bytes, wide: bool) -> Hli | None:
    p = PCI + 0x60
    ss, s, e, se, grp = struct.unpack_from(">HIIIH", d, p)
    ofn, ns, nsl, _, fosl, foac = d[p + 16:p + 22]
    ns, ss = ns & 63, ss & 3
    if not ss or not ns or ns > 36:
        return None
    ngr = grp >> 12 & 3
    types = [grp >> 8 & 7, grp >> 4 & 7, grp & 7][:max(ngr, 1)]     # bit 0 wide, 1 letterbox, 2 pan-scan; 0 = normal
    group = 0
    if len(types) > 1:
        group = next((i for i, t in enumerate(types) if (t & 1 if wide else t == 0)), 0)
    per = 36 // max(ngr, 1)
    h = Hli(ss, s, e, se, ofn, nsl & 63, fosl & 63, foac & 63,
            [struct.unpack_from(">II", d, p + 22 + 8 * i) for i in range(3)])
    for i in range(min(ns, per)):
        q = p + 46 + 18 * (group * per + i)
        a, c = int.from_bytes(d[q:q + 3], "big"), int.from_bytes(d[q + 3:q + 6], "big")
        h.buttons.append(HliButton(a >> 12 & 1023, c >> 12 & 1023, a & 1023, c & 1023, d[q + 6] & 63, d[q + 7] & 63,
                                   d[q + 8] & 63, d[q + 9] & 63, c >> 22 == 1, a >> 22, bytes(d[q + 10:q + 18])))
    return h


def _next(x: int) -> int:
    """VOBU search entry: bit 31 = has video, 30 = more video in between, the rest an offset (all ones = none)."""
    return x & 0x3FFFFFFF if 0 < x & 0x3FFFFFFF < 0x3FFFFFFF else NONE32


def parse_nav(d: bytes, wide: bool = False) -> Nav | None:
    if not is_nav(d):
        return None
    s, e = struct.unpack_from(">II", d, PCI + 0x0C)
    lbn, ea, ref1 = struct.unpack_from(">III", d, DSI + 4)
    cat, iea, inext = struct.unpack_from(">HII", d, DSI + 0x20)
    return Nav(lbn, s, e, ea, struct.unpack_from(">H", d, DSI + 0x18)[0], d[DSI + 0x1B], bool(cat & 0x4000),
               bool(cat & 0x2000), iea, inext if inext else NONE32, ref1 not in (0, NONE32),
               _next(struct.unpack_from(">I", d, DSI + 0xEA + 80)[0]), _hli(d, wide))

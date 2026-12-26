"""The DVD structure as one object: IFO files with BUP fallback, cells as absolute sector ranges, buttons of each cell."""
from __future__ import annotations
import logging
import struct
from dataclasses import dataclass, field

from .errors import DvdError
from .ifo import Ifo, IfoError, Pgc, TitleEntry, VideoAttr, parse_ifo
from . import names as words
from .iso import SECTOR, Image
from .nav import NONE32, Hli, Nav, parse_nav

log = logging.getLogger("dvdreamcast")
VMGM, VTSM, VTST = "VMGM", "VTSM", "VTS"           # domains; a location is (domain, vts, pgcn)
MIN_TITLE_MS = 1000                                # shorter title PGCs only carry commands


@dataclass
class CellInfo:
    ranges: list[tuple[int, int, int]] = field(default_factory=list)   # (first, last absolute sector, duration 90 kHz)
    dur: int = 0                                   # 90 kHz, from the navigation packs
    vobus: int = 0                                 # menus: number of VOBUs
    hli: Hli | None = None
    hli_start: int = 0                             # 90 kHz after the cell start

    @property
    def ms(self):
        return round(self.dur / 90)


class Disc:
    def __init__(self, im: Image, lang: str = "en"):
        self.im, self.lang, self.notes = im, lang, []
        self._cells: dict = {}
        self._extents: dict = {}
        self._warned: set = set()
        self._hold: bool | None = None
        self.vts: dict[int, Ifo] = {}
        for n in range(1, 100):
            names = f"VTS_{n:02d}_0.IFO", f"VTS_{n:02d}_0.BUP"
            if any(x in im.files for x in names):
                v = self._load(names, "VTS")
                if v:
                    self.vts[n] = v
        vmg = self._load(("VIDEO_TS.IFO", "VIDEO_TS.BUP"), "VMG")
        if not self.vts:
            raise DvdError("The DVD structure is damaged: none of the title sets (VTS_xx_0.IFO and its backup .BUP) can be read.")
        if not vmg:
            self.notes.append("VIDEO_TS.IFO and its backup are damaged: the main menu is lost, titles were found directly.")
            vmg = Ifo("VMG")
            for n, v in self.vts.items():
                for t, ptt in enumerate(v.ptt):
                    vmg.tt_srpt.append(TitleEntry(len(vmg.tt_srpt) + 1, 1, len(ptt), n, t + 1))
        self.vmg = vmg
        self._left_out()

    def _left_out(self):
        """Notes about content that is not converted."""
        have, used = set(), set()
        for i in [self.vmg, *self.vts.values()]:
            k = self.menu_lang(i)
            other = {l for l in i.menus if l != k and i.menus[l] != i.menus[k]}
            if other:
                have |= other
                used.add(k)
        if have:
            name = lambda ls: " and ".join(sorted(words.lang(l) if len(l) == 2 and l.isalpha() else "another language" for l in ls))
            self.notes.append(f"The DVD also has its menus in {name(have - used) or name(have)}; only the {name(used)} ones are converted.")
        if self.im.others:
            n, more = self.im.others[:6], len(self.im.others) - 6
            self.notes.append(f"The DVD also holds files for computers ({', '.join(n)}{f' and {more} more' if more > 0 else ''}); "
                              "they are not converted.")

    def _load(self, names, kind) -> Ifo | None:
        why = []
        for i, name in enumerate(names):
            ext = self.im.files.get(name)
            if not ext:
                why.append(f"{name} is missing")
                continue
            data = b"".join(self.im.read(lba, min((n + SECTOR - 1) // SECTOR, 8192)) for lba, n in ext)
            try:
                r = parse_ifo(data, name)
                if r.kind != kind:
                    raise IfoError("wrong kind of file")
            except (IfoError, struct.error, IndexError, ValueError) as e:
                why.append(f"{name} is damaged ({e})")
                continue
            if i:
                self.notes.append(f"{'; '.join(why)}: the backup copy {name} was used.")
            self.notes += r.notes
            return r
        if any(n in self.im.files for n in names):
            self.notes.append("; ".join(why) + ".")
        return None

    # ---- program chains ----
    def ifo(self, loc) -> Ifo | None:
        return self.vmg if loc[0] == VMGM else self.vts.get(loc[1])

    def menu_lang(self, ifo: Ifo) -> str:
        return self.lang if self.lang in ifo.menus else next(iter(ifo.menus), "")

    def pgcs(self, dom, vts) -> list[Pgc | None]:
        i = self.ifo((dom, vts))
        return [] if not i else i.titles if dom == VTST else i.menus.get(self.menu_lang(i), [])

    def pgc(self, loc) -> Pgc | None:
        lst = self.pgcs(loc[0], loc[1])
        return lst[loc[2] - 1] if 0 < loc[2] <= len(lst) else None

    def menu_pgcn(self, dom, vts, menu_id) -> int:
        """PGC number of a menu type (2 title, 3 root, 4 subtitle, 5 audio, 6 angle, 7 chapter), 0 = none."""
        for i, p in enumerate(self.pgcs(dom, vts)):
            if p and p.entry_id == (0x80 | menu_id):
                return i + 1
        return 0

    def video(self, loc) -> VideoAttr:
        i = self.ifo(loc)
        return i.video if loc[0] == VTST else i.menu_video

    # ---- sectors ----
    def _vobs(self, loc):
        """[(offset in the VOB set, absolute sector, count)] of the files that hold the set."""
        key = loc[:2]
        if key not in self._extents:
            n = f"VTS_{loc[1]:02d}_"
            names = ["VIDEO_TS.VOB"] if loc[0] == VMGM else [n + "0.VOB"] if loc[0] == VTSM else \
                [f"{n}{i}.VOB" for i in range(1, 10)]
            out, off = [], 0
            for name in names:
                for lba, size in self.im.files.get(name, []):
                    c = (size + SECTOR - 1) // SECTOR
                    if out and out[-1][1] + out[-1][2] == lba:
                        out[-1] = (*out[-1][:2], out[-1][2] + c)
                    else:
                        out.append((off, lba, c))
                    off += c
            self._extents[key] = out
        return self._extents[key]

    def absolute(self, loc, first, last):
        """Absolute [(first, last)] of a range of the VOB set; sectors outside the files are dropped."""
        out = []
        for off, lba, n in self._vobs(loc):
            a, b = max(first, off), min(last, off + n - 1)
            a_, b_ = lba + a - off, min(lba + b - off, self.im.sectors - 1)
            if a <= b and a_ <= b_:
                out.append((a_, b_))
        return out

    def nav(self, loc, sector) -> Nav | None:
        r = self.absolute(loc, sector, sector)
        return parse_nav(self.im.read(r[0][0]), self.video(loc).wide) if r else None

    def _ilvus(self, loc, c):
        """Interleaved cell (angles, seamless branching): only the units that belong to this cell, via the DSI links."""
        out, p, end = [], c.first, self.nav(loc, c.last_vobu)
        while len(out) < 100000 and p <= c.last:
            n = self.nav(loc, p)
            if not n or not n.ilvu:                # angles that do not switch seamlessly may carry no unit links
                break
            stop = p + n.ilvu_ea
            has_next = n.ilvu_next < 0x3FFFFFFF and p + n.ilvu_next <= c.last and p + n.ilvu_next > p
            after = self.nav(loc, p + n.ilvu_next) if has_next else None
            e = after.s_ptm if after else end.e_ptm if end and end.vob_id == n.vob_id else n.e_ptm
            out.append((p, stop, max(0, e - n.s_ptm)))
            if not after:
                break
            p += n.ilvu_next
        if not out or not out[-1][0] <= c.last_vobu <= out[-1][1]:
            out = self._vobu_chain(loc, c) or out       # unit links missing or wrong
        return out or None

    def _vobu_chain(self, loc, c):
        """The same units found through the VOBU search links (as players do); None when those do not reach the end."""
        out, p = [], c.first
        for _ in range(100000):
            n = self.nav(loc, p)
            if not n:
                return None
            stop, dur = p + n.vobu_ea, max(0, n.e_ptm - n.s_ptm)
            if out and out[-1][1] + 1 == p:
                out[-1] = (out[-1][0], stop, out[-1][2] + dur)
            else:
                out.append((p, stop, dur))
            if p == c.last_vobu:
                return out
            if n.next_vobu == NONE32 or p + n.next_vobu > c.last_vobu:
                return None
            p += n.next_vobu
        return None

    def cell(self, loc, i) -> CellInfo:
        key = (loc, i)
        if key in self._cells:
            return self._cells[key]
        c, r = self.pgc(loc).cells[i], CellInfo()
        self._cells[key] = r
        r.dur = c.duration_ms * 90
        parts = self._ilvus(loc, c) if c.interleaved else None
        a, z = self.nav(loc, c.first), self.nav(loc, c.last_vobu)
        if parts:
            total = sum(p[2] for p in parts)
        else:
            total = (z.e_ptm - a.s_ptm) & 0xFFFFFFFF if a and z else 0
        # the navigation packs are exact; the IFO time only has the last word when the clock restarts inside the cell
        # (its NTSC timecode may count 30 instead of 29.97 pictures per second: 0.1 % of a long cell)
        if total and (abs(total - r.dur) < 90000 + r.dur // 500 or not r.dur and total < 90000 * 36000):
            r.dur = total
        if parts:
            f = r.dur / total if total else 0
            for p, q, d in parts:
                r.ranges += [(x, y, round(d * f) if j == 0 else 0) for j, (x, y) in enumerate(self.absolute(loc, p, q))]
        else:
            ab = self.absolute(loc, c.first, c.last)
            n = sum(y - x + 1 for x, y in ab) or 1
            left = r.dur
            for j, (x, y) in enumerate(ab):        # one range, unless the VOB files are scattered over the image
                d = left if j == len(ab) - 1 else r.dur * (y - x + 1) // n
                left -= d
                r.ranges.append((x, y, d))
        have = sum(y - x + 1 for x, y, _ in r.ranges)
        if not parts and have < c.last - c.first + 1 and loc[:2] not in self._warned:
            self._warned.add(loc[:2])
            self.notes.append(f"Part of the video of {'the main menu' if loc[0] == VMGM else f'title set {loc[1]}'} is missing "
                              "in the image (incomplete or damaged copy).")
        self._buttons(loc, c, r, a)
        return r

    def _buttons(self, loc, c, r, first):
        """The button layout that is on screen longest in this cell, and when it first appears."""
        found: dict = {}
        p, n, k = c.first, first, 0
        limit = 3 if loc[0] == VTST and c.duration_ms > 120000 and c.still != 255 else 4000
        while n and k < limit:
            k += 1
            if n.hli and n.hli.buttons:
                h = n.hli
                sig = tuple((b.x0, b.y0, b.x1, b.y1, b.cmd) for b in h.buttons)
                f = found.setdefault(sig, [0, h, max(0, (h.start if first.s_ptm <= h.start <= n.e_ptm else n.s_ptm) - first.s_ptm)])
                f[0] += max(1, n.e_ptm - n.s_ptm)
            p += n.vobu_ea + 1
            n = self.nav(loc, p) if n.vobu_ea and p <= c.last and not c.interleaved else None
        r.vobus = k
        if found:
            _, r.hli, r.hli_start = max(found.values(), key=lambda f: f[0])
            if len(found) > 1:
                self.notes.append(f"A menu picture (title set {loc[1]}, program chain {loc[2]}) changes its buttons while it "
                                  "plays; the longest shown set is used.")

    # ---- titles ----
    def sequence(self, loc) -> list[int]:
        """Cell indices in playback order, first angle only."""
        return [i for i, c in enumerate(self.pgc(loc).cells) if not (c.block_type == 1 and c.block_mode in (2, 3))]

    @staticmethod
    def held(p: Pgc, i: int) -> bool:
        """Does cell i of the PGC stop on its last picture?"""
        return bool(p.cells[i].still or p.cells[i].still_vobu or i == len(p.cells) - 1 and p.still)

    def _slides(self, p) -> bool:
        """Hardly any motion, and most cells hold their picture."""
        n = len(p.cells) if p else 0
        return n > 0 and p.duration_ms <= 1000 * n and 2 * sum(self.held(p, i) for i in range(n)) >= n

    def _hold_slides(self) -> bool:
        """Slide shows become button-less menus, unless nothing else would be left as a title or there are very many."""
        if self._hold is None:
            ps = [p for v in self.vts.values() for p in v.titles if p and p.cells]
            self._hold = any(not self._slides(p) and p.duration_ms >= MIN_TITLE_MS for p in ps) and \
                sum(len(p.cells) for p in ps if self._slides(p)) <= 300
        return self._hold

    def is_menu(self, loc) -> bool:
        """Menus proper, and title PGCs that behave as menus (still galleries, slide shows, menus authored in the title
        domain): only menus can hold a picture on the converted disc."""
        if loc[0] != VTST:
            return True
        p = self.pgc(loc)
        if self._slides(p) and self._hold_slides():
            return True
        if p.duration_ms > 600000:
            return False
        withb = sum(1 for i in range(len(p.cells)) if self.cell(loc, i).hli)
        return withb * 2 >= len(p.cells) > 0 and withb > 0

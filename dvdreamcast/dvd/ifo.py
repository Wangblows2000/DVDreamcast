"""Parser of VIDEO_TS.IFO / VTS_xx_0.IFO. Every offset is checked; anything out of bounds raises IfoError (-> BUP file)."""
from __future__ import annotations
import struct
from dataclasses import dataclass, field

SECTOR = 2048


class IfoError(Exception):
    pass


class Buf:
    def __init__(self, data: bytes):
        self.d = data

    def u8(self, p):
        if not 0 <= p < len(self.d):
            raise IfoError(f"offset {p} outside the file")
        return self.d[p]

    def u16(self, p):
        if p < 0 or p + 2 > len(self.d):
            raise IfoError(f"offset {p} outside the file")
        return self.d[p] << 8 | self.d[p + 1]

    def u32(self, p):
        if p < 0 or p + 4 > len(self.d):
            raise IfoError(f"offset {p} outside the file")
        return struct.unpack_from(">I", self.d, p)[0]

    def raw(self, p, n):
        if p < 0 or p + n > len(self.d):
            raise IfoError(f"offset {p} outside the file")
        return self.d[p:p + n]


def bcd_ms(b: bytes) -> int:
    """dvd_time_t (hh mm ss ff, frame rate in the top bits of ff) -> milliseconds."""
    v = [(x >> 4) * 10 + (x & 15) for x in b[:3]]
    fps = 25 if b[3] >> 6 == 1 else 30000 / 1001
    ff = (b[3] >> 4 & 3) * 10 + (b[3] & 15)
    return ((v[0] * 60 + v[1]) * 60 + v[2]) * 1000 + round(ff * 1000 / fps)


@dataclass
class VideoAttr:
    mpeg2: bool = True
    pal: bool = False
    wide: bool = False
    width: int = 720
    height: int = 480
    letterboxed: bool = False
    film: bool = False                # "film mode" (camera/film bit)


@dataclass
class AudioAttr:
    codec: str = "ac3"
    channels: int = 2
    sample_rate: int = 48000
    lang: str = ""
    code_ext: int = 0


@dataclass
class SubAttr:
    lang: str = ""
    code_ext: int = 0


@dataclass
class CellPb:
    duration_ms: int
    first: int                        # sectors relative to the VOB set
    last: int
    last_vobu: int
    first_ilvu_end: int
    block_mode: int                   # 0 none, 1 first, 2 in, 3 last cell of a block
    block_type: int                   # 1 = angle block
    interleaved: bool
    still_vobu: bool                  # still after every VOBU
    still: int                        # seconds, 255 = infinite
    cmd: int                          # 1-based cell command, 0 none
    vob_id: int = 0
    cell_id: int = 0


@dataclass
class Pgc:
    programs: list[int] = field(default_factory=list)        # first cell (1-based) of each program
    cells: list[CellPb] = field(default_factory=list)
    duration_ms: int = 0
    prohibited: int = 0
    audio_control: list[int] = field(default_factory=lambda: [0] * 8)
    sub_control: list[int] = field(default_factory=lambda: [0] * 32)
    next: int = 0
    prev: int = 0
    up: int = 0
    still: int = 0
    pg_mode: int = 0                  # 0 sequential, else random/shuffle
    palette: list[int] = field(default_factory=lambda: [0] * 16)
    pre: list[bytes] = field(default_factory=list)
    post: list[bytes] = field(default_factory=list)
    cell_cmds: list[bytes] = field(default_factory=list)
    entry_id: int = 0                 # menus: 0x80 | menu type; titles: 0x80 | VTS_TTN of the entry PGC
    block_mode: int = 0               # parental block


@dataclass
class TitleEntry:
    number: int
    angles: int
    chapters: int
    vts: int
    vts_ttn: int
    pb_type: int = 0


@dataclass
class Ifo:
    """One IFO file. menus: language -> list of PGCs (index 0 = PGCN 1; None = damaged). titles likewise."""
    kind: str = "VTS"
    sectors: int = 0
    title_vobs: int = 0
    menu_vobs: int = 0
    region_mask: int = 0
    first_play: Pgc | None = None
    tt_srpt: list[TitleEntry] = field(default_factory=list)
    ptt: list[list[tuple[int, int]]] = field(default_factory=list)   # [VTS_TTN-1][PTT-1] = (pgcn, pgn)
    titles: list[Pgc | None] = field(default_factory=list)
    menus: dict[str, list[Pgc | None]] = field(default_factory=dict)
    menu_video: VideoAttr = field(default_factory=VideoAttr)
    menu_audio: list[AudioAttr] = field(default_factory=list)
    menu_subs: list[SubAttr] = field(default_factory=list)
    video: VideoAttr = field(default_factory=VideoAttr)
    audio: list[AudioAttr] = field(default_factory=list)
    subs: list[SubAttr] = field(default_factory=list)
    title_cells: dict[tuple[int, int], list[tuple[int, int]]] = field(default_factory=dict)  # C_ADT (vob, cell) -> sectors
    menu_cells: dict[tuple[int, int], list[tuple[int, int]]] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)


def _lang(b: Buf, p) -> str:
    s = b.raw(p, 2)
    return s.decode("ascii").lower() if s.isalpha() and s.isascii() else ""


def _video(b: Buf, p) -> VideoAttr:
    a, c = b.u8(p), b.u8(p + 1)
    pal, size = (a >> 4 & 3) == 1, c >> 2 & 3
    full = 576 if pal else 480
    return VideoAttr(a >> 6 == 1, pal, (a >> 2 & 3) == 3, (720, 704, 352, 352)[size],
                     full // 2 if size == 3 else full, bool(c & 2), bool(c & 1))


def _audio(b: Buf, p) -> AudioAttr:
    a, c = b.u8(p), b.u8(p + 1)
    codec = {0: "ac3", 2: "mp2", 3: "mp2", 4: "lpcm", 6: "dts"}.get(a >> 5, "ac3")
    return AudioAttr(codec, (c & 7) + 1, 96000 if (c >> 4 & 3) == 1 else 48000,
                     _lang(b, p + 2) if (a >> 2 & 3) == 1 else "", b.u8(p + 5))


def _attrs(b: Buf, p):
    """video, audio list, subpicture list of a VOB set (attribute block at p)."""
    na, ns = min(b.u16(p + 2), 8), min(b.u16(p + 0x54), 32)
    return (_video(b, p), [_audio(b, p + 4 + 8 * i) for i in range(na)],
            [SubAttr(_lang(b, p + 0x58 + 6 * i), b.u8(p + 0x5B + 6 * i)) for i in range(ns)])


def parse_pgc(b: Buf, o: int) -> Pgc:
    np, nc = b.u8(o + 2), b.u8(o + 3)
    g = Pgc(duration_ms=bcd_ms(b.raw(o + 4, 4)), prohibited=b.u32(o + 8),
            audio_control=[b.u16(o + 12 + 2 * i) for i in range(8)],
            sub_control=[b.u32(o + 28 + 4 * i) for i in range(32)],
            next=b.u16(o + 0x9C), prev=b.u16(o + 0x9E), up=b.u16(o + 0xA0), still=b.u8(o + 0xA2),
            pg_mode=b.u8(o + 0xA3), palette=[b.u32(o + 0xA4 + 4 * i) & 0xFFFFFF for i in range(16)])
    cmd, pmap, cpb, cpos = (b.u16(o + 0xE4 + 2 * i) for i in range(4))
    if cmd:
        q = o + cmd
        counts = [b.u16(q), b.u16(q + 2), b.u16(q + 4)]
        if sum(counts) > 512:
            raise IfoError("impossible command count")
        q += 8
        for lst, n in zip((g.pre, g.post, g.cell_cmds), counts):
            lst += [b.raw(q + 8 * i, 8) for i in range(n)]
            q += 8 * n
    if nc and not cpb:
        raise IfoError("PGC has cells but no cell table")
    for i in range(nc):
        q = o + cpb + 24 * i
        f, m = b.u8(q), b.u8(q + 1)
        c = CellPb(bcd_ms(b.raw(q + 4, 4)), b.u32(q + 8), b.u32(q + 20), b.u32(q + 16), b.u32(q + 12), f >> 6,
                   f >> 4 & 3, bool(f & 4), bool(m & 0x40), b.u8(q + 2), b.u8(q + 3))
        if cpos:
            c.vob_id, c.cell_id = b.u16(o + cpos + 4 * i), b.u8(o + cpos + 4 * i + 3)
        if c.last < c.first:
            raise IfoError("cell ends before it starts")
        g.cells.append(c)
    if pmap and nc:
        g.programs = [b.u8(o + pmap + i) for i in range(np)]
        if g.programs != sorted(g.programs) or g.programs and not (g.programs[0] >= 1 and g.programs[-1] <= nc):
            raise IfoError("damaged program map")
    if nc and not g.programs:
        g.programs = [1]
    return g


def _pgcit(b: Buf, o: int, notes, what) -> list[Pgc | None]:
    n, out = b.u16(o), []
    if n > 10000:
        raise IfoError("impossible PGC count")
    for i in range(n):
        q = o + 8 + 8 * i
        entry, block = b.u8(q), b.u8(q + 1)
        try:
            g = parse_pgc(b, o + b.u32(q + 4))
            g.entry_id, g.block_mode = entry, block >> 6 if block >> 4 & 3 == 1 else 0
        except IfoError as e:
            g = None
            notes.append(f"{what}, program chain {i + 1} is damaged and was ignored ({e})")
        out.append(g)
    if n and not any(out):
        raise IfoError("all program chains are damaged")
    return out


def _c_adt(b: Buf, sec) -> dict:
    out: dict = {}
    if sec:
        o = sec * SECTOR
        for i in range(max(0, b.u32(o + 4) + 1 - 8) // 12):
            q = o + 8 + 12 * i
            out.setdefault((b.u16(q), b.u8(q + 2)), []).append((b.u32(q + 4), b.u32(q + 8)))
    return out


def parse_ifo(data: bytes, name: str = "IFO") -> Ifo:
    b = Buf(data)
    sig = b.raw(0, 12)
    if sig not in (b"DVDVIDEO-VMG", b"DVDVIDEO-VTS"):
        raise IfoError("no DVD-Video signature")
    r = Ifo(sig[9:].decode(), len(data) // SECTOR, menu_vobs=b.u32(0xC0))
    vmg = r.kind == "VMG"
    r.menu_video, r.menu_audio, r.menu_subs = _attrs(b, 0x100)

    def table(offset, fn, essential=False):
        """A damaged optional table costs only itself, a damaged essential one the whole file."""
        sec = b.u32(offset)
        try:
            if sec:
                return fn(sec * SECTOR)
            if essential:
                raise IfoError("a required table is missing")
        except IfoError as e:
            if essential:
                raise
            r.notes.append(f"{name}: a table is damaged and was ignored ({e})")
        return None

    def pgci_ut(o):
        for i in range(min(b.u16(o), 100)):
            q = o + 8 + 8 * i
            lang = _lang(b, q) or f"x{i}"
            r.menus.setdefault(lang, _pgcit(b, o + b.u32(q + 4), r.notes, f"{name}: menu ({lang})"))

    if vmg:
        r.region_mask = b.u8(0x23)
        if b.u32(0x84):
            try:
                r.first_play = parse_pgc(b, b.u32(0x84))
            except IfoError as e:
                r.notes.append(f"{name}: the First Play program chain is damaged ({e})")

        def srpt(o):
            for i in range(min(b.u16(o), 99)):
                q = o + 8 + 12 * i
                r.tt_srpt.append(TitleEntry(i + 1, max(1, b.u8(q + 1)), b.u16(q + 2), b.u8(q + 6), b.u8(q + 7), b.u8(q)))
        table(0xC4, srpt, True)
        table(0xC8, pgci_ut)
        r.menu_cells = _soft_adt(b, 0xD8)
        return r

    r.title_vobs = b.u32(0xC4)
    r.video, r.audio, r.subs = _attrs(b, 0x200)

    def ptt(o):
        n, last = b.u16(o), b.u32(o + 4) + 1
        offs = [b.u32(o + 8 + 4 * i) for i in range(min(n, 99))] + [last]
        for a, e in zip(offs, offs[1:]):
            r.ptt.append([(b.u16(o + p), b.u16(o + p + 2)) for p in range(a, min(e, a + 4 * 999) - 3, 4)])
    table(0xCC, lambda o: r.titles.extend(_pgcit(b, o, r.notes, f"{name}: titles")), True)
    table(0xC8, ptt)
    table(0xD0, pgci_ut)
    r.menu_cells, r.title_cells = _soft_adt(b, 0xD8), _soft_adt(b, 0xE0)
    return r


def _soft_adt(b, offset):
    try:
        return _c_adt(b, b.u32(offset))
    except IfoError:
        return {}                     # only used for cross-checks

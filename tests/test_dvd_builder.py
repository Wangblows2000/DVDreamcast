"""Builds small synthetic DVD-Video images (IFO, BUP, VOB, ISO9660 or UDF) for the test_dvd_* tests, plus VM assembler."""
import struct
import sys
from dataclasses import dataclass, field
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
SEC = 2048


# ---- VM assembler ----
def cmd(*b):
    return bytes(b) + bytes(8 - len(b))


NOP = cmd()
EXIT = cmd(0x30, 1)
def jump_tt(n): return cmd(0x30, 2, 0, 0, 0, n)
def jump_vts_ptt(ttn, ptt): return cmd(0x30, 5, ptt >> 8, ptt & 255, 0, ttn)
def vmgm_menu(i=2): return cmd(0x30, 6, 0, 0, 0, 0x40 | i)
def vmgm_pgc(n): return cmd(0x30, 6, n >> 8, n & 255, 0, 0xC0)
def vtsm(vts, i=3, ttn=1): return cmd(0x30, 6, 0, ttn, vts, 0x80 | i)
def call_vtsm(i=3, cell=0): return cmd(0x30, 8, 0, 0, cell, 0x80 | i)
def call_vmgm_pgc(n, cell=0): return cmd(0x30, 8, n >> 8, n & 255, cell, 0xC0)
def link_pgc(n): return cmd(0x20, 4, 0, 0, 0, 0, n >> 8, n & 255)
def link_cell(n, b=0): return cmd(0x20, 7, 0, 0, 0, 0, b << 2, n)
def link_pg(n, b=0): return cmd(0x20, 6, 0, 0, 0, 0, b << 2, n)
def link_ptt(n, b=0): return cmd(0x20, 5, 0, 0, 0, 0, b << 2, n)
def link(op, b=0): return cmd(0x20, 1, 0, 0, 0, 0, b << 2, op)     # 1 top cell .. 9 top PGC, 13 tail, 16 RSM
def setg(dst, imm, op=1): return cmd(0x70 | op, 0, 0, dst, imm >> 8, imm & 255)
def setgr(dst, src, op=1): return cmd(0x60 | op, 0, 0, dst, 0, src)
def if_goto(g, op, imm, line): return cmd(0, 0x80 | op << 4 | 1, 0, g, imm >> 8, imm & 255, 0, line)
def if_link_pgc(g, op, imm, n): return cmd(0x20, 0x80 | op << 4 | 4, 0, g, imm >> 8, imm & 255, n >> 8, n & 255)
def goto(line): return cmd(0, 1, 0, 0, 0, 0, 0, line)
def set_stn(audio=None, sub=None):
    return cmd(0x51, 0, 0, 0 if audio is None else 0x80 | audio, 0 if sub is None else 0x80 | sub)
def set_hl(b): return cmd(0x56, 0, 0, 0, b << 2, 0)
def set_timer(s, pgcn): return cmd(0x52, 0, s >> 8, s & 255, pgcn >> 8, pgcn & 255)


# ---- disc description ----
@dataclass(eq=False)
class C:
    """A cell. The same object used in several PGCs shares its sectors."""
    ms: int = 1000
    buttons: list = field(default_factory=list)    # commands, or (command, dict of overrides)
    still: int = 0
    cmd: int = 0
    vobus: int = 1
    fosl: int = 0
    foac: int = 0
    hli_delay: int = 0                             # VOBUs without buttons at the start
    es: bytes = b""                                # MPEG video, spread over the first VOBU
    spu: list = field(default_factory=list)        # (ms, packet)
    s_ptm: int = 45000
    scramble: bool = False
    fill: int = 1                                  # dummy sectors per VOBU
    ifo_ms: int = 0                                # playing time stated in the IFO when it is not ms


@dataclass(eq=False)
class Angles:
    cells: list
    units: int = 3
    linked: bool = True                            # False: no unit links, only the VOBU search links (non-seamless angles)


@dataclass(eq=False)
class P:
    cells: list = field(default_factory=list)
    pre: list = field(default_factory=list)
    post: list = field(default_factory=list)
    cmds: list = field(default_factory=list)
    entry: int = 0
    next: int = 0
    prev: int = 0
    up: int = 0
    still: int = 0
    programs: list = None
    audio: int = 1
    subs: int = 0


@dataclass(eq=False)
class V:
    titles: list = field(default_factory=list)
    menus: list = field(default_factory=list)
    ptt: list = None                               # per VTS_TTN: [(pgcn, pgn)]; default: every PGC is a title, programs = chapters
    langs: tuple = ("en",)
    wide: bool = False
    audio: tuple = (("en", 1),)
    subs: tuple = ()


def bcd(ms):
    s, f = ms // 1000, round(ms % 1000 * 30 / 1000)
    if f > 29:
        s, f = s + 1, 0
    d = lambda x: x // 10 << 4 | x % 10
    return bytes([d(s // 3600), d(s // 60 % 60), d(s % 60), 0xC0 | d(f)])


def pack(sid, payload, sub=None, pts=None, scramble=False):
    """One 2048-byte pack with one PES packet."""
    hdr = b""
    if pts is not None:
        hdr = bytes([0x21 | pts >> 29 & 14, pts >> 22 & 255, pts >> 14 & 254 | 1, pts >> 7 & 255, pts << 1 & 254 | 1])
    body = bytes([0x80 | (0x10 if scramble else 0), 0x80 if hdr else 0, len(hdr)]) + hdr + (b"" if sub is None else bytes([sub])) + payload
    rest = SEC - 20 - len(body)
    assert rest >= 0
    pad = b""
    if rest >= 6:
        pad = b"\0\0\1\xbe" + struct.pack(">H", rest - 6) + b"\xff" * (rest - 6)
    else:
        body += b"\xff" * rest
    return (b"\0\0\1\xba" + bytes(10) + b"\0\0\1" + bytes([sid]) + struct.pack(">H", len(body)) + body + pad)[:SEC]


def nav_pack(lbn, s, e, ea, buttons=(), fosl=0, foac=0, groups=1, vob=1, cell=1, ilvu=None, next_vobu=0x3FFFFFFF):
    d = bytearray(SEC)
    d[0:4], d[14:18] = b"\0\0\1\xba", b"\0\0\1\xbb"
    d[0x26:0x2D] = b"\0\0\1\xbf\x03\xd4\0"
    d[0x400:0x407] = b"\0\0\1\xbf\x03\xfa\1"
    struct.pack_into(">III", d, 0x2D + 0x0C, s, e, 0)
    if buttons:
        p = 0x2D + 0x60
        n = len(buttons) // groups
        struct.pack_into(">HIIIHBBBBBB", d, p, 1, s, 0xFFFFFFFF, 0xFFFFFFFF, 0x1000 * groups | (0x12 if groups > 1 else 0), 0, n, n, 0, fosl, foac)
        struct.pack_into(">II", d, p + 22, 0x3210FFF0, 0x3210FFFF)
        for i, b in enumerate(buttons):
            c, o = b if isinstance(b, tuple) else (b, {})
            g, k = divmod(i, n)
            x0, y0, x1, y1 = o.get("rect", (50, 40 + 30 * k, 200, 60 + 30 * k))
            q = p + 46 + 18 * (g * (36 // groups) + k)
            d[q:q + 3] = (1 << 22 | x0 << 12 | x1).to_bytes(3, "big")
            d[q + 3:q + 6] = (o.get("auto", 0) << 22 | y0 << 12 | y1).to_bytes(3, "big")
            d[q + 6:q + 10] = bytes([max(k, 1), min(k + 2, n), k + 1, k + 1])
            d[q + 10:q + 18] = c
    q = 0x407
    struct.pack_into(">III", d, q + 4, lbn, ea, ea)
    struct.pack_into(">H", d, q + 0x18, vob)
    d[q + 0x1B] = cell
    struct.pack_into(">I", d, q + 0xEA + 80, next_vobu)
    if ilvu:
        struct.pack_into(">HII", d, q + 0x20, 0x6000, *ilvu)
    return bytes(d)


class Vobs:
    def __init__(self):
        self.data, self.where = bytearray(), {}

    @property
    def n(self):
        return len(self.data) // SEC

    def place(self, c):
        if id(c) in self.where:
            return self.where[id(c)]
        first, vob = self.n, len(self.where) + 1
        for k in range(c.vobus):
            s, e = (c.s_ptm + round(c.ms * 90 * x / c.vobus) for x in (k, k + 1))
            body = []
            if c.es and k == 0:
                body += [pack(0xE0, c.es[i:i + 2000], pts=s if not i else None) for i in range(0, len(c.es), 2000)]
            for ms, pkt in c.spu:
                t = c.s_ptm + ms * 90
                if s <= t < e:
                    body += [pack(0xBD, pkt[i:i + 2000], 0x20, t if not i else None) for i in range(0, len(pkt), 2000)]
            body += [pack(0xE0, bytes([vob & 255]) * 100, scramble=c.scramble)] * c.fill
            lbn = last = self.n
            self.data += nav_pack(lbn, s, e, len(body), c.buttons if k >= c.hli_delay else (), c.fosl, c.foac,
                                  getattr(c, "groups", 1), vob) + b"".join(body)
        self.where[id(c)] = r = (first, self.n - 1, last, vob, 0, 0)
        return r

    def place_angles(self, a):
        if id(a) in self.where:
            return self.where[id(a)]
        n, first, r = len(a.cells), self.n, []
        for u in range(a.units):
            for k, c in enumerate(a.cells):
                s, e = (c.s_ptm + round(c.ms * 90 * x / a.units) for x in (u, u + 1))
                nxt = 2 * n if u < a.units - 1 else 0
                self.data += nav_pack(self.n, s, e, 1, vob=k + 1, ilvu=(1, nxt) if a.linked else None,
                                      next_vobu=0x80000000 | nxt if nxt else 0xBFFFFFFF) + pack(0xE0, bytes([0xA0 + k]) * 100)
        for k in range(n):
            r.append((first + 2 * k, first + 2 * (n * (a.units - 1) + k) + 1, first + 2 * (n * (a.units - 1) + k), k + 1,
                      1 if k == 0 else 3 if k == n - 1 else 2, first + 2 * k + 1))
        self.where[id(a)] = r
        return r


def build_pgc(p, vobs):
    rows, k = [], 0
    for c in p.cells:
        for x, w in zip(c.cells, vobs.place_angles(c)) if isinstance(c, Angles) else [(c, vobs.place(c))]:
            rows.append((x, w, isinstance(c, Angles)))
    n = len(rows)
    progs = p.programs if p.programs is not None else list(range(1, n + 1))
    d = bytearray(0xEC)
    d[2], d[3] = len(progs), n
    d[4:8] = bcd(sum(c.ms for c, w, _ in rows if w[4] in (0, 1)))
    for i in range(p.audio):
        struct.pack_into(">H", d, 12 + 2 * i, 0x8000 | i << 8)
    for i in range(p.subs):
        struct.pack_into(">I", d, 28 + 4 * i, 0x80000000 | i * 0x01010101)
    struct.pack_into(">HHHBB", d, 0x9C, p.next, p.prev, p.up, p.still, 0)
    for i in range(16):
        struct.pack_into(">I", d, 0xA4 + 4 * i, 0x108080 + (i << 20))
    lists = [p.pre, p.post, p.cmds]
    if any(lists):
        struct.pack_into(">H", d, 0xE4, len(d))
        d += struct.pack(">HHHH", *map(len, lists), 7 + 8 * sum(map(len, lists))) + b"".join(b"".join(x) for x in lists)
    if n:
        struct.pack_into(">H", d, 0xE6, len(d))
        d += bytes(progs) + bytes(len(progs) & 1)
        struct.pack_into(">H", d, 0xE8, len(d))
        for c, w, ang in rows:
            d += bytes([(w[4] << 6 | 0x10 | 4) if ang else 0, 0, c.still, c.cmd]) + bcd(c.ifo_ms or c.ms) + struct.pack(">IIII", w[0], w[5], w[2], w[1])
        struct.pack_into(">H", d, 0xEA, len(d))
        for c, w, _ in rows:
            d += struct.pack(">HBB", w[3], 0, 1)
    return bytes(d)


def pgcit(pgcs, vobs, entries):
    head, body = bytearray(8 + 8 * len(pgcs)), bytearray()
    for i, p in enumerate(pgcs):
        head[8 + 8 * i] = entries[i]
        struct.pack_into(">I", head, 12 + 8 * i, len(head) + len(body))
        body += build_pgc(p, vobs)
    struct.pack_into(">HHI", head, 0, len(pgcs), 0, len(head) + len(body) - 1)
    return bytes(head + body)


def pgci_ut(menus, vobs, langs):
    t = pgcit(menus, vobs, [0x80 | p.entry if p.entry else 0 for p in menus])
    head = bytearray(8 + 8 * len(langs))
    for i, l in enumerate(langs):
        head[8 + 8 * i:10 + 8 * i] = l.encode()
        struct.pack_into(">I", head, 12 + 8 * i, len(head) + i * len(t))
    struct.pack_into(">HHI", head, 0, len(langs), 0, len(head) + len(langs) * len(t) - 1)
    return bytes(head) + t * len(langs)


def sectors(b):
    return b + bytes(-len(b) % SEC)


def attrs(d, p, wide, audio, subs):
    d[p] = 0x40 | (0x0C if wide else 0)
    d[p + 3] = len(audio)
    for i, (l, ext) in enumerate(audio):
        d[p + 4 + 8 * i:p + 12 + 8 * i] = bytes([4, 1]) + l.encode() + bytes([0, ext, 0, 0])
    d[p + 0x55] = len(subs)
    for i, (l, ext) in enumerate(subs):
        d[p + 0x56 + 6 * i:p + 0x5C + 6 * i] = bytes([1, 0]) + l.encode() + bytes([0, ext])


def ifo_file(sig, fixed, tables):
    """tables: [(offset of the sector pointer, data)] after the fixed part."""
    out = bytearray(sectors(bytes(fixed)))
    out[0:12] = sig
    for off, data in tables:
        if data:
            struct.pack_into(">I", out, off, len(out) // SEC)
            out += sectors(data)
    return bytes(out)


def make_files(vts, vmgm=(), fp=None, tt=None, langs=("en",)):
    """{name: bytes}. tt: [(vts, ttn, angles)]; default: every title of every VTS."""
    files, listed = {}, []
    for n, v in enumerate(vts, 1):
        tv, mv = Vobs(), Vobs()
        ptt = v.ptt
        if ptt is None:
            ptt = [[(i + 1, g + 1) for g in range(len(p.programs if p.programs is not None else p.cells) or 1)] for i, p in enumerate(v.titles)]
        entry = [0] * len(v.titles)
        for t, x in enumerate(ptt):
            if x and entry[x[0][0] - 1] == 0:
                entry[x[0][0] - 1] = 0x80 | t + 1
        tit = pgcit(v.titles, tv, entry)
        men = pgci_ut(v.menus, mv, v.langs) if v.menus else b""
        offs, body = [], b""
        for x in ptt:
            offs.append(8 + 4 * len(ptt) + len(body))
            body += b"".join(struct.pack(">HH", *y) for y in x)
        srpt = struct.pack(">HHI", len(ptt), 0, 8 + 4 * len(ptt) + len(body) - 1) + b"".join(struct.pack(">I", o) for o in offs) + body
        d = bytearray(0x800)
        attrs(d, 0x100, v.wide, v.audio[:1], ())
        attrs(d, 0x200, v.wide, v.audio, v.subs)
        files[f"VTS_{n:02d}_0.IFO"] = files[f"VTS_{n:02d}_0.BUP"] = ifo_file(b"DVDVIDEO-VTS", d, [(0xC8, srpt), (0xCC, tit), (0xD0, men)])
        if mv.data:
            files[f"VTS_{n:02d}_0.VOB"] = bytes(mv.data)
        files[f"VTS_{n:02d}_1.VOB"] = bytes(tv.data)
        listed += [(n, t + 1, 1, len(x)) for t, x in enumerate(ptt)]
    if tt is not None:
        listed = [(v, t, a, len((vts[v - 1].ptt or [[]] * t)[t - 1]) or 1) for v, t, a in tt]
    vv = Vobs()
    ut = pgci_ut(list(vmgm), vv, langs) if vmgm else b""
    d = bytearray(0x400)
    attrs(d, 0x100, False, (("en", 1),), ())
    if fp:
        struct.pack_into(">I", d, 0x84, 0x400)
        d += build_pgc(fp, vv)
    srpt = struct.pack(">HHI", len(listed), 0, 7 + 12 * len(listed)) + b"".join(
        struct.pack(">BBHHBBI", 0x3C, a, c, 0, v, t, 0) for v, t, a, c in listed)
    files["VIDEO_TS.IFO"] = files["VIDEO_TS.BUP"] = ifo_file(b"DVDVIDEO-VMG", d, [(0xC4, srpt), (0xC8, ut)])
    if vv.data:
        files["VIDEO_TS.VOB"] = bytes(vv.data)
    return files


def make_iso(path, files, udf=False):
    """Writes a minimal ISO9660 (or UDF only) image. udf=2: the way of UDF 2.x, extended entries that hold the folders themselves."""
    order = sorted(files, key=lambda n: (n.split("_")[1:2] != ["TS.IFO"], n[:7], n))
    lba, pos = 320, {}
    for n in order:
        pos[n] = lba
        lba += len(sectors(files[n])) // SEC
    img = bytearray(lba * SEC)
    for n in order:
        img[pos[n] * SEC:pos[n] * SEC + len(files[n])] = files[n]

    def put(sec, b):
        img[sec * SEC:sec * SEC + len(b)] = b
    if udf:
        P0, name = 270, lambda s: b"\x08" + s.encode()
        tag = lambda t: struct.pack("<H", t) + bytes(14)
        ad = lambda n, p: struct.pack("<II", n, p)

        def fe(sec, extents, size, isdir, inside=None):
            n = 216 if udf == 2 else 176
            b = bytearray(n)
            b[:16] = tag(266 if udf == 2 else 261)
            b[16 + 11] = 4 if isdir else 5
            struct.pack_into("<Q", b, 56, size)
            body = b"".join(ad(*x) for x in extents)
            if udf == 2 and inside:
                b[34], body = 3, inside
            struct.pack_into("<II", b, n - 8, 0, len(body))
            put(P0 + sec, bytes(b) + body)

        def fid(nm, icb, flags):
            n = name(nm) if nm else b""
            b = tag(257) + struct.pack("<HBB", 1, flags, len(n)) + struct.pack("<III", SEC, icb, 0) + bytes(4) + struct.pack("<H", 0) + n
            return b + bytes(-len(b) % 4)
        put(256, tag(2) + ad(4 * SEC, 257))
        b = bytearray(512); b[:16] = tag(5); struct.pack_into("<II", b, 188, P0, lba - P0); put(257, b)
        b = bytearray(512); b[:16] = tag(6); b[84:89] = name("DISC"); b[211] = 5
        struct.pack_into("<I", b, 212, SEC); struct.pack_into("<II", b, 248, SEC, 0); put(258, b)
        put(259, tag(8))
        b = bytearray(512); b[:16] = tag(256); struct.pack_into("<II", b, 400, SEC, 1); put(P0, b)
        root = fid("", 1, 10) + fid("VIDEO_TS", 3, 2)
        fe(1, [(len(root), 2)], len(root), True, root); put(P0 + 2, root)
        vd = fid("", 1, 10) + b"".join(fid(n, 6 + i, 0) for i, n in enumerate(order))
        fe(3, [(len(vd), 4)], len(vd), True, vd); put(P0 + 4, vd)
        for i, n in enumerate(order):
            fe(6 + i, [(len(files[n]), pos[n] - P0)], len(files[n]), False)
    else:
        both = lambda v: struct.pack("<I", v) + struct.pack(">I", v)

        def rec(nm, p, size, isdir):
            b = bytes([0, 0]) + both(p) + both(size) + bytes(7) + bytes([2 if isdir else 0, 0, 0, 1, 0, 0, 1, len(nm)]) + nm
            b += bytes(len(b) & 1)
            return bytes([len(b)]) + b[1:]
        d = rec(b"\0", 19, 4 * SEC, True) + rec(b"\1", 18, SEC, True)
        out = b""
        for n in order:
            r = rec(n.encode() + b";1", pos[n], len(files[n]), False)
            if len(d) + len(r) > SEC:
                out, d = out + sectors(d), b""
            d += r
        put(19, sectors(out + d))
        put(18, rec(b"\0", 18, SEC, True) + rec(b"\1", 18, SEC, True) + rec(b"VIDEO_TS", 19, len(sectors(out + d)), True))
        b = bytearray(SEC); b[0:7] = b"\1CD001\1"; b[40:72] = b"MY_TEST_DISC".ljust(32); b[156:190] = rec(b"\0", 18, SEC, True); put(16, b)
        put(17, b"\xffCD001\1")
    Path(path).write_bytes(img)
    return path


def disc(tmp, vts, vmgm=(), fp=None, tt=None, udf=False, langs=("en",), patch=None):
    files = make_files(vts, vmgm, fp, tt, langs)
    if patch:
        patch(files)
    return make_iso(Path(tmp) / "disc.iso", files, udf)


def test_builder_makes_a_readable_image(tmp_path):
    from dvdreamcast.dvd.iso import Image
    files = make_files([V([P([C()])])])
    for udf in (False, True, 2):
        with Image(make_iso(tmp_path / f"{udf}.iso", files, udf)) as im:
            assert im.filesystem == ("UDF" if udf else "ISO9660")
            for n, b in files.items():
                (lba, size), = im.files[n]
                assert im.read(lba, len(sectors(b)) // SEC)[:size] == b

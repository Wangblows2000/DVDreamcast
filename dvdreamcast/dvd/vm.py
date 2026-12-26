"""Evaluator for DVD virtual machine commands (8 bytes each). It only computes registers and the resulting link; what a
link means on the disc (which menu, which title) is resolved in explore.py.

Register reference: 0..15 = GPRM, 0x80 | n = SPRM n. Simulated player: one region (chosen in explore.py),
parental control off, English.
"""
from __future__ import annotations

# Links: tuples (name, args...). Names below; "button" is 1-based, 0 = not given.
#   Exit; JumpTT ttn; JumpVTS_TT ttn; JumpVTS_PTT ttn ptt; JumpFP; JumpVMGM_MENU id; JumpVTSM vts ttn id; JumpVMGM_PGC pgcn
#   CallFP cell; CallVMGM_MENU id cell; CallVTSM id cell; CallVMGM_PGC pgcn cell
#   LinkPGCN pgcn; LinkPTTN ptt button; LinkPGN pgn button; LinkCN cell button; LINKSUB[n] button
LINKSUB = {0: "LinkNoLink", 1: "LinkTopCell", 2: "LinkNextCell", 3: "LinkPrevCell", 5: "LinkTopPG", 6: "LinkNextPG",
           7: "LinkPrevPG", 9: "LinkTopPGC", 10: "LinkNextPGC", 11: "LinkPrevPGC", 12: "LinkGoUpPGC",
           13: "LinkTailPGC", 16: "RSM"}
SETOPS = ("", "=", "<->", "+=", "-=", "*=", "/=", "%=", "rnd", "&=", "|=", "^=")
CMPOPS = ("", "&", "==", "!=", ">=", ">", "<=", "<")
MAX_STEPS = 4096
EN = 0x656E


class VmLoop(Exception):
    """The commands never come to an end."""


class Regs:
    """All state the commands can see. set_a / set_s record a SetSTN of the current transition (None = untouched)."""
    __slots__ = ("g", "counters", "s", "rsm", "set_a", "set_s", "steps", "rnd", "notes")

    def __init__(self, wide=False, region=1):
        self.g = [0] * 16
        self.counters = 0             # bit n: GPRM n counts seconds
        self.s = [0] * 24
        self.s[0], self.s[1], self.s[2], self.s[3] = EN, 15, 62, 1
        self.s[4] = self.s[5] = self.s[7] = 1
        self.s[8] = 1 << 10
        self.s[12], self.s[13] = 0x5553, 15           # parental country US, level "off"
        self.s[14] = 0x0C00 if wide else 0x0200       # 16:9 TV, or 4:3 TV with letterbox (bits 8-9: 1 pan-scan, 2 letterbox)
        self.s[15] = 0x7CFC                           # decodes every audio format
        self.s[16] = self.s[18] = EN
        self.s[20] = 1 << (region - 1)                # exactly one bit: "enhanced" discs refuse region-free players
        self.rsm = None               # resume information: set by explore.py
        self.set_a = self.set_s = None
        self.steps = self.rnd = 0
        self.notes = set()

    def copy(self) -> "Regs":
        r = Regs.__new__(Regs)
        r.g, r.s, r.counters, r.rsm = self.g[:], self.s[:], self.counters, self.rsm
        r.set_a, r.set_s, r.steps, r.rnd, r.notes = self.set_a, self.set_s, self.steps, self.rnd, self.notes
        return r

    def get(self, ref: int) -> int:
        if ref & 0x80:
            return self.s[ref & 31] if ref & 31 < 24 else 0
        return self.g[ref & 15]

    def elapse(self, ms: int):
        for i in range(16):
            if self.counters >> i & 1:
                self.g[i] = (self.g[i] + ms // 1000) & 0xFFFF


def bits(v: int, start: int, count: int) -> int:
    return v >> (start - count + 1) & ((1 << count) - 1)


def _compare(op, a, b) -> bool:
    return (True, bool(a & b), a == b, a != b, a >= b, a > b, a <= b, a < b)[op]


def _cond_refs(v):
    """(operator, left ref, right ref or None, immediate) of the command's comparison."""
    t, op = v >> 61, bits(v, 54, 3)
    imm = bits(v, 55, 1)
    if not op:
        return 0, None, None, 0
    if t == 2 or t == 1 and bits(v, 60, 1):
        return op, bits(v, 15, 8), bits(v, 7, 8), 0
    if t == 3:
        return op, bits(v, 47, 8), None if imm else bits(v, 7, 8), bits(v, 15, 16)
    if t == 4:
        return op, bits(v, 51, 4), None if imm else bits(v, 23, 8), bits(v, 31, 16)
    if t in (5, 6) and bits(v, 60, 1):
        return op, bits(v, 31, 8), bits(v, 23, 8), 0
    return op, bits(v, 39, 8), None if imm else bits(v, 23, 8), bits(v, 31, 16)


def _cond(v, r: Regs) -> bool:
    op, a, b, imm = _cond_refs(v)
    return not op or _compare(op, r.get(a), imm if b is None else r.get(b))


def _set_refs(v):
    """(operator, destination GPRM, source ref or None, immediate, second GPRM for swap) of types 3..6."""
    op = bits(v, 59, 4)
    imm = bits(v, 60, 1)
    if v >> 61 == 3:
        return op, bits(v, 35, 4), None if imm else bits(v, 23, 8), bits(v, 31, 16), bits(v, 19, 4)
    return op, bits(v, 51, 4), None if imm else bits(v, 39, 8), bits(v, 47, 16), bits(v, 35, 4)


def _set(v, r: Regs):
    op, dst, src, imm, _ = _set_refs(v)
    if not op or op >= len(SETOPS):
        return
    x, d = r.g[dst], imm if src is None else r.get(src)
    if op == 2:
        if src is not None and not src & 0x80:
            r.g[src & 15] = x
        r.g[dst] = d
        return
    if op == 8:                       # random: a fixed sequence, so that the exploration is reproducible
        r.rnd += 1
        r.notes.add("The disc uses random numbers (shuffle); the converted disc always takes the same choice.")
        r.g[dst] = 1 + (r.rnd - 1) * 7919 % d if d else 0
        return
    r.g[dst] = {1: lambda: d, 3: lambda: min(x + d, 0xFFFF), 4: lambda: max(x - d, 0), 5: lambda: min(x * d, 0xFFFF),
                6: lambda: x // d if d else 0xFFFF, 7: lambda: x % d if d else 0xFFFF,
                9: lambda: x & d, 10: lambda: x | d, 11: lambda: x ^ d}[op]()


def _linksub(v):
    n = bits(v, 4, 5)
    if not v & 0xFC1F:                # link code 0 without a button is a Nop: the next command follows
        return None
    return (LINKSUB[n], bits(v, 15, 6)) if n in LINKSUB else None


def _link(v):
    op = bits(v, 51, 4)
    return {1: lambda: _linksub(v), 4: lambda: ("LinkPGCN", bits(v, 14, 15)),
            5: lambda: ("LinkPTTN", bits(v, 9, 10), bits(v, 15, 6)),
            6: lambda: ("LinkPGN", bits(v, 6, 7), bits(v, 15, 6)),
            7: lambda: ("LinkCN", bits(v, 7, 8), bits(v, 15, 6))}.get(op, lambda: None)()


def _jump(v):
    op, ss = bits(v, 51, 4), bits(v, 23, 2)
    ttn, menu, pgcn, cell = bits(v, 22, 7), bits(v, 19, 4), bits(v, 46, 15), bits(v, 31, 8)
    if op == 6:
        return (("JumpFP",), ("JumpVMGM_MENU", menu), ("JumpVTSM", bits(v, 31, 8), bits(v, 39, 8), menu),
                ("JumpVMGM_PGC", pgcn))[ss]
    if op == 8:
        return (("CallFP", cell), ("CallVMGM_MENU", menu, cell), ("CallVTSM", menu, cell), ("CallVMGM_PGC", pgcn, cell))[ss]
    return {1: ("Exit",), 2: ("JumpTT", ttn), 3: ("JumpVTS_TT", ttn), 5: ("JumpVTS_PTT", ttn, bits(v, 41, 10))}.get(op)


def _sys_set(v, r: Regs):
    op, imm = bits(v, 59, 4), bits(v, 60, 1)
    wide = bits(v, 47, 16) if imm else r.get(bits(v, 39, 8))
    if op == 1:                       # SetSTN: audio, subpicture, angle
        for i in (1, 2, 3):
            b = v >> (40 - 8 * i) & 0xFF
            if b & 0x80:
                x = b & 0x7F if imm else r.g[b & 15]
                r.s[i] = x
                if i == 1:
                    r.set_a = x if x < 8 else None
                elif i == 2:
                    r.set_s = x & 31 if x & 0x40 and x & 63 < 32 else -1
    elif op == 2:                     # SetNVTMR: after n seconds go to PGCN
        r.s[9], r.s[10] = wide, bits(v, 30, 15)
    elif op == 3:                     # SetGPRMMD: value and counter / register mode
        n = bits(v, 19, 4)
        r.g[n] = wide
        r.counters = r.counters | 1 << n if bits(v, 23, 1) else r.counters & ~(1 << n)
    elif op == 6:                     # SetHL_BTNN
        r.s[8] = bits(v, 31, 16) if imm else r.get(bits(v, 23, 8))


def run(cmds, r: Regs):
    """Executes a command list on r (modified). Returns the link that ended it, or None when it ran through."""
    pc = 0
    while 0 <= pc < len(cmds):
        r.steps += 1
        if r.steps > MAX_STEPS:
            raise VmLoop
        v = int.from_bytes(cmds[pc], "big")
        pc += 1
        t, link = v >> 61, None
        if t == 0:
            op = bits(v, 51, 4)
            if op and _cond(v, r):
                if op == 1:                        # Goto line (1-based)
                    pc = bits(v, 7, 8) - 1 if v & 0xFF else pc      # there is no line 0: go on
                elif op == 2:                      # Break
                    return None
                elif op == 3:                      # SetTmpPML: granted, continue at the line
                    r.s[13], pc = bits(v, 11, 4), bits(v, 7, 8) - 1 if v & 0xFF else pc
        elif t == 1:
            if _cond(v, r):
                link = _jump(v) if bits(v, 60, 1) else _link(v)
        elif t == 2:
            if _cond(v, r):
                _sys_set(v, r)
                link = _link(v)
        elif t == 3:
            if _cond(v, r):
                _set(v, r)
                link = _link(v)
        elif t == 4:                               # set, then compare -> link
            _set(v, r)
            link = _linksub(v) if _cond(v, r) else None
        elif t == 5:                               # compare -> set and link
            if _cond(v, r):
                _set(v, r)
                link = _linksub(v)
        elif t == 6:                               # compare -> set; always link
            if _cond(v, r):
                _set(v, r)
            link = _linksub(v)
        if link:
            return link
    return None


def register_flow(cmd: bytes):
    """(refs whose value matters, [(source ref, destination GPRM)]): which registers can influence navigation."""
    v = int.from_bytes(cmd, "big")
    t = v >> 61
    reads, moves = set(), []
    if t == 7:
        return reads, moves
    op, a, b, _ = _cond_refs(v)
    if op:
        reads.add(a)
        if b is not None:
            reads.add(b)
    if t == 2:
        op, imm = bits(v, 59, 4), bits(v, 60, 1)
        if not imm:
            if op == 1:
                reads |= {v >> (40 - 8 * i) & 15 for i in (1, 2, 3) if v >> (40 - 8 * i) & 0x80}
            elif op == 2:
                reads.add(bits(v, 39, 8))
            elif op == 3:
                moves.append((bits(v, 39, 8), bits(v, 19, 4)))
            elif op == 6:
                reads.add(bits(v, 23, 8))
    elif t >= 3:
        op, dst, src, _, _ = _set_refs(v)
        if op and src is not None:
            moves.append((src, dst))
            if op == 2:
                moves.append((dst, src & 15))
    norm = lambda x: x & 0x9F if x & 0x80 else x & 15
    return {norm(x) for x in reads}, [(norm(s), d) for s, d in moves]


def live_registers(cmds) -> set:
    """Refs that can influence any decision on the disc; everything else is ignored when states are compared."""
    live, moves = set(), []
    for c in cmds:
        a, b = register_flow(c)
        live |= a
        moves += b
    while True:
        new = {s for s, d in moves if d in live} - live
        if not new:
            return live
        live |= new


def compile_flow(cmd: bytes):
    """For the live register analysis: (conditional, registers read (bit mask), [(source mask, destination)] of its
    assignments, destination that is overwritten for certain or None, goto line or 0, link or None, ends the list)."""
    v = int.from_bytes(cmd, "big")
    t = v >> 61
    if t == 7:
        return False, 0, [], None, 0, None, False
    reads, moves = register_flow(cmd)
    mask = sum(1 << x for x in reads if x < 16)
    mv = [(1 << s if s < 16 else 0, d) for s, d in moves]
    cond, kill, line, link, end = bool(_cond_refs(v)[0]), None, 0, None, False
    if t == 0:
        op = bits(v, 51, 4)
        line, end = bits(v, 7, 8) if op in (1, 3) else 0, op == 2
    elif t == 1:
        link = _jump(v) if bits(v, 60, 1) else _link(v)
    elif t == 2:
        link = _link(v)
        if not cond and bits(v, 59, 4) == 3:
            kill = bits(v, 19, 4)
    else:
        op, dst, _, _, _ = _set_refs(v)
        link = _link(v) if t == 3 else _linksub(v)
        if op in (1, 8) and (t == 4 or not cond):      # type 4 sets before it compares
            kill = dst
    return cond, mask, mv, kill, line, link, end


def _ref(x):
    return f"s{x & 31}" if x & 0x80 else f"g{x & 15}"


def text(cmd: bytes) -> str:
    """Readable form for logs, close to the mnemonics of the format documentation."""
    v = int.from_bytes(cmd, "big")
    t, out = v >> 61, ""
    if not v:
        return "Nop"
    op, a, b, imm = _cond_refs(v) if t < 7 else (0, 0, 0, 0)
    cond = f"if ({_ref(a)} {CMPOPS[op]} {imm if b is None else _ref(b)}) " if op else ""
    link = lambda x: " ".join(map(str, x)) if x else ""
    if t == 0:
        out = {1: f"Goto {v & 255}", 2: "Break", 3: f"SetTmpPML {bits(v, 11, 4)}, Goto {v & 255}"}.get(bits(v, 51, 4), "Nop")
    elif t == 1:
        out = link(_jump(v) if bits(v, 60, 1) else _link(v)) or "Nop"
    elif t == 2:
        out = {1: "SetSTN", 2: "SetNVTMR", 3: "SetGPRMMD", 6: "SetHL_BTNN"}.get(bits(v, 59, 4), "?") + f" {v & 0xFFFFFFFFFF:010x} "
        out += link(_link(v))
    elif t < 7:
        o, d, s, i, _ = _set_refs(v)
        st = f"{_ref(d)} {SETOPS[o] if o < 12 else '?'} {i if s is None else _ref(s)}" if o else ""
        ln = link(_link(v) if t == 3 else _linksub(v))
        return f"{cond}{st} {ln}".strip() if t in (3, 5) else f"{st}; {cond}{ln}" if t == 4 else f"{cond}{st}; {ln}"
    return (cond + out).strip()

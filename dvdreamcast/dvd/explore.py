"""Plays the disc in all ways a viewer can: breadth-first from First Play over (location, registers), pressing every
button, letting every menu time out, pressing the Menu key in every title. The result is a graph without DVD commands."""
from __future__ import annotations
import logging
from collections import deque
from dataclasses import dataclass, field

from . import vm
from .disc import MIN_TITLE_MS, VMGM, VTSM, VTST, Disc
from .errors import DvdCancelled

log = logging.getLogger("dvdreamcast")
STATE_CAP, LOC_CAP = 4000, 200                    # all states, states per menu (64 once half of all are used)
ROOT = -2                                          # "go to the root menu", resolved at the end
SLIDE_MS = 10000                                   # slides that wait for a key
KEY = ("key",)                                     # Regs.rsm: the viewer interrupted a title; the player knows where
NO_RESUME = "nothing to resume"
MENU_NAMES = {2: "Title menu", 3: "Root menu", 4: "Subtitle menu", 5: "Audio menu", 6: "Angle menu", 7: "Chapter menu"}


@dataclass
class TitlePlan:
    """A playable title: cells of one or several PGCs in a row."""
    number: int
    vts: int
    ttn: int
    angles: int = 1
    items: list = field(default_factory=list)      # (pgcn, cell index)
    starts: list = field(default_factory=list)     # 90 kHz, one per item
    dur: int = 0
    chapters: list = field(default_factory=list)   # item index of every chapter, first is 0

    def add(self, disc, pgcn):
        loc = (VTST, self.vts, pgcn)
        for c in disc.sequence(loc):
            if not disc.cell(loc, c).ranges:       # sectors missing in the image
                continue
            self.items.append((pgcn, c))
            self.starts.append(self.dur)
            self.dur += disc.cell(loc, c).dur


@dataclass
class Segment:
    """What one menu node shows: consecutive cells of a menu PGC."""
    loc: tuple
    cells: tuple
    buttons_cell: int | None                       # cell whose button set is used
    still_ms: int | None = 0                       # None = holds forever
    loop_cell: int | None = None                   # position in cells to loop to


@dataclass
class Raw:
    type: str                                      # menu | play | stop | resume
    seg: Segment | None = None
    button: int = 0
    title: TitlePlan | None = None
    chapter: int = 0
    end_chapter: int | None = None
    set_audio: int | None = None
    set_sub: int | None = None
    next: int | None = None
    menu_node: int | None = None
    targets: list = field(default_factory=list)


class Explorer:
    def __init__(self, disc: Disc, cancel=None, progress=None):
        self.d, self.cancel, self.progress = disc, cancel, progress or (lambda f, m: None)
        self.notes: list[str] = []
        self.nodes: list[Raw] = []
        self.index: dict = {}
        self.at: dict = {}                         # location -> [(key, node)]
        self.queue: deque = deque()
        self.live, self.has_rsm, self.has_timer = self._liveness()
        self.titles: list[TitlePlan] = []
        self.where: dict = {}                      # (vts, pgcn) -> [(plan, item index of the PGC's first cell)]
        self.live_in = {} if self.has_timer else self._live_in()
        self._make_titles()

    def note(self, s):
        if s not in self.notes:
            self.notes.append(s)

    # ---- which registers matter ----
    def _liveness(self):
        cmds, d = [], self.d
        self.locs = locs = [(VMGM, 0, i + 1) for i in range(len(d.pgcs(VMGM, 0)))]
        for n in d.vts:
            locs += [(dom, n, i + 1) for dom in (VTSM, VTST) for i in range(len(d.pgcs(dom, n)))]
        pgcs = [d.vmg.first_play] + [d.pgc(x) for x in locs]
        for p in pgcs:
            if p:
                cmds += p.pre + p.post + p.cell_cmds
        for x in locs:
            p = d.pgc(x)
            if p:
                for i in range(len(p.cells)):
                    h = d.cell(x, i).hli
                    if h:
                        cmds += [b.cmd for b in h.buttons]
            self._check()
        cmds = set(cmds)
        links = [vm.text(c) for c in cmds]
        timer = any("SetNVTMR" in t for t in links)
        live = vm.live_registers(cmds)
        if timer:
            self.note("A menu uses the DVD navigation timer; it is rebuilt as a fixed waiting time per menu.")
        if any("SetGPRMMD" in vm.text(c) and vm.bits(int.from_bytes(c, "big"), 23, 1) and
               vm.bits(int.from_bytes(c, "big"), 19, 4) in live for c in cmds):
            self.note("The disc measures time with counters; only playing times are counted, not the viewer's hesitation.")
        return live, any("RSM" in t for t in links), timer

    def _check(self):
        if self.cancel is not None and self.cancel.is_set():
            raise DvdCancelled("The analysis was cancelled.")

    def _live_in(self):
        """(phase "pgc" | "cell" | "post", loc) -> bit mask of the GPRMs that may be read from there on before they are
        overwritten. Registers full of leftovers would otherwise multiply the states."""
        d, live, any_title = self.d, {}, ("cell", None)
        flow = {}

        def compiled(cmds, loc, c=0):
            out = []
            for x in cmds:
                if (x, loc) not in flow:
                    f = vm.compile_flow(x)
                    link, to = f[5], None
                    if link:
                        if link[0] in ("RSM", "LinkPTTN"):
                            to = [any_title]
                        else:
                            act = self.resolve(loc, c, link, vm.Regs())
                            if act[0] in ("pgc", "post") and d.pgc(act[1]):
                                to = [act[:2]]
                            elif act[0] == "cell":   # forward links may run past the last cell
                                to = [("cell", loc)] + ([("post", loc)] if link[0] in (
                                    "LinkNextCell", "LinkNextPG", "LinkPGN", "LinkCN") else [])
                            elif act[0] == "stay":
                                to = None
                            else:
                                to = []            # stop, dead end, First Play (nothing is live there: it is restarted)
                                if act[0] == "fp":
                                    to = [("pgc", ("FP", 0, 0))]
                    flow[x, loc] = (*f[:5], to, f[6])
                out.append(flow[x, loc])
            return out

        def back(cmds, after):
            """Live registers before the list, given those after it."""
            at = [0] * len(cmds) + [after]
            while True:
                changed = False
                for i in range(len(cmds) - 1, -1, -1):
                    cond, reads, moves, kill, line, to, end = cmds[i]
                    leaves = to is not None or line or end
                    m = at[i + 1] if cond or not leaves else 0
                    if line and 1 <= line <= len(cmds):
                        m |= at[line - 1]
                    elif line or end:
                        m |= after
                    for t in to or ():
                        m |= live.get(t, 0)
                    n = m & ~(1 << kill) if kill is not None else m
                    for src, dst in moves:
                        if m >> dst & 1:
                            n |= src
                    n |= reads
                    if n | at[i] != at[i]:
                        at[i] |= n
                        changed = True
                if not changed:
                    return at[0]
        prog = []
        for loc in [("FP", 0, 0)] + self.locs:
            p = d.vmg.first_play if loc[0] == "FP" else d.pgc(loc)
            if p:
                n = max(len(p.cells) - 1, 0)
                single = [compiled([b.cmd], loc) for i in range(len(p.cells)) if (h := d.cell(loc, i).hli) for b in h.buttons]
                single += [compiled([x], loc) for x in p.cell_cmds]
                prog.append((loc, p, compiled(p.pre, loc), single, compiled(p.post, loc, n)))
        keys = {}
        for vts in d.vts:
            g = d.menu_pgcn(VTSM, vts, 3)
            keys[vts] = [("pgc", (VTSM, vts, g))] if g else []
        title_menu = ("pgc", (VMGM, 0, d.menu_pgcn(VMGM, 0, 2)))
        while True:
            changed = False

            def put(k, m):
                nonlocal changed
                if m | live.get(k, 0) != live.get(k, 0):
                    live[k] = live.get(k, 0) | m
                    changed = True
            for loc, p, pre, single, post in reversed(prog):
                put(("post", loc), back(post, live.get(("pgc", (*loc[:2], p.next)), 0) if p.next else 0))
                here = live.get(("cell", loc), 0)
                # a chain that ends in an endless still picture reaches its post commands only by a link
                hold = p.cells and (p.cells[-1].still == 255 or p.cells[-1].still_vobu or p.still == 255) and not (
                    p.cells[-1].cmd or (h := d.cell(loc, len(p.cells) - 1).hli) and h.force_action)
                m = 0 if hold and loc[0] != VTST else live.get(("post", loc), 0)
                for x in single:
                    m |= back(x, here)
                if loc[0] != VMGM and loc[0] != "FP":  # the Menu key
                    for k in keys[loc[1]] + [title_menu]:
                        m |= live.get(k, 0)
                put(("cell", loc), m)
                if loc[0] == VTST:
                    put(any_title, m)
                put(("pgc", loc), back(pre, live.get(("cell", loc), 0)))
            if not changed:
                return live

    def key(self, r: vm.Regs, at=None):
        live = self.live
        mask = self.live_in.get(at, 0) if at and not self.has_timer else 0xFFFF
        return (tuple(r.g[i] for i in range(16) if i in live and mask >> i & 1), r.counters & mask,
                tuple(r.s[i] for i in (1, 2, 3, 4, 5, 6, 7, 13) if i | 0x80 in live), r.s[8],
                (r.s[9], r.s[10]) if self.has_timer and r.s[9] else 0, r.rsm if self.has_rsm else None)

    # ---- titles ----
    def _make_titles(self):
        d, seen = self.d, set()
        for t in d.vmg.tt_srpt:
            v = d.vts.get(t.vts)
            if not v:
                self.note(f"Title {t.number} is listed but its title set {t.vts} is missing or damaged; it was left out.")
                continue
            ptt = v.ptt[t.vts_ttn - 1] if 0 < t.vts_ttn <= len(v.ptt) else []
            if not ptt:                            # no chapter table: the entry PGC of that title number
                ptt = [(i + 1, 1) for i, p in enumerate(v.titles) if p and p.entry_id == 0x80 | t.vts_ttn][:1]
            ptt = [(g, n) for g, n in ptt if (p := d.pgc((VTST, t.vts, g))) and 0 < n <= len(p.programs)]
            chain = list(dict.fromkeys(g for g, _ in ptt))
            if not chain:
                self.note(f"Title {t.number} has no playable content; it was left out.")
                continue
            if (t.vts, t.vts_ttn) in seen or d.is_menu((VTST, t.vts, chain[0])):
                continue
            seen.add((t.vts, t.vts_ttn))
            plan = TitlePlan(t.number, t.vts, t.vts_ttn, t.angles)
            if any(d.pgc((VTST, t.vts, g)).pg_mode for g in chain):
                self.note(f"Title {t.number} plays its chapters in random order; the converted disc plays them in sequence.")
            for i, g in enumerate(chain):
                if i and not self._follows(t.vts, t.vts_ttn, chain[i - 1], g):
                    self.note(f"The parts of title {t.number} are not played in a fixed order; they are separate titles here.")
                    break
                plan.add(d, g)
            self._add(plan, ptt)

    def _add(self, plan, ptt):
        ps = [(self.d.pgc((VTST, plan.vts, g)), c) for g, c in plan.items]
        n = sum(self.d.held(p, c) for p, c in ps)
        short = plan.dur < MIN_TITLE_MS * 90       # carries commands only
        if n:
            name = self.tname(plan)
            self.note(f"{name[:1].upper()}{name[1:]} stops on {n} still picture{'s' * (n > 1)} on the original disc. " + (
                "It has no moving video and was left out." if short else
                "The converted video cannot wait there: it plays on without the pause."))
        if short:
            return False
        pos = {}
        for i, x in enumerate(plan.items):
            pos.setdefault(x, i)
        ch = {pos[(g, self._cell_of(plan.vts, g, n))] for g, n in ptt if (g, self._cell_of(plan.vts, g, n)) in pos}
        plan.chapters = sorted(ch | {0})
        self.titles.append(plan)
        for g in dict.fromkeys(g for g, _ in plan.items):
            self.where.setdefault((plan.vts, g), []).append((plan, next(i for i, x in enumerate(plan.items) if x[0] == g)))
        return True

    def _cell_of(self, vts, pgcn, pgn):
        p = self.d.pgc((VTST, vts, pgcn))
        return self._seq_cell(p, p.programs[min(pgn, len(p.programs)) - 1] - 1)

    @staticmethod
    def _seq_cell(p, c):
        """Cell inside an angle block -> its first angle."""
        while 0 < c < len(p.cells) and p.cells[c].block_type == 1 and p.cells[c].block_mode in (2, 3):
            c -= 1
        return c

    def _follows(self, vts, ttn, a, b):
        r = vm.Regs()
        r.s[5] = ttn
        arr = self.advance(("post", (VTST, vts, a)), r)
        return arr[0] == "cell" and arr[1] == (VTST, vts, b) and arr[2] == 0

    def plan_at(self, loc, c, r):
        """(title plan, item index) of a title cell; PGCs outside the title table become unlisted titles."""
        lst = self.where.get(loc[1:])
        if not lst:
            plan = TitlePlan(0, loc[1], 0)
            plan.add(self.d, loc[2])
            p = self.d.pgc(loc)
            if not self._add(plan, [(loc[2], n + 1) for n in range(len(p.programs))]):
                return None
            lst = self.where[loc[1:]]
        plan, base = next((x for x in lst if x[0].ttn == r.s[5]), lst[0])
        for i in range(base, len(plan.items)):
            if plan.items[i] == (loc[2], c):
                return plan, i
        return plan, base

    # ---- moving through the disc until something is presented ----
    def advance(self, act, r: vm.Regs):
        """Follows commands from act. Returns ("cell", loc, cell) | ("stop",) | ("resume",) | ("dead", why)."""
        d, seen, r.steps = self.d, 0, 0
        try:
            while True:
                seen += 1
                if seen > 2000:
                    raise vm.VmLoop
                k = act[0]
                if k == "pgc":                     # (loc, program or 0): pre commands, then play
                    loc, pgn = act[1], act[2] if len(act) > 2 else 0
                    p = d.pgc(loc)
                    if p is None:
                        return "dead", f"program chain {loc} does not exist"
                    if loc[0] == VTST:
                        r.s[6] = loc[2]
                    link = vm.run(p.pre, r)
                    act = self.resolve(loc, 0, link, r) if link else ("stay",)
                    if act[0] == "stay":
                        act = ("cell", loc, p.programs[pgn - 1] - 1 if 0 < pgn <= len(p.programs) else 0)
                elif k == "fp":
                    p = d.vmg.first_play
                    link = vm.run(p.pre, r) if p else None
                    if link:
                        act = self.resolve(("FP", 0, 0), 0, link, r)
                    else:
                        n = d.menu_pgcn(VMGM, 0, 2)
                        act = ("pgc", (VMGM, 0, n)) if n else self.resolve(("FP", 0, 0), 0, ("JumpTT", 1), r)
                elif k == "cell":
                    loc, c = act[1], act[2]
                    p = d.pgc(loc)
                    if c >= len(p.cells):
                        act = ("post", loc)
                        continue
                    c = self._seq_cell(p, max(c, 0))
                    if loc[0] == VTST and p.duration_ms < MIN_TITLE_MS and not d.cell(loc, c).hli and \
                            not (p.cells[c].still == 255 or d.held(p, c) and d.is_menu(loc)) \
                            or not d.cell(loc, c).ranges:
                        act = self._after_cell(loc, c, r)        # nothing to see
                        continue
                    return "cell", loc, c
                elif k == "post":
                    loc = act[1]
                    p = d.pgc(loc)
                    link = vm.run(p.post, r)
                    act = self.resolve(loc, max(len(p.cells) - 1, 0), link, r) if link else \
                        ("pgc", (*loc[:2], p.next)) if p.next else ("stop",)
                    if act[0] == "stay":
                        act = ("stop",)
                else:
                    return act if act[0] != "stay" else ("dead", "First Play does nothing")
        except vm.VmLoop:
            self.note("Some commands of the disc never come to an end (often a copy protection trick); the root menu is shown there.")
            return "dead", "endless command loop"

    def _after_cell(self, loc, c, r):
        """Cell command, then the next cell or the post commands. Returns an act."""
        p = self.d.pgc(loc)
        k = p.cells[c].cmd
        link = vm.run(p.cell_cmds[k - 1:k], r) if k else None
        act = self.resolve(loc, c, link, r) if link else ("stay",)
        if act[0] == "stay":
            c += 1
            while c < len(p.cells) and p.cells[c].block_type == 1 and p.cells[c].block_mode in (2, 3):
                c += 1
            return ("cell", loc, c) if c < len(p.cells) else ("post", loc)
        return act

    def resolve(self, loc, c, link, r: vm.Regs):
        """A link -> the next act, applying its register effects."""
        d, op, a = self.d, link[0], link[1:]
        p = d.pgc(loc) if loc[0] != "FP" else None
        dom, vts = loc[0], loc[1]
        if op.startswith("Link") and op not in ("LinkPGCN",) and a and a[-1]:
            r.s[8] = a[-1] << 10
        if op == "LinkNoLink":
            return ("stay",)
        if op == "Exit":
            return ("stop",)
        if op.startswith("Link"):
            if p is None:
                return "dead", f"{op} in First Play"
            prog = max((i for i, x in enumerate(p.programs) if x - 1 <= c), default=0)
            if op in ("LinkTopCell", "LinkNextCell", "LinkPrevCell"):
                n = {"T": c, "N": c + 1, "P": c - 1}[op[4]]
                while op == "LinkNextCell" and n < len(p.cells) and p.cells[n].block_type == 1 and p.cells[n].block_mode in (2, 3):
                    n += 1
                return "cell", loc, n
            if op in ("LinkTopPG", "LinkNextPG", "LinkPrevPG"):
                n = prog + {"T": 0, "N": 1, "P": -1}[op[4]]
                return ("cell", loc, p.programs[max(n, 0)] - 1) if n < len(p.programs) else ("post", loc)
            if op == "LinkTailPGC":
                return "post", loc
            if op in ("LinkTopPGC", "LinkNextPGC", "LinkPrevPGC", "LinkGoUpPGC", "LinkPGCN"):
                n = {"LinkTopPGC": loc[2], "LinkNextPGC": p.next, "LinkPrevPGC": p.prev, "LinkGoUpPGC": p.up}.get(op, a[0] if a else 0)
                return "pgc", (dom, vts, n)
            if op == "LinkPGN":
                return ("cell", loc, p.programs[a[0] - 1] - 1) if 0 < a[0] <= len(p.programs) else ("post", loc)
            if op == "LinkCN":
                return "cell", loc, a[0] - 1
            if op == "LinkPTTN":
                t = self._ptt(vts, r.s[5], a[0]) if dom == VTST else None
                return ("cell", (VTST, vts, t[0]), self._cell_of(vts, *t)) if t else ("dead", "chapter does not exist")
        if op == "RSM":
            if not r.rsm:
                return "dead", NO_RESUME
            if r.rsm == KEY:
                return ("resume",)
            rloc, rc, regs = r.rsm
            r.s[4:4 + len(regs)], r.rsm = regs, None
            if a[0]:
                r.s[8] = a[0] << 10
            return "cell", rloc, rc
        if op == "JumpFP":
            return ("fp",)
        if op.startswith("Call"):
            cell = a[-1]
            if dom == VTST:
                # the button only counts where the title shows buttons; elsewhere it would multiply the states
                r.rsm = (loc, cell - 1 if cell else c, tuple(r.s[4:9 if d.is_menu(loc) else 8]))
            op, a = "Jump" + op[4:], a[:-1]
            if op == "JumpVTSM":
                a = (vts, r.s[5], a[0])
            return self.resolve(loc, c, (op, *a), r)
        if op in ("JumpVMGM_MENU", "JumpVMGM_PGC"):
            n = a[0] if op.endswith("PGC") else d.menu_pgcn(VMGM, 0, a[0])
            return ("pgc", (VMGM, 0, n)) if d.pgc((VMGM, 0, n)) else ("dead", "main menu does not exist")
        if op == "JumpVTSM":
            v = a[0] or vts
            n = d.menu_pgcn(VTSM, v, a[2])
            if a[1]:
                r.s[5] = a[1]
            return ("pgc", (VTSM, v, n)) if n else ("dead", f"menu {MENU_NAMES.get(a[2], a[2])} of title set {v} does not exist")
        if op == "JumpTT":
            t = next((t for t in d.vmg.tt_srpt if t.number == a[0]), None)
            if not t:
                return "dead", f"title {a[0]} does not exist"
            r.s[4] = t.number
            vts, op, a = t.vts, "JumpVTS_PTT", (t.vts_ttn, 1)
        if op in ("JumpVTS_TT", "JumpVTS_PTT"):
            t = self._ptt(vts, a[0], a[1] if len(a) > 1 else 1)
            if not t:
                return "dead", f"title {a[0]} of title set {vts} does not exist"
            r.rsm = None
            r.s[5], r.s[7] = a[0], a[1] if len(a) > 1 else 1
            r.s[4] = next((x.number for x in d.vmg.tt_srpt if (x.vts, x.vts_ttn) == (vts, a[0])), r.s[4])
            return "pgc", (VTST, vts, t[0]), t[1]
        return "dead", f"unknown command {op}"

    def _ptt(self, vts, ttn, ptt):
        v = self.d.vts.get(vts)
        if not v or not ttn:
            return None
        if ttn <= len(v.ptt) and v.ptt[ttn - 1]:
            lst = v.ptt[ttn - 1]
            g, n = lst[min(max(ptt, 1), len(lst)) - 1]
            q = self.d.pgc((VTST, vts, g))
            return (g, n) if q else None
        return next(((i + 1, 1) for i, q in enumerate(v.titles) if q and q.entry_id == 0x80 | ttn), None)

    # ---- nodes ----
    def node(self, arr, r: vm.Regs):
        """Index of the node for an arrival (created and queued when new), ROOT when there is no such place."""
        kind = arr[0]
        if kind == "dead":
            log.debug("navigation: %s", arr[1])
            return ROOT
        sets = (r.set_a, r.set_s)
        if kind == "stop":
            return self._get(("stop", sets), lambda: Raw("stop"), sets)
        if kind == "resume":
            return self._get(("resume", sets), lambda: Raw("resume", next=ROOT), sets)
        _, loc, c = arr
        menu = self.d.is_menu(loc)
        if menu:
            h = next((x for i in range(c, len(self.d.pgc(loc).cells)) if (x := self.d.cell(loc, i).hli)), None)
            n = len(h.buttons) if h else 0
            b = r.s[8] >> 10
            if h and 0 < h.force_select <= n:
                b = h.force_select
            if n:
                r.s[8] = (b if 1 <= b <= n else 1) << 10
        else:
            pl = self.plan_at(loc, c, r)
            if pl is None:                         # too short to be a title
                return self.node(self.advance(self._after_cell(loc, c, r), r), r)
            plan, i = pl
            r.s[6], r.s[7] = loc[2], sum(1 for x in plan.chapters if x <= i) or 1
        if menu and r.rsm and r.rsm != KEY and len(self.at.get((loc, c, sets), ())) >= 40:
            r.rsm = KEY                            # not a state per title just for this
            self.note("After a title has ended by itself, 'resume' buttons of the menus lead to the root menu.")
        k, place = self.key(r, ("cell", loc)), (loc, c, sets)
        full = (place, k)
        if full not in self.index:
            near = self.at.setdefault(place, [])
            if near and (len(near) >= (LOC_CAP if len(self.nodes) < STATE_CAP // 2 else 64) or
                         len(self.nodes) >= STATE_CAP):
                self.note("The menus remember more combinations of settings than can be stored; rare combinations behave "
                          "like the most similar stored one.")
                flat = lambda k: [*k[0], k[1], *k[2], k[3], k[4], k[5], k[5], k[5]]
                f = flat(k)
                return max(near, key=lambda x: sum(a == b for a, b in zip(flat(x[0]), f)))[1]
            if len(self.nodes) >= STATE_CAP + 2000:
                self.note("The disc has too many menu states; the least reachable ones lead to the root menu.")
                return ROOT
            near.append((k, len(self.nodes)))
        if menu:
            return self._get(full, lambda: Raw("menu", button=(r.s[8] >> 10) - 1 if n else 0), sets, (arr, r))
        return self._get(full, lambda: Raw("play", title=plan), sets, (arr, r))

    def _get(self, key, make, sets, job=None):
        i = self.index.get(key)
        if i is None:
            i = self.index[key] = len(self.nodes)
            n = make()
            n.set_audio, n.set_sub = sets
            self.nodes.append(n)
            if job:
                r = job[1].copy()
                r.set_a = r.set_s = None
                self.queue.append((i, job[0], r))
        return i

    def go(self, act, r):
        """Follow act from registers r (consumed) to a node."""
        return self.node(self.advance(act, r), r)

    def _region(self) -> int:
        """The region of the simulated player: one the disc is made for, the usual one of its TV standard first."""
        pal = any(v.video.pal for v in self.d.vts.values())
        order = (2, 4, 5, 1, 3, 6) if pal else (1, 2, 3, 4, 5, 6)
        return next((n for n in order if not self.d.vmg.region_mask >> (n - 1) & 1), order[0])

    def explore(self) -> tuple[int, int | None]:
        """Fills self.nodes; returns (first play node, root node)."""
        d, r = self.d, vm.Regs(self.d.vmg.menu_video.wide, self._region())
        r.notes = notes = set()
        first = self.go(("fp",), r)
        start = r.copy()
        start.set_a = start.set_s = None
        if first == ROOT and d.vmg.tt_srpt:
            self.note("The disc's start command is unusable; it starts with its root menu.")
        self._drain()
        # the root menu: the disc's title menu, else the root menu of a title set
        root = None
        cands = [("pgc", (VMGM, 0, d.menu_pgcn(VMGM, 0, 2)))] + [("pgc", (VTSM, n, g)) for n in d.vts
                                                                if (g := d.menu_pgcn(VTSM, n, 3))]
        best = None
        for act in cands:
            i = self.go(act, start.copy())
            self._drain()
            if i == ROOT:
                continue
            j, hop = i, 0
            while j is not None and j >= 0 and self.nodes[j].type == "menu" and not self.nodes[j].targets and hop < 50:
                j, hop = self.nodes[j].next, hop + 1
            if j is not None and j >= 0 and self.nodes[j].type == "menu" and self.nodes[j].targets:
                root = i
                break
            best = i if best is None and self.nodes[i].type == "menu" else best
        root = root if root is not None else best
        if root is None:                           # no menus at all: any menu node the disc shows
            root = next((i for i, n in enumerate(self.nodes) if n.type == "menu" and n.targets), None)
        self._drain()
        self.notes += sorted(notes)
        if first == ROOT and root is None:
            first = self._get(("stop", (None, None)), lambda: Raw("stop"), (None, None))
        return first, root

    def _drain(self):
        while self.queue:
            i, act, r = self.queue.popleft()
            if i % 32 == 0:
                self._check()
                self.progress(min(0.95, i / 1500), f"Following the menus ({i} states)")
            n = self.nodes[i]
            if n.type == "menu":
                self._menu(n, act[1], act[2], r)
            elif n.type == "play":
                self._play(n, act[1], act[2], r)

    @staticmethod
    def _sig(h):
        return tuple((b.x0, b.y0, b.x1, b.y1, b.cmd) for b in h.buttons) if h else None

    def _menu(self, n: Raw, loc, c, r0: vm.Regs):
        d, p = self.d, self.d.pgc(loc)
        cells, r, first_key, bcell = [], r0.copy(), {}, None
        still: int | None = 0
        nxt, loop, act, ms = None, None, None, 0
        timer = (r.s[9], r.s[10]) if r.s[9] and r.s[10] else None
        while True:
            info, pc = d.cell(loc, c), p.cells[c]
            cells.append(c)
            first_key[c] = self.key(r, ("cell", loc))
            if info.hli:
                bcell = c
            ms += info.ms
            force = info.hli.force_action if info.hli else 0
            last = c == max(d.sequence(loc), default=0)
            still = pc.still * 1000
            if last and not pc.cmd:
                still = max(still, p.still * 1000)
            if (pc.still == 255 or pc.still_vobu or last and p.still == 255 and not pc.cmd) and not force:
                if loc[0] != VTST or bcell is not None:
                    still = None
                    break
                still = SLIDE_MS                   # a slide without buttons waits for the "next chapter" key
                self.note(f"Pictures of a slide show (title set {loc[1]}) wait for a key on the original disc; here the next "
                          f"one follows after {SLIDE_MS // 1000} seconds.")
            r.elapse(info.ms + still)
            if force:                              # button activated by the disc itself when the cell ends
                b = info.hli.buttons[force - 1 if 0 < force <= len(info.hli.buttons) else max(n.button, 0)]
                r.s[8] = (info.hli.buttons.index(b) + 1) << 10
                link = vm.run([b.cmd], r)
                act = self.resolve(loc, c, link, r) if link else ("post", loc)
                act = act if act[0] != "stay" else ("post", loc)
            else:
                act = self._after_cell(loc, c, r)
            if act[0] == "cell" and act[1] == loc and act[2] < len(p.cells):
                t = self._seq_cell(p, max(act[2], 0))
                a, b = self._sig(info.hli), self._sig(d.cell(loc, t).hli)
                if not still and t not in cells and (a == b or a is None):
                    c = t
                    continue
            break
        if act is not None and still is not None:
            r.set_a = r.set_s = None
            arr = self.advance(act, r)
            if arr[0] == "cell" and arr[1] == loc and arr[2] in cells and r.set_a is None and r.set_s is None and not still:
                k, f = self.key(r, ("cell", loc)), first_key[arr[2]]
                if k[:3] + k[4:] == f[:3] + f[4:]:       # same state again (the highlight may have moved)
                    loop = cells.index(arr[2])
            if loop is None:
                nxt = self.node(arr, r)
        if timer and (loop is not None or still is None):
            loop, still = None, max(0, timer[0] * 1000 - ms)
            r = r0.copy()
            r.s[9] = r.s[10] = 0
            r.elapse(timer[0] * 1000)
            nxt = self.go(("pgc", (*loc[:2], timer[1])), r)
        n.seg = Segment(loc, tuple(cells), bcell, still, loop)
        n.next = nxt
        if bcell is not None:
            here = cells[-1] if still is None else bcell
            for i, b in enumerate(d.cell(loc, bcell).hli.buttons):
                r = r0.copy()
                r.s[8] = (i + 1) << 10
                r.steps = 0
                try:
                    link = vm.run([b.cmd], r)
                except vm.VmLoop:
                    link = None
                act = self.resolve(loc, here, link, r) if link else ("stay",)
                stay = ("cell", loc, bcell)
                arr = stay if act[0] == "stay" else self.advance(act, r)
                if arr[0] == "dead":
                    r = r0.copy()
                    r.s[8] = (i + 1) << 10
                    if arr[1] != NO_RESUME:        # "resume" without a film to go back to does nothing on any player
                        self.note(f"Button {i + 1} of a menu (title set {loc[1]}, program chain {loc[2]}) leads "
                                  "nowhere on the original disc; it does nothing.")
                    arr = stay
                n.targets.append(self.node(arr, r))
        if loc[0] == VTSM:                         # Menu key inside a sub menu: the title set's root menu
            g = d.menu_pgcn(VTSM, loc[1], 3)
            if g and g != loc[2]:
                n.menu_node = self.go(("pgc", (VTSM, loc[1], g)), r0.copy())

    def _play(self, n: Raw, loc, c, r: vm.Regs):
        d, plan = self.d, n.title
        _, i = self.plan_at(loc, c, r)
        ch = max((k for k, x in enumerate(plan.chapters) if x <= i), default=0)
        n.chapter = ch
        if plan.chapters[ch] != i:
            self.note(f"A menu enters {self.tname(plan)} between two chapters; the player starts at the chapter before.")
        # Menu key while playing
        m = r.copy()
        m.rsm = KEY
        g = d.menu_pgcn(VTSM, loc[1], 3)
        for act in ([("pgc", (VTSM, loc[1], g))] if g else []) + [("pgc", (VMGM, 0, d.menu_pgcn(VMGM, 0, 2)))]:
            q = m.copy()
            n.menu_node = self.go(act, q)
            if n.menu_node != ROOT:
                break
        # play on until the disc leaves the title's cell order
        for _ in range(len(plan.items) + 1):
            loc = (VTST, plan.vts, plan.items[i][0])
            c = plan.items[i][1]
            r.elapse(d.cell(loc, c).ms)
            arr = self.advance(self._after_cell(loc, c, r), r)
            i += 1
            if not (i < len(plan.items) and arr == ("cell", (VTST, plan.vts, plan.items[i][0]), plan.items[i][1])):
                break
            if (r.set_a, r.set_s) != (None, None):
                self.note("The disc switches tracks in the middle of a title; the player keeps the viewer's choice.")
                r.set_a = r.set_s = None
        if i < len(plan.items):
            e = next((k for k, x in enumerate(plan.chapters) if x >= i), None)
            if e is not None and plan.chapters[e] != i or e is None:
                self.note(f"The disc stops {self.tname(plan)} between two chapters; the player goes on to the chapter end.")
            if e is not None and e > ch:
                n.end_chapter = e
        n.next = self.node(arr, r)

    @staticmethod
    def tname(plan):
        return f"title {plan.number}" if plan.number else f"an unlisted title (title set {plan.vts}, chain {plan.items[0][0]})"

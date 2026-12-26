"""Raw exploration result -> model.Navigation: drops invisible transitions, merges equivalent nodes, guarantees that the
viewer always gets control, names menus and buttons."""
from __future__ import annotations
from dataclasses import replace

from ..model import NavNode, Navigation
from .disc import VMGM, VTSM
from .explore import MENU_NAMES, ROOT, Explorer, Raw

MIN_VISIBLE_MS = 500


def _edges(n: Raw):
    return [x for x in (n.next, n.menu_node, *n.targets) if x is not None]


def simplify(ex: Explorer, first: int, root: int | None, visible) -> tuple[list[Raw], int, int | None]:
    """visible(segment) -> bool decides whether a menu without buttons is worth showing."""
    nodes = ex.nodes
    if root is None:
        nodes.append(Raw("stop"))
        root_i = len(nodes) - 1
    else:
        root_i = root
    fix = lambda x: root_i if x == ROOT else x
    for n in nodes:
        n.next, n.menu_node, n.targets = fix(n.next), fix(n.menu_node), [fix(t) for t in n.targets]
    first = fix(first)

    # 1. invisible transitions: go straight to what follows, carrying track selections along
    def skip(i):
        n = nodes[i]
        return n.type == "menu" and not n.targets and n.next is not None and n.seg.loop_cell is None and not visible(n.seg)

    clones: dict = {}

    def through(i):
        a, s, seen = None, None, set()
        while skip(i) and i not in seen:
            seen.add(i)
            a, s = nodes[i].set_audio if nodes[i].set_audio is not None else a, \
                nodes[i].set_sub if nodes[i].set_sub is not None else s
            i = nodes[i].next
        n = nodes[i]
        a, s = n.set_audio if n.set_audio is not None else a, n.set_sub if n.set_sub is not None else s
        if (a, s) == (n.set_audio, n.set_sub):
            return i
        if (i, a, s) not in clones:
            nodes.append(replace(n, set_audio=a, set_sub=s, targets=list(n.targets)))
            clones[i, a, s] = len(nodes) - 1
        return clones[i, a, s]
    first, root_i = through(first), through(root_i)
    k = 0
    while k < len(nodes):                          # grows by clones, whose edges are resolved in their turn
        n = nodes[k]
        if not skip(k):
            n.next = None if n.next is None else through(n.next)
            n.menu_node = None if n.menu_node is None else through(n.menu_node)
            n.targets = [through(t) for t in n.targets]
        k += 1

    # 2. every node must lead to one where the viewer has control
    ok = {i for i, n in enumerate(nodes) if n.type != "menu" or n.targets}
    back: dict = {}
    for i, n in enumerate(nodes):
        if n.next is not None:
            back.setdefault(n.next, []).append(i)
    todo = list(ok)
    while todo:
        for j in back.get(todo.pop(), ()):
            if j not in ok:
                ok.add(j)
                todo.append(j)
    if root_i not in ok:                           # the root itself is a dead end: the player's own title list helps
        nodes.append(Raw("stop"))
        ok.add(len(nodes) - 1)
        nodes[root_i].next = len(nodes) - 1
        nodes[root_i].seg = _timed(ex, nodes[root_i].seg)
        ok.add(root_i)
    for i in range(len(nodes)):
        if i not in ok:
            n = nodes[i]
            n.seg = _timed(ex, n.seg)
            back = n.menu_node if n.menu_node in ok else None
            ex.note(f"\"{menu_name(ex, n.seg.loc, [n])}\" has no buttons on the original disc and stays on screen until the "
                    f"Menu button is pressed; here it goes on to the {'menu of that button' if back is not None else 'root menu'}"
                    " by itself after it was shown once.")
            n.next = root_i if back is None else back

    # 3. merge nodes that cannot be told apart (partition refinement)
    def content(n):
        s = n.seg
        return (n.type, s and (s.loc, s.cells, s.buttons_cell, s.still_ms, s.loop_cell), n.title and id(n.title), n.button,
                n.chapter, n.end_chapter, n.set_audio, n.set_sub)
    cls = _number([content(n) for n in nodes])
    while True:
        new = _number([(cls[i], *(None if x is None else cls[x] for x in (n.next, n.menu_node)), *(cls[t] for t in n.targets))
                       for i, n in enumerate(nodes)])
        if max(new) == max(cls):
            break
        cls = new

    # 4. renumber breadth-first from First Play, keep what is reachable
    rep: dict = {}
    for i, c in enumerate(cls):
        rep.setdefault(c, i)
    order, idx = [], {}

    def visit(i):
        c = cls[i]
        if c not in idx:
            idx[c] = len(order)
            order.append(rep[c])
        return idx[c]
    first = visit(first)
    k = 0
    for start in (None, root_i):
        if start is not None:
            root_out = visit(start)
        while k < len(order):
            for x in _edges(nodes[order[k]]):
                visit(x)
            k += 1
    at = lambda x: None if x is None else idx[cls[x]]
    out = [replace(nodes[i], next=at(nodes[i].next), menu_node=at(nodes[i].menu_node),
                   targets=[at(t) for t in nodes[i].targets]) for i in order]
    for i, n in enumerate(out):                    # a menu that times out into itself is a loop
        if n.type == "menu" and n.next == i and not n.seg.still_ms and n.seg.loop_cell is None:
            n.seg, n.next = replace(n.seg, loop_cell=0), None
    return out, first, (root_out if root is not None else None)


def _timed(ex, seg):
    """Shown once, but for at least 5 seconds."""
    ms = sum(ex.d.cell(seg.loc, c).ms for c in seg.cells)
    return replace(seg, still_ms=5000 if seg.still_ms is None else max(seg.still_ms, 5000 - ms), loop_cell=None)


def _number(keys):
    ids: dict = {}
    return [ids.setdefault(k, len(ids)) for k in keys]


def menu_name(ex: Explorer, loc, raws) -> str:
    p = ex.d.pgc(loc)
    kind = p.entry_id & 15 if p.entry_id & 0x80 and loc[0] in (VMGM, VTSM) else 0
    if kind in MENU_NAMES:
        base = MENU_NAMES[kind]
        return base if loc[0] == VMGM or len(ex.d.vts) == 1 else f"{base} (title set {loc[1]})"
    if raws and not any(r.targets for r in raws):
        return f"Clip without buttons {loc[2]}" + ("" if loc[0] == VMGM else f" (title set {loc[1]})")
    return ("Main menu page" if loc[0] == VMGM else f"Title set {loc[1]} menu page") + f" {loc[2]}"


def to_model(ex: Explorer, raws, first, root, menu_ids, title_ids) -> Navigation:
    """menu_ids: segment key -> menu id; title_ids: id(plan) -> title id."""
    nav = Navigation(first, root)
    for n in raws:
        nav.nodes.append(NavNode(n.type, menu_ids[seg_key(n.seg)] if n.seg else "", title_ids[id(n.title)] if n.title else "",
                                 max(n.button, 0), n.chapter, n.end_chapter, n.set_audio, n.set_sub, n.next, n.menu_node,
                                 list(n.targets)))
    nav.notes = ex.notes
    return nav


def seg_key(s):
    return s.loc, s.cells, s.buttons_cell, s.still_ms, s.loop_cell


def describe(nav: Navigation, i: int, menus: dict, titles: dict, src: str = "", tracks=None) -> str:
    """What happens when node i is entered (from menu src), in words. tracks(menu id, 'audio'|'sub', logical) -> name."""
    nodes, n, via = nav.nodes, nav.nodes[i], ""
    pre = []
    if n.set_audio is not None:
        pre.append("audio: " + (tracks(src, "audio", n.set_audio) if tracks else f"track {n.set_audio + 1}"))
    if n.set_sub is not None:
        pre.append("subtitles off" if n.set_sub < 0 else
                   "subtitles: " + (tracks(src, "sub", n.set_sub) if tracks else f"track {n.set_sub + 1}"))
    hops = 0
    while n.type == "menu" and not n.targets and n.next is not None and hops < 20:     # short clip before the target
        via, n, hops = " (after a short clip)", nodes[n.next], hops + 1
    if n.type == "stop":
        what = "Stop"
    elif n.type == "resume":
        what = "Continue the film"
    elif n.type == "play":
        t = titles[n.title]
        what = f"Play {t.name}"
        if len(t.chapters) > 1 and (n.chapter or n.end_chapter is not None):
            what += f" from chapter {n.chapter + 1}" if n.end_chapter is None else \
                f", chapter {n.chapter + 1}" if n.end_chapter == n.chapter + 1 else f", chapters {n.chapter + 1}-{n.end_chapter}"
    else:
        what = "Stay in this menu" if n.menu == src else f"Go to {menus[n.menu].name}"
        if pre and n.menu == src:
            what = ""
    s = ", ".join(pre + ([what] if what else [])) + via
    return s[:1].upper() + s[1:]

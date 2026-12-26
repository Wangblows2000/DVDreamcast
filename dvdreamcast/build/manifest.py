"""PROJECT.DCM (titles, tracks, menus, navigation graph) and MENUS.DCI (menu bitmaps), see player/include/dcfmt.h."""
from __future__ import annotations
import copy, re, struct, unicodedata, zlib
from dataclasses import dataclass, field
from typing import Optional
from ..media import bitmap
from ..model import NavNode, Project
from ..results import Check

MAGIC, VER, NONE = 0x4D435644, (1, 0), 0xFFFFFFFF
KEEP_BUTTON = 0xFFFFFFFE
HEADER = struct.Struct("<IHHIIIHHIIII22I4I")
TITLE = struct.Struct("<10I2B2bI")
PART = struct.Struct("<IIHHI")
CHAPTER = struct.Struct("<II")
TRACK = struct.Struct("<4sI4B")
MENU = struct.Struct("<7I4BI")
BUTTON = struct.Struct("<4h4B4B3I")
NODE = struct.Struct("<BbbB6I")
IMAGE = struct.Struct("<II4h")
TABLES = ("titles", "parts", "chapters", "audio", "subs", "menus", "buttons", "nodes", "targets", "images", "strings")
RECORD = dict(titles=TITLE, parts=PART, chapters=CHAPTER, audio=TRACK, subs=TRACK, menus=MENU, buttons=BUTTON, nodes=NODE,
              targets=struct.Struct("<I"), images=IMAGE)
KIND = {"feature": 0, "extra": 1, "other": 2}
STOP, MENU_NODE, PLAY, RESUME = 0, 1, 2, 3
TRK_COMMENTARY, TRK_FORCED = 1, 2
MENU_LOOP, MENU_END_NEXT = 1, 2
SOURCE_PAL = 1
BTN_AUTO = 1


# ---- facts found while converting; everything else comes from the Project ----
@dataclass
class TitleFacts:
    """A converted title. File names: T<position in the list + 1>_<part>.DCV."""
    id: str
    duration_ms: int
    parts: list[tuple[int, int, int]] = field(default_factory=list)   # (start_ms, end_ms, disc 1-based)
    chapter_ms: list[int] = field(default_factory=list)               # exact, same count as Title.chapters
    audio: list[tuple[int, int]] = field(default_factory=list)        # (AudioTrack.index, output channels), stream order
    subs: list[tuple[int, bool]] = field(default_factory=list)        # (SubTrack.index, has forced events), stream order


@dataclass
class MenuFacts:
    """A converted menu. Images are (x, y, w, h, dci_bitmap) in picture space or None."""
    id: str
    stream: Optional[int] = None                                      # nnn of Mnnn.DCV, None = black
    duration_ms: int = 0                                              # of the stream
    overlay: Optional[tuple] = None
    buttons: list[tuple] = field(default_factory=list)                # (normal, select, action) per button
    loop_ms: int = 0                                                  # where a loop starts again: exact time of a chunk start


MAX_FILE = 3 << 20                                   # player/src/manifest.c refuses a larger PROJECT.DCM


def shown_name(t, count: int) -> str:
    """Title name for the player's list. The analysis only numbers the titles; what kind each one is helps to choose.
    Names from the user stay as they are."""
    name = t.name or f"Title {t.number}"
    what = {"extra": "bonus", "other": "other"}.get(t.kind)
    return f"{name} ({what})" if what and count > 1 and re.fullmatch(r"(Title|Unlisted clip) \d+", name) else name


def text(s: str) -> str:
    """The player's font has Latin-1 only: replace the rest by the closest letters."""
    out = []
    for c in unicodedata.normalize("NFC", s or ""):
        c = {"\u2018": "'", "\u2019": "'", "\u201c": '"', "\u201d": '"', "\u2013": "-", "\u2014": "-", "\u2026": "...",
             "\u0152": "OE", "\u0153": "oe", "\u20ac": "EUR"}.get(c, c)
        if all(ord(x) < 256 for x in c):
            out.append(c if c.isprintable() else " ")
        else:
            d = "".join(x for x in unicodedata.normalize("NFKD", c) if ord(x) < 128 and x.isprintable())
            out.append(d or "?")
    return "".join(out).strip()


def picture_height(aspect: str) -> int:
    return 360 if aspect == "16:9" else 480


def button_name(project: Project, menu_id: str, b: int) -> str:
    m = project.menu(menu_id)
    label = m.buttons[b].label if b < len(m.buttons) else ""
    return f"button {b + 1}" + (f" ({label})" if label else "")


def plan_navigation(project: Project, titles: list[str], menus: list[str], kept_audio: set, kept_subs: set):
    """The navigation graph without the titles / menus / tracks that were left out.
    kept_audio, kept_subs: logical DVD stream numbers that still exist somewhere.
    Returns (nodes, first_play, root, modified). Node numbers of the project stay valid; helpers are appended."""
    nodes = copy.deepcopy(project.nav.nodes)
    n0, modified, copies = len(nodes), [], []
    note = lambda s: modified.append(s) if s not in modified else None
    ok_index = lambda i: i is not None and 0 <= i < n0
    alive = [n.type in ("stop", "resume") or (n.type == "play" and n.title in titles) or (n.type == "menu" and n.menu in menus)
             for n in nodes]
    stop = None

    def stop_node():
        nonlocal stop
        if stop is None:
            stop = len(nodes)
            nodes.append(NavNode("stop"))
        return stop

    def follow(i):
        """First surviving node from i on, along what would have come after the removed ones. None if there is none.
        A removed menu ends the search: its place is taken by the player's title list, not by what the menu did on timeout
        (else the Menu button and the end of the film would start the film again)."""
        seen = set()
        while ok_index(i) and i not in seen:
            if alive[i]:
                return i
            if project.nav.nodes[i].type == "menu":     # (nodes[i] may be cleared already)
                return None
            seen.add(i)
            i = project.nav.nodes[i].next
        return None

    root = follow(project.nav.root)
    first = follow(project.nav.first_play)
    if first is None or (nodes[first].type == "stop" and len(titles) == 1 and not menus):
        # nothing left of the original start: menu, else the only title, else the player's title list
        if root is not None:
            first = root
        elif len(titles) == 1:
            first = len(nodes)
            nodes.append(NavNode("play", title=titles[0]))
        else:
            first = stop_node()
        if n0:
            note("The disc's original start sequence was left out; the disc now begins with "
                 + {"menu": "its menu.", "play": "the film.", "stop": "the player's own title list."}[nodes[first].type])
    elif first != project.nav.first_play:
        note("The disc's original start sequence begins with something that was left out; the disc starts with what follows it.")

    for i in range(n0):
        n = nodes[i]
        if not alive[i]:                      # unreachable now; keep the numbering
            nodes[i] = NavNode("stop")
            continue
        for what, attr, kept in (("audio track", "set_audio", kept_audio), ("subtitle track", "set_sub", kept_subs)):
            v = getattr(n, attr)
            if v is not None and v >= 0 and v not in kept:
                setattr(n, attr, None)
                if n.type == "play" or n.type == "menu":
                    note(f"A menu choice selects {what} {v + 1}, which is not on the disc; the current selection stays.")
        if n.next is not None:
            n.next = follow(n.next)
        if n.menu_node is not None:
            n.menu_node = follow(n.menu_node)
        if n.type != "menu":
            continue
        count, tg = len(project.menu(n.menu).buttons), []
        mname = project.menu(n.menu).name or n.menu
        for b in range(count):
            t = n.targets[b] if b < len(n.targets) else None
            if ok_index(t) and alive[t]:
                tg.append(t)
                continue
            dead = project.nav.nodes[t] if ok_index(t) else None
            back = copy.copy(n)               # the same menu again, with the pressed button selected
            back.button, back.set_audio, back.set_sub = b, None, None
            tg.append(len(nodes))
            copies.append((len(nodes), i))
            nodes.append(back)
            why = ("leads nowhere" if dead is None else "opens a menu that was left out" if dead.type == "menu" else
                   "plays a title that was left out")
            note(f"Menu \"{mname}\": {button_name(project, n.menu, b)} {why}; it now returns to the menu.")
        n.targets = tg
    for c, i in copies:                       # a copy behaves like its original from then on
        nodes[c].targets, nodes[c].next, nodes[c].menu_node = nodes[i].targets, nodes[i].next, nodes[i].menu_node
    return nodes, first, root, modified


class _Strings:
    def __init__(self):
        self.blob, self.at = bytearray(b"\0"), {"": 0}

    def __call__(self, s: str) -> int:
        s = text(s)
        if s not in self.at:
            self.at[s] = len(self.blob)
            self.blob += s.encode("utf-8") + b"\0"
        return self.at[s]


def compile_menus(menus: list[MenuFacts]):
    """MENUS.DCI and the image table. Returns (bytes, image records, {(menu id, 'overlay' | (button, state)): image index})."""
    dci, recs, where, seen, stored = bytearray(), [], {}, {}, {}

    def put(key, img):
        if img is None:
            where[key] = NONE
            return
        x, y, w, h, data = img
        if data not in stored:
            dci.extend(bytes(-len(dci) % 32))
            stored[data] = len(dci)
            dci.extend(data)
        k = (stored[data], x, y)
        if k not in seen:
            seen[k] = len(recs)
            recs.append(IMAGE.pack(stored[data], len(data), x, y, w, h))
        where[key] = seen[k]
    for m in menus:
        put((m.id, "overlay"), m.overlay)
        for b, states in enumerate(m.buttons):
            for s, img in enumerate(states):
                put((m.id, (b, s)), img)
    return bytes(dci), recs, where


def compile_project(project: Project, titles: list[TitleFacts], menus: list[MenuFacts], disc: int = 1, disc_count: int = 1):
    """Returns (PROJECT.DCM bytes, MENUS.DCI bytes, list of navigation changes made)."""
    S = _Strings()
    dci, images, where = compile_menus(menus)
    tab: dict[str, list[bytes]] = {t: [] for t in TABLES}
    tab["images"] = images
    tpos, mpos = {t.id: i for i, t in enumerate(titles)}, {m.id: i for i, m in enumerate(menus)}
    kept_a, kept_s = set(), set()
    pal = False
    for f in titles:
        t = project.title(f.id)
        fa, fs, fc, fp = (len(tab[k]) for k in ("audio", "subs", "chapters", "parts"))
        byidx = {a.index: a for a in t.audio}
        for i, ch in f.audio:
            a = byidx[i]
            kept_a.add(a.logical)
            tab["audio"].append(TRACK.pack(a.lang.encode("ascii", "ignore")[:3], S(a.name or f"Audio {i + 1}"), ch,
                                           min(a.channels, 255), TRK_COMMENTARY * a.commentary, a.logical & 255))
        bysub = {s.index: s for s in t.subs}
        for i, forced in f.subs:
            s = bysub[i]
            kept_s.add(s.logical)
            tab["subs"].append(TRACK.pack(s.lang.encode("ascii", "ignore")[:3], S(s.name or f"Subtitles {i + 1}"), 0, 0,
                                          TRK_COMMENTARY * s.commentary | TRK_FORCED * forced, s.logical & 255))
        for k, ms in enumerate(f.chapter_ms or [0]):
            tab["chapters"].append(CHAPTER.pack(ms, S(t.chapters[k].name if k < len(t.chapters) else "")))
        for p, (a, b, d) in enumerate(f.parts):
            tab["parts"].append(PART.pack(a, b, d, p + 1, 0))
        tab["titles"].append(TITLE.pack(S(shown_name(t, len(titles))), f.duration_ms, fp, len(f.parts), fc,
                                        len(f.chapter_ms or [0]), fa, len(f.audio), fs, len(f.subs), int(t.video.aspect == "16:9"),
                                        KIND.get(t.kind, 2), 0 if f.audio else -1, -1, 0))
        pal |= t.video.standard == "PAL" and (t.kind == "feature" or len(titles) == 1)
    nodes, first, root, modified = plan_navigation(project, list(tpos), list(mpos), kept_a, kept_s)
    for f in menus:
        m = project.menu(f.id)
        fb, H = len(tab["buttons"]), picture_height(m.video.aspect)
        sx, sy = 640 / m.video.width, H / m.video.height
        nb = len(m.buttons)
        for b, bt in enumerate(m.buttons):
            x0, y0 = max(0, round(bt.x0 * sx)), max(0, round(bt.y0 * sy))
            x1, y1 = min(640, round((bt.x1 + 1) * sx)), min(H, round((bt.y1 + 1) * sy))
            nav = [v if 0 <= v < nb else b for v in (bt.up, bt.down, bt.left, bt.right)]
            tab["buttons"].append(BUTTON.pack(x0, y0, max(1, x1 - x0), max(1, y1 - y0), *nav, BTN_AUTO * bt.auto_action, 0, 0, 0,
                                              *(where.get((f.id, (b, s)), NONE) for s in range(3))))
        hold, flags = menu_timing(project, f, nodes)
        tab["menus"].append(MENU.pack(NONE if f.stream is None else f.stream, fb, nb, where[(f.id, "overlay")], hold,
                                      min(f.loop_ms, max(0, f.duration_ms - 1)) if flags & MENU_LOOP else 0,
                                      min(m.buttons_start_ms, max(0, f.duration_ms - 1)), int(m.video.aspect == "16:9"), flags, 0, 0,
                                      S(m.name or "Menu")))
    ref = lambda i: NONE if i is None else i
    lists: dict[tuple, int] = {}                        # equal target lists are stored once
    for n in nodes:
        ft, a, b, c = 0, 0, 0, NONE
        if n.type == "menu":
            ft = lists.setdefault(tuple(n.targets), len(tab["targets"]))
            if ft == len(tab["targets"]):
                tab["targets"] += [struct.pack("<I", t) for t in n.targets]
            a, b = mpos[n.menu], KEEP_BUTTON if n.button < 0 else min(n.button, max(0, len(n.targets) - 1))
        elif n.type == "play":
            a = tpos[n.title]
            chapters = len(titles[a].chapter_ms or [0])
            b = min(max(0, n.chapter), chapters - 1)
            if n.end_chapter is not None and b < n.end_chapter < chapters:
                c = n.end_chapter
        sub = -1 if n.set_sub is None else -2 if n.set_sub < 0 else n.set_sub
        tab["nodes"].append(NODE.pack({"stop": STOP, "menu": MENU_NODE, "play": PLAY, "resume": RESUME}[n.type],
                                      -1 if n.set_audio is None or n.set_audio < 0 else n.set_audio, sub, 0, a, b, c, ref(n.next),
                                      ref(n.menu_node), ft))
    title_str = S(project.disc_title())
    out, tables = bytearray(HEADER.size), []
    for name in TABLES:
        out.extend(bytes(-len(out) % 4))
        blob = bytes(S.blob) if name == "strings" else b"".join(tab[name])
        tables += [len(out), len(blob) if name == "strings" else len(tab[name])]
        out += blob
    out.extend(bytes(-len(out) % 4))
    # same on every disc of this set, different for another selection or split of the same DVD: neither discs nor
    # saved positions (title and track numbers) of two builds can be mixed up
    set_id = zlib.crc32(bytes(out[HEADER.size:]), project.project_id & 0xFFFFFFFF)
    head = lambda crc: HEADER.pack(MAGIC, *VER, len(out), crc, set_id, disc, disc_count, title_str,
                                   first, ref(root), SOURCE_PAL * pal, *tables, 0, 0, 0, 0)
    out[:HEADER.size] = head(0)
    out[:HEADER.size] = head(zlib.crc32(out))
    return bytes(out), dci, modified


def menu_timing(project: Project, f: MenuFacts, nodes) -> tuple[int, int]:
    """(hold_ms, flags) of a menu: what happens when its background has played."""
    m = project.menu(f.id)
    has_next = any(n.type == "menu" and n.menu == m.id and n.next is not None for n in nodes)
    moving = not m.still or m.has_audio
    if m.still_ms is None:                      # waits for the viewer for ever
        return 0, 0
    if m.loops:
        return 0, MENU_LOOP if moving else 0
    if not has_next:
        return 0, 0
    if m.still_ms or not moving:                # timed still: leave after picture time + still time
        return max(1, m.duration_ms + m.still_ms), 0
    return 0, MENU_END_NEXT


# ---- reading and checking ----
def parse(dcm: bytes) -> dict:
    """PROJECT.DCM -> dict of header values and tables (tuples in struct order). ValueError when unusable."""
    if len(dcm) < HEADER.size:
        raise ValueError("manifest too short")
    v = HEADER.unpack_from(dcm)
    keys = ("magic ver_major ver_minor file_size crc32 project_id disc_index disc_count title_str first_play root_node flags").split()
    d = dict(zip(keys, v))
    if d["magic"] != MAGIC or d["ver_major"] != VER[0]:
        raise ValueError("not a DVDreamcast manifest of version 1")
    if d["file_size"] != len(dcm):
        raise ValueError(f"manifest has {len(dcm)} bytes, its header says {d['file_size']}")
    if zlib.crc32(dcm[:12] + bytes(4) + dcm[16:]) != d["crc32"]:
        raise ValueError("manifest checksum is wrong")
    for k, name in enumerate(TABLES):
        off, n = v[12 + 2 * k:14 + 2 * k]
        size = n if name == "strings" else n * RECORD[name].size
        if off % 4 or off < HEADER.size or off + size > len(dcm):
            raise ValueError(f"table {name} lies outside the manifest")
        raw = dcm[off:off + size]
        d[name] = raw if name == "strings" else list(RECORD[name].iter_unpack(raw))
    return d


def string(d: dict, off: int) -> str:
    s = d["strings"]
    e = s.find(b"\0", off)
    if off >= len(s) or e < 0:
        raise ValueError(f"string {off} lies outside the manifest")
    t = s[off:e].decode("utf-8")
    t.encode("latin-1")
    return t


def verify(dcm: bytes, dci: bytes, files=None) -> list[Check]:
    """Check the manifest and the menu bitmaps. files: names on this disc; streams of this disc must be among them."""
    try:
        d = parse(dcm)
    except (ValueError, struct.error) as e:
        return [Check("Manifest structure", False, str(e))]
    bad: list[str] = []
    need = lambda ok, msg: bad.append(msg) if not ok and len(bad) < 20 else None
    n = {k: len(d[k]) for k in TABLES}
    span = lambda first, count, table, who: need(first + count <= n[table], f"{who}: {table} {first}+{count} of {n[table]}")
    node_ref = lambda i, who: need(i == NONE or i < n["nodes"], f"{who}: node {i} does not exist")

    def st(off):
        try:
            string(d, off)
        except ValueError as e:
            need(False, str(e))
    need(len(dcm) <= MAX_FILE, f"the menu structure is too large for the player ({len(dcm) / 1e6:.1f} MB, limit {MAX_FILE / 1e6:.1f}); "
         "leave the DVD menus out")
    st(d["title_str"])
    need(1 <= d["disc_index"] <= d["disc_count"], "disc number")
    need(n["titles"] > 0, "no titles")
    need(d["first_play"] < n["nodes"], "first node does not exist")
    node_ref(d["root_node"], "root")
    names = None if files is None else {str(f).upper() for f in files}
    for i, t in enumerate(d["titles"]):
        who = f"title {i + 1}"
        name, dur, fp, np_, fc, nc, fa, na, fs, ns, aspect, kind, da, ds, _ = t
        st(name)
        for a, b, k in ((fp, np_, "parts"), (fc, nc, "chapters"), (fa, na, "audio"), (fs, ns, "subs")):
            span(a, b, k, who)
        need(np_ > 0 and nc > 0 and na <= 8 and ns <= 32 and aspect < 2 and kind < 3, f"{who}: values")
        need(-1 <= da < na and -1 <= ds < ns, f"{who}: default tracks")
        parts, ch = d["parts"][fp:fp + np_], [c[0] for c in d["chapters"][fc:fc + nc]]
        need(ch[:1] == [0] and ch == sorted(set(ch)) and ch[-1] < max(dur, 1), f"{who}: chapter times")
        need(bool(parts) and parts[0][0] == 0 and parts[-1][1] == dur and all(a[1] == b[0] and a[2] <= b[2] for a, b in zip(parts, parts[1:]))
             and all(p[0] < p[1] and 1 <= p[2] <= d["disc_count"] and p[3] == k + 1 for k, p in enumerate(parts)), f"{who}: parts")
        for p in parts:
            f = f"T{i + 1:03d}_{p[3]:02d}.DCV"
            need(names is None or p[2] != d["disc_index"] or f in names, f"{f} is missing on the disc")
    for c in d["chapters"]:
        st(c[1])
    for t in d["audio"] + d["subs"]:
        st(t[1])
    need(all(t[2] in (1, 2) for t in d["audio"]), "audio channels")
    img_ref = lambda i, who: need(i == NONE or i < n["images"], f"{who}: image {i} does not exist")
    for i, m in enumerate(d["menus"]):
        who = f"menu {i + 1}"
        stream, fb, nb, ov, hold, loop, bstart, aspect, flags, _, _, name = m
        st(name)
        span(fb, nb, "buttons", who)
        img_ref(ov, who)
        need(aspect < 2 and flags in (0, 1, 2) and (loop == 0 or flags == MENU_LOOP), f"{who}: values")
        need(names is None or stream == NONE or f"M{stream:03d}.DCV" in names, f"M{stream:03d}.DCV is missing on the disc")
        for k, b in enumerate(d["buttons"][fb:fb + nb]):
            x, y, w, h = b[:4]
            need(x >= 0 and y >= 0 and w > 0 and h > 0 and x + w <= 640 and y + h <= (360 if aspect else 480), f"{who}: button {k + 1} position")
            need(all(v < nb for v in b[4:8]), f"{who}: button {k + 1} neighbours")
            for v in b[12:15]:
                img_ref(v, who)
    for i, (typ, sa, ss, _, a, b, c, nxt, menu, ft) in enumerate(d["nodes"]):
        who = f"node {i}"
        need(typ <= 3 and sa >= -1 and ss >= -2, f"{who}: values")
        node_ref(nxt, who)
        node_ref(menu, who)
        if typ == MENU_NODE and (a < n["menus"] or need(False, f"{who}: menu {a}")):
            nb = d["menus"][a][2]
            span(ft, nb, "targets", who)
            need(b == KEEP_BUTTON or b < max(nb, 1), f"{who}: button {b}")
        elif typ == PLAY and (a < n["titles"] or need(False, f"{who}: title {a}")):
            nc = d["titles"][a][5]
            need(b < nc and (c == NONE or b < c <= nc), f"{who}: chapters {b}..{c}")
    for t, in d["targets"]:
        need(t < n["nodes"], f"button target {t} does not exist")
    out = [Check("Manifest structure", not bad, "; ".join(bad) or ", ".join(f"{n[k]} {k}" for k in ("titles", "menus", "buttons", "nodes")))]
    bad.clear()
    for i, (off, size, x, y, w, h) in enumerate(d["images"]):
        try:
            need(off + size <= len(dci) and off % 4 == 0, f"image {i} lies outside MENUS.DCI")
            need(bitmap.decode(dci[off:off + size])[0].shape == (h, w), f"image {i}: size differs")
            need(x >= 0 and y >= 0 and x + w <= 640 and y + h <= 480, f"image {i}: position")
        except ValueError as e:
            need(False, f"image {i}: {e}")
    return out + [Check("Menu bitmaps", not bad, "; ".join(bad) or f"{n['images']} bitmaps, {len(dci) // 1024} KB")]

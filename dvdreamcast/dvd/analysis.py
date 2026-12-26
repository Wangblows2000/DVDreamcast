"""analyze(): DVD-Video ISO -> model.Project (docs/ARCHITECTURE.md)."""
from __future__ import annotations
import hashlib
import logging
import os
import struct
import time
import zlib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from ..model import AudioTrack, Button, Cell, Chapter, Menu, Project, Source, SubTrack, Title, VideoInfo
from . import classify, graph, names, probe
from .disc import VMGM, VTST, Disc
from .errors import DvdCancelled, DvdEncrypted, DvdError
from .explore import Explorer
from .iso import SECTOR, Image
from .spu import is_forced, iter_spu_multi

log = logging.getLogger("dvdreamcast")
BASE_ID = {"ac3": 0x80, "dts": 0x88, "lpcm": 0xA0, "mp2": 0xC0}
SUB_SCAN_SECONDS = 6                               # budget for counting subtitle lines when tracks look alike


def video_info(v) -> VideoInfo:
    num, den = (16, 9) if v.wide else (4, 3)
    a, b = num * v.height, den * v.width
    while b:
        a, b = b, a % b
    return VideoInfo("PAL" if v.pal else "NTSC", v.width, v.height, *((25, 1) if v.pal else (30000, 1001)),
                     "16:9" if v.wide else "4:3", num * v.height // a, den * v.width // a,
                     codec="mpeg2video" if v.mpeg2 else "mpeg1video")


def audio_tracks(attrs, control) -> list[AudioTrack]:
    out = []
    for i, a in enumerate(attrs):
        if i < 8 and control[i] & 0x8000:          # logical stream i is available in this PGC
            phys = control[i] >> 8 & 7
            out.append(AudioTrack(len(out), i, BASE_ID[a.codec] + phys, a.codec, a.channels, a.sample_rate, a.lang,
                                  names.audio_name(a.lang, a.code_ext, len(out) + 1), a.code_ext in (3, 4)))
    return out


def sub_tracks(attrs, control, wide) -> list[SubTrack]:
    out, used = [], set()
    for i, a in enumerate(attrs):
        c = control[i]
        if c & 0x80000000:
            sid = 0x20 + (c >> 16 & 31 if wide else c >> 24 & 31)   # full-frame coordinates: the "wide" variant for 16:9
            if sid in used:
                continue
            used.add(sid)
            out.append(SubTrack(len(out), i, sid, a.lang, names.sub_name(a.lang, a.code_ext, len(out) + 1),
                                a.code_ext == 9, a.code_ext == 9, a.code_ext in (13, 14, 15)))
    return out


def sub_aliases(attrs, control, wide) -> dict[int, int]:
    """Logical subtitle streams that show the same data as an earlier one (left out by sub_tracks) -> that one."""
    first, out = {}, {}
    for i, _ in enumerate(attrs):
        if control[i] & 0x80000000:
            j = first.setdefault(control[i] >> (16 if wide else 24) & 31, i)
            if j != i:
                out[i] = j
    return out


def _merge_sub_choices(disc, pr):
    """Menu choices of a left out duplicate select the track that was kept."""
    alias = {}
    for t in pr.titles:
        v = disc.vts[t.vts]
        alias[t.id] = sub_aliases(v.subs, disc.pgc((VTST, t.vts, t.pgcn)).sub_control, v.video.wide)
    vts = {m.id: m.vts for m in pr.menus}
    for n in pr.nav.nodes:
        if n.set_sub is None or n.set_sub < 0:
            continue
        near = [t for t in pr.titles if (t.id == n.title if n.title else not vts.get(n.menu) or t.vts == vts[n.menu])]
        if not any(s.logical == n.set_sub for t in near for s in t.subs):
            n.set_sub = next((a[n.set_sub] for t in near if n.set_sub in (a := alias[t.id])), n.set_sub)


class _CellList:
    """Builds model.Cell lists whose rounded durations add up exactly."""

    def __init__(self):
        self.cells, self.t = [], 0                 # t in 90 kHz

    @property
    def ms(self):
        return round(self.t / 90)

    def add(self, disc, loc, i):
        pc = disc.pgc(loc).cells[i]
        for a, b, d in disc.cell(loc, i).ranges:
            t0 = self.ms
            self.t += d
            self.cells.append(Cell(a, b, self.ms - t0, pc.vob_id, pc.cell_id))


def _title(disc, plan, tid, fallback_no) -> Title:
    v = disc.vts[plan.vts]
    p = disc.pgc((VTST, plan.vts, plan.items[0][0]))
    cl, starts = _CellList(), []
    for g, c in plan.items:
        starts.append(cl.ms)
        cl.add(disc, (VTST, plan.vts, g), c)
    t = Title(tid, plan.number, plan.vts, plan.items[0][0], f"Title {plan.number}" if plan.number else f"Unlisted clip {fallback_no}",
              duration_ms=cl.ms, angles=plan.angles, video=video_info(v.video), cells=cl.cells, palette=list(p.palette))
    t.chapters = [Chapter(i + 1, starts[x], f"Chapter {i + 1}") for i, x in enumerate(plan.chapters)]
    t.audio = audio_tracks(v.audio, p.audio_control)
    t.subs = sub_tracks(v.subs, p.sub_control, v.video.wide)
    t.bytes = sum(c.last_sector - c.first_sector + 1 for c in t.cells) * SECTOR
    if not t.audio and v.audio:                    # sloppy authoring: streams exist but the PGC does not enable any
        t.audio = audio_tracks(v.audio, [0x8000 | i << 8 for i in range(8)])
    return t


def _sample_title(path, cells):
    """(headers, content check) from samples of the video data; opens the file itself to run beside others."""
    with Image(path, find_files=False) as im:
        pieces = probe.sample_title(im, cells, 5 if sum(c.duration_ms for c in cells) >= 120000 else 3)
    s = probe.Sample()
    for d in pieces:
        probe.inspect(d, s)
    return s, probe.idet(pieces)


def _inspect_titles(im, titles, check, progress):
    """Real frame size, scan type and channel counts of every title, each from its own pictures."""
    with ThreadPoolExecutor(min(4, os.cpu_count() or 1)) as pool:
        jobs, runs = {}, []
        for t in titles:                           # the same material twice needs one look
            k = tuple((c.first_sector, c.last_sector) for c in t.cells)
            if k not in jobs:
                jobs[k] = pool.submit(_sample_title, im.path, t.cells)
            runs.append(jobs[k])
        try:
            for i, (t, r) in enumerate(zip(titles, runs)):
                progress(0.5 + 0.25 * i / len(titles), f"Looking at {t.name}")
                while True:
                    check()
                    try:
                        s, idet = r.result(0.3)
                        break
                    except TimeoutError:
                        if r.done():
                            raise
                _apply_sample(t, s, idet)
        except BaseException:
            pool.shutdown(wait=False, cancel_futures=True)
            raise


def _apply_sample(t: Title, s, i):
    v = t.video
    if s.width in (720, 704, 352) and s.height in (576, 480, 288, 240):
        v.width, v.height = s.width, s.height
    if s.fps:
        v.fps_num, v.fps_den = s.fps
        if v.fps_num == 24000:
            v.film_fps = True
    for a in t.audio:
        if a.stream_id in s.ac3:
            a.channels, a.sample_rate = s.ac3[a.stream_id]
    v.scan, film = probe.scan_type(s, i, v.standard == "PAL")
    v.film_fps |= film
    if i and i.crop and v.aspect == "4:3":
        _, h, _, y = i.crop
        v.letterboxed_source = h < 0.84 * v.height and h > 0.5 * v.height and abs(v.height - h - 2 * y) < 0.06 * v.height


def _name_tracks(t: Title, iso, deadline):
    names.distinguish(t.audio, lambda a: names.channels(a.channels) if len({x.channels for x in t.audio if x.lang == a.lang}) > 1 else "")
    counts: dict = {}
    if t.subs and time.monotonic() < deadline:     # full subtitles and "signs only" are often both labelled "English"
        n, by_id = 0, {s.stream_id: s for s in t.subs}
        for sid, _, pkt in iter_spu_multi(iso, t.cells, by_id):
            counts[sid] = counts.get(sid, 0) + 1
            n += 1
            if not by_id[sid].has_forced and is_forced(pkt):
                by_id[sid].has_forced = True
            if n % 16 == 0 and time.monotonic() > deadline:
                counts = {}
                break
    names.distinguish(t.subs, lambda s: f"{counts.get(s.stream_id, 0)} lines" if counts else "")


def _menu(disc, seg, mid, name) -> Menu:
    loc, p, ifo = seg.loc, disc.pgc(seg.loc), disc.ifo(seg.loc)
    va = disc.video(loc)
    title_dom = loc[0] == VTST
    aattr, sattr = (ifo.audio, ifo.subs) if title_dom else (ifo.menu_audio, ifo.menu_subs)
    cl, start = _CellList(), {}
    for c in seg.cells:
        start[c] = cl.ms
        cl.add(disc, loc, c)
    m = Menu(mid, loc[0], loc[1], "" if title_dom else disc.menu_lang(ifo), loc[2], name, video_info(va), cl.cells,
             list(p.palette), cl.ms, still_ms=seg.still_ms, loops=seg.loop_cell is not None)
    m.audio = audio_tracks(aattr, p.audio_control)
    if seg.loop_cell:
        m.loop_start_ms = start[seg.cells[seg.loop_cell]]
    if seg.buttons_cell is not None:
        info = disc.cell(loc, seg.buttons_cell)
        h, n = info.hli, len(info.hli.buttons)
        m.buttons_start_ms = min(start[seg.buttons_cell] + round(info.hli_start / 90), max(cl.ms - 1, 0))
        m.default_button = h.force_select - 1 if 0 < h.force_select <= n else 0
        nib = lambda x: ([x >> s & 15 for s in (16, 20, 24, 28)], [x >> s & 15 for s in (0, 4, 8, 12)])
        for i, b in enumerate(h.buttons):
            to = lambda k: k - 1 if 0 < k <= n else i
            q = Button(b.x0, b.y0, b.x1, b.y1, to(b.up), to(b.down), to(b.left), to(b.right), b.auto)
            if b.coln:
                (q.select_color, q.select_alpha), (q.action_color, q.action_alpha) = map(nib, h.colors[b.coln - 1])
            m.buttons.append(q)
        subs = {s for s, _, _ in iter_spu_multi(disc.im.path, cl.cells[:1] if len(cl.cells) == 1 else cl.cells)} \
            if sum(c.last_sector - c.first_sector for c in cl.cells) < 60000 else set()
        c = next((x for x in p.sub_control if x & 0x80000000), None)
        want = 0x20 + (c >> 16 & 31 if va.wide else c >> 24 & 31) if c is not None else -1
        m.sub_stream_id = want if want in subs or not subs and want >= 0 else min(subs, default=-1)
    return m


def _source(im: Image) -> Source:
    head = im.read(0, 512)
    return Source(im.path, im.size, im.volume_id, hashlib.sha1(head + str(im.size).encode()).hexdigest())


def analyze(iso_path, progress=None, cancel=None) -> Project:
    """Reads the structure of a DVD-Video image. Raises DvdError with a message for the user."""
    try:
        with Image(iso_path) as im:
            return _analyze(im, progress or (lambda f, m: None), cancel)
    except DvdError:
        raise
    except (struct.error, IndexError, ValueError, KeyError, RecursionError, OverflowError) as e:
        log.exception("analysis failed")
        raise DvdError("The DVD structure is damaged in a way this program cannot handle "
                       f"({type(e).__name__}: {e}).") from e


def _analyze(im, progress, cancel) -> Project:
    def check():
        if cancel is not None and cancel.is_set():
            raise DvdCancelled("The analysis was cancelled.")
    progress(0.02, "Reading the disc structure")
    disc = Disc(im)
    pr = Project(source=_source(im))
    pr.project_id = zlib.crc32(pr.source.sha1_head.encode())
    vol = im.volume_id.replace("_", " ").strip()
    generic = vol.upper() in ("", "DVD", "DVDVIDEO", "DVD VIDEO", "CDROM", "UNDEFINED", "NEW", "DVDVOLUME", "UNTITLED")
    pr.name = Path(im.path).stem if generic else vol.title() if vol.isupper() else vol
    progress(0.05, "Checking for copy protection")
    if probe.scrambled(disc):
        pr.source.encrypted = True
        raise DvdEncrypted("This disc image is copy protected (its video data is scrambled with CSS). Protected discs are not "
                           "supported, and this program does not remove copy protection.", pr.source)
    check()
    progress(0.1, "Following the menus")
    ex = Explorer(disc, cancel, lambda f, m: progress(0.1 + 0.3 * f, m))
    first, root = ex.explore()

    # menus without buttons are only worth a node when there is something to see or hear
    probes: dict = {}

    def sample(seg):
        """(cells, has sound, ms) of a menu that has to be decoded to know it, None for the usual still menu."""
        cl = _CellList()
        for c in seg.cells:
            cl.add(disc, seg.loc, c)
        if seg.buttons_cell is not None and cl.ms < 1000:
            return None
        return cl.cells, bool(audio_tracks(disc.ifo(seg.loc).menu_audio, disc.pgc(seg.loc).audio_control)) or seg.loc[0] == VTST, cl.ms

    def look(seg):
        if seg.cells not in (known := probes.setdefault(seg.loc, {})):
            check()
            job = sample(seg)
            known[seg.cells] = (probe.menu(im.path, *job[:2]), job[2]) if job else (probe.MenuProbe(), 0)
        return known[seg.cells]

    def visible(seg):
        if sum(disc.cell(seg.loc, c).ms for c in seg.cells) + (graph.MIN_VISIBLE_MS if seg.still_ms is None else seg.still_ms) \
                < graph.MIN_VISIBLE_MS:
            return False
        p, _ = look(seg)
        return p.audible or not p.black
    progress(0.42, "Simplifying the menus")
    raws, first, root = graph.simplify(ex, first, root, visible)

    plans = sorted(ex.titles, key=lambda t: (t.number == 0, t.number, t.vts, t.items[0][0]))
    top, title_ids, spare = max((t.number for t in plans), default=0), {}, 0
    for t in plans:
        if not t.number:
            spare += 1
        title_ids[id(t)] = f"t{t.number or top + spare:03d}"
        pr.titles.append(_title(disc, t, title_ids[id(t)], spare))
    if not pr.titles:
        raise DvdError("The disc has no playable title.")
    _inspect_titles(im, pr.titles, check, progress)

    segs: dict = {}
    for n in raws:
        if n.type == "menu":
            segs.setdefault(graph.seg_key(n.seg), (n.seg, []))[1].append(n)
    progress(0.75, "Looking at the menus")
    todo = []                                      # discs with dozens of animated menus: decode the samples side by side
    for seg, _ in segs.values():
        if seg.cells not in probes.get(seg.loc, {}) and (job := sample(seg)):
            todo.append((seg, *job))
    if todo:
        with ThreadPoolExecutor(min(4, os.cpu_count() or 1)) as pool:
            runs = [(seg, ms, pool.submit(probe.menu, im.path, cells, has)) for seg, cells, has, ms in todo]
            try:
                for i, (seg, ms, r) in enumerate(runs):
                    check()
                    progress(0.75 + 0.13 * i / len(runs), f"Looking at menu {i + 1} of {len(runs)}")
                    probes.setdefault(seg.loc, {})[seg.cells] = (r.result(), ms)
            except BaseException:
                pool.shutdown(wait=False, cancel_futures=True)
                raise
    menu_ids, taken = {}, {}
    for i, (k, (seg, ns)) in enumerate(segs.items()):
        check()
        progress(0.88 + 0.02 * i / len(segs), "Reading the menu buttons")
        menu_ids[k] = f"m{i + 1:03d}"
        name = graph.menu_name(ex, seg.loc, ns)
        taken[name] = taken.get(name, 0) + 1
        m = _menu(disc, seg, menu_ids[k], name if taken[name] == 1 else f"{name} ({taken[name]})")
        p, _ = look(seg)
        m.still, m.has_audio = p.still, p.audible
        pr.menus.append(m)

    pr.nav = graph.to_model(ex, raws, first, root, menu_ids, title_ids)
    _merge_sub_choices(disc, pr)
    classify.classify(pr.titles, pr.nav)
    progress(0.9, "Naming the tracks")
    deadline = time.monotonic() + SUB_SCAN_SECONDS
    for t in sorted(pr.titles, key=lambda t: t.kind != "feature"):
        check()
        _name_tracks(t, im.path, deadline)
    _labels(pr)
    pr.source.notes = list(dict.fromkeys(disc.notes))
    if any(t.angles > 1 for t in pr.titles):
        pr.nav.notes.append("Only the first camera angle of multi-angle titles is used.")
    if probe.ffmpeg() is None:
        pr.source.notes.append("ffmpeg was not found: interlacing and menu motion are judged from the disc's flags only.")
    pr.default_choices()
    progress(1.0, "Analysis finished")
    return pr


def _labels(pr: Project):
    menus, titles = {m.id: m for m in pr.menus}, {t.id: t for t in pr.titles}

    def tracks(mid, kind, logical):
        vts = menus[mid].vts if mid in menus else 0
        ts = sorted(pr.titles, key=lambda t: (t.vts != vts if vts else 0, t.kind != "feature"))
        for t in ts[:1]:
            for x in (t.audio if kind == "audio" else t.subs):
                if x.logical == logical:
                    return x.name
        return f"track {logical + 1}"
    for n in pr.nav.nodes:
        if n.type == "menu":
            for b, t in zip(menus[n.menu].buttons, n.targets):
                b.label = b.label or graph.describe(pr.nav, t, menus, titles, n.menu, tracks)

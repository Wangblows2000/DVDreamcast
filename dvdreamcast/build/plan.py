"""Bit budget: picture size, bitrates, audio rate and the distribution on discs, with every compromise as a sentence."""
from __future__ import annotations
import math
from dataclasses import dataclass, field, replace
from fractions import Fraction
import numpy as np
from ..image import capacity
from ..media import adpcm, encset, video
from ..model import Project, Title
from ..results import Estimate, MediaPlan
from . import BuildError

SECTOR = 2048
CHUNK_S = 0.5
RESERVE = 1 << 20                    # manifest, menu bitmaps, directory
PLAYER_GUESS = 1 << 20               # until the player file is looked at
SUB_KBPS = 40                        # typical, measured; the build uses the real size
MARGIN = 0.985                       # the encoder meets its target within about 1 %
ABS_MIN_BPP = 0.05
# profile: steps of (picture scale, highest audio rate, bits per pixel below which the picture suffers)
LADDER = {"quality": [(1.0, 44100, None)],
          "balanced": [(1.0, 44100, 0.17), (1.0, 32000, 0.17)],
          "content": [(1.0, 44100, 0.17), (1.0, 32000, 0.15), (0.75, 32000, 0.15), (0.75, 22050, 0.14), (0.6, 22050, 0.13)]}
LAST_RESORT = [(0.75, 22050, 0.10), (0.6, 22050, ABS_MIN_BPP)]      # only when one disc is demanded


@dataclass
class Item:
    """What the planner knows about one title."""
    title: Title
    fps: Fraction
    frames: int
    channels: list[int]                             # output channels per kept audio track
    sub_bytes: int | None = None                    # real subtitle bytes in the stream, None = guess
    subs: int = 0
    cuts: list[int] = field(default_factory=list)   # chapter start frames
    max_size: tuple[int, int] = (512, 384)

    @property
    def seconds(self) -> float:
        return float(self.frames / self.fps)

    def fixed_bytes(self, rate: int) -> int:
        """Everything in the stream but the video."""
        chunks = self.seconds / CHUNK_S + 1
        a = sum(self.channels) * adpcm.BLOCK * (self.seconds * rate / adpcm.SAMPLES + 1)
        s = self.sub_bytes if self.sub_bytes is not None else self.subs * SUB_KBPS * 125 * self.seconds
        return int(a + s + chunks * (400 + 16 * CHUNK_S * float(self.fps) + 48 * len(self.channels) + 1100))


@dataclass
class Disc:
    free: int
    parts: list = field(default_factory=list)       # (title index, first chunk, end chunk)


@dataclass
class Plan:
    sizes: list[tuple[int, int]]
    kbps: list[int]
    rate: int
    discs: int
    q: float
    step: int
    parts: list                                     # per title: [(first chunk, end chunk, disc 1-based)]
    used: list[int]
    fits: bool = True


def pack(chunks: list[np.ndarray], chapter: list[np.ndarray], room: int, max_discs: int = 99):
    """Distribute titles on discs. chunks: bytes per chunk; chapter: True where a chunk begins a chapter; room: bytes per disc.
    Titles that fit on one disc stay whole; longer ones are cut at chapters, filling the discs in order.
    Returns (parts per title, used bytes per disc, cuts that had to fall inside a chapter) or None."""
    cum = [np.concatenate([[0], np.cumsum(c)]) for c in chunks]
    discs: list[Disc] = []
    inside = 0

    def disc(i):
        while len(discs) <= i:
            discs.append(Disc(room))
        return discs[i]
    order = sorted(range(len(chunks)), key=lambda i: cum[i][-1] <= room)        # split ones first, else project order
    for t in order:
        c, n = cum[t], len(chunks[t])
        if c[-1] <= room:
            d = next((k for k in range(len(discs)) if discs[k].free >= c[-1]), len(discs))
            disc(d).parts.append((t, 0, n))
            discs[d].free -= int(c[-1])
            continue
        p, d = 0, 0
        while p < n:
            if d >= max_discs:
                return None
            f = disc(d).free
            j = int(np.searchsorted(c, c[p] + f, "right")) - 1                  # chunks p..j-1 fit
            if j < n:
                at = np.flatnonzero(chapter[t][p + 1:j + 1])
                if len(at):
                    j = p + 1 + int(at[-1])
                elif f < room:                                                 # try a fresh disc first
                    j = p
                elif j <= p:
                    return None
                else:
                    inside += 1
            if j > p:
                disc(d).parts.append((t, p, j))
                discs[d].free -= int(c[j] - c[p])
                p = j
            d += 1
    if len(discs) > max_discs:
        return None
    parts: list = [[] for _ in chunks]
    for k, x in enumerate(discs):
        for t, a, b in x.parts:
            parts[t].append((a, b, k + 1))
    return [sorted(p) for p in parts], [room - x.free for x in discs], inside


def scaled_size(size, f: float) -> tuple[int, int]:
    return tuple(max(96, int(v * f + 8) // 16 * 16) for v in size)


def title_size(project: Project, t: Title) -> tuple[int, int]:
    """Largest sensible picture size: what the player decodes, not more than the source has, or the user's wish."""
    b, fps = project.build, output_fps(project, t.video)[0]
    w, h, *_ = encset.best(fps, t.video.aspect, b.profile)
    if b.video_width or b.video_height:
        w, h = b.video_width or w, b.video_height or h
        return encset.fit_size(w, h, fps, t.video.aspect)
    return min(w, max(t.video.width // 16 * 16, 96)), min(h, max(t.video.height // 16 * 16, 96))


def solve(project: Project, items: list[Item], overhead: int, margin: float = MARGIN) -> Plan:
    """Best plan within the profile. overhead: bytes on every disc besides the titles."""
    b = project.build
    room = capacity(b.output, b.cdr_minutes) - overhead
    ladder = LADDER.get(b.profile, LADDER["balanced"])
    max_discs = 99 if b.allow_multi_disc else 1

    def attempt(step, discs, floor):
        f, rate, _ = ladder_all[step]
        rate = b.audio_rate or rate
        sizes = [it.max_size if b.video_width or b.video_height else scaled_size(it.max_size, f) for it in items]
        prof = "quality" if b.video_kbps else b.profile
        px = [s[0] * s[1] * float(it.fps) / 1000 for s, it in zip(sizes, items)]
        fixed = [it.fixed_bytes(rate) for it in items]
        top = [encset.max_kbps(s, it.fps, it.title.video.aspect, prof, sum(it.channels) * rate * 512 * 8 / 1017 / 1000) for s, it in zip(sizes, items)]

        def at(q):
            k = [int(min(max(b.video_kbps, 100), t) if b.video_kbps else min(max(q * p, 100), t)) for p, t in zip(px, top)]
            ch, ck = [], []
            for it, v, fx in zip(items, k, fixed):
                n = max(1, round(it.seconds / CHUNK_S))
                ch.append(np.full(n, (v * 125 * it.seconds + fx) / n / margin))
                c = np.zeros(n, bool)
                c[[min(n - 1, round(x / it.frames * n)) for x in it.cuts]] = True
                ck.append(c)
            r = pack(ch, ck, room, discs)
            return r and Plan(sizes, k, rate, len(r[1]), q, step, r[0], r[1])
        hi = max(t / p for t, p in zip(top, px))
        best = at(hi)
        if best or floor is None or b.video_kbps:
            return best
        if at(floor) is None:
            return None
        lo = floor
        for _ in range(12):
            mid = (lo + hi) / 2
            r = at(mid)
            lo, hi, best = (mid, hi, r) if r else (lo, mid, best)
        return best or at(lo)

    ladder_all = ladder
    if room <= 0:
        raise BuildError("The menus alone are larger than a disc. Leave out the menus" + (" or choose GDI output." if b.output == "cdi" else "."))
    if not items:
        raise BuildError("No title is selected. Choose at least one title.")
    tries = [(d, s) for d in ([1, *range(2, max_discs + 1)]) for s in range(len(ladder))]
    # lower bound of discs: skip hopeless rounds
    for d, s in tries:
        p = attempt(s, d, ladder[s][2])
        if p:
            return p
        if d >= 98:
            break
    if not b.allow_multi_disc:
        ladder_all = ladder + [x for x in LADDER["content"] if x not in ladder] + LAST_RESORT
        for s in range(len(ladder), len(ladder_all)):
            p = attempt(s, 1, ladder_all[s][2])
            if p:
                return p
    it = items[0]
    return Plan([it.max_size] * len(items), [100] * len(items), 22050, 0, 0, 0, [[] for _ in items], [], fits=False)


def included(project: Project) -> list[Title]:
    return [t for t in project.titles if (c := project.build.titles.get(t.id)) is None or c.include]


def kept(project: Project, t: Title) -> tuple[list[int], list[int]]:
    """(audio, subtitle) track indices that stay, in the user's order; tracks beyond the player's limits are cut."""
    c = project.build.titles.get(t.id)
    if c is None:
        return [a.index for a in t.audio][:8], [s.index for s in t.subs][:32]
    a, s = {x.index for x in t.audio}, {x.index for x in t.subs}
    return [i for i in dict.fromkeys(c.audio) if i in a][:8], [i for i in dict.fromkeys(c.subs) if i in s][:32]


def used_menus(project: Project) -> list:
    """Menus that are kept: all that the navigation can reach."""
    if not project.build.include_menus:
        return []
    ref = {n.menu for n in project.nav.nodes if n.type == "menu"}
    return [m for m in project.menus if m.id in ref]


def source_fps(v) -> Fraction:
    return Fraction(v.fps_num, v.fps_den) if v.fps_num and v.fps_den else Fraction(25)


def output_fps(project: Project, v) -> tuple[Fraction, str, str | None]:
    """(frame rate, method, sentence) planned from the analysis; the build decides soft/hard pulldown from the pictures."""
    _, fps, name, why = video.field_filters(v.scan, v.film_fps, source_fps(v), {"repeat": 0, "progressive": 0}, project.build.deinterlace)
    return fps, name, why


def menu_plan(project: Project, m) -> tuple[tuple[int, int], Fraction, int, int]:
    """(size, frame rate, kbit/s, bytes) of a menu background. Stills are one picture in full size."""
    if not m.cells:
        return (0, 0), encset.STILL_FPS, 0, 0
    s = max(m.duration_ms, 0) / 1000
    audio = 0
    if m.has_audio and m.audio:
        audio = (1 if m.audio[0].channels == 1 else 2) * 512 * 44100 / 1017
    if m.still:
        return (640, 480), encset.STILL_FPS, 0, int((300_000 if audio else 160_000) + s * (audio + 9000 * bool(audio)))
    fps = output_fps(project, m.video)[0]
    size = encset.best(fps, m.video.aspect, project.build.profile)[:2]
    top = encset.max_kbps(size, fps, m.video.aspect, project.build.profile, audio * 8 / 1000)
    # moving menus of all kinds together get at most an eighth of the disc: they are repeated on every disc
    moving = sum(x.duration_ms for x in used_menus(project) if not x.still) / 1000
    share = capacity(project.build.output, project.build.cdr_minutes) / 8 * 8 / 1000 / max(moving, 1) - audio * 8 / 1000
    k = int(min(top, max(share, 0.12 * size[0] * size[1] * float(fps) / 1000)))
    return size, fps, k, int(s * (k * 125 + audio + 4000))


def removed_sentences(project: Project) -> list[str]:
    from ..report import track_label
    out, inc = [], included(project)
    for t in project.titles:
        if t not in inc:
            out.append(f"Title \"{t.name}\" was left out by your selection.")
            continue
        a, s = kept(project, t)
        c = project.build.titles.get(t.id)
        wish = [x.index for x in t.audio] if c is None else c.audio
        for x, keep, what in [(x, a, "Audio track") for x in t.audio] + [(x, s, "Subtitle track") for x in t.subs]:
            if x.index not in keep:
                why = "was left out: a title has room for 8." if what[0] == "A" and x.index in wish else "was left out by your selection."
                out.append(f"{t.name}: {what.lower()} {x.index + 1} ({track_label(x)}) {why}")
    if not project.build.include_menus and project.menus:
        out.append("The DVD menus were left out by your selection; the player's own title list is used.")
    return out


def sentences(project: Project, items: list[Item], p: Plan) -> list[str]:
    """What the plan changes against the best possible, and why."""
    b, out = project.build, []
    disc = "disc" if b.output == "gdi" else f"{b.cdr_minutes}-minute CD-R"
    if p.discs > 1:
        out.append(f"The content needs {p.discs} discs. Menus are on every disc; the player asks for the right disc.")
    f = p.sizes[0][0] / items[0].max_size[0]
    if f < 0.99:
        out.append(f"Picture size reduced to {p.sizes[0][0]}x{p.sizes[0][1]} so that everything fits on "
                   + (f"one {disc}." if p.discs == 1 else f"{p.discs} discs."))
    if p.rate < 44100 and any(i.channels for i in items):
        out.append(f"Sound sampled at {p.rate / 1000:g} kHz " + ("as chosen by you." if b.audio_rate else
                   "instead of 44.1 kHz to leave more room for the picture."))
    low = [(it, k) for it, k, s in zip(items, p.kbps, p.sizes)
           if k < 0.97 * encset.max_kbps(s, it.fps, it.title.video.aspect, b.profile, sum(it.channels) * p.rate * 4.03 / 1000)]
    if low and not b.video_kbps:
        names = "all titles" if len(low) == len(items) else ", ".join(f"\"{it.title.name}\"" for it, _ in low)
        lo, hi = min(k for _, k in low), max(k for _, k in low)
        out.append(f"Picture bitrate of {names} lowered to {lo if lo == hi else f'{lo} to {hi}'} kbit/s so that everything fits.")
    if b.video_kbps and max(p.kbps) < b.video_kbps:
        out.append(f"The chosen picture bitrate of {b.video_kbps} kbit/s is more than the console can play; {max(p.kbps)} kbit/s is used.")
    wish = [items[0].max_size[0] if b.video_width else 0, items[0].max_size[1] if b.video_height else 0]
    if (b.video_width or 0) // 16 * 16 > wish[0] or (b.video_height or 0) // 16 * 16 > wish[1]:
        out.append(f"The chosen picture size is more than the console can play; {items[0].max_size[0]}x{items[0].max_size[1]} is used.")
    for it in items:
        t = it.title
        a, _ = kept(project, t)
        for x in t.audio:
            if x.index in a and x.channels > 2:
                out.append(f"{t.name}: audio track {x.index + 1} is mixed from {x.channels} channels down to stereo.")
        if t.angles > 1:
            out.append(f"{t.name}: has {t.angles} camera angles; only the first one is converted.")
        c = b.titles.get(t.id)
        if (len(t.audio) if c is None else len(c.audio)) > 8:
            out.append(f"{t.name}: only 8 audio tracks fit into a title; the others are left out.")
    return out


def method_sentences(project: Project, items) -> list[str]:
    seen = []
    for it in items:
        why = output_fps(project, it.title.video)[2]
        if why:
            seen.append(f"{it.title.name}: {why[0].lower() + why[1:]}")
    return seen


def media_plans(project: Project, items: list[Item], p: Plan) -> list[MediaPlan]:
    out = []
    for i, it in enumerate(items):
        v = it.title.video
        a = sum(it.channels) * p.rate * 512 * 8 / 1017 / 1000
        out.append(MediaPlan(it.title.id, it.title.name, *p.sizes[i], it.fps.numerator, it.fps.denominator, p.kbps[i],
                             p.rate if it.channels else 0, round(a), output_fps(project, v)[1], v.aspect == "16:9",
                             round(it.seconds * 1000), int(p.kbps[i] * 125 * it.seconds + it.fixed_bytes(p.rate)),
                             sorted({d for *_, d in p.parts[i]})))
    return out


def menu_overhead(project: Project) -> tuple[list[MediaPlan], int]:
    plans, total = [], 0
    for m in used_menus(project):
        size, fps, k, n = menu_plan(project, m)
        total += n + SECTOR * 4
        au = m.has_audio and bool(m.audio)
        plans.append(MediaPlan(m.id, m.name or m.id, *size, fps.numerator, fps.denominator, k, 44100 if au else 0, 355 if au else 0,
                               "none", m.video.aspect == "16:9", m.duration_ms, n))
    return plans, total


def player_file():
    from pathlib import Path
    return Path(__file__).resolve().parents[1] / "data" / "player.bin"


def player_size() -> int:
    f = player_file()
    return f.stat().st_size if f.is_file() else PLAYER_GUESS


def seconds_needed(project: Project, items, total: int) -> float:
    """Rough working time, from measurements on an 8-core PC (two-pass encode about 160 pictures per second)."""
    import os
    speed = 160 * min(1.0, (os.cpu_count() or 4) / 8)
    s = sum(it.frames for it in items) / speed + sum(it.seconds * len(it.channels) for it in items) / 35
    return s + sum(it.title.bytes for it in items) / 2e8 + total * 4 / 3e8 + 2 * len(used_menus(project)) + 5


def estimate(project: Project) -> Estimate:
    b = project.build
    cap = capacity(b.output, b.cdr_minutes)
    e = Estimate(b.output, cap, removed=removed_sentences(project))
    items = []
    for t in included(project):
        a, s = kept(project, t)
        fps = output_fps(project, t.video)[0]
        chs = {x.index: 1 if x.channels == 1 else 2 for x in t.audio}
        items.append(Item(t, fps, max(1, round(t.duration_ms / 1000 * fps)), [chs[i] for i in a], None, len(s),
                          [round(c.start_ms / 1000 * fps) for c in t.chapters], title_size(project, t)))
    if not items:
        e.fits, e.discs = False, 0
        e.warnings.append("No title is selected. Choose at least one title.")
        return e
    mplans, mbytes = menu_overhead(project)
    over = mbytes + RESERVE + player_size()
    try:
        p = solve(project, items, over)
    except BuildError as x:
        e.fits = False
        e.warnings.append(str(x))
        return e
    e.fits = p.fits
    if not p.fits:
        e.warnings.append("The selection does not fit on one disc even at the lowest quality. Allow several discs, or leave out "
                          "titles or audio tracks.")
        e.discs = 1
        return e
    e.discs, e.disc_bytes = p.discs, [int(u * MARGIN + over) for u in p.used]
    e.total_bytes = sum(e.disc_bytes)
    e.plans = media_plans(project, items, p)
    for m in mplans:
        m.discs = list(range(1, p.discs + 1))
    e.plans += mplans
    e.compromises = sentences(project, items, p) + method_sentences(project, items)
    for t in (i.title for i in items):
        if t.video.standard == "PAL" and t.kind == "feature":
            e.warnings.append(f"{t.name} runs at 25 pictures per second (PAL). It looks smoothest when the TV accepts 50 Hz.")
        for x in t.audio:
            if x.codec not in ("ac3", "mp2", "lpcm", "dts"):
                e.warnings.append(f"{t.name}: audio track {x.index + 1} uses an unknown format ({x.codec}) and may fail.")
    e.seconds_estimate = seconds_needed(project, items, e.total_bytes)
    return e

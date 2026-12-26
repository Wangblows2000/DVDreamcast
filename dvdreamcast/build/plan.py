"""Bit budget: picture size, bitrates, audio rate and the distribution on discs, with every compromise as a sentence."""
from __future__ import annotations
import functools, math
from dataclasses import dataclass, field, replace
from fractions import Fraction
import numpy as np
from .. import image
from ..image import capacity
from ..media import adpcm, encset, picture, video
from ..model import Project, Title
from ..results import Estimate, MediaPlan
from . import BuildError

SECTOR = 2048
CHUNK_S = 0.5
RESERVE = 1 << 20                    # manifest, menu bitmaps, directory
PLAYER_GUESS = 1 << 20               # until the player file is looked at
SUB_KBPS = 40                        # typical, measured; the build uses the real size
# Share of a disc that is planned. Two-pass encodes of whole titles met their rate within 0.1 %, short ones within about 1 %.
# A small overflow is repaired by the engine, but costs a second encode with at least 3 % less: a thinner margin gains nothing.
MARGIN = 0.99
MENU_SLACK = 1.03                    # moving menus are short: 60 s clips came out up to 1.7 % too large
MENU_BPP, MENU_WIDTH = 0.12, 448     # moving menus get at least this ...
MENU_LESS = (0.10, 0.085, 0.07, 0.06)       # ... or this, when they would otherwise look better than the titles
BELOW = 0.93                         # an encode with less than this share of its bitrate could not use it
FULL = 0.97                          # a disc with less content than this gets an explanation
MAX_DISCS = min(9, getattr(image, "MAX_DISCS", 9))       # the boot sector (image/ipbin.py) has one digit for it
MODERATE = {"quality": 0.37, "balanced": 0.33, "content": 0.25}     # bits per pixel at which to stop when the disc need not be filled
MIN_KBPS = 120                       # lowest picture bitrate of a title
SMALLEST = 0.4                       # narrowest picture as a share of the largest one
# Sound rates to choose from, and how much better (points of picture.score) the picture must get for a lower one. Measured
# on three DVDs: what lies above 16 kHz is 38 to 59 dB below the whole sound, above 11 kHz 23 to 37 dB. So 32 kHz costs nearly
# nothing (and saves 97 kbit/s per stereo track), 22.05 kHz makes music and hissing sounds duller.
RATES = (44100, 32000, 22050)
SOUND_COST = (0, 0.5, 7)
SOUND_COST_CONTENT = (0, 0.3, 3)     # maximum content: the sound gives way earlier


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
    most: int | None = None                         # kbit/s, when an encode has shown that the pictures cannot use more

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
class Plan:
    sizes: list[tuple[int, int]]
    kbps: list[int]
    rate: int
    discs: int
    q: float                                        # lowest bits per pixel of a title
    step: int
    parts: list                                     # per title: [(first chunk, end chunk, disc 1-based)]
    used: list[int]                                 # planned bytes of titles per disc
    fits: bool = True
    top: list[int] = field(default_factory=list)    # most the console plays, per title
    over: int = 0                                   # bytes on every disc besides the titles
    score: float = 0                                # picture.score of the poorest title
    one: float | None = None                        # the same if everything were on one disc; None: impossible


def _distribute(cum, chapter, order, whole, room: int, max_discs: int):
    """One round of pack(): (parts per disc, used bytes, cuts inside a chapter) or None."""
    parts, free, inside = [], [], 0

    def need(i):
        while len(free) <= i:
            free.append(room)
            parts.append([])
    for t in order:
        c, n = cum[t], len(cum[t]) - 1
        if whole[t]:
            d = next((k for k in range(len(free)) if free[k] >= c[-1]), len(free))
            if d >= max_discs or c[-1] > room:
                return None
            need(d)
            parts[d].append((t, 0, n))
            free[d] -= int(c[-1])
            continue
        p, d = 0, 0
        while p < n:
            if d >= max_discs:
                return None
            need(d)
            f = free[d]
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
                parts[d].append((t, p, j))
                free[d] -= int(c[j] - c[p])
                p = j
            d += 1
    return parts, [room - x for x in free], inside


def pack(chunks: list[np.ndarray], chapter: list[np.ndarray], room: int, max_discs: int = MAX_DISCS, even: bool = True):
    """Distribute titles on discs. chunks: bytes per chunk; chapter: True where a chunk begins a chapter; room: bytes per disc.
    Titles that fit on one disc stay whole; longer ones are cut at chapters. As few discs as possible, filled evenly.
    Returns (parts per title, used bytes per disc, cuts that had to fall inside a chapter) or None."""
    cum = [np.concatenate([[0], np.cumsum(c)]) for c in chunks]
    whole = [c[-1] <= room for c in cum]
    order = sorted(range(len(cum)), key=lambda i: whole[i])                     # split ones first, else project order
    r = _distribute(cum, chapter, order, whole, room, max_discs)
    least = -(-sum(int(c[-1]) for c in cum) // max(room, 1))
    if r is None or len(r[1]) > least:                                          # large ones first often need less space
        big = sorted(order, key=lambda i: (whole[i], -cum[i][-1]))
        r2 = _distribute(cum, chapter, big, whole, room, len(r[1]) - 1 if r else max_discs)
        r, order = (r2, big) if r2 else (r, order)
    if r is None:
        return None
    if even and len(r[1]) > 1:                                                  # smallest disc that still does it
        n = len(r[1])
        lo, hi = max([sum(r[1]) // n] + [int(c[-1]) for c, w in zip(cum, whole) if w]), room
        for _ in range(14):
            mid = (lo + hi) // 2
            x = _distribute(cum, chapter, order, whole, mid, n)
            if x and x[2] <= r[2]:
                r, hi = x, mid
            else:
                lo = mid
    parts: list = [[] for _ in chunks]
    for k, x in enumerate(r[0]):
        for t, a, b in x:
            parts[t].append((a, b, k + 1))
    return [sorted(p) for p in parts], r[1], r[2]


def scaled_size(size, f: float) -> tuple[int, int]:
    return tuple(max(96, int(v * f + 8) // 16 * 16) for v in size)


def limit_profile(b) -> str:
    """Whose limits count: always what the console can play. The profile decides how many discs there are and what is given up first."""
    return "quality"


def title_size(project: Project, t: Title) -> tuple[int, int]:
    """Largest sensible picture size: what the player decodes, not more than the source has, or the user's wish."""
    b, fps = project.build, output_fps(project, t.video)[0]
    w, h, *_ = encset.best(fps, t.video.aspect, limit_profile(b))
    if b.video_width or b.video_height:
        w, h = b.video_width or w, b.video_height or h
        return encset.fit_size(w, h, fps, t.video.aspect)
    return min(w, max(t.video.width // 16 * 16, 96)), min(h, max(t.video.height // 16 * 16, 96))


def max_discs(b) -> int:
    """Only maximum quality may divide the content between discs, the other profiles always give one (user's rule, 26 Dec)."""
    return MAX_DISCS if b.profile == "quality" and b.allow_multi_disc else 1


def candidate_sizes(size) -> list[tuple[int, int]]:
    """Picture sizes to choose from: the largest one and smaller ones of the same shape."""
    w, h = size
    out = [(w, h)]
    for x in range(w - 16, max(96, int(w * SMALLEST)) - 1, -16):
        s = (x, max(96, int(h * x / w + 8) // 16 * 16))
        if s[1] < out[-1][1]:                                    # one width per height
            out.append(s)
    return out


@functools.lru_cache(500)
def _curve(size, only: bool, fps: Fraction, aspect: str, source: int, sound_kbps: float, cap: int | None, profile: str):
    """What a title can look like: (bitrates, the best score at each, the picture size that gives it). only: just this size."""
    choice = [size] if only else candidate_sizes(size)
    limit = [encset.max_kbps(s, fps, aspect, profile, sound_kbps) for s in choice]
    top = max(limit) if cap is None else min(max(limit), max(1, cap))
    grid = np.geomspace(min(MIN_KBPS, top), top, 60)
    grid[-1] = top
    scores = np.array([np.where(grid <= m + 0.5, picture.score(s, grid, fps, aspect, source), -1) for s, m in zip(choice, limit)])
    return grid, np.maximum.accumulate(scores.max(0)) + np.arange(60) * 1e-6, [choice[k] for k in scores.argmax(0)]


class _Step:
    """One sound rate: how good each title can look at which bitrate, and what fits. All titles get the same quality
    (picture.score), each in the picture size that looks best at its bitrate."""

    def __init__(self, project: Project, items: list[Item], room: int, margin: float, number: int, sizes=None):
        self.b, self.items, self.room, self.margin, self.number = project.build, items, room, margin, number
        b = self.b
        self.rate = b.audio_rate or RATES[number]
        self.fixed = [it.fixed_bytes(self.rate) for it in items]
        self.top, self.curves, self.chapters = [], [], []
        for i, it in enumerate(items):
            v, own = it.title.video, bool(b.video_width or b.video_height)
            cap = it.most
            if b.video_kbps:
                cap = min(cap or b.video_kbps, max(MIN_KBPS, b.video_kbps))
            elif not b.fill_disc:
                cap = min(cap or 1 << 20, max(MIN_KBPS, int(MODERATE.get(b.profile, 0.33) * it.max_size[0] * it.max_size[1] * float(it.fps) / 1000)))
            self.curves.append(_curve(sizes[i] if sizes else it.max_size, bool(sizes) or own, it.fps, v.aspect, v.width * v.height,
                                      sum(it.channels) * self.rate * 512 * 8 / 1017 / 1000, cap, limit_profile(b)))
            self.top.append(int(self.curves[-1][0][-1]))
            n = max(1, round(it.seconds / CHUNK_S))
            c = np.zeros(n, bool)
            c[[min(n - 1, round(x / it.frames * n)) for x in it.cuts]] = True
            self.chapters.append(c)

    def rates(self, level: float) -> list[int]:
        """The bitrates that give all titles this quality, within the limits."""
        return [min(t, int(np.interp(level, s, g))) for t, (g, s, _) in zip(self.top, self.curves)]

    def pack(self, kbps, discs: int, even: bool = False):
        size = [(v * 125 * it.seconds + fx) / self.margin for it, v, fx in zip(self.items, kbps, self.fixed)]
        if sum(size) > discs * self.room:
            return None
        if discs == 1:                                           # rounded up, one after the other
            total = sum(int(x) + 1 for x in size)
            return ([[(0, len(c), 1)] for c in self.chapters], [total], 0) if total <= self.room else None
        return pack([np.full(len(c), x / len(c)) for x, c in zip(size, self.chapters)], self.chapters, self.room, discs, even)

    def most(self, f, lo: float, hi: float, discs: int, rounds: int = 12) -> float:
        """Largest x with f(x) kbit/s on the discs; lo is known to fit."""
        for _ in range(rounds):
            mid = (lo + hi) / 2
            lo, hi = (mid, hi) if self.pack(f(mid), discs) else (lo, mid)
        return lo

    def solve(self, discs: int) -> Plan | None:
        lo, hi = min(s[0] for _, s, _ in self.curves), max(s[-1] for _, s, _ in self.curves)
        k = self.rates(hi)
        if not self.pack(k, discs):
            if not self.pack(self.rates(lo), discs):
                return None
            k = self.rates(self.most(self.rates, lo, hi, discs))
            if self.b.fill_disc:
                k = self.top_up(k, discs)
        parts, used, _ = self.pack(k, discs, True)
        sizes = [z[min(len(g) - 1, int(np.searchsorted(g, v, "right")) - (v < g[-1]))] for v, (g, _, z) in zip(k, self.curves)]
        px = [w * h * float(it.fps) / 1000 for (w, h), it in zip(sizes, self.items)]
        return Plan(sizes, k, self.rate, len(used), min(v / p for v, p in zip(k, px)), self.number, parts,
                    [int(u * self.margin) for u in used], top=self.top, score=min(float(np.interp(v, g, s)) for v, (g, s, _) in zip(k, self.curves)))

    def top_up(self, k: list[int], discs: int) -> list[int]:
        """One full disc stops the common rate: raise the titles of the discs that still have room."""
        for _ in range(3 * discs):
            parts, used, _ = self.pack(k, discs)
            roomy = sorted((u, d) for d, u in enumerate(used, 1) if u < 0.985 * self.room)
            where = [{d for *_, d in p} for p in parts]
            for _, disc in roomy:                          # the emptiest first
                on = {i for i, w in enumerate(where) if disc in w and w <= {d for _, d in roomy} and k[i] < self.top[i]}
                if not on:
                    continue
                more = lambda f: [min(t, int(v * f)) if i in on else v for i, (v, t) in enumerate(zip(k, self.top))]
                new = more(self.most(more, 1.0, max(self.top[i] / k[i] for i in on) + 0.01, discs, 14))
                if any(n > 1.005 * v for n, v in zip(new, k)):
                    k = new
                    break
            else:
                break
        return k


def solve(project: Project, items: list[Item], overhead: int, margin: float = MARGIN, most_discs: int | None = None) -> Plan:
    """Best plan within the profile. overhead: bytes on every disc besides the titles. most_discs: what the user agreed to;
    the picture gives way instead of adding a disc. Better than good counts only a third when it is weighed against the sound.
    One disc whenever its picture is acceptable, else the smallest number of discs that makes it so (max_discs)."""
    b = project.build
    room = capacity(b.output, b.cdr_minutes) - overhead
    if room <= 0:
        raise BuildError("The menus alone are larger than a disc. Leave out the menus" + (" or choose GDI output." if b.output == "cdi" else "."))
    if not items:
        raise BuildError("No title is selected. Choose at least one title.")
    steps = [_Step(project, items, room, margin, i) for i in range(1 if b.audio_rate or not any(it.channels for it in items) else len(RATES))]
    cost = SOUND_COST_CONTENT if b.profile == "content" else SOUND_COST
    best = one = None
    for d in range(1, min(max_discs(b), most_discs or MAX_DISCS) + 1):
        plans = [p for s in steps if (p := s.solve(d))]
        good = [p for p in plans if p.score >= picture.ACCEPTABLE]
        if b.profile not in ("quality", "content") and not (b.video_kbps or b.video_width or b.video_height or most_discs):
            plans = good                                         # balanced refuses a poor picture, content takes it
        p = max(good or plans, key=lambda p: min(p.score, (p.score + 2 * picture.GOOD) / 3) - cost[p.step], default=None)
        if d == 1:
            one = p
        if p and (best is None or p.score > best.score + 1):     # a disc more must be worth it
            best = p
        if good:
            break
    if best:
        best.over, best.one = overhead, one and one.score
        return best
    it = items[0]
    return Plan([it.max_size] * len(items), [100] * len(items), RATES[-1], 0, 0, 0, [[] for _ in items], [], fits=False)


def share_rest(project: Project, items: list[Item], p: Plan, real: list[int], margin: float = MARGIN) -> Plan | None:
    """After the encode: simple pictures did not use their bitrate (real: kbit/s reached), others could use the space.
    A plan for the same discs, picture sizes and sound, in which only the others have a higher bitrate; None: not worth it."""
    b = project.build
    idle = [r < BELOW * k for r, k in zip(real, p.kbps)]
    if not b.fill_disc or b.video_kbps or not any(idle):
        return None
    items = [replace(it, most=r) if x else it for it, r, x in zip(items, real, idle)]
    room = capacity(b.output, b.cdr_minutes) - p.over
    new = _Step(project, items, room, margin, p.step, p.sizes).solve(p.discs)
    if new is None or new.discs != p.discs or not any(n >= 1.05 * k for n, k, x in zip(new.kbps, p.kbps, idle) if not x):
        return None
    new.over = p.over
    new.kbps = [k if x or n < k else n for n, k, x in zip(new.kbps, p.kbps, idle)]
    new.top = [k if x else t for t, k, x in zip(new.top, p.kbps, idle)]
    return new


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


def moving_menus(project: Project) -> list:
    return [m for m in used_menus(project) if m.cells and not m.still]


def menu_plan(project: Project, m, quality: float | None = None) -> tuple[tuple[int, int], Fraction, int, int]:
    """(size, frame rate, kbit/s, bytes) of a menu background. Stills are one picture in full size.
    quality: bits per pixel of moving menus, None = as planned for the project (menu_quality)."""
    if not m.cells:
        return (0, 0), encset.STILL_FPS, 0, 0
    s = max(m.duration_ms, 0) / 1000
    audio = 0
    if m.has_audio and m.audio:
        audio = (1 if m.audio[0].channels == 1 else 2) * 512 * 44100 / 1017
    if m.still:
        return (640, 480), encset.STILL_FPS, 0, int((300_000 if audio else 160_000) + s * (audio + 9000 * bool(audio)))
    b = project.build
    fps = output_fps(project, m.video)[0]
    best = encset.best(fps, m.video.aspect, limit_profile(b))[:2]
    # at first, moving menus of all kinds together get at most an eighth of the disc: they are repeated on every disc
    moving = sum(x.duration_ms for x in moving_menus(project)) / 1000
    share = capacity(b.output, b.cdr_minutes) / 8 * 8 / 1000 / max(moving, 1) - audio * 8 / 1000
    if quality is None:
        quality = menu_quality(project)
    px = lambda z: z[0] * z[1] * float(fps) / 1000
    want = max(share, quality * px(best))
    least = quality if 0 < quality < MENU_BPP else MENU_BPP
    # the largest picture this is enough for; small text must stay readable
    sizes = [best] + [z for z in (scaled_size(best, f) for f in (0.85, 0.7)) if z[0] >= MENU_WIDTH]
    size = next((z for z in sizes if want >= least * px(z)), sizes[-1])
    k = int(min(encset.max_kbps(size, fps, m.video.aspect, limit_profile(b), audio * 8 / 1000), max(want, least * px(size))))
    return size, fps, k, int(s * (k * 125 + audio + 4000))


_menu_quality: dict[str, float] = {}


def menu_quality(project: Project) -> float:
    """Bits per pixel of moving menus, 0 = their basic share. The titles come first, because menus are repeated on every
    disc: only space that no title can use goes to the menus (more than MENU_BPP; the number of discs and the sound stay as
    they are). When space is short, long menus get less than MENU_BPP, so that they do not look better than the titles.
    Depends on the project alone, so a resumed build finds its files."""
    b, menus = project.build, moving_menus(project)
    if not b.fill_disc or not menus:
        return 0.0
    items = table_items(project)
    if not items:
        return 0.0
    cap, rest = capacity(b.output, b.cdr_minutes), RESERVE + player_size()
    key = repr((b, cap, rest, [(i.title.id, i.frames, i.fps, i.channels, i.subs, i.cuts, i.max_size) for i in items],
                [(m.id, m.duration_ms, m.still, m.has_audio, m.video, encset.best(output_fps(project, m.video)[0], m.video.aspect, "quality"))
                 for m in used_menus(project)]))
    if key in _menu_quality:
        return _menu_quality[key]

    def attempt(q):
        over = rest
        for m in used_menus(project):
            n = menu_plan(project, m, q)[3]
            over += int(n * (1 if m.still else MENU_SLACK)) + SECTOR * 4
        try:
            return solve(project, items, over)
        except BuildError:
            return None
    def look(q):
        """picture.score of the best menu."""
        z = [(menu_plan(project, m, q), m.video) for m in menus]
        return max(picture.score(size, k, fps, v.aspect, v.width * v.height) for (size, fps, k, _), v in z)
    first, best = attempt(0.0), 0.0
    if not (first and first.fits) or first.score < look(0.0) and any(k < t for k, t in zip(first.kbps, first.top)):
        for q in MENU_LESS:
            p = attempt(q)
            if p and p.fits:
                best = q
                if p.score >= look(q):
                    break
    else:
        def good(p):
            return p and p.fits and (p.discs, p.step) == (first.discs, first.step) and all(k >= v for k, v in zip(p.kbps, first.kbps))
        lo, hi = MENU_BPP, MENU_BPP
        for m in menus:
            fps = output_fps(project, m.video)[0]
            w, h, *_ = encset.best(fps, m.video.aspect, "quality")
            hi = max(hi, encset.max_kbps((w, h), fps, m.video.aspect, "quality") * 1000 / (w * h * float(fps)))
        for n in range(9):
            x = hi if n == 0 else (lo + hi) / 2            # often everything is possible at once
            if good(attempt(x)):
                lo = best = x
                if n == 0:
                    break
            else:
                hi = x
    if len(_menu_quality) > 50:
        _menu_quality.clear()
    _menu_quality[key] = best
    return best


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
        out.append(f"The content needs {p.discs} discs: " + ("on one disc the picture would be poor." if p.one is not None else
                   "it does not fit on one disc, even at the lowest quality.")
                   + " Menus are on every disc; the player asks for the right disc.")
    for (w, h), (x, y) in dict.fromkeys(((it.title.video.width, it.title.video.height), it.max_size) for it in items):
        if x * y < w * h:
            out.append(f"Picture converted from {w}x{h} to {x}x{y} " + ("as chosen by you." if b.video_width or b.video_height else
                       "so that the console can play it smoothly."))
    small = dict.fromkeys(s for s, it in zip(p.sizes, items) if s[0] * s[1] < 0.98 * it.max_size[0] * it.max_size[1])
    if small:
        out.append(f"Picture size reduced to {' and '.join(f'{w}x{h}' for w, h in small)} because it looks best at the "
                   f"bitrate that fits on " + (f"one {disc}." if p.discs == 1 else f"{p.discs} discs."))
    if p.score < picture.ACCEPTABLE:
        out.append("The picture will be poor: there is too much content for "
                   + (f"one {disc}." if p.discs == 1 else f"{p.discs} discs.") + " Leave out titles or audio tracks for a better one.")
    if p.rate < 44100 and any(i.channels for i in items):
        out.append(f"Sound sampled at {p.rate / 1000:g} kHz " + ("as chosen by you." if b.audio_rate else
                   "instead of 44.1 kHz to leave more room for the picture."))
    low = [(it, k) for it, k, t in zip(items, p.kbps, p.top) if k < FULL * t]
    if low and not b.video_kbps:
        names = "all titles" if len(low) == len(items) else ", ".join(f"\"{it.title.name}\"" for it, _ in low)
        lo, hi = min(k for _, k in low), max(k for _, k in low)
        out.append(f"Picture bitrate of {names} lowered to {lo if lo == hi else f'{lo} to {hi}'} kbit/s so that everything fits.")
        if any(len(it.channels) > 1 for it, _ in low):
            out.append(f"Every stereo audio track takes {round(2 * p.rate * 512 * 8 / 1017 / 1000)} kbit/s from the picture. Leave out the "
                       "tracks you do not need for a better picture.")
    if b.video_kbps and max(p.kbps) < b.video_kbps:
        out.append(f"The chosen picture bitrate of {b.video_kbps} kbit/s " + ("is more than the console can play" if max(p.top) < b.video_kbps
                   else f"does not fit on {f'one {disc}' if p.discs == 1 else f'{p.discs} discs'}") + f"; {max(p.kbps)} kbit/s is used.")
    wish = [items[0].max_size[0] if b.video_width else 0, items[0].max_size[1] if b.video_height else 0]
    if (b.video_width or 0) // 16 * 16 > wish[0] or (b.video_height or 0) // 16 * 16 > wish[1]:
        out.append(f"The chosen picture size is more than the console can play; {items[0].max_size[0]}x{items[0].max_size[1]} is used.")
    out += fill_sentences(project, p)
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


def disc_content(p: Plan) -> list[int]:
    """Bytes of content per disc (what the image writer adds to fill the disc does not count)."""
    return [u + p.over for u in p.used]


def fill_sentences(project: Project, p: Plan) -> list[str]:
    """Why a disc is not full of content."""
    b = project.build
    cap = capacity(b.output, b.cdr_minutes) * MARGIN
    if len(p.used) != p.discs:
        return []
    part = {d: 100 * MARGIN * n / cap for d, n in enumerate(disc_content(p), 1) if n < FULL * cap}
    good = [k >= FULL * t for k, t in zip(p.kbps, p.top)]
    on = {d: [i for i, x in enumerate(p.parts) if any(d == y[2] for y in x)] for d in part}
    best = [d for d in part if all(good[i] for i in on[d])]
    out = []
    for discs, why in ((best, "because the titles there already have the highest bitrate the console can play"),
                       ([d for d in part if d not in best], "because a title is divided between discs only when it is longer than a disc, "
                                                            "and then at a chapter")):
        if not discs:
            continue
        k = [p.kbps[i] for d in discs for i in on[d]]
        if b.video_kbps and k and min(k) >= FULL * b.video_kbps:
            why = f"because you set the picture bitrate to {b.video_kbps} kbit/s"
        elif discs is best:
            if not b.fill_disc:
                why = "because the option to use the whole disc is switched off"
            why += f" ({min(k) if min(k) == max(k) else f'{min(k)} to {max(k)}'} kbit/s)" if k else ""
        elif p.discs == 1:
            continue
        what = ", ".join(f"{f'disc {d}' if p.discs > 1 else 'the disc'} to {part[d]:.0f} %" for d in discs)
        out.append(f"The content fills {what}, {why}.")
    return out


def below_plan(name: str, planned: int, real: int) -> str | None:
    """Sentence for the report when the encoder could not use the bitrate it was given (simple or short pictures)."""
    if real >= BELOW * planned:
        return None
    return (f"{name}: the picture needed only {real} of the planned {planned} kbit/s; it is stored at the finest "
            "setting of the encoder, so more data would hardly improve it.")


def repeated_titles(items: list[Item]) -> list[tuple[int, list[int]]]:
    """Titles whose material is (to at least 80 %) also in other titles: [(item, items with the same material)].
    Of a "play all" title and its episodes only the former is named, of two equal titles the later one."""
    cells = [{(it.title.vts, c.first_sector, c.last_sector): c.duration_ms for c in it.title.cells} for it in items]
    out, marked = [], set()
    for i in sorted(range(len(items)), key=lambda i: (-sum(cells[i].values()), -i)):
        same = [j for j in range(len(items)) if j != i and j not in marked and cells[j].keys() & cells[i].keys()]
        twice = set().union(*(cells[j].keys() for j in same)) & cells[i].keys() if same else set()
        if twice and sum(cells[i][c] for c in twice) >= 0.8 * sum(cells[i].values()):
            marked.add(i)
            out.append((i, [j for j in same if not any(k < j and cells[k] == cells[j] for k in same)]))
    return sorted(out)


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
                               "none" if m.still or not m.cells else output_fps(project, m.video)[1],
                               m.video.aspect == "16:9", m.duration_ms, n))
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


def table_items(project: Project) -> list[Item]:
    """The included titles as the DVD's tables describe them."""
    items = []
    for t in included(project):
        a, s = kept(project, t)
        fps = output_fps(project, t.video)[0]
        chs = {x.index: 1 if x.channels == 1 else 2 for x in t.audio}
        items.append(Item(t, fps, max(1, round(t.duration_ms / 1000 * fps)), [chs[i] for i in a], None, len(s),
                          [round(c.start_ms / 1000 * fps) for c in t.chapters], title_size(project, t)))
    return items


def estimate(project: Project) -> Estimate:
    b = project.build
    cap = capacity(b.output, b.cdr_minutes)
    e = Estimate(b.output, cap, removed=removed_sentences(project))
    items = table_items(project)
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
        if max_discs(b) > 1:
            e.warnings.append(f"The selection does not fit on {MAX_DISCS} discs, the most a set can have, even at the lowest quality. "
                              "Leave out titles or audio tracks" + (", or choose GDI output." if b.output == "cdi" else "."))
        else:
            poor = b.profile != "content" and solve(replace(project, build=replace(b, profile="content")), items, over).fits
            other = (["GDI output"] if b.output == "cdi" else []) + (["Maximum content (with a poor picture)"] if poor else []) + ["Maximum quality with several discs"]
            e.warnings.append("The selection does not fit on one disc" + (" with an acceptable picture." if poor else ", even at the lowest quality.")
                              + " Leave out titles or audio tracks, or choose " + ", ".join(other[:-1]) + " or " * (len(other) > 1) + other[-1] + ".")
        e.discs = max_discs(b)
        return e
    e.discs, e.disc_bytes = p.discs, disc_content(p)
    e.disc_fill = [round(n / cap, 4) for n in e.disc_bytes]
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
    if any(k * 1000 > 0.3 * w * h * float(it.fps) for k, (w, h), it in zip(p.kbps, p.sizes, items)) and not b.video_kbps:
        e.warnings.append("The discs may become less full than estimated: simple or quiet pictures do not need the planned bitrate.")
    for i, same in repeated_titles(items):
        names = [f"\"{items[j].title.name}\"" for j in same]
        e.warnings.append(f"\"{items[i].title.name}\" repeats material of {', '.join(names[:-1]) + ' and ' + names[-1] if names[1:] else names[0]} "
                          f"and takes about {e.plans[i].bytes / 1e6:.0f} MB. If you leave it out, the other titles get this space.")
    e.warnings += [n for n in dict.fromkeys(project.nav.notes) if n not in e.warnings]       # what the menu analysis had to give up
    e.seconds_estimate = seconds_needed(project, items, e.total_bytes)
    return e

"""The build: runs all conversion steps, resumes interrupted work, writes the discs and checks the result."""
from __future__ import annotations
import base64, hashlib, json, logging, os, platform, re, shutil, sys, threading, time, zlib
from concurrent.futures import FIRST_EXCEPTION, ThreadPoolExecutor, wait
from dataclasses import asdict, dataclass, field, replace
from fractions import Fraction
from pathlib import Path
import numpy as np
from .. import __version__, image
from ..media import MediaError, adpcm, audio, encset, menus as menu_conv, source, subs, tools, video
from ..model import Project, Title
from ..results import BuildResult, Check, MediaPlan, TrackResult
from . import BuildError, Cancelled, dcv, manifest, plan

log = logging.getLogger("dvdreamcast")
FINEST = 2.1                                         # average quantiser of I and P pictures; the encoder uses 2 or more
ENGINE = 2                                           # raise when the same settings give different streams
CODEC = {"ac3": "AC3", "dts": "DTS", "lpcm": "LPCM", "mp2": "MPEG audio"}
CHANNELS = {1: "mono", 2: "stereo", 6: "5.1", 7: "6.1", 8: "7.1"}


class Cache:
    """Finished intermediate files, named by a hash of everything that determines them. A file counts only when its
    .json note (written last) exists and the size matches, so interrupted work is never mistaken for finished work."""

    def __init__(self, folder: Path, source_id):
        self.dir, self.src = folder, source_id
        folder.mkdir(parents=True, exist_ok=True)
        for f in folder.glob("*.part*"):
            f.unlink(missing_ok=True)

    def path(self, name: str, key, ext: str) -> Path:
        h = hashlib.sha1(json.dumps([ENGINE, self.src, key], sort_keys=True, default=str).encode()).hexdigest()[:16]
        return self.dir / f"{name}-{h}{ext}"

    def note(self, p: Path):
        """The note of a finished file, else None."""
        try:
            d = json.loads(Path(str(p) + ".json").read_text(encoding="utf-8"))
            return d if p.stat().st_size == d["size"] else None
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def done(self, part: Path, p: Path, **info):
        d = {"size": part.stat().st_size, **info}
        tools.replace(part, p)
        t = Path(str(p) + ".json.part")
        t.write_text(json.dumps(d), encoding="utf-8")
        tools.replace(t, str(p) + ".json")
        return d


@dataclass
class Job:
    """One title on its way through the build."""
    title: Title
    number: int                                      # nnn in Tnnn_pp.DCV
    tl: source.Timeline
    item: plan.Item
    filters: list
    method: str
    subs: list = field(default_factory=list)
    sub_fixed: set = field(default_factory=set)
    m1v: Path = None
    gops: list = None
    parts: list = field(default_factory=list)        # (first frame, end frame, disc)
    tracks: list = field(default_factory=list)       # per audio track: list of WAV paths (one per part)
    channels: list = field(default_factory=list)
    silent: set = field(default_factory=set)
    mono: set = field(default_factory=set)
    bytes: int = 0
    damaged: int = 0                                 # source pictures with errors
    sound: dict = field(default_factory=dict)        # audio track index -> (damaged packets, seconds without data)
    chapters: int = 0                                # on the disc
    finest: bool = False                             # the pictures cannot use more data


class Progress:
    """Weighted steps -> one rising fraction; thread safe."""

    def __init__(self, callback):
        self.cb, self.lock, self.total, self.state, self.last = callback, threading.Lock(), 1.0, {}, 0.0

    def plan(self, weights: dict):
        self.weights, self.total = weights, max(sum(weights.values()), 1e-9)

    def __call__(self, key, frac, message):
        with self.lock:
            self.state[key] = max(self.state.get(key, 0), min(1.0, frac))
            f = min(1.0, sum(self.weights.get(k, 0) * v for k, v in self.state.items()) / self.total)
            self.last = max(self.last, f)
            if self.cb:
                self.cb(self.last, message)


class EitherEvent:
    """Set when the user cancels or when a parallel job failed."""

    def __init__(self, user):
        self.user, self.own = user, threading.Event()

    def is_set(self):
        return self.own.is_set() or (self.user is not None and self.user.is_set())


def parallel(jobs, workers: int, stop: EitherEvent):
    """Run callables; the first failure stops the others and is raised."""
    if not jobs:
        return
    with ThreadPoolExecutor(max(1, workers)) as ex:
        fs = [ex.submit(j) for j in jobs]
        while True:                          # short waits: on Windows Ctrl+C is not noticed inside an endless one
            done, rest = wait(fs, 0.5, return_when=FIRST_EXCEPTION)
            if not rest or any(f.exception() for f in done):
                break
        if any(f.exception() for f in done):
            stop.own.set()
            for f in fs:
                f.cancel()
    errs = [f.exception() for f in fs if not f.cancelled() and f.exception()]
    real = [e for e in errs if not isinstance(e, Cancelled)]
    if real or errs:
        raise (real or errs)[0]


def _check(cancel):
    if cancel is not None and cancel.is_set():
        raise Cancelled()


def chapter_frames(t: Title, tl: source.Timeline, fps: Fraction, frames: int) -> list[int]:
    """Exact first frame of every chapter, strictly rising (chapters of zero length would break seeking)."""
    out = []
    for c in t.chapters or [None]:
        f = 0 if c is None or not out else round(tl.map_ms(c.start_ms) / 1000 * fps)
        out.append(min(f, frames - 1))
    return out


def chunk_sizes(job: Job, chunks, rate: int, channels) -> np.ndarray:
    """Bytes of every chunk dcv.write() will make (audio grid of an unsplit title)."""
    al = lambda n: -(-n // 32) * 32
    fn, fd = job.item.fps.numerator, job.item.fps.denominator
    out = []
    evs = [sorted(t, key=lambda e: e.start_ms) for t in job.subs]
    lo = [0] * len(evs)
    for ch in chunks:
        a, n = ch[0].first_frame, sum(len(g.pics) for g in ch)
        s = al(352 + 0) + al(8 * n)
        blocks = dcv.first_block(a + n, fn, fd, rate) - dcv.first_block(a, fn, fd, rate) + 1 if channels else 0
        s += sum(al(32 + blocks * 512 * c) for c in channels)
        t0, t1 = a * 1000 * fd / fn, (a + n) * 1000 * fd / fn
        for i, t in enumerate(evs):
            while lo[i] < len(t) and t[lo[i]].end_ms <= t0 and all(e.end_ms <= t0 for e in t[lo[i]:lo[i] + 1]):
                lo[i] += 1
            vis = [e for e in t[lo[i]:lo[i] + 64] if e.start_ms < t1 and e.end_ms > t0]
            if vis:
                s += al(16 + sum(32 + 4 + len(e.data) for e in vis))
        s += ch[-1].end - ch[0].offset + 32
        out.append(-(-s // 2048) * 2048)
    out[0] += (1 + -(-(len(out) + 1) * 8 // 2048)) * 2048           # file header and index
    return np.array(out, np.int64)


def disk_check(folder: Path, need: int, what: str):
    p = folder
    while not p.exists():
        p = p.parent
    free = shutil.disk_usage(p).free
    if free < need:
        raise BuildError(f"Not enough free disk space for {what} in {folder}: about {need / 1e9:.1f} GB are needed, "
                         f"{free / 1e9:.1f} GB are free.")


class WorkLock:
    """Only one build may use a working folder. The operating system holds the lock and drops it when the program ends for any
    reason, so a file left behind never blocks anything."""

    def __init__(self, folder: Path):
        self.f = open(folder / "build.lock", "a+b")
        try:
            if sys.platform == "win32":
                import msvcrt
                self.f.seek(0)
                msvcrt.locking(self.f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as e:
            if e.errno in (11, 13, 35, 36):         # taken; anything else: a file system without locks
                self.f.close()
                raise BuildError(f"Another build of this DVD is already working in {folder}. Wait until it is finished or cancel it, "
                                 "or choose another output folder.") from e
            log.warning("the working folder cannot be locked: %s", e)

    def close(self):
        self.f.close()


def _earlier(work: Path) -> float:
    """Seconds spent by interrupted builds whose finished steps are still there."""
    try:
        return float(json.loads((work / "elapsed.json").read_text(encoding="utf-8"))) if any((work / "cache").glob("*.json")) else 0.0
    except (OSError, ValueError, TypeError):
        return 0.0


def _log_system(player: Path):
    log.info("DVDreamcast %s, Python %s, %s, %s processors", __version__, platform.python_version(), platform.platform(), os.cpu_count())
    try:
        log.info("ffmpeg %s", tools.version())
        d = player.read_bytes()
        log.info("player %s: %d bytes, crc %08x", player, len(d), zlib.crc32(d))
    except (OSError, MediaError, tools.subprocess.SubprocessError) as e:
        log.warning("%s", e)                                      # prepare() reports it properly


def build(project: Project, work_dir, progress=None, cancel=None) -> BuildResult:
    t0 = time.time()
    work = Path(work_dir)
    try:
        work.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        raise BuildError(f"The working folder {work} cannot be created ({e.strerror or e}).") from e
    try:
        lock = WorkLock(work)
    except OSError as e:
        raise BuildError(f"The working folder {work} cannot be written to ({e.strerror or e}).") from e
    log_path, before, ok = work / "build.log", _earlier(work), False
    h = logging.FileHandler(log_path, "a", encoding="utf-8")
    h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(threadName)s %(message)s"))
    log.addHandler(h)
    old = log.level
    log.setLevel(logging.DEBUG)
    stop = EitherEvent(cancel)
    try:
        log.info("build of %s: %s", project.name, project.build)
        _log_system(plan.player_file())
        r = _Build(project, work, Progress(progress), stop).run()
        r.seconds, r.log_path, ok = before + time.time() - t0, str(log_path), r.ok
        log.info("finished in %.0f s, ok=%s", r.seconds, r.ok)
        return r
    except image.Cancelled:
        log.info("cancelled")
        raise Cancelled() from None
    except Cancelled:
        log.info("cancelled")
        raise
    except image.ImageError as e:
        log.error("%s", e)
        raise BuildError(str(e)) from e
    except MediaError as e:
        log.error("%s", e)
        raise e if isinstance(e, BuildError) else BuildError(str(e)) from e
    except OSError as e:
        log.exception("file error")
        if e.errno == 28:
            raise BuildError("The disk became full during the build. Free some space and start again; finished parts are kept.") from e
        raise BuildError(f"A file could not be read or written: {e.filename or ''} ({e.strerror or e}).") from e
    except Exception:
        log.exception("program fault")
        raise
    finally:
        stop.own.set()
        log.setLevel(old)
        log.removeHandler(h)
        h.close()
        try:
            if ok:
                (work / "elapsed.json").unlink(missing_ok=True)
            else:
                (work / "elapsed.json").write_text(json.dumps(before + time.time() - t0), encoding="utf-8")
        except OSError:
            pass
        lock.close()


class _Build:
    def __init__(self, project: Project, work: Path, prog: Progress, cancel: EitherEvent):
        self.p, self.b, self.work, self.prog, self.cancel = project, project.build, work, prog, cancel
        self.iso = project.source.path
        self.res = BuildResult(estimate=plan.estimate(project))
        self.cores = os.cpu_count() or 4

    # ---- preparation ----
    def prepare(self):
        p = self.p
        if self.b.output not in ("gdi", "cdi"):
            raise BuildError(f"Unknown output format {self.b.output!r}.")
        if not self.res.estimate.fits:
            raise BuildError(" ".join(self.res.estimate.warnings) or "The selection does not fit.")
        if not os.path.isfile(self.iso):
            raise BuildError(f"The DVD image was not found: {self.iso}")
        if p.source.size and os.path.getsize(self.iso) != p.source.size:
            raise BuildError("The DVD image has changed since it was analysed. Analyse it again.")
        if len(p.source.sha1_head) == 40:                 # another disc of the same size under the same name
            from ..dvd.analysis import Image, _source
            with Image(self.iso, find_files=False) as im:
                if _source(im).sha1_head != p.source.sha1_head:
                    raise BuildError("The DVD image has changed since it was analysed. Analyse it again.")
        tools.find_ffmpeg()
        self.player = plan.player_file()
        if not self.player.is_file():
            raise BuildError(f"The Dreamcast player program is missing from this installation ({self.player}).")
        self.out = Path(self.b.output_dir or ".").resolve()
        est = self.res.estimate.total_bytes
        same = os.stat(self.work).st_dev == os.stat(next(q for q in (self.out, *self.out.parents) if q.exists())).st_dev
        # what an interrupted build left there is used again or overwritten
        have = sum(f.stat().st_size for d in ("cache", "streams") for f in (self.work / d).glob("*") if f.is_file())
        discs = max(1, self.res.estimate.discs)
        size = discs * image.image_bytes(self.b.output, int(est * 1.02) // discs, self.b.cdr_minutes, self.b.fill_disc)
        need = max(int(est * 2.1) - have, 0) + size * same + 100_000_000
        disk_check(self.work, need, "the working files" + (" and the disc image" if same else ""))
        if not same:
            disk_check(self.out, size, "the disc image")
        self.cache = Cache(self.work / "cache", [p.source.size, p.source.sha1_head])
        self.titles = plan.included(p)
        self.menus = plan.used_menus(p)
        est_s = {}
        speed = 160 * min(1, self.cores / 8)
        for t in self.titles:
            s = t.duration_ms / 1000
            est_s["s" + t.id] = 1 + s / 400
            est_s["v" + t.id] = s * 25 / speed
            est_s["a" + t.id] = s * len(plan.kept(p, t)[0]) / 35
            est_s["m" + t.id] = 1 + s / 300
        for m in self.menus:
            est_s["n" + m.id] = 2 + (0 if m.still else m.duration_ms / 1000 * 25 / speed)
        est_s["disc"], est_s["check"] = 2 + est / 2e8, 2 + est / 1.5e8
        self.prog.plan(est_s)

    def prepare_title(self, n: int, t: Title) -> Job:
        p, name = self.p, t.name or t.id
        self.prog("s" + t.id, 0, f"{name}: reading the structure")
        tl = source.scan(self.iso, t.cells, self.cancel)
        flags = source.picture_flags(self.iso, tl)
        fl, fps, method, why = video.field_filters(t.video.scan, t.video.film_fps, plan.source_fps(t.video), flags, self.b.deinterlace)
        log.info("%s: %.3f s, flags %s, %s", t.id, tl.seconds, flags, method)
        frames = max(1, round(tl.seconds * fps))
        cuts = chapter_frames(t, tl, fps, frames)
        a, s = plan.kept(p, t)
        chs = {x.index: 1 if x.channels == 1 else 2 for x in t.audio}
        ev, fixed = subs.title_tracks(self.iso, t, tl, s, lambda f: self.prog("s" + t.id, f, f"{name}: converting subtitles"), self.cancel)
        end = round(frames * 1000 / fps)
        for tr in ev:
            for e in tr:
                e.end_ms = min(e.end_ms, end)
            tr[:] = [e for e in tr if e.end_ms > e.start_ms]
        # every event is stored in each chunk it touches
        sub_bytes = sum((len(e.data) + 50) * ((e.end_ms - e.start_ms) / 520 + 1) for tr in ev for e in tr)
        item = plan.Item(t, fps, frames, [chs[i] for i in a], int(sub_bytes), len(s), cuts, plan.title_size(p, t))
        self.prog("s" + t.id, 1, f"{name}: structure read")
        return Job(t, n, tl, item, fl, method, ev, fixed, channels=[chs[i] for i in a])

    @staticmethod
    def named(what: str, f, *a, **k):
        """Run a step; an error says which title or menu it concerns."""
        try:
            return f(*a, **k)
        except BuildError:
            raise
        except MediaError as e:
            raise BuildError(f"{what}: {e}") from e

    # ---- menus ----
    def menu(self, n: int, m):
        size, fps, k, _ = plan.menu_plan(self.p, m)
        name = m.name or m.id
        if not m.cells:                                   # a menu of buttons only (or an empty PGC): black background
            none = (None, None, None)
            self.mfacts[m.id] = manifest.MenuFacts(m.id, None, m.duration_ms, None, [none] * len(m.buttons)), \
                f"{name}: no picture on the DVD, {len(m.buttons)} buttons"
            self.prog("n" + m.id, 1, f"Menu \"{name}\" finished")
            return
        key = [asdict(m), size, str(fps), k, self.b.deinterlace, encset.SCALE_COLOUR, encset.TAIL, self.p.project_id, "loop",
               None if m.still else list(map(str, video.codec_args(k, fps, m.video.aspect) + video.BEST))]
        f = self.cache.path(f"M{n:03d}", key, ".DCV")
        facts = f.with_suffix(".facts")
        note = self.cache.note(f)
        self.prog("n" + m.id, 0, f"Menu \"{name}\"")
        if note and facts.is_file():
            d, say = json.loads(facts.read_text(encoding="utf-8"))
            img = lambda i: i and (*i[:4], base64.b64decode(i[4]))
            self.mfacts[m.id] = manifest.MenuFacts(d["id"], d["stream"], d["duration_ms"], img(d["overlay"]),
                                                   [tuple(map(img, b)) for b in d["buttons"]], d["loop_ms"]), say
        else:
            part = f.with_name(f.stem + ".part.DCV")
            r = self.named(f"Menu \"{name}\"", menu_conv.convert,self.iso, m, n, size, fps, k, self.cache.dir, part, 0, self.b.deinterlace,
                                  lambda x, _: self.prog("n" + m.id, x * 0.9, f"Menu \"{name}\""), self.cancel)
            facts.write_text(json.dumps([asdict(r[0]), r[1]], default=lambda b: base64.b64encode(b).decode()), encoding="utf-8")
            self.cache.done(part, f)
            self.mfacts[m.id] = r
            for x in self.cache.dir.glob(part.stem + ".*"):
                x.unlink(missing_ok=True)
        self.mfiles[m.id] = f
        self.prog("n" + m.id, 1, f"Menu \"{name}\" finished")

    # ---- titles ----
    def encode_video(self, j: Job, size, kbps: int, again: bool = False):
        t, it = j.title, j.item
        key = [[asdict(c) for c in t.cells], size, str(it.fps), it.frames, kbps, j.filters, it.cuts, encset.SCALE_COLOUR, encset.TAIL,
               list(map(str, video.codec_args(kbps, it.fps, t.video.aspect) + video.BEST))]
        f = self.cache.path(t.id, key, ".m1v")
        if self.cache.note(f) is None:
            part = f.with_name(f.stem + ".part.m1v")
            tries = "adjusting the size, " if again else ""
            spec = video.VideoSpec(*size, it.fps, it.frames, kbps, t.video.aspect, j.filters, it.cuts)
            damaged = video.encode(self.iso, j.tl, spec, t.video.standard, part,
                         lambda x, n: self.prog("v" + t.id, x, f"{t.name}: converting the picture ({tries}pass {n} of 2)"), self.cancel)
            gops = dcv.index_m1v(part)
            n = gops[-1].first_frame + len(gops[-1].pics)
            if n < it.frames:
                raise BuildError(f"{t.name}: only {n} of {it.frames} pictures could be read; the DVD image is damaged.")
            self.cache.done(part, f, frames=n, damaged=damaged)
            for x in self.cache.dir.glob(part.stem + "*"):
                x.unlink(missing_ok=True)
        j.m1v, j.gops, j.damaged = f, dcv.index_m1v(f), (self.cache.note(f) or {}).get("damaged", 0)
        self.prog("v" + t.id, 1, f"{t.name}: picture finished")

    def layout(self, pl):
        """Put the real, encoded chunks on discs. Sets Job.parts, returns (discs, cuts inside chapters) or None."""
        sizes, chap, frames = [], [], []
        for j in self.jobs:
            cs = dcv.plan_chunks(j.gops, float(j.item.fps), j.item.cuts)
            sizes.append(chunk_sizes(j, cs, pl.rate, j.channels))
            first = [c[0].first_frame for c in cs]
            chap.append(np.isin(first, j.item.cuts))
            frames.append(first + [j.item.frames])
        self.total = int(sum(s.sum() for s in sizes))
        r = plan.pack(sizes, chap, self.room, pl.discs)
        if r is None:
            return None
        for j, ps, fr in zip(self.jobs, r[0], frames):
            j.parts = [(fr[a], fr[b], d) for a, b, d in ps]
        self.used = r[1]
        return len(r[1]), r[2]

    def share_rest(self, pl, kbps):
        """Room that pictures did not need (black, stills, menus smaller than planned) for the titles that can still use it.
        New bitrates when more than 5 % of a disc is free and one more encode brings at least 5 %, else None."""
        need, real = {}, []
        for j, k in zip(self.jobs, kbps):
            j.finest = dcv.quantiser(j.m1v, j.gops) < FINEST
            real.append(round(j.gops[-1].end / 125 / j.item.seconds))
            for a, b, d in j.parts:
                if not j.finest:
                    need[d] = need.get(d, 0) + sum(g.end - g.offset for g in j.gops if a <= g.first_frame < b)
        free = [1 - u / self.room for u in self.used]
        log.info("planned %s kbit/s, real %s, at the finest quantiser: %s; free per disc: %s", kbps, real,
                 [j.title.id for j in self.jobs if j.finest], [f"{100 * f:.1f} %" for f in free])
        if not self.b.fill_disc or self.b.video_kbps or max(free) <= 0.05:
            return None
        gain = {d: 0.97 * free[d - 1] * self.room / n for d, n in need.items()}
        new = [k if j.finest else max(k, min(t, int(k * (1 + min(gain[d] for *_, d in j.parts))))) for j, k, t in zip(self.jobs, kbps, pl.top)]
        return new if any(n >= 1.05 * k for n, k in zip(new, kbps)) else None

    def cut_sentences(self) -> list[str]:
        """Where a title goes on on another disc: title, chapter, time."""
        from ..report import time_text
        out = []
        for j in self.jobs:
            for (_, _, d0), (a, _, d1) in zip(j.parts, j.parts[1:]):
                if d0 != d1:
                    c = sum(x <= a for x in j.item.cuts)
                    where = f"at the start of chapter {c}" if a in j.item.cuts else f"inside chapter {c}, which is longer than a disc,"
                    out.append(f"{j.title.name} is cut {where} at {time_text(self.ms(j, a))}: disc {d0} ends there and disc {d1} goes on. "
                               "The player asks for the disc when it is needed.")
        return out

    def encode_audio(self, j: Job, k: int, rate: int):
        t, it = j.title, j.item
        idx = plan.kept(self.p, t)[0][k]
        tr = next(a for a in t.audio if a.index == idx)
        fn, fd = it.fps.numerator, it.fps.denominator
        parts = [(round(a * rate * fd / fn), dcv.blocks_needed(b - a, fn, fd, rate)) for a, b, _ in j.parts]
        key = [[asdict(c) for c in t.cells], tr.stream_id, tr.channels, rate, parts, audio.chain(rate, tr.channels, False), "checked"]
        outs = [self.cache.path(f"{t.id}a{idx}p{i + 1}", key + [i], ".wav") for i in range(len(parts))]
        notes = [self.cache.note(o) for o in outs]
        if not all(notes):
            tmp = [o.with_name(o.stem + ".part.wav") for o in outs]
            say = lambda x: self.prog(f"a{t.id}", (k + x) / len(j.channels), f"{t.name}: converting audio track {idx + 1}")
            found = {}
            n = audio.encode(self.iso, j.tl, tr.stream_id, tr.channels, rate, parts, tmp, False, say, self.cancel, found)
            mono = n > 0 and tr.channels != 1 and audio.is_dual_mono(tmp)
            if mono:                                      # both sides are equal: one channel carries everything
                audio.encode(self.iso, j.tl, tr.stream_id, tr.channels, rate, parts, tmp, True, say, self.cancel)
            ch = 1 if mono or tr.channels == 1 else 2
            for q, (o, (_, blocks)) in enumerate(zip(tmp, parts)):
                got = len(adpcm.blocks_of_wav(o, ch))
                if got != blocks:
                    raise BuildError(f"{t.name}: audio track {idx + 1} has a wrong length ({got} of {blocks} blocks).")
                notes[q] = self.cache.done(o, outs[q], packs=n, channels=ch, **found)
        j.tracks[k], j.channels[k] = outs, notes[0]["channels"]
        if not notes[0]["packs"]:
            j.silent.add(idx)
        j.sound[idx] = notes[0]["damaged"], notes[0]["missing"]
        if k == len(j.channels) - 1:
            self.prog("a" + t.id, 1, f"{t.name}: sound finished")
        if notes[0]["channels"] < (1 if tr.channels == 1 else 2):
            j.mono.add(idx)

    def mux(self, j: Job, rate: int):
        t, it = j.title, j.item
        for i, (a, b, d) in enumerate(j.parts):
            _check(self.cancel)
            self.prog("m" + t.id, i / len(j.parts), f"{t.name}: writing the stream")
            f = self.streams / f"T{j.number:03d}_{i + 1:02d}.DCV"
            r = dcv.write(f, j.m1v, width=self.sizes[t.id][0], height=self.sizes[t.id][1], fps_num=it.fps.numerator,
                          fps_den=it.fps.denominator, aspect=int(t.video.aspect == "16:9"), project_id=0,
                          start_ms=self.ms(j, a), audio=[adpcm.blocks_of_wav(w[i], c) for w, c in zip(j.tracks, j.channels)],
                          audio_rate=rate if j.tracks else 0, subs=j.subs, chapter_frames=it.cuts, frames=(a, b), gops=j.gops,
                          cancel=self.cancel)
            j.bytes += r["bytes"]
            self.files[d].append((f.name, f))
        self.prog("m" + t.id, 1, f"{t.name}: stream finished")

    @staticmethod
    def ms(j: Job, frame: int) -> int:
        return round(frame * 1000 * j.item.fps.denominator / j.item.fps.numerator)

    # ---- everything ----
    def run(self) -> BuildResult:
        p, res = self.p, self.res
        self.prepare()
        self.mfacts, self.mfiles, self.jobs = {}, {}, []
        for n, t in enumerate(self.titles):
            _check(self.cancel)
            self.jobs.append(self.named(t.name or t.id, self.prepare_title, n + 1, t))
        parallel([lambda n=n, m=m: self.menu(n + 1, m) for n, m in enumerate(self.menus)], min(4, self.cores // 2), self.cancel)
        menu_bytes = sum(-(-f.stat().st_size // 2048) * 2048 for f in self.mfiles.values())
        dci = manifest.compile_menus([self.mfacts[m.id][0] for m in self.menus])[0]
        over = menu_bytes + len(dci) + plan.player_size() + (512 << 10)
        self.room = image.capacity(self.b.output, self.b.cdr_minutes) - over

        items = [j.item for j in self.jobs]
        # the real data must not add a disc to what the estimate told the user: the picture gives way instead
        solve = lambda: plan.solve(p, items, over, most_discs=max(1, res.estimate.discs))
        pl = solve()
        if not pl.fits:
            raise BuildError(" ".join(w for w in res.estimate.warnings if "not fit" in w) or
                             "The selection does not fit, even at the lowest quality. Leave out titles or audio tracks.")
        # the sound first: then its real size is known (a track with equal sides needs half) and the pictures get the rest
        workers = max(1, min(3, self.cores // 3))
        sound = lambda: parallel([lambda j=j: [self.named(j.title.name, self.encode_audio, j, k, pl.rate) for k in range(len(j.channels))]
                                  for j in self.jobs], workers + 1, self.cancel)
        for _ in range(2):
            for j in self.jobs:
                j.tracks, j.parts = [None] * len(j.channels), [(0, j.item.frames, 1)]
            sound()
            for j in self.jobs:
                j.item.channels = list(j.channels)
            rate, pl = pl.rate, solve()
            if not pl.fits or pl.rate == rate:
                break
        if not pl.fits:
            raise BuildError("The selection does not fit on the discs once the real size of the menus and the sound is known. "
                             "Leave out titles or audio tracks.")
        self.sizes = {j.title.id: s for j, s in zip(self.jobs, pl.sizes)}
        kbps = list(pl.kbps)
        parallel([lambda j=j, k=k: self.named(j.title.name, self.encode_video, j, self.sizes[j.title.id], k) for j, k in zip(self.jobs, kbps)], workers, self.cancel)
        encode = lambda rates, again=True: parallel([lambda j=j, k=k: self.named(j.title.name, self.encode_video, j, self.sizes[j.title.id], k, again)
                                                     for j, k in zip(self.jobs, rates)], workers, self.cancel)
        for attempt in range(6):
            lay = self.layout(pl)
            if lay:
                break
            # the encoder missed its target (very hard or very short material): correct by the measured excess, never by one
            # more disc than the user was told
            if attempt == 5:
                raise BuildError("The converted titles do not fit on the " + ("disc" if pl.discs == 1 else f"{pl.discs} discs")
                                 + ". Choose a lower bitrate, another profile, or fewer titles.")
            real = sum(j.gops[-1].end for j in self.jobs)
            excess = self.total - pl.discs * self.room
            f = max(0.3, min(0.97, (real - excess) / real - 0.01) - 0.04 * attempt)
            kbps = [max(80, int(k * f)) for k in kbps]
            log.info("too large by %d bytes, again with %s kbit/s", excess, kbps)
            encode(kbps)
        # simple pictures leave space over: give it to the titles that can use it
        better = self.share_rest(pl, kbps)
        if better:
            keep = [(j.m1v, j.gops, j.damaged, j.parts) for j in self.jobs], self.used, lay, kbps
            part, base = 1.0, self.total
            for attempt in range(3):
                rates = [int(a + (b - a) * part) for a, b in zip(kbps, better)]
                log.info("space left over: %s instead of %s kbit/s", rates, kbps)
                encode(rates)
                new = self.layout(pl)
                if new:
                    kbps, lay = rates, new
                    break
                # too much after all: as much of the gain as the measured growth leaves room for
                part *= max(0.2, min(0.9, 0.96 * (pl.discs * self.room - base) / max(self.total - base, 1)))
            else:                                                # not after all: back to what fitted
                old, self.used, lay, kbps = keep
                for j, x in zip(self.jobs, old):
                    j.m1v, j.gops, j.damaged, j.parts = x
        discs, inside = lay
        if discs > 1:
            res.modified += self.cut_sentences()
        # the estimate was made from the DVD's tables: state what was really done
        if self.b.video_kbps and kbps != list(pl.kbps):
            res.modified.append(f"The chosen picture bitrate of {self.b.video_kbps} kbit/s did not fit; "
                                f"{min(kbps)} to {max(kbps)} kbit/s was used.")
        real = replace(pl, discs=discs, used=self.used, parts=[[(0, 0, d) for *_, d in j.parts] for j in self.jobs], kbps=list(pl.kbps) if self.b.video_kbps else kbps)
        res.estimate.compromises = plan.sentences(p, items, real) + plan.method_sentences(p, items)

        sound()                                  # again only for titles that were split: every part begins its own block grid

        self.streams = self.work / "streams"
        shutil.rmtree(self.streams, ignore_errors=True)
        self.streams.mkdir()
        self.files = {d: [] for d in range(1, discs + 1)}
        for j in self.jobs:
            self.mux(j, pl.rate)
        self.manifest(discs, res)
        self.report(pl, kbps, res)
        self.images(discs, res)
        self.validate(pl, res)
        res.ok = all(c.ok or c.level != "error" for c in res.checks)
        if res.ok and not p.extra.get("keep_work"):
            shutil.rmtree(self.streams, ignore_errors=True)
            shutil.rmtree(self.cache.dir, ignore_errors=True)
        self.prog("check", 1, "Finished" if res.ok else "Finished with errors")
        return res

    def manifest(self, discs: int, res: BuildResult):
        tf = []
        for j in self.jobs:
            t, a_kept, s_kept = j.title, *plan.kept(self.p, j.title)
            ms = [self.ms(j, f) for f in j.item.cuts]
            keep = [k for k in range(len(ms)) if k == 0 or ms[k] > ms[k - 1]]
            if len(keep) < len(ms):
                res.modified.append(f"{t.name}: chapters without length were joined with their neighbours.")
                ms = [ms[k] for k in keep] if self.renumber(t, keep) else ms
            j.chapters = len(ms)
            tf.append(manifest.TitleFacts(t.id, self.ms(j, j.item.frames), [(self.ms(j, a), self.ms(j, b), d) for a, b, d in j.parts], ms,
                                          list(zip(a_kept, j.channels)), [(i, any(e.forced for e in ev)) for i, ev in zip(s_kept, j.subs)]))
        mf = [self.mfacts[m.id][0] for m in self.menus]
        self.dcm, note = {}, []
        for d in range(1, discs + 1):
            self.dcm[d], self.dci, note = manifest.compile_project(self.project2, tf, mf, d, discs)
        res.modified += note
        res.menus_reconstructed = [self.mfacts[m.id][1] for m in self.menus]

    project2 = property(lambda self: self._p2 if hasattr(self, "_p2") else self.p)

    def renumber(self, t: Title, keep: list[int]) -> bool:
        """Drop zero-length chapters from a copy of the project, moving the navigation to the chapter that remains."""
        import copy
        if not hasattr(self, "_p2"):
            self._p2 = copy.deepcopy(self.p)
        new = lambda c: sum(k <= c for k in keep) - 1
        t2 = self._p2.title(t.id)
        t2.chapters = [t2.chapters[k] for k in keep if k < len(t2.chapters)]
        for n in self._p2.nav.nodes:
            if n.type == "play" and n.title == t.id:
                n.chapter = max(0, new(n.chapter))
                if n.end_chapter is not None:
                    n.end_chapter = sum(k < n.end_chapter for k in keep)
        return True

    def report(self, pl, kbps, res: BuildResult):
        p = self.p
        res.removed = list(res.estimate.removed)
        for j, k in zip(self.jobs, kbps):
            t, it = j.title, j.item
            low = j.finest and plan.below_plan(t.name, k, round(j.gops[-1].end / 125 / it.seconds))
            if low:
                res.modified.append(low)
            if j.damaged:
                res.modified.append(f"{t.name}: at least {j.damaged} picture{'s' * (j.damaged > 1)} on the DVD image "
                                    "could not be read without errors; the faulty places were filled in from the pictures around them.")
            res.plans.append(MediaPlan(t.id, t.name, *self.sizes[t.id], it.fps.numerator, it.fps.denominator,
                                       round(j.gops[-1].end / 125 / it.seconds), pl.rate if j.channels else 0,
                                       round(sum(j.channels) * pl.rate * 512 * 8 / 1017 / 1000), j.method, t.video.aspect == "16:9",
                                       self.ms(j, it.frames), j.bytes, sorted({d for *_, d in j.parts})))
            res.plans[-1].chapters = j.chapters
        for m in self.menus:
            if m.id not in self.mfiles:
                continue
            with dcv.Reader(self.mfiles[m.id]) as r:
                res.plans.append(MediaPlan(m.id, m.name or m.id, r.width, r.height, r.fps_num, r.fps_den, plan.menu_plan(p, m)[2], r.audio_rate,
                                           round(sum(r.audio_channels) * r.audio_rate * 512 * 8 / 1017 / 1000),
                                           "none" if m.still else plan.output_fps(p, m.video)[1], bool(r.aspect),
                                           m.duration_ms, self.mfiles[m.id].stat().st_size, list(self.files)))
        jobs = {j.title.id: j for j in self.jobs}
        for t in p.titles:
            j = jobs.get(t.id)
            a_kept, s_kept = plan.kept(p, t) if j else ([], [])
            for x in t.audio:
                tr = TrackResult(t.id, "audio", x.index, x.lang, x.name, f"{CODEC.get(x.codec, x.codec)} "
                                 f"{CHANNELS.get(x.channels, str(x.channels) + ' channels')}, {x.sample_rate} Hz", kept=x.index in a_kept)
                if tr.kept:
                    ch = j.channels[a_kept.index(x.index)]
                    tr.output = f"IMA ADPCM {CHANNELS[ch]}, {pl.rate} Hz"
                    if x.channels > 2:
                        tr.notes.append(f"downmixed {CHANNELS.get(x.channels, x.channels)} to stereo")
                    if x.index in j.mono:
                        tr.notes.append("left and right are identical on the DVD, stored as mono")
                    if x.sample_rate != pl.rate:
                        tr.notes.append(f"resampled {x.sample_rate} to {pl.rate} Hz")
                    if x.index in j.silent:
                        tr.notes.append("the DVD lists this track but contains no sound for it; it is silent")
                        res.modified.append(f"{t.name}: audio track {x.index + 1} has no data on the DVD and is silent.")
                    bad, gap = j.sound.get(x.index, (0, 0))
                    if bad:
                        tr.notes.append(f"at least {bad} damaged places on the DVD, heard as short gaps or noise")
                        res.modified.append(f"{t.name}: the sound of audio track {x.index + 1} is damaged on the DVD in at least {bad} places.")
                    if gap:
                        tr.notes.append(f"the DVD has no sound data for {gap:.0f} seconds of it; silent there")
                        res.modified.append(f"{t.name}: audio track {x.index + 1} has no data for {gap:.0f} seconds on the DVD; it is silent there.")
                res.tracks.append(tr)
            for x in t.subs:
                tr = TrackResult(t.id, "sub", x.index, x.lang, x.name, "DVD subpicture", kept=x.index in s_kept)
                if tr.kept:
                    ev = j.subs[s_kept.index(x.index)]
                    tr.output, tr.events = "16-colour bitmaps", len(ev)
                    if not ev:
                        tr.notes.append("the DVD contains no subtitles in this track")
                    if x.index in j.sub_fixed:
                        tr.notes.append("the DVD gives text and outline the same colour; shown as white with a black outline")
                res.tracks.append(tr)
            if j and j.sub_fixed:
                res.modified.append(f"{t.name}: the DVD defines all subtitle colours as the same value, which is unreadable; "
                                    "white text with a black outline is used instead.")
        res.unsupported = [f"{t.name}: camera angles 2 to {t.angles}." for t in self.titles if t.angles > 1]

    def images(self, discs: int, res: BuildResult):
        name = self.b.output_name or self.p.disc_title()
        title = manifest.text(self.p.disc_title())
        player = ("1ST_READ.BIN", self.player)
        for d in range(1, discs + 1):
            _check(self.cancel)
            files = [player, ("PROJECT.DCM", self.dcm[d]), ("MENUS.DCI", self.dci or b"\0" * 32)]
            files += [(f"M{n + 1:03d}.DCV", self.mfiles[m.id]) for n, m in enumerate(self.menus) if m.id in self.mfiles] + self.files[d]
            res.checks += [Check(f"Disc {d}: {c.name}" if discs > 1 else c.name, c.ok, c.detail, c.level)
                           for c in manifest.verify(self.dcm[d], self.dci, [n for n, _ in files])]
            size = sum(-(-(len(s) if isinstance(s, bytes) else os.path.getsize(s)) // 2048) * 2048 for _, s in files)
            res.actual_bytes.append(size)
            cap, planned = res.estimate.capacity_bytes or 1, (res.estimate.disc_bytes + [0] * discs)[d - 1]
            log.info("disc %d: %d bytes of content, %.1f %% of the disc (planned %.1f %%)", d, size, 100 * size / cap, 100 * planned / cap)
            say = lambda f, msg="": self.prog("disc", (d - 1 + f) / discs, f"Writing disc {d} of {discs}" if discs > 1 else "Writing the disc image")
            stem = name + (f" (disc {d} of {discs})" if discs > 1 else "")
            kw = dict(progress=say, cancel=self.cancel, disc=(d, discs), fill=self.b.fill_disc)
            self.out.mkdir(parents=True, exist_ok=True)
            if self.b.output == "gdi":
                f = image.make_gdi(files, self.out, stem, title, **kw)
            else:
                from ..image.gdi import safe_stem
                f = image.make_cdi(files, self.out / (safe_stem(stem) + ".cdi"), title, minutes=self.b.cdr_minutes, **kw)
            res.images.append(str(f))
            res.filler_bytes = [*getattr(res, "filler_bytes", []), max(0, space_in_image(f) - size)]

    # ---- checks on the finished product ----
    def validate(self, pl, res: BuildResult):
        """Read everything back. Streams and images are independent of each other, so several are checked at the same time."""
        tasks = []                                        # (weight, message, function(tick) -> list of checks), in report order

        def stream(f, label):
            def run(tick):
                out = dcv.verify(f, self.cancel)
                tick(0.1)
                with dcv.Reader(f) as r:
                    frames = r.frame_count
                got, msg = video.decode_check(dcv.extract_video(f), self.cancel, lambda n: tick(0.1 + 0.9 * n / max(frames, 1)))
                return out + [Check(f"{label}: decodable", got == frames and not msg, msg[:300] or f"{got} pictures decoded without error")]
            return run

        def length(j, files):
            def run(tick):
                t, it, total = j.title, j.item, 0
                for f in files:
                    with dcv.Reader(f) as r:
                        total += r.frame_count
                real, nominal = j.tl.seconds * float(it.fps), t.duration_ms / 1000 * float(it.fps)
                return [Check(f"{t.name}: running time", abs(total - real) <= 1, f"{total} pictures, source {real:.1f}"),
                        Check(f"{t.name}: running time stated by the DVD", abs(total - nominal) <= max(1, 0.002 * nominal),
                              f"{total} pictures, DVD table {nominal:.1f}", "warning")]
            return run

        def disc(i, f):
            def run(tick):
                found = image.validate_image(f, self.cancel)
                _check(self.cancel)                      # a cancelled check looks like a failed one
                return [Check(f"Disc {i + 1}: {c.name}" if len(res.images) > 1 else c.name, c.ok, c.detail, c.level) for c in found]
            return run
        for j in self.jobs:
            files = [self.streams / f"T{j.number:03d}_{i + 1:02d}.DCV" for i in range(len(j.parts))]
            tasks += [(f.stat().st_size, j.title.name, stream(f, f.name)) for f in files] + [(1, j.title.name, length(j, files))]
        tasks += [(f.stat().st_size, m.name or m.id, stream(f, m.name or m.id)) for m in self.menus if (f := self.mfiles.get(m.id))]
        tasks.append((1, "player", lambda tick: [player_check(self.player)]))
        tasks += [(res.actual_bytes[i] / 2, "disc image", disc(i, f)) for i, f in enumerate(res.images)]
        total, state, results = sum(w for w, *_ in tasks), [0.0] * len(tasks), [[] for _ in tasks]

        def job(i):
            weight, name, run = tasks[i]

            def tick(x):
                state[i] = weight * min(1.0, x)
                self.prog("check", sum(state) / total * 0.99, "Checking: " + name)
            _check(self.cancel)
            tick(0)
            results[i] = run(tick)
            tick(1)
        order = sorted(range(len(tasks)), key=lambda i: -tasks[i][0])          # long ones first
        parallel([lambda i=i: job(i) for i in order], max(2, min(6, self.cores // 2)), self.cancel)
        for x in results:
            res.checks += x


def space_in_image(path) -> int:
    """Bytes that the files and the filler of a finished image take up, measured in the image."""
    from ..image.common import CD_POSTGAP, DATA_START, GD_POSTGAP
    from ..image.read import Image
    return (Image(path).data.sectors - DATA_START - (CD_POSTGAP if str(path).lower().endswith(".cdi") else GD_POSTGAP)) * 2048


def player_check(path: Path) -> Check:
    """The player program must understand this version of the disc format (it carries the text "DVDCFMT major.minor")."""
    d = path.read_bytes()
    m = re.search(rb"DVDCFMT (\d+)\.(\d+)", d)
    if not m:
        return Check("Player program", False, "the player does not state which disc format it reads", "warning")
    v = int(m[1]), int(m[2])
    return Check("Player program", v[0] == dcv.VER[0] and v[1] >= dcv.VER[1],
                 f"{len(d) // 1024} KB, reads format {v[0]}.{v[1]}, disc has {dcv.VER[0]}.{dcv.VER[1]}")

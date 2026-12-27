"""Command line: dvdreamcast analyze | estimate | build | validate.
Exit codes: 0 success, 1 error, 2 wrong usage, 3 does not fit or a check failed, 130 cancelled."""
from __future__ import annotations
import argparse, dataclasses, json, logging, signal, sys, threading, traceback
from pathlib import Path
from dvdreamcast import __version__, model, report
from dvdreamcast.gui import backend as bk, recommendation

OK, ERROR, USAGE, FAILED, CANCELLED = 0, 1, 2, 3, 130


class Usage(Exception):
    pass


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="dvdreamcast", description="Turn a DVD-Video ISO into a Sega Dreamcast disc. "
                                "Run without arguments to open the window.")
    p.add_argument("--version", action="version", version=__version__)
    p.add_argument("-v", "--verbose", action="store_true", help="show log messages and error details")
    sub = p.add_subparsers(dest="cmd", required=True, metavar="command")
    a = sub.add_parser("analyze", help="list what is on a DVD")
    a.add_argument("source", help="DVD ISO file")
    a.add_argument("-o", "--project", help="save the project file (project.json) here")

    choose = argparse.ArgumentParser(add_help=False)
    choose.add_argument("source", help="DVD ISO file or project.json")
    g = choose.add_argument_group("choices (default: keep everything; a project file keeps its own choices)")
    g.add_argument("--output", choices=("gdi", "cdi"), help="gdi: optical drive emulators; cdi: burn to CD-R")
    g.add_argument("--profile", choices=("quality", "balanced", "content"))
    g.add_argument("--titles", metavar="LIST", help="titles to keep, numbered from 1, e.g. 1,3 or t001,t003")
    g.add_argument("--audio", action="append", metavar="[TITLE:]LIST",
                   help="audio tracks to keep, numbered from 1 as in analyze, or all, or none, e.g. 1 or t001:1,2 (repeatable)")
    g.add_argument("--subs", action="append", metavar="[TITLE:]LIST", help="subtitle tracks to keep, numbered from 1, like --audio")
    g.add_argument("--no-menus", action="store_true", help="leave the DVD menus out")
    g.add_argument("--cdr-minutes", type=int, choices=(74, 80))
    g.add_argument("--single-disc", action="store_true", help="never split over several discs")
    g.add_argument("--video-kbps", type=int)
    g.add_argument("--video-width", type=int)
    g.add_argument("--video-height", type=int)
    g.add_argument("--audio-rate", type=int, choices=(22050, 32000, 44100))
    g.add_argument("--deinterlace", choices=("auto", "on", "off"))
    g.add_argument("--name", help="name of the output files")
    g.add_argument("--no-fill", action="store_true", help="do not fill the disc completely (smaller CDI files; a GDI always has the full size)")

    e = sub.add_parser("estimate", help="show size, disc count and compromises", parents=[choose])
    e.add_argument("--json", action="store_true", help="print the estimate as JSON")
    b = sub.add_parser("build", help="convert and make the disc image", parents=[choose])
    b.add_argument("--out", help="output folder")
    b.add_argument("--allow-split", action="store_true", help="agree to several discs (maximum quality only) without asking")
    b.add_argument("--force", action="store_true", help="replace images of the same name in the output folder")
    v = sub.add_parser("validate", help="check a .gdi or .cdi image")
    v.add_argument("image")
    return p


class Progress:
    """Overwrites one line on a terminal; prints a line per step or 5 % elsewhere."""

    def __init__(self):
        self.tty, self.last, self.pct = sys.stderr.isatty(), "", -5

    def __call__(self, fraction: float, message: str = ""):
        pct = int(max(0.0, min(1.0, fraction)) * 100)
        if self.tty:
            sys.stderr.write(f"\r{pct:3d} %  {message[:70]:<70}")      # no ANSI codes: old Windows consoles
            sys.stderr.flush()
        elif message != self.last and pct != self.pct or pct >= self.pct + 5:
            print(f"{pct:3d} %  {message}", file=sys.stderr, flush=True)
            self.pct = pct
        self.last = message

    def done(self):
        if self.tty and self.last:
            sys.stderr.write("\n")
        self.last, self.pct = "", -5


def find_titles(project, text: str) -> set[str]:
    ids = {t.id for t in project.titles}
    out = set()
    for w in filter(None, (w.strip() for w in text.split(","))):
        tid = f"t{int(w):03d}" if w.isdigit() else w
        if tid not in ids:
            raise Usage(f"there is no title {w!r}; this DVD has {', '.join(sorted(ids))}")
        out.add(tid)
    return out


def apply_tracks(project, specs, attr: str, option: str):
    for spec in specs or []:
        tid, _, lst = spec.rpartition(":")
        targets = find_titles(project, tid) if tid else {t.id for t in project.titles}
        try:
            want = None if lst == "all" else [] if lst == "none" else [int(x) - 1 for x in lst.split(",")]
        except ValueError:
            raise Usage(f"{option} {spec!r}: use track numbers such as 1,2, or all, or none") from None
        known = {x.index for t in project.titles if t.id in targets for x in getattr(t, attr)}
        if want and set(want) - known:
            raise Usage(f"{option} {spec!r}: no track {sorted(set(want) - known)[0] + 1} there (have {[i + 1 for i in sorted(known)]})")
        for t in project.titles:
            if t.id in targets:
                have = [x.index for x in getattr(t, attr)]
                setattr(project.build.titles[t.id], attr, have if want is None else [i for i in want if i in have])


def apply_options(project, args):
    project.default_choices()
    o = project.build
    for field in ("output", "profile", "cdr_minutes", "video_kbps", "video_width", "video_height", "audio_rate",
                  "deinterlace"):
        if getattr(args, field, None) is not None:
            setattr(o, field, getattr(args, field))
    if args.name:
        o.output_name = args.name
    if args.no_menus:
        o.include_menus = False
    if args.single_disc:
        o.allow_multi_disc = False
    if args.no_fill:
        o.fill_disc = False
    if args.titles:
        keep = find_titles(project, args.titles)
        for tid, c in o.titles.items():
            c.include = tid in keep
    apply_tracks(project, args.audio, "audio", "--audio")
    apply_tracks(project, args.subs, "subs", "--subs")


def load(source: str, backend, cancel) -> model.Project:
    if not Path(source).is_file():
        raise Usage(f"file not found: {source}")
    if source.lower().endswith(".json"):
        return model.Project.load(source)
    pr = Progress()
    try:
        return backend.analyze(source, progress=pr, cancel=cancel)
    finally:
        pr.done()


def describe(p):
    print(f"{p.name or Path(p.source.path).stem} ({report.size_text(p.source.size)})")
    for t in p.titles:
        v = t.video
        print(f"  {t.id}  {t.name}  [{t.kind}] {report.time_text(t.duration_ms)}, {len(t.chapters)} chapters, "
              f"{v.standard} {v.width}x{v.height} {v.aspect}" + (f" - {t.kind_reason}" if t.kind_reason else ""))
        for a in t.audio:
            print(f"        audio {a.index + 1}: {report.track_label(a)} ({report.audio_format(a)})")
        if len(t.chapters) > 1:
            print("        chapters at " + ", ".join(f"{n} {report.time_text(c.start_ms)}" for n, c in enumerate(t.chapters, 1)))
        for s in t.subs:
            print(f"        subtitle {s.index + 1}: {report.track_label(s)}")
    for m in p.menus:
        print(f"  {m.id}  menu: {m.name or m.domain}, {len(m.buttons)} buttons")
        for n, b in enumerate(m.buttons, 1):
            if b.label:
                print(f"        button {n}: {b.label}")
    for n in p.source.notes + p.nav.notes:
        print(f"  note: {n}")


def show_estimate(e, project):
    print(f"{e.output.upper()}: {e.discs} disc(s), {report.size_text(e.total_bytes)} in total, "
          f"{report.size_text(e.capacity_bytes)} per disc")
    for i, b in enumerate(e.disc_bytes, 1):
        print(f"  disc {i}: {report.size_text(b)}")
    for head, items in (("Picture and sound", bk.plan_lines(project, e)), ("Changes needed", e.compromises),
                        ("Left out", e.removed), ("Warnings", e.warnings + bk.unreported_notes(project, e))):
        if items:
            print(head + ":")
            print("\n".join(f"  - {x}" for x in items))
    if e.seconds_estimate:
        print(f"Building takes about {report.span_text(e.seconds_estimate)}.")
    if not e.fits:
        print("This selection does not fit. Leave something out, or allow more discs.")


def show_recommendation(rec):
    print("Presets for this DVD:")
    for (profile, output), r in rec["options"].items():
        mark = "*" if (profile, output) == (rec["profile"], rec["output"]) else " "
        print(f" {mark} {profile:9}{output}  {recommendation.describe(r)}" + (f"  ({r['warning']})" if r["warning"] else ""))
    print(f"Recommended: --profile {rec['profile']} --output {rec['output']}. {rec['why']}")


def show_checks(checks) -> bool:
    good = True
    for c in checks:
        word = "ok" if c.ok else {"error": "FAILED", "warning": "warning"}.get(c.level, "note")
        good &= c.ok or c.level != "error"
        print(f"  {word:8}{c.name}" + (f": {c.detail}" if c.detail else ""))
    return good


def run(args, backend, cancel) -> int:
    if args.cmd == "validate":
        if not Path(args.image).is_file():
            raise Usage(f"file not found: {args.image}")
        checks = backend.validate(args.image)
        good = show_checks(checks) and bool(checks)
        print("The image passed the checks." if good else "The image did not pass the checks.")
        return OK if good else FAILED
    project = load(args.source, backend, cancel)
    if args.cmd == "analyze":
        project.default_choices()
        describe(project)
        if args.project:
            project.save(args.project)
            print(f"Project saved: {args.project}")
        return OK
    apply_options(project, args)
    if args.cmd == "estimate":
        est = backend.estimate(project)
        if args.json:
            print(json.dumps(dataclasses.asdict(est), indent=1))
        else:
            show_estimate(est, project)
            show_recommendation(recommendation.compute(backend, project))
        return OK if est.fits else FAILED
    out = args.out or project.build.output_dir
    if not out:
        raise Usage("say where to put the disc with --out FOLDER")
    project.build.output_dir = str(Path(out).resolve())
    est = backend.estimate(project)
    show_estimate(est, project)
    sys.stdout.flush()
    if not est.fits:
        return FAILED
    if est.discs > 1:
        splits = getattr(backend, "splits", None)
        print("\n".join(bk.split_sentences(project, est.discs, splits(project) if splits else [])
                        + bk.disc_contents(project, est.plans, est.discs)))
        sys.stdout.flush()
        if not args.allow_split:
            no = f"add --allow-split to make {est.discs} discs, or use --profile balanced or --single-disc for one"
            if not (sys.stdin and sys.stdin.isatty()):
                raise Usage(no)
            if input(f"Make {est.discs} discs? [y/N] ").strip().lower() not in ("y", "yes"):
                raise Usage(no)
    old = bk.will_replace(project, est.discs)
    if old and not args.force:
        raise Usage("this would replace " + ", ".join(map(str, old)) + " - use --force, --name or another --out")
    Path(out).mkdir(parents=True, exist_ok=True)
    pr = Progress()
    try:
        result = backend.build(project, bk.work_dir(project), progress=pr, cancel=cancel)
    finally:
        pr.done()
    bk.tidy(project, result, out)
    html_path, json_path = backend.report(project, result, out)
    good = show_checks(result.checks) and result.ok
    for i in result.images:
        print(f"Image: {i}")
    print(f"Report: {html_path}")
    print("Done. Not tested on a real console." if good else "The build has problems, see the report.")
    return OK if good else FAILED


def main(argv=None, backend=None) -> int:
    for stream in (sys.stdout, sys.stderr):     # a cp1252 pipe must not crash on a DVD's own names
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    ap = parser()
    try:
        args = ap.parse_args(argv)
    except SystemExit as e:
        return int(e.code or 0)
    handler = logging.StreamHandler()      # level on the handler: the engine lowers the logger's level for build.log
    handler.setLevel(logging.INFO if args.verbose else logging.WARNING)
    logging.basicConfig(handlers=[handler], format="%(message)s")
    if args.verbose:
        logging.getLogger("dvdreamcast").setLevel(logging.INFO)
    cancel = threading.Event()

    def stop(*_):
        if cancel.is_set():            # second Ctrl+C: give up at once
            raise KeyboardInterrupt
        cancel.set()
        print("\nCancelling...", file=sys.stderr)

    old = None
    if threading.current_thread() is threading.main_thread():
        old = signal.signal(signal.SIGINT, stop)
    try:
        return run(args, backend or bk.Backend(), cancel)
    except Usage as e:
        print(f"dvdreamcast: {e}", file=sys.stderr)
        return USAGE
    except KeyboardInterrupt:
        return CANCELLED
    except Exception as e:
        if cancel.is_set() or type(e).__name__ == "Cancelled":
            print("Cancelled. Run the same command again to continue.", file=sys.stderr)
            return CANCELLED
        msg = bk.user_error(e)
        print(f"Error: {msg or f'something went wrong in the program ({type(e).__name__}: {e})'}", file=sys.stderr)
        if args.verbose:
            traceback.print_exc()
        elif not msg:
            print("Run again with -v for details.", file=sys.stderr)
        return ERROR
    finally:
        if old is not None:
            signal.signal(signal.SIGINT, old)

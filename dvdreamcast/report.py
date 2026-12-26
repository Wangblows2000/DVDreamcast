"""The build report: one self-contained HTML page for people and a JSON file with everything.
Only states what the Project (input) and the BuildResult (evidence) show. Also holds the plain-words formatters the
window and the command line use."""
from __future__ import annotations
import dataclasses, datetime, html, json, re
from pathlib import Path, PureWindowsPath
from dvdreamcast import __version__

LANGS = {"ar": "Arabic", "bg": "Bulgarian", "cs": "Czech", "da": "Danish", "de": "German", "el": "Greek",
         "en": "English", "es": "Spanish", "et": "Estonian", "fi": "Finnish", "fr": "French", "he": "Hebrew",
         "iw": "Hebrew", "hi": "Hindi", "hr": "Croatian", "hu": "Hungarian", "is": "Icelandic", "it": "Italian",
         "ja": "Japanese", "ko": "Korean", "lt": "Lithuanian", "lv": "Latvian", "nl": "Dutch", "no": "Norwegian",
         "pl": "Polish", "pt": "Portuguese", "ro": "Romanian", "ru": "Russian", "sk": "Slovak", "sl": "Slovenian",
         "sr": "Serbian", "sv": "Swedish", "th": "Thai", "tr": "Turkish", "uk": "Ukrainian", "zh": "Chinese"}
CODECS = {"ac3": "Dolby Digital (AC3)", "dts": "DTS", "lpcm": "Uncompressed (LPCM)", "mp2": "MPEG audio (MP2)"}
PROFILES = {"quality": "Maximum quality", "balanced": "Balanced", "content": "Maximum content"}


def size_text(n: int) -> str:
    if n >= 1_000_000_000:
        return f"{n / 1e9:.2f} GB"
    if n >= 1_000_000:
        return f"{n / 1e6:.0f} MB"
    return f"{n / 1e3:.0f} KB" if n >= 1000 else f"{n} bytes"


def time_text(ms: float) -> str:
    s = int(round(ms / 1000))
    h, m, s = s // 3600, s // 60 % 60, s % 60
    return f"{h}:{m:02}:{s:02}" if h else f"{m}:{s:02}"


def span_text(seconds: float) -> str:
    """Rough spoken duration, for time estimates."""
    if seconds < 90:
        return f"{max(1, int(seconds))} seconds"
    m = int(round(seconds / 60))
    return f"{m} minutes" if m < 90 else f"{m // 60} h {m % 60} min"


def lang_name(code: str) -> str:
    return LANGS.get(code.lower(), code.upper()) if code else "Unknown language"


def channels_text(n: int) -> str:
    return {1: "mono", 2: "stereo", 6: "5.1 surround", 7: "6.1 surround", 8: "7.1 surround"}.get(n, f"{n} channels")


def track_label(t) -> str:
    """Audio or subtitle track of a Project, in words."""
    s = lang_name(t.lang)
    if t.name and t.name.lower().startswith(s.lower()):
        s = t.name                                  # the name already says the language
    elif t.name and t.name.lower() != t.lang.lower():
        s += f" - {t.name}"
    if t.commentary and "comment" not in s.lower():
        s += " (commentary)"
    if getattr(t, "forced_only", False):
        s += " (forced only)"
    elif getattr(t, "has_forced", False):
        s += " (contains forced lines)"
    return s


def audio_format(t) -> str:
    return f"{CODECS.get(t.codec, t.codec.upper())}, {channels_text(t.channels)}, {t.sample_rate} Hz"


def fps_text(num: int, den: int) -> str:
    return f"{num / (den or 1):.3f}".rstrip("0").rstrip(".") + " fps" if num else "unknown"


def source_name(project) -> str:
    return PureWindowsPath(project.source.path).name or "(unknown)"   # handles / and \ on any system


def safe_name(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", s).strip("._")[:60] or "disc"


def _row(item, detail, label=""):
    return {"item": str(item), "detail": str(detail), "label": label}


def _checks(result):
    bad = [c for c in result.checks if not c.ok and c.level == "error"]
    warn = [c for c in result.checks if not c.ok and c.level == "warning"]
    return sum(c.ok for c in result.checks), bad, warn


def verification(result) -> list[dict]:
    """The three levels of confidence, worded from the evidence in the result."""
    passed, bad, warn = _checks(result)
    n = len(result.checks)
    if not result.ok:
        built = "The build did not finish successfully. Do not use these files."
    elif not n:
        built = "The program reported no automatic checks for this disc."
    else:
        built = f"{passed} of {n} automatic checks passed."
        if bad:
            built += f" {len(bad)} failed: the disc may not work."
        if warn:
            built += f" {len(warn)} gave a warning."
    return [
        {"level": "Built and checked by the program", "text": built},
        {"level": "Player tested in an emulator", "text": "The player program on the disc is developed and tested in a "
         "Dreamcast emulator. This particular disc was not started in an emulator while it was built."},
        {"level": "Not tested on hardware", "text": "Nothing here has been run on a real Dreamcast console or disc "
         "drive emulator. Try the disc yourself before relying on it."}]


def _sections(project, result) -> list[dict]:
    p, r, out = project, result, []
    est = r.estimate
    plans = {x.id: x for x in (r.plans or [])}
    names = {t.id: t.name for t in p.titles} | {m.id: m.name or m.id for m in p.menus}
    tracks = {(x.title_id, x.kind, x.index): x for x in r.tracks}

    def choice(t):
        return p.build.titles.get(t.id)

    def included(t):
        c = choice(t)
        return c is None or c.include

    def sec(title, rows, tech=None, note=""):
        out.append({"title": title, "rows": rows, "technical": tech or [], "note": note})

    # ---- source
    main = max(p.titles, key=lambda t: t.duration_ms, default=None)
    rows = [_row("File", source_name(p)), _row("Size", size_text(p.source.size)),
            _row("Titles", len(p.titles)), _row("Chapters", sum(len(t.chapters) for t in p.titles)),
            _row("Menus", len(p.menus))]
    tech = [_row("Volume name", p.source.volume_id or "(none)")]
    if main:
        v = main.video
        rows += [_row("Television standard", v.standard), _row("Picture size", f"{v.width} x {v.height}"),
                 _row("Frame rate", fps_text(v.fps_num, v.fps_den)), _row("Shape", v.aspect)]
        tech += [_row("Pixel aspect ratio", f"{v.par_num}:{v.par_den}"), _row("Scan type", v.scan),
                 _row("Video format", v.codec), _row("Film frame rate content", "yes" if v.film_fps else "no")]
        if v.letterboxed_source:
            tech.append(_row("Black bars", "The source picture already contains letterbox bars."))
        if len(p.titles) > 1:
            tech += [_row(t.name, f"{t.video.standard}, {t.video.width} x {t.video.height}, {fps_text(t.video.fps_num, t.video.fps_den)}, "
                          f"{t.video.aspect}, {t.video.scan}") for t in p.titles]
    tech += [_row("Note", x) for x in p.source.notes]
    sec("Your DVD", rows, tech, "Picture figures are those of the longest title.")

    # ---- output
    rows = [_row("Disc type", {"gdi": "GDI, for optical drive emulators and software emulators",
                               "cdi": "CDI, to burn on a CD-R"}.get(est.output, est.output)),
            _row("Quality choice", PROFILES.get(p.build.profile, p.build.profile))]
    tech = []
    for pl in r.plans:
        how = f"{pl.width} x {pl.height}, {fps_text(pl.fps_num, pl.fps_den)}"
        how += ("; 16:9, shown as 640 x 360 with black bars added by the player on a 4:3 TV, full screen on a 16:9 TV (player setting); "
                "no bars are stored in the picture") if pl.letterboxed_on_4_3 else \
            "; 4:3, shown as 640 x 480, full screen on a 4:3 TV, with bars at the sides on a 16:9 TV (player setting)"
        d = {"bwdif": "deinterlaced (bwdif)", "ivtc": "original film frames restored (inverse telecine)",
             "none": "no deinterlacing"}.get(pl.deinterlace, pl.deinterlace)
        rows.append(_row(pl.name or names.get(pl.id, pl.id), f"{how}; {d}", "converted"))
        video = f"{pl.video_kbps} kbit/s" if pl.video_kbps else "still picture"
        sound = f"audio {pl.audio_kbps} kbit/s at {pl.audio_rate} Hz" if pl.audio_kbps else "no sound"
        tech.append(_row(pl.name or names.get(pl.id, pl.id),
                         f"MPEG-1 video {video}; {sound}; "
                         f"{size_text(pl.bytes)}; disc {', '.join(map(str, pl.discs)) or '?'}"))
    if not r.plans:
        rows.append(_row("Video", "The build reported no converted video."))
    sec("What was made", rows, tech)

    # ---- tracks
    for kind, heading, attr in (("audio", "Audio tracks", "audio"), ("sub", "Subtitle tracks", "subs")):
        rows, tech = [], []
        for t in p.titles:
            for a in getattr(t, attr):
                who = f"{t.name}: {track_label(a)}"
                was = audio_format(a) if kind == "audio" else "DVD picture subtitles"
                x = tracks.get((t.id, kind, a.index))
                c = choice(t)
                wanted = included(t) and (c is None or a.index in getattr(c, attr))
                if x and x.kept:
                    notes = "".join(f"; {n}" for n in x.notes)
                    ev = f"; {x.events} subtitles" if x.events is not None else ""
                    rows.append(_row(who, f"{was} -> {x.output or 'format not reported'}{notes}{ev}", "converted"))
                    tech.append(_row(who, f"DVD format {x.source}"))
                elif (x and not x.kept) or not wanted:
                    why = "; ".join(x.notes) if x and x.notes else "left out"
                    rows.append(_row(who, f"{was}: {why}", "removed"))
                else:
                    rows.append(_row(who, f"{was}: the build did not report this track. Do not assume it is on the "
                                     "disc.", "unsupported"))
        sec(heading, rows or [_row(heading, "The DVD has none.")], tech)

    # ---- content
    rows = []
    for t in p.titles:
        what = "Bonus video" if t.kind == "extra" else "Title"
        info = f"{time_text(t.duration_ms)}, {len(t.chapters)} chapter(s)"
        if not included(t):
            rows.append(_row(f"{what}: {t.name}", f"{info}; left out", "removed"))
        elif t.id in plans:
            rows.append(_row(f"{what}: {t.name}", info, "converted"))
            if len(t.chapters) > 1 and r.ok:
                n = getattr(plans[t.id], "chapters", 0) or len(t.chapters)
                rows.append(_row(f"Chapters of {t.name}", (f"{n} of " if n != len(t.chapters) else "")
                                 + f"{len(t.chapters)} chapter points in the player", "reconstructed"))
        else:
            rows.append(_row(f"{what}: {t.name}", "The build did not report this title.", "unsupported"))
    rebuilt = list(r.menus_reconstructed)
    for m in p.menus:
        hit = [s for s in rebuilt if s == m.id or s == m.name or (m.name and s.startswith(m.name + ":")) or re.search(rf"\b{re.escape(m.id)}\b", s)]
        label = f"Menu: {m.name or m.id}"
        if hit or m.id in plans:
            rebuilt = [s for s in rebuilt if s not in hit]
            rows.append(_row(label, f"{len(m.buttons)} button(s), redrawn by the player", "reconstructed"))
        elif not p.build.include_menus:
            rows.append(_row(label, "menus were turned off", "removed"))
        else:
            rows.append(_row(label, "The build did not report this menu.", "unsupported"))
    rows += [_row("Menu", s, "reconstructed") for s in rebuilt]
    if not any(t.kind == "extra" for t in p.titles):
        rows.append(_row("Bonus videos", "None were found on the DVD."))
    rows += [_row("Changed", s, "modified") for s in dict.fromkeys(r.modified + est.compromises)]
    rows += [_row("Left out", s, "removed") for s in dict.fromkeys(r.removed + est.removed)]
    rows += [_row("Not supported", s, "unsupported") for s in r.unsupported]
    rows += [_row("Menu behaviour", s, "modified") for s in p.nav.notes]
    rows += [_row("Warning", s) for s in est.warnings if s not in p.nav.notes]
    sec("What was kept and what changed", rows)

    # ---- disc and build
    actual = sum(r.actual_bytes)
    rows = [_row("Discs", len(r.actual_bytes) or est.discs),
            _row("Space per disc", size_text(est.capacity_bytes)),
            _row("Size estimated before building", size_text(est.total_bytes)),
            _row("Size built", size_text(actual) if r.actual_bytes else "not reported")]
    filler = getattr(r, "filler_bytes", None) or [0] * len(r.actual_bytes)
    cap = est.capacity_bytes
    for i, (b, f) in enumerate(zip(r.actual_bytes, filler), 1):
        s = f"{size_text(b)} of content"
        if cap:
            s += f" ({100 * b / cap:.1f} % of {size_text(cap)})"
            s += f" + {size_text(f)} of filler = {100 * (b + f) / cap:.1f} % of the disc is used" if f >= 0.001 * cap else \
                "; the disc is full" if b >= 0.995 * cap else "; the rest is unused"
        rows.append(_row(f"Disc {i}", s))
    rows.append(_row("Build time", span_text(r.seconds) if r.seconds else "not reported"))
    rows += [_row("Image file", PureWindowsPath(i).name) for i in r.images]
    n = len(r.actual_bytes) or est.discs
    if n > 1:
        rows.append(_row("Disc changes", f"This set is split over {n} discs. The player asks for the right disc."))
    ids = {t.id for t in p.titles}
    for i in range(1, n + 1):
        on = [x.name + (f" (part {x.discs.index(i) + 1} of {len(x.discs)})" if len(x.discs) > 1 else "")
              for x in r.plans if x.id in ids and i in x.discs]
        if on:
            rows.append(_row(f"On disc {i}", ", ".join(on)))
    rows += [_row(c.name, ("Passed" if c.ok else {"error": "Failed", "warning": "Warning"}.get(c.level, "Note"))
                  + (f": {c.detail}" if c.detail else "")) for c in r.checks]
    tech = [_row("Log file", r.log_path)] if r.log_path else []
    sec("Disc and checks", rows, tech)
    return out


_CSS = """:root{color-scheme:light dark;--fg:#1d1f23;--bg:#fff;--soft:#f3f4f6;--line:#d5d8de;--accent:#b3470b}
@media(prefers-color-scheme:dark){:root{--fg:#e8e9ec;--bg:#17181b;--soft:#222429;--line:#3a3d44;--accent:#ffa45c}}
body{font:1rem/1.5 system-ui,Segoe UI,sans-serif;color:var(--fg);background:var(--bg);margin:2rem auto;max-width:56rem;
padding:0 1rem;overflow-wrap:anywhere}h1,h2{line-height:1.25}h2{border-bottom:2px solid var(--accent);margin-top:2.2rem}
table{border-collapse:collapse;width:100%;margin:.5rem 0}th,td{text-align:left;vertical-align:top;padding:.3rem .6rem;
border-bottom:1px solid var(--line)}th{width:32%;font-weight:600}.tag{font-size:.8rem;border:1px solid var(--accent);
color:var(--accent);border-radius:1rem;padding:0 .55rem;white-space:nowrap}.sum{background:var(--soft);border-radius:.5rem;
padding:.6rem 1.2rem}summary{cursor:pointer;color:var(--accent)}"""


def _table(rows):
    e = html.escape
    tag = lambda x: f' <span class="tag">{e(x)}</span>' if x else ""
    return "<table>" + "".join(f'<tr><th scope="row">{e(r["item"])}{tag(r["label"])}</th><td>{e(r["detail"])}</td></tr>'
                               for r in rows) + "</table>"


def render_html(project, result, sections) -> str:
    e = html.escape
    _, bad, _ = _checks(result)
    ok = result.ok and not bad
    discs = len(result.actual_bytes) or result.estimate.discs
    head = "Your disc was built" if ok else "The build has problems"
    lines = [f"Made from {source_name(project)}.",
             f"{discs} {'disc' if discs == 1 else 'discs'} ({result.estimate.output.upper()})"
             + (f", {size_text(sum(result.actual_bytes))} in total." if result.actual_bytes else "."),
             verification(result)[0]["text"]]
    left = list(dict.fromkeys(result.removed + result.estimate.removed))
    lines.append("Left out: " + "; ".join(left) if left else "Nothing was reported as left out.")
    if result.unsupported:
        lines.append(f"{len(result.unsupported)} thing(s) are not supported; see below.")
    body = [f"<h1>{e(project.name or source_name(project))}</h1><div class='sum'><h2>{e(head)}</h2>",
            "".join(f"<p>{e(x)}</p>" for x in lines), "</div><h2>How far this has been checked</h2>",
            _table([_row(v["level"], v["text"]) for v in verification(result)])]
    for s in sections:
        body.append(f"<h2>{e(s['title'])}</h2>" + (f"<p>{e(s['note'])}</p>" if s["note"] else "") + _table(s["rows"]))
        if s["technical"]:
            body.append(f"<details><summary>Technical details</summary>{_table(s['technical'])}</details>")
    body.append("<p><small>Labels: <b>converted</b> to a format the Dreamcast plays; <b>reconstructed</b> by the player "
                "from what the DVD does; <b>modified</b> or approximated; <b>unsupported</b>; <b>removed</b> (not on the "
                f"disc).<br>DVDreamcast {e(__version__)}, {datetime.date.today().isoformat()}.</small></p>")
    return ("<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,"
            f"initial-scale=1'><title>{e(project.name or 'Disc')} - build report</title><style>{_CSS}</style></head><body>"
            + "".join(body) + "</body></html>")


def write(project, result, out_dir) -> tuple[Path, Path]:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    stem = safe_name(project.build.output_name or project.name or Path(source_name(project)).stem)
    sections = _sections(project, result)
    hp, jp = out / f"{stem}_report.html", out / f"{stem}_report.json"
    hp.write_text(render_html(project, result, sections), encoding="utf-8", errors="replace")
    jp.write_text(json.dumps({"generator": f"DVDreamcast {__version__}", "date": datetime.date.today().isoformat(),
                              "verification": verification(result), "sections": sections,
                              "project": dataclasses.asdict(project), "result": dataclasses.asdict(result)},
                             indent=1, ensure_ascii=False, default=str), encoding="utf-8", errors="replace")
    return hp, jp

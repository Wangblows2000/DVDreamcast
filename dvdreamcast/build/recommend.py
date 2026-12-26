"""Which preset suits this DVD best: all profiles and both outputs are planned and compared. No Qt.

recommend(project) works on the project's selection (titles, tracks, menus, CD-R length, own bitrate or size) and leaves
the project alone. All results can be read as attributes or as keys (r.profile, r["profile"]).
"""
from __future__ import annotations
from dataclasses import replace
from ..media import picture
from . import plan

PROFILES = ("quality", "balanced", "content")
OUTPUTS = ("gdi", "cdi")
NAMES = {"quality": "Maximum quality", "balanced": "Balanced", "content": "Maximum content"}
RESULT = ("fits", "discs", "disc_bytes", "width", "height", "kbps", "audio_rate", "score")
SAME = 2.0                      # points of picture.score() nobody sees
_cache: dict[str, "Recommendation"] = {}


class Row(dict):
    """profile, output, discs, disc_bytes (content per disc), capacity (per disc), fits, needs_split (more than one disc),
    split_reason (sentence or ""), width, height, kbps, audio_rate (of the longest title), score (0..100), quality
    ("excellent" | "good" | "fair" | "poor" | "" when it does not fit), warning (sentence(s) or ""), same_as (the first profile
    that gives the same result for this output, "" if none), same_text ("Same result as Maximum quality for this DVD." or ""),
    many_tracks (a title has more than one audio track)"""
    __getattr__ = dict.__getitem__


class Recommendation(Row):
    """profile, output: the best choice for this DVD; why: one sentence; for_output: {output: best profile for it};
    options: {(profile, output): Row}"""


def discs_text(n: int) -> str:
    return "one disc" if n == 1 else f"{n} discs"


def _row(project, profile: str, output: str) -> Row:
    p = replace(project, build=replace(project.build, profile=profile, output=output))
    e = plan.estimate(p)
    ids = {t.id for t in p.titles}
    titles = [x for x in e.plans if x.id in ids]
    r = Row(profile=profile, output=output, discs=e.discs, disc_bytes=list(e.disc_bytes), capacity=e.capacity_bytes, fits=e.fits,
            needs_split=e.fits and e.discs > 1, split_reason="", width=0, height=0, kbps=0, audio_rate=0, score=0.0, quality="", warning="",
            same_as="", same_text="", many_tracks=any(len(plan.kept(p, t)[0]) > 1 for t in plan.included(p)))
    if e.fits and titles:
        x = max(titles, key=lambda x: x.duration_ms)
        r.update(width=x.width, height=x.height, kbps=x.video_kbps, audio_rate=x.audio_rate)
        # like the planner: the poorest title counts
        video = {t.id: t.video for t in p.titles}
        r["score"] = round(min(picture.score((x.width, x.height), x.video_kbps, x.fps_num / x.fps_den, video[x.id].aspect,
                                             video[x.id].width * video[x.id].height) for x in titles), 1)
        r["quality"] = picture.word(r["score"])
        if r["needs_split"]:
            r["split_reason"] = next((c for c in e.compromises if f"{e.discs} discs" in c), "")
    elif not e.fits:
        r["warning"] = e.warnings[0] if e.warnings else "This does not fit."
    return r


def _good(r: Row) -> bool:
    return r.fits and r.score >= picture.ACCEPTABLE


def _pick(rows: list[Row]) -> Row:
    """Fits, not poor, few discs, best picture (differences nobody sees do not count), then the fuller profile and disc."""
    level = lambda r: (r.fits, _good(r), -r.discs)
    top = max(map(level, rows))
    rows = [r for r in rows if level(r) == top]
    best = max(r.score for r in rows)
    return min((r for r in rows if best - r.score <= SAME), key=lambda r: (PROFILES.index(r.profile), OUTPUTS.index(r.output)))


def _warn(r: Row, options) -> str:
    """What speaks against this choice, and what is better."""
    if not r.fits:
        return r.warning
    gdi = options[r.profile, "gdi"] if r.output == "cdi" else None
    same_output = [options[p, r.output] for p in PROFILES]
    if r.needs_split:
        one = max((x for x in same_output if x.fits and x.discs == 1), key=lambda x: x.score, default=None)
        text = f"This needs {r.discs} discs, and you have to change the disc while watching."
        if one:
            text += (f" {NAMES[one.profile]} fits on one disc" + (", but the picture will be poor." if not _good(one) else
                     " and looks almost the same." if r.score - one.score <= 2 * SAME else f" with a {one.quality} picture."))
        if r.many_tracks:
            text += " Leaving out audio tracks you do not need gives more room."
        return text + (" As a GDI it fits on one disc." if gdi and _good(gdi) and gdi.discs == 1 else "")
    if not _good(r):
        split = options["quality", r.output]
        better = (["GDI"] if gdi and _good(gdi) and gdi.discs == 1 else []) + \
                 ([f"{NAMES['quality']} with {split.discs} discs"] if split.needs_split and _good(split) else [])
        return f"On one {'CD-R' if r.output == 'cdi' else 'disc'} the picture will be poor" + \
               (f"; choose {' or '.join(better)}." if better else "; leave out titles or audio tracks.")
    better = max((x for x in same_output if _good(x) and x.discs == 1), key=lambda x: x.score)
    if better.score - r.score > 2 * SAME:
        return f"{NAMES[better.profile]} also needs only one disc and looks better."
    if gdi and _good(gdi) and gdi.discs == 1 and gdi.quality != r.quality and gdi.score - r.score > 2 * SAME:
        return f"A GDI has more room: there the picture is {gdi.quality} instead of {r.quality}."
    return ""


def _why(r: Row, options) -> str:
    where = r.output.upper()
    if not r.fits:
        return "Nothing fits, not even at the lowest quality. Leave out titles or audio tracks."
    if r.needs_split:
        return (f"One disc is not enough for an acceptable picture, so {NAMES[r.profile]} as {where} divides the content between "
                f"{r.discs} discs.")
    if not _good(r):
        return "Everything fits on one disc, but the picture will be poor. Leave out titles or audio tracks for a better one."
    text = f"Everything fits on one disc as {where} with {'an' if r.quality == 'excellent' else 'a'} {r.quality} picture"
    cd = options[r.profile, "cdi"]
    return text + (", and a CDI looks the same." if r.output == "gdi" and cd.fits and cd.discs == 1 and r.score - cd.score <= SAME else ".")


def _key(project) -> str:
    b = replace(project.build, output="", profile="", output_dir="", output_name="")
    return repr((b, project.titles, [(m.id, m.name, m.duration_ms, m.still, m.has_audio, m.audio[:1], m.video, bool(m.cells)) for m in project.menus],
                 sorted({n.menu for n in project.nav.nodes if n.type == "menu"}), plan.player_size()))


def recommend(project) -> Recommendation:
    key = _key(project)
    if key not in _cache:
        options = {}
        for o in OUTPUTS:
            for p in PROFILES:
                q = options.get(("quality", o))
                # balanced is planned like maximum quality as long as one disc is enough
                same = p == "balanced" and q.discs == 1 and q.fits and q.score > picture.ACCEPTABLE + 0.1 and project.build.fill_disc
                options[p, o] = Row(q, profile=p, disc_bytes=list(q.disc_bytes)) if same else _row(project, p, o)
        for r in options.values():
            r["warning"] = _warn(r, options)
            same = next((q for q in PROFILES[:PROFILES.index(r.profile)] if all(options[q, r.output][k] == r[k] for k in RESULT)), "")
            r["same_as"], r["same_text"] = same, f"Same result as {NAMES[same]} for this DVD." if same else ""
        best = _pick(list(options.values()))
        r = Recommendation(profile=best.profile, output=best.output, why=_why(best, options), options=options,
                           for_output={o: _pick([options[p, o] for p in PROFILES]).profile for o in OUTPUTS})
        while len(_cache) >= 20:
            _cache.pop(next(iter(_cache)))
        _cache[key] = r
    return _cache[key]

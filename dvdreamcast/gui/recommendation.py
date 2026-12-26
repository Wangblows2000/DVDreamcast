"""Which preset to use for this disc, for the window and the command line (no Qt).

compute() returns {"profile", "output", "why", "options": {(profile, output): row}} where row has discs, disc_bytes,
capacity, fits, width, height, kbps, quality, warning. build.recommend provides it; without that module (or with the
tests' stand-in backend) the same table is made from plain estimates."""
from __future__ import annotations
from dvdreamcast import model, report

PROFILES = ("quality", "balanced", "content")
OUTPUTS = ("gdi", "cdi")


def key(project) -> str:
    """Changes when a recommendation has to be worked out again."""
    b = project.build
    return repr((id(project), sorted((k, c.include, c.audio, c.subs) for k, c in b.titles.items()), b.include_menus,
                 b.cdr_minutes, b.allow_multi_disc, getattr(b, "fill_disc", True), b.video_kbps, b.video_width,
                 b.video_height, b.audio_rate, b.deinterlace))


def suggested(rec, project, output_chosen: bool) -> tuple[str, str]:
    """(profile, output) to advise: who has picked the kind of disc gets the best profile for that kind."""
    out = project.build.output
    best = rec.get("for_output", {}).get(out)
    if best and (output_chosen or "output" in project.extra.get("chosen", [])):
        return best, out
    return rec["profile"], rec["output"]


def same_as(rec, profile: str, output: str) -> list[str]:
    """The other presets that give the same disc for this DVD."""
    mine = rec["options"].get((profile, output))
    if not mine or not mine["fits"]:
        return []
    said = mine.get("same_as")
    if said is not None:
        return [x[0] if isinstance(x, tuple) else x for x in ([said] if isinstance(said, str) else said) if x]
    what = ("discs", "disc_bytes", "width", "height", "kbps", "audio_rate")
    return [p for p in PROFILES if p != profile and (r := rec["options"].get((p, output))) and r["fits"]
            and all(r.get(k) == mine.get(k) for k in what)]


def one_disc_preset(rec, output: str) -> str | None:
    """The preset to offer instead of splitting."""
    return next((p for p in ("balanced", "content") if not rec or rec["options"][p, output]["fits"]), None)


def describe(row) -> str:
    """One line about what a choice gives for this disc."""
    if not row["fits"]:
        return "Does not fit."
    cap = row["capacity"]
    size = max(row["disc_bytes"], default=0)
    text = f"{row['discs']} disc{'s' * (row['discs'] != 1)}, {report.size_text(size)} of {report.size_text(cap)}"
    if row["width"]:
        text += f", {row['width']}x{row['height']}"
    return text + (f", {row['quality']}" if row["quality"] else "")


def _stand_in(backend, project) -> dict:
    options = {}
    for output in OUTPUTS:
        for profile in PROFILES:
            p = model.Project.from_json(project.to_json())
            p.build.output, p.build.profile = output, profile
            e = backend.estimate(p)
            ids = {t.id for t in p.titles}
            main = max((x for x in e.plans if x.id in ids), key=lambda x: x.duration_ms, default=None)
            quality, w, h, kbps = "", 0, 0, 0
            if main:
                w, h, kbps = main.width, main.height, main.video_kbps
                bpp = kbps * 1000 / max(1, w * h * main.fps_num / (main.fps_den or 1))
                quality = "very good" if bpp >= .2 else "good" if bpp >= .13 else "fair" if bpp >= .08 else "poor"
            warning = "The picture will be poor." if quality == "poor" else ""
            if e.discs > 1:
                warning = f"This needs {e.discs} discs. " + warning
            if not e.fits:
                warning = "This does not fit."
            options[profile, output] = {"discs": e.discs, "disc_bytes": e.disc_bytes, "capacity": e.capacity_bytes,
                                        "fits": e.fits, "width": w, "height": h, "kbps": kbps, "quality": quality,
                                        "warning": warning.strip()}
    output = project.build.output

    def rank(profile):
        r = options[profile, output]
        return (not r["fits"], r["quality"] == "poor", r["discs"], PROFILES.index(profile))
    best = min(PROFILES, key=rank)
    r = options[best, output]
    why = ("Nothing fits: leave something out." if not r["fits"] else
           f"It gives the best picture that needs {'only one disc' if r['discs'] == 1 else str(r['discs']) + ' discs'}.")
    return {"profile": best, "output": output, "why": why, "options": options}


def compute(backend, project) -> dict:
    real = getattr(backend, "recommend", None)
    if real:
        try:
            return real(project)
        except ImportError:
            pass
    return _stand_in(backend, project)

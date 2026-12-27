"""The only door to the converter's public API (docs/ARCHITECTURE.md). Imports are lazy so that the window opens even
when a part is broken, and tests can pass a fake object with the same methods. No Qt here: cli.py uses it too."""
from __future__ import annotations
import logging, shutil
from pathlib import Path

# Used only if media.limits cannot be read: (low, high) of the advanced overrides.
FALLBACK_LIMITS = {"video_kbps": (300, 6000), "video_width": (160, 640), "video_height": (128, 480),
                   "audio_rate": (22050, 32000, 44100)}


class Backend:
    def analyze(self, iso, progress=None, cancel=None):
        from dvdreamcast import dvd
        return dvd.analyze(iso, progress=progress, cancel=cancel)

    def estimate(self, project):
        from dvdreamcast import build
        return build.estimate(project)

    def build(self, project, work_dir, progress=None, cancel=None):
        from dvdreamcast import build
        return build.build(project, work_dir, progress=progress, cancel=cancel)

    def recommend(self, project):
        from dvdreamcast.build.recommend import recommend
        return recommend(project)

    def splits(self, project) -> list[tuple]:
        """Where titles go on to the next disc: (title, chapter, at a chapter start?, ms, disc that follows).
        Worked out like the estimate; empty when it cannot be (never raises)."""
        try:
            from dvdreamcast.build import plan
            items = plan.table_items(project)
            over = plan.menu_overhead(project)[1] + plan.RESERVE + plan.player_size()
            solved = plan.solve(project, items, over)
            out = []
            for it, parts in zip(items, solved.parts):
                for first, _, disc in parts[1:]:
                    ms = first / max(1, parts[-1][1]) * it.seconds * 1000
                    starts = [c.start_ms for c in it.title.chapters] or [0]
                    near = min(range(len(starts)), key=lambda k: abs(starts[k] - ms))
                    if near and abs(starts[near] - ms) < 5000:
                        out.append((it.title, near, True, starts[near], disc))
                    else:
                        out.append((it.title, sum(s <= ms for s in starts), False, ms, disc))
            return out
        except Exception as e:
            logging.getLogger("dvdreamcast").info("split position not known: %s", e)
            return []

    def validate(self, image):
        from dvdreamcast import image as img
        return img.validate_image(image)

    def report(self, project, result, out_dir):
        from dvdreamcast import report
        return report.write(project, result, out_dir)

    def limits(self) -> dict:
        """Ranges of the advanced settings: no higher than what the player decodes in real time (media.limits)."""
        out = dict(FALLBACK_LIMITS)
        try:
            from dvdreamcast.media import limits
            best = [limits.max_format(fps, a, "quality") for fps in (24, 25, 30) for a in ("4:3", "16:9")]
        except (ImportError, AttributeError, KeyError, ValueError) as e:
            logging.getLogger("dvdreamcast").warning("player limits not available: %s", e)
            return out
        for i, key in enumerate(("video_width", "video_height", "video_kbps")):
            out[key] = (out[key][0], max(b[i] for b in best))
        return out

    def ffmpeg(self) -> str | None:
        try:
            from dvdreamcast.media import tools
            f = tools.find_ffmpeg()
            return str(f[0] if isinstance(f, (tuple, list)) else f) if f else None
        except Exception:
            return None

    def menu_thumbnail(self, iso, menu, out_png) -> bool:
        """The menu as the player first shows it: the picture, the subpicture overlay and the default button in its
        selected state, as PNG. False when there is no picture (never raises)."""
        try:
            from dvdreamcast.media import menus, source
            raw = Path(out_png).with_suffix(".frame.png")
            menus._still(iso, source.scan(iso, menu.cells), menu, raw, None)
            ok = _highlight(iso, menu, raw, Path(out_png))
            raw.unlink(missing_ok=True)
            return ok
        except Exception as e:           # a missing preview must never stop anything
            logging.getLogger("dvdreamcast").info("no preview for menu %s: %s", menu.id, e)
            return False


def _highlight(iso, menu, frame: Path, out: Path) -> bool:
    import numpy as np
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QImage
    from dvdreamcast.media import subs
    height = 576 if menu.video.height in (576, 288) else 480           # the raster of the subpictures
    img = QImage(str(frame))
    if img.isNull():
        return False
    img = img.scaled(720, height, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation) \
             .convertToFormat(QImage.Format.Format_RGB888)
    rgb = np.frombuffer(img.constBits(), np.uint8).reshape(height, img.bytesPerLine())[:, :2160] \
            .reshape(height, 720, 3).astype(np.float32)
    try:
        ev = subs.menu_event(iso, menu)
        if ev is not None:
            over = subs.colours(menu.palette, ev.color, ev.contrast)[ev.pixels]      # premultiplied RGBA
            if menu.buttons:
                b = menu.buttons[min(max(menu.default_button, 0), len(menu.buttons) - 1)]
                bx, by = 720 / menu.video.width, height / menu.video.height
                x0, x1 = max(round(b.x0 * bx) - ev.x, 0), min(round((b.x1 + 1) * bx) - ev.x, ev.w)
                y0, y1 = max(round(b.y0 * by) - ev.y, 0), min(round((b.y1 + 1) * by) - ev.y, ev.h)
                if x1 > x0 and y1 > y0:
                    over[y0:y1, x0:x1] = subs.colours(menu.palette, b.select_color,
                                                      b.select_alpha)[ev.pixels[y0:y1, x0:x1]]
            w, h = min(ev.w, 720 - ev.x), min(ev.h, height - ev.y)
            part, o = rgb[ev.y:ev.y + h, ev.x:ev.x + w], over[:h, :w]
            part[:] = o[..., :3] * 255 + part * (1 - o[..., 3:])
    except Exception as e:                # show the picture even if the overlay cannot be read
        logging.getLogger("dvdreamcast").info("no highlight for menu %s: %s", menu.id, e)
    data = np.ascontiguousarray(rgb.clip(0, 255).astype(np.uint8))
    shown = QImage(data.data, 720, height, 2160, QImage.Format.Format_RGB888)
    size = (640, 360) if menu.video.aspect == "16:9" else (640, 480)
    return shown.scaled(*size, Qt.AspectRatioMode.IgnoreAspectRatio,
                        Qt.TransformationMode.SmoothTransformation).save(str(out))


def unreported_notes(project, estimate) -> list[str]:
    """What the analysis could not keep or had to approximate and the estimate does not already say."""
    said = set(estimate.compromises) | set(estimate.warnings) | set(estimate.removed)
    return [n for n in dict.fromkeys(project.source.notes + project.nav.notes) if n not in said]


def plan_lines(project, estimate) -> list[str]:
    """One line per title: the picture and sound that are planned."""
    from dvdreamcast import report
    titles = {t.id: t for t in project.titles}
    out = []
    for p in estimate.plans:
        t = titles.get(p.id)
        if not t:
            continue
        line = (f"{p.name or t.name}: {t.video.width}x{t.video.height} on the DVD, {p.width}x{p.height} on the disc, "
                f"{report.fps_text(p.fps_num, p.fps_den)}, picture {p.video_kbps} kbit/s")
        out.append(line + (f", sound {p.audio_rate / 1000:g} kHz" if p.audio_rate else ", no sound"))
    return out


def split_sentences(project, discs: int, points) -> list[str]:
    """What splitting means for the viewer."""
    from dvdreamcast import report
    main = max((t for t in project.titles if t.id in project.build.titles and project.build.titles[t.id].include),
               key=lambda t: t.duration_ms, default=None)
    out = [f"This DVD will be split over {discs} discs. You will be asked to change discs while watching."]
    for title, chapter, at_start, ms, _ in points:
        h, m = divmod(int(ms // 60000), 60)
        when = f"about {h} h {m:02} min" if h else f"about {m} min"
        where = f"after chapter {chapter}" if at_start else f"in chapter {chapter}"
        who = "the film" if title is main else title.name
        out.append(f"You change discs {where} of {who}, {when} in.")
    out.append("Choosing a video that is on another disc also asks you to change.")
    return out


def disc_contents(project, plans, discs: int) -> list[str]:
    """Which videos are on which disc."""
    ids = {t.id for t in project.titles}
    out = []
    for i in range(1, discs + 1):
        names = []
        for p in plans:
            if p.id in ids and i in p.discs:
                part = f" (part {p.discs.index(i) + 1} of {len(p.discs)})" if len(p.discs) > 1 else ""
                names.append(p.name + part)
        out.append(f"Disc {i}: " + (", ".join(names) or "menus only"))
    return out


def targets(project, discs: int) -> list[Path]:
    """The image files a build with this many discs writes (the naming of build.engine.images)."""
    from dvdreamcast.image.gdi import safe_stem
    out = Path(project.build.output_dir or ".").resolve()
    name = project.build.output_name or project.disc_title()
    found = []
    for d in range(1, discs + 1):
        stem = safe_stem(name + (f" (disc {d} of {discs})" if discs > 1 else ""))
        found.append(out / stem / "disc.gdi" if project.build.output == "gdi" else out / f"{stem}.cdi")
    return found


def will_replace(project, discs: int) -> list[Path]:
    """Existing images a build would overwrite. An interrupted build of this project may replace its own."""
    if work_dir(project).is_dir():
        return []
    return [p for p in targets(project, discs) if p.exists()]


def work_dir(project) -> Path:
    """Intermediate files of a build live next to the output, stable per project, so an interrupted build resumes."""
    return Path(project.build.output_dir or ".").resolve() / f"dvdreamcast-work-{project.project_id & 0xFFFFFFFF:08x}"


def tidy(project, result, out_dir) -> None:
    """After a good build: keep the log next to the disc and remove the (large) work folder."""
    work = work_dir(project)
    if not (result.ok and result.images and work.is_dir()) or project.extra.get("keep_work") \
            or any(work in Path(i).resolve().parents for i in result.images):
        return
    log = Path(result.log_path) if result.log_path else None
    if log and log.is_file():
        first = Path(result.images[0])                       # a GDI is always disc.gdi, its folder has the name
        kept = Path(out_dir).resolve() / f"{first.parent.name if first.suffix.lower() == '.gdi' else first.stem}_build.log"
        try:
            shutil.copyfile(log, kept)
        except OSError:
            return
        result.log_path = str(kept)
    shutil.rmtree(work, ignore_errors=True)


def user_error(e: BaseException) -> str | None:
    """The message of errors that are written for users; None for program faults."""
    if {c.__name__ for c in type(e).__mro__} & {"DvdError", "BuildError", "ProjectError", "ImageError", "MediaError"}:
        return str(e)
    if isinstance(e, OSError):
        if e.errno == 28:
            return "The disk is full. Free some space in the output folder, then try again."
        name = f": {e.filename}" if e.filename else ""
        return f"A file could not be read or written{name} ({e.strerror or e})."
    return None

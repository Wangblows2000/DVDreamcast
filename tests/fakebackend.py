"""A stand-in for gui.backend.Backend, used by the GUI, CLI and report tests only."""
from __future__ import annotations
import time
from pathlib import Path
from dvdreamcast import model, report
from dvdreamcast.gui.backend import FALLBACK_LIMITS
from dvdreamcast.results import BuildResult, Check, Estimate, MediaPlan, TrackResult


class Cancelled(Exception):
    pass


class DvdError(Exception):
    pass


class BuildError(Exception):
    pass


def project(iso, many=False) -> model.Project:
    v = model.VideoInfo("PAL", 720, 576, 25, 1, "4:3", 16, 15)
    n = 20 if many else 2
    audio = [model.AudioTrack(index=i, logical=i, lang=["en", "de", "fr", "es"][i % 4], channels=6 if i == 0 else 2,
                              name="Director and cast commentary with a rather long description" if i == 1 else "",
                              commentary=i == 1) for i in range(min(n, 8))]
    subs = [model.SubTrack(index=i, logical=i, lang=["en", "de", "fr", "es", "it", "nl", "sv", "fi"][i % 8])
            for i in range(n)]
    long = "THE_EXTREMELY_LONG_AND_UNBROKEN_TITLE_OF_A_HOLIDAY_FILM_FROM_NINETEEN_NINETY_SEVEN_REMASTERED"
    titles = [model.Title(id="t001", number=1, name=long if many else "Title 1", kind="feature",
                          kind_reason="The longest video on the disc.", duration_ms=1418000, video=v,
                          chapters=[model.Chapter(i + 1, i * 280000) for i in range(5)], audio=audio, subs=subs),
              model.Title(id="t002", number=2, name="Making of", kind="extra", kind_reason="Short, reached from the "
                          "extras menu.", duration_ms=93000, video=v, chapters=[model.Chapter()],
                          audio=[model.AudioTrack(lang="en")])]
    ntsc = model.VideoInfo()
    menus = [model.Menu(id=f"m{i:03d}", name=name, video=ntsc, cells=[model.Cell(16 + i, 2000)],
                        buttons=[model.Button() for _ in range(i + 1)])
             for i, name in enumerate(["Title menu", "Audio menu", "Chapter menu", "Bonus menu"])]
    return model.Project(name=long if many else "Nanacast <b>", project_id=0x1234ABCD,
                         source=model.Source(path=str(iso), size=Path(iso).stat().st_size, volume_id="NANACAST"),
                         titles=titles, menus=menus,
                         nav=model.Navigation(notes=["A random choice on the disc always takes the first option."]))


class FakeBackend:
    def __init__(self, delay=0.0, many=False):
        self.delay, self.many = delay, many
        self.fail: dict[str, Exception] = {}       # "analyze" / "estimate" / "build" / "report" -> raise this
        self.fits = True
        self.built = []

    def _raise(self, what):
        if what in self.fail:
            raise self.fail[what]

    def _work(self, progress, cancel, steps):
        for i, s in enumerate(steps):
            if cancel is not None and cancel.is_set():
                raise Cancelled()
            if progress:
                progress(i / len(steps), s)
            time.sleep(self.delay)

    def analyze(self, iso, progress=None, cancel=None):
        self._work(progress, cancel, ["Reading the disc structure", "Exploring the menus"] * 5)
        self._raise("analyze")
        return project(iso, self.many)

    def estimate(self, p):
        self._raise("estimate")
        e = Estimate(output=p.build.output, capacity_bytes=1_100_000_000 if p.build.output == "gdi" else 700_000_000,
                     seconds_estimate=600, fits=self.fits)
        for t in p.titles:
            c = p.build.titles[t.id]
            if not c.include:
                e.removed.append(f"{t.name}")
                continue
            kbps = {"quality": 3500, "balanced": 2500, "content": 1500}[p.build.profile]
            akbps = 350 * len(c.audio)
            size = int(t.duration_ms / 1000 * (kbps + akbps) * 125)
            e.plans.append(MediaPlan(t.id, t.name, 640, 480, 25, 1, kbps, 44100, akbps, "none", False,
                                     t.duration_ms, size, [1]))
        e.total_bytes = sum(x.bytes for x in e.plans)
        e.discs = max(1, -(-e.total_bytes // e.capacity_bytes))
        e.disc_bytes = [e.total_bytes // e.discs] * e.discs
        e.compromises.append("Audio with 6 channels is mixed down to stereo.")
        return e

    def build(self, p, work_dir, progress=None, cancel=None):
        Path(work_dir).mkdir(parents=True, exist_ok=True)
        steps = [f"Converting video of {p.titles[0].name} ({i * 10} %)" for i in range(11)] + \
                ["Converting audio", "Writing the disc image", "Checking the disc"]
        self._work(progress, cancel, steps)
        self._raise("build")
        self.built.append(p)
        out = Path(p.build.output_dir)
        image = out / f"{report.safe_name(p.build.output_name)}.{p.build.output}"
        image.write_text("fake")
        e = self.estimate(p)
        r = BuildResult(ok=True, images=[str(image)], estimate=e, plans=e.plans, seconds=321,
                        actual_bytes=[int(b * 0.97) for b in e.disc_bytes], removed=list(e.removed),
                        menus_reconstructed=[m.id for m in p.menus[:-1]] if p.build.include_menus else [],
                        unsupported=["Camera angle switching"], modified=["Menu animation is shortened <script>"])
        for t in p.titles:
            c = p.build.titles[t.id]
            for a in t.audio:
                if c.include and a.index in c.audio:
                    r.tracks.append(TrackResult(t.id, "audio", a.index, a.lang, a.name, report.audio_format(a),
                                                "IMA ADPCM stereo, 44100 Hz", True,
                                                ["resampled 48000 to 44100 Hz"]))
            for s in t.subs:
                if c.include and s.index in c.subs:
                    r.tracks.append(TrackResult(t.id, "sub", s.index, s.lang, s.name, "DVD bitmaps",
                                                "16-colour bitmaps", True, [], 120))
        r.checks = [Check("Manifest structure", True), Check("All files readable", True),
                    Check("Unused space", False, "12 MB could be reclaimed", "warning")]
        return r

    def validate(self, image):
        return [Check("Image can be read", Path(image).read_text() == "fake")]

    def report(self, p, result, out_dir):
        self._raise("report")
        return report.write(p, result, out_dir)

    def limits(self):
        return dict(FALLBACK_LIMITS)

    def menu_thumbnail(self, iso, menu, out_png):
        sector, width = menu.cells[0].first_sector, 192
        from PIL import Image, ImageDraw
        im = Image.new("RGB", (width, width * 3 // 4), ((sector * 53) % 200, 60, 140))
        ImageDraw.Draw(im).rectangle((20, 90, 170, 120), fill=(240, 200, 60))
        im.save(out_png)
        return True

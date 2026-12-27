"""Engine and report: sound faults, menu loops with an intro, title names, manifest limit, locks, filler, log."""
import copy, dataclasses, json, subprocess, sys, threading
from fractions import Fraction
import numpy as np
import pytest
import dvdsynth
from dvdreamcast import build, image, model, report
from dvdreamcast.build import dcv, engine, manifest, plan
from dvdreamcast.image import cdi, common, gdi
from dvdreamcast.media import adpcm, audio, menus, source, subs, tools
from dvdreamcast.results import BuildResult, Estimate, MediaPlan

DTS = ["dca", "-strict", "-2"]


def flash(path, seconds, clock, ch, codec="ac3"):
    if codec == "ac3":
        return dvdsynth.flash_vob(path, seconds, clock, ch)
    real = dvdsynth.vob                                       # the DTS encoder needs more than the helper's 192 kbit/s
    dvdsynth.vob = lambda p, a, t, c=0: real(p, ["768k" if x == "192k" else x for x in a], t, c)
    try:
        return dvdsynth.flash_vob(path, seconds, clock, ch, codec)
    finally:
        dvdsynth.vob = real


@pytest.mark.parametrize("order", [(2, 6), (6, 2)])
def test_dts_with_stereo_and_surround_parts_keeps_levels(tmp_path, order):
    v = [flash(tmp_path / f"{k}.vob", 2, k * 5_000_000, ch, DTS) for k, ch in enumerate(order)]
    cells = dvdsynth.iso(tmp_path / "x.iso", v, [2000, 2000])
    audio.encode(tmp_path / "x.iso", source.scan(tmp_path / "x.iso", cells), 0x88, 6, 44100, [(0, 174)], [tmp_path / "a.wav"])
    x = abs(adpcm.decode(adpcm.blocks_of_wav(tmp_path / "a.wav", 2), 2).astype(int))[:, 0]
    level = dict(zip(order, (x[:80000].max(), x[86000:].max())))
    assert 15000 < level[2] < 18000 and level[6] > 25000


def test_damaged_and_missing_sound_is_counted(tmp_path):
    good = flash(tmp_path / "a.vob", 8, 0, 2)
    d = bytearray(good)
    packs = [o for o in range(0, len(d), 2048) if d[o + 17] == 0xBD]
    for o in packs[10:20]:
        d[o + 400:o + 900] = np.random.default_rng(o).integers(0, 256, 500, dtype=np.uint8).tobytes()
    hole = bytearray(good)
    for o in packs[len(packs) // 4:len(packs) // 4 * 3]:
        hole[o + 17] = 0xBE                                   # padding instead of sound
    out = []
    for data in (good, d, hole):
        cells = dvdsynth.iso(tmp_path / "x.iso", [bytes(data)], [8000])
        found = {}
        assert audio.encode(tmp_path / "x.iso", source.scan(tmp_path / "x.iso", cells), 0x80, 2, 44100, [(0, 347)], [tmp_path / "a.wav"], found=found) > 0
        out.append((found["damaged"], found["missing"]))
    assert out[0] == (0, 0) and out[1][0] >= 5 and out[1][1] == 0 and 3 < out[2][1] < 5, out


@pytest.mark.parametrize("still", [False, True])
def test_menu_loop_leaves_the_intro_out(tmp_path, still):
    v = [flash(tmp_path / "a.vob", s, c, 2) for s, c in ((1, 0), (2, 5_000_000))]
    cells = dvdsynth.iso(tmp_path / "x.iso", v, [1000, 2000])
    m = model.Menu("m001", video=model.VideoInfo("PAL", 720, 576, 25, 1), cells=cells, duration_ms=3000, still=still, has_audio=True,
                   audio=[model.AudioTrack()], loops=True, loop_start_ms=1000)
    fact, say = menus.convert(tmp_path / "x.iso", m, 1, (320, 240), Fraction(25), 500, tmp_path, tmp_path / "M001.DCV", 0)
    assert fact.loop_ms == 1000 and "once" in say
    with dcv.Reader(tmp_path / "M001.DCV") as r:
        assert 1000 in [round(f * 1000 * r.fps_den / r.fps_num) for _, f in r.index]
    assert all(c.ok for c in dcv.verify(tmp_path / "M001.DCV"))
    p = model.Project(titles=[model.Title()], menus=[m], nav=model.Navigation(0, 0, [model.NavNode("menu", menu="m001")]))
    dcm, dci, _ = manifest.compile_project(p, [manifest.TitleFacts("t001", 5000, [(0, 5000, 1)], [0])], [fact])
    assert manifest.parse(dcm)["menus"][0][5] == 1000 and all(c.ok for c in manifest.verify(dcm, dci))


def small(kinds, buttons=1, nodes=1):
    names = [f"Title {i + 1}" for i in range(len(kinds))]
    p = model.Project(titles=[model.Title(id=f"t{i + 1:03d}", number=i + 1, name=n, kind=k) for i, (n, k) in enumerate(zip(names, kinds))],
                      menus=[model.Menu("m001", buttons=[model.Button()] * buttons)])
    p.nav = model.Navigation(0, 0, [model.NavNode("menu", menu="m001", button=i % buttons, targets=[0] * buttons) for i in range(nodes)])
    return p, [manifest.TitleFacts(t.id, 5000, [(0, 5000, 1)], [0]) for t in p.titles], [manifest.MenuFacts("m001", 1, 500, None, [(None,) * 3] * buttons)]


def test_titles_show_their_kind_on_the_console():
    p, t, m = small(["feature", "extra", "other", "extra"])
    p.titles[3].name = "Making of"
    d = manifest.parse(manifest.compile_project(p, t, m)[0])
    assert [manifest.string(d, x[0]) for x in d["titles"]] == ["Title 1", "Title 2 (bonus)", "Title 3 (other)", "Making of"]
    p, t, m = small(["extra"])
    d = manifest.parse(manifest.compile_project(p, t, m)[0])
    assert manifest.string(d, d["titles"][0][0]) == "Title 1" and p.titles[0].name == "Title 1"


def test_equal_target_lists_are_shared_and_a_huge_manifest_is_refused(monkeypatch):
    p, t, m = small(["feature"], 30, 500)
    dcm, dci, _ = manifest.compile_project(p, t, m)
    assert len(manifest.parse(dcm)["targets"]) == 30 and all(c.ok for c in manifest.verify(dcm, dci))
    monkeypatch.setattr(manifest, "MAX_FILE", len(dcm) - 1)
    bad = [c for c in manifest.verify(dcm, dci) if not c.ok]
    assert bad and bad[0].level == "error" and "too large" in bad[0].detail


def test_one_build_per_working_folder(tmp_path):
    a = engine.WorkLock(tmp_path)
    with pytest.raises(build.BuildError, match="already working"):
        engine.WorkLock(tmp_path)
    a.close()
    # a program that dies without cleaning up leaves the file, not the lock
    code = f"import os,sys; sys.path.insert(0, {str(model.__file__.rsplit('/', 2)[0])!r})\nfrom pathlib import Path\n" \
           f"from dvdreamcast.build import engine\nk = engine.WorkLock(Path({str(tmp_path)!r})); os._exit(9)"
    assert subprocess.run([sys.executable, "-c", code]).returncode == 9 and (tmp_path / "build.lock").exists()
    engine.WorkLock(tmp_path).close()


@pytest.fixture
def tiny(tmp_path, monkeypatch):
    f = tmp_path / "player.bin"
    f.write_bytes(b"DVDCFMT 1.0\0" + bytes(5000))
    monkeypatch.setattr(plan, "player_file", lambda: f)
    c = dvdsynth.iso(tmp_path / "x.iso", [flash(tmp_path / "a", 3, 0, 2)], [3000])
    p = model.Project(name="Tiny", source=model.Source(str(tmp_path / "x.iso"), (tmp_path / "x.iso").stat().st_size))
    p.titles = [model.Title(name="Film", duration_ms=3000, video=model.VideoInfo("PAL", 720, 576, 25, 1), cells=c, audio=[model.AudioTrack()],
                            chapters=[model.Chapter(1, 0), model.Chapter(2, 1000), model.Chapter(3, 1000)])]
    p.nav = model.Navigation(0, None, [model.NavNode("play", title="t001")])
    p.default_choices()
    p.build.output_dir = str(tmp_path / "out")
    p.build.fill_disc = False
    return p


def test_report_log_and_time(tiny, tmp_path):
    ev = threading.Event()
    with pytest.raises(build.Cancelled):                      # cancelled during the very last check
        build.build(tiny, tmp_path / "w", lambda f, m: ev.set() if m.endswith("disc image") and "Checking" in m else None, ev)
    before = json.loads((tmp_path / "w" / "elapsed.json").read_text())
    r = build.build(tiny, tmp_path / "w")
    assert r.ok and r.seconds > before > 0 and not (tmp_path / "w" / "elapsed.json").exists()
    log = (tmp_path / "w" / "build.log").read_text(encoding="utf-8")
    assert "ffmpeg version" in log and "crc" in log and "DVDreamcast" in log
    text = json.dumps(report._sections(tiny, r))
    assert "2 of 3 chapter points" in text and "shown as 640 x 480" in text and "of content" in text and "of filler" in text


def test_report_states_the_filler():
    r = BuildResult(True, estimate=Estimate(capacity_bytes=1_000_000_000), actual_bytes=[400_000_000])
    r.filler_bytes = [600_000_000]
    r.plans = [MediaPlan("t001", "A", 512, 288, 25, 1, letterboxed_on_4_3=True)]
    t2 = model.Title(id="t002", name="B", video=model.VideoInfo(scan="interlaced"))
    text = json.dumps(report._sections(model.Project(titles=[model.Title(name="A"), t2]), r))
    assert "40.0 % of 1.00 GB" in text and "600 MB of filler = 100.0 % of the disc is used" in text
    assert "shown as 640 x 360" in text and "4:3, interlaced" in text


@pytest.mark.parametrize("kind", ["gdi", "cdi"])
def test_content_size_is_measured_in_the_image(tmp_path, monkeypatch, kind):
    files = [("1ST_READ.BIN", bytes(3000)), ("A.DAT", bytes(2048 * 400))]
    f = image.make_gdi(files, tmp_path, "x", "x") if kind == "gdi" else image.make_cdi(files, tmp_path / "x.cdi", "x")
    assert engine.space_in_image(f) == (image.capacity("gdi") if kind == "gdi" else 402 * 2048)
    if kind == "gdi":                                         # always has the full size
        return
    for m in (common, gdi, cdi):                              # a filled image, on a small disc
        monkeypatch.setattr(m, "capacity", lambda *a: 1000 * 2048)
    f = image.make_gdi(files, tmp_path, "y", "x", fill=True) if kind == "gdi" else image.make_cdi(files, tmp_path / "y.cdi", "x", fill=True)
    assert engine.space_in_image(f) == 1000 * 2048


def test_image_errors_are_logged(tiny, tmp_path, monkeypatch):
    def fail(*a, **k):
        raise image.ImageError("no room at the inn")
    monkeypatch.setattr(image, "make_gdi", fail)
    with pytest.raises(build.BuildError, match="inn"):
        build.build(tiny, tmp_path / "w")
    assert "ERROR" in (log := (tmp_path / "w" / "build.log").read_text()) and "inn" in log


def test_two_discs_say_where_the_film_is_cut(tiny, tmp_path, monkeypatch):
    c = dvdsynth.iso(tmp_path / "x.iso", [flash(tmp_path / "b", 8, 0, 2)], [8000])
    t = tiny.titles[0]
    tiny.source.size = (tmp_path / "x.iso").stat().st_size
    t.cells, t.duration_ms, t.chapters = c, 8000, [model.Chapter(1, 0), model.Chapter(2, 4000)]
    tiny.build.profile, tiny.build.audio_rate = "quality", 44100
    one = build.build(tiny, tmp_path / "w0").actual_bytes[0]
    monkeypatch.setattr(plan, "RESERVE", 512 << 10)
    for m in (plan, image):
        monkeypatch.setattr(m, "capacity", lambda *a: one + (512 << 10) - 60_000)
    r = build.build(tiny, tmp_path / "w")
    assert r.ok and len(r.images) == 2 <= r.estimate.discs
    assert any("start of chapter 2 at 0:04: disc 1 ends" in s for s in r.modified), r.modified


def test_no_disc_is_added_to_the_estimate(tiny, tmp_path, monkeypatch):
    """When nothing helps, the build stops with a message instead of making another disc."""
    tiny.build.profile = "quality"
    monkeypatch.setattr(engine.plan, "pack", lambda *a, **k: None)
    monkeypatch.setattr(engine.plan, "solve", lambda p, items, over, *a, **k: plan.Plan([(320, 240)], [500], 44100, 1, 0.1, 0, [[(0, 6, 1)]], [1000]))
    monkeypatch.setattr(engine.plan, "estimate", lambda p: Estimate(capacity_bytes=10 ** 9, total_bytes=1000, discs=1))
    rates = []
    real = engine._Build.encode_video
    monkeypatch.setattr(engine._Build, "encode_video", lambda self, j, size, k, again=False: (rates.append(k), real(self, j, size, k, again)))
    with pytest.raises(build.BuildError, match="do not fit on the disc"):
        build.build(tiny, tmp_path / "w")
    assert len(rates) == 6 and rates == sorted(rates, reverse=True) and rates[-1] < rates[0]


def test_space_left_by_a_simple_title_goes_to_the_others(tmp_path, monkeypatch):
    """A black title does not use its bitrate; the noisy one gets what is left, on the same single disc."""
    f = tmp_path / "player.bin"
    f.write_bytes(b"DVDCFMT 1.0\0" + bytes(5000))
    monkeypatch.setattr(plan, "player_file", lambda: f)
    enc = ["-t", 6, "-c:v", "mpeg2video", "-b:v", "7M", "-g", 12]
    v = [dvdsynth.vob(tmp_path / "a", ["-f", "lavfi", "-i", "color=black:s=720x576:r=25", *enc], 540000),
         dvdsynth.vob(tmp_path / "b", ["-f", "lavfi", "-i", "testsrc2=s=720x576:r=25,noise=alls=30:allf=t", *enc], 540000)]
    c = dvdsynth.iso(tmp_path / "x.iso", v, [6000, 6000])
    p = model.Project(name="Two", source=model.Source(str(tmp_path / "x.iso"), (tmp_path / "x.iso").stat().st_size))
    vi = model.VideoInfo("PAL", 720, 576, 25, 1)
    p.titles = [model.Title(id=f"t00{i + 1}", name=n, duration_ms=6000, video=vi, cells=[c[i]], chapters=[model.Chapter()]) for i, n in enumerate(("Black", "Noise"))]
    p.nav = model.Navigation(0, None, [model.NavNode("play", title="t001")])
    p.default_choices()
    p.build.output_dir, p.build.allow_multi_disc = str(tmp_path / "out"), False
    room, full = 1_300_000, image.capacity("gdi")
    monkeypatch.setattr(plan, "RESERVE", 512 << 10)
    for m in (plan, image, cdi, common, gdi):
        monkeypatch.setattr(m, "capacity", lambda *a: (room + (512 << 10) + plan.player_size()) // 2048 * 2048)
    rates = []
    real = engine._Build.encode_video
    monkeypatch.setattr(engine._Build, "encode_video", lambda self, j, size, k, again=False: (rates.append((j.title.name, k)), real(self, j, size, k, again)))
    r = build.build(p, tmp_path / "w")
    noise = [k for n, k in rates if n == "Noise"]
    black = [k for n, k in rates if n == "Black"]
    assert r.ok and len(r.images) == 1 and noise[-1] > 1.3 * noise[0] and black[0] == black[-1], rates
    assert any("Black: the picture needed only" in s for s in r.modified) and not any("Noise: the picture needed" in s for s in r.modified)
    assert engine.space_in_image(r.images[0]) == full and r.actual_bytes[0] <= image.capacity()

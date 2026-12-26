import copy, dataclasses, json, threading, time
from fractions import Fraction
import numpy as np
import pytest
import dvdsynth, make_fixture
from dvdreamcast import build, image, model
from dvdreamcast.build import dcv, engine, manifest, plan
from dvdreamcast.media import adpcm, tools, video

ok = lambda checks: [c for c in checks if not c.ok]


@pytest.fixture(scope="module")
def fix(tmp_path_factory):
    d = tmp_path_factory.mktemp("fix")
    p, checks = make_fixture.make(d, 12)
    assert not ok(checks), ok(checks)
    return d, p


# ---- .DCV ----
def test_dcv_content(fix):
    d, _ = fix
    with dcv.Reader(d / "T001_01.DCV") as r:
        assert (r.width, r.height, r.frame_count, r.audio_channels[:3]) == (512, 384, 300, (2, 1, 0))
        starts = [f for _, f in r.index]
        assert 0 in starts and 200 in starts                               # chapters begin chunks
        fr = np.diff(starts)
        assert fr.min() >= 6 and fr.max() <= 30
        cs = list(r.chunks())
        a = np.concatenate([c["audio"][1][1] for c in cs])
        assert len(a) == dcv.blocks_needed(300, 25, 1, 44100)
        x = adpcm.decode(a, 1)[:, 0].astype(float)[:44100 * 12]            # 1000 Hz, on for 1/8 s twice a second
        on = np.sqrt((x.reshape(-1, 441) ** 2).mean(1)) > 3000
        assert on[:12].all() and not on[14:49].any() and on[51:61].all()
        # an event is in every chunk it touches, with one id
        seen = [(c["first"], e.id, e.start_ms, e.end_ms) for c in cs for e in c["subs"][0]]
        for f, c in ((c["first"], c) for c in cs):
            t0, t1 = f * 40, (f + c["frames"]) * 40
            assert {e.id for e in c["subs"][0]} == {i for _, i, s, e in seen if s < t1 and e > t0}
    n, msg = video.decode_check(dcv.extract_video(d / "T001_01.DCV"))
    assert (n, msg) == (300, "")


def test_dcv_parts(fix, tmp_path):
    d, _ = fix
    m = tmp_path / "v.m1v"
    m.write_bytes(b"".join(dcv.extract_video(d / "T001_01.DCV")))
    ev = dcv.SubEvent(7000, 9000, *make_fixture.text_bitmap("x", 480))
    for k, (a, b) in enumerate(((0, 200), (200, 300))):
        f = tmp_path / f"p{k}.DCV"
        dcv.write(f, m, width=512, height=384, fps_num=25, fps_den=1, start_ms=a * 40, frames=(a, b), subs=[[ev]], chapter_frames=[0, 200],
                  audio=[np.zeros((b - a) * 1764 + 2000, np.int16)], audio_rate=44100)
        assert not ok(dcv.verify(f))
        with dcv.Reader(f) as r:
            assert r.frame_count == b - a and r.start_ms == a * 40
            assert any(e.start_ms == 7000 for c in r.chunks() for e in c["subs"][0])
    with pytest.raises(build.BuildError, match="key frame"):
        dcv.write(tmp_path / "bad.DCV", m, width=512, height=384, fps_num=25, fps_den=1, frames=(3, 200))
    assert not (tmp_path / "bad.DCV").exists()


def test_dcv_damage_is_found(fix, tmp_path):
    d, _ = fix
    raw = bytearray((d / "T002_01.DCV").read_bytes())
    with dcv.Reader(d / "T002_01.DCV") as r:
        at = r.index[3][0] * 2048
    tests = {"magic": 0, "count": 20, "chunk": at, "frames": at + 12, "pictures": at + 352 + 1, "range": at + 17}
    for name, o in tests.items():
        b = bytearray(raw)
        b[o] ^= 0x55
        (tmp_path / "x.DCV").write_bytes(b)
        assert ok(dcv.verify(tmp_path / "x.DCV")), name
    (tmp_path / "x.DCV").write_bytes(raw[:-4096])
    assert ok(dcv.verify(tmp_path / "x.DCV"))


# ---- manifest ----
def facts(p):
    return ([manifest.TitleFacts(t.id, t.duration_ms, [(0, t.duration_ms, 1)], [c.start_ms for c in t.chapters], [(0, 2), (1, 1)], [(0, True), (1, True)])
             for t in p.titles], [manifest.MenuFacts(m.id, i + 1, m.duration_ms, None, [(None,) * 3] * len(m.buttons)) for i, m in enumerate(p.menus)])


def test_manifest_values(fix):
    d, p = fix
    m = manifest.parse((d / "PROJECT.DCM").read_bytes())
    assert manifest.string(m, m["title_str"]) == "DVDreamcast test disc" and m["flags"] == manifest.SOURCE_PAL
    assert [manifest.string(m, t[1]) for t in m["audio"]] == ["English", "Deutsch"] * 2 and m["audio"][1][0] == b"de\0\0"
    assert m["nodes"][3][:7] == (manifest.PLAY, 1, 1, 0, 0, 2 if len(p.titles[0].chapters) > 2 else 1, manifest.NONE)
    assert m["nodes"][6][2] == -2 and m["menus"][1][8] == manifest.MENU_LOOP and m["menus"][0][8] == 0
    assert [t[0] for t in m["targets"][:4]] == [1, 2, 3, 4]


def test_manifest_damage(fix):
    d, _ = fix
    raw, dci = (d / "PROJECT.DCM").read_bytes(), (d / "MENUS.DCI").read_bytes()
    b = bytearray(raw)
    b[500] ^= 1
    assert ok(manifest.verify(bytes(b), dci)) and ok(manifest.verify(raw[:100], dci)) and ok(manifest.verify(raw, dci[:3000]))
    assert ok(manifest.verify(raw, dci, ["T001_01.DCV"]))


def test_removed_title_is_redirected_to_its_menu(fix):
    _, p = fix
    p = copy.deepcopy(p)
    t, m = facts(p)
    dcm, dci, mod = manifest.compile_project(p, t[:1], m)
    assert not ok(manifest.verify(dcm, dci))
    d = manifest.parse(dcm)
    back = d["nodes"][d["targets"][d["nodes"][0][9] + 1][0]]               # what button 2 of the main menu does now
    assert back[0] == manifest.MENU_NODE and back[4] == 0 and back[5] == 1
    assert len(mod) == 1 and "button 2" in mod[0] and "left out" in mod[0]
    # the way on from the copy is the same as from the original
    assert d["targets"][back[9]][0] == 1


def test_navigation_without_menus(fix):
    _, p = fix
    p = copy.deepcopy(p)
    t, _ = facts(p)
    for keep, typ in ((t, manifest.STOP), (t[:1], manifest.PLAY)):
        dcm, dci, mod = manifest.compile_project(p, keep, [])
        d = manifest.parse(dcm)
        assert not ok(manifest.verify(dcm, dci)) and d["nodes"][d["first_play"]][0] == typ and d["root_node"] == manifest.NONE and mod


def test_intro_title_left_out(fix):
    """First play = a warning clip that is not included: go on with what follows it. A loop of removed titles ends."""
    _, p = fix
    p = copy.deepcopy(p)
    N = model.NavNode
    p.nav = model.Navigation(0, None, [N("play", title="t002", next=1), N("play", title="t002", next=2), N("menu", menu="m001", targets=[3, 0, 9, 2]),
                                       N("play", title="t001", next=0, set_audio=5)])
    t, m = facts(p)
    nodes, first, root, mod = manifest.plan_navigation(p, ["t001"], ["m001"], {0, 1}, {0})
    assert first == 2 and nodes[3].next == 2 and nodes[3].set_audio is None and len(nodes[2].targets) == 4
    assert any("audio track 6" in s for s in mod) and any("nowhere" in s for s in mod)
    p.nav.nodes[1].next = 0
    nodes, first, *_ = manifest.plan_navigation(p, ["t001"], [], {0}, set())
    assert nodes[first].type == "play" and nodes[3].next is None


def test_text_is_latin1():
    assert manifest.text("Žluťoučký “kůň” – Œuvre 日本…") == 'Zlutoucký "kun" - OEuvre ??...'


def test_menu_timing(fix):
    _, p = fix
    p = copy.deepcopy(p)
    m, f = p.menus[0], manifest.MenuFacts("m001", 1, 500)
    N = model.NavNode
    with_next, without = [N("menu", menu="m001", next=1), N()], [N("menu", menu="m001")]
    cases = [(dict(still_ms=None), with_next, (0, 0)), (dict(still_ms=5000), with_next, (5500, 0)), (dict(still_ms=0), with_next, (500, 0)),
             (dict(still_ms=0, still=False), with_next, (0, manifest.MENU_END_NEXT)), (dict(still_ms=0, still=False), without, (0, 0)),
             (dict(still_ms=0, still=False, loops=True), with_next, (0, manifest.MENU_LOOP)), (dict(still_ms=0, loops=True, still=True, has_audio=False), with_next, (0, 0))]
    for kw, nodes, want in cases:
        m.duration_ms = 500
        m.still, m.loops, m.has_audio = True, False, False
        for k, v in kw.items():
            setattr(m, k, v)
        assert manifest.menu_timing(p, f, nodes) == want, kw


# ---- budget ----
def film(minutes, titles=1, audio=2, **opt):
    p = model.Project(name="Film", project_id=5)
    for i in range(titles):
        p.titles.append(model.Title(id=f"t{i + 1:03d}", number=i + 1, name=f"Title {i + 1}", duration_ms=minutes * 60000,
                                    video=model.VideoInfo("PAL", 720, 576, 25, 1), chapters=[model.Chapter(k + 1, k * 300000) for k in range(minutes // 5 or 1)],
                                    audio=[model.AudioTrack(k, k, 0x80 + k, channels=6) for k in range(audio)], subs=[model.SubTrack()]))
    p.default_choices()
    for k, v in opt.items():
        setattr(p.build, k, v)
    return p


@pytest.mark.parametrize("out", ["gdi", "cdi"])
@pytest.mark.parametrize("prof", ["quality", "balanced", "content"])
@pytest.mark.parametrize("minutes,titles", [(5, 1), (24, 1), (24, 8), (150, 1), (240, 1)])
def test_estimate_is_consistent(out, prof, minutes, titles):
    e = build.estimate(film(minutes, titles, output=out, profile=prof))
    assert e.fits and len(e.disc_bytes) == e.discs and max(e.disc_bytes) <= e.capacity_bytes
    assert all(p.discs == sorted(p.discs) and p.discs for p in e.plans)
    if prof == "quality":
        assert len({p.video_kbps for p in e.plans}) == 1 and not any("lowered" in c for c in e.compromises)
    assert (e.discs > 1) == any("discs" in c and "needs" in c for c in e.compromises)
    assert any("down to stereo" in c for c in e.compromises)


def test_profiles_order():
    r = {p: build.estimate(film(120, output="gdi", profile=p)) for p in ("quality", "balanced", "content")}
    assert r["quality"].discs >= r["balanced"].discs >= r["content"].discs == 1
    assert r["quality"].plans[0].video_kbps >= r["balanced"].plans[0].video_kbps > r["content"].plans[0].video_kbps
    assert any("Picture size" in c for c in r["content"].compromises)


def test_estimate_limits():
    e = build.estimate(film(700, 3, 8, output="cdi", allow_multi_disc=False))
    assert not e.fits and e.warnings
    e = build.estimate(film(24, video_kbps=99999, video_width=5000, video_height=1, audio_rate=22050))
    p = e.plans[0]
    assert e.fits and p.width <= 640 and p.height % 16 == 0 and p.audio_rate == 22050 and any("more than the console" in c for c in e.compromises)
    p = film(24)
    p.build.titles["t001"] = model.TitleChoice(True, [1], [])
    e = build.estimate(p)
    assert len(e.removed) == 2 and e.plans[0].audio_kbps == 355
    p.build.titles["t001"].include = False
    assert not build.estimate(p).fits


def test_pack_cuts_at_chapters():
    size = np.full(100, 10)
    ch = np.zeros(100, bool)
    ch[[0, 30, 55, 80]] = True
    parts, used, inside = plan.pack([size, np.full(5, 10)], [ch, ch[:5]], 600)
    assert parts == [[(0, 55, 1), (55, 100, 2)], [(0, 5, 1)]] and used == [600, 450] and inside == 0
    parts, used, inside = plan.pack([size], [np.arange(100) == 0], 600)
    assert parts == [[(0, 60, 1), (60, 100, 2)]] and inside == 1
    assert plan.pack([size], [ch], 600, 1) is None


# ---- the whole engine, on a synthetic DVD ----
@pytest.fixture(scope="module")
def dvd(tmp_path_factory):
    d = tmp_path_factory.mktemp("dvd")
    v = [dvdsynth.flash_vob(d / "a", 7, 4_000_000), dvdsynth.flash_vob(d / "b", 5, 100), dvdsynth.flash_vob(d / "c", 4, 9_000_000, 6)]
    still = dvdsynth.vob(d / "s", ["-f", "lavfi", "-i", "testsrc2=s=720x480:r=30000/1001", "-frames:v", 1, "-c:v", "mpeg2video", "-q:v", 3], 45000)
    c = dvdsynth.iso(d / "x.iso", [*v, still], [7000, 5000, 4000, 500])
    A = model.AudioTrack
    pal = model.VideoInfo("PAL", 720, 576, 25, 1)
    p = model.Project(name="Synthetic", project_id=77, source=model.Source(str(d / "x.iso"), (d / "x.iso").stat().st_size, "SYN", "abc"))
    p.titles = [model.Title(id="t001", name="Film", duration_ms=12000, video=pal, cells=c[:2], bytes=1000,
                            chapters=[model.Chapter(1, 0), model.Chapter(2, 3000), model.Chapter(3, 7000)], audio=[A(0, 0, 0x80, lang="en"), A(1, 1, 0x85, lang="de")]),
                model.Title(id="t002", name="Extra", kind="extra", duration_ms=4000, video=dataclasses.replace(pal, aspect="16:9"), cells=c[2:3], bytes=1000,
                            chapters=[model.Chapter(1, 0)], audio=[A(0, 0, 0x80, channels=6)])]
    ntsc = model.VideoInfo("NTSC", 720, 480, 30000, 1001)
    p.menus = [model.Menu("m001", name="Main", video=ntsc, cells=c[3:], duration_ms=500, still_ms=None, buttons=[model.Button(10, 10, 99, 59), model.Button(10, 100, 99, 159)]),
               model.Menu("m002", name="Moving", video=pal, cells=c[2:3], duration_ms=4000, still=False, loops=True, has_audio=True, audio=[A(0, 0, 0x80, channels=6)],
                          buttons=[model.Button(10, 10, 99, 59)]),
               model.Menu("m003", name="Singing", video=pal, cells=c[1:2], duration_ms=5000, still=True, still_ms=0, has_audio=True, audio=[A()])]
    p.menus.append(model.Menu("m004", name="Bare", video=ntsc, buttons=[model.Button(10, 10, 99, 59)], still_ms=None))
    N = model.NavNode
    p.nav = model.Navigation(0, 0, [N("menu", menu="m001", targets=[1, 5]), N("play", title="t001", next=0), N("play", title="t002", next=3),
                                    N("menu", menu="m002", targets=[4]), N("menu", menu="m003", next=0),
                                    N("menu", menu="m004", targets=[2])])
    p.default_choices()
    return p


@pytest.fixture
def player(tmp_path, monkeypatch):
    f = tmp_path / "player.bin"
    f.write_bytes(b"DVDCFMT 1.0\0" + bytes(range(256)) * 400)
    monkeypatch.setattr(plan, "player_file", lambda: f)


@pytest.mark.parametrize("kind", ["gdi", "cdi"])
def test_whole_build(dvd, player, tmp_path, kind):
    p = copy.deepcopy(dvd)
    p.build.output, p.build.output_dir = kind, str(tmp_path / "out")
    seen = []
    r = build.build(p, tmp_path / "work", lambda f, m: seen.append((f, m)))
    assert r.ok, ok(r.checks)
    fr = [f for f, _ in seen]
    assert fr == sorted(fr) and fr[-1] == 1 and r.seconds > 0
    names = [n for n, _ in image.list_files(r.images[0])]
    assert set(names) >= {"1ST_READ.BIN", "PROJECT.DCM", "MENUS.DCI", "M001.DCV", "M002.DCV", "M003.DCV", "T001_01.DCV", "T002_01.DCV"}
    d = manifest.parse(image.read_file(r.images[0], "PROJECT.DCM"))
    assert [t[1] for t in d["titles"]] == [12000, 4000] and [c[0] for c in d["chapters"]] == [0, 3000, 7000, 0]
    assert d["menus"][1][8] == manifest.MENU_LOOP and d["menus"][2][8] == manifest.MENU_END_NEXT and d["menus"][0][4] == 0
    tr = {(t.title_id, t.index): t for t in r.tracks}
    assert "silent" in tr["t001", 1].notes[-1] and any("5.1 to stereo" in n for n in tr["t002", 0].notes)
    assert any("no data" in m for m in r.modified) and len(r.menus_reconstructed) == 4 and d["menus"][3][0] == manifest.NONE
    assert not (tmp_path / "work" / "cache").exists() and (tmp_path / "work" / "build.log").stat().st_size > 1000
    assert {q.id for q in r.plans} == {"t001", "t002", "m001", "m002", "m003"}


def test_cancel_and_resume(dvd, player, tmp_path, monkeypatch):
    p = copy.deepcopy(dvd)
    p.build.output_dir = str(tmp_path / "out")
    p.extra["keep_work"] = True
    ev, runs = threading.Event(), []
    real = tools.run
    monkeypatch.setattr(tools, "run", lambda args, **k: (runs.append([str(a) for a in args]), real(args, **k))[1])
    with pytest.raises(build.Cancelled):
        build.build(p, tmp_path / "w", lambda f, m: ev.set() if "converting audio" in m else None, ev)
    assert not list((tmp_path / "out").rglob("*.gdi"))
    t = [x for x in threading.enumerate() if x.name.startswith("ThreadPool") and x.is_alive()]
    assert not t
    enc = sum("mpeg1video" in a and "-pass" in a for a in runs)
    runs.clear()
    assert enc >= 4
    r = build.build(p, tmp_path / "w")
    assert r.ok and not any("-pass" in a for a in runs)                    # nothing was encoded a second time
    runs.clear()
    f = next((tmp_path / "w" / "cache").glob("t001-*.m1v"))
    f.write_bytes(f.read_bytes()[:-100])                                    # a damaged intermediate file is not trusted
    assert build.build(p, tmp_path / "w").ok and sum("-pass" in a for a in runs) == 2


def test_two_discs(dvd, player, tmp_path, monkeypatch):
    p = copy.deepcopy(dvd)
    p.build.output_dir, p.build.profile, p.build.video_kbps = str(tmp_path / "out"), "quality", 1000
    small = build.build(p, tmp_path / "w0").actual_bytes[0] + (512 << 10) - 300_000        # a little too small for one disc
    guess = plan.menu_overhead(p)[0]                                    # the estimate for these tiny menus is more than such a disc holds
    monkeypatch.setattr(plan, "menu_overhead", lambda q: (guess, 700_000))
    monkeypatch.setattr(plan, "RESERVE", 512 << 10)
    monkeypatch.setattr(plan, "RESERVE", 64 << 10)
    for m in (plan, image):
        monkeypatch.setattr(m, "capacity", lambda *a: small)
    r = build.build(p, tmp_path / "w")
    assert r.ok, ok(r.checks)
    assert len(r.images) == 2
    ms = [manifest.parse(image.read_file(f, "PROJECT.DCM")) for f in r.images]
    assert [m["disc_index"] for m in ms] == [1, 2] and {m["disc_count"] for m in ms} == {2} and len({m["project_id"] for m in ms}) == 1
    for i, f in enumerate(r.images):
        names = {n for n, _ in image.list_files(f)}
        assert {"M001.DCV", "M002.DCV", "MENUS.DCI", "1ST_READ.BIN"} <= names
        assert {f"T{t + 1:03d}_{q[3]:02d}.DCV" for t, x in enumerate(ms[i]["titles"]) for q in ms[i]["parts"][x[2]:x[2] + x[3]] if q[2] == i + 1} == {n for n in names if n[0] == "T"}


def test_build_errors(dvd, player, tmp_path, monkeypatch):
    p = copy.deepcopy(dvd)
    p.source.path = str(tmp_path / "gone.iso")
    with pytest.raises(build.BuildError, match="not found"):
        build.build(p, tmp_path / "w")
    p = copy.deepcopy(dvd)
    p.source.size += 1
    with pytest.raises(build.BuildError, match="changed"):
        build.build(p, tmp_path / "w")
    p = copy.deepcopy(dvd)
    monkeypatch.setattr(engine.shutil, "disk_usage", lambda q: type("U", (), {"free": 1000})())
    with pytest.raises(build.BuildError, match="disk space"):
        build.build(p, tmp_path / "w")
    monkeypatch.undo()
    p = copy.deepcopy(dvd)
    monkeypatch.setattr(plan, "player_file", lambda: tmp_path / "none.bin")
    with pytest.raises(build.BuildError, match="player program"):
        build.build(p, tmp_path / "w")


def test_chunk_size_prediction(dvd, player, tmp_path):
    """The planner's sizes must be those of the real files, else a full disc would overflow."""
    p = copy.deepcopy(dvd)
    p.build.output_dir = str(tmp_path / "out")
    p.extra["keep_work"] = True
    seen = {}
    real = engine._Build.layout

    def spy(self, pl):
        r = real(self, pl)
        for j in self.jobs:
            cs = dcv.plan_chunks(j.gops, float(j.item.fps), j.item.cuts)
            seen[f"T{j.number:03d}_01.DCV"] = int(engine.chunk_sizes(j, cs, pl.rate, j.channels).sum())
        return r
    engine._Build.layout = spy
    try:
        r = build.build(p, tmp_path / "w")
    finally:
        engine._Build.layout = real
    for n, s in seen.items():
        got = (tmp_path / "w" / "streams" / n).stat().st_size
        assert got <= s + 4096 and s < got * 1.12 + 200000, n


def test_full_disc_is_corrected(player, tmp_path, monkeypatch):
    """When the streams come out larger than planned, the pictures are encoded again with fewer bits until they fit."""
    v = dvdsynth.vob(tmp_path / "v", ["-f", "lavfi", "-i", "testsrc2=s=720x576:r=25,noise=alls=40:allf=t", "-f", "lavfi", "-i", "sine=440:r=48000",
                     "-t", 8, "-ac", 2, "-c:v", "mpeg2video", "-b:v", "7M", "-g", 12, "-c:a", "ac3"], 8 * 90000)
    c = dvdsynth.iso(tmp_path / "x.iso", [v], [8000])
    p = model.Project(name="Tight", project_id=9, source=model.Source(str(tmp_path / "x.iso"), (tmp_path / "x.iso").stat().st_size, "T", "t"))
    p.titles = [model.Title(name="Noise", duration_ms=8000, video=model.VideoInfo("PAL", 720, 576, 25, 1), cells=c, chapters=[model.Chapter()], audio=[model.AudioTrack()])]
    p.nav = model.Navigation(0, None, [model.NavNode("play", title="t001")])
    p.default_choices()
    p.build.output_dir, p.build.allow_multi_disc = str(tmp_path / "out"), False
    room = 1_350_000
    monkeypatch.setattr(plan, "RESERVE", 512 << 10)
    for m in (plan, image):
        monkeypatch.setattr(m, "capacity", lambda *a: room + (512 << 10) + plan.player_size())
    monkeypatch.setattr(plan.Item, "fixed_bytes", lambda self, rate: 0)        # the planner forgets the sound
    said = []
    r = build.build(p, tmp_path / "w", lambda f, m: said.append(m))
    assert r.ok, ok(r.checks)
    assert any("adjusting the size" in s for s in said) and len(r.images) == 1
    t = next(x for x in r.plans if x.id == "t001")
    assert room * 0.75 < t.bytes <= room, t


def test_left_out_menu_does_not_restart_the_film():
    """A menu that starts the film on timeout is left out: the end of the film and the Menu button lead to the title list."""
    N = model.NavNode
    p = model.Project(titles=[model.Title(), model.Title(id="t002")], menus=[model.Menu("m001", buttons=[model.Button()])])
    p.nav = model.Navigation(0, 0, [N("menu", menu="m001", targets=[1], next=1), N("play", title="t001", next=0, menu_node=0)])
    nodes, first, root, _ = manifest.plan_navigation(p, ["t001", "t002"], [], set(), set())
    assert nodes[first].type == "stop" and root is None and nodes[1].next is None and nodes[1].menu_node is None


def test_resume_needs_less_space_and_a_swapped_disc_is_refused(dvd, player, tmp_path, monkeypatch):
    p = copy.deepcopy(dvd)
    p.build.output_dir = str(tmp_path / "out")
    need = []
    monkeypatch.setattr(engine, "disk_check", lambda folder, n, what: need.append(n))
    prep = lambda: engine._Build(p, tmp_path / "w", engine.Progress(None), engine.EitherEvent(None)).prepare()
    (tmp_path / "w" / "cache").mkdir(parents=True)
    prep()
    with open(tmp_path / "w" / "cache" / "t001-1.m1v", "wb") as f:
        f.truncate(1_000_000)
    prep()
    assert need[0] - need[1] == 1_000_000
    p.source.sha1_head = "0" * 40
    with pytest.raises(build.BuildError, match="changed"):
        prep()


def test_project_file_survives(tmp_path, monkeypatch):
    p = model.Project(name="a", source=model.Source("/films/caf\udce9.iso"))       # a Linux file name that is not UTF-8
    p.save(tmp_path / "p.json")
    assert model.Project.load(tmp_path / "p.json").source.path == p.source.path
    monkeypatch.setattr(model.Project, "to_json", lambda self: 1 / 0)              # the program dies while saving
    with pytest.raises(ZeroDivisionError):
        p.save(tmp_path / "p.json")
    monkeypatch.undo()
    assert model.Project.load(tmp_path / "p.json").name == "a"


def test_damaged_pictures_are_reported(dvd, player, tmp_path):
    p = copy.deepcopy(dvd)
    d = bytearray(open(p.source.path, "rb").read())
    c = p.titles[1].cells[0]
    n = 0
    for s in range(c.first_sector + (c.last_sector - c.first_sector) // 2, c.last_sector):
        if d[s * 2048 + 17] == 0xE0 and n < 6:                                 # overwrite some video data in the middle
            d[s * 2048 + 700:s * 2048 + 1500] = bytes([0x5A]) * 800
            n += 1
    p.source.path = str(tmp_path / "bad.iso")
    open(p.source.path, "wb").write(d)
    p.build.output_dir, p.build.include_menus, p.build.titles["t001"].include = str(tmp_path / "out"), False, False
    r = build.build(p, tmp_path / "w")
    assert n == 6 and r.ok and any("Extra" in m and "without errors" in m for m in r.modified), r.modified


def test_set_id_follows_the_selection():
    """Discs and saved positions of two builds of one DVD must not be mixed up."""
    def pid(names, disc=1):
        p = model.Project(name="Film", project_id=5, titles=[model.Title(f"t{i}", i + 1, 1, 1, n, duration_ms=1000) for i, n in enumerate(names)])
        tf = [manifest.TitleFacts(t.id, 1000, parts=[(0, 1000, 1)], chapter_ms=[0]) for t in p.titles]
        dcm = manifest.compile_project(p, tf, [], disc, 2)[0]
        return manifest.parse(dcm)["project_id"]
    assert pid(["A", "B"]) == pid(["A", "B"], 2) != pid(["A"])

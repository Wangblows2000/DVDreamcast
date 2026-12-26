"""The planner's choice of size, sound and discs, and the recommendation made from it. No conversion, no real disc needed."""
import copy, time
import numpy as np
import pytest
from dvdreamcast import build, image, model
from dvdreamcast.build import plan
from dvdreamcast.build.recommend import OUTPUTS, PROFILES, recommend
from dvdreamcast.media import picture

FILM = model.VideoInfo("NTSC", 720, 480, 30000, 1001, "16:9", scan="telecine", film_fps=True)
PAL = model.VideoInfo("PAL", 720, 576, 25, 1, "16:9")
VIDEO = model.VideoInfo("NTSC", 720, 480, 30000, 1001, "4:3")


def dvd(minutes, titles=1, audio=2, video=FILM, gb=6, **opt):
    p = model.Project(name="Film", project_id=7)
    for i in range(titles):
        p.titles.append(model.Title(id=f"t{i + 1:03d}", number=i + 1, name=f"Title {i + 1}", duration_ms=int(minutes * 60000), video=video,
                                    bytes=int(gb * 1e9 / titles), chapters=[model.Chapter(k + 1, k * 300000) for k in range(int(minutes // 5) or 1)],
                                    audio=[model.AudioTrack(k, k, 0x80 + k, channels=6) for k in range(audio)], subs=[model.SubTrack()]))
    p.default_choices()
    for k, v in opt.items():
        setattr(p.build, k, v)
    return p


def bonus():
    """The shape of the test DVD "bonusdisc": 7 titles, 60 menus, a third of them moving."""
    p = dvd(1703 / 60, audio=1, video=VIDEO)
    for i, s in enumerate((517, 123, 115, 92, 85, 83)):
        t = copy.deepcopy(p.titles[0])
        t.id, t.number, t.name, t.duration_ms, t.chapters = f"t{i + 2:03d}", i + 2, f"Title {i + 2}", s * 1000, t.chapters[:1]
        p.titles.append(t)
    p.build.titles = {}
    p.default_choices()
    for i in range(60):
        p.menus.append(model.Menu(id=f"m{i + 1:03d}", cells=[model.Cell(i * 100, i * 100 + 99, 20000)], duration_ms=20000 if i % 3 == 0 else 0,
                                  still=i % 3 != 0, has_audio=i % 3 == 0, audio=[model.AudioTrack()] if i % 3 == 0 else [], video=VIDEO))
        p.nav.nodes.append(model.NavNode("menu", menu=f"m{i + 1:03d}"))
    return p


CASES = {"film 2 h, 1 track": lambda: dvd(120, audio=1), "film 2 h, 3 tracks": lambda: dvd(120, audio=3), "film 2 h, 6 tracks": lambda: dvd(120, audio=6),
         "PAL film 2 h": lambda: dvd(120, video=PAL), "film 3.5 h": lambda: dvd(210, gb=8), "8 episodes": lambda: dvd(45, 8, gb=8),
         "8 video episodes": lambda: dvd(45, 8, 1, VIDEO, 8), "bonusdisc": bonus, "short": lambda: dvd(10)}


@pytest.mark.parametrize("name", CASES)
def test_all_choices(name):
    p = CASES[name]()
    before = p.to_json()
    r = recommend(p)
    assert p.to_json() == before and set(r.options) == {(a, b) for a in PROFILES for b in OUTPUTS}
    for (prof, out), x in r.options.items():
        assert x.capacity == image.capacity(out, 80) and (x.profile, x.output) == (prof, out)
        assert len(x.disc_bytes) == (x.discs if x.fits else 0) and all(b <= x.capacity for b in x.disc_bytes)
        if prof != "quality":                                             # the user's rule: only maximum quality may split
            assert x.discs == 1 and not x.needs_split
        assert x.fits or x.warning and not x.quality
        assert x.needs_split == (x.fits and x.discs > 1) == bool(x.split_reason)
        if x.fits:
            assert x.quality == picture.word(x.score) and x.width % 16 == x.height % 16 == 0 and x.kbps >= 100
        if x.needs_split:                                                 # only when really necessary, and it is said
            one = max((r.options[q, out].score for q in PROFILES if r.options[q, out].fits and q != "quality"), default=0)
            assert one < picture.ACCEPTABLE and f"{x.discs} discs" in x.split_reason and f"{x.discs} discs" in x.warning
            assert min(x.disc_bytes) > 0.6 * max(x.disc_bytes)
            fewer = copy.deepcopy(p)
            fewer.build.output, fewer.build.profile = out, prof
            items = plan.table_items(fewer)
            q = plan.solve(fewer, items, plan.menu_overhead(fewer)[1] + plan.RESERVE + plan.player_size(), most_discs=x.discs - 1)
            assert not q.fits or q.score < picture.ACCEPTABLE
        elif x.fits and x.quality == "poor":
            assert "poor" in x.warning
    best = r.options[r.profile, r.output]
    ok = [x for x in r.options.values() if x.fits and x.score >= picture.ACCEPTABLE]
    assert best in ok or not ok
    assert not best.needs_split or not any(x.discs == 1 for x in ok)
    assert r.why.endswith(".") and set(r.for_output) == set(OUTPUTS) and r.for_output[r.output] == r.profile


def test_expected_answers():
    r = recommend(CASES["film 2 h, 1 track"]())
    assert r.output == "gdi" and not r.options["quality", "gdi"].needs_split and r.options["quality", "gdi"].score >= r.options["quality", "cdi"].score
    r = recommend(CASES["film 2 h, 6 tracks"]())
    assert (r.profile, r.options["quality", "gdi"].needs_split) == ("quality", True) and "audio tracks" in r.options["quality", "gdi"].warning
    p = CASES["film 2 h, 6 tracks"]()
    p.build.allow_multi_disc = False
    x = recommend(p).options["quality", "gdi"]
    assert x.discs == 1 and not x.needs_split


def test_fast_and_cached():
    p = bonus()
    t = time.process_time()
    a = recommend(p)
    first = time.process_time() - t
    assert first < 4                                                      # about 0.5 s on a free PC
    t = time.process_time()
    assert recommend(p) is a and time.process_time() - t < 0.2
    p.build.titles["t001"].include = False
    assert recommend(p) is not a


@pytest.mark.parametrize("out", OUTPUTS)
@pytest.mark.parametrize("prof", PROFILES)
def test_never_larger_than_a_disc(prof, out):
    """Whatever the length and the tracks: full discs, never too full."""
    for minutes in (3, 30, 61, 95, 143, 222, 301):
        for audio in (0, 1, 4):
            for titles in (1, 3):
                e = build.estimate(dvd(minutes, titles, audio, output=out, profile=prof))
                cap = image.capacity(out, 80)
                assert all(b <= cap for b in e.disc_bytes)
                assert e.discs <= (plan.MAX_DISCS if prof == "quality" else 1)
                if e.fits and any(x.video_kbps < 1000 for x in e.plans):
                    assert min(e.disc_bytes) > 0.9 * cap or e.discs > 1     # nothing given away while the picture suffers


def test_split_helper():
    b = model.BuildOptions
    assert plan.max_discs(b(profile="quality")) == plan.MAX_DISCS and plan.max_discs(b(profile="quality", allow_multi_disc=False)) == 1
    assert {plan.max_discs(b(profile=p)) for p in ("balanced", "content", "from an old project")} == {1}
    p = dvd(120, audio=6, profile="quality")
    assert plan.solve(p, plan.table_items(p), 2 << 20).discs == 2 and not plan.solve(p, plan.table_items(p), 2 << 20, most_discs=1).score >= picture.ACCEPTABLE


def test_picture_score():
    """More bitrate never looks worse, more pixels need more bitrate, and the words cover everything."""
    for aspect, big, small in (("4:3", (512, 384), (320, 240)), ("16:9", (512, 288), (320, 176))):
        for fps in (24000 / 1001, 25, 30000 / 1001):
            k = np.arange(100, 3000, 50)
            a, b = picture.score(big, k, fps, aspect), picture.score(small, k, fps, aspect)
            assert (np.diff(a) > -1e-9).all() and (np.diff(b) > -1e-9).all() and 0 <= min(a.min(), b.min()) and max(a.max(), b.max()) <= 100
            assert b[0] > a[0] and a[-1] > b[-1]
    assert [picture.word(x) for x in (99, 0, picture.ACCEPTABLE, picture.ACCEPTABLE - .1)] == ["excellent", "poor", "fair", "poor"]

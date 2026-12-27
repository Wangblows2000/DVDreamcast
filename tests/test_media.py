import threading, time
from fractions import Fraction
import numpy as np
import pytest
import dvdsynth
from dvdreamcast import model
from dvdreamcast.dvd import probe
from dvdreamcast.dvd.spu import SpuEvent
from dvdreamcast.media import Cancelled, MediaError, adpcm, audio, bitmap, encset, source, subs, tools, video


# ---- bitmaps ----
def test_bitmap_roundtrip():
    rng = np.random.default_rng(1)
    for w, h in ((1, 1), (7, 3), (640, 5), (300, 40)):
        idx = np.repeat(rng.integers(0, 16, (h, w // 9 + 1)), 9, 1)[:, :w].astype(np.uint8)
        idx[:, w // 2:] *= rng.integers(0, 2, (h, 1), dtype=np.uint8)
        pal = [0] + [int(v) for v in rng.integers(0x1000, 0xFFFF, 15)]
        d, p = bitmap.decode(bitmap.encode(idx, pal))
        assert (d == idx).all() and p == pal


@pytest.mark.parametrize("cut", [10, 36, 40])
def test_bitmap_damage(cut):
    d = bitmap.encode(np.ones((4, 4), np.uint8), [0] + [0xFFFF] * 15)
    with pytest.raises(ValueError):
        bitmap.decode((d + b"\x11")[:cut] if cut < len(d) else d + b"\x11")


def test_quantise_limits_and_quality():
    g = np.linspace(0, 1, 200, dtype=np.float32)
    img = np.zeros((20, 200, 4), np.float32)
    img[..., 3] = 1
    img[..., 0], img[..., 1] = g, g[::-1]
    img[:2] = 0
    idx, pal = bitmap.quantise(img)
    assert (idx[:2] == 0).all() and idx[2:].min() >= 1 and idx.max() <= 15
    back = bitmap.to_rgba(bitmap.encode(idx, pal)) / 255
    assert abs(back[2:, :, :3] - img[2:, :, :3]).mean() < 0.03


def test_scale_keeps_position_and_energy():
    s, x, y = bitmap.scale(np.ones((60, 90, 4), np.float32), 90, 60, 640 / 720, 480 / 576, 640, 480)
    assert (x, y, s.shape[1], s.shape[0]) == (80, 50, 80, 50) and s.min() > 0.99
    s, x, y = bitmap.scale(np.ones((3, 3, 4), np.float32), 100, 100, 640 / 720, 360 / 576, 640, 360)
    assert abs(s[..., 3].sum() - 9 * 640 / 720 * 360 / 576) < 0.05


# ---- subtitles ----
def event(px, color=(0, 1, 2, 3), contrast=(0, 15, 15, 15), x=100, y=400):
    return SpuEvent(0, 1000, x, y, px.shape[1], px.shape[0], px, list(color), list(contrast))


def test_unreadable_palette_is_replaced():
    px = np.zeros((40, 60), np.uint8)
    px[10:30, 10:50], px[14:26, 14:46] = 3, 1
    greys = subs.readable(event(px))
    assert greys == {1: 1.0, 3: 0.0}
    img = subs.render(event(px), [0x108080] * 16, model.VideoInfo(height=576), greys)
    rgba = bitmap.to_rgba(img[4])
    assert rgba[rgba.shape[0] // 2, rgba.shape[1] // 2].tolist() == [255] * 4 and rgba[1, 5].tolist() == [0, 0, 0, 255]


def test_menu_images_use_button_colours():
    px = np.ones((100, 200), np.uint8)
    m = model.Menu(video=model.VideoInfo(height=480), palette=[0x108080, 0xEB8080] + [0x108080] * 14, buttons=[
        model.Button(110, 210, 149, 229, select_color=[0, 1, 0, 0], select_alpha=[0, 15, 0, 0], action_alpha=[0, 0, 0, 0])])
    ov, b = subs.menu_images(m, event(px, (0, 0, 0, 0), (0, 15, 0, 0), 100, 200))
    normal, select, action = b[0]
    assert action is None and bitmap.to_rgba(select[4])[5, 5].tolist() == [255] * 4 and bitmap.to_rgba(normal[4])[5, 5].tolist() == [0, 0, 0, 255]
    assert normal[:4] == (97, 210, 37, 20)
    o = bitmap.to_rgba(ov[4])
    assert ov[:2] == (88, 200) and o[15, 20, 3] == 0 and o[5, 5, 3] == 255       # the overlay has a hole where the button is


# ---- ADPCM ----
@pytest.mark.parametrize("ch", [1, 2])
def test_adpcm(ch):
    t = np.arange(44100) / 44100
    x = np.stack([9000 * np.sin(2 * np.pi * f * t) for f in (440, 700)][:ch], 1).astype(np.int16)
    b = adpcm.encode(x)
    assert b.shape == (-(-44100 // 1017), 512 * ch)
    y = adpcm.decode(b, ch)[:44100].astype(float)
    assert np.sqrt(((y - x) ** 2).mean()) < 60                                   # > 40 dB
    # every block can be decoded alone
    assert (adpcm.decode(b[7:8], ch) == adpcm.decode(b, ch)[7 * 1017:8 * 1017]).all()


def test_adpcm_matches_ffmpeg_decoder(tmp_path):
    x = (np.random.default_rng(3).normal(0, 4000, (30000, 2))).clip(-32768, 32767).astype("<i2")
    (tmp_path / "x.raw").write_bytes(x.tobytes())
    tools.run(["-f", "s16le", "-ar", 44100, "-ac", 2, "-i", tmp_path / "x.raw", *adpcm.codec_args(2), tmp_path / "x.wav"])
    tools.run(["-i", tmp_path / "x.wav", "-f", "s16le", tmp_path / "y.raw"])
    y = np.frombuffer((tmp_path / "y.raw").read_bytes(), "<i2").reshape(-1, 2)
    z = adpcm.decode(adpcm.blocks_of_wav(tmp_path / "x.wav", 2), 2)
    assert (z[:len(y)] == y).all()


# ---- ffmpeg ----
def test_tools_errors(monkeypatch, tmp_path):
    with pytest.raises(MediaError, match="ffmpeg stopped"):
        tools.run(["-i", tmp_path / "missing", "-f", "null", "-"])
    monkeypatch.setenv("DVDC_FFMPEG", str(tmp_path / "nothing"))
    with pytest.raises(MediaError, match="DVDC_FFMPEG"):
        tools.find_ffmpeg()


def test_cancel_kills_ffmpeg():
    ev = threading.Event()
    threading.Timer(0.5, ev.set).start()
    t = time.time()
    with pytest.raises(Cancelled):
        tools.run(["-re", "-f", "lavfi", "-i", "testsrc2", "-t", 60, "-f", "null", "-"], cancel=ev)
    assert time.time() - t < 3


def test_damaged_source_is_an_error():
    def feed():
        yield b"\0" * 5000
        raise OSError(5, "read error")
    with pytest.raises(OSError):
        tools.run(["-f", "mpeg", "-i", "pipe:0", "-f", "null", "-"], feed=feed())


# ---- timing: flash and beep across a clock restart ----
@pytest.fixture(scope="module", params=[(2, "ac3"), (6, "ac3"), (2, "pcm_dvd"), (1, "mp2"), (6, "dca")], ids=lambda p: f"{p[1]}{p[0]}")
def synth(request, tmp_path_factory):
    d, (ch, codec) = tmp_path_factory.mktemp("s"), request.param
    vobs = [dvdsynth.flash_vob(d / "a.vob", 5, 12_345_678, ch, codec if codec != "dca" else ["dca", "-strict", "-2"]),
            dvdsynth.flash_vob(d / "b.vob", 6, 777, ch, codec if codec != "dca" else ["dca", "-strict", "-2"])]
    return d, dvdsynth.iso(d / "x.iso", vobs, [5000, 6000]), ch, {"ac3": 0x80, "pcm_dvd": 0xA0, "mp2": 0xC0, "dca": 0x88}[codec]


def test_picture_and_sound_stay_in_step(synth):
    d, cells, ch, stream = synth
    tl = source.scan(d / "x.iso", cells)
    assert tl.length == 11 * 90000 and tl.cell_start == [0, 5 * 90000]
    n = 275
    video.encode(d / "x.iso", tl, video.VideoSpec(320, 240, Fraction(25), n, 800, "4:3", [], [125]), "PAL", d / "v.m1v")
    raw = d / "v.raw"
    tools.run(["-f", "mpegvideo", "-i", d / "v.m1v", "-vf", "scale=1:1:flags=area,format=gray", "-fps_mode", "passthrough", "-f", "rawvideo", raw])
    y = np.frombuffer(raw.read_bytes(), np.uint8)
    flashes = [0, 50, 100, 125, 175, 225]
    assert len(y) == n and np.flatnonzero(y > 128).tolist() == flashes
    rate, blocks = 44100, -(-11 * 44100 // 1017)
    assert audio.encode(d / "x.iso", tl, stream, ch, rate, [(0, blocks)], [d / "a.wav"]) > 0
    out = 1 if ch == 1 else 2
    x = adpcm.decode(adpcm.blocks_of_wav(d / "a.wav", out), out).astype(float)
    assert len(x) == blocks * 1017
    loud = np.sqrt((x[:len(x) // 44 * 44, 0].reshape(-1, 44) ** 2).mean(1)) > 1500      # 1 ms steps
    on = np.flatnonzero(loud & ~np.concatenate([[False], loud[:-1]]))
    starts = [o for o, p in zip(on, [-999, *on]) if o - p > 500]
    starts = [s * 44 / 44.1 for s in starts]
    want = [f * 40 for f in flashes]
    late = 14 if stream in (0x88, 0xC0) else 3                          # these two encoders delay the sound themselves
    assert len(starts) == len(want), starts
    # at the join the first VOB's last audio frame may cover the first milliseconds of the second one
    assert all(-3 <= g - w <= (30 if w == 5000 else late) for g, w in zip(starts, want)), (starts, want)
    if ch == 6:                                                       # ITU mix: louder than one channel, never clipped
        assert 16000 < abs(x[:, 0]).max() <= 32600


def test_parts_continue_without_a_gap(synth):
    d, cells, ch, stream = synth
    if stream != 0x80 or ch != 2:
        pytest.skip("one format is enough")
    tl = source.scan(d / "x.iso", cells)
    audio.encode(d / "x.iso", tl, stream, ch, 32000, [(0, 200), (180000, 100)], [d / "p1.wav", d / "p2.wav"])
    audio.encode(d / "x.iso", tl, stream, ch, 32000, [(0, 340)], [d / "p.wav"])
    a, b = (adpcm.decode(adpcm.blocks_of_wav(d / f, 2), 2).astype(float) for f in ("p.wav", "p2.wav"))
    ref = a[180000:180000 + len(b)]
    assert np.sqrt(((b[:len(ref)] - ref) ** 2).mean()) < 120


def test_missing_track_becomes_silence(synth):
    d, cells, ch, stream = synth
    tl = source.scan(d / "x.iso", cells)
    assert audio.encode(d / "x.iso", tl, 0x87, 6, 44100, [(0, 50)], [d / "s.wav"]) == 0
    b = adpcm.blocks_of_wav(d / "s.wav", 2)
    assert len(b) == 50 and abs(adpcm.decode(b, 2)).max() == 0


def test_dual_mono(tmp_path):
    t = np.arange(60000) / 44100
    x = 8000 * np.sin(2 * np.pi * 300 * t)
    for name, right, want in (("same", x, True), ("other", x[::-1], False), ("silent", x * 0, False)):
        (tmp_path / "r").write_bytes(np.stack([x if name != "silent" else right, right], 1).astype("<i2").tobytes())
        tools.run(["-f", "s16le", "-ar", 44100, "-ac", 2, "-i", tmp_path / "r", *adpcm.codec_args(2), tmp_path / f"{name}.wav"])
        assert audio.is_dual_mono([tmp_path / f"{name}.wav"]) is want


# ---- fields ----
def test_hard_telecine_is_undone(tmp_path):
    v = dvdsynth.vob(tmp_path / "t.vob", ["-f", "lavfi", "-i", "testsrc2=s=720x480:r=24000/1001", "-vf", "telecine=pattern=23,setsar=8/9,setfield=tff",
                     "-t", 4.004, "-c:v", "mpeg2video", "-flags", "+ildct+ilme", "-b:v", "8M", "-maxrate", "9M", "-bufsize", "1835k", "-g", 12], 120 * 3003)
    cells = dvdsynth.iso(tmp_path / "x.iso", [v], [4004])
    tl = source.scan(tmp_path / "x.iso", cells)
    fl, fps, name, why = video.field_filters("telecine", True, Fraction(30000, 1001), source.picture_flags(tmp_path / "x.iso", tl))
    assert fps == Fraction(24000, 1001) and name == "ivtc" and why and fl
    n = round(tl.seconds * fps)
    assert n == 96
    video.encode(tmp_path / "x.iso", tl, video.VideoSpec(352, 240, fps, n, 3000, "4:3", fl), "NTSC", tmp_path / "v.m1v")
    raw = lambda src, out, *vf: (tools.run([*src, "-vf", ",".join(vf), "-frames:v", n, "-fps_mode", "passthrough", "-f", "rawvideo", out]),
                                 np.frombuffer(out.read_bytes(), np.uint8).reshape(n, -1).astype(float))[1]
    a = raw(["-f", "mpegvideo", "-i", tmp_path / "v.m1v"], tmp_path / "a", "scale=88:60:flags=area", "format=gray")
    b = raw(["-f", "lavfi", "-i", "testsrc2=s=720x480:r=24000/1001"], tmp_path / "b", "scale=88:60:flags=area", "format=gray")
    a, b = ((z - z.mean()) / z.std() for z in (a, b))
    err = [[abs(a[i] - b[j]).mean() for j in range(max(0, i - 3), min(n, i + 4))] for i in range(5, n - 5)]
    best = [int(np.argmin(e)) - 3 for e in err]
    assert max(best) - min(best) <= 1                                  # every film picture once, no duplicates or losses


def test_colour_description_that_starts_late(tmp_path):
    """Real DVDs: the first GOP has no colour description, the next ones do. The filters and their clock must not restart."""
    def part(name, colour):
        return dvdsynth.vob(tmp_path / name, ["-f", "lavfi", "-i", f"testsrc2=s=720x480:r=30000/1001{colour}", "-t", 1.001,
                                              "-c:v", "mpeg2video", "-b:v", "3M", "-g", 12, "-bf", 2], 30 * 3003)
    vobs = [part("a.vob", ""), part("b.vob", ",setparams=colorspace=smpte170m:color_primaries=smpte170m:color_trc=smpte170m")]
    cells = dvdsynth.iso(tmp_path / "x.iso", vobs, [1001, 1001])
    tl = source.scan(tmp_path / "x.iso", cells)
    video.encode(tmp_path / "x.iso", tl, video.VideoSpec(320, 240, Fraction(30000, 1001), 60, 800, "4:3", []), "NTSC", tmp_path / "v.m1v")
    assert video.decode_check([(tmp_path / "v.m1v").read_bytes()]) == (60, "")
    i = probe.idet([b"".join(source.packs(tmp_path / "x.iso", tl, source.VIDEO))])
    assert i.tff + i.bff + i.prog + i.undet == 60


@pytest.mark.parametrize("filters", [[], ["bwdif=mode=send_frame:deint=all"]], ids=["plain", "deinterlaced"])
def test_picture_size_changes_inside_a_title(tmp_path, filters):
    vobs = [dvdsynth.vob(tmp_path / f"{w}.vob", ["-f", "lavfi", "-i", f"testsrc2=s={w}x{h}:r=25", "-t", 1, "-c:v", "mpeg2video", "-b:v", "3M",
                                                 "-g", 12, "-bf", 2], 90000) for w, h in ((720, 576), (704, 576), (352, 288))]
    cells = dvdsynth.iso(tmp_path / "x.iso", vobs, [1000] * 3)
    tl = source.scan(tmp_path / "x.iso", cells)
    video.encode(tmp_path / "x.iso", tl, video.VideoSpec(320, 240, Fraction(25), 75, 800, "4:3", filters), "PAL", tmp_path / "v.m1v")
    assert video.decode_check([(tmp_path / "v.m1v").read_bytes()]) == (75, "")


def test_field_choice():
    f = {"repeat": 0.5, "progressive": 1.0}
    n = Fraction(30000, 1001)
    assert video.field_filters("telecine", True, n, f)[:2] == ([], Fraction(24000, 1001))
    assert video.field_filters("progressive", False, Fraction(25), f)[:3] == ([], Fraction(25), "none")
    assert video.field_filters("interlaced", False, Fraction(25), f)[2] == "bwdif"
    assert video.field_filters("interlaced", False, Fraction(25), f, "off")[2] == "none"
    assert video.field_filters("progressive", False, n, f, "on")[2] == "bwdif"


def test_colours_are_full_range(tmp_path):
    """Black must be 0 and white 255 in the stream: the console does not expand limited range."""
    v = dvdsynth.vob(tmp_path / "t.vob", ["-f", "lavfi", "-i", "color=black:s=720x576:r=25,drawbox=w=360:t=fill:color=white", "-t", 1,
                     "-c:v", "mpeg2video", "-q:v", 2], 90000)
    tl = source.scan(tmp_path / "x.iso", dvdsynth.iso(tmp_path / "x.iso", [v], [1000]))
    video.encode(tmp_path / "x.iso", tl, video.VideoSpec(320, 240, Fraction(25), 25, 800, "4:3", []), "PAL", tmp_path / "v.m1v")
    tools.run(["-f", "mpegvideo", "-i", tmp_path / "v.m1v", "-frames:v", 1, "-f", "rawvideo", tmp_path / "raw"])
    y = np.frombuffer((tmp_path / "raw").read_bytes(), np.uint8)[:320 * 240].reshape(240, 320)
    assert y[:, :140].min() >= 252 and y[:, 180:].max() <= 3


def test_gop_length():
    """Half a second, a second at low bitrates; always 1 + n * (B B P) and within the chunk limits of the player."""
    for fps in (Fraction(25), Fraction(24000, 1001), Fraction(30000, 1001)):
        assert 0.4 < encset.gop(fps, 2) / fps < 0.6 and encset.gop(fps, 2) % 3 == 1
        assert 0.9 < encset.gop(fps, 2, 700) / fps < 1.1 and encset.gop(fps, 2, 700) % 3 == 1 and encset.gop(fps, 2, 1201) == encset.gop(fps, 2)


@pytest.mark.parametrize("a,b", [(2, 6), (1, 2), (6, 2), (1, 6)])
def test_channel_layout_changes_inside_a_track(tmp_path, a, b):
    """Logos in stereo before a 5.1 film: the filter chain must not start again at the change."""
    v = [dvdsynth.flash_vob(tmp_path / "a.vob", 3, 0, a), dvdsynth.flash_vob(tmp_path / "b.vob", 3, 5_000_000, b)]
    cells = dvdsynth.iso(tmp_path / "x.iso", v, [3000, 3000])
    tl = source.scan(tmp_path / "x.iso", cells)
    audio.encode(tmp_path / "x.iso", tl, 0x80, max(a, b), 44100, [(0, 261)], [tmp_path / "a.wav"])
    x = adpcm.decode(adpcm.blocks_of_wav(tmp_path / "a.wav", 2), 2).astype(float)[:, 0]
    loud = np.sqrt((x[:len(x) // 441 * 441].reshape(-1, 441) ** 2).mean(1)) > 1000
    on = np.flatnonzero(loud & ~np.concatenate([[False], loud[:-1]]))
    assert [abs(o - w) <= 3 for o, w in zip(on, (0, 200, 300, 500))] == [True] * 4 and len(on) == 4, on


def test_stereo_part_of_a_surround_track_is_not_louder(tmp_path):
    """The 5.1 mix is raised to undo the decoder's scaling; stereo logos in the same track must keep their level."""
    v = [dvdsynth.flash_vob(tmp_path / "a.vob", 2, 0, 2), dvdsynth.flash_vob(tmp_path / "b.vob", 2, 5_000_000, 6)]
    cells = dvdsynth.iso(tmp_path / "x.iso", v, [2000, 2000])
    audio.encode(tmp_path / "x.iso", source.scan(tmp_path / "x.iso", cells), 0x80, 6, 44100, [(0, 174)], [tmp_path / "a.wav"])
    x = abs(adpcm.decode(adpcm.blocks_of_wav(tmp_path / "a.wav", 2), 2).astype(int))[:, 0]
    assert 15000 < x[:80000].max() < 18000 and x[86000:].max() > 25000


def test_short_vob_and_held_last_picture(tmp_path):
    """A clock restart after a VOB of 0.4 s is noticed; a still at the end of a title is held as long as the DVD says."""
    enc = ["-c:v", "mpeg2video", "-q:v", 3]
    src = lambda n: ["-f", "lavfi", "-i", "testsrc2=s=720x576:r=25", "-frames:v", n, *enc]
    v = [dvdsynth.vob(tmp_path / "a", src(10), 36000), dvdsynth.vob(tmp_path / "b", src(25), 90000), dvdsynth.vob(tmp_path / "c", src(1), 270000)]
    cells = dvdsynth.iso(tmp_path / "x.iso", v, [400, 1000, 3000])
    tl = source.scan(tmp_path / "x.iso", cells)
    assert tl.cell_start == [0, 36000, 126000] and tl.length == 396000 and tl.tail == 270000
    video.encode(tmp_path / "x.iso", tl, video.VideoSpec(320, 240, Fraction(25), 110, 800, "4:3", []), "PAL", tmp_path / "v.m1v")
    assert video.decode_check([(tmp_path / "v.m1v").read_bytes()]) == (110, "")

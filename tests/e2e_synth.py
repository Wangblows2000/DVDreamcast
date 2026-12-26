#!/usr/bin/env python3
"""End to end on synthetic DVDs: ISO -> dvd.analyze -> build.build -> boot in the headless emulator.

usage: e2e_synth.py [--stage make|build|boot|all] CASE...     (cases: A B C D E; work in $OUT)
A NTSC 16:9 soft telecine, AC3 5.1 + commentary, two subtitle languages, chapters.  B NTSC 4:3 interlaced.
C titles + extras, chapter menu, audio/subtitle menu.  D CDI over two discs.  E C with a title left out.
Needs ffmpeg, the player binary and tools/emu.py's emulator. Run one case at a time."""
import argparse, os, re, shutil, struct, subprocess, sys, wave
from pathlib import Path
HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent), str(HERE.parent / "tools")]
import numpy as np
from PIL import Image, ImageDraw
import emu
import test_dvd_builder as T
from test_dvd_analysis import spu_packet
from dvdsynth import _get
from dvdreamcast import build, dvd, image, model
from dvdreamcast.build import dcv, manifest, plan
from dvdreamcast.media import tools

OUT = Path(os.environ.get("OUT", Path.home() / ".cache/dvdreamcast/scratch/e2e"))
SEC = 2048
NTSC, FILM = (30000, 1001), (24000, 1001)
COLOURS = ["red", "lime", "blue", "yellow", "magenta", "cyan"]
ROOT = HERE.parent


def newest_player():
    return max((p for p in (ROOT / "player/build/player.bin", ROOT / "dvdreamcast/data/player.bin") if p.is_file()),
               key=lambda p: p.stat().st_mtime)


plan.player_file = newest_player


# ---------------------------------------------------------------- authoring
class Real(T.C):
    """A cell made of real VOBUs."""
    def __init__(self, data, ms, cmd=0):
        super().__init__(ms)
        self.data, self.cmd = data, cmd


_place = T.Vobs.place


def place(self, c):
    if not isinstance(c, Real):
        return _place(self, c)
    if id(c) not in self.where:
        first, vob, d = self.n, len(self.where) + 1, bytearray(c.data)
        last = first
        for o in range(0, len(d), SEC):
            if d[o + 17] == 0xBB:
                last = first + o // SEC
                struct.pack_into(">I", d, o + 0x40B, last)
                struct.pack_into(">H", d, o + 0x41F, vob)
                d[o + 0x422] = 1
        self.data += d
        self.where[id(c)] = (first, self.n - 1, last, vob, 0, 0)
    return self.where[id(c)]


T.Vobs.place = place


def video_payload(d):
    """(concatenated video stream, position of every byte in d)"""
    pos = []
    for o in range(0, len(d), SEC):
        if d[o + 17] == 0xE0:
            pos.append(np.arange(o + 23 + d[o + 22], min(o + 20 + (d[o + 18] << 8 | d[o + 19]), o + SEC)))
    pos = np.concatenate(pos)
    return np.frombuffer(bytes(d), np.uint8)[pos].tobytes(), pos


def soft_telecine(d):
    """Film coded at 23.976: say 29.97 in the headers and set the 3:2 repeat flags in display order."""
    es, pos = video_payload(d)
    pattern = [(1, 1), (0, 0), (0, 1), (1, 0)]
    base = count = tr = 0
    for m in re.finditer(b"\0\0\1([\0\xb3\xb5\xb8])", es):
        p, code = m.end(), m[1][0]
        if p + 5 > len(es):
            break
        if code == 0xB8:
            base, count = base + count, 0
        elif code == 0:
            tr = es[p] << 2 | es[p + 1] >> 6
            count = max(count, tr + 1)
        elif code == 0xB3:
            d[pos[p + 3]] = es[p + 3] & 0xF0 | 4
        elif es[p] >> 4 == 1:
            d[pos[p + 1]] = es[p + 1] & ~0x08
        elif es[p] >> 4 == 8:
            tff, rff = pattern[(base + tr) % 4]
            d[pos[p + 3]] = es[p + 3] & 0x7D | tff << 7 | rff << 1


def picture(path, wide, label):
    """Background with a ring that is round on the display."""
    im = Image.new("RGB", (720, 480), (50, 50, 50))
    q, par = ImageDraw.Draw(im), 32 / 27 if wide else 8 / 9
    h = 360 if wide else 300
    w = h / par
    q.ellipse((360 - w / 2, 240 - h / 2, 360 + w / 2, 240 + h / 2), outline=(255, 255, 255), width=12)
    q.text((360, 240), label, fill=(255, 255, 255), anchor="mm", font_size=60)
    im.save(path)


def encode(work, name, seconds, fps, wide=False, interlaced=False, tones=((500, 2),), chapters=1, subs=(), telecine=False, noise=False):
    """One title as a list of chapter cells. Returns (cells, frames)."""
    num, den = fps
    frames = round(seconds * num / den)
    png = work / f"{name}.png"
    picture(png, wide, name)
    dur = frames * den / num
    marks = ",".join(f"drawbox=x=60:y=50:w=90:h=60:t=fill:color={COLOURS[i % 6]}:enable='between(n,{round(i * frames / chapters)},"
                     f"{round((i + 1) * frames / chapters) - 1})'" for i in range(chapters))
    rate = f"{num * (2 if interlaced else 1)}/{den}"
    vf = f"[0:v][1:v]overlay=x='mod(n*8,600)+40':y=60+0*n:shortest=0,{marks.replace('between(n,', 'between(n/%d,' % (2 if interlaced else 1))}"
    if interlaced:
        vf += ",tinterlace=mode=interleave_top,setfield=tff"
    if noise:                                          # hard to compress: the encoder really uses its bitrate
        vf += ",noise=alls=25:allf=t"
    args = ["-loop", 1, "-framerate", rate, "-i", png, "-f", "lavfi", "-i", f"color=white:s=24x80:r={rate}"]
    for hz, ch in tones:
        layout = {2: "stereo", 6: "5.1"}[ch]
        expr = "|".join([f"0.3*sin(2*PI*{hz}*t)"] * ch)
        args += ["-f", "lavfi", "-i", f"aevalsrc='{expr}':s=48000:c={layout}:d={dur}"]
    args += ["-filter_complex", vf + "[v]", "-map", "[v]"]
    for i in range(len(tones)):
        args += ["-map", f"{i + 2}:a"]
    args += ["-frames:v", frames, "-t", f"{dur:.5f}", "-pix_fmt", "yuv420p", "-c:v", "mpeg2video", "-b:v", "3M", "-maxrate", "7M",
             "-bufsize", "1835k", "-g", 12, "-bf", 2, "-flags", "+cgop" + ("+ildct+ilme" if interlaced else ""), "-sc_threshold",
             1000000000, "-aspect", "16:9" if wide else "4:3", "-c:a", "ac3", "-b:a", "192k"]
    path = work / f"{name}.vob"
    tools.run([*args, "-f", "dvd", path])
    d = bytearray(path.read_bytes())
    path.unlink()
    if telecine:
        soft_telecine(d)
    ticks = round(frames * 90000 * den / num)
    nav = [i for i in range(len(d) // SEC) if d[i * SEC + 17] == 0xBB and d[i * SEC + 0x26:i * SEC + 0x2A] == b"\0\0\1\xbf"]
    start = []
    for k, i in enumerate(nav):
        end = nav[k + 1] if k + 1 < len(nav) else len(d) // SEC
        ps = [_get(d, j * SEC + 23) for j in range(i, end) if d[j * SEC + 17] == 0xE0 and d[j * SEC + 21] & 0x80]
        start.append(min(ps) if ps else start[-1])
    stop = start[1:] + [start[0] + ticks]
    packets = []                                       # subtitles: on from 0.2 s until the end
    for k, rows in enumerate(subs):
        img = np.zeros((60, 520), np.uint8)
        for y0, y1 in rows:
            img[y0:y1, 4:-4] = 1
        pkt = spu_packet(img, 100, 390, [(0, b"\x01\x03\x00\xe0\x04\x00\xf0")])
        t = start[0] + 18000 + k * 900
        packets.append(b"".join(T.pack(0xBD, pkt[i:i + 2000], 0x20 + k, t if not i else None) for i in range(0, len(pkt), 2000)))
    vobus = []
    for k, i in enumerate(nav):
        end = nav[k + 1] if k + 1 < len(nav) else len(d) // SEC
        extra = b"".join(x for j, x in enumerate(packets) if start[k] <= start[0] + 18000 + j * 900 < stop[k])
        head = bytearray(d[i * SEC:(i + 1) * SEC])
        struct.pack_into(">II", head, 0x39, start[k], stop[k])
        struct.pack_into(">I", head, 0x40F, end - i - 1 + len(extra) // SEC)
        vobus.append(bytes(head) + extra + bytes(d[(i + 1) * SEC:end * SEC]))
    cuts = [0] + [min(range(1, len(nav)), key=lambda k: abs(start[k] - start[0] - ticks * c / chapters)) for c in range(1, chapters)]
    cuts.append(len(nav))
    at = lambda k: start[k] - start[0] if k < len(nav) else ticks
    cells = [Real(b"".join(vobus[a:b]), round(at(b) / 90) - round(at(a) / 90)) for a, b in zip(cuts, cuts[1:])]
    return cells, frames


def still_menu(work, name, commands):
    """A still menu with a subpicture that draws a frame around every button."""
    im = Image.new("RGB", (720, 480), (20, 40, 90))
    q = ImageDraw.Draw(im)
    q.text((360, 40), name, fill="white", anchor="mm", font_size=36)
    rects = [(90 + (i // 4) * 300, 90 + (i % 4) * 90, 90 + (i // 4) * 300 + 240, 90 + (i % 4) * 90 + 60) for i in range(len(commands))]
    for i, r in enumerate(rects):
        q.rectangle(r, fill=(70, 70, 120))
        q.text(((r[0] + r[2]) // 2, (r[1] + r[3]) // 2), f"{name} {i + 1}", fill="white", anchor="mm", font_size=28)
    png, es = work / f"{name}.png", work / f"{name}.m2v"
    im.save(png)
    tools.run(["-i", png, "-frames:v", 1, "-r", "30000/1001", "-pix_fmt", "yuv420p", "-c:v", "mpeg2video", "-qscale:v", 3,
               "-aspect", "4:3", "-f", "mpeg2video", es])
    ov = np.zeros((400, 640), np.uint8)
    for x0, y0, x1, y1 in rects:
        x0, y0, x1, y1 = x0 - 40, y0 - 60, x1 - 40, y1 - 60
        ov[y0:y0 + 6, x0:x1] = ov[y1 - 6:y1, x0:x1] = ov[y0:y1, x0:x0 + 6] = ov[y0:y1, x1 - 6:x1] = 1
    pkt = spu_packet(ov, 40, 60, [(0, b"\x01\x03\x00\x00\x04\x00\x00")])
    return T.C(500, [(c, {"rect": r}) for c, r in zip(commands, rects)], still=255, es=es.read_bytes(), spu=[(0, pkt)])


_nav = T.nav_pack


def nav_pack(*a, **k):
    d = _nav(*a, **k)                                  # make the highlights visible: bright frame when selected
    return d.replace(struct.pack(">II", 0x3210FFF0, 0x3210FFFF), struct.pack(">II", 0x00E000F0, 0x00B000F0))


T.nav_pack = nav_pack
EN, FR = [(10, 50)], [(0, 18), (42, 60)]


def disc_A(work):
    cells, frames = encode(work, "A", 15.015, FILM, wide=True, tones=((500, 6), (1500, 2)), chapters=3, subs=(EN, FR), telecine=True)
    v = T.V([T.P(cells, audio=2, subs=2)], wide=True, audio=(("en", 1), ("en", 3)), subs=(("en", 1), ("fr", 1)))
    return dict(vts=[v], fp=T.P(pre=[T.jump_tt(1)])), {"frames": [frames]}


def disc_B(work):
    cells, frames = encode(work, "B", 12.012, NTSC, interlaced=True)
    return dict(vts=[T.V([T.P(cells)])], fp=T.P(pre=[T.jump_tt(1)])), {"frames": [frames]}


def disc_C(work):
    feat, f1 = encode(work, "MAIN", 18.018, NTSC, tones=((500, 2), (1500, 2)), chapters=6, subs=(EN, FR))
    x1, f2 = encode(work, "EXTRA1", 10.01, NTSC, tones=((800, 2), (1500, 2)))
    x2, f3 = encode(work, "EXTRA2", 10.01, NTSC, tones=((1100, 2), (1500, 2)))
    titles = [T.P(c, audio=2, subs=2 if n == 0 else 0, post=[T.call_vtsm()]) for n, c in enumerate((feat, x1, x2))]
    chap = still_menu(work, "CHAP", [*(T.jump_vts_ptt(1, i) for i in range(1, 7)), T.link_pgc(2), T.jump_vts_ptt(2, 1)])
    setup = still_menu(work, "SETUP", [T.set_stn(audio=1), T.set_stn(sub=0x40 | 1), T.jump_vts_ptt(1, 1), T.link_pgc(1),
                                       T.jump_vts_ptt(3, 1)])
    v = T.V(titles, [T.P([chap], entry=3), T.P([setup])], audio=(("en", 1), ("fr", 1)), subs=(("en", 1), ("fr", 1)))
    return dict(vts=[v], fp=T.P(pre=[T.vtsm(1)])), {"frames": [f1, f2, f3]}


def disc_D(work):
    a, f1 = encode(work, "D1", 12.012, NTSC, chapters=3, noise=True)
    b, f2 = encode(work, "D2", 12.012, NTSC, chapters=3, noise=True)
    v = T.V([T.P(a, post=[T.jump_tt(2)]), T.P(b)])
    return dict(vts=[v], fp=T.P(pre=[T.jump_tt(1)])), {"frames": [f1, f2]}


DISCS = {"A": disc_A, "B": disc_B, "C": disc_C, "D": disc_D, "E": disc_C}


# ---------------------------------------------------------------- steps
def make(case):
    work = OUT / case
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    kw, facts = DISCS[case](work)
    T.disc(work, **kw)
    (work / "frames").write_text(" ".join(map(str, facts["frames"])))


def convert(case):
    work = OUT / case
    p = dvd.analyze(work / "disc.iso")
    for t in p.titles:
        v = t.video
        print("title", t.number, t.duration_ms, "ms", v.aspect, v.scan, v.film_fps, "chapters", len(t.chapters),
              "audio", [(a.channels, a.lang) for a in t.audio], "subs", [s.lang for s in t.subs])
    for m in p.menus:
        print("menu", m.name, len(m.buttons), [b.label for b in m.buttons])
    p.extra["keep_work"] = True
    p.build.output = "cdi" if case == "D" else "gdi"
    p.build.output_dir, p.build.output_name = str(work / "out"), case
    if case == "E":
        p.build.titles["t002"].include = False
    if case == "D":                                    # an artificially small CD; only maximum quality may split
        p.build.profile = "quality"
        small = lambda kind, minutes=80: int(os.environ.get("CAP", 2_000_000))
        image.capacity = plan.capacity = small
    r = build.build(p, work / "work")
    for x in r.plans:
        print("plan", x.id, x.width, x.height, f"{x.fps_num}/{x.fps_den}", x.deinterlace, x.duration_ms, "discs", x.discs)
    frames = []
    for f in sorted((work / "work/streams").glob("T*.DCV")):
        with dcv.Reader(f) as d:
            frames.append(d.frame_count)
    want = [int(x) for x in (work / "frames").read_text().split()]
    if case == "E":
        del want[1]
    print("frames", frames, "expected", want)
    check(case, r.ok, "build checks failed")
    check(case, frames == want, f"frame counts {frames}, expected {want}")
    titles = [x for x in r.plans if x.id.startswith("t")]
    if case in "AB":
        rate, how = {"A": (FILM, "ivtc"), "B": (NTSC, "bwdif")}[case]
        x = titles[0]
        check(case, (x.fps_num, x.fps_den, x.deinterlace) == (*rate, how), f"plan {x.fps_num}/{x.fps_den} {x.deinterlace}")
        check(case, abs(x.duration_ms - want[0] * 1000 * rate[1] / rate[0]) < 1, f"duration {x.duration_ms} ms")
    if case == "D":
        check(case, len(r.images) == 2 and [x.discs for x in titles] == [[1], [2]], f"not split over two discs: {r.images}")
    for c in r.checks:
        if not c.ok:
            print("check", c.level, c.name, c.detail)
    for line in r.estimate.removed + r.modified:
        print("note", line)
    print("ok", r.ok, "images", r.images)


START = "S 2400 s chapter 0;"
SCRIPTS = {
    "A": START + "F 90;P plain;press Y;F 60;P en;press Y;F 60;P fr;press X;F 120;press RIGHT;S 300 s chapter 1;F 60;P ch2;S 1500 s end",
    "B": START + "F 120;P a;F 1;P b;F 90;P c;S 1500 s end",
    "C": "S 2400 s node;F 150;P menu;press DOWN;press DOWN;press DOWN;F 10;P sel4;press A;S 600 s chapter 3;F 45;P ch4;"
         "press UP;F 10;press LEFT;F 2;press B;F 30;press B;F 20;press B;F 20",
    "E": "S 2400 s node;F 150;P menu;" + "press DOWN;" * 7 + "F 10;P sel8;press A;F 200;P after",
    "D": START + "F 90;P d1;S 2000 s insert disc 2;F 40;P ask",
}
# C: chapter menu -> chapter 4, the title runs out back to the menu, setup page: audio 2 + subtitles 2 + play; then an extra
TOP = "press UP;" * 8
SCRIPTS["C"] = ("S 2400 s node;F 150;P menu;press DOWN;press DOWN;press DOWN;F 10;P sel4;press A;S 600 s chapter 3;F 45;P ch4;"
                "S 1500 s end;F 150;P back;" + TOP + "press DOWN;" * 6 + "press A;F 120;P setup;press A;F 100;press DOWN;press A;"
                "F 100;press DOWN;press A;S 600 s chapter 0;F 90;P set;S 2000 s end;F 150;" + TOP + "press DOWN;" * 7 +
                "press A;S 600 s chapter 0;F 90;P extra")


# serial lines that must appear in this order
LOG = {"A": ["play title 0", "chapter 0", "sub 0 en", "sub 1 fr", "audio 1 en", "chapter 1", "chapter 2", "end"],
       "B": ["play title 0", "chapter 0", "end"],
       "C": ["button 3", "play title 0 chapter 3", "chapter 3", "end", "button 6", "button 0", "button 1", "audio 1 fr", "sub 1 fr",
             "button 7", "play title 1"],
       "D": ["disc 1 of 2", "play title 0", "end", "play title 1", "insert disc 2"],
       "E": ["button 7", "menu 0"],
       "swap": ["play title 1", "insert disc 2", "disc 2 ok", "chapter 2", "end"]}
TONES = {"A": [500, 1500], "B": [500], "C": [500, 1500], "D": [500], "E": [], "swap": [500]}
RINGS = {"A": {"plain": 270}, "B": {"a": 300, "c": 300}, "C": {"ch4": 300, "extra": 300}, "D": {"d1": 300}}     # diameter on screen
MARKS = {"A": {"plain": (120, "red"), "ch2": (120, "blue")}, "C": {"ch4": (80, "yellow"), "set": (80, "red")}}   # chapter colour
RGB = {"red": (1, 0, 0), "blue": (0, 0, 1), "yellow": (1, 1, 0)}
failures = []


def check(case, ok, what):
    if not ok:
        failures.append(f"{case}: {what}")
        print("FAIL", what)


def tones(wav):
    """Dominant frequency per 0.25 s, silent parts left out, repeats folded."""
    w = wave.open(str(wav))
    a = np.frombuffer(w.readframes(w.getnframes()), "<i2").reshape(-1, w.getnchannels())[:, 0].astype(float)
    n, out = w.getframerate() // 4, []
    for i in range(0, len(a) - n, n):
        x = a[i:i + n]
        if np.sqrt((x ** 2).mean()) > 300:
            hz = int(round(np.argmax(np.abs(np.fft.rfft(x * np.hanning(n)))) * 4 / 100) * 100)
            if not out or out[-1][0] != hz:
                out.append([hz, 1])
            else:
                out[-1][1] += 1
    return [h for h, c in out if c > 1]


def ring(png):
    """Width and height of the white ring, measured from its sides and lower half (the moving box crosses the top)."""
    m = np.asarray(Image.open(png).convert("RGB")).astype(int).min(2) > 190
    m = m[170:400, 150:490]
    cols, rows = np.nonzero(m.sum(0) > 2)[0], np.nonzero(m.sum(1) > 2)[0]
    return (int(cols[-1] - cols[0] + 1), int(2 * (rows[-1] + 170 - 239.5))) if len(cols) else (0, 0)


def emulate(image_path, run, script, case):
    h = emu.run(str(image_path), str(run), [s for s in (script + ";X").split(";") if s.strip()], wall=int(os.environ.get("WALL", 150)))
    log = (run / "serial.txt").read_text(errors="replace")
    print("\n".join(l for l in log.splitlines() if "DVDC:" in l and "stats" not in l and "ram " not in l))
    print("stats", re.findall(r"stats shown .*", log)[-1:])
    check(case, h.get("input_result") in ("end", "done"), f"script stopped at step {h.get('input_steps_done')}")
    check(case, "Unhandled exception" not in log and "panic" not in log, "player crashed")
    check(case, "DVDC: error" not in log, "player reported an error")
    pos = 0
    for want in LOG[case]:
        m = re.compile("DVDC: .*" + want).search(log, pos)
        check(case, m, f"missing in serial log: {want}")
        pos = m.end() if m else pos
    if case == "E":
        check(case, "play title" not in log, "the button of the left-out title started a title")
    heard = tones(run / "audio.wav")
    print("tones", heard)
    check(case, set(heard) == set(TONES[case]), f"tones {heard}, expected {TONES[case]}")
    for name, d in RINGS.get(case, {}).items():
        w, hh = ring(run / f"{name}.png")
        print("ring", name, w, hh)
        check(case, abs(w - d) <= 5 and abs(hh - d) <= 5, f"{name}.png: ring {w}x{hh}, expected round {d}")
    for name, (y, colour) in MARKS.get(case, {}).items():
        got = Image.open(run / f"{name}.png").convert("RGB").getpixel((93, y))
        check(case, tuple(int(v > 128) for v in got) == RGB[colour], f"{name}.png: chapter mark {got}, expected {colour}")


def boot(case):
    work = OUT / case
    imgs = sorted((work / "out").rglob("*.gdi")) + sorted((work / "out").rglob("*.cdi"))
    if case != "D":
        return emulate(imgs[0], work / "run", SCRIPTS[case], case)
    assert len(imgs) == 2, imgs
    a, b = (manifest.parse(image.read_file(i, "PROJECT.DCM")) for i in imgs)
    print("manifests: disc", a["disc_index"], b["disc_index"], "of", a["disc_count"], b["disc_count"], "differing keys",
          [k for k in a if a[k] != b[k]])
    check(case, a["disc_index"] == 1 and b["disc_index"] == 2 and {k for k in a if a[k] != b[k]} <= {"crc32", "disc_index"},
          "the two manifests do not agree")
    emulate(imgs[0], work / "run", SCRIPTS[case], case)
    swap(work, imgs)


def swap(work, imgs):
    """Change discs for real with the player's test build ("make test"): disc 2 is in the same image as *.D2."""
    elf = ROOT / "player/build/test/player.elf"
    if not elf.is_file():
        return print("swap: skipped, no test player")
    nm = subprocess.run(["/opt/toolchains/sh-elf/bin/sh-elf-nm", str(elf)], capture_output=True, text=True).stdout
    at = int(re.search(r"(\w+) \w _?dvdc_test_disc", nm)[1], 16)
    lid = lambda v: f"W {at} {v};"   # poke: decimal address
    files = [("1ST_READ.BIN", elf.with_suffix(".bin"))]
    for name in ("PROJECT.DCM", "MENUS.DCI", "T001_01.DCV"):
        files.append((name, image.read_file(imgs[0], name)))
    files += [("PROJECT.D2", image.read_file(imgs[1], "PROJECT.DCM")), ("MENUS.D2", image.read_file(imgs[1], "MENUS.DCI")),
              ("T002_01.D2", image.read_file(imgs[1], "T002_01.DCV"))]
    both = image.make_gdi(files, work / "swap", "swap", "TEST")
    emulate(both, work / "swaprun", "S 2400 s insert disc 2;F 20;P ask;" + lid(1) + "F 60;" + lid(2) +
            "S 600 s disc 2 ok;S 600 s chapter;F 90;P two;S 1500 s end;F 60", "swap")


if __name__ == "__main__":
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument("cases", nargs="+", choices=list(DISCS))
    a.add_argument("--stage", default="all", choices=["make", "build", "boot", "all"])
    a = a.parse_args()
    for case in a.cases:
        for name, f in (("make", make), ("build", convert), ("boot", boot)):
            if a.stage in (name, "all"):
                print(f"== {case} {name}", flush=True)
                f(case)
    print("\n".join(["FAILED", *failures]) if failures else "passed: " + " ".join(a.cases))
    sys.exit(bool(failures))

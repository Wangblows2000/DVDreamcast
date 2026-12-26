#!/usr/bin/env python3
"""Make a small synthetic disc folder (no DVD needed) for player and image tests.

usage: make_fixture.py OUTDIR [--seconds N]      (default 40; the second title lasts half as long)
Writes PROJECT.DCM, MENUS.DCI, T001_01.DCV (4:3, 25 fps, 512x384, 44.1 kHz), T002_01.DCV (16:9, 24000/1001, 512x288),
M001.DCV (still menu, 2x2 buttons), M002.DCV (moving 16:9 menu with sound, loops) and project.json into OUTDIR.
Title 1: colour bars + frame counter, chapters every 8 s (at 0, 8, 16...), audio 1 = 440 Hz beep each second (stereo),
audio 2 = 1000 Hz beep twice a second (mono), subtitles English / Deutsch: one line every 4 s for 2.5 s, forced event at 5 s."""
import argparse, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import numpy as np
from PIL import Image, ImageDraw, ImageFont
from dvdreamcast import model
from dvdreamcast.build import dcv, manifest
from dvdreamcast.media import bitmap, encset, tools

PID = 0xDC0F1C5E


def font(px):
    return ImageFont.load_default(px)


def premul(im):
    a = np.asarray(im.convert("RGBA"), np.float32) / 255
    a = a.copy()
    a[..., :3] *= a[..., 3:]
    return a


def text_bitmap(txt, H, px=30, colour=(255, 255, 160)):
    """White-ish text with a black outline at the bottom centre, like a DVD subtitle."""
    im = Image.new("RGBA", (640, H))
    ImageDraw.Draw(im).multiline_text((320, H - 24), txt, font=font(px), fill=colour, anchor="md", align="center",
                                      stroke_width=2, stroke_fill=(0, 0, 0))
    return bitmap.make(premul(im), 0, 0)


def video(path, w, h, fps, frames, src, label, chapters=()):
    vf = (f"drawtext=text='{label} frame %{{n}}':x=(w-tw)/2:y=h/3:fontsize=h/12:fontcolor=white:box=1:boxcolor=black@0.7,"
          f"drawtext=text='#':x='mod(n*4,w)':y=h*0.6:fontsize=h/10:fontcolor=white") if label else "null"
    gop = 3 * round(eval(fps) / 6) + 1                                # 1 + n * (B B P): whole mini-groups
    num, _, den = fps.partition("/")
    kf = "+".join(f"eq(n,{c})" for c in chapters)
    tools.run(["-f", "lavfi", "-i", f"{src}=s={w}x{h}:r={fps}", "-vf", f"{vf},scale={encset.SCALE_COLOUR},{encset.TAIL}", "-frames:v", frames, "-c:v", "mpeg1video",
               "-g", gop, "-bf", 2, "-flags", "+cgop", "-sc_threshold", 1000000000, "-b:v", "1500k", "-maxrate", "2500k", "-bufsize", "1200k",
               *(["-force_key_frames", "expr:" + kf] if kf else []), "-f", "mpeg1video", path])
    return int(num), int(den or 1)


def beeps(seconds, rate, hz, per_s, channels):
    t = np.arange(round(seconds * rate)) / rate
    x = np.sin(2 * np.pi * hz * t) * ((t * per_s) % 1 < 0.25) * 12000
    if channels == 1:
        return x.astype(np.int16)
    return np.stack([x, x * ((t % 2) < 1)], 1).astype(np.int16)        # the right side beeps only every other second


def make_title(out, tmp, n, w, h, fps, seconds, src, aspect, rate, ch_s):
    num, den = (int(v) for v in (fps + "/1").split("/")[:2])
    frames = round(seconds * num / den)
    chap = [round(s * num / den) for s in range(0, int(seconds), ch_s)]
    m1v = tmp / f"t{n}.m1v"
    video(m1v, w, h, fps, frames, src, f"T{n}", chap)
    H, subs = (360 if aspect else 480), []
    for lang, line in (("English", "subtitle"), ("Deutsch", "Untertitel")):
        t = []
        for k in range(int(seconds) // 4):
            x = text_bitmap(f"{lang} {line} {k + 1}\nT{n} at {k * 4 + 1} s", H)
            t.append(dcv.SubEvent(k * 4000 + 1000, k * 4000 + 3500, *x))
        x = text_bitmap(f"FORCED ({lang})", H, 26, (255, 90, 90))
        t.append(dcv.SubEvent(5000 + 3000, 5000 + 3800, *x, forced=True))
        subs.append(t)
    dur = round(frames * 1000 * den / num)
    aud = [beeps(seconds + 0.1, rate, 440, 1, 2), beeps(seconds + 0.1, rate, 1000, 2, 1)]
    dcv.write(out / f"T{n:03d}_01.DCV", m1v, width=w, height=h, fps_num=num, fps_den=den, aspect=aspect, project_id=PID,
              audio=aud, audio_rate=rate, subs=subs, chapter_frames=chap)
    t = model.Title(id=f"t{n:03d}", number=n, name=f"Test title {n}", kind="feature" if n == 1 else "extra", duration_ms=dur,
                    video=model.VideoInfo("PAL" if num == 25 else "NTSC", 720, 576 if num == 25 else 480, num, den,
                                          "16:9" if aspect else "4:3"),
                    chapters=[model.Chapter(i + 1, round(c * 1000 * den / num), f"Chapter {i + 1}") for i, c in enumerate(chap)],
                    audio=[model.AudioTrack(0, 0, 0x80, channels=2, lang="en", name="English"),
                           model.AudioTrack(1, 1, 0x81, channels=1, lang="de", name="Deutsch")],
                    subs=[model.SubTrack(0, 0, 0x20, "en", "English", has_forced=True),
                          model.SubTrack(1, 1, 0x21, "de", "Deutsch", has_forced=True)])
    f = manifest.TitleFacts(t.id, dur, [(0, dur, 1)], [c.start_ms for c in t.chapters], [(0, 2), (1, 1)], [(0, True), (1, True)])
    return t, f


def make_menu(out, tmp, n, H, labels, still, seconds, title):
    """Background picture (or moving bars with sound) + overlay + per-button normal/select/action bitmaps."""
    W, Hc = 640, 480 if H == 480 else 368             # coded height: a multiple of 16, the full frame fills it
    bg = Image.new("RGB", (640, H), (20, 30, 90))
    d = ImageDraw.Draw(bg)
    for y in range(H):
        d.line((0, y, 640, y), fill=(20, 30 + y * 60 // H, 90 + y * 100 // H))
    d.text((320, H // 8), title, font=font(40), fill="white", anchor="mm")
    m1v, aud = tmp / f"m{n}.m1v", []
    fps = "25" if still else "30000/1001"
    num, den = (int(v) for v in (fps + "/1").split("/")[:2])
    frames = 1 if still else round(seconds * num / den)
    if still:
        bg.resize((W, Hc), Image.Resampling.LANCZOS).save(tmp / "bg.png")
        tools.run(["-i", tmp / "bg.png", "-frames:v", 1, "-r", 25, "-c:v", "mpeg1video", "-vf", f"scale={encset.SCALE_COLOUR},{encset.TAIL}", "-qscale:v", 2, "-pix_fmt", "yuv420p",
                   "-flags", "+cgop", "-sc_threshold", 1000000000, "-f", "mpeg1video", m1v])
    else:
        video(m1v, W, Hc, fps, frames, "testsrc2", "")
        aud = [beeps(seconds + 0.1, 44100, 660, 0.5, 2)]
    dcv.write(out / f"M{n:03d}.DCV", m1v, width=W, height=Hc, fps_num=num, fps_den=den, aspect=int(H == 360), project_id=PID,
              audio=aud, audio_rate=44100 if aud else 0)
    rects, buttons, images = [], [], []
    for k, lab in enumerate(labels):
        c, r = k % 2, k // 2
        x, y, w, h = 50 + c * 290, H * (3 + 3 * r) // 10, 250, H // 6
        rects.append((x, y, w, h))
        st = []
        for colour, wd in (((200, 200, 200), 2), ((255, 220, 0), 5), ((255, 60, 60), 8)):
            im = Image.new("RGBA", (w, h))
            q = ImageDraw.Draw(im)
            q.rounded_rectangle((1, 1, w - 2, h - 2), 10, (0, 0, 0, 120), colour, wd)
            q.text((w // 2, h // 2), lab, font=font(22), fill=colour, anchor="mm")
            st.append(bitmap.make(premul(im), x, y))
        images.append(tuple(st))
        cnt = len(labels)
        buttons.append(model.Button(x, y, x + w - 1, y + h - 1, k - 2 if k > 1 else k, k + 2 if k + 2 < cnt else k,
                                    k - 1 if c else k, k + 1 if not c and k + 1 < cnt else k, label=lab))
    ov = Image.new("RGBA", (640, H))
    ImageDraw.Draw(ov).rectangle((20, H // 5, 620, H - 20), outline=(255, 255, 255, 200), width=3)
    dur = round(frames * 1000 * den / num)
    m = model.Menu(f"m{n:03d}", name=title, still=still, has_audio=bool(aud), still_ms=None if still else 0, loops=not still,
                   buttons=buttons, duration_ms=dur, video=model.VideoInfo("NTSC", 640, H, num, den, "16:9" if H == 360 else "4:3"))
    return m, manifest.MenuFacts(m.id, n, dur, bitmap.make(premul(ov), 0, 0), images)


def make(out, seconds=40):
    out = Path(out)
    tmp = out / "tmp"
    tmp.mkdir(parents=True, exist_ok=True)
    t1, f1 = make_title(out, tmp, 1, 512, 384, "25", seconds, "smptebars", 0, 44100, 8)
    t2, f2 = make_title(out, tmp, 2, 512, 288, "24000/1001", seconds / 2, "testsrc2", 1, 44100, 5)
    m1, g1 = make_menu(out, tmp, 1, 480, ["Play title 1", "Play title 2 (16:9)", "T1 chapter 3 + German", "Second menu"], True, 0, "Test menu")
    m2, g2 = make_menu(out, tmp, 2, 360, ["Subtitles on", "Subtitles off", "Resume", "Back"], False, 6, "Moving menu")
    N = model.NavNode
    p = model.Project(name="DVDreamcast test disc", project_id=PID, titles=[t1, t2], menus=[m1, m2])
    p.nav = model.Navigation(0, 0, [
        N("menu", menu="m001", button=0, targets=[1, 2, 3, 4]),                       # 0 main menu
        N("play", title="t001", next=0, menu_node=0),                                  # 1
        N("play", title="t002", next=0, menu_node=4),                                  # 2
        N("play", title="t001", chapter=2, set_audio=1, set_sub=1, next=0, menu_node=0),   # 3
        N("menu", menu="m002", button=0, targets=[5, 6, 7, 0], menu_node=0),           # 4
        N("menu", menu="m002", button=0, set_sub=0, targets=[5, 6, 7, 0], menu_node=0),    # 5
        N("menu", menu="m002", button=1, set_sub=-1, targets=[5, 6, 7, 0], menu_node=0),   # 6
        N("resume", next=1, menu_node=0)])                                             # 7
    p.default_choices()
    dcm, dci, mod = manifest.compile_project(p, [f1, f2], [g1, g2])
    assert not mod, mod
    (out / "PROJECT.DCM").write_bytes(dcm)
    (out / "MENUS.DCI").write_bytes(dci)
    p.save(out / "project.json")
    for f in tmp.iterdir():
        f.unlink()
    tmp.rmdir()
    checks = manifest.verify(dcm, dci, [f.name for f in out.iterdir()])
    for f in sorted(out.glob("*.DCV")):
        checks += dcv.verify(f)
    return p, checks


if __name__ == "__main__":
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument("out")
    a.add_argument("--seconds", type=float, default=40)
    a = a.parse_args()
    _, cs = make(a.out, a.seconds)
    for c in cs:
        print("ok  " if c.ok else "FAIL", c.name, "-", c.detail)
    sys.exit(not all(c.ok for c in cs))

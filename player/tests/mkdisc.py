#!/usr/bin/env python3
"""Make synthetic test discs for the player (flash+beep clips, menus, graph, multi-disc, damage) out of the real muxer,
manifest compiler structures and image writer.

usage: mkdisc.py OUTDIR [--player player.bin] [--variant NAME]...       variants: see VARIANTS
Every second of the title shows a white square for the first 2 pictures, exactly when a beep starts (track 0: 1000 Hz, track 1:
500 Hz, track 2: mono 2000 Hz); a frame counter is drawn as 16 black/white blocks in the top left corner (LSB first)."""
import argparse, os, struct, subprocess, sys, zlib
from pathlib import Path
import numpy as np
from PIL import Image, ImageDraw, ImageFont
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from dvdreamcast.build import dcv, manifest as mf
from dvdreamcast.media import adpcm, bitmap, tools
from dvdreamcast.image import make_gdi, make_cdi

FONT = '/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf'
PID = 0x1234ABCD

def frames(n, w, h, fps, label, still=False):
    """RGB pictures with a moving bar, the counter and the flash."""
    f = ImageFont.truetype(FONT, h // 8)
    for i in range(n):
        im = Image.new('RGB', (w, h), (20, 40, 90)); d = ImageDraw.Draw(im)
        d.rectangle([0, 0, w - 1, h - 1], outline=(255, 200, 0), width=3)
        d.ellipse([w * .3, h * .5 - w * .2, w * .7, h * .5 + w * .2], outline=(90, 200, 120), width=3)     # round = geometry right
        if not still:
            x = i * 4 % (w - 20); d.rectangle([x, h * .8, x + 20, h * .9], fill=(255, 80, 80))
            if i % round(fps) < 2: d.rectangle([w * .4, h * .35, w * .6, h * .65], fill=(255, 255, 255))
            for b in range(16): d.rectangle([w * .05 + b * w // 24, h * .05, w * .05 + (b + 1) * w // 24 - 1, h * .12], fill=(255,) * 3 if i >> b & 1 else (0, 0, 0))
            t = f'{label} {i / fps:.1f}'
        else: t = label
        d.text((w * .06, h * .16), t, (255, 255, 255), font=f)
        yield im

def m1v(path, n, w, h, num, den, label, still=False, kbps=1200, keys=()):
    fps = num / den
    p = subprocess.Popen([str(tools.find_ffmpeg()), '-loglevel', 'error', '-y', '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-s', f'{w}x{h}', '-r', f'{num}/{den}',
        '-i', '-', '-vf', 'scale=out_range=full:out_color_matrix=bt601,format=yuv420p', '-c:v', 'mpeg1video', '-g', '12', '-bf', '2', '-flags', '+cgop',
        '-sc_threshold', '1000000000', '-b:v', f'{kbps}k', '-strict', '-1', '-threads', '1',
        *(['-force_key_frames', 'expr:' + '+'.join(f'eq(n,{k})' for k in keys)] if keys else []), '-f', 'mpeg1video', str(path)], stdin=subprocess.PIPE)
    for im in frames(n, w, h, fps, label, still): p.stdin.write(im.tobytes())
    p.stdin.close(); assert p.wait() == 0

def beeps(sec, rate, hz, ch=2, frame_s=0.04, offset=0):
    t = np.arange(int((sec + 1) * rate)) / rate + offset; on = t % 1 < 0.08
    s = (np.sin(2 * np.pi * hz * t) * on * 12000).astype(np.int16)
    return np.stack([s, s], 1) if ch == 2 else s

def bmp(text, size, colour=(255, 255, 255), box=None, x=None, y=0, width=640):
    """Rendered text (or a frame box = (w, h)) -> (x, y, w, h, dci_bitmap)"""
    if box: im = Image.new('RGBA', box); ImageDraw.Draw(im).rectangle([0, 0, box[0] - 1, box[1] - 1], outline=(*colour, 255), width=5)
    else:
        f = ImageFont.truetype(FONT, size); l, t, r, b = f.getbbox(text, stroke_width=2)
        im = Image.new('RGBA', (r - l + 2, b - t + 2)); ImageDraw.Draw(im).text((1 - l, 1 - t), text, (*colour, 255), font=f, stroke_width=2, stroke_fill=(0, 0, 0, 255))
    a = np.asarray(im).astype(np.float64) / 255; a[..., :3] *= a[..., 3:]
    return bitmap.make(a, (width - im.width) // 2 if x is None else x, y)

class Dcm:
    """PROJECT.DCM written from plain tuples (independent of the converter's Project)."""
    def __init__(s, name='Test disc', disc=1, discs=1, flags=0):
        s.t = {k: [] for k in mf.TABLES}; s.s = bytearray(); s.name, s.disc, s.discs, s.flags = name, disc, discs, flags; s.first, s.root = 0, mf.NONE; s.dci = bytearray()
    def str(s, x): o = len(s.s); s.s += x.encode() + b'\0'; return o
    def add(s, k, *v): s.t[k].append(mf.RECORD[k].pack(*v)); return len(s.t[k]) - 1
    def image(s, im):
        if im is None: return mf.NONE
        x, y, w, h, d = im; s.dci += bytes(-len(s.dci) % 4); o = len(s.dci); s.dci += d; return s.add('images', o, len(d), x, y, w, h)
    def title(s, name, ms, parts, chapters, audio, subs, aspect=0, da=0, ds=-1, kind=0):
        a = [len(s.t[k]) for k in ('parts', 'chapters', 'audio', 'subs')]
        for i, p in enumerate(parts): s.add('parts', *p, i + 1, 0)
        for c in chapters: s.add('chapters', c, s.str(''))
        for i, (l, n, ch) in enumerate(audio): s.add('audio', l.encode(), s.str(n), ch, 2, 0, i)
        for i, (l, n, fl) in enumerate(subs): s.add('subs', l.encode(), s.str(n), 0, 0, fl, i)
        return s.add('titles', s.str(name), ms, a[0], len(parts), a[1], len(chapters), a[2], len(audio), a[3], len(subs), aspect, kind, da if audio else -1, ds, 0)
    def menu(s, stream, buttons, overlay=None, hold=0, loop=0, start=0, aspect=0, flags=0):
        fb = len(s.t['buttons'])
        for x, y, w, h, nav, fl, n, se, ac in buttons: s.add('buttons', x, y, w, h, *nav, fl, 0, 0, 0, s.image(n), s.image(se), s.image(ac))
        return s.add('menus', stream, fb, len(buttons), s.image(overlay), hold, loop, start, aspect, flags, 0, 0, s.str('Menu'))
    def node(s, typ, a=0, b=0, c=mf.NONE, nxt=mf.NONE, menu=mf.NONE, targets=(), au=-1, su=-1):
        ft = len(s.t['targets'])
        for t in targets: s.add('targets', t)
        return s.add('nodes', typ, au, su, 0, a, b, c, nxt, menu, ft)
    def bytes(s, pid=PID):
        ts = s.str(s.name); out, tab = bytearray(mf.HEADER.size), []
        for k in mf.TABLES:
            out += bytes(-len(out) % 4); blob = bytes(s.s) if k == 'strings' else b''.join(s.t[k])
            tab += [len(out), len(blob) if k == 'strings' else len(s.t[k])]; out += blob
        head = lambda crc: mf.HEADER.pack(mf.MAGIC, 1, 0, len(out), crc, pid, s.disc, s.discs, ts, s.first, s.root, s.flags, *tab, 0, 0, 0, 0)
        out[:mf.HEADER.size] = head(0); out[:mf.HEADER.size] = head(zlib.crc32(out)); return bytes(out)

def subs_for(sec, name, y=400):
    return [dcv.SubEvent(i * 2000 + 500, i * 2000 + 2000, *bmp(f'{name} subtitle {i + 1}', 28, (255, 240, 120), y=y)) for i in range(sec // 2)]

def build(out, player, variant='main', sec=40):
    out = Path(out); w = out / 'work'; w.mkdir(parents=True, exist_ok=True); opt = VARIANTS[variant]
    rate = opt.get('rate', 44100); num, den = opt.get('fps', (25, 1)); W, H = opt.get('size', (512, 384)); asp = opt.get('aspect', 0); fps = num / den
    n = round(sec * fps); key = f'{W}x{H}_{num}_{den}_{sec}_{asp}'
    ch_ms = [0, 8000, 16000, 24000, 32000]; ck = [round(c * fps / 1000) for c in ch_ms]
    v = w / f'{key}.m1v'
    if not v.exists(): m1v(v, n, W, H, num, den, 'Title 1', keys=ck[1:])
    per = round(fps) / fps                                   # the flash comes every round(fps) pictures
    au = [beeps(sec, rate, 1000), beeps(sec, rate, 500), beeps(sec, rate, 2000, 1)]
    if per != 1:
        t = np.arange(int((sec + 1) * rate)) / rate; au = [np.stack([(np.sin(2 * np.pi * f * t) * (t % per < .08) * 12000).astype(np.int16)] * 2, 1) for f in (1000, 500)] + [beeps(sec, rate, 2000, 1)]
    if opt.get('noaudio'): au = []
    adp = [adpcm.encode(a, rate, w) for a in au]; hy = 280 if asp else 400
    sb = [subs_for(sec, 'English', hy), subs_for(sec, 'Deutsch', hy - 40)]
    for e in sb[1][::3]: e.forced = True
    kw = dict(width=W, height=H, fps_num=num, fps_den=den, aspect=asp, project_id=PID, audio=adp, audio_rate=rate if au else 0, subs=sb)
    gops = dcv.index_m1v(v); parts = opt.get('parts', 1); files = {}
    cuts = [next(g.first_frame for g in gops if g.first_frame >= n * k // parts) for k in range(parts)] + [n]
    pl = []; bl = adpcm.SAMPLES
    for k in range(parts):
        a, b = cuts[k], cuts[k + 1]; s0 = round(a * 1000 * den / num); p = w / f'{variant}_{k}.dcv'
        pcm = [x[round(a * rate * den / num):] for x in au]
        dcv.write(p, v, **{**kw, 'audio': [adpcm.encode(x, rate, w) for x in pcm] if parts > 1 else adp}, start_ms=s0, chapter_frames=[c for c in ck if a <= c < b], frames=(a, b), gops=gops)
        files[f'T001_{k + 1:02d}.DCV'] = p; disc = (1 if k * 2 < parts else 2) if opt.get('discs') else 1
        pl.append((s0, round(b * 1000 * den / num), disc))
    # second title: 6 s of 16:9 23.976 fps, no subtitles, one audio track
    v2 = w / 't2.m1v'
    if not v2.exists(): m1v(v2, 144, 512, 288, 24000, 1001, 'Wide')
    a2 = [adpcm.encode(beeps(6.006, 32000, 700), 32000, w)]
    dcv.write(w / 't2.dcv', v2, width=512, height=288, fps_num=24000, fps_den=1001, aspect=1, project_id=PID, audio=a2, audio_rate=32000)
    files['T002_01.DCV'] = w / 't2.dcv'
    # menus: 0 moving loop with music, 1 still, 2 moving, ends into the title
    for name, still, cnt, aud in (('m1', False, 100, True), ('m2', True, 1, False), ('m3', False, 50, False)):
        p = w / f'{name}.m1v'
        if not p.exists(): m1v(p, cnt, 512, 384, 25, 1, {'m1': 'Loop', 'm2': 'Still menu', 'm3': 'Intro'}[name], still, 1000)
        t = np.arange(int(5 * 44100)) / 44100; tone = (np.sin(2 * np.pi * 250 * t) * 6000).astype(np.int16)     # 4 s = whole periods: a click = not seamless
        dcv.write(w / f'{name}.dcv', p, width=512, height=384, fps_num=25, fps_den=1, project_id=PID,
                  audio=[adpcm.encode(np.stack([tone, tone], 1), 44100, w)] if aud else [], audio_rate=44100 if aud else 0)
        files[f'M00{name[1]}.DCV'] = w / f'{name}.dcv'
    def dcm(disc=1):
        d = Dcm(disc=disc, discs=2 if opt.get('discs') else 1, flags=1 if num == 25 else 0)
        d.title('Main title', round(n * 1000 * den / num), pl, ch_ms, [('en', 'English', 2), ('de', 'Deutsch', 2), ('en', 'Commentary é', 1)][:len(au)], [('en', 'English', 0), ('de', 'Deutsch', 2)], asp)
        d.title('Wide extra with a very long name that does not fit on one line', 6006, [(0, 6006, 1)], [0], [('fr', 'Français', 2)], [], 1, kind=1)
        if opt.get('nomenus'): return d
        def btn(i, k, text, y, fl=0): return (170, y, 300, 44, ((i - 1) % k, (i + 1) % k, i, i), fl, None, bmp('', 0, (255, 255, 0), (300, 44), 170, y), bmp('', 0, (255, 60, 60), (300, 44), 170, y))
        def ov(ts, y0): 
            im = np.zeros((480, 640, 4)); 
            for i, t in enumerate(ts):
                x, y, a, b, data = bmp(t, 26, y=y0 + 8 + i * 60); im[y:y + b, x:x + a] = bitmap.to_rgba(data) / 255; im[y:y + b, x:x + a, :3] *= im[y:y + b, x:x + a, 3:]
            return bitmap.make(im, 0, 0)
        L = ['Play', 'Chapter 3 only', 'Wide extra', 'Setup']; d.menu(1, [btn(i, 4, t, 180 + i * 60) for i, t in enumerate(L)], ov(L, 180), flags=1, start=1000)
        L = ['German audio', 'Subtitles on', 'Back', 'Auto']; d.menu(2, [btn(i, 4, t, 180 + i * 60, int(i == 3)) for i, t in enumerate(L)], ov(L, 180))
        d.menu(3, [], flags=2); d.menu(mf.NONE, [btn(0, 1, 'x', 300)], ov(['Black menu'], 300), hold=3000)
        #      0 intro -> 1; 1 main menu; 2 play all; 3 chapter 3; 4 wide; 5 setup; 6 setup+audio; 7 setup+sub; 8 black -> 1; 9 resume
        d.node(1, 2, nxt=1); d.node(1, 0, mf.KEEP_BUTTON, targets=(2, 3, 4, 5)); d.node(2, 0, 0, nxt=4, menu=1); d.node(2, 0, 2, 3, nxt=1, menu=5); d.node(2, 1, 0, nxt=1, menu=1)
        d.node(1, 1, 0, targets=(6, 7, 1, 8)); d.node(1, 1, 0, targets=(6, 7, 1, 8), au=1); d.node(1, 1, 1, targets=(6, 7, 1, 8), su=0); d.node(1, 3, 0, nxt=1, targets=(9,)); d.node(3, nxt=1)
        d.first, d.root = 0, 1; return d
    d = dcm(); data = {'PROJECT.DCM': d.bytes(), 'MENUS.DCI': bytes(d.dci) or bytes(4)}
    if opt.get('discs') == 2:                                 # both "discs" in one image for the test player: *.D2 = disc 2
        d2 = dcm(2); data['PROJECT.D2'] = d2.bytes(); data['MENUS.D2'] = bytes(d2.dci)
        files = {(k[:-3] + 'D2' if k.startswith('T001') and int(k[5:7]) * 2 > parts + 1 else k): p for k, p in files.items()}
    b = bytearray(data['PROJECT.DCM'])
    if opt.get('corrupt') == 'crc': b[400] ^= 0x55
    if opt.get('corrupt') == 'ref':                           # valid checksum, impossible index
        nodes = struct.unpack_from('<I', b, 40 + 7 * 8)[0]; struct.pack_into('<I', b, nodes + 4, 77); b[12:16] = bytes(4); struct.pack_into('<I', b, 12, zlib.crc32(b))
    if opt.get('corrupt') == 'ver': struct.pack_into('<H', b, 4, 2)
    data['PROJECT.DCM'] = bytes(b)
    if opt.get('drop'): files.pop(opt['drop'], None); data.pop(opt['drop'], None)
    if opt.get('smash'):                                      # damage inside the title: one chunk header, one stretch of video
        p = files['T001_01.DCV']; q = w / 'smash.dcv'; x = bytearray(p.read_bytes()); idx = 2048
        s = struct.unpack_from('<I', x, idx + 8 * 6)[0] * 2048; x[s:s + 64] = bytes(64)
        s = struct.unpack_from('<I', x, idx + 8 * 12)[0] * 2048; x[s + 90000:s + 90400] = os.urandom(400) if s + 90400 < len(x) else b''
        q.write_bytes(x); files['T001_01.DCV'] = q
    lst = [('1ST_READ.BIN', Path(player)), *data.items(), *sorted(files.items())]
    return make_cdi(lst, out / f'{variant}.cdi', 'TEST') if opt.get('cdi') else make_gdi(lst, out, variant, 'TEST')

VARIANTS = {'main': {}, 'cdi': {'cdi': 1}, 'parts': {'parts': 3}, 'discs': {'parts': 2, 'discs': 2}, 'nomenus': {'nomenus': 1}, 'wide': {'aspect': 1, 'size': (640, 360 // 16 * 16)},
            'film': {'fps': (24000, 1001)}, 'big': {'size': (640, 480)}, 'silent': {'noaudio': 1}, 'crc': {'corrupt': 'crc'}, 'ref': {'corrupt': 'ref'}, 'ver': {'corrupt': 'ver'},
            'nomanifest': {'drop': 'PROJECT.DCM'}, 'notitle': {'drop': 'T001_01.DCV'}, 'nodci': {'drop': 'MENUS.DCI'}, 'smash': {'smash': 1}, 'r22': {'rate': 22050, 'nomenus': 1}}
if __name__ == '__main__':
    ap = argparse.ArgumentParser(); ap.add_argument('out'); ap.add_argument('--player', default=str(ROOT / 'player/build/player.bin')); ap.add_argument('--variant', action='append')
    a = ap.parse_args()
    for v in a.variant or ['main']: print(build(a.out, a.player, v))

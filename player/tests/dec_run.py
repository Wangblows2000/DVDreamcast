#!/usr/bin/env python3
"""Whole decoder test: encodes clips from a video file (the test DVD, or any file ffmpeg reads), then
  1. host decoder against ffmpeg's: PSNR of every picture, no drift inside a GOP     2. m1v_decode_to against m1v_decode + yuv_upload
  3. fuzzing with sanitizers                                                       4. SH-4 build in the emulator: same check sum per picture
usage: dec_run.py [--iso PATH] [--quick] [--no-sh4]   or   dec_run.py --colour (YUV texture on screen against the formula)      (SH-4 part: KallistiOS environment must be set up)
Python with numpy; ffmpeg from $FFMPEG or ~/.cache/dvdreamcast/ffmpeg/bin. Scratch files: ~/.cache/dvdreamcast/scratch/dec."""
import os, subprocess, sys
import numpy as np
HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.expanduser('~/.cache/dvdreamcast/scratch/dec'); os.makedirs(OUT, exist_ok=True)
FF = os.environ.get('FFMPEG', os.path.expanduser('~/.cache/dvdreamcast/ffmpeg/bin/ffmpeg'))
a = sys.argv[1:]
ISO = a[a.index('--iso') + 1] if '--iso' in a else os.path.expanduser('~/nanacast.iso')
NOISE = 'noise=alls=25:allf=t,rotate=0.3*sin(t*3):ow=iw:oh=ih,'
#        name        w    h   kbps bf seconds filter  extra options
CLIPS = [('t352',   352, 240,  400, 2, 100, '', ''),
         ('t352hi', 352, 240, 4000, 2, 100, NOISE, ''),
         ('t368',   368, 208,  600, 1, 100, '', ''),                       # odd number of macroblocks: padded texture rows
         ('t512',   512, 384, 1500, 2, 100, '', '-slices 24'),
         ('t640w',  640, 352, 2000, 1, 700, '', '-slices 22'),
         ('t640',   640, 480, 2200, 2, 100, '', '-slices 30'),
         ('t640n',  640, 480, 6000, 0, 100, NOISE, '-slices 30'),
         ('tintra', 512, 480, 5000, 0, 100, '', '-g 1 -slices 30'),
         ('tq1',    320, 240, 20000, 2, 100, NOISE, '-qmin 1 -qscale:v 1'),  # escapes, full coefficient range
         ('tq31',   640, 480,  300, 2, 700, '', '-qscale:v 31'),
         ('tmat',   512, 384, 1500, 1, 700, '', '-mbd rd -trellis 2 -mpv_flags +qp_rd -intra_matrix ' + ','.join(['8'] + ['20'] * 63) + ' -inter_matrix ' + ','.join(['24'] * 64))]

def run(cmd, **k): return subprocess.run([str(c) for c in cmd], check=True, capture_output=True, text=True, **k).stdout
def colour():
    """dec_yuv.c in the emulator: the middle of each of the 64 fields must be the RGB of the formula in yuv.c, at every size"""
    from PIL import Image
    elf = os.path.join(OUT, 'dec_yuv.elf'); sizes = [(640, 480), (512, 384), (640, 352), (352, 240), (368, 208)]
    run(['make', '-s', '-C', HERE, '-f', 'Makefile.dec', 'colour', 'OUT=' + OUT])
    steps = [s for w, h in sizes for s in (f'S 3000 s SHOW {w} {h}', 'F 6', f'P c{w}x{h}', 'press A')]
    run([sys.executable, os.path.join(HERE, '../../tools/emu.py'), elf, os.path.join(OUT, 'run_yuv'), *[x for s in steps for x in ('--step', s)], '--step', 'X'])
    bad = 0; clip = lambda v: min(255, max(0, v))
    for w, h in sizes:
        im = Image.open(os.path.join(OUT, 'run_yuv', f'c{w}x{h}.png')).convert('RGB'); err = []
        for i in range(64):
            c, r = i & 7, i >> 3
            y = (r * 8 + c) * 17 if r < 2 else 40 + (r - 2) * 35
            u = 0 if r < 2 else (0, 60, 60, 60, 0, -60, -60, -60)[c]; v = 0 if r < 2 else (60, 60, 0, -60, -60, -60, 0, 60)[c]
            want = clip(y + 11 / 8 * v), clip(y - 11 / 32 * u - 11 / 16 * v), clip(y + 55 / 32 * u)
            got = im.getpixel(((2 * c + 1) * w // 16, (2 * r + 1) * h // 16))
            err.append(max(abs(a - b) for a, b in zip(got, want)))
            if err[-1] > 1.2 and '-v' in a: print(w, h, i, got, want)
        ok = max(err) <= 1.2; bad += not ok                       # 1.402 instead of 1.375 would already give 1.6
        print(f'colour {w}x{h}: 64 fields, largest difference to the formula {max(err):.1f} of 255  {"ok" if ok else "FAILED"}')
    return bad > 0
def main():
    if '--colour' in a: return colour()
    print(run(['make', '-s', '-C', HERE, '-f', 'Makefile.dec', 'host', 'OUT=' + OUT]), end='')
    bad = 0; elf = []
    for name, w, h, kbps, bf, ss, flt, extra in CLIPS[:4] if '--quick' in a else CLIPS:
        f = os.path.join(OUT, name + '.m1v')
        run([FF, '-v', 'error', '-y', '-f', 'dvdvideo', '-title', 1, '-ss', ss, '-i', ISO, '-frames:v', 36, '-an', '-vf',
             flt + f'scale={w}:{h}:out_color_matrix=bt601:out_range=full,setsar=1,format=yuv420p,setparams=range=tv', '-c:v', 'mpeg1video', '-strict', -1,
             '-b:v', f'{kbps}k', '-maxrate', f'{kbps * 2}k', '-bufsize', f'{kbps}k', '-g', 12, '-bf', bf, '-flags', '+cgop', '-sc_threshold', 1000000000,
             *extra.split(), '-f', 'mpeg1video', f])
        run([os.path.join(OUT, 'dec_host_san'), f, w, h, '-o', f + '.a', '-t'])
        run([FF, '-v', 'error', '-y', '-i', f, '-f', 'rawvideo', '-fps_mode', 'passthrough', '-pix_fmt', 'yuv420p', f + '.b'])
        n = w * h * 3 // 2
        x, y = (np.fromfile(f + e, np.uint8).reshape(-1, n).astype(np.int16) for e in ('.a', '.b'))
        m = ((x - y).astype(np.float32) ** 2).mean(axis=1) if len(x) == len(y) else np.array([1e9])
        p = 10 * np.log10(65025 / np.maximum(m, 1e-9)); ok = p.min() > 50; bad += not ok
        print(f'{name:8} {w}x{h} {os.path.getsize(f) * 8 * 25 / len(x) / 1000:6.0f} kbit/s  {len(x)} pictures  PSNR against ffmpeg min {p.min():5.1f} mean {p.mean():5.1f} dB  max diff {abs(x - y).max()}  {"ok" if ok else "FAILED"}')
        os.remove(f + '.a'); os.remove(f + '.b')
        elf.append(f'{f}:{w}:{h}:crc')
    for f, w, h, r in (('t352', 352, 240, 60), ('t368', 368, 208, 40)):
        print(f, run([os.path.join(OUT, 'dec_fuzz'), os.path.join(OUT, f + '.m1v'), w, h, r]), end='')
    if '--no-sh4' not in a:
        run(['make', '-s', '-C', HERE, '-f', 'Makefile.dec', 'elf', 'OUT=' + OUT, 'CLIPS=' + ' '.join(elf)])
        run([sys.executable, os.path.join(HERE, '../../tools/emu.py'), os.path.join(OUT, 'dec_bench.elf'), os.path.join(OUT, 'run'), '--step', 'S 60000 s END',
             '--step', 'X', '--fields', 60000])
        got = [l.strip() for l in open(os.path.join(OUT, 'run/serial.txt'), errors='replace') if l[:2] in ('I ', 'P ', 'B ')]
        want = [l for e in elf for l in run([os.path.join(OUT, 'dec_host'), *e.split(':')[:3], '-c']).splitlines()]
        n = sum(g != w for g, w in zip(got, want)) + abs(len(got) - len(want)); bad += n > 0
        print(f'SH-4: {len(got)} of {len(want)} pictures, {n} differ from the host')
    print('FAILED' if bad else 'all ok'); return bad > 0
if __name__ == '__main__': sys.exit(main())

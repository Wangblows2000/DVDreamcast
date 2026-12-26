#!/usr/bin/env python3
"""Player tests in the emulator (tools/emu.py) with synthetic discs (mkdisc.py).
usage: run.py [CASE]...     (no names: all; output in $OUT or ~/.cache/dvdreamcast/scratch/player/t)
Needs ../build/player.bin ("make"; $PLAYER = another one) and, for the disc-change case, ../build/test/player.bin ("make test").
Checks the serial log; pictures for looking at are kept in the run directories."""
import os, re, sys
from pathlib import Path
import numpy as np
HERE = Path(__file__).resolve().parent; sys.path[:0] = [str(HERE), str(HERE.parents[1] / 'tools')]
import avsync, emu, mkdisc
OUT = Path(os.environ.get('OUT', Path.home() / '.cache/dvdreamcast/scratch/player/t'))
START = 'S 900 s node 1;F 100;press A;S 400 s play title;'
def flds(n, t='z'): return ''.join(f'F 1;P {t}{i:04d};' for i in range(n))

def sync(run, log):
    o = avsync.main(run); assert len(o) >= 2 and max(map(abs, o)) < 20, o
def beep_grid(run, log):                               # beeps must keep the 1 s grid across a track change
    on = avsync.beeps(run); d = np.diff(on)[1:] / 44.1;   # [0] is the menu tone
    print('beep distances ms', np.round(d).astype(int).tolist())
    assert (abs(d - 1000) < 6).all() and len(d) >= 4
def tone(run, log):                                    # menu loop: a 250 Hz tone of whole periods; look for gaps and clicks
    import wave
    w = wave.open(run + '/audio.wav'); a = np.frombuffer(w.readframes(w.getnframes()), '<i2').reshape(-1, 2)[:, 0].astype(float)
    a = a[len(a) - 44100 * 12:]; r = np.array([np.sqrt((x ** 2).mean()) for x in a[:len(a) // 882 * 882].reshape(-1, 882)])
    print('tone level min/max %.0f/%.0f, steepest step %.0f' % (r.min(), r.max(), abs(np.diff(a)).max()))
    assert r.min() > r.max() * .85 and abs(np.diff(a)).max() < r.max() * .2      # the first block of a stream adapts its ADPCM step within 6 samples
def stats(late=0, dropped=0):
    def f(run, log):
        s = re.findall(r'stats shown (\d+) late (\d+) dropped (\d+) underruns (\d+) av_ms (\S+) (\S+) dec_ms (\S+) (\S+)', log); assert s, 'no stats'
        print('last stats', s[-1]); assert int(s[-1][1]) <= late and int(s[-1][2]) <= dropped and int(s[-1][3]) == 0
    return f
def scanned(run, log):                                 # fast forward must really show pictures (the decoder once starved here)
    n, ms = map(int, re.findall(r'scan shown (\d+) in (\d+) ms', log)[0]); print(f'scan pictures {n} in {ms} ms'); assert n * 1000 >= ms * 2, (n, ms)
def pics(name, least=1000):                            # the named pictures are not empty
    def f(run, log):
        from PIL import Image
        for x in name.split(): a = np.asarray(Image.open(f'{run}/{x}.png').convert('L')); assert (a > 60).sum() > least, x
    return f
def yellow(run, name):                                 # subtitle pixels of mkdisc.py on a picture
    from PIL import Image
    a = np.asarray(Image.open(f'{run}/{name}.png').convert('RGB')).astype(int); return int(((a[..., 0] > 200) & (a[..., 1] > 190) & (a[..., 2] < 170) & (a[..., 2] > 80)).sum())
def subs_seen(on, off):                                # named pictures with and without a subtitle
    def f(run, log):
        n = {x: yellow(run, x) for x in (on + ' ' + off).split()}; print('subtitle pixels', n)
        assert all(n[x] > 200 for x in on.split()) and all(n[x] < 50 for x in off.split()), n
    return f
def subs_time(run, log):                               # the events last from 500 to 2000 ms of every 2 s (mkdisc.subs_for)
    ev = [(k, int(s), int(t)) for k, s, t in re.findall(r'sub (show|hide) (\d+) at (\d+)', log.rsplit('sub 1 de', 1)[1])]
    late = [t - s if k == 'show' else t - s - 1500 for k, s, t in ev]; print('subtitle changes after their time, ms (player clock):', late)
    assert len(ev) >= 3 and all(s % 2000 == 500 for _, s, _ in ev), ev
    assert all(-1 <= x <= 40 for x in late[1:]), late         # [0]: may have been switched on in the middle
    names = sorted(n for n in os.listdir(run) if re.fullmatch(r'z\d{4}\.png', n)); on = [yellow(run, n[:-4]) > 200 for n in names]     # one per field
    from PIL import Image
    im = [Image.open(f'{run}/{n}').convert('L') for n in names]; lit = [i.getpixel((i.width // 2, i.height // 2 - 40)) > 190 for i in im]
    edge = lambda v, up: [i for i in range(1, len(v)) if v[i] != v[i - 1] and v[i] == up]
    fl, up, dn = edge(lit, True), edge(on, True), edge(on, False); print('fields: flashes', fl, 'subtitle on', up, 'off', dn)
    assert up and dn and fl and all(min(abs(u - f - 30) for f in fl) <= 3 for u in up if u > fl[0]) and all(min(abs(d - f) for f in fl) <= 3 for d in dn if d >= fl[0] - 3)
def round_(run, log):                                  # 50 Hz: a circle of the source is 11/12 as wide as high in the 640x480 picture
    from PIL import Image
    a = np.asarray(Image.open(run + '/film.png').convert('RGB')).astype(int); m = (a[..., 1] > a[..., 0] + 50) & (a[..., 1] > a[..., 2] + 30); y, x = np.nonzero(m)
    r = np.ptp(x) / np.ptp(y); print('circle %d x %d = %.3f' % (np.ptp(x), np.ptp(y), r)); assert abs(r - 11 / 12) < .02, r
PAL = dict(opts=['reicast_region=Europe', 'reicast_broadcast=PAL', 'reicast_cable_type=TV (Composite)'])
def loudness(run, log):
    """tone of the menu at 100 %, 150 % and 0 %, in this order"""
    import wave
    w = wave.open(run + '/audio.wav'); hz = w.getframerate(); a = np.frombuffer(w.readframes(w.getnframes()), '<i2').reshape(-1, 2)[:, 0].astype(float)
    n = hz // 4; e = np.array([np.sqrt((a[i:i + n] ** 2).mean()) for i in range(0, len(a) - n, n)]); on = np.nonzero(e > 200)[0]
    base = np.median(e[on[0] + 1:on[0] + 5]); top = e.max(); end = e[-3:].max()
    print('loudness', round(base), round(top), round(end), 'ratio', round(top / base, 3))
    assert 1.45 < top / base < 1.55 and end < 5, 'wrong levels'
CASES = {
    'volume': ('main', 'S 900 s node 1;F 120;press START;press RIGHT;press RIGHT;press A;' + 'press RIGHT;F 8;' * 6 + 'F 90;P loud;' + 'press LEFT;F 8;' * 16 + 'F 90', ['volume 110', 'volume 150', 'volume 140', 'volume 0'], [loudness]),
    'menuwait': ('main', 'S 900 s node 1;F 120;press DOWN;press DOWN;press DOWN;press A;S 200 s node 5;F 60;press UP;S 300 s node 8;F 20;press START;press RIGHT;press RIGHT;press A;F 400;press RIGHT;F 10;press B;press B;S 300 s node 1', ['node 8 menu 3', 'volume 110', 'node 1 menu 0'], []),
    'menukeys': ('main', 'S 900 s node 1;F 120;press START;F 10;B 20 0 0 0 0;F 90;B 0 0 0 0 0;F 10;P same;press DOWN;F 10;press START;F 10;press LEFT;press DOWN;F 10;press A;S 200 s button', ['button 1'], []),

    # name: (disc variant, steps, serial patterns that must appear in this order, checks, options)
    'menu': ('main', 'S 900 s node 1;F 120;P m1;press DOWN;press DOWN;press DOWN;F 5;P m2;press A;S 200 s node 5;F 60;P setup;press A;S 200 s node 6;F 40;press DOWN;press A;S 200 s node 7;F 40;P setup2;'
             'press UP;press UP;S 300 s node 8;F 60;P black;S 400 s node 1;F 120;press B;S 200 s node 7;F 60;P back;press DOWN;press A;S 300 s node 1;F 120;press UP;press A;S 300 s play title;F 60;P wide',
             ['node 0 menu 2', 'node 1 menu 0', 'button 3', 'node 5 menu 1', 'button 0', 'node 6 menu 1', 'button 1', 'node 7 menu 1', 'button 3', 'node 8 menu 3', 'node 1 menu 0', 'node 7 menu 1', 'button 2', 'node 1 menu 0', 'button 2', 'node 4 play title 1'], []),
    'loop': ('main', 'S 900 s node 1;F 1000', ['node 1 menu 0'], [tone, stats()]),
    'sync': ('main', START + 'F 100;' + flds(220) + 'S 900 s stats', ['chapter 0'], [sync, stats()]),
    'sync50': ('main', START + 'F 100;' + flds(180) + 'S 900 s stats', ['display 50 Hz', 'chapter 0'], [sync, stats()], PAL),
    'film': ('film', START + 'F 100;' + flds(220) + 'S 900 s stats', ['chapter 0'], [sync, stats()]),
    'big': ('big', START + 'F 100;' + flds(220) + 'S 900 s stats', ['chapter 0'], [sync]),
    'vga': ('main', START + 'F 60;P a', ['chapter 0'], [], dict(opts=['reicast_cable_type=VGA'])),
    'tracks': ('main', START + 'F 150;' + 'press X;F 47;' * 9 + 'press Y;F 60;P s1;press Y;F 60;P s2;press Y;F 60;P s3', ['audio 1 de', 'audio 2 en', 'audio 0 en', 'sub 0 en', 'sub 1 de', 'sub off'], [beep_grid]),
    'subs': ('main', START + 'press X;press Y;press Y;S 400 s sub show 2500;F 20;P on;press Y;F 4;P off;press Y;press Y;S 400 s sub hide;' + flds(290), ['sub 1 de', 'sub show 2500', 'sub off', 'sub hide 2500', 'sub 1 de', 'sub show 4500'], [subs_seen('on', 'off'), subs_time], dict(test=1)),
    'pal': ('main', START + 'F 100;press Y;F 60;P film;press UP;press A;F 20;P list;press B;press B;press B;S 300 s stop;F 30;P stopped;press X;S 300 s node 1;F 60;P menu', ['display 50 Hz', 'stop', 'node 1 menu 0'], [round_], PAL),
    'forced': ('main', START + 'F 40;press X;S 60 s audio 1;S 300 s sub show 500;F 5;P forced;S 300 s sub hide 500;F 80;P none', ['audio 1 de', 'sub show 500'], [subs_seen('forced', 'none')], dict(test=1)),
    'pause': ('main', START + 'F 130;press A;F 30;P p1;F 200;P p2;press A;F 30;' + flds(150), ['pause', 'resume'], [sync]),
    'chapters': ('main', START + 'F 60;press RIGHT;S 200 s chapter 1;F 30;P c1;press RIGHT;S 200 s chapter 2;F 220;press LEFT;S 200 s seek 16000;F 60;press LEFT;S 200 s chapter 1;press A;F 20;press RIGHT;F 60;P paused;press A;S 200 s chapter 2',
                 ['seek 8000', 'chapter 1', 'seek 16000', 'chapter 2', 'seek 16000', 'seek 8000', 'chapter 1', 'pause', 'seek 16000', 'resume', 'chapter 2'], []),
    'seek50': ('main', START + 'F 60;' + ''.join('press %s;F %d;' % ('RIGHT' if i // 4 % 2 == 0 else 'LEFT', 3 + i * 7 % 40) for i in range(50)) + 'F 120;' + flds(130), ['seek 8000', 'seek'], [sync]),
    'scan': ('main', START + 'F 60;press RT;F 90;P x2;press RT;F 40;P x4;press RT;F 40;P x8;press LT;F 100;P r2;press LT;F 60;P r4;press A;S 200 s seek;F 40;' + flds(130), ['scan 2', 'scan 4', 'scan 8', 'scan -2', 'scan -4', 'seek'], [sync, scanned]),
    'scanend': ('main', START + 'F 60;press RT;press RT;press RT;press RT;S 400 s end;S 900 s menu 0;F 60;P end', ['scan 16', 'end', 'node 4 play title 1', 'end', 'node 1 menu 0'], [scanned]),
    'end': ('main', START + 'F 30;press RIGHT;F 20;press RIGHT;F 20;press RIGHT;F 20;press RIGHT;S 700 s end;S 200 s node 4;F 100;P wide;S 700 s end;S 200 s node 1;F 60;P back', ['seek 32000', 'chapter 4', 'stats', 'end', 'node 4 play title 1 chapter 0', 'end', 'node 1 menu 0'], []),
    'endchap': ('main', 'S 900 s node 1;F 100;press DOWN;press A;S 300 s chapter 2;S 700 s end;S 200 s node 1;F 60;P back', ['node 3 play title 0 chapter 2', 'chapter 2', 'end', 'node 1 menu 0'], []),
    'panel': ('main', START + 'F 60;press UP;F 6;P bar;' + ''.join(f'press A;F 6;P pg{i};press B;press RIGHT;' for i in range(5)) + 'press LEFT;press A;press DOWN;press A;press RIGHT;press A;F 6;P shape;press DOWN;press A;F 6;P wide;press RIGHT;press A;F 6;P disp;press B;press RIGHT;F 6;P menu;press RIGHT;press RIGHT;press A;F 6;P help;press B;'
              'press LEFT;press LEFT;press A;S 200 s node 1;F 80;P menu169', ['repeat 1', 'shape 16:9', 'node 1 menu 0'], []),
    'goto': ('main', START + 'F 30;press UP;press RIGHT;press RIGHT;press RIGHT;press A;press RIGHT;press RIGHT;press UP;press UP;F 6;P goto;press A;S 200 s seek 2;F 60;P at', ['seek 2'], []),
    'repeat': ('main', START + 'F 30;press RIGHT;S 200 s chapter 1;press UP;' + 'press RIGHT;' * 4 + 'press A;press DOWN;press A;press B;S 900 s seek 8000', ['seek 8000', 'chapter 1', 'repeat 1', 'seek 8000'], []),
    'stop': ('main', START + 'F 800;press B;S 200 s save;F 30;P stopped;press A;S 200 s audio 0;F 60;P resumed;press B;S 300 s save;F 20;press B;F 20;P list;press DOWN;press A;S 200 s node -1;F 60;P two', ['stop 1', 'save ok', 'audio', 'stop', 'title list', 'node -1 play title 1'], []),
    'nocard': ('main', START + 'F 800;press B;S 200 s save none;F 10;P told;press X;S 200 s node 1;F 60;P menu', ['stop 1', 'save none', 'node 1 menu 0'], [], dict(opts=['reicast_device_port1_slot1=None', 'reicast_device_port1_slot2=None'])),
    'resumemenu': ('main', START + 'F 300;press UP;press RIGHT;press RIGHT;press RIGHT;press RIGHT;press RIGHT;press RIGHT;press RIGHT;press A;S 200 s node 1;F 100;press UP;press A;S 200 s node 5;F 30;press UP;press A;S 200 s node 8;F 60;press A;S 200 s node 9 resume;F 60;P res', ['node 9 resume title 0', 'chapter 0'], []),
    'menuearly': ('main', START + 'press UP;' + 'press RIGHT;' * 7 + 'press A;S 100 s node 1;F 90;P menu;press UP;press A;S 200 s node 5;F 30;press UP;S 200 s node 8;F 60;press A;S 200 s node 9 resume;F 60;P res;' + flds(120), ['node 1 menu 0', 'node 9 resume title 0', 'chapter 0'], [pics('menu res'), sync]),
    'nomenus': ('nomenus', 'S 900 s title list;F 30;P list;press A;S 200 s chapter 0;F 60;P play;press RT;press RT;press RT;press RT;S 400 s end;S 100 s title list', ['title list', 'node -1 play title 0', 'end', 'title list'], []),
    'wide': ('wide', START + 'F 60;press Y;F 60;P on43;press UP;' + 'press RIGHT;' * 5 + 'press A;press DOWN;press A;press B;F 30;P on169;S 900 s stats', ['shape 16:9'], []),
    'parts': ('parts', START + 'F 100;' + 'press RIGHT;F 25;' + 'S 600 s chapter 2;' + flds(220) + 'S 900 s stats', ['chapter 1', 'chapter 2'], [sync, stats()]),
    'silent': ('silent', START + 'F 100;press X;F 10;P x;S 900 s stats', ['audio off', 'stats'], [stats()]),
    'r22': ('r22', 'S 900 s title list;press A;S 200 s chapter 0;F 100;' + flds(200), ['chapter 0'], [sync]),
    'smash': ('smash', START + 'S 900 s chapter 1;F 60;P after', ['error', 'chapter 1'], []),
    'cdi': ('cdi', START + 'F 100;' + flds(200), ['ready', 'chapter 0'], [sync]),
    'crc': ('crc', 'S 900 s error;F 20;P msg;press A;S 400 s error', ['error PROJECT.DCM is damaged .checksum'], []),
    'ref': ('ref', 'S 900 s error;F 20;P msg', ['error PROJECT.DCM is damaged .play node|error PROJECT.DCM is damaged .menu node'], []),
    'ver': ('ver', 'S 900 s error;F 20;P msg', ['error This disc uses format 2.0'], []),
    'nomanifest': ('nomanifest', 'S 900 s error;F 20;P msg', ['error PROJECT.DCM is missing'], []),
    'nodci': ('nodci', 'S 900 s error;F 20;P msg', ['error PROJECT.DCM is damaged .image'], []),
    'notitle': ('notitle', START + 'S 300 s error;F 20;P msg;press DOWN;press DOWN;press A;S 200 s title list;F 20;P list', ['error The file T001_01.DCV is missing', 'title list'], []),
}
VMU = {'vmu': 0, 'exit': 0}

def run(name, variant, steps, want, checks, kw=None, player=None, system=None):
    kw = dict(kw or {})
    if kw.pop('test', 0): player = Path(os.environ.get('PLAYER_TEST', HERE.parent / 'build/test/player.elf')).with_suffix('.bin')
    player = player or os.environ.get('PLAYER') or HERE.parent / 'build/player.bin'; disc = OUT / 'discs'; img = mkdisc.build(disc, player, variant); r = OUT / name
    h = emu.run(str(img), str(r), [s for s in (steps + ';X').split(';') if s.strip()], system=system, wall=int(os.environ.get('WALL', 170)), **(kw or {}))
    log = (r / 'serial.txt').read_text(errors='replace'); pos = 0; bad = []
    if h.get('input_result') not in ('end', 'done'): bad.append('script stopped at step %s: %s' % (h.get('input_steps_done'), h.get('input_result')))
    for w in want:
        m = re.compile('DVDC: .*?' + w).search(log, pos)
        if not m: bad.append('missing in log: ' + w); break
        pos = m.end()
    if 'Unhandled exception' in log or 'panic' in log: bad.append('CRASH')
    for c in checks:
        try: c(str(r), log)
        except AssertionError as e: bad.append(f'{getattr(c, "__name__", "check")}: {e}')
    print(('FAIL ' if bad else 'ok   ') + name, *bad, sep='\n     ' if bad else ' ', flush=True)
    return not bad

def vmu():
    """stop writes the position; the next start asks; Resume continues there; Start over does not"""
    s = OUT / 'vmu_system'; __import__('shutil').rmtree(s, ignore_errors=True); s.mkdir(parents=True)
    a = run('vmu1', 'main', START + 'F 100;press X;F 800;press B;S 200 s save;F 10', ['save ok'], [], system=str(s))
    b = run('vmu2', 'main', 'S 900 s ask;F 20;P ask;press A;S 200 s chapter;F 40;P resumed', ['ask Welcome', 'audio 1 de', 'chapter 1'], [], system=str(s))
    # an extra that is played to its end, then one that is stopped, leave the position in the film alone
    c = run('vmu3', 'main', 'S 900 s ask;press DOWN;press A;S 200 s node 0;S 400 s node 1;F 100;press DOWN;press DOWN;press A;S 200 s node 4 play title 1;S 900 s end;S 300 s node 1;F 100;press A;S 200 s node 4;F 200;press B;S 200 s stop;F 60;P extra;press X;S 200 s node 1;F 60',
            ['ask Welcome', 'node 0 menu', 'node 4 play title 1', 'end', 'node 1 menu', 'node 4 play title 1', 'stop', 'node 1 menu'], [], system=str(s))
    # position written by the disc menu button and by a pause
    d = run('vmu4', 'main', 'S 900 s ask;F 20;P ask;press A;S 200 s audio 1 de;S 200 s chapter 1;F 200;press A;S 400 s save ok;F 20;press A;F 100;press UP;press LEFT;press LEFT;press LEFT;press LEFT;press A;S 200 s node;S 400 s save ok;F 30', ['ask Welcome', 'chapter 1', 'pause', 'save ok', 'node', 'save ok'], [], system=str(s))
    return a & b & c & d
def exit_():
    return run('exit', 'main', START + 'F 60;B %x 0 0 0 0;F 10;B 0 0 0 0 0;F 60' % (1 | 2 | 8 | 0x100 | 0x200), ['exit'], [])
def swap():
    """two-disc set, lid and wrong disc, with the test build (disc 2 lives in the same image, selected through dvdc_test_disc)"""
    import subprocess
    elf = Path(os.environ.get('PLAYER_TEST', HERE.parent / 'build/test/player.elf')); nm = subprocess.run(['/opt/toolchains/sh-elf/bin/sh-elf-nm', elf], capture_output=True, text=True).stdout
    a = int(re.search(r'(\w+) \w _?dvdc_test_disc', nm)[1], 16); d = lambda v: f'W {a} {v};'
    return run('swap', 'discs', START + 'F 60;press RIGHT;F 20;press RIGHT;S 200 s chapter 2;' * 1 + 'S 900 s insert disc 2;F 20;P ask;' + d(1) + 'F 60;' + d(0) + 'S 300 s wrong disc 1;F 20;P wrong;' + d(1) + 'F 60;' + d(2) +
        'S 400 s disc 2 ok;S 300 s chapter;F 40;P two;' + d(1) + 'S 300 s disc removed;F 30;P removed;' + d(2) + 'S 400 s disc 2 ok;S 300 s chapter;F 40;P again;S 1500 s end',
        ['insert disc 2', 'wrong disc 1', 'disc 2 ok', 'chapter 2', 'disc removed', 'insert disc 2', 'disc 2 ok', 'chapter 2', 'end'], [], player=elf.with_suffix('.bin'))
EXTRA = {'vmu': vmu, 'exit': exit_, 'swap': swap}
if __name__ == '__main__':
    names = sys.argv[1:] or [*CASES, *EXTRA]
    ok = [EXTRA[n]() if n in EXTRA else run(n, *CASES[n]) for n in names]
    print(sum(ok), 'of', len(ok), 'passed'); sys.exit(0 if all(ok) else 1)

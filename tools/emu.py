#!/usr/bin/env python3
"""Run a disc image or ELF in the headless Flycast (developer test tool, not needed by users).

usage: emu.py CONTENT(.gdi|.cdi|.elf) OUTDIR [--script FILE | --step LINE]... [--fields N] [--wall S] [--core DIR]
              [--system DIR] [--opt K=V]... [--env K=V]...
Steps (one per line): F n = run n fields | B mask lx ly lt rt = pad state | S tmo s|r TEXT = wait for a serial line
  | P name = PNG of the picture | L text = log mark | X = stop | press NAME [hold] = press and release (sugar)
Pad names: A B X Y START UP DOWN LEFT RIGHT LT RT.  Output: serial.txt, *.png, audio.wav, input.log, harness.txt.
Always HLE BIOS + full framebuffer emulation. Exit 0 when every step ran. Uses the machine-wide emulator slots shared with other projects on this machine."""
import fcntl, os, shutil, subprocess, sys, time
HOME = os.path.expanduser('~')
FE = os.environ.get('DVDC_FLYCAST_FE', HOME + '/.cache/dvdreamcast/flycast-headless')
CORE = os.environ.get('DVDC_FLYCAST_CORE', HOME + '/Downloads/saturncast-linux-x64/flycast-keep')
MASK = {'A': 1, 'X': 2, 'START': 8, 'UP': 0x10, 'DOWN': 0x20, 'LEFT': 0x40, 'RIGHT': 0x80, 'B': 0x100, 'Y': 0x200}

FIXED_OPTS = ['reicast_hle_bios=enabled', 'reicast_emulate_framebuffer=enabled']
FIXED = [x.split('=')[0] for x in FIXED_OPTS]

def expand(lines):
    out = []
    for l in lines:
        l = l.split('#')[0].strip()
        if not l: continue
        w = l.split()
        if w[0] == 'press':
            n = w[1].upper(); hold = int(w[2]) if len(w) > 2 else 6
            lt, rt = (255 if n == 'LT' else 0), (255 if n == 'RT' else 0)
            out += ['B %x 0 0 %d %d' % (MASK.get(n, 0), lt, rt), 'F %d' % hold, 'B 0 0 0 0 0', 'F 8']
        else: out.append(l)
    return out

def slot():
    d = os.environ.get('XDG_RUNTIME_DIR', '/tmp')
    while True:
        try: n = int(open(d + '/dcport-flycast.slots').read())
        except (OSError, ValueError): n = 3
        for k in range(max(n, 1)):
            f = open('%s/dcport-flycast.%d' % (d, k), 'w')
            try: fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB); return f
            except OSError: f.close()
        time.sleep(1)

def run(content, out, steps, fields=36000, wall=110, core=CORE, system=None, opts=(), env=()):
    shutil.rmtree(out, ignore_errors=True); os.makedirs(out)
    system = system or os.path.join(out, 'system'); os.makedirs(os.path.join(system, 'dc'), exist_ok=True)
    sf = os.path.join(out, 'steps'); open(sf, 'w').write('\n'.join(expand(steps)) + '\n')
    # Project rule: every run uses the HLE BIOS and full framebuffer emulation (otherwise hardware faults can stay hidden).
    for x in opts:
        if x.split('=')[0] in FIXED and x not in FIXED_OPTS: sys.exit('emu.py: %s is not allowed, runs must use %s' % (x, ' '.join(FIXED_OPTS)))
    o = [*FIXED_OPTS, 'reicast_threaded_rendering=disabled',
         'reicast_internal_resolution=640x480', 'reicast_analog_stick_deadzone=0%', 'reicast_trigger_deadzone=0%', *opts]
    cmd = [FE, '--core', os.path.join(core, 'flycast_libretro.so'), '--content', os.path.abspath(content), '--out', os.path.abspath(out),
           '--system', os.path.abspath(system), '--fields', str(fields), '--wall-limit', str(wall), '--input', os.path.abspath(sf)]
    for x in o: cmd += ['--opt', x]
    e = dict(os.environ, FLYCAST_SERIAL_CONSOLE='1', **dict(x.split('=', 1) for x in env))
    s = slot()
    try:
        with open(os.path.join(out, 'log.txt'), 'w') as lg:
            try: rc = subprocess.run(cmd, stdout=lg, stderr=lg, env=e, cwd=out, timeout=wall + 60).returncode
            except subprocess.TimeoutExpired: rc = 'timeout'
    finally: s.close()
    h = {}
    hp = os.path.join(out, 'harness.txt')
    if os.path.exists(hp):
        for l in open(hp, errors='replace'):
            if ' = ' in l: k, v = l.rstrip('\n').split(' = ', 1); h[k] = v
    h['rc'] = rc
    return h

if __name__ == '__main__':
    a = sys.argv[1:]
    if len(a) < 2: sys.exit(__doc__)
    kw = dict(steps=[], opts=[], env=[]); i = 2
    while i < len(a):
        k, v = a[i], a[i + 1]; i += 2
        if k == '--script': kw['steps'] += open(v).read().splitlines()
        elif k == '--step': kw['steps'].append(v)
        elif k in ('--fields', '--wall'): kw[k[2:]] = int(v)
        elif k in ('--core', '--system'): kw[k[2:]] = v
        elif k in ('--opt', '--env'): kw[k[2:] + ('s' if k == '--opt' else '')].append(v)
        else: sys.exit('unknown option ' + k)
    if not kw['steps']: kw['steps'] = ['F %d' % kw.get('fields', 600), 'P end', 'X']
    h = run(a[0], a[1], **kw)
    print('result', h.get('input_result'), 'steps', h.get('input_steps_done'), '/', h.get('input_steps'), 'fields', h.get('fields'), 'rc', h['rc'])
    sys.exit(0 if h.get('input_result') in ('end', 'done') else 1)

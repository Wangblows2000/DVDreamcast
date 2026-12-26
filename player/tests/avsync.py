#!/usr/bin/env python3
"""Measure picture/sound offset in an emulator run of a mkdisc.py title (white flash and beep start together every second).
usage: avsync.py RUNDIR     RUNDIR must hold pictures z0000.png.. taken on consecutive fields (steps 'F 1', 'P zNNNN')
Prints one line per flash: offset in ms, positive = picture later than sound."""
import csv, glob, os, re, sys, wave
import numpy as np
from PIL import Image

def beeps(run):
    """onset sample indices of the beeps in audio.wav"""
    w = wave.open(run + '/audio.wav'); a = np.frombuffer(w.readframes(w.getnframes()), '<i2').reshape(-1, 2).astype(int).max(1)
    loud = np.flatnonzero(abs(a) > 1500); return loud[np.flatnonzero(np.diff(loud, prepend=-99999) > 8000)]

def main(run):
    acc = np.cumsum([0] + [int(r['audio_frames']) for r in csv.DictReader(open(run + '/frames.csv'))])
    on, offs, prev = beeps(run), [], True
    names = [l.split()[1] for l in open(run + '/steps') if l.startswith('P ')]
    fields = [int(l.split()[1]) for l in open(run + '/input.log') if re.search(r'step \d+ P done', l)]
    for m in zip(names, fields):
        if not m[0].startswith('z'): prev = True; continue      # lit at the first picture: its beginning was not seen
        im = Image.open(f'{run}/{m[0]}.png').convert('L'); lit = im.getpixel((im.width // 2, im.height // 2 - 40)) > 190
        if lit and not prev:
            s = acc[m[1]]; k = on[np.argmin(abs(on - s))]; offs.append((s - k) / 44.1); print(f'{m[0]} field {m[1]} offset {offs[-1]:+.1f} ms')
        prev = lit
    print(f'flashes {len(offs)} mean {np.mean(offs):+.1f} ms max {max(map(abs, offs)):.1f} ms' if offs else 'no flash seen')
    return offs
if __name__ == '__main__': main(sys.argv[1])

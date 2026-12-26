#!/usr/bin/env python3
"""Generate player/assets/assets.c (font atlases, icons, VMU icon) from DejaVu Sans. Developer tool; its output is committed,
so building the player does not need Python or the fonts.

usage: gen_assets.py [DIR_WITH_DEJAVU_TTF]        (default /usr/share/fonts/truetype/dejavu)

DejaVu Sans is (c) Bitstream, Inc. (Bitstream Vera) and in the public domain where changed by the DejaVu project; its licence
allows embedding and redistribution, also of modified glyphs, under another name (see LICENSE-DejaVu.txt). Icons are drawn
here and belong to the project. Atlas format: dci_bitmap (dcfmt.h), the 16 indices are coverage 0..15."""
import os, sys
from PIL import Image, ImageDraw, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
FONTS = sys.argv[1] if len(sys.argv) > 1 else '/usr/share/fonts/truetype/dejavu'
CHARS = [chr(c) for c in [*range(0x20, 0x7f), *range(0xa0, 0x100)]]

def rle(im):
    """8-bit coverage image -> dci_bitmap bytes, palette = white with alpha 0..15."""
    w, h = im.size
    out = bytearray(w.to_bytes(2, 'little') + h.to_bytes(2, 'little'))
    for i in range(16): out += (i << 12 | 0xfff if i else 0).to_bytes(2, 'little')
    px = im.tobytes()
    for y in range(h):
        row = [(v * 15 + 127) // 255 for v in px[y * w:(y + 1) * w]]
        end = w
        while end and row[end - 1] == 0: end -= 1
        x = 0
        while x < end:
            n = 1
            while x + n < end and row[x + n] == row[x] and n < 135: n += 1
            if n >= 8: out += bytes((0x80 | (n - 8), row[x]))
            else: out.append(n << 4 | row[x])
            x += n
        if end < w: out.append(0)
    return bytes(out)

def font(file, size, width):
    f = ImageFont.truetype(os.path.join(FONTS, file), size)
    asc, desc = f.getmetrics(); h = asc + desc
    im = Image.new('L', (width, 1024)); d = ImageDraw.Draw(im); x = y = 0; g = []
    for ch in CHARS:
        adv = round(f.getlength(ch)); l, _, r, _ = f.getbbox(ch); l = min(l, 0); w = max(r, adv) - l + 1
        if x + w > width: x = 0; y += h + 1
        d.text((x - l, y), ch, 255, font=f)
        g.append((x, y, w, l, adv)); x += w + 1
    return im.crop((0, 0, width, y + h)), g, h

S = 48; K = 4; N = S * K         # icon cell, supersampling
BOLD = os.path.join(FONTS, 'DejaVuSans-Bold.ttf')
def icon(fn):
    im = Image.new('L', (N, N)); fn(ImageDraw.Draw(im)); return im.resize((S, S), Image.LANCZOS)
def p(d, *pts): d.polygon([(x * K, y * K) for x, y in pts], fill=255)
def r(d, x0, y0, x1, y1, f=255, rad=0): d.rounded_rectangle([x0 * K, y0 * K, x1 * K - 1, y1 * K - 1], rad * K, fill=f)
def c(d, x, y, q, f=255): d.ellipse([(x - q) * K, (y - q) * K, (x + q) * K - 1, (y + q) * K - 1], fill=f)
def line(d, pts, w, f=255): d.line([(x * K, y * K) for x, y in pts], fill=f, width=int(w * K), joint='curve')
def arc(d, x, y, q, a, b, w): d.arc([(x - q) * K, (y - q) * K, (x + q) * K, (y + q) * K], a, b, fill=255, width=int(w * K))
def txt(d, x, y, s, size, f=255): d.text((x * K, y * K), s, f, font=ImageFont.truetype(BOLD, int(size * K)), anchor='mm')

def i_play(d): p(d, (13, 7), (40, 24), (13, 41))
def i_pause(d): r(d, 11, 8, 20, 40); r(d, 28, 8, 37, 40)
def i_stop(d): r(d, 10, 10, 38, 38)
def i_ff(d): p(d, (6, 9), (25, 24), (6, 39)); p(d, (24, 9), (43, 24), (24, 39))
def i_rew(d): p(d, (42, 9), (23, 24), (42, 39)); p(d, (24, 9), (5, 24), (24, 39))
def i_next(d): p(d, (8, 9), (33, 24), (8, 39)); r(d, 33, 9, 39, 39)
def i_prev(d): p(d, (40, 9), (15, 24), (40, 39)); r(d, 9, 9, 15, 39)
def i_titles(d):
    r(d, 5, 9, 43, 39, rad=3); r(d, 14, 14, 34, 34, 0)
    for y in (12, 19, 26, 33): r(d, 7.5, y, 11.5, y + 3.5, 0); r(d, 36.5, y, 40.5, y + 3.5, 0)
    p(d, (20, 17), (31, 24), (20, 31))
def i_chap(d):
    for y in (8, 20, 32): r(d, 6, y, 15, y + 9, rad=1); r(d, 19, y + 2, 42, y + 7, rad=1)
def i_audio(d):
    p(d, (6, 18), (13, 18), (24, 8), (24, 40), (13, 30), (6, 30))
    for q in (8, 14, 20): arc(d, 24, 24, q, -48, 48, 3)
def i_subs(d): r(d, 4, 9, 44, 39, rad=4); r(d, 10, 21, 25, 25, 0); r(d, 29, 21, 38, 25, 0); r(d, 10, 29, 18, 33, 0); r(d, 22, 29, 38, 33, 0)
def i_time(d): c(d, 24, 24, 19); c(d, 24, 24, 15, 0); line(d, [(24, 13), (24, 24), (32, 29)], 3.5)
def i_repeat(d):
    arc(d, 24, 24, 16, 200, 335, 4.5); arc(d, 24, 24, 16, 20, 155, 4.5)
    p(d, (31, 18), (45, 18), (41, 5)); p(d, (17, 30), (3, 30), (7, 43))
def i_shape(d):
    r(d, 3, 10, 45, 38, rad=2); r(d, 6, 13, 42, 35, 0); line(d, [(12, 24), (36, 24)], 3); p(d, (9, 24), (17, 18), (17, 30)); p(d, (39, 24), (31, 18), (31, 30))
def i_display(d): r(d, 4, 6, 44, 34, rad=3); r(d, 8, 10, 40, 30, 0); r(d, 20, 34, 28, 39); r(d, 13, 38, 35, 42, rad=1); txt(d, 24, 20, 'Hz', 14)
def i_menu(d):
    r(d, 5, 8, 43, 40, rad=3); r(d, 8, 11, 40, 37, 0)
    for y in (15, 22, 29): r(d, 12, y, 36, y + 4)
def i_help(d): c(d, 24, 24, 19); txt(d, 24, 24, '?', 28, 0)
def letter(ch):
    def f(d): c(d, 24, 24, 20); txt(d, 24, 24, ch, 27, 0)
    return f
def i_dpad(d): r(d, 17, 5, 31, 43, rad=3); r(d, 5, 17, 43, 31, rad=3); c(d, 24, 24, 4, 0)
def i_start(d): p(d, (24, 8), (43, 40), (5, 40))
def trig(ch):
    def f(d): r(d, 5, 9, 43, 39, rad=9); txt(d, 24, 24, ch, 24, 0)
    return f
def i_disc(d): c(d, 24, 24, 20); c(d, 24, 24, 8, 0); c(d, 24, 24, 6.5); c(d, 24, 24, 3, 0)
def i_check(d): line(d, [(9, 25), (20, 36), (39, 12)], 6)
def i_up(d): p(d, (24, 12), (40, 34), (8, 34))
def i_down(d): p(d, (24, 36), (40, 14), (8, 14))
ICONS = [('PLAY', i_play), ('PAUSE', i_pause), ('STOP', i_stop), ('FF', i_ff), ('REW', i_rew), ('NEXT', i_next), ('PREV', i_prev),
         ('TITLES', i_titles), ('CHAPTERS', i_chap), ('AUDIO', i_audio), ('SUBS', i_subs), ('TIME', i_time), ('REPEAT', i_repeat),
         ('SHAPE', i_shape), ('DISPLAY', i_display), ('MENU', i_menu), ('HELP', i_help), ('A', letter('A')), ('B', letter('B')),
         ('X', letter('X')), ('Y', letter('Y')), ('DPAD', i_dpad), ('START', i_start), ('L', trig('L')), ('R', trig('R')),
         ('DISC', i_disc), ('CHECK', i_check), ('UP', i_up), ('DOWN', i_down)]

def arr(name, b):
    s = 'const uint8_t %s[%d] __attribute__((aligned(4))) = {\n' % (name, len(b))
    for i in range(0, len(b), 32): s += ','.join(map(str, b[i:i + 32])) + ',\n'
    return s + '};\n'

out = ['/* Generated by gen_assets.py from DejaVu Sans (see LICENSE-DejaVu.txt). Do not edit. */\n#include "../src/assets.h"\n']
for k, (file, size, width) in enumerate([('DejaVuSans.ttf', 24, 512), ('DejaVuSans-Bold.ttf', 31, 512)]):
    im, g, h = font(file, size, width)
    assert im.size[1] <= 480, im.size
    b = rle(im); print(file, size, im.size, 'line', h, 'bytes', len(b))
    out.append(arr('font%d_bmp' % k, b))
    out.append('const glyph font%d_g[%d] = {%s};\nconst uint32_t font%d_size = %d, font%d_h = %d;\n' % (
        k, len(g), ','.join('{%d,%d,%d,%d,%d}' % t for t in g), k, len(b), k, h))
sheet = Image.new('L', (512, S * ((len(ICONS) + 9) // 10)))
for i, (_, fn) in enumerate(ICONS): sheet.paste(icon(fn), (i % 10 * 50, i // 10 * S))
b = rle(sheet); print('icons', sheet.size, len(b))
out.append(arr('icons_bmp', b)); out.append('const uint32_t icons_size = %d;\n' % len(b))
# VMU icon: 32x32, 4 bpp, a disc with a play mark
im = Image.new('L', (128, 128)); d = ImageDraw.Draw(im); d.ellipse([4, 4, 123, 123], fill=150); d.ellipse([44, 44, 83, 83], fill=0)
d.ellipse([54, 54, 73, 73], fill=150); d.polygon([(58, 60), (122, 92), (58, 124)], fill=255)
v = [(x + 8) // 17 for x in im.resize((32, 32), Image.LANCZOS).tobytes()]
out.append(arr('vmu_icon', bytes(v[i] << 4 | v[i + 1] for i in range(0, 1024, 2))))
pal = [0xF000 | (i * 4 // 15) << 8 | (i * 10 // 15) << 4 | i for i in range(16)]; pal[0] = 0; pal[15] = 0xFFFF
out.append('const uint16_t vmu_icon_pal[16] = {%s};\n' % ','.join(map(str, pal)))
open(os.path.join(HERE, 'assets.c'), 'w').write(''.join(out))
open(os.path.join(HERE, '..', 'src', 'assets.h'), 'w').write('''/* Generated by assets/gen_assets.py. */
#ifndef ASSETS_H
#define ASSETS_H
#include <stdint.h>
typedef struct { uint16_t x, y; uint8_t w; int8_t left; uint8_t adv; } glyph;     /* atlas cell, pen offset, advance */
extern const uint8_t font0_bmp[], font1_bmp[], icons_bmp[], vmu_icon[];      /* dci_bitmap; index = coverage */
extern const glyph font0_g[], font1_g[];                                     /* 0x20..0x7E, 0xA0..0xFF */
extern const uint32_t font0_size, font0_h, font1_size, font1_h, icons_size;
extern const uint16_t vmu_icon_pal[16];
#define ICON_CELL 48
#define ICON_PITCH 50
#define ICONS_PER_ROW 10
enum { %s, IC_COUNT };
#endif
''' % ', '.join('IC_' + n for n, _ in ICONS))

#!/usr/bin/env python3
"""Generates m1v_sh4.S (checked in; run this again only after changing it: python3 m1v_sh4.py).
The code below is written in natural order; sh4sched.sched() interleaves FPU and integer work for the dual-issue pipeline."""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from sh4sched import sched
out = []
E = lambda *l: out.extend(l)
code = lambda l, name=None: E(*['    ' + x for x in sched(l, name)])

BLK, DST, ST, CNT, LO, RES, HI, FS = 'r4', 'r5', 'r6', 'r7', 'r8', 'r9', 'r10', 'r1'
SET = {'A': ('r0', 'r3', 'r11', 'r12'), 'B': ('r2', 'r13', 'r14', 'r12')}      # l0 l1 w tmp

def four(s, disp, order, add, dst, slow):
    """4 pixels: residuals at res + disp (order: slot of pixel 0..3), pixels at dst. s: register set"""
    l0, l1, w, t = SET[s]; d = lambda i: '@(%d,%s)' % (disp + order[i] * 4, RES); tag = ';res%d' % disp
    c = ['mov.l %s,%s %s' % (d(0), l0, tag), 'mov.l %s,%s %s' % (d(1), l1, tag), 'mov.l %s,%s %s' % (d(2), w, tag), 'mov.l %s,%s %s' % (d(3), t, tag),
         'shll16 ' + w, 'shll16 ' + t, 'add %s,%s' % (w, l0), 'add %s,%s' % (t, l1)]
    if add: c += ['mov.l %s,%s ;dst%s' % (dst, w, slow), 'mov %s,%s' % (w, t), 'shlr8 ' + w, 'and %s,%s' % (LO, t), 'and %s,%s' % (LO, w),
                  'add %s,%s' % (t, l0), 'add %s,%s' % (w, l1)]
    return c + ['mov %s,%s' % (l0, t), 'or %s,%s' % (l1, t), 'tst %s,%s' % (t, HI), 'bf %s ;out %s %s' % (slow, l0, l1),
                'shll8 ' + l1, 'or %s,%s' % (l1, l0), 'mov.l %s,%s ;dst%s' % (l0, dst, slow)]

def loop(name, body, stubs, before):
    """body: scheduled as one block. stubs: [(label, set)], the first `before` go in front of the loop (bf reaches 256 bytes)"""
    b = sched(body, name)
    def stub(k):
        l, s = stubs[k]; return ['%s: bsr clamp%s' % (l, s), '    nop', '    bra %sb' % l, '    nop']
    if before:
        E('    bra 1f', '    nop')
        for k in range(before): E(*stub(k))
    E('    .balign 4', '1:')
    for x in b:
        E('    ' + x)
        if x.startswith('bf'): E(x.split()[1] + 'b:')
    E('    bf 1b' if len(b) < 120 else '    bt 2f\n    bra 1b\n    nop\n2:')
    E('    bra 3f', '    nop')
    for k in range(before, len(stubs)): E(*stub(k))
    E('3:')

XF = lambda p: ['fmov @%s+,xd%d ;c' % (p, i) for i in range(0, 16, 2)]
uid = 0
def sweep4(add):
    """T (8 rows of [0 2 1 3]) * matrix -> 4 pixel columns; cst (r2) = matrices for pixels 0..3 and 4..7"""
    global uid
    for h in range(2):
        uid += 1
        if h: E('    mov.l @r15,r2')
        code(XF('r2') + ['mov #2,' + CNT])
        if not h: E('    mov.l r2,@-r15')
        else: E('    add #4,r15')
        b = []
        for k in range(4):
            f = 4 * (k % 3); slot = (3 - k) * 16
            b += ['fmov @%s+,dr%d ;T' % (BLK, f), 'fmov @%s+,dr%d ;T' % (BLK, f + 2), 'ftrv xmtrx,fv%d' % f,
                  'fadd fr12,fr%d' % f, 'fadd fr12,fr%d' % (f + 1), 'fadd fr14,fr%d' % (f + 2), 'fadd fr14,fr%d' % (f + 3),
                  'fmov dr%d,@-%s ;res%d' % (f + 2, FS, slot), 'fmov dr%d,@-%s ;res%d' % (f, FS, slot)]
            b += four('AB'[k & 1], slot, (0, 1, 2, 3), add, '@' + DST, '.LS%d_%d' % (uid, k)) + ['add %s,%s' % (ST, DST)]
        b += ['add #64,' + FS, 'dt ' + CNT]
        loop('sweep4 add=%d' % add, b, [('.LS%d_%d' % (uid, k), 'AB'[k & 1]) for k in range(4)], 2)
        if not h: code(['add #-64,' + BLK, 'add #-64,' + BLK, 'mov %s,r0' % ST, 'shll2 r0', 'shll r0', 'sub r0,' + DST, 'add #4,' + DST])

def sweep8(add):
    """T even columns at blk (r4), odd ones 128 behind; matrices even, odd at r2"""
    global uid
    uid += 1
    code(XF('r2') + ['mov #2,' + CNT, 'mov %s,r3' % BLK])
    b = []
    for k in range(4):
        f = 4 * (k % 3)
        b += ['fmov @%s+,dr%d ;T%d' % (BLK, f, k), 'fmov @%s+,dr%d ;T%d' % (BLK, f + 2, k), 'ftrv xmtrx,fv%d' % f, 'add #16,r3',
              'fmov dr%d,@-r3 ;T%d' % (f + 2, k), 'fmov dr%d,@-r3 ;T%d' % (f, k), 'add #16,r3']
    E('1:'); code(b + ['dt ' + CNT], 'sweep8 even'); E('    bf 1b')
    code(XF('r2') + ['mov #4,' + CNT, 'mov %s,r3' % BLK, 'add #-64,r3', 'add #-64,r3'])       # r4: odd columns now, r3: even part
    b = []
    for k in range(2):
        slot = (1 - k) * 32
        b += ['fmov @%s+,dr0 ;T' % BLK, 'fmov @%s+,dr2 ;T' % BLK, 'ftrv xmtrx,fv0', 'fmov @r3+,dr4 ;T', 'fmov @r3+,dr6 ;T', 'fmov dr4,dr8', 'fmov dr6,dr10']
        for i in range(4): b += ['fadd fr%d,fr%d' % (i, 4 + i), 'fsub fr%d,fr%d' % (i, 8 + i)]
        b += ['fadd fr12,fr4', 'fadd fr12,fr5', 'fadd fr14,fr6', 'fadd fr14,fr7', 'fadd fr14,fr8', 'fadd fr14,fr9', 'fadd fr12,fr10', 'fadd fr12,fr11',
              'fmov dr10,@-%s ;res%d' % (FS, slot + 16), 'fmov dr8,@-%s ;res%d' % (FS, slot + 16),
              'fmov dr6,@-%s ;res%d' % (FS, slot), 'fmov dr4,@-%s ;res%d' % (FS, slot)]
        n = '.LS%d_%d' % (uid, k)
        b += four8('A', slot, (0, 1, 2, 3), add, '@' + DST, n) + four8('B', slot + 16, (3, 2, 1, 0), add, '@(4,%s)' % DST, n + 'r') + ['add %s,%s' % (ST, DST)]
    b += ['add #64,' + FS, 'dt ' + CNT]
    loop('sweep8 odd add=%d' % add, b, [('.LS%d_%d%s' % (uid, k, r), 'C' if not r else 'D') for k in range(2) for r in ('', 'r')], 2)

SET['C'] = ('r0', 'r11', 'r12', 'r13'); SET['D'] = ('r2', 'r14', 'r12', 'r13')
four8 = lambda s, *a: four('CD'['AB'.index(s)], *a)

def clamp(s):
    """l0, l1: two pixels each as a sum of 16-bit signed lanes (0x10000 * b + a) -> both clamped to 0..255. Keeps everything else."""
    l0, l1 = SET[s][:2]; t = [r for r in ('r0', 'r2', 'r3', 'r11') if r not in (l0, l1)][:2]; a, k = t
    E('clamp%s:' % s, '    mov.l %s,@-r15' % a, '    mov.l %s,@-r15' % k, '    mov #0,' + k, '    not %s,%s' % (k, k), '    extu.b %s,%s' % (k, k))
    for i, l in enumerate((l0, l1)):
        j = 10 * i
        E('    exts.w %s,%s' % (l, a), '    sub %s,%s' % (a, l), '    cmp/hi %s,%s' % (k, a), '    bf/s %df' % (11 + j), '    shlr16 ' + l,
          '    cmp/pz ' + a, '    mov #0,' + a, '    bf %df' % (11 + j), '    mov %s,%s' % (k, a), '%d: exts.w %s,%s' % (11 + j, l, l),
          '    cmp/hi %s,%s' % (k, l), '    bf %df' % (12 + j), '    cmp/pz ' + l, '    mov #0,' + l, '    bf %df' % (12 + j), '    mov %s,%s' % (k, l),
          '%d: shll16 %s' % (12 + j, l), '    or %s,%s' % (a, l))
    E('    mov.l @r15+,' + k, '    rts', '    mov.l @r15+,' + a)

def ptr(r, d):
    """r += d in steps that fit the instruction"""
    c = []
    while d: k = max(-128, min(124, d)); c.append('add #%d,%s' % (k, r)); d -= k
    return c

def load_clear(regs):
    """8 pairs of coefficients -> matrix; regs: [(offset from blk, xd)], always two that are 64 bytes apart. r0 = 64, dr0 = 0"""
    c = []; at = 0
    for i in range(0, len(regs), 2):
        (a, x), (b, y) = regs[i:i + 2]; assert b - a == 64
        c += ptr(BLK, a - at); at = a
        c += ['fmov @%s,xd%d ;b' % (BLK, x), 'fmov @(r0,%s),xd%d ;b' % (BLK, y), 'fmov dr0,@%s ;b' % BLK, 'fmov dr0,@(r0,%s) ;b' % BLK]
    return c + ptr(BLK, -at)

def odd_rows(t, u):
    """odd part of 4 rows, added to / subtracted from the even part stored at t: rows y (t upwards) and 7 - y (u downwards)"""
    c = []
    for y in range(4):
        c += ['fmov @r2+,dr0 ;c', 'fmov @r2+,dr2 ;c', 'ftrv xmtrx,fv0', 'fmov @%s+,dr4 ;T%d' % (t, y), 'fmov @%s,dr6 ;T%d' % (t, y), 'fmov dr4,dr8', 'fmov dr6,dr10']
        for i in range(4): c += ['fadd fr%d,fr%d' % (i, 4 + i), 'fsub fr%d,fr%d' % (i, 8 + i)]
        c += ['fmov dr6,@%s ;T%d' % (t, y), 'add #-8,' + t, 'fmov dr4,@%s ;T%d' % (t, y), 'add #16,' + t,
              'fmov dr10,@-%s ;U%d' % (u, y), 'fmov dr8,@-%s ;U%d' % (u, y)]
    return c
def even_rows(t):
    c = []
    for y in range(4):
        f = (0, 4, 8)[y % 3]
        c += ['fmov @r2+,dr%d ;c' % f, 'fmov @r2+,dr%d ;c' % (f + 2), 'ftrv xmtrx,fv%d' % f,
              'fmov dr%d,@%s ;T' % (f, t), 'add #8,' + t, 'fmov dr%d,@%s ;T' % (f + 2, t), 'add #8,' + t]
    return c

def pass1_4x4():                                                             # r2 = [0]; leaves r2 = [32], r4 = T
    c = ['mov #64,r0'] + load_clear([(0, 0), (64, 2), (16, 4), (80, 6), (128, 8), (192, 10), (144, 12), (208, 14)])
    c += ptr(BLK, 256 + 128) + ['mov %s,r3' % BLK]
    for y in range(8):
        f = (0, 4, 8)[y % 3]
        c += ['fmov @r2+,dr%d ;c' % f, 'fmov @r2+,dr%d ;c' % (f + 2), 'ftrv xmtrx,fv%d' % f, 'fmov dr%d,@-r3 ;T' % (f + 2), 'fmov dr%d,@-r3 ;T' % f]
    code(c + ['mov r3,' + BLK], 'pass 1, 4x4')

def pass1_c4():                                                              # the same for 8 rows of columns 0..3
    m = sum([[(r * 16, r * 4), (r * 16 + 64, r * 4 + 2)] for r in range(4)], [])
    code(['mov #64,r0'] + load_clear(m) + ptr(BLK, 256) + ptr('r2', 256) + even_rows(BLK) + ptr(BLK, -64 - 128), 'pass 1, c<4, even rows')
    code(['fldi0 fr0', 'fldi0 fr1'] + load_clear(m) + ptr(BLK, 128) + ['mov %s,r3' % BLK] + ptr('r3', 128) + odd_rows(BLK, 'r3')
         + ptr(BLK, -64) + ptr('r2', -256), 'pass 1, c<4, odd rows')

def pass1_full():                                                            # r4 = T (even columns; odd ones + 128), r2 = [96]
    ld = sum([['fmov @%s,xd%d ;b' % (BLK, i), 'fmov dr0,@%s ;b' % BLK, 'add #8,' + BLK] for i in range(0, 16, 2)], [])
    code(['mov %s,r3' % BLK] + ptr('r3', 256) + ptr('r2', 256))
    for o in range(2):
        code((['fldi0 fr0', 'fldi0 fr1'] if o else []) + ld + ['mov r3,r1'] + even_rows('r1') + ptr(BLK, 64), 'pass 1, full, even rows')
        code(['fldi0 fr0', 'fldi0 fr1'] + ld + ['mov r3,r11'] + ptr('r11', 128) + odd_rows('r3', 'r11') + ptr('r3', 64)
             + ([] if o else ptr(BLK, -128) + ptr('r2', -128)), 'pass 1, full, odd rows')
    code(ptr('r3', -256) + ['mov r3,' + BLK, 'mov %s,%s' % (RES, FS)] + ptr(FS, 64))

def idct(name, add):
    E('', '    .balign 32', '    .global _' + name, '_%s:' % name)
    E(*['    mov.l r%d,@-r15' % i for i in range(8, 15)], '    sts.l pr,@-r15', '    fschg')
    E('    mov #2,r0', '    shll8 r0', '    mov %s,%s' % (BLK, RES), '    add r0,' + RES)       # res = blk + 512
    E('    mov %s,%s' % (RES, FS), '    add #80,' + FS, '    fmov dr14,@-' + FS, '    fmov dr12,@-' + FS)   # FS = res + 64
    E('    mov.l L_c%d,r2' % add, '    mov.w L_512%d,r0' % add, '    fldi0 fr0', '    fldi0 fr1', '    mov.l L_lo%d,%s' % (add, LO), '    not %s,%s' % (LO, HI))
    E('    add r2,r0', '    fmov @r0+,dr12', '    fmov @r0,dr14')                                 # MA MA MB MB
    E('    mov %s,r0' % CNT, '    tst #0x28,r0', '    bt 4f', '    tst #8,r0', '    bt 5f', '    bra 9f', '    nop')
    E('    .balign 4', 'L_c%d: .long _m1v_idct_c' % add, 'L_lo%d: .long 0x00FF00FF' % add, 'L_512%d: .word 512' % add, '    .balign 4')
    E('5:'); pass1_c4(); E('    bra 6f', '    nop')
    E('4:'); pass1_4x4()
    E('6:'); sweep4(add)
    E('8:  mov %s,%s' % (RES, FS), '    add #64,' + FS, '    fmov @%s+,dr12' % FS, '    fmov @%s+,dr14' % FS, '    fschg', '    lds.l @r15+,pr')
    E(*['    mov.l @r15+,r%d' % i for i in range(14, 8, -1)], '    rts', '    mov.l @r15+,r8')
    E('9:'); pass1_full(); sweep8(add); E('    bra 8b', '    nop')


# ---- motion compensation ----
# void m1v_mc_{hx}{hy}{p,a}(uint8_t *dst, int ds, const uint8_t *src, int ss, int rows2, int dstep, int sstep)
# Two blocks of 8 x (2 * rows2) pixels, dstep / sstep bytes apart: the halves of the luma block, or Cb and Cr. p = put, a = average
# with dst (second half of a bidirectional prediction). The source is unaligned: words are put together with shld, whose amount
# depends on the alignment (-32 gives 0, so an aligned source needs no extra case). hx + hy works on 4 columns, the others on 8.
D, DS, S, SS, FE = 'r4', 'r5', 'r6', 'r7', 'r12'
RS0, LS0, RS1, LS1 = 'r8', 'r9', 'r10', 'r11'
A, B, C, T, U = 'r0', 'r1', 'r2', 'r3', 'r14'

def avg(x, y, t):                                                            # x = (x + y + 1) >> 1 per byte; t: scratch, y is kept
    return ['mov %s,%s' % (x, t), 'xor %s,%s' % (y, t), 'or %s,%s' % (y, x), 'and %s,%s' % (FE, t), 'shlr ' + t, 'sub %s,%s' % (t, x)]
def put(v, off, bi, o, t, tag):
    at = '@(%d,%s)' % (off, D) if off else '@' + D; tag = ' ;d%d%s' % (off, tag)
    return (['mov.l %s,%s' % (at, o) + tag] + avg(v, o, t) if bi else []) + ['mov.l %s,%s' % (v, at) + tag]
def p_only(a, b, t):                                                         # t = pixels at the alignment of a, b; a is destroyed
    return ['mov %s,%s' % (b, t), 'shld %s,%s' % (LS0, t), 'shld %s,%s' % (RS0, a), 'or %s,%s' % (a, t)]
def p_and_q(a, b, t, u):                                                     # t = pixels, a = pixels one to the right
    return ['mov %s,%s' % (b, t), 'shld %s,%s' % (LS0, t), 'mov %s,%s' % (a, u), 'shld %s,%s' % (RS0, u), 'or %s,%s' % (u, t),
            'shld %s,%s' % (RS1, a), 'mov %s,%s' % (b, u), 'shld %s,%s' % (LS1, u), 'or %s,%s' % (u, a)]
def last_pq(b, c, t, u):                                                     # the same, but c is not needed any more
    return ['mov %s,%s' % (c, t), 'shld %s,%s' % (LS0, t), 'mov %s,%s' % (b, u), 'shld %s,%s' % (RS0, u), 'or %s,%s' % (u, t),
            'shld %s,%s' % (RS1, b), 'shld %s,%s' % (LS1, c), 'or %s,%s' % (c, b)]
def load(n): return ['mov.l @%s,%s ;s' % (S, A), 'mov.l @(4,%s),%s ;s' % (S, B)] + (['mov.l @(8,%s),%s ;s' % (S, C)] if n > 2 else []) \
    + ['add %s,%s' % (SS, S), 'pref @%s ;s' % S]

def mc(hx, hy, bi):
    n = '%d%d%s' % (hx, hy, 'pa'[bi]); quad = hx and hy; cnt = 'r13'
    P0, P1 = ('r13', 'r2') if quad else ('r10', 'r11')                       # previous row
    save = {'00p': 'r8 r9 r13', '00a': 'r8 r9 r12 r13 r14', '01p': '', '01a': '', '10p': '', '10a': '', '11p': '', '11a': ''}[n].split() or ['r%d' % i for i in range(8, 15)]
    E('', '    .balign 32', '    .global _m1v_mc_%s' % n, '_m1v_mc_%s:' % n)
    c = ['mov.l %s,@-r15' % r for r in save]
    c += ['mov %s,r0' % S, 'and #3,r0', 'sub r0,' + S, 'shll2 r0', 'shll r0', 'neg r0,' + RS0, 'mov #32,' + LS0, 'add %s,%s' % (RS0, LS0), 'tst r0,r0']
    E(*['    ' + x for x in c], '    bf 1f', '    mov #-32,' + LS0, '1:')
    if hx: E('    mov %s,%s' % (RS0, RS1), '    add #-8,' + RS1, '    mov %s,%s' % (RS0, LS1), '    add #24,' + LS1)
    if FE in save: E('    mov.l .Lfe%s,%s' % (n, FE))
    E('    mov #%d,r0' % (4 if quad else 2), '    bra 4f', '    mov.l r0,@-r15', '    .balign 4', '.Lfe%s: .long 0xFEFEFEFE' % n)
    # stack: D S columns-left saved... rows2 dstep sstep
    arg = 12 + 4 * len(save)
    E('4:  mov.l %s,@-r15' % S, '    mov.l %s,@-r15' % D, '    mov.l @(%d,r15),r0' % arg, '    mov.l r0,@-r15' if quad else '    mov r0,' + cnt)
    if hy:
        c = load(2 if quad else 3)
        if quad: c += p_and_q(A, B, T, U) + ['mov %s,%s' % (T, P0), 'mov %s,%s' % (A, P1), 'xor %s,%s' % (T, P1)] + avg(P0, A, B)
        else: c += p_only(A, B, P0) + ['mov %s,%s' % (B, P1), 'shld %s,%s' % (RS0, P1), 'shld %s,%s' % (LS0, C), 'or %s,%s' % (C, P1)]
        code(c)
    b = []
    for k in range(2):
        if quad:
            b += load(2) + p_and_q(A, B, T, U)
            b += ['mov %s,%s' % (T, U), 'xor %s,%s' % (A, U), 'or %s,%s' % (A, T), 'mov %s,%s' % (U, B), 'and %s,%s' % (FE, B), 'shlr ' + B, 'sub %s,%s' % (B, T)]
            # T = avg(p, q), U = p ^ q. Exact 4-pixel average: avg of the averages, minus 1 where both roundings went up too far
            b += ['mov %s,%s' % (T, A), 'xor %s,%s' % (P0, A), 'or %s,%s' % (T, P0), 'mov %s,%s' % (A, B), 'and %s,%s' % (FE, A), 'xor %s,%s' % (A, B),
                  'shlr ' + A, 'sub %s,%s' % (A, P0), 'or %s,%s' % (U, P1), 'and %s,%s' % (P1, B), 'sub %s,%s' % (B, P0)]
            b += put(P0, 0, bi, A, B, str(k)) + ['mov %s,%s' % (T, P0), 'mov %s,%s' % (U, P1)]
        else:
            b += load(3)
            if hx:
                b += p_and_q(A, B, T, U) + avg(T, A, U) + put(T, 0, bi, A, U, str(k)) + last_pq(B, C, T, U) + avg(T, B, U) + put(T, 4, bi, B, U, str(k))
            elif hy:
                b += p_only(A, B, T) + avg(P0, T, U) + put(P0, 0, bi, A, U, str(k)) + ['mov %s,%s' % (T, P0)]
                b += ['shld %s,%s' % (RS0, B), 'shld %s,%s' % (LS0, C), 'or %s,%s' % (C, B)] + avg(P1, B, U) + put(P1, 4, bi, C, U, str(k)) + ['mov %s,%s' % (B, P1)]
            else:
                b += p_only(A, B, T) + put(T, 0, bi, A, U, str(k)) + ['shld %s,%s' % (RS0, B), 'shld %s,%s' % (LS0, C), 'or %s,%s' % (C, B)] + put(B, 4, bi, C, U, str(k))
        b += ['add %s,%s' % (DS, D)]
    if not quad: b += ['dt ' + cnt]
    E('    .balign 4', '2:'); code(b, 'mc %s, 2 rows' % n)
    if quad: E('    mov.l @r15,r0', '    dt r0', '    bf/s 2b', '    mov.l r0,@r15', '    add #4,r15')
    else: E('    bf 2b')
    E('    mov.l @r15+,' + D, '    mov.l @r15+,' + S)
    if quad: E('    mov.l @r15,r0', '    tst #1,r0', '    bf 5f', '    add #4,' + D, '    bra 6f', '    add #4,' + S,
               '5:  add #-4,' + D, '    add #-4,' + S)                     # 2nd half of the block; else back and on to the next block
    E('    mov.l @(%d,r15),r0' % (arg - 4), '    add r0,' + D, '    mov.l @(%d,r15),r0' % arg, '    add r0,' + S)
    E('6:  mov.l @r15+,r0', '    dt r0', '    bt 7f', '    bra 4b', '    mov.l r0,@-r15', '7:')
    E(*['    mov.l @r15+,' + r for r in save[:0:-1]], '    rts', '    mov.l @r15+,' + save[0])

def copy16():
    """void m1v_copy16(uint8_t *dst, int ds, const uint8_t *src, int ss): 16 x 16, src a multiple of 4"""
    E('', '    .balign 32', '    .global _m1v_copy16', '_m1v_copy16:', '    mov %s,r0' % S, '    tst #7,r0', '    bf/s 5f', '    mov #4,r3', '    fschg')
    b = []
    for k in range(4):
        f = 4 * (k & 1)
        b += ['fmov @%s+,dr%d ;s' % (S, f), 'fmov @%s,dr%d ;s' % (S, f + 2), 'add #-8,' + S, 'add %s,%s' % (SS, S), 'pref @%s ;s' % S,
              'fmov dr%d,@%s ;d' % (f, D), 'add #8,' + D, 'fmov dr%d,@%s ;d' % (f + 2, D), 'add #-8,' + D, 'add %s,%s' % (DS, D)]
    E('    .balign 4', '2:'); code(b + ['dt r3'], 'copy16, 4 rows'); E('    bf 2b', '    rts', '    fschg', '    .balign 4', '5:')
    b = []
    for k in range(4):
        b += ['mov.l @%s%s,%s ;s%d' % ('(%d,' % (4 * i) if i else '', S + (')' if i else ''), r, k) for i, r in enumerate((A, B, C, U))] + ['add %s,%s' % (SS, S), 'pref @' + S + ' ;s']
        b += ['mov.l %s,@%s%s ;d' % (r, '(%d,' % (4 * i) if i else '', D + (')' if i else '')) for i, r in enumerate((A, B, C, U))] + ['add %s,%s' % (DS, D)]
    E('    mov.l r14,@-r15', '6:'); code(b + ['dt r3'], 'copy16 (4), 4 rows'); E('    bf 6b', '    rts', '    mov.l @r15+,r14')

HEAD = """! GENERATED by m1v_sh4.py - do not edit. Motion compensation and IDCT for the SH-4.
! void m1v_mc_{hx}{hy}{p,a}(dst, ds, src, ss, rows2, dstep, sstep), void m1v_copy16(dst, ds, src, ss): see m1v_sh4.py
! void m1v_idct_add(float *blk, uint8_t *dst, int stride, uint32_t mask)     dst = clamp(dst + idct(blk)), blk = 0
! void m1v_idct_put(float *blk, uint8_t *dst, int stride, uint32_t mask)     dst = clamp(idct(blk)), blk = 0
! The same operations in the same order as the C version in m1v_idct.h, which explains tables and rounding. ftrv = 4x4 matrix
! (back bank) * vector in 4 cycles. Behind blk: +256 T (8 x 8 floats, after the first pass), +512 rounded residuals, +576 saved
! registers. Cases: all frequencies < 4 (60 % of the blocks), horizontal ones < 4 (13 %), any."""
E(*HEAD.split('\n'), '    .little', '    .text')
copy16()
for bi in range(2):
    for m in range(4): mc(m & 1, m >> 1, bi)
idct('m1v_idct_add', 1)
clamp('A'); clamp('B'); clamp('C'); clamp('D')                               # in the middle: bsr reaches 4 KB
idct('m1v_idct_put', 0)
open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'm1v_sh4.S'), 'w').write('\n'.join(out) + '\n')

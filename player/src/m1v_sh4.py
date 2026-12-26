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
    if add: c += ['mov.l %s,%s ;dst' % (dst, w), 'mov %s,%s' % (w, t), 'shlr8 ' + w, 'and %s,%s' % (LO, t), 'and %s,%s' % (LO, w),
                  'add %s,%s' % (t, l0), 'add %s,%s' % (w, l1)]
    return c + ['mov %s,%s' % (l0, t), 'or %s,%s' % (l1, t), 'tst %s,%s' % (t, HI), 'bf %s ;out %s %s' % (slow, l0, l1),
                'shll8 ' + l1, 'or %s,%s' % (l1, l0), 'mov.l %s,%s ;dst' % (l0, dst)]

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
        code(XF('r2') + ['mov %s,%s' % (BLK, 'r0'), 'mov #2,' + CNT] + (['add r0,r0'] if 0 else []))
        if not h: E('    mov.l r2,@-r15')
        else: E('    add #4,r15')
        b = []
        for k in range(4):
            f = 4 * (k % 3); slot = (3 - k) * 16
            b += ['fmov @%s+,dr%d ;T' % (BLK, f), 'fmov @%s+,dr%d ;T' % (BLK, f + 2), 'ftrv xmtrx,fv%d' % f,
                  'fadd fr12,fr%d' % f, 'fadd fr12,fr%d' % (f + 1), 'fadd fr14,fr%d' % (f + 2), 'fadd fr14,fr%d' % (f + 3),
                  'fmov dr%d,@-%s ;res%d' % (f + 2, FS, slot), 'fmov dr%d,@-%s ;res%d' % (f, FS, slot)]
            b += four('AB'[k & 1], slot, (0, 1, 2, 3), add, '@' + DST, 'S%d_%d' % (uid, k)) + ['add %s,%s' % (ST, DST)]
        b += ['add #64,' + FS, 'dt ' + CNT]
        b = [x.replace('fr12', 'fr12') for x in b]
        loop('sweep4 add=%d' % add, b, [('S%d_%d' % (uid, k), 'AB'[k & 1]) for k in range(4)], 2)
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
        n = 'S%d_%d' % (uid, k)
        b += four8('A', slot, (0, 1, 2, 3), add, '@' + DST, n) + four8('B', slot + 16, (3, 2, 1, 0), add, '@(4,%s)' % DST, n + 'r') + ['add %s,%s' % (ST, DST)]
    b += ['add #64,' + FS, 'dt ' + CNT]
    loop('sweep8 odd add=%d' % add, b, [('S%d_%d%s' % (uid, k, r), 'C' if not r else 'D') for k in range(2) for r in ('', 'r')], 2)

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

def idct(name, add):
    E('', '    .balign 32', '    .global _' + name, '_%s:' % name)
    E(*['    mov.l r%d,@-r15' % i for i in range(8, 15)], '    sts.l pr,@-r15', '    fschg')
    E('    mov #2,r0', '    shll8 r0', '    mov %s,%s' % (BLK, RES), '    add r0,' + RES)           # res = blk + 512
    E('    mov %s,%s' % (RES, FS), '    add #64,' + FS, '    add #16,' + FS, '    fmov dr14,@-' + FS, '    fmov dr12,@-' + FS)
    E('    mov.l L_c%d,r2' % add, '    mov.w L_128x4%d,r0' % add, '    fldi0 fr0', '    fldi0 fr1', '    mov.l L_lo%d,%s' % (add, LO), '    not %s,%s' % (LO, HI))
    E('    add r2,r0', '    fmov @r0+,dr12', '    fmov @r0,dr14')                                       # MA MA MB MB
    E('    mov %s,r0' % CNT, '    tst #0x28,r0', '    bt 4f', '    tst #8,r0', '    bf 9f', '    bra 5f', '    nop')
    # --- any block ---
    E('9:  add #64,r2', '    add #64,r2', '    add #64,r2', '    add #64,r2',                              # [64]
      '    mov %s,r3' % BLK, '    add #64,r3', '    add #64,r3', '    add #64,r3', '    add #64,r3',      # T
      '    mov #2,' + CNT, '    mov r3,r11', '    add #64,r11', '    mov r2,r12', '    add #64,r12')
    # columns even: T, odd: T + 128. e -> fv0/fv4 of rows y, 7-y
    E('1:')
    for o in range(2):                                                                                   # o: even rows, odd rows
        pass
    first_pass_full()
    E('    add #64,r2', '    mov %s,%s' % ('r3', BLK))
    sweep8(add)
    E('    bra 8f', '    nop')
    # --- no horizontal frequency >= 4 ---
    E('5:'); first_pass_c4()
    E('    bra 6f', '    nop')
    # --- 4 x 4 ---
    E('4:'); first_pass_4x4()
    E('6:'); sweep4(add)
    E('8:  mov %s,%s' % (RES, FS), '    add #64,' + FS, '    fmov @%s+,dr12' % FS, '    fmov @%s+,dr14' % FS, '    fschg', '    lds.l @r15+,pr')
    E(*['    mov.l @r15+,r%d' % i for i in range(14, 8, -1)], '    rts', '    mov.l @r15+,r8')
    E('    .balign 4', 'L_c%d: .long _m1v_idct_c' % add, 'L_lo%d: .long 0x00FF00FF' % add, 'L_128x4%d: .word 512' % add)

def clear(p, n):
    """the 8 matrix loads read p; zero what was read"""
def load_clear(pairs):
    """pairs: (offset from blk, xd register) -> loads and clears; blk is unchanged afterwards. dr0 = 0"""
    c = []; at = 0
    for i in range(0, len(pairs), 2):
        (a, x), (b, y) = pairs[i], pairs[i + 1]; assert b - a == 64
        d = a - at
        while d: s = max(-128, min(120, d)); c.append('add #%d,%s' % (s, BLK)); d -= s
        at = a
        c += ['fmov @%s,xd%d ;b' % (BLK, x), 'fmov @(r0,%s),xd%d ;b' % (BLK, y), 'fmov dr0,@%s ;b' % BLK, 'fmov dr0,@(r0,%s) ;b' % BLK]
    d = -at
    while d: s = max(-128, min(120, d)); c.append('add #%d,%s' % (s, BLK)); d -= s
    return c

def first_pass_4x4():
    c = ['mov #64,r0'] + load_clear([(0, 0), (64, 2), (16, 4), (80, 6), (128, 8), (192, 10), (144, 12), (208, 14)])
    c += ['add #64,' + BLK] * 6 + ['mov %s,r3' % BLK]                      # end of T (row 7 first)
    for y in range(8):
        f = (0, 4, 8)[y % 3]
        c += ['fmov @r2+,dr%d ;c' % f, 'fmov @r2+,dr%d ;c' % (f + 2), 'ftrv xmtrx,fv%d' % f, 'fmov dr%d,@-r3 ;T' % (f + 2), 'fmov dr%d,@-r3 ;T' % f]
    c += ['mov r3,' + BLK]
    code(c, 'pass 1, 4x4')

def rows_eo(src_e, src_o):
    pass

def first_pass_c4():
    # even rows: xd = [r even][0 2 | 1 3] -> e for y 0..3 kept in the scratch at T; then odd rows, e +- o
    c = ['mov #64,r0'] + load_clear(sum([[(r * 16, r * 4), (r * 16 + 64, r * 4 + 2)] for r in range(4)], []))
    c += ['add #64,r2'] * 4 + ['add #64,' + BLK] * 4 + ['mov %s,r3' % BLK, 'add #64,r3']     # r2 = [64], blk = T, r3 = T + 64 (rows 3..0 stored downwards)
    for y in range(4):
        f = (0, 4, 8)[y % 3] if y else 0
        c += ['fmov @r2+,dr%d ;c' % f, 'fmov @r2+,dr%d ;c' % (f + 2), 'ftrv xmtrx,fv%d' % f, 'fmov dr%d,@%s ;T' % (f, BLK), 'add #8,' + BLK, 'fmov dr%d,@%s ;T' % (f + 2, BLK), 'add #8,' + BLK]
    c += ['add #-64,' + BLK] * 3
    code(c, 'pass 1, c<4, even')                                              # blk = blk + 128
    c = ['fldi0 fr0', 'fldi0 fr1'] + load_clear(sum([[(r * 16, r * 4), (r * 16 + 64, r * 4 + 2)] for r in range(4)], []))
    c += ['add #64,' + BLK] * 2 + ['mov %s,r3' % BLK] + ['add #64,r3'] * 2          # blk = T, r3 = T + 128
    for y in range(4):
        c += ['fmov @r2+,dr0 ;c', 'fmov @r2+,dr2 ;c', 'ftrv xmtrx,fv0', 'fmov @%s+,dr4 ;T%d' % (BLK, y), 'fmov @%s,dr6 ;T%d' % (BLK, y), 'fmov dr4,dr8', 'fmov dr6,dr10']
        for i in range(4): c += ['fadd fr%d,fr%d' % (i, 4 + i), 'fsub fr%d,fr%d' % (i, 8 + i)]
        c += ['fmov dr6,@%s ;T%d' % (BLK, y), 'add #-8,' + BLK, 'fmov dr4,@%s ;T%d' % (BLK, y), 'add #16,' + BLK, 'fmov dr10,@-r3 ;U%d' % y, 'fmov dr8,@-r3 ;U%d' % y]
    c += ['add #-64,' + BLK] + ['add #-64,r2', 'add #-32,r2'] + ['add #64,r2'] * 0
    code(c, 'pass 1, c<4, odd')
    E('    add #-128,r2', '    add #-96,r2') if 0 else E('    mov.l %s,r2' % 'L_c32', )

def first_pass_full():
    for o in range(2):                                                       # even / odd columns
        base = o * 64
        c = ['mov #64,r0', 'fldi0 fr0', 'fldi0 fr1']
        code([], None) if 0 else None
        uid_ = 'F%d' % o
        ld = lambda b: sum([['fmov @%s,xd%d ;b' % (BLK, i), 'fmov dr0,@%s ;b' % BLK, 'add #8,' + BLK] for i in range(0, 16, 2)], [])
        c += ld(0) + ['mov r3,r1']
        for y in range(4):
            f = (0, 4, 8)[y % 3]
            c += ['fmov @r2+,dr%d ;c' % f, 'fmov @r2+,dr%d ;c' % (f + 2), 'ftrv xmtrx,fv%d' % f, 'fmov dr%d,@r1 ;T' % f, 'add #8,r1', 'fmov dr%d,@r1 ;T' % (f + 2), 'add #8,r1']
        c += ['add #64,' + BLK]
        code(c, 'pass 1, full, even rows')
        c = ['fldi0 fr0', 'fldi0 fr1'] + ld(0) + ['mov r3,r11', 'add #64,r11', 'add #64,r11']
        for y in range(4):
            c += ['fmov @r2+,dr0 ;c', 'fmov @r2+,dr2 ;c', 'ftrv xmtrx,fv0', 'fmov @r3+,dr4 ;T%d' % y, 'fmov @r3,dr6 ;T%d' % y, 'fmov dr4,dr8', 'fmov dr6,dr10']
            for i in range(4): c += ['fadd fr%d,fr%d' % (i, 4 + i), 'fsub fr%d,fr%d' % (i, 8 + i)]
            c += ['fmov dr6,@r3 ;T%d' % y, 'add #-8,r3', 'fmov dr4,@r3 ;T%d' % y, 'add #16,r3', 'fmov dr10,@-r11 ;U%d' % y, 'fmov dr8,@-r11 ;U%d' % y]
        c += ['add #-64,' + BLK] * 2 + ['add #64,r3']                             # next column half; r3 = T + 128
        if not o: c += ['add #-64,r2']
        code(c, 'pass 1, full, odd rows')
    E('    add #-128,r3', '    add #-128,r3', '    mov.l L_c96,r2', '    mov r3,' + BLK)

/* MPEG-1 video decoder for the 200 MHz SH-4. See docs/DECODER.md for the measurements behind the choices.
 * Written for this project from ISO/IEC 11172-2; the VLC code lists are those of the standard (Annex B).
 *
 * Data flow, one macroblock at a time: VLC -> float coefficients (already dequantised) -> prediction written straight
 * to the destination -> IDCT added in place -> optional upload while the lines are still in the 16 KB operand cache.
 * Everything the inner loops need (tables, coefficient block, scratch macroblocks) lives in the work memory. */
#include <string.h>
#ifdef __sh__
#pragma GCC optimize ("O2")            /* -O3 would not fit the 8 KB of HOT code */
#endif
#include "m1v_priv.h"

#define ALWAYS static inline __attribute__((always_inline))
#define NOINL __attribute__((noinline))
#ifdef __sh__
/* KOS' linker script puts all .sub9.* sections together, starting on an 8 KB boundary and at most 8 KB long: code there never
 * evicts itself from the instruction cache. Everything a P or B macroblock usually runs is in it (also m1v_sh4.S). */
#define HOT __attribute__((section(".sub9.m1v"), noinline))
#else
#define HOT NOINL
#endif
#define LIKELY(x) __builtin_expect(!!(x), 1)
#define UNLIKELY(x) __builtin_expect(!!(x), 0)
typedef uint32_t __attribute__((may_alias)) u32a;
typedef uint16_t __attribute__((may_alias)) u16a;

#ifdef __sh__
/* shift left by n (n < 0: logical right) */
ALWAYS uint32_t shld(uint32_t v, int n) { __asm__("shld %1,%0" : "+r"(v) : "r"(n)); return v; }
ALWAYS uint32_t be16(const uint8_t *p) {
    uint32_t v = *(const u16a *)p; __asm__("swap.b %0,%0\n\textu.w %0,%0" : "+r"(v)); return v;
}
/* claim a cache line without reading it from RAM; the whole line gets written before anybody reads it */
#define ALLOC(p) __asm__ __volatile__("movca.l r0,@%0" : : "r"(p) : "memory")
#else
ALWAYS uint32_t shld(uint32_t v, int n) { return n >= 0 ? v << (n & 31) : v >> -n; }
ALWAYS uint32_t be16(const uint8_t *p) { return p[0] << 8 | p[1]; }
#define ALLOC(p) ((void)0)
#endif

/* ---- VLC tables ----
 * dct1[class][top 8 bits]: bits 24..31 (run + 1) * 4, 16..23 code length incl. sign, 0..15 signed multiplier m: 2 * level + 1 for
 * inter, 2 * level for intra. Bits 24..31 = 0: not a complete coefficient; bits 16..23 then say what: */
enum { D_LONG = 0, D_EOB = 1, D_SIGN = 2 /* 8-bit code, sign follows: m in bits 0..7, (run + 1) * 4 in 8..15 */, D_ESC = 3 };
/* bits 0..15 of D_LONG and D_ESC entries: 1 in the inter table, 0 in the intra table */
/* small two-level tables: codes with a 1 in the first 4 bits (after the special first code) index a[top 5 bits],
 * longer ones b[top 11 (cbp: 9) bits]. Entry: value << 8 | length, 0 = invalid. */
typedef struct { uint16_t a[32], b[128]; } vlc2;

/* bit reader: `bits` left aligned, cnt + 16 = number of valid bits, at least 16; last: the last byte. After the end come zeros,
 * which no VLC accepts, so damaged data always stops the slice. */
typedef struct { uint32_t bits; int cnt; const uint8_t *p, *last; } bitrd;

#include "m1v_idct.h"
struct m1v {
    /* m1v_sh4.S knows the order from here ... */
    uint32_t pad0[3];
    const uint16_t *dct2p;
    bitrd br;
    float blk[64], tmp[IDCT_TMP], idct_c[132];   /* coefficient block, always zero between uses; IDCT scratch, constants */
    /* ... to here */
    uint32_t qt[2][128];              /* [inter, intra][scan index]: byte offset in blk << 16 | quantiser * matrix; from 64 on:
                                         negative, a guard for damaged runs */
    uint32_t dct1[2][256];
    uint8_t scratch[1536];            /* 4 macroblocks of a B picture on their way to the converter: Y 64x16, Cb, Cr 32x8 */
    uint8_t qt_scale[2];              /* quantiser scale qt[] was made for, 0 = stale */
    uint8_t qscale, type, have_refs, in_seq;
    uint8_t full_pel[2], rsize[2];
    int mbw, mbh, w, h, ys, cs;
    int mbx, mby, mbaddr;             /* next macroblock to be written */
    int yoff, coff;                   /* its offset in the planes */
    int mv[2][2];                     /* [fwd, bwd][x, y] in half pels */
    int motion;                       /* MB_FWD | MB_BWD of the previous macroblock, for skips in B pictures */
    int dc[3];
    uint8_t *cur[3], *ref[2][3];      /* planes: being written; forward, backward reference */
    uint8_t *pic[3][3];               /* frame store: 0/1 references, 2 B */
    int newest;                       /* pic[] index of the most recent I/P */
    void *vram;
    uint8_t mat[2][64];               /* inter, intra matrix in scan order */
    vlc2 addr, cbp, mot;
    uint8_t type_tab[4][64];          /* by picture type: length | flags << 3 */
    uint8_t dcy[128], dcc[256];       /* length << 4 | size */
};
enum { MB_INTRA = 1, MB_PAT = 2, MB_BWD = 4, MB_FWD = 8, MB_Q = 16 };

static const uint8_t zigzag[64] = {
    0, 1, 8, 16, 9, 2, 3, 10, 17, 24, 32, 25, 18, 11, 4, 5, 12, 19, 26, 33, 40, 48, 41, 34, 27, 20, 13, 6, 7, 14, 21, 28,
    35, 42, 49, 56, 57, 50, 43, 36, 29, 22, 15, 23, 30, 37, 44, 51, 58, 59, 52, 45, 38, 31, 39, 46, 53, 60, 61, 54, 47, 55, 62, 63 };
static const uint8_t def_intra[64] = {       /* natural order */
    8, 16, 19, 22, 26, 27, 29, 34, 16, 16, 22, 24, 27, 29, 34, 37, 19, 22, 26, 27, 29, 34, 34, 38, 22, 22, 26, 27, 29, 34, 37, 40,
    22, 26, 27, 29, 32, 35, 40, 48, 26, 27, 29, 32, 35, 40, 48, 58, 26, 27, 29, 34, 38, 46, 56, 69, 27, 29, 35, 38, 46, 56, 69, 83 };

typedef struct { uint8_t code, len; } vc;
static const vc addr_codes[35] = {           /* increment 1..33, escape (34), stuffing (35) */
    {1,1},{3,3},{2,3},{3,4},{2,4},{3,5},{2,5},{7,7},{6,7},{0xb,8},{0xa,8},{9,8},{8,8},{7,8},{6,8},{0x17,10},{0x16,10},{0x15,10},
    {0x14,10},{0x13,10},{0x12,10},{0x23,11},{0x22,11},{0x21,11},{0x20,11},{0x1f,11},{0x1e,11},{0x1d,11},{0x1c,11},{0x1b,11},
    {0x1a,11},{0x19,11},{0x18,11},{8,11},{0xf,11} };
static const vc cbp_codes[64] = {
    {0,0},{0xb,5},{9,5},{0xd,6},{0xd,4},{0x17,7},{0x13,7},{0x1f,8},{0xc,4},{0x16,7},{0x12,7},{0x1e,8},{0x13,5},{0x1b,8},{0x17,8},
    {0x13,8},{0xb,4},{0x15,7},{0x11,7},{0x1d,8},{0x11,5},{0x19,8},{0x15,8},{0x11,8},{0xf,6},{0xf,8},{0xd,8},{3,9},{0xf,5},{0xb,8},
    {7,8},{7,9},{0xa,4},{0x14,7},{0x10,7},{0x1c,8},{0xe,6},{0xe,8},{0xc,8},{2,9},{0x10,5},{0x18,8},{0x14,8},{0x10,8},{0xe,5},
    {0xa,8},{6,8},{6,9},{0x12,5},{0x1a,8},{0x16,8},{0x12,8},{0xd,5},{9,8},{5,8},{5,9},{0xc,5},{8,8},{4,8},{4,9},{7,3},{0xa,5},
    {8,5},{0xc,6} };
static const vc mot_codes[17] = {            /* magnitude 0..16, sign bit follows (except 0) */
    {1,1},{1,2},{1,3},{1,4},{3,6},{5,7},{4,7},{3,7},{0xb,9},{0xa,9},{9,9},{0x11,10},{0x10,10},{0xf,10},{0xe,10},{0xd,10},{0xc,10} };
static const vc dct_codes[111] = {           /* without sign; run/level in dct_levels order */
    {3,2},{4,4},{5,5},{6,7},{0x26,8},{0x21,8},{0xa,10},{0x1d,12},{0x18,12},{0x13,12},{0x10,12},{0x1a,13},{0x19,13},{0x18,13},
    {0x17,13},{0x1f,14},{0x1e,14},{0x1d,14},{0x1c,14},{0x1b,14},{0x1a,14},{0x19,14},{0x18,14},{0x17,14},{0x16,14},{0x15,14},
    {0x14,14},{0x13,14},{0x12,14},{0x11,14},{0x10,14},{0x18,15},{0x17,15},{0x16,15},{0x15,15},{0x14,15},{0x13,15},{0x12,15},
    {0x11,15},{0x10,15}, {3,3},{6,6},{0x25,8},{0xc,10},{0x1b,12},{0x16,13},{0x15,13},{0x1f,15},{0x1e,15},{0x1d,15},{0x1c,15},
    {0x1b,15},{0x1a,15},{0x19,15},{0x13,16},{0x12,16},{0x11,16},{0x10,16}, {5,4},{4,7},{0xb,10},{0x14,12},{0x14,13},
    {7,5},{0x24,8},{0x1c,12},{0x13,13}, {6,5},{0xf,10},{0x12,12}, {7,6},{9,10},{0x12,13}, {5,6},{0x1e,12},{0x14,16},
    {4,6},{0x15,12}, {7,7},{0x11,12}, {5,7},{0x11,13}, {0x27,8},{0x10,13}, {0x23,8},{0x1a,16}, {0x22,8},{0x19,16},
    {0x20,8},{0x18,16}, {0xe,10},{0x17,16}, {0xd,10},{0x16,16}, {8,10},{0x15,16}, {0x1f,12},{0x1a,12},{0x19,12},{0x17,12},
    {0x16,12},{0x1f,13},{0x1e,13},{0x1d,13},{0x1c,13},{0x1b,13},{0x1f,16},{0x1e,16},{0x1d,16},{0x1c,16},{0x1b,16} };
static const uint8_t dct_levels[32] = {      /* number of levels coded for each run */
    40, 18, 5, 4, 3, 3, 3, 2, 2, 2, 2, 2, 2, 2, 2, 2, 2, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1 };

/* code of `len` bits -> all entries of a table indexed by `n` top bits */
#define FILL(tab, n, code, len, val) do { \
    int f_ = (code) << ((n) - (len)), c_ = 1 << ((n) - (len)); while (c_--) (tab)[f_++] = (val); } while (0)

static void vlc2_add(vlc2 *t, int longbits, int code, int len, int val) {
    if (len <= 5 && code << (5 - len) >= (longbits == 9 ? 8 : 2)) FILL(t->a, 5, code, len, val << 8 | len);
    else FILL(t->b, longbits, code, len, val << 8 | len);
}

static void make_tables(m1v_t *d, uint16_t *dct2 /* 1024: top 16 bits < 0x0400 -> length | run << 5 | level << 10 */) {
    for (int i = 0; i < 35; i++) vlc2_add(&d->addr, 11, addr_codes[i].code, addr_codes[i].len, i + 1);
    for (int i = 1; i < 64; i++) vlc2_add(&d->cbp, 9, cbp_codes[i].code, cbp_codes[i].len, i);
    for (int i = 1; i < 17; i++) for (int s = 0; s < 2; s++)
        vlc2_add(&d->mot, 11, mot_codes[i].code << 1 | s, mot_codes[i].len + 1, (s ? -i : i) & 255);
    static const struct { uint8_t pt, code, len, fl; } ty[] = {
        {1,1,1,MB_INTRA},{1,1,2,MB_INTRA|MB_Q}, {2,1,1,MB_FWD|MB_PAT},{2,1,2,MB_PAT},{2,1,3,MB_FWD},{2,3,5,MB_INTRA},
        {2,2,5,MB_FWD|MB_PAT|MB_Q},{2,1,5,MB_PAT|MB_Q},{2,1,6,MB_INTRA|MB_Q},
        {3,2,2,MB_FWD|MB_BWD},{3,3,2,MB_FWD|MB_BWD|MB_PAT},{3,2,3,MB_BWD},{3,3,3,MB_BWD|MB_PAT},{3,2,4,MB_FWD},
        {3,3,4,MB_FWD|MB_PAT},{3,3,5,MB_INTRA},{3,2,5,MB_FWD|MB_BWD|MB_PAT|MB_Q},{3,3,6,MB_FWD|MB_PAT|MB_Q},
        {3,2,6,MB_BWD|MB_PAT|MB_Q},{3,1,6,MB_INTRA|MB_Q} };
    for (unsigned i = 0; i < sizeof ty / sizeof *ty; i++) FILL(d->type_tab[ty[i].pt], 6, ty[i].code, ty[i].len, ty[i].len | ty[i].fl << 3);
    static const vc sy[9] = {{4,3},{0,2},{1,2},{5,3},{6,3},{14,4},{30,5},{62,6},{126,7}};
    static const vc sc[9] = {{0,2},{1,2},{2,2},{6,3},{14,4},{30,5},{62,6},{126,7},{254,8}};
    for (int i = 0; i < 9; i++) {
        FILL(d->dcy, 7, sy[i].code, sy[i].len, sy[i].len << 4 | i);
        FILL(d->dcc, 8, sc[i].code, sc[i].len, sc[i].len << 4 | i);
    }
    int k = 0;
    for (int run = 0; run < 32; run++) for (int lev = 1; lev <= dct_levels[run]; lev++, k++) {
        int code = dct_codes[k].code, len = dct_codes[k].len;
        if (len > 8) FILL(dct2, 16, code, len, len | run << 5 | lev << 10);
        else for (int intra = 0; intra < 2; intra++) {
            int m = 2 * lev + !intra;
            if (len == 8) d->dct1[intra][code] = D_SIGN << 16 | (run + 1) << 10 | m;
            else for (int s = 0; s < 2; s++)
                FILL(d->dct1[intra], 8, code << 1 | s, len + 1, (uint32_t)(run + 1) << 26 | (len + 1) << 16 | ((s ? -m : m) & 0xFFFF));
        }
    }
    for (int intra = 0; intra < 2; intra++) {
        FILL(d->dct1[intra], 8, 2, 2, D_EOB << 16);
        FILL(d->dct1[intra], 8, 1, 6, D_ESC << 16 | !intra);
        FILL(d->dct1[intra], 8, 0, 6, D_LONG << 16 | !intra);
        for (int i = 64; i < 128; i++) d->qt[intra][i] = 1u << 31 | 256 << 16;
    }
}

/* ---- bit reader ---- (b: a bitrd variable) */
#define REFILL(b) do { \
    if (LIKELY((b).p < (b).last)) (b).bits |= shld(be16((b).p), -(b).cnt); \
    else if ((b).p == (b).last) (b).bits |= shld((uint32_t)*(b).p << 8, -(b).cnt); \
    (b).p += 2; (b).cnt += 16; } while (0)
#define SKIP(b, n) do { (b).bits = shld((b).bits, n); (b).cnt -= (n); if (UNLIKELY((b).cnt < 0)) REFILL(b); } while (0)
#define GET(v, b, n) do { v = shld((b).bits, (n) - 32); SKIP(b, n); } while (0)    /* n 1..16 */

static void bits_open(bitrd *b, const uint8_t *p, const uint8_t *end) {
    b->bits = 0; b->cnt = -16; b->last = end - 1;
    if ((uintptr_t)p & 1 && p < end) { b->bits = (uint32_t)*p++ << 24; b->cnt = -8; }
    b->p = p;
    while (b->cnt < 0) REFILL(*b);
}
static uint32_t get(bitrd *b, int n) { uint32_t v; GET(v, *b, n); return v; }
/* v = value, -1: invalid code */
#define VLC2(v, b, t, longbits, limit) do { \
    uint32_t e_ = (b).bits >= (limit) ? (t).a[(b).bits >> 27] : (t).b[(b).bits >> (32 - (longbits))]; \
    v = (int)(e_ >> 8) - !e_; e_ &= 255; SKIP(b, (int)e_); } while (0)

/* ---- residual ---- */
static NOINL void make_qt(m1v_t *d, int intra) {
    uint32_t q = d->qscale;
    d->qt_scale[intra] = q;
    for (int i = 0; i < 64; i++) {
        int n = zigzag[i];
        d->qt[intra][i] = POS(n >> 3, n & 7) << 18 | d->mat[intra][i] * q;
    }
}

/* Coefficients into blk, dequantised. qp: entry of the last scan position done; m0 != 0: the coefficient there is m0 itself.
 * Returns the OR of the byte offsets of all of them, or -1 when the data is damaged. */
int32_t m1v_coefs(bitrd *state, const uint32_t *tab, const uint32_t *qp, int m0);
#if !defined __sh__ || defined M1V_PORTABLE
static uint32_t coef_put(uint8_t *blk, uint32_t q, int m) {
    int v = m * (int)(q & 0xFFFF);                   /* |m| < 512, q < 2^13 */
    v = (v < 0 ? v + 15 : v - 16) >> 4 | 1;          /* / 16 towards 0, then made odd towards 0 */
    float f = (float)v;
    memcpy(blk + (q >> 16), &f, 4);
    return q >> 16;
}
int32_t m1v_coefs(bitrd *state, const uint32_t *tab, const uint32_t *qp, int m0) {
    bitrd b = *state;
    uint8_t *blk = (uint8_t *)(state + 1);
    const uint16_t *dct2 = ((const uint16_t **)state)[-1];
    uint32_t mask = m0 ? coef_put(blk, *qp, m0) : 0;
    for (;;) {
        uint32_t e = tab[b.bits >> 24], r = e >> 24; int m = (int16_t)e, n = e >> 16 & 255;
        if (UNLIKELY(!r)) {
            if (n == D_EOB) { SKIP(b, 2); break; }
            if (n == D_ESC) {
                r = ((b.bits >> 20 & 63) + 1) * 4;
                SKIP(b, 12);
                int lev = (int32_t)b.bits >> 24; n = 8;
                if (!(lev & 127)) { lev = (b.bits >> 16 & 255) - (lev ? 256 : 0); n = 16; }   /* 0: +128..255, -128: -255..-128 */
                if (!lev) return -1;
                m = lev < 0 ? 2 * lev - m : 2 * lev + m;
            } else {
                if (n == D_SIGN) { r = e >> 8 & 255; m = e & 255; SKIP(b, 8); }
                else {
                    e = dct2[b.bits >> 16];
                    if (!(e & 31)) return -1;
                    r = ((e >> 5 & 31) + 1) * 4; m |= e >> 10 << 1;
                    SKIP(b, (int)(e & 31));
                }
                if (b.bits >> 31) m = -m;
                n = 1;
            }
        }
        SKIP(b, n);
        qp += r / 4;
        if ((int32_t)*qp < 0) return -1;
        mask |= coef_put(blk, *qp, m);
    }
    *state = b;
    return mask;
}
#endif

/* A block with only a DC term: add/put the constant r, four pixels at a time */
static HOT void dc_add(uint8_t *dst, int stride, int r) {
    uint32_t a = r < 0 ? -r : r;
    if (!a) return;
    if (a > 255) a = 255;
    a *= 0x01010101u;
    /* saturating byte add without carries between the lanes; subtraction = add on the complement */
    uint32_t inv = r < 0 ? ~0u : 0, a7 = a & 0x7F7F7F7Fu, x80 = 0x80808080u;
    for (int y = 0; y < 8; y++, dst += stride) for (int x = 0; x < 8; x += 4) {
        uint32_t w = *(u32a *)(dst + x) ^ inv;
        uint32_t s = (w & ~x80) + a7;                /* bit 7 of each lane = carry into it */
        uint32_t c = ((w & a) | ((w | a) & s)) & x80;  /* carry out */
        s ^= (w ^ a) & x80;
        s |= (c << 1) - (c >> 7);                    /* 0xFF where it overflowed (mod 2^32 is fine for the top lane) */
        *(u32a *)(dst + x) = s ^ inv;
    }
}
static void dc_put(uint8_t *dst, int stride, int v) {
    uint32_t w = (v < 0 ? 0 : v > 255 ? 255 : v) * 0x01010101u;
    for (int y = 0; y < 8; y++, dst += stride) { ((u32a *)dst)[0] = w; ((u32a *)dst)[1] = w; }
}

/* Blocks: state of the bit reader in d->br. -1: damaged */
static NOINL int intra_block(m1v_t *d, int comp, uint8_t *dst, int stride) {
    bitrd b = d->br;
    uint32_t e = comp ? d->dcc[b.bits >> 24] : d->dcy[b.bits >> 25];
    if (UNLIKELY(!e)) return -1;
    int n = e >> 4;
    SKIP(b, n);
    n = e & 15;
    if (n) {
        int v;
        GET(v, b, n);
        if (!(v >> (n - 1))) v -= (1 << n) - 1;
        d->dc[comp] += v;
    }
    if (b.bits >> 30 == 2) { SKIP(b, 2); d->br = b; dc_put(dst, stride, d->dc[comp]); return 0; }
    d->br = b;
    int32_t mask = m1v_coefs(&d->br, d->dct1[1], d->qt[1], 0);
    if (UNLIKELY(mask < 0)) { memset(d->blk, 0, sizeof d->blk); return -1; }
    d->blk[0] = (float)(d->dc[comp] * 8);
    m1v_idct_put(d->blk, dst, stride, mask);
    return 0;
}

static HOT int inter_blocks(m1v_t *d, uint32_t cbp, uint8_t *y, uint8_t *cb, uint8_t *cr, int ys, int cs) {   /* cbp: from bit 31 down */
    uint8_t *dst = y;
    for (int i = 0; cbp; i++, cbp <<= 1) {
        if (cbp >> 31) {
            int m0 = 0;
            const uint32_t *qp = d->qt[0] - 1;
            if (d->br.bits >> 31) {                  /* first coefficient: "1s" is run 0, level +-1 */
                m0 = d->br.bits >> 30 & 1 ? -3 : 3;
                qp++;
                SKIP(d->br, 2);
            }
            int32_t mask = m1v_coefs(&d->br, d->dct1[0], qp, m0);
            if (UNLIKELY(mask < 0)) { memset(d->blk, 0, sizeof d->blk); return -1; }
            if (mask) m1v_idct_add(d->blk, dst, ys, mask);
            else { int v = (int)d->blk[0]; d->blk[0] = 0; dc_add(dst, ys, (v + 4) >> 3); }
        }
        switch (i) {
        case 0: case 2: dst += 8; break;
        case 1: dst = y + 8 * ys; break;
        case 3: dst = cb; ys = cs; break;
        default: dst = cr;
        }
    }
    return 0;
}

/* ---- motion compensation ---- (SH-4: m1v_sh4.S) */
#if !defined __sh__ || defined M1V_PORTABLE
static uint32_t avg2(uint32_t a, uint32_t b) { return (a | b) - (((a ^ b) & 0xFEFEFEFEu) >> 1); }
static uint32_t get4(const uint8_t *s) { uint32_t v; memcpy(&v, s, 4); return v; }
ALWAYS void mc_core(uint8_t *dst, int ds, const uint8_t *src, int ss, int rows2, int dstep, int sstep, int hx, int hy, int bi) {
    for (int n = 0; n < 2; n++, dst += dstep, src += sstep) for (int y = 0; y < rows2 * 2; y++) for (int x = 0; x < 8; x += 4) {
        const uint8_t *s = src + y * ss + x; u32a *o = (u32a *)(dst + y * ds + x);
        uint32_t p = get4(s), v = p;
        if (hx && hy) {
            uint32_t q = get4(s + 1), r = get4(s + ss), t = get4(s + ss + 1);
            v = (p >> 2 & 0x3F3F3F3Fu) + (q >> 2 & 0x3F3F3F3Fu) + (r >> 2 & 0x3F3F3F3Fu) + (t >> 2 & 0x3F3F3F3Fu)
                + (((p & 0x03030303u) + (q & 0x03030303u) + (r & 0x03030303u) + (t & 0x03030303u) + 0x02020202u) >> 2 & 0x0F0F0F0Fu);
        } else if (hx) v = avg2(p, get4(s + 1));
        else if (hy) v = avg2(p, get4(s + ss));
        *o = bi ? avg2(v, *o) : v;
    }
}
#define MC(name, hx, hy, bi) void name(uint8_t *d, int ds, const uint8_t *s, int ss, int r, int e, int t) { mc_core(d, ds, s, ss, r, e, t, hx, hy, bi); }
MC(m1v_mc_00p, 0, 0, 0) MC(m1v_mc_10p, 1, 0, 0) MC(m1v_mc_01p, 0, 1, 0) MC(m1v_mc_11p, 1, 1, 0)
MC(m1v_mc_00a, 0, 0, 1) MC(m1v_mc_10a, 1, 0, 1) MC(m1v_mc_01a, 0, 1, 1) MC(m1v_mc_11a, 1, 1, 1)
void m1v_copy16(uint8_t *d, int ds, const uint8_t *s, int ss) { for (int y = 0; y < 16; y++) memcpy(d + y * ds, s + y * ss, 16); }
#endif
static m1v_mcfn *const mc_tab[2][4] = {              /* [bi][hx | hy << 1] */
    {m1v_mc_00p, m1v_mc_10p, m1v_mc_01p, m1v_mc_11p}, {m1v_mc_00a, m1v_mc_10a, m1v_mc_01a, m1v_mc_11a} };

typedef struct { uint8_t *y, *cb, *cr; int ys, cs; } dest;

static HOT void predict(m1v_t *d, const dest *o, int bwd, int bi) {
    int mx = d->mv[bwd][0], my = d->mv[bwd][1];
    /* vectors may only point inside the picture; damaged data must not read outside the frame store */
    int x = d->mbx * 32 + mx, y = d->mby * 32 + my;
    int xmax = (d->mbw - 1) * 32, ymax = (d->mbh - 1) * 32;
    if (UNLIKELY((unsigned)x > (unsigned)xmax)) mx = (x < 0 ? 0 : xmax) - d->mbx * 32;
    if (UNLIKELY((unsigned)y > (unsigned)ymax)) my = (y < 0 ? 0 : ymax) - d->mby * 32;
    uint8_t *const *r = d->ref[bwd];
    const uint8_t *s = r[0] + d->yoff + (my >> 1) * d->ys + (mx >> 1);
    int m = (mx & 1) | (my & 1) << 1;
    if (!(m | bi | ((uintptr_t)s & 3))) m1v_copy16(o->y, o->ys, s, d->ys);
    else mc_tab[bi][m](o->y, o->ys, s, d->ys, 8, 8, 8);
    mx /= 2; my /= 2;                                /* chroma vector: towards zero */
    s = r[1] + d->coff + (my >> 1) * d->cs + (mx >> 1);
    mc_tab[bi][(mx & 1) | (my & 1) << 1](o->cb, o->cs, s, d->cs, 4, o->cr - o->cb, r[2] - r[1]);
}
static void motion_comp(m1v_t *d, const dest *o, int motion) {
    if (motion & MB_FWD) predict(d, o, 0, 0);
    if (motion & MB_BWD) predict(d, o, 1, (motion & MB_FWD) != 0);
}

/* ---- macroblock output position ---- */
static HOT void mb_dest(m1v_t *d, dest *o) {
    int x = d->mbx;
    if (d->vram && d->type == 3) {
        x &= 3;
        o->y = d->scratch + x * 16; o->cb = d->scratch + 1024 + x * 8; o->cr = d->scratch + 1280 + x * 8;
        o->ys = 64; o->cs = 32;
    } else {
        o->y = d->cur[0] + d->yoff; o->cb = d->cur[1] + d->coff; o->cr = d->cur[2] + d->coff;
        o->ys = d->ys; o->cs = d->cs;
        if (!(x & 1)) { uint8_t *p = o->y; for (int i = 0; i < 16; i++, p += o->ys) ALLOC(p); }
        if (!(x & 3)) { uint8_t *p = o->cb, *q = o->cr; for (int i = 0; i < 8; i++, p += o->cs, q += o->cs) { ALLOC(p); ALLOC(q); } }
    }
}
static HOT void mb_done(m1v_t *d, const dest *o) {
    int x = d->mbx++;
    d->mbaddr++; d->yoff += 16; d->coff += 8;
    int last = d->mbx == d->mbw;
    if (d->vram && ((x & 3) == 3 || last)) {
        int k = x & 3;
        yuv_mbs(o->y - k * 16, o->cb - k * 8, o->cr - k * 8, o->ys, o->cs, k + 1);
        if (last) yuv_row_end();
    }
    if (last) { d->mbx = 0; d->mby++; d->yoff = d->mby * 16 * d->ys; d->coff = d->mby * 8 * d->cs; }
}

/* Macroblocks without data up to raster address `to`: skipped ones, or (conceal) missing ones, taken from the reference */
static HOT void fill_to(m1v_t *d, int to, int conceal) {
    int motion = d->motion;
    if (conceal || d->type != 3) { memset(d->mv, 0, sizeof d->mv); motion = MB_FWD; }
    for (int n = to - d->mbaddr; n > 0; n--) {
        dest o; mb_dest(d, &o);
        if (d->ref[0][0]) motion_comp(d, &o, motion);
        else for (int i = 0; i < 4; i++) {           /* the very first I picture is damaged: grey */
            dc_put(o.y + (i & 1) * 8 + (i >> 1) * 8 * o.ys, o.ys, 128);
            if (i < 2) dc_put(i ? o.cr : o.cb, o.cs, 128);
        }
        mb_done(d, &o);
    }
}

static HOT int motion_vector(m1v_t *d, int s) {
    bitrd b = d->br;
    for (int c = 0; c < 2; c++) {
        if (b.bits >> 31) { SKIP(b, 1); continue; }   /* difference 0 */
        int m, r = d->rsize[s], v = d->mv[s][c];
        VLC2(m, b, d->mot, 11, 0x10000000u);
        if (UNLIKELY(m < 0)) return -1;
        m = (int8_t)m;
        if (d->full_pel[s]) v >>= 1;
        if (r) {
            int a, t = m < 0 ? -m : m;
            GET(a, b, r);
            a += ((t - 1) << r) + 1; m = m < 0 ? -a : a;
        }
        int sh = 27 - r;                              /* wrap into -16 << r .. (16 << r) - 1 */
        v = (int32_t)((uint32_t)(v + m) << sh) >> sh;
        d->mv[s][c] = d->full_pel[s] ? v * 2 : v;
    }
    d->br = b;
    return 0;
}

static NOINL int intra_mb(m1v_t *d) {
    dest o;
    if (d->qt_scale[1] != d->qscale) make_qt(d, 1);
    memset(d->mv, 0, sizeof d->mv);
    d->motion = MB_FWD;
    mb_dest(d, &o);
    for (int i = 0; i < 4; i++) if (UNLIKELY(intra_block(d, 0, o.y + (i & 1) * 8 + (i >> 1) * 8 * o.ys, o.ys))) return -1;
    if (UNLIKELY(intra_block(d, 1, o.cb, o.cs) || intra_block(d, 2, o.cr, o.cs))) return -1;
    mb_done(d, &o);
    return 0;
}

static HOT int slice(m1v_t *d, int row) {
    bitrd b = d->br;
    GET(d->qscale, b, 5);
    while (b.bits >> 31) SKIP(b, 9);                  /* extra information */
    SKIP(b, 1);
    if (!d->qscale) return -1;
    memset(d->mv, 0, sizeof d->mv);
    d->dc[0] = d->dc[1] = d->dc[2] = 128;
    d->motion = MB_FWD;
    int first = 1, total = d->mbw * d->mbh, addr = row * d->mbw - 1;
    do {
        if (b.bits >> 31) { SKIP(b, 1); addr++; }
        else for (;;) {
            int a;
            VLC2(a, b, d->addr, 11, 0x10000000u);
            if (UNLIKELY(a < 0)) return -1;
            if (a == 34) { addr += 33; if (addr >= total) return -1; }
            else if (a != 35) { addr += a; break; }
        }
        if (UNLIKELY(addr >= total)) return -1;
        int gap = addr - d->mbaddr;
        if (gap) {
            if (gap < 0) return -1;
            if (d->type == 1 && !first) return -1;
            fill_to(d, addr, first);
            d->dc[0] = d->dc[1] = d->dc[2] = 128;
        }
        first = 0;
        uint32_t t = d->type_tab[d->type][b.bits >> 26];
        if (UNLIKELY(!t)) return -1;
        SKIP(b, (int)(t & 7));
        t >>= 3;
        if (t & MB_Q) { GET(d->qscale, b, 5); if (!d->qscale) return -1; }
        if (t & MB_INTRA) {
            d->br = b;
            if (UNLIKELY(intra_mb(d))) return -1;     /* the caller conceals the whole macroblock */
            b = d->br;
            continue;
        }
        d->dc[0] = d->dc[1] = d->dc[2] = 128;
        if (t & (MB_FWD | MB_BWD)) {
            d->br = b;
            if (t & MB_FWD && motion_vector(d, 0)) return -1;
            if (t & MB_BWD && motion_vector(d, 1)) return -1;
            b = d->br;
        }
        if (d->type == 2) { if (!(t & MB_FWD)) d->mv[0][0] = d->mv[0][1] = 0; }
        else d->motion = t & (MB_FWD | MB_BWD);
        int cbp = 0;
        if (t & MB_PAT) {
            VLC2(cbp, b, d->cbp, 9, 0x40000000u);
            if (UNLIKELY(cbp < 0)) return -1;
            if (UNLIKELY(d->qt_scale[0] != d->qscale)) make_qt(d, 0);
        }
        dest o;
        mb_dest(d, &o);
        motion_comp(d, &o, d->motion);
        if (cbp) {
            d->br = b;
            cbp = inter_blocks(d, (uint32_t)cbp << 26, o.y, o.cb, o.cr, o.ys, o.cs);
            b = d->br;
        }
        mb_done(d, &o);                                /* damaged residual: the prediction is the best we have */
        if (UNLIKELY(cbp)) return -1;
        /* zeros (stuffing, next start code) end a slice; no macroblock starts with 16 of them */
    } while (b.bits >> 16);
    return 0;
}

/* ---- pictures ---- */
static const uint8_t *next_start(const uint8_t *p, const uint8_t *end) {   /* -> the code byte after 00 00 01, or NULL */
    for (p += 2; p < end - 1; ) {
        if (*p > 1) p += 3;
        else if (!*p) p++;
        else if (!p[-1] && !p[-2]) return p + 1;
        else p += 3;
    }
    return NULL;
}

int m1v_decode_to(m1v_t *d, const uint8_t *data, size_t size, m1v_picture *out, void *vram) {
    const uint8_t *end = data + size, *p = data, *next;
    bitrd *b = &d->br;
    int err = 0, started = 0;
    memset(out, 0, sizeof *out);
    out->w = d->w; out->h = d->h; out->ystride = d->ys; out->cstride = d->cs;
    if (size < 8) return -1;
    for (p = next_start(p, end); p; p = next) {
        int code = *p++;
        next = next_start(p, end);                      /* also bounds this unit */
        const uint8_t *stop = next ? next - 3 : end;
        if (stop < p) { err = -1; continue; }
        bits_open(&d->br, p, stop);
        if (code == 0xB3) {                             /* sequence header: the size must be ours, matrices may change */
            if (started) { err = -1; continue; }        /* damage: not inside a picture, whose upload is open */
            int w = get(b, 12), h = get(b, 12);
            if (((w + 15) & ~15) != d->w || ((h + 15) & ~15) != d->h) return -1;
            get(b, 8); get(b, 16); get(b, 3); get(b, 11);
            for (int m = 1; m >= 0; m--) {
                int custom = get(b, 1);
                for (int i = 0; i < 64; i++) {
                    int v = custom ? (int)get(b, 8) : m ? def_intra[zigzag[i]] : 16;
                    d->mat[m][i] = v ? v : 1;
                }
                d->qt_scale[m] = 0;
            }
        } else if (code == 0) {
            if (started) break;                         /* the next picture */
            get(b, 10);
            d->type = get(b, 3);
            get(b, 16);
            if (d->type < 1 || d->type > 3 || d->have_refs < d->type - 1) return -1;
            for (int s = 0; s < d->type - 1; s++) {
                d->full_pel[s] = get(b, 1);
                int f = get(b, 3);
                if (!f) return -1;
                d->rsize[s] = f - 1;
            }
            int n = d->newest;
            if (d->type == 3) {
                memcpy(d->cur, d->pic[2], sizeof d->cur);
                memcpy(d->ref[0], d->pic[n ^ 1], sizeof d->cur); memcpy(d->ref[1], d->pic[n], sizeof d->cur);
            } else {
                memcpy(d->cur, d->pic[n ^ 1], sizeof d->cur);
                if (d->have_refs) memcpy(d->ref[0], d->pic[n], sizeof d->cur); else memset(d->ref[0], 0, sizeof d->cur);
            }
            d->mbx = d->mby = d->mbaddr = d->yoff = d->coff = 0; d->vram = vram;
            if (vram) yuv_begin(vram, d->w, d->h);
            started = 1;
        } else if (code >= 1 && code <= 0xAF) {
            if (!started) { err = -1; continue; }
            if (code > d->mbh || code - 1 < d->mby) { err = -1; continue; }
            if (slice(d, code - 1)) err = -1;
        }
    }
    if (!started) return -1;
    if (d->mby < d->mbh) { err = -1; fill_to(d, d->mbw * d->mbh, 1); }
    if (vram) yuv_end();
    out->type = d->type;
    if (d->type != 3) { d->newest ^= 1; if (d->have_refs < 2) d->have_refs++; }
    if (d->type != 3 || !vram) { out->y = d->cur[0]; out->cb = d->cur[1]; out->cr = d->cur[2]; }
    return err;
}
int m1v_decode(m1v_t *d, const uint8_t *data, size_t size, m1v_picture *out) { return m1v_decode_to(d, data, size, out, NULL); }

/* ---- set-up ----
 * Frame store: strides are multiples of 32 (whole cache lines, also for chroma). The operand cache is direct mapped
 * (16 KB, address bits 5..13), so planes that are read and written together start at different offsets modulo 16 KB. */
#define STATE ((sizeof(struct m1v) + 31) & ~31)
_Static_assert(STATE <= M1V_FAST_SIZE, "M1V_FAST_SIZE");
static size_t layout(m1v_t *d, uint8_t *base, int w, int h) {
    int ys = (w + 31) & ~31, cs = (w / 2 + 31) & ~31;
    size_t off = STATE + 2048, ysz = (size_t)ys * h, csz = (size_t)cs * (h / 2);
    for (int i = 0; i < 3; i++) for (int c = 0; c < 3; c++) {
        if (d) { d->pic[i][c] = base + off; d->ys = ys; d->cs = cs; }
        off += (c ? csz : ysz) + 32;                    /* 32: the MC reads up to 7 bytes behind the last pixel */
    }
    return off;
}
size_t m1v_work_size(int w, int h) { return layout(NULL, NULL, w, h); }

void m1v_reset(m1v_t *d) {
    d->have_refs = 0; d->newest = 0;
}
m1v_t *m1v_init_fast(void *work, int w, int h, void *fast) {
    m1v_t *d = fast ? fast : work;
    if (w < 16 || h < 16 || w > 2048 || h > 2048 || w & 15 || h & 15 || (((uintptr_t)work | (uintptr_t)fast) & 31)) return NULL;
    memset(d, 0, sizeof *d);
    d->w = w; d->h = h; d->mbw = w / 16; d->mbh = h / 16;
    layout(d, work, w, h);
    d->dct2p = (uint16_t *)((uint8_t *)work + STATE);
    memset((uint8_t *)work + STATE, 0, 2048);
    memcpy(d->idct_c, m1v_idct_c, sizeof d->idct_c);
    make_tables(d, (uint16_t *)((uint8_t *)work + STATE));
    for (int i = 0; i < 64; i++) { d->mat[1][i] = def_intra[zigzag[i]]; d->mat[0][i] = 16; }
    m1v_reset(d);
    return d;
}
m1v_t *m1v_init(void *work, int w, int h) { return m1v_init_fast(work, w, h, NULL); }

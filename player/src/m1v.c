/* MPEG-1 video decoder for the 200 MHz SH-4. See docs/DECODER.md for the measurements behind the choices.
 * Written for this project from ISO/IEC 11172-2; the VLC code lists are those of the standard (Annex B).
 *
 * Data flow, one macroblock at a time: VLC -> float coefficients (already dequantised) -> prediction written straight
 * to the destination -> IDCT added in place -> optional upload while the lines are still in the 16 KB operand cache.
 * Everything the inner loops need (tables, coefficient block, scratch macroblocks) lives in the work memory. */
#include <string.h>
#include "m1v_priv.h"

#define ALWAYS static inline __attribute__((always_inline))
#define NOINL __attribute__((noinline))
#define LIKELY(x) __builtin_expect(!!(x), 1)
#define UNLIKELY(x) __builtin_expect(!!(x), 0)
typedef uint32_t __attribute__((may_alias)) u32a;
typedef uint16_t __attribute__((may_alias)) u16a;

#ifdef __sh__
/* shift left by n (n < 0: logical right, -32 gives 0) */
ALWAYS uint32_t shld(uint32_t v, int n) { __asm__("shld %1,%0" : "+r"(v) : "r"(n)); return v; }
ALWAYS uint32_t be16(const uint8_t *p) {
    uint32_t v = *(const u16a *)p; __asm__("swap.b %0,%0\n\textu.w %0,%0" : "+r"(v)); return v;
}
#define PREF(p) __asm__ __volatile__("pref @%0" : : "r"(p))
/* claim a cache line without reading it from RAM; the whole line gets written before anybody reads it */
#define ALLOC(p) __asm__ __volatile__("movca.l r0,@%0" : : "r"(p) : "memory")
#else
ALWAYS uint32_t shld(uint32_t v, int n) { return n >= 0 ? v << (n & 31) : n <= -32 ? 0 : v >> -n; }
ALWAYS uint32_t be16(const uint8_t *p) { return p[0] << 8 | p[1]; }
#define PREF(p) ((void)0)
#define ALLOC(p) ((void)0)
#endif

/* ---- VLC tables ----
 * dct1[class][top 8 bits]: byte 0 code length incl. sign, byte 1 run + 1, bits 16..31 signed multiplier (2 * level + 1 for
 * inter, 2 * level for intra). byte 1 = 0: not a complete coefficient; byte 0 then says what: */
enum { D_LONG = 0, D_EOB = 1, D_SIGN = 2 /* 8-bit code, sign follows: level 1 or 2 in bits 16.., run + 1 in bits 24.. */, D_ESC = 3 };
/* small two-level tables: codes with a 1 in the first 4 bits (after the special first code) index a[top 5 bits],
 * longer ones b[top 11 (cbp: 9) bits]. Entry: value << 8 | length, 0 = invalid. */
typedef struct { uint16_t a[32], b[128]; } vlc2;

struct m1v {
    float blk[64], tmp[IDCT_TMP];     /* coefficient block, always zero between uses; IDCT scratch */
    /* bit reader: `bits` left aligned, cnt + 16 = number of valid bits, at least 16 */
    uint32_t bits; int cnt; const uint8_t *p, *end;
    uint32_t qt[2][64];               /* [inter, intra][scan index]: quantiser * matrix << 16 | byte offset in blk */
    uint32_t dct1[2][256];
    uint8_t scratch[1536];            /* 4 macroblocks of a B picture on their way to the converter: Y 64x16, Cb, Cr 32x8 */
    uint8_t qt_scale[2];              /* quantiser scale qt[] was made for, 0 = stale */
    uint8_t qscale, type, have_refs, in_seq;
    uint8_t full_pel[2], rsize[2];
    int mbw, mbh, w, h, ys, cs;
    int mbx, mby;                     /* next macroblock to be written */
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
    uint16_t dct2[1024];              /* top 16 bits < 0x0400: length | run << 5 | level << 10 */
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

static void make_tables(m1v_t *d) {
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
        if (len > 8) FILL(d->dct2, 16, code, len, len | run << 5 | lev << 10);
        else for (int intra = 0; intra < 2; intra++) {
            if (len == 8) d->dct1[intra][code] = (uint32_t)(run + 1) << 24 | lev << 16 | D_SIGN;
            else for (int s = 0; s < 2; s++) {
                int m = 2 * lev + !intra;
                FILL(d->dct1[intra], 8, code << 1 | s, len + 1, (uint32_t)(s ? -m : m) << 16 | (run + 1) << 8 | (len + 1));
            }
        }
    }
    for (int intra = 0; intra < 2; intra++) {
        FILL(d->dct1[intra], 8, 2, 2, D_EOB);
        FILL(d->dct1[intra], 8, 1, 6, D_ESC);
    }
}

/* ---- bit reader ----
 * Local copies in the block loops, d->... elsewhere. At least 16 bits are valid at any time; after the end come zeros,
 * which no VLC accepts, so damaged data always stops the slice. */
#define REFILL(bits, cnt, p, end) do { \
    if (LIKELY(p < (end) - 1)) bits |= shld(be16(p), -(cnt)); \
    else if (p < (end)) bits |= (uint32_t)*p << 8 << -(cnt); \
    p += 2; cnt += 16; } while (0)
#define DROP(bits, cnt, p, end, n) do { bits = shld(bits, n); cnt -= (n); if (cnt < 0) REFILL(bits, cnt, p, end); } while (0)

ALWAYS void skip(m1v_t *d, int n) { DROP(d->bits, d->cnt, d->p, d->end, n); }
ALWAYS uint32_t get(m1v_t *d, int n) { uint32_t v = d->bits >> (32 - n); skip(d, n); return v; }  /* n 1..16 */
static void bits_open(m1v_t *d, const uint8_t *p, const uint8_t *end) {
    d->bits = 0; d->cnt = -16; d->end = end;
    if ((uintptr_t)p & 1) { d->bits = (uint32_t)*p++ << 24; d->cnt = -8; }
    d->p = p;
    while (d->cnt < 0) REFILL(d->bits, d->cnt, d->p, d->end);
}
ALWAYS int vlc2_get(m1v_t *d, const vlc2 *t, int longbits, uint32_t limit) {  /* -1: invalid */
    uint32_t b = d->bits, e = b >= limit ? t->a[b >> 27] : t->b[b >> (32 - longbits)];
    if (UNLIKELY(!e)) return -1;
    skip(d, e & 255);
    return e >> 8;
}

/* ---- residual ---- */
static NOINL void make_qt(m1v_t *d, int intra) {
    uint32_t q = d->qscale;
    d->qt_scale[intra] = q;
    for (int i = 0; i < 64; i++) {
        int n = zigzag[i];
        d->qt[intra][i] = (d->mat[intra][i] * q) << 16 | POS(n >> 3, n & 7) * 4;
    }
    if (intra) d->qt[1][0] = 0;                     /* the DC coefficient does not go through here */
}

/* Coefficients i.. of a block into d->blk; returns the position mask, or -1 when the data is damaged. */
static NOINL int32_t coefs(m1v_t *d, int intra, int i, uint32_t mask) {
    uint32_t bits = d->bits; int cnt = d->cnt; const uint8_t *p = d->p, *const end = d->end;
    const uint32_t *const tab = d->dct1[intra], *const qt = d->qt[intra];
    uint8_t *const blk = (uint8_t *)d->blk;
    for (;;) {
        uint32_t e = tab[bits >> 24];
        uint32_t r = e >> 8 & 255; int m;
        if (LIKELY(r)) {
            m = (int32_t)e >> 16;
            int n = e & 255;
            DROP(bits, cnt, p, end, n);
        } else {
            int kind = e & 255, lev;
            if (LIKELY(kind == D_EOB)) { DROP(bits, cnt, p, end, 2); break; }
            if (kind == D_ESC) {
                r = (bits >> 20 & 63) + 1;
                DROP(bits, cnt, p, end, 12);
                lev = (int32_t)bits >> 24;
                if (UNLIKELY(!(lev & 127))) {        /* 0: +128..255, -128: -255..-128 */
                    lev = (bits >> 16 & 255) - (lev ? 256 : 0);
                    DROP(bits, cnt, p, end, 16);
                    if (!lev) goto bad;
                } else DROP(bits, cnt, p, end, 8);
                m = 2 * lev; if (!intra) m += lev < 0 ? -1 : 1;
            } else {
                if (kind == D_SIGN) { r = e >> 24; lev = e >> 16 & 255; DROP(bits, cnt, p, end, 8); }
                else {
                    e = bits >> 16;
                    if (e >= 1024 || !(e = d->dct2[e])) goto bad;
                    r = (e >> 5 & 31) + 1; lev = e >> 10;
                    int n = e & 31; DROP(bits, cnt, p, end, n);
                }
                m = 2 * lev + !intra;
                if (bits >> 31) m = -m;
                DROP(bits, cnt, p, end, 1);
            }
        }
        i += r;
        if (UNLIKELY(i > 64)) goto bad;
        uint32_t q = qt[i - 1];
        int v = m * (int)(q >> 16);                  /* |m| < 512, q < 2^13 */
        v = v < 0 ? (v + 15) >> 4 : (v >> 4) - 1;    /* divide towards 0, then make it odd towards 0 */
        v |= 1;
        mask |= q;
        *(float *)(blk + (uint8_t)q) = (float)v;
    }
    d->bits = bits; d->cnt = cnt; d->p = p;
    return mask & 255;
bad:
    memset(d->blk, 0, sizeof d->blk);
    return -1;
}

/* A block with only a DC term: add/put the constant r, four pixels at a time */
static NOINL void dc_add(uint8_t *dst, int stride, int r) {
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

static int intra_block(m1v_t *d, int comp, uint8_t *dst, int stride) {
    uint32_t e = comp ? d->dcc[d->bits >> 24] : d->dcy[d->bits >> 25];
    if (UNLIKELY(!e)) return -1;
    skip(d, e >> 4);
    int n = e & 15;
    if (n) {
        int v = get(d, n);
        if (!(v >> (n - 1))) v -= (1 << n) - 1;
        d->dc[comp] += v;
    }
    if (d->bits >> 30 == 2) { skip(d, 2); dc_put(dst, stride, d->dc[comp]); return 0; }
    int32_t mask = coefs(d, 1, 1, 0);
    if (UNLIKELY(mask < 0)) return -1;
    d->blk[0] = (float)(d->dc[comp] * 8);
    m1v_idct_put(d->blk, dst, stride, mask);
    return 0;
}

static int inter_block(m1v_t *d, uint8_t *dst, int stride) {
    int i = 0;
    uint32_t mask = 0;
    if (d->bits >> 31) {                             /* first coefficient: "1s" is run 0, level +-1 */
        int m = d->bits >> 30 & 1 ? -3 : 3, v = m * (int)(d->qt[0][0] >> 16);
        v = v < 0 ? (v + 15) >> 4 : (v >> 4) - 1;
        v |= 1;
        skip(d, 2);
        if (d->bits >> 30 == 2) { skip(d, 2); dc_add(dst, stride, (v + 4) >> 3); return 0; }
        d->blk[0] = (float)v;
        i = 1;
    }
    int32_t r = coefs(d, 0, i, mask);
    if (UNLIKELY(r < 0)) return -1;
    if (!r) { int v = (int)d->blk[0]; d->blk[0] = 0; dc_add(dst, stride, (v + 4) >> 3); }
    else m1v_idct_add(d->blk, dst, stride, r);
    return 0;
}

/* ---- motion compensation ----
 * Columns of 4 pixels, top to bottom; unaligned words are put together with two shifts whose amounts depend only on the
 * alignment, so one loop serves all four (code size matters: 8 KB instruction cache). */
ALWAYS uint32_t avg2(uint32_t a, uint32_t b) { return (a | b) - (((a ^ b) & 0xFEFEFEFEu) >> 1); }

ALWAYS void mc_core(uint8_t *dst, int ds, const uint8_t *src, int ss, int w, int hx, int hy, int bi) {
    int k = (uintptr_t)src & 3, h = w;
    int r0 = -8 * k, l0 = k ? 32 - 8 * k : -32, r1 = -8 * k - 8, l1 = 24 - 8 * k;
    src -= k;
    for (int x = 0; x < w; x += 4) {
        const uint8_t *s = src + x; uint8_t *o = dst + x;
        uint32_t pp = 0, pl = 0, ph = 0;
        for (int y = hy ? -1 : 0; y < h; y++) {
            uint32_t a = *(const u32a *)s, b = *(const u32a *)(s + 4);
            if (!x) PREF(s + 2 * ss);
            s += ss;
            uint32_t p = shld(a, r0) | shld(b, l0), v;
            if (hx) {
                uint32_t q = shld(a, r1) | shld(b, l1);
                if (hy) {
                    uint32_t lo = (p & 0x03030303u) + (q & 0x03030303u);
                    uint32_t hi = (p >> 2 & 0x3F3F3F3Fu) + (q >> 2 & 0x3F3F3F3Fu);
                    v = hi + ph + ((lo + pl + 0x02020202u) >> 2 & 0x0F0F0F0Fu);
                    pl = lo; ph = hi;
                } else v = avg2(p, q);
            } else if (hy) { v = avg2(p, pp); pp = p; }
            else v = p;
            if (hy && y < 0) continue;
            if (bi) v = avg2(v, *(u32a *)o);
            *(u32a *)o = v;
            o += ds;
        }
    }
}
#define MC(name, w, hx, hy, bi) static NOINL void name(uint8_t *d, int ds, const uint8_t *s, int ss) { mc_core(d, ds, s, ss, w, hx, hy, bi); }
#define MC4(w, bi, sfx) MC(mc##w##_00##sfx, w, 0, 0, bi) MC(mc##w##_10##sfx, w, 1, 0, bi) MC(mc##w##_01##sfx, w, 0, 1, bi) MC(mc##w##_11##sfx, w, 1, 1, bi)
MC4(16, 0, p) MC4(8, 0, p) MC4(16, 1, a) MC4(8, 1, a)
typedef void (*mcfn)(uint8_t *, int, const uint8_t *, int);
static const mcfn mc_tab[2][2][4] = {               /* [bi][chroma][hx | hy << 1] */
    {{mc16_00p, mc16_10p, mc16_01p, mc16_11p}, {mc8_00p, mc8_10p, mc8_01p, mc8_11p}},
    {{mc16_00a, mc16_10a, mc16_01a, mc16_11a}, {mc8_00a, mc8_10a, mc8_01a, mc8_11a}} };

typedef struct { uint8_t *y, *cb, *cr; int ys, cs; } dest;

static void predict(m1v_t *d, const dest *o, int bwd, int bi) {
    int mx = d->mv[bwd][0], my = d->mv[bwd][1];
    /* vectors may only point inside the picture; damaged data must not read outside the frame store */
    int x = d->mbx * 32 + mx, y = d->mby * 32 + my;
    int xmax = (d->mbw - 1) * 32, ymax = (d->mbh - 1) * 32;
    if (UNLIKELY((unsigned)x > (unsigned)xmax)) mx = (x < 0 ? 0 : xmax) - d->mbx * 32;
    if (UNLIKELY((unsigned)y > (unsigned)ymax)) my = (y < 0 ? 0 : ymax) - d->mby * 32;
    uint8_t *const *r = d->ref[bwd];
    mc_tab[bi][0][(mx & 1) | (my & 1) << 1](o->y, o->ys, r[0] + (d->mby * 16 + (my >> 1)) * d->ys + d->mbx * 16 + (mx >> 1), d->ys);
    mx /= 2; my /= 2;                                /* chroma vector: towards zero */
    int off = (d->mby * 8 + (my >> 1)) * d->cs + d->mbx * 8 + (mx >> 1);
    mcfn f = mc_tab[bi][1][(mx & 1) | (my & 1) << 1];
    f(o->cb, o->cs, r[1] + off, d->cs);
    f(o->cr, o->cs, r[2] + off, d->cs);
}
static void motion_comp(m1v_t *d, const dest *o, int motion) {
    if (motion & MB_FWD) predict(d, o, 0, 0);
    if (motion & MB_BWD) predict(d, o, 1, (motion & MB_FWD) != 0);
}

/* ---- macroblock output position ---- */
static void mb_dest(m1v_t *d, dest *o) {
    int x = d->mbx;
    if (d->vram && d->type == 3) {
        x &= 3;
        o->y = d->scratch + x * 16; o->cb = d->scratch + 1024 + x * 8; o->cr = d->scratch + 1280 + x * 8;
        o->ys = 64; o->cs = 32;
    } else {
        o->y = d->cur[0] + d->mby * 16 * d->ys + x * 16;
        int c = d->mby * 8 * d->cs + x * 8;
        o->cb = d->cur[1] + c; o->cr = d->cur[2] + c;
        o->ys = d->ys; o->cs = d->cs;
    }
    if (!(x & 1)) { uint8_t *p = o->y; for (int i = 0; i < 16; i++, p += o->ys) ALLOC(p); }
    if (!(x & 3)) { uint8_t *p = o->cb, *q = o->cr; for (int i = 0; i < 8; i++, p += o->cs, q += o->cs) { ALLOC(p); ALLOC(q); } }
}
static void mb_done(m1v_t *d, const dest *o) {
    int x = d->mbx++;
    int last = d->mbx == d->mbw;
    if (d->vram && ((x & 3) == 3 || last)) {
        int k = x & 3;
        yuv_mbs(o->y - k * 16, o->cb - k * 8, o->cr - k * 8, o->ys, o->cs, k + 1);
        if (last) yuv_row_end();
    }
    if (last) { d->mbx = 0; d->mby++; }
}

/* Macroblocks without data up to raster address `to`: skipped ones, or (conceal) missing ones, taken from the reference */
static void fill_to(m1v_t *d, int to, int conceal) {
    int motion = d->motion;
    if (conceal || d->type != 3) { memset(d->mv, 0, sizeof d->mv); motion = MB_FWD; }
    for (int n = to - (d->mby * d->mbw + d->mbx); n > 0; n--) {
        dest o; mb_dest(d, &o);
        if (d->ref[0][0]) motion_comp(d, &o, motion);
        else for (int i = 0; i < 4; i++) {           /* the very first I picture is damaged: grey */
            dc_put(o.y + (i & 1) * 8 + (i >> 1) * 8 * o.ys, o.ys, 128);
            if (i < 2) dc_put(i ? o.cr : o.cb, o.cs, 128);
        }
        mb_done(d, &o);
    }
}

static int motion_vector(m1v_t *d, int s) {
    for (int c = 0; c < 2; c++) {
        if (d->bits >> 31) { skip(d, 1); continue; }  /* difference 0 */
        int m = vlc2_get(d, &d->mot, 11, 0x10000000u);
        if (UNLIKELY(m < 0)) return -1;
        m = (int8_t)m;
        int r = d->rsize[s], v = d->mv[s][c];
        if (d->full_pel[s]) v >>= 1;
        if (r) { int a = m < 0 ? -m : m; a = ((a - 1) << r) + 1 + get(d, r); m = m < 0 ? -a : a; }
        int sh = 27 - r;                              /* wrap into -16 << r .. (16 << r) - 1 */
        v = (int32_t)((uint32_t)(v + m) << sh) >> sh;
        d->mv[s][c] = d->full_pel[s] ? v * 2 : v;
    }
    return 0;
}

static int slice(m1v_t *d, int row) {
    d->qscale = get(d, 5);
    while (d->bits >> 31) skip(d, 9);                 /* extra information */
    skip(d, 1);
    if (!d->qscale) return -1;
    memset(d->mv, 0, sizeof d->mv);
    d->dc[0] = d->dc[1] = d->dc[2] = 128;
    d->motion = MB_FWD;
    int first = 1, total = d->mbw * d->mbh, addr = row * d->mbw - 1;
    do {
        for (;;) {
            if (d->bits >> 31) { skip(d, 1); addr++; break; }
            int a = vlc2_get(d, &d->addr, 11, 0x10000000u);
            if (UNLIKELY(a < 0)) return -1;
            if (a == 34) { addr += 33; if (addr >= total) return -1; }
            else if (a != 35) { addr += a; break; }
        }
        if (UNLIKELY(addr >= total)) return -1;
        int gap = addr - (d->mby * d->mbw + d->mbx);
        if (gap) {
            if (gap < 0) return -1;
            if (d->type == 1 && !first) return -1;
            fill_to(d, addr, first);
            d->dc[0] = d->dc[1] = d->dc[2] = 128;
        }
        first = 0;
        uint32_t t = d->type_tab[d->type][d->bits >> 26];
        if (UNLIKELY(!t)) return -1;
        skip(d, t & 7);
        t >>= 3;
        if (t & MB_Q) { d->qscale = get(d, 5); if (!d->qscale) return -1; }
        dest o;
        int err = 0;
        if (t & MB_INTRA) {
            if (d->qt_scale[1] != d->qscale) make_qt(d, 1);
            memset(d->mv, 0, sizeof d->mv);
            mb_dest(d, &o);
            for (int i = 0; i < 4 && !err; i++) err = intra_block(d, 0, o.y + (i & 1) * 8 + (i >> 1) * 8 * o.ys, o.ys);
            if (!err) err = intra_block(d, 1, o.cb, o.cs);
            if (!err) err = intra_block(d, 2, o.cr, o.cs);
            d->motion = MB_FWD;
            if (UNLIKELY(err)) {                       /* no half-decoded blocks: concealed by the caller */
                return -1;
            }
            mb_done(d, &o);
            continue;
        }
        d->dc[0] = d->dc[1] = d->dc[2] = 128;
        if (t & MB_FWD) { if (motion_vector(d, 0)) return -1; }
        else if (d->type == 2) memset(d->mv[0], 0, sizeof d->mv[0]);
        if (t & MB_BWD && motion_vector(d, 1)) return -1;
        d->motion = d->type == 2 ? MB_FWD : t & (MB_FWD | MB_BWD);
        int cbp = 0;
        if (t & MB_PAT) {
            cbp = vlc2_get(d, &d->cbp, 9, 0x40000000u);
            if (UNLIKELY(cbp < 0)) return -1;
            if (d->qt_scale[0] != d->qscale) make_qt(d, 0);
        }
        mb_dest(d, &o);
        motion_comp(d, &o, d->motion);
        for (int i = 0; cbp & 63 && !err; i++, cbp <<= 1) if (cbp & 32)
            err = inter_block(d, i < 4 ? o.y + (i & 1) * 8 + (i >> 1) * 8 * o.ys : i == 4 ? o.cb : o.cr, i < 4 ? o.ys : o.cs);
        mb_done(d, &o);                                /* damaged residual: the prediction is the best we have */
        if (UNLIKELY(err)) return -1;
        /* a slice ends with at least 23 zero bits, which no macroblock starts with */
    } while (d->bits || d->p < d->end);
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
    int err = 0, started = 0;
    memset(out, 0, sizeof *out);
    out->w = d->w; out->h = d->h; out->ystride = d->ys; out->cstride = d->cs;
    if (size < 8) return -1;
    for (p = next_start(p, end); p; p = next) {
        int code = *p++;
        next = next_start(p, end);                      /* also bounds this unit */
        const uint8_t *stop = next ? next - 3 : end;
        if (stop < p) { err = -1; continue; }
        bits_open(d, p, stop);
        if (code == 0xB3) {                             /* sequence header: the size must be ours, matrices may change */
            int w = get(d, 12), h = get(d, 12);
            if (((w + 15) & ~15) != d->w || ((h + 15) & ~15) != d->h) return -1;
            skip(d, 8); skip(d, 16); skip(d, 3); skip(d, 11);
            for (int m = 1; m >= 0; m--) {
                int custom = get(d, 1);
                for (int i = 0; i < 64; i++) {
                    int v = custom ? (int)get(d, 8) : m ? def_intra[zigzag[i]] : 16;
                    d->mat[m][i] = v ? v : 1;
                }
                d->qt_scale[m] = 0;
            }
        } else if (code == 0) {
            if (started) break;                         /* the next picture */
            skip(d, 10);
            d->type = get(d, 3);
            skip(d, 16);
            if (d->type < 1 || d->type > 3 || d->have_refs < d->type - 1) return -1;
            for (int s = 0; s < d->type - 1; s++) {
                d->full_pel[s] = get(d, 1);
                int f = get(d, 3);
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
            d->mbx = d->mby = 0; d->vram = vram;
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
static size_t layout(m1v_t *d, uint8_t *base, int w, int h) {
    int ys = (w + 31) & ~31, cs = (w / 2 + 31) & ~31;
    size_t off = STATE, ysz = (size_t)ys * h, csz = (size_t)cs * (h / 2);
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
m1v_t *m1v_init(void *work, int w, int h) {
    m1v_t *d = work;
    if (w < 16 || h < 16 || w > 2048 || h > 2048 || w & 15 || h & 15 || ((uintptr_t)work & 31)) return NULL;
    memset(d, 0, sizeof *d);
    d->w = w; d->h = h; d->mbw = w / 16; d->mbh = h / 16;
    layout(d, work, w, h);
    make_tables(d);
    for (int i = 0; i < 64; i++) { d->mat[1][i] = def_intra[zigzag[i]]; d->mat[0][i] = 16; }
    m1v_reset(d);
    return d;
}

#include "m1v_idct.h"

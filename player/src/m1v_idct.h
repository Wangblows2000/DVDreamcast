/* IDCT constants (shared with m1v_sh4.S) and the portable version of the transform.
 * C[y][r] = c(r)/2 * cos((2y+1) r pi/16). The SH-4 version does the same operations in the same order (ftrv = 4x4 matrix *
 * vector), so host and console produce the same pixels; a real SH-4's ftrv may differ in the last bit of the float.
 * Rounding: adding 1.5 * 2^23 leaves the rounded integer in the low mantissa bits. MB is chosen so that for the bit
 * patterns a (made with MA) and b (made with MB) the integer a + (b << 16) is exactly b' * 65536 + a' (mod 2^32):
 * two residuals in one word, ready to be added to two pixels. */
const float m1v_idct_c[] __attribute__((aligned(32))) = {
    /* [0] sparse (columns 0..3 only), order 0 2 1 3: C[y][..] for y = 7..0 */
    0.353553391f, 0.461939766f, -0.490392640f, -0.415734806f,
    0.353553391f, 0.191341716f, -0.415734806f, 0.097545161f,
    0.353553391f, -0.191341716f, -0.277785117f, 0.490392640f,
    0.353553391f, -0.461939766f, -0.097545161f, 0.277785117f,
    0.353553391f, -0.461939766f, 0.097545161f, -0.277785117f,
    0.353553391f, -0.191341716f, 0.277785117f, -0.490392640f,
    0.353553391f, 0.191341716f, 0.415734806f, -0.097545161f,
    0.353553391f, 0.461939766f, 0.490392640f, 0.415734806f,
    /* [32] the same as matrices: columns = frequency 0 2 1 3, rows = pixel 0..3, then 4..7 */
    0.353553391f, 0.353553391f, 0.353553391f, 0.353553391f,
    0.461939766f, 0.191341716f, -0.191341716f, -0.461939766f,
    0.490392640f, 0.415734806f, 0.277785117f, 0.097545161f,
    0.415734806f, -0.097545161f, -0.490392640f, -0.277785117f,
    0.353553391f, 0.353553391f, 0.353553391f, 0.353553391f,
    -0.461939766f, -0.191341716f, 0.191341716f, 0.461939766f,
    -0.097545161f, -0.277785117f, -0.415734806f, -0.490392640f,
    0.277785117f, 0.490392640f, 0.097545161f, -0.415734806f,
    /* [64] even part: C[y][0 2 4 6], y = 0..3; [80] odd part: C[y][1 3 5 7] */
    0.353553391f, 0.461939766f, 0.353553391f, 0.191341716f,
    0.353553391f, 0.191341716f, -0.353553391f, -0.461939766f,
    0.353553391f, -0.191341716f, -0.353553391f, 0.461939766f,
    0.353553391f, -0.461939766f, 0.353553391f, -0.191341716f,
    0.490392640f, 0.415734806f, 0.277785117f, 0.097545161f,
    0.415734806f, -0.097545161f, -0.490392640f, -0.277785117f,
    0.277785117f, -0.490392640f, 0.097545161f, 0.415734806f,
    0.097545161f, -0.277785117f, 0.415734806f, -0.490392640f,
    /* [96] even, [112] odd as matrices: columns = frequency, rows = pixel 0..3 */
    0.353553391f, 0.353553391f, 0.353553391f, 0.353553391f,
    0.461939766f, 0.191341716f, -0.191341716f, -0.461939766f,
    0.353553391f, -0.353553391f, -0.353553391f, 0.353553391f,
    0.191341716f, -0.461939766f, 0.461939766f, -0.191341716f,
    0.490392640f, 0.415734806f, 0.277785117f, 0.097545161f,
    0.415734806f, -0.097545161f, -0.490392640f, -0.277785117f,
    0.277785117f, -0.490392640f, 0.097545161f, 0.415734806f,
    0.097545161f, -0.277785117f, 0.415734806f, -0.490392640f,
    /* [128] rounding: MA (twice), MB (twice) */
    12582912.0f, 12582912.0f, 12629184.0f, 12629184.0f,
};
#if !defined __sh__ || defined M1V_PORTABLE
#define MA m1v_idct_c[128]
#define MB m1v_idct_c[130]
/* v = m * v, m by columns. Accumulated in double like the FPU model of the emulator. */
ALWAYS void ftrv(const float *m, float *v) {
    float r[4];
    for (int i = 0; i < 4; i++) r[i] = (float)((double)m[i] * v[0] + (double)m[4 + i] * v[1] + (double)m[8 + i] * v[2] + (double)m[12 + i] * v[3]);
    memcpy(v, r, sizeof r);
}
ALWAYS uint32_t fbits(float f) { uint32_t u; memcpy(&u, &f, 4); return u; }
static uint32_t clamp_pair(uint32_t s) {             /* two 16-bit signed lanes (as a sum) -> 0..255 each */
    int a = (int16_t)s, b = (int16_t)((s - (uint32_t)a) >> 16);
    return (uint32_t)(a < 0 ? 0 : a > 255 ? 255 : a) | (uint32_t)(b < 0 ? 0 : b > 255 ? 255 : b) << 16;
}
static void idct_out(const float *t, uint8_t *dst, uint32_t keep) {   /* 4 pixels, t already rounded */
    uint32_t w = *(u32a *)dst & keep;
    uint32_t s = (w & 0x00FF00FFu) + fbits(t[0]) + (fbits(t[2]) << 16), u = (w >> 8 & 0x00FF00FFu) + fbits(t[1]) + (fbits(t[3]) << 16);
    if (UNLIKELY((s | u) & 0xFF00FF00u)) { s = clamp_pair(s); u = clamp_pair(u); }
    *(u32a *)dst = s | u << 8;
}
static void idct(float *blk, uint8_t *dst, int stride, uint32_t mask, uint32_t keep) {
    const float *c = m1v_idct_c;
    float t[8][8], m[16];
    if (!(mask & MASK_BIG)) {
        static const uint8_t pos[4] = { 0, 16, 32, 48 };            /* the 2x2 corners of the four quadrants */
        for (int r = 0; r < 4; r++) for (int i = 0; i < 4; i++)     /* r, i in the order 0 2 1 3 */
            m[r * 4 + i] = blk[pos[(r >> 1) * 2 + (i >> 1)] + (r & 1) * 4 + (i & 1)];
        for (int y = 0; y < 8; y++) { memcpy(t[y], c + (7 - y) * 4, 16); ftrv(m, t[y]); }
    } else if (!(mask & MASK_BIGC)) {
        for (int y = 0; y < 4; y++) {
            float e[4], f[4];
            for (int r = 0; r < 4; r++) for (int i = 0; i < 4; i++) m[r * 4 + i] = blk[r * 4 + (i >> 1) * 16 + (i & 1)];
            memcpy(e, c + 64 + y * 4, 16); ftrv(m, e);
            for (int r = 0; r < 4; r++) for (int i = 0; i < 4; i++) m[r * 4 + i] = blk[32 + r * 4 + (i >> 1) * 16 + (i & 1)];
            memcpy(f, c + 80 + y * 4, 16); ftrv(m, f);
            for (int i = 0; i < 4; i++) { t[y][i] = e[i] + f[i]; t[7 - y][i] = e[i] - f[i]; }
        }
    }
    if (!(mask & MASK_BIGC)) {
        for (int y = 0; y < 8; y++) memcpy(t[y] + 4, t[y], 16);
        for (int y = 0; y < 8; y++, dst += stride) for (int h = 0; h < 2; h++) {
            float *v = t[y] + h * 4;
            ftrv(c + 32 + h * 16, v);
            v[0] += MA; v[1] += MA; v[2] += MB; v[3] += MB;
            idct_out(v, dst + h * 4, keep);
        }
    } else {
        for (int o = 0; o < 2; o++) for (int y = 0; y < 4; y++) {   /* o: even/odd columns */
            float e[4], f[4];
            memcpy(e, c + 64 + y * 4, 16); ftrv(blk + o * 16, e);
            memcpy(f, c + 80 + y * 4, 16); ftrv(blk + 32 + o * 16, f);
            for (int i = 0; i < 4; i++) { t[y][o * 4 + i] = e[i] + f[i]; t[7 - y][o * 4 + i] = e[i] - f[i]; }
        }
        for (int y = 0; y < 8; y++, dst += stride) {
            float *e = t[y], *f = e + 4, v[8];
            ftrv(c + 96, e); ftrv(c + 112, f);
            for (int i = 0; i < 4; i++) { v[i] = e[i] + f[i]; v[7 - i] = e[i] - f[i]; }
            for (int i = 0; i < 8; i++) v[i] += i & 2 ? MB : MA;
            idct_out(v, dst, keep); idct_out(v + 4, dst + 4, keep);
        }
    }
    memset(blk, 0, 256);
}
void m1v_idct_add(float *blk, uint8_t *dst, int stride, uint32_t mask) { idct(blk, dst, stride, mask, ~0u); }
void m1v_idct_put(float *blk, uint8_t *dst, int stride, uint32_t mask) { idct(blk, dst, stride, mask, 0); }
#undef MA
#undef MB
#endif

/* AICA output. A shadow of the sound-RAM ring in main RAM makes unaligned writes, cross-fades and fade-outs simple: every
 * change goes to the shadow, then whole 32-byte lines are copied. Sample s of the stream lives at ring index (s - base). */
#include "player.h"
#include <dc/spu.h>
#include <dc/g2bus.h>
#include <dc/sound/sound.h>
#include <dc/sound/aica_comm.h>

#define MASK (AUD_RING - 1)
#define FADE 256
#define QUEUE 0x10000                                  /* AICA_MEM_CMD_QUEUE of the KOS ARM driver */
static int16_t sh[2][AUD_RING] __attribute__((aligned(32)));
static uint32_t ram[2];
static int64_t base, wpos, fade_at, xfade_at, last;
static int rate;
static bool run;
static int gain = 256;                                 /* 8.8 */
void aud_gain(int percent) { gain = percent * 256 / 100; }
static inline int amp(int v) { v = v * gain >> 8; return CLAMP(v, -32768, 32767); }

void aud_init(void) {
    snd_init();
    ram[0] = snd_mem_malloc(AUD_RING * 2); ram[1] = snd_mem_malloc(AUD_RING * 2);
}
static void upload(int64_t from, int64_t to) {         /* [from, to), at most a whole ring */
    from = base + ((from - base) & ~15ll); to = base + ((to - base + 15) & ~15ll);
    while (from < to) {
        int i = (from - base) & MASK, n = AUD_RING - i;
        if (n > to - from) n = to - from;
        for (int c = 0; c < 2; c++) spu_memload_sq(ram[c] + i * 2, sh[c] + i, n * 2);
        from += n;
    }
}
void aud_reset(int r, int64_t pos) {
    if (run) aud_stop();
    rate = r; base = wpos = last = fade_at = pos; xfade_at = -1;
    memset(sh, 0, sizeof sh); upload(base, base + AUD_RING);
}
void aud_rewind(int64_t pos) { if (pos < wpos) wpos = xfade_at = pos; }
int64_t aud_end(void) { return wpos; }

void aud_put(const int16_t *l, const int16_t *r, int n) {
    const int16_t *src[2] = { l, r }; int64_t s = wpos;
    for (int c = 0; c < 2; c++) {
        const int16_t *p = src[c]; int i = (s - base) & MASK, k = 0;
        for (; k < n && (s + k < fade_at + FADE || (xfade_at >= 0 && s + k < xfade_at + FADE)); k++, i = (i + 1) & MASK) {
            int v = p ? amp(p[k]) : 0;
            if (s + k < fade_at + FADE) v = v * (int)(s + k - fade_at) / FADE;
            if (xfade_at >= 0 && s + k < xfade_at + FADE) { int a = s + k - xfade_at; v = (sh[c][i] * (FADE - a) + v * a) / FADE; }
            sh[c][i] = v;
        }
        while (k < n) {
            int m = n - k; if (m > AUD_RING - i) m = AUD_RING - i;
            if (!p) memset(sh[c] + i, 0, m * 2);
            else if (gain == 256) memcpy(sh[c] + i, p + k, m * 2);
            else for (int j = 0; j < m; j++) sh[c][i + j] = amp(p[k + j]);
            k += m; i = (i + m) & MASK;
        }
    }
    wpos += n; upload(s, wpos);
    if (xfade_at >= 0 && wpos >= xfade_at + FADE) xfade_at = -1;
}

static uint32_t qreg(int off) { return g2_read_32(SPU_RAM_UNCACHED_BASE + QUEUE + off); }
static void chan_cmd(int id, uint32_t c, int side) {
    AICA_CMDSTR_CHANNEL(tmp, cmd, ch);
    memset(tmp, 0, sizeof tmp);
    cmd->cmd = AICA_CMD_CHAN; cmd->size = AICA_CMDSTR_CHANNEL_SIZE; cmd->cmd_id = id;
    ch->cmd = c; ch->base = ram[side]; ch->type = AICA_SM_16BIT; ch->length = ch->loopend = AUD_RING; ch->loop = 1;
    ch->freq = rate; ch->vol = 240; ch->pan = side ? 255 : 0;
    snd_sh4_to_aica(tmp, cmd->size);
}
static void drain(void) { for (int i = 0; i < 50 && qreg(0) != qreg(4); i++) thd_sleep(1); }   /* head == tail: executed */
void aud_start(void) {
    if (run) return;
    snd_sh4_to_aica_stop();
    chan_cmd(0, AICA_CH_CMD_START | AICA_CH_START_DELAY, 0);
    chan_cmd(1, AICA_CH_CMD_START | AICA_CH_START_DELAY, 1);
    chan_cmd(3, AICA_CH_CMD_START | AICA_CH_START_SYNC, 0);     /* cmd_id = channel mask: both keyed on in one go */
    snd_sh4_to_aica_start();
    drain();
    last = base; run = true;
}
int64_t aud_pos(void) {
    if (!run) return last;
    int d = ((int)snd_get_pos(0) - (int)((last - base) & MASK)) & MASK;
    if (d < AUD_RING * 3 / 4) last += d;                /* a step back = a stale value read around the start */
    return last;
}
int64_t aud_stop(void) {
    if (!run) return last;
    int64_t a = aud_pos() + rate / 50;                 /* the ARM driver updates the position every 11 ms only */
    for (int c = 0; c < 2; c++) for (int k = 0; k < FADE + 4096; k++) {
        int16_t *p = &sh[c][(a - base + k) & MASK]; *p = k < FADE && a + k < wpos ? *p * (FADE - k) / FADE : 0;
    }
    upload(a, a + FADE + 4096);
    for (int i = 0; i < 80 && aud_pos() < a + FADE; i++) thd_sleep(1);
    snd_sh4_to_aica_stop();
    chan_cmd(0, AICA_CH_CMD_STOP, 0); chan_cmd(1, AICA_CH_CMD_STOP, 1);
    snd_sh4_to_aica_start(); drain();
    run = false; last = a;
    return a;
}
bool aud_running(void) { return run; }

/* IMA ADPCM block with its own state, Microsoft layout (dcfmt.h) */
static const int16_t steps[89] = { 7, 8, 9, 10, 11, 12, 13, 14, 16, 17, 19, 21, 23, 25, 28, 31, 34, 37, 41, 45, 50, 55, 60, 66, 73, 80, 88, 97, 107,
    118, 130, 143, 157, 173, 190, 209, 230, 253, 279, 307, 337, 371, 408, 449, 494, 544, 598, 658, 724, 796, 876, 963, 1060, 1166, 1282, 1411,
    1552, 1707, 1878, 2066, 2272, 2499, 2749, 3024, 3327, 3660, 4026, 4428, 4871, 5358, 5894, 6484, 7132, 7845, 8630, 9493, 10442, 11487, 12635,
    13899, 15289, 16818, 18500, 20350, 22385, 24623, 27086, 29794, 32767 };
static const int8_t adj[8] = { -1, -1, -1, -1, 2, 4, 6, 8 };

void ima_block(const uint8_t *b, int ch, int16_t *l, int16_t *r) {
    for (int c = 0; c < ch; c++) {
        int16_t *o = c ? r : l; int v = (int16_t)(b[c * 4] | b[c * 4 + 1] << 8), idx = b[c * 4 + 2];
        const uint8_t *p = b + ch * 4 + c * 4;
        if (idx > 88) idx = 88;
        *o++ = v;
        for (int g = 0; g < 127; g++, p += ch * 4) for (int k = 0; k < 8; k++) {
            int n = p[k >> 1] >> (k & 1 ? 4 : 0) & 15, s = steps[idx], d = s >> 3;
            if (n & 4) d += s;
            if (n & 2) d += s >> 1;
            if (n & 1) d += s >> 2;
            v += n & 8 ? -d : d; v = CLAMP(v, -32768, 32767);
            idx += adj[n & 7]; idx = CLAMP(idx, 0, 88);
            *o++ = v;
        }
    }
    if (ch == 1) memcpy(r, l, DCV_AUDIO_BLOCK_SAMPLES * 2);
}

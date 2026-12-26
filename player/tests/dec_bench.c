/* Decoder benchmark / bit-exactness check for the console. Clips are linked in (see Makefile.dec).
 * Lines: CLIP name w h pictures bytes / C i crc... (decode order) / T mode type n avg p95 max (microseconds) / END */
#include <kos.h>
#include <dc/cache.h>
#include <stdlib.h>
#include "../include/m1v.h"
#include "dec_util.h"
typedef struct { const char *name; const uint8_t *data, *end; uint16_t w, h, crc; } clip;
extern const clip clips[];
extern const int clip_count;
KOS_INIT_FLAGS(INIT_DEFAULT);

/* written uncached after every picture: the 'update' mark of the cache-model core */
uint32_t bench_upd __attribute__((aligned(32)));
static int cmp(const void *a, const void *b) { return *(const uint32_t *)a - *(const uint32_t *)b; }
#define MAXP 400
#ifndef FIRST_PASS
#define FIRST_PASS 0                    /* 1: only m1v_decode_to, without check sums (for profiles) */
#endif
static uint32_t us[3][4][MAXP]; static int un[4];
static void report(const char *mode, uint32_t (*t)[MAXP]) {
    static uint32_t all[MAXP * 3]; int n = 0;
    for (int ty = 1; ty <= 4; ty++) {
        uint32_t *v = ty < 4 ? t[ty] : all; int c = ty < 4 ? un[ty] : n; uint64_t s = 0;
        if (!c) continue;
        if (ty < 4) { memcpy(all + n, v, c * 4); n += c; }
        for (int i = 0; i < c; i++) s += v[i];
        qsort(v, c, 4, cmp);
        printf("T %-8s %c n %3d avg %6lu p95 %6lu max %6lu\n", mode, " IPB*"[ty], c, (unsigned long)(s / c), (unsigned long)v[c * 95 / 100], (unsigned long)v[c - 1]);
    }
}
#ifdef OCRAM
#define INIT(m, w, h) m1v_init_fast(m, w, h, (void *)0x7c001000)
#else
#define INIT m1v_init
#endif
#define NOW() timer_ns_gettime64()

int main(void) {
#ifdef OCRAM
    dcache_toggle_ocram(true);
#endif
    pvr_init_defaults();
    void *vram = pvr_mem_malloc(yuv_tex_bytes(640, 480));
    for (int c = 0; c < clip_count; c++) {
        const clip *k = &clips[c]; size_t n = k->end - k->data;
        void *work = memalign(32, m1v_work_size(k->w, k->h));
        m1v_t *d = INIT(work, k->w, k->h);
        if (!d) { printf("no memory for %s\n", k->name); continue; }
        static size_t at[MAXP * 3 + 1]; int np = 0;
        for (size_t p = 0; p < n && np < MAXP; np++) { at[np] = p; p = pic_end(k->data, n, p); }
        at[np] = n;
        printf("CLIP %s %d %d %d %u\n", k->name, k->w, k->h, np, (unsigned)n);
        for (int pass = FIRST_PASS; pass < 2; pass++) {                 /* 0: m1v_decode, yuv_upload; 1: m1v_decode_to */
            INIT(work, k->w, k->h); memset(un, 0, sizeof un);
            for (int i = 0; i < np; i++) {
                m1v_picture pic;
                uint64_t t0 = NOW();
                int r = m1v_decode_to(d, k->data + at[i], at[i + 1] - at[i], &pic, pass ? vram : NULL);
                uint64_t t1 = NOW(), t2 = t1;
                if (!pass) { yuv_upload(&pic, vram); t2 = NOW(); }
                *(volatile uint32_t *)((uintptr_t)&bench_upd | 0x20000000) = i;
                if (r) printf("damaged %d\n", i);
                int ty = pic.type, m = un[ty]++;
                us[pass ? 2 : 0][ty][m] = (t1 - t0) / 1000;
                if (!pass) us[1][ty][m] = (t2 - t1) / 1000;
                if (!pass && k->crc) printf("%c %08lx\n", " IPB"[ty], (unsigned long)pic_crc(&pic));
            }
            if (pass) report("combined", us[2]); else { report("decode", us[0]); report("upload", us[1]); }
        }
        free(work);
    }
    printf("END\n");
    thd_sleep(200);
    return 0;
}

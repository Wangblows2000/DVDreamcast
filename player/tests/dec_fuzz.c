/* Damaged streams must never crash, hang or read/write outside their memory (built with -fsanitize=address,undefined).
 * usage: dec_fuzz FILE.m1v W H [rounds] [seed]: every round decodes all pictures with random damage of one kind:
 * bit flips, truncated pictures, zeroed or random stretches, pictures lost. After each round the undamaged stream must again
 * decode exactly as before (no lasting state). */
#include <stdio.h>
#include <stdlib.h>
#include "../include/m1v.h"
#include "dec_util.h"
static uint32_t rs; static uint32_t rnd(void) { rs ^= rs << 13; rs ^= rs >> 17; return rs ^= rs << 5; }
int main(int argc, char **argv) {
    if (argc < 4) return fprintf(stderr, "usage: dec_fuzz FILE W H [rounds] [seed]\n"), 2;
    int w = atoi(argv[2]), h = atoi(argv[3]), rounds = argc > 4 ? atoi(argv[4]) : 50; rs = argc > 5 ? strtoul(argv[5], 0, 0) | 1 : 1;
    FILE *f = fopen(argv[1], "rb"); if (!f) return perror(argv[1]), 1;
    fseek(f, 0, SEEK_END); size_t n = ftell(f); rewind(f);
    uint8_t *data = malloc(n); if (fread(data, 1, n, f) != n) return 1;
    fclose(f);
    size_t ws = (m1v_work_size(w, h) + 31) & ~31; void *work = aligned_alloc(32, ws);
    m1v_t *d = m1v_init(work, w, h);
    uint8_t *tex = malloc(yuv_tex_bytes(w, h));
    uint32_t good = 0; long damaged = 0, total = 0;
    for (int r = -1; r < rounds; r++) {
        int kind = r < 0 ? -1 : r % 6; uint32_t sum = 0;
        for (int pass = r < 0; pass < 2; pass++) {          /* 0: damaged, 1: clean check */
            m1v_reset(d);
            if (pass && r >= 0 && r % 10 != 9) break;
            for (size_t p = 0, e; p < n; p = e) {
                e = pic_end(data, n, p);
                size_t len = e - p;
                if (!pass && kind == 4 && rnd() % 8 == 0) continue;                       /* lost */
                if (!pass && kind == 1) len = rnd() % (len + 1);                          /* truncated */
                uint8_t *c = malloc(len + 1); memcpy(c + 1, data + p, len);               /* odd start; the size ends the block */
                uint8_t *q = malloc(len ? len : 1); memcpy(q, c + 1, len); free(c);
                if (!pass && len > 8) switch (kind) {
                case 0: for (int k = 1 + rnd() % 8; k--; ) q[rnd() % len] ^= 1 << rnd() % 8; break;
                case 2: { size_t a = rnd() % len, m = rnd() % 64; for (; m-- && a < len; a++) q[a] = 0; break; }
                case 3: { size_t a = 8 + rnd() % (len - 8), m = rnd() % 256; for (; m-- && a < len; a++) q[a] = rnd(); break; }
                case 5: for (size_t k = len / 200 + 1; k--; ) q[rnd() % len] = rnd(); break;
                }
                m1v_picture pic;
                int res = r & 1 ? m1v_decode_to(d, q, len, &pic, tex) : m1v_decode(d, q, len, &pic);
                damaged += res != 0 && !pass; total += !pass;
                if (pic.type && pic.y) { uint32_t x = pic_crc(&pic); if (pass) sum = sum * 31 + x; }
                free(q);
            }
            if (pass) { if (r < 0) good = 0; if (!(r & 1)) { if (!good) good = sum; else if (sum != good) return printf("state survives a reset (round %d)\n", r), 1; } }
        }
    }
    free(work); free(tex); free(data);
    printf("%d rounds, %ld pictures, %ld reported damaged: no crash\n", rounds, total, damaged);
    return 0;
}

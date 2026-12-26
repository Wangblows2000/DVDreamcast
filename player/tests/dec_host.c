/* Host test of the decoder.  usage: dec_host FILE.m1v W H [-o out.yuv] [-c] [-t] [-v]
 *  -o  decoded pictures in display order, yuv420p     -c  print "type crc" per picture in decode order
 *  -t  decode through m1v_decode_to and compare the texture with one made from the plain decoder's picture */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "../include/m1v.h"
#include "dec_util.h"
int main(int argc, char **argv) {
    const char *of = NULL; int crc = 0, tex = 0;
    if (argc < 4) { fprintf(stderr, "usage: dec_host FILE W H [-o out.yuv] [-c] [-t]\n"); return 2; }
    int w = atoi(argv[2]), h = atoi(argv[3]);
    for (int i = 4; i < argc; i++) {
        if (!strcmp(argv[i], "-o")) of = argv[++i];
        else if (!strcmp(argv[i], "-c")) crc = 1;
        else if (!strcmp(argv[i], "-t")) tex = 1;
    }
    FILE *f = fopen(argv[1], "rb"), *o = of ? fopen(of, "wb") : NULL;
    if (!f) { perror(argv[1]); return 1; }
    fseek(f, 0, SEEK_END); size_t n = ftell(f); rewind(f);
    uint8_t *data = malloc(n + 1); if (fread(data, 1, n, f) != n) return 1;
    fclose(f);
    void *work = aligned_alloc(32, (m1v_work_size(w, h) + 31) & ~31), *work2 = aligned_alloc(32, (m1v_work_size(w, h) + 31) & ~31);
    m1v_t *d = m1v_init(work, w, h), *d2 = m1v_init(work2, w, h);
    size_t tb = yuv_tex_bytes(w, h);
    uint8_t *ta = calloc(1, tb), *tc = calloc(1, tb), *hold = malloc(w * h * 3 / 2);
    int have = 0, bad = 0, count = 0;
    for (size_t p = 0; p < n; ) {
        size_t e = pic_end(data, n, p);
        /* exact-size copy: any read behind the picture is caught by the address sanitizer */
        uint8_t *c = malloc(e - p); memcpy(c, data + p, e - p);
        m1v_picture pic, p2;
        int r = m1v_decode(d, c, e - p, &pic);
        if (r) { bad++; if (crc) printf("bad %d\n", count); }
        if (pic.type && crc) printf("%c %08x\n", "?IPB"[pic.type], (unsigned)pic_crc(&pic));
        if (tex) {
            int r2 = m1v_decode_to(d2, c, e - p, &p2, ta);
            if (pic.type) yuv_upload(&pic, tc);
            if (r2 != r || p2.type != pic.type || memcmp(ta, tc, tb)) { printf("texture mismatch at picture %d\n", count); return 1; }
        }
        if (o && pic.type) {
            if (pic.type == 3) pic_write(&pic, o);
            else { if (have) fwrite(hold, 1, w * h * 3 / 2, o); pic_copy(&pic, hold); have = 1; }
        }
        free(c); p = e; count++;
    }
    if (o) { if (have) fwrite(hold, 1, w * h * 3 / 2, o); fclose(o); }
    fprintf(stderr, "%d pictures, %d damaged\n", count, bad);
    free(data); free(work); free(work2); free(ta); free(tc); free(hold);
    return 0;
}

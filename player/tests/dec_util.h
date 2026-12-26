/* shared by the host test and the console benchmark */
#include <stdio.h>
#include <string.h>
/* end of the coded picture starting at p: the first sequence/GOP/picture/end code after its slices */
static size_t pic_end(const uint8_t *d, size_t n, size_t p) {
    int pic = 0;
    for (size_t i = p; i + 3 < n; i++) if (!d[i] && !d[i + 1] && d[i + 2] == 1) {
        int c = d[i + 3];
        if (pic && (c == 0 || c == 0xB3 || c == 0xB8 || c == 0xB7)) return c == 0xB7 && i + 4 >= n ? n : i;
        if (c == 0) pic = 1;
        i += 2;
    }
    return n;
}
static uint32_t crc_add(uint32_t c, const uint8_t *p, int n) {      /* not a CRC in the strict sense: Fletcher-like, fast */
    uint32_t a = c & 0xFFFF, b = c >> 16;
    while (n--) { a = (a * 31 + *p++) & 0xFFFF; b = (b * 33 + a) & 0xFFFF; }
    return b << 16 | a;
}
static __attribute__((unused)) uint32_t pic_crc(const m1v_picture *p) {
    uint32_t c = 1;
    for (int y = 0; y < p->h; y++) c = crc_add(c, p->y + y * p->ystride, p->w);
    for (int y = 0; y < p->h / 2; y++) c = crc_add(c, p->cb + y * p->cstride, p->w / 2);
    for (int y = 0; y < p->h / 2; y++) c = crc_add(c, p->cr + y * p->cstride, p->w / 2);
    return c;
}
static __attribute__((unused)) void pic_copy(const m1v_picture *p, uint8_t *o) {
    for (int y = 0; y < p->h; y++, o += p->w) memcpy(o, p->y + y * p->ystride, p->w);
    for (int y = 0; y < p->h / 2; y++, o += p->w / 2) memcpy(o, p->cb + y * p->cstride, p->w / 2);
    for (int y = 0; y < p->h / 2; y++, o += p->w / 2) memcpy(o, p->cr + y * p->cstride, p->w / 2);
}
static __attribute__((unused)) void pic_write(const m1v_picture *p, FILE *f) {
    for (int y = 0; y < p->h; y++) fwrite(p->y + y * p->ystride, 1, p->w, f);
    for (int y = 0; y < p->h / 2; y++) fwrite(p->cb + y * p->cstride, 1, p->w / 2, f);
    for (int y = 0; y < p->h / 2; y++) fwrite(p->cr + y * p->cstride, 1, p->w / 2, f);
}

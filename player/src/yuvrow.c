/* The start of a PVR render resets the YUV converter (seen as a rolled picture: the macroblocks after the reset land at the
 * top of the texture again). A picture takes many milliseconds to decode straight into the converter, a scene must go out at
 * its vblank, so they cannot simply exclude each other. Instead every macroblock row becomes a conversion of its own, under
 * a lock that the scene holds until its render has started: the scene waits for one row at most (about 1 ms).
 * A KOS mutex does not hand over: without the thd_pass() the decoder would take it again before the main thread runs.
 * Done by wrapping the calls of m1v_decode_to at link time (-Wl,--wrap, see the Makefile); yuv.c stays as it is. */
#include "player.h"
mutex_t gfx_ta = MUTEX_INITIALIZER;
volatile bool gfx_ta_want;
void __real_yuv_begin(void *vram, int w, int h);
void __real_yuv_mbs(const uint8_t *y, const uint8_t *cb, const uint8_t *cr, int ystride, int cstride, int n);
void __real_yuv_end(void);
void __wrap_yuv_begin(void *vram, int w, int h);
void __wrap_yuv_mbs(const uint8_t *y, const uint8_t *cb, const uint8_t *cr, int ystride, int cstride, int n);
void __wrap_yuv_row_end(void);
void __wrap_yuv_end(void);
static uint8_t *row; static int width; static bool open_;

void __wrap_yuv_begin(void *vram, int w, int h) { (void)h; row = vram; width = w; open_ = false; }
void __wrap_yuv_mbs(const uint8_t *y, const uint8_t *cb, const uint8_t *cr, int ystride, int cstride, int n) {
    if (!open_) { mutex_lock(&gfx_ta); __real_yuv_begin(row, width, 16); open_ = true; }
    __real_yuv_mbs(y, cb, cr, ystride, cstride, n);
}
void __wrap_yuv_row_end(void) {
    if (!open_) return;
    __real_yuv_end(); open_ = false; mutex_unlock(&gfx_ta);
    if (gfx_ta_want) thd_pass();
    row += yuv_tex_bytes(width, 16);
}
void __wrap_yuv_end(void) { __wrap_yuv_row_end(); }

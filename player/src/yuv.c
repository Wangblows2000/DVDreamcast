/* Picture -> PVR texture through the Tile Accelerator's YUV converter (CPU copies with the store queues, no colour maths).
 *
 * Texture: YUV422, not twiddled, stride mode: PVR_TXRFMT_YUV422 | PVR_TXRFMT_NONTWIDDLED | PVR_TXRFMT_STRIDE with the texture
 * width register holding the next power of two >= the picture and the global stride register (PVR_TEXTURE_MODULO, 0xE4) =
 * yuv_tex_stride(w) / 32. The converter packs the rows without a gap (row = "U size" macroblocks), so a width that is not a
 * multiple of 32 is padded with one repeated macroblock per row.
 *
 * COLOUR: the PVR turns a YUV422 texel into RGB with fixed factors (dec_run.py --colour checks them on 64 fields
 * at five sizes in the emulator: within 0.9 of 255; not measured on a console):
 *     R = Y + 11/8 (V-128)      G = Y - 11/32 (U-128) - 11/16 (V-128)      B = Y + 55/32 (U-128)
 * = 1.375, 0.344, 0.688, 1.719: BT.601 coefficients on FULL RANGE data (JPEG: 1.402, 0.344, 0.714, 1.772), Y is not
 * expanded. The PC encoder must therefore produce BT.601 full range (Y 0..255, ffmpeg: scale=...:out_color_matrix=bt601:
 * out_range=full); limited range video would look washed out (black = 16). The 2..3 % weaker colour is not visible.
 *
 * Together with normal rendering: the store queues are shared, so they are held (sq_lock, the KOS mutex) for at most four
 * macroblocks at a time; other users of KOS' SQ functions and pvr_prim() just take turns. Polygon data and YUV data have
 * separate paths behind the TA FIFO (0x10000000 / 0x10800000), so a scene may be open meanwhile. But the START
 * of a render resets the converter (found by the player's author in the emulator, see yuvrow.c): no scene may be finished
 * between yuv_begin and yuv_end. yuv_begin works for a single macroblock row too, so the player converts row by row. Do not run
 * a PVR DMA (vertex DMA, texture DMA) at the same time either: the CPU must not write to the TA area during one. Only one
 * picture may be converted at a time. A scene that is still being drawn must not use the texture being written: give each its own. */
#include "m1v_priv.h"

int yuv_tex_stride(int w) { return (w + 31) & ~31; }
size_t yuv_tex_bytes(int w, int h) { return (size_t)yuv_tex_stride(w) * h * 2; }

static struct { int mbs; uint8_t *out; int stride, x, y; } st;

#ifdef __sh__
#include <dc/pvr.h>
#include <dc/sq.h>
/* m1v_sh4.S: n macroblocks in the converter's order (U, V, 4 x Y, 8 x 8 bytes each); sq = store queue address */
void yuv_send_sh4(const uint8_t *y, const uint8_t *cb, const uint8_t *cr, int ystride, int cstride, int n, uint32_t *sq);

void yuv_begin(void *vram, int w, int h) {
    int mw = yuv_tex_stride(w) / 16;
    st.mbs = mw * (h / 16);
    PVR_SET(PVR_YUV_CFG, (uint32_t)(h / 16 - 1) << 8 | (mw - 1));      /* 4:2:0 input, one texture */
    PVR_SET(PVR_YUV_ADDR, (uintptr_t)vram & 0xFFFFF8);               /* also resets the converter */
    (void)PVR_GET(PVR_YUV_ADDR);
}
void yuv_mbs(const uint8_t *y, const uint8_t *cb, const uint8_t *cr, int ystride, int cstride, int n) {
    uint32_t *sq = sq_lock((void *)PVR_TA_YUV_CONV);
    yuv_send_sh4(y, cb, cr, ystride, cstride, n, sq);
    /* groups start at multiples of 4, so an odd count is the end of a row that needs the padding macroblock */
    if (n & 1) yuv_send_sh4(y + (n - 1) * 16, cb + (n - 1) * 8, cr + (n - 1) * 8, ystride, cstride, 1, sq);
    sq_unlock();
}
void yuv_row_end(void) { }
void yuv_end(void) {
    /* the last bursts are still in the FIFO: wait for the block counter (it returns to 0 when the texture is complete) */
    sq_lock((void *)PVR_TA_YUV_CONV); sq_wait(); sq_unlock();
    for (int i = 0; i < 4000; i++) { int n = PVR_GET(PVR_YUV_STAT) & 0x1FFF; if (!n || n >= st.mbs) break; }
}
#else
/* host: the same conversion in software (vram = ordinary memory), so tests cover the whole path */
void yuv_begin(void *vram, int w, int h) {
    (void)h;
    st.out = vram; st.stride = yuv_tex_stride(w) * 2; st.x = st.y = 0;
}
void yuv_mbs(const uint8_t *y, const uint8_t *cb, const uint8_t *cr, int ystride, int cstride, int n) {
    int total = n + (n & 1);              /* an odd group ends a row that needs padding */
    for (int i = 0; i < total; i++) {
        int k = i < n ? i : n - 1;
        uint8_t *o = st.out + st.y * 16 * st.stride + st.x++ * 32;
        for (int r = 0; r < 16; r++, o += st.stride) for (int c = 0; c < 8; c++) {
            o[c * 4] = cb[r / 2 * cstride + k * 8 + c]; o[c * 4 + 1] = y[r * ystride + k * 16 + c * 2];
            o[c * 4 + 2] = cr[r / 2 * cstride + k * 8 + c]; o[c * 4 + 3] = y[r * ystride + k * 16 + c * 2 + 1];
        }
    }
}
void yuv_row_end(void) { st.x = 0; st.y++; }
void yuv_end(void) { }
#endif

void yuv_upload(const m1v_picture *p, void *vram) {
    if (!p->y) return;                                                /* already uploaded by m1v_decode_to */
    yuv_begin(vram, p->w, p->h);
    for (int r = 0; r < p->h / 16; r++) {
        const uint8_t *y = p->y + r * 16 * p->ystride, *b = p->cb + r * 8 * p->cstride, *c = p->cr + r * 8 * p->cstride;
        for (int x = 0, n; x < p->w / 16; x += n) {
            n = p->w / 16 - x; if (n > 4) n = 4;
            yuv_mbs(y + x * 16, b + x * 8, c + x * 8, p->ystride, p->cstride, n);
        }
        yuv_row_end();
    }
    yuv_end();
}

/* Colours and strides of yuv_upload as they appear on screen: 8 x 8 flat fields (Y, Cb, Cr below) in textures of several
 * widths, uploaded while a scene is open, drawn 1:1 without filter in a 24-bit frame buffer. dec_run.py --colour takes a
 * picture of each size ("SHOW w h" on the serial line, any A press = next) and compares it with the formula in yuv.c. */
#include <kos.h>
#include <malloc.h>
#include "../include/m1v.h"
static const uint16_t sizes[][2] = { {640, 480}, {512, 384}, {640, 352}, {352, 240}, {368, 208} };
static void field(int i, int *y, int *cb, int *cr) {               /* the same table is in dec_run.py */
    int c = i & 7, r = i >> 3;
    *y = r < 2 ? (r * 8 + c) * 17 : 40 + (r - 2) * 35;              /* 16 greys, then hues at six brightnesses */
    *cb = r < 2 ? 128 : 128 + (int[]){ 0, 60, 60, 60, 0, -60, -60, -60 }[c];
    *cr = r < 2 ? 128 : 128 + (int[]){ 60, 60, 0, -60, -60, -60, 0, 60 }[c];
}
static int pressed(void) {
    maple_device_t *m = maple_enum_type(0, MAPLE_FUNC_CONTROLLER); cont_state_t *s = m ? maple_dev_status(m) : NULL;
    static int was; int now = s && (s->buttons & CONT_A), r = now && !was; was = now; return r;
}
int main(void) {
    vid_set_mode(DM_640x480, PM_RGB888P); pvr_init_defaults(); pvr_set_bg_color(0, 0, 0);
    uint8_t *y = memalign(32, 640 * 480), *cb = memalign(32, 320 * 240), *cr = memalign(32, 320 * 240);
    pvr_ptr_t t = pvr_mem_malloc(yuv_tex_bytes(640, 480));
    for (unsigned k = 0; k < sizeof sizes / sizeof *sizes; k++) {
        int w = sizes[k][0], h = sizes[k][1], cs = (w / 2 + 31) & ~31, ys = (w + 31) & ~31;
        for (int j = 0; j < h; j++) for (int i = 0; i < w; i++) {
            int Y, B, R; field(j * 8 / h * 8 + i * 8 / w, &Y, &B, &R);
            y[j * ys + i] = Y; cb[j / 2 * cs + i / 2] = B; cr[j / 2 * cs + i / 2] = R;
        }
        m1v_picture p = { y, cb, cr, w, h, ys, cs, 1 };
        for (int f = 0; ; f++) {
            pvr_wait_ready(); pvr_scene_begin(); pvr_list_begin(PVR_LIST_OP_POLY);
            yuv_upload(&p, t);                                      /* with the list open */
            int tw = 8, th = 8; while (tw < yuv_tex_stride(w)) tw *= 2;
            while (th < h) th *= 2;
            pvr_txr_set_stride(yuv_tex_stride(w));
            pvr_poly_cxt_t c; pvr_poly_hdr_t hd;
            pvr_poly_cxt_txr(&c, PVR_LIST_OP_POLY, PVR_TXRFMT_YUV422 | PVR_TXRFMT_NONTWIDDLED | PVR_TXRFMT_X32_STRIDE, tw, th, t, PVR_FILTER_NEAREST);
            c.gen.culling = PVR_CULLING_NONE; pvr_poly_compile(&hd, &c); pvr_prim(&hd, sizeof hd);
            for (int i = 0; i < 4; i++) {
                pvr_vertex_t v = { .flags = i == 3 ? PVR_CMD_VERTEX_EOL : PVR_CMD_VERTEX, .x = i & 1 ? w : 0, .y = i & 2 ? h : 0, .z = 1,
                                   .u = i & 1 ? (float)w / tw : 0, .v = i & 2 ? (float)h / th : 0, .argb = 0xffffffff };
                pvr_prim(&v, sizeof v);
            }
            pvr_list_finish(); pvr_scene_finish();
            if (f == 5) printf("SHOW %d %d\n", w, h);
            if (f > 5 && pressed()) break;
        }
    }
    printf("END\n"); for (;;) thd_sleep(100);
}

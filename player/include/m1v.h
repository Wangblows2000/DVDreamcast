/* MPEG-1 video decoder for .DCV streams (I/P/B pictures, progressive, 4:2:0, width/height multiples of 16).
 * Portable C with SH-4 paths; the same source builds on the host for bit-accuracy tests. No malloc, no globals written. */
#ifndef M1V_H
#define M1V_H
#include <stddef.h>
#include <stdint.h>
typedef struct m1v m1v_t;
typedef struct { const uint8_t *y, *cb, *cr; uint16_t w, h, ystride, cstride; uint8_t type; /* 1 I 2 P 3 B */ } m1v_picture;
size_t m1v_work_size(int w, int h);                 /* bytes, for decoder state + 3 pictures */
m1v_t *m1v_init(void *work, int w, int h);          /* work 32-byte aligned; also resets */
/* The same with the decoder state and tables (not the pictures) in `fast`, M1V_FAST_SIZE bytes: the on-chip RAM. */
#define M1V_FAST_SIZE 8192
m1v_t *m1v_init_fast(void *work, int w, int h, void *fast);
/* Decode one coded picture (data may begin with sequence/GOP headers). Returns 0, or <0 on damaged data (the picture is
 * still displayable: missing macroblocks are taken from the reference). P/B before any I after a reset return -1.
 * out stays valid until the next-but-one I/P decode, a B picture until the next decode. Reads at most 32 bytes past size. */
int m1v_decode(m1v_t *d, const uint8_t *data, size_t size, m1v_picture *out);
void m1v_reset(m1v_t *d);                           /* after a seek */

/* m1v_decode + yuv_upload in one go, and faster than both: every macroblock goes to the converter while it is still in
 * the cache, and a B picture is never written to main RAM (out->y/cb/cr are NULL then). vram: 32-byte aligned texture of
 * yuv_tex_bytes(); NULL = plain m1v_decode. The texture is complete on return, also when damage was reported (<0), except
 * when out->type is 0 (nothing was decodable: P/B without references or no picture in the data; vram is untouched). */
int m1v_decode_to(m1v_t *d, const uint8_t *data, size_t size, m1v_picture *out, void *vram);

/* yuv.c: picture -> PVR YUV422 texture through the TA's YUV converter. Texture row stride = yuv_tex_stride(w) pixels:
 * w rounded up to a multiple of 32, because the PVR's stride register counts 32 pixels (= w for all recommended sizes). */
int yuv_tex_stride(int w);
size_t yuv_tex_bytes(int w, int h);
void yuv_upload(const m1v_picture *p, void *vram);  /* returns when the converter has taken the data */
/* used by m1v_decode_to: begin, then n (1..4) neighbouring macroblocks at a time in raster order, then end */
void yuv_begin(void *vram, int w, int h);
void yuv_mbs(const uint8_t *y, const uint8_t *cb, const uint8_t *cr, int ystride, int cstride, int n);
void yuv_row_end(void);                             /* after the last macroblock of each row */
void yuv_end(void);
#endif

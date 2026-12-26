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
/* Decode one coded picture (data may begin with sequence/GOP headers). Returns 0, or <0 on damaged data (the picture is
 * still displayable: missing macroblocks are taken from the reference). P/B before any I after a reset return -1.
 * out stays valid until the next-but-one I/P decode, a B picture until the next decode. Reads at most 32 bytes past size. */
int m1v_decode(m1v_t *d, const uint8_t *data, size_t size, m1v_picture *out);
void m1v_reset(m1v_t *d);                           /* after a seek */

/* yuv.c: picture -> PVR YUV422 texture through the TA's YUV converter. Texture row stride = w pixels (stride mode). */
size_t yuv_tex_bytes(int w, int h);
void yuv_upload(const m1v_picture *p, void *vram);  /* returns when the converter has taken the data */
#endif

/* Shared by m1v.c and m1v_sh4.S users. Internal to the decoder. */
#ifndef M1V_PRIV_H
#define M1V_PRIV_H
#include "m1v.h"
/* Coefficient block layout: float, position (r&1)<<5 | (c&1)<<4 | (r>>1)<<2 | (c>>1): four 4x4 matrices split by the
 * parity of the row and column frequency, the shape the even/odd IDCT wants in the FPU's matrix register.
 * `mask` is the OR of the byte offsets (position * 4) of all non-zero coefficients. */
#define POS(r, c) (((r) & 1) << 5 | ((c) & 1) << 4 | ((r) >> 1) << 2 | ((c) >> 1))
#define MASK_BIG 0x28            /* a frequency >= 4 is present in either direction */
#define MASK_BIGC 0x08           /* ... in the horizontal direction */
/* blk is followed by scratch memory for the transform: struct { float blk[64], tmp[IDCT_TMP]; }, 32-byte aligned */
#define IDCT_TMP 80
void m1v_idct_add(float *blk, uint8_t *dst, int stride, uint32_t mask);   /* dst = clamp(dst + idct), blk cleared */
void m1v_idct_put(float *blk, uint8_t *dst, int stride, uint32_t mask);   /* dst = clamp(idct), blk cleared */
#endif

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
#define IDCT_TMP 96
void m1v_idct_add(float *blk, uint8_t *dst, int stride, uint32_t mask);   /* dst = clamp(dst + idct), blk cleared */
void m1v_idct_put(float *blk, uint8_t *dst, int stride, uint32_t mask);   /* dst = clamp(idct), blk cleared */
/* Prediction: two blocks of 8 x (2 * rows2) pixels, dstep/sstep bytes apart (the halves of a luma block, or Cb and Cr).
 * Name: horizontal, vertical half pel, p = put / a = average with dst. */
typedef void m1v_mcfn(uint8_t *dst, int ds, const uint8_t *src, int ss, int rows2, int dstep, int sstep);
extern m1v_mcfn m1v_mc_00p, m1v_mc_10p, m1v_mc_01p, m1v_mc_11p, m1v_mc_00a, m1v_mc_10a, m1v_mc_01a, m1v_mc_11a;
void m1v_copy16(uint8_t *dst, int ds, const uint8_t *src, int ss);        /* 16 x 16, src a multiple of 4 */
#endif

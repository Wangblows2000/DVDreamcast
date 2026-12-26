! void yuv_send_sh4(const uint8_t *y, const uint8_t *cb, const uint8_t *cr, int ystride, int cstride, int n, uint32_t *sq)
! n macroblocks (U 8x8, V 8x8, Y 4 x 8x8) to the YUV converter through the store queues. All sources 8-byte aligned.
! r4 y  r5 cb  r6 cr  r7 ystride, stack: cstride, n, sq
    .little
    .text
    .balign 32
    .global _yuv_send_sh4

! 8 bytes x 4 rows -> one store queue; r0 = store queue + 32 on entry, + 32 on exit
    .macro half src, st
    fmov    @\src,dr0
    add     \st,\src
    fmov    @\src,dr2
    add     \st,\src
    fmov    @\src,dr4
    add     \st,\src
    fmov    @\src,dr6
    add     \st,\src
    fmov    dr6,@-r0
    fmov    dr4,@-r0
    fmov    dr2,@-r0
    fmov    dr0,@-r0
    pref    @r0
    add     #64,r0
    .endm
    .macro block src, st
    half \src, \st
    half \src, \st
    .endm

_yuv_send_sh4:
    mov.l   r8,@-r15
    mov.l   r10,@-r15
    mov.l   @(8,r15),r1        ! cstride
    mov.l   @(12,r15),r2        ! n
    mov.l   @(16,r15),r0
    fschg
    add     #32,r0
    mov     r7,r8
    shll2   r8
    shll    r8                  ! 8 rows of luma
1:  mov     r5,r3
    block   r3, r1
    mov     r6,r3
    block   r3, r1
    mov     r4,r3
    block   r3, r7
    mov     r4,r3
    add     #8,r3
    block   r3, r7
    mov     r4,r3
    add     r8,r3
    mov     r3,r10
    block   r3, r7
    mov     r10,r3
    add     #8,r3
    block   r3, r7
    add     #8,r5
    add     #8,r6
    dt      r2
    bt/s    2f
    add     #16,r4
    bra     1b
    nop
2:
    fschg
    mov.l   @r15+,r10
    rts
    mov.l   @r15+,r8

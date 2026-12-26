/* PVR output: one opaque list (the video quad) and one translucent list in painter's order (everything else). */
#include "player.h"
#include <dc/vblank.h>
#include <dc/video.h>
#include <dc/flashrom.h>

float gfx_hz = 60;
volatile uint32_t gfx_fields;
static semaphore_t vbl = SEM_INITIALIZER(0);
static bool up, can50, hdr_solid;
static float zpos;
static tex fonts[2], icons;
static uint64_t banks;                                 /* used 16-entry palette banks */
static struct { pvr_ptr_t p; int bank; uint32_t when; } dead[96];
static uint32_t spread[1024];                          /* bits of n moved to the even positions */
static float xs = 1;                                   /* horizontal scale, see gfx_init */
static uint8_t *scratch;                               /* 1024 x 512 at 4 bpp */
static uint32_t started = ~0u;                         /* field in which the last render began */
static void ta_lock(void) { gfx_ta_want = true; mutex_lock(&gfx_ta); gfx_ta_want = false; }

static void on_vblank(uint32_t c, void *d) {
    (void)c; (void)d; gfx_fields++;
    if (sem_count(&vbl) < 1) { sem_signal(&vbl); thd_schedule(true); }
}
void gfx_wait_vblank(void) { sem_wait_timed(&vbl, 100); }

static void reap(bool all) {
    for (int i = 0; i < COUNT(dead); i++)
        if (dead[i].p && (all || gfx_fields - dead[i].when > 3)) { pvr_mem_free(dead[i].p); banks &= ~(1ull << dead[i].bank); dead[i].p = NULL; }
}
void tex_free(tex *t) {
    if (!t->vram) return;
    for (int tries = 0;; tries++) {
        for (int i = 0; i < COUNT(dead); i++) if (!dead[i].p) {
            dead[i].p = t->vram; dead[i].bank = t->bank; dead[i].when = gfx_fields; t->vram = NULL; return;
        }
        thd_sleep(20); reap(false);
    }
}

bool tex_load(tex *t, const void *dci, uint32_t size) {
    dci_bitmap b; const uint8_t *s = (const uint8_t *)dci + sizeof b, *end = (const uint8_t *)dci + size;
    memset(t, 0, sizeof *t);
    if (size < sizeof b) return false;
    memcpy(&b, dci, sizeof b);
    if (!b.w || !b.h || b.w > 640 || b.h > 480) return false;
    int tw = 8, th = 8, lm = 3;
    while (tw < b.w) tw *= 2;
    while (th < b.h) th *= 2;
    while ((2 << lm) <= (tw < th ? tw : th)) lm++;     /* log2 of the smaller side: twiddled squares, then linear */
    int min = 1 << lm; uint32_t bytes = tw * th / 2;
    memset(scratch, 0, ALIGN32(bytes));
    for (int y = 0; y < b.h; y++) {
        uint32_t yb = spread[y & (min - 1)] + ((uint32_t)(th > tw ? y >> lm : 0) << (2 * lm));
        for (int x = 0; x < b.w;) {
            if (s >= end) goto stop;                   /* cut short: show what there is */
            int c = *s++, n, i;
            if (!c) break;
            if (c & 0x80) { if (s >= end) goto stop; n = (c & 0x7f) + 8; i = *s++ & 15; } else { n = c >> 4; i = c & 15; }
            if (n > b.w - x) n = b.w - x;
            if (!i || !n) { x += n ? n : 1; continue; }
            for (; n--; x++) {
                uint32_t a = yb + (spread[x & (min - 1)] << 1) + ((uint32_t)(tw > th ? x >> lm : 0) << (2 * lm));
                scratch[a >> 1] |= a & 1 ? i << 4 : i;
            }
        }
    }
stop:
    int bank;
    for (;;) {                                         /* full: wait for textures that were freed in the last fields */
        reap(false);
        for (bank = 0; bank < 64 && banks >> bank & 1; bank++) ;
        if (bank < 64 && (t->vram = pvr_mem_malloc(ALIGN32(bytes)))) break;
        int i = 0; while (i < COUNT(dead) && !dead[i].p) i++;
        if (i == COUNT(dead)) return false;
        thd_sleep(10);
    }
    ta_lock(); pvr_txr_load(scratch, t->vram, ALIGN32(bytes)); mutex_unlock(&gfx_ta);
    banks |= 1ull << bank;
    for (int i = 0; i < 16; i++) pvr_set_pal_entry(bank * 16 + i, i ? b.palette[i] : 0);
    t->w = b.w; t->h = b.h; t->tw = tw; t->th = th; t->bank = bank;
    return true;
}

bool gfx_can50(void) { return can50; }
int gfx_hz_auto(void) {                                /* VGA is always 60; 50 only where the TV standard is PAL */
    return can50 && M.h && (M.h->flags & DCMF_SOURCE_PAL) && flashrom_get_region() == FLASHROM_REGION_EUROPE ? 50 : 60;
}

void gfx_init(bool hz50) {
    static bool once; int8_t cable = vid_check_cable();
    if (!once) {
        for (int i = 0; i < 1024; i++) { uint32_t v = 0; for (int k = 0; k < 10; k++) v |= (uint32_t)(i >> k & 1) << (2 * k); spread[i] = v; }
        scratch = memalign(32, 1024 * 512 / 2);
        vblank_handler_add(on_vblank, NULL); once = true;
    }
    can50 = cable != CT_VGA; hz50 = hz50 && can50;
    vid_set_mode(cable == CT_VGA ? DM_640x480_VGA : hz50 ? DM_640x480_PAL_IL : DM_640x480_NTSC_IL, PM_RGB565);
    /* 50 Hz: 480 of the 576 lines are used (the TA cannot draw more), and a pixel is 12/11 as wide as high. Everything is made
     * narrower by that, so that circles stay round: a border on all sides instead of a picture that is too wide. */
    xs = hz50 ? 11.0f / 12 : 1;
    /* KOS' PAL mode has the vblank interrupt of NTSC (line 260), but its picture ends at line 285: flip after it */
    if (hz50) PVR_SET(PVR_VPOS_IRQ, 21 << 16 | 288);
    gfx_hz = hz50 ? 50.0f : 59.94f;
    pvr_init_params_t p = { .opb_sizes = { PVR_BINSIZE_8, 0, PVR_BINSIZE_32, 0, 0 }, .vertex_buf_size = 160 * 1024,
        .dma_enabled = false, .fsaa_enabled = false, .autosort_disabled = true, .opb_overflow_count = 2 };
    pvr_init(&p);
    pvr_set_pal_format(PVR_PAL_ARGB4444);
    pvr_set_bg_color(0, 0, 0);
    banks = 0; memset(dead, 0, sizeof dead); up = true;
    tex_load(&fonts[0], font0_bmp, font0_size); tex_load(&fonts[1], font1_bmp, font1_size); tex_load(&icons, icons_bmp, icons_size);
}
void gfx_shutdown(void) {
    if (!up) return;
    pvr_wait_ready(); pvr_wait_render_done(); vid_waitvbl();
    reap(true); up = false; pvr_shutdown();
}

bool gfx_begin(void) {
    /* KOS starts a render only when the one before was flipped at a vblank. In the same field gfx_end() would wait for that with
     * gfx_ta held, and the decoder would never get it */
    if (pvr_check_ready() < 0 || gfx_fields == started) return false;
    reap(false);
    ta_lock();
    pvr_scene_begin(); pvr_list_begin(PVR_LIST_OP_POLY); zpos = 1; hdr_solid = false;
    return true;
}
void gfx_overlays(void) { pvr_list_finish(); pvr_list_begin(PVR_LIST_TR_POLY); }
void gfx_end(void) { pvr_list_finish(); pvr_scene_finish(); pvr_wait_ready(); started = gfx_fields; mutex_unlock(&gfx_ta); }   /* ready = the render runs */

static void quad(float x, float y, float w, float h, float u0, float v0, float u1, float v1, uint32_t c0, uint32_t c1) {
    x = 320 + (x - 320) * xs; w *= xs;
    pvr_vertex_t v[4] = {
        { .flags = PVR_CMD_VERTEX, .x = x, .y = y, .u = u0, .v = v0, .argb = c0 },
        { .flags = PVR_CMD_VERTEX, .x = x + w, .y = y, .u = u1, .v = v0, .argb = c0 },
        { .flags = PVR_CMD_VERTEX, .x = x, .y = y + h, .u = u0, .v = v1, .argb = c1 },
        { .flags = PVR_CMD_VERTEX_EOL, .x = x + w, .y = y + h, .u = u1, .v = v1, .argb = c1 } };
    zpos += 0.001f;
    for (int i = 0; i < 4; i++) v[i].z = zpos;
    pvr_prim(v, sizeof v);
}
static void header(pvr_list_t list, uint32_t fmt, int tw, int th, pvr_ptr_t p) {
    pvr_poly_cxt_t c; pvr_poly_hdr_t h;
    pvr_poly_cxt_txr(&c, list, fmt, tw, th, p, PVR_FILTER_BILINEAR);
    c.gen.culling = PVR_CULLING_NONE; c.depth.comparison = PVR_DEPTHCMP_ALWAYS; c.txr.uv_clamp = PVR_UVCLAMP_UV;
    pvr_poly_compile(&h, &c);
    pvr_prim(&h, sizeof h); hdr_solid = false;
}
void gfx_video(pvr_ptr_t t, int w, int h, rectf d) {
    int tw = 8, th = 8;
    while (tw < yuv_tex_stride(w)) tw *= 2;
    while (th < h) th *= 2;
    pvr_txr_set_stride(yuv_tex_stride(w));
    header(PVR_LIST_OP_POLY, PVR_TXRFMT_YUV422 | PVR_TXRFMT_NONTWIDDLED | PVR_TXRFMT_X32_STRIDE, tw, th, t);
    /* scaled pictures: half a texel in, so that the filter does not pick up the memory next to the picture */
    float iu = d.w * xs == w ? 0 : 0.5f, iv = d.h == h ? 0 : 0.5f;
    quad(d.x, d.y, d.w, d.h, iu / tw, iv / th, (w - iu) / tw, (h - iv) / th, 0xffffffff, 0xffffffff);
}
void gfx_grad(float x, float y, float w, float h, uint32_t c0, uint32_t c1) {
    if (!hdr_solid) {
        pvr_poly_cxt_t c; pvr_poly_hdr_t p;
        pvr_poly_cxt_col(&c, PVR_LIST_TR_POLY); c.gen.culling = PVR_CULLING_NONE; c.depth.comparison = PVR_DEPTHCMP_ALWAYS;
        pvr_poly_compile(&p, &c); pvr_prim(&p, sizeof p); hdr_solid = true;
    }
    quad(x, y, w, h, 0, 0, 0, 0, c0, c1);
}
void gfx_rect(float x, float y, float w, float h, uint32_t c) { gfx_grad(x, y, w, h, c, c); }

static void thead(const tex *t) { header(PVR_LIST_TR_POLY, PVR_TXRFMT_PAL4BPP | PVR_TXRFMT_4BPP_PAL(t->bank), t->tw, t->th, t->vram); }
void gfx_tex(const tex *t, float x, float y, float w, float h, uint32_t argb) {
    if (!t->vram) return;
    thead(t); quad(x, y, w, h, 0, 0, (float)t->w / t->tw, (float)t->h / t->th, argb, argb);
}

static const glyph *next_glyph(int font, const char **s) {   /* UTF-8, Latin-1 range; anything else is '?' */
    const uint8_t *p = (const uint8_t *)*s; uint32_t c = *p++;
    if (!c) return NULL;
    if (c >= 0xC0) {
        uint32_t v = c < 0xE0 ? c & 31 : 0x10000;
        while ((*p & 0xC0) == 0x80) v = v << 6 | (*p++ & 63);
        c = v;
    }
    *s = (const char *)p;
    int i = c >= 0x20 && c < 0x7F ? (int)c - 0x20 : c >= 0xA0 && c < 0x100 ? (int)c - 0xA0 + 95 : '?' - 0x20;
    return (font ? font1_g : font0_g) + i;
}
int gfx_textw(int font, const char *s) { int w = 0; const glyph *g; while ((g = next_glyph(font, &s))) w += g->adv; return w; }
int gfx_text(float x, float y, int font, uint32_t argb, const char *s) {
    const tex *t = &fonts[font]; const glyph *g; float x0 = x, h = font ? font1_h : font0_h;
    if (!t->vram || !*s) return 0;
    x = x0 = (int)x; y = (int)y; thead(t);
    while ((g = next_glyph(font, &s))) {
        if (g != (font ? font1_g : font0_g))
            quad(x + g->left, y, g->w, h, (float)g->x / t->tw, (float)g->y / t->th, (float)(g->x + g->w) / t->tw, (g->y + h) / t->th, argb, argb);
        x += g->adv;
    }
    return x - x0;
}
void gfx_text_fit(float x, float y, float w, int font, uint32_t argb, const char *s) {
    char b[128]; size_t n = strlen(s);
    if (n < sizeof b && gfx_textw(font, s) <= w) { gfx_text(x, y, font, argb, s); return; }
    if (n > sizeof b - 4) n = sizeof b - 4;
    do {
        while (n && ((uint8_t)s[n] & 0xC0) == 0x80) n--;      /* whole characters only */
        memcpy(b, s, n); strcpy(b + n, "...");
    } while (gfx_textw(font, b) > w && n--);
    gfx_text(x, y, font, argb, b);
}
void gfx_icon(int i, float x, float y, float size, uint32_t argb) {
    const tex *t = &icons; float u = i % ICONS_PER_ROW * ICON_PITCH, v = i / ICONS_PER_ROW * ICON_CELL;
    if (!t->vram) return;
    thead(t); quad(x, y, size, size, u / t->tw, v / t->th, (u + ICON_CELL) / t->tw, (v + ICON_CELL) / t->th, argb, argb);
}

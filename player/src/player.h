/* DVDreamcast player: shared declarations. Threads: main (UI, audio feed, presentation; one pass per vblank), reader
 * (GD-ROM), decoder (video), logger. Only engine.c shares data between them (one mutex). See docs/PLAYER.md. */
#ifndef PLAYER_H
#define PLAYER_H
#include <kos.h>
#include <dc/pvr.h>
#include "../include/dcfmt.h"
#include "../include/m1v.h"
#include "assets.h"

#define ALIGN32(x) (((x) + 31) & ~31u)
#define CLAMP(v, a, b) ((v) < (a) ? (a) : (v) > (b) ? (b) : (v))
#define COUNT(a) ((int)(sizeof(a) / sizeof((a)[0])))
static inline uint64_t now_ms(void) { return timer_ms_gettime64(); }

/* ---- log.c: stable serial lines, printed by a low-priority thread so that a slow port never disturbs playback ---- */
void log_init(void);
void logf_(const char *fmt, ...) __attribute__((format(printf, 1, 2)));   /* adds "DVDC: " and the newline */
void log_flush(void);

/* ---- disc.c ---- */
enum { D_OK, D_NODISC, D_CHANGED, D_READ, D_FORMAT };      /* results */
typedef struct { char name[14]; uint32_t lba, size; } dfile;
int  disc_mount(void);                                     /* (re)initialise the drive, read the root directory */
const dfile *disc_find(const char *name);
int  disc_read(void *buf, uint32_t lba, uint32_t sectors); /* 32-byte aligned; retries inside; any thread */
int  disc_load(const char *name, void **data, uint32_t *size, uint32_t limit);   /* malloc'd; D_FORMAT = missing/too big */
extern volatile bool disc_cancel;                          /* the reader is to stop: no more retries */
bool disc_poll(void);                                      /* false once the lid was opened or the disc removed */
bool disc_lost(void);
bool disc_present(void);                                   /* a readable disc is in the drive (after a removal) */
const char *disc_strerror(int e);

/* ---- manifest.c ---- */
typedef struct {
    uint8_t *data; const dcm_header *h; const char *str;
    const dcm_title *title; const dcm_part *part; const dcm_chapter *chapter; const dcm_track *audio, *sub;
    const dcm_menu *menu; const dcm_button *button; const dcm_node *node; const uint32_t *target; const dcm_image *image;
} manifest;
extern manifest M;
bool manifest_load(char *err, size_t errsz);               /* reads and checks PROJECT.DCM; replaces M on success */
bool manifest_peek(uint32_t *project_id, int *disc);       /* identify the disc in the drive only */
static inline const char *mstr(uint32_t off) { return M.str + off; }

/* ---- gfx.c ---- */
typedef struct { pvr_ptr_t vram; uint16_t w, h, tw, th; int bank; } tex;   /* 4 bpp paletted */
typedef struct { float x, y, w, h; } rectf;
void gfx_init(bool hz50);
void gfx_shutdown(void);
extern mutex_t gfx_ta;                                    /* yuvrow.c: scene submission against YUV conversion */
extern volatile bool gfx_ta_want;                         /* set while the main thread waits for it: the decoder lets it through */
extern float gfx_hz;                                       /* real field rate */
void gfx_wait_vblank(void);
extern volatile uint32_t gfx_fields;
bool gfx_begin(void);                                      /* false: the previous scene is still being drawn, skip */
void gfx_video(pvr_ptr_t t, int w, int h, rectf d);        /* once, directly after gfx_begin */
void gfx_overlays(void);                                   /* switch to blended drawing, in painter's order */
void gfx_rect(float x, float y, float w, float h, uint32_t argb);
void gfx_grad(float x, float y, float w, float h, uint32_t top, uint32_t bottom);
void gfx_tex(const tex *t, float x, float y, float w, float h, uint32_t argb);
int  gfx_textw(int font, const char *s);
int  gfx_text(float x, float y, int font, uint32_t argb, const char *s);         /* returns width */
void gfx_text_fit(float x, float y, float w, int font, uint32_t argb, const char *s);   /* cut with "..." */
void gfx_icon(int icon, float x, float y, float size, uint32_t argb);
void gfx_end(void);
bool tex_load(tex *t, const void *dci, uint32_t size);     /* dci_bitmap; false = damaged or no memory */
void tex_free(tex *t);                                     /* deferred until the PVR cannot use it any more */
int  gfx_hz_auto(void);                                    /* 50 or 60 for this console, cable and disc */
bool gfx_can50(void);

/* ---- audio.c: two looped 16-bit AICA channels fed from a ring; its position is the master clock ---- */
#define AUD_RING 32768                                     /* samples per channel */
void    aud_init(void);
void    aud_reset(int rate, int64_t pos);                  /* stopped, empty, next sample = pos */
void    aud_rewind(int64_t pos);                           /* rewrite from pos (track change); cross-fades with the old data */
void    aud_put(const int16_t *l, const int16_t *r, int n);/* NULL = silence */
void    aud_gain(int percent);                            /* for samples written from now on; louder ones are clipped */
int64_t aud_end(void);                                     /* next sample to write */
void    aud_start(void);
int64_t aud_pos(void);                                     /* playing sample */
int64_t aud_stop(void);                                    /* short fade out; returns where playback froze */
bool    aud_running(void);
void    ima_block(const uint8_t *b, int ch, int16_t *l, int16_t *r);  /* -> DCV_AUDIO_BLOCK_SAMPLES samples */

/* ---- engine.c ---- */
enum { E_IDLE, E_PREROLL, E_RUN, E_PAUSED, E_SCAN, E_ENDED, E_NEEDDISC, E_ERROR };
void eng_init(void);
void eng_vram(bool have);                                  /* around a video mode change (engine closed) */
bool eng_title(int title, int ms, int audio, int sub, bool paused);
bool eng_menu(int menu);
void eng_close(void);
void eng_frame(void);                                      /* once per vblank, before drawing */
bool eng_draw(bool tv169);                                 /* opaque picture; returns whether one is shown */
void eng_draw_subs(bool tv169);
bool eng_dirty(void);                                      /* something new to draw */
int  eng_state(void);
int  eng_error(char *msg, size_t n);                       /* E_ERROR: D_* code and text */
int  eng_need_disc(void);
int  eng_ms(void);                                         /* title time, or menu stream time since its start */
void eng_seek(int ms);                                     /* keeps the paused state */
void eng_pause(bool on);
void eng_scan(int speed);                                  /* +-2..16; 0 = play from here */
int  eng_scan_speed(void);
void eng_set_audio(int i);
void eng_volume(int percent);                              /* 0..150, heard at once */
void eng_set_sub(int i);                                   /* -1 off */
void eng_stats(void);
rectf pic_map(int aspect, bool tv169, float x, float y, float w, float h);       /* picture space -> screen */

/* ---- vmu.c: the screen of the memory card ---- */
void vmu_show(const char *disc, const char *title, int ms, int dur);       /* dur 0: no time; may be called every frame */

/* ---- save.c: resume positions and settings on a VMU ---- */
typedef struct { uint32_t project_id; uint16_t title, node; uint32_t ms, stamp; int8_t audio, sub; uint8_t pad[2]; } save_pos;
typedef struct { uint8_t tv169, display; int8_t volume; uint8_t pad; } save_set;  /* display: 0 auto, 1 50 Hz, 2 60 Hz; volume: steps of 10 % from 100 % */
extern save_set S;
void save_load(void);
const save_pos *save_find(uint32_t project_id);
void save_put(const save_pos *p);                          /* ms = 0 removes the entry if it is of the same title */
bool save_write(void);                                     /* only writes when something changed; false: no VMU/failed */
#endif

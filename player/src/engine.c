/* Playback engine for one source (a title or a menu background).
 *   reader  : disc -> RAM ring of whole chunks (queue q). Titles run on over the parts of this disc, looping menus run on
 *             over the loop point, so both are seamless; short loops are kept in RAM and never read twice.
 *   decoder : chunks -> VRAM picture slots, each with its presentation time; late B pictures are skipped.
 *   main    : eng_frame() once per vblank: audio feed (IMA -> AICA ring), clock, choice of the picture, subtitles.
 * Time is counted in audio samples (int64). Titles: sample 0 = title time 0. Menus: running on over the loops. The AICA
 * position is the clock, always: without an audio track it plays silence. A seek empties everything (flush) and restarts in
 * PREROLL, where the clock stands still until sound, picture and some reserve are there. */
#include "player.h"
#include <stdlib.h>
#include <math.h>

#define RING_SIZE (6656 * 1024)
#define NQ 64
#define NSLOT 6
#define MAXPART 32
#define SLOT_W 640
#define REST_FREE (1536 * 1024)                        /* full ring: the drive rests until this much is free, */
#define REST_SEC 4                                     /* but never with less than this buffered */
#define SLOT_H 480

typedef struct { char name[24]; uint32_t lba; int part; dcv_header h; dcv_index *idx; } dcv;
typedef struct {
    uint8_t *buf; uint32_t off, len;                    /* len 0: not in the ring (cached menu loop) */
    const dcv *f; const dcv_chunk *c;
    int64_t fbase, t0, t1;                              /* time of frame 0 of the file, of this chunk, of its end */
    bool decoded;
} entry;
enum { S_FREE, S_BUSY, S_READY, S_SHOWN, S_COOL };
typedef struct { pvr_ptr_t vram; int st; int64_t t; int len; uint32_t cooled; uint16_t w, h; uint8_t aspect; } slot;
enum { R_IDLE, R_STREAM, R_SCAN };

static mutex_t mx = MUTEX_INITIALIZER;
static condvar_t cv = COND_INITIALIZER;
/* ---- shared, under mx (single flags are also read without it) ---- */
static uint8_t *ring; static uint32_t ring_wr;
static entry q[NQ]; static unsigned qh, qt;             /* oldest qt */
static slot sl[NSLOT];
static volatile int rmode; static volatile bool rbusy, dbusy, rfull, dreset;
static volatile int rerr; static char rmsg[96];
static bool eos; static int64_t eos_t; static int eos_next; /* title time where the title goes on after eos_t, or -1 */
static volatile bool ready;                             /* rate and start time are known */
static volatile int64_t pub_clk; static volatile bool pub_run;
static volatile int scan_req = -1;                      /* ms wanted; -1: idle */
static bool scan_job; static uint32_t scan_off, scan_len; static const dcv *scan_f; static int scan_last;
/* ---- the source ---- */
static struct { bool title, loop, cached; int idx, aspect, nparts; uint32_t loop_ms, nloaded; dcv *part[MAXPART]; } src;
static int rate = 44100;
static int rp, rk, start_ms; static int64_t rbase;      /* reader: part, next chunk (-1: position first), time of frame 0 */
/* ---- main thread ---- */
static int state, audio, sub, need_disc, scan_speed;
static bool want_pause, pre_init, dirty;
static int64_t clk, start_t; static double sm; static uint32_t sm_field;
static double scan_ms; static uint64_t scan_time, scan_shown, scan_began, stats_at; static int scan_pics;
static uint8_t *work;
static struct { unsigned shown, late, dropped, underruns, n, dn; double av, avmax, dec, decmax; } st;
typedef struct { bool used, forced; uint32_t id, start, end; int track, x, y, w, h; tex t; } subtex;
static subtex subs[6]; static uint32_t subs_sig;

static inline int64_t ftime(const dcv *f, int64_t n) { return n * f->h.fps_den * rate / f->h.fps_num; }
static inline int64_t ms2t(int64_t ms) { return ms * rate / 1000; }

/* =============================================== reader =============================================== */
static int fail(int code, const char *fmt, ...) {
    char m[96]; va_list ap;
    va_start(ap, fmt); vsnprintf(m, sizeof m, fmt, ap); va_end(ap);
    mutex_lock(&mx);
    if (!rerr) { rerr = code; strcpy(rmsg, m); }
    mutex_unlock(&mx);
    return code;
}

static int open_part(int k) {
    if (src.part[k]) return D_OK;
    char name[24]; const dcm_title *t = src.title ? &M.title[src.idx] : NULL;
    if (t) snprintf(name, sizeof name, "T%03d_%02d.DCV", src.idx + 1, M.part[t->first_part + k].part_no);
    else snprintf(name, sizeof name, "M%03d.DCV", (int)M.menu[src.idx].stream);
    const dfile *f = disc_find(name);
    if (!f) return fail(D_FORMAT, "The file %s is missing on this disc.", name);
    uint32_t total = (f->size + 2047) / 2048, n = total < 8 ? total : 8; int e;
    static uint8_t head[8 * 2048] __attribute__((aligned(32)));
    if ((e = disc_read(head, f->lba, n)) != D_OK) return fail(e, "%s: %s", name, disc_strerror(e));
    dcv_header h; memcpy(&h, head, sizeof h);
    uint32_t isz = (h.chunk_count + 1) * sizeof(dcv_index), isec = (isz + 2047) / 2048;
    if (h.magic != DCV_MAGIC || h.ver_major != DCF_VER_MAJOR || !h.width || !h.height || h.width % 16 || h.height % 16 || h.width > SLOT_W ||
        h.height > SLOT_H || !h.fps_num || !h.fps_den || h.fps_num / h.fps_den > 60 || !h.chunk_count || h.chunk_count > 200000 ||
        h.audio_count > DCV_MAX_AUDIO || h.sub_count > DCV_MAX_SUBS || h.audio_rate > 48000 || (h.audio_rate && h.audio_rate < 8000) ||
        h.index_sector + isec > total || h.total_sectors > total || h.data_sector < h.index_sector + isec || h.max_chunk_sectors > DCV_MAX_CHUNK / 2048 ||
        (h.project_id && h.project_id != M.h->project_id))
        return fail(D_FORMAT, "The file %s is damaged.", name);
    dcv *d = calloc(1, sizeof *d); dcv_index *x = memalign(32, isec * 2048);
    if (!d || !x) { free(d); free(x); return fail(D_FORMAT, "%s: not enough memory.", name); }
    if (h.index_sector + isec <= n) memcpy(x, head + h.index_sector * 2048, isec * 2048);
    else if ((e = disc_read(x, f->lba + h.index_sector, isec)) != D_OK) { free(d); free(x); return fail(e, "%s: %s", name, disc_strerror(e)); }
    for (uint32_t i = 0; i < h.chunk_count; i++) {
        uint32_t s = x[i + 1].sector - x[i].sector, fr = x[i + 1].first_frame - x[i].first_frame;
        if (!s || s > DCV_MAX_CHUNK / 2048 || !fr || fr > DCV_MAX_FRAMES || x[i + 1].sector > total || x[i].sector < h.data_sector || (!i && x[0].first_frame)) {
            free(d); free(x); return fail(D_FORMAT, "The index of %s is damaged.", name);
        }
    }
    strcpy(d->name, name); d->lba = f->lba; d->part = k; d->h = h; d->idx = x;
    src.part[k] = d;
    return D_OK;
}

static int find_chunk(const dcv *d, uint32_t frame) {      /* last chunk that begins at or before frame */
    int a = 0, b = d->h.chunk_count - 1;
    while (a < b) { int m = (a + b + 1) / 2; if (d->idx[m].first_frame <= frame) a = m; else b = m - 1; }
    return a;
}
static int ms2chunk(const dcv *d, int ms) {               /* ms from the start of the file; +1/2 ms hides ms rounding */
    return ms <= 0 ? 0 : find_chunk(d, ((int64_t)ms * 2 + 1) * d->h.fps_num / (2000ll * d->h.fps_den));
}
static int ms2part(int ms) {
    const dcm_title *t = &M.title[src.idx]; const dcm_part *p = &M.part[t->first_part]; int k = 0;
    while (k + 1 < (int)t->part_count && k + 1 < MAXPART && ms >= (int)p[k].end_ms) k++;
    return k;
}

static bool in(const dcv_range *r, uint32_t bytes, uint32_t min) { return !(r->off & 3) && r->size >= min && r->off <= bytes && r->size <= bytes - r->off; }
static bool chunk_ok(const dcv *d, int k, const dcv_chunk *c) {
    uint32_t bytes = (d->idx[k + 1].sector - d->idx[k].sector) * 2048, n = d->idx[k + 1].first_frame - d->idx[k].first_frame;
    if (c->magic != DCV_CHUNK_MAGIC || c->sectors * 2048 != bytes || c->frames != n || c->first_frame != d->idx[k].first_frame) return false;
    if (!in(&c->video, bytes, 4) || !in(&c->pictures, bytes, n * sizeof(dcv_picture))) return false;
    const dcv_picture *p = (const dcv_picture *)((const uint8_t *)c + c->pictures.off); uint32_t last = 0;
    for (uint32_t i = 0; i < n; i++) {
        uint32_t o = p[i].off_type & 0xfffffff;
        if (o >= c->video.size || o < last || p[i].display >= n) return false;
        last = o;
    }
    for (int i = 0; i < d->h.audio_count; i++) if (c->audio[i].size) {
        const dcv_audio *a = (const dcv_audio *)((const uint8_t *)c + c->audio[i].off); int bs = d->h.audio_channels[i] == 2 ? 1024 : 512;
        if (!in(&c->audio[i], bytes, sizeof *a) || a->blocks > (c->audio[i].size - sizeof *a) / bs) return false;
    }
    for (int i = 0; i < d->h.sub_count; i++) if (c->subs[i].size) {
        const dcv_subs *s = (const dcv_subs *)((const uint8_t *)c + c->subs[i].off);
        if (!in(&c->subs[i], bytes, sizeof *s) || s->count > (c->subs[i].size - sizeof *s) / sizeof(dcv_sub_event)) return false;
        const dcv_sub_event *e = (const dcv_sub_event *)(s + 1);
        for (uint32_t j = 0; j < s->count; j++) if (e[j].off > bytes || e[j].size > bytes - e[j].off) return false;
    }
    return true;
}
static int read_sectors(const dcv *d, uint8_t *buf, uint32_t sec, uint32_t n) {   /* in pieces, so that a seek need not wait long */
    int m = rmode;
    for (uint32_t i = 0; i < n; i += 32) {
        if (rmode != m) return -1;
        int e = disc_read(buf + i * 2048, d->lba + sec + i, n - i < 32 ? n - i : 32);
        if (e != D_OK) return fail(e, "%s: %s", d->name, disc_strerror(e));
    }
    return rmode == m ? D_OK : -1;
}

static bool ring_room(uint32_t len, uint32_t *off) {       /* mx held */
    unsigned i = qt; while (i != qh && !q[i % NQ].len) i++;
    if (i == qh) { *off = 0; return true; }
    uint32_t rd = q[i % NQ].off;
    if (ring_wr > rd) {
        if (ring_wr + len <= RING_SIZE) { *off = ring_wr; return true; }
        if (len < rd) { *off = 0; return true; }
        return false;
    }
    *off = ring_wr;
    return ring_wr + len < rd;
}
static bool has_room(void) {                               /* mx held: can the next chunk be read? */
    uint32_t off;
    if (qh - qt >= NQ - 2) return false;
    if (rk < 0 || !src.part[rp]) return true;
    if (src.cached) return qh - qt < 4 || q[(qh - 1) % NQ].t1 - pub_clk < 6 * rate;   /* no need to run far ahead */
    const dcv_index *x = src.part[rp]->idx + rk; uint32_t len = (x[1].sector - x[0].sector) * 2048;
    if (rfull && src.title && qh != qt && q[(qh - 1) % NQ].t1 - pub_clk > REST_SEC * rate && (qh - qt > NQ - 12 || !ring_room(len + REST_FREE, &off))) return false;
    return ring_room(len, &off);
}

static void stream_step(void) {
    static int bad;
    dcv *d;
    if (rk < 0) {                                          /* position at start_ms */
        int k = src.title ? ms2part(start_ms) : 0;
        if (open_part(k) != D_OK) return;
        d = src.part[k];
        int r = d->h.audio_rate ? d->h.audio_rate : 44100, off = src.title ? (int)M.part[M.title[src.idx].first_part + k].start_ms : 0;
        mutex_lock(&mx);
        rate = r; rp = k; rbase = ms2t(off); rk = ms2chunk(d, start_ms - off); bad = 0;
        uint32_t data = (d->h.total_sectors - d->h.data_sector) * 2048;
        src.cached = src.loop && data <= RING_SIZE - 64;
        if (src.title) src.aspect = d->h.aspect;
        int64_t e = rbase + ftime(d, d->h.frame_count - 1);
        start_t = ms2t(start_ms); if (start_t > e) start_t = e;
        pub_clk = start_t; ready = true;
        mutex_unlock(&mx);
        return;
    }
    if (open_part(rp) != D_OK) return;
    d = src.part[rp];
    uint32_t sec = d->idx[rk].sector, n = d->idx[rk + 1].sector - sec, off;
    if (src.cached) off = (sec - d->h.data_sector) * 2048;
    else { mutex_lock(&mx); bool ok = ring_room(n * 2048, &off); mutex_unlock(&mx); if (!ok) return; }
    uint8_t *buf = ring + off; bool have = src.cached && (uint32_t)rk < src.nloaded;
    if (!have) {
        if (src.cached && off + n * 2048 > RING_SIZE) { fail(D_FORMAT, "The index of %s is damaged.", d->name); return; }
        for (int t = 0;; t++) {
            if (read_sectors(d, buf, sec, n) != D_OK) return;
            if ((have = chunk_ok(d, rk, (dcv_chunk *)buf)) || t) break;
        }
        if (src.cached && have && (uint32_t)rk == src.nloaded) src.nloaded++;
        if (!have) {
            logf_("error %s: chunk %d is damaged", d->name, rk);
            if (++bad > 4) { fail(D_READ, "%s: %s", d->name, disc_strerror(D_READ)); return; }
        } else bad = 0;
    }
    int64_t t0 = rbase + ftime(d, d->idx[rk].first_frame), t1 = rbase + ftime(d, d->idx[rk + 1].first_frame);
    mutex_lock(&mx);
    if (rmode == R_STREAM) {
        if (have) {
            q[qh % NQ] = (entry){ buf, off, src.cached ? 0 : n * 2048, d, (dcv_chunk *)buf, rbase, t0, t1, false };
            if (!src.cached) ring_wr = off + n * 2048;
            qh++;
        }
        if (++rk == (int)d->h.chunk_count) {               /* end of the file */
            if (src.loop) {
                rk = ms2chunk(d, src.loop_ms);
                rbase = t1 - ftime(d, d->idx[rk].first_frame);
            } else {
                eos_t = t1; eos_next = -1; eos = true;
                if (src.title && rp + 1 < src.nparts) {
                    const dcm_part *p = &M.part[M.title[src.idx].first_part + rp + 1];
                    eos_next = p->start_ms;
                    if (p->disc == M.h->disc_index) {      /* run on if the format allows it, else restart there */
                        mutex_unlock(&mx);
                        int e = open_part(rp + 1);
                        mutex_lock(&mx);
                        const dcv *g = src.part[rp + 1];
                        if (e == D_OK && rmode == R_STREAM && (g->h.audio_rate ? (int)g->h.audio_rate : 44100) == rate) {
                            int64_t b = ms2t(p->start_ms);
                            rbase = llabs(b - t1) < rate / 50 ? t1 : b;
                            rp++; rk = 0; eos = false;
                        }
                    }
                }
            }
        }
        cond_broadcast(&cv);
    }
    mutex_unlock(&mx);
}

static void scan_step(void) {                              /* read the I picture of the chunk at scan_req */
    int ms = scan_req, k = src.title ? ms2part(ms) : 0;
    if (open_part(k) != D_OK) return;
    const dcv *d = src.part[k];
    int c = ms2chunk(d, ms - (src.title ? (int)M.part[M.title[src.idx].first_part + k].start_ms : 0));
    if (c == scan_last - k * 1000000) { scan_req = -1; return; }
    uint32_t sec = d->idx[c].sector, n = d->idx[c + 1].sector - sec, first = n < 32 ? n : 32;
    if (read_sectors(d, ring, sec, first) != D_OK) return;
    const dcv_chunk *ch = (dcv_chunk *)ring; const dcv_picture *p = (dcv_picture *)(ring + ch->pictures.off);
    if (ch->magic == DCV_CHUNK_MAGIC && ch->frames && ch->frames <= DCV_MAX_FRAMES && in(&ch->video, n * 2048, 4) && in(&ch->pictures, first * 2048, ch->frames * 8)) {
        uint32_t a = p[0].off_type & 0xfffffff, b = ch->frames > 1 ? p[1].off_type & 0xfffffff : ch->video.size;
        if (a < b && b <= ch->video.size) {
            uint32_t from = (ch->video.off + a) / 2048, to = (ch->video.off + b + 32 + 2047) / 2048;
            uint32_t voff = ch->video.off + a, len = b - a;
            if (to > n) to = n;
            if (from < first) from = first;
            if (to > from && read_sectors(d, ring + from * 2048, sec + from, to - from) != D_OK) return;
            mutex_lock(&mx);
            if (rmode == R_SCAN) { scan_f = d; scan_off = voff; scan_len = len; scan_job = true; }
            cond_broadcast(&cv);
            while (scan_job && rmode == R_SCAN) cond_wait(&cv, &mx);
            mutex_unlock(&mx);
        }
    }
    scan_last = k * 1000000 + c; scan_req = -1;
}

static void *reader(void *arg) {
    (void)arg; uint64_t polled = 0;
    mutex_lock(&mx);
    for (;;) {
        bool room = rmode == R_STREAM && !eos && !rerr && has_room();
        rfull = rmode == R_STREAM && !room;
        if (room || (rmode == R_SCAN && scan_req >= 0 && !rerr)) {
            int m = rmode; rbusy = true; mutex_unlock(&mx);
            if (m == R_STREAM) stream_step(); else scan_step();
            mutex_lock(&mx); rbusy = false; cond_broadcast(&cv);
            continue;
        }
        cond_wait_timed(&cv, &mx, 300);
        if (now_ms() - polled >= 300) {                    /* idle: watch the lid (other threads wake this one all the time) */
            polled = now_ms(); mutex_unlock(&mx); bool ok = disc_poll(); mutex_lock(&mx);
            if (!ok && !rerr) { rerr = D_CHANGED; strcpy(rmsg, disc_strerror(D_CHANGED)); }
        }
    }
    return NULL;
}

/* =============================================== decoder =============================================== */
static slot *get_slot(int mode) {                          /* waits; NULL when the source is stopped */
    slot *s = NULL;
    mutex_lock(&mx);
    while (rmode == mode && !s) {
        for (int i = 0; i < NSLOT; i++) if (sl[i].st == S_FREE) { s = &sl[i]; s->st = S_BUSY; break; }
        if (!s) cond_wait(&cv, &mx);
    }
    mutex_unlock(&mx);
    return s;
}
static void drop_slot(slot *s) { mutex_lock(&mx); s->st = S_FREE; mutex_unlock(&mx); }
static m1v_t *dec; static int dw, dh;
static void dec_size(const dcv *f) {
    if (!dec || dw != f->h.width || dh != f->h.height) { dw = f->h.width; dh = f->h.height; dec = m1v_init(work, dw, dh); }
    else if (dreset) m1v_reset(dec);
    dreset = false;
}
static void put(slot *s, const dcv *f, int64_t t, int len) {
    mutex_lock(&mx);
    s->t = t; s->len = len; s->w = f->h.width; s->h = f->h.height; s->aspect = f->h.aspect; s->st = S_READY;
    mutex_unlock(&mx);
}
static void decode_chunk(const entry *e, bool more) {
    const dcv_picture *p = (const dcv_picture *)(e->buf + e->c->pictures.off); int n = e->c->frames, len = ftime(e->f, 1);
    dec_size(e->f);
    for (int i = 0; i < n && rmode == R_STREAM; i++) {
        uint32_t o = p[i].off_type & 0xfffffff, o2 = i + 1 < n ? p[i + 1].off_type & 0xfffffff : e->c->video.size; int type = p[i].off_type >> 28;
        int64_t t = e->fbase + ftime(e->f, e->c->first_frame + p[i].display), now = pub_clk;
        bool late = t + len <= now, run = pub_run;
        if (run && now - t > rate * 2 / 5 && more) { st.dropped += n - i; return; }     /* far behind: go on at the next chunk */
        if (late && type == 3) { st.dropped += run; continue; }
        slot *s = late ? NULL : get_slot(R_STREAM);
        if (!late && !s) return;
        m1v_picture pic = { 0 }; uint64_t a = timer_us_gettime64();
        int r = m1v_decode_to(dec, e->buf + e->c->video.off + o, o2 - o, &pic, s ? s->vram : NULL);
        double ms = (timer_us_gettime64() - a) / 1000.0; st.dec += ms; st.dn++; if (ms > st.decmax) st.decmax = ms;
        if (r < 0) logf_("error damaged picture %lu", (unsigned long)(e->c->first_frame + p[i].display));
        if (late) st.dropped += run;
        else if (pic.type) put(s, e->f, t, len);
        else drop_slot(s);
    }
}
static void *decoder(void *arg) {
    (void)arg;
    mutex_lock(&mx);
    for (;;) {
        unsigned i = qt; while (i != qh && q[i % NQ].decoded) i++;
        if (rmode == R_STREAM && i != qh) {
            entry *e = &q[i % NQ]; bool more = i + 1 != qh && q[(i + 1) % NQ].t0 <= pub_clk;
            dbusy = true; mutex_unlock(&mx);
            decode_chunk(e, more);
            mutex_lock(&mx); e->decoded = true; dbusy = false; cond_broadcast(&cv);
        } else if (rmode == R_SCAN && scan_job) {
            dbusy = true; mutex_unlock(&mx);
            slot *s = get_slot(R_SCAN); m1v_picture pic = { 0 };
            if (s) {
                dec_size(scan_f); m1v_reset(dec);
                m1v_decode_to(dec, ring + scan_off, scan_len, &pic, s->vram);
                static int64_t seq;
                if (pic.type) put(s, scan_f, ++seq, 0); else drop_slot(s);
            }
            mutex_lock(&mx); scan_job = false; dbusy = false; cond_broadcast(&cv);
        } else cond_wait(&cv, &mx);
    }
    return NULL;
}

/* =============================================== main thread =============================================== */
static void subs_clear(void) { for (int i = 0; i < COUNT(subs); i++) { tex_free(&subs[i].t); subs[i].used = false; } subs_sig = 0; }

static void flush(void) {                                  /* stop reader and decoder, empty all queues; the shown picture stays */
    mutex_lock(&mx);
    rmode = R_IDLE; disc_cancel = true; cond_broadcast(&cv);
    while (rbusy || dbusy) cond_wait(&cv, &mx);
    disc_cancel = false;
    qh = qt = 0; ring_wr = 0; eos = ready = rfull = scan_job = pub_run = false; rerr = 0; dreset = true; scan_req = -1; src.nloaded = 0; scan_last = -1;
    for (int i = 0; i < NSLOT; i++) { if (sl[i].st != S_SHOWN && sl[i].st != S_COOL) sl[i].st = S_FREE; sl[i].t = -1e15; sl[i].len = 0; }
    mutex_unlock(&mx);
}
static void scan_done(void) {
    if (scan_speed) logf_("scan shown %d in %d ms", scan_pics, (int)(now_ms() - scan_began));
    scan_speed = 0;
}
static void start_at(int ms, bool paused) {
    scan_done();
    if (aud_running()) aud_stop();
    flush(); subs_clear();
    want_pause = paused; pre_init = false;
    if (src.title) {
        int k = ms2part(ms), disc = M.part[M.title[src.idx].first_part + k].disc;
        if (disc != M.h->disc_index) { need_disc = disc; scan_ms = ms; state = E_NEEDDISC; return; }
    }
    state = E_PREROLL; start_ms = ms; rk = -1;
    mutex_lock(&mx); rmode = R_STREAM; cond_broadcast(&cv); mutex_unlock(&mx);
}

void eng_vram(bool have) {
    for (int i = 0; i < NSLOT; i++) {
        if (have) { sl[i].vram = pvr_mem_malloc(SLOT_W * SLOT_H * 2); sl[i].st = S_FREE; }
        else if (sl[i].vram) { pvr_mem_free(sl[i].vram); sl[i].vram = NULL; }
    }
}
void eng_init(void) {
    ring = memalign(32, RING_SIZE + 64); work = memalign(32, m1v_work_size(SLOT_W, SLOT_H));
    if (!ring || !work) { printf("DVDC: error out of memory\n"); arch_exit(); }
    eng_vram(true); aud_init();
    kthread_attr_t a = { .create_detached = true, .stack_size = 16384, .prio = 9, .label = "reader" };
    thd_create_ex(&a, reader, NULL);
    a.stack_size = 32768; a.prio = 12; a.label = "decoder";
    thd_create_ex(&a, decoder, NULL);
}
void eng_close(void) {
    scan_done();
    if (aud_running()) aud_stop();
    flush(); subs_clear();
    for (int i = 0; i < src.nparts; i++) if (src.part[i]) { free(src.part[i]->idx); free(src.part[i]); }
    memset(&src, 0, sizeof src); state = E_IDLE;
}
static void open_common(void) {
    eng_close();
    memset(&st, 0, sizeof st); stats_at = now_ms() + 10000; need_disc = 0;
}
bool eng_title(int title, int ms, int au, int su, bool paused) {
    const dcm_title *t = &M.title[title];
    open_common();
    src.title = true; src.idx = title; src.nparts = t->part_count < MAXPART ? t->part_count : MAXPART; src.aspect = t->aspect;
    audio = au; sub = su;
    start_at(CLAMP(ms, 0, (int)t->duration_ms), paused);
    return true;
}
bool eng_menu(int menu) {                                  /* false: this menu has no stream */
    const dcm_menu *m = &M.menu[menu];
    open_common();
    if (m->stream == DCF_NONE) return false;
    src.idx = menu; src.nparts = 1; src.aspect = m->aspect; src.loop = m->flags & DCM_MENU_LOOP; src.loop_ms = m->loop_ms;
    audio = 0; sub = -1;
    start_at(0, false);
    return true;
}

/* ---- audio feed: writes samples up to `limit` ahead of the clock, at most `blocks` ADPCM blocks per call ---- */
static void pump(int64_t now, int blocks) {
    static int16_t l[DCV_AUDIO_BLOCK_SAMPLES] __attribute__((aligned(32))), r[DCV_AUDIO_BLOCK_SAMPLES] __attribute__((aligned(32)));
    int64_t limit = now + AUD_RING - 1536;
    while (blocks > 0 && aud_end() < limit) {
        int64_t w = aud_end(), to = 0; const entry *e = NULL, *prev = NULL; const uint8_t *data = NULL; int ch = 1, skip = 0;
        mutex_lock(&mx);
        unsigned i = qt; for (; i != qh && q[i % NQ].t0 <= w; i++) { prev = e; e = &q[i % NQ]; }
        if (!e || w >= e->t1) {                            /* no chunk for this time (yet) */
            if (i != qh) to = q[i % NQ].t0;                /* before the first one, or a damaged chunk was left out: silence */
            else if (eos) to = limit;                      /* silence after the end */
        } else {
            to = e->t1;
            for (int pass = 0; pass < 2 && !data; pass++) {   /* a block may reach over from the chunk before */
                const entry *x = pass ? prev : e;
                if (!x || x->fbase != e->fbase || audio < 0 || audio >= x->f->h.audio_count || !x->c->audio[audio].size) continue;
                const dcv_audio *a = (const dcv_audio *)(x->buf + x->c->audio[audio].off); int64_t s = w - x->fbase - a->first_sample;
                if (s < 0) { if (a->blocks && w - s < to) to = w - s; continue; }
                int64_t b = s / DCV_AUDIO_BLOCK_SAMPLES;
                if (b >= a->blocks) continue;
                ch = x->f->h.audio_channels[audio] == 2 ? 2 : 1; skip = s - b * DCV_AUDIO_BLOCK_SAMPLES;
                data = (const uint8_t *)(a + 1) + b * 512 * ch;
                to = w + DCV_AUDIO_BLOCK_SAMPLES - skip;
                /* the last block runs over the end of the file: cut it where the loop or the next part begins */
                if (x == e && to > e->t1 && e->c->first_frame + e->c->frames == e->f->h.frame_count) to = e->t1;
            }
        }
        mutex_unlock(&mx);                                 /* entries are only released by this thread: data stays valid */
        if (to <= w) return;
        if (to > limit && !data) to = limit;
        int n = to - w > DCV_AUDIO_BLOCK_SAMPLES ? DCV_AUDIO_BLOCK_SAMPLES : (int)(to - w);
        if (data) { ima_block(data, ch, l, r); aud_put(l + skip, r + skip, n); blocks--; }
        else { aud_put(NULL, NULL, n); }
    }
}

static void present(double t, bool count) {                /* choose the newest picture due at t */
    slot *best = NULL; bool wake = false;
    mutex_lock(&mx);
    for (int i = 0; i < NSLOT; i++) if (sl[i].st == S_READY && sl[i].t <= t && (!best || sl[i].t > best->t)) best = &sl[i];
    for (int i = 0; i < NSLOT; i++) {
        slot *s = &sl[i];
        if (s->st == S_COOL && gfx_fields - s->cooled >= 2) { s->st = S_FREE; wake = true; }
        if (!best || s == best) continue;
        if (s->st == S_SHOWN) { s->st = S_COOL; s->cooled = gfx_fields; }
        else if (s->st == S_READY && s->t < best->t) { s->st = S_FREE; wake = true; st.dropped += count; }
    }
    if (best) best->st = S_SHOWN;
    if (wake) cond_broadcast(&cv);
    mutex_unlock(&mx);
    if (!best) return;
    dirty = true; scan_pics++;
    if (count) {
        double field = rate / gfx_hz, d = t - field / 2 - best->t, ms = fabs(d) * 1000 / rate;
        st.shown++; st.late += d > field * 1.1; st.av += ms; st.n++; if (ms > st.avmax) st.avmax = ms;
    }
}

static void subs_update(void) {
    if (!src.title || !ready) return;
    const dcm_title *t = &M.title[src.idx]; uint32_t now = eng_ms(), sig = 0; int track = sub; bool loaded = false;
    if (track < 0)                                         /* off: forced events of the track in the language of the sound */
        for (int i = 0; i < (int)t->sub_count && track < 0; i++) {
            const dcm_track *s = &M.sub[t->first_sub + i];
            if ((s->flags & DCM_TRK_FORCED) && audio >= 0 && audio < (int)t->audio_count && !strcmp(s->lang, M.audio[t->first_audio + audio].lang)) track = i;
        }
    for (int i = 0; i < COUNT(subs); i++) if (subs[i].used && (subs[i].end <= now || subs[i].track != track || (sub < 0 && !subs[i].forced))) { tex_free(&subs[i].t); subs[i].used = false; }
    mutex_lock(&mx); unsigned a = qt, b = qh; mutex_unlock(&mx);
    for (; track >= 0 && a != b && !loaded; a++) {
        const entry *e = &q[a % NQ];
        if (e->t1 <= ms2t(now)) continue;
        if (e->t0 > ms2t(now + 700)) break;
        if (track >= e->f->h.sub_count || !e->c->subs[track].size) continue;
        const dcv_subs *s = (const dcv_subs *)(e->buf + e->c->subs[track].off); const dcv_sub_event *v = (const dcv_sub_event *)(s + 1);
        for (uint32_t k = 0; k < s->count && !loaded; k++, v++) {
            int fr = -1, i;
            if (v->end_ms <= now || v->start_ms > now + 700 || (sub < 0 && !(v->flags & DCV_SUB_FORCED))) continue;
            for (i = 0; i < COUNT(subs); i++) {
                if (!subs[i].used) fr = i;
                else if (subs[i].id == v->id && subs[i].start == v->start_ms) break;
            }
            if (i < COUNT(subs) || fr < 0) continue;
            subs[fr] = (subtex){ true, v->flags & DCV_SUB_FORCED, v->id, v->start_ms, v->end_ms, track, v->x, v->y, v->w, v->h, { 0 } };
            if (!tex_load(&subs[fr].t, e->buf + v->off, v->size)) logf_("error subtitle %lu cannot be shown", (unsigned long)v->id);
            loaded = true;                                 /* one per field is enough */
        }
    }
    for (int i = 0; i < COUNT(subs); i++) if (subs[i].used && subs[i].start <= now) sig = sig * 31 + subs[i].id + subs[i].track * 7 + 1;
    if (sig != subs_sig) { subs_sig = sig; dirty = true; }
}
void eng_draw_subs(bool tv169) {
    uint32_t now = eng_ms();
#ifdef DVDC_TEST_SWAP
    static int last = -1; int on = -1;
#endif
    if (state == E_SCAN) return;
    for (int i = 0; i < COUNT(subs); i++) if (subs[i].used && subs[i].start <= now && now < subs[i].end) {
        rectf r = pic_map(src.aspect, tv169, subs[i].x, subs[i].y, subs[i].w, subs[i].h);
        gfx_tex(&subs[i].t, r.x, r.y, r.w, r.h, 0xffffffff);
#ifdef DVDC_TEST_SWAP
        on = subs[i].start;
#endif
    }
#ifdef DVDC_TEST_SWAP                                      /* for tests/run.py: what is on the screen, and the title time when that changed */
    if (on != last && last >= 0) logf_("sub hide %d at %lu", last, (unsigned long)now);
    if (on != last && on >= 0) logf_("sub show %d at %lu", on, (unsigned long)now);
    last = on;
#endif
}

void eng_stats(void) {
    logf_("stats shown %u late %u dropped %u underruns %u av_ms %.1f %.1f dec_ms %.1f %.1f", st.shown, st.late, st.dropped, st.underruns,
          st.n ? st.av / st.n : 0, st.avmax, st.dn ? st.dec / st.dn : 0, st.decmax);
}

static void release(void) {                                /* chunks that are played and decoded */
    bool wake = false;
    mutex_lock(&mx);
    while (qt != qh && q[qt % NQ].decoded && q[qt % NQ].t1 + rate / 8 <= clk) { qt++; wake = true; }
    if (wake) cond_broadcast(&cv);
    mutex_unlock(&mx);
}
static void set_error(void) { if (aud_running()) clk = start_t = aud_stop(); pub_run = false; state = E_ERROR; dirty = true; }

void eng_frame(void) {
    double field = rate / gfx_hz;
    if (rerr == D_CHANGED || rerr == D_NODISC) { if (state != E_ERROR && state != E_IDLE) set_error(); return; }
    switch (state) {
    case E_PREROLL: {
        if (rerr) { set_error(); break; }
        if (!ready) { present(-1e18, false); break; }
        if (!pre_init) { pre_init = true; clk = pub_clk = start_t; aud_reset(rate, start_t); }
        pump(start_t, 12);
        mutex_lock(&mx);
        bool pic = false, alldec = eos; int n = 0; int64_t have = qh != qt ? q[(qh - 1) % NQ].t1 : start_t;
        for (int i = 0; i < NSLOT; i++) {
            if (sl[i].st == S_READY) n++;
            /* the picture on screen may be ahead of the sound by the presentation lead (E_RUN shows 1.5 fields early) */
            double lead = sl[i].st == S_SHOWN ? field * 2 : 0;
            if ((sl[i].st == S_READY || sl[i].st == S_SHOWN) && sl[i].t <= start_t + lead && sl[i].t + sl[i].len > start_t) pic = true;
        }
        for (unsigned i = qt; i != qh; i++) if (!q[i % NQ].decoded) alldec = false;
        bool full = rfull && qh - qt > 1; mutex_unlock(&mx);
        present(start_t + field / 2, false);
        subs_update();
        int need = src.title ? rate * 4 / 5 : rate / 2;
        if ((pic && n >= 3) || n >= 4 || alldec)           /* 4 pictures and none for start_t: it lies in a damaged chunk */
            if ((have - start_t >= need || eos || full) && aud_end() - start_t >= rate / 4) {
                sm = start_t; sm_field = gfx_fields;
                if (want_pause) { state = E_PAUSED; break; }
                aud_start(); state = E_RUN; pub_run = true;
            }
        break; }
    case E_RUN: {
        int64_t raw = aud_pos(); uint32_t f = gfx_fields;
        sm += (f - sm_field) * field; sm_field = f;        /* even cadence: free running, pulled softly to the sound */
        double err = raw - sm; if (fabs(err) > rate / 20) sm = raw; else sm += err / 8;
        clk = raw; pub_clk = raw;
        pump(raw, 4);
        if (eos && raw >= eos_t) {
            clk = eos_t; pub_run = false; aud_stop(); dirty = true;
            if (eos_next >= 0) { start_at(eos_next, false); break; }
            state = E_ENDED; break;
        }
        if (aud_end() - raw < rate / 25) {                 /* starved: stop the clock and fill up again */
            st.underruns++; start_t = aud_stop(); clk = pub_clk = start_t; pub_run = false; pre_init = false; state = E_PREROLL;
            logf_("buffering"); break;
        }
        present(sm + field * 1.5, true);                   /* visible from the next field on, +- half a field */
        subs_update(); release();
        if (now_ms() >= stats_at) { stats_at = now_ms() + 10000; eng_stats(); }
        break; }
    case E_PAUSED: present(start_t + field / 2, false); subs_update(); break;
    case E_SCAN: {
        if (rerr) { set_error(); break; }
        uint64_t t = now_ms(); int dur = src.title ? M.title[src.idx].duration_ms : 0;
        scan_ms += (double)(t - scan_time) * scan_speed; scan_time = t;
        if (scan_ms <= 0) { start_at(0, false); break; }
        if (scan_ms >= dur) { scan_ms = dur; flush(); clk = eos_t = ms2t(dur); scan_done(); state = E_ENDED; break; }
        if (M.part[M.title[src.idx].first_part + ms2part(scan_ms)].disc != M.h->disc_index) { start_at(scan_ms, false); break; }
        if (scan_req < 0 && t - scan_shown >= 190) {
            scan_shown = t; mutex_lock(&mx); scan_req = scan_ms; cond_broadcast(&cv); mutex_unlock(&mx);
        }
        present(1e18, false); dirty = true;
        break; }
    default: present(-1e18, false);
    }
}

bool eng_dirty(void) { bool d = dirty; dirty = false; return d; }
bool eng_draw(bool tv169) {
    slot *s = NULL;
    for (int i = 0; i < NSLOT; i++) if (sl[i].st == S_SHOWN) s = &sl[i];
    if (!s) return false;
    gfx_video(s->vram, s->w, s->h, pic_map(s->aspect, tv169, 0, 0, 640, s->aspect == DCF_ASPECT_16_9 ? 360 : 480));
    return true;
}
rectf pic_map(int aspect, bool tv169, float x, float y, float w, float h) {
    if (aspect == DCF_ASPECT_16_9) {
        if (tv169) return (rectf){ x, y * 4 / 3, w, h * 4 / 3 };
        return (rectf){ x, y + 60, w, h };
    }
    if (tv169) return (rectf){ 80 + x * 0.75f, y, w * 0.75f, h };
    return (rectf){ x, y, w, h };
}
int eng_state(void) { return state; }
int eng_error(char *msg, size_t n) { snprintf(msg, n, "%s", rmsg); return rerr; }
int eng_need_disc(void) { return need_disc; }
int eng_scan_speed(void) { return state == E_SCAN ? scan_speed : 0; }
int eng_ms(void) {
    if (state == E_SCAN || state == E_NEEDDISC) return scan_ms;
    if (state == E_IDLE) return 0;
    if (!ready || (state == E_PREROLL && !pre_init)) return state == E_PREROLL && ready ? start_t * 1000 / rate : start_ms;
    return (clk * 1000 + rate / 2) / rate;
}
void eng_seek(int ms) {
    if (!src.title) return;
    bool p = state == E_PAUSED || (state == E_PREROLL && want_pause);
    ms = CLAMP(ms, 0, (int)M.title[src.idx].duration_ms);
    logf_("seek %d", ms); start_at(ms, p);
}
void eng_pause(bool on) {
    if (on && state == E_RUN) { start_t = clk = pub_clk = aud_stop(); pub_run = false; state = E_PAUSED; }
    else if (!on && state == E_PAUSED) { want_pause = pre_init = false; state = E_PREROLL; }
    else if (state == E_PREROLL) want_pause = on;
    dirty = true;
}
void eng_scan(int speed) {
    if (!src.title || state == E_NEEDDISC || state == E_ERROR || state == E_ENDED) return;
    if (!speed) { if (state == E_SCAN) { int ms = scan_ms; logf_("seek %d", ms); start_at(ms, false); } return; }
    if (state != E_SCAN) {
        int ms = eng_ms();
        if (aud_running()) aud_stop();
        flush(); subs_clear(); scan_ms = ms; scan_time = scan_began = now_ms(); scan_shown = 0; scan_pics = 0; state = E_SCAN;
        mutex_lock(&mx); rmode = R_SCAN; mutex_unlock(&mx);
    }
    scan_speed = speed;
}
static void rewrite_sound(void) {
    if (state == E_RUN) { aud_rewind(aud_pos() + rate / 32); pump(clk, 8); }     /* old sound for 30 ms, then cross-fade */
    else if (state == E_PREROLL) pre_init = false;
}
void eng_set_audio(int i) {
    if (i == audio) return;
    audio = i; rewrite_sound();
}
void eng_volume(int percent) { aud_gain(percent); rewrite_sound(); }
void eng_set_sub(int i) { sub = i; dirty = true; }

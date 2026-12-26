/* DVDreamcast player: start-up, navigation graph, menus, playback controls, control panel, disc changes. One loop pass per
 * vblank: frame() (input, engine) -> logic -> render(). Dialogs are small loops of their own around the same two calls. */
#include "ui.h"
#include <dc/maple/controller.h>
#include <dc/vblank.h>
#include <dc/cdrom.h>
#include <malloc.h>
#include <stdlib.h>
#include <dc/sound/sound.h>

KOS_INIT_FLAGS(INIT_IRQ | INIT_CONTROLLER | INIT_VMU | INIT_NO_DCLOAD);

enum { A_NONE, A_MENU, A_PLAY, A_STOP, A_LIST };                        /* what is going on */
enum { O_NONE, O_BAR, O_LIST, O_GOTO, O_HELP };                         /* control panel */
enum { P_TITLES, P_CHAPTERS, P_AUDIO, P_SUBS, P_TIME, P_REPEAT, P_SHAPE, P_DISPLAY, P_MENU, P_STOP, P_HELP, P_COUNT };
enum { REP_OFF, REP_CHAPTER, REP_TITLE };
#define NO (-1)

static int mode, over, page, sel, top, repeat_mode;
static bool restart, info, need_draw = true;
static struct { char s[96]; int icon; uint64_t until; } toast;
static int hist[16], nhist;                                             /* menu nodes, for the B button */
static int want_audio = -1, want_sub = -1;                              /* DVD stream numbers; -1 default, -2 (sub) off */
typedef struct { int title, ms, node, audio, sub; bool valid; } pos_t_;
static pos_t_ resume;                                                   /* interrupted position (RAM) */
static struct { int title, node, end_ms, audio, sub, chapter, rep_a, rep_b; } P = { .title = NO };
static struct { int node, menu, btn; bool on, shown; uint64_t t0, act_until; int act; tex overlay, sel, action, *normal; } U;

/* =============================================== input =============================================== */
#define B_LT 0x10000
#define B_RT 0x20000
static struct { uint32_t held, down, rep; uint64_t next; } pad;
#define DPAD (CONT_DPAD_UP | CONT_DPAD_DOWN | CONT_DPAD_LEFT | CONT_DPAD_RIGHT)

static void position(pos_t_ *p);
static void remember(const pos_t_ *p, bool write);
static void __attribute__((noreturn)) to_bios(void) {
    pos_t_ p; position(&p);
    if (mode == A_PLAY) remember(&p, false);
    eng_close(); save_write();
    logf_("exit"); log_flush();
    gfx_shutdown(); arch_menu();
}
static void input_poll(void) {
    uint32_t b = 0; maple_device_t *d; uint64_t t = now_ms();
    for (int i = 0; (d = maple_enum_type(i, MAPLE_FUNC_CONTROLLER)); i++) {
        const cont_state_t *c = maple_dev_status(d); if (!c) continue;
        b |= c->buttons & 0xffff;
        int trig = pad.held & B_LT ? 40 : 80; if (c->ltrig > trig) b |= B_LT;
        trig = pad.held & B_RT ? 40 : 80; if (c->rtrig > trig) b |= B_RT;
        if (c->joyy < -80) b |= CONT_DPAD_UP;
        if (c->joyy > 80) b |= CONT_DPAD_DOWN;
        if (c->joyx < -80) b |= CONT_DPAD_LEFT;
        if (c->joyx > 80) b |= CONT_DPAD_RIGHT;
    }
    pad.down = b & ~pad.held; pad.rep = pad.down;
    if (pad.down & DPAD) pad.next = t + 400;
    else if ((b & DPAD) && t >= pad.next) { pad.rep |= b & DPAD; pad.next = t + 90; }
    pad.held = b;
    if (pad.down) need_draw = true;
    if ((b & CONT_RESET_BUTTONS) == CONT_RESET_BUTTONS) to_bios();
}
static void say(int icon, const char *fmt, ...) {
    va_list ap; va_start(ap, fmt); vsnprintf(toast.s, sizeof toast.s, fmt, ap); va_end(ap);
    toast.icon = icon; toast.until = now_ms() + 2500; need_draw = true;
}

/* =============================================== drawing =============================================== */
static void draw_menu(void) {
    const dcm_menu *m = &M.menu[U.menu];
    if (!U.on) return;
    rectf r; const tex *t;
#define PUT(tx, im) do { t = (tx); if (t->vram && (im) != DCF_NONE) { const dcm_image *g = &M.image[im]; \
        r = pic_map(m->aspect, S.tv169, g->x, g->y, g->w, g->h); gfx_tex(t, r.x, r.y, r.w, r.h, 0xffffffff); } } while (0)
    PUT(&U.overlay, m->overlay);
    if (!U.shown || !m->button_count) return;
    const dcm_button *b = &M.button[m->first_button];
    for (int i = 0; i < m->button_count; i++) if (i != U.btn) PUT(&U.normal[i], b[i].img_normal);
    if (U.act_until && U.action.vram) PUT(&U.action, b[U.btn].img_action);
    else if (U.sel.vram) PUT(&U.sel, b[U.btn].img_select);
    else PUT(&U.normal[U.btn], b[U.btn].img_normal);
}
static void (*screen_fn)(void);                                         /* dialog on top of everything */
static void draw_app(void);
static void render(void) {
    bool lively = over || info || screen_fn || toast.until || mode == A_LIST || mode == A_STOP || eng_state() == E_SCAN;
    static uint32_t slow;
    if (eng_dirty()) need_draw = true;
    if (lively && gfx_fields - slow >= 6) need_draw = true;             /* overlays: input redraws at once, else 10 per second */
    if (!need_draw || !gfx_begin()) return;
    need_draw = false; slow = gfx_fields;
    bool pic = (mode == A_PLAY || (mode == A_MENU && M.menu[U.menu].stream != DCF_NONE)) && eng_draw(S.tv169);
    gfx_overlays();
    if (mode == A_LIST || mode == A_STOP || (mode == A_NONE && !pic)) gfx_grad(0, 0, 640, 480, 0xFF0A1830, 0xFF020408);
    if (mode == A_PLAY) eng_draw_subs(S.tv169);
    if (mode == A_MENU) draw_menu();
    if (screen_fn) screen_fn(); else draw_app();
    if (toast.until) { if (now_ms() > toast.until) { toast.until = 0; need_draw = true; } else ui_toast(toast.icon, toast.s); }
    gfx_end();
}
static void frame(void) { gfx_wait_vblank(); input_poll(); eng_frame(); }

/* ---- modal dialogs ---- */
static struct { const char *title, *text; const char *const *opts; int n, sel; } dlg;
static void draw_dlg(void) { ui_message(dlg.title, dlg.text, dlg.opts, dlg.n, dlg.sel); }
static int ask(const char *title, const char *text, const char *const *opts, int n, int timeout) {     /* -1: B or timeout */
    uint64_t end = now_ms() + timeout; int r = -2;
    dlg.title = title; dlg.text = text; dlg.opts = opts; dlg.n = n; dlg.sel = 0; screen_fn = draw_dlg; need_draw = true;
    logf_("ask %s", title);
    while (r == -2) {
        frame();
        if (pad.rep & CONT_DPAD_UP) dlg.sel = (dlg.sel + n - 1) % n;
        if (pad.rep & CONT_DPAD_DOWN) dlg.sel = (dlg.sel + 1) % n;
        if (pad.down & (CONT_A | CONT_START)) r = dlg.sel;
        else if (pad.down & CONT_B) r = -1;
        if (timeout && now_ms() > end) r = -1;
        if (disc_lost()) r = -1;
        render();
    }
    screen_fn = NULL; need_draw = true; pad.down = pad.rep = 0;
    return r;
}
static void message_now(const char *title, const char *text) {          /* shown while the main thread is busy */
    dlg.title = title; dlg.text = text; dlg.n = 0; screen_fn = draw_dlg;
    for (int i = 0; i < 3; i++) { need_draw = true; gfx_wait_vblank(); render(); }
    screen_fn = NULL; need_draw = true;
}

/* =============================================== positions =============================================== */
static void position(pos_t_ *p) {
    *p = (pos_t_){ P.title, eng_ms(), P.node, P.audio, P.sub, mode == A_PLAY && P.title >= 0 };
}
static void remember(const pos_t_ *p, bool write) {
    if (!p->valid) return;
    int dur = M.title[p->title].duration_ms;
    save_pos s = { M.h->project_id, p->title, p->node < 0 ? 0xFFFF : p->node, p->ms > 10000 && p->ms < dur - 15000 ? p->ms : 0, 0, p->audio, p->sub, { 0 } };
    save_put(&s);
    if (write) save_write();
}

/* =============================================== disc changes =============================================== */
/* Wait for disc `need` of this project (0: any disc of it that is acceptable now = the current one). 0 ok, 1 given up,
 * 2 other disc: start over. */
static int wait_disc(int need, bool lost) {
    char title[96], text[256]; uint64_t next = 0; bool seen_open = lost; int bad = 0;
    static const char *const opts[] = { "Cancel" };
    if (!need) need = M.h->disc_index;
    if (M.h->disc_count > 1) snprintf(title, sizeof title, "Insert disc %d", need); else snprintf(title, sizeof title, "Insert the disc");
    snprintf(text, sizeof text, "Please insert %s%s", mstr(M.h->title_str), "");
    if (M.h->disc_count > 1) snprintf(text + strlen(text), sizeof text - strlen(text), " disc %d of %d.", need, M.h->disc_count);
    logf_("insert disc %d", need);
    dlg.title = title; dlg.text = text; dlg.opts = opts; dlg.n = 1; dlg.sel = 0; screen_fn = draw_dlg; need_draw = true;
    for (;;) {
        frame(); render();
        if (pad.down & (CONT_A | CONT_B)) { screen_fn = NULL; need_draw = true; pad.down = pad.rep = 0; return 1; }
        if (now_ms() < next) continue;
        next = now_ms() + 500;
        if (!disc_present()) { if (!seen_open) seen_open = true; bad = 0; need_draw = true; continue; }
        if (!seen_open || bad >= 3) continue;                           /* still the old disc / already judged */
        int e = disc_mount(), idx; uint32_t id;
        if (e != D_OK || !manifest_peek(&id, &idx)) {
            if (e == D_NODISC) continue;                                /* spinning up */
            if (++bad >= 3) { snprintf(text, sizeof text, "%s\nPlease insert disc %d.", disc_strerror(e == D_OK ? D_FORMAT : e), need); need_draw = true; }
            continue;
        }
        eng_close();
        if (id != M.h->project_id) { screen_fn = NULL; return 2; }
        if (idx != need) {
            snprintf(text, sizeof text, "This is disc %d.\nPlease insert disc %d.", idx, need); logf_("wrong disc %d", idx);
            bad = 0; seen_open = false; need_draw = true; continue;
        }
        if (idx != M.h->disc_index) {
            char err[128];
            if (!manifest_load(err, sizeof err)) { snprintf(text, sizeof text, "%s", err); bad = 3; need_draw = true; continue; }
        }
        logf_("disc %d ok", idx);
        screen_fn = NULL; need_draw = true;
        return 0;
    }
}

/* =============================================== menus =============================================== */
static uint8_t *dci; static uint32_t dci_from, dci_to;                  /* loaded range of MENUS.DCI */
static void dci_forget(void) { free(dci); dci = NULL; dci_from = dci_to = 0; }
static void dci_prepare(const dcm_menu *m) {
    const dfile *f = disc_find("MENUS.DCI"); uint32_t a = ~0u, b = 0;
#define SPAN_OF(i) do { if ((i) != DCF_NONE) { const dcm_image *g = &M.image[i]; if (g->off < a) a = g->off; if (g->off + g->size > b) b = g->off + g->size; } } while (0)
    SPAN_OF(m->overlay);
    for (int i = 0; i < m->button_count; i++) { const dcm_button *k = &M.button[m->first_button + i]; SPAN_OF(k->img_normal); SPAN_OF(k->img_select); SPAN_OF(k->img_action); }
    if (!f || a >= b || (dci && a >= dci_from && b <= dci_to)) return;
    if (f->size <= 1536 * 1024) { a = 0; b = f->size; }                 /* usual: everything stays in RAM */
    a &= ~2047u; b = (b + 2047) & ~2047u; dci_forget();
    if (b - a > 2048 * 1024 || !(dci = memalign(32, b - a))) { dci = NULL; logf_("error menu images are too large"); return; }
    for (uint32_t o = a; o < b; o += 131072) {
        uint32_t n = b - o < 131072 ? b - o : 131072;
        if (disc_read(dci + (o - a), f->lba + o / 2048, n / 2048) != D_OK) { dci_forget(); logf_("error MENUS.DCI cannot be read"); return; }
    }
    dci_from = a; dci_to = b;
}
static void img(tex *t, uint32_t i) {
    tex_free(t);
    if (i == DCF_NONE) return;
    const dcm_image *g = &M.image[i];
    if (dci && g->off >= dci_from && g->off + g->size <= dci_to && !tex_load(t, dci + (g->off - dci_from), g->size)) logf_("error menu image %lu", (unsigned long)i);
}
static void menu_leave(void) {
    if (U.menu >= 0 && U.normal) for (int i = 0; i < M.menu[U.menu].button_count; i++) tex_free(&U.normal[i]);
    free(U.normal); U.normal = NULL; tex_free(&U.overlay); tex_free(&U.sel); tex_free(&U.action);
    U.menu = U.node = NO; U.on = U.shown = false; U.act_until = 0;
}
static void menu_select(int b) {
    const dcm_menu *m = &M.menu[U.menu];
    U.btn = b;
    if (m->button_count) img(&U.sel, M.button[m->first_button + b].img_select);
    need_draw = true;
}
static bool go(int node);
static void menu_enter(int node) {
    static uint8_t last_btn[1024]; const dcm_node *n = &M.node[node]; int menu = n->a, b; const dcm_menu *m = &M.menu[menu]; char name[16];
    logf_("node %d menu %d", node, menu);
    snprintf(name, sizeof name, "M%03d.DCV", (int)m->stream);
    if (m->stream != DCF_NONE && M.h->disc_count > 1 && !disc_find(name) && M.h->disc_index != 1) {      /* menus live on disc 1 */
        int r = wait_disc(1, false);
        if (r == 2) { restart = true; return; }
        if (r) { go(NO); return; }
        m = &M.menu[menu]; n = &M.node[node]; dci_forget();
    }
    if (U.menu >= 0 && U.menu < COUNT(last_btn)) last_btn[U.menu] = U.btn;
    b = n->b == 0xFFFFFFFE ? (menu < COUNT(last_btn) ? last_btn[menu] : 0) : (int)n->b;
    if (b < 0 || b >= m->button_count) b = 0;
    menu_leave(); over = O_NONE; info = false;
    eng_close();                                                        /* the reader must not compete for the drive; the picture stays */
    dci_prepare(m);
    U.menu = menu; U.node = node; U.normal = calloc(m->button_count + 1, sizeof(tex));
    img(&U.overlay, m->overlay);
    if (U.normal) for (int i = 0; i < m->button_count; i++) img(&U.normal[i], M.button[m->first_button + i].img_normal);
    eng_menu(menu); mode = A_MENU; P.title = NO; menu_select(b); U.t0 = now_ms();
}
static void follow(uint32_t next) { if (next != DCF_NONE) go(next); else if (M.h->root_node != DCF_NONE && !(U.menu >= 0 && U.node == (int)M.h->root_node)) go(M.h->root_node); else go(NO); }
static void menu_push(int node) {
    if (nhist && hist[nhist - 1] == node) return;
    if (nhist == COUNT(hist)) memmove(hist, hist + 1, sizeof hist - sizeof *hist), nhist--;
    hist[nhist++] = node;
}
static void menu_activate(void) {
    const dcm_menu *m = &M.menu[U.menu];
    logf_("button %d", U.btn);
    img(&U.action, M.button[m->first_button + U.btn].img_action);
    U.act = M.target[M.node[U.node].first_target + U.btn]; U.act_until = now_ms() + (U.action.vram ? 160 : 1); need_draw = true;
}
static void menu_tick(void) {
    const dcm_menu *m = &M.menu[U.menu]; int st = eng_state(); uint64_t t = now_ms();
    if (!U.on) {                                                        /* overlays appear with the first picture */
        if (st == E_PREROLL) return;
        U.on = true; U.t0 = t; need_draw = true;
    }
    if (!U.shown && (st != E_RUN || eng_ms() >= (int)m->button_start_ms)) { U.shown = true; need_draw = true; }
    if (U.act_until) { if (t >= U.act_until) { int to = U.act; U.act_until = 0; menu_push(U.node); go(to); } return; }
    if (m->hold_ms ? t - U.t0 >= m->hold_ms : (st == E_ENDED || st == E_IDLE) && (m->flags & DCM_MENU_END_NEXT)) { follow(M.node[U.node].next); return; }
    if (over) return;
    if (pad.down & CONT_START) { over = O_BAR; page = P_TITLES; return; }
    if ((pad.down & CONT_B) && nhist) { int k = hist[--nhist]; if (k == U.node && nhist) k = hist[--nhist]; if (k != U.node) { go(k); return; } }
    if (!U.shown || !m->button_count) return;
    const dcm_button *b = &M.button[m->first_button + U.btn]; int to = U.btn;
    if (pad.rep & CONT_DPAD_UP) to = b->up; else if (pad.rep & CONT_DPAD_DOWN) to = b->down;
    else if (pad.rep & CONT_DPAD_LEFT) to = b->left; else if (pad.rep & CONT_DPAD_RIGHT) to = b->right;
    if (to != U.btn) { menu_select(to); if (M.button[m->first_button + to].flags & DCM_BTN_AUTO) { menu_activate(); return; } }
    if (pad.down & CONT_A) menu_activate();
}

/* =============================================== titles =============================================== */
static const dcm_title *T(void) { return &M.title[P.title]; }
static int chapters(void) { return T()->chapter_count ? T()->chapter_count : 1; }
static int ch_ms(int c) { return c < (int)T()->chapter_count ? (int)M.chapter[T()->first_chapter + c].start_ms : (int)T()->duration_ms; }
static int ch_at(int ms) { int c = 0; while (c + 1 < (int)T()->chapter_count && ms >= ch_ms(c + 1)) c++; return c; }
static const char *lang(const dcm_track *t) { return t->lang[0] ? t->lang : "-"; }
static const char *tname(const dcm_track *t) { const char *n = mstr(t->name_str); return *n ? n : t->lang[0] ? t->lang : "Unknown language"; }

static void log_tracks(void) {
    if (P.audio >= 0) logf_("audio %d %s", P.audio, lang(&M.audio[T()->first_audio + P.audio])); else logf_("audio off");
    if (P.sub >= 0) logf_("sub %d %s", P.sub, lang(&M.sub[T()->first_sub + P.sub])); else logf_("sub off");
}
static void play(int title, int ms, int node, int au, int su, bool paused) {
    if (title != P.title || mode != A_PLAY) repeat_mode = REP_OFF;
    menu_leave(); if (over && mode != A_PLAY) over = O_NONE;
    mode = A_PLAY; P.title = title; P.node = node; P.chapter = NO; P.audio = au; P.sub = su;
    P.end_ms = T()->duration_ms + 1000;
    if (node >= 0 && M.node[node].type == DCM_NODE_PLAY && M.node[node].a == (uint32_t)title && M.node[node].c != DCF_NONE) P.end_ms = ch_ms(M.node[node].c);
    if (ms >= P.end_ms) P.end_ms = T()->duration_ms + 1000;
    log_tracks(); eng_title(title, ms, au, su, paused); need_draw = true;
}
/* The DVD's stream number if a menu or the viewer chose one, else the default of the title. */
static int pick(int want, int def, uint32_t first, int count, const dcm_track *t) {
    if (want >= 0) for (int i = 0; i < count; i++) if (t[first + i].dvd_stream == want) return i;
    return def;
}
static void play_title(int title, int chapter, int node) {
    const dcm_title *t = &M.title[title];
    int a = pick(want_audio, t->def_audio, t->first_audio, t->audio_count, M.audio);
    int s = want_sub == -2 ? -1 : pick(want_sub, t->def_sub, t->first_sub, t->sub_count, M.sub);
    int ms = chapter > 0 && chapter < (int)t->chapter_count ? (int)M.chapter[t->first_chapter + chapter].start_ms : 0;
    logf_("node %d play title %d chapter %d", node, title, chapter);
    play(title, ms, node, a, s, false);
}
static void title_list(void) {
    menu_leave(); eng_close(); mode = A_LIST; over = O_NONE; info = false; page = P_TITLES; sel = resume.valid ? resume.title : 0; top = 0; P.title = NO; need_draw = true;
    logf_("title list");
}

/* Follow the graph to `node` (NO: the built-in title list). */
static bool go(int node) {
    for (int hop = 0; hop < 32 && node >= 0; hop++) {
        const dcm_node *n = &M.node[node];
        if (n->set_audio >= 0) want_audio = n->set_audio;
        if (n->set_sub != -1) want_sub = n->set_sub;
        switch (n->type) {
        case DCM_NODE_MENU: menu_enter(node); return true;
        case DCM_NODE_PLAY: play_title(n->a, n->b, node); return true;
        case DCM_NODE_RESUME:
            if (resume.valid) {
                const dcm_title *t = &M.title[resume.title];
                int a = want_audio >= 0 ? pick(want_audio, resume.audio, t->first_audio, t->audio_count, M.audio) : resume.audio;
                int s = want_sub == -2 ? -1 : want_sub >= 0 ? pick(want_sub, resume.sub, t->first_sub, t->sub_count, M.sub) : resume.sub;
                logf_("node %d resume title %d", node, resume.title);
                play(resume.title, resume.ms, resume.node, a, s, false); return true;
            }
            node = n->next == DCF_NONE ? (int)M.h->root_node : (int)n->next; break;    /* DCF_NONE becomes -1 = NO */
        default: node = NO;
        }
    }
    title_list();
    return true;
}
static void to_menu(void) {                                             /* the Menu button */
    uint32_t n = DCF_NONE;
    if (mode == A_PLAY) { position(&resume); remember(&resume, false); if (P.node >= 0) n = M.node[P.node].menu; }
    if (n == DCF_NONE) n = M.h->root_node;
    go((int)n);
}
static void stop(void) {
    position(&resume); eng_stats(); eng_close(); mode = A_STOP; over = O_NONE; info = false; need_draw = true;
    logf_("stop %d", resume.ms);
    render(); remember(&resume, true);
}
static void resume_play(void) { play(resume.title, resume.ms, resume.node, resume.audio, resume.sub, false); }

static void finished(void) {
    if (repeat_mode == REP_TITLE) { eng_seek(0); return; }
    eng_stats(); logf_("end");
    pos_t_ p; position(&p); p.ms = 0; remember(&p, false); resume.valid = false;
    int node = P.node;
    follow(node >= 0 ? M.node[node].next : DCF_NONE);
}
static void set_chapter(int c, int d) {                                 /* d < 0: previous */
    if (d < 0 && eng_ms() - ch_ms(c) > 3000) d = 0;
    c += d; if (c < 0) c = 0;
    if (c >= chapters()) { say(IC_NEXT, "This is the last chapter"); return; }
    if (ch_ms(c) >= P.end_ms) P.end_ms = T()->duration_ms + 1000;
    eng_seek(ch_ms(c)); P.chapter = NO; say(d < 0 ? IC_PREV : IC_NEXT, "Chapter %d of %d", c + 1, chapters());
}
static void set_audio(int i) {
    P.audio = i; const dcm_track *t = &M.audio[T()->first_audio + i]; want_audio = t->dvd_stream == 0xFF ? -1 : t->dvd_stream;
    eng_set_audio(i); logf_("audio %d %s", i, lang(t));
    say(IC_AUDIO, "Audio %d/%d: %s", i + 1, (int)T()->audio_count, tname(t));
}
static void set_sub(int i) {
    P.sub = i; eng_set_sub(i);
    if (i < 0) { want_sub = -2; logf_("sub off"); say(IC_SUBS, "Subtitles off"); return; }
    const dcm_track *t = &M.sub[T()->first_sub + i]; want_sub = t->dvd_stream == 0xFF ? -1 : t->dvd_stream;
    logf_("sub %d %s", i, lang(t)); say(IC_SUBS, "Subtitles %d/%d: %s", i + 1, (int)T()->sub_count, tname(t));
}
static void toggle_pause(void) {
    int st = eng_state(); bool on = st == E_RUN || st == E_PREROLL;
    if (st == E_SCAN) { eng_scan(0); return; }
    eng_pause(on); logf_(on ? "pause" : "resume");
}
static void play_tick(void) {
    int st = eng_state(), ms = eng_ms(), c = ch_at(ms);
    if (st == E_NEEDDISC) {
        pos_t_ p; position(&p); remember(&p, true);
        int r = wait_disc(eng_need_disc(), false);
        if (r == 2) restart = true; else if (r) { eng_close(); resume = p; mode = A_STOP; need_draw = true; }
        else { mode = A_PLAY; play(p.title, p.ms, p.node, p.audio, p.sub, false); }
        return;
    }
    if (st == E_ENDED) { finished(); return; }
    if (st == E_RUN) {
        if (c != P.chapter) {
            /* repeat: leaving the chapter by itself goes back; a jump moves the repeated chapter */
            if (repeat_mode == REP_CHAPTER && P.chapter >= 0 && c == P.chapter + 1) { eng_seek(ch_ms(P.chapter)); return; }
            P.chapter = c; logf_("chapter %d", c);
        }
        if (repeat_mode == REP_CHAPTER && c == chapters() - 1 && ms >= (int)T()->duration_ms - 100) { eng_seek(ch_ms(c)); return; }
        if (ms >= P.end_ms) { finished(); return; }
    }
    if (over) return;
    if (pad.down & (CONT_A | CONT_START)) toggle_pause();
    else if (pad.down & CONT_B) stop();
    else if (pad.down & (B_LT | B_RT)) {
        int s = eng_scan_speed(), d = pad.down & B_RT ? 1 : -1;
        s = s * d > 0 ? CLAMP(s * 2, -16, 16) : 2 * d;
        eng_scan(s); logf_("scan %d", s);
    }
    else if (pad.down & CONT_DPAD_LEFT) set_chapter(c, -1);
    else if (pad.down & CONT_DPAD_RIGHT) set_chapter(c, 1);
    else if (pad.down & CONT_DPAD_UP) { over = O_BAR; page = P_CHAPTERS; info = false; }
    else if (pad.down & CONT_DPAD_DOWN) info = !info;
    else if (pad.down & CONT_X) { if (T()->audio_count) set_audio((P.audio + 1) % T()->audio_count); else say(IC_AUDIO, "No sound on this title"); }
    else if (pad.down & CONT_Y) { if (T()->sub_count) set_sub(P.sub + 1 >= (int)T()->sub_count ? -1 : P.sub + 1); else say(IC_SUBS, "No subtitles on this title"); }
}

/* =============================================== video mode =============================================== */
static bool hz50_now;
static bool hz50_want(void) { return S.display == 1 || (S.display == 0 && gfx_hz_auto() == 50); }
static void apply_display(void) {
    bool h = hz50_want() && gfx_can50();
    if (h == hz50_now) return;
    pos_t_ p; position(&p); bool paused = eng_state() == E_PAUSED; int m = mode, node = U.node;
    menu_leave(); eng_close(); eng_vram(false); gfx_shutdown();
    gfx_init(h); hz50_now = h; eng_vram(true); logf_("display %d Hz", h ? 50 : 60);
    if (m == A_PLAY) play(p.title, p.ms, p.node, p.audio, p.sub, paused);
    else if (m == A_MENU) menu_enter(node);
    need_draw = true;
}

/* =============================================== control panel =============================================== */
static const int bar_icon[P_COUNT] = { IC_TITLES, IC_CHAPTERS, IC_AUDIO, IC_SUBS, IC_TIME, IC_REPEAT, IC_SHAPE, IC_DISPLAY, IC_MENU, IC_STOP, IC_HELP };
static const char *const bar_name[P_COUNT] = { "Titles", "Chapters", "Audio", "Subtitles", "Go to time", "Repeat", "TV shape", "Display", "Disc menu", "Stop", "Help" };
static const char *const rep_name[] = { "Off", "Chapter", "Title" }, *const shape_name[] = { "4:3 (standard)", "16:9 (wide screen)" },
    *const disp_name[] = { "Automatic", "50 Hz", "60 Hz" };
static int digits[5], dcur;

static bool p_off(int p) {
    bool pl = mode == A_PLAY;
    switch (p) {
    case P_CHAPTERS: case P_TIME: case P_REPEAT: case P_STOP: return !pl;
    case P_AUDIO: return !pl || !T()->audio_count;
    case P_SUBS: return !pl || !T()->sub_count;
    case P_MENU: return !pl || (M.h->root_node == DCF_NONE && (P.node < 0 || M.node[P.node].menu == DCF_NONE));
    default: return false;
    }
}
static int p_count(void) {
    switch (page) {
    case P_TITLES: return M.h->titles.count;
    case P_CHAPTERS: return chapters();
    case P_AUDIO: return T()->audio_count;
    case P_SUBS: return T()->sub_count + 1;
    case P_SHAPE: return 2;
    default: return 3;
    }
}
static void p_row(int i, row *r) {
    const dcm_track *t;
    switch (page) {
    case P_TITLES:
        snprintf(r->text, sizeof r->text, "%s", mstr(M.title[i].name_str)); snprintf(r->right, sizeof r->right, "%s", ui_time(M.title[i].duration_ms));
        r->mark = i == P.title; r->icon = IC_PLAY; break;
    case P_CHAPTERS: {
        const char *n = i < (int)T()->chapter_count ? mstr(M.chapter[T()->first_chapter + i].name_str) : "";
        if (*n) snprintf(r->text, sizeof r->text, "%s", n); else snprintf(r->text, sizeof r->text, "Chapter %d", i + 1);
        snprintf(r->right, sizeof r->right, "%s", ui_time(i ? ch_ms(i) : 0)); r->mark = i == ch_at(eng_ms()); break; }
    case P_AUDIO:
        t = &M.audio[T()->first_audio + i]; snprintf(r->text, sizeof r->text, "%s", tname(t));
        snprintf(r->right, sizeof r->right, "%s", t->channels == 1 ? "Mono" : "Stereo"); r->mark = i == P.audio; break;
    case P_SUBS:
        if (i) t = &M.sub[T()->first_sub + i - 1], snprintf(r->text, sizeof r->text, "%s", tname(t)); else strcpy(r->text, "Off");
        r->mark = i == P.sub + 1; break;
    case P_REPEAT: strcpy(r->text, rep_name[i]); r->mark = i == repeat_mode; break;
    case P_SHAPE: strcpy(r->text, shape_name[i]); r->mark = i == S.tv169; break;
    case P_DISPLAY: strcpy(r->text, disp_name[i]); r->mark = i == S.display; r->off = i == 1 && !gfx_can50(); break;
    }
}
static const char *p_value(int p) {
    static char b[96];
    switch (p) {
    case P_TITLES: return P.title >= 0 ? mstr(T()->name_str) : "";
    case P_CHAPTERS: if (mode != A_PLAY) return ""; snprintf(b, sizeof b, "%d of %d", ch_at(eng_ms()) + 1, chapters()); return b;
    case P_AUDIO: return mode == A_PLAY && P.audio >= 0 ? tname(&M.audio[T()->first_audio + P.audio]) : "";
    case P_SUBS: return mode != A_PLAY ? "" : P.sub < 0 ? "Off" : tname(&M.sub[T()->first_sub + P.sub]);
    case P_TIME: return mode == A_PLAY ? ui_time(eng_ms()) : "";
    case P_REPEAT: return rep_name[repeat_mode];
    case P_SHAPE: return shape_name[S.tv169];
    case P_DISPLAY: snprintf(b, sizeof b, "%s%s", disp_name[S.display], S.display ? "" : hz50_now ? " (50 Hz)" : " (60 Hz)"); return b;
    default: return "";
    }
}
static int p_current(void) {
    switch (page) {
    case P_TITLES: return P.title < 0 ? 0 : P.title;
    case P_CHAPTERS: return ch_at(eng_ms());
    case P_AUDIO: return P.audio < 0 ? 0 : P.audio;
    case P_SUBS: return P.sub + 1;
    case P_REPEAT: return repeat_mode;
    case P_SHAPE: return S.tv169;
    default: return S.display;
    }
}
static void p_choose(void) {
    static const char *const keep[] = { "Keep this setting", "Go back" };
    switch (page) {
    case P_TITLES: over = O_NONE; if (P.title >= 0) { position(&resume); remember(&resume, false); } play_title(sel, 0, NO); break;
    case P_CHAPTERS: over = O_NONE; set_chapter(sel, 0); break;
    case P_AUDIO: if (sel != P.audio) set_audio(sel); break;
    case P_SUBS: if (sel - 1 != P.sub) set_sub(sel - 1); break;
    case P_REPEAT: repeat_mode = sel; P.chapter = ch_at(eng_ms()); logf_("repeat %d", sel); over = O_BAR; break;
    case P_SHAPE: S.tv169 = sel; logf_("shape %s", sel ? "16:9" : "4:3"); over = O_BAR; break;
    case P_DISPLAY: {
        int old = S.display; bool was = hz50_now;
        if (sel == 1 && !gfx_can50()) { say(IC_DISPLAY, "Not possible with this video cable"); break; }
        S.display = sel; over = O_BAR; apply_display();
        if (was != hz50_now && ask("Display", "Can you see this picture?", keep, 2, 12000)) { S.display = old; apply_display(); }
        over = O_BAR; break; }
    }
}
static bool panel_tick(void) {                                          /* true: the panel used the input */
    if (!over) return false;
    if (over == O_BAR) {
        if (pad.rep & CONT_DPAD_LEFT) page = (page + P_COUNT - 1) % P_COUNT;
        if (pad.rep & CONT_DPAD_RIGHT) page = (page + 1) % P_COUNT;
        if (pad.down & (CONT_B | CONT_START | CONT_DPAD_DOWN)) over = O_NONE;
        else if ((pad.down & (CONT_A | CONT_DPAD_UP)) && !p_off(page)) switch (page) {
            case P_TIME: { int s = eng_ms() / 1000; int d[5] = { s / 3600 % 10, s / 600 % 6, s / 60 % 10, s / 10 % 6, s % 10 }; memcpy(digits, d, sizeof d); dcur = 1; over = O_GOTO; break; }
            case P_MENU: over = O_NONE; to_menu(); break;
            case P_STOP: over = O_NONE; stop(); break;
            case P_HELP: over = O_HELP; break;
            default: sel = p_current(); top = 0; over = O_LIST;
        }
    } else if (over == O_LIST) {
        int n = p_count();
        if (pad.rep & CONT_DPAD_UP) sel = sel ? sel - 1 : n - 1;
        if (pad.rep & CONT_DPAD_DOWN) sel = sel + 1 < n ? sel + 1 : 0;
        if (pad.rep & CONT_DPAD_LEFT) sel = sel > ROWS ? sel - ROWS : 0;
        if (pad.rep & CONT_DPAD_RIGHT) sel = sel + ROWS < n ? sel + ROWS : n - 1;
        if (pad.down & (CONT_A | CONT_START)) p_choose(); else if (pad.down & CONT_B) over = O_BAR;
    } else if (over == O_GOTO) {
        static const int lim[5] = { 10, 6, 10, 6, 10 };
        if (pad.rep & CONT_DPAD_LEFT) dcur = (dcur + 4) % 5;
        if (pad.rep & CONT_DPAD_RIGHT) dcur = (dcur + 1) % 5;
        if (pad.rep & CONT_DPAD_UP) digits[dcur] = (digits[dcur] + 1) % lim[dcur];
        if (pad.rep & CONT_DPAD_DOWN) digits[dcur] = (digits[dcur] + lim[dcur] - 1) % lim[dcur];
        if (pad.down & CONT_B) over = O_BAR;
        if (pad.down & (CONT_A | CONT_START)) {
            int s = digits[0] * 3600 + digits[1] * 600 + digits[2] * 60 + digits[3] * 10 + digits[4];
            if (s * 1000 >= (int)T()->duration_ms) say(IC_TIME, "The title is only %s long", ui_time(T()->duration_ms));
            else { over = O_NONE; if (s * 1000 >= P.end_ms) P.end_ms = T()->duration_ms + 1000; eng_seek(s * 1000); P.chapter = NO; say(IC_TIME, "%s", ui_time(s * 1000)); }
        }
    } else if (pad.down & (CONT_A | CONT_B | CONT_START)) over = O_BAR;
    return true;
}

static void draw_app(void) {
    int st = eng_state(); static uint64_t still; static int last_st; bool off[P_COUNT];
    if (st != last_st) { last_st = st; still = now_ms(); }
    if (mode == A_LIST) {
        static const char *const h[] = { "A", "Play", "B", "Back", NULL }; int p = page; page = P_TITLES;
        ui_list(mstr(M.h->title_str)[0] ? mstr(M.h->title_str) : "Titles", IC_DISC, p_row, M.h->titles.count, sel, &top); page = p;
        ui_hint(408, h); return;
    }
    if (mode == A_STOP) {
        static const char *const h[] = { "A", "Continue", "B", "Title list", NULL }; char b[128];
        gfx_icon(IC_STOP, 296, 130, 48, C_ACCENT);
        gfx_text(320 - gfx_textw(1, "Stopped") / 2, 186, 1, C_TEXT, "Stopped");
        snprintf(b, sizeof b, "%s", mstr(M.title[resume.title].name_str)); int w = gfx_textw(0, b);
        gfx_text_fit(w > 500 ? 70 : 320 - w / 2, 236, 500, 0, C_DIM, b);
        snprintf(b, sizeof b, "%s", ui_time(resume.ms)); gfx_text(320 - gfx_textw(0, b) / 2, 270, 0, C_DIM, b);
        ui_hint(408, h); return;
    }
    if (over) {
        for (int i = 0; i < P_COUNT; i++) off[i] = p_off(i);
        ui_bar(bar_icon, off, bar_name, P_COUNT, page, p_value(page));
        if (over == O_LIST) ui_list(bar_name[page], bar_icon[page], p_row, p_count(), sel, &top);
        else if (over == O_GOTO) ui_goto(digits, dcur, T()->duration_ms);
        else if (over == O_HELP) ui_help();
    } else if (mode == A_PLAY && (info || st == E_SCAN || (st == E_PAUSED && now_ms() - still < 3000))) {
        char l[160], sp[8]; int s = eng_scan_speed(); snprintf(sp, sizeof sp, "x%d", abs(s));
        snprintf(l, sizeof l, "Chapter %d/%d", ch_at(eng_ms()) + 1, chapters());
        if (P.audio >= 0) snprintf(l + strlen(l), sizeof l - strlen(l), "   %s", tname(&M.audio[T()->first_audio + P.audio]));
        if (T()->sub_count) snprintf(l + strlen(l), sizeof l - strlen(l), "   Sub: %s", P.sub < 0 ? "off" : tname(&M.sub[T()->first_sub + P.sub]));
        ui_info(s > 0 ? IC_FF : s < 0 ? IC_REW : st == E_PAUSED ? IC_PAUSE : IC_PLAY, s ? sp : NULL, mstr(T()->name_str), l, eng_ms(), T()->duration_ms);
    }
    if (st == E_PREROLL && now_ms() - still > 1200) gfx_icon(IC_DISC, 536, 44, 40, 0xC0FFFFFF);
}

/* =============================================== main loop =============================================== */
static void playback_error(void) {
    char m[96]; static const char *const o1[] = { "Try again", "Skip 10 seconds", "Title list" }, *const o2[] = { "Try again", "Title list" };
    eng_error(m, sizeof m); logf_("error %s", m);
    pos_t_ p; position(&p); int node = U.node, r; bool pl = mode == A_PLAY;
    r = pl ? ask("Playback problem", m, o1, 3, 0) : ask("Playback problem", m, o2, 2, 0);
    if (disc_lost()) return;
    if (pl && r == 0) play(p.title, p.ms, p.node, p.audio, p.sub, false);
    else if (pl && r == 1) play(p.title, p.ms + 10000, p.node, p.audio, p.sub, false);
    else if (!pl && r == 0) menu_enter(node);
    else { if (pl) resume = p; go(NO); }
}
static void removed(void) {
    pos_t_ p; position(&p); int m = mode, node = U.node; bool paused = eng_state() == E_PAUSED;
    logf_("disc removed");
    eng_close(); if (m == A_PLAY) { remember(&p, true); resume = p; }
    menu_leave(); mode = A_NONE; over = O_NONE; dci_forget();
    int r = wait_disc(0, true);
    if (r == 2) { restart = true; return; }
    if (r == 1) { restart = true; return; }                             /* cancelled: the start screen explains what to do */
    if (m == A_PLAY) play(p.title, p.ms, p.node, p.audio, p.sub, paused);
    else if (m == A_MENU) menu_enter(node);
    else mode = m;
}

static void boot(void) {                                                /* a disc was inserted: load it and start */
    char err[192]; static const char *const again[] = { "Try again" };
    mode = A_NONE; over = O_NONE; info = false; restart = false; nhist = 0; want_audio = want_sub = -1; resume.valid = false; P.title = NO; repeat_mode = REP_OFF;
    dci_forget(); eng_close();
    for (;;) {
        message_now("DVDreamcast", "Reading the disc...");
        int e = disc_mount();
        if (e == D_OK && manifest_load(err, sizeof err)) break;
        if (e != D_OK) snprintf(err, sizeof err, "%s", disc_strerror(e));
        logf_("error %s", err);
        ask(e == D_NODISC || e == D_CHANGED ? "No disc" : "Cannot play this disc", err, again, 1, e == D_NODISC || e == D_CHANGED ? 3000 : 0);
    }
    if (M.h->disc_count > 1) logf_("disc %d of %d", M.h->disc_index, M.h->disc_count);
    apply_display();
    { extern const char dvdc_format_mark[]; logf_("format %s", dvdc_format_mark); } logf_("ready");
    const save_pos *s = save_find(M.h->project_id);
    if (s && s->title < M.h->titles.count && s->ms < M.title[s->title].duration_ms) {
        char q[160]; static const char *const o[] = { "Resume", "Start over" }; const dcm_title *t = &M.title[s->title];
        resume = (pos_t_){ s->title, s->ms, s->node < M.h->nodes.count ? s->node : NO, CLAMP(s->audio, -1, (int)t->audio_count - 1), CLAMP(s->sub, -1, (int)t->sub_count - 1), true };
        if (resume.node >= 0 && M.node[resume.node].type != DCM_NODE_PLAY) resume.node = NO;
        snprintf(q, sizeof q, "%s\nResume from %s?", mstr(t->name_str), ui_time(s->ms));
        int r = ask("Welcome back", q, o, 2, 0);
        if (disc_lost()) return;
        if (r == 0) { resume_play(); return; }
        resume.valid = false;
    }
    go(M.h->nodes.count ? (int)M.h->first_play : NO);
}

static void budget(void) {
    extern uint8_t end[]; struct mallinfo mi = mallinfo();
    logf_("ram program %lu KB, heap %lu KB, free %lu KB; vram free %lu KB; sound ram free %lu KB", (unsigned long)((uintptr_t)end - 0x8c010000) / 1024,
          (unsigned long)mi.uordblks / 1024, (unsigned long)(0x8d000000 - 0x10000 - (uintptr_t)sbrk(0) + mi.fordblks) / 1024,
          (unsigned long)pvr_mem_available() / 1024, (unsigned long)snd_mem_available() / 1024);
}

int main(void) {
    cont_btn_callback(0, CONT_RESET_BUTTONS, NULL);                      /* the exit combination is handled here */
    thd_set_prio(thd_get_current(), 8);
    log_init(); U.menu = U.node = NO;
    gfx_init(false); eng_init();
    message_now("DVDreamcast", "Reading the disc...");
    cdrom_init(); save_load(); budget();
    boot();
    for (;;) {
        frame();
        if (disc_lost()) removed();
        else if (restart) boot();
        else if (eng_state() == E_ERROR) playback_error();
        else {
            if (panel_tick()) pad.down = pad.rep = 0;
            if (mode == A_PLAY) play_tick();
            else if (mode == A_MENU) menu_tick();
            else if (mode == A_STOP) {
                if (pad.down & (CONT_A | CONT_START)) resume_play(); else if (pad.down & CONT_B) title_list();
            } else if (mode == A_LIST) {
                int n = M.h->titles.count;
                if (pad.rep & CONT_DPAD_UP) sel = sel ? sel - 1 : n - 1;
                if (pad.rep & CONT_DPAD_DOWN) sel = sel + 1 < n ? sel + 1 : 0;
                if (pad.rep & CONT_DPAD_LEFT) sel = sel > ROWS ? sel - ROWS : 0;
                if (pad.rep & CONT_DPAD_RIGHT) sel = sel + ROWS < n ? sel + ROWS : n - 1;
                if (pad.down & (CONT_A | CONT_START)) play_title(sel, 0, NO);
                else if (pad.down & CONT_B) { if (resume.valid) { mode = A_STOP; } else if (M.h->root_node != DCF_NONE) go(M.h->root_node); need_draw = true; }
            }
        }
        render();
    }
}

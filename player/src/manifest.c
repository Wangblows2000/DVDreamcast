/* PROJECT.DCM: load and check everything once, so that the rest of the player can index the tables without fear. */
#include "player.h"

/* the converter looks for this text in player.bin to check that player and disc format fit together */
#define STR_(x) #x
#define STR(x) STR_(x)
const char dvdc_format_mark[] __attribute__((used)) = "DVDCFMT " STR(DCF_VER_MAJOR) "." STR(DCF_VER_MINOR);

manifest M;

static uint32_t crc32z(const uint8_t *p, uint32_t n) {
    static uint32_t t[256]; uint32_t c;
    if (!t[1]) for (uint32_t i = 0; i < 256; i++) { c = i; for (int k = 0; k < 8; k++) c = c & 1 ? 0xEDB88320u ^ c >> 1 : c >> 1; t[i] = c; }
    for (c = ~0u; n--;) c = t[(c ^ *p++) & 255] ^ c >> 8;
    return ~c;
}
#define FAIL(...) do { snprintf(err, sz, __VA_ARGS__); return false; } while (0)

static bool check(uint8_t *d, uint32_t size, uint32_t dci, manifest *m, char *err, size_t sz) {
    dcm_header *h = (dcm_header *)d;
    if (size < sizeof *h || h->magic != DCM_MAGIC) FAIL("PROJECT.DCM is not a DVDreamcast manifest.");
    if (h->ver_major != DCF_VER_MAJOR)
        FAIL("This disc uses format %u.%u, but this player only knows %d.x. Rebuild the disc with the current program.", h->ver_major, h->ver_minor, DCF_VER_MAJOR);
    if (h->file_size != size) FAIL("PROJECT.DCM is incomplete (%lu of %lu bytes).", (unsigned long)size, (unsigned long)h->file_size);
    uint32_t want = h->crc32, got; h->crc32 = 0; got = crc32z(d, size); h->crc32 = want;
    if (got != want) FAIL("PROJECT.DCM is damaged (checksum error).");

    memset(m, 0, sizeof *m); m->data = d; m->h = h;
#define TAB(f, dst, type) do { \
        if (h->f.count && (h->f.off % __alignof__(type) || h->f.off > size || h->f.count > (size - h->f.off) / sizeof(type))) \
            FAIL("PROJECT.DCM is damaged (table %s).", #f); \
        m->dst = (const type *)(d + h->f.off); } while (0)
#define SPAN(first, n, total) ((n) <= (total) && (first) <= (total) - (n))
#define NEED(c, what, i) do { if (!(c)) FAIL("PROJECT.DCM is damaged (%s %lu).", what, (unsigned long)(i)); } while (0)
#define STR(s) ((s) < h->strings.count)
    TAB(titles, title, dcm_title); TAB(parts, part, dcm_part); TAB(chapters, chapter, dcm_chapter);
    TAB(audio, audio, dcm_track); TAB(subs, sub, dcm_track); TAB(menus, menu, dcm_menu); TAB(buttons, button, dcm_button);
    TAB(nodes, node, dcm_node); TAB(targets, target, uint32_t); TAB(images, image, dcm_image); TAB(strings, str, char);
    NEED(h->strings.count && !m->str[h->strings.count - 1], "strings", 0);
    NEED(STR(h->title_str), "title string", 0);
    NEED(h->disc_index >= 1 && h->disc_index <= h->disc_count, "disc number", h->disc_index);
    NEED(h->titles.count && h->titles.count < 1000, "number of titles", h->titles.count);
    for (uint32_t i = 0; i < h->titles.count; i++) {
        dcm_title *t = (dcm_title *)&m->title[i];
        NEED(STR(t->name_str) && t->part_count && SPAN(t->first_part, t->part_count, h->parts.count) &&
             SPAN(t->first_chapter, t->chapter_count, h->chapters.count) && t->audio_count <= DCV_MAX_AUDIO && t->sub_count <= DCV_MAX_SUBS &&
             SPAN(t->first_audio, t->audio_count, h->audio.count) && SPAN(t->first_sub, t->sub_count, h->subs.count) &&
             t->aspect <= DCF_ASPECT_16_9 && t->duration_ms < 0x40000000, "title", i);
        if (t->def_audio >= (int)t->audio_count) t->def_audio = t->audio_count ? 0 : -1;
        if (t->def_audio < 0 && t->audio_count) t->def_audio = 0;
        if (t->def_sub >= (int)t->sub_count) t->def_sub = -1;
        for (uint32_t k = 0; k < t->part_count; k++) {
            const dcm_part *p = &m->part[t->first_part + k];
            NEED(p->end_ms > p->start_ms && p->end_ms < 0x40000000 && p->disc >= 1 && p->disc <= h->disc_count && p->part_no < 100 &&
                 (!k ? p->start_ms == 0 : p->start_ms == p[-1].end_ms), "part of title", i);
        }
        for (uint32_t k = 0; k < t->chapter_count; k++) {
            const dcm_chapter *c = &m->chapter[t->first_chapter + k];
            NEED(STR(c->name_str) && (!k || c->start_ms >= c[-1].start_ms), "chapter of title", i);
        }
    }
    for (uint32_t i = 0; i < h->audio.count; i++) NEED(STR(m->audio[i].name_str) && !m->audio[i].lang[3], "audio track", i);
    for (uint32_t i = 0; i < h->subs.count; i++) NEED(STR(m->sub[i].name_str) && !m->sub[i].lang[3], "subtitle track", i);
    for (uint32_t i = 0; i < h->images.count; i++) {
        const dcm_image *g = &m->image[i];
        NEED(g->off <= dci && g->size <= dci - g->off && g->size >= sizeof(dci_bitmap) && g->w > 0 && g->h > 0, "image", i);
    }
#define IMG(x) ((x) == DCF_NONE || (x) < h->images.count)
#define NODE(x) ((x) == DCF_NONE || (x) < h->nodes.count)
    for (uint32_t i = 0; i < h->menus.count; i++) {
        const dcm_menu *u = &m->menu[i];
        NEED(u->button_count <= 255 && SPAN(u->first_button, u->button_count, h->buttons.count) && IMG(u->overlay) && STR(u->name_str) &&
             u->aspect <= DCF_ASPECT_16_9 && (u->stream == DCF_NONE || u->stream < 1000), "menu", i);
        for (uint32_t k = 0; k < u->button_count; k++) {
            dcm_button *b = (dcm_button *)&m->button[u->first_button + k];
            NEED(IMG(b->img_normal) && IMG(b->img_select) && IMG(b->img_action), "button of menu", i);
            if (b->up >= u->button_count) b->up = k;
            if (b->down >= u->button_count) b->down = k;
            if (b->left >= u->button_count) b->left = k;
            if (b->right >= u->button_count) b->right = k;
        }
    }
    for (uint32_t i = 0; i < h->targets.count; i++) NEED(m->target[i] < h->nodes.count, "button target", i);
    NEED(!h->nodes.count || h->first_play < h->nodes.count, "first node", h->first_play);
    NEED(NODE(h->root_node), "root node", h->root_node);
    for (uint32_t i = 0; i < h->nodes.count; i++) {
        const dcm_node *n = &m->node[i];
        NEED(NODE(n->next) && NODE(n->menu), "node", i);
        if (n->type == DCM_NODE_MENU)
            NEED(n->a < h->menus.count && SPAN(n->first_target, m->menu[n->a].button_count, h->targets.count), "menu node", i);
        else if (n->type == DCM_NODE_PLAY) {
            NEED(n->a < h->titles.count, "play node", i);
            uint32_t ch = m->title[n->a].chapter_count; if (!ch) ch = 1;
            NEED(n->b < ch && (n->c == DCF_NONE || (n->c > n->b && n->c <= ch)), "play node", i);
        } else NEED(n->type == DCM_NODE_STOP || n->type == DCM_NODE_RESUME, "node", i);
    }
    return true;
}

bool manifest_load(char *err, size_t sz) {
    void *d; uint32_t size; manifest m;
    if (!disc_find("PROJECT.DCM")) FAIL("PROJECT.DCM is missing. This disc was not made by DVDreamcast.");
    int e = disc_load("PROJECT.DCM", &d, &size, 3 * 1024 * 1024);
    if (e != D_OK) FAIL("PROJECT.DCM: %s", disc_strerror(e));
    const dfile *f = disc_find("MENUS.DCI");
    if (!check(d, size, f ? f->size : 0, &m, err, sz)) { free(d); return false; }
    free(M.data); M = m;
    return true;
}
bool manifest_peek(uint32_t *id, int *disc) {
    static uint8_t sec[2048] __attribute__((aligned(32))); const dcm_header *h = (void *)sec;
    const dfile *f = disc_find("PROJECT.DCM");
    if (!f || disc_read(sec, f->lba, 1) != D_OK || h->magic != DCM_MAGIC || h->ver_major != DCF_VER_MAJOR) return false;
    *id = h->project_id; *disc = h->disc_index;
    return true;
}

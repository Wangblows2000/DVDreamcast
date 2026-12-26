/* DVDREAMC.SYS on the first memory card: the last positions of up to 12 projects and the settings (2 blocks, with icon). */
#include "player.h"
#include <dc/maple.h>
#include <dc/vmufs.h>
#include <dc/vmu_pkg.h>

#define FILE_NAME "DVDREAMC.SYS"
#define NPOS 12
static struct { char magic[4]; uint16_t version, size; uint32_t stamp; save_set set; save_pos pos[NPOS]; } D;
_Static_assert(sizeof D <= 1024 - 128 - 512, "two blocks");
static uint8_t disk[sizeof D];                         /* what is on the card */
save_set S;

static maple_device_t *card(bool with_file) {
    maple_device_t *d;
    for (int i = 0; (d = maple_enum_type(i, MAPLE_FUNC_MEMCARD)); i++) {
        void *b; int n;
        if (!with_file) { if (vmufs_free_blocks(d) >= 2) return d; }
        else if (vmufs_read(d, FILE_NAME, &b, &n) >= 0) { free(b); return d; }
    }
    return NULL;
}
static void fresh(void) { memset(&D, 0, sizeof D); memcpy(D.magic, "DVDC", 4); D.version = 1; D.size = sizeof D; }
void save_load(void) {
    maple_device_t *d = card(true); void *b; int n; vmu_pkg_t p;
    fresh();
    if (d && vmufs_read(d, FILE_NAME, &b, &n) >= 0) {
        if (vmu_pkg_parse(b, n, &p) == 0 && p.data_len == (int)sizeof D && !memcmp(p.data, D.magic, 4)) {
            memcpy(&D, p.data, sizeof D);
            if (D.version != 1 || D.size != sizeof D) fresh();
        }
        free(b);
    }
    memcpy(disk, &D, sizeof D); S = D.set;
    if (S.display > 2) S.display = 0;
    S.volume = CLAMP(S.volume, -10, 5);
}
const save_pos *save_find(uint32_t id) { for (int i = 0; i < NPOS; i++) if (D.pos[i].ms && D.pos[i].project_id == id) return &D.pos[i]; return NULL; }
void save_put(const save_pos *p) {
    int k = 0; save_pos n = *p;                        /* same project, else the oldest entry (free ones have stamp 0) */
    for (int i = 0; i < NPOS; i++) if (D.pos[i].ms && D.pos[i].project_id == p->project_id) { k = i; goto found; }
    if (!p->ms) return;
    for (int i = 1; i < NPOS; i++) if (D.pos[i].stamp < D.pos[k].stamp) k = i;
found:
    n.stamp = D.pos[k].stamp;
    if (!p->ms) { if (D.pos[k].title == p->title) memset(&D.pos[k], 0, sizeof D.pos[k]); }      /* another title's position stays */
    else if (memcmp(&n, &D.pos[k], sizeof n)) { D.pos[k] = n; D.pos[k].stamp = ++D.stamp; }
}
bool save_write(void) {
    D.set = S;
    if (!memcmp(disk, &D, sizeof D)) return true;
    maple_device_t *d = card(true); if (!d) d = card(false);
    if (!d) { logf_("save none"); return false; }
    vmu_pkg_t p = { .desc_short = "DVD player", .desc_long = "Playback positions", .app_id = "DVDreamcast", .icon_cnt = 1,
        .data_len = sizeof D, .icon_data = (uint8_t *)vmu_icon, .data = (const uint8_t *)&D };
    memcpy(p.icon_pal, vmu_icon_pal, sizeof p.icon_pal);
    uint8_t *b = NULL; int n = 0; bool ok = vmu_pkg_build(&p, &b, &n) == 0 && vmufs_write(d, FILE_NAME, b, n, VMUFS_OVERWRITE) == 0;
    free(b);
    if (ok) memcpy(disk, &D, sizeof D);
    logf_("save %s", ok ? "ok" : "failed");
    return ok;
}

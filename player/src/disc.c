/* GD-ROM / CD-R access: finds the ISO9660 volume, keeps the root directory in RAM, reads sectors by DMA with retries. */
#include "player.h"
#include <dc/cdrom.h>
#include <malloc.h>

static dfile *dir; static int ndir;
static volatile bool lost;
volatile bool disc_cancel;
static bool lid(void);
static mutex_t io = MUTEX_INITIALIZER;
#ifdef DVDC_TEST_SWAP                                   /* test build: a second "disc" inside the same image, see tests/ */
volatile uint32_t dvdc_test_disc __attribute__((used)) = 0;     /* 0 normal, 1 lid open, 2 the *.D2 files are the disc */
#endif

static int classify(int e) { return e == ERR_OK ? D_OK : e == ERR_NO_DISC ? D_NODISC : e == ERR_DISC_CHG ? D_CHANGED : D_READ; }

static int read_locked(void *buf, uint32_t lba, uint32_t n) {
    int e = ERR_SYS;
#ifdef DVDC_TEST_SWAP
    if (dvdc_test_disc == 1) return D_CHANGED;
#endif
    for (int t = 0; t < 6; t++) {
        /* DMA; the last tries use PIO, which some worn drives and swapped mechanisms take better */
        e = cdrom_read_sectors_ex(buf, lba + 150, n, t < 4);
        if (e == ERR_OK || e == ERR_DISC_CHG) break;     /* ERR_NO_DISC may also be a drive that spins up: ask it */
        int st = -1; cdrom_get_status(&st, NULL);
        if (st == CD_STATUS_OPEN || st == CD_STATUS_NO_DISC) { e = ERR_NO_DISC; break; }
        if (disc_cancel) break;
        logf_("read retry %d sector %lu", t + 1, (unsigned long)lba);
        if (t >= 2) cdrom_reinit();
        for (int i = 0; i < 3 << t && !disc_cancel; i++) thd_sleep(10);
    }
    return classify(e);
}
int disc_read(void *buf, uint32_t lba, uint32_t n) {
    if (lost) return D_CHANGED;
    mutex_lock(&io); int r = read_locked(buf, lba, n); mutex_unlock(&io);
    if (r == D_NODISC || r == D_CHANGED) lost = true;
    return r;
}

static uint32_t le32(const uint8_t *p) { return p[0] | p[1] << 8 | p[2] << 16 | (uint32_t)p[3] << 24; }

static int mount_locked(void) {
    static uint8_t sec[2048] __attribute__((aligned(32)));
    int st = 0, type = 0, e = D_READ; cd_toc_t toc;
    for (int t = 0; t < 5; t++) {
        if ((e = classify(cdrom_reinit())) == D_OK) break;
        if (e == D_NODISC && lid()) return e;           /* else not ready yet */
        thd_sleep(300);
    }
    if (e != D_OK) return e;
    for (int t = 0; t < 20 && (cdrom_get_status(&st, &type) != ERR_OK || type < 0); t++) thd_sleep(50);
    uint32_t base = 45000;                              /* GD-ROM: the high density area always starts here */
    if (type != CD_GDROM) {
        if ((e = classify(cdrom_read_toc(&toc, false))) != D_OK) return e;
        base = cdrom_locate_data_track(&toc);           /* CD-R: last session */
        if (!base) return D_FORMAT;
        base -= 150;
    }
    for (int i = 16;; i++) {                            /* primary volume descriptor */
        if ((e = read_locked(sec, base + i, 1)) != D_OK) return e;
        if (memcmp(sec + 1, "CD001", 5) || sec[0] == 255 || i > 32) return D_FORMAT;
        if (sec[0] == 1) break;
    }
    uint32_t lba = le32(sec + 156 + 2), len = le32(sec + 156 + 10);
    if (!len || len > 256 * 1024) return D_FORMAT;
    uint32_t n = (len + 2047) / 2048; uint8_t *d = memalign(32, n * 2048);
    if (!d) return D_FORMAT;
    if ((e = read_locked(d, lba, n)) != D_OK) { free(d); return e; }
    free(dir); dir = NULL; ndir = 0;
    for (int pass = 0; pass < 2; pass++) {
        int k = 0;
        for (uint32_t s = 0; s < n; s++) for (uint32_t o = 0; o + 34 < 2048;) {
            const uint8_t *r = d + s * 2048 + o; int rl = r[0], nl = r[32];
            if (rl < 34) break;
            if (o + rl <= 2048 && 33 + nl <= rl && !(r[25] & 2) && nl > 1) {
                if (pass) {
                    dfile *f = dir + k; int i;
                    for (i = 0; i < nl && i < 13 && r[33 + i] != ';'; i++) f->name[i] = toupper(r[33 + i]);
                    if (i && f->name[i - 1] == '.') i--;
                    f->name[i] = 0; f->lba = le32(r + 2); f->size = le32(r + 10);
                }
                k++;
            }
            o += rl;
        }
        if (!pass && !(dir = calloc(k + 1, sizeof *dir))) break;
        ndir = dir ? k : 0;
    }
    free(d);
    return dir ? D_OK : D_FORMAT;
}
int disc_mount(void) {
#ifdef DVDC_TEST_SWAP
    if (dvdc_test_disc == 1) return D_NODISC;
#endif
    mutex_lock(&io); int e = mount_locked(); mutex_unlock(&io);
    if (e == D_OK) lost = false;
    return e;
}
const dfile *disc_find(const char *name) {
#ifdef DVDC_TEST_SWAP
    char alt[16]; snprintf(alt, sizeof alt, "%.*s.D2", (int)(strchr(name, '.') - name), name);
    if (dvdc_test_disc == 2) name = alt;
#endif
    for (int i = 0; i < ndir; i++) if (!strcmp(dir[i].name, name)) return dir + i;
    return NULL;
}
int disc_load(const char *name, void **data, uint32_t *size, uint32_t limit) {
    const dfile *f = disc_find(name); *data = NULL; *size = 0;
    if (!f || !f->size || f->size > limit) return D_FORMAT;
    uint32_t n = (f->size + 2047) / 2048; uint8_t *p = memalign(32, n * 2048);
    if (!p) return D_FORMAT;
    for (uint32_t i = 0; i < n; i += 64) {
        int e = disc_read(p + i * 2048, f->lba + i, n - i < 64 ? n - i : 64);
        if (e != D_OK) { free(p); return e; }
    }
    *data = p; *size = f->size;
    return D_OK;
}
static bool lid(void) {                                 /* true: open or empty */
#ifdef DVDC_TEST_SWAP
    if (dvdc_test_disc == 1) return true;
#endif
    int st = 0;
    return cdrom_get_status(&st, NULL) == ERR_OK && (st == CD_STATUS_OPEN || st == CD_STATUS_NO_DISC);
}
bool disc_poll(void) { if (!lost && lid()) lost = true; return !lost; }
bool disc_lost(void) { return lost; }
bool disc_present(void) { return !lid(); }
const char *disc_strerror(int e) {
    return e == D_NODISC ? "There is no disc in the drive." : e == D_CHANGED ? "The disc was removed." :
        e == D_READ ? "The disc cannot be read. It may be dirty, scratched or badly burned." : "This disc was not made by DVDreamcast, or it is damaged.";
}

/* The screen of the memory card (48x32, 1 bit): disc name, title, time / length, progress bar. */
#include "player.h"
#include <dc/maple.h>
#include <dc/maple/vmu.h>

static uint8_t scr[192] __attribute__((aligned(4))), shown[192] __attribute__((aligned(4)));
/* 5x7 letters by column, bit 0 = top row; ' ' to '~' */
static const uint8_t font[95][5] = {
    {0,0,0,0,0},{0,0,0x5F,0,0},{0,7,0,7,0},{0x14,0x7F,0x14,0x7F,0x14},{0x24,0x2A,0x7F,0x2A,0x12},{0x23,0x13,8,0x64,0x62},{0x36,0x49,0x56,0x20,0x50},{0,8,7,3,0},
    {0,0x1C,0x22,0x41,0},{0,0x41,0x22,0x1C,0},{0x2A,0x1C,0x7F,0x1C,0x2A},{8,8,0x3E,8,8},{0,0x80,0x70,0x30,0},{8,8,8,8,8},{0,0,0x60,0x60,0},{0x20,0x10,8,4,2},
    {0x3E,0x51,0x49,0x45,0x3E},{0,0x42,0x7F,0x40,0},{0x72,0x49,0x49,0x49,0x46},{0x21,0x41,0x49,0x4D,0x33},{0x18,0x14,0x12,0x7F,0x10},{0x27,0x45,0x45,0x45,0x39},
    {0x3C,0x4A,0x49,0x49,0x31},{0x41,0x21,0x11,9,7},{0x36,0x49,0x49,0x49,0x36},{0x46,0x49,0x49,0x29,0x1E},{0,0,0x14,0,0},{0,0x40,0x34,0,0},{0,8,0x14,0x22,0x41},
    {0x14,0x14,0x14,0x14,0x14},{0,0x41,0x22,0x14,8},{2,1,0x59,9,6},{0x3E,0x41,0x5D,0x59,0x4E},{0x7C,0x12,0x11,0x12,0x7C},{0x7F,0x49,0x49,0x49,0x36},{0x3E,0x41,0x41,0x41,0x22},
    {0x7F,0x41,0x41,0x41,0x3E},{0x7F,0x49,0x49,0x49,0x41},{0x7F,9,9,9,1},{0x3E,0x41,0x41,0x51,0x73},{0x7F,8,8,8,0x7F},{0,0x41,0x7F,0x41,0},{0x20,0x40,0x41,0x3F,1},
    {0x7F,8,0x14,0x22,0x41},{0x7F,0x40,0x40,0x40,0x40},{0x7F,2,0x1C,2,0x7F},{0x7F,4,8,0x10,0x7F},{0x3E,0x41,0x41,0x41,0x3E},{0x7F,9,9,9,6},{0x3E,0x41,0x51,0x21,0x5E},
    {0x7F,9,0x19,0x29,0x46},{0x26,0x49,0x49,0x49,0x32},{3,1,0x7F,1,3},{0x3F,0x40,0x40,0x40,0x3F},{0x1F,0x20,0x40,0x20,0x1F},{0x3F,0x40,0x38,0x40,0x3F},{0x63,0x14,8,0x14,0x63},
    {3,4,0x78,4,3},{0x61,0x59,0x49,0x4D,0x43},{0,0x7F,0x41,0x41,0x41},{2,4,8,0x10,0x20},{0,0x41,0x41,0x41,0x7F},{4,2,1,2,4},{0x40,0x40,0x40,0x40,0x40},{0,3,7,8,0},
    {0x20,0x54,0x54,0x78,0x40},{0x7F,0x28,0x44,0x44,0x38},{0x38,0x44,0x44,0x44,0x28},{0x38,0x44,0x44,0x28,0x7F},{0x38,0x54,0x54,0x54,0x18},{0,8,0x7E,9,2},
    {0x18,0xA4,0xA4,0x9C,0x78},{0x7F,8,4,4,0x78},{0,0x44,0x7D,0x40,0},{0x20,0x40,0x40,0x3D,0},{0x7F,0x10,0x28,0x44,0},{0,0x41,0x7F,0x40,0},{0x7C,4,0x78,4,0x78},
    {0x7C,8,4,4,0x78},{0x38,0x44,0x44,0x44,0x38},{0xFC,0x18,0x24,0x24,0x18},{0x18,0x24,0x24,0x18,0xFC},{0x7C,8,4,4,8},{0x48,0x54,0x54,0x54,0x24},{4,4,0x3F,0x44,0x24},
    {0x3C,0x40,0x40,0x20,0x7C},{0x1C,0x20,0x40,0x20,0x1C},{0x3C,0x40,0x30,0x40,0x3C},{0x44,0x28,0x10,0x28,0x44},{0x4C,0x90,0x90,0x90,0x7C},{0x44,0x64,0x54,0x4C,0x44},
    {0,8,0x36,0x41,0},{0,0,0x77,0,0},{0,0x41,0x36,8,0},{2,1,2,4,2} };
/* 3x5 digits, one octal digit per row; hours have a narrower form, else two long times would not fit side by side */
static const uint16_t digit3[10] = { 075557, 026227, 071747, 071717, 055711, 074717, 074757, 071111, 075757, 075717 };
static const uint16_t digit2[10] = { 033333, 031111, 031323, 031313, 022311, 032313, 022333, 031111, 033033, 033311 };

static void dot(int x, int y) { if ((unsigned)x < 48 && (unsigned)y < 32) scr[y * 6 + x / 8] |= 0x80 >> (x & 7); }
static int text(int x, int y, const char *s, bool draw) {              /* UTF-8, Latin-1 letters lose their accents */
    static const char plain[] = "AAAAAAACEEEEIIIIDNOOOOOxOUUUUYPsaaaaaaaceeeeiiiidnooooo/ouuuuypy"; int x0 = x;
    for (; *s; s++) {
        int c = (uint8_t)*s;
        if (c == 0xC2 && s[1]) { s++; c = '\''; } else if (c == 0xC3 && s[1]) c = plain[(uint8_t)*++s & 63];
        if (c < ' ' || c > '~') c = '?';
        const uint8_t *g = font[c - ' ']; int a = 0, b = 4;
        if (c == ' ') { x += 3; continue; }
        while (!g[a]) a++;
        while (!g[b]) b--;
        for (; a <= b; a++, x++) if (draw) for (int k = 0; k < 8; k++) if (g[a] >> k & 1) dot(x, y + k);
        x++;
    }
    return x - x0 - 1;
}
static void scroll(int y, const char *s, uint32_t tick) {              /* centred; too long: stand, move to the end, stand */
    int w = text(0, y, s, false), over = w - 48;
    if (over <= 0) { text((48 - w) / 2, y, s, true); return; }
    int n = (over + 1) / 2, k = tick % (n + 16);
    text(-(k < 8 ? 0 : k < 8 + n ? (k - 8) * 2 : over), y, s, true);
}
static int clock_(int x, int y, int sec, bool hours, bool draw) {
    int h = sec / 3600 % 10, x0 = x;
    int v[5] = { h, sec / 600 % 6, sec / 60 % 10, sec / 10 % 6, sec % 10 };
    for (int i = hours ? 0 : 1; i < 5; i++) {
        int w = i || !h ? 3 : h == 1 ? 1 : 2; uint16_t g = w == 3 ? digit3[v[i]] : w == 2 ? digit2[h] : 011111;
        if (draw) for (int r = 0; r < 5; r++) for (int c = 0; c < w; c++) if (g >> (3 * (4 - r) + w - 1 - c) & 1) dot(x + c, y + r);
        x += w + 1;
        if (i == 0 || i == 2) { if (draw) dot(x, y + 1), dot(x, y + 3); x += 2; }
    }
    return x - x0 - 1;
}
void vmu_show(const char *disc, const char *title, int ms, int dur) {
    static uint64_t next, t0; static char was[64]; static uint8_t seen; uint64_t t = now_ms();
    if (t < next) return;
    next = t + 250;
    if (strncmp(was, title, sizeof was - 1)) { snprintf(was, sizeof was, "%s", title); t0 = t; }
    uint32_t tick = (t - t0) / 250;
    char name[96]; snprintf(name, sizeof name, "%s", disc);
    char *e = strstr(name, " DVDreamcast"); if (e) *e = 0;                /* every disc has it: the room is for the name */
    memset(scr, 0, sizeof scr);
    scroll(0, name, tick); scroll(8, title, tick);
    if (dur > 0) {
        ms = CLAMP(ms, 0, dur);
        int s = ms / 1000, d = dur / 1000; bool h = d >= 3600;
        bool hs = h && (s >= 3600 || d < 7200);                           /* 0:59:00/2:05:00 is a pixel too wide: 59:00/2:05:00 */
        int w = clock_(0, 0, s, hs, false) + clock_(0, 0, d, h, false), slash = w + 5 <= 48 ? 3 : 2, gap = w + 7 <= 48 ? 2 : 1;
        int x = (48 - w - slash - 2 * gap) / 2;
        x += clock_(x, 18, s, hs, true) + gap;
        for (int r = 0; r < 5; r++) dot(x + (slash == 3 ? r == 0 ? 2 : r == 4 ? 0 : 1 : r < 2), 18 + r);
        clock_(x + slash + gap, 18, d, h, true);
        int fill = (int)((int64_t)ms * 44 / dur);
        for (int i = 0; i < 48; i++) dot(i, 25), dot(i, 31);
        for (int i = 25; i < 32; i++) dot(0, i), dot(47, i);
        for (int i = 0; i < fill; i++) for (int k = 27; k < 30; k++) dot(2 + i, k);
    }
    uint8_t here = 0, sent = 0; maple_device_t *dev; bool same = !memcmp(scr, shown, sizeof scr);
    for (int i = 0; i < 8 && (dev = maple_enum_type(i, MAPLE_FUNC_LCD)); i++) {
        int bit = 1 << i; here |= bit;
        if (!(same && seen & bit) && vmu_draw_lcd_rotated(dev, scr) == MAPLE_EOK) sent |= bit; else if (same && seen & bit) sent |= bit;
    }
    if (!same && here) {
#ifdef DVDC_TEST_SWAP
        char line[49]; line[48] = 0;
        logf_("vmu %d / %d", ms, dur);
        for (int y = 0; y < 32; y++) { for (int x = 0; x < 48; x++) line[x] = scr[y * 6 + x / 8] & 0x80 >> (x & 7) ? '#' : '.'; logf_("lcd %s", line); }
#endif
        memcpy(shown, scr, sizeof shown);
    }
    seen = sent;                                                        /* busy with a save: once more at the next turn */
}

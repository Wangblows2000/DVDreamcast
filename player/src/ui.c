#include "ui.h"

const char *ui_time(int ms) {
    static char b[4][32]; static int k; k = (k + 1) & 3; int s = ms / 1000;
    snprintf(b[k], sizeof b[k], "%d:%02d:%02d", s / 3600, s / 60 % 60, s % 60);
    return b[k];
}
static uint32_t mix(uint32_t a, uint32_t b, float f) {
    uint32_t r = 0;
    for (int s = 0; s < 32; s += 8) { int p = a >> s & 255, q = b >> s & 255; r |= (uint32_t)(p + (int)((q - p) * f)) << s; }
    return r;
}
static void rounded(float x, float y, float w, float h, int r, uint32_t c0, uint32_t c1) {      /* whole pixels, colour from top to bottom */
    static const uint8_t in4[] = { 3, 1, 1, 0 }, in6[] = { 4, 3, 2, 1, 1, 0 }, in10[] = { 7, 5, 4, 3, 2, 2, 1, 1, 0, 0 };
    const uint8_t *in = r == 4 ? in4 : r == 6 ? in6 : in10;
    for (int i = 0; i < r; i++) {
        gfx_rect(x + in[i], y + i, w - 2 * in[i], 1, mix(c0, c1, i / h));
        gfx_rect(x + in[i], y + h - 1 - i, w - 2 * in[i], 1, mix(c0, c1, (h - 1 - i) / h));
    }
    gfx_grad(x, y + r, w, h - 2 * r, mix(c0, c1, r / h), mix(c0, c1, (h - r) / h));
}
void ui_box(float x, float y, float w, float h) {
    x = (int)x; y = (int)y; w = (int)w; h = (int)h;
    rounded(x, y, w, h, 10, 0xFF8FA8CC, 0xFF5F7BA6);
    rounded(x + 2, y + 2, w - 4, h - 4, 10, 0xFFFBFCFE, 0xFFD3DEEC);
}
void ui_mark(float x, float y, float w, float h) { rounded((int)x, (int)y, (int)w, (int)h, 6, 0xFFFF9A3C, 0xFFE8640C); }
void ui_back(void) {                                       /* wider than the screen: 50 Hz draws everything narrower */
    gfx_grad(-32, 0, 704, 300, 0xFFE9EEF7, 0xFFC3D0E5); gfx_grad(-32, 300, 704, 180, 0xFFC3D0E5, 0xFF9DB0CF);
}
static int btn_icon(char c, uint32_t *col) {
    *col = c == 'A' ? C_BTN_A : c == 'B' ? C_BTN_B : c == 'X' ? C_BTN_X : c == 'Y' ? C_BTN_Y : C_DIM;
    return c == 'A' ? IC_A : c == 'B' ? IC_B : c == 'X' ? IC_X : c == 'Y' ? IC_Y : c == 'S' ? IC_START : c == 'L' ? IC_L : c == 'R' ? IC_R : IC_DPAD;
}
void ui_hint(float y, const char *const *h) {
    float x = 72;
    for (; h[0]; h += 2) {
        for (const char *p = h[0]; *p; p++, x += 26) { uint32_t c; int i = btn_icon(*p, &c); gfx_icon(i, x, y + 2, 24, c); }
        x += 4 + gfx_text(x + 4, y, 0, C_TEXT, h[1]) + 24;
    }
}
static void slider(float x, float y, float w, float h, float f, bool on_mark) {
    int r = h >= 8 ? 4 : 0; float fw = (int)(w * f); uint32_t a = on_mark ? 0xFFFFFFFF : 0xFFFF9A3C, b = on_mark ? 0xFFFFE9D6 : 0xFFE8640C;
    if (on_mark) rounded(x, y, w, h, r, 0xFFB04A08, 0xFFC45810); else rounded(x, y, w, h, r, 0xFF8FA3C0, 0xFFB4C3D8);
    if (fw >= 8) rounded(x, y, fw, h, r, a, b);
}

/* Compact on purpose: the film or the disc menu stays visible around the panels. */
void ui_list(const char *head, int icon, row_fn fn, int n, int sel, int *top) {
    float x = 56, w = 440, y = 40;
    int rows = n < ROWS ? n : ROWS;
    if (sel >= n) sel = n - 1;
    if (sel < *top) *top = sel;
    if (sel >= *top + rows) *top = sel - rows + 1;
    ui_box(x, y, w, 38 + rows * 28 + 8);
    gfx_icon(icon, x + 11, y + 8, 24, C_ACCENT);
    gfx_text_fit(x + 44, y + 6, w - 130, 0, C_TEXT, head);
    if (n > ROWS) { char b[16]; snprintf(b, sizeof b, "%d/%d", sel + 1, n); gfx_text(x + w - 28 - gfx_textw(0, b), y + 6, 0, C_DIM, b); }
    y += 38;
    for (int k = 0; k < rows; k++, y += 28) {
        row r = { .icon = -1, .level = -1 }; int i = *top + k; float tx = x + 40;
        fn(i, &r);
        if (i == sel) ui_mark(x + 7, y, w - 14, 28);
        uint32_t c = i == sel ? r.off ? 0xFFFFD9B8 : C_SEL : r.off ? C_OFF : C_TEXT; int rw = r.right[0] ? gfx_textw(0, r.right) + 16 : 0;
        if (r.mark) gfx_icon(IC_CHECK, x + 13, y + 3, 22, c); else if (r.icon >= 0) gfx_icon(r.icon, x + 13, y + 3, 22, c);
        if (r.level >= 0) {                              /* 0..150 %, with a notch at 100 % */
            float lx = tx + gfx_textw(0, r.text) + 14, lw = (int)(x + w - 72 - lx);
            gfx_text(tx, y, 0, c, r.text); slider(lx, y + 10, lw, 8, r.level / 150.0f, i == sel);
            gfx_rect((int)(lx + lw * 2 / 3) - 1, y + 6, 2, 16, c);
        } else gfx_text_fit(tx, y, x + w - 16 - rw - tx, 0, c, r.text);
        if (rw) gfx_text(x + w - rw, y, 0, i == sel ? C_SEL : C_DIM, r.right);
    }
    if (*top) gfx_icon(IC_UP, x + w - 24, 46, 12, C_TEXT);
    if (*top + rows < n) gfx_icon(IC_DOWN, x + w - 24, 60, 12, C_TEXT);
}

void ui_bar(const int *icons, const bool *off, const char *const *names, int n, int sel, const char *value) {
    float w = 440, x = 100, y = 372, step = 38, x0 = x + (w - step * n) / 2; char b[128];
    ui_box(x, y, w, 68);
    for (int i = 0; i < n; i++) {
        if (i == sel) ui_mark(x0 + i * step + 2, y + 6, step - 4, 32);
        gfx_icon(icons[i], x0 + i * step + 6, y + 9, 26, i == sel ? off[i] ? 0xFFFFD9B8 : C_SEL : off[i] ? C_OFF : C_TEXT);
    }
    if (value && *value) snprintf(b, sizeof b, "%s: %s", names[sel], value); else snprintf(b, sizeof b, "%s", names[sel]);
    gfx_text_fit(x + 14, y + 38, w - 28, 0, off[sel] ? C_OFF : C_TEXT, b);
}

void ui_info(int icon, const char *speed, const char *title, const char *line, int ms, int dur) {
    float x = 72, w = 496, y = 368; const char *t = ui_time(ms), *d = ui_time(dur); char b[40];
    ui_box(x, y, w, 72);
    gfx_icon(icon, x + 11, y + 7, 22, C_ACCENT);
    float tx = x + 40; if (speed) tx += gfx_text(tx, y + 4, 0, C_TEXT, speed) + 12;
    snprintf(b, sizeof b, "%s / %s", t, d); int bw = gfx_textw(0, b);
    gfx_text(x + w - 13 - bw, y + 4, 0, C_TEXT, b);
    gfx_text_fit(tx, y + 4, x + w - 26 - bw - tx, 0, C_DIM, title);
    float f = dur > 0 ? CLAMP((float)ms / dur, 0, 1) : 0, sw = w - 26, k = CLAMP((int)(sw * f) - 4, 0, sw - 8);
    slider(x + 13, y + 33, sw, 8, f, false);
    rounded(x + 13 + k, y + 30, 8, 14, 4, 0xFFFFFFFF, 0xFFDDE5F0); gfx_rect(x + 16 + k, y + 33, 2, 8, C_TEXT);
    gfx_text_fit(x + 13, y + 43, w - 26, 0, C_TEXT, line);
}
void ui_toast(int icon, const char *s) {
    float w = gfx_textw(0, s) + 54; if (w > 528) w = 528;
    ui_box(56, 40, w, 34); gfx_icon(icon, 66, 46, 22, C_ACCENT); gfx_text_fit(96, 43, w - 52, 0, C_TEXT, s);
}
void ui_goto(const int *d, int cur, int dur) {
    ui_box(200, 250, 240, 108);
    gfx_icon(IC_TIME, 211, 257, 24, C_ACCENT); gfx_text(244, 256, 0, C_TEXT, "Go to time");
    float x = 236;
    for (int i = 0; i < 5; i++) {
        char b[2] = { '0' + d[i], 0 };
        if (i == cur) ui_mark(x - 3, 286, 28, 38);
        gfx_text(x + 11 - gfx_textw(1, b) / 2, 286, 1, i == cur ? C_SEL : C_TEXT, b); x += 28;
        if (i == 0 || i == 2) { gfx_text(x + 4 - gfx_textw(1, ":") / 2, 285, 1, C_DIM, ":"); x += 14; }
    }
    char b[40]; snprintf(b, sizeof b, "Length %s", ui_time(dur)); gfx_text(320 - gfx_textw(0, b) / 2, 325, 0, C_DIM, b);
}
void ui_help(void) {
    static const char *const l[][2] = { { "AS", "Play / pause" }, { "B", "Stop, then B: titles, X: disc menu" }, { "LR", "Rewind / fast forward (x2 - x16)" },
        { "+", "Left, right: previous / next chapter" }, { "+", "Up: panel, down: information" }, { "X", "Change the audio track" },
        { "Y", "Change the subtitles" }, { "ABXYS", "Together: leave the player" } };
    ui_box(72, 96, 496, 42 + COUNT(l) * 28);
    gfx_icon(IC_HELP, 83, 104, 24, C_ACCENT); gfx_text(116, 102, 0, C_TEXT, "Controls");
    for (int i = 0; i < COUNT(l); i++) {
        float x = 86, y = 134 + i * 28;
        for (const char *p = l[i][0]; *p; p++, x += 26) { uint32_t c; int k = btn_icon(*p, &c); gfx_icon(k, x, y + 3, 22, c); }
        gfx_text_fit(x < 146 ? 146 : x + 6, y, 556 - (x < 146 ? 146 : x + 6), 0, C_TEXT, l[i][1]);
    }
}
void ui_message(const char *title, const char *text, const char *const *opts, int n, int sel) {
    char line[8][80]; int nl = 0; const char *p = text;
    while (*p && nl < 8) {                                 /* word wrap */
        int len = 0, brk = 0;
        for (;;) {
            if (!p[len] || p[len] == '\n') { brk = len; break; }
            if (p[len] == ' ') brk = len;
            if (len >= 78) { if (!brk) brk = len; break; }
            char t[80]; memcpy(t, p, len + 1); t[len + 1] = 0;
            if (gfx_textw(0, t) > 428) { if (!brk) brk = len ? len : 1; break; }
            len++;
        }
        memcpy(line[nl], p, brk); line[nl++][brk] = 0; p += brk;
        while (*p == ' ') p++;
        if (*p == '\n') p++;
    }
    float h = 42 + nl * 26 + (n ? 8 + n * 30 : 0) + 10, y = (int)(240 - h / 2);
    ui_box(90, y, 460, h);
    gfx_icon(IC_DISC, 101, y + 8, 24, C_ACCENT); gfx_text_fit(134, y + 6, 400, 0, C_TEXT, title); y += 38;
    for (int i = 0; i < nl; i++, y += 26) gfx_text(106, y, 0, C_DIM, line[i]);
    y += 8;
    for (int i = 0; i < n; i++, y += 30) {
        if (i == sel) ui_mark(98, y, 444, 28);
        gfx_text_fit(112, y, 416, 0, i == sel ? C_SEL : C_TEXT, opts[i]);
    }
}

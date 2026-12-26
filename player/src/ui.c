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
        for (const char *p = h[0]; *p; p++, x += 30) { uint32_t c; int i = btn_icon(*p, &c); gfx_icon(i, x, y, 28, c); }
        x += 4 + gfx_text(x + 4, y, 0, C_TEXT, h[1]) + 24;
    }
}

void ui_list(const char *head, int icon, row_fn fn, int n, int sel, int *top) {
    float x = 56, w = 528, y = 40;
    int rows = n < ROWS ? n : ROWS;
    if (sel < *top) *top = sel;
    if (sel >= *top + rows) *top = sel - rows + 1;
    ui_box(x, y, w, 56 + rows * 36 + 6);
    gfx_icon(icon, x + 14, y + 8, 40, C_ACCENT);
    gfx_text_fit(x + 66, y + 10, w - 150, 1, C_TEXT, head);
    if (n > ROWS) { char b[16]; snprintf(b, sizeof b, "%d/%d", sel + 1, n); gfx_text(x + w - 16 - gfx_textw(0, b), y + 14, 0, C_DIM, b); }
    y += 56;
    for (int k = 0; k < rows; k++, y += 36) {
        row r = { .icon = -1 }; int i = *top + k; float tx = x + 48;
        fn(i, &r);
        if (i == sel) ui_mark(x + 8, y, w - 16, 35);
        uint32_t c = i == sel ? r.off ? 0xFFFFD9B8 : C_SEL : r.off ? C_OFF : C_TEXT; int rw = r.right[0] ? gfx_textw(0, r.right) + 16 : 0;
        if (r.mark) gfx_icon(IC_CHECK, x + 14, y + 4, 28, c); else if (r.icon >= 0) gfx_icon(r.icon, x + 14, y + 4, 28, c);
        gfx_text_fit(tx, y + 3, x + w - 16 - rw - tx, 0, c, r.text);
        if (rw) gfx_text(x + w - rw, y + 3, 0, i == sel ? C_SEL : C_DIM, r.right);
    }
    if (*top) gfx_icon(IC_UP, x + w - 24, 98, 14, C_TEXT);
    if (*top + rows < n) gfx_icon(IC_DOWN, x + w - 24, y - 16, 14, C_TEXT);
}

void ui_bar(const int *icons, const bool *off, const char *const *names, int n, int sel, const char *value) {
    float w = 528, x = 56, y = 342, step = w / n; char b[128];
    ui_box(x, y, w, 98);
    for (int i = 0; i < n; i++) {
        float ix = x + i * step + (step - 36) / 2;
        if (i == sel) ui_mark(x + i * step + 3 + (i == 0) * 4, y + 8, step - 6 - (i == 0 || i == n - 1) * 4, 46);
        gfx_icon(icons[i], ix, y + 13, 36, i == sel ? off[i] ? 0xFFFFD9B8 : C_SEL : off[i] ? C_OFF : C_TEXT);
    }
    if (value && *value) snprintf(b, sizeof b, "%s: %s", names[sel], value); else snprintf(b, sizeof b, "%s", names[sel]);
    gfx_text_fit(x + 16, y + 61, w - 32, 0, off[sel] ? C_OFF : C_TEXT, b);
}

void ui_info(int icon, const char *speed, const char *title, const char *line, int ms, int dur) {
    float x = 56, w = 528, y = 340; const char *t = ui_time(ms), *d = ui_time(dur); char b[40];
    ui_box(x, y, w, 100);
    gfx_icon(icon, x + 12, y + 8, 32, C_ACCENT);
    float tx = x + 52; if (speed) tx += gfx_text(tx, y + 9, 0, C_TEXT, speed) + 12;
    snprintf(b, sizeof b, "%s / %s", t, d); int bw = gfx_textw(0, b);
    gfx_text(x + w - 14 - bw, y + 9, 0, C_TEXT, b);
    gfx_text_fit(tx, y + 9, x + w - 30 - bw - tx, 0, C_DIM, title);
    float f = dur > 0 ? CLAMP((float)ms / dur, 0, 1) : 0;
    rounded(x + 14, y + 44, w - 28, 10, 4, 0xFF8FA3C0, 0xFFB4C3D8);
    float fw = (int)((w - 28) * f); if (fw >= 8) rounded(x + 14, y + 44, fw, 10, 4, 0xFFFF9A3C, 0xFFE8640C);
    rounded(x + 14 + CLAMP(fw - 5, 0, w - 38), y + 41, 10, 16, 4, 0xFFFFFFFF, 0xFFDDE5F0); gfx_rect(x + 18 + CLAMP(fw - 5, 0, w - 38), y + 44, 2, 10, C_TEXT);
    gfx_text_fit(x + 14, y + 62, w - 28, 0, C_TEXT, line);
}
void ui_toast(int icon, const char *s) {
    float w = gfx_textw(0, s) + 66; if (w > 528) w = 528;
    ui_box(56, 40, w, 44); gfx_icon(icon, 64, 46, 32, C_ACCENT); gfx_text_fit(104, 47, w - 58, 0, C_TEXT, s);
}
void ui_goto(const int *d, int cur, int dur) {
    ui_box(150, 130, 340, 150);
    gfx_icon(IC_TIME, 164, 138, 40, C_ACCENT); gfx_text(216, 140, 1, C_TEXT, "Go to time");
    float x = 236;
    for (int i = 0; i < 5; i++) {
        char b[2] = { '0' + d[i], 0 };
        if (i == cur) ui_mark(x - 3, 188, 28, 40);
        gfx_text(x + 11 - gfx_textw(1, b) / 2, 189, 1, i == cur ? C_SEL : C_TEXT, b); x += 28;
        if (i == 0 || i == 2) { gfx_text(x + 4 - gfx_textw(1, ":") / 2, 188, 1, C_DIM, ":"); x += 14; }
    }
    char b[40]; snprintf(b, sizeof b, "Length %s", ui_time(dur)); gfx_text(320 - gfx_textw(0, b) / 2, 240, 0, C_DIM, b);
}
void ui_help(void) {
    static const char *const l[][2] = { { "AS", "Play / pause" }, { "B", "Stop, then B: titles, X: disc menu" }, { "LR", "Rewind / fast forward (x2 - x16)" },
        { "+", "Left, right: previous / next chapter" }, { "+", "Up: panel, down: information" }, { "X", "Change the audio track" },
        { "Y", "Change the subtitles" }, { "ABXYS", "Together: leave the player" } };
    ui_box(56, 40, 528, 60 + COUNT(l) * 34);
    gfx_icon(IC_HELP, 70, 48, 40, C_ACCENT); gfx_text(122, 50, 1, C_TEXT, "Controls");
    for (int i = 0; i < COUNT(l); i++) {
        float x = 72, y = 98 + i * 34;
        for (const char *p = l[i][0]; *p; p++, x += 32) { uint32_t c; int k = btn_icon(*p, &c); gfx_icon(k, x, y, 28, c); }
        gfx_text_fit(x < 146 ? 146 : x + 8, y - 1, 574 - (x < 146 ? 146 : x + 8), 0, C_TEXT, l[i][1]);
    }
}
void ui_message(const char *title, const char *text, const char *const *opts, int n, int sel) {
    char line[8][80]; int nl = 0; const char *p = text;
    while (*p && nl < 8) {                                 /* word wrap to 480 px */
        int len = 0, brk = 0;
        for (;;) {
            if (!p[len] || p[len] == '\n') { brk = len; break; }
            if (p[len] == ' ') brk = len;
            if (len >= 78) { if (!brk) brk = len; break; }
            char t[80]; memcpy(t, p, len + 1); t[len + 1] = 0;
            if (gfx_textw(0, t) > 484) { if (!brk) brk = len ? len : 1; break; }
            len++;
        }
        memcpy(line[nl], p, brk); line[nl++][brk] = 0; p += brk;
        while (*p == ' ') p++;
        if (*p == '\n') p++;
    }
    float h = 62 + nl * 30 + (n ? 12 + n * 38 : 0) + 8, y = 240 - h / 2;
    ui_box(56, y, 528, h);
    gfx_icon(IC_DISC, 70, y + 10, 38, C_ACCENT); gfx_text_fit(120, y + 11, 450, 1, C_TEXT, title); y += 60;
    for (int i = 0; i < nl; i++, y += 30) gfx_text(78, y, 0, C_DIM, line[i]);
    y += 10;
    for (int i = 0; i < n; i++, y += 38) {
        if (i == sel) ui_mark(70, y, 500, 35);
        gfx_text_fit(86, y + 3, 470, 0, i == sel ? C_SEL : C_TEXT, opts[i]);
    }
}

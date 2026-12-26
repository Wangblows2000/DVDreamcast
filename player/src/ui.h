/* On-screen display. Drawing only; the state lives in main.c. All coordinates stay inside x 48..592, y 36..444. */
#ifndef UI_H
#define UI_H
#include "player.h"
/* light panels, slate text and orange marks, after the menus of the console itself */
#define C_TEXT   0xFF2A3F63
#define C_DIM    0xFF5B7193
#define C_OFF    0xFFA6B3C7
#define C_ACCENT 0xFFF07414
#define C_SEL    0xFFFFFFFF                                 /* text on a mark */
#define C_BTN_A  0xFFE0402C
#define C_BTN_B  0xFF2F73D0
#define C_BTN_X  0xFFE0A800
#define C_BTN_Y  0xFF2FA850
#define ROWS 8                                             /* visible lines of a list */
typedef struct { char text[96], right[24]; int icon, level; bool mark, off; } row;      /* level: 0..150 draws a slider, -1 none */
typedef void (*row_fn)(int i, row *r);
const char *ui_time(int ms);                               /* "0:12:34", rotating static buffers */
void ui_box(float x, float y, float w, float h);
void ui_mark(float x, float y, float w, float h);           /* behind the selected item */
void ui_back(void);                                        /* the whole screen */
void ui_list(const char *head, int icon, row_fn fn, int n, int sel, int *top);
void ui_bar(const int *icons, const bool *off, const char *const *names, int n, int sel, const char *value);
void ui_hint(float y, const char *const *hint);            /* pairs: button letters, text; NULL ends */
void ui_info(int icon, const char *speed, const char *title, const char *line, int ms, int dur);
void ui_toast(int icon, const char *text);
void ui_goto(const int *digits, int cur, int dur);
void ui_help(void);
void ui_message(const char *title, const char *text, const char *const *opts, int n, int sel);
#endif

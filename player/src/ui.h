/* On-screen display. Drawing only; the state lives in main.c. All coordinates stay inside x 48..592, y 36..444. */
#ifndef UI_H
#define UI_H
#include "player.h"
#define C_TEXT   0xFFFFFFFF
#define C_DIM    0xFFB4BECC
#define C_OFF    0xFF68707C
#define C_ACCENT 0xFF3C8CFF
#define C_PANEL  0xE00C1420
#define C_BTN_A  0xFFFF5A46
#define C_BTN_B  0xFF5AA0FF
#define C_BTN_X  0xFFFFD23C
#define C_BTN_Y  0xFF50D26E
#define ROWS 6                                             /* visible lines of a list */
typedef struct { char text[96], right[24]; int icon; bool mark, off; } row;
typedef void (*row_fn)(int i, row *r);
const char *ui_time(int ms);                               /* "0:12:34", rotating static buffers */
void ui_box(float x, float y, float w, float h);
void ui_list(const char *head, int icon, row_fn fn, int n, int sel, int *top);
void ui_bar(const int *icons, const bool *off, const char *const *names, int n, int sel, const char *value);
void ui_hint(float y, const char *const *hint);            /* pairs: button letters, text; NULL ends */
void ui_info(int icon, const char *speed, const char *title, const char *line, int ms, int dur);
void ui_toast(int icon, const char *text);
void ui_goto(const int *digits, int cur, int dur);
void ui_help(void);
void ui_message(const char *title, const char *text, const char *const *opts, int n, int sel);
#endif

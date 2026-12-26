#include "player.h"
#include <stdarg.h>
#include <kos/dbgio.h>
static char ring[8192];
static unsigned rd, wr;
static mutex_t m = MUTEX_INITIALIZER, out = MUTEX_INITIALIZER;
static semaphore_t sem = SEM_INITIALIZER(0);

void log_flush(void) {
    char b[160]; unsigned n;
    mutex_lock(&out);
    do {
        mutex_lock(&m);
        for (n = 0; n < sizeof b - 1 && rd != wr; rd++) { b[n++] = ring[rd % sizeof ring]; if (b[n - 1] == '\n') { rd++; break; } }
        mutex_unlock(&m);
        b[n] = 0; if (n) dbgio_write_str(b);
    } while (n);
    mutex_unlock(&out);
}
static void *logger(void *p) { for (;;) { sem_wait(&sem); log_flush(); } return p; }
void log_init(void) {
    kthread_attr_t a = { .create_detached = true, .stack_size = 8192, .prio = 30, .label = "log" };
    thd_create_ex(&a, logger, NULL);
}
void logf_(const char *fmt, ...) {
    char b[200] = "DVDC: "; va_list ap; int n;
    va_start(ap, fmt); n = 6 + vsnprintf(b + 6, sizeof b - 8, fmt, ap); va_end(ap);
    if (n > (int)sizeof b - 3) n = sizeof b - 3;
    b[n++] = '\n';
    mutex_lock(&m);
    if (wr - rd + n <= sizeof ring) for (int i = 0; i < n; i++) ring[wr++ % sizeof ring] = b[i];
    mutex_unlock(&m);
    sem_signal(&sem);
}

#include <stdint.h>
#include <time.h>

static int64_t now_ms(void) {
    struct timespec ts;
    clock_gettime(CLOCK_REALTIME, &ts);
    return (int64_t)(ts.tv_sec * 1000LL + ts.tv_nsec / 1000000LL);
}

typedef struct {
    int64_t x;
    int64_t y;
    int64_t vx;
    int64_t vy;
} Body;

static Body step(Body b) {
    int64_t nx = b.x + b.vx;
    int64_t ny = b.y + b.vy;
    int64_t nvx = b.vx;
    int64_t nvy = b.vy;
    if (nx >= 100000) {
        nx = nx - 100000;
        nvx = nvx + 1;
    }
    if (ny >= 100000) {
        ny = ny - 100000;
        nvy = nvy + 1;
    }
    if (nvx > 97) {
        nvx = 3;
    }
    if (nvy > 89) {
        nvy = 5;
    }
    return (Body){ .x = nx, .y = ny, .vx = nvx, .vy = nvy };
}

static int64_t run_sim(int64_t steps) {
    Body b = { .x = 1, .y = 2, .vx = 3, .vy = 5 };
    int64_t i = 0;
    while (i < steps) {
        b = step(b);
        i = i + 1;
    }
    return b.x + b.y + b.vx + b.vy;
}

int main(void) {
    int64_t t0 = now_ms();
    int64_t zero = (t0 < 0) ? 1 : 0;
    int64_t res = run_sim(50000000 + zero);
    return (res == 154567) ? 0 : 1;
}

#include <stdint.h>
#include <time.h>

static int64_t now_ms(void) {
    struct timespec ts;
    clock_gettime(CLOCK_REALTIME, &ts);
    return (int64_t)(ts.tv_sec * 1000LL + ts.tv_nsec / 1000000LL);
}

static int64_t collatz_steps(int64_t start) {
    int64_t x = start;
    int64_t steps = 0;
    while (x > 1) {
        int64_t half = x / 2;
        if (x - half * 2 == 0) {
            x = half;
        } else {
            x = 3 * x + 1;
        }
        steps = steps + 1;
    }
    return steps;
}

static int64_t collatz_sum(int64_t limit) {
    int64_t n = 1;
    int64_t total = 0;
    while (n <= limit) {
        total = total + collatz_steps(n);
        n = n + 1;
    }
    return total;
}

int main(void) {
    int64_t t0 = now_ms();
    int64_t zero = (t0 < 0) ? 1 : 0;
    int64_t res = collatz_sum(800000 + zero);
    return (res == 103275369) ? 0 : 1;
}

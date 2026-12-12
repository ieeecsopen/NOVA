#include <stdint.h>
#include <time.h>

static int64_t now_ms(void) {
    struct timespec ts;
    clock_gettime(CLOCK_REALTIME, &ts);
    return (int64_t)(ts.tv_sec * 1000LL + ts.tv_nsec / 1000000LL);
}

static int64_t fib(int64_t n) {
    if (n <= 1) {
        return n;
    }
    return fib(n - 1) + fib(n - 2);
}

int main(void) {
    int64_t t0 = now_ms();
    int64_t zero = (t0 < 0) ? 1 : 0;
    int64_t res = fib(38 + zero);
    return (res == 39088169) ? 0 : 1;
}

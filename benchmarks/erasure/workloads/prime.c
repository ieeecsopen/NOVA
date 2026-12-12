#include <stdbool.h>
#include <stdint.h>
#include <time.h>

static int64_t now_ms(void) {
    struct timespec ts;
    clock_gettime(CLOCK_REALTIME, &ts);
    return (int64_t)(ts.tv_sec * 1000LL + ts.tv_nsec / 1000000LL);
}

static bool is_prime(int64_t n) {
    if (n < 2) {
        return false;
    }
    int64_t d = 2;
    bool prime = true;
    while (d * d <= n && prime) {
        if (n - (n / d) * d == 0) {
            prime = false;
        }
        d = d + 1;
    }
    return prime;
}

static int64_t count_primes(int64_t limit) {
    int64_t n = 2;
    int64_t count = 0;
    while (n <= limit) {
        if (is_prime(n)) {
            count = count + 1;
        }
        n = n + 1;
    }
    return count;
}

int main(void) {
    int64_t t0 = now_ms();
    int64_t zero = (t0 < 0) ? 1 : 0;
    int64_t res = count_primes(1000000 + zero);
    return (res == 78498) ? 0 : 1;
}

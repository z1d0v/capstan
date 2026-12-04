// SPDX-License-Identifier: MIT
/* Host check for test_lifecycle.py: the real-input FFT in capstan-levels.c gives the same 12 band levels as a
 * direct double-precision DFT of the same windowed ring. Built with the daemon's source included (main renamed). */
#define main levels_main
#include "../capstan-levels.c"
#undef main

static float ref_level(int b) {
    double m = 0;
    for (int k = bin_lo[b]; k <= bin_hi[b]; k++) {
        double re = 0, im = 0;
        for (int n = 0; n < N; n++) {
            double x = (double)ring[(rpos + n) % N] * win[n], a = -2.0 * M_PI * (double)k * n / N;
            re += x * cos(a); im += x * sin(a);
        }
        double p = re * re + im * im;
        if (p > m) m = p;
    }
    double db = 10.0 * log10(m / ((N / 4.0) * (N / 4.0)) + 1e-12);
    double v = (db - DB_FLOOR) / (DB_TOP - DB_FLOOR);
    return (float)(v < 0 ? 0 : v > 1 ? 1 : v);
}

int main(void) {
    init_tables();
    unsigned seed = 1;
    float worst = 0;
    for (int t = 0; t < 4; t++) {
        double f1 = 40.0 + 900.0 * t, f2 = 3000.0 + 4000.0 * t;
        for (int n = 0; n < N; n++) {
            seed = seed * 1103515245u + 12345u;
            float noise = ((seed >> 9) & 0xffff) / 65536.0f - 0.5f;
            ring[n] = 0.5f * sinf(2.0f * (float)M_PI * f1 * n / RATE) + 0.1f * sinf(2.0f * (float)M_PI * f2 * n / RATE)
                      + (t == 3 ? 0.0f : 0.02f * t) * noise;
        }
        rpos = 777u * t % N;
        memset(lvl, 0, sizeof lvl);
        analyze(0);
        for (int b = 0; b < NB; b++) {
            float d = fabsf(lvl[b] - ref_level(b));
            if (d > worst) worst = d;
        }
    }
    printf("worst %.6f\n", worst);
    return worst < 2e-3f ? 0 : 1;
}

// SPDX-License-Identifier: MIT
/* Host harness for test_wave.py: the daemon's source included (main renamed), frames read back over a socketpair.
 *   wave_check frames        frames to a client that did not opt in, for fixed rings (no wave code needed:
 *                            this mode also builds against 0.8.0-1, which made tests/fixtures/frames-0.8.0-1.txt)
 *   wave_check wave N F A    one frame to a client that sent "wave N", the ring a sine of F Hz, amplitude A
 *   wave_check cmd LINE...   the client sends each LINE; prints the error lines it got and its wave size
 *   wave_check slots         opt-in is per client and is cleared when a client leaves (slot reuse)
 *   wave_check bench N ITER  ns per frame for the wave of N points (compute + format + send), and for no wave
 */
#define main levels_main
#include "../capstan-levels.c"
#undef main

static int pair(void) {
    int sv[2];
    if (socketpair(AF_UNIX, SOCK_STREAM, 0, sv) < 0) { perror("socketpair"); exit(2); }
    int big = 1 << 20; setsockopt(sv[0], SOL_SOCKET, SO_SNDBUF, &big, sizeof big); setsockopt(sv[1], SOL_SOCKET, SO_RCVBUF, &big, sizeof big);
    clients[nclients] = sv[0]; chz[nclients] = 25; nclients++;
    return sv[1];
}

static void drain(int fd, int print) {
    static char b[1 << 20]; ssize_t r;
    while ((r = recv(fd, b, sizeof b, MSG_DONTWAIT)) > 0) if (print) fwrite(b, 1, r, stdout);
}

static void fill(double f1, double a1, double f2, double a2) {
    for (int i = 0; i < N; i++)
        ring[i] = (float)(a1 * sin(2 * M_PI * f1 * i / RATE) + a2 * sin(2 * M_PI * f2 * i / RATE));
    rpos = 0;
}

int main(int argc, char **argv) {
    init_tables();
    if (argc > 1 && !strcmp(argv[1], "frames")) {
        int fd = pair();
        static const double sc[][5] = {{1000, 0.366, 0, 0, 0.366}, {100, 0.5, 5000, 0.25, 0.75}, {0, 0, 0, 0, 0},
                                       {440, 0.999, 0, 0, 0.999}, {60, 0.02, 15000, 0.01, 0.03}};
        for (unsigned s = 0; s < sizeof sc / sizeof sc[0]; s++) {
            memset(lvl, 0, sizeof lvl);
            fill(sc[s][0], sc[s][1], sc[s][2], sc[s][3]);
            rpos = 123 * s;                               /* a ring that has wrapped */
            analyze(0.04f); analyze(0.033f);
            send_frame((float)sc[s][4], (float)(sc[s][4] * 0.9));
            drain(fd, 1);
        }
        return 0;
    }
#ifndef BASE_ONLY
    if (argc > 4 && !strcmp(argv[1], "wave")) {
        int fd = pair(); char c[32]; int k = snprintf(c, sizeof c, "wave %s\n", argv[2]);
        client_input(0, c, k);
        fill(atof(argv[3]), atof(argv[4]), 0, 0);
        rpos = 777;                                       /* the newest sample is ring[776] */
        for (int i = 0; i < N; i++) ring[(rpos + i) % N] = (float)(atof(argv[4]) * sin(2 * M_PI * atof(argv[3]) * i / RATE));
        analyze(0.04f); send_frame(0.5f, 0.5f); drain(fd, 1);
        return 0;
    }
    if (argc > 1 && !strcmp(argv[1], "cmd")) {
        int fd = pair();
        for (int a = 2; a < argc; a++) client_input(0, argv[a], strlen(argv[a]));
        drain(fd, 1);
        printf("wave=%d hz=%d\n", cwave[0], chz[0]);
        return 0;
    }
    if (argc > 1 && !strcmp(argv[1], "slots")) {
        int b = pair(), a = pair();                       /* B in slot 0, A in slot 1 */
        client_input(1, "wave 256\n", 9);
        fill(1000, 0.5, 0, 0); send_frame(0, 0);
        static char buf[1 << 16]; ssize_t r;
        r = recv(a, buf, sizeof buf - 1, MSG_DONTWAIT); buf[r > 0 ? r : 0] = 0; printf("A %s", strstr(buf, "\"wave\"") ? "wave\n" : "none\n");
        r = recv(b, buf, sizeof buf - 1, MSG_DONTWAIT); buf[r > 0 ? r : 0] = 0; printf("B %s", strstr(buf, "\"wave\"") ? "wave\n" : "none\n");
        drop_client(1); close(a);                         /* A leaves */
        printf("after-drop slot1 wave=%d len=%u\n", cwave[1], clen[1]);
        int sv[2]; socketpair(AF_UNIX, SOCK_STREAM, 0, sv); add_client(sv[0]);   /* C reuses slot 1 */
        send_frame(0, 0);
        r = recv(sv[1], buf, sizeof buf - 1, MSG_DONTWAIT); buf[r > 0 ? r : 0] = 0; printf("C %s", strstr(buf, "\"wave\"") ? "wave\n" : "none\n");
        r = recv(b, buf, sizeof buf - 1, MSG_DONTWAIT); buf[r > 0 ? r : 0] = 0; printf("B %s", strstr(buf, "\"wave\"") ? "wave\n" : "none\n");
        return 0;
    }
    if (argc > 3 && !strcmp(argv[1], "bench")) {
        int n = atoi(argv[2]), it = atoi(argv[3]); int fd = pair();
        fill(1000, 0.5, 3000, 0.2);
        for (int pass = 0; pass < 2; pass++) {
            cwave[0] = pass ? n : 0;
            struct timespec t0, t1; clock_gettime(CLOCK_MONOTONIC, &t0);
            for (int i = 0; i < it; i++) { rpos = (rpos + 1323) % N; send_frame(0.5f, 0.5f); drain(fd, 0); }
            clock_gettime(CLOCK_MONOTONIC, &t1);
            double ns = ((t1.tv_sec - t0.tv_sec) * 1e9 + (t1.tv_nsec - t0.tv_nsec)) / it;
            printf("%s %.0f\n", pass ? "wave" : "base", ns);
        }
        struct timespec t0, t1; clock_gettime(CLOCK_MONOTONIC, &t0);
        for (int i = 0; i < it; i++) analyze(0.033f);
        clock_gettime(CLOCK_MONOTONIC, &t1);
        printf("analyze %.0f\n", ((t1.tv_sec - t0.tv_sec) * 1e9 + (t1.tv_nsec - t0.tv_nsec)) / it);
        return 0;
    }
#endif
    fprintf(stderr, "usage\n"); return 2;
}

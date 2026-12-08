#define _GNU_SOURCE
#include <assert.h>
#include <fcntl.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

int main(int argc, char **argv) {
    const char *path = (argc > 1) ? argv[1] : "/tmp/iobench.bin";
    const size_t blk = 4096;
    const int nblks = 64;
    uint8_t *wbuf = malloc(blk);
    uint8_t *rbuf = malloc(blk);
    assert(wbuf && rbuf);

    int fd = open(path, O_CREAT | O_RDWR, 0644);
    assert(fd >= 0);

    struct timespec t0, t1;
    clock_gettime(CLOCK_MONOTONIC, &t0);
    for (int b = 0; b < nblks; b++) {
        for (size_t i = 0; i < blk; i++) wbuf[i] = (uint8_t)((b * 131 + i) & 0xFF);
        assert(pwrite(fd, wbuf, blk, (off_t)b * blk) == (ssize_t)blk);
    }
    assert(fsync(fd) == 0);
    for (int b = nblks - 1; b >= 0; b--) {
        assert(pread(fd, rbuf, blk, (off_t)b * blk) == (ssize_t)blk);
        for (size_t i = 0; i < blk; i++) {
            assert(rbuf[i] == (uint8_t)((b * 131 + i) & 0xFF));
        }
    }
    clock_gettime(CLOCK_MONOTONIC, &t1);
    double dt = (t1.tv_sec - t0.tv_sec) + (t1.tv_nsec - t0.tv_nsec) * 1e-9;
    printf("IO_BENCH_PASS bytes=%zu sec=%.4f\n", (size_t)nblks * blk * 2, dt);
    close(fd);
    free(wbuf);
    free(rbuf);
    return 0;
}

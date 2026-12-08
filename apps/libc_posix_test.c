#define _GNU_SOURCE
#include <assert.h>
#include <errno.h>
#include <math.h>
#include <poll.h>
#include <pthread.h>
#include <sched.h>
#include <semaphore.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/epoll.h>
#include <sys/socket.h>
#include <netinet/in.h>
#include <arpa/inet.h>
#include <time.h>
#include <unistd.h>

static pthread_mutex_t mtx = PTHREAD_MUTEX_INITIALIZER;
static volatile long shared_counter = 0;

static void *worker(void *arg) {
    int iters = *(int *)arg;
    for (int i = 0; i < iters; i++) {
        pthread_mutex_lock(&mtx);
        shared_counter++;
        pthread_mutex_unlock(&mtx);
    }
    return NULL;
}

static void test_malloc_math(void) {
    size_t sz = 4096;
    uint8_t *p = malloc(sz);
    assert(p != NULL);
    memset(p, 0x5A, sz);
    p = realloc(p, sz * 4);
    assert(p != NULL && p[0] == 0x5A && p[sz - 1] == 0x5A);
    free(p);

    double r = sqrt(144.0) + sin(0.0);
    assert(fabs(r - 12.0) < 1e-9);
}

static void test_pthread_rt(void) {
    pthread_t t[4];
    int iters = 5000;
    for (int i = 0; i < 4; i++) assert(pthread_create(&t[i], NULL, worker, &iters) == 0);
    for (int i = 0; i < 4; i++) assert(pthread_join(t[i], NULL) == 0);
    assert(shared_counter == 20000);

    sem_t sem;
    assert(sem_init(&sem, 0, 0) == 0);
    struct timespec ts;
    assert(clock_gettime(CLOCK_REALTIME, &ts) == 0);
    ts.tv_nsec += 5000000;
    if (ts.tv_nsec >= 1000000000L) { ts.tv_sec++; ts.tv_nsec -= 1000000000L; }
    assert(sem_timedwait(&sem, &ts) == -1 && errno == ETIMEDOUT);
    sem_post(&sem);
    assert(sem_wait(&sem) == 0);
    sem_destroy(&sem);

    pthread_mutexattr_t mattr;
    assert(pthread_mutexattr_init(&mattr) == 0);
    assert(pthread_mutexattr_setprotocol(&mattr, PTHREAD_PRIO_INHERIT) == 0);
    pthread_mutex_t pim;
    assert(pthread_mutex_init(&pim, &mattr) == 0);
    pthread_mutex_lock(&pim);
    pthread_mutex_unlock(&pim);
    pthread_mutex_destroy(&pim);
    pthread_mutexattr_destroy(&mattr);

    assert(sched_get_priority_max(SCHED_FIFO) >= 1);
}

static void test_epoll_socket(void) {
    int sv[2];
    assert(socketpair(AF_UNIX, SOCK_STREAM, 0, sv) == 0);
    int ep = epoll_create1(0);
    assert(ep >= 0);
    struct epoll_event ev = { .events = EPOLLIN, .data.fd = sv[1] };
    assert(epoll_ctl(ep, EPOLL_CTL_ADD, sv[1], &ev) == 0);
    const char *msg = "XR_EPOLL";
    assert(write(sv[0], msg, 8) == 8);
    struct epoll_event out[1];
    assert(epoll_wait(ep, out, 1, 1000) == 1);
    char buf[16] = {0};
    assert(read(sv[1], buf, 8) == 8 && strcmp(buf, msg) == 0);
    close(ep); close(sv[0]); close(sv[1]);
}

int main(void) {
    test_malloc_math();
    test_pthread_rt();
    test_epoll_socket();
    printf("LIBC_POSIX_RT_PASS\n");
    return 0;
}

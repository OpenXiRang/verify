/* Derived from rcore-os/tgoskits (Apache-2.0): core Linux syscall/FS/process verification. */
#define _GNU_SOURCE
#include <assert.h>
#include <dirent.h>
#include <fcntl.h>
#include <sched.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <sys/time.h>
#include <sys/times.h>
#include <sys/utsname.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

int main(void) {
    struct utsname un;
    assert(uname(&un) == 0);
    assert(strlen(un.sysname) > 0);

    pid_t pid = getpid();
    assert(pid > 0 && getppid() >= 0);

    char cwd[256];
    assert(getcwd(cwd, sizeof(cwd)) != NULL);
    assert(mkdir("/tmp/tgos_dir", 0755) == 0);
    assert(chdir("/tmp/tgos_dir") == 0);

    int fd = openat(AT_FDCWD, "sample.txt", O_CREAT | O_RDWR | O_TRUNC, 0644);
    assert(fd >= 0);
    assert(write(fd, "TGOSKITS", 8) == 8);
    struct stat st;
    assert(fstat(fd, &st) == 0 && st.st_size == 8);
    int fd2 = dup(fd);
    assert(fd2 >= 0);
    lseek(fd2, 0, SEEK_SET);
    char buf[16] = {0};
    assert(read(fd2, buf, 8) == 8 && strcmp(buf, "TGOSKITS") == 0);
    close(fd2);
    close(fd);

    DIR *d = opendir("/tmp/tgos_dir");
    assert(d != NULL);
    int found = 0;
    struct dirent *de;
    while ((de = readdir(d)) != NULL) {
        if (strcmp(de->d_name, "sample.txt") == 0) found = 1;
    }
    closedir(d);
    assert(found == 1);

    void *m = mmap(NULL, 4096, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
    assert(m != MAP_FAILED);
    strcpy((char *)m, "MMAP_OK");
    assert(strcmp((char *)m, "MMAP_OK") == 0);
    assert(munmap(m, 4096) == 0);

    int pfd[2];
    assert(pipe(pfd) == 0);
    pid_t child = fork();
    assert(child >= 0);
    if (child == 0) {
        close(pfd[0]);
        assert(write(pfd[1], "PIPE_CHILD", 10) == 10);
        close(pfd[1]);
        _exit(42);
    }
    close(pfd[1]);
    char pbuf[16] = {0};
    assert(read(pfd[0], pbuf, 10) == 10 && strcmp(pbuf, "PIPE_CHILD") == 0);
    close(pfd[0]);
    int status = 0;
    assert(waitpid(child, &status, 0) == child);
    assert(WIFEXITED(status) && WEXITSTATUS(status) == 42);

    struct timeval tv;
    assert(gettimeofday(&tv, NULL) == 0);
    struct tms tm;
    assert(times(&tm) != (clock_t)-1);
    sched_yield();
    struct timespec ts = { .tv_sec = 0, .tv_nsec = 1000000 };
    nanosleep(&ts, NULL);

    assert(unlink("/tmp/tgos_dir/sample.txt") == 0);
    assert(chdir("/") == 0);
    assert(rmdir("/tmp/tgos_dir") == 0);
    printf("TGOSKITS_SYSCALL_PASS\n");
    return 0;
}

#if defined(XR_FREESTANDING_MIPS64)
/* Minimal freestanding MIPS64 n64 Linux C runtime (no libc required) */
typedef unsigned char uint8_t;
typedef unsigned short uint16_t;
typedef unsigned int uint32_t;
typedef unsigned long long uint64_t;
typedef long long int64_t;
typedef unsigned long size_t;
typedef long ssize_t;
#define NULL ((void *)0)
#else
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#endif

#if defined(_WIN32)
#define WIN32_LEAN_AND_MEAN
#include <winsock2.h>
#include <ws2tcpip.h>
#include <windows.h>
#pragma comment(lib, "ws2_32.lib")
typedef SOCKET sock_t;
#define SOCK_INVALID INVALID_SOCKET
#define sock_close closesocket
typedef int socklen_t;
typedef long long ssize_t;
#elif defined(XR_FREESTANDING_MIPS64)
typedef int sock_t;
#define SOCK_INVALID (-1)
typedef uint32_t socklen_t;
#define AF_INET 2
#define SOCK_STREAM 2
#define SOL_SOCKET 0xffff
#define SO_REUSEADDR 0x0004
#define INADDR_ANY 0U
struct in_addr { uint32_t s_addr; };
struct sockaddr { uint16_t sa_family; char sa_data[14]; };
struct sockaddr_in { uint16_t sin_family; uint16_t sin_port; struct in_addr sin_addr; char sin_zero[8]; };
struct timespec { int64_t tv_sec; int64_t tv_nsec; };

static inline long mips_sc0(long nr) {
    register long v0 __asm__("$2") = nr;
    register long a3 __asm__("$7");
    __asm__ volatile("syscall" : "+r"(v0), "=r"(a3) :: "memory", "$1", "$3", "$8", "$9", "$10", "$11", "$12", "$13", "$14", "$15", "$24", "$25");
    return a3 ? -v0 : v0;
}
static inline long mips_sc1(long nr, long a0) {
    register long v0 __asm__("$2") = nr;
    register long r4 __asm__("$4") = a0;
    register long a3 __asm__("$7");
    __asm__ volatile("syscall" : "+r"(v0), "=r"(a3) : "r"(r4) : "memory", "$1", "$3", "$8", "$9", "$10", "$11", "$12", "$13", "$14", "$15", "$24", "$25");
    return a3 ? -v0 : v0;
}
static inline long mips_sc2(long nr, long a0, long a1) {
    register long v0 __asm__("$2") = nr;
    register long r4 __asm__("$4") = a0;
    register long r5 __asm__("$5") = a1;
    register long a3 __asm__("$7");
    __asm__ volatile("syscall" : "+r"(v0), "=r"(a3) : "r"(r4), "r"(r5) : "memory", "$1", "$3", "$8", "$9", "$10", "$11", "$12", "$13", "$14", "$15", "$24", "$25");
    return a3 ? -v0 : v0;
}
static inline long mips_sc3(long nr, long a0, long a1, long a2) {
    register long v0 __asm__("$2") = nr;
    register long r4 __asm__("$4") = a0;
    register long r5 __asm__("$5") = a1;
    register long r6 __asm__("$6") = a2;
    register long a3 __asm__("$7");
    __asm__ volatile("syscall" : "+r"(v0), "=r"(a3) : "r"(r4), "r"(r5), "r"(r6) : "memory", "$1", "$3", "$8", "$9", "$10", "$11", "$12", "$13", "$14", "$15", "$24", "$25");
    return a3 ? -v0 : v0;
}
static inline long mips_sc4(long nr, long a0, long a1, long a2, long r3v) {
    register long v0 __asm__("$2") = nr;
    register long r4 __asm__("$4") = a0;
    register long r5 __asm__("$5") = a1;
    register long r6 __asm__("$6") = a2;
    register long r7 __asm__("$7") = r3v;
    __asm__ volatile("syscall" : "+r"(v0), "+r"(r7) : "r"(r4), "r"(r5), "r"(r6) : "memory", "$1", "$3", "$8", "$9", "$10", "$11", "$12", "$13", "$14", "$15", "$24", "$25");
    return r7 ? -v0 : v0;
}
static inline long mips_sc5(long nr, long a0, long a1, long a2, long r3v, long r4v) {
    register long v0 __asm__("$2") = nr;
    register long r4 __asm__("$4") = a0;
    register long r5 __asm__("$5") = a1;
    register long r6 __asm__("$6") = a2;
    register long r7 __asm__("$7") = r3v;
    register long r8 __asm__("$8") = r4v;
    __asm__ volatile("syscall" : "+r"(v0), "+r"(r7) : "r"(r4), "r"(r5), "r"(r6), "r"(r8) : "memory", "$1", "$3", "$9", "$10", "$11", "$12", "$13", "$14", "$15", "$24", "$25");
    return r7 ? -v0 : v0;
}
#define SYS_read        5000
#define SYS_write       5001
#define SYS_close       5003
#define SYS_nanosleep   5034
#define SYS_socket      5040
#define SYS_connect     5041
#define SYS_accept      5042
#define SYS_bind        5048
#define SYS_listen      5049
#define SYS_getsockname 5050
#define SYS_setsockopt  5053
#define SYS_fork        5056
#define SYS_exit        5058
#define SYS_wait4       5059
#define SYS_exit_group  5205

void *memcpy(void *d, const void *s, size_t n) {
    uint8_t *dd = (uint8_t *)d; const uint8_t *ss = (const uint8_t *)s;
    for (size_t i = 0; i < n; i++) dd[i] = ss[i];
    return d;
}
void *memset(void *d, int v, size_t n) {
    uint8_t *dd = (uint8_t *)d;
    for (size_t i = 0; i < n; i++) dd[i] = (uint8_t)v;
    return d;
}
int memcmp(const void *a, const void *b, size_t n) {
    const uint8_t *aa = (const uint8_t *)a, *bb = (const uint8_t *)b;
    for (size_t i = 0; i < n; i++) if (aa[i] != bb[i]) return aa[i] - bb[i];
    return 0;
}
size_t strlen(const char *s) { size_t n = 0; while (s[n]) n++; return n; }
static int xr_strcmp(const char *a, const char *b) {
    while (*a && *a == *b) { a++; b++; }
    return (unsigned char)*a - (unsigned char)*b;
}
static int xr_strncmp(const char *a, const char *b, size_t n) {
    for (size_t i = 0; i < n; i++) {
        if (a[i] != b[i] || !a[i]) return (unsigned char)a[i] - (unsigned char)b[i];
    }
    return 0;
}
static const char *xr_strstr(const char *h, const char *n) {
    size_t nl = strlen(n);
    if (!nl) return h;
    for (; *h; h++) if (xr_strncmp(h, n, nl) == 0) return h;
    return NULL;
}
#define strcmp xr_strcmp
#define strncmp xr_strncmp
#define strstr xr_strstr
static void out_str(const char *s) { mips_sc3(SYS_write, 1, (long)s, (long)strlen(s)); }
static void exit_now(int code) { mips_sc1(SYS_exit_group, code); while (1) {} }
static int sock_close(sock_t s) { return (int)mips_sc1(SYS_close, s); }
static ssize_t sock_send(sock_t s, const void *b, size_t l) { return (ssize_t)mips_sc3(SYS_write, s, (long)b, (long)l); }
static ssize_t sock_recv(sock_t s, void *b, size_t l) { return (ssize_t)mips_sc3(SYS_read, s, (long)b, (long)l); }
static int sys_socket(int d, int t, int p) { return (int)mips_sc3(SYS_socket, d, t, p); }
static int sys_bind(int s, const struct sockaddr *a, socklen_t l) { return (int)mips_sc3(SYS_bind, s, (long)a, l); }
static int sys_listen(int s, int b) { return (int)mips_sc2(SYS_listen, s, b); }
static int sys_accept(int s, struct sockaddr *a, socklen_t *l) { return (int)mips_sc3(SYS_accept, s, (long)a, (long)l); }
static int sys_connect(int s, const struct sockaddr *a, socklen_t l) { return (int)mips_sc3(SYS_connect, s, (long)a, l); }
static int sys_getsockname(int s, struct sockaddr *a, socklen_t *l) { return (int)mips_sc3(SYS_getsockname, s, (long)a, (long)l); }
static int sys_setsockopt(int s, int lv, int opt, const void *v, socklen_t l) { return (int)mips_sc5(SYS_setsockopt, s, lv, opt, (long)v, l); }
static uint16_t htons_u16(uint16_t x) { return (uint16_t)((x << 8) | (x >> 8)); }
static uint16_t ntohs_u16(uint16_t x) { return htons_u16(x); }
static uint32_t htonl_u32(uint32_t x) {
    return ((x & 0xffU) << 24) | ((x & 0xff00U) << 8) | ((x & 0xff0000U) >> 8) | ((x >> 24) & 0xffU);
}
#else
#include <arpa/inet.h>
#include <netinet/in.h>
#include <pthread.h>
#include <sys/socket.h>
#include <unistd.h>
typedef int sock_t;
#define SOCK_INVALID (-1)
#define sock_close close
#endif

#if !defined(XR_FREESTANDING_MIPS64)
static void out_str(const char *s) { fputs(s, stdout); fflush(stdout); }
static void exit_now(int code) { exit(code); }
static ssize_t sock_send(sock_t s, const void *b, size_t l) { return send(s, (const char *)b, (int)l, 0); }
static ssize_t sock_recv(sock_t s, void *b, size_t l) { return recv(s, (char *)b, (int)l, 0); }
static int sys_socket(int d, int t, int p) { return (int)socket(d, t, p); }
static int sys_bind(sock_t s, const struct sockaddr *a, socklen_t l) { return bind(s, a, l); }
static int sys_listen(sock_t s, int b) { return listen(s, b); }
static sock_t sys_accept(sock_t s, struct sockaddr *a, socklen_t *l) { return accept(s, a, l); }
static int sys_connect(sock_t s, const struct sockaddr *a, socklen_t l) { return connect(s, a, l); }
static int sys_getsockname(sock_t s, struct sockaddr *a, socklen_t *l) { return getsockname(s, a, l); }
static int sys_setsockopt(sock_t s, int lv, int opt, const void *v, socklen_t l) { return setsockopt(s, lv, opt, (const char *)v, l); }
static uint16_t htons_u16(uint16_t x) { return htons(x); }
static uint16_t ntohs_u16(uint16_t x) { return ntohs(x); }
static uint32_t htonl_u32(uint32_t x) { return htonl(x); }
#endif

static void out_u64(uint64_t v) {
    char buf[24];
    int i = 0;
    if (v == 0) { out_str("0"); return; }
    while (v > 0) { buf[i++] = (char)('0' + (v % 10)); v /= 10; }
    while (i > 0) { char c[2] = {buf[--i], 0}; out_str(c); }
}

static int append_str(char *dst, int pos, int cap, const char *s) {
    while (*s && pos + 1 < cap) dst[pos++] = *s++;
    dst[pos] = 0;
    return pos;
}

static int append_u64(char *dst, int pos, int cap, uint64_t v) {
    char tmp[24];
    int n = 0;
    if (v == 0) return append_str(dst, pos, cap, "0");
    while (v > 0) { tmp[n++] = (char)('0' + (v % 10)); v /= 10; }
    while (n > 0 && pos + 1 < cap) dst[pos++] = tmp[--n];
    dst[pos] = 0;
    return pos;
}

static int append_hex(char *dst, int pos, int cap, const uint8_t *b, int n) {
    static const char hx[] = "0123456789abcdef";
    for (int i = 0; i < n && pos + 2 < cap; i++) {
        dst[pos++] = hx[(b[i] >> 4) & 0xf];
        dst[pos++] = hx[b[i] & 0xf];
    }
    dst[pos] = 0;
    return pos;
}

/* ========================= 1. KECCAK-256 ========================= */
static const uint64_t KECCAK_RC[24] = {
    0x0000000000000001ULL, 0x0000000000008082ULL, 0x800000000000808aULL, 0x8000000080008000ULL,
    0x000000000000808bULL, 0x0000000080000001ULL, 0x8000000080008081ULL, 0x8000000000008009ULL,
    0x000000000000008aULL, 0x0000000000000088ULL, 0x0000000080008009ULL, 0x000000008000000aULL,
    0x000000008000808bULL, 0x800000000000008bULL, 0x8000000000008089ULL, 0x8000000000008003ULL,
    0x8000000000008002ULL, 0x8000000000000080ULL, 0x000000000000800aULL, 0x800000008000000aULL,
    0x8000000080008081ULL, 0x8000000000008080ULL, 0x0000000080000001ULL, 0x8000000080008008ULL,
};
static const int KECCAK_ROT[24] = {
    1, 3, 6, 10, 15, 21, 28, 36, 45, 55, 2, 14,
    27, 41, 56, 8, 25, 43, 62, 18, 39, 61, 20, 44,
};
static const int KECCAK_PILN[24] = {
    10, 7, 11, 17, 18, 3, 5, 16, 8, 21, 24, 4,
    15, 23, 19, 13, 12, 2, 20, 14, 22, 9, 6, 1,
};

static inline uint64_t rotl64(uint64_t x, int n) {
    return n == 0 ? x : ((x << n) | (x >> (64 - n)));
}

static void keccak_f1600(uint64_t st[25]) {
    for (int r = 0; r < 24; r++) {
        uint64_t bc[5], t;
        for (int i = 0; i < 5; i++)
            bc[i] = st[i] ^ st[i + 5] ^ st[i + 10] ^ st[i + 15] ^ st[i + 20];
        for (int i = 0; i < 5; i++) {
            t = bc[(i + 4) % 5] ^ rotl64(bc[(i + 1) % 5], 1);
            for (int j = 0; j < 25; j += 5) st[j + i] ^= t;
        }
        t = st[1];
        for (int i = 0; i < 24; i++) {
            int j = KECCAK_PILN[i];
            bc[0] = st[j];
            st[j] = rotl64(t, KECCAK_ROT[i]);
            t = bc[0];
        }
        for (int j = 0; j < 25; j += 5) {
            for (int i = 0; i < 5; i++) bc[i] = st[j + i];
            for (int i = 0; i < 5; i++)
                st[j + i] ^= (~bc[(i + 1) % 5]) & bc[(i + 2) % 5];
        }
        st[0] ^= KECCAK_RC[r];
    }
}

static void keccak256(const uint8_t *in, size_t len, uint8_t out[32]) {
    uint64_t st[25];
    uint8_t blk[136];
    memset(st, 0, sizeof(st));
    size_t off = 0;
    while (len - off >= 136) {
        for (int i = 0; i < 17; i++) {
            uint64_t w = 0;
            for (int b = 0; b < 8; b++) w |= ((uint64_t)in[off + i * 8 + b]) << (8 * b);
            st[i] ^= w;
        }
        keccak_f1600(st);
        off += 136;
    }
    memset(blk, 0, sizeof(blk));
    size_t rem = len - off;
    if (rem) memcpy(blk, in + off, rem);
    blk[rem] ^= 0x01;
    blk[135] ^= 0x80;
    for (int i = 0; i < 17; i++) {
        uint64_t w = 0;
        for (int b = 0; b < 8; b++) w |= ((uint64_t)blk[i * 8 + b]) << (8 * b);
        st[i] ^= w;
    }
    keccak_f1600(st);
    for (int i = 0; i < 4; i++) {
        for (int b = 0; b < 8; b++) out[i * 8 + b] = (uint8_t)(st[i] >> (8 * b));
    }
}

/* ========================= 2. 256-BIT ARITH & EVM ========================= */
typedef struct { uint64_t w[4]; } u256_t; /* w[3]=MSW, w[0]=LSW */

static u256_t u256_zero(void) { u256_t r = {{0, 0, 0, 0}}; return r; }
static u256_t u256_from_u64(uint64_t v) { u256_t r = {{v, 0, 0, 0}}; return r; }
static int u256_is_zero(u256_t a) { return (a.w[0] | a.w[1] | a.w[2] | a.w[3]) == 0; }
static int u256_eq(u256_t a, u256_t b) { return a.w[0]==b.w[0] && a.w[1]==b.w[1] && a.w[2]==b.w[2] && a.w[3]==b.w[3]; }
static int u256_lt(u256_t a, u256_t b) {
    for (int i = 3; i >= 0; i--) {
        if (a.w[i] != b.w[i]) return a.w[i] < b.w[i];
    }
    return 0;
}
static u256_t u256_from_be(const uint8_t b[32]) {
    u256_t r = u256_zero();
    for (int i = 0; i < 4; i++) {
        uint64_t v = 0;
        for (int j = 0; j < 8; j++) v = (v << 8) | b[(3 - i) * 8 + j];
        r.w[i] = v;
    }
    return r;
}
static void u256_to_be(u256_t a, uint8_t b[32]) {
    for (int i = 0; i < 4; i++) {
        uint64_t v = a.w[3 - i];
        for (int j = 0; j < 8; j++) b[i * 8 + (7 - j)] = (uint8_t)(v >> (8 * j));
    }
}
static u256_t u256_add(u256_t a, u256_t b) {
    u256_t r; uint64_t c = 0;
    for (int i = 0; i < 4; i++) {
        uint64_t s = a.w[i] + b.w[i];
        uint64_t c1 = s < a.w[i];
        uint64_t s2 = s + c;
        uint64_t c2 = s2 < s;
        r.w[i] = s2;
        c = c1 | c2;
    }
    return r;
}
static u256_t u256_sub(u256_t a, u256_t b) {
    u256_t r; uint64_t br = 0;
    for (int i = 0; i < 4; i++) {
        uint64_t d = a.w[i] - b.w[i];
        uint64_t b1 = a.w[i] < b.w[i];
        uint64_t d2 = d - br;
        uint64_t b2 = d < br;
        r.w[i] = d2;
        br = b1 | b2;
    }
    return r;
}
static u256_t u256_shl(u256_t a, uint32_t sh) {
    u256_t r = u256_zero();
    if (sh >= 256) return r;
    int ws = (int)(sh / 64), bs = (int)(sh % 64);
    for (int i = ws; i < 4; i++) {
        r.w[i] = a.w[i - ws] << bs;
        if (bs && i - ws - 1 >= 0) r.w[i] |= a.w[i - ws - 1] >> (64 - bs);
    }
    return r;
}
static u256_t u256_shr(u256_t a, uint32_t sh) {
    u256_t r = u256_zero();
    if (sh >= 256) return r;
    int ws = (int)(sh / 64), bs = (int)(sh % 64);
    for (int i = 0; i < 4 - ws; i++) {
        r.w[i] = a.w[i + ws] >> bs;
        if (bs && i + ws + 1 < 4) r.w[i] |= a.w[i + ws + 1] << (64 - bs);
    }
    return r;
}
static u256_t u256_mul(u256_t a, u256_t b) {
    u256_t r = u256_zero();
    for (int bit = 0; bit < 256; bit++) {
        if ((b.w[bit / 64] >> (bit % 64)) & 1ULL) r = u256_add(r, u256_shl(a, (uint32_t)bit));
    }
    return r;
}
static void u256_divmod(u256_t a, u256_t b, u256_t *q_out, u256_t *r_out) {
    if (u256_is_zero(b)) { *q_out = u256_zero(); *r_out = u256_zero(); return; }
    u256_t q = u256_zero(), rem = u256_zero();
    for (int bit = 255; bit >= 0; bit--) {
        rem = u256_shl(rem, 1);
        rem.w[0] |= (a.w[bit / 64] >> (bit % 64)) & 1ULL;
        if (!u256_lt(rem, b)) {
            rem = u256_sub(rem, b);
            q.w[bit / 64] |= 1ULL << (bit % 64);
        }
    }
    *q_out = q; *r_out = rem;
}

#define MAX_STORAGE 64
#define MAX_LOGS 32
typedef struct { u256_t key; u256_t val; } kv_t;
typedef struct { u256_t topics[4]; int ntopics; uint8_t data[32]; int datalen; } evm_log_t;
typedef struct {
    uint8_t code[1024];
    int code_len;
    kv_t storage[MAX_STORAGE];
    int storage_cnt;
    evm_log_t logs[MAX_LOGS];
    int log_cnt;
} evm_world_t;

static u256_t world_sload(const evm_world_t *w, u256_t k) {
    for (int i = 0; i < w->storage_cnt; i++) if (u256_eq(w->storage[i].key, k)) return w->storage[i].val;
    return u256_zero();
}
static void world_sstore(evm_world_t *w, u256_t k, u256_t v) {
    for (int i = 0; i < w->storage_cnt; i++) {
        if (u256_eq(w->storage[i].key, k)) { w->storage[i].val = v; return; }
    }
    if (w->storage_cnt < MAX_STORAGE) {
        w->storage[w->storage_cnt].key = k;
        w->storage[w->storage_cnt].val = v;
        w->storage_cnt++;
    }
}

typedef struct {
    int ok;
    int reverted;
    int oog;
    uint64_t gas_used;
    uint8_t ret[256];
    int ret_len;
} evm_res_t;

static evm_res_t evm_exec(
    evm_world_t *world, const uint8_t *code, int code_len,
    const uint8_t *calldata, int calldata_len, uint64_t caller_id, uint64_t gas_limit
) {
    evm_res_t res;
    memset(&res, 0, sizeof(res));
    static evm_world_t snap;
    memcpy(&snap, world, sizeof(snap));

    u256_t stk[256];
    int sp = 0;
    uint8_t mem[1024];
    memset(mem, 0, sizeof(mem));
    uint64_t gas = 0;
    int pc = 0;

    #define CHARGE(g) do { gas += (g); if (gas > gas_limit) { res.oog = 1; memcpy(world, &snap, sizeof(snap)); res.gas_used = gas_limit; return res; } } while (0)
    #define PUSH(v) do { if (sp >= 256) { memcpy(world, &snap, sizeof(snap)); return res; } stk[sp++] = (v); } while (0)
    #define POP(v) do { if (sp <= 0) { memcpy(world, &snap, sizeof(snap)); return res; } (v) = stk[--sp]; } while (0)

    while (pc < code_len) {
        uint8_t op = code[pc++];
        if (op == 0x00) { res.ok = 1; res.gas_used = gas; return res; }
        else if (op == 0x01) { CHARGE(3); u256_t a, b; POP(a); POP(b); PUSH(u256_add(a, b)); }
        else if (op == 0x02) { CHARGE(5); u256_t a, b; POP(a); POP(b); PUSH(u256_mul(a, b)); }
        else if (op == 0x03) { CHARGE(3); u256_t a, b; POP(a); POP(b); PUSH(u256_sub(a, b)); }
        else if (op == 0x04) { CHARGE(5); u256_t a, b, q, r; POP(a); POP(b); u256_divmod(a, b, &q, &r); PUSH(q); }
        else if (op == 0x06) { CHARGE(5); u256_t a, b, q, r; POP(a); POP(b); u256_divmod(a, b, &q, &r); PUSH(r); }
        else if (op == 0x10) { CHARGE(3); u256_t a, b; POP(a); POP(b); PUSH(u256_from_u64(u256_lt(a, b) ? 1 : 0)); }
        else if (op == 0x11) { CHARGE(3); u256_t a, b; POP(a); POP(b); PUSH(u256_from_u64(u256_lt(b, a) ? 1 : 0)); }
        else if (op == 0x14) { CHARGE(3); u256_t a, b; POP(a); POP(b); PUSH(u256_from_u64(u256_eq(a, b) ? 1 : 0)); }
        else if (op == 0x15) { CHARGE(3); u256_t a; POP(a); PUSH(u256_from_u64(u256_is_zero(a) ? 1 : 0)); }
        else if (op == 0x16) { CHARGE(3); u256_t a, b, r; POP(a); POP(b); for(int i=0;i<4;i++) r.w[i]=a.w[i]&b.w[i]; PUSH(r); }
        else if (op == 0x17) { CHARGE(3); u256_t a, b, r; POP(a); POP(b); for(int i=0;i<4;i++) r.w[i]=a.w[i]|b.w[i]; PUSH(r); }
        else if (op == 0x18) { CHARGE(3); u256_t a, b, r; POP(a); POP(b); for(int i=0;i<4;i++) r.w[i]=a.w[i]^b.w[i]; PUSH(r); }
        else if (op == 0x1b) { CHARGE(3); u256_t s, v; POP(s); POP(v); PUSH(s.w[1]|s.w[2]|s.w[3] ? u256_zero() : u256_shl(v, (uint32_t)s.w[0])); }
        else if (op == 0x1c) { CHARGE(3); u256_t s, v; POP(s); POP(v); PUSH(s.w[1]|s.w[2]|s.w[3] ? u256_zero() : u256_shr(v, (uint32_t)s.w[0])); }
        else if (op == 0x20) {
            u256_t off, sz; POP(off); POP(sz);
            CHARGE(30 + 6 * ((sz.w[0] + 31) / 32));
            uint8_t dig[32];
            uint32_t o = (uint32_t)off.w[0], l = (uint32_t)sz.w[0];
            if (o + l > sizeof(mem)) { memcpy(world, &snap, sizeof(snap)); return res; }
            keccak256(mem + o, l, dig);
            PUSH(u256_from_be(dig));
        }
        else if (op == 0x33) { CHARGE(2); PUSH(u256_from_u64(caller_id)); }
        else if (op == 0x35) {
            CHARGE(3); u256_t off; POP(off);
            uint8_t buf[32]; memset(buf, 0, 32);
            if (off.w[0] < (uint64_t)calldata_len) {
                int avail = calldata_len - (int)off.w[0];
                if (avail > 32) avail = 32;
                memcpy(buf, calldata + off.w[0], (size_t)avail);
            }
            PUSH(u256_from_be(buf));
        }
        else if (op == 0x36) { CHARGE(2); PUSH(u256_from_u64((uint64_t)calldata_len)); }
        else if (op == 0x50) { CHARGE(2); u256_t x; POP(x); (void)x; }
        else if (op == 0x51) {
            CHARGE(3); u256_t off; POP(off);
            if (off.w[0] + 32 > sizeof(mem)) { memcpy(world, &snap, sizeof(snap)); return res; }
            PUSH(u256_from_be(mem + off.w[0]));
        }
        else if (op == 0x52) {
            CHARGE(3); u256_t off, v; POP(off); POP(v);
            if (off.w[0] + 32 > sizeof(mem)) { memcpy(world, &snap, sizeof(snap)); return res; }
            u256_to_be(v, mem + off.w[0]);
        }
        else if (op == 0x54) { CHARGE(100); u256_t k; POP(k); PUSH(world_sload(world, k)); }
        else if (op == 0x55) { CHARGE(2000); u256_t k, v; POP(k); POP(v); world_sstore(world, k, v); }
        else if (op == 0x56) {
            CHARGE(8); u256_t dst; POP(dst);
            int d = (int)dst.w[0];
            if (d >= code_len || code[d] != 0x5b) { memcpy(world, &snap, sizeof(snap)); return res; }
            pc = d;
        }
        else if (op == 0x57) {
            CHARGE(10); u256_t dst, cond; POP(dst); POP(cond);
            if (!u256_is_zero(cond)) {
                int d = (int)dst.w[0];
                if (d >= code_len || code[d] != 0x5b) { memcpy(world, &snap, sizeof(snap)); return res; }
                pc = d;
            }
        }
        else if (op == 0x5b) { CHARGE(1); }
        else if (op >= 0x60 && op <= 0x7f) {
            CHARGE(3);
            int n = (op - 0x60) + 1;
            uint8_t buf[32]; memset(buf, 0, 32);
            for (int i = 0; i < n && pc < code_len; i++) buf[32 - n + i] = code[pc++];
            PUSH(u256_from_be(buf));
        }
        else if (op >= 0x80 && op <= 0x8f) {
            CHARGE(3);
            int d = (op - 0x80) + 1;
            if (sp < d) { memcpy(world, &snap, sizeof(snap)); return res; }
            u256_t dv = stk[sp - d];
            PUSH(dv);
        }
        else if (op >= 0x90 && op <= 0x9f) {
            CHARGE(3);
            int d = (op - 0x90) + 1;
            if (sp <= d) { memcpy(world, &snap, sizeof(snap)); return res; }
            u256_t t = stk[sp - 1]; stk[sp - 1] = stk[sp - 1 - d]; stk[sp - 1 - d] = t;
        }
        else if (op >= 0xa0 && op <= 0xa4) {
            int nt = op - 0xa0;
            u256_t off, sz; POP(off); POP(sz);
            CHARGE(375 * (uint64_t)(nt + 1));
            if (world->log_cnt < MAX_LOGS && off.w[0] + sz.w[0] <= sizeof(mem)) {
                evm_log_t *lg = &world->logs[world->log_cnt++];
                lg->ntopics = nt;
                for (int i = 0; i < nt; i++) POP(lg->topics[i]);
                lg->datalen = sz.w[0] > 32 ? 32 : (int)sz.w[0];
                memcpy(lg->data, mem + off.w[0], (size_t)lg->datalen);
            } else {
                for (int i = 0; i < nt; i++) { u256_t tmp; POP(tmp); (void)tmp; }
            }
        }
        else if (op == 0xf3) {
            u256_t off, sz; POP(off); POP(sz);
            int n = sz.w[0] > 256 ? 256 : (int)sz.w[0];
            if (off.w[0] + (uint64_t)n <= sizeof(mem)) memcpy(res.ret, mem + off.w[0], (size_t)n);
            res.ret_len = n; res.ok = 1; res.gas_used = gas; return res;
        }
        else if (op == 0xfd) {
            u256_t off, sz; POP(off); POP(sz); (void)off; (void)sz;
            memcpy(world, &snap, sizeof(snap));
            res.reverted = 1; res.gas_used = gas; return res;
        }
        else { memcpy(world, &snap, sizeof(snap)); return res; }
    }
    res.ok = 1; res.gas_used = gas; return res;
}

/* ========================= 3. ERC-20 CONTRACT ASSEMBLY ========================= */
#define ALICE_ADDR 0xA11CEULL
#define BOB_ADDR   0xB0BULL

typedef struct { uint8_t b[1024]; int n; } asm_t;
static void em1(asm_t *a, uint8_t v) { a->b[a->n++] = v; }
static void em_p1(asm_t *a, uint8_t v) { em1(a, 0x60); em1(a, v); }
static void em_p2(asm_t *a, uint16_t v) { em1(a, 0x61); em1(a, (uint8_t)(v >> 8)); em1(a, (uint8_t)v); }
static void em_p4(asm_t *a, uint32_t v) { em1(a, 0x63); em1(a, (uint8_t)(v>>24)); em1(a, (uint8_t)(v>>16)); em1(a, (uint8_t)(v>>8)); em1(a, (uint8_t)v); }
static void em_p32(asm_t *a, const uint8_t d[32]) { em1(a, 0x7f); for (int i = 0; i < 32; i++) em1(a, d[i]); }
static void em_slot_from_top(asm_t *a) {
    /* stack: [addr] -> [keccak256(addr, 0)] */
    em_p1(a, 0); em1(a, 0x52);           /* MSTORE(0, addr) */
    em_p1(a, 0); em_p1(a, 32); em1(a, 0x52); /* MSTORE(32, 0) */
    em_p1(a, 64); em_p1(a, 0); em1(a, 0x20); /* SHA3(0, 64) */
}

static void build_erc20_runtime(uint8_t out[1024], int *out_len) {
    uint8_t xfer_topic[32];
    keccak256((const uint8_t *)"Transfer(address,address,uint256)", 33, xfer_topic);
    asm_t a; memset(&a, 0, sizeof(a));
    /* selector = CALLDATALOAD(0) >> 224 */
    em_p1(&a, 0); em1(&a, 0x35); em_p1(&a, 224); em1(&a, 0x1c); /* [sel] */
    em1(&a, 0x80); /* DUP1 [sel, sel] */
    em_p4(&a, 0x70a08231U); em1(&a, 0x14); /* EQ(sel, balanceOf) [sel, eq] */
    int fix_bal = a.n + 1; em_p2(&a, 0); em1(&a, 0x57); /* JUMPI L_bal */
    em_p4(&a, 0xa9059cbbU); em1(&a, 0x14); /* EQ(sel, transfer) [eq] */
    int fix_xfer = a.n + 1; em_p2(&a, 0); em1(&a, 0x57); /* JUMPI L_xfer */
    em_p1(&a, 0); em_p1(&a, 0); em1(&a, 0xfd); /* REVERT(0, 0) */

    /* L_bal: */
    int l_bal = a.n; em1(&a, 0x5b); /* JUMPDEST */
    em1(&a, 0x50); /* POP sel */
    em_p1(&a, 4); em1(&a, 0x35); /* CALLDATALOAD(4) [addr] */
    em_slot_from_top(&a); em1(&a, 0x54); /* SLOAD(slot) [bal] */
    em_p1(&a, 0); em1(&a, 0x52); /* MSTORE(0, bal) */
    em_p1(&a, 32); em_p1(&a, 0); em1(&a, 0xf3); /* RETURN(0, 32) */

    /* L_xfer: */
    int l_xfer = a.n; em1(&a, 0x5b); /* JUMPDEST */
    em1(&a, 0x33); /* CALLER [from] */
    em_slot_from_top(&a); /* [from_slot] */
    em1(&a, 0x80); em1(&a, 0x54); /* DUP1, SLOAD -> [from_slot, from_bal] */
    em_p1(&a, 36); em1(&a, 0x35); /* CALLDATALOAD(36) -> [from_slot, from_bal, amt] */
    em1(&a, 0x80); em1(&a, 0x82); /* DUP1(amt), DUP3(from_bal) -> [..., amt, from_bal] */
    em1(&a, 0x10); /* LT(top=from_bal, sec=amt): 1 if from_bal < amt */
    int fix_rev = a.n + 1; em_p2(&a, 0); em1(&a, 0x57); /* JUMPI L_rev */
    /* [from_slot, from_bal, amt] -> new_from = from_bal - amt */
    em1(&a, 0x80); em1(&a, 0x82); /* DUP1(amt), DUP3(from_bal) -> [from_slot, from_bal, amt, amt, from_bal] */
    em1(&a, 0x03); /* SUB(top=from_bal, sec=amt) -> [from_slot, from_bal, amt, new_from] */
    em1(&a, 0x83); /* DUP4(from_slot) -> [from_slot, from_bal, amt, new_from, from_slot] */
    em1(&a, 0x55); /* SSTORE(top=from_slot, sec=new_from) -> [from_slot, from_bal, amt] */
    em1(&a, 0x91); em1(&a, 0x50); em1(&a, 0x50); /* leave [amt] */
    /* Now [amt]: credit to */
    em_p1(&a, 4); em1(&a, 0x35); /* CALLDATALOAD(4) [amt, to] */
    em_slot_from_top(&a); /* [amt, to_slot] */
    em1(&a, 0x80); em1(&a, 0x54); /* [amt, to_slot, to_bal] */
    em1(&a, 0x82); em1(&a, 0x01); /* DUP3(amt), ADD -> [amt, to_slot, new_to] */
    em1(&a, 0x81); em1(&a, 0x55); /* DUP2(to_slot), SSTORE -> [amt, to_slot] */
    em1(&a, 0x50); /* [amt] */
    /* LOG3(0, 32, topic0, from, to) */
    em1(&a, 0x80); em_p1(&a, 0); em1(&a, 0x52); /* MSTORE(0, amt) */
    em1(&a, 0x50); /* [] */
    em_p1(&a, 4); em1(&a, 0x35); /* topic2 = to */
    em1(&a, 0x33); /* topic1 = from */
    em_p32(&a, xfer_topic); /* topic0 */
    em_p1(&a, 32); em_p1(&a, 0); /* size=32, off=0 */
    em1(&a, 0xa3); /* LOG3 */
    em_p1(&a, 1); em_p1(&a, 0); em1(&a, 0x52); /* MSTORE(0, 1) */
    em_p1(&a, 32); em_p1(&a, 0); em1(&a, 0xf3); /* RETURN(0, 32) */

    /* L_rev: */
    int l_rev = a.n; em1(&a, 0x5b);
    em_p1(&a, 0); em_p1(&a, 0); em1(&a, 0xfd);

    a.b[fix_bal] = (uint8_t)(l_bal >> 8); a.b[fix_bal + 1] = (uint8_t)l_bal;
    a.b[fix_xfer] = (uint8_t)(l_xfer >> 8); a.b[fix_xfer + 1] = (uint8_t)l_xfer;
    a.b[fix_rev] = (uint8_t)(l_rev >> 8); a.b[fix_rev + 1] = (uint8_t)l_rev;
    memcpy(out, a.b, (size_t)a.n);
    *out_len = a.n;
}

static evm_world_t g_world;

static void init_world(void) {
    memset(&g_world, 0, sizeof(g_world));
    build_erc20_runtime(g_world.code, &g_world.code_len);
    /* Deploy constructor bytecode: mint ALICE=1000 via real EVM SSTORE */
    asm_t ctor; memset(&ctor, 0, sizeof(ctor));
    em_p2(&ctor, 1000);
    em_p4(&ctor, (uint32_t)ALICE_ADDR);
    em_slot_from_top(&ctor);
    em1(&ctor, 0x55);
    em1(&ctor, 0x00);
    evm_res_t r = evm_exec(&g_world, ctor.b, ctor.n, NULL, 0, ALICE_ADDR, 100000);
    if (!r.ok) { out_str("EVM_DEPLOY_FAIL\n"); exit_now(1); }
}

static void encode_call2(uint8_t cd[68], uint32_t sel, uint64_t a1, uint64_t a2) {
    memset(cd, 0, 68);
    cd[0]=(uint8_t)(sel>>24); cd[1]=(uint8_t)(sel>>16); cd[2]=(uint8_t)(sel>>8); cd[3]=(uint8_t)sel;
    u256_to_be(u256_from_u64(a1), cd + 4);
    u256_to_be(u256_from_u64(a2), cd + 36);
}

static uint64_t evm_balance_of(uint64_t addr) {
    uint8_t cd[36]; memset(cd, 0, 36);
    cd[0]=0x70; cd[1]=0xa0; cd[2]=0x82; cd[3]=0x31;
    u256_to_be(u256_from_u64(addr), cd + 4);
    evm_res_t r = evm_exec(&g_world, g_world.code, g_world.code_len, cd, 36, addr, 100000);
    if (!r.ok || r.ret_len != 32) return 0xFFFFFFFFFFFFFFFFULL;
    return u256_from_be(r.ret).w[0];
}

static evm_res_t evm_transfer(uint64_t from, uint64_t to, uint64_t amt, uint64_t gas_lim) {
    uint8_t cd[68];
    encode_call2(cd, 0xa9059cbbU, to, amt);
    return evm_exec(&g_world, g_world.code, g_world.code_len, cd, 68, from, gas_lim);
}

/* ========================= 4. HTTP/1.1 + JSON-RPC ========================= */
static const char DAPP_HTML[] =
"<!DOCTYPE html><html><head><meta charset='utf-8'><title>XiRang EVM dApp</title>"
"<style>body{font-family:sans-serif;background:#0f172a;color:#f8fafc;margin:20px}"
".card{background:#1e293b;padding:16px;border-radius:8px;max-width:520px}"
"button{padding:8px 14px;margin:6px 6px 6px 0;cursor:pointer}</style></head><body>"
"<div class='card'><h1 id='title'>XiRang EVM Contract Engine</h1>"
"<svg width='40' height='24'><rect width='40' height='24' fill='#38bdf8'/></svg>"
"<div id='balances'>Alice: 1000 | Bob: 0</div>"
"<div id='status'>READY</div><div id='logs'>LOGS: 0</div>"
"<input id='amt' type='text' value=''/>"
"<button id='btn-transfer' onclick='doTransfer()'>Transfer</button>"
"<button id='btn-revert' onclick='doRevert()'>Test Revert</button><br>"
"<canvas id='cv' width='200' height='80' style='margin-top:10px'></canvas></div>"
"<script>"
"const cv=document.getElementById('cv'),ctx=cv.getContext('2d');"
"ctx.fillStyle='#224488';ctx.fillRect(0,0,200,80);"
"async function rpc(m,p){const r=await fetch('/rpc',{method:'POST',headers:{'Content-Type':'application/json'},"
"body:JSON.stringify({jsonrpc:'2.0',id:1,method:m,params:p})});return r.json();}"
"async function doTransfer(){const v=parseInt(document.getElementById('amt').value||'250',10);"
"const tx=await rpc('eth_sendTransaction',{from:'alice',to:'bob',amount:v});"
"document.getElementById('balances').innerText='Alice: '+tx.alice+' | Bob: '+tx.bob;"
"document.getElementById('status').innerText=tx.status;"
"document.getElementById('logs').innerText='LOGS: '+tx.logs+' LOG3 Transfer';"
"if(tx.status==='OK'){ctx.fillStyle='#16a34a';ctx.fillRect(0,0,200,80);}}"
"async function doRevert(){const tx=await rpc('eth_sendTransaction',{from:'bob',to:'alice',amount:9999});"
"document.getElementById('balances').innerText='Alice: '+tx.alice+' | Bob: '+tx.bob;"
"document.getElementById('status').innerText=tx.status;}"
"</script></body></html>";

static uint64_t parse_json_uint(const char *body, const char *key, uint64_t def) {
    const char *p = strstr(body, key);
    if (!p) return def;
    p += strlen(key);
    while (*p && (*p < '0' || *p > '9')) p++;
    if (!*p) return def;
    uint64_t v = 0;
    while (*p >= '0' && *p <= '9') { v = v * 10 + (uint64_t)(*p - '0'); p++; }
    return v;
}

static void send_http(sock_t c, const char *status, const char *ctype, const char *body, int body_len) {
    char hdr[512];
    int n = 0;
    n = append_str(hdr, n, sizeof(hdr), "HTTP/1.1 ");
    n = append_str(hdr, n, sizeof(hdr), status);
    n = append_str(hdr, n, sizeof(hdr), "\r\nContent-Type: ");
    n = append_str(hdr, n, sizeof(hdr), ctype);
    n = append_str(hdr, n, sizeof(hdr), "\r\nContent-Length: ");
    n = append_u64(hdr, n, sizeof(hdr), (uint64_t)body_len);
    n = append_str(hdr, n, sizeof(hdr), "\r\nConnection: close\r\n\r\n");
    sock_send(c, hdr, (size_t)n);
    if (body_len > 0) sock_send(c, body, (size_t)body_len);
}

static void handle_client(sock_t c) {
    char req[4096];
    int total = 0;
    while (total < (int)sizeof(req) - 1) {
        ssize_t r = sock_recv(c, req + total, (size_t)((int)sizeof(req) - 1 - total));
        if (r <= 0) break;
        total += (int)r;
        req[total] = 0;
        const char *hdr_end = strstr(req, "\r\n\r\n");
        if (hdr_end) {
            uint64_t cl = strstr(req, "Content-Length:") ? parse_json_uint(req, "Content-Length:", 0) : parse_json_uint(req, "content-length:", 0);
            int hdr_bytes = (int)((hdr_end + 4) - req);
            if (total >= hdr_bytes + (int)cl) break;
        }
    }
    if (total <= 0) { sock_close(c); return; }
    const char *body = strstr(req, "\r\n\r\n");
    body = body ? body + 4 : "";

    if (strncmp(req, "GET / ", 6) == 0) {
        send_http(c, "200 OK", "text/html; charset=utf-8", DAPP_HTML, (int)(sizeof(DAPP_HTML) - 1));
    } else if (strncmp(req, "GET /health ", 12) == 0) {
        const char hb[] = "{\"status\":\"ok\",\"chain\":\"la32-evm\"}";
        send_http(c, "200 OK", "application/json", hb, (int)(sizeof(hb) - 1));
    } else if (strncmp(req, "POST /rpc ", 10) == 0) {
        char resp[512];
        int n = 0;
        if (strstr(body, "eth_chainId")) {
            n = append_str(resp, n, sizeof(resp), "{\"jsonrpc\":\"2.0\",\"id\":1,\"result\":\"0x5852\"}");
        } else if (strstr(body, "eth_call")) {
            uint64_t addr = strstr(body, "bob") ? BOB_ADDR : ALICE_ADDR;
            uint64_t bal = evm_balance_of(addr);
            n = append_str(resp, n, sizeof(resp), "{\"jsonrpc\":\"2.0\",\"id\":1,\"balance\":");
            n = append_u64(resp, n, sizeof(resp), bal);
            n = append_str(resp, n, sizeof(resp), "}");
        } else if (strstr(body, "eth_sendTransaction")) {
            uint64_t from = strstr(body, "\"from\":\"bob\"") ? BOB_ADDR : ALICE_ADDR;
            uint64_t to = (from == ALICE_ADDR) ? BOB_ADDR : ALICE_ADDR;
            uint64_t amt = parse_json_uint(body, "\"amount\":", 250);
            evm_res_t tr = evm_transfer(from, to, amt, 100000);
            uint64_t ab = evm_balance_of(ALICE_ADDR);
            uint64_t bb = evm_balance_of(BOB_ADDR);
            n = append_str(resp, n, sizeof(resp), "{\"jsonrpc\":\"2.0\",\"id\":1,\"status\":\"");
            n = append_str(resp, n, sizeof(resp), tr.ok ? "OK" : (tr.reverted ? "REVERTED" : "FAIL"));
            n = append_str(resp, n, sizeof(resp), "\",\"alice\":");
            n = append_u64(resp, n, sizeof(resp), ab);
            n = append_str(resp, n, sizeof(resp), ",\"bob\":");
            n = append_u64(resp, n, sizeof(resp), bb);
            n = append_str(resp, n, sizeof(resp), ",\"logs\":");
            n = append_u64(resp, n, sizeof(resp), (uint64_t)g_world.log_cnt);
            n = append_str(resp, n, sizeof(resp), ",\"gas\":");
            n = append_u64(resp, n, sizeof(resp), tr.gas_used);
            n = append_str(resp, n, sizeof(resp), "}");
        } else {
            n = append_str(resp, n, sizeof(resp), "{\"jsonrpc\":\"2.0\",\"id\":1,\"logs\":");
            n = append_u64(resp, n, sizeof(resp), (uint64_t)g_world.log_cnt);
            n = append_str(resp, n, sizeof(resp), "}");
        }
        send_http(c, "200 OK", "application/json", resp, n);
    } else {
        const char nf[] = "{\"error\":\"not_found\"}";
        send_http(c, "404 Not Found", "application/json", nf, (int)(sizeof(nf) - 1));
    }
    sock_close(c);
}

static sock_t g_srv_fd = SOCK_INVALID;
static int g_srv_max_reqs = 6;

static void run_server_loop(void) {
    for (int i = 0; g_srv_max_reqs < 0 || i < g_srv_max_reqs; i++) {
        struct sockaddr_in ca;
        socklen_t cl = sizeof(ca);
        sock_t c = sys_accept(g_srv_fd, (struct sockaddr *)&ca, &cl);
        if (c == SOCK_INVALID) break;
        handle_client(c);
    }
    sock_close(g_srv_fd);
}

#if defined(_WIN32)
static DWORD WINAPI srv_thread(LPVOID arg) { (void)arg; run_server_loop(); return 0; }
#elif !defined(XR_FREESTANDING_MIPS64)
static void *srv_thread(void *arg) { (void)arg; run_server_loop(); return NULL; }
#endif

static int http_roundtrip(uint16_t port, const char *req, char *out, int cap) {
    sock_t s = sys_socket(AF_INET, SOCK_STREAM, 0);
    if (s == SOCK_INVALID) return -1;
    struct sockaddr_in sa;
    memset(&sa, 0, sizeof(sa));
    sa.sin_family = AF_INET;
    sa.sin_port = htons_u16(port);
    sa.sin_addr.s_addr = htonl_u32(0x7f000001U);
    if (sys_connect(s, (struct sockaddr *)&sa, sizeof(sa)) != 0) { sock_close(s); return -2; }
    sock_send(s, req, strlen(req));
    int tot = 0;
    while (tot < cap - 1) {
        ssize_t r = sock_recv(s, out + tot, (size_t)(cap - 1 - tot));
        if (r <= 0) break;
        tot += (int)r;
    }
    out[tot] = 0;
    sock_close(s);
    return tot;
}

static void verify_keccak(void) {
    uint8_t d[32]; char hx[65];
    keccak256((const uint8_t *)"", 0, d);
    append_hex(hx, 0, sizeof(hx), d, 32);
    if (strcmp(hx, "c5d2460186f7233c927e7db2dcc703c0e500b653ca82273b7bfad8045d85a470") != 0) exit_now(11);

    keccak256((const uint8_t *)"transfer(address,uint256)", 25, d);
    append_hex(hx, 0, sizeof(hx), d, 4);
    if (strcmp(hx, "a9059cbb") != 0) exit_now(12);

    keccak256((const uint8_t *)"balanceOf(address)", 18, d);
    append_hex(hx, 0, sizeof(hx), d, 4);
    if (strcmp(hx, "70a08231") != 0) exit_now(13);

    keccak256((const uint8_t *)"Transfer(address,address,uint256)", 33, d);
    append_hex(hx, 0, sizeof(hx), d, 32);
    if (strcmp(hx, "ddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef") != 0) exit_now(14);
    out_str("KECCAK256_VECTORS_PASS\n");
}

static void verify_evm_standalone(void) {
    init_world();
    if (evm_balance_of(ALICE_ADDR) != 1000 || evm_balance_of(BOB_ADDR) != 0) exit_now(21);
    evm_res_t r1 = evm_transfer(ALICE_ADDR, BOB_ADDR, 250, 100000);
    if (!r1.ok || r1.gas_used == 0) exit_now(22);
    if (evm_balance_of(ALICE_ADDR) != 750 || evm_balance_of(BOB_ADDR) != 250 || g_world.log_cnt != 1) exit_now(23);
    evm_res_t r2 = evm_transfer(BOB_ADDR, ALICE_ADDR, 9999, 100000);
    if (!r2.reverted || evm_balance_of(ALICE_ADDR) != 750 || evm_balance_of(BOB_ADDR) != 250 || g_world.log_cnt != 1) exit_now(24);
    evm_res_t r3 = evm_transfer(ALICE_ADDR, BOB_ADDR, 10, 500);
    if (!r3.oog || evm_balance_of(ALICE_ADDR) != 750 || evm_balance_of(BOB_ADDR) != 250) exit_now(25);
    out_str("EVM_ERC20_DEPLOY_TRANSFER_REVERT_PASS\n");
}

static void run_http_client_suite(uint16_t port) {
    char buf[4096];
    if (http_roundtrip(port, "GET / HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n", buf, sizeof(buf)) <= 0 || !strstr(buf, "XiRang EVM Contract Engine")) exit_now(31);
    if (http_roundtrip(port, "GET /health HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n", buf, sizeof(buf)) <= 0 || !strstr(buf, "\"la32-evm\"")) exit_now(32);
    const char *tx1 = "{\"jsonrpc\":\"2.0\",\"id\":1,\"method\":\"eth_sendTransaction\",\"params\":{\"from\":\"alice\",\"to\":\"bob\",\"amount\":250}}";
    char post1[512]; int pn = 0;
    pn = append_str(post1, pn, sizeof(post1), "POST /rpc HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: ");
    pn = append_u64(post1, pn, sizeof(post1), strlen(tx1));
    pn = append_str(post1, pn, sizeof(post1), "\r\n\r\n");
    pn = append_str(post1, pn, sizeof(post1), tx1);
    if (http_roundtrip(port, post1, buf, sizeof(buf)) <= 0 || !strstr(buf, "\"alice\":750") || !strstr(buf, "\"bob\":250")) exit_now(33);

    const char *qbob = "{\"jsonrpc\":\"2.0\",\"id\":1,\"method\":\"eth_call\",\"params\":{\"who\":\"bob\"}}";
    pn = 0;
    pn = append_str(post1, pn, sizeof(post1), "POST /rpc HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: ");
    pn = append_u64(post1, pn, sizeof(post1), strlen(qbob));
    pn = append_str(post1, pn, sizeof(post1), "\r\n\r\n");
    pn = append_str(post1, pn, sizeof(post1), qbob);
    if (http_roundtrip(port, post1, buf, sizeof(buf)) <= 0 || !strstr(buf, "\"balance\":250")) exit_now(34);

    const char *tx2 = "{\"jsonrpc\":\"2.0\",\"id\":1,\"method\":\"eth_sendTransaction\",\"params\":{\"from\":\"bob\",\"to\":\"alice\",\"amount\":9999}}";
    pn = 0;
    pn = append_str(post1, pn, sizeof(post1), "POST /rpc HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: ");
    pn = append_u64(post1, pn, sizeof(post1), strlen(tx2));
    pn = append_str(post1, pn, sizeof(post1), "\r\n\r\n");
    pn = append_str(post1, pn, sizeof(post1), tx2);
    if (http_roundtrip(port, post1, buf, sizeof(buf)) <= 0 || !strstr(buf, "\"REVERTED\"") || !strstr(buf, "\"alice\":750")) exit_now(35);

    if (http_roundtrip(port, "GET /missing HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n", buf, sizeof(buf)) <= 0 || !strstr(buf, "404 Not Found")) exit_now(36);
    out_str("HTTP_JSONRPC_EVM_PASS\n");
}

#if defined(XR_FREESTANDING_MIPS64)
void _start(void) {
    verify_keccak();
    verify_evm_standalone();
    init_world();
    g_srv_fd = sys_socket(AF_INET, SOCK_STREAM, 0);
    struct sockaddr_in sa; memset(&sa, 0, sizeof(sa));
    sa.sin_family = AF_INET; sa.sin_addr.s_addr = htonl_u32(0x7f000001U); sa.sin_port = 0;
    if (sys_bind(g_srv_fd, (struct sockaddr *)&sa, sizeof(sa)) != 0) exit_now(41);
    if (sys_listen(g_srv_fd, 8) != 0) exit_now(42);
    socklen_t sl = sizeof(sa);
    sys_getsockname(g_srv_fd, (struct sockaddr *)&sa, &sl);
    uint16_t port = ntohs_u16(sa.sin_port);
    long pid = mips_sc0(SYS_fork);
    if (pid == 0) {
        g_srv_max_reqs = 6;
        run_server_loop();
        exit_now(0);
    }
    struct timespec ts = {0, 20000000};
    mips_sc2(SYS_nanosleep, (long)&ts, 0);
    run_http_client_suite(port);
    int st = 0;
    mips_sc4(SYS_wait4, pid, (long)&st, 0, 0);
    out_str("EVM_HTTP_FULLSTACK_PASS\n");
    exit_now(0);
}
#else
int main(int argc, char **argv) {
#if defined(_WIN32)
    WSADATA wsa;
    if (WSAStartup(MAKEWORD(2, 2), &wsa) != 0) return 90;
#endif
    uint16_t req_port = 0;
    int serve_mode = 0;
    if (argc >= 3 && strcmp(argv[1], "--serve") == 0) {
        serve_mode = 1;
        req_port = (uint16_t)atoi(argv[2]);
    }

    if (!serve_mode) {
        verify_keccak();
        verify_evm_standalone();
    }
    init_world();

    g_srv_fd = sys_socket(AF_INET, SOCK_STREAM, 0);
    if (g_srv_fd == SOCK_INVALID) return 40;
    int opt = 1;
    sys_setsockopt(g_srv_fd, SOL_SOCKET, SO_REUSEADDR, &opt, sizeof(opt));
    struct sockaddr_in sa; memset(&sa, 0, sizeof(sa));
    sa.sin_family = AF_INET;
    sa.sin_addr.s_addr = htonl_u32(0x7f000001U);
    sa.sin_port = htons_u16(req_port);
    if (sys_bind(g_srv_fd, (struct sockaddr *)&sa, sizeof(sa)) != 0) return 41;
    if (sys_listen(g_srv_fd, 16) != 0) return 42;
    socklen_t sl = sizeof(sa);
    sys_getsockname(g_srv_fd, (struct sockaddr *)&sa, &sl);
    uint16_t port = ntohs_u16(sa.sin_port);

    if (serve_mode) {
        g_srv_max_reqs = -1;
        out_str("EVM_HTTP_SERVING port=");
        out_u64(port);
        out_str("\n");
        run_server_loop();
        return 0;
    }

    g_srv_max_reqs = 6;
#if defined(_WIN32)
    HANDLE th = CreateThread(NULL, 0, srv_thread, NULL, 0, NULL);
    run_http_client_suite(port);
    WaitForSingleObject(th, 5000);
    CloseHandle(th);
    WSACleanup();
#else
    pthread_t th;
    pthread_create(&th, NULL, srv_thread, NULL);
    run_http_client_suite(port);
    pthread_join(th, NULL);
#endif
    out_str("EVM_HTTP_FULLSTACK_PASS\n");
    return 0;
}
#endif

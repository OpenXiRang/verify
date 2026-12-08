#include <arpa/inet.h>
#include <assert.h>
#include <netinet/in.h>
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <sys/socket.h>
#include <unistd.h>

static uint16_t modbus_crc16(const uint8_t *buf, size_t len) {
    uint16_t crc = 0xFFFF;
    for (size_t i = 0; i < len; i++) {
        crc ^= buf[i];
        for (int b = 0; b < 8; b++) {
            crc = (crc & 1) ? (uint16_t)((crc >> 1) ^ 0xA001) : (uint16_t)(crc >> 1);
        }
    }
    return crc;
}

static uint16_t regs[16] = { 0x1122, 0x3344, 0x5566, 0x7788 };
static int srv_port = 0;

static void *mb_server(void *arg) {
    int lfd = *(int *)arg;
    int cfd = accept(lfd, NULL, NULL);
    assert(cfd >= 0);
    uint8_t req[64];
    for (int q = 0; q < 3; q++) {
        ssize_t n = recv(cfd, req, sizeof(req), 0);
        assert(n >= 12);
        uint8_t fc = req[7];
        uint16_t addr = (uint16_t)((req[8] << 8) | req[9]);
        uint16_t val = (uint16_t)((req[10] << 8) | req[11]);
        uint8_t rsp[64];
        memcpy(rsp, req, 4);
        rsp[4] = 0; rsp[6] = req[6];
        if (fc == 0x06 && addr < 16) {
            regs[addr] = val;
            memcpy(rsp, req, 12);
            send(cfd, rsp, 12, 0);
        } else if (fc == 0x03 && addr + val <= 16) {
            rsp[5] = (uint8_t)(3 + val * 2);
            rsp[7] = 0x03;
            rsp[8] = (uint8_t)(val * 2);
            for (int i = 0; i < val; i++) {
                rsp[9 + 2 * i] = (uint8_t)(regs[addr + i] >> 8);
                rsp[10 + 2 * i] = (uint8_t)(regs[addr + i] & 0xFF);
            }
            send(cfd, rsp, 9 + val * 2, 0);
        } else {
            rsp[5] = 3;
            rsp[7] = (uint8_t)(fc | 0x80);
            rsp[8] = 0x02; /* Illegal Data Address */
            send(cfd, rsp, 9, 0);
        }
    }
    close(cfd);
    return NULL;
}

int main(void) {
    /* 1. Modbus RTU CRC-16 frame check */
    uint8_t rtu[8] = { 0x01, 0x03, 0x00, 0x00, 0x00, 0x02, 0x00, 0x00 };
    uint16_t crc = modbus_crc16(rtu, 6);
    rtu[6] = (uint8_t)(crc & 0xFF);
    rtu[7] = (uint8_t)(crc >> 8);
    assert(modbus_crc16(rtu, 8) == 0);
    rtu[3] ^= 0x01;
    assert(modbus_crc16(rtu, 8) != 0);

    /* 2. Modbus TCP loopback FC06 -> FC03 -> illegal address exception */
    int lfd = socket(AF_INET, SOCK_STREAM, 0);
    assert(lfd >= 0);
    struct sockaddr_in sin = { .sin_family = AF_INET, .sin_addr.s_addr = htonl(INADDR_LOOPBACK), .sin_port = 0 };
    assert(bind(lfd, (struct sockaddr *)&sin, sizeof(sin)) == 0);
    socklen_t slen = sizeof(sin);
    assert(getsockname(lfd, (struct sockaddr *)&sin, &slen) == 0);
    srv_port = ntohs(sin.sin_port);
    assert(listen(lfd, 1) == 0);

    pthread_t th;
    assert(pthread_create(&th, NULL, mb_server, &lfd) == 0);

    int cfd = socket(AF_INET, SOCK_STREAM, 0);
    assert(cfd >= 0);
    struct sockaddr_in dst = { .sin_family = AF_INET, .sin_addr.s_addr = htonl(INADDR_LOOPBACK), .sin_port = htons((uint16_t)srv_port) };
    assert(connect(cfd, (struct sockaddr *)&dst, sizeof(dst)) == 0);

    uint8_t wreq[12] = { 0, 1, 0, 0, 0, 6, 1, 0x06, 0, 2, 0xCA, 0xFE };
    uint8_t rsp[64];
    assert(send(cfd, wreq, 12, 0) == 12);
    assert(recv(cfd, rsp, sizeof(rsp), 0) == 12);

    uint8_t rreq[12] = { 0, 2, 0, 0, 0, 6, 1, 0x03, 0, 2, 0, 1 };
    assert(send(cfd, rreq, 12, 0) == 12);
    assert(recv(cfd, rsp, sizeof(rsp), 0) == 11);
    assert(rsp[9] == 0xCA && rsp[10] == 0xFE);

    uint8_t ereq[12] = { 0, 3, 0, 0, 0, 6, 1, 0x03, 0, 99, 0, 1 };
    assert(send(cfd, ereq, 12, 0) == 12);
    assert(recv(cfd, rsp, sizeof(rsp), 0) == 9);
    assert(rsp[7] == 0x83 && rsp[8] == 0x02);

    close(cfd);
    pthread_join(th, NULL);
    close(lfd);
    printf("MODBUS_RTU_TCP_PASS\n");
    return 0;
}

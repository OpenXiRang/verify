#pragma once
// Reusable POSIX TCP remote_bitbang server for Verilator JTAG RTL harnesses.
#include <arpa/inet.h>
#include <netinet/in.h>
#include <sys/socket.h>
#include <unistd.h>

#include <cerrno>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <string>

template <typename TickFn>
int run_rbb_server(const std::string& port_file, TickFn&& tick_fn, int cycles_per_cmd = 12) {
    int srv = ::socket(AF_INET, SOCK_STREAM, 0);
    if (srv < 0) {
        std::perror("socket");
        return 1;
    }
    int opt = 1;
    ::setsockopt(srv, SOL_SOCKET, SO_REUSEADDR, &opt, sizeof(opt));

    sockaddr_in addr{};
    addr.sin_family = AF_INET;
    addr.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    addr.sin_port = 0;  // ephemeral port 0
    if (::bind(srv, reinterpret_cast<sockaddr*>(&addr), sizeof(addr)) < 0) {
        std::perror("bind");
        ::close(srv);
        return 1;
    }
    if (::listen(srv, 4) < 0) {
        std::perror("listen");
        ::close(srv);
        return 1;
    }

    socklen_t len = sizeof(addr);
    if (::getsockname(srv, reinterpret_cast<sockaddr*>(&addr), &len) < 0) {
        std::perror("getsockname");
        ::close(srv);
        return 1;
    }
    int port = ntohs(addr.sin_port);
    if (!port_file.empty()) {
        std::string tmp = port_file + ".tmp";
        std::ofstream ofs(tmp);
        ofs << port << "\n";
        ofs.close();
        std::rename(tmp.c_str(), port_file.c_str());
    }

    int tck = 0, tms = 0, tdi = 0, trst_n = 1, srst_n = 1;
    bool quit = false;
    while (!quit) {
        int cli = ::accept(srv, nullptr, nullptr);
        if (cli < 0) {
            if (errno == EINTR) continue;
            break;
        }
        char buf[1024];
        while (!quit) {
            ssize_t n = ::recv(cli, buf, sizeof(buf), 0);
            if (n <= 0) break;
            for (ssize_t i = 0; i < n && !quit; ++i) {
                char c = buf[i];
                if (c >= '0' && c <= '7') {
                    int v = c - '0';
                    tck = (v >> 2) & 1;
                    tms = (v >> 1) & 1;
                    tdi = v & 1;
                    tick_fn(tck, tms, tdi, trst_n, srst_n, cycles_per_cmd);
                } else if (c == 'r') {
                    trst_n = 1; srst_n = 1;
                    tick_fn(tck, tms, tdi, trst_n, srst_n, cycles_per_cmd);
                } else if (c == 's') {
                    trst_n = 1; srst_n = 0;
                    tick_fn(tck, tms, tdi, trst_n, srst_n, cycles_per_cmd);
                } else if (c == 't') {
                    trst_n = 0; srst_n = 1;
                    tick_fn(tck, tms, tdi, trst_n, srst_n, cycles_per_cmd);
                } else if (c == 'u') {
                    trst_n = 0; srst_n = 0;
                    tick_fn(tck, tms, tdi, trst_n, srst_n, cycles_per_cmd);
                } else if (c == 'R') {
                    int tdo = tick_fn(tck, tms, tdi, trst_n, srst_n, 1);
                    char ch = tdo ? '1' : '0';
                    if (::send(cli, &ch, 1, 0) <= 0) {
                        quit = true;
                        break;
                    }
                } else if (c == 'Q') {
                    quit = true;
                    break;
                }
            }
        }
        ::close(cli);
    }
    ::close(srv);
    return 0;
}

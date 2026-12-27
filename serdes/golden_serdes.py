"""Independent golden reference for OpenXiRang SerDes RNM co-simulation.

Covers:
  - Continuous lossy FIR ISI channel profiles (0/-6/-12/-20 dB) matching simbehav
  - Sign-Sign LMS equalizer convergence & vertical eye height metric (NRZ & PAM4)
  - GF(2^10) Reed-Solomon RS(528,514) / RS(544,514) (primitive poly 0x409)
  - IEEE 802.3 Clause 74 FireCode(2112,2080)
"""
from __future__ import annotations
import math

LOSS_TAPS = {
    0: [1.0, 0.0, 0.0, 0.0, 0.0, 0.0],
    1: [0.72, 0.21, 0.05, 0.02, 0.0, 0.0],
    2: [0.50, 0.30, 0.12, 0.05, 0.02, 0.01],
    3: [0.34, 0.30, 0.18, 0.10, 0.05, 0.03],
}

GF_PRIM = 0x409


def gf_tables():
    exp = [0] * 2048
    log = [0] * 1024
    x = 1
    for i in range(1023):
        exp[i] = x
        exp[i + 1023] = x
        log[x] = i
        x <<= 1
        if x & 0x400:
            x ^= GF_PRIM
    exp[2046] = exp[0]
    exp[2047] = exp[1]
    return exp, log


GF_EXP, GF_LOG = gf_tables()


def gf_mul(a: int, b: int) -> int:
    if a == 0 or b == 0:
        return 0
    return GF_EXP[GF_LOG[a] + GF_LOG[b]]


def gf_inv(a: int) -> int:
    if a == 0:
        raise ZeroDivisionError("GF(2^10) zero inverse")
    return GF_EXP[1023 - GF_LOG[a]]


def rs_syndromes(cw: list[int], two_t: int) -> list[int]:
    syn = [0] * two_t
    for sym in cw:
        for i in range(two_t):
            syn[i] = gf_mul(syn[i], GF_EXP[i]) ^ sym
    return syn


def rs_gen_poly(two_t: int) -> list[int]:
    g = [1]
    for i in range(two_t):
        ng = [0] * (len(g) + 1)
        root = GF_EXP[i]
        for j, c in enumerate(g):
            ng[j] ^= gf_mul(c, root)
            ng[j + 1] ^= c
        g = ng
    return g


def rs_encode(msg: list[int], two_t: int) -> list[int]:
    g = rs_gen_poly(two_t)
    # g is ascending [g0, g1, ..., g_{two_t}=1]
    rem = [0] * two_t
    for m in msg:
        fb = m ^ rem[-1]
        for i in range(two_t - 1, 0, -1):
            rem[i] = rem[i - 1] ^ gf_mul(fb, g[i])
        rem[0] = gf_mul(fb, g[0])
    return msg + list(reversed(rem))


def rs_correct(cw: list[int], two_t: int) -> tuple[list[int], int]:
    """Berlekamp-Massey + Chien search + Forney correction over GF(2^10)."""
    s = rs_syndromes(cw, two_t)
    if all(v == 0 for v in s):
        return list(cw), 0

    # Berlekamp-Massey
    c = [1]
    b = [1]
    L = 0
    m = 1
    bb = 1
    for n in range(two_t):
        d = s[n]
        for i in range(1, L + 1):
            if i < len(c):
                d ^= gf_mul(c[i], s[n - i])
        if d == 0:
            m += 1
        else:
            t_poly = list(c)
            coef = gf_mul(d, gf_inv(bb))
            needed = max(len(c), len(b) + m)
            c.extend([0] * (needed - len(c)))
            for i, bi in enumerate(b):
                c[i + m] ^= gf_mul(coef, bi)
            if 2 * L <= n:
                L = n + 1 - L
                b = t_poly
                bb = d
                m = 1
            else:
                m += 1

    # Chien search for error locations (power p from end)
    n_len = len(cw)
    err_pos = []
    for pos in range(n_len):
        pwr = n_len - 1 - pos
        x_inv = GF_EXP[(1023 - (pwr % 1023)) % 1023]
        acc = 0
        xp = 1
        for ci in c:
            acc ^= gf_mul(ci, xp)
            xp = gf_mul(xp, x_inv)
        if acc == 0:
            err_pos.append((pos, pwr))

    if len(err_pos) != L:
        return list(cw), -1

    # Omega(x) = S(x) * C(x) mod x^{2t}
    omega = [0] * two_t
    for i in range(two_t):
        for j, cj in enumerate(c):
            if i + j < two_t:
                omega[i + j] ^= gf_mul(s[i], cj)

    out = list(cw)
    for pos, pwr in err_pos:
        x_inv = GF_EXP[(1023 - (pwr % 1023)) % 1023]
        x_val = GF_EXP[pwr % 1023]
        num = 0
        xp = 1
        for oi in omega:
            num ^= gf_mul(oi, xp)
            xp = gf_mul(xp, x_inv)
        # Formal derivative C'(x) in char 2: odd terms only
        den = 0
        xp = 1
        for j in range(1, len(c), 2):
            den ^= gf_mul(c[j], xp)
            xp = gf_mul(xp, gf_mul(x_inv, x_inv))
        mag = gf_mul(num, gf_inv(den))
        # First root is alpha^0 = 1 -> multiply by x_val (Forney factor)
        mag = gf_mul(mag, x_val)
        out[pos] ^= mag

    if any(v != 0 for v in rs_syndromes(out, two_t)):
        return list(cw), -1
    return out, len(err_pos)


def firecode_parity(bits: list[int]) -> int:
    poly = (1 << 23) | (1 << 21) | (1 << 11) | (1 << 2) | 1
    lfsr = 0
    for b in bits:
        fb = (b & 1) ^ ((lfsr >> 31) & 1)
        lfsr = (lfsr << 1) & 0xFFFFFFFF
        if fb:
            lfsr ^= poly
    return lfsr


def channel_convolve(syms: list[float], profile: int) -> list[float]:
    taps = LOSS_TAPS[profile]
    out = []
    hist = [0.0] * len(taps)
    for s in syms:
        hist = [s] + hist[:-1]
        out.append(sum(t * h for t, h in zip(taps, hist)))
    return out


def eye_height_nrz(samples: list[float], refs: list[float]) -> float:
    hi = [y for y, r in zip(samples, refs) if r > 0]
    lo = [y for y, r in zip(samples, refs) if r < 0]
    if not hi or not lo:
        return 0.0
    return max(0.0, min(hi) - max(lo))


def eye_height_pam4(samples: list[float], refs: list[float]) -> float:
    levels = [-1.0, -1.0 / 3.0, 1.0 / 3.0, 1.0]
    buckets = {lv: [] for lv in levels}
    for y, r in zip(samples, refs):
        best = min(levels, key=lambda lv: abs(r - lv))
        buckets[best].append(y)
    gaps = []
    for a, b in zip(levels[:-1], levels[1:]):
        if not buckets[a] or not buckets[b]:
            return 0.0
        gaps.append(min(buckets[b]) - max(buckets[a]))
    return max(0.0, min(gaps))


def lms_dfe_eval(profile: int, pam4: bool, n_syms: int = 2000) -> dict:
    """Computes raw vs LMS-DFE converged vertical eye height on lossy channel."""
    import random
    rng = random.Random(20261227)
    levels = [-1.0, -1.0 / 3.0, 1.0 / 3.0, 1.0] if pam4 else [-1.0, 1.0]
    tx = [rng.choice(levels) for _ in range(n_syms)]
    rx = channel_convolve(tx, profile)

    taps = LOSS_TAPS[profile]
    raw_scale = 1.0 / taps[0]
    raw_eval = rx[200:]
    raw_eye = eye_height_pam4(raw_eval, tx[200:]) if pam4 else eye_height_nrz(raw_eval, tx[200:])

    # Adaptive 5-tap Sign-Sign LMS DFE canceling post-cursor ISI
    n_dfe = 5
    w = [0.0] * n_dfe
    d_hist = [0.0] * n_dfe
    eq_out = []
    for i, y in enumerate(rx):
        y_eq = raw_scale * y - sum(wi * di for wi, di in zip(w, d_hist))
        dec = min(levels, key=lambda lv: abs(y_eq - lv))
        err = y_eq - dec
        mu = 0.02 if i < 600 else 0.005
        for j in range(n_dfe):
            w[j] += mu * math.copysign(1.0, err) * d_hist[j]
        d_hist = [tx[i] if i < 600 else dec] + d_hist[:-1]
        eq_out.append(y_eq)

    eq_eval = eq_out[1000:]
    eq_eye = eye_height_pam4(eq_eval, tx[1000:]) if pam4 else eye_height_nrz(eq_eval, tx[1000:])
    ratio = (eq_eye / raw_eye) if raw_eye > 1e-6 else (10.0 if eq_eye > 0.2 else 0.0)
    return {
        "profile": profile,
        "pam4": pam4,
        "raw_eye": round(raw_eye, 4),
        "eq_eye": round(eq_eye, 4),
        "opening_ratio": round(ratio, 3),
        "taps": [round(wi, 4) for wi in w],
    }

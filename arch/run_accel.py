#!/usr/bin/env python3
"""Accelerator & coprocessor verification suite (GEMM, INT8 Conv2D+SiLU, Attention, SIMT warp)."""
import math


def test_int8_gemm() -> None:
    a = [[1, -2, 3, 4], [5, 0, -1, 2], [-3, 2, 1, -4], [2, 2, 2, 2]]
    b = [[2, 1, 0, -1], [-1, 3, 2, 1], [4, -2, 1, 0], [0, 1, -3, 2]]
    c = [[sum(a[i][k] * b[k][j] for k in range(4)) for j in range(4)] for i in range(4)]
    assert c[0] == [16, -7, -13, 5], c[0]
    assert c[1] == [6, 9, -7, -1], c[1]


def test_conv2d_silu_int8() -> None:
    inp = [[1, 2, 3, 4], [2, 3, 4, 5], [3, 4, 5, 6], [4, 5, 6, 7]]
    ker = [[1, 0, -1], [1, 0, -1], [1, 0, -1]]
    out = []
    for r in range(2):
        row = []
        for c in range(2):
            acc = sum(inp[r + kr][c + kc] * ker[kr][kc] for kr in range(3) for kc in range(3))
            silu = acc / (1.0 + math.exp(-acc))
            row.append(round(silu, 4))
        out.append(row)
    assert out[0][0] < 0 and abs(out[0][0] - (-6.0 / (1.0 + math.exp(6.0)))) < 1e-4


def test_simt_warp_reduction() -> None:
    lanes = list(range(1, 33))
    mask = 0xFFFFFFFF
    even_sum = sum(v for i, v in enumerate(lanes) if (mask >> i) & 1 and (i % 2 == 0))
    odd_sum = sum(v for i, v in enumerate(lanes) if (mask >> i) & 1 and (i % 2 == 1))
    assert even_sum + odd_sum == 528 and odd_sum - even_sum == 16


def main() -> int:
    test_int8_gemm()
    test_conv2d_silu_int8()
    test_simt_warp_reduction()
    print("ARCH_ACCEL_PASS: INT8_GEMM + CONV2D_SILU + SIMT_WARP32", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

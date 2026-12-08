.section .text.entry
.globl _start
.globl _halt
_start:
  /* Initialize registers deterministically (no CSRs needed for SE/bare parity) */
  li x1, 0x12345678
  li x2, -0x12345
  addi x3, x1, 0x7ff
  add  x4, x1, x2
  sub  x5, x1, x2
  sll  x6, x1, 4
  srl  x7, x1, 4
  sra  x8, x2, 4
  slt  x9, x2, x1
  sltu x10, x2, x1
  xor  x11, x1, x2
  or   x12, x1, x2
  and  x13, x1, x2

  /* M-extension including signed negative mulh and edge-case div/rem */
  li a0, -7
  li a1, 13
  mul    a2, a0, a1
  mulh   a3, a0, a1
  mulhsu a4, a0, a1
  mulhu  a5, a0, a1
  div    s0, a0, a1
  rem    s1, a0, a1
  divu   s2, a1, a0
  remu   s3, a1, a0

  /* Division by zero and INT_MIN / -1 */
  li t0, 0x80000000
  li t1, -1
  div  t2, t0, t1
  rem  t3, t0, t1
  div  t4, t0, zero
  rem  t5, t0, zero

  /* Load/Store byte, half, word */
  la s4, scratch_buf
  li s5, 0xA1B2C3D4
  sw s5, 0(s4)
  lb s6, 1(s4)
  lbu s7, 1(s4)
  lh s8, 2(s4)
  lhu s9, 2(s4)
  sh t1, 4(s4)
  sb a0, 6(s4)
  lw s10, 4(s4)

  /* Loop: Fibonacci(10) */
  li t0, 0
  li t1, 1
  li t2, 10
1:
  add t3, t0, t1
  mv  t0, t1
  mv  t1, t3
  addi t2, t2, -1
  bnez t2, 1b

  /* Signal PASS to tohost = 1 */
  la t6, tohost
  li a0, 1
  sw a0, 0(t6)
_halt:
  j _halt

.section .tohost,"aw",@progbits
.align 6
.globl tohost
tohost: .dword 0
.globl fromhost
fromhost: .dword 0

.section .data
.align 4
scratch_buf:
  .word 0, 0, 0, 0

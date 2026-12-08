.section .text.entry
.globl _start
_start:
  /* Base extension: sbi_get_spec_version (EID=0x10, FID=0) */
  li a7, 0x10
  li a6, 0
  ecall
  mv s0, a1

  /* sbi_get_impl_id (EID=0x10, FID=1) */
  li a7, 0x10
  li a6, 1
  ecall
  mv s1, a1

  /* Print "SBI_SPEC=" + hex + " SBI_IMPL=" + hex */
  la a0, msg_spec
  jal ra, puts
  mv a0, s0
  jal ra, puthex
  la a0, msg_impl
  jal ra, puts
  mv a0, s1
  jal ra, puthex
  la a0, msg_nl
  jal ra, puts

  /* Test TIME extension (EID=0x54494D45, FID=0) */
  li a7, 0x54494D45
  li a6, 0
  rdtime t0
  addi a0, t0, 1000
  ecall

  la a0, msg_pass
  jal ra, puts

  /* SRST shutdown (EID=0x53525354, FID=0, type=0, reason=0) */
  li a7, 0x53525354
  li a6, 0
  li a0, 0
  li a1, 0
  ecall

  /* Fallback sifive,test0 syscon poweroff 0x100000 = 0x5555 */
  li t0, 0x100000
  li t1, 0x5555
  sw t1, 0(t0)
1:
  wfi
  j 1b

puts:
  mv t2, a0
  mv t3, ra
2:
  lbu a0, 0(t2)
  beqz a0, 3f
  li a7, 0x01
  li a6, 0
  ecall
  addi t2, t2, 1
  j 2b
3:
  jr t3

puthex:
  mv t2, a0
  mv t3, ra
  li t4, 28
4:
  srl t5, t2, t4
  andi t5, t5, 0xf
  li t6, 10
  blt t5, t6, 5f
  addi a0, t5, ('a' - 10)
  j 6f
5:
  addi a0, t5, '0'
6:
  li a7, 0x01
  li a6, 0
  ecall
  addi t4, t4, -4
  bgez t4, 4b
  jr t3

.section .rodata
msg_spec: .asciz "SBI_SPEC=0x"
msg_impl: .asciz " SBI_IMPL=0x"
msg_nl:   .asciz "\n"
msg_pass: .asciz "SBI_PROBE_PASS\n"

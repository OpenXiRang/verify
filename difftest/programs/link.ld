OUTPUT_ARCH("riscv")
ENTRY(_start)
SECTIONS {
  . = 0x80000000;
  .text : { *(.text.entry) *(.text*) }
  .rodata : { *(.rodata*) }
  .data : { *(.data*) }
  . = 0x80001000;
  .tohost : { *(.tohost) }
  .bss : { *(.bss*) }
}

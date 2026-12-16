package openxirang

import chisel3._

class XrChiselCnt extends Module {
  val io = IO(new Bundle {
    val en = Input(Bool())
    val cnt = Output(UInt(4.W))
  })
  val r = RegInit(0.U(4.W))
  when(io.en) {
    r := Mux(r === 9.U, 0.U, r + 1.U)
  }
  io.cnt := r
  assert(r <= 9.U)
}

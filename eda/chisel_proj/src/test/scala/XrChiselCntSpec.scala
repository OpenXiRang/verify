package openxirang

import chisel3._
import chiseltest._
import chiseltest.formal._
import org.scalatest.flatspec.AnyFlatSpec

class XrChiselCntSpec extends AnyFlatSpec with ChiselScalatestTester with Formal {
  behavior.of("XrChiselCnt")

  it should "wrap 9 -> 0 under Verilator" in {
    test(new XrChiselCnt).withAnnotations(Seq(VerilatorBackendAnnotation)) { dut =>
      dut.io.en.poke(true)
      for (i <- 0 until 12) {
        dut.io.cnt.expect((i % 10).U)
        dut.clock.step()
      }
    }
  }

  it should "pass formal BoundedCheck with btormc" in {
    verify(new XrChiselCnt, Seq(BoundedCheck(12), BtormcEngineAnnotation))
  }
}

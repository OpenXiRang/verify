package openxirang

import org.scalatest.funsuite.AnyFunSuite
import spinal.core._
import spinal.core.formal._
import spinal.core.sim._

class XrSpinalCntSpec extends AnyFunSuite {
  test("SpinalHDL Verilator sim wraps 9 -> 0") {
    SimConfig.withVerilator.compile(new XrSpinalCnt).doSim { dut =>
      dut.clockDomain.forkStimulus(10)
      dut.io.en #= true
      dut.clockDomain.waitSampling()
      for (i <- 0 until 12) {
        assert(dut.io.cnt.toInt == (i % 10))
        dut.clockDomain.waitSampling()
      }
    }
  }

  test("SpinalHDL formal BMC with SymbiYosys") {
    FormalConfig
      .withBMC(12)
      .doVerify(new Component {
        val dut = FormalDut(new XrSpinalCnt)
        assumeInitial(clockDomain.isResetActive)
        anyseq(dut.io.en)
      })
  }
}

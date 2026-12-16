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
    val cfg = SpinalConfig(
      defaultConfigForClockDomains = ClockDomainConfig(resetKind = SYNC)
    ).includeFormal
    FormalConfig
      .withConfig(cfg)
      .withBMC(12)
      .withEngies(Seq(SmtBmc(solver = SmtBmcSolver.Z3)))
      .withDebug
      .doVerify(new Component {
        val dut = FormalDut(new XrSpinalCnt)
        assumeInitial(ClockDomain.current.isResetActive)
        anyseq(dut.io.en)
        when(pastValidAfterReset()) {
          spinal.core.assert(dut.io.cnt <= 9)
        }
      })
  }
}

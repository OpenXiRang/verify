package openxirang

import spinal.core._
import spinal.core.formal._

class XrSpinalCnt extends Component {
  val io = new Bundle {
    val en = in Bool ()
    val cnt = out UInt (4 bits)
  }
  val r = Reg(UInt(4 bits)) init 0
  when(io.en) {
    when(r === 9) {
      r := 0
    } otherwise {
      r := r + 1
    }
  }
  io.cnt := r
  GenerationFlags.formal {
    when(pastValidAfterReset()) {
      assert(r <= 9)
    }
  }
}

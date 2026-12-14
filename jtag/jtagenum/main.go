package main

import (
	"bufio"
	"flag"
	"fmt"
	"net"
	"os"
	"time"
)

type rbbClient struct {
	conn net.Conn
	r    *bufio.Reader
	w    *bufio.Writer
}

func dialRBB(addr string) (*rbbClient, error) {
	var conn net.Conn
	var err error
	for i := 0; i < 40; i++ {
		conn, err = net.DialTimeout("tcp", addr, 2*time.Second)
		if err == nil {
			break
		}
		time.Sleep(50 * time.Millisecond)
	}
	if err != nil {
		return nil, err
	}
	return &rbbClient{
		conn: conn,
		r:    bufio.NewReader(conn),
		w:    bufio.NewWriter(conn),
	}, nil
}

func (c *rbbClient) close(sendQuit bool) {
	if sendQuit {
		_ = c.w.WriteByte('Q')
		_ = c.w.Flush()
	}
	_ = c.conn.Close()
}

func (c *rbbClient) bit(tck, tms, tdi int) error {
	ch := byte('0' + ((tck & 1) << 2) | ((tms & 1) << 1) | (tdi & 1))
	return c.w.WriteByte(ch)
}

func (c *rbbClient) clock(tms, tdi int) (int, error) {
	if err := c.bit(0, tms, tdi); err != nil {
		return 0, err
	}
	if err := c.w.WriteByte('R'); err != nil {
		return 0, err
	}
	if err := c.bit(1, tms, tdi); err != nil {
		return 0, err
	}
	if err := c.w.Flush(); err != nil {
		return 0, err
	}
	b, err := c.r.ReadByte()
	if err != nil {
		return 0, err
	}
	if b == '1' {
		return 1, nil
	}
	return 0, nil
}

func (c *rbbClient) tlrReset() error {
	for i := 0; i < 6; i++ {
		if _, err := c.clock(1, 0); err != nil {
			return err
		}
	}
	// Move to Run-Test/Idle
	_, err := c.clock(0, 0)
	return err
}

func (c *rbbClient) shiftIR(ir uint64, width int, pauseAfter bool) (uint64, error) {
	// From RTI: Select-DR(1) -> Select-IR(1) -> Capture-IR(0) -> Shift-IR(0)
	for _, tms := range []int{1, 1, 0, 0} {
		if _, err := c.clock(tms, 0); err != nil {
			return 0, err
		}
	}
	var cap uint64
	for i := 0; i < width; i++ {
		tms := 0
		if i == width-1 {
			tms = 1 // Exit1-IR
		}
		tdo, err := c.clock(tms, int((ir>>uint(i))&1))
		if err != nil {
			return 0, err
		}
		cap |= uint64(tdo) << uint(i)
	}
	if pauseAfter {
		// Exit1-IR -> Pause-IR(0) -> Exit2-IR(1) -> Update-IR(1) -> RTI(0)
		for _, tms := range []int{0, 1, 1, 0} {
			if _, err := c.clock(tms, 0); err != nil {
				return 0, err
			}
		}
	} else {
		// Exit1-IR -> Update-IR(1) -> RTI(0)
		for _, tms := range []int{1, 0} {
			if _, err := c.clock(tms, 0); err != nil {
				return 0, err
			}
		}
	}
	return cap, nil
}

func (c *rbbClient) shiftDR(dr uint64, width int, pauseAfter bool) (uint64, error) {
	// From RTI: Select-DR(1) -> Capture-DR(0) -> Shift-DR(0)
	for _, tms := range []int{1, 0, 0} {
		if _, err := c.clock(tms, 0); err != nil {
			return 0, err
		}
	}
	var cap uint64
	for i := 0; i < width; i++ {
		tms := 0
		if i == width-1 {
			tms = 1 // Exit1-DR
		}
		tdo, err := c.clock(tms, int((dr>>uint(i))&1))
		if err != nil {
			return 0, err
		}
		cap |= uint64(tdo) << uint(i)
	}
	if pauseAfter {
		// Exit1-DR -> Pause-DR(0) -> Exit2-DR(1) -> Update-DR(1) -> RTI(0)
		for _, tms := range []int{0, 1, 1, 0} {
			if _, err := c.clock(tms, 0); err != nil {
				return 0, err
			}
		}
	} else {
		for _, tms := range []int{1, 0} {
			if _, err := c.clock(tms, 0); err != nil {
				return 0, err
			}
		}
	}
	return cap, nil
}

func (c *rbbClient) dmiOp(abits int, op uint64, addr uint64, data uint32) (uint32, uint64, error) {
	width := abits + 34
	val := (addr << 34) | (uint64(data) << 2) | (op & 3)
	if _, err := c.shiftDR(val, width, false); err != nil {
		return 0, 0, err
	}
	// Run a few idle cycles then capture response with NOP (op=0)
	for i := 0; i < 16; i++ {
		if _, err := c.clock(0, 0); err != nil {
			return 0, 0, err
		}
	}
	rsp, err := c.shiftDR(0, width, false)
	if err != nil {
		return 0, 0, err
	}
	return uint32((rsp >> 2) & 0xffffffff), rsp & 3, nil
}

func must(err error) {
	if err != nil {
		fmt.Fprintf(os.Stderr, "jtagenum error: %v\n", err)
		os.Exit(1)
	}
}

func main() {
	addr := flag.String("addr", "", "host:port of remote_bitbang server")
	expID := flag.Uint64("idcode", 0, "expected 32-bit JTAG IDCODE")
	quitOnExit := flag.Bool("quit", false, "send Q to server on exit")
	flag.Parse()
	if *addr == "" {
		fmt.Fprintln(os.Stderr, "missing --addr")
		os.Exit(2)
	}

	cli, err := dialRBB(*addr)
	must(err)
	defer cli.close(*quitOnExit)

	// 1. TLR reset + default IDCODE scan
	must(cli.tlrReset())
	id0, err := cli.shiftDR(0, 32, true) // exercises Pause-DR & Exit2-DR
	must(err)
	if (id0 & 1) != 1 {
		fmt.Fprintf(os.Stderr, "IDCODE LSB must be 1 per IEEE 1149.1, got 0x%08x\n", id0)
		os.Exit(1)
	}
	if *expID != 0 && uint32(id0) != uint32(*expID) {
		fmt.Fprintf(os.Stderr, "IDCODE mismatch: got 0x%08x expected 0x%08x\n", uint32(id0), uint32(*expID))
		os.Exit(1)
	}
	fmt.Printf("[JTAGENUM] IDCODE=0x%08x (JEDEC LSB=1 OK)\n", uint32(id0))

	// 2. IR length auto-discovery (go-jtagenum style: flush IR with 1s, shift 0 + sentinel 1)
	must(cli.tlrReset())
	for _, tms := range []int{1, 1, 0, 0} {
		_, err = cli.clock(tms, 0)
		must(err)
	}
	for i := 0; i < 32; i++ {
		_, err = cli.clock(0, 1)
		must(err)
	}
	irLen := 0
	for i := 0; i < 32; i++ {
		tdi := 0
		if i == 0 {
			tdi = 1
		}
		tdo, err := cli.clock(0, tdi)
		must(err)
		if tdo == 1 && i > 0 {
			// Skip initial flushed 1s, find our 1 after 0s? Better: flush 0s then send 1!
			_ = tdo
		}
		_ = irLen
	}
	// Clean IR length discovery: flush 32 zeros, then shift in 1 and count cycles until 1 emerges
	must(cli.tlrReset())
	for _, tms := range []int{1, 1, 0, 0} {
		_, err = cli.clock(tms, 0)
		must(err)
	}
	for i := 0; i < 32; i++ {
		_, err = cli.clock(0, 0)
		must(err)
	}
	for i := 0; i < 32; i++ {
		tdo, err := cli.clock(0, 1)
		must(err)
		if tdo == 1 {
			irLen = i
			break
		}
	}
	if irLen != 5 {
		fmt.Fprintf(os.Stderr, "Expected IRLEN=5, discovered %d\n", irLen)
		os.Exit(1)
	}
	fmt.Printf("[JTAGENUM] IRLEN=%d auto-discovered\n", irLen)

	// 3. BYPASS (0x1F) + Invalid IR (0x0A -> BYPASS) 1-bit shift verification
	must(cli.tlrReset())
	for _, irVal := range []uint64{0x1f, 0x0a} {
		_, err = cli.shiftIR(irVal, 5, true) // also exercises Pause-IR & Exit2-IR
		must(err)
		// Shift 33 bits: pattern 0xA5A55A5A with 1 extra bit -> expect 1-bit delayed pattern
		pat := uint64(0x1a5a55a5a)
		capDR, err := cli.shiftDR(pat, 34, false)
		must(err)
		got := (capDR >> 1) & 0xffffffff
		if got != (pat & 0xffffffff) {
			fmt.Fprintf(os.Stderr, "BYPASS (IR=0x%02x) mismatch: got 0x%08x exp 0x%08x\n", irVal, got, pat&0xffffffff)
			os.Exit(1)
		}
	}
	fmt.Println("[JTAGENUM] BYPASS + unimplemented-IR fallback 1-bit chain OK")

	// 4. Mid-shift 5xTMS=1 abort recovery -> IDCODE restored
	for _, tms := range []int{1, 0, 0} {
		_, err = cli.clock(tms, 0)
		must(err)
	}
	_, err = cli.clock(0, 1)
	must(err)
	must(cli.tlrReset())
	idAfterAbort, err := cli.shiftDR(0, 32, false)
	must(err)
	if uint32(idAfterAbort) != uint32(id0) {
		fmt.Fprintf(os.Stderr, "Mid-shift abort failed to restore IDCODE: 0x%08x\n", uint32(idAfterAbort))
		os.Exit(1)
	}
	fmt.Println("[JTAGENUM] Mid-shift TLR abort recovery OK")

	// 5. RISC-V DTMCS (0x10) + DMI (0x11) + cmderr negative test
	_, err = cli.shiftIR(0x10, 5, false)
	must(err)
	dtmcs, err := cli.shiftDR(0, 32, false)
	must(err)
	ver := dtmcs & 0xf
	abits := int((dtmcs >> 4) & 0x3f)
	if ver != 1 || abits < 6 {
		fmt.Fprintf(os.Stderr, "Unexpected DTMCS=0x%08x (ver=%d abits=%d)\n", uint32(dtmcs), ver, abits)
		os.Exit(1)
	}
	fmt.Printf("[JTAGENUM] DTMCS=0x%08x (version=%d abits=%d)\n", uint32(dtmcs), ver, abits)

	_, err = cli.shiftIR(0x11, 5, false)
	must(err)
	// Activate DM (dmcontrol.dmactive = 1)
	_, op, err := cli.dmiOp(abits, 2, 0x10, 0x00000001)
	must(err)
	if op != 0 {
		fmt.Fprintf(os.Stderr, "DMI write dmcontrol failed op=%d\n", op)
		os.Exit(1)
	}
	dmstatus, op, err := cli.dmiOp(abits, 1, 0x11, 0)
	must(err)
	if op != 0 || (dmstatus&0xf) < 2 {
		fmt.Fprintf(os.Stderr, "Unexpected dmstatus=0x%08x op=%d\n", dmstatus, op)
		os.Exit(1)
	}
	// Write/readback data0 (0x04)
	_, _, err = cli.dmiOp(abits, 2, 0x04, 0xCAFEBABE)
	must(err)
	d0, _, err := cli.dmiOp(abits, 1, 0x04, 0)
	must(err)
	if d0 != 0xCAFEBABE {
		fmt.Fprintf(os.Stderr, "DMI data0 readback mismatch: got 0x%08x\n", d0)
		os.Exit(1)
	}
	// Negative test: issue unsupported abstract command (cmdtype=7) -> expect cmderr != 0, then clear via W1C
	_, _, err = cli.dmiOp(abits, 2, 0x17, 0x07000000)
	must(err)
	acs, _, err := cli.dmiOp(abits, 1, 0x16, 0)
	must(err)
	if ((acs >> 8) & 0x7) == 0 {
		fmt.Fprintf(os.Stderr, "Expected non-zero cmderr for invalid cmdtype=7, got abstractcs=0x%08x\n", acs)
		os.Exit(1)
	}
	_, _, err = cli.dmiOp(abits, 2, 0x16, 0x00000700)
	must(err)
	acs2, _, err := cli.dmiOp(abits, 1, 0x16, 0)
	must(err)
	if ((acs2 >> 8) & 0x7) != 0 {
		fmt.Fprintf(os.Stderr, "Expected cmderr cleared to 0, got abstractcs=0x%08x\n", acs2)
		os.Exit(1)
	}
	fmt.Printf("[JTAGENUM] DMI dmstatus=0x%08x data0=0x%08x cmderr-negative+W1C OK\n", dmstatus, d0)
}

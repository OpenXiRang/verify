<div align="center">

<h1>verify</h1>

<a href="https://github.com/OpenXiRang/xrspec"><img alt="spec" src="https://img.shields.io/badge/spec-v2.1.0-4C6A92?style=flat-square"></a>
<img alt="layer" src="https://img.shields.io/badge/layer-X--Verify-2E3440?style=flat-square">
<a href="LICENSE-MIT"><img alt="MIT" src="https://img.shields.io/badge/MIT-5E81AC?style=flat-square"></a>
<a href="LICENSE-APACHE"><img alt="Apache-2.0" src="https://img.shields.io/badge/Apache--2.0-6D8CB5?style=flat-square"></a>
<a href="LICENSE-MULAN"><img alt="MulanPSL-2.0" src="https://img.shields.io/badge/MulanPSL--2.0-8FC6D6?style=flat-square"></a>

<sub>Boot · Diff · Prove - OS, RTOS, 5-arch ISA, difftest, and unbounded formal verification.</sub>

</div>

<hr>

<h3>Suites</h3>

<div align="center">
<table>
<tr><th align="center" valign="middle"><small><small>Domain</small></small></th><th align="center" valign="middle"><small><small>Profiles</small></small></th><th align="center" valign="middle"><small><small>Scope</small></small></th></tr>
<tr><td align="center" valign="middle"><small><small>VHDL-2008</small></small></td><td align="center" valign="middle"><small><small><code>vhdl</code></small></small></td><td align="center" valign="middle"><small><small>GHDL + NVC dual simulation</small></small></td></tr>
<tr><td align="center" valign="middle"><small><small>SBI &amp; Drivers</small></small></td><td align="center" valign="middle"><small><small><code>opensbi</code> · <code>rustsbi</code> · <code>drivers</code></small></small></td><td align="center" valign="middle"><small><small>OpenSBI + U-Boot, RustSBI, CLINT/PLIC/GRTC/VirtIO</small></small></td></tr>
<tr><td align="center" valign="middle"><small><small>OS &amp; eBPF</small></small></td><td align="center" valign="middle"><small><small><code>linux</code> · <code>freebsd</code> · <code>sys_caps</code> · <code>ebpf</code> · <code>userspace_full</code> · <code>containers_p8s</code></small></small></td><td align="center" valign="middle"><small><small>Linux SMP, FreeBSD, verifier/BTF XDP/io_uring/cgroup2/seccomp, BusyBox/Go/Rust, Prometheus</small></small></td></tr>
<tr><td align="center" valign="middle"><small><small>Ecosystem OS &amp; NOS</small></small></td><td align="center" valign="middle"><small><small><code>openharmony_std</code> · <code>proxmox_ve</code> · <code>redox</code> · <code>plan9_9front</code> · <code>haiku</code> · <code>illumos</code> · <code>bsdrp</code> · <code>opnsense</code> · <code>vyos</code></small></small></td><td align="center" valign="middle"><small><small>9-image push-gated matrix: Oniro 7.0.5, Proxmox VE 9.3, Redox 0.5.12, 9front, Haiku R1b5, OmniOS r151060, BSDRP 2.4, OPNsense 25.7, VyOS</small></small></td></tr>
<tr><td align="center" valign="middle"><small><small>Distros &amp; Heavy</small></small></td><td align="center" valign="middle"><small><small><code>ubuntu_systemd</code> · <code>buildroot</code> · <code>openkylin</code> · <code>openruyi</code> · <code>windows_server</code> · <code>tgoskits_smoke</code></small></small></td><td align="center" valign="middle"><small><small>Ubuntu 26.04 systemd, Buildroot, openKylin, openRuyi, Server 2025 UEFI GOP, ArceOS/AxVM smoke</small></small></td></tr>
<tr><td align="center" valign="middle"><small><small>TUI &amp; GUI</small></small></td><td align="center" valign="middle"><small><small><code>tui_pyte</code> · <code>gui_x11_wayland</code> · <code>gui_toolkits</code> · <code>gui_webkit</code> &middot; <code>web_browser_evm</code></small></small></td><td align="center" valign="middle"><small><small><code>pyte</code> curses/tmux/htop/vim, Xvfb+Weston, Tcl/Tk+Qt6, WebKitGTK + Playwright Chromium/Firefox EVM dApp JS/Canvas/input</small></small></td></tr>
<tr><td align="center" valign="middle"><small><small>Win · macOS · Android</small></small></td><td align="center" valign="middle"><small><small><code>windows_native</code> · <code>reactos_nt</code> · <code>macos_native</code> · <code>android</code></small></small></td><td align="center" valign="middle"><small><small>Win2025/Win11-ARM GDI+WDM <code>.sys</code>, ReactOS NT QEMU, macOS kqueue/Mach/IOKit/WebKit, 4-layer Android 15 AOSP + RV64 Bionic + signed APK</small></small></td></tr>
<tr><td align="center" valign="middle"><small><small>RTOS &amp; seL4 (16)</small></small></td><td align="center" valign="middle"><small><small><code>freertos</code> · <code>embassy</code> · <code>openharmony</code> · <code>threadx</code> · <code>rtthread</code> · <code>nuttx</code> · <code>zephyr</code> · <code>ucos2</code> · <code>ucos3</code> · <code>contiki</code> · <code>tencentos</code> · <code>riot</code> · <code>rtems</code> · <code>sel4</code> · <code>sel4_microkit</code> · <code>rtos_bench</code></small></small></td><td align="center" valign="middle"><small><small>16 open kernels incl. 6-subsys UP+SMP seL4, 4-PD Microkit 2.4.0 sDDF &amp; VxWorks/QNX parity benchmarks</small></small></td></tr>
<tr><td align="center" valign="middle"><small><small>Carrier &amp; Open NOS</small></small></td><td align="center" valign="middle"><small><small><code>open_nos</code> · <code>sonic_carrier</code></small></small></td><td align="center" valign="middle"><small><small>OpenWrt 25.12 + OpenWISP + nftables, FRR 10.5 &lt;-&gt; BIRD 2.18 eBGP + SONiC Redis/VXLAN Clos + 3-router OSPFv2/BFD failover</small></small></td></tr>
<tr><td align="center" valign="middle"><small><small>Boot, VMM &amp; Topo</small></small></td><td align="center" valign="middle"><small><small><code>boot_matrix</code> · <code>oss_vmm</code> · <code>nested_vmm</code> · <code>topo_amp</code> · <code>topo_noc</code> · <code>qemu11</code> · <code>sim_engines</code></small></small></td><td align="center" valign="middle"><small><small>OpenSBI/RustSBI/ACPI DSDT/U-Boot 2025.10 sha256+ FIT/4-arch EDK2 UEFI, RV-H Type-1 VMM, AMP/NoC, QEMU 11, Spike/gem5</small></small></td></tr>
<tr><td align="center" valign="middle"><small><small>Difftest &amp; RTL Topo</small></small></td><td align="center" valign="middle"><small><small><code>difftest</code> · <code>difftest_gem5</code> · <code>multiarch</code> · <code>topo_ip_diff</code></small></small></td><td align="center" valign="middle"><small><small>5-ISA RTL vs Spike/QEMU/gem5, 5-ISA coherent CohBus/NoC SMP, compiled-RTL 2x2 NoC + mutant kill &amp; flagship/bridge/xbar assembly</small></small></td></tr>
<tr><td align="center" valign="middle"><small><small>5-Arch ISA</small></small></td><td align="center" valign="middle"><small><small><code>arch_all</code></small></small></td><td align="center" valign="middle"><small><small>RV, LA, MP, AA, XX compliance &amp; extensions</small></small></td></tr>
<tr><td align="center" valign="middle"><small><small>Formal &amp; Signoff</small></small></td><td align="center" valign="middle"><small><small><code>formal_v3_prove</code> · <code>formal_all_l4</code> · <code>sdf_gls</code></small></small></td><td align="center" valign="middle"><small><small>Zero-shadow <code>AssemblyIR x TickIR -&gt; Lean 4</code> (<code>OxrLean.{BurchDill,CohDir,OooRob,MultiArch,SocCompose}</code> 5-ISA + MESI + ROB + SoC refinement + 181-pkg org formal sweep + 6-design solver scaling + 11/11 HDL matrix) + 109/109 (79/79 script + pkg .sby) 100% unbounded <code>mode prove</code> (0 BMC) + 102 v3 proofs + 15/15 3-PDK PnR receipts + 42+ RTL mutation kills</small></small></td></tr>
<tr><td align="center" valign="middle"><small><small>JTAG &amp; MKLink</small></small></td><td align="center" valign="middle"><small><small><code>jtag_debug</code> · <code>mklink_probe</code></small></small></td><td align="center" valign="middle"><small><small>IEEE 1149.1 <code>jtagenum</code>, OpenOCD, <code>gdb</code> RSP, unbounded TAP prove, live Verilator RTL JTAG TAP &lt;-&gt; <code>smu probe</code> <code>rbb://</code> HIL + MIT MKLink CMSIS-DAPv2 + ShouMu SVD/safe-W1C/RTT</small></small></td></tr>
<tr><td align="center" valign="middle"><small><small>ShouMu SDK</small></small></td><td align="center" valign="middle"><small><small><code>shoumu</code></small></small></td><td align="center" valign="middle"><small><small><code>dts</code>/<code>svd</code>/<code>zig</code>/<code>rustc</code> + <code>-Wall -Werror</code> C firmware on real <code>soc-mcu</code> Bluesim RTL</small></small></td></tr>
<tr><td align="center" valign="middle"><small><small>EDA / MLVP / TSV</small></small></td><td align="center" valign="middle"><small><small><code>eda-mlvp-ci</code> (8/8)</small></small></td><td align="center" valign="middle"><small><small>Verilator, Verible, Yosys, SBY, cocotb, EBMC, Picker/Toffee/UCAgent, TSV lint/schema/join</small></small></td></tr>
<tr><td align="center" valign="middle"><small><small>SerDes, AMS &amp; RF</small></small></td><td align="center" valign="middle"><small><small><code>serdes</code> · <code>ams_cosim</code> · <code>rf_e2e</code></small></small></td><td align="center" valign="middle"><small><small>3-lang NRZ/PAM4 SV-RNM SerDes + 3-PDK/FPGA leaves, 6-view Sky130/IHP130 SAR ADC/ACMP, 7-view 2.4 GHz SiGe RF + BLE 5.4 E2E</small></small></td></tr>
</table>
</div>

<h3>Run</h3>

```console
$ python3 run_all.py --profiles formal_v3_prove
$ python3 run_all.py --profiles arch_all
```

<hr>

<h3>License</h3>

Licensed under [MIT](LICENSE-MIT), [Apache-2.0](LICENSE-APACHE), or [MulanPSL-2.0](LICENSE-MULAN).

<div align="center">

<h1>verify</h1>

<a href="https://github.com/OpenXiRang/xrspec"><img alt="spec" src="https://img.shields.io/badge/spec-v2.0.0-4C6A92?style=flat-square"></a>
<img alt="layer" src="https://img.shields.io/badge/layer-X--Verify-2E3440?style=flat-square">
<a href="LICENSE-MIT"><img alt="MIT" src="https://img.shields.io/badge/MIT-5E81AC?style=flat-square"></a>
<a href="LICENSE-APACHE"><img alt="Apache-2.0" src="https://img.shields.io/badge/Apache--2.0-6D8CB5?style=flat-square"></a>
<a href="LICENSE-MULAN"><img alt="MulanPSL-2.0" src="https://img.shields.io/badge/MulanPSL--2.0-8FC6D6?style=flat-square"></a>

<sub>Boot · Diff · Prove — OS, RTOS, 5-arch ISA, difftest, and unbounded formal verification.</sub>

</div>

<hr>

<h3>Suites</h3>

<div align="center">
<table>
<tr><th align="center" valign="middle"><small><small>Domain</small></small></th><th align="center" valign="middle"><small><small>Profiles</small></small></th><th align="center" valign="middle"><small><small>Scope</small></small></th></tr>
<tr><td align="center" valign="middle"><small><small>VHDL-2008</small></small></td><td align="center" valign="middle"><small><small><code>vhdl</code></small></small></td><td align="center" valign="middle"><small><small>GHDL + NVC dual simulation</small></small></td></tr>
<tr><td align="center" valign="middle"><small><small>SBI &amp; Drivers</small></small></td><td align="center" valign="middle"><small><small><code>opensbi</code> · <code>rustsbi</code> · <code>drivers</code></small></small></td><td align="center" valign="middle"><small><small>OpenSBI + U-Boot, RustSBI, CLINT/PLIC/GRTC/VirtIO</small></small></td></tr>
<tr><td align="center" valign="middle"><small><small>OS &amp; Userspace</small></small></td><td align="center" valign="middle"><small><small><code>linux</code> · <code>freebsd</code> · <code>sys_caps</code> · <code>userspace_full</code> · <code>containers_p8s</code></small></small></td><td align="center" valign="middle"><small><small>Linux SMP, FreeBSD, pthread/ptrace/eBPF/swap, BusyBox/cron/Go/Rust, 2-cgroup + Prometheus</small></small></td></tr>
<tr><td align="center" valign="middle"><small><small>Distros &amp; Heavy</small></small></td><td align="center" valign="middle"><small><small><code>ubuntu_systemd</code> · <code>buildroot</code> · <code>openkylin</code> · <code>openruyi</code> · <code>openharmony_std</code> · <code>windows_server</code></small></small></td><td align="center" valign="middle"><small><small>Ubuntu 26.04 systemd, Buildroot, openKylin, openRuyi, Oniro OpenHarmony 7.0 KVM, Server 2025 UEFI GOP / Win32 GDI</small></small></td></tr>
<tr><td align="center" valign="middle"><small><small>TUI &amp; GUI</small></small></td><td align="center" valign="middle"><small><small><code>tui_pyte</code> · <code>gui_x11_wayland</code> · <code>gui_toolkits</code> · <code>gui_webkit</code> &middot; <code>web_browser_evm</code></small></small></td><td align="center" valign="middle"><small><small><code>pyte</code> curses/tmux/htop/vim, Xvfb+Weston, Tcl/Tk+Qt6, WebKitGTK + Playwright Chromium/Firefox EVM dApp JS/Canvas/input</small></small></td></tr>
<tr><td align="center" valign="middle"><small><small>Win · macOS · Android</small></small></td><td align="center" valign="middle"><small><small><code>windows_native</code> · <code>reactos_nt</code> · <code>macos_native</code> · <code>android</code></small></small></td><td align="center" valign="middle"><small><small>Win2025/Win11-ARM GDI+WDM <code>.sys</code>, ReactOS NT QEMU, macOS 26 kqueue/Mach/IOKit/WebKit, Android 15 KVM</small></small></td></tr>
<tr><td align="center" valign="middle"><small><small>RTOS</small></small></td><td align="center" valign="middle"><small><small><code>freertos</code> · <code>embassy</code> · <code>openharmony</code> · <code>threadx</code> · <code>rtthread</code> · <code>nuttx</code> · <code>zephyr</code></small></small></td><td align="center" valign="middle"><small><small>Seven real-time &amp; async embedded kernels</small></small></td></tr>
<tr><td align="center" valign="middle"><small><small>Boot, VMM &amp; Topo</small></small></td><td align="center" valign="middle"><small><small><code>boot_matrix</code> · <code>nested_vmm</code> · <code>topo_amp</code> · <code>topo_noc</code> · <code>qemu11</code> · <code>sim_engines</code></small></small></td><td align="center" valign="middle"><small><small>OpenSBI/RustSBI/U-Boot/3-arch UEFI, OS-on-OS QEMU, AMP/NoC mesh, QEMU 11, Spike/gem5</small></small></td></tr>
<tr><td align="center" valign="middle"><small><small>Difftest</small></small></td><td align="center" valign="middle"><small><small><code>difftest</code> · <code>difftest_gem5</code> · <code>multiarch</code></small></small></td><td align="center" valign="middle"><small><small>RVFI vs Spike, QEMU 10.2.1, gem5 &amp; 5-ISA coherent CohBus/NoC SMP (<code>run_5isa_coherent_smp.py</code>)</small></small></td></tr>
<tr><td align="center" valign="middle"><small><small>5-Arch ISA</small></small></td><td align="center" valign="middle"><small><small><code>arch_all</code></small></small></td><td align="center" valign="middle"><small><small>RV, LA, MP, AA, XX compliance &amp; extensions</small></small></td></tr>
<tr><td align="center" valign="middle"><small><small>Formal Prove</small></small></td><td align="center" valign="middle"><small><small><code>formal_sim_ip</code> · <code>formal_oss_ip</code> · <code>formal_v3_prove</code></small></small></td><td align="center" valign="middle"><small><small>107/107 L4 IP formal suites + 102 unbounded <code>sby mode prove</code> suites + <code>yosys mutate</code> real mutation kills</small></small></td></tr>
<tr><td align="center" valign="middle"><small><small>JTAG &amp; Debug</small></small></td><td align="center" valign="middle"><small><small><code>jtag_debug</code></small></small></td><td align="center" valign="middle"><small><small>IEEE 1149.1 <code>jtagenum</code>, OpenOCD, <code>gdb-multiarch</code> RSP &amp; <code>sby</code> on <code>rvdbg</code> + <code>hazard3</code></small></small></td></tr>
<tr><td align="center" valign="middle"><small><small>ShouMu SDK</small></small></td><td align="center" valign="middle"><small><small><code>shoumu</code></small></small></td><td align="center" valign="middle"><small><small><code>dts</code>/<code>svd</code>/<code>zig</code>/<code>rustc</code> + <code>-Wall -Werror</code> C firmware on real <code>soc-mcu</code> Bluesim RTL</small></small></td></tr>
<tr><td align="center" valign="middle"><small><small>EDA / MLVP / TSV</small></small></td><td align="center" valign="middle"><small><small><code>eda-mlvp-ci</code> (8/8)</small></small></td><td align="center" valign="middle"><small><small>Verilator, Verible, Yosys, SBY, cocotb, EBMC, Picker/Toffee/UCAgent, TSV lint/schema/join</small></small></td></tr>
<tr><td align="center" valign="middle"><small><small>AMS &amp; SiGe RF</small></small></td><td align="center" valign="middle"><small><small><code>ams_cosim</code> · <code>rf_e2e</code></small></small></td><td align="center" valign="middle"><small><small>6-view Sky130/IHP130 AMS + Verilator/ngspice SAR ADC/ACMP, 7-view 2.4 GHz SiGe RF + BLE 5.4 E2E</small></small></td></tr>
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

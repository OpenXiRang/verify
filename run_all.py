#!/usr/bin/env python3
"""Unified CLI runner for OpenXiRang verification suites with liveness heartbeat watchdog."""
import argparse
import pathlib
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from qemu_util import run_with_heartbeat

SUITES: dict[str, list[str]] = {
    "vhdl": [sys.executable, str(ROOT / "vhdl/run_vhdl.py")],
    "vhdl_full": [sys.executable, str(ROOT / "vhdl/run_vhdl_full.py")],
    "sv_eda": [sys.executable, str(ROOT / "eda/run_sv_eda.py")],
    "yosys_sta": [sys.executable, str(ROOT / "eda/run_yosys_sta.py")],
    "mlvp": [sys.executable, str(ROOT / "mlvp/run_mlvp.py")],
    "bluespec_xsim": [sys.executable, str(ROOT / "eda/run_bluespec_xsim.py")],
    "chisel_spinal": [sys.executable, str(ROOT / "eda/run_chisel_spinal.py")],
    "tsv_data": [sys.executable, str(ROOT / "eda/run_tsv_data.py")],
    "opensbi": [sys.executable, str(ROOT / "sbi/run_opensbi.py")],
    "rustsbi": [sys.executable, str(ROOT / "sbi/run_rustsbi.py")],
    "kusbi": [sys.executable, str(ROOT / "sbi/run_kusbi.py")],
    "drivers": [sys.executable, str(ROOT / "drivers/run_hw_drivers.py")],
    "linux": [sys.executable, str(ROOT / "os/run_linux.py")],
    "linux_nommu": [sys.executable, str(ROOT / "os/run_linux_nommu.py")],
    "sys_caps": [sys.executable, str(ROOT / "os/run_sys_caps.py")],
    "userspace_full": [sys.executable, str(ROOT / "os/run_userspace.py")],
    "containers_p8s": [sys.executable, str(ROOT / "os/run_containers_p8s.py")],
    "freebsd": [sys.executable, str(ROOT / "os/run_freebsd.py")],
    "boot_matrix": [sys.executable, str(ROOT / "boot/run_boot_matrix.py")],
    "freertos": [sys.executable, str(ROOT / "rtos/run_freertos.py")],
    "embassy": [sys.executable, str(ROOT / "rtos/run_embassy.py")],
    "openharmony": [sys.executable, str(ROOT / "rtos/run_openharmony.py")],
    "threadx": [sys.executable, str(ROOT / "rtos/run_threadx.py")],
    "rtthread": [sys.executable, str(ROOT / "rtos/run_rtthread.py")],
    "nuttx": [sys.executable, str(ROOT / "rtos/run_nuttx.py")],
    "zephyr": [sys.executable, str(ROOT / "rtos/run_zephyr.py")],
    "ucos2": [sys.executable, str(ROOT / "rtos/run_ucos2.py")],
    "ucos3": [sys.executable, str(ROOT / "rtos/run_ucos3.py")],
    "contiki": [sys.executable, str(ROOT / "rtos/run_contiki.py")],
    "tencentos": [sys.executable, str(ROOT / "rtos/run_tencentos.py")],
    "riot": [sys.executable, str(ROOT / "rtos/run_riot.py")],
    "rtems": [sys.executable, str(ROOT / "rtos/run_rtems.py")],
    "sel4": [sys.executable, str(ROOT / "rtos/run_sel4.py")],
    "sel4_microkit": [sys.executable, str(ROOT / "rtos/run_sel4_microkit.py")],
    "oss_vmm": [sys.executable, str(ROOT / "sim/run_oss_vmm.py")],
    "tgoskits_smoke": [sys.executable, str(ROOT / "sim/run_tgoskits_smoke.py")],
    "open_nos": [sys.executable, str(ROOT / "nos/run_open_nos.py")],
    "mklink_probe": [sys.executable, str(ROOT / "jtag/run_mklink_probe.py")],
    "nested_vmm": [sys.executable, str(ROOT / "sim/run_nested_vmm.py")],
    "sim_engines": [sys.executable, str(ROOT / "sim/run_sim_engines.py")],
    "qemu11": [sys.executable, str(ROOT / "sim/run_qemu11.py")],
    "ubuntu_systemd": [sys.executable, str(ROOT / "os/run_ubuntu_systemd.py")],
    "buildroot": [sys.executable, str(ROOT / "os/run_buildroot.py")],
    "openkylin": [sys.executable, str(ROOT / "os/run_openkylin.py")],
    "openruyi": [sys.executable, str(ROOT / "os/run_openruyi.py")],
    "windows_server": [sys.executable, str(ROOT / "os/run_windows_server.py")],
    "topo_smp": [sys.executable, str(ROOT / "topo/run_smp_matrix.py")],
    "topo_amp": [sys.executable, str(ROOT / "topo/run_amp_matrix.py")],
    "topo_noc": [sys.executable, str(ROOT / "topo/run_noc_mesh.py")],
    "difftest": [sys.executable, str(ROOT / "difftest/difftest.py"), "--engines", "rvcore,spike,qemu"],
    "difftest_gem5": [sys.executable, str(ROOT / "difftest/difftest.py"), "--engines", "rvcore,spike,qemu,gem5"],
    "multiarch": [sys.executable, str(ROOT / "difftest/difftest_multiarch.py")],
    "bench": [sys.executable, str(ROOT / "bench/run_nscscc_perf.py")],
    "lightsss": [sys.executable, str(ROOT / "difftest/run_lightsss.py")],
    "difftest_la": [sys.executable, str(ROOT / "difftest/difftest_loongarch.py")],
    "formal_sim_ip": [sys.executable, str(ROOT / "formal/run_sim_ip_formal.py")],
    "formal_oss_ip": [sys.executable, str(ROOT / "formal/run_oss_ip_formal.py")],
    "formal_soc_ip": [sys.executable, str(ROOT / "formal/run_soc_ip_formal.py")],
    "formal_noc": [sys.executable, str(ROOT / "formal/run_noc_formal.py")],
    "formal_core_ip": [sys.executable, str(ROOT / "formal/run_core_ip_formal.py")],
    "formal_domain_ip": [sys.executable, str(ROOT / "formal/run_domain_ip_formal.py")],
    "formal_all_l4": [sys.executable, str(ROOT / "formal/run_all_l4_formal.py")],
    "formal_v3_prove": [sys.executable, str(ROOT / "formal/run_v3_prove_formal.py")],
    "formal_b11": [sys.executable, str(ROOT / "formal/run_b11_formal.py")],
    "formal_w4": [sys.executable, str(ROOT / "formal/run_w4_formal.py")],
    "formal_contracts_buses": [sys.executable, str(ROOT / "formal/run_contracts_buses_formal.py")],
    "formal_commercial_cores": [sys.executable, str(ROOT / "formal/run_commercial_cores_formal.py")],
    "difftest_5isa": [sys.executable, str(ROOT / "difftest/run_all_5_isa_difftest.py")],
    "difftest_5isa_smp": [sys.executable, str(ROOT / "difftest/run_5isa_coherent_smp.py")],
    "difftest_protocol_bus": [sys.executable, str(ROOT / "difftest/run_protocol_bus_difftest.py")],
    "difftest_ip": [sys.executable, str(ROOT / "difftest/run_ip_difftest.py")],
    "difftest_upstream_cores": [sys.executable, str(ROOT / "difftest/run_upstream_cores_difftest.py")],
    "mpw_3pdk": [sys.executable, str(ROOT / "mpw/run_mpw_3pdk_check.py")],
    "ams_cosim": [sys.executable, str(ROOT / "ams/run_ams_cosim.py")],
    "rf_e2e": [sys.executable, str(ROOT / "rf/run_rf_transceiver_e2e.py")],
    "gls_sdf": [sys.executable, str(ROOT / "gls/run_sdf_gls.py")],
    "shoumu": [sys.executable, str(ROOT / "shoumu/run_shoumu_sdk.py")],
    "jtag_debug": [sys.executable, str(ROOT / "jtag/run_jtag_debug.py")],
    "arch_rv_isa": [sys.executable, str(ROOT / "arch/run_rv_isa.py")],
    "arch_rv_ext": [sys.executable, str(ROOT / "arch/run_rv_ext.py")],
    "arch_la_isa": [sys.executable, str(ROOT / "arch/run_la_isa.py")],
    "arch_mp_isa": [sys.executable, str(ROOT / "arch/run_mp_isa.py")],
    "arch_aa_isa": [sys.executable, str(ROOT / "arch/run_aa_isa.py")],
    "arch_xx_isa": [sys.executable, str(ROOT / "arch/run_xx_isa.py")],
    "arch_accel": [sys.executable, str(ROOT / "arch/run_accel.py")],
    "tui_pyte": [sys.executable, str(ROOT / "tui/run_tui_pyte.py")],
    "gui_x11_wayland": [sys.executable, str(ROOT / "gui/run_x11_wayland.py")],
    "gui_toolkits": [sys.executable, str(ROOT / "gui/run_toolkits.py")],
    "gui_webkit": [sys.executable, str(ROOT / "gui/run_webkit.py")],
    "web_browser_evm": [sys.executable, str(ROOT / "web/run_web_browser_evm.py")],
    "arch_rv_fullstack": [sys.executable, str(ROOT / "arch/run_arch_fullstack.py"), "--arch", "rv64"],
    "arch_la_fullstack": [sys.executable, str(ROOT / "arch/run_arch_fullstack.py"), "--arch", "la64"],
    "arch_aa_fullstack": [sys.executable, str(ROOT / "arch/run_arch_fullstack.py"), "--arch", "aa64"],
    "arch_xx_fullstack": [sys.executable, str(ROOT / "arch/run_arch_fullstack.py"), "--arch", "xx64"],
    "arch_mp_fullstack": [sys.executable, str(ROOT / "arch/run_arch_fullstack.py"), "--arch", "mp64"],
    "openharmony_std": [sys.executable, str(ROOT / "os/run_openharmony_std.py")],
    "android": [sys.executable, str(ROOT / "os/run_android.py")],
    "reactos_nt": [sys.executable, str(ROOT / "os/run_reactos.py")],
    "windows_native": [sys.executable, str(ROOT / "os/run_windows_native.py")],
    "macos_native": [sys.executable, str(ROOT / "os/run_macos_native.py")],
    "pypi_e2e": [sys.executable, str(ROOT / "shoumu/run_pypi_e2e.py")],
    "sdf_gls": [sys.executable, str(ROOT / "gls/run_sdf_gls.py")],
    "serdes": [sys.executable, str(ROOT / "serdes/run_serdes_e2e.py")],
    "rtos_bench": [sys.executable, str(ROOT / "rtos/run_rtos_bench.py")],
    "ebpf": [sys.executable, str(ROOT / "os/run_ebpf.py")],
    "topo_ip_diff": [sys.executable, str(ROOT / "difftest/run_topo_ip_diff.py")],
    "sonic_carrier": [sys.executable, str(ROOT / "nos/run_sonic.py")],
    "redox": [sys.executable, str(ROOT / "os/run_redox.py")],
    "plan9_9front": [sys.executable, str(ROOT / "os/run_9front.py")],
    "haiku": [sys.executable, str(ROOT / "os/run_haiku.py")],
    "illumos": [sys.executable, str(ROOT / "os/run_illumos.py")],
    "bsdrp": [sys.executable, str(ROOT / "nos/run_bsdrp.py")],
    "opnsense": [sys.executable, str(ROOT / "nos/run_opnsense.py")],
    "vyos": [sys.executable, str(ROOT / "nos/run_vyos.py")],
    "proxmox_ve": [sys.executable, str(ROOT / "os/run_proxmox_ve.py")],
}

PRESETS: dict[str, list[str]] = {
    "arch_all": [
        "arch_rv_isa", "arch_rv_ext", "arch_la_isa", "arch_mp_isa",
        "arch_aa_isa", "arch_xx_isa", "arch_accel",
    ],
    "core_rv_m": [
        "arch_rv_isa", "arch_rv_ext", "drivers", "freertos", "rtthread", "threadx",
    ],
    "core_rv_a": [
        "arch_rv_isa", "arch_rv_ext", "opensbi", "rustsbi", "drivers",
        "linux", "linux_nommu", "freebsd", "freertos", "rtthread", "threadx", "bench",
    ],
    "core_la": [
        "arch_la_isa", "arch_la_fullstack", "bench",
    ],
    "core_mp": [
        "arch_mp_isa", "arch_mp_fullstack",
    ],
    "core_aa": [
        "arch_aa_isa", "arch_aa_fullstack",
    ],
    "core_xx": [
        "arch_xx_isa", "arch_xx_fullstack",
    ],
    "core_accel": [
        "arch_accel", "arch_rv_ext",
    ],
    "boot_all": [
        "boot_matrix",
    ],
    "topo_mcu": [
        "freertos", "embassy",
    ],
    "topo_mpu": [
        "boot_matrix", "sys_caps",
    ],
    "topo_smp": [
        "sys_caps", "containers_p8s", "userspace_full",
    ],
    "topo_amp_suite": [
        "topo_amp",
    ],
    "topo_noc_suite": [
        "topo_noc",
    ],
    "distros_heavy": [
        "openharmony", "openharmony_std", "sim_engines", "windows_server",
        "ubuntu_systemd", "buildroot", "openkylin", "openruyi", "qemu11",
    ],
    "gui_tui": [
        "tui_pyte", "gui_x11_wayland", "gui_toolkits", "gui_webkit", "web_browser_evm",
    ],
    "win_mac_android": [
        "android", "reactos_nt", "windows_native", "macos_native",
    ],
    "ecosystem_os_nos": [
        "openharmony_std", "proxmox_ve", "redox", "plan9_9front", "haiku", "illumos", "bsdrp", "opnsense", "vyos",
    ],
    "fast": [
        "vhdl", "opensbi", "rustsbi", "drivers", "freertos", "threadx",
        "rtthread", "difftest", "multiarch", "lightsss", "difftest_la",
        "arch_rv_isa", "arch_rv_ext", "arch_la_isa", "arch_mp_isa",
        "arch_aa_isa", "arch_xx_isa", "arch_accel",
        "formal_sim_ip", "formal_oss_ip", "formal_soc_ip", "formal_noc", "formal_core_ip", "formal_domain_ip", "formal_v3_prove", "formal_b11", "shoumu",
    ],
    "all": [
        "vhdl", "opensbi", "rustsbi", "drivers", "linux", "linux_nommu", "freebsd",
        "freertos", "threadx", "rtthread", "nuttx", "zephyr",
        "difftest", "multiarch", "bench", "lightsss", "difftest_la",
        "arch_rv_isa", "arch_rv_ext", "arch_la_isa", "arch_mp_isa",
        "arch_aa_isa", "arch_xx_isa", "arch_accel",
        "formal_sim_ip", "formal_oss_ip", "formal_soc_ip", "formal_noc", "formal_core_ip", "formal_domain_ip", "formal_v3_prove", "formal_b11", "shoumu",
    ],
}


def expand_profiles(spec: str) -> list[str]:
    out: list[str] = []
    for tok in (s.strip() for s in spec.split(",") if s.strip()):
        items = PRESETS.get(tok, [tok])
        for item in items:
            if item not in SUITES:
                raise SystemExit(f"Unknown verification profile: {item} (known: {sorted(SUITES)})")
            if item not in out:
                out.append(item)
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description="Run OpenXiRang verification profiles.")
    ap.add_argument("--profiles", default="fast", help="Comma-separated profiles or presets")
    ap.add_argument("--idle-timeout", type=int, default=360, help="Stall/deadlock no-output timeout in seconds")
    ap.add_argument("--max-timeout", type=int, default=2400, help="Max wall-clock timeout per suite in seconds")
    ap.add_argument("--list", action="store_true", help="List available suites and presets")
    args = ap.parse_args()

    if args.list:
        print("Suites:", ", ".join(sorted(SUITES)))
        print("Presets:", ", ".join(sorted(PRESETS)))
        return 0

    selected = expand_profiles(args.profiles)
    results: list[tuple[str, str, float]] = []
    failed = 0
    for name in selected:
        t0 = time.monotonic()
        print(f"\n========== [{name}] START ==========", flush=True)
        rc = run_with_heartbeat(
            SUITES[name],
            cwd=ROOT,
            idle_timeout=args.idle_timeout,
            max_timeout=args.max_timeout,
            label=name,
        )
        dt = time.monotonic() - t0
        status = "PASS" if rc == 0 else f"FAIL(rc={rc})"
        results.append((name, status, dt))
        if rc != 0:
            failed += 1
        print(f"========== [{name}] {status} ({dt:.1f}s) ==========", flush=True)

    print("\n=== OpenXiRang Verification Summary ===")
    for name, status, dt in results:
        print(f"  {name:18s} {status:14s} {dt:6.1f}s")
    if failed:
        print(f"FAILED: {failed}/{len(results)} suites failed")
        return 1
    print(f"ALL_SUITES_PASS: {len(results)}/{len(results)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

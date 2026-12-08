# OpenXiRang Verification Suite

统一承载 OpenXiRang 的 OS、SBI、RTOS、外设驱动、应用协议、VHDL-2008 与多引擎差分测试。

## 套件清单

| 类别 | Profile | 说明 |
| :---: | :---: | :---: |
| VHDL-2008 | `vhdl` | GHDL 与 NVC 双仿真 AXI4-Lite CRC32 |
| SBI / Boot | `opensbi`, `rustsbi`, `kusbi` | OpenSBI + U-Boot、RustSBI、KuSBI 实机探测 |
| 裸机驱动 | `drivers` | CLINT、PLIC、GRTC、fw_cfg、virtio-mmio |
| OS 与应用 | `linux`, `linux_nommu`, `freebsd` | Linux SMP + BusyBox/POSIX-RT/tgoskits/IObench/Modbus、Linux-noMMU、FreeBSD |
| RTOS | `freertos`, `threadx`, `rtthread`, `nuttx`, `zephyr` | 五大实时系统核上线程与同步测试 |
| 差分测试 | `difftest`, `difftest_gem5`, `multiarch` | `rvcore` RVFI 与 Spike、QEMU 10.2.1、gem5 指令级比对及四架构核验证 |
| 形式验证 | `formal_sim_ip`, `formal_oss_ip` | `sby` + `bitwuzla`/`z3` 对 `efuse`/`gic`/`ipmi`/`nvme`/`apic`/`acpi` 与 `iopmp`/`keymgr`/`puf`/`ela`/`spacewire`/`espi` 进行深度 14 BMC 不变量证明 |

## 用法

```bash
python3 run_all.py --profiles fast
python3 run_all.py --profiles vhdl,opensbi,freertos,difftest
```

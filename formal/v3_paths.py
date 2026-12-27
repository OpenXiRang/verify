"""Canonical OpenXiRang v3 repo & domain-workspace package resolver."""
import pathlib

# Superclass name mapping for legacy formal spec names
SUPERCLASS_MAP = {
    "emac": "eth",
    "e1000": "eth",
    "eth10g": "eth",
    "usb2": "usb",
    "usb3": "usb",
    "xhci": "usb",
    "i2s": "audio",
    "pdm": "audio",
    "spdif": "audio",
    "vga": "lcdc",
    "hpet": "timer",
    "pit": "timer",
    "cmos": "rtc",
    "grtc": "rtc",
    "uart16550": "uart",
    "pl011": "uart",
    "i3c": "i2c",
    "smbus": "i2c",
    "spis": "spi",
    "sysrst": "syscon",
    "ivshmem": "mbox",
    "lupio": "simdev",
    "htif": "simdev",
    "fwcfg": "simdev",
    "kmac": "crypto",
    "csrng": "rng",
    "idma": "dma",
    "udma": "dma",
    "ahci": "sata",
    "ata": "sata",
    "sdspi": "sdhci",
    "pcihost": "pcie",
    "pcs": "serdes",
}

V3_BASE_LIBS = ("xrabi", "xrmath", "xrchan", "xrtrust", "xrphy", "amba")


def resolve_pkg_dir(xr_repos: pathlib.Path, name: str) -> pathlib.Path:
    """Resolve logical package directory in canonical v3 layout (domain workspace or standalone)."""
    mapped = SUPERCLASS_MAP.get(name, name)
    # 1. Prefer canonical v3 domain workspaces (ip*/packages/<pkg>)
    for ws in sorted(xr_repos.glob("ip*")):
        cand = ws / "packages" / mapped
        if (cand / "ip.yaml").exists():
            return cand
        cand_orig = ws / "packages" / name
        if (cand_orig / "ip.yaml").exists():
            return cand_orig
    # 2. Direct canonical repo (e.g. noc, xrabi, rvcore, mpcore)
    direct = xr_repos / mapped
    if direct.exists():
        return direct
    direct_orig = xr_repos / name
    if direct_orig.exists():
        return direct_orig
    raise FileNotFoundError(f"Cannot resolve OpenXiRang v3 package {name!r} under {xr_repos}")


def link_v3_base(ws: pathlib.Path, xr_repos: pathlib.Path) -> list[str]:
    """Symlink available v3 L1/L2/L3a base libs into temp workspace and return hwsrc paths."""
    hwsrcs: list[str] = []
    for lib in V3_BASE_LIBS:
        src = xr_repos / lib
        if src.exists():
            dst = ws / lib
            if not dst.exists():
                dst.symlink_to(src)
            if (src / "hwsrc").exists():
                hwsrcs.append(str(src / "hwsrc"))
                for sd in sorted((src / "hwsrc").iterdir()):
                    if sd.is_dir():
                        hwsrcs.append(str(sd))
    return hwsrcs

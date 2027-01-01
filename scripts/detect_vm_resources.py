#!/usr/bin/env python3
"""Detect effective VM resources and choose conservative build/LTO settings."""

from __future__ import annotations

import argparse
import json
import math
import os
from pathlib import Path
import shutil
from typing import Any


FULL_LTO_TIER0_RUST = ("libdovi",)
FULL_LTO_TIER0_C_GPL = ("opus", "lame", "soxr", "zimg", "vmaf", "libass", "libplacebo")
FULL_LTO_TIER0_C_NONFREE = ("fdk-aac", "fdk-xhe-aac")
FULL_LTO_TIER1_RUST = FULL_LTO_TIER0_RUST + ("rav1e",)
FULL_LTO_TIER2_RUST = FULL_LTO_TIER1_RUST + ("librsvg",)
FULL_LTO_TIER3_RUST = FULL_LTO_TIER2_RUST


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="ascii").strip()
    except (OSError, UnicodeError):
        return ""


def _cgroup_value(raw: str) -> float | None:
    if not raw or raw == "max":
        return None
    try:
        value = float(raw)
    except ValueError:
        return None
    if value < 0 or value >= (1 << 60):
        return None
    return value


def detect_cpus() -> tuple[int, int, float | None, int]:
    physical = max(1, int(os.cpu_count() or 2))
    try:
        affinity = max(1, len(os.sched_getaffinity(0)))
    except (AttributeError, OSError):
        affinity = physical

    quota_cpus: float | None = None
    cpu_max = _read_text(Path("/sys/fs/cgroup/cpu.max"))
    if cpu_max:
        fields = cpu_max.split()
        if len(fields) == 2 and fields[0] != "max":
            try:
                quota, period = int(fields[0]), int(fields[1])
                if quota > 0 and period > 0:
                    quota_cpus = quota / period
            except ValueError:
                pass
    if quota_cpus is None:
        quota = _read_text(Path("/sys/fs/cgroup/cpu/cpu.cfs_quota_us"))
        period = _read_text(Path("/sys/fs/cgroup/cpu/cpu.cfs_period_us"))
        try:
            quota_us, period_us = int(quota), int(period)
            if quota_us > 0 and period_us > 0:
                quota_cpus = quota_us / period_us
        except ValueError:
            pass

    limits = [physical, affinity]
    if quota_cpus is not None:
        limits.append(max(1, math.floor(quota_cpus)))
    effective = max(1, min(limits))
    return physical, affinity, quota_cpus, effective


def _meminfo_bytes(key: str) -> int | None:
    try:
        for line in Path("/proc/meminfo").read_text(encoding="ascii").splitlines():
            name, _, value = line.partition(":")
            if name == key:
                fields = value.split()
                return int(fields[0]) * (1024 if len(fields) > 1 and fields[1].lower() == "kb" else 1)
    except (OSError, ValueError):
        return None
    return None


def _gb(value: int | float | None) -> float | None:
    return None if value is None else float(value) / (1024 ** 3)


def detect_memory() -> dict[str, float | None]:
    host_total = _meminfo_bytes("MemTotal")
    host_available = _meminfo_bytes("MemAvailable")
    host_swap = _meminfo_bytes("SwapTotal")

    cgroup_limit = _cgroup_value(_read_text(Path("/sys/fs/cgroup/memory.max")))
    cgroup_current = _cgroup_value(_read_text(Path("/sys/fs/cgroup/memory.current")))
    cgroup_swap_limit = _cgroup_value(_read_text(Path("/sys/fs/cgroup/memory.swap.max")))
    if cgroup_limit is None:
        cgroup_limit = _cgroup_value(_read_text(Path("/sys/fs/cgroup/memory/memory.limit_in_bytes")))
        current = _cgroup_value(_read_text(Path("/sys/fs/cgroup/memory/memory.usage_in_bytes")))
        if current is not None:
            cgroup_current = current
        memsw_limit = _cgroup_value(_read_text(Path("/sys/fs/cgroup/memory/memory.memsw.limit_in_bytes")))
        if memsw_limit is not None and cgroup_limit is not None:
            cgroup_swap_limit = max(0.0, memsw_limit - cgroup_limit)

    if host_total is None:
        host_total = 0
    host_gb = _gb(host_total) or 0.0
    cgroup_gb = _gb(cgroup_limit)
    effective_gb = min(host_gb, cgroup_gb) if cgroup_gb is not None else host_gb
    available_gb = _gb(host_available)
    if cgroup_limit is not None and cgroup_current is not None:
        cgroup_available = max(0.0, cgroup_limit - cgroup_current) / (1024 ** 3)
        available_gb = min(available_gb, cgroup_available) if available_gb is not None else cgroup_available
    return {
        "host_ram_gb": host_gb,
        "cgroup_ram_gb": cgroup_gb,
        "eff_ram_gb": max(0.0, effective_gb),
        "avail_ram_gb": max(0.0, available_gb) if available_gb is not None else max(0.0, effective_gb),
        "swap_gb": _gb(host_swap),
        "cgroup_swap_gb": _gb(cgroup_swap_limit),
    }


def detect_disk(work_path: Path) -> tuple[float, float]:
    candidate = work_path.resolve()
    if not candidate.is_dir():
        candidate = next((parent for parent in candidate.parents if parent.is_dir()), Path.cwd())
    usage = shutil.disk_usage(candidate)
    return usage.total / (1024 ** 3), usage.free / (1024 ** 3)


def select_full_lto_plan(
    eff_ram_gb: float,
    eff_cpus: int,
    override: str = "auto",
    license_mode: str = "gpl",
    avail_ram_gb: float | None = None,
    swap_gb: float = 0.0,
) -> dict[str, object]:
    if license_mode not in {"gpl", "nonfree"}:
        raise ValueError("license_mode must be 'gpl' or 'nonfree'")
    normalized = override.strip().lower()
    if normalized == "auto":
        if avail_ram_gb is not None and avail_ram_gb < 5.0 and swap_gb < 2.0:
            tier = None
        else:
            lto_ram = eff_ram_gb
            if avail_ram_gb is not None:
                lto_ram = min(eff_ram_gb, avail_ram_gb + min(swap_gb, 4.0))
            tier = 0 if lto_ram < 16.0 else 1 if lto_ram < 36.0 else 2 if lto_ram < 80.0 else 3
    elif normalized in {"off", "none", "disable", "disabled"}:
        tier = None
    elif normalized in {"0", "1", "2", "3"}:
        tier = int(normalized)
    else:
        raise ValueError(f"unknown full LTO tier override: {override!r}")

    tier0_c = FULL_LTO_TIER0_C_GPL + (FULL_LTO_TIER0_C_NONFREE if license_mode == "nonfree" else ())
    tier1_c = tier0_c + ("x264", "dav1d", "x265", "mpv", "kvazaar", "openh264", "liblc3", "libvidstab", "rubberband")
    tier2_c = tier1_c + ("svtav1", "aom", "vpx", "vvenc", "vvdec", "libjxl", "xeve", "xevd", "openapv", "svtjpegxs", "whisper", "libwebp", "openjpeg", "lcms2", "freetype2", "harfbuzz")
    tier3_c = tier2_c + ("ffmpeg",)
    c_tiers = ((), tier0_c, tier1_c, tier2_c, tier3_c)
    rust_tiers = ((), FULL_LTO_TIER0_RUST, FULL_LTO_TIER1_RUST, FULL_LTO_TIER2_RUST, FULL_LTO_TIER3_RUST)
    active = tier is not None
    return {
        "FULL_LTO_TIER": str(tier) if active else "off",
        "FULL_LTO_LABEL": f"Tier {tier}" if active else "Off",
        "FULL_LTO_PARTITIONS": 1 if active else 0,
        "FULL_LTO_C_PKGS": c_tiers[tier + 1] if active else (),
        "FULL_LTO_RUST_PKGS": rust_tiers[tier + 1] if active else (),
        "FULL_LTO_EFF_RAM_GB": float(eff_ram_gb),
        "FULL_LTO_EFF_CPUS": max(1, int(eff_cpus)),
    }


def terminal_thinlto_jobs(base: int, cpus: int, ram_gb: float, available_gb: float, swap_gb: float) -> int:
    """Allow a serialized final link to borrow one job on a healthy 4+ CPU runner."""
    if (base == 2 and cpus >= 4 and ram_gb >= 14.5 and available_gb >= 10.0
            and (ram_gb >= 16.0 or swap_gb >= 4.0)):
        return 3
    return base


def terminal_link_jobs(target: str, base: int, cpus: int, ram_gb: float, available_gb: float, swap_gb: float) -> int:
    """Keep more memory in reserve for the mpv final link."""
    minimum = {"ffmpeg": 12.0, "mpv": 13.0}.get(target)
    if (minimum is not None and base == 2 and cpus >= 4 and ram_gb >= 14.5 and available_gb >= minimum
            and (ram_gb >= 16.0 or swap_gb >= 4.0)):
        return 4
    return terminal_thinlto_jobs(base, cpus, ram_gb, available_gb, swap_gb)


def compute_profile(
    eff_cpus: int,
    eff_ram_gb: float,
    avail_ram_gb: float,
    swap_gb: float,
    disk_free_gb: float,
    full_lto_override: str = "auto",
    license_mode: str = "gpl",
    top_jobs: int | None = None,
) -> dict[str, object]:
    eff_cpus = max(1, int(eff_cpus))
    mem_cap_jobs = max(1, int(math.floor(max(0.0, eff_ram_gb - 3.0) / 1.8)))
    if eff_ram_gb < 14.5 or (eff_ram_gb < 16.0 and swap_gb < 4.0):
        tier = "TIGHT_FREE"
        top_ninja_jobs = 1
        sub_makejobs = max(1, min(eff_cpus, mem_cap_jobs, 2))
        thinlto_jobs = 1 if eff_ram_gb < 15.0 else max(1, min(eff_cpus, 2))
        cargo_build_jobs = 1
        cargo_codegen_units = 4
        llvm_link_jobs = 1
        use_mimalloc = 0
        mimalloc_purge_delay = 0
        ccache_gb = 3
        auto_prune_build = 1
    elif eff_ram_gb < 16.0:
        tier = "CI_STANDARD_16G"
        top_ninja_jobs = 2 if eff_cpus >= 4 else 1
        sub_makejobs = max(2, min(eff_cpus, 4))
        thinlto_jobs = max(1, min(eff_cpus, 2))
        cargo_build_jobs = max(1, min(eff_cpus, 2))
        cargo_codegen_units = 4
        llvm_link_jobs = 1
        use_mimalloc = 1
        mimalloc_purge_delay = 0
        ccache_gb = 4
        auto_prune_build = 1 if disk_free_gb < 70.0 else 0
    elif eff_ram_gb < 36.0:
        tier = "MID_PRO"
        top_ninja_jobs = 1 if eff_cpus <= 2 else 2
        per_top = max(1, (eff_cpus + top_ninja_jobs - 1) // top_ninja_jobs)
        sub_makejobs = max(1, min(eff_cpus, max(1, mem_cap_jobs // top_ninja_jobs), per_top))
        thinlto_jobs = max(1, min(eff_cpus, 3))
        cargo_build_jobs = max(1, min(eff_cpus, 3))
        cargo_codegen_units = 2
        llvm_link_jobs = 1
        use_mimalloc = 1
        mimalloc_purge_delay = 0
        ccache_gb = 6
        auto_prune_build = 1 if disk_free_gb < 95.0 else 0
    elif eff_ram_gb < 96.0:
        tier = "HIGH_RAM"
        top_ninja_jobs = 1 if eff_cpus < 4 else min(3, max(2, eff_cpus // 4))
        per_top = max(2, (eff_cpus + top_ninja_jobs - 1) // top_ninja_jobs)
        sub_makejobs = max(2, min(eff_cpus, max(2, mem_cap_jobs // top_ninja_jobs), per_top))
        thinlto_jobs = max(2, min(eff_cpus, 4))
        cargo_build_jobs = max(2, min(eff_cpus, 4))
        cargo_codegen_units = 1
        llvm_link_jobs = 2
        use_mimalloc = 1
        mimalloc_purge_delay = 0
        ccache_gb = 10
        auto_prune_build = 1 if disk_free_gb < 95.0 else 0
    else:
        tier = "BEAST_TPU"
        top_ninja_jobs = max(1, min(2, eff_cpus)) if eff_cpus < 8 else min(6, max(2, eff_cpus // 8))
        sub_makejobs = max(2, min(16, max(2, eff_cpus // top_ninja_jobs), max(2, mem_cap_jobs // top_ninja_jobs)))
        thinlto_jobs = max(4, min(16, max(4, eff_cpus // 2)))
        cargo_build_jobs = max(4, min(12, max(4, eff_cpus // 4)))
        cargo_codegen_units = 1
        llvm_link_jobs = min(4, max(2, int(eff_ram_gb // 32)))
        use_mimalloc = 1
        mimalloc_purge_delay = 50
        ccache_gb = 16
        auto_prune_build = 1 if disk_free_gb < 110.0 else 0

    # Share a single CPU and memory budget across simultaneous ExternalProjects.
    # Retain explicit local overrides, but scale the remaining automatic limits.
    avail_mem_jobs = max(1, int(math.floor(max(0.0, avail_ram_gb - 2.0) / 1.8)))
    budget = min(eff_cpus, mem_cap_jobs, avail_mem_jobs)
    if avail_ram_gb < 10.0:
        top_ninja_jobs = 1
        thinlto_jobs = min(thinlto_jobs, max(1, avail_mem_jobs // 2))
        cargo_build_jobs = min(cargo_build_jobs, max(1, avail_mem_jobs // 2))
    top_ninja_jobs = top_jobs or min(top_ninja_jobs, max(1, budget // 2))
    per_project = max(1, budget // top_ninja_jobs)
    sub_makejobs = min(sub_makejobs, per_project)
    thinlto_jobs = min(thinlto_jobs, per_project)
    cargo_build_jobs = min(cargo_build_jobs, per_project)

    disk_capped_ccache = max(1, min(ccache_gb, int(math.floor(max(1.0, disk_free_gb * 0.15)))))
    full_lto = select_full_lto_plan(
        eff_ram_gb, eff_cpus, full_lto_override, license_mode,
        avail_ram_gb=avail_ram_gb, swap_gb=swap_gb,
    )
    profile: dict[str, object] = {
        "VM_TIER": tier,
        "EFF_CPUS": eff_cpus,
        "EFF_RAM_GB": round(float(eff_ram_gb), 2),
        "AVAIL_RAM_GB": round(float(avail_ram_gb), 2),
        "JOB_BUDGET": budget,
        "DISK_FREE_GB": round(float(disk_free_gb), 2),
        "TOP_NINJA_JOBS": top_ninja_jobs,
        "SUB_MAKEJOBS": sub_makejobs,
        "THINLTO_JOBS": thinlto_jobs,
        "TERMINAL_THINLTO_JOBS": terminal_thinlto_jobs(
            thinlto_jobs, budget, eff_ram_gb, avail_ram_gb, swap_gb),
        "TERMINAL_FFMPEG_THINLTO_JOBS": terminal_link_jobs(
            "ffmpeg", thinlto_jobs, budget, eff_ram_gb, avail_ram_gb, swap_gb),
        "TERMINAL_MPV_THINLTO_JOBS": terminal_link_jobs(
            "mpv", thinlto_jobs, budget, eff_ram_gb, avail_ram_gb, swap_gb),
        "LLD_LTO_ALL_THREADS": "OFF",
        "CARGO_BUILD_JOBS": cargo_build_jobs,
        "CARGO_CODEGEN_UNITS": cargo_codegen_units,
        "RUST_LTO": "thin",
        "LLVM_PARALLEL_LINK_JOBS": llvm_link_jobs,
        "USE_MIMALLOC": use_mimalloc,
        "MIMALLOC_PURGE_DELAY": mimalloc_purge_delay,
        "CCACHE_MAXSIZE": f"{disk_capped_ccache}G",
        "AUTO_PRUNE_BUILD": auto_prune_build,
        **full_lto,
    }
    return {f"AUTO_{key}": value for key, value in profile.items()}


def _shell_quote(value: object) -> str:
    if isinstance(value, (tuple, list)):
        raw = ",".join(str(item) for item in value)
    else:
        raw = str(value)
    return "'" + raw.replace("'", "'\\''") + "'"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work-dir", type=Path, default=Path("."))
    parser.add_argument("--shell", action="store_true", help="Print safely single-quoted AUTO_* shell assignments")
    parser.add_argument("--json", action="store_true", help="Print the resource report as JSON")
    parser.add_argument("--report", nargs="?", const="", help="Write a JSON report in work-dir, or to the optional path")
    parser.add_argument("--license", choices=["gpl", "nonfree"], default="gpl")
    parser.add_argument(
        "--full-lto-tier",
        default="auto",
        choices=["auto", "off", "none", "disable", "disabled", "0", "1", "2", "3"],
    )
    parser.add_argument("--simulate-cpus", type=int)
    parser.add_argument("--top-jobs", type=int, help="Account for a manual top-level Ninja override")
    parser.add_argument("--simulate-ram-gb", type=float)
    parser.add_argument("--simulate-swap-gb", type=float)
    parser.add_argument("--simulate-disk-gb", type=float)
    args = parser.parse_args(argv)
    if args.simulate_cpus is not None and args.simulate_cpus < 1:
        parser.error("--simulate-cpus must be positive")
    if args.top_jobs is not None and args.top_jobs < 1:
        parser.error("--top-jobs must be positive")
    if any(v is not None and v < 0 for v in (args.simulate_ram_gb, args.simulate_swap_gb, args.simulate_disk_gb)):
        parser.error("simulated resource values cannot be negative")

    physical_cpus, affinity_cpus, quota_cpus, detected_cpus = detect_cpus()
    memory = detect_memory()
    disk_total, disk_free = detect_disk(args.work_dir)
    cpus = args.simulate_cpus or detected_cpus
    ram = args.simulate_ram_gb if args.simulate_ram_gb is not None else float(memory["eff_ram_gb"] or 0.0)
    available = memory["avail_ram_gb"]
    avail_ram = min(ram, float(available)) if args.simulate_ram_gb is None and available is not None else ram
    if args.simulate_swap_gb is not None:
        swap = args.simulate_swap_gb
    else:
        host_swap = float(memory["swap_gb"] or 0.0)
        cgroup_swap = memory["cgroup_swap_gb"]
        swap = min(host_swap, float(cgroup_swap)) if cgroup_swap is not None else host_swap
    if args.simulate_disk_gb is not None:
        disk_free = args.simulate_disk_gb
    profile = compute_profile(cpus, ram, avail_ram, swap, disk_free, args.full_lto_tier, args.license, args.top_jobs)
    report: dict[str, Any] = {
        "physical_cpus": physical_cpus,
        "affinity_cpus": affinity_cpus,
        "cgroup_quota_cpus": quota_cpus,
        "host_ram_gb": memory["host_ram_gb"],
        "cgroup_ram_gb": memory["cgroup_ram_gb"],
        "swap_gb": swap,
        "cgroup_swap_gb": memory["cgroup_swap_gb"],
        "disk_total_gb": round(disk_total, 2),
        "profile": profile,
    }
    if args.report is not None:
        report_path = Path(args.report) if args.report else args.work_dir / "vm-resource-report.json"
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8", newline="\n")
    if args.shell:
        for key in (
            "AUTO_VM_TIER", "AUTO_EFF_CPUS", "AUTO_EFF_RAM_GB", "AUTO_DISK_FREE_GB", "AUTO_TOP_NINJA_JOBS",
            "AUTO_JOB_BUDGET", "AUTO_AVAIL_RAM_GB", "AUTO_TERMINAL_THINLTO_JOBS",
            "AUTO_TERMINAL_FFMPEG_THINLTO_JOBS", "AUTO_TERMINAL_MPV_THINLTO_JOBS",
            "AUTO_SUB_MAKEJOBS", "AUTO_THINLTO_JOBS", "AUTO_LLD_LTO_ALL_THREADS", "AUTO_CARGO_BUILD_JOBS",
            "AUTO_CARGO_CODEGEN_UNITS", "AUTO_RUST_LTO", "AUTO_LLVM_PARALLEL_LINK_JOBS", "AUTO_USE_MIMALLOC",
            "AUTO_MIMALLOC_PURGE_DELAY", "AUTO_CCACHE_MAXSIZE", "AUTO_AUTO_PRUNE_BUILD", "AUTO_FULL_LTO_TIER",
            "AUTO_FULL_LTO_LABEL", "AUTO_FULL_LTO_PARTITIONS", "AUTO_FULL_LTO_C_PKGS", "AUTO_FULL_LTO_RUST_PKGS",
        ):
            print(f"{key}={_shell_quote(profile[key])}")
    elif args.json:
        print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

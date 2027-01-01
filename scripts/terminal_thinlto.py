#!/usr/bin/env python3
"""Check live resources under the existing LLD lock, then replace this process with LLD."""

from __future__ import annotations

import math
import os
import re
import sys
from pathlib import Path
from typing import Any

import detect_vm_resources as vm

_MAX_RSP_BYTES = 4 * 1024 * 1024
_RSP_CONFLICT_RE = re.compile(
    r"--thinlto-jobs|lldltojobs|(?:^|\s)(?:-r|--relocatable|--?version|--?help)(?:\s|$)",
    re.IGNORECASE,
)


def _parse_int(raw: str) -> int | None:
    return int(raw) if raw.isascii() and raw.isdecimal() else None


def _parse_limit(raw: str, *, allow_max: bool) -> tuple[bool, int | None, bool]:
    if allow_max and raw == "max":
        return True, None, True
    value = _parse_int(raw)
    if value is None:
        return False, None, False
    if value >= (1 << 60):
        return True, None, True
    return True, value, False


def _parse_kv_ints(raw: str) -> tuple[bool, dict[str, int]]:
    result: dict[str, int] = {}
    if not raw:
        return False, result
    for line in raw.splitlines():
        fields = line.split()
        if len(fields) != 2:
            return False, {}
        value = _parse_int(fields[1])
        if value is None:
            return False, {}
        result[fields[0]] = value
    return True, result


def _parse_cpu_quota(cgroup: Path) -> tuple[bool, float | None, bool]:
    cpu_max = vm._read_text(cgroup / "cpu.max")
    if cpu_max:
        match = re.fullmatch(r"(max|[1-9][0-9]*) ([1-9][0-9]*)", cpu_max)
        if not match:
            return False, None, False
        if match[1] == "max":
            return True, None, True
        return True, int(match[1]) / int(match[2]), False
    quota_raw = vm._read_text(cgroup / "cpu/cpu.cfs_quota_us")
    period_raw = vm._read_text(cgroup / "cpu/cpu.cfs_period_us")
    if (quota_raw or period_raw) and re.fullmatch(r"[1-9][0-9]*", period_raw):
        if quota_raw == "-1":
            return True, None, True
        if re.fullmatch(r"[1-9][0-9]*", quota_raw):
            return True, int(quota_raw) / int(period_raw), False
    return False, None, False


def _parse_cpu_stat(cgroup: Path) -> tuple[int | None, int | None, int | None]:
    stat_ok, stats = _parse_kv_ints(vm._read_text(cgroup / "cpu.stat"))
    if stat_ok and any(key in stats for key in ("usage_usec", "nr_throttled", "throttled_usec")):
        return stats.get("usage_usec"), stats.get("nr_throttled"), stats.get("throttled_usec")
    usage_ns = _parse_int(vm._read_text(cgroup / "cpuacct/cpuacct.usage"))
    usage_usec = usage_ns // 1000 if usage_ns is not None else None
    v1_ok, v1_stats = _parse_kv_ints(vm._read_text(cgroup / "cpu/cpu.stat"))
    if v1_ok:
        nr_throttled = v1_stats.get("nr_throttled")
        throttled_ns = v1_stats.get("throttled_time")
        throttled_usec = throttled_ns // 1000 if throttled_ns is not None else None
    else:
        nr_throttled = throttled_usec = None
    return usage_usec, nr_throttled, throttled_usec


def probe_resources(cgroup: Path = Path("/sys/fs/cgroup")) -> dict[str, Any]:
    """Read a defensive, side-effect-free resource snapshot from cgroup v2/v1 and /proc."""
    snap: dict[str, Any] = {
        "cgroup_mode": "none",
        "strict_accounting_ok": False,
        "eff_cpus": None,
        "cpu_quota_cpus": None,
        "cpu_quota_unlimited": False,
        "eff_ram_gb": None,
        "avail_ram_gb": None,
        "mem_avail_bytes": None,
        "swap_free_bytes": None,
        "free_swap_gb": None,
        "cg_mem_cur_bytes": None,
        "cg_mem_max_bytes": None,
        "cg_mem_max_unlimited": False,
        "cg_mem_high_bytes": None,
        "cg_mem_high_unlimited": False,
        "cg_swap_cur_bytes": None,
        "cg_swap_max_bytes": None,
        "oom": None,
        "oom_kill": None,
        "v1_failcnt": None,
        "cpu_usage_usec": None,
        "nr_throttled": None,
        "throttled_usec": None,
    }
    try:
        cpu_acct_ok, cg_quota_cpus, quota_unlimited = _parse_cpu_quota(cgroup)
    except (OSError, KeyError, TypeError, ValueError, OverflowError):
        cpu_acct_ok, cg_quota_cpus, quota_unlimited = False, None, False
    snap["cpu_quota_unlimited"] = quota_unlimited

    try:
        _phys, _aff, det_quota, det_eff = vm.detect_cpus()
        eff_cpus: int | None = int(det_eff)
        if cg_quota_cpus is not None:
            eff_cpus = max(1, min(eff_cpus, math.floor(cg_quota_cpus)))
            snap["cpu_quota_cpus"] = cg_quota_cpus
        elif quota_unlimited:
            snap["cpu_quota_cpus"] = None
        else:
            snap["cpu_quota_cpus"] = det_quota
        snap["eff_cpus"] = eff_cpus
    except (OSError, KeyError, TypeError, ValueError, OverflowError):
        snap["cpu_quota_cpus"] = cg_quota_cpus
        if cg_quota_cpus is not None:
            snap["eff_cpus"] = max(1, math.floor(cg_quota_cpus))

    try:
        usage_usec, nr_throttled, throttled_usec = _parse_cpu_stat(cgroup)
        snap["cpu_usage_usec"] = usage_usec
        snap["nr_throttled"] = nr_throttled
        snap["throttled_usec"] = throttled_usec
    except (OSError, KeyError, TypeError, ValueError, OverflowError):
        pass

    cgroup_swap_gb: float | None = None
    try:
        memory = vm.detect_memory()
        snap["eff_ram_gb"] = memory.get("eff_ram_gb")
        snap["avail_ram_gb"] = memory.get("avail_ram_gb")
        cgroup_swap_gb = memory.get("cgroup_swap_gb")
    except (OSError, KeyError, TypeError, ValueError, OverflowError):
        pass

    try:
        mem_avail_bytes = vm._meminfo_bytes("MemAvailable")
        swap_free_bytes = vm._meminfo_bytes("SwapFree")
    except (OSError, KeyError, TypeError, ValueError, OverflowError):
        mem_avail_bytes = swap_free_bytes = None
    snap["mem_avail_bytes"] = mem_avail_bytes
    snap["swap_free_bytes"] = swap_free_bytes
    if mem_avail_bytes is not None and snap["avail_ram_gb"] is None:
        snap["avail_ram_gb"] = mem_avail_bytes / 2**30

    try:
        events_raw = vm._read_text(cgroup / "memory.events")
        if events_raw:
            snap["cgroup_mode"] = "v2"
            events_ok, counts = _parse_kv_ints(events_raw)
            events_valid = events_ok and "oom" in counts and "oom_kill" in counts
            if events_valid:
                snap["oom"] = counts["oom"]
                snap["oom_kill"] = counts["oom_kill"]
            max_valid, max_bytes, max_unlimited = _parse_limit(vm._read_text(cgroup / "memory.max"), allow_max=True)
            high_valid, high_bytes, high_unlimited = _parse_limit(vm._read_text(cgroup / "memory.high"), allow_max=True)
            swap_max_valid, swap_max_bytes, _ = _parse_limit(
                vm._read_text(cgroup / "memory.swap.max"), allow_max=True
            )
            cur_bytes = _parse_int(vm._read_text(cgroup / "memory.current"))
            swap_cur_bytes = _parse_int(vm._read_text(cgroup / "memory.swap.current"))
            snap["cg_mem_cur_bytes"] = cur_bytes
            snap["cg_mem_max_bytes"] = max_bytes
            snap["cg_mem_max_unlimited"] = max_unlimited
            snap["cg_mem_high_bytes"] = high_bytes
            snap["cg_mem_high_unlimited"] = high_unlimited
            snap["cg_swap_cur_bytes"] = swap_cur_bytes
            snap["cg_swap_max_bytes"] = swap_max_bytes
            snap["strict_accounting_ok"] = bool(
                cpu_acct_ok and events_valid and max_valid and high_valid and swap_max_valid
                and cur_bytes is not None and swap_cur_bytes is not None and mem_avail_bytes is not None
            )
        else:
            failcnt_raw = vm._read_text(cgroup / "memory/memory.failcnt")
            if failcnt_raw:
                snap["cgroup_mode"] = "v1"
                failcnt = _parse_int(failcnt_raw)
                snap["v1_failcnt"] = failcnt
                limit_raw = vm._read_text(cgroup / "memory/memory.limit_in_bytes")
                usage_raw = vm._read_text(cgroup / "memory/memory.usage_in_bytes")
                soft_raw = vm._read_text(cgroup / "memory/memory.soft_limit_in_bytes")
                memsw_limit_raw = vm._read_text(cgroup / "memory/memory.memsw.limit_in_bytes")
                memsw_usage_raw = vm._read_text(cgroup / "memory/memory.memsw.usage_in_bytes")
                limit_valid, max_bytes, max_unlimited = _parse_limit(limit_raw, allow_max=False)
                cur_bytes = _parse_int(usage_raw)
                soft_valid, soft_bytes, soft_unlimited = _parse_limit(soft_raw, allow_max=False)
                memsw_limit_valid, memsw_limit_bytes, _ = _parse_limit(memsw_limit_raw, allow_max=False)
                memsw_usage_bytes = _parse_int(memsw_usage_raw)
                snap["cg_mem_cur_bytes"] = cur_bytes
                snap["cg_mem_max_bytes"] = max_bytes
                snap["cg_mem_max_unlimited"] = max_unlimited
                if soft_valid:
                    snap["cg_mem_high_bytes"] = soft_bytes
                    snap["cg_mem_high_unlimited"] = soft_unlimited
                if memsw_usage_bytes is not None and cur_bytes is not None:
                    snap["cg_swap_cur_bytes"] = max(0, memsw_usage_bytes - cur_bytes)
                if memsw_limit_valid and memsw_limit_bytes is not None and max_bytes is not None:
                    snap["cg_swap_max_bytes"] = max(0, memsw_limit_bytes - max_bytes)
                snap["strict_accounting_ok"] = bool(
                    cpu_acct_ok and failcnt is not None and cur_bytes is not None
                    and limit_valid and mem_avail_bytes is not None
                )
    except (OSError, KeyError, TypeError, ValueError, OverflowError):
        snap["strict_accounting_ok"] = False

    max_bytes = snap["cg_mem_max_bytes"]
    high_bytes = snap["cg_mem_high_bytes"]
    cur_bytes = snap["cg_mem_cur_bytes"]
    if max_bytes is not None:
        cg_ram_gb = max_bytes / 2**30
        snap["eff_ram_gb"] = cg_ram_gb if snap["eff_ram_gb"] is None else min(snap["eff_ram_gb"], cg_ram_gb)
    if cur_bytes is not None and snap["avail_ram_gb"] is not None:
        for cap in (max_bytes, high_bytes):
            if cap is not None:
                snap["avail_ram_gb"] = min(snap["avail_ram_gb"], max(0.0, cap - cur_bytes) / 2**30)

    free_swap_gb = (swap_free_bytes or 0) / 2**30
    if cgroup_swap_gb is not None:
        free_swap_gb = min(free_swap_gb, cgroup_swap_gb)
    if snap["cg_swap_max_bytes"] is not None:
        cg_swap_free_gb = max(0.0, snap["cg_swap_max_bytes"] - (snap["cg_swap_cur_bytes"] or 0)) / 2**30
        free_swap_gb = min(free_swap_gb, cg_swap_free_gb)
    snap["free_swap_gb"] = max(0.0, free_swap_gb)
    return snap


def sample_memory_quick(cgroup: Path = Path("/sys/fs/cgroup")) -> tuple[int | None, int | None, int | None]:
    """Lightweight read for per-link memory sampling: (MemAvailable, cg_mem_cur, cg_swap_cur)."""
    try:
        mem_avail = vm._meminfo_bytes("MemAvailable")
        cg_mem = _parse_int(vm._read_text(cgroup / "memory.current"))
        cg_swap = _parse_int(vm._read_text(cgroup / "memory.swap.current"))
        if cg_mem is None:
            cg_mem = _parse_int(vm._read_text(cgroup / "memory/memory.usage_in_bytes"))
            memsw = _parse_int(vm._read_text(cgroup / "memory/memory.memsw.usage_in_bytes"))
            if memsw is not None and cg_mem is not None:
                cg_swap = max(0, memsw - cg_mem)
        return mem_avail, cg_mem, cg_swap
    except (OSError, KeyError, TypeError, ValueError, OverflowError):
        return None, None, None


def live_limit(cgroup: Path = Path("/sys/fs/cgroup")) -> tuple[int, str]:
    memory = vm.detect_memory()
    available = memory["avail_ram_gb"]
    if available is None or vm._meminfo_bytes("MemAvailable") is None:
        return 2, "unknown"
    events = vm._read_text(cgroup / "memory.events")
    if events:
        counts = dict(line.split() for line in events.splitlines())
        if int(counts["oom"]) or int(counts["oom_kill"]):
            return 2, "oom"
        # memory.high may impose pressure even if memory.max is unlimited.
        high = vm._cgroup_value(vm._read_text(cgroup / "memory.high"))
        if high is not None or memory["cgroup_ram_gb"] is not None:
            current = int(vm._read_text(cgroup / "memory.current"))
            if high is not None:
                available = min(available, (high - current) / 2**30)
        if int(vm._read_text(cgroup / "memory.swap.current") or "0"):
            return 2, "swap"
    else:
        failures = vm._read_text(cgroup / "memory/memory.failcnt")
        if not failures or int(failures):
            return 2, "pressure"
    free_swap = (vm._meminfo_bytes("SwapFree") or 0) / 2**30
    if memory["cgroup_swap_gb"] is not None:
        free_swap = min(free_swap, memory["cgroup_swap_gb"])
    jobs = vm.terminal_thinlto_jobs(2, vm.detect_cpus()[-1], memory["eff_ram_gb"], available, free_swap)
    return jobs, "available" if jobs == 3 else "limited"


def compile_resource_limit(cgroup: Path = Path("/sys/fs/cgroup")) -> tuple[int, str]:
    """Separate compile policy: strictly 2->3 only with valid cgroup accounting."""
    snap = probe_resources(cgroup)
    if not snap["strict_accounting_ok"]:
        return 2, "unknown"
    if (snap["oom"] or 0) > 0 or (snap["oom_kill"] or 0) > 0:
        return 2, "oom"
    if (snap["v1_failcnt"] or 0) > 0:
        return 2, "pressure"
    if (snap["cg_swap_cur_bytes"] or 0) > 0:
        return 2, "swap"
    eff_cpus = snap["eff_cpus"]
    eff_ram = snap["eff_ram_gb"]
    avail_ram = snap["avail_ram_gb"]
    if eff_cpus is None or eff_ram is None or avail_ram is None:
        return 2, "unknown"
    jobs = vm.terminal_thinlto_jobs(2, eff_cpus, eff_ram, avail_ram, snap["free_swap_gb"] or 0.0)
    return jobs, "available" if jobs == 3 else "limited"


def link_cap(target: str) -> int:
    if target in ("ffmpeg", "mpv") and os.environ.get(f"CI_TERMINAL_{target.upper()}_LINK_MAX") == "4":
        return 4
    return 3


def link_limit(
    target: str,
    *,
    phase: str = "",
    max_link_jobs: int = 3,
    budget_lock: str = "",
    cgroup: Path | None = None,
    peer_busy: bool = False,
    four_disabled: bool = False,
    pgo_active: bool = False,
) -> tuple[int, str, dict[str, Any]]:
    """Only isolated main links with reliable live accounting can borrow a fourth job."""
    snap = probe_resources(cgroup if cgroup is not None else Path("/sys/fs/cgroup"))
    jobs, reason = live_limit() if cgroup is None else live_limit(cgroup)
    if jobs < 3:
        return 2, reason, snap
    if not (target in ("ffmpeg", "mpv") and phase == "main" and max_link_jobs == 4 and budget_lock and not pgo_active):
        return 3, "available", snap
    if four_disabled:
        return 3, "cooldown", snap
    if peer_busy:
        return 3, "busy", snap
    if not snap["strict_accounting_ok"]:
        return 3, "accounting", snap
    if (snap["oom"] or 0) > 0 or (snap["oom_kill"] or 0) > 0:
        return 2, "oom", snap
    if (snap["v1_failcnt"] or 0) > 0:
        return 2, "pressure", snap
    if (snap["cg_swap_cur_bytes"] or 0) > 0:
        return 2, "swap", snap
    eff_cpus = snap["eff_cpus"]
    quota = snap["cpu_quota_cpus"]
    eff_ram = snap["eff_ram_gb"]
    avail_ram = snap["avail_ram_gb"]
    free_swap = snap["free_swap_gb"] or 0.0
    if eff_cpus is None or eff_ram is None or avail_ram is None:
        return 3, "accounting", snap
    if eff_cpus < 4 or (quota is not None and quota < 4.0):
        return 2, "limited", snap
    if vm.terminal_thinlto_jobs(2, eff_cpus, eff_ram, avail_ram, free_swap) < 3:
        return 2, "limited", snap
    selected = vm.terminal_link_jobs(target, 2, eff_cpus, eff_ram, avail_ram, free_swap)
    return (4, "available", snap) if selected >= 4 else (3, "limited", snap)


def _response_file_safe(arg: str) -> bool:
    try:
        with open(arg[1:], "rb") as stream:
            data = stream.read(_MAX_RSP_BYTES + 1)
    except OSError:
        return False
    if len(data) > _MAX_RSP_BYTES or b"\x00" in data:
        return False
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return False
    return _RSP_CONFLICT_RE.search(text) is None


def link_jobs(args: list[str]) -> str | None:
    """Only recognize a single explicit --thinlto-jobs=N on a non-probe final link."""
    if any("lldltojobs" in a.lower() for a in args):
        return None
    options = [a for a in args if a == "--thinlto-jobs" or a.startswith("--thinlto-jobs=") or "thinlto-jobs" in a]
    if (len(options) != 1
            or not options[0].startswith("--thinlto-jobs=")
            or any(a in ("-r", "--relocatable", "-version", "--version", "-help", "--help") for a in args)):
        return None
    if any(a.startswith("@") and len(a) > 1 and not _response_file_safe(a) for a in args):
        return None
    value = options[0].partition("=")[2]
    return value if value.isascii() and value.isdecimal() else None


def adjust_link(
    args: list[str],
    target: str,
    *,
    peer_busy: bool = False,
    four_disabled: bool = False,
    cgroup: Path | None = None,
) -> tuple[str | None, str | None, str, dict[str, Any]]:
    # Preserve user/toolchain overrides, probes, partial links and unknown command shapes.
    base = link_jobs(args)
    if target not in ("ffmpeg", "mpv") or base != "2":
        return base, base, "fixed", {}
    environ = os.environ
    pgo_active = bool(environ.get("CI_PGO_CLANG_FLAGS") or environ.get("CI_PGO_LLD_FLAGS"))
    try:
        jobs, reason, snap = link_limit(
            target,
            phase=environ.get("CI_BUILD_PHASE", ""),
            max_link_jobs=link_cap(target),
            budget_lock=environ.get("CI_BUILD_BUDGET_LOCK", ""),
            cgroup=cgroup,
            peer_busy=peer_busy,
            four_disabled=four_disabled,
            pgo_active=pgo_active,
        )
    except (OSError, KeyError, TypeError, ValueError, OverflowError):
        jobs, reason, snap = 2, "unknown", {}
    args[args.index("--thinlto-jobs=2")] = f"--thinlto-jobs={jobs}"
    # ExternalProject captures stderr. Summarize only these fixed fields in the console.
    trace = environ.get("CI_THINLTO_TRACE")
    if trace:
        try:
            with open(trace, "a", encoding="ascii") as stream:
                stream.write(f"{target} {jobs} {reason}\n")
        except OSError:
            pass
    return base, str(jobs), reason, snap


def adjust(
    args: list[str],
    target: str,
    *,
    peer_busy: bool = False,
    four_disabled: bool = False,
    cgroup: Path | None = None,
) -> str:
    return adjust_link(
        args, target, peer_busy=peer_busy, four_disabled=four_disabled, cgroup=cgroup
    )[2]


if __name__ == "__main__":
    command = sys.argv[1:]
    adjust(command, os.environ.get("CI_THINLTO_TARGET", ""), peer_busy=True)  # No exclusive peer lease.
    os.execvp(command[0], command)

#!/usr/bin/env python3
"""Check live resources under the existing LLD lock, then replace this process with LLD."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import detect_vm_resources as vm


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


def link_jobs(args: list[str]) -> str | None:
    """Only recognize a single explicit --thinlto-jobs=N on a non-probe final link."""
    options = [a for a in args if a == "--thinlto-jobs" or a.startswith("--thinlto-jobs=")]
    if (len(options) != 1
            or any(a in ("-r", "--relocatable", "-version", "--version", "-help", "--help") for a in args)):
        return None
    value = options[0].partition("=")[2]
    return value if value.isascii() and value.isdecimal() else None


def adjust(args: list[str], target: str) -> str:
    # Preserve user/toolchain overrides, probes, partial links and unknown command shapes.
    if target not in ("ffmpeg", "mpv") or link_jobs(args) != "2":
        return "fixed"
    try:
        jobs, reason = live_limit()
    except (OSError, KeyError, TypeError, ValueError, OverflowError):
        jobs, reason = 2, "unknown"
    args[args.index("--thinlto-jobs=2")] = f"--thinlto-jobs={jobs}"
    # ExternalProject captures stderr. Summarize only these fixed fields in the console.
    trace = os.environ.get("CI_THINLTO_TRACE")
    if trace:
        try:
            with open(trace, "a", encoding="ascii") as stream:
                stream.write(f"{target} {jobs} {reason}\n")
        except OSError:
            pass
    return reason


if __name__ == "__main__":
    command = sys.argv[1:]
    adjust(command, os.environ.get("CI_THINLTO_TARGET", ""))
    os.execvp(command[0], command)

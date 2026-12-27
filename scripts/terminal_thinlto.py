#!/usr/bin/env python3
"""Check live resources under the existing LLD lock, then replace this process with LLD."""

from __future__ import annotations

import os
from pathlib import Path
import sys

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


def adjust(args: list[str], target: str) -> None:
    # Preserve user/toolchain overrides, probes, partial links and unknown command shapes.
    options = [a for a in args if a == "--thinlto-jobs" or a.startswith("--thinlto-jobs=")]
    if (target not in ("ffmpeg", "mpv") or options != ["--thinlto-jobs=2"]
            or any(a in ("-r", "--relocatable", "-version", "--version", "-help", "--help") for a in args)):
        return
    try:
        jobs, reason = live_limit()
    except (OSError, KeyError, TypeError, ValueError, OverflowError):
        jobs, reason = 2, "unknown"
    args[args.index(options[0])] = f"--thinlto-jobs={jobs}"
    # ExternalProject captures stderr. Summarize only these fixed fields in the console.
    trace = os.environ.get("CI_THINLTO_TRACE")
    if trace:
        try:
            with open(trace, "a", encoding="ascii") as stream:
                stream.write(f"{target} {jobs} {reason}\n")
        except OSError:
            pass


if __name__ == "__main__":
    command = sys.argv[1:]
    adjust(command, os.environ.get("CI_THINLTO_TARGET", ""))
    os.execvp(command[0], command)

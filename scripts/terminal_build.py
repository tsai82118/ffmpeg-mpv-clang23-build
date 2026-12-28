#!/usr/bin/env python3
"""Measure terminal builds and lend FFmpeg one slot for static prerequisites only."""

from __future__ import annotations

import contextlib
import fcntl
import os
import re
import resource
import subprocess
import sys
import time
from pathlib import Path

import build_metrics as metrics
import detect_vm_resources as vm
import terminal_thinlto as thin


def record(*fields):
    # ExternalProject captures output. Forward only fixed fields to the
    # per-invocation file, never arguments, environment dumps or paths.
    try:
        with open(os.environ["CI_THINLTO_TRACE"], "a", encoding="ascii") as stream:
            print(*fields, file=stream)
    except (OSError, KeyError, UnicodeError):
        pass


def run(argv):
    try:
        rc = subprocess.call(argv)
    except OSError as exc:
        print(f"ERROR: cannot launch terminal build command (errno={exc.errno})", file=sys.stderr)
        return 127 if isinstance(exc, FileNotFoundError) else 126
    return rc if rc >= 0 else 128 - rc


def link(target, lock_path, argv):
    # This process is dedicated to a single LLD child. RUSAGE_CHILDREN
    # therefore measures this link alone, excluding Python and lock wait.
    with open(lock_path, "a") as lock:
        started = time.monotonic()
        fcntl.flock(lock, fcntl.LOCK_EX)
        wait = time.monotonic() - started
        reason = "fixed"
        if os.environ.get("CI_THINLTO_HELPER"):
            reason = thin.adjust(argv, target)
        jobs = thin.link_jobs(argv)
        if jobs is None:
            return run(argv)
        started = time.monotonic()
        rc = run(argv)
        elapsed = time.monotonic() - started
        usage = resource.getrusage(resource.RUSAGE_CHILDREN)
        record("link", target, jobs, reason, f"{elapsed:.6f}", f"{usage.ru_utime + usage.ru_stime:.6f}",
               usage.ru_maxrss, f"{wait:.6f}", rc)
        return rc


def compile_limit(argv, cgroup=Path("/sys/fs/cgroup")):
    """Called under the exclusive package lease. Unknown configurations stay at baseline."""
    if (os.environ.get("CI_BUILD_PHASE") != "main" or os.environ.get("CI_PGO_CLANG_FLAGS")
            or os.environ.get("FULL_LTO_PROMOTE") == "1" or os.environ.get("CONF") == "1"
            or os.environ.get("LTO") == "0" or not os.environ.get("CI_LLD_LOCK_FILE")
            or len(argv) != 4 or argv[1] != "bash" or Path(argv[2]).name != "safe_make.sh"
            or argv[3] != "-j2"):
        return 2, "fixed"
    config = dict(line.split("=", 1) for line in metrics.read(Path("ffbuild/config.mak")).splitlines()
                  if "=" in line)
    # FFmpeg can build host utilities such as bin2c while preparing objects.
    # Never borrow if they could use the target's multi-worker linker.
    if (config.get("CONFIG_STATIC") != "yes" or config.get("CONFIG_SHARED") == "yes"
            or not config.get("HOSTLD") or not config.get("LD") or config["HOSTLD"] == config["LD"]):
        return 2, "config"
    try:
        # Fail closed on missing accounting, even if host totals look healthy.
        if not re.fullmatch(r"(?:max|[1-9][0-9]*) [1-9][0-9]*", vm._read_text(cgroup / "cpu.max")):
            return 2, "unknown"
        for name in ("memory.max", "memory.high", "memory.swap.max"):
            if not re.fullmatch(r"max|[0-9]+", vm._read_text(cgroup / name)):
                return 2, "unknown"
        swap = vm._read_text(cgroup / "memory.swap.current")
        if not swap.isdecimal() or not vm._read_text(cgroup / "memory.current").isdecimal():
            return 2, "unknown"
        if int(swap):
            return 2, "swap"
        with open(os.environ["CI_LLD_LOCK_FILE"], "a") as link_lock:
            try:
                fcntl.flock(link_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return 2, "busy"
        return thin.live_limit(cgroup)
    except (OSError, KeyError, TypeError, ValueError, OverflowError):
        return 2, "unknown"


def cache_stats():
    if os.environ.get("CI_BUILD_PHASE") != "main" or os.environ.get("CCACHE_DISABLE"):
        return {}
    return metrics.counters(metrics.probe("ccache", "--print-stats"),
                            metrics.CACHE_KEYS + ("stats_zeroed_timestamp",))


def reserve(target, argv, lock):
    jobs = next((arg[2:] for arg in argv if re.fullmatch(r"-j[0-9]+", arg)), "0")
    if lock is None:
        return jobs, "fixed"
    reason = "fixed"
    if target == "ffmpeg":
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            reason = "busy"
        else:
            limit, reason = compile_limit(argv)
            if limit == 3:
                return "3", reason
    fcntl.flock(lock, fcntl.LOCK_SH)
    return jobs, reason


def build(target, argv):
    # Keep safe_make's original retry and delete-on-error semantics on both
    # passes. Always leave the default goal and final links to the original -j.
    lock_path = os.environ.get("CI_BUILD_BUDGET_LOCK")
    object_time = 0.0
    rc = 0
    with open(lock_path, "a") if lock_path else contextlib.nullcontext() as lock:
        jobs, reason = reserve(target, argv, lock)
        before = cache_stats()
        if reason == "available":
            fragment = Path(__file__).with_name("ffmpeg-objects.mk")
            started = time.monotonic()
            rc = run([*argv[:-1], "-j3", "-f", "Makefile", "-f", str(fragment), "ci-terminal-objects"])
            object_time = time.monotonic() - started
            fcntl.flock(lock, fcntl.LOCK_SH)
        if not rc:
            rc = run(argv)
        after = cache_stats()
    hits = misses = "na"
    values, _ = metrics.cache_delta(before, after)
    if values:
        direct, preprocessed, misses = values
        hits = direct + preprocessed
    record("build", target, jobs, reason, f"{object_time:.6f}", hits, misses, rc)
    return rc


if __name__ == "__main__":
    package = os.environ["CI_THINLTO_TARGET"]
    if sys.argv[1] == "link":
        sys.exit(link(package, sys.argv[2], sys.argv[3:]))
    sys.exit(build(package, sys.argv[2:]))

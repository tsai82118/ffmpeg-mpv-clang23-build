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
import threading
import time
from collections import Counter
from pathlib import Path
from typing import Any

import build_metrics as metrics
import terminal_thinlto as thin

_LOW_AVAIL_BYTES = 1024 * 2**20


def record(*fields: object) -> None:
    # ExternalProject captures output. Forward only fixed fields to the
    # per-invocation file, never arguments, environment dumps or paths.
    try:
        with open(os.environ["CI_THINLTO_TRACE"], "a", encoding="ascii") as stream:
            print(*fields, file=stream)
    except (OSError, KeyError, UnicodeError):
        pass


def run(argv: list[str], env: dict[str, str] | None = None) -> int:
    try:
        rc = subprocess.call(argv, env=env)
    except OSError as exc:
        print(f"ERROR: cannot launch terminal build command (errno={exc.errno})", file=sys.stderr)
        return 127 if isinstance(exc, FileNotFoundError) else 126
    return rc if rc >= 0 else 128 - rc


def _mib(val: float | None) -> str:
    return str(int(val) // 2**20) if isinstance(val, (int, float)) and val >= 0 else "na"


def _limit_mib(val: float | None, unlimited: bool) -> str:
    return "max" if unlimited else _mib(val)


def _quota_str(quota: float | None, unlimited: bool) -> str:
    if unlimited:
        return "max"
    if isinstance(quota, (int, float)) and quota >= 0:
        return f"{quota:.2f}"
    return "na"


def _delta_val(before: int | None, after: int | None) -> int | None:
    if isinstance(before, int) and isinstance(after, int) and before >= 0 and after >= before:
        return after - before
    return None


def _delta_int(before: int | None, after: int | None) -> str:
    value = _delta_val(before, after)
    return str(value) if value is not None else "na"


def _delta_sec(before_usec: int | None, after_usec: int | None) -> str:
    value = _delta_val(before_usec, after_usec)
    return f"{value / 1e6:.3f}" if value is not None else "na"


def _update_observed(
    obs: dict[str, int | None],
    avail: int | None,
    cg_mem: int | None,
    cg_swap: int | None,
) -> None:
    if isinstance(avail, (int, float)) and avail >= 0:
        cur_min = obs["min_avail"]
        obs["min_avail"] = int(avail) if cur_min is None else min(cur_min, int(avail))
    if isinstance(cg_mem, (int, float)) and cg_mem >= 0:
        cur_peak = obs["peak_mem"]
        obs["peak_mem"] = int(cg_mem) if cur_peak is None else max(cur_peak, int(cg_mem))
    if isinstance(cg_swap, (int, float)) and cg_swap >= 0:
        cur_swap = obs["peak_swap"]
        obs["peak_swap"] = int(cg_swap) if cur_swap is None else max(cur_swap, int(cg_swap))


def _run_monitored(
    argv: list[str],
    cgroup: Path,
    snap_before: dict[str, Any],
) -> tuple[int, dict[str, int | None]]:
    obs: dict[str, int | None] = {"min_avail": None, "peak_mem": None, "peak_swap": None}
    _update_observed(
        obs,
        snap_before.get("mem_avail_bytes"),
        snap_before.get("cg_mem_cur_bytes"),
        snap_before.get("cg_swap_cur_bytes"),
    )
    lock = threading.Lock()
    stop = threading.Event()

    def sampler() -> None:
        while not stop.wait(1.0):
            avail, cg_mem, cg_swap = thin.sample_memory_quick(cgroup)
            with lock:
                _update_observed(obs, avail, cg_mem, cg_swap)

    try:
        proc = subprocess.Popen(argv)
    except OSError as exc:
        print(f"ERROR: cannot launch terminal build command (errno={exc.errno})", file=sys.stderr)
        return (127 if isinstance(exc, FileNotFoundError) else 126), obs

    thread = threading.Thread(target=sampler, daemon=True)
    thread.start()
    try:
        rc = proc.wait()
    finally:
        stop.set()
        thread.join(timeout=2.0)
    return (rc if rc >= 0 else 128 - rc), obs


def _record_link_resources(
    target: str,
    base_jobs: str,
    jobs: str,
    reason: str,
    snap_before: dict[str, Any],
    snap_after: dict[str, Any],
    obs: dict[str, int | None],
    rc: int,
) -> None:
    cg_mode = snap_after.get("cgroup_mode") if snap_after.get("cgroup_mode") not in (None, "none") else snap_before.get("cgroup_mode", "none")
    if cg_mode not in ("v1", "v2", "none"):
        cg_mode = "none"
    eff_cpus = snap_before.get("eff_cpus")
    eff_cpus_s = str(int(eff_cpus)) if isinstance(eff_cpus, int) and eff_cpus >= 0 else "na"
    quota_s = _quota_str(snap_before.get("cpu_quota_cpus"), bool(snap_before.get("cpu_quota_unlimited")))
    record(
        "linkres",
        target,
        base_jobs,
        jobs,
        reason,
        cg_mode,
        eff_cpus_s,
        quota_s,
        _mib(snap_before.get("mem_avail_bytes")),
        _mib(snap_after.get("mem_avail_bytes")),
        _mib(obs.get("min_avail")),
        _mib(snap_before.get("cg_mem_cur_bytes")),
        _mib(snap_after.get("cg_mem_cur_bytes")),
        _mib(obs.get("peak_mem")),
        _limit_mib(snap_before.get("cg_mem_max_bytes"), bool(snap_before.get("cg_mem_max_unlimited"))),
        _limit_mib(snap_before.get("cg_mem_high_bytes"), bool(snap_before.get("cg_mem_high_unlimited"))),
        _mib(snap_before.get("cg_swap_cur_bytes")),
        _mib(snap_after.get("cg_swap_cur_bytes")),
        _mib(obs.get("peak_swap")),
        _mib(snap_before.get("swap_free_bytes")),
        _mib(snap_after.get("swap_free_bytes")),
        _delta_int(snap_before.get("oom"), snap_after.get("oom")),
        _delta_int(snap_before.get("oom_kill"), snap_after.get("oom_kill")),
        _delta_int(snap_before.get("v1_failcnt"), snap_after.get("v1_failcnt")),
        _delta_sec(snap_before.get("cpu_usage_usec"), snap_after.get("cpu_usage_usec")),
        _delta_int(snap_before.get("nr_throttled"), snap_after.get("nr_throttled")),
        _delta_int(snap_before.get("throttled_usec"), snap_after.get("throttled_usec")),
        rc,
    )


def link(target: str, lock_path: str, argv: list[str], cgroup: Path | None = None) -> int:
    # This process is dedicated to a single LLD child. RUSAGE_CHILDREN
    # therefore measures this link alone, excluding Python and lock wait.
    cg_path = cgroup if cgroup is not None else Path("/sys/fs/cgroup")
    with open(lock_path, "a") as lock:
        wait_started = time.monotonic()
        fcntl.flock(lock, fcntl.LOCK_EX)
        wait = time.monotonic() - wait_started

        base_jobs = thin.link_jobs(argv)
        trace = os.environ.get("CI_THINLTO_TRACE", "")
        budget_lock = os.environ.get("CI_BUILD_BUDGET_LOCK", "")
        pgo_active = bool(os.environ.get("CI_PGO_CLANG_FLAGS") or os.environ.get("CI_PGO_LLD_FLAGS"))
        no4_marker = Path(f"{trace}.no4") if trace else None
        four_disabled = bool(no4_marker and no4_marker.exists())
        want_four = bool(
            os.environ.get("CI_THINLTO_HELPER")
            and base_jobs == "2"
            and os.environ.get("CI_BUILD_PHASE") == "main"
            and thin.link_cap(target) == 4
            and budget_lock
            and not pgo_active
            and not four_disabled
        )

        peer_busy = False
        with contextlib.ExitStack() as peer_stack:
            if want_four:
                try:
                    other = "mpv" if target == "ffmpeg" else "ffmpeg"
                    for suffix in ("peers", f"{other}.active"):
                        peer_file = peer_stack.enter_context(open(f"{budget_lock}.{suffix}", "a"))
                        fcntl.flock(peer_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except OSError:
                    peer_stack.close()
                    peer_busy = True

            if os.environ.get("CI_THINLTO_HELPER"):
                base_res, jobs, reason, snap_before = thin.adjust_link(
                    argv,
                    target,
                    peer_busy=peer_busy,
                    four_disabled=four_disabled,
                    cgroup=cgroup,
                )
            else:
                base_res, jobs, reason, snap_before = base_jobs, base_jobs, "fixed", {}
            if jobs is None:
                return run(argv)
            if jobs != "4":
                peer_stack.close()
            if not snap_before:
                try:
                    snap_before = thin.probe_resources(cg_path)
                except Exception:
                    snap_before = {}

            ru_before = resource.getrusage(resource.RUSAGE_CHILDREN)
            started = time.monotonic()
            rc, obs = _run_monitored(argv, cg_path, snap_before)
            elapsed = time.monotonic() - started
            ru_after = resource.getrusage(resource.RUSAGE_CHILDREN)

        try:
            snap_after = thin.probe_resources(cg_path)
        except Exception:
            snap_after = {}

        try:
            _update_observed(
                obs,
                snap_after.get("mem_avail_bytes"),
                snap_after.get("cg_mem_cur_bytes"),
                snap_after.get("cg_swap_cur_bytes"),
            )
            oom_delta = _delta_val(snap_before.get("oom"), snap_after.get("oom"))
            oom_kill_delta = _delta_val(snap_before.get("oom_kill"), snap_after.get("oom_kill"))
            failcnt_delta = _delta_val(snap_before.get("v1_failcnt"), snap_after.get("v1_failcnt"))
            swap_cur_delta = _delta_val(snap_before.get("cg_swap_cur_bytes"), snap_after.get("cg_swap_cur_bytes"))
            after_avail = snap_after.get("mem_avail_bytes")
            min_avail = obs.get("min_avail")
            if jobs == "4" and rc != 0 and no4_marker is not None:
                resource_fail = (
                    rc == 137
                    or (oom_delta is not None and oom_delta > 0)
                    or (oom_kill_delta is not None and oom_kill_delta > 0)
                    or (failcnt_delta is not None and failcnt_delta > 0)
                    or (swap_cur_delta is not None and swap_cur_delta > 0)
                    or (min_avail is not None and min_avail < _LOW_AVAIL_BYTES)
                    or (isinstance(after_avail, (int, float)) and after_avail < _LOW_AVAIL_BYTES)
                )
                if resource_fail:
                    with contextlib.suppress(OSError):
                        no4_marker.touch()
        except Exception:
            pass

        child_cpu = max(0.0, (ru_after.ru_utime - ru_before.ru_utime) + (ru_after.ru_stime - ru_before.ru_stime))
        if os.environ.get("CI_STAGE_ID"):
            record("stage-link", os.environ["CI_STAGE_ID"], jobs, f"{wait:.6f}")
        record("link", target, jobs, reason, f"{elapsed:.6f}", f"{child_cpu:.6f}",
               ru_after.ru_maxrss, f"{wait:.6f}", rc)
        try:
            _record_link_resources(target, base_res or jobs, jobs, reason, snap_before, snap_after, obs, rc)
        except Exception:
            pass
        return rc


def compile_limit(argv: list[str], cgroup: Path = Path("/sys/fs/cgroup")) -> tuple[int, str]:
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
        with open(os.environ["CI_LLD_LOCK_FILE"], "a") as link_lock:
            try:
                fcntl.flock(link_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return 2, "busy"
        return thin.compile_resource_limit(cgroup)
    except (OSError, KeyError, TypeError, ValueError, OverflowError):
        return 2, "unknown"


def cache_stats(extra_keys: tuple[str, ...] = ()) -> dict[str, int | None]:
    if os.environ.get("CI_BUILD_PHASE") != "main" or os.environ.get("CCACHE_DISABLE"):
        return {}
    return metrics.counters(
        metrics.probe("ccache", "--print-stats"),
        metrics.CACHE_KEYS + extra_keys + ("stats_zeroed_timestamp",),
    )


def reserve(target: str, argv: list[str], lock: Any) -> tuple[str, str]:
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


def build(target: str, argv: list[str]) -> int:
    # Keep safe_make's original retry and delete-on-error semantics on both
    # passes. Always leave the default goal and final links to the original -j.
    lock_path = os.environ.get("CI_BUILD_BUDGET_LOCK")
    object_time = 0.0
    rc = 0
    with open(lock_path, "a") if lock_path else contextlib.nullcontext() as lock:
        jobs, reason = reserve(target, argv, lock)
        # Each terminal link must exclude its own parent but see the other target.
        with open(f"{lock_path}.{target}.active", "a") if lock_path else contextlib.nullcontext() as peer:
            if peer is not None:
                fcntl.flock(peer, fcntl.LOCK_SH)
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


def configure(target: str, argv: list[str], cgroup: Path = Path("/sys/fs/cgroup")) -> int:
    """Measure each selected ExternalProject configure independently with explicit scope attribution."""
    if target not in metrics.CONFIGURE_PACKAGES:
        return run(argv)
    trace = os.environ.get("CI_THINLTO_TRACE", "")
    budget_lock = os.environ.get("CI_BUILD_BUDGET_LOCK", "")
    child_env = dict(os.environ)
    # CI_BUDGET_HELD prevents launcher recursion. Keep the target for LLD.
    child_env["CI_CONFIGURE_ID"] = str(os.getpid())

    counter_path: Path | None = None
    statslog_path: Path | None = None
    if trace:
        candidate = Path(f"{trace}.{target}-cfg.{os.getpid()}.cnt")
        try:
            candidate.write_text("", encoding="ascii")
            counter_path = candidate
            child_env["CI_CONFIGURE_TIMER"] = str(Path(__file__).with_name("configure_probe.sh"))
            child_env["CI_CONFIGURE_COUNTER"] = str(counter_path)
        except OSError:
            counter_path = None
        if os.environ.get("CI_BUILD_PHASE") == "main" and not os.environ.get("CCACHE_DISABLE"):
            statslog_path = Path(f"{trace}.{target}-cfg.{os.getpid()}.ccache")
            child_env["CCACHE_STATSLOG"] = str(statslog_path)

    start_overlap = False
    end_overlap = False
    before_stats: dict[str, int | None] = {}
    after_stats: dict[str, int | None] = {}
    cg_before: dict[str, Any] = {}
    cg_after: dict[str, Any] = {}

    try:
        with open(budget_lock, "a") if budget_lock else contextlib.nullcontext() as lock:
            if lock is not None:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    start_overlap = True
                fcntl.flock(lock, fcntl.LOCK_SH)
            with open(f"{budget_lock}.peers", "a") if budget_lock else contextlib.nullcontext() as peer:
                if peer is not None:
                    fcntl.flock(peer, fcntl.LOCK_SH)
                try:
                    before_stats = cache_stats(metrics.UNCACHEABLE_KEYS)
                except Exception:
                    before_stats = {}
                try:
                    cg_before = thin.probe_resources(cgroup)
                except Exception:
                    cg_before = {}
                ru_before = resource.getrusage(resource.RUSAGE_CHILDREN)
                started = time.monotonic()
                rc = run(argv, env=child_env)
                wall = time.monotonic() - started
                ru_after = resource.getrusage(resource.RUSAGE_CHILDREN)
                try:
                    cg_after = thin.probe_resources(cgroup)
                except Exception:
                    cg_after = {}
                try:
                    after_stats = cache_stats(metrics.UNCACHEABLE_KEYS)
                except Exception:
                    after_stats = {}
            if lock is not None:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    end_overlap = True

        try:
            child_cpu = max(0.0, (ru_after.ru_utime - ru_before.ru_utime) + (ru_after.ru_stime - ru_before.ru_stime))
            avg_cpus = f"{child_cpu / wall:.2f}" if wall > 0 else "na"
            cg_cpu_usec_delta = _delta_val(cg_before.get("cpu_usage_usec"), cg_after.get("cpu_usage_usec"))
            cg_cpu_s = f"{cg_cpu_usec_delta / 1e6:.3f}" if cg_cpu_usec_delta is not None else "na"
            cpu_overlap = (
                cg_cpu_usec_delta is not None
                and cg_cpu_usec_delta / 1e6 > child_cpu + max(1.0, 0.25 * child_cpu)
            )
            if start_overlap or end_overlap or cpu_overlap:
                peer_overlap = "yes"
            elif budget_lock and cg_cpu_usec_delta is not None:
                peer_overlap = "no"
            else:
                peer_overlap = "unknown"

            cc_calls = ld_calls = "na"
            if counter_path is not None:
                try:
                    counts = Counter(counter_path.read_text(encoding="ascii", errors="ignore").splitlines())
                    cc_calls = str(counts["c"])
                    ld_calls = str(counts["l"])
                except OSError:
                    cc_calls = ld_calls = "na"

            cfg_hits = cfg_misses = cfg_uncacheable = "na"
            if statslog_path is not None:
                try:
                    scounts: Counter[str] = Counter()
                    if statslog_path.is_file() and not statslog_path.is_symlink():
                        scounts.update(
                            line for line in metrics.read(statslog_path).splitlines()
                            if line in metrics.CACHE_KEYS or line in metrics.UNCACHEABLE_KEYS
                        )
                    cfg_hits = str(scounts["direct_cache_hit"] + scounts["preprocessed_cache_hit"])
                    cfg_misses = str(scounts["cache_miss"])
                    cfg_uncacheable = str(sum(scounts[key] for key in metrics.UNCACHEABLE_KEYS))
                except OSError:
                    cfg_hits = cfg_misses = cfg_uncacheable = "na"

            shared_hits = shared_misses = shared_uncacheable = "na"
            svalues, _ = metrics.cache_delta(before_stats, after_stats)
            if svalues is not None:
                shared_hits = str(svalues[0] + svalues[1])
                shared_misses = str(svalues[2])
            sunc = metrics.uncacheable_delta(before_stats, after_stats)
            if sunc is not None:
                shared_uncacheable = str(sunc)

            record(
                "configure",
                target,
                f"{wall:.6f}",
                f"{child_cpu:.6f}",
                avg_cpus,
                cg_cpu_s,
                peer_overlap,
                cc_calls,
                ld_calls,
                cfg_hits,
                cfg_misses,
                cfg_uncacheable,
                shared_hits,
                shared_misses,
                shared_uncacheable,
                rc,
                os.getpid(),
            )
        except Exception:
            pass
        return rc
    finally:
        for temp in (counter_path, statslog_path):
            if temp is not None:
                with contextlib.suppress(OSError):
                    temp.unlink(missing_ok=True)


if __name__ == "__main__":
    if sys.argv[1] == "configure":
        sys.exit(configure(os.environ.get("CI_CONFIGURE_TARGET", ""), sys.argv[2:]))
    package = os.environ["CI_THINLTO_TARGET"]
    if sys.argv[1] == "link":
        sys.exit(link(package, sys.argv[2], sys.argv[3:]))
    sys.exit(build(package, sys.argv[2:]))

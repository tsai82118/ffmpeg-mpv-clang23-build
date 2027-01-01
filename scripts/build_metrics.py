#!/usr/bin/env python3
"""Read-only, console-only observations of the runner and each Ninja invocation."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from collections import Counter, namedtuple
from pathlib import Path

NA = "n/a"
CGROUP = Path("/sys/fs/cgroup")
CACHE_KEYS = ("direct_cache_hit", "preprocessed_cache_hit", "cache_miss")
UNCACHEABLE_KEYS = (
    "called_for_link",
    "called_for_preprocessing",
    "unsupported_compiler_option",
    "unsupported_code_directive",
    "unsupported_source_language",
    "unsupported_environment_variable",
    "no_input_file",
    "multiple_source_files",
    "autoconf_test",
    "compiler_check_failed",
    "could_not_use_precompiled_header",
    "could_not_use_modules",
    "output_to_stdout",
    "bad_compiler_arguments",
    "bad_output_file",
    "disabled",
    "recache",
    "preprocessor_error",
    "compile_failed",
    "cannot_cache",
    "bad_extra_file",
    "empty_output",
)
EXTRA_KEYS = ("local_storage_write", "cleanups_performed", "compile_failed", "internal_error")
PROFILE_PACKAGES = ("openssl", "libjxl", "harfbuzz", "aom", "openal-soft", "svtav1")
STAMP = re.compile(rb"(?:^|/)([a-z0-9.+-]+)-stamp/\1-build$")


def read(path):
    try:
        return path.read_text(encoding="ascii", errors="replace").strip()
    except OSError:
        return ""


def probe(*command):
    try:
        return subprocess.check_output(command, text=True, timeout=5, stderr=subprocess.DEVNULL,
                                       env={**os.environ, "LC_ALL": "C"})
    except (OSError, subprocess.SubprocessError, UnicodeError):
        return ""


def root_disk():
    """Prefer known runner aliases. Never emit a mount path, UUID or arbitrary device name."""
    mount = probe("findmnt", "-rn", "-o", "SOURCE,FSTYPE", "/").split()
    lines = probe("df", "-PT", "/").splitlines()
    disk = lines[-1].split() if len(lines) >= 2 else []
    sources = [row[0].partition("[")[0] for row in (mount, disk) if row]
    fs = next((row[1] for row in (mount, disk) if len(row) > 1 and
               row[1] in {"ext2", "ext3", "ext4", "xfs", "btrfs", "overlay", "tmpfs", "zfs", "f2fs"}), NA)
    if "/dev/mapper/cow-root" in sources:
        return "cow-root", fs
    if "/dev/root" in sources:
        return "root", fs
    for source in sources:
        for pattern, kind in ((r"/dev/nvme\d+n\d+(?:p\d+)?", "nvme"), (r"/dev/[sv]d[a-z]+\d*", "disk"),
                              (r"/dev/(?:dm-\d+|mapper/.+)", "device-mapper"), (r"/dev/loop\d+", "loop"),
                              (r"overlay", "overlay")):
            if re.fullmatch(pattern, source):
                return kind, fs
    return "other", fs


def runner():
    # Allowlist fields. Never print the full environment, host name or disk identifiers.
    cpu = {}
    for line in probe("lscpu").splitlines():
        key, _, value = line.partition(":")
        cpu[key] = value.strip()
    model = re.sub(r"[^a-zA-Z0-9 .()+@_-]", "", cpu.get("Model name", ""))[:100]
    image = os.environ.get("ImageVersion", "")
    if not re.fullmatch(r"[0-9.]{1,32}", image):
        image = NA
    root, fs = root_disk()
    print(f'[runner] image_version={image} cpu="{model or NA}" logical_cpus={os.cpu_count() or NA} '
          f'threads_per_core={number(cpu.get("Thread(s) per core", "")) or NA} root={root} fs={fs}')


def number(value):
    return int(value) if re.fullmatch(r"[0-9]{1,20}", value) else None


def counters(text, keys):
    result = {}
    for line in text.splitlines():
        fields = line.split()
        if fields and fields[0] in keys:
            result[fields[0]] = number(fields[1]) if len(fields) == 2 else None
    return result


def snapshot(phase, log):
    data = counters(read(CGROUP / "cpu.stat"), ("usage_usec", "nr_throttled", "throttled_usec"))
    data.update(counters(read(CGROUP / "memory.events"), ("oom", "oom_kill")))
    if phase == "main":
        data["ccache"] = counters(probe("ccache", "--print-stats"),
                                  CACHE_KEYS + EXTRA_KEYS + ("stats_zeroed_timestamp",))
    try:
        stat = log.stat()
        data["log"] = [stat.st_ino, stat.st_size]
    except FileNotFoundError:
        data["log"] = [None, 0]
    except OSError:
        pass
    data["time"] = time.monotonic()
    return data


def delta(before, after, key):
    a, b = before.get(key), after.get(key)
    return b - a if a is not None and b is not None and b >= a else None


def cache_delta(before, after):
    reset = "stats_zeroed_timestamp"
    if (reset in before or reset in after) and (
            before.get(reset) is None or before[reset] != after.get(reset)):
        return None, "stats reset or unavailable"
    values = tuple(delta(before, after, key) for key in CACHE_KEYS)
    if None in values:
        return None, "missing or decreased counters"
    return values, None


def uncacheable_delta(before, after):
    reset = "stats_zeroed_timestamp"
    if (reset in before or reset in after) and (
            before.get(reset) is None or before[reset] != after.get(reset)):
        return None
    total = 0
    saw = False
    for key in UNCACHEABLE_KEYS:
        if key in before and key in after:
            value = delta(before, after, key)
            if value is None:
                return None
            total += value
            saw = True
    return total if saw else None


def cache_counts(direct, preprocessed, misses):
    hits = direct + preprocessed
    calls = hits + misses
    rate = f"{100 * hits / calls:.2f}%" if calls else NA
    return (f"cacheable={calls} hits={hits} direct={direct} preprocessed={preprocessed} "
            f"misses={misses} hit_rate={rate}")


def cache_summary(before, after):
    values, error = cache_delta(before, after)
    if error:
        return f"hit_rate=n/a ({error})"
    parts = [cache_counts(*values)]
    for key in EXTRA_KEYS:
        value = delta(before, after, key)
        if value is not None:
            parts.append(f"{key}={value}")
    return " ".join(parts)


def build_times(log, cursor):
    """ExternalProject build edges include linking. Ignore old and compacted logs."""
    times = {}
    if cursor is None:
        return times
    inode, offset = cursor
    try:
        with log.open("rb") as stream:
            stat = os.fstat(stream.fileno())
            if (inode is not None and stat.st_ino != inode) or stat.st_size < offset:
                return times
            stream.seek(offset)
            for line in stream:
                fields = line.split(b"\t", 4)
                if len(fields) != 5 or not (match := STAMP.search(fields[3])):
                    continue
                package = match[1].decode()
                if package not in ("ffmpeg", "mpv", *PROFILE_PACKAGES):
                    continue
                start, end = int(fields[0]), int(fields[1])
                if 0 <= start <= end:
                    times[package] = f"{(end - start) / 1000:.2f}"
    except (OSError, ValueError):
        return {}
    return times


def package_report(times, trace):
    """Read per-build-command stats logs, never the shared before/after counters."""
    for package in PROFILE_PACKAGES:
        path = Path(f"{trace}.{package}.ccache") if trace else None
        stats = Counter()
        if path and path.is_file() and not path.is_symlink():
            # ccache also writes source paths as comments. Only count known events.
            stats.update(line for line in read(path).splitlines() if line in CACHE_KEYS)
        if not stats and package not in times:
            continue
        summary = "cacheable=n/a direct_rate=n/a hit_rate=n/a"
        if stats:
            calls = sum(stats.values())
            summary = cache_counts(*(stats[key] for key in CACHE_KEYS))
            summary += f" direct_rate={100 * stats['direct_cache_hit'] / calls:.2f}%"
        print(f"[package-perf] phase=main target={package} build_s={times.get(package, NA)} "
              f"cache_scope=build-command {summary}")


# The private trace can also be written by upstream subprocesses. Only
# reproduce strictly validated fields, never a raw trace line.
REASON = r"available|limited|pressure|oom|swap|unknown|fixed|busy|cooldown|accounting"
SECONDS = r"([0-9]{1,12}\.[0-9]{1,6})"
OPT_INT = r"(na|[0-9]{1,12})"
OPT_BIG_INT = r"(na|[0-9]{1,15})"
OPT_LIMIT = r"(na|max|[0-9]{1,12})"
OPT_QUOTA = r"(na|max|[0-9]{1,6}\.[0-9]{1,2})"
OPT_SEC = r"(na|[0-9]{1,12}\.[0-9]{1,6})"
LINK = re.compile(rf"link (ffmpeg|mpv) ([0-9]{{1,9}}) ({REASON}) {SECONDS} {SECONDS} "
                  rf"([0-9]{{1,15}}) {SECONDS} ([0-9]{{1,3}})")
LINKRES = re.compile(
    rf"linkres (ffmpeg|mpv) ([0-9]{{1,9}}) ([0-9]{{1,9}}) ({REASON}) (v1|v2|none) "
    rf"(na|[0-9]{{1,6}}) {OPT_QUOTA} "
    rf"{OPT_INT} {OPT_INT} {OPT_INT} "
    rf"{OPT_INT} {OPT_INT} {OPT_INT} {OPT_LIMIT} {OPT_LIMIT} "
    rf"{OPT_INT} {OPT_INT} {OPT_INT} {OPT_INT} {OPT_INT} "
    rf"{OPT_INT} {OPT_INT} {OPT_INT} "
    rf"{OPT_SEC} {OPT_INT} {OPT_BIG_INT} ([0-9]{{1,3}})"
)
CONFIGURE = re.compile(
    rf"configure (ffmpeg) {SECONDS} {SECONDS} (na|[0-9]{{1,6}}\.[0-9]{{1,2}}) "
    rf"{OPT_SEC} (yes|no|unknown) {OPT_INT} {OPT_INT} "
    rf"{OPT_INT} {OPT_INT} {OPT_INT} {OPT_INT} {OPT_INT} {OPT_INT} ([0-9]{{1,3}})"
)
BUILD = re.compile(rf"build (ffmpeg|mpv) ([0-9]{{1,9}}) ({REASON}|config) {SECONDS} "
                   r"(na|[0-9]{1,20}) (na|[0-9]{1,20}) ([0-9]{1,3})")
COMPILE = re.compile(rf"cc (ffmpeg|mpv) {SECONDS} {SECONDS} {SECONDS} {SECONDS}")


def _fmt_opt(value):
    return NA if value == "na" else value


def compile_summary(calls):
    """Union of active Clang -c intervals, excluding gaps and link-only time."""
    if not calls:
        return "calls=0 wall_s=n/a span_s=n/a cpu_s=n/a avg_cpus=n/a"
    end = wall = cpu = 0.0
    calls.sort()
    for start, duration, user, system in calls:
        wall += max(0, start + duration - max(end, start))
        end = max(end, start + duration)
        cpu += user + system
    cores = f"{cpu / wall:.2f}" if wall else NA
    return (f"calls={len(calls)} wall_s={wall:.3f} span_s={end - calls[0][0]:.3f} "
            f"cpu_s={cpu:.3f} avg_cpus={cores}")


# Only bounded categories and timings from the Bash wrappers, never command lines.
PROBE = re.compile(
    rf"probe ([cl]) (zero|other|none) (off|on|none) (zero|other|none) (zero|other|none) ([01]) ([01]) "
    rf"{SECONDS} {SECONDS} {SECONDS}"
)


Probe = namedtuple("Probe", "kind opt lto llvm cgo rsp xlink wall user system")


def report_probes(phase, tool, calls, samples):
    if tool == "compiler":
        flags = "O0,fno-lto"
        details = f"fno_lto={sum(s.lto == 'off' for s in samples)}"

        def expected(s):
            return s.opt == "zero" and s.lto == "off"
    else:
        flags = "O0,lto-O0,lto-CGO0"
        details = (f"lto_O0={sum(s.llvm == 'zero' for s in samples)} "
                   f"lto_CGO0={sum(s.cgo == 'zero' for s in samples)}")

        def expected(s):
            return s.opt == s.llvm == s.cgo == "zero"

    matched = sum(expected(s) and s.rsp == s.xlink == "0" for s in samples)
    print(
        f"[ffmpeg-configure-{tool}] phase={phase} timed={len(samples)}/{calls} "
        f"wall_sum_s={sum(float(s.wall) for s in samples):.3f} "
        f"cpu_sum_s={sum(float(s.user) + float(s.system) for s in samples):.3f} "
        f"scope=inclusive expected={flags} matched={matched} "
        f"unverified={len(samples) - matched} rsp={sum(s.rsp == '1' for s in samples)} "
        f"xlink_lto={sum(s.xlink == '1' for s in samples)} O0={sum(s.opt == 'zero' for s in samples)} {details}"
    )


def terminal_report(phase, lines):
    probes = {"c": [], "l": []}
    for line in lines:
        if sample := PROBE.fullmatch(line.replace(",", ".")):
            probes[sample[1]].append(Probe(*sample.groups()))
        elif match := CONFIGURE.fullmatch(line):
            (target, wall_s, child_cpu_s, avg_cpus, cg_cpu_s, peer_overlap,
             cc_calls, ld_calls, cfg_hits, cfg_misses, cfg_unc,
             sh_hits, sh_misses, sh_unc, rc) = match.groups()
            print(
                f"[ffmpeg-configure] phase={phase} target={target} wall_s={wall_s} "
                f"child_cpu_s={child_cpu_s} avg_cpus={_fmt_opt(avg_cpus)} cg_cpu_s={_fmt_opt(cg_cpu_s)} "
                f"peer_overlap={peer_overlap} cc_calls={_fmt_opt(cc_calls)} ld_calls={_fmt_opt(ld_calls)} "
                f"cache_scope=configure-subprocess cache_hits={_fmt_opt(cfg_hits)} "
                f"cache_misses={_fmt_opt(cfg_misses)} cache_uncacheable={_fmt_opt(cfg_unc)} "
                f"shared_cache_scope=global-shared-window shared_cache_hits={_fmt_opt(sh_hits)} "
                f"shared_cache_misses={_fmt_opt(sh_misses)} shared_cache_uncacheable={_fmt_opt(sh_unc)} "
                f"exit_code={rc}"
            )
            for kind, tool, calls in (("c", "compiler", cc_calls), ("l", "linker", ld_calls)):
                report_probes(phase, tool, calls, probes[kind])
                probes[kind].clear()
    for target in ("ffmpeg", "mpv"):
        tag = f"phase={phase} target={target}"
        calls = []
        links = res_links = failures = fallbacks = 0
        total = peak = 0
        for line in lines:
            if match := COMPILE.fullmatch(line.replace(",", ".")):
                if match[1] == target:
                    calls.append(tuple(map(float, match.groups()[1:])))
            elif (match := BUILD.fullmatch(line)) and match[1] == target:
                _, jobs, reason, prepass, hits, misses, rc = match.groups()
                print(f"[terminal-compile] {tag} jobs={jobs if jobs != '0' else NA} reason={reason} "
                      f"scope=clang-c {compile_summary(calls)} object_pass_s={float(prepass):.3f} "
                      f"cache_scope=build-window cache_hits={NA if hits == 'na' else hits} "
                      f"cache_misses={NA if misses == 'na' else misses} build_exit={rc}")
                calls.clear()
            elif (match := LINK.fullmatch(line)) and match[1] == target:
                _, jobs, reason, wall, cpu, rss, wait, rc = match.groups()
                links += 1
                failures += int(rc) != 0
                fallbacks += jobs == "2" and reason != "fixed"
                total += float(wall)
                peak = max(peak, int(rss))
                print(f"[thinlto-perf] {tag} link={links} jobs={jobs} reason={reason} "
                      f"wall_s={wall} cpu_s={cpu} max_rss_mib={int(rss) / 1024:.2f} "
                      f"lock_wait_s={wait} exit_code={rc}")
            elif (match := LINKRES.fullmatch(line)) and match[1] == target:
                (_, base_jobs, jobs, reason, cg_mode, eff_cpus, cpu_quota,
                 avail_b, avail_a, avail_min,
                 cg_mem_b, cg_mem_a, cg_mem_peak, cg_mem_max, cg_mem_high,
                 cg_swap_b, cg_swap_a, cg_swap_peak, swap_free_b, swap_free_a,
                 oom_d, oom_kill_d, failcnt_d, cg_cpu_s, nr_thr_d, thr_us_d, rc) = match.groups()
                res_links += 1
                print(
                    f"[thinlto-res] {tag} link={res_links} cg={cg_mode} eff_cpus={_fmt_opt(eff_cpus)} "
                    f"cpu_quota={_fmt_opt(cpu_quota)} base_jobs={base_jobs} jobs={jobs} reason={reason} "
                    f"mem_avail_mib={_fmt_opt(avail_b)}->{_fmt_opt(avail_a)}(obs_min={_fmt_opt(avail_min)}) "
                    f"cg_mem_mib={_fmt_opt(cg_mem_b)}->{_fmt_opt(cg_mem_a)}(obs_peak={_fmt_opt(cg_mem_peak)},"
                    f"max={_fmt_opt(cg_mem_max)},high={_fmt_opt(cg_mem_high)}) "
                    f"cg_swap_mib={_fmt_opt(cg_swap_b)}->{_fmt_opt(cg_swap_a)}(obs_peak={_fmt_opt(cg_swap_peak)}) "
                    f"swap_free_mib={_fmt_opt(swap_free_b)}->{_fmt_opt(swap_free_a)} "
                    f"oom_delta={_fmt_opt(oom_d)} oom_kill_delta={_fmt_opt(oom_kill_d)} "
                    f"failcnt_delta={_fmt_opt(failcnt_d)} cg_cpu_s={_fmt_opt(cg_cpu_s)} "
                    f"nr_throttled_delta={_fmt_opt(nr_thr_d)} throttled_usec_delta={_fmt_opt(thr_us_d)} "
                    f"exit_code={rc}"
                )
        if links:
            print(f"[thinlto-summary] {tag} links={links} total_wall_s={total:.3f} "
                  f"max_rss_mib={peak / 1024:.2f} fallback_count={fallbacks} failed={failures}")


def report(phase, log, before):
    after = snapshot(phase, log)
    elapsed = after["time"] - before["time"]
    usage = delta(before, after, "usage_usec")
    cores = f"{usage / 1e6 / elapsed:.2f}" if usage is not None and elapsed > 0 else NA
    times = build_times(log, before.get("log"))
    parts = [f"[build-perf] phase={phase} wall_s={elapsed:.2f} avg_cpus={cores}",
             f"ffmpeg_build_s={times.get('ffmpeg', NA)} mpv_build_s={times.get('mpv', NA)}"]
    for key in ("nr_throttled", "throttled_usec", "oom", "oom_kill"):
        value = delta(before, after, key)
        parts.append(f"{key}={value if value is not None else NA}")
    for key in ("memory.peak", "memory.swap.peak"):
        peak = number(read(CGROUP / key))
        parts.append(f"cgroup_{key}_MiB={peak // 2**20 if peak is not None else NA}")
    print(" ".join(parts))
    trace = os.environ.get("CI_THINLTO_TRACE")
    if trace:
        lines = read(Path(trace)).splitlines()
        counts = Counter(line for line in lines if line.startswith(("ffmpeg ", "mpv ")))
        for line, count in sorted(counts.items()):
            if re.fullmatch(rf"(ffmpeg|mpv) [234] ({REASON})", line):
                package, jobs, reason = line.split()
                print(f"[thinlto] phase={phase} target={package} jobs={jobs} reason={reason} links={count}")
        if not counts and os.environ.get("CI_THINLTO_HELPER"):
            print(f"[thinlto] phase={phase} no eligible links observed")
        terminal_report(phase, lines)
    if phase == "main":
        print("[ccache] phase=main delta", cache_summary(before["ccache"], after["ccache"]))
        package_report(times, trace)


if __name__ == "__main__":
    if sys.argv[1:] == ["runner"]:
        runner()
    else:
        action, phase, directory, *args = sys.argv[1:]
        path = Path(directory) / ".ninja_log"
        if action == "start":
            print(json.dumps(snapshot(phase, path)))
        elif action == "finish":
            report(phase, path, json.loads(args[0]))
        else:
            raise SystemExit("expected runner, start or finish")

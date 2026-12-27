#!/usr/bin/env python3
"""Read-only, console-only observations of the runner and each Ninja invocation."""

from __future__ import annotations

from collections import Counter
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time


NA = "n/a"
CGROUP = Path("/sys/fs/cgroup")
CACHE_KEYS = ("direct_cache_hit", "preprocessed_cache_hit", "cache_miss")
EXTRA_KEYS = ("local_storage_write", "cleanups_performed", "compile_failed", "internal_error")
STAMP = re.compile(rb"(?:^|/)(ffmpeg|mpv)-stamp/\1-build$")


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


def cache_summary(before, after):
    reset = "stats_zeroed_timestamp"
    if (reset in before or reset in after) and (
            before.get(reset) is None or before[reset] != after.get(reset)):
        return "hit_rate=n/a (stats reset or unavailable)"
    direct, preprocessed, misses = (delta(before, after, key) for key in CACHE_KEYS)
    if None in (direct, preprocessed, misses):
        return "hit_rate=n/a (missing or decreased counters)"
    hits = direct + preprocessed
    calls = hits + misses
    rate = f"{100 * hits / calls:.2f}%" if calls else NA
    parts = [f"cacheable={calls} hits={hits} direct={direct} preprocessed={preprocessed} "
             f"misses={misses} hit_rate={rate}"]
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
                start, end = int(fields[0]), int(fields[1])
                if 0 <= start <= end:
                    times[match[1].decode()] = f"{(end - start) / 1000:.2f}"
    except (OSError, ValueError):
        return {}
    return times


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
        counts = Counter(read(Path(trace)).splitlines())
        for line, count in sorted(counts.items()):
            if re.fullmatch(r"(ffmpeg|mpv) [23] (available|limited|pressure|oom|swap|unknown)", line):
                package, jobs, reason = line.split()
                print(f"[thinlto] phase={phase} target={package} jobs={jobs} reason={reason} links={count}")
        if not counts:
            print(f"[thinlto] phase={phase} no eligible links observed")
    if phase == "main":
        print("[ccache] phase=main delta", cache_summary(before["ccache"], after["ccache"]))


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

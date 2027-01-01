"""Strictly decode command-level samples from one Ninja phase."""

import re
from collections import defaultdict

from package_stage import INTERVAL, NAME, STEPS

ID = r"([1-9][0-9]{0,9}-[0-9]{1,21})"
NUMBER = r"[0-9]{1,10}\.[0-9]{1,6}"
SEC = f"({NUMBER})"
JOB = r"([1-9][0-9]{0,3})"
START = re.compile(rf"stage-start {ID} ({NAME}) ({'|'.join(STEPS)}) ([01]) ([0-9]{{1,4}})")
END = re.compile(rf"stage-end {ID} {SEC} {SEC} (na|{NUMBER}) (na|{NUMBER}) "
                 r"([0-9]{1,12}) ([0-9]{1,12}) ([0-9]{1,6}) ([0-9]{1,3}) (na|[0-9]{1,15}) (na|[0-9]{1,15})")
JOBS = re.compile(rf"stage-jobs {ID} (make|objects|retry|install|ninja|meson) {JOB}")
LINK = re.compile(rf"stage-link {ID} {JOB} {SEC}")
LD = re.compile(rf"stage-ld {ID} (na|[1-9][0-9]{{0,3}})")
WAIT = re.compile(rf"stage-wait {ID} {SEC}")
NA = "n/a"


def fmt(value):
    return NA if value is None else f"{value:.3f}"


def pct(avg, cap):
    return fmt(100 * avg / cap if avg is not None and cap else None)


def stage_report(phase, lines, origin, cap, manifest, edges):
    if phase not in ("main", "pgo-gen"):
        return
    if not isinstance(cap, (int, float)) or not 0 < cap <= 65536:
        cap = None
    starts, ends = {}, {}
    ld_flags = defaultdict(set)
    events, links, waits = defaultdict(list), defaultdict(list), defaultdict(list)
    for line in lines:
        if not line.startswith("stage-") or len(line) > 256:
            continue
        if m := START.fullmatch(line):
            stamp = "download" if m[3] == "extract" and (m[2], "extract") not in manifest else m[3]
            if (m[2], stamp) in manifest:
                starts.setdefault(m[1], (m[2], m[3], stamp, m[4] == "1", int(m[5])))
        elif m := END.fullmatch(line):
            ends.setdefault(m[1], m.groups()[1:])
        elif m := JOBS.fullmatch(line):
            events[m[1]].append((m[2], int(m[3])))
        elif m := LD.fullmatch(line):
            ld_flags[m[1]].add(m[2])
        elif m := LINK.fullmatch(line):
            links[m[1]].append((int(m[2]), float(m[3])))
        elif m := WAIT.fullmatch(line):
            waits[m[1]].append(float(m[2]))

    print(f"[package-stage-scope] phase={phase} time=monotonic-since-phase-start "
          "cpu=reaped-subtree-excludes-external-daemons rss=linux-max-single-child "
          "tree=sampled-sum-shared-pages-may-repeat-short-peaks-may-be-missed "
          "cgroup=runner-shared wall=overlapping-includes-waits io=rusage-blocks-not-wait-time "
          "backend=terminal-decisions lld_flag=configured-only gaps=candidates-not-savings")
    slow, gaps, observed = [], [], set()
    unknown = combined_count = 0
    for ident, (package, step, stamp, combined, requested) in starts.items():
        if ident not in ends:
            continue
        a, b, u, s, rss, peak, count, rc, reads, writes = ends[ident]
        start, end = float(a) - origin, float(b) - origin
        wall = end - start
        if not (-0.001 <= start <= end <= 604800 and int(rc) <= 255):
            continue
        if (u == "na") != (s == "na") or bool(int(peak)) != bool(int(count)):
            continue
        if (u == "na") != (reads == "na") or (u == "na") != (writes == "na"):
            continue
        user, system = (None, None) if u == "na" else (float(u), float(s))
        cpu = user + system if user is not None else None
        avg = cpu / wall if cpu is not None and wall else None
        observed.add((package, stamp))
        actions = events[ident]
        values = {n for _, n in actions} if actions else {requested}
        jobs = next(iter(values)) if len(values) == 1 else None
        history = ",".join(f"{tool}:{n}" for tool, n in actions[:8]) or NA
        if len(actions) > 8:
            history += ",more"
        backend = ",".join(str(n) for n, _ in links[ident][:8]) or NA
        # The whole invocation also includes the backend. Do not divide
        # mixed CPU seconds by a Make/Ninja budget or subtract lock waits.
        flags = ld_flags[ident]
        ld_limit = next(iter(flags)) if len(flags) == 1 and "na" not in flags else NA
        denominator = jobs if not (links[ident] or flags) else None
        unknown += int(not jobs)
        combined_count += int(combined)
        label = "combined" if combined else step
        tag = f"package={package} step={label} invocation={ident}"
        slow.append((wall, tag))
        if denominator and avg is not None and avg < denominator and not combined:
            gaps.append(((denominator - avg) * wall, tag))
        print(f"[package-stage-perf] phase={phase} {tag} boundary={step} "
              f"start_s={start:.6f} end_s={end:.6f} wall_s={wall:.6f} "
              f"user_s={u if user is not None else NA} system_s={s if system is not None else NA} "
              f"cpu_s={fmt(cpu)} avg_cpus={fmt(avg)} allocated_jobs={jobs or NA} "
              f"job_events={history} backend_jobs={backend} lld_flag_jobs={ld_limit} effective_cpus={cap or NA} "
              f"use_allocated_pct={pct(avg, denominator)} use_runner_pct={pct(avg, cap)} "
              f"max_single_proc_rss_mib={fmt(int(rss)/1024 if int(rss) else None)} "
              f"observed_tree_rss_peak_mib={fmt(int(peak)/1024 if int(count) else None)} "
              f"samples={count} sampling_interval_s={INTERVAL} "
              f"inblock={reads if reads != 'na' else NA} oublock={writes if writes != 'na' else NA} "
              f"install_wait_s={fmt(sum(waits[ident]) if waits[ident] else None)} "
              f"lld_wait_s={fmt(sum(v for _, v in links[ident]) if links[ident] else None)} exit_code={rc}")
    stamps = {(edge.package, edge.step) for edge in edges if edge.step in STEPS}
    print(f"[package-stage-summary] phase={phase} observed={len(slow)} started={len(starts)} "
          f"unknown_jobs={unknown} combined={combined_count} "
          f"completed_stamps_with_samples={len(stamps & observed)} completed_stamps_including_empty={len(stamps)}")
    for kind, rows in (("slow-wall-s", slow), ("candidate-unused-job-cpu-s", gaps)):
        for score, tag in sorted(rows, reverse=True)[:5]:
            print(f"[package-stage-top] phase={phase} metric={kind} value={score:.3f} {tag}")

"""Linux per-command observation. Never execute a second time on telemetry failure."""

import os
import re
import select
import signal
import subprocess
import sys
import time
from pathlib import Path

try:
    import resource
except ImportError:
    resource = None

NAME = r"[A-Za-z0-9_][A-Za-z0-9_.+-]{0,95}"
STEPS = ("configure", "build", "install", "patch", "download", "extract")
INTERVAL = 1.5


def emit(trace, *fields):
    try:
        with open(trace, "a", encoding="ascii") as out:
            out.write(" ".join(map(str, fields)) + "\n")
    except (OSError, ValueError):
        pass


def usage():
    try:
        return resource.getrusage(resource.RUSAGE_CHILDREN)
    except (AttributeError, OSError, ValueError):
        return None


def identity(path):
    # comm can contain spaces and closing parentheses. Field 22 is starttime.
    return (path / "stat").read_bytes().rsplit(b")", 1)[1].split()[19]


def tree_kib(root, born):
    """Best effort snapshot rooted at the invocation, never a global process scan."""
    if not born or identity(root) != born:
        return None
    pending = [(root, born)]
    seen = set()
    total = 0
    while pending:
        path, token = pending.pop()
        if path in seen:
            continue
        seen.add(path)
        if len(seen) > 1024:
            return None
        status = (path / "status").read_bytes()
        rss = re.search(rb"(?m)^VmRSS:\s+([0-9]+)\s+kB", status)
        if not rss:
            return None
        total += int(rss[1])
        for task in (path / "task").iterdir():
            for pid in (task / "children").read_text().split():
                if not pid.isdecimal():
                    return None
                child = root.parent / pid
                stamp = identity(child)
                if (child / "stat").read_bytes().rsplit(b")", 1)[1].split()[1] != path.name.encode():
                    return None
                pending.append((child, stamp))
        if identity(path) != token:
            return None
    return total if identity(root) == born else None


def classify(step, argv):
    """Read explicit tool options only. safe_make and dynamic helpers report at dispatch."""
    names = [os.path.basename(arg) for arg in argv]
    combined = ("--build-rav1e" in argv or "cargo-cinstall" in names
                or any(pair in (("xtask", "install"), ("cargo", "cinstall"))
                       for pair in zip(names, names[1:]))
                or ("wave3_helper.py" in names and any(arg in (
                    "build_quirc", "build_flite", "build_pystring", "build_librsvg", "build_whisper")
                    for arg in argv)))
    if "safe_make.sh" in names and "install" in argv and (step == "build" or "all" in argv):
        combined = True
    if step not in ("build", "install", "configure") or "safe_make.sh" in names or "wave3_helper.py" in names:
        return combined, 0
    cargo = "cargo" in names or "cargo-cinstall" in names or "--build-rav1e" in argv
    jobs = os.environ.get("CARGO_BUILD_JOBS", "") if cargo else ""
    if cargo or any(tool in names for tool in ("ninja", "make", "gmake", "meson")):
        if "make" in names or "gmake" in names:
            combined |= "install" in argv and (step == "build" or "all" in argv)
        for i, arg in enumerate(argv):
            if arg == "--":
                break
            if arg in ("-j", "--jobs"):
                jobs = argv[i+1] if i+1 < len(argv) else ""
            elif match := re.fullmatch(r"(?:-j|--jobs=)([0-9]+)", arg):
                jobs = match[1]
    return combined, int(jobs) if re.fullmatch(r"[1-9][0-9]{0,3}", jobs) else 0


def wait_sampled(child, proc):
    # A pidfd wakes immediately on exit, unlike Popen.wait(timeout)'s
    # exponential polling delay. If unavailable, keep ordinary blocking wait.
    samples = peak = 0
    fd = None
    try:
        root = proc / str(child.pid)
        born = identity(root)
        fd = os.pidfd_open(child.pid)
        poll = select.poll()
        poll.register(fd, select.POLLIN)
        while not poll.poll(int(INTERVAL * 1000)):
            try:
                value = tree_kib(root, born)
                if value is not None:
                    samples += 1
                    peak = max(peak, value)
            except (OSError, ValueError, IndexError):
                continue
    except (AttributeError, OSError, ValueError, IndexError):
        pass
    finally:
        if fd is not None:
            os.close(fd)
    return child.wait(), peak, samples


def measure(package, step, argv, proc=Path("/proc")):
    # An empty ExternalProject placeholder has no process or sample.
    # Check before both execvp (no telemetry) and Popen (measured).
    if not argv or argv == [""]:
        return 0
    if not argv[0]:
        print("Package stage has arguments but no executable", file=sys.stderr)
        return 126
    trace = os.environ.get("CI_THINLTO_TRACE")
    if (not trace or os.environ.get("CI_STAGE_ID") or resource is None or sys.platform != "linux"
            or step not in STEPS or not re.fullmatch(NAME, package)):
        try:
            os.execvp(argv[0], argv)
        except OSError as exc:
            return 127 if isinstance(exc, FileNotFoundError) else 126
    if step == "download" and any(re.fullmatch(r"extract-[^/]+\.cmake", os.path.basename(x)) for x in argv):
        step = "extract"
    combined, jobs = classify(step, argv)
    ident = f"{os.getpid()}-{time.monotonic_ns()}"
    env = dict(os.environ, CI_STAGE_ID=ident)
    child = None
    pending = []

    def forward(sig, frame):
        if child is None:
            pending.append(sig)
        else:
            try:
                child.send_signal(sig)
            except OSError:
                pass

    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, forward)
    emit(trace, "stage-start", ident, package, step, int(combined), jobs)
    before = usage()
    start = time.monotonic()
    samples = peak = 0
    try:
        child = subprocess.Popen(argv, env=env, close_fds=False)
    except (OSError, ValueError) as exc:
        rc = 127 if isinstance(exc, FileNotFoundError) else 126
        print(f"Package command failed to start (exit {rc})", file=sys.stderr)
    else:
        for sig in pending:
            forward(sig, None)
        rc, peak, samples = wait_sampled(child, proc)
        if rc < 0:
            rc = 128 - rc
    end = time.monotonic()
    after = usage()
    if before and after and child is not None:
        user = f"{max(0, after.ru_utime - before.ru_utime):.6f}"
        system = f"{max(0, after.ru_stime - before.ru_stime):.6f}"
        rss = after.ru_maxrss
        reads = max(0, after.ru_inblock - before.ru_inblock)
        writes = max(0, after.ru_oublock - before.ru_oublock)
    else:
        user = system = reads = writes = "na"
        rss = 0
    emit(trace, "stage-end", ident, f"{start:.6f}", f"{end:.6f}", user, system, rss, peak, samples, rc, reads, writes)
    return rc


if __name__ == "__main__":
    if len(sys.argv) < 3:
        sys.exit("Expected package and stage metadata")
    sys.exit(measure(sys.argv[1], sys.argv[2], sys.argv[3:]))

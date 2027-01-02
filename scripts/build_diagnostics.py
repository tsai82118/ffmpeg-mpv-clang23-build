#!/usr/bin/env python3
"""Stream sanitized CI output and inspect local build logs only after failure."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import textwrap
from collections import deque
from pathlib import Path

ANSI = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07]*\x07)|[\x00-\x08\x0b-\x1f\x7f]")
SECRET = re.compile(
    r"(?i)(?:token|pass(?:word|wd|phrase)?|secret|credentials?|api[_-]?key|access[_-]?key(?:_id)?|"
    r"private[_-]?key|auth(?:orization)?|cookie|signature|webhook(?:_url)?|client[_-]?secret)"
    r"""["']?\s*[:=]|\bbearer\s+\S+|\bbasic\s+[a-z0-9+/]{8,}"""
    r"|(?:^|\s)(?:--(?:token|password|user|api-key|credentials|oauth2-bearer)|-u)(?:=|\s+)\S+"
)
TOKEN = re.compile(r"(?:github_pat_|gh[oprsu]_|glpat-|xox[baprs]-)[\w-]+|(?:AKIA|ASIA)[A-Z0-9]{16}|eyJ[\w-]+\.[\w-]+\.[\w-]+")
URL = re.compile(r"""(?i)\b(?:https?|ssh|git|ftp)://[^\s"'<>]+""")
KEY_BEGIN = re.compile(r"-----BEGIN [^-]*PRIVATE KEY-----")
KEY_END = re.compile(r"-----END [^-]*PRIVATE KEY-----")
# Ignore Ninja/CMake dispatch failures and compiler options such as -Werror.
ERROR = re.compile(
    r"(?i)(?:^|[\s:])(?:fatal(?: error)?|error(?:\[\w+\])?|panic|exception)\s*:"
    r"|\b(?:undefined (?:reference|symbol)|no space left on device|cannot allocate memory|"
    r"out of memory|oom[- ]kill|killed(?: signal)?|segmentation fault|text file busy|ETXTBSY|"
    r"permission denied|no rule to make target|unknown option|command not found|"
    r"no such file or directory|failed to (?:download|clone|fetch)|traceback \(most recent call last\))"
    r"|^CMake Error(?! at .*-(?:build|install|configure|download|patch)-.*\.cmake)"
    r"|^ninja: error:|^configure: error:|^ERROR\s+\S|^(?:docker: )?Error response from daemon:"
)
TARGET = re.compile(r"(?:^|[\s/])packages/([\w.+-]+)-prefix/src/\1-stamp/([\w.+-]+)")
STEPS = ("archive", "configure", "build", "install", "download", "patch", "update")
SUFFIXES = tuple(f"-{step}-{side}.log" for step in STEPS for side in ("err", "out"))


class Redactor:
    def __init__(self):
        self.in_key = False
        self.values = {v for k, v in os.environ.items() if len(v) >= 6 and SECRET.search(k + "=")}

    def clean(self, line: str) -> str:
        line = ANSI.sub("", line)
        if self.in_key or KEY_BEGIN.search(line):
            self.in_key = not KEY_END.search(line)
            return "[redacted private key]"
        if SECRET.search(line):
            return "error: [redacted credentials]" if ERROR.search(line) else "[redacted credentials]"
        for value in self.values:
            line = line.replace(value, "***")
        line = TOKEN.sub("***", line)
        if "://" in line:
            line = URL.sub(lambda m: "[redacted URL]" if any(c in m[0] for c in "@?#") else m[0], line)
        # Build output must never be interpreted as a runner workflow command.
        if line.lstrip().startswith("::"):
            line = "[log] " + line
        return line.replace("##[", "# #[")


def safe_lines(stream):
    """Bound even a single corrupt line. Do not expose partial credentials."""
    redact = Redactor()
    limit = 64 * 1024
    while raw := stream.readline(limit + 1):
        if len(raw) > limit:
            while raw and not raw.endswith(b"\n"):
                raw = stream.readline(limit)
            yield "[oversized line omitted]"
        else:
            yield redact.clean(raw.decode("utf-8", "replace").rstrip("\r\n"))


class Excerpt:
    def __init__(self):
        self.tail = deque(maxlen=100)
        self.context = []
        self.line = 0
        self.cause = ""

    def add(self, number, line):
        text = line if len(line) <= 1200 else line[:1197] + "..."
        # A recovered ETXTBSY must not outrank a later failure in the same step.
        if "[safe-make] Serial -j1 retry succeeded" in line:
            self.line = 0
            self.cause = ""
            self.context.clear()
        if self.line and number <= self.line + 30:
            self.context.append(text)
        elif not self.line and not line.startswith(("[monitor ", "FAILED:", "ninja: build stopped", "[log] ",
                                                   "[check-updates] Retry wave ")) \
                and "conftest." not in line and ERROR.search(line):
            self.line = number
            self.cause = text
            self.context = [*list(self.tail)[-30:], text]
        self.tail.append(text)

    def report(self, name):
        if self.line:
            print(f"\n--- [FIRST ERROR] {name}:{self.line} (context +/-30) ---")
            print(*self.context, sep="\n")


def resource_summary(work: Path, cgroup=Path("/sys/fs/cgroup")):
    def fields(path):
        try:
            return dict(re.findall(r"(?m)^(\w+):?\s+(\d+)", path.read_text(encoding="ascii")))
        except (OSError, UnicodeError):
            return {}

    mem = fields(Path("/proc/meminfo"))
    try:
        disk = shutil.disk_usage(work if work.is_dir() else "/")
        space = f"{disk.free // 1024}/{disk.total // 1024}"
    except OSError:
        space = "n/a"
    events = fields(cgroup / "memory.events") or fields(cgroup / "memory/memory.oom_control")
    counters = " ".join(f"{k}={events.get(k, 'n/a')}" for k in ("oom", "oom_kill", "oom_group_kill"))
    print(f"[resources] KiB RAM available/total={mem.get('MemAvailable', 'n/a')}/{mem.get('MemTotal', 'n/a')} "
          f"swap free/total={mem.get('SwapFree', 'n/a')}/{mem.get('SwapTotal', 'n/a')} disk free/total={space}")
    print(f"[resources] cgroup counters (cumulative) {counters}")


def download_cause(context):
    """Extract libcurl status even when a generated CMake header comes first."""
    host = ""
    for line in [*context.context, *context.tail]:
        if match := re.search(r"downloading 'https?://([a-zA-Z0-9.-]{1,128})/", line):
            host = match[1]
        if match := re.search(r"status_code:\s*(\d{1,3})\b", line):
            code = match[1]
            reason = {"6": "DNS failure", "7": "connection failed", "28": "timeout",
                      "35": "TLS handshake failure", "60": "TLS certificate failure"}.get(code)
            if reason:
                return f"{host} {reason} (curl {code})".strip()
        if match := re.search(r"(?:HTTP/\S+\s+|returned error: )([45]\d\d)\b", line):
            return f"{host} HTTP {match[1]}".strip()
        if re.search(r"hash mismatch|hash does not match", line, re.I):
            return "archive hash mismatch"
    return ""


def annotation_cause(context: Excerpt) -> str:
    """Prefer final per-package failures over a generic verification summary."""
    if context.cause.startswith("ERROR: [ci-check] Verification incomplete"):
        failures = []
        for line in context.context:
            if not re.match(r"^  - \S+ \[(UNREACHABLE|MISSING_REF|AMBIGUOUS_REF)\] ", line):
                continue
            # Avoid repeating the remote URL in Git's HTTP error.
            line = re.sub(r": fatal: unable to access .+?: The requested URL returned error: (\d{3})$",
                          r" - HTTP \1", line)
            failures.append(line[4:])
        if failures:
            return " | ".join(failures)
    if context.cause.startswith("Traceback (most recent call last)"):
        for line in reversed(context.tail):
            if re.match(r"^[\w.]+(?:Error|Exception|BadZipFile): ", line):
                return line
    return context.cause


def annotate_failure(stage: str, rc: int, cause: str, *, warning: bool = False) -> None:
    # Only the outer wrapper emits runner commands, after filtering both
    # streams and seeing the final status. Never trust a child-supplied title.
    if os.environ.get("GITHUB_ACTIONS") != "true" or os.environ.get("CI_RETRIES_LEFT", "0") != "0":
        return
    message = f"[{stage}] {cause or 'See the failed step log for details'} (exit {rc})"
    message = " ".join(message.split())
    if len(message) > 600:
        message = message[:570] + f"... (exit {rc})"
    release = stage in {"release-revisions", "release-assets", "release"}
    title = "Release blocked" if release else "CI failure"
    if warning:
        title = "Release retry"
    level = "warning" if warning else "error"
    print(f"::{level} title={title}::" + message.replace("%", "%25"), flush=True)
    if release and (summary := os.environ.get("GITHUB_STEP_SUMMARY")):
        # Keep artifact-supplied text inert in Markdown. A reporting error must
        # never replace the release gate's exit status.
        try:
            with Path(summary).open("a", encoding="utf-8", newline="\n") as out:
                body = textwrap.fill(message.replace("`", "'"), width=100, break_on_hyphens=False)
                out.write(f"\n### {title}\n\n```text\n{body}\n```\n")
        except OSError:
            print("[ci-failure] Could not append the release reason to the job summary", flush=True)


def publication_event(phase, attempt, status, rc, detail, *, warning=False):
    redact = Redactor()
    context = (f"phase={phase} HTTP={status or 'n/a'} attempt={attempt} "
               f"run={os.getenv('GITHUB_RUN_ID')} commit={os.getenv('GH_SHA')} "
               f"tag=build-{os.getenv('BUILD_STAMP')}")
    recovery = ("Rechecking remote state before retry. " if warning else
                "Cleanup blocked. Inspect tag and assets, rerun only Publish GitHub Release "
                "before build artifacts expire. ")
    safe = " ".join(redact.clean(line) for line in detail.splitlines())
    annotate_failure("release", rc, f"{redact.clean(context)} {recovery}{safe}", warning=warning)


def run_filtered(stage, command):
    """Mask both streams before the runner sees them. Never spool a second build log."""
    context = Excerpt()
    reported = trapped = False
    log_cause = ""
    location = stage
    with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT) as proc:
        for i, line in enumerate(safe_lines(proc.stdout), 1):
            print(line, flush=True)
            if line.startswith("==> [ci:"):
                context = Excerpt()
                reported = trapped = False
                log_cause = ""
                location = stage
            if line.startswith("[ci-failure]"):
                trapped = True
                if match := re.match(r"\[ci-failure\] stage=([\w.-]+) file=build-ci.sh line=(\d+) ", line):
                    location = f"{match[1]} build-ci.sh:{match[2]}"
            if trapped and line.startswith("[ci-cause] "):
                log_cause = line.removeprefix("[ci-cause] ")
            if line.startswith("--- [FIRST ERROR]"):
                reported = True
            if not trapped and not reported:
                context.add(i, line)
        rc = proc.wait()
    if rc:
        rc = rc if rc > 0 else 128 - rc
        if not reported:
            context.report(f"{stage} console")
        if not trapped:
            # SIGKILL and failures starting Docker cannot run the container EXIT trap.
            print(f"[ci-failure] stage={stage} exit_code={rc} (host snapshot)")
            resource_summary(Path.cwd())
            if not context.line:
                print(*list(context.tail)[-30:], sep="\n")
        annotate_failure(location, rc, log_cause or annotation_cause(context))
    return rc


def dump_logs(build: Path, ninja: Path | None, stamp: Path | None = None):
    """Only accept known package logs under the build root, never paths supplied by log text."""
    root = build.resolve()
    packages = root / "packages"
    selected = {}
    cutoff = stamp.stat().st_mtime_ns if stamp and stamp.is_file() else 0
    ninja_excerpt = Excerpt()
    auxiliary = set()
    failed = set()

    def eligible(path):
        try:
            if path.resolve().is_relative_to(root) and path.is_file() and not path.is_symlink():
                stat = path.stat()
                if stat.st_size and stat.st_mtime_ns >= cutoff:
                    return stat.st_mtime_ns
        except (OSError, RuntimeError):
            pass
        return 0

    def add(path, tag):
        if len(selected) < 8 and eligible(path):
            selected.setdefault(path, tag)

    if ninja and ninja.is_file() and not ninja.is_symlink():
        with ninja.open("rb") as stream:
            for i, line in enumerate(safe_lines(stream), 1):
                ninja_excerpt.add(i, line)
                if line.startswith("FAILED:") or ("-stamp/" in line and ".log" in line):
                    for pkg, step in TARGET.findall(line):
                        src = packages / f"{pkg}-prefix" / "src"
                        step = re.sub(r"-(?:err|out)\.log$|-$", "", step)
                        if line.startswith("FAILED:"):
                            failed.add(step)
                        for side in ("err", "out"):
                            add(src / f"{pkg}-stamp" / f"{step}-{side}.log", "FAILED TARGET")
                        if len(auxiliary) < 8:
                            auxiliary.add(src / f"{pkg}-build")
    for folder in sorted(auxiliary):
        for name in ("meson-logs/meson-log.txt", "ffbuild/config.log", "config.log"):
            add(folder / name, "FAILED TARGET")

    if not selected and not auxiliary and packages.is_dir() and not ninja_excerpt.line:
        # No recursive scan of source trees or caches. Prefer unfinished steps.
        recent = []
        for pattern in ("*-stamp/*-*.log", "*-build/meson-logs/meson-log.txt",
                        "*-build/ffbuild/config.log", "*-build/config.log"):
            for path in packages.glob("*-prefix/src/" + pattern):
                step_log = path.name.endswith(SUFFIXES)
                if not step_log and path.name not in ("config.log", "meson-log.txt"):
                    continue
                if mtime := eligible(path):
                    unfinished = step_log and not path.with_name(path.name[:-8]).exists()
                    recent.append((unfinished, mtime, path))
        has_unfinished = any(item[0] for item in recent)
        for unfinished, _, path in sorted(recent, reverse=True):
            if unfinished:
                add(path, "UNFINISHED STEP")
            elif not has_unfinished and len(selected) < 4:
                add(path, "RECENT")

    logs = []
    for path, tag in selected.items():
        excerpt = Excerpt()
        try:
            with path.open("rb") as stream:
                for i, line in enumerate(safe_lines(stream), 1):
                    excerpt.add(i, line)
        except OSError:
            continue
        logs.append((tag, Redactor().clean(str(path.relative_to(root))), excerpt))
    # Prefer the failing command over Ninja summaries and configure probe failures.
    primary = [item for item in logs if item[1].endswith(SUFFIXES)]
    fallback = [item for item in logs if item not in primary]
    if ninja_excerpt.tail:
        primary.append(("BUILD", "build console", ninja_excerpt))
    # Merge only explicit failed Ninja targets. Ignore stale probe/auxiliary
    # logs, and retain the original first-error context and tails below.
    causes = {}
    for tag, name, excerpt in primary:
        if tag != "FAILED TARGET":
            continue
        step = re.sub(r"-(err|out)\.log$", "", Path(name).name)
        if step not in failed or step in causes:
            continue
        cause = download_cause(excerpt) if step.endswith("-download") else ""
        if step.endswith("-archive"):
            cause = excerpt.cause.removeprefix("ERROR: archive ")
        if cause:
            causes[step] = cause if step.endswith("-archive") else f"{step}: {cause}"
        elif excerpt.line:
            causes[step] = f"{step}: {annotation_cause(excerpt)}"
    combined = ""
    if len(causes) > 1:
        limit = min(240, 500 // len(causes))
        combined = " | ".join(reason[:limit] for reason in causes.values())
        print(f"[ci-cause] {combined}")
    for _, name, excerpt in primary + fallback:
        if excerpt.line:
            if not combined:
                detail = download_cause(excerpt) if name.endswith(("-download-err.log", "-download-out.log")) else ""
                print(f"[ci-cause] {name}:{excerpt.line} {detail or annotation_cause(excerpt)}")
            excerpt.report(name)
            break
    if not logs:
        logs = primary
    for tag, name, excerpt in logs:
        print(f"\n--- [{tag}] Tail of {name} ---")
        print(*excerpt.tail, sep="\n")


def pgo_tail(fallback: str):
    """Keep the original compact PGO status format without exporting a large environment variable."""
    sections = []
    for line in safe_lines(sys.stdin.buffer):
        if re.match(r"^--- \[[^\]]+\] Tail of .+ ---$", line):
            sections.append((line, deque(maxlen=10)))
        elif sections and line.strip():
            sections[-1][1].append(line)
    selected = []
    per_section = 10 if len(sections) <= 3 else 6
    for header, body in sections[:4]:
        selected.extend([header, *list(body)[-per_section:]])
    if not selected and fallback and Path(fallback).is_file():
        with Path(fallback).open("rb") as stream:
            tail = deque(maxlen=25)
            for line in safe_lines(stream):
                if line.startswith("FAILED:"):
                    tail.clear()
                if line.strip():
                    tail.append(line)
                if len(tail) == 25 and tail[0].startswith("FAILED:"):
                    break
            selected = list(tail)
    if selected:
        print("\n".join(line[:400] for line in selected[:30])[:4000])


def pgo_status(path, arch, reason):
    payload = {"arch": arch, "status": "failed", "reason": Redactor().clean(reason or "unknown")}
    redact = Redactor()
    tail = [redact.clean(line) for line in os.environ.get("PGO_FAIL_ERROR_TAIL", "").splitlines() if line.strip()]
    if tail:
        payload["error_tail"] = tail[-30:]
    Path(path).write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    action, *args = sys.argv[1:]
    if action == "run":
        sys.exit(run_filtered(args[0], args[1:]))
    elif action == "release-error":
        # Shell gates provide a specific reason, never raw gh output or a command line.
        reason = " ".join(Redactor().clean(args[0]).split())
        print(f"ERROR: {reason}", file=sys.stderr)
        annotate_failure("release", 1, reason)
    elif action == "logs":
        dump_logs(*(Path(arg) if arg else None for arg in args))
    elif action == "resources":
        resource_summary(Path(args[0]))
        if args[1] and Path(args[1]).is_file() and not Path(args[1]).is_symlink():
            with Path(args[1]).open("rb") as retry_log:
                for row in deque(safe_lines(retry_log), maxlen=40):
                    print("[retry]", row[:400])
    elif action == "pgo-tail":
        pgo_tail(*args)
    elif action == "pgo-status":
        pgo_status(*args)
    else:
        sys.exit("Unknown diagnostic action")

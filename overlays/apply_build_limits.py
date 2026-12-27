#!/usr/bin/env python3
"""Apply the package job budget and prefix lock to the final CMake recipes."""

from __future__ import annotations

import argparse
from pathlib import Path
import re


GUARD = 'flock -x -o -- "${MINGW_INSTALL_PREFIX}/.ci-install.lock" env CI_INSTALL_LOCK_HELD=1'
STEP = re.compile(r"^([ \t]*)(INSTALL_COMMAND|BUILD_COMMAND|COMMAND)\b([ \t]*)(.*)$")
OTHER_OPTION = re.compile(r"^\s*(?:\)|[A-Z][A-Z_0-9]+(?:\s|$))")
NINJA = re.compile(r"(?<!\S)ninja(?=\s+-C(?:\s|$))")


def patch_commands(text: str, package: str = "") -> tuple[str, int]:
    """Include COMMAND continuations, but never lock unrelated build steps."""
    lines = text.splitlines(keepends=True)
    installing = False
    terminal = False
    guarded = 0
    for i, line in enumerate(lines):
        project = re.match(r"^\s*ExternalProject_Add\s*\(\s*([^\s)]+)", line)
        if project:
            terminal = package in {"ffmpeg", "mpv"} and project[1] == package
        step = STEP.match(line)
        if not step:
            if OTHER_OPTION.match(line):
                installing = False
            continue
        indent, keyword, space, command = step.groups()
        if keyword != "COMMAND":
            installing = keyword == "INSTALL_COMMAND"
        # Some projects run a combined build+install (e.g. cargo xtask).
        # Include arguments on continuation lines up to the next CMake option.
        end = i + 1
        while end < len(lines) and not OTHER_OPTION.match(lines[end]):
            end += 1
        # A command may start on the next line, including an explicit "".
        if not command.strip():
            first = next((j for j in range(i + 1, end)
                          if lines[j].strip() and not lines[j].lstrip().startswith("#")), None)
            if first is None:
                continue
            command = lines[first].strip()
            lines[first] = ""
            space = " "
        args = command + " " + " ".join(lines[i + 1:end])
        combined = re.search(r"\b(?:xtask\s+install|cargo\s+cinstall|cargo-cinstall)\b", args)
        if not re.search(r"(?:^|\s)(?:-j|--jobs)", args):
            command = NINJA.sub("ninja -j${MAKEJOBS}", command, count=1)
        if terminal and keyword == "BUILD_COMMAND" and not combined and command.split()[0] not in ('""', "''"):
            marker = f"env CI_THINLTO_TARGET={package} "
            if not command.startswith(marker):
                command = marker + command
        if (installing or combined) and command.split()[0] not in ('""', "''"):
            guarded += 1
            if not command.startswith(GUARD + " "):
                command = f"{GUARD} {command}"
        lines[i] = indent + keyword + space + command + ("\n" if line.endswith("\n") else "")
    return "".join(lines), guarded


def apply(repo: Path) -> int:
    top = repo / "CMakeLists.txt"
    original = top.read_text(encoding="utf-8")
    # CMake normal variables can shadow a -D cache entry on reconfiguration.
    updated = re.sub(r"(?m)^[ \t]*set\(MAKEJOBS\s+\$\{CPU_COUNT\}\)[ \t]*$",
                     "if(NOT DEFINED MAKEJOBS)\n    set(MAKEJOBS ${CPU_COUNT} CACHE STRING \"Package jobs\")\nendif()",
                     original)
    if updated != original:
        top.write_text(updated, encoding="utf-8", newline="\n")
    count = 0
    for path in sorted((repo / "packages").glob("*.cmake")):
        before = path.read_text(encoding="utf-8")
        after, guarded = patch_commands(before, path.stem)
        count += guarded
        if before != after:
            path.write_text(after, encoding="utf-8", newline="\n")
    if not count:
        raise ValueError("No install commands found in package recipes")
    return count


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, required=True)
    print(f"[build-limits] Guarded {apply(parser.parse_args().repo)} package install commands")

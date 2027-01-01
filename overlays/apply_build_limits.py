#!/usr/bin/env python3
"""Apply the package job budget and prefix lock to the final CMake recipes."""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from build_metrics import CONFIGURE_PACKAGES, PROFILE_PACKAGES

LOCK_HELPER = Path(__file__).resolve().with_name("install_lock.py").as_posix()


def install_guard(package: str) -> str:
    name = package if re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.+-]{0,95}", package) else "unknown"
    # Keep the inner env marker so the Full LTO overlay targets the actual tool.
    return (f'env python3 -B "{LOCK_HELPER}" "${{MINGW_INSTALL_PREFIX}}/.ci-install.lock" '
            f'{name} env CI_INSTALL_LOCK_HELD=1')


STEP = re.compile(r"^([ \t]*)(CONFIGURE_COMMAND|INSTALL_COMMAND|BUILD_COMMAND|COMMAND)\b([ \t]*)(.*)$")
OTHER_OPTION = re.compile(r"^\s*(?:\)|[A-Z][A-Z_0-9]+(?:\s|$))")
NINJA = re.compile(r"(?<!\S)ninja(?=\s+-C(?:\s|$))")

# Both ${EXEC} and ${MAKE} enter this launcher. Ordinary packages can run
# together. Only the optional FFmpeg object pass requests an exclusive lease.
EXEC_GUARD = """# CI_TERMINAL_EXEC
if [[ "${CI_BUILD_PHASE:-}" == main && -n "${CI_THINLTO_TRACE:-}" && -z "${CCACHE_DISABLE:-}" ]]; then
    case "${CI_PROFILE_PACKAGE:-}" in
        @PROFILE_PACKAGES@) export CCACHE_STATSLOG="$CI_THINLTO_TRACE.$CI_PROFILE_PACKAGE.ccache" ;;
    esac
fi
if [[ -n "${CI_TERMINAL_DRIVER:-}" && "${CI_BUDGET_HELD:-0}" != 1 ]]; then
    export CI_BUDGET_HELD=1
    case "${CI_THINLTO_TARGET:-}" in
        ffmpeg|mpv) exec python3 -B "$CI_TERMINAL_DRIVER" build "$0" "$@" ;;
    esac
    case "${CI_CONFIGURE_TARGET:-}" in
        @CONFIGURE_PACKAGES@) exec python3 -B "$CI_TERMINAL_DRIVER" configure "$0" "$@" ;;
    esac
    if [[ -n "${CI_BUILD_BUDGET_LOCK:-}" ]]; then
        exec flock -s -o -- "$CI_BUILD_BUDGET_LOCK" flock -s -o -- "${CI_BUILD_BUDGET_LOCK}.peers" bash "$0" "$@"
    fi
fi
""".replace("@PROFILE_PACKAGES@", "|".join(PROFILE_PACKAGES)).replace(
    "@CONFIGURE_PACKAGES@", "|".join(CONFIGURE_PACKAGES))


def patch_commands(text: str, package: str = "") -> tuple[str, int]:
    """Include COMMAND continuations, but never lock unrelated build steps."""
    lines = text.splitlines(keepends=True)
    installing = False
    terminal = False
    profiling = False
    building = False
    configuring = False
    guarded = 0
    project_name = ""
    for i, line in enumerate(lines):
        project = re.match(r"^\s*ExternalProject_Add\s*\(\s*([^\s)]+)", line)
        if project:
            project_name = project[1]
            terminal = package in {"ffmpeg", "mpv"} and project[1] == package
            profiling = project[1] in PROFILE_PACKAGES and project[1] == package
        step = STEP.match(line)
        if not step:
            if OTHER_OPTION.match(line):
                installing = False
                building = False
                configuring = False
            continue
        indent, keyword, space, command = step.groups()
        if keyword != "COMMAND":
            installing = keyword == "INSTALL_COMMAND"
            building = keyword == "BUILD_COMMAND"
            configuring = keyword == "CONFIGURE_COMMAND"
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
        if configuring:
            if project_name == package and package in CONFIGURE_PACKAGES and command.split()[0] == "${EXEC}":
                if package == "c-ares":
                    command = re.sub(r"^\$\{EXEC\}\s+(?=\$\{CMAKE_COMMAND\}|cmake\b)",
                                     "${EXEC} CONF=1 ", command)
                command = f"env CI_CONFIGURE_TARGET={package} {command}"
            lines[i] = indent + keyword + space + command + ("\n" if line.endswith("\n") else "")
            continue
        args = command + " " + " ".join(lines[i + 1:end])
        combined = re.search(r"\b(?:xtask\s+install|cargo\s+cinstall|cargo-cinstall)\b", args)
        if not re.search(r"(?:^|\s)(?:-j|--jobs)", args):
            command = NINJA.sub("ninja -j${MAKEJOBS}", command, count=1)
        if terminal and keyword == "BUILD_COMMAND" and not combined and command.split()[0] not in ('""', "''"):
            marker = f"env CI_THINLTO_TARGET={package} "
            if not command.startswith(marker):
                command = marker + command
        if profiling and building and command.split()[0] in ("${EXEC}", "${MAKE}"):
            command = f"env CI_PROFILE_PACKAGE={package} {command}"
        if (installing or combined) and command.split()[0] not in ('""', "''"):
            guarded += 1
            guard = install_guard(project_name)
            if not command.startswith(guard + " "):
                command = f"{guard} {command}"
        lines[i] = indent + keyword + space + command + ("\n" if line.endswith("\n") else "")
    return "".join(lines), guarded


def apply(repo: Path) -> int:
    loader = repo / "cmake/download_externalproject.cmake"
    if loader.is_file():
        source = loader.read_text(encoding="utf-8")
        anchor = "include(${CMAKE_CURRENT_BINARY_DIR}/cmake/Modules/ExternalProject.cmake)"
        hook = Path(__file__).resolve().with_name("package_stage.cmake")
        if anchor in source and hook.is_file():
            loader.write_text(source.replace(anchor, f'include("{hook.as_posix()}")', 1),
                              encoding="utf-8", newline="\n")
    launcher = repo / "exec.in"
    if launcher.is_file():
        original = launcher.read_text(encoding="utf-8")
        if "# CI_TERMINAL_EXEC" not in original and original.startswith("#!/bin/bash\n"):
            launcher.write_text(original.replace("#!/bin/bash\n", "#!/bin/bash\n" + EXEC_GUARD, 1),
                                encoding="utf-8", newline="\n")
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

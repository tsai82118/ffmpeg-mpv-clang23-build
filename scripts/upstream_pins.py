"""Pin the post-overlay Git dependency graph to the upstream-check job's decisions."""

from __future__ import annotations

import json
import re
from pathlib import Path

RECIPE = "mpv-winbuild-cmake"
SHA = re.compile(r"[0-9a-f]{40}")
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.+-]{0,127}")
PROJECT = re.compile(r"(?m)^[ \t]*ExternalProject_Add\(\s*([^\s)]+)([\s\S]*?)\n[ \t]*\)")


def parse_pins(raw: str) -> dict[str, str]:
    def unique(pairs):
        if len(pairs) != len(dict(pairs)):
            raise ValueError("duplicate matrix pin")
        return dict(pairs)

    pins = json.loads(raw, object_pairs_hook=unique)
    if not isinstance(pins, dict) or not {RECIPE, "ffmpeg", "mpv"} <= pins.keys() or any(
        not NAME.fullmatch(name) or not isinstance(sha, str) or not SHA.fullmatch(sha)
        for name, sha in pins.items()
    ):
        raise ValueError("expected a complete map of package names to full Git commits")
    return pins


def verify(pins: dict[str, str], actual: dict[str, str], stage: str) -> None:
    if actual != pins:
        changed = sorted(name for name in actual.keys() | pins.keys() if actual.get(name) != pins.get(name))
        labels = [name if NAME.fullmatch(name) else "[invalid name]" for name in changed]
        raise ValueError(f"{stage}: upstream matrix pin mismatch for {', '.join(labels)}")


def _pin_project(block: str, name: str, sha: str) -> str:
    """Replace floating refs. Keep the upstream URL, sparse filters and submodule options."""
    repo = re.compile(r"(?m)^([ \t]*)GIT_REPOSITORY[ \t]+\S+[ \t]*(?:#.*)?$")
    if len(repo.findall(block)) != 1 or re.search(r"(?m)^[ \t]*(?:DOWNLOAD_COMMAND|UPDATE_DISCONNECTED)\b", block):
        raise ValueError(f"{name}: unsupported Git download recipe")
    updates = re.findall(r"(?m)^[ \t]*UPDATE_COMMAND[ \t]+(.*)$", block)
    if updates and updates != ['""']:
        raise ValueError(f"{name}: custom update could override the matrix pin")
    for option in ("GIT_TAG", "GIT_RESET"):
        pattern = re.compile(rf"(?m)^[ \t]*{option}[ \t]+(\S+)[ \t]*(?:#.*)?$")
        refs = list(pattern.finditer(block))
        if len(refs) > 1 or len(refs) != len(re.findall(rf"(?m)^[ \t]*{option}\b", block)):
            raise ValueError(f"{name}: ambiguous {option}")
        if refs:
            match = refs[0]
            ref = match[1].strip('"')
            if "$" in ref or (re.fullmatch(r"[a-fA-F0-9]{7,40}", ref) and not sha.startswith(ref.lower())):
                raise ValueError(f"{name}: {option} conflicts with the matrix pin")
            if option == "GIT_RESET":
                # The recipe also uses this property when resetting an
                # existing source tree. Keep it aligned with GIT_TAG.
                block = block[:match.start(1)] + sha + block[match.end(1):]
            else:
                block = re.sub(pattern.pattern + r"\n?", "", block)
    # A branch may have advanced since check-updates. Depth one can omit
    # precisely the commit to which we just pinned the two checkouts.
    block = re.sub(r"(?m)^[ \t]*GIT_SHALLOW\b[^\n]*\n", "", block)

    def clone_flags(match):
        flags = re.sub(r"(?<![\w-])--(?:depth(?:=|\s+)\d+|single-branch)\b", "", match[2]).strip()
        if flags.startswith('"') and flags.endswith('"'):
            flags = '"' + flags[1:-1].strip() + '"'
        if not flags.strip('" '):
            return ""
        if re.search(r"--(?:depth|shallow-|single-branch|branch\b)", flags):
            raise ValueError(f"{name}: unsupported restricted clone")
        return match[1] + flags

    block = re.sub(r"(?m)^([ \t]*GIT_CLONE_FLAGS[ \t]+)(.*)$", clone_flags, block)
    return repo.sub(lambda m: f"{m[0]}\n{m[1]}GIT_TAG {sha}", block)


def apply(repo: Path, packages: dict[str, tuple[str, str]], pins: dict[str, str],
          recipe: str, ffmpeg: str) -> None:
    if pins[RECIPE] != recipe or pins["ffmpeg"] != ffmpeg:
        raise ValueError("recipe or FFmpeg commit differs from the matrix pins")
    if set(packages) != pins.keys() - {RECIPE}:
        raise ValueError("post-overlay Git dependency set differs from the matrix pins")

    folder = repo / "packages"
    cmake = folder / "CMakeLists.txt"
    original = cmake.read_text(encoding="utf-8").split("\n# CI_UPSTREAM_PINS\n", 1)[0]
    edited = {}
    seen = set()

    def rewrite(match):
        name = match[1]
        if name not in packages:
            return match[0]
        if name in seen:
            raise ValueError(f"{name}: duplicate ExternalProject")
        seen.add(name)
        return _pin_project(match[0], name, pins[name])

    for path in sorted(folder.glob("*.cmake")):
        before = path.read_text(encoding="utf-8")
        after = PROJECT.sub(rewrite, before)
        if before != after:
            edited[path] = after
    if seen != set(packages):
        raise ValueError("not all Git projects could be pinned")

    # CMake knows which dependencies are actually built. Check every Git
    # target in that graph, even if an alias escaped static discovery.
    guard = Path(__file__).with_name("verify_checkout.sh").resolve().as_posix()
    checks = ["# CI_UPSTREAM_PINS"]
    checks.extend(f"set(_ci_pin_{name} {pins[name]})" for name in sorted(seen))
    checks.append('''get_property(_ci_targets DIRECTORY PROPERTY BUILDSYSTEM_TARGETS)
foreach(_ci_target IN LISTS _ci_targets)
    get_property(_ci_git TARGET ${_ci_target} PROPERTY _EP_GIT_REPOSITORY)
    if(_ci_git)
        get_property(_ci_steps TARGET ${_ci_target} PROPERTY _EP_STEPS)
        set(_ci_before_checkout update)
        set(_ci_stamp "")
        if("write-head" IN_LIST _ci_steps)
            list(APPEND _ci_before_checkout write-head)
            get_property(_ci_stamp_dir TARGET ${_ci_target} PROPERTY _EP_STAMP_DIR)
            set(_ci_stamp "${_ci_stamp_dir}/HEAD")
        endif()
        ExternalProject_Add_Step(${_ci_target} ci-checkout
            DEPENDEES ${_ci_before_checkout}
            DEPENDERS patch
            INDEPENDENT TRUE
            COMMAND bash "@GUARD@" "<SOURCE_DIR>" "${_ci_target}" "${_ci_pin_${_ci_target}}" "${_ci_stamp}"
        )
    endif()
endforeach()'''.replace("@GUARD@", guard))
    edited[cmake] = original.rstrip() + "\n" + "\n".join(checks) + "\n"
    for path, text in edited.items():
        path.write_text(text, encoding="utf-8", newline="\n")
    print(f"[upstream-pins] locked {len(seen)} Git packages at recipe {recipe[:12]}")

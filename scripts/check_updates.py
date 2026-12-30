#!/usr/bin/env python3
"""Resolve the Git sources reachable from the active FFmpeg and mpv recipes."""

from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import http.client
import json
import os
import re
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal, NamedTuple
from urllib.parse import urlparse

if __package__:
    from . import upstream_pins, verified_mirrors
else:
    import upstream_pins
    import verified_mirrors

DEFAULT_GIT_TIMEOUT = 25
DEFAULT_MAX_WORKERS = 12
DEFAULT_GITHUB_HOST_CONCURRENCY = 6
DEFAULT_OTHER_HOST_CONCURRENCY = 2
DEFAULT_WAVE_TIMEOUTS: tuple[int, ...] = (30, 45, 60, 60)
DEFAULT_RETRY_DELAYS: tuple[float, ...] = (4.0, 10.0, 20.0)
_THREAD_STATE = threading.local()
_sleep = time.sleep


class RemoteQueryResult(NamedTuple):
    name: str
    ref: str
    status: Literal["OK", "MISSING_REF", "AMBIGUOUS_REF", "UNREACHABLE"]
    sha: str
    full_sha: str
    error: str = ""


def run_git(args: list[str], timeout: int | None = None) -> tuple[int, str, str]:
    effective_timeout = (
        timeout
        if timeout is not None
        else getattr(_THREAD_STATE, "git_timeout", None) or DEFAULT_GIT_TIMEOUT
    )
    low_speed_cap = min(max(10, int(effective_timeout) - 5), max(1, int(effective_timeout) - 1))
    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GIT_HTTP_LOW_SPEED_LIMIT"] = os.environ.get("GIT_HTTP_LOW_SPEED_LIMIT", "1")
    inherited_low_speed_time = os.environ.get("GIT_HTTP_LOW_SPEED_TIME", "")
    try:
        parsed_low_speed_time = int(inherited_low_speed_time)
    except ValueError:
        parsed_low_speed_time = 0
    if parsed_low_speed_time > 0:
        effective_low_speed_time = min(parsed_low_speed_time, low_speed_cap)
    else:
        effective_low_speed_time = low_speed_cap
    env["GIT_HTTP_LOW_SPEED_TIME"] = str(effective_low_speed_time)

    def _as_text(value: str | bytes | None) -> str:
        if value is None:
            return ""
        if isinstance(value, bytes):
            return value.decode("utf-8", errors="replace")
        return value

    try:
        r = subprocess.run(
            ["git", *args],
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=effective_timeout,
        )
        return r.returncode, r.stdout, r.stderr
    except subprocess.TimeoutExpired as exc:
        return 124, _as_text(exc.stdout), _as_text(exc.stderr) or f"git command timed out after {effective_timeout}s"
    except OSError as exc:
        return 124, "", str(exc)


def git_out(args: list[str], timeout: int | None = None) -> str:
    rc, out, _err = run_git(args, timeout=timeout)
    return out.strip() if rc == 0 else ""


def parse_packages(pkg_dir: Path) -> dict[str, tuple[str, str]]:
    """Return the Git recipes reachable from mpv/FFmpeg dependency roots."""
    pkgs: dict[str, tuple[str, str]] = {}
    dependencies: dict[str, set[str]] = {}
    declared_depends: set[str] = set()
    aliases: dict[str, set[str]] = {}

    def dependency_tokens(value: str) -> set[str]:
        return {
            token.strip('"\'')
            for token in re.split(r"[\s;]+", value.strip())
            if token and "$<" not in token
        }

    # Architecture aliases can live outside packages/ (e.g. ffmpeg_uavs3d).
    aliases_file = pkg_dir.parent / "cmake/packages_check.cmake"
    files = sorted(pkg_dir.glob("*.cmake"))
    if aliases_file.is_file():
        files.append(aliases_file)
    for cm in files:
        txt = cm.read_text(encoding="utf-8", errors="ignore")
        # A dependency may select a build variant via set(ffmpeg_x265 "...").
        # Resolve literal target aliases after reading all package definitions.
        for key, target in re.findall(r'(?m)^\s*set\((\w+)\s+"?([\w.+-]+)"?\s*\)', txt):
            aliases.setdefault("${" + key + "}", set()).add(target)
        for m in upstream_pins.PROJECT.finditer(txt):
            name, body = m.group(1), m.group(2)

            target_dependencies: set[str] = set()
            in_depends = False
            has_depends = False
            for raw_line in body.splitlines():
                line = raw_line.split("#", 1)[0].strip()
                if not line:
                    continue
                first = line.split(None, 1)[0]
                if in_depends and re.fullmatch(r"[A-Z][A-Z0-9_]*", first):
                    in_depends = False
                depends_m = re.match(r"^DEPENDS(?:\s+(.*))?$", line)
                if depends_m:
                    has_depends = True
                    in_depends = True
                    target_dependencies.update(dependency_tokens(depends_m.group(1) or ""))
                elif in_depends:
                    target_dependencies.update(dependency_tokens(line))
            dependencies[name] = target_dependencies
            if has_depends:
                declared_depends.add(name)

            url_m = re.search(r"^\s*GIT_REPOSITORY\s+(\S+)", body, re.M)
            if not url_m:
                continue
            url = url_m.group(1).strip('"')
            if "${" in url:
                continue
            reset_m = re.search(r"^\s*GIT_RESET\s+(\S+)", body, re.M)
            tag_m = re.search(r"^\s*GIT_TAG\s+(\S+)", body, re.M)
            if reset_m and "${" not in reset_m.group(1):
                ref = reset_m.group(1)
            else:
                ref = tag_m.group(1) if (tag_m and "${" not in tag_m.group(1)) else "HEAD"
            pkgs[name] = (url, ref.strip('"'))

    if declared_depends.intersection({"mpv", "ffmpeg"}):
        def closure(roots: list[str]) -> set[str]:
            reachable: set[str] = set()
            pending = list(roots)
            while pending:
                target = pending.pop()
                if target not in reachable:
                    reachable.add(target)
                    pending.extend(dependencies.get(target, set()) - reachable)
            return reachable

        # Only include dependencies common to every choice. Do not mix
        # features or licenses from mutually exclusive CMake branches.
        for key, variants in aliases.items():
            dependencies[key] = set.intersection(*(closure([v]) for v in variants))
        reachable = closure(["mpv", "ffmpeg"])
        pkgs = {name: recipe for name, recipe in pkgs.items() if name in reachable}
    return pkgs


def _parse_ls_remote(out: str) -> dict[str, str]:
    ref_map: dict[str, str] = {}
    for ln in out.splitlines():
        parts = ln.strip().split()
        if len(parts) >= 2 and re.fullmatch(r"[0-9a-fA-F]{40}", parts[0]):
            ref_map[parts[1]] = parts[0].lower()
    return ref_map


def query_remote(name: str, url: str, ref: str, *, strict_prefix: bool = False) -> RemoteQueryResult:
    if re.fullmatch(r"[0-9a-fA-F]{40}", ref):
        full = ref.lower()
        return RemoteQueryResult(name, ref, "OK", full[:12], full, "")

    if re.fullmatch(r"[0-9a-fA-F]{7,39}", ref):
        rc, out, err = run_git(["ls-remote", url])
        if rc != 0:
            return RemoteQueryResult(name, ref, "UNREACHABLE", "UNREACHABLE", "", err.strip() or f"git exit {rc}")
        prefix = ref.lower()
        matches = sorted({sha for sha in _parse_ls_remote(out).values() if sha.startswith(prefix)})
        if len(matches) == 1:
            full = matches[0]
            return RemoteQueryResult(name, ref, "OK", full[:12], full, "")
        if len(matches) > 1:
            return RemoteQueryResult(
                name, ref, "AMBIGUOUS_REF", "AMBIGUOUS_REF", "",
                f"Abbreviated ref '{ref}' matched {len(matches)} remote commits on {url}",
            )
        if strict_prefix:
            return RemoteQueryResult(
                name, ref, "MISSING_REF", "MISSING_REF", "",
                f"Abbreviated ref '{ref}' did not uniquely match any advertised ref on {url}; pass a full 40-character commit SHA",
            )
        return RemoteQueryResult(name, ref, "OK", prefix[:12], "", "")

    if ref == "HEAD":
        rc, out, err = run_git(["ls-remote", url, "HEAD"])
        if rc != 0:
            return RemoteQueryResult(name, ref, "UNREACHABLE", "UNREACHABLE", "", err.strip() or f"git exit {rc}")
        ref_map = _parse_ls_remote(out)
        full = ref_map.get("HEAD", "")
        if not full:
            return RemoteQueryResult(name, ref, "MISSING_REF", "MISSING_REF", "", "HEAD missing in ls-remote output")
        return RemoteQueryResult(name, ref, "OK", full[:12], full, "")

    if ref.startswith("refs/"):
        rc, out, err = run_git(["ls-remote", url, f"{ref}^{{}}", ref])
        if rc != 0:
            return RemoteQueryResult(name, ref, "UNREACHABLE", "UNREACHABLE", "", err.strip() or f"git exit {rc}")
        ref_map = _parse_ls_remote(out)
        full = ref_map.get(f"{ref}^{{}}") or ref_map.get(ref, "")
        if not full:
            return RemoteQueryResult(name, ref, "MISSING_REF", "MISSING_REF", "", f"Explicit ref '{ref}' not found on {url}")
        return RemoteQueryResult(name, ref, "OK", full[:12], full, "")

    rc, out, err = run_git([
        "ls-remote", url,
        f"refs/heads/{ref}",
        f"refs/tags/{ref}^{{}}",
        f"refs/tags/{ref}",
    ])
    if rc != 0:
        return RemoteQueryResult(name, ref, "UNREACHABLE", "UNREACHABLE", "", err.strip() or f"git exit {rc}")
    ref_map = _parse_ls_remote(out)
    full = ref_map.get(f"refs/tags/{ref}^{{}}") or ref_map.get(f"refs/tags/{ref}") or ref_map.get(f"refs/heads/{ref}", "")
    if not full:
        return RemoteQueryResult(name, ref, "MISSING_REF", "MISSING_REF", "", f"Ref '{ref}' not found on {url}")
    return RemoteQueryResult(name, ref, "OK", full[:12], full, "")


def detect_clang_version(repo_dir: Path) -> str:
    llvm_cm = repo_dir / "toolchain" / "llvm" / "llvm.cmake"
    if llvm_cm.is_file():
        m = re.search(r'set\(clang_version\s+"([^"]+)"\)', llvm_cm.read_text(encoding="utf-8"))
        if m:
            return m.group(1)
    return "unknown"


def _extract_ffmpeg_ref(repo_dir: Path) -> str:
    ff_cm = repo_dir / "packages" / "ffmpeg.cmake"
    if ff_cm.is_file():
        txt = ff_cm.read_text(encoding="utf-8", errors="ignore")
        m = re.search(r"^\s*GIT_TAG\s+(\S+)", txt, re.M)
        if m and "${" not in m.group(1):
            return m.group(1)
    return "master"


def _host_key(url: str) -> str:
    try:
        host = (urlparse(url).hostname or "").strip().lower()
    except ValueError:
        host = ""
    return host or "_default"


def _host_concurrency_limit(host: str, *, wave_idx: int) -> int:
    if wave_idx > 0:
        return 1
    if host == "github.com" or host.endswith(".github.com"):
        return DEFAULT_GITHUB_HOST_CONCURRENCY
    return DEFAULT_OTHER_HOST_CONCURRENCY


def _query_remote_batch(
    items: list[tuple[str, str, str]],
    *,
    wave_timeouts: tuple[int, ...] | None = None,
    retry_delays: tuple[float, ...] | None = None,
    max_workers: int = DEFAULT_MAX_WORKERS,
) -> list[RemoteQueryResult]:
    if not items:
        return []
    timeouts = wave_timeouts if wave_timeouts is not None else DEFAULT_WAVE_TIMEOUTS
    delays = retry_delays if retry_delays is not None else DEFAULT_RETRY_DELAYS
    if not timeouts:
        timeouts = (DEFAULT_GIT_TIMEOUT,)

    item_by_name = {n: (n, u, r) for n, u, r in items}
    pending = list(items)
    final_results: dict[str, RemoteQueryResult] = {}

    for wave_idx, wave_timeout in enumerate(timeouts):
        if not pending:
            break
        if wave_idx > 0:
            delay = delays[wave_idx - 1] if wave_idx - 1 < len(delays) else (delays[-1] if delays else 0.0)
            summary = ", ".join(
                f"{n} ({u} @ {r}: {final_results[n].error or 'unreachable'})"
                for n, u, r in pending
            )
            print(
                f"[check-updates] Retry wave {wave_idx + 1}/{len(timeouts)} in {delay:g}s "
                f"(timeout={wave_timeout}s) for {len(pending)} unreachable upstream(s): {summary}",
                file=sys.stderr,
            )
            if delay > 0:
                _sleep(delay)

        host_sems = {
            host: threading.Semaphore(_host_concurrency_limit(host, wave_idx=wave_idx))
            for host in {_host_key(u) for _, u, _ in pending}
        }
        if wave_idx == 0:
            wave_workers = min(max_workers, len(pending))
        elif wave_idx == 1:
            wave_workers = min(4, len(pending))
        elif wave_idx == 2:
            wave_workers = min(2, len(pending))
        else:
            wave_workers = 1

        def _run_one(
            name: str,
            url: str,
            ref: str,
            _sems: dict[str, threading.Semaphore] = host_sems,
            _timeout: int = wave_timeout,
        ) -> RemoteQueryResult:
            sem = _sems[_host_key(url)]
            with sem:
                prev_timeout = getattr(_THREAD_STATE, "git_timeout", None)
                _THREAD_STATE.git_timeout = _timeout
                try:
                    return query_remote(name, url, ref, strict_prefix=name in ("ffmpeg", "mpv-winbuild-cmake"))
                except Exception as exc:
                    return RemoteQueryResult(name, ref, "UNREACHABLE", "UNREACHABLE", "", str(exc))
                finally:
                    _THREAD_STATE.git_timeout = prev_timeout

        with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, wave_workers)) as ex:
            futs = [ex.submit(_run_one, n, u, r) for n, u, r in pending]
            for f in concurrent.futures.as_completed(futs):
                res = f.result()
                final_results[res.name] = res

        next_pending = [
            item_by_name[name]
            for name, _, _ in pending
            if final_results[name].status == "UNREACHABLE"
        ]
        if wave_idx > 0:
            recovered = sorted(name for name, _, _ in pending if final_results[name].status == "OK")
            if recovered:
                print(
                    f"[check-updates] Recovered {len(recovered)} upstream(s) on retry wave "
                    f"{wave_idx + 1}/{len(timeouts)}: {', '.join(recovered)}",
                    file=sys.stderr,
                )
        pending = next_pending

    return sorted(final_results.values(), key=lambda x: x.name)


def _format_error_details(
    results: list[RemoteQueryResult],
    repo_urls: dict[str, str],
) -> dict[str, dict[str, str]]:
    details: dict[str, dict[str, str]] = {}
    for r in results:
        if r.status != "OK":
            details[r.name] = {
                "url": repo_urls.get(r.name, ""),
                "ref": r.ref,
                "status": r.status,
                "error": r.error or r.status,
            }
    return details


def _emit_error_details(details: dict[str, dict[str, str]]) -> None:
    for name, info in sorted(details.items()):
        print(
            f"  - {name} [{info['status']}] {info['url']} @ {info['ref']}: {info['error']}",
            file=sys.stderr,
        )


def query_all_upstream(repo_dir: Path, ffmpeg_ref: str = "") -> tuple[list[RemoteQueryResult], dict[str, str]]:
    pkgs = parse_packages(repo_dir / "packages")
    if ffmpeg_ref and "ffmpeg" in pkgs:
        pkgs["ffmpeg"] = (pkgs["ffmpeg"][0], ffmpeg_ref)
    repo_urls: dict[str, str] = {
        "mpv-winbuild-cmake": "https://github.com/shinchiro/mpv-winbuild-cmake.git"
    }
    items = [("mpv-winbuild-cmake", repo_urls["mpv-winbuild-cmake"], "master")]
    for k, v in pkgs.items():
        repo_urls[k] = v[0]
        items.append((k, v[0], v[1]))

    results = _query_remote_batch(items)
    return results, repo_urls


def recover_verified_mirrors(
    results: list[RemoteQueryResult], repo_urls: dict[str, str],
) -> dict[str, str]:
    """Choose one verified transport per matrix, including after a successful ls-remote."""
    pins = {}
    for i, result in enumerate(results):
        source = verified_mirrors.MIRRORS.get(result.name)
        if (result.status not in {"OK", "UNREACHABLE"} or result.ref != "HEAD" or not source
                or repo_urls.get(result.name) != source.origin):
            continue
        # A small refs query can succeed while the later clone fails.
        # Use the authoritative SHA already seen by this job. Never resolve a
        # moving HEAD again independently on the two build runners.
        if result.status == "OK":
            head = result.full_sha
            if not upstream_pins.SHA.fullmatch(head) or result.sha != head[:12]:
                continue
            authority = "origin Git HEAD"
        else:
            try:
                head = verified_mirrors.codeberg_head(source)
            except (OSError, http.client.HTTPException, ValueError) as exc:
                print(f"[mirror] {result.name}: Codeberg API verification failed ({type(exc).__name__})", file=sys.stderr)
                continue
            authority = "Codeberg API"
        mirror = query_remote(result.name, source.url, "HEAD")
        if mirror.status != "OK" or mirror.full_sha != head:
            action = "keeping pinned origin" if result.status == "OK" else "verification incomplete"
            print(f"[mirror] {result.name}: refusing mirror HEAD {mirror.full_sha or mirror.status}, "
                  f"{authority} is {head}, {action}", file=sys.stderr)
            continue
        print(f"[mirror] {result.name}: verified {source.url} @ {head} against {authority}", file=sys.stderr)
        if result.status == "UNREACHABLE":
            results[i] = mirror
        pins[result.name] = head
    return pins


def _read_base(stamp: Path, name: str) -> str:
    # force_rebuild_git writes this before PATCH_COMMAND. @{u} can move
    # between download and packaging and is absent on detached checkouts.
    base = stamp.read_text(encoding="ascii").strip().lower()
    if not upstream_pins.SHA.fullmatch(base):
        raise ValueError(f"{name}: invalid pre-patch revision stamp {stamp}")
    return base


def _checkout_revision(checkout: Path, head: str, stamp: Path, name: str) -> tuple[str, str]:
    """Return the pre-patch commit and a stable digest of committed changes."""
    base = _read_base(stamp, name)
    if base == head:
        return head, ""
    git = ["-C", str(checkout)]
    if run_git([*git, "merge-base", "--is-ancestor", base, head])[0]:
        raise ValueError(f"{name}: pre-patch revision {base} is not an ancestor of {head}")
    # Hash file modes, full blob IDs and NUL-delimited paths, independent of
    # git am committer dates, text encodings and diff rendering preferences.
    delta = subprocess.run(
        ["git", *git, "diff", "--raw", "--no-abbrev", "-z", "--no-renames", base, head, "--"],
        capture_output=True, check=True, timeout=DEFAULT_GIT_TIMEOUT,
    )
    return base, hashlib.sha256(delta.stdout).hexdigest()


def _source_paths(src: Path, build: Path | None, name: str) -> tuple[Path, Path | None]:
    checkout = src / name
    if build is None:
        return checkout, None
    prefix = build / "packages" / f"{name}-prefix" / "src"
    if not (checkout / ".git").exists() and (prefix / name / ".git").exists():
        checkout = prefix / name
    return checkout, prefix / f"{name}-stamp" / "HEAD"


def _mirror_revisions(
    packages: dict[str, tuple[str, str]], src: Path, build: Path | None,
    mirrors: dict[str, str], matrix: dict[str, str] | None, *, preflight: bool,
) -> dict[str, tuple[str, str, str]]:
    """Validate the final recipe and the actual checkout, never a remote ref."""
    revisions = {}
    stage = "preflight" if preflight else "snapshot"
    for name, expected in mirrors.items():
        source = verified_mirrors.MIRRORS[name]
        url, ref = packages.get(name, ("", ""))
        checkout, stamp = _source_paths(src, build, name)
        present = (checkout / ".git").exists()
        head = git_out(["-C", str(checkout), "rev-parse", "--verify", "HEAD"]) if present else ""
        stamped = stamp is not None and stamp.is_file()
        # A fresh download has no patch stamp yet. On an incremental build
        # accept a patched descendant only with the completed patch step.
        patched = stamp is not None and stamp.with_name(f"{name}-patch").is_file()
        base = head
        digest = ""
        mismatches = []
        if url != source.url:
            mismatches.append("url")
        if ref != expected:
            mismatches.append("ref")
        if matrix is not None and matrix.get(name) != expected:
            mismatches.append("matrix")
        if not upstream_pins.SHA.fullmatch(head):
            mismatches.append("checkout")
        if stamp is not None and stamped:
            try:
                base, digest = _checkout_revision(checkout, head, stamp, name)
            except (OSError, ValueError, subprocess.SubprocessError):
                # Preserve a well-formed observed SHA when its ancestry fails.
                try:
                    base = _read_base(stamp, name)
                    mismatches.append("ancestry/diff")
                except (OSError, ValueError):
                    base = "invalid"
                    mismatches.append("stamp")
        elif build is not None and (not preflight or patched):
            base = "missing"
            mismatches.append("missing pre-patch stamp")
        if preflight and not patched and head != expected:
            mismatches.append("download")
        if base != expected:
            mismatches.append("base_sha")
        if mismatches:
            # Only print known public endpoints and bounded refs. Neither a
            # credential-bearing URL nor arbitrary stamp bytes belong in CI.
            safe_url = url if url in (source.url, source.origin) else ("[redacted]" if url else "missing")
            safe_ref = ref if upstream_pins.SHA.fullmatch(ref) or ref in {"HEAD", "main", "master"} else (
                "[redacted]" if ref else "missing")
            safe_head = head if upstream_pins.SHA.fullmatch(head) else "unavailable"
            if not upstream_pins.SHA.fullmatch(base) and base not in {"missing", "invalid"}:
                base = "unavailable"
            raise ValueError(
                f"{name}: {stage} differs from the verified mirror pin ({','.join(mismatches)}) "
                f"expected_url={source.url} observed_url={safe_url} "
                f"expected_ref={expected} observed_ref={safe_ref} "
                f"expected_base_sha={expected} observed_base_sha={base} "
                f"checkout={'present' if present else 'missing'} head={safe_head} "
                f"stamp={'present' if stamped else 'missing'} patch_complete={patched}"
            )
        revisions[name] = (base, head, digest)
    return revisions


def verify_pins(repo: Path, src: Path, build: Path, recipe: str,
                mirrors: dict[str, str], matrix: dict[str, str] | None) -> None:
    packages = parse_packages(repo / "packages")
    _mirror_revisions(packages, src, build, mirrors, matrix, preflight=True)
    if matrix is not None:
        refs = {name: ref for name, (_, ref) in packages.items()}
        upstream_pins.verify(matrix, {**refs, upstream_pins.RECIPE: recipe}, "preflight")
    print(f"[preflight] verified pinned recipes={len(packages) if matrix else 0} "
          f"local mirror checkouts={len(mirrors)}")


def save_snapshot(
    repo_dir: Path,
    src_dir: Path,
    out_json: Path,
    repo_sha: str = "",
    repo_url: str = "",
    ffmpeg_ref: str = "",
    recipe_commit: str = "",
    toolchain_digest: str = "",
    prev_revisions: Path | None = None,
    ffmpeg_commit: str = "",
    build_dir: Path | None = None,
    mirror_pins: dict[str, str] | None = None,
    matrix_pins: dict[str, str] | None = None,
) -> int:
    pkgs = parse_packages(repo_dir / "packages")
    mirror_revisions = _mirror_revisions(
        pkgs, src_dir, build_dir, mirror_pins or {}, matrix_pins, preflight=False,
    )
    effective_ffmpeg_ref = ffmpeg_ref or _extract_ffmpeg_ref(repo_dir)
    if "ffmpeg" in pkgs:
        pkgs["ffmpeg"] = (pkgs["ffmpeg"][0], effective_ffmpeg_ref)

    repo_urls: dict[str, str] = {
        "mpv-winbuild-cmake": "https://github.com/shinchiro/mpv-winbuild-cmake.git"
    }
    revs: dict[str, str] = {}
    full_shas: dict[str, str] = {}
    patched_heads: dict[str, str] = {}
    patch_digests: dict[str, str] = {}
    remote_items: list[tuple[str, str, str]] = []

    for name, (url, ref) in sorted(pkgs.items()):
        repo_urls[name] = url
        if name in mirror_revisions:
            base, head, digest = mirror_revisions[name]
            revs[name] = base[:12]
            full_shas[name] = base
            if base != head:
                patched_heads[name] = head
                patch_digests[name] = digest
            continue
        local_checkout, candidate = _source_paths(src_dir, build_dir, name)
        stamp = None
        if candidate is not None:
            recipe = repo_dir / "packages" / f"{name}.cmake"
            if candidate.is_file():
                stamp = candidate
            elif recipe.is_file() and "safe_git_patch.sh" in recipe.read_text(encoding="utf-8"):
                raise ValueError(f"{name}: missing pre-patch revision stamp {candidate}")
        if (local_checkout / ".git").exists():
            rc, out, _ = run_git(["-C", str(local_checkout), "rev-parse", "HEAD"])
            local_full = out.strip().lower() if rc == 0 else ""
            if re.fullmatch(r"[0-9a-f]{40}", local_full):
                if stamp is not None:
                    base, digest = _checkout_revision(local_checkout, local_full, stamp, name)
                    if base != local_full:
                        patched_heads[name] = local_full
                        patch_digests[name] = digest
                        local_full = base
                revs[name] = local_full[:12]
                full_shas[name] = local_full
                continue
            if build_dir is not None:
                raise ValueError(f"{name}: invalid Git HEAD in {local_checkout}")
        if stamp is not None:
            raise ValueError(f"{name}: cannot resolve checkout for pre-patch stamp {stamp}")
        remote_items.append((name, url, ref))

    if matrix_pins is not None:
        # A fresh ls-remote cannot prove which sources were compiled. Require
        # all pre-patch checkouts, including the recipe and FFmpeg, locally.
        if remote_items:
            raise ValueError("missing pinned Git checkout: " + ", ".join(item[0] for item in remote_items))
        upstream_pins.verify(matrix_pins, {**full_shas, upstream_pins.RECIPE: recipe_commit}, "snapshot")

    effective_recipe = recipe_commit.strip().lower()
    if effective_recipe and not re.fullmatch(r"[0-9a-f]{40}", effective_recipe):
        raise ValueError("recipe_commit must be a full 40-character lowercase SHA")
    if not effective_recipe:
        rc_r, out_r, _ = run_git(["-C", str(repo_dir), "rev-parse", "HEAD"])
        if rc_r == 0 and re.fullmatch(r"[0-9a-f]{40}", out_r.strip().lower()):
            effective_recipe = out_r.strip().lower()

    if not effective_recipe:
        remote_items.append(("mpv-winbuild-cmake", repo_urls["mpv-winbuild-cmake"], "master"))

    if toolchain_digest and not re.fullmatch(r"sha256:[0-9a-f]{64}", toolchain_digest):
        raise ValueError("toolchain_digest must match sha256:<64 lowercase hex characters>")

    prev_revs_map: dict[str, str] = {}
    if prev_revisions is not None and prev_revisions.is_file():
        try:
            pdata = json.loads(prev_revisions.read_text(encoding="utf-8"))
            if isinstance(pdata.get("revisions"), dict):
                prev_revs_map = {str(k): str(v) for k, v in pdata["revisions"].items()}
        except Exception:
            prev_revs_map = {}

    unreachable_packages: list[str] = []
    missing_ref_packages: list[str] = []
    ambiguous_ref_packages: list[str] = []
    remote_results: list[RemoteQueryResult] = []
    requested_ffmpeg_commit = ffmpeg_commit.strip().lower()
    if requested_ffmpeg_commit and not re.fullmatch(r"[0-9a-f]{40}", requested_ffmpeg_commit):
        raise ValueError("ffmpeg_commit must be a full 40-character lowercase SHA")
    if requested_ffmpeg_commit and "ffmpeg" in full_shas and full_shas["ffmpeg"] != requested_ffmpeg_commit:
        raise ValueError("FFmpeg source checkout differs from the requested commit")
    if remote_items:
        remote_results = _query_remote_batch(remote_items)
        for res in remote_results:
            if res.status == "OK":
                revs[res.name] = res.sha
                if re.fullmatch(r"[0-9a-f]{40}", res.full_sha):
                    full_shas[res.name] = res.full_sha
                if res.name == "mpv-winbuild-cmake" and not effective_recipe and re.fullmatch(r"[0-9a-f]{40}", res.full_sha):
                    effective_recipe = res.full_sha
            elif res.status == "AMBIGUOUS_REF":
                ambiguous_ref_packages.append(res.name)
                if res.name in prev_revs_map:
                    revs[res.name] = prev_revs_map[res.name]
            else:
                (unreachable_packages if res.status == "UNREACHABLE" else missing_ref_packages).append(res.name)
                if res.name in prev_revs_map:
                    revs[res.name] = prev_revs_map[res.name]

    error_details = _format_error_details(remote_results, repo_urls)
    if error_details:
        print("[snapshot] Incomplete remote queries:", file=sys.stderr)
        _emit_error_details(error_details)

    if requested_ffmpeg_commit:
        full_shas["ffmpeg"] = requested_ffmpeg_commit
        revs["ffmpeg"] = requested_ffmpeg_commit[:12]

    if effective_recipe:
        revs["mpv-winbuild-cmake"] = effective_recipe[:12]
        full_shas["mpv-winbuild-cmake"] = effective_recipe

    clang_ver = detect_clang_version(repo_dir)
    payload: dict[str, object] = {
        "saved_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "clang_version": clang_ver,
        "ffmpeg_ref": effective_ffmpeg_ref,
        "ffmpeg_commit": full_shas.get("ffmpeg", ""),
        "recipe_commit": full_shas.get("mpv-winbuild-cmake", ""),
        "toolchain_digest": toolchain_digest,
        "revisions": dict(sorted(revs.items())),
        "upstream_commits": full_shas,
        "patched_heads": patched_heads,
        "committed_patch_sha256": patch_digests,
        "repo_urls": {k: repo_urls[k] for k in sorted(revs) if k in repo_urls},
        "verification_complete": not unreachable_packages and not missing_ref_packages and not ambiguous_ref_packages,
        "unreachable_packages": sorted(unreachable_packages),
        "missing_ref_packages": sorted(missing_ref_packages),
        "ambiguous_ref_packages": sorted(ambiguous_ref_packages),
        "error_details": error_details,
    }
    if repo_sha:
        payload["repo_sha"] = repo_sha
    if repo_url:
        payload["repo_url"] = repo_url
        if repo_sha and repo_sha != "unknown":
            payload["repo_commit_url"] = f"{repo_url.rstrip('/')}/tree/{repo_sha}"
    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    print(f"[snapshot] Saved {len(revs)} git revisions (clang {clang_ver}, ffmpeg_ref={effective_ffmpeg_ref}) to {out_json}")
    return 1 if unreachable_packages or missing_ref_packages or ambiguous_ref_packages else 0


def ci_check(
    repo_dir: Path,
    prev_json: Path,
    repo_sha: str,
    json_out: Path,
    ffmpeg_ref: str = "",
    toolchain_digest: str = "",
    allow_verified_mirrors: bool = False,
) -> int:
    cur_clang = detect_clang_version(repo_dir)
    effective_ffmpeg_ref = ffmpeg_ref or _extract_ffmpeg_ref(repo_dir)
    results, repo_urls = query_all_upstream(repo_dir, ffmpeg_ref=effective_ffmpeg_ref)
    mirror_pins = recover_verified_mirrors(results, repo_urls) if allow_verified_mirrors else {}

    reachable_revs = {r.name: r.sha for r in results if r.status == "OK"}
    unreachable = sorted(r.name for r in results if r.status == "UNREACHABLE")
    missing_ref = sorted(r.name for r in results if r.status == "MISSING_REF")
    ambiguous = sorted(r.name for r in results if r.status == "AMBIGUOUS_REF")
    error_details = _format_error_details(results, repo_urls)

    local_recipe_sha = git_out(["-C", str(repo_dir), "rev-parse", "HEAD"]).lower()
    if re.fullmatch(r"[0-9a-f]{40}", local_recipe_sha):
        recipe_commit = local_recipe_sha
        reachable_revs["mpv-winbuild-cmake"] = local_recipe_sha[:12]
    else:
        recipe_res = next((r for r in results if r.name == "mpv-winbuild-cmake"), None)
        recipe_commit = recipe_res.full_sha if (recipe_res and recipe_res.status == "OK") else ""

    ffmpeg_res = next((r for r in results if r.name == "ffmpeg"), None)
    ffmpeg_commit = ffmpeg_res.full_sha if (ffmpeg_res and ffmpeg_res.status == "OK") else ""
    pins = {r.name: r.full_sha for r in results if r.status == "OK"}
    pins[upstream_pins.RECIPE] = recipe_commit
    for result in results:
        if result.status != "OK" or upstream_pins.SHA.fullmatch(pins[result.name]):
            continue
        missing_ref.append(result.name)
        error_details[result.name] = {
            "url": repo_urls.get(result.name, ""),
            "ref": result.ref,
            "status": "MISSING_REF",
            "error": f"{result.name} did not resolve to a full 40-character commit SHA",
        }
    missing_ref.sort()

    verification_complete = (not unreachable) and (not missing_ref) and (not ambiguous)

    if not verification_complete:
        err_parts: list[str] = []
        if unreachable:
            err_parts.append(f"unreachable upstream(s): {', '.join(unreachable)}")
        if missing_ref:
            err_parts.append(f"missing ref(s): {', '.join(missing_ref)}")
        if ambiguous:
            err_parts.append(f"ambiguous ref(s): {', '.join(ambiguous)}")
        reason = "; ".join(err_parts)
        out_payload = {
            "verification_complete": False,
            "should_build": False,
            "reason": reason,
            "changed_count": 0,
            "changed_packages": [],
            "added_packages": [],
            "unreachable_packages": unreachable,
            "missing_ref_packages": missing_ref,
            "ambiguous_ref_packages": ambiguous,
            "error_details": error_details,
            "clang_version": cur_clang,
            "ffmpeg_ref": effective_ffmpeg_ref,
            "ffmpeg_commit": ffmpeg_commit,
            "recipe_commit": recipe_commit,
            "repo_sha": repo_sha,
            "prev_repo_sha": "",
            "toolchain_digest": toolchain_digest,
            "checked_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        }
        json_out.parent.mkdir(parents=True, exist_ok=True)
        json_out.write_text(json.dumps(out_payload, indent=2) + "\n", encoding="utf-8", newline="\n")
        print(f"ERROR: [ci-check] Verification incomplete: {reason}", file=sys.stderr)
        _emit_error_details(error_details)
        return 1

    prev_data: dict = {}
    prev_ok = False
    if prev_json.is_file():
        try:
            prev_data = json.loads(prev_json.read_text(encoding="utf-8"))
            prev_ok = isinstance(prev_data.get("revisions"), dict)
        except Exception:
            prev_ok = False

    prev_revs: dict[str, str] = prev_data.get("revisions", {}) if prev_ok else {}
    prev_repo_sha = str(prev_data.get("repo_sha") or "") if prev_ok else ""
    prev_clang = str(prev_data.get("clang_version") or "") if prev_ok else ""
    prev_ffmpeg_ref = str(prev_data.get("ffmpeg_ref") or "master") if prev_ok else ""
    prev_ffmpeg_commit = str(prev_data.get("ffmpeg_commit") or "") if prev_ok else ""
    prev_toolchain_digest = str(prev_data.get("toolchain_digest") or "") if prev_ok else ""

    changed_packages: list[str] = []
    added_packages: list[str] = []
    if prev_ok:
        for name, sha in sorted(reachable_revs.items()):
            if name not in prev_revs:
                added_packages.append(name)
            elif prev_revs[name] != sha or (
                isinstance(prev_data.get("upstream_commits"), dict)
                and prev_data["upstream_commits"].get(name, pins[name]) != pins[name]
            ):
                changed_packages.append(name)

    reasons: list[str] = []
    if not prev_ok:
        reasons.append("no previous revisions.json")
    else:
        if repo_sha and prev_repo_sha != repo_sha:
            reasons.append(f"builder repo SHA changed ({prev_repo_sha[:12] or 'none'} -> {repo_sha[:12]})")
        if prev_clang and prev_clang != cur_clang:
            reasons.append(f"LLVM/Clang version changed ({prev_clang} -> {cur_clang})")
        if prev_ffmpeg_ref != effective_ffmpeg_ref:
            reasons.append(f"ffmpeg_ref changed ({prev_ffmpeg_ref} -> {effective_ffmpeg_ref})")
        if ffmpeg_commit and prev_ffmpeg_commit and prev_ffmpeg_commit != ffmpeg_commit:
            if "ffmpeg" not in changed_packages:
                changed_packages.append("ffmpeg")
                changed_packages.sort()
        if toolchain_digest and prev_toolchain_digest != toolchain_digest:
            reasons.append("toolchain digest changed")
        if changed_packages:
            reasons.append(f"{len(changed_packages)} updated package(s)")
        if added_packages:
            reasons.append(f"{len(added_packages)} added package(s)")

    should_build = len(reasons) > 0
    reason = "; ".join(reasons) if reasons else "no upstream or builder changes"
    out_payload = {
        "verification_complete": True,
        "should_build": should_build,
        "mirror_pins": mirror_pins,
        "upstream_pins": pins,
        "reason": reason,
        "changed_count": len(changed_packages) + len(added_packages),
        "changed_packages": changed_packages,
        "added_packages": added_packages,
        "unreachable_packages": [],
        "missing_ref_packages": [],
        "ambiguous_ref_packages": [],
        "error_details": error_details,
        "clang_version": cur_clang,
        "ffmpeg_ref": effective_ffmpeg_ref,
        "ffmpeg_commit": ffmpeg_commit,
        "recipe_commit": recipe_commit,
        "repo_sha": repo_sha,
        "prev_repo_sha": prev_repo_sha,
        "toolchain_digest": toolchain_digest,
        "checked_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    json_out.parent.mkdir(parents=True, exist_ok=True)
    json_out.write_text(json.dumps(out_payload, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(f"[ci-check] should_build={should_build} ({reason})")
    return 0


def check_updates(repo_dir: Path, snapshot_json: Path) -> None:
    prev = {}
    prev_clang = None
    prev_time = "never"
    if snapshot_json.is_file():
        data = json.loads(snapshot_json.read_text(encoding="utf-8"))
        prev = data.get("revisions", {})
        prev_clang = data.get("clang_version")
        prev_time = data.get("saved_utc", "unknown")

    cur_clang = detect_clang_version(repo_dir)
    print(f"=== 上次建置快照: {prev_time} (已記錄 {len(prev)} 個 repo, LLVM/Clang={prev_clang}) ===")
    print(f"=== 上游 recipe 目前 LLVM/Clang 版本: {cur_clang} ===")
    if prev_clang and prev_clang != cur_clang:
        print(f"  [!] 注意：上游 LLVM 版本已從 {prev_clang} 升級為 {cur_clang}，重編時將自動建立新 LLVM {cur_clang} 快取")

    ff_heads = git_out(["ls-remote", "--heads", "https://github.com/FFmpeg/FFmpeg.git", "release/*"])
    rel_branches = sorted(
        (ln.split("\t")[1].replace("refs/heads/", "") for ln in ff_heads.splitlines() if "\t" in ln),
        key=lambda s: [int(x) if x.isdigit() else x for x in re.split(r"(\d+)", s)],
    )[-6:]
    ff_tags = git_out(["ls-remote", "--tags", "https://github.com/FFmpeg/FFmpeg.git", "n[0-9]*"])
    rel_tags = sorted(
        {ln.split("\t")[1].replace("refs/tags/", "").rstrip("^{}") for ln in ff_tags.splitlines() if "\t" in ln and "-dev" not in ln},
        key=lambda s: [int(x) if x.isdigit() else x for x in re.split(r"(\d+)", s)],
    )[-6:]
    print("\n=== FFmpeg 上游最新分支與版本標籤 ===")
    print("  最新 release 分支:", ", ".join(rel_branches) or "(none)")
    print("  最新 release 標籤:", ", ".join(rel_tags) or "(none)")

    results, _ = query_all_upstream(repo_dir)
    print(f"\n=== 並行查詢 {len(results)} 個上游 Git 儲存庫完成 ===")

    updated, unchanged, new_pkgs, failed = [], [], [], []
    for res in results:
        if res.status != "OK":
            detail = f"{res.ref} ({res.status}: {res.error})" if res.error else f"{res.ref} ({res.status})"
            failed.append((res.name, detail))
        elif res.name not in prev:
            new_pkgs.append((res.name, res.ref, res.sha))
        elif prev[res.name] != res.sha:
            updated.append((res.name, res.ref, prev[res.name], res.sha))
        else:
            unchanged.append(res.name)

    print(f"\n=== 檢查結果總覽 ===")
    print(f"  有更新: {len(updated)} | 無變動: {len(unchanged)} | 未曾記錄/新增: {len(new_pkgs)} | 無法連線: {len(failed)}")

    if updated:
        print("\n--- 有更新的套件 ---")
        for name, ref, old, new in updated:
            print(f"  [UPDATED] {name:22s} ({ref:12s})  {old} -> {new}")
    if new_pkgs:
        print("\n--- 新增套件 ---")
        for name, ref, sha in new_pkgs:
            print(f"  [NEW]     {name:22s} ({ref:12s})  {sha}")
    if failed:
        print("\n--- 查詢失敗（稍後重試即可）---")
        for name, ref in failed:
            print(f"  [FAILED]  {name:22s} ({ref})")


def main() -> int:
    if len(sys.argv) < 2:
        print(
            "Usage: check_updates.py --check <repo_dir> <snapshot_json> | "
            "--save <repo_dir> <src_dir> <snapshot_json> [--repo-sha <sha>] | "
            "--ci-check <repo_dir> <prev_revisions_json> --repo-sha <sha> --json-out <file>"
        )
        return 2
    mode = sys.argv[1]
    if mode == "--check":
        check_updates(Path(sys.argv[2]), Path(sys.argv[3]))
        return 0
    elif mode == "--pin-matrix":
        parser = argparse.ArgumentParser()
        parser.add_argument("--pin-matrix", type=Path, required=True)
        parser.add_argument("--upstream-pins", type=upstream_pins.parse_pins, required=True)
        parser.add_argument("--ffmpeg-commit", required=True)
        parser.add_argument("--recipe-commit", required=True)
        ns = parser.parse_args()
        upstream_pins.apply(ns.pin_matrix, parse_packages(ns.pin_matrix / "packages"), ns.upstream_pins,
                            ns.recipe_commit, ns.ffmpeg_commit)
        return 0
    elif mode == "--verify-pins":
        parser = argparse.ArgumentParser()
        parser.add_argument("--verify-pins", nargs=2, type=Path, required=True)
        parser.add_argument("--build-dir", type=Path, required=True)
        parser.add_argument("--recipe-commit", required=True)
        parser.add_argument("--mirror-pins", type=verified_mirrors.parse_pins)
        parser.add_argument("--upstream-pins", type=upstream_pins.parse_pins)
        ns = parser.parse_args()
        verify_pins(*ns.verify_pins, ns.build_dir, ns.recipe_commit, ns.mirror_pins or {}, ns.upstream_pins)
        return 0
    elif mode == "--save":
        parser = argparse.ArgumentParser()
        parser.add_argument("--save", nargs=3, metavar=("REPO_DIR", "SRC_DIR", "OUT_JSON"), required=True)
        parser.add_argument("--repo-sha", default="")
        parser.add_argument("--repo-url", default="")
        parser.add_argument("--ffmpeg-ref", default="")
        parser.add_argument("--ffmpeg-commit", default="")
        parser.add_argument("--recipe-commit", default="")
        parser.add_argument("--toolchain-digest", default="")
        parser.add_argument("--prev-revisions", type=Path, default=None)
        parser.add_argument("--build-dir", type=Path, help="CMake build tree with pre-patch HEAD stamps")
        parser.add_argument("--mirror-pins", type=verified_mirrors.parse_pins)
        parser.add_argument("--upstream-pins", type=upstream_pins.parse_pins)
        ns = parser.parse_args()
        return save_snapshot(
            Path(ns.save[0]),
            Path(ns.save[1]),
            Path(ns.save[2]),
            repo_sha=ns.repo_sha,
            repo_url=ns.repo_url,
            ffmpeg_ref=ns.ffmpeg_ref,
            recipe_commit=ns.recipe_commit,
            toolchain_digest=ns.toolchain_digest,
            prev_revisions=ns.prev_revisions,
            build_dir=ns.build_dir,
            ffmpeg_commit=ns.ffmpeg_commit,
            mirror_pins=ns.mirror_pins,
            matrix_pins=ns.upstream_pins,
        )
    elif mode == "--ci-check":
        parser = argparse.ArgumentParser()
        parser.add_argument("--ci-check", nargs=2, metavar=("REPO_DIR", "PREV_JSON"), required=True)
        parser.add_argument("--repo-sha", default="")
        parser.add_argument("--ffmpeg-ref", default="")
        parser.add_argument("--toolchain-digest", default="")
        parser.add_argument("--json-out", required=True, type=Path)
        parser.add_argument("--allow-verified-mirrors", action="store_true")
        ns = parser.parse_args()
        return ci_check(
            Path(ns.ci_check[0]),
            Path(ns.ci_check[1]),
            ns.repo_sha,
            ns.json_out,
            ffmpeg_ref=ns.ffmpeg_ref,
            toolchain_digest=ns.toolchain_digest,
            allow_verified_mirrors=ns.allow_verified_mirrors,
        )
    else:
        raise ValueError(f"Unknown mode: {mode}")


if __name__ == "__main__":
    raise SystemExit(main())

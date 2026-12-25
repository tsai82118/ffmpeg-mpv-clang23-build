#!/usr/bin/env python3
"""Decide PGO cadence, assemble per-arch .profdata artifacts, and verify pgo-latest manifests."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import shutil
import sys
from typing import Any

if __package__:
    from .release_revisions import merge_revisions
else:
    from release_revisions import merge_revisions


CLANG_VER_RE = re.compile(r"^[0-9]{1,3}$")
DIGEST_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
SHA40_RE = re.compile(r"^[0-9a-f]{40}$")
GIT_SHA_RE = re.compile(r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$")
SHA256_HEX_RE = re.compile(r"^[0-9a-fA-F]{64}$")
DATE_TAG_RE = re.compile(r"^[0-9]{8}$")
VALID_ARCHES = ("x86-64-v3", "x86-64")
REQUIRED_HOT_TARGETS = ("x265", "vmaf", "libplacebo", "ffmpeg", "mpv")
REQUIRED_UPSTREAM_KEYS = (
    "mpv_winbuild_cmake",
    "ffmpeg",
    "mpv",
    "x265",
    "vmaf",
    "libplacebo",
)
PGO_LICENSE = "gplv3-synthetic-lavfi"
PGO_FILENAME_RE = re.compile(r"^pgo-clang([0-9]{1,3})-(x86-64-v3|x86-64)\.profdata$")
SUMS_LINE_RE = re.compile(
    r"^([0-9a-f]{64})  (pgo-clang[0-9]{1,3}-(?:x86-64-v3|x86-64)\.profdata)$"
)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _normalized_repo(value: object) -> str:
    if not isinstance(value, str):
        return ""
    raw = value.strip().rstrip("/")
    raw = re.sub(r"^https?://github\.com/", "", raw, flags=re.I)
    return raw.removesuffix(".git").lower()


def _parse_utc(raw: object) -> datetime | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    text = raw.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return None
    return dt.astimezone(timezone.utc)


def _validate_clang_ver(clang_ver: str) -> str:
    if not isinstance(clang_ver, str) or not CLANG_VER_RE.fullmatch(clang_ver):
        raise ValueError(f"clang_version must be 1-3 decimal digits (got {clang_ver!r})")
    return clang_ver


def _validate_digest(digest: str, label: str = "toolchain_digest") -> str:
    if not isinstance(digest, str) or not DIGEST_RE.fullmatch(digest):
        raise ValueError(f"{label} must match sha256:<64 lowercase hex characters> (got {digest!r})")
    return digest


def _validate_sha40(sha: object, label: str) -> str:
    if not isinstance(sha, str) or not SHA40_RE.fullmatch(sha):
        raise ValueError(f"{label} must be a 40-character lowercase hexadecimal SHA (got {sha!r})")
    return sha


def _validate_git_sha(sha: object, label: str) -> str:
    if not isinstance(sha, str) or not GIT_SHA_RE.fullmatch(sha):
        raise ValueError(f"{label} must be a 40- or 64-character lowercase hexadecimal Git SHA (got {sha!r})")
    return sha


def _write_json(path: Path, payload: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8", newline="\n")


def decide_pgo(
    *,
    mode: str,
    prev_metadata: Path,
    clang_version: str,
    toolchain_digest: str,
    max_age_days: int = 7,
    expected_archs: list[str] | None = None,
    now_utc: str = "",
) -> dict[str, Any]:
    """Determine whether daily-build should attach PGO Pass 1 training."""
    if mode not in ("auto", "always", "skip"):
        raise ValueError(f"Invalid --mode: {mode!r}")
    _validate_clang_ver(clang_version)
    _validate_digest(toolchain_digest)
    if max_age_days < 1:
        raise ValueError("--max-age-days must be a positive integer")

    arches = expected_archs if expected_archs is not None else list(VALID_ARCHES)
    if not arches or any(a not in VALID_ARCHES for a in arches):
        raise ValueError(f"Invalid --expected-archs: {arches!r}")

    now_dt = datetime.now(timezone.utc)
    if now_utc:
        parsed_now = _parse_utc(now_utc)
        if parsed_now is None:
            raise ValueError(f"Invalid --now-utc timestamp: {now_utc!r}")
        now_dt = parsed_now

    if mode == "skip":
        return {"should_pgo": False, "reason": "pgo_mode=skip", "age_days": None}
    if mode == "always":
        return {"should_pgo": True, "reason": "pgo_mode=always", "age_days": None}

    if not prev_metadata.is_file():
        return {"should_pgo": True, "reason": "no previous pgo-metadata.json", "age_days": None}

    try:
        prev = json.loads(prev_metadata.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        return {"should_pgo": True, "reason": f"invalid previous pgo-metadata.json ({exc})", "age_days": None}

    if not isinstance(prev, dict):
        return {"should_pgo": True, "reason": "previous pgo-metadata.json is not a JSON object", "age_days": None}

    built_dt = _parse_utc(prev.get("built_utc"))
    age_days: float | None = None
    if built_dt is not None:
        age_days = round((now_dt - built_dt).total_seconds() / 86400.0, 2)

    if prev.get("clang_version") != clang_version:
        return {
            "should_pgo": True,
            "reason": f"clang_version changed ({prev.get('clang_version')!r} -> {clang_version!r})",
            "age_days": age_days,
        }
    if prev.get("toolchain_digest") != toolchain_digest:
        return {"should_pgo": True, "reason": "toolchain_digest changed", "age_days": age_days}
    if prev.get("fp_contract_mode") != "on":
        return {"should_pgo": True, "reason": "fp_contract_mode != on", "age_days": age_days}
    if prev.get("cfg_enabled") is not True:
        return {"should_pgo": True, "reason": "cfg_enabled != true", "age_days": age_days}
    if prev.get("license") != PGO_LICENSE:
        return {"should_pgo": True, "reason": f"license != {PGO_LICENSE}", "age_days": age_days}

    archives = prev.get("archives")
    if not isinstance(archives, dict):
        return {"should_pgo": True, "reason": "previous pgo-metadata.json missing archives", "age_days": age_days}

    for arch in arches:
        expected_name = f"pgo-clang{clang_version}-{arch}.profdata"
        entry = archives.get(expected_name)
        if (
            not isinstance(entry, dict)
            or not isinstance(entry.get("sha256"), str)
            or not SHA256_HEX_RE.fullmatch(entry["sha256"])
            or isinstance(entry.get("size_bytes"), bool)
            or not isinstance(entry.get("size_bytes"), int)
            or entry["size_bytes"] <= 0
        ):
            return {"should_pgo": True, "reason": f"missing or invalid previous archive {expected_name}", "age_days": age_days}

    if built_dt is None:
        return {"should_pgo": True, "reason": "previous pgo-metadata.json missing valid built_utc", "age_days": None}

    age_seconds = (now_dt - built_dt).total_seconds()
    if age_seconds >= max_age_days * 86400:
        return {
            "should_pgo": True,
            "reason": f"existing pgo-latest expired (age {age_days:.1f}d >= {max_age_days}d)",
            "age_days": age_days,
        }

    return {
        "should_pgo": False,
        "reason": f"existing pgo-latest is fresh (age {age_days:.1f}d < {max_age_days}d)",
        "age_days": age_days,
    }


def _find_at_depth_up_to_2(root: Path, pattern: str) -> list[Path]:
    matches: list[Path] = []
    if not root.is_dir():
        return matches
    matches.extend(p for p in root.glob(pattern) if p.is_file())
    matches.extend(p for p in root.glob(f"*/{pattern}") if p.is_file())
    # Deduplicate resolved paths while sorting stably
    seen: set[Path] = set()
    out: list[Path] = []
    for p in sorted(matches):
        rp = p.resolve()
        if rp not in seen:
            seen.add(rp)
            out.append(p)
    return out


def _validate_upstream_commits(raw: object, expected_recipe_commit: str | None = None) -> dict[str, str]:
    if not isinstance(raw, dict):
        raise ValueError("upstream_commits must be a JSON object")
    out: dict[str, str] = {}
    for key in REQUIRED_UPSTREAM_KEYS:
        out[key] = _validate_sha40(raw.get(key), f"upstream_commits[{key}]")
    if expected_recipe_commit is not None and out["mpv_winbuild_cmake"] != expected_recipe_commit:
        raise ValueError(
            f"upstream_commits[mpv_winbuild_cmake] ({out['mpv_winbuild_cmake']}) "
            f"does not match expected recipe_commit ({expected_recipe_commit})"
        )
    return out


def assemble_pgo_release(
    *,
    in_dir: Path,
    out_dir: Path,
    repository: str,
    clang_version: str,
    toolchain_digest: str,
    recipe_commit: str,
    builder_commit: str,
    date_tag: str,
    built_utc: str,
    result_json: Path | None = None,
) -> tuple[int, dict[str, Any]]:
    """Assemble and validate per-arch .profdata descriptors into SHA256SUMS-pgo.txt + pgo-metadata.json."""
    _validate_clang_ver(clang_version)
    _validate_digest(toolchain_digest)
    _validate_sha40(recipe_commit, "recipe_commit")
    _validate_git_sha(builder_commit, "builder_commit")
    if not DATE_TAG_RE.fullmatch(date_tag):
        raise ValueError(f"date_tag must be YYYYMMDD (got {date_tag!r})")
    if _parse_utc(built_utc) is None:
        raise ValueError(f"built_utc must be a valid ISO-8601 UTC timestamp (got {built_utc!r})")
    if not _normalized_repo(repository):
        raise ValueError(f"repository must not be empty (got {repository!r})")

    descriptor_paths = _find_at_depth_up_to_2(in_dir, "pgo-arch-*.json")
    validated: dict[str, dict[str, Any]] = {}
    baseline_commits: dict[str, str] | None = None
    baseline_clang_full: str | None = None
    baseline_llvm_commit: str | None = None

    for desc_path in descriptor_paths:
        try:
            desc = json.loads(desc_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise ValueError(f"invalid PGO descriptor {desc_path}: {exc}") from exc
        if not isinstance(desc, dict):
            raise ValueError(f"PGO descriptor {desc_path} must be a JSON object")

        arch = desc.get("arch")
        if arch not in VALID_ARCHES:
            raise ValueError(f"invalid arch in {desc_path}: {arch!r}")
        if arch in validated:
            raise ValueError(f"duplicate PGO descriptor for arch {arch}")
        if desc_path.name != f"pgo-arch-{arch}.json":
            raise ValueError(f"PGO descriptor filename does not match arch {arch}")

        expected_filename = f"pgo-clang{clang_version}-{arch}.profdata"
        filename = desc.get("filename")
        if filename != expected_filename:
            raise ValueError(f"unexpected filename in {desc_path}: {filename!r} (expected {expected_filename!r})")

        prof_path = desc_path.parent / expected_filename
        if not prof_path.is_file():
            raise ValueError(f"missing .profdata file referenced by {desc_path}: {prof_path}")
        actual_size = prof_path.stat().st_size
        if actual_size <= 0:
            raise ValueError(f"empty .profdata file: {prof_path}")

        decl_size = desc.get("size_bytes")
        if isinstance(decl_size, bool) or not isinstance(decl_size, int) or decl_size != actual_size:
            raise ValueError(f"size_bytes mismatch for {prof_path}: declared {decl_size!r}, actual {actual_size}")

        decl_sha = desc.get("sha256")
        if not isinstance(decl_sha, str) or not SHA256_HEX_RE.fullmatch(decl_sha):
            raise ValueError(f"invalid sha256 in {desc_path}: {decl_sha!r}")
        actual_sha = sha256_file(prof_path)
        if not hmac.compare_digest(actual_sha.lower(), decl_sha.lower()):
            raise ValueError(f"sha256 mismatch for {prof_path}: expected {decl_sha.lower()}, got {actual_sha.lower()}")

        if desc.get("clang_version") != clang_version:
            raise ValueError(f"clang_version mismatch in {desc_path}: {desc.get('clang_version')!r} != {clang_version!r}")
        if desc.get("toolchain_digest") != toolchain_digest:
            raise ValueError(f"toolchain_digest mismatch in {desc_path}")
        if desc.get("fp_contract_mode") != "on":
            raise ValueError(f"fp_contract_mode must be 'on' in {desc_path}: {desc.get('fp_contract_mode')!r}")
        if desc.get("cfg_enabled") is not True:
            raise ValueError(f"cfg_enabled must be true in {desc_path}: {desc.get('cfg_enabled')!r}")
        if desc.get("license") != PGO_LICENSE:
            raise ValueError(f"license must be {PGO_LICENSE!r} in {desc_path}: {desc.get('license')!r}")

        hot_targets = desc.get("hot_targets")
        if not isinstance(hot_targets, list) or not all(t in hot_targets for t in REQUIRED_HOT_TARGETS):
            raise ValueError(f"hot_targets in {desc_path} must cover {list(REQUIRED_HOT_TARGETS)}")

        commits = _validate_upstream_commits(desc.get("upstream_commits"), expected_recipe_commit=recipe_commit)
        llvm_commit = str(desc.get("llvm_commit") or "").lower()
        if llvm_commit and not SHA40_RE.fullmatch(llvm_commit):
            raise ValueError(f"invalid llvm_commit in {desc_path}: {llvm_commit!r}")
        clang_full = str(desc.get("clang_full_version") or "")

        if baseline_commits is None:
            baseline_commits = commits
            baseline_clang_full = clang_full
            baseline_llvm_commit = llvm_commit
        else:
            if commits != baseline_commits:
                raise ValueError(f"cross-arch upstream_commits mismatch in {desc_path}")
            if clang_full != baseline_clang_full:
                raise ValueError(f"cross-arch clang_full_version mismatch in {desc_path}: {clang_full!r} != {baseline_clang_full!r}")
            if llvm_commit != baseline_llvm_commit:
                raise ValueError(f"cross-arch llvm_commit mismatch in {desc_path}: {llvm_commit!r} != {baseline_llvm_commit!r}")

        validated[arch] = {
            "arch": arch,
            "filename": expected_filename,
            "src_path": prof_path,
            "sha256": actual_sha.lower(),
            "size_bytes": actual_size,
        }

    # pgo-latest is shared by both architectures, including on manual runs.
    # A single-arch build can still produce its own Actions artifact.
    missing = sorted(set(VALID_ARCHES) - validated.keys())
    failures = [p.name for p in _find_at_depth_up_to_2(in_dir, "pgo-status-*.json")]
    if missing or failures:
        incomplete = {"count": len(validated), "arches": sorted(validated), "files": [],
                      "missing": missing, "failure_reports": failures}
        if result_json is not None:
            _write_json(result_json, incomplete)
        return 3, incomplete

    assert baseline_commits is not None
    revision_paths = {arch: entry["src_path"].parent / "revisions.json" for arch, entry in validated.items()}
    revisions = merge_revisions(revision_paths, builder=builder_commit, recipe=recipe_commit,
                                ffmpeg=baseline_commits["ffmpeg"], digest=toolchain_digest)
    for package, sha in baseline_commits.items():
        name = "mpv-winbuild-cmake" if package == "mpv_winbuild_cmake" else package
        if revisions["upstream_commits"].get(name) != sha:
            raise ValueError(f"PGO upstream commit differs from Pass 0 for {name}")

    if out_dir.exists():
        for stale in list(out_dir.glob("*.profdata")) + [
            out_dir / "SHA256SUMS-pgo.txt",
            out_dir / "pgo-metadata.json",
            out_dir / "revisions-pgo.json",
        ]:
            if stale.exists():
                stale.unlink()
    out_dir.mkdir(parents=True, exist_ok=True)

    archives_meta: dict[str, dict[str, Any]] = {}
    sum_lines: list[str] = []
    copied_files: list[str] = []
    for item in sorted(validated.values(), key=lambda x: x["filename"]):
        fname = item["filename"]
        dst = out_dir / fname
        shutil.copy2(item["src_path"], dst)
        copied_files.append(fname)
        archives_meta[fname] = {
            "sha256": item["sha256"],
            "size_bytes": item["size_bytes"],
        }
        sum_lines.append(f"{item['sha256']}  {fname}\n")

    _write_json(out_dir / "revisions-pgo.json", revisions)

    sums_path = out_dir / "SHA256SUMS-pgo.txt"
    sums_path.write_text("".join(sum_lines), encoding="ascii", newline="\n")

    metadata: dict[str, Any] = {
        "schema_version": 1,
        "repository": repository,
        "date_tag": date_tag,
        "built_utc": built_utc,
        "clang_version": clang_version,
        "clang_full_version": baseline_clang_full or "",
        "llvm_commit": baseline_llvm_commit or "",
        "toolchain_tag": "toolchain-latest",
        "toolchain_digest": toolchain_digest,
        "builder_commit": builder_commit,
        "fp_contract_mode": "on",
        "cfg_enabled": True,
        "license": PGO_LICENSE,
        "hot_targets": list(REQUIRED_HOT_TARGETS),
        "upstream_commits": baseline_commits,
        "archives": archives_meta,
    }
    _write_json(out_dir / "pgo-metadata.json", metadata)

    arches_present = [arch for arch in VALID_ARCHES if arch in validated]
    summary = {
        "count": len(validated),
        "arches": arches_present,
        "files": copied_files,
    }
    if result_json is not None:
        _write_json(result_json, summary)
    return 0, summary


def parse_pgo_sums(sums_file: Path) -> dict[str, str]:
    try:
        text = sums_file.read_text(encoding="ascii")
    except (OSError, UnicodeError) as exc:
        raise ValueError(f"cannot read {sums_file}: {exc}") from exc

    entries: dict[str, str] = {}
    for lineno, line in enumerate(text.splitlines(), 1):
        match = SUMS_LINE_RE.fullmatch(line)
        if not match:
            raise ValueError(f"malformed or unsafe SHA256SUMS-pgo line {lineno}: {line!r}")
        digest, filename = match.groups()
        if filename in entries:
            raise ValueError(f"duplicate filename in SHA256SUMS-pgo: {filename}")
        entries[filename] = digest.lower()
    if not entries:
        raise ValueError("SHA256SUMS-pgo manifest is empty")
    return entries


def verify_pgo_manifest(
    *,
    stage_dir: Path,
    sums_file: Path,
    metadata_file: Path,
    repo: str,
    expected_clang_ver: str,
    expected_toolchain_digest: str,
) -> dict[str, Any]:
    _validate_clang_ver(expected_clang_ver)
    _validate_digest(expected_toolchain_digest, "expected_toolchain_digest")

    sums = parse_pgo_sums(sums_file)
    try:
        metadata = json.loads(metadata_file.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"cannot read pgo-metadata.json: {exc}") from exc
    if not isinstance(metadata, dict):
        raise ValueError("pgo-metadata.json must be a JSON object")

    if metadata.get("schema_version") != 1:
        raise ValueError(f"unsupported pgo-metadata schema_version: {metadata.get('schema_version')!r}")
    if _normalized_repo(metadata.get("repository")) != _normalized_repo(repo):
        raise ValueError(f"pgo-metadata repository mismatch: {metadata.get('repository')!r} != {repo!r}")
    if metadata.get("clang_version") != expected_clang_ver:
        raise ValueError(f"pgo-metadata clang_version mismatch: {metadata.get('clang_version')!r} != {expected_clang_ver!r}")
    if metadata.get("toolchain_digest") != expected_toolchain_digest:
        raise ValueError("pgo-metadata toolchain_digest mismatch")
    if metadata.get("fp_contract_mode") != "on":
        raise ValueError(f"pgo-metadata fp_contract_mode must be 'on' (got {metadata.get('fp_contract_mode')!r})")
    if metadata.get("cfg_enabled") is not True:
        raise ValueError(f"pgo-metadata cfg_enabled must be true (got {metadata.get('cfg_enabled')!r})")
    if metadata.get("license") != PGO_LICENSE:
        raise ValueError(f"pgo-metadata license must be {PGO_LICENSE!r} (got {metadata.get('license')!r})")
    _validate_git_sha(metadata.get("builder_commit"), "builder_commit")

    hot_targets = metadata.get("hot_targets")
    if not isinstance(hot_targets, list) or not all(t in hot_targets for t in REQUIRED_HOT_TARGETS):
        raise ValueError("pgo-metadata hot_targets missing required entries")

    upstream_commits = _validate_upstream_commits(metadata.get("upstream_commits"))

    archives = metadata.get("archives")
    if not isinstance(archives, dict) or set(archives) != set(sums):
        raise ValueError("pgo-metadata archives keys must exactly match SHA256SUMS-pgo.txt")
    required = {f"pgo-clang{expected_clang_ver}-{arch}.profdata" for arch in VALID_ARCHES}
    if set(archives) != required:
        raise ValueError(f"Incomplete pgo-latest architecture set: expected {sorted(required)}")

    verified: dict[str, dict[str, Any]] = {}
    for filename, manifest_digest in sums.items():
        match = PGO_FILENAME_RE.fullmatch(filename)
        if not match or match.group(1) != expected_clang_ver:
            raise ValueError(f"unexpected profile filename for clang {expected_clang_ver}: {filename}")
        entry = archives[filename]
        if not isinstance(entry, dict):
            raise ValueError(f"metadata entry for {filename} must be a JSON object")
        meta_sha = entry.get("sha256")
        meta_size = entry.get("size_bytes")
        if not isinstance(meta_sha, str) or not SHA256_HEX_RE.fullmatch(meta_sha):
            raise ValueError(f"invalid sha256 in metadata for {filename}")
        if not hmac.compare_digest(meta_sha.lower(), manifest_digest.lower()):
            raise ValueError(f"metadata/SHA256SUMS digest mismatch for {filename}")
        if isinstance(meta_size, bool) or not isinstance(meta_size, int) or meta_size <= 0:
            raise ValueError(f"invalid size_bytes in metadata for {filename}")

        file_path = stage_dir / filename
        if not file_path.is_file():
            raise ValueError(f"missing .profdata file in stage dir: {file_path}")
        actual_size = file_path.stat().st_size
        if actual_size != meta_size:
            raise ValueError(f"size mismatch for {filename}: metadata {meta_size}, actual {actual_size}")
        actual_sha = sha256_file(file_path).lower()
        if not hmac.compare_digest(actual_sha, manifest_digest.lower()):
            raise ValueError(f"actual SHA-256 mismatch for {filename}: expected {manifest_digest}, got {actual_sha}")
        verified[filename] = {"sha256": actual_sha, "size_bytes": actual_size}

    return {
        "status": "verified",
        "clang_version": expected_clang_ver,
        "upstream_commits": upstream_commits,
        "archives": verified,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    p_decide = sub.add_parser("decide", help="Decide whether auto/always/skip mode requires PGO Pass 1")
    p_decide.add_argument("--mode", required=True, choices=["auto", "always", "skip"])
    p_decide.add_argument("--prev-metadata", required=True, type=Path)
    p_decide.add_argument("--clang-version", required=True)
    p_decide.add_argument("--toolchain-digest", required=True)
    p_decide.add_argument("--max-age-days", type=int, default=7)
    p_decide.add_argument("--expected-archs", default="x86-64-v3,x86-64")
    p_decide.add_argument("--now-utc", default="")
    p_decide.add_argument("--json-out", required=True, type=Path)

    p_assemble = sub.add_parser("assemble", help="Assemble per-arch .profdata descriptors into release stage")
    p_assemble.add_argument("--in-dir", required=True, type=Path)
    p_assemble.add_argument("--out-dir", required=True, type=Path)
    p_assemble.add_argument("--repository", required=True)
    p_assemble.add_argument("--clang-version", required=True)
    p_assemble.add_argument("--toolchain-digest", required=True)
    p_assemble.add_argument("--recipe-commit", required=True)
    p_assemble.add_argument("--builder-commit", required=True)
    p_assemble.add_argument("--date-tag", required=True)
    p_assemble.add_argument("--built-utc", required=True)
    p_assemble.add_argument("--result-json", type=Path, default=None)

    p_verify = sub.add_parser("verify-manifest", help="Strictly verify assembled PGO release assets")
    p_verify.add_argument("--dir", required=True, type=Path)
    p_verify.add_argument("--sums-file", required=True, type=Path)
    p_verify.add_argument("--metadata-file", required=True, type=Path)
    p_verify.add_argument("--repo", required=True)
    p_verify.add_argument("--expected-clang-ver", required=True)
    p_verify.add_argument("--expected-toolchain-digest", required=True)

    args = parser.parse_args(argv)
    try:
        if args.command == "decide":
            arches = [item.strip() for item in args.expected_archs.split(",") if item.strip()]
            res = decide_pgo(
                mode=args.mode,
                prev_metadata=args.prev_metadata,
                clang_version=args.clang_version,
                toolchain_digest=args.toolchain_digest,
                max_age_days=args.max_age_days,
                expected_archs=arches,
                now_utc=args.now_utc,
            )
            _write_json(args.json_out, res)
            print(json.dumps(res, sort_keys=True))
            return 0
        if args.command == "assemble":
            rc, summary = assemble_pgo_release(
                in_dir=args.in_dir,
                out_dir=args.out_dir,
                repository=args.repository,
                clang_version=args.clang_version,
                toolchain_digest=args.toolchain_digest,
                recipe_commit=args.recipe_commit,
                builder_commit=args.builder_commit,
                date_tag=args.date_tag,
                built_utc=args.built_utc,
                result_json=args.result_json,
            )
            print(json.dumps(summary, sort_keys=True))
            return rc
        if args.command == "verify-manifest":
            res = verify_pgo_manifest(
                stage_dir=args.dir,
                sums_file=args.sums_file,
                metadata_file=args.metadata_file,
                repo=args.repo,
                expected_clang_ver=args.expected_clang_ver,
                expected_toolchain_digest=args.expected_toolchain_digest,
            )
            print(json.dumps(res, sort_keys=True))
            return 0
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    return 2


if __name__ == "__main__":
    raise SystemExit(main())

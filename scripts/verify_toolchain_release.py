#!/usr/bin/env python3
"""Verify toolchain release manifests and safely extract verified tar.zst archives."""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import sys
import tempfile


ARCHIVE_NAME_RE = re.compile(r"^[A-Za-z0-9._+-]+\.tar\.zst$")
HEX_SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")
CLANG_VER_RE = re.compile(r"^[0-9]{1,3}$")
RECIPE_SHA_RE = re.compile(r"^[0-9a-f]{40}$")
TAR_VERBOSE_RE = re.compile(r"^\S+\s+\S+\s+\d+\s+\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}\s+(.*)$")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def parse_sums(path: Path) -> dict[str, str]:
    try:
        text = path.read_text(encoding="ascii")
    except (OSError, UnicodeError) as exc:
        raise ValueError(f"cannot read SHA256SUMS manifest: {exc}") from exc
    entries: dict[str, str] = {}
    for line_number, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            raise ValueError(f"empty manifest line at {line_number}")
        match = re.fullmatch(r"([0-9a-fA-F]{64})[ \t]+\*?([^\r\n]+)", line)
        if not match:
            raise ValueError(f"malformed manifest line {line_number}")
        digest, filename = match.groups()
        filename = filename.strip()
        if (
            not filename
            or "/" in filename
            or "\\" in filename
            or ".." in filename
            or filename in {".", ".."}
            or not ARCHIVE_NAME_RE.fullmatch(filename)
        ):
            raise ValueError(f"unsafe archive filename in manifest line {line_number}: {filename!r}")
        if filename in entries:
            raise ValueError(f"duplicate archive filename in manifest: {filename}")
        entries[filename] = digest.lower()
    if not entries:
        raise ValueError("SHA256SUMS manifest is empty")
    return entries


def _normalized_repo(value: object) -> str:
    if not isinstance(value, str):
        return ""
    raw = value.strip().rstrip("/")
    raw = re.sub(r"^https?://github\.com/", "", raw, flags=re.I)
    return raw.removesuffix(".git").lower()


def verify_manifest(args: argparse.Namespace) -> dict[str, object]:
    sums_path = Path(args.sums_file)
    metadata_path = Path(args.metadata_file)
    if args.expected_sums_sha256:
        if not HEX_SHA256_RE.fullmatch(args.expected_sums_sha256):
            raise ValueError("--expected-sums-sha256 must be 64 hexadecimal characters")
        actual = sha256_file(sums_path)
        if not hmac.compare_digest(actual.lower(), args.expected_sums_sha256.lower()):
            raise ValueError("SHA256SUMS manifest digest does not match --expected-sums-sha256")

    sums = parse_sums(sums_path)
    try:
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"cannot read toolchain metadata JSON: {exc}") from exc
    if not isinstance(metadata, dict):
        raise ValueError("toolchain metadata must be a JSON object")

    repo_field = metadata.get("repository", metadata.get("repo"))
    if repo_field is not None and _normalized_repo(repo_field) != _normalized_repo(args.repo):
        raise ValueError(f"metadata repository does not match requested repo {args.repo!r}")
    clang_ver = metadata.get("clang_version")
    if not isinstance(clang_ver, str) or not CLANG_VER_RE.fullmatch(clang_ver):
        raise ValueError("metadata clang_version must be 1-3 decimal digits")
    if args.expected_clang_ver and clang_ver != args.expected_clang_ver:
        raise ValueError(f"metadata Clang version {clang_ver} does not match expected {args.expected_clang_ver}")
    recipe_commit = metadata.get("recipe_commit")
    if recipe_commit is not None and recipe_commit != "" and (not isinstance(recipe_commit, str) or not RECIPE_SHA_RE.fullmatch(recipe_commit)):
        raise ValueError("metadata recipe_commit must be a 40-character lowercase hexadecimal SHA")
    mingw_commit = metadata.get("mingw_commit")
    if mingw_commit is not None and mingw_commit != "" and (not isinstance(mingw_commit, str) or not RECIPE_SHA_RE.fullmatch(mingw_commit)):
        raise ValueError("metadata mingw_commit must be a 40-character lowercase hexadecimal SHA")

    archives = metadata.get("archives")
    if not isinstance(archives, dict) or set(archives) != set(sums):
        raise ValueError("metadata archives must exactly match the filenames in SHA256SUMS")
    required_archives = getattr(args, "require_archive", []) or []
    missing_required = sorted(set(required_archives) - set(archives))
    if missing_required:
        raise ValueError(f"required archive(s) missing from metadata: {', '.join(missing_required)}")
    verified: dict[str, dict[str, object]] = {}
    for filename, manifest_digest in sums.items():
        item = archives[filename]
        if not isinstance(item, dict):
            raise ValueError(f"metadata entry for {filename} must be an object")
        meta_digest = item.get("sha256")
        size = item.get("size_bytes")
        if not isinstance(meta_digest, str) or not HEX_SHA256_RE.fullmatch(meta_digest):
            raise ValueError(f"metadata entry for {filename} has an invalid sha256")
        if not hmac.compare_digest(meta_digest.lower(), manifest_digest.lower()):
            raise ValueError(f"metadata/SHA256SUMS digest mismatch for {filename}")
        if isinstance(size, bool) or not isinstance(size, int) or size <= 0:
            raise ValueError(f"metadata entry for {filename} must have positive integer size_bytes")
        verified[filename] = {"sha256": manifest_digest, "size_bytes": size}

    if args.check_glibc:
        proc = subprocess.run(["ldd", "--version"], capture_output=True, text=True, timeout=15, check=False)
        text = (proc.stdout + "\n" + proc.stderr).strip()
        match = re.search(r"(?:GLIBC\s+)?(\d+)\.(\d+)", text, re.I)
        if proc.returncode != 0 or not match:
            raise ValueError("could not determine host glibc version from ldd --version")
        version = (int(match.group(1)), int(match.group(2)))
        if version < (2, 39):
            raise ValueError(f"host glibc {version[0]}.{version[1]} is older than required 2.39")

    return {"clang_version": clang_ver, "recipe_commit": recipe_commit or "", "mingw_commit": mingw_commit or "", "archives": verified}


def _safe_member_path(raw: str) -> PurePosixPath:
    normalized = raw.replace("\\", "/")
    path = PurePosixPath(normalized)
    if not normalized or normalized.startswith("/") or re.match(r"^[A-Za-z]:", normalized) or path.is_absolute():
        raise ValueError(f"unsafe absolute archive member path: {raw!r}")
    if ".." in path.parts or "\x00" in normalized:
        raise ValueError(f"unsafe traversal archive member path: {raw!r}")
    return path


def audit_verbose_listing(lines: list[str], max_files: int) -> int:
    if not lines:
        raise ValueError("archive is empty")
    if len(lines) > max_files:
        raise ValueError(f"archive has {len(lines)} members (limit {max_files})")
    for line in lines:
        if not line:
            raise ValueError("tar verbose listing contains an empty member line")
        kind = line[0]
        if kind in {"b", "c", "p"}:
            raise ValueError(f"archive contains forbidden special file type {kind!r}")
        if kind not in {"-", "d", "l", "h"}:
            raise ValueError(f"archive contains unsupported special file type {kind!r}")
        match = TAR_VERBOSE_RE.match(line)
        if not match:
            raise ValueError(f"cannot safely parse tar member listing: {line!r}")
        name_and_target = match.group(1)
        if kind == "h":
            if " link to " not in name_and_target:
                raise ValueError(f"cannot parse hardlink target: {line!r}")
            member_name, target = name_and_target.rsplit(" link to ", 1)
            _safe_member_path(member_name)
            _safe_member_path(target)
        elif kind == "l":
            if " -> " not in name_and_target:
                raise ValueError(f"cannot parse symlink target: {line!r}")
            member_name, target = name_and_target.rsplit(" -> ", 1)
            member_path = _safe_member_path(member_name)
            target_path = PurePosixPath(target.replace("\\", "/"))
            if target_path.is_absolute() or re.match(r"^[A-Za-z]:", target):
                raise ValueError(f"archive symlink {member_name!r} has an absolute target: {target!r}")
            resolved_parts: list[str] = list(member_path.parent.parts)
            for part in target_path.parts:
                if part in {"", "."}:
                    continue
                if part == "..":
                    if not resolved_parts:
                        raise ValueError(f"archive symlink {member_name!r} escapes extraction root: {target!r}")
                    resolved_parts.pop()
                else:
                    resolved_parts.append(part)
        else:
            _safe_member_path(name_and_target)
    return len(lines)


def safe_extract(args: argparse.Namespace) -> dict[str, object]:
    archive = Path(args.archive)
    if args.max_files < 1:
        raise ValueError("--max-files must be positive")
    if args.expected_size is not None:
        if args.expected_size <= 0 or archive.stat().st_size != args.expected_size:
            raise ValueError(f"archive size mismatch for {archive}")
    if args.expected_sha256:
        if not HEX_SHA256_RE.fullmatch(args.expected_sha256):
            raise ValueError("--expected-sha256 must be 64 hexadecimal characters")
        actual = sha256_file(archive)
        if not hmac.compare_digest(actual.lower(), args.expected_sha256.lower()):
            raise ValueError(f"archive SHA-256 mismatch for {archive}")

    tar_env = os.environ.copy()
    tar_env["LC_ALL"] = "C"
    listing = subprocess.run(
        ["tar", "--quoting-style=escape", "--zstd", "-tvf", str(archive)],
        capture_output=True, text=True, timeout=300, check=False, env=tar_env,
    )
    if listing.returncode != 0:
        raise ValueError(f"tar listing failed: {listing.stderr.strip() or listing.returncode}")
    count = audit_verbose_listing(listing.stdout.splitlines(), args.max_files)

    dest = Path(args.dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    temp = dest.with_name(f"{dest.name}.extract.{os.getpid()}.tmp")
    backup = dest.with_name(f"{dest.name}.previous.{os.getpid()}.tmp")
    shutil.rmtree(temp, ignore_errors=True)
    shutil.rmtree(backup, ignore_errors=True)
    temp.mkdir(parents=True)
    try:
        extract = subprocess.run(
            ["tar", "--zstd", "--no-same-owner", "--no-same-permissions", "-xf", str(archive), "-C", str(temp)],
            capture_output=True,
            text=True,
            timeout=1800,
            check=False,
        )
        if extract.returncode != 0:
            raise ValueError(f"tar extraction failed: {extract.stderr.strip() or extract.returncode}")
        if dest.exists():
            os.replace(dest, backup)
        try:
            os.replace(temp, dest)
        except Exception:
            if backup.exists() and not dest.exists():
                os.replace(backup, dest)
            raise
        shutil.rmtree(backup, ignore_errors=True)
    finally:
        shutil.rmtree(temp, ignore_errors=True)
    return {"archive": str(archive), "destination": str(dest), "members": count, "sha256": sha256_file(archive)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    manifest = sub.add_parser("verify-manifest")
    manifest.add_argument("--sums-file", required=True)
    manifest.add_argument("--metadata-file", required=True)
    manifest.add_argument("--repo", required=True)
    manifest.add_argument("--expected-sums-sha256", default="")
    manifest.add_argument("--expected-clang-ver", default="")
    manifest.add_argument("--check-glibc", action="store_true")
    manifest.add_argument("--require-archive", action="append", default=[])
    manifest.add_argument("--json-out", type=Path)
    extract = sub.add_parser("safe-extract")
    extract.add_argument("--archive", required=True)
    extract.add_argument("--dest", required=True)
    extract.add_argument("--expected-sha256", default="")
    extract.add_argument("--expected-size", type=int)
    extract.add_argument("--max-files", type=int, default=120000)
    args = parser.parse_args(argv)
    try:
        result = verify_manifest(args) if args.command == "verify-manifest" else safe_extract(args)
        if args.command == "verify-manifest" and args.json_out:
            args.json_out.parent.mkdir(parents=True, exist_ok=True)
            args.json_out.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8", newline="\n")
        print(json.dumps({"status": "verified", **result}, sort_keys=True))
        return 0
    except (OSError, ValueError, subprocess.SubprocessError, json.JSONDecodeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

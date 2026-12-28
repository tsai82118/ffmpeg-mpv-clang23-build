#!/usr/bin/env python3
"""Create a complete lockfile for a just-pushed toolchain image."""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

import check_toolchain_updates


IMAGE_RE = re.compile(r"^ghcr\.io/[a-z0-9._/-]{1,200}$")
DIGEST_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
CLANG_MAJOR_RE = re.compile(r"^[0-9]{1,3}$")
CLANG_FULL_RE = re.compile(r"^([0-9]{1,3})\.[0-9]+\.[0-9]+$")
SHA_RE = re.compile(r"^[0-9a-f]{40}$")
RUST_TOOLCHAIN_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


def build_updated_lock(
    base: dict[str, Any],
    *,
    image_repo: str,
    image_digest: str,
    clang_version: str,
    clang_full_version: str,
    llvm_commit: str,
    rust_toolchain: str,
    recipe_commit: str = "",
    mingw_commit: str = "",
    toolchain_builder: str = "",
    repo_root: Path,
    timeout: int = 60,
) -> dict[str, Any]:
    if not IMAGE_RE.fullmatch(image_repo):
        raise ValueError("image_repo is invalid")
    if not DIGEST_RE.fullmatch(image_digest):
        raise ValueError("image_digest must be sha256:<64 lowercase hex characters>")
    if not CLANG_MAJOR_RE.fullmatch(clang_version):
        raise ValueError("clang_version must be 1-3 decimal digits")
    full_match = CLANG_FULL_RE.fullmatch(clang_full_version)
    if not full_match or full_match.group(1) != clang_version:
        raise ValueError("clang_full_version must be major.minor.patch and match clang_version")
    if not SHA_RE.fullmatch(llvm_commit):
        raise ValueError("llvm_commit must be a full lowercase 40-character SHA")
    if recipe_commit and not SHA_RE.fullmatch(recipe_commit):
        raise ValueError("recipe_commit must be a full lowercase 40-character SHA")
    if mingw_commit and not SHA_RE.fullmatch(mingw_commit):
        raise ValueError("mingw_commit must be a full lowercase 40-character SHA")
    if not recipe_commit and not mingw_commit:
        raise ValueError("either recipe_commit or mingw_commit must be a full lowercase 40-character SHA")
    if not RUST_TOOLCHAIN_RE.fullmatch(rust_toolchain):
        raise ValueError("rust_toolchain contains unsupported characters")

    tracking = check_toolchain_updates.latest_tracking_versions(timeout=timeout)
    updated = dict(base)
    updated.update({
        "image_repo": image_repo,
        "image_digest": image_digest,
        "clang_version": clang_version,
        "clang_full_version": clang_full_version,
        "llvm_commit": llvm_commit,
        "rust_toolchain": rust_toolchain,
        **tracking,
        "definition_sha256": check_toolchain_updates.definition_sha256(repo_root),
    })
    if toolchain_builder:
        updated["toolchain_builder"] = toolchain_builder
    if mingw_commit:
        updated["mingw_commit"] = mingw_commit
    if recipe_commit:
        updated["recipe_commit"] = recipe_commit
    else:
        updated.pop("recipe_commit", None)
    return updated


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lock", required=True, type=Path, help="base toolchain.lock.json")
    parser.add_argument("--out", required=True, type=Path, help="write the complete updated lockfile here")
    parser.add_argument("--repo-root", required=True, type=Path)
    parser.add_argument("--image-repo", required=True)
    parser.add_argument("--image-digest", required=True)
    parser.add_argument("--clang-version", required=True)
    parser.add_argument("--clang-full-version", required=True)
    parser.add_argument("--llvm-commit", required=True)
    parser.add_argument("--rust-toolchain", required=True)
    parser.add_argument("--recipe-commit", default="")
    parser.add_argument("--mingw-commit", default="")
    parser.add_argument("--toolchain-builder", default="")
    parser.add_argument("--summary", type=Path, help="append the exact JSON to this GitHub step summary")
    parser.add_argument("--timeout", type=int, default=60)
    args = parser.parse_args(argv)

    try:
        base = json.loads(args.lock.read_text(encoding="utf-8"))
        if not isinstance(base, dict):
            raise ValueError("base lockfile root must be a JSON object")
        updated = build_updated_lock(
            base,
            image_repo=args.image_repo,
            image_digest=args.image_digest,
            clang_version=args.clang_version,
            clang_full_version=args.clang_full_version,
            llvm_commit=args.llvm_commit,
            rust_toolchain=args.rust_toolchain,
            recipe_commit=args.recipe_commit,
            mingw_commit=args.mingw_commit,
            toolchain_builder=args.toolchain_builder,
            repo_root=args.repo_root.resolve(),
            timeout=args.timeout,
        )
        args.out.parent.mkdir(parents=True, exist_ok=True)
        serialized = json.dumps(updated, indent=2, ensure_ascii=False) + "\n"
        with args.out.open("w", encoding="utf-8", newline="\n") as fh:
            fh.write(serialized)
        if args.summary:
            with args.summary.open("a", encoding="utf-8", newline="\n") as fh:
                fh.write("## Updated toolchain.lock.json\n\nCopy this complete JSON into the repository lockfile after review.\n\n```json\n")
                fh.write(serialized)
                fh.write("```\n")
        print(f"Wrote complete toolchain lockfile: {args.out}")
        return 0
    except (OSError, json.JSONDecodeError, ValueError, check_toolchain_updates.VerificationError) as exc:
        print(f"ERROR: could not generate updated toolchain.lock.json: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""Idempotently mark selected upstream package commands for selective Full LTO."""

from __future__ import annotations

import argparse
from pathlib import Path
import re
import sys

C_ENV_PREFIX = "env FULL_LTO_PROMOTE=1 CCACHE_NAMESPACE=full-lto"
RUST_ENV_PREFIX = "env CARGO_PROFILE_RELEASE_LTO=fat CARGO_PROFILE_RELEASE_CODEGEN_UNITS=1"

PACKAGE_ALIASES = {
    "opus": ("opus",),
    "lame": ("lame",),
    "soxr": ("libsoxr", "soxr"),
    "libsoxr": ("libsoxr", "soxr"),
    "zimg": ("libzimg", "zimg"),
    "libzimg": ("libzimg", "zimg"),
    "vmaf": ("vmaf",),
    "libass": ("libass",),
    "libplacebo": ("libplacebo",),
    "fdk-aac": ("fdk-aac",),
    "fdk-xhe-aac": ("fdk-xhe-aac",),
    "libfdk-aac": ("fdk-aac",),
    "libfdk-xhe-aac": ("fdk-xhe-aac",),
    "x264": ("x264",),
    "dav1d": ("dav1d",),
    "x265": ("x265",),
    "mpv": ("mpv",),
    "kvazaar": ("kvazaar",),
    "openh264": ("openh264",),
    "liblc3": ("liblc3",),
    "libvidstab": ("vidstab", "libvidstab"),
    "vidstab": ("vidstab", "libvidstab"),
    "rubberband": ("rubberband",),
    "svtav1": ("svtav1", "svt-av1"),
    "aom": ("aom",),
    "vpx": ("libvpx", "vpx"),
    "libvpx": ("libvpx", "vpx"),
    "vvenc": ("vvenc",),
    "vvdec": ("vvdec",),
    "libjxl": ("libjxl",),
    "xeve": ("xeve",),
    "xevd": ("xevd",),
    "openapv": ("openapv",),
    "svtjpegxs": ("svtjpegxs",),
    "whisper": ("whisper",),
    "libwebp": ("libwebp",),
    "openjpeg": ("openjpeg",),
    "lcms2": ("lcms2",),
    "freetype2": ("freetype2", "freetype"),
    "freetype": ("freetype2", "freetype"),
    "harfbuzz": ("harfbuzz",),
    "ffmpeg": ("ffmpeg",),
    "libdovi": ("libdovi",),
    "rav1e": ("rav1e",),
    "librsvg": ("librsvg",),
    "mpeghdec": ("mpeghdec",),
}
GPL_FORBIDDEN = {"fdk-aac", "fdk-xhe-aac", "libfdk-aac", "libfdk-xhe-aac", "mpeghdec"}
RE_CMD_TARGET = re.compile(
    r"((?:CONFIGURE_COMMAND|BUILD_COMMAND|INSTALL_COMMAND|COMMAND|CI_INSTALL_LOCK_HELD=1)[ \t]+)"
    r"(?:env CI_(?:THINLTO_TARGET=(?:ffmpeg|mpv)|CONFIGURE_TARGET=[a-z0-9.+-]+|PROFILE_PACKAGE=[a-z0-9.+-]+)[ \t]+)?"
    r"(?!env\b|\"\"|''|\$\{CMAKE_COMMAND\}[ \t]+-E[ \t]+(?:echo|touch|make_directory|remove|copy|create_symlink|rename))"
    r"(\$\{EXEC\}|\$\{MAKE\}|\$\{NINJA\}|ninja\b|make\b|cmake\b|meson\b|cargo(?:-cbuild|-cinstall)?\b|python3\b)"
)
PREFIXES = (C_ENV_PREFIX, RUST_ENV_PREFIX)


def parse_csv(raw: str) -> list[str]:
    return [item.strip().lower() for item in raw.split(",") if item.strip()]


def resolve_stems(names: list[str], license_mode: str) -> set[str]:
    stems: set[str] = set()
    for name in names:
        if license_mode == "gpl" and name in GPL_FORBIDDEN:
            continue
        if name not in PACKAGE_ALIASES:
            raise ValueError(f"unknown Full LTO package alias: {name}")
        stems.update(PACKAGE_ALIASES[name])
    return stems


def strip_markers(text: str) -> str:
    result = text
    for prefix in PREFIXES:
        result = result.replace(prefix + " ", "")
    return result


def mark_commands(text: str, prefix: str) -> str:
    lines = text.splitlines(keepends=True)
    out: list[str] = []
    for line in lines:
        match = RE_CMD_TARGET.search(line)
        if not match:
            out.append(line)
            continue
        insert_at = match.start(2)
        out.append(line[:insert_at] + prefix + " " + line[insert_at:])
    return "".join(out)


def patch_packages(repo: Path, license_mode: str, c_pkgs: list[str], rust_pkgs: list[str], reset_only: bool) -> int:
    packages_dir = repo / "packages"
    if not packages_dir.is_dir():
        raise FileNotFoundError(f"Package directory not found: {packages_dir}")
    c_stems = set() if reset_only else resolve_stems(c_pkgs, license_mode)
    rust_stems = set() if reset_only else resolve_stems(rust_pkgs, license_mode)
    changed = 0
    for path in sorted(packages_dir.glob("*.cmake")):
        original_bytes = path.read_bytes()
        original = original_bytes.decode("utf-8")
        text = strip_markers(original)
        if path.stem in c_stems:
            text = mark_commands(text, C_ENV_PREFIX)
        if path.stem in rust_stems:
            text = mark_commands(text, RUST_ENV_PREFIX)
        if text != original:
            path.write_bytes(text.encode("utf-8"))
            changed += 1
    return changed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", required=True, type=Path, help="mpv-winbuild-cmake checkout")
    parser.add_argument("--license", choices=["gpl", "nonfree"], default="gpl")
    parser.add_argument("--c-pkgs", default="", help="Comma-separated C/C++ recipe aliases")
    parser.add_argument("--rust-pkgs", default="", help="Comma-separated Rust recipe aliases")
    parser.add_argument("--reset-only", action="store_true", help="Remove Full LTO command markers")
    args = parser.parse_args(argv)
    try:
        changed = patch_packages(args.repo, args.license, parse_csv(args.c_pkgs), parse_csv(args.rust_pkgs), args.reset_only)
    except (OSError, UnicodeError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    print(f"[full-lto] {'reset' if args.reset_only else 'applied'} selected recipe markers in {changed} file(s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

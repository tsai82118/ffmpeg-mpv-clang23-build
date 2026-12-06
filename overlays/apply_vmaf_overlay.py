#!/usr/bin/env python3
"""Idempotent overlay that adds Netflix libvmaf (with built-in models) and x264 8+10-bit to mpv-winbuild-cmake."""

from __future__ import annotations

import argparse
from pathlib import Path
import re
import sys

VMAF_CMAKE = r"""ExternalProject_Add(vmaf
    GIT_REPOSITORY https://github.com/Netflix/vmaf.git
    SOURCE_DIR ${SOURCE_LOCATION}
    GIT_CLONE_FLAGS "--filter=tree:0"
    UPDATE_COMMAND ""
    CONFIGURE_COMMAND ${EXEC} CONF=1 meson setup <BINARY_DIR> <SOURCE_DIR>/libvmaf
        --prefix=${MINGW_INSTALL_PREFIX}
        --libdir=${MINGW_INSTALL_PREFIX}/lib
        --cross-file=${MESON_CROSS}
        --buildtype=release
        --default-library=static
        -Denable_tests=false
        -Denable_docs=false
        -Denable_float=true
        -Denable_avx512=true
        -Dbuilt_in_models=true
    BUILD_COMMAND ${EXEC} ninja -C <BINARY_DIR>
    INSTALL_COMMAND ${EXEC} ninja -C <BINARY_DIR> install
            COMMAND bash -c "pc='${MINGW_INSTALL_PREFIX}/lib/pkgconfig/libvmaf.pc'; if [ -f \"$pc\" ]; then grep -q '^Libs.private:' \"$pc\" || { echo '' >> \"$pc\" && echo 'Libs.private:' >> \"$pc\"; }; grep -qE -- '-(lc[+][+]|lstdc[+][+])' \"$pc\" || sed -i 's|^Libs.private:|Libs.private: -lc++ |' \"$pc\"; grep -qF -- '-lpthread' \"$pc\" || sed -i 's|^Libs.private:|Libs.private: -lpthread |' \"$pc\"; grep -qEw -- '-lm' \"$pc\" || sed -i 's|^Libs.private:|Libs.private: -lm |' \"$pc\"; fi"
    LOG_DOWNLOAD 1 LOG_UPDATE 1 LOG_CONFIGURE 1 LOG_BUILD 1 LOG_INSTALL 1
)

force_rebuild_git(vmaf)
force_meson_configure(vmaf)
cleanup(vmaf install)
"""


def write_text_lf(path: Path, content: str) -> None:
    normalized = content.replace("\r\n", "\n").replace("\r", "\n")
    if path.exists() and path.read_text(encoding="utf-8") == normalized:
        return
    path.write_text(normalized, encoding="utf-8", newline="\n")


def patch_packages_cmakelists(path: Path, include_vmaf: bool) -> None:
    text = path.read_text(encoding="utf-8").replace("\r\n", "\n")
    anchor = "    ffmpeg\n"
    if anchor not in text:
        raise RuntimeError(f"Anchor {anchor!r} not found in {path}")

    lines = [ln for ln in text.splitlines(keepends=True) if ln.strip() != "vmaf"]
    cleaned = "".join(lines)
    updated = cleaned.replace(anchor, f"    vmaf\n{anchor}", 1) if include_vmaf else cleaned
    write_text_lf(path, updated)


def patch_ffmpeg_cmake(path: Path, include_vmaf: bool) -> None:
    text = path.read_text(encoding="utf-8").replace("\r\n", "\n")

    dep_match = re.search(
        r"(ExternalProject_Add\(ffmpeg\s*\n\s*DEPENDS\n)(.*?)(\n\s*GIT_REPOSITORY\b)",
        text,
        re.S,
    )
    if not dep_match:
        raise RuntimeError(f"Could not locate DEPENDS block in {path}")

    existing_deps = [
        ln for ln in dep_match.group(2).splitlines()
        if ln.strip() and ln.strip() != "vmaf"
    ]
    if include_vmaf:
        existing_deps.append("        vmaf")
    text = text[:dep_match.start(2)] + "\n".join(existing_deps) + text[dep_match.end(2):]

    filtered_lines = [
        ln for ln in text.splitlines(keepends=True)
        if ln.strip() != "--enable-libvmaf"
    ]
    text = "".join(filtered_lines)

    if include_vmaf:
        build_anchor = "    BUILD_COMMAND ${MAKE}\n"
        if build_anchor not in text:
            raise RuntimeError(f"Expected BUILD_COMMAND anchor not found in {path}")
        text = text.replace(build_anchor, "        --enable-libvmaf\n" + build_anchor, 1)

    write_text_lf(path, text)


def patch_x264_cmake(path: Path) -> str:
    if not path.is_file():
        raise RuntimeError(f"Expected x264 recipe not found: {path}")
    text = path.read_text(encoding="utf-8").replace("\r\n", "\n")

    if re.search(r"(?:--bit-depth=all\b|--bit-depth\s+all\b)", text):
        return "already-all"

    bd_pattern = re.compile(r"--bit-depth(?:=|\s+)(?:8|10)\b")
    if bd_pattern.search(text):
        updated = bd_pattern.sub("--bit-depth=all", text, count=1)
        write_text_lf(path, updated)
        return "upgraded-to-all"

    static_match = re.search(r"^([ \t]*)(--enable-static\s*\n)", text, flags=re.M)
    if static_match:
        indent = static_match.group(1)
        pos = static_match.end()
        updated = text[:pos] + f"{indent}--bit-depth=all\n" + text[pos:]
        write_text_lf(path, updated)
        return "inserted-after-static"

    build_match = re.search(r"^([ \t]*BUILD_COMMAND\b)", text, flags=re.M)
    if build_match:
        pos = build_match.start()
        updated = text[:pos] + "        --bit-depth=all\n" + text[pos:]
        write_text_lf(path, updated)
        return "inserted-before-build"

    raise RuntimeError(f"Could not find injection point for --bit-depth=all in {path}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Add libvmaf (built-in models) and x264 --bit-depth=all to mpv-winbuild-cmake.")
    parser.add_argument("--repo", required=True, type=Path, help="Path to mpv-winbuild-cmake clone")
    parser.add_argument("--no-vmaf", action="store_true", help="Remove libvmaf recipe/flags while keeping x264 --bit-depth=all")
    args = parser.parse_args()

    packages_dir = args.repo / "packages"
    if not packages_dir.is_dir():
        print(f"ERROR: {packages_dir} does not exist.", file=sys.stderr)
        return 1

    include_vmaf = not args.no_vmaf
    vmaf_cmake = packages_dir / "vmaf.cmake"
    if include_vmaf:
        write_text_lf(vmaf_cmake, VMAF_CMAKE)
    elif vmaf_cmake.exists():
        vmaf_cmake.unlink()

    patch_packages_cmakelists(packages_dir / "CMakeLists.txt", include_vmaf)
    patch_ffmpeg_cmake(packages_dir / "ffmpeg.cmake", include_vmaf)
    x264_status = patch_x264_cmake(packages_dir / "x264.cmake")

    print(f"[vmaf-overlay] libvmaf={'enabled (built_in_models=true)' if include_vmaf else 'disabled'}, x264_bit_depth={x264_status}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

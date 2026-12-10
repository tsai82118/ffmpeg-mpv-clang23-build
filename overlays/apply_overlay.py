#!/usr/bin/env python3
"""Idempotent overlay that adds non-free + standalone suite recipes to shinchiro/mpv-winbuild-cmake."""

from __future__ import annotations

import argparse
from pathlib import Path
import re
import sys

FFMPEG_REF_RE = re.compile(r"\A[A-Za-z0-9._/-]{1,128}\Z")


def validate_ffmpeg_ref(ref: str) -> str:
    """Strictly validate an FFmpeg git ref/commit against unsafe characters or leading option flags."""
    if (
        not isinstance(ref, str)
        or not ref
        or "\n" in ref
        or "\r" in ref
        or not FFMPEG_REF_RE.fullmatch(ref)
        or ref.startswith(("-", "/", "."))
        or ref.endswith(("/", "."))
        or ".." in ref
        or "//" in ref
        or "@{" in ref
        or ".lock" in ref
    ):
        raise ValueError(f"Invalid ffmpeg_ref: {ref!r}")
    return ref

FDK_AAC_CMAKE = """\
ExternalProject_Add(fdk-aac
    GIT_REPOSITORY https://github.com/mstorsjo/fdk-aac.git
    SOURCE_DIR ${SOURCE_LOCATION}
    GIT_CLONE_FLAGS "--filter=tree:0"
    UPDATE_COMMAND ""
    CONFIGURE_COMMAND ${EXEC} CONF=1 cmake -H<SOURCE_DIR> -B<BINARY_DIR>
        -G Ninja
        -DCMAKE_BUILD_TYPE=Release
        -DCMAKE_TOOLCHAIN_FILE=${TOOLCHAIN_FILE}
        -DCMAKE_INSTALL_PREFIX=${MINGW_INSTALL_PREFIX}
        -DCMAKE_FIND_ROOT_PATH=${MINGW_INSTALL_PREFIX}
        -DBUILD_SHARED_LIBS=OFF
        -DBUILD_PROGRAMS=OFF
    BUILD_COMMAND ${EXEC} ninja -C <BINARY_DIR>
    INSTALL_COMMAND ${EXEC} ninja -C <BINARY_DIR> install
    LOG_DOWNLOAD 1 LOG_UPDATE 1 LOG_CONFIGURE 1 LOG_BUILD 1 LOG_INSTALL 1
)

force_rebuild_git(fdk-aac)
cleanup(fdk-aac install)
"""

OPENH264_CMAKE = """\
ExternalProject_Add(openh264
    GIT_REPOSITORY https://github.com/cisco/openh264.git
    SOURCE_DIR ${SOURCE_LOCATION}
    GIT_CLONE_FLAGS "--filter=tree:0"
    UPDATE_COMMAND ""
    CONFIGURE_COMMAND ${EXEC} CONF=1 meson setup <BINARY_DIR> <SOURCE_DIR>
        --prefix=${MINGW_INSTALL_PREFIX}
        --libdir=${MINGW_INSTALL_PREFIX}/lib
        --cross-file=${MESON_CROSS}
        --buildtype=release
        --default-library=static
        -Dtests=disabled
    BUILD_COMMAND ${EXEC} ninja -C <BINARY_DIR>
    INSTALL_COMMAND ${EXEC} ninja -C <BINARY_DIR> install
    LOG_DOWNLOAD 1 LOG_UPDATE 1 LOG_CONFIGURE 1 LOG_BUILD 1 LOG_INSTALL 1
)

force_rebuild_git(openh264)
force_meson_configure(openh264)
cleanup(openh264 install)
"""

VVENC_CMAKE = """\
ExternalProject_Add(vvenc
    GIT_REPOSITORY https://github.com/fraunhoferhhi/vvenc.git
    SOURCE_DIR ${SOURCE_LOCATION}
    GIT_CLONE_FLAGS "--filter=tree:0"
    UPDATE_COMMAND ""
    CONFIGURE_COMMAND ${EXEC} CONF=1 cmake -H<SOURCE_DIR> -B<BINARY_DIR>
        -G Ninja
        -DCMAKE_BUILD_TYPE=Release
        -DCMAKE_TOOLCHAIN_FILE=${TOOLCHAIN_FILE}
        -DCMAKE_INSTALL_PREFIX=${MINGW_INSTALL_PREFIX}
        -DCMAKE_FIND_ROOT_PATH=${MINGW_INSTALL_PREFIX}
        -DBUILD_SHARED_LIBS=OFF
        -DVVENC_ENABLE_LINK_TIME_OPT=OFF
        -DVVENC_ENABLE_WERROR=OFF
        -DVVENC_INSTALL_FULLFEATURE_APP=OFF
        -DVVENC_ENABLE_BUILD_TYPE_POSTFIX=OFF
    BUILD_COMMAND ${EXEC} ninja -C <BINARY_DIR>
    INSTALL_COMMAND ${EXEC} ninja -C <BINARY_DIR> install
    LOG_DOWNLOAD 1 LOG_UPDATE 1 LOG_CONFIGURE 1 LOG_BUILD 1 LOG_INSTALL 1
)

force_rebuild_git(vvenc)
cleanup(vvenc install)
"""

VVDEC_CMAKE = """\
ExternalProject_Add(vvdec
    GIT_REPOSITORY https://github.com/fraunhoferhhi/vvdec.git
    SOURCE_DIR ${SOURCE_LOCATION}
    GIT_CLONE_FLAGS "--filter=tree:0"
    UPDATE_COMMAND ""
    CONFIGURE_COMMAND ${EXEC} CONF=1 cmake -H<SOURCE_DIR> -B<BINARY_DIR>
        -G Ninja
        -DCMAKE_BUILD_TYPE=Release
        -DCMAKE_TOOLCHAIN_FILE=${TOOLCHAIN_FILE}
        -DCMAKE_INSTALL_PREFIX=${MINGW_INSTALL_PREFIX}
        -DCMAKE_FIND_ROOT_PATH=${MINGW_INSTALL_PREFIX}
        -DBUILD_SHARED_LIBS=OFF
        -DVVDEC_ENABLE_LINK_TIME_OPT=OFF
        -DVVDEC_ENABLE_WERROR=OFF
        -DVVDEC_INSTALL_VVDECAPP=OFF
        -DVVDEC_ENABLE_BUILD_TYPE_POSTFIX=OFF
    BUILD_COMMAND ${EXEC} ninja -C <BINARY_DIR>
    INSTALL_COMMAND ${EXEC} ninja -C <BINARY_DIR> install
    LOG_DOWNLOAD 1 LOG_UPDATE 1 LOG_CONFIGURE 1 LOG_BUILD 1 LOG_INSTALL 1
)

force_rebuild_git(vvdec)
cleanup(vvdec install)
"""

MPEGHDEC_CMAKE = """\
ExternalProject_Add(mpeghdec
    GIT_REPOSITORY https://github.com/Fraunhofer-IIS/mpeghdec.git
    SOURCE_DIR ${SOURCE_LOCATION}
    GIT_CLONE_FLAGS "--filter=tree:0"
    UPDATE_COMMAND ""
    CONFIGURE_COMMAND ${EXEC} CONF=1 cmake -H<SOURCE_DIR> -B<BINARY_DIR>
        -G Ninja
        -DCMAKE_BUILD_TYPE=Release
        -DCMAKE_TOOLCHAIN_FILE=${TOOLCHAIN_FILE}
        -DCMAKE_INSTALL_PREFIX=${MINGW_INSTALL_PREFIX}
        -DCMAKE_FIND_ROOT_PATH=${MINGW_INSTALL_PREFIX}
        -DBUILD_SHARED_LIBS=OFF
        -DUSE_PKGCONFIG_DEPS=OFF
        -Dmpeghdec_BUILD_BINARIES=OFF
        -Dmpeghdec_SYMBOL_PREFIX=ON
    BUILD_COMMAND ${EXEC} ninja -C <BINARY_DIR>
    INSTALL_COMMAND ${EXEC} ninja -C <BINARY_DIR> install
            COMMAND bash -c "for pc in '${MINGW_INSTALL_PREFIX}/lib/pkgconfig/'*mpeghdec*.pc; do [ -f \\"$pc\\" ] && grep -q 'MPEGHDEC_STATIC' \\"$pc\\" || { [ -f \\"$pc\\" ] && sed -i 's|^Cflags:|Cflags: -DMPEGHDEC_STATIC |' \\"$pc\\"; }; done"
    LOG_DOWNLOAD 1 LOG_UPDATE 1 LOG_CONFIGURE 1 LOG_BUILD 1 LOG_INSTALL 1
)

force_rebuild_git(mpeghdec)
cleanup(mpeghdec install)
"""


def write_text_lf(path: Path, content: str) -> None:
    normalized = content.replace("\r\n", "\n")
    if path.exists() and path.read_text(encoding="utf-8") == normalized:
        return
    path.write_text(normalized, encoding="utf-8", newline="\n")


def patch_packages_cmakelists(
    path: Path,
    include_fdk_aac: bool,
    include_vvc: bool,
    include_mpeghdec: bool,
) -> None:
    text = path.read_text(encoding="utf-8").replace("\r\n", "\n")
    wanted = ["openh264"]
    if include_fdk_aac:
        wanted.insert(0, "fdk-aac")
    if include_vvc:
        wanted.extend(["vvenc", "vvdec"])
    if include_mpeghdec:
        wanted.append("mpeghdec")

    anchor = "    ffmpeg\n"
    if anchor not in text:
        raise RuntimeError(f"Anchor {anchor!r} not found in {path}")

    # Remove previously injected overlay entries first so toggles stay idempotent
    all_overlay = {"fdk-aac", "openh264", "vvenc", "vvdec", "mpeghdec"}
    lines = [ln for ln in text.splitlines(keepends=True) if ln.strip() not in all_overlay]
    cleaned = "".join(lines)
    insert_block = "".join(f"    {pkg}\n" for pkg in wanted)
    updated = cleaned.replace(anchor, insert_block + anchor, 1)
    write_text_lf(path, updated)


def patch_ffmpeg_cmake(
    path: Path,
    ffmpeg_ref: str,
    include_fdk_aac: bool,
    include_vvc: bool,
    include_mpeghdec: bool,
    ffmpeg_commit: str = "",
) -> None:
    validate_ffmpeg_ref(ffmpeg_ref)
    if ffmpeg_commit and not re.fullmatch(r"[0-9a-f]{40}", ffmpeg_commit):
        raise ValueError("--ffmpeg-commit must be a full 40-character lowercase SHA")
    text = path.read_text(encoding="utf-8").replace("\r\n", "\n")

    if "    GIT_REPOSITORY https://github.com/FFmpeg/FFmpeg.git\n" not in text:
        raise RuntimeError(f"Expected GIT_REPOSITORY anchor not found in {path}")

    # 1. Replace DEPENDS block cleanly with overlay additions
    dep_match = re.search(r"(ExternalProject_Add\(ffmpeg\s*\n\s*DEPENDS\n)(.*?)(\n\s*GIT_REPOSITORY\b)", text, re.S)
    if not dep_match:
        raise RuntimeError(f"Could not locate DEPENDS block in {path}")

    extra_deps = []
    if include_fdk_aac:
        extra_deps.append("fdk-aac")
    extra_deps.extend(["openh264", "xvidcore", "game-music-emu", "libsdl2"])
    if include_vvc:
        extra_deps.extend(["vvenc", "vvdec"])
    if include_mpeghdec:
        extra_deps.append("mpeghdec")

    all_managed = {"fdk-aac", "openh264", "xvidcore", "game-music-emu", "libsdl2", "vvenc", "vvdec", "mpeghdec"}
    existing_deps = [
        ln for ln in dep_match.group(2).splitlines()
        if ln.strip() and ln.strip() not in all_managed
    ]
    merged_deps = existing_deps + [f"        {d}" for d in extra_deps]
    text = text[:dep_match.start(2)] + "\n".join(merged_deps) + text[dep_match.end(2):]

    # 2. Pin the source ref. A full commit must not use a shallow branch checkout.
    git_target = ffmpeg_commit if ffmpeg_commit else ("" if ffmpeg_ref == "master" else ffmpeg_ref)
    text = re.sub(r"^[ \t]*GIT_TAG\s+[^\n]+\n", "", text, flags=re.M)
    if ffmpeg_commit:
        text = re.sub(r"^[ \t]*GIT_SHALLOW\s+[^\n]+\n", "", text, flags=re.M)
    repo_line = "    GIT_REPOSITORY https://github.com/FFmpeg/FFmpeg.git\n"
    if git_target:
        text = text.replace(repo_line, f"{repo_line}    GIT_TAG {git_target}\n", 1)
    if ffmpeg_commit:
        block_match = re.search(r"(ExternalProject_Add\(ffmpeg\s*\n)([\s\S]*?)(\n\))", text)
        if not block_match:
            raise RuntimeError(f"Could not locate ExternalProject_Add(ffmpeg) block in {path}")
        block = block_match.group(0)
        if re.search(r"^[ \t]*UPDATE_COMMAND\b", block, re.M):
            block = re.sub(r"^[ \t]*UPDATE_COMMAND\s+[^\n]*", '    UPDATE_COMMAND ""', block, count=1, flags=re.M)
        else:
            block = block[:-2] + '\n    UPDATE_COMMAND ""\n)'
        text = text[:block_match.start()] + block + text[block_match.end():]

    # 3. Re-enable ffprobe + ffplay and inject overlay flags
    text = re.sub(r"^\s*--disable-ffplay\s*\n", "", text, flags=re.M)
    text = re.sub(r"^\s*--disable-ffprobe\s*\n", "", text, flags=re.M)

    # Remove previously injected overlay flags (and quoted ldflags from compat) for idempotency
    overlay_flags = {
        "--enable-nonfree",
        "--enable-libfdk-aac",
        "--enable-libopenh264",
        "--enable-libxvid",
        "--enable-libgme",
        "--enable-sdl2",
        "--enable-libvvenc",
        "--enable-libvvdec",
        "--enable-libmpeghdec",
        "--extra-ldflags='-static -static-libgcc -static-libstdc++'",
        '"--extra-ldflags=\'-static -static-libgcc -static-libstdc++\'"',
    }
    filtered_lines = [
        ln for ln in text.splitlines(keepends=True)
        if ln.strip() not in overlay_flags
    ]
    text = "".join(filtered_lines)

    build_anchor = "    BUILD_COMMAND ${MAKE}\n"
    if build_anchor not in text:
        raise RuntimeError(f"Expected BUILD_COMMAND anchor not found in {path}")

    inject_flags = []
    if include_fdk_aac:
        inject_flags.extend(["        --enable-nonfree", "        --enable-libfdk-aac"])
    inject_flags.extend([
        "        --enable-libopenh264",
        "        --enable-libxvid",
        "        --enable-libgme",
        "        --enable-sdl2",
    ])
    if include_vvc:
        inject_flags.extend(["        --enable-libvvenc", "        --enable-libvvdec"])
    if include_mpeghdec:
        inject_flags.append("        --enable-libmpeghdec")
    inject_flags.append("        --extra-ldflags='-static -static-libgcc -static-libstdc++'")

    text = text.replace(build_anchor, "\n".join(inject_flags) + "\n" + build_anchor, 1)
    write_text_lf(path, text)


def patch_mpv_cmake(path: Path) -> None:
    text = path.read_text(encoding="utf-8").replace("\r\n", "\n")
    if "-Dpdf-build=enabled" in text:
        text = text.replace("-Dpdf-build=enabled", "-Dpdf-build=disabled")
    elif "-Dpdf-build=disabled" not in text:
        raise RuntimeError(f"Expected -Dpdf-build option not found in {path}")

    # Remove manual.pdf copy step since PDF build is disabled
    text = re.sub(r"^\s*COMMAND\s+\$\{CMAKE_COMMAND\}\s+-E\s+copy\s+<BINARY_DIR>/mpv\.pdf[^\n]*\n", "", text, flags=re.M)
    write_text_lf(path, text)


def patch_x265_cmake(path: Path, enable_12bit: bool) -> None:
    text = path.read_text(encoding="utf-8").replace("\r\n", "\n")
    if enable_12bit:
        if 'set(ffmpeg_x265 "x265-8+10bit")' in text:
            text = text.replace('set(ffmpeg_x265 "x265-8+10bit")', 'set(ffmpeg_x265 "x265-8+10+12bit")', 1)
        elif 'set(ffmpeg_x265 "x265-8+10+12bit")' not in text:
            raise RuntimeError(f"Expected ffmpeg_x265 line not found in {path}")
    else:
        text = text.replace('set(ffmpeg_x265 "x265-8+10+12bit")', 'set(ffmpeg_x265 "x265-8+10bit")', 1)
    write_text_lf(path, text)


def main() -> int:
    parser = argparse.ArgumentParser(description="Patch shinchiro/mpv-winbuild-cmake with standalone + optional non-free codec suite.")
    parser.add_argument("--repo", required=True, type=Path, help="Path to mpv-winbuild-cmake clone")
    parser.add_argument("--license", choices=["gpl", "nonfree"], default="gpl", help="License mode: gpl (redistributable) or nonfree (includes fdk-aac/mpeghdec)")
    parser.add_argument("--ffmpeg-ref", default="master", help="FFmpeg git branch, tag, or commit (default: master)")
    parser.add_argument("--ffmpeg-commit", default="", help="Pin FFmpeg to a resolved full 40-character commit SHA")
    parser.add_argument("--x265-12bit", action="store_true", help="Enable x265 8+10+12-bit multilib")
    parser.add_argument("--no-vvc", action="store_true", help="Omit vvenc/vvdec (H.266/VVC)")
    parser.add_argument("--no-mpeghdec", action="store_true", help="Omit Fraunhofer mpeghdec")
    args = parser.parse_args()
    try:
        validate_ffmpeg_ref(args.ffmpeg_ref)
        if args.ffmpeg_commit and not re.fullmatch(r"[0-9a-f]{40}", args.ffmpeg_commit):
            raise ValueError("--ffmpeg-commit must be a full 40-character lowercase SHA")
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    packages_dir = args.repo / "packages"
    if not packages_dir.is_dir():
        print(f"ERROR: {packages_dir} does not exist.", file=sys.stderr)
        return 1

    include_fdk_aac = args.license == "nonfree"
    include_vvc = not args.no_vvc
    include_mpeghdec = (args.license == "nonfree") and (not args.no_mpeghdec)

    fdk_cmake = packages_dir / "fdk-aac.cmake"
    if include_fdk_aac:
        write_text_lf(fdk_cmake, FDK_AAC_CMAKE)
    elif fdk_cmake.exists():
        fdk_cmake.unlink()

    write_text_lf(packages_dir / "openh264.cmake", OPENH264_CMAKE)

    for cname, enabled, body in (
        ("vvenc.cmake", include_vvc, VVENC_CMAKE),
        ("vvdec.cmake", include_vvc, VVDEC_CMAKE),
        ("mpeghdec.cmake", include_mpeghdec, MPEGHDEC_CMAKE),
    ):
        cp = packages_dir / cname
        if enabled:
            write_text_lf(cp, body)
        elif cp.exists():
            cp.unlink()

    patch_packages_cmakelists(packages_dir / "CMakeLists.txt", include_fdk_aac, include_vvc, include_mpeghdec)
    patch_ffmpeg_cmake(
        packages_dir / "ffmpeg.cmake", args.ffmpeg_ref, include_fdk_aac, include_vvc, include_mpeghdec,
        ffmpeg_commit=args.ffmpeg_commit,
    )
    patch_mpv_cmake(packages_dir / "mpv.cmake")
    patch_x265_cmake(packages_dir / "x265.cmake", args.x265_12bit)

    print(
        f"Overlay applied cleanly: license={args.license}, ffmpeg_ref={args.ffmpeg_ref}, ffmpeg_commit={args.ffmpeg_commit or '(ref)'}, "
        f"x265_12bit={args.x265_12bit}, vvc={include_vvc}, fdk_aac={include_fdk_aac}, mpeghdec={include_mpeghdec}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

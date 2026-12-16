#!/usr/bin/env python3
"""Idempotent overlay that adds non-free + standalone suite recipes to shinchiro/mpv-winbuild-cmake."""

from __future__ import annotations

import argparse
from pathlib import Path
import re
import sys

FFMPEG_REF_RE = re.compile(r"\A[A-Za-z0-9._/-]{1,128}\Z")

OVERLAY_SCRIPT = Path(__file__).resolve().as_posix()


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


def _find_matching_paren(text: str, open_index: int) -> int:
    depth = 0
    in_single = False
    in_double = False
    i = open_index
    while i < len(text):
        ch = text[i]
        if in_double:
            if ch == "\\":
                i += 2
                continue
            if ch == '"':
                in_double = False
        elif in_single:
            if ch == "'":
                in_single = False
        elif ch == '"':
            in_double = True
        elif ch == "'":
            in_single = True
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return -1


def patch_mpv_com_cfg(mpv_src_dir: Path) -> None:
    """Force-include libmingwex's _load_config_used in mpv.com so LLD emits a Load Config CFG table.

    mpv.com links with -nostartfiles -nodefaultlibs, so nothing references
    _load_config_used (defined in libmingwex.a:lib64_libmingwex_a-loadcfg.o) and
    LLD drops the Load Config despite --guard-cf. See verify_build.py CFG gates.
    """
    path = mpv_src_dir / "meson.build"
    if not path.is_file():
        raise RuntimeError(f"mpv meson.build not found: {path}")
    text = path.read_text(encoding="utf-8").replace("\r\n", "\n")

    suffix_match = re.search(r"name_suffix\s*:\s*['\"]com['\"]", text)
    if not suffix_match:
        raise RuntimeError(f"mpv.com target (name_suffix 'com') not found in {path}")
    exec_start = text.rfind("executable(", 0, suffix_match.start())
    if exec_start < 0:
        raise RuntimeError(f"mpv.com executable() target not found in {path}")
    open_index = exec_start + len("executable")
    block_end = _find_matching_paren(text, open_index)
    if block_end < 0:
        raise RuntimeError(f"Unterminated mpv.com executable() target in {path}")
    block = text[exec_start : block_end + 1]

    if "-Wl,-u,_load_config_used" in block:
        return

    link_match = re.search(r"link_args\s*:\s*\[([^\]]*)\]", block, flags=re.S)
    if not link_match:
        raise RuntimeError(f"mpv.com link_args not found in {path}")
    list_inner = link_match.group(1)
    token = re.search(r"(['\"])-nodefaultlibs\1", list_inner)
    if not token:
        raise RuntimeError(f"'-nodefaultlibs' not found in mpv.com link_args in {path}")
    quote = token.group(1)
    insertion = f"{token.group(0)}, {quote}-Wl,-u,_load_config_used{quote}, {quote}-lmingwex{quote}"
    new_inner = list_inner[: token.start()] + insertion + list_inner[token.end() :]
    new_block = block[: link_match.start(1)] + new_inner + block[link_match.end(1) :]
    write_text_lf(path, text[:exec_start] + new_block + text[block_end + 1 :])


def patch_mpv_cmake(path: Path) -> None:
    text = path.read_text(encoding="utf-8").replace("\r\n", "\n")
    if "-Dpdf-build=enabled" in text:
        text = text.replace("-Dpdf-build=enabled", "-Dpdf-build=disabled")
    elif "-Dpdf-build=disabled" not in text:
        raise RuntimeError(f"Expected -Dpdf-build option not found in {path}")

    # Limit concurrent heavy LTO link jobs inside Meson's ninja sub-build on 16 GiB CI runners.
    if "-Dbackend_max_links=" not in text:
        new_text, count = re.subn(
            r"^([ \t]*)-Dpdf-build=disabled([ \t]*)$",
            r"\1-Dpdf-build=disabled\2\n\1-Dbackend_max_links=1",
            text,
            count=1,
            flags=re.M,
        )
        if count == 0:
            new_text = text.replace("-Dpdf-build=disabled", "-Dpdf-build=disabled -Dbackend_max_links=1", 1)
        text = new_text

    # Remove manual.pdf copy step since PDF build is disabled
    text = re.sub(r"^\s*COMMAND\s+\$\{CMAKE_COMMAND\}\s+-E\s+copy\s+<BINARY_DIR>/mpv\.pdf[^\n]*\n", "", text, flags=re.M)

    # Wire the mpv.com Load Config CFG fix into the PATCH step (all upstream layouts, idempotent).
    if "--patch-mpv-com-cfg" not in text:
        overlay_cmd = f"python3 {OVERLAY_SCRIPT} --patch-mpv-com-cfg <SOURCE_DIR>"
        empty_patch_re = re.compile(r"^([ \t]*)PATCH_COMMAND[ \t]+(\"\"|'')[ \t]*$", flags=re.M)
        if empty_patch_re.search(text):
            text = empty_patch_re.sub(lambda m: f"{m.group(1)}PATCH_COMMAND {overlay_cmd}", text, count=1)
        elif re.search(r"^[ \t]*PATCH_COMMAND\b", text, flags=re.M):
            lines = text.splitlines(keepends=True)
            patch_idx = next(i for i, ln in enumerate(lines) if re.match(r"^[ \t]*PATCH_COMMAND\b", ln))
            patch_indent = re.match(r"^([ \t]*)PATCH_COMMAND\b", lines[patch_idx]).group(1)  # type: ignore[union-attr]
            property_re = re.compile(
                r"^[ \t]*(?:PREFIX|TMP_DIR|STAMP_DIR|LOG_DIR|DOWNLOAD_DIR|SOURCE_DIR|BINARY_DIR|INSTALL_DIR|"
                r"DOWNLOAD_COMMAND|URL|URL_HASH|DOWNLOAD_NAME|DOWNLOAD_NO_EXTRACT|"
                r"GIT_REPOSITORY|GIT_TAG|GIT_RESET|GIT_SUBMODULES|GIT_SHALLOW|GIT_PROGRESS|GIT_CONFIG|GIT_CLONE_FLAGS|"
                r"UPDATE_COMMAND|PATCH_COMMAND|CONFIGURE_COMMAND|BUILD_COMMAND|TEST_COMMAND|INSTALL_COMMAND|"
                r"BUILD_IN_SOURCE|BUILD_ALWAYS|BUILD_BYPRODUCTS|TEST_BEFORE_INSTALL|TEST_AFTER_INSTALL|"
                r"TEST_EXCLUDE_FROM_MAIN|CMAKE_ARGS|CMAKE_CACHE_ARGS|CMAKE_CACHE_DEFAULT_ARGS|LIST_SEPARATOR|"
                r"DEPENDS|LOG_[A-Z_]+|USES_TERMINAL_[A-Z_]+|JOB_SERVER_AWARE)\b"
            )
            insert_idx = None
            for j in range(patch_idx + 1, len(lines)):
                stripped = lines[j].strip()
                if not stripped:
                    continue
                if stripped == ")" or property_re.match(lines[j]):
                    insert_idx = j
                    break
            if insert_idx is None:
                raise RuntimeError(f"Could not locate end of existing PATCH_COMMAND in {path}")
            lines.insert(insert_idx, f"{patch_indent}    COMMAND {overlay_cmd}\n")
            text = "".join(lines)
        else:
            text, n_subs = re.subn(
                r"^([ \t]*)CONFIGURE_COMMAND\b",
                lambda m: f"{m.group(1)}PATCH_COMMAND {overlay_cmd}\n{m.group(1)}CONFIGURE_COMMAND",
                text,
                count=1,
                flags=re.M,
            )
            if n_subs != 1:
                raise RuntimeError(f"Expected CONFIGURE_COMMAND anchor not found in {path}")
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
    parser.add_argument("--repo", type=Path, default=None, help="Path to mpv-winbuild-cmake clone")
    parser.add_argument("--patch-mpv-com-cfg", type=Path, default=None, metavar="MPV_SRC_DIR", help="Only patch mpv.com link_args in <MPV_SRC_DIR>/meson.build and exit")
    parser.add_argument("--license", choices=["gpl", "nonfree"], default="gpl", help="License mode: gpl (redistributable) or nonfree (includes fdk-aac/mpeghdec)")
    parser.add_argument("--ffmpeg-ref", default="master", help="FFmpeg git branch, tag, or commit (default: master)")
    parser.add_argument("--ffmpeg-commit", default="", help="Pin FFmpeg to a resolved full 40-character commit SHA")
    parser.add_argument("--x265-12bit", action="store_true", help="Enable x265 8+10+12-bit multilib")
    parser.add_argument("--no-vvc", action="store_true", help="Omit vvenc/vvdec (H.266/VVC)")
    parser.add_argument("--no-mpeghdec", action="store_true", help="Omit Fraunhofer mpeghdec")
    args = parser.parse_args()
    if args.patch_mpv_com_cfg is not None:
        try:
            patch_mpv_com_cfg(args.patch_mpv_com_cfg)
        except (OSError, RuntimeError, ValueError) as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 1
        print(f"mpv.com CFG Load Config fix applied (or already present) in {args.patch_mpv_com_cfg}")
        return 0
    if args.repo is None:
        parser.error("--repo is required unless --patch-mpv-com-cfg is given")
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

#!/usr/bin/env python3
"""Idempotent Wave 2 codec overlay (+11 libs, +12 FFmpeg flags) for mpv-winbuild-cmake."""

from __future__ import annotations

import re
import sys
from pathlib import Path

POST_INSTALL_SCRIPT = Path(__file__).resolve().with_name("wave2_post_install.py").as_posix()

WAVE2_PACKAGES: dict[str, str] = {
    "lcevc_dec": """\
ExternalProject_Add(lcevc_dec
    GIT_REPOSITORY https://github.com/v-novaltd/LCEVCdec.git
    GIT_TAG main
    SOURCE_DIR ${SOURCE_LOCATION}
    GIT_CLONE_FLAGS "--filter=tree:0"
    UPDATE_COMMAND ""
    CONFIGURE_COMMAND python3 __WAVE2_POST_INSTALL__ patch-lcevc-src <SOURCE_DIR>
        COMMAND ${EXEC} CONF=1 cmake -H<SOURCE_DIR> -B<BINARY_DIR>
        -G Ninja
        -DCMAKE_BUILD_TYPE=Release
        -DCMAKE_TOOLCHAIN_FILE=${TOOLCHAIN_FILE}
        -DCMAKE_INSTALL_PREFIX=${MINGW_INSTALL_PREFIX}
        -DCMAKE_FIND_ROOT_PATH=${MINGW_INSTALL_PREFIX}
        -DCMAKE_POLICY_VERSION_MINIMUM=3.5
        -DBUILD_SHARED_LIBS=OFF
        -DVN_SDK_SHARED_LIBS=OFF
        -DVN_SDK_EXECUTABLES=OFF
        -DVN_SDK_UNIT_TESTS=OFF
        -DVN_SDK_SAMPLE_SOURCE=OFF
        -DVN_SDK_DOCS=OFF
        -DVN_SDK_JSON_CONFIG=OFF
        -DVN_SDK_PIPELINE_VULKAN=OFF
        -DVN_SDK_TRACING=OFF
        -DVN_SDK_METRICS=OFF
        -DVN_SDK_LOG_ENABLE_DEBUG=OFF
    BUILD_COMMAND ${EXEC} ninja -C <BINARY_DIR>
    INSTALL_COMMAND ${EXEC} ninja -C <BINARY_DIR> install
        COMMAND python3 __WAVE2_POST_INSTALL__ lcevc_dec ${MINGW_INSTALL_PREFIX}
    LOG_DOWNLOAD 1 LOG_UPDATE 1 LOG_CONFIGURE 1 LOG_BUILD 1 LOG_INSTALL 1
)

force_rebuild_git(lcevc_dec)
cleanup(lcevc_dec install)
""",
    "theora": """\
ExternalProject_Add(theora
    DEPENDS
        ogg
        vorbis
    GIT_REPOSITORY https://github.com/xiph/theora.git
    GIT_TAG main
    SOURCE_DIR ${SOURCE_LOCATION}
    GIT_CLONE_FLAGS "--filter=tree:0"
    UPDATE_COMMAND ""
    CONFIGURE_COMMAND bash -c "cd '<SOURCE_DIR>' && mkdir -p m4 && autoreconf -fiv"
        COMMAND ${EXEC} CONF=1 <SOURCE_DIR>/configure
            --host=${TARGET_ARCH}
            --prefix=${MINGW_INSTALL_PREFIX}
            --disable-shared
            --enable-static
            --disable-examples
            --disable-spec
            --disable-doc
            --disable-oggtest
            --disable-vorbistest
    BUILD_COMMAND ${MAKE}
    INSTALL_COMMAND ${MAKE} install
    LOG_DOWNLOAD 1 LOG_UPDATE 1 LOG_CONFIGURE 1 LOG_BUILD 1 LOG_INSTALL 1
)

force_rebuild_git(theora)
cleanup(theora install)
""",
    "twolame": """\
ExternalProject_Add(twolame
    GIT_REPOSITORY https://github.com/njh/twolame.git
    GIT_TAG main
    SOURCE_DIR ${SOURCE_LOCATION}
    GIT_CLONE_FLAGS "--filter=tree:0"
    UPDATE_COMMAND ""
    CONFIGURE_COMMAND bash -c "cd '<SOURCE_DIR>' && mkdir -p m4 && autoreconf -fiv"
        COMMAND ${EXEC} CONF=1 <SOURCE_DIR>/configure
            --host=${TARGET_ARCH}
            --prefix=${MINGW_INSTALL_PREFIX}
            --disable-shared
            --enable-static
            --disable-sndfile
    BUILD_COMMAND ${MAKE} -C libtwolame
    INSTALL_COMMAND ${MAKE} -C libtwolame install
        COMMAND ${MAKE} install-pkgconfigDATA
        COMMAND python3 __WAVE2_POST_INSTALL__ twolame ${MINGW_INSTALL_PREFIX}
    LOG_DOWNLOAD 1 LOG_UPDATE 1 LOG_CONFIGURE 1 LOG_BUILD 1 LOG_INSTALL 1
)

force_rebuild_git(twolame)
cleanup(twolame install)
""",
    "shine": """\
ExternalProject_Add(shine
    GIT_REPOSITORY https://github.com/savonet/shine.git
    GIT_TAG main
    SOURCE_DIR ${SOURCE_LOCATION}
    GIT_CLONE_FLAGS "--filter=tree:0"
    UPDATE_COMMAND ""
    CONFIGURE_COMMAND bash -c "cd '<SOURCE_DIR>' && mkdir -p m4 && autoreconf -fiv"
        COMMAND ${EXEC} CONF=1 <SOURCE_DIR>/configure
            --host=${TARGET_ARCH}
            --prefix=${MINGW_INSTALL_PREFIX}
            --disable-shared
            --enable-static
    BUILD_COMMAND ${MAKE}
    INSTALL_COMMAND ${MAKE} install
    LOG_DOWNLOAD 1 LOG_UPDATE 1 LOG_CONFIGURE 1 LOG_BUILD 1 LOG_INSTALL 1
)

force_rebuild_git(shine)
cleanup(shine install)
""",
    "opencore-amr": """\
ExternalProject_Add(opencore-amr
    GIT_REPOSITORY https://git.code.sf.net/p/opencore-amr/code
    SOURCE_DIR ${SOURCE_LOCATION}
    UPDATE_COMMAND ""
    CONFIGURE_COMMAND bash -c "cd '<SOURCE_DIR>' && mkdir -p m4 && autoreconf -fiv"
        COMMAND ${EXEC} CONF=1 <SOURCE_DIR>/configure
            --host=${TARGET_ARCH}
            --prefix=${MINGW_INSTALL_PREFIX}
            --disable-shared
            --enable-static
            --disable-examples
    BUILD_COMMAND ${MAKE}
    INSTALL_COMMAND ${MAKE} install
        COMMAND python3 __WAVE2_POST_INSTALL__ opencore-amr ${MINGW_INSTALL_PREFIX}
    LOG_DOWNLOAD 1 LOG_UPDATE 1 LOG_CONFIGURE 1 LOG_BUILD 1 LOG_INSTALL 1
)

force_rebuild_git(opencore-amr)
cleanup(opencore-amr install)
""",
    "vo-amrwbenc": """\
ExternalProject_Add(vo-amrwbenc
    GIT_REPOSITORY https://github.com/mstorsjo/vo-amrwbenc.git
    SOURCE_DIR ${SOURCE_LOCATION}
    GIT_CLONE_FLAGS "--filter=tree:0"
    UPDATE_COMMAND ""
    CONFIGURE_COMMAND bash -c "cd '<SOURCE_DIR>' && mkdir -p m4 && autoreconf -fiv"
        COMMAND ${EXEC} CONF=1 <SOURCE_DIR>/configure
            --host=${TARGET_ARCH}
            --prefix=${MINGW_INSTALL_PREFIX}
            --disable-shared
            --enable-static
            --disable-examples
    BUILD_COMMAND ${MAKE}
    INSTALL_COMMAND ${MAKE} install
    LOG_DOWNLOAD 1 LOG_UPDATE 1 LOG_CONFIGURE 1 LOG_BUILD 1 LOG_INSTALL 1
)

force_rebuild_git(vo-amrwbenc)
cleanup(vo-amrwbenc install)
""",
    "gsm": """\
ExternalProject_Add(gsm
    GIT_REPOSITORY https://github.com/timothytylee/libgsm.git
    SOURCE_DIR ${SOURCE_LOCATION}
    GIT_CLONE_FLAGS "--filter=tree:0"
    UPDATE_COMMAND ""
    CONFIGURE_COMMAND bash -c "rm -f '<SOURCE_DIR>'/src/*.o '<SOURCE_DIR>'/lib/libgsm.a"
    BUILD_COMMAND ${MAKE} -C <SOURCE_DIR>
        CC=${TARGET_ARCH}-gcc
        AR=${TARGET_ARCH}-ar
        RANLIB=${TARGET_ARCH}-ranlib
        lib/libgsm.a
    INSTALL_COMMAND ${CMAKE_COMMAND} -E make_directory ${MINGW_INSTALL_PREFIX}/lib ${MINGW_INSTALL_PREFIX}/include/gsm
        COMMAND ${CMAKE_COMMAND} -E copy <SOURCE_DIR>/lib/libgsm.a ${MINGW_INSTALL_PREFIX}/lib/libgsm.a
        COMMAND ${CMAKE_COMMAND} -E copy <SOURCE_DIR>/inc/gsm.h ${MINGW_INSTALL_PREFIX}/include/gsm/gsm.h
        COMMAND ${CMAKE_COMMAND} -E copy <SOURCE_DIR>/inc/gsm.h ${MINGW_INSTALL_PREFIX}/include/gsm.h
    BUILD_IN_SOURCE 1
    LOG_DOWNLOAD 1 LOG_UPDATE 1 LOG_CONFIGURE 1 LOG_BUILD 1 LOG_INSTALL 1
)

force_rebuild_git(gsm)
cleanup(gsm install)
""",
    "ilbc": """\
ExternalProject_Add(ilbc
    GIT_REPOSITORY https://github.com/TimothyGu/libilbc.git
    GIT_TAG v2.0.2
    SOURCE_DIR ${SOURCE_LOCATION}
    GIT_CLONE_FLAGS "--filter=tree:0"
    UPDATE_COMMAND ""
    CONFIGURE_COMMAND bash -c "cd '<SOURCE_DIR>' && mkdir -p m4 && autoreconf -fiv"
        COMMAND ${EXEC} CONF=1 <SOURCE_DIR>/configure
            --host=${TARGET_ARCH}
            --prefix=${MINGW_INSTALL_PREFIX}
            --disable-shared
            --enable-static
    BUILD_COMMAND ${MAKE}
    INSTALL_COMMAND ${MAKE} install
    LOG_DOWNLOAD 1 LOG_UPDATE 1 LOG_CONFIGURE 1 LOG_BUILD 1 LOG_INSTALL 1
)

force_rebuild_git(ilbc)
cleanup(ilbc install)
""",
    "codec2": """\
ExternalProject_Add(codec2
    GIT_REPOSITORY https://github.com/drowe67/codec2.git
    GIT_TAG main
    SOURCE_DIR ${SOURCE_LOCATION}
    GIT_CLONE_FLAGS "--filter=tree:0"
    UPDATE_COMMAND ""
    CONFIGURE_COMMAND python3 __WAVE2_POST_INSTALL__ patch-codec2-src <SOURCE_DIR>
        COMMAND cmake -S <SOURCE_DIR> -B <BINARY_DIR>-native
            -G Ninja
            -DCMAKE_BUILD_TYPE=Release
            -DCMAKE_C_COMPILER=/usr/bin/gcc
            -DCMAKE_POLICY_VERSION_MINIMUM=3.5
            -DUNITTEST=OFF
            -DLPCNET=OFF
        COMMAND cmake --build <BINARY_DIR>-native --target generate_codebook
        COMMAND ${EXEC} CONF=1 cmake -H<SOURCE_DIR> -B<BINARY_DIR>
            -G Ninja
            -DCMAKE_BUILD_TYPE=Release
            -DCMAKE_TOOLCHAIN_FILE=${TOOLCHAIN_FILE}
            -DCMAKE_INSTALL_PREFIX=${MINGW_INSTALL_PREFIX}
            -DCMAKE_FIND_ROOT_PATH=${MINGW_INSTALL_PREFIX}
            -DCMAKE_POLICY_VERSION_MINIMUM=3.5
            -DBUILD_SHARED_LIBS=OFF
            -DUNITTEST=OFF
            -DLPCNET=OFF
            -DINSTALL_EXAMPLES=OFF
            -DGENERATE_CODEBOOK=<BINARY_DIR>-native/src/generate_codebook
    BUILD_COMMAND ${EXEC} ninja -C <BINARY_DIR>
    INSTALL_COMMAND ${CMAKE_COMMAND} -P <BINARY_DIR>/src/cmake_install.cmake
        COMMAND python3 __WAVE2_POST_INSTALL__ codec2 ${MINGW_INSTALL_PREFIX}
    LOG_DOWNLOAD 1 LOG_UPDATE 1 LOG_CONFIGURE 1 LOG_BUILD 1 LOG_INSTALL 1
)

force_rebuild_git(codec2)
cleanup(codec2 install)
""",
    "aribb24": """\
ExternalProject_Add(aribb24
    DEPENDS
        libpng
    GIT_REPOSITORY https://github.com/nkoriyama/aribb24.git
    SOURCE_DIR ${SOURCE_LOCATION}
    GIT_CLONE_FLAGS "--filter=tree:0"
    UPDATE_COMMAND ""
    CONFIGURE_COMMAND bash -c "cd '<SOURCE_DIR>' && mkdir -p m4 && autoreconf -fiv"
        COMMAND ${EXEC} CONF=1 <SOURCE_DIR>/configure
            --host=${TARGET_ARCH}
            --prefix=${MINGW_INSTALL_PREFIX}
            --disable-shared
            --enable-static
    BUILD_COMMAND ${MAKE}
    INSTALL_COMMAND ${MAKE} install
        COMMAND python3 __WAVE2_POST_INSTALL__ aribb24 ${MINGW_INSTALL_PREFIX}
    LOG_DOWNLOAD 1 LOG_UPDATE 1 LOG_CONFIGURE 1 LOG_BUILD 1 LOG_INSTALL 1
)

force_rebuild_git(aribb24)
cleanup(aribb24 install)
""",
    "xavs2": """\
ExternalProject_Add(xavs2
    GIT_REPOSITORY https://github.com/pkuvcl/xavs2.git
    SOURCE_DIR ${SOURCE_LOCATION}
    GIT_CLONE_FLAGS "--filter=tree:0"
    UPDATE_COMMAND ""
    CONFIGURE_COMMAND ${EXEC} cd <SOURCE_DIR>/build/linux && CONF=1 ./configure
        --host=${TARGET_ARCH}
        --cross-prefix=${TARGET_CPU}-w64-mingw32-
        --prefix=${MINGW_INSTALL_PREFIX}
        --disable-cli
        --enable-pic
        --extra-cflags=-Wno-error=incompatible-pointer-types
        --extra-cflags=-Wno-error=implicit-function-declaration
    BUILD_COMMAND ${MAKE} -C <SOURCE_DIR>/build/linux
    INSTALL_COMMAND ${MAKE} -C <SOURCE_DIR>/build/linux install
        COMMAND python3 __WAVE2_POST_INSTALL__ xavs2 ${MINGW_INSTALL_PREFIX}
    BUILD_IN_SOURCE 1
    LOG_DOWNLOAD 1 LOG_UPDATE 1 LOG_CONFIGURE 1 LOG_BUILD 1 LOG_INSTALL 1
)

force_rebuild_git(xavs2)
cleanup(xavs2 install)
""",
}

WAVE2_FFMPEG_FLAGS: list[str] = [
    "--enable-liblcevc-dec",
    "--enable-libtheora",
    "--enable-libtwolame",
    "--enable-libshine",
    "--enable-libopencore-amrnb",
    "--enable-libopencore-amrwb",
    "--enable-libvo-amrwbenc",
    "--enable-libgsm",
    "--enable-libilbc",
    "--enable-libcodec2",
    "--enable-libaribb24",
    "--enable-libxavs2",
]


def write_lf(path: Path, text: str) -> None:
    path.write_text(text.replace("\r\n", "\n"), encoding="utf-8", newline="\n")


def main() -> int:
    if len(sys.argv) != 2:
        print("Usage: apply_wave2_codecs.py <packages_dir>", file=sys.stderr)
        return 2
    pkg_dir = Path(sys.argv[1])
    pkg_names = list(WAVE2_PACKAGES.keys())

    # 1. Write 11 Wave 2 .cmake files
    for name, body in WAVE2_PACKAGES.items():
        rendered = body.replace("__WAVE2_POST_INSTALL__", POST_INSTALL_SCRIPT)
        write_lf(pkg_dir / f"{name}.cmake", rendered)

    # 2. Register in packages/CMakeLists.txt right before ffmpeg
    cm_path = pkg_dir / "CMakeLists.txt"
    cm_txt = cm_path.read_text(encoding="utf-8").replace("\r\n", "\n")
    managed = set(pkg_names)
    cm_lines = [ln for ln in cm_txt.splitlines(keepends=True) if ln.strip() not in managed]
    cm_clean = "".join(cm_lines)
    anchor = "    ffmpeg\n"
    assert anchor in cm_clean, f"Anchor {anchor!r} not found in {cm_path}"
    insert_block = "".join(f"    {n}\n" for n in pkg_names)
    write_lf(cm_path, cm_clean.replace(anchor, insert_block + anchor, 1))

    # 3. Add DEPENDS and --enable-lib* flags to packages/ffmpeg.cmake
    ff_path = pkg_dir / "ffmpeg.cmake"
    ff_txt = ff_path.read_text(encoding="utf-8").replace("\r\n", "\n")

    dep_match = re.search(
        r"(ExternalProject_Add\(ffmpeg\s*\n\s*DEPENDS\n)(.*?)(\n\s*GIT_REPOSITORY\b)",
        ff_txt,
        re.S,
    )
    assert dep_match, f"Could not locate DEPENDS block in {ff_path}"
    existing_deps = [
        ln for ln in dep_match.group(2).splitlines()
        if ln.strip() and ln.strip() not in managed
    ]
    merged_deps = existing_deps + [f"        {n}" for n in pkg_names]
    ff_txt = ff_txt[: dep_match.start(2)] + "\n".join(merged_deps) + ff_txt[dep_match.end(2) :]

    flag_set = set(WAVE2_FFMPEG_FLAGS)
    ff_lines = [ln for ln in ff_txt.splitlines(keepends=True) if ln.strip() not in flag_set]
    ff_txt = "".join(ff_lines)

    build_anchor = "    BUILD_COMMAND ${MAKE}\n"
    assert build_anchor in ff_txt, f"Anchor {build_anchor!r} not found in {ff_path}"
    inject_flags = "\n".join(f"        {f}" for f in WAVE2_FFMPEG_FLAGS) + "\n"
    ff_txt = ff_txt.replace(build_anchor, inject_flags + build_anchor, 1)
    # wave2-clang-pthread
    if "${ffmpeg_extra_libs} -lpthread" not in ff_txt:
        ff_txt = ff_txt.replace("--extra-libs='${ffmpeg_extra_libs}'", "--extra-libs='${ffmpeg_extra_libs} -lpthread'")
    write_lf(ff_path, ff_txt)

    print(f"[wave2] Applied Wave 2 codecs (+{len(pkg_names)} libs, +{len(WAVE2_FFMPEG_FLAGS)} FFmpeg flags)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

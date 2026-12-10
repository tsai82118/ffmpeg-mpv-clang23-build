#!/usr/bin/env python3
"""Idempotent Wave 3 BtbN+Gyan parity overlay (37 packages, +21 FFmpeg flags) for mpv-winbuild-cmake."""

from __future__ import annotations

import argparse
from pathlib import Path
import re
import sys

WAVE3_TOPOLOGY: tuple[str, ...] = (
    "frei0r",
    "ladspa",
    "opencl-headers",
    "opencl-icd-loader",
    "vidstab",
    "qrencode",
    "quirc",
    "chromaprint",
    "librist",
    "libzmq",
    "rabbitmq-c",
    "libcaca",
    "libcdio",
    "libcdio-paranoia",
    "flite",
    "lv2",
    "zix",
    "serd",
    "sord",
    "sratom",
    "lilv",
    "libffi",
    "pcre2",
    "proxy-libintl",
    "glib",
    "pixman",
    "cairo",
    "lensfun",
    "pango",
    "gdk-pixbuf",
    "librsvg",
    "imath",
    "yaml-cpp",
    "pystring",
    "minizip-ng",
    "opencolorio",
    "whisper",
)

UPSTREAM_ENSURE_BEFORE_FFMPEG: tuple[str, ...] = (
    "gmp",
    "expat",
    "mbedtls",
    "c-ares",
    "ngtcp2",
    "nghttp3",
    "nghttp2",
    "libpsl",
    "curl",
    "libsodium",
)

PRIOR_OVERLAY_PKGS: frozenset[str] = frozenset({
    "fdk-aac", "fdk-xhe-aac", "libfdk-xhe-aac", "openh264", "vvenc", "vvdec", "mpeghdec", "vmaf",
    "openapv", "xeve", "xevd", "svtjpegxs", "kvazaar", "liblc3", "openjpeg", "snappy", "astcenc", "rav1e",
    "lcevc_dec", "theora", "twolame", "shine", "opencore-amr", "vo-amrwbenc",
    "gsm", "ilbc", "codec2", "aribb24", "xavs2",
})

LIB_GROUPS: dict[str, list[str]] = {
    "core": [
        "frei0r", "ladspa", "opencl-headers", "opencl-icd-loader", "vidstab",
        "qrencode", "quirc", "chromaprint", "librist", "libzmq", "rabbitmq-c",
        "libcaca", "libcdio", "libcdio-paranoia", "flite",
        "lv2", "zix", "serd", "sord", "sratom", "lilv",
        "libffi", "pcre2", "proxy-libintl", "glib", "pixman", "cairo", "lensfun",
    ],
    "librsvg": ["pango", "gdk-pixbuf", "librsvg"],
    "opencolorio": ["imath", "yaml-cpp", "pystring", "minizip-ng", "opencolorio"],
    "whisper": ["whisper"],
}

ALL_WAVE3_FFMPEG_DEPS: tuple[str, ...] = (
    "gmp",
    "curl",
    "frei0r",
    "ladspa",
    "opencl-icd-loader",
    "vidstab",
    "qrencode",
    "quirc",
    "chromaprint",
    "librist",
    "libzmq",
    "rabbitmq-c",
    "libcaca",
    "libcdio-paranoia",
    "flite",
    "lilv",
    "cairo",
    "lensfun",
    "librsvg",
    "opencolorio",
    "whisper",
)

ALL_WAVE3_FFMPEG_FLAGS: tuple[str, ...] = (
    "--enable-gmp",
    "--enable-libcurl",
    "--enable-frei0r",
    "--enable-ladspa",
    "--enable-opencl",
    "--enable-libvidstab",
    "--enable-libqrencode",
    "--enable-libquirc",
    "--enable-chromaprint",
    "--enable-librist",
    "--enable-libzmq",
    "--enable-librabbitmq",
    "--enable-libcaca",
    "--enable-libcdio",
    "--enable-libflite",
    "--enable-lv2",
    "--enable-cairo",
    "--enable-liblensfun",
    "--enable-librsvg",
    "--enable-libopencolorio",
    "--enable-whisper",
)


def build_recipes(helper_path: str, whisper_vulkan_mode: str) -> dict[str, str]:
    h = helper_path
    return {
        "frei0r": f"""\
ExternalProject_Add(frei0r
    GIT_REPOSITORY https://github.com/dyne/frei0r.git
    SOURCE_DIR ${{SOURCE_LOCATION}}
    GIT_CLONE_FLAGS "--filter=tree:0"
    UPDATE_COMMAND ""
    CONFIGURE_COMMAND ""
    BUILD_COMMAND ""
    INSTALL_COMMAND python3 {h} install_frei0r --src <SOURCE_DIR> --prefix ${{MINGW_INSTALL_PREFIX}}
    LOG_DOWNLOAD 1 LOG_UPDATE 1 LOG_CONFIGURE 1 LOG_BUILD 1 LOG_INSTALL 1
)

force_rebuild_git(frei0r)
cleanup(frei0r install)
""",
        "ladspa": f"""\
ExternalProject_Add(ladspa
    GIT_REPOSITORY https://github.com/dlfcn-win32/dlfcn-win32.git
    SOURCE_DIR ${{SOURCE_LOCATION}}
    GIT_CLONE_FLAGS "--filter=tree:0"
    UPDATE_COMMAND ""
    CONFIGURE_COMMAND ${{EXEC}} CONF=1 cmake -H<SOURCE_DIR> -B<BINARY_DIR>
        -G Ninja
        -DCMAKE_BUILD_TYPE=Release
        -DCMAKE_TOOLCHAIN_FILE=${{TOOLCHAIN_FILE}}
        -DCMAKE_INSTALL_PREFIX=${{MINGW_INSTALL_PREFIX}}
        -DCMAKE_FIND_ROOT_PATH=${{MINGW_INSTALL_PREFIX}}
        -DCMAKE_POLICY_VERSION_MINIMUM=3.5
        -DBUILD_SHARED_LIBS=OFF
        -DBUILD_TESTS=OFF
    BUILD_COMMAND ${{EXEC}} ninja -C <BINARY_DIR>
    INSTALL_COMMAND ${{EXEC}} ninja -C <BINARY_DIR> install
        COMMAND python3 {h} install_ladspa --prefix ${{MINGW_INSTALL_PREFIX}}
    LOG_DOWNLOAD 1 LOG_UPDATE 1 LOG_CONFIGURE 1 LOG_BUILD 1 LOG_INSTALL 1
)

force_rebuild_git(ladspa)
cleanup(ladspa install)
""",
        "opencl-headers": """\
ExternalProject_Add(opencl-headers
    GIT_REPOSITORY https://github.com/KhronosGroup/OpenCL-Headers.git
    GIT_TAG main
    SOURCE_DIR ${SOURCE_LOCATION}
    GIT_CLONE_FLAGS "--filter=tree:0"
    UPDATE_COMMAND ""
    CONFIGURE_COMMAND ${EXEC} CONF=1 cmake -H<SOURCE_DIR> -B<BINARY_DIR>
        -G Ninja
        -DCMAKE_BUILD_TYPE=Release
        -DCMAKE_TOOLCHAIN_FILE=${TOOLCHAIN_FILE}
        -DCMAKE_INSTALL_PREFIX=${MINGW_INSTALL_PREFIX}
        -DCMAKE_FIND_ROOT_PATH=${MINGW_INSTALL_PREFIX}
        -DBUILD_TESTING=OFF
        -DOPENCL_HEADERS_BUILD_TESTING=OFF
    BUILD_COMMAND ${EXEC} ninja -C <BINARY_DIR>
    INSTALL_COMMAND ${EXEC} ninja -C <BINARY_DIR> install
    LOG_DOWNLOAD 1 LOG_UPDATE 1 LOG_CONFIGURE 1 LOG_BUILD 1 LOG_INSTALL 1
)

force_rebuild_git(opencl-headers)
cleanup(opencl-headers install)
""",
        "opencl-icd-loader": f"""\
ExternalProject_Add(opencl-icd-loader
    DEPENDS
        opencl-headers
    GIT_REPOSITORY https://github.com/KhronosGroup/OpenCL-ICD-Loader.git
    GIT_TAG main
    SOURCE_DIR ${{SOURCE_LOCATION}}
    GIT_CLONE_FLAGS "--filter=tree:0"
    UPDATE_COMMAND ""
    CONFIGURE_COMMAND ${{EXEC}} CONF=1 cmake -H<SOURCE_DIR> -B<BINARY_DIR>
        -G Ninja
        -DCMAKE_BUILD_TYPE=Release
        -DCMAKE_TOOLCHAIN_FILE=${{TOOLCHAIN_FILE}}
        -DCMAKE_INSTALL_PREFIX=${{MINGW_INSTALL_PREFIX}}
        -DCMAKE_FIND_ROOT_PATH=${{MINGW_INSTALL_PREFIX}}
        -DBUILD_SHARED_LIBS=OFF
        -DOPENCL_ICD_LOADER_BUILD_SHARED_LIBS=OFF
        -DOPENCL_ICD_LOADER_DISABLE_OPENCLON12=ON
        -DOPENCL_ICD_LOADER_BUILD_TESTING=OFF
        -DBUILD_TESTING=OFF
        -DOPENCL_ICD_LOADER_HEADERS_DIR=${{MINGW_INSTALL_PREFIX}}/include
    BUILD_COMMAND ${{EXEC}} ninja -C <BINARY_DIR>
    INSTALL_COMMAND ${{EXEC}} ninja -C <BINARY_DIR> install
        COMMAND python3 {h} fix opencl --prefix ${{MINGW_INSTALL_PREFIX}}
    LOG_DOWNLOAD 1 LOG_UPDATE 1 LOG_CONFIGURE 1 LOG_BUILD 1 LOG_INSTALL 1
)

force_rebuild_git(opencl-icd-loader)
cleanup(opencl-icd-loader install)
""",
        "vidstab": f"""\
ExternalProject_Add(vidstab
    GIT_REPOSITORY https://github.com/georgmartius/vid.stab.git
    SOURCE_DIR ${{SOURCE_LOCATION}}
    GIT_CLONE_FLAGS "--filter=tree:0"
    UPDATE_COMMAND ""
    CONFIGURE_COMMAND ${{EXEC}} CONF=1 cmake -H<SOURCE_DIR> -B<BINARY_DIR>
        -G Ninja
        -DCMAKE_BUILD_TYPE=Release
        -DCMAKE_TOOLCHAIN_FILE=${{TOOLCHAIN_FILE}}
        -DCMAKE_INSTALL_PREFIX=${{MINGW_INSTALL_PREFIX}}
        -DCMAKE_FIND_ROOT_PATH=${{MINGW_INSTALL_PREFIX}}
        -DCMAKE_POLICY_VERSION_MINIMUM=3.5
        -DBUILD_SHARED_LIBS=OFF
        -DUSE_OMP=OFF
    BUILD_COMMAND ${{EXEC}} ninja -C <BINARY_DIR>
    INSTALL_COMMAND ${{EXEC}} ninja -C <BINARY_DIR> install
        COMMAND python3 {h} fix vidstab --prefix ${{MINGW_INSTALL_PREFIX}}
    LOG_DOWNLOAD 1 LOG_UPDATE 1 LOG_CONFIGURE 1 LOG_BUILD 1 LOG_INSTALL 1
)

force_rebuild_git(vidstab)
cleanup(vidstab install)
""",
        "qrencode": f"""\
ExternalProject_Add(qrencode
    GIT_REPOSITORY https://github.com/fukuchi/libqrencode.git
    SOURCE_DIR ${{SOURCE_LOCATION}}
    GIT_CLONE_FLAGS "--filter=tree:0"
    UPDATE_COMMAND ""
    CONFIGURE_COMMAND ${{EXEC}} CONF=1 cmake -H<SOURCE_DIR> -B<BINARY_DIR>
        -G Ninja
        -DCMAKE_BUILD_TYPE=Release
        -DCMAKE_TOOLCHAIN_FILE=${{TOOLCHAIN_FILE}}
        -DCMAKE_INSTALL_PREFIX=${{MINGW_INSTALL_PREFIX}}
        -DCMAKE_FIND_ROOT_PATH=${{MINGW_INSTALL_PREFIX}}
        -DCMAKE_POLICY_VERSION_MINIMUM=3.5
        -DBUILD_SHARED_LIBS=OFF
        -DWITH_TOOLS=OFF
        -DWITH_TESTS=OFF
        -DWITHOUT_PNG=ON
    BUILD_COMMAND ${{EXEC}} ninja -C <BINARY_DIR>
    INSTALL_COMMAND ${{EXEC}} ninja -C <BINARY_DIR> install
        COMMAND python3 {h} fix qrencode --prefix ${{MINGW_INSTALL_PREFIX}}
    LOG_DOWNLOAD 1 LOG_UPDATE 1 LOG_CONFIGURE 1 LOG_BUILD 1 LOG_INSTALL 1
)

force_rebuild_git(qrencode)
cleanup(qrencode install)
""",
        "quirc": f"""\
ExternalProject_Add(quirc
    GIT_REPOSITORY https://github.com/dlbeer/quirc.git
    SOURCE_DIR ${{SOURCE_LOCATION}}
    GIT_CLONE_FLAGS "--filter=tree:0"
    UPDATE_COMMAND ""
    CONFIGURE_COMMAND ""
    BUILD_COMMAND ${{EXEC}} python3 {h} build_quirc
        --src <SOURCE_DIR>
        --build <BINARY_DIR>
        --prefix ${{MINGW_INSTALL_PREFIX}}
    INSTALL_COMMAND ""
    LOG_DOWNLOAD 1 LOG_UPDATE 1 LOG_CONFIGURE 1 LOG_BUILD 1 LOG_INSTALL 1
)

force_rebuild_git(quirc)
cleanup(quirc install)
""",
        "chromaprint": f"""\
ExternalProject_Add(chromaprint
    GIT_REPOSITORY https://github.com/acoustid/chromaprint.git
    SOURCE_DIR ${{SOURCE_LOCATION}}
    GIT_CLONE_FLAGS "--filter=tree:0"
    UPDATE_COMMAND ""
    CONFIGURE_COMMAND ${{EXEC}} CONF=1 cmake -H<SOURCE_DIR> -B<BINARY_DIR>
        -G Ninja
        -DCMAKE_BUILD_TYPE=Release
        -DCMAKE_TOOLCHAIN_FILE=${{TOOLCHAIN_FILE}}
        -DCMAKE_INSTALL_PREFIX=${{MINGW_INSTALL_PREFIX}}
        -DCMAKE_FIND_ROOT_PATH=${{MINGW_INSTALL_PREFIX}}
        -DCMAKE_POLICY_VERSION_MINIMUM=3.5
        -DBUILD_SHARED_LIBS=OFF
        -DBUILD_TOOLS=OFF
        -DBUILD_TESTS=OFF
        -DFFT_LIB=kissfft
        -DKISSFFT_SOURCE_DIR=<SOURCE_DIR>/src/3rdparty/kissfft
    BUILD_COMMAND ${{EXEC}} ninja -C <BINARY_DIR>
    INSTALL_COMMAND ${{EXEC}} ninja -C <BINARY_DIR> install
        COMMAND python3 {h} fix chromaprint --prefix ${{MINGW_INSTALL_PREFIX}}
    LOG_DOWNLOAD 1 LOG_UPDATE 1 LOG_CONFIGURE 1 LOG_BUILD 1 LOG_INSTALL 1
)

force_rebuild_git(chromaprint)
cleanup(chromaprint install)
""",
        "librist": f"""\
ExternalProject_Add(librist
    DEPENDS
        mbedtls
    GIT_REPOSITORY https://code.videolan.org/rist/librist.git
    SOURCE_DIR ${{SOURCE_LOCATION}}
    GIT_CLONE_FLAGS "--filter=tree:0"
    UPDATE_COMMAND ""
    CONFIGURE_COMMAND ${{EXEC}} CONF=1 python3 {h} meson_setup
        --src <SOURCE_DIR>
        --build <BINARY_DIR>
        --prefix ${{MINGW_INSTALL_PREFIX}}
        --cross ${{MESON_CROSS}}
        --opt built_tools=false
        --opt test=false
        --opt use_mbedtls=true
        --opt builtin_cjson=true
        --opt have_mingw_pthreads=true
    BUILD_COMMAND ${{EXEC}} ninja -C <BINARY_DIR>
    INSTALL_COMMAND ${{EXEC}} ninja -C <BINARY_DIR> install
        COMMAND python3 {h} fix librist --prefix ${{MINGW_INSTALL_PREFIX}}
    LOG_DOWNLOAD 1 LOG_UPDATE 1 LOG_CONFIGURE 1 LOG_BUILD 1 LOG_INSTALL 1
)

force_rebuild_git(librist)
force_meson_configure(librist)
cleanup(librist install)
""",
        "libzmq": f"""\
ExternalProject_Add(libzmq
    DEPENDS
        libsodium
    GIT_REPOSITORY https://github.com/zeromq/libzmq.git
    SOURCE_DIR ${{SOURCE_LOCATION}}
    GIT_CLONE_FLAGS "--filter=tree:0"
    UPDATE_COMMAND ""
    CONFIGURE_COMMAND sed -i "s/if (ENABLE_CURVE)/if (ENABLE_CURVE AND BUILD_SHARED)/" <SOURCE_DIR>/CMakeLists.txt
        COMMAND ${{EXEC}} CONF=1 cmake -H<SOURCE_DIR> -B<BINARY_DIR>
        -G Ninja
        -DCMAKE_BUILD_TYPE=Release
        -DCMAKE_TOOLCHAIN_FILE=${{TOOLCHAIN_FILE}}
        -DCMAKE_INSTALL_PREFIX=${{MINGW_INSTALL_PREFIX}}
        -DCMAKE_FIND_ROOT_PATH=${{MINGW_INSTALL_PREFIX}}
        -DCMAKE_POLICY_VERSION_MINIMUM=3.5
        -DBUILD_STATIC=ON
        -DBUILD_SHARED=OFF
        -DBUILD_TESTS=OFF
        -DZMQ_BUILD_TESTS=OFF
        -DWITH_PERF_TOOL=OFF
        -DWITH_DOC=OFF
        -DENABLE_DRAFTS=OFF
        -DENABLE_CURVE=ON
        -DWITH_LIBSODIUM=ON
        -DENABLE_CPACK=OFF
        -DZMQ_WIN32_WINNT=0x0601
    BUILD_COMMAND ${{EXEC}} ninja -C <BINARY_DIR>
    INSTALL_COMMAND ${{EXEC}} ninja -C <BINARY_DIR> install
        COMMAND python3 {h} fix libzmq --prefix ${{MINGW_INSTALL_PREFIX}}
    LOG_DOWNLOAD 1 LOG_UPDATE 1 LOG_CONFIGURE 1 LOG_BUILD 1 LOG_INSTALL 1
)

force_rebuild_git(libzmq)
cleanup(libzmq install)
""",
        "rabbitmq-c": f"""\
ExternalProject_Add(rabbitmq-c
    DEPENDS
        openssl
    GIT_REPOSITORY https://github.com/alanxz/rabbitmq-c.git
    SOURCE_DIR ${{SOURCE_LOCATION}}
    GIT_CLONE_FLAGS "--filter=tree:0"
    UPDATE_COMMAND ""
    CONFIGURE_COMMAND ${{EXEC}} CONF=1 cmake -H<SOURCE_DIR> -B<BINARY_DIR>
        -G Ninja
        -DCMAKE_BUILD_TYPE=Release
        -DCMAKE_TOOLCHAIN_FILE=${{TOOLCHAIN_FILE}}
        -DCMAKE_INSTALL_PREFIX=${{MINGW_INSTALL_PREFIX}}
        -DCMAKE_FIND_ROOT_PATH=${{MINGW_INSTALL_PREFIX}}
        -DCMAKE_POLICY_VERSION_MINIMUM=3.5
        -DBUILD_STATIC_LIBS=ON
        -DBUILD_SHARED_LIBS=OFF
        -DBUILD_EXAMPLES=OFF
        -DBUILD_TOOLS=OFF
        -DBUILD_TESTS=OFF
        -DBUILD_TESTING=OFF
        -DBUILD_API_DOCS=OFF
        -DENABLE_SSL_SUPPORT=ON
    BUILD_COMMAND ${{EXEC}} ninja -C <BINARY_DIR>
    INSTALL_COMMAND ${{EXEC}} ninja -C <BINARY_DIR> install
        COMMAND python3 {h} fix rabbitmq --prefix ${{MINGW_INSTALL_PREFIX}}
    LOG_DOWNLOAD 1 LOG_UPDATE 1 LOG_CONFIGURE 1 LOG_BUILD 1 LOG_INSTALL 1
)

force_rebuild_git(rabbitmq-c)
cleanup(rabbitmq-c install)
""",
        "libcaca": f"""\
ExternalProject_Add(libcaca
    DEPENDS
        zlib
    GIT_REPOSITORY https://github.com/cacalabs/libcaca.git
    GIT_TAG main
    SOURCE_DIR ${{SOURCE_LOCATION}}
    GIT_CLONE_FLAGS "--filter=tree:0"
    UPDATE_COMMAND ""
    CONFIGURE_COMMAND bash -c "cd '<SOURCE_DIR>' && ./bootstrap"
        COMMAND ${{EXEC}} CONF=1 <SOURCE_DIR>/configure
            --host=${{TARGET_ARCH}}
            --prefix=${{MINGW_INSTALL_PREFIX}}
            --enable-static
            --disable-shared
            --disable-doc
            --disable-csharp
            --disable-java
            --disable-python
            --disable-ruby
            --disable-slang
            --disable-ncurses
            --disable-x11
            --disable-gl
            --disable-cocoa
            --disable-imlib2
            --disable-cppunit
            --disable-zzuf
            --enable-win32
            CPPFLAGS=-DCACA_STATIC
            ac_cv_func_vsnprintf_s=yes
            ac_cv_func_sprintf_s=yes
    BUILD_COMMAND ${{MAKE}} -C caca
    INSTALL_COMMAND ${{MAKE}} -C caca install
        COMMAND bash -c "test -f '<BINARY_DIR>/caca/caca.pc' && mkdir -p '${{MINGW_INSTALL_PREFIX}}/lib/pkgconfig' && cp -f '<BINARY_DIR>/caca/caca.pc' '${{MINGW_INSTALL_PREFIX}}/lib/pkgconfig/caca.pc' || true"
        COMMAND python3 {h} fix libcaca --prefix ${{MINGW_INSTALL_PREFIX}}
    LOG_DOWNLOAD 1 LOG_UPDATE 1 LOG_CONFIGURE 1 LOG_BUILD 1 LOG_INSTALL 1
)

force_rebuild_git(libcaca)
cleanup(libcaca install)
""",
        "libcdio": f"""\
ExternalProject_Add(libcdio
    DEPENDS
        libiconv
    GIT_REPOSITORY https://github.com/libcdio/libcdio.git
    GIT_TAG main
    SOURCE_DIR ${{SOURCE_LOCATION}}
    GIT_CLONE_FLAGS "--filter=tree:0"
    UPDATE_COMMAND ""
    CONFIGURE_COMMAND bash -c "cd '<SOURCE_DIR>' && mkdir -p m4 && autoreconf -fiv"
        COMMAND ${{EXEC}} CONF=1 <SOURCE_DIR>/configure
            --host=${{TARGET_ARCH}}
            --prefix=${{MINGW_INSTALL_PREFIX}}
            --enable-static
            --disable-shared
            --disable-cxx
            --disable-example-progs
            --disable-cpp-progs
            --without-cd-drive
            --without-cd-info
            --without-cdda-player
            --without-cd-read
            --without-iso-info
            --without-iso-read
            --disable-vcd-info
    BUILD_COMMAND ${{MAKE}} -C include
        COMMAND ${{MAKE}} -C lib
    INSTALL_COMMAND ${{MAKE}} -C include install
        COMMAND ${{MAKE}} -C lib install
        COMMAND ${{MAKE}} install-pkgconfigDATA
        COMMAND python3 {h} fix libcdio --prefix ${{MINGW_INSTALL_PREFIX}}
    LOG_DOWNLOAD 1 LOG_UPDATE 1 LOG_CONFIGURE 1 LOG_BUILD 1 LOG_INSTALL 1
)

force_rebuild_git(libcdio)
cleanup(libcdio install)
""",
        "libcdio-paranoia": f"""\
ExternalProject_Add(libcdio-paranoia
    DEPENDS
        libcdio
    GIT_REPOSITORY https://github.com/libcdio/libcdio-paranoia.git
    SOURCE_DIR ${{SOURCE_LOCATION}}
    GIT_CLONE_FLAGS "--filter=tree:0"
    UPDATE_COMMAND ""
    CONFIGURE_COMMAND bash -c "cd '<SOURCE_DIR>' && mkdir -p m4 && autoreconf -fiv"
        COMMAND ${{EXEC}} CONF=1 <SOURCE_DIR>/configure
            --host=${{TARGET_ARCH}}
            --prefix=${{MINGW_INSTALL_PREFIX}}
            --enable-static
            --disable-shared
            --disable-cxx
            --disable-example-progs
            --without-cd-paranoia
            --disable-vcd-info
    BUILD_COMMAND ${{MAKE}} -C include
        COMMAND ${{MAKE}} -C lib
    INSTALL_COMMAND ${{MAKE}} -C include install
        COMMAND ${{MAKE}} -C lib install
        COMMAND ${{MAKE}} install-pkgconfigDATA
        COMMAND python3 {h} fix libcdio --prefix ${{MINGW_INSTALL_PREFIX}}
    LOG_DOWNLOAD 1 LOG_UPDATE 1 LOG_CONFIGURE 1 LOG_BUILD 1 LOG_INSTALL 1
)

force_rebuild_git(libcdio-paranoia)
cleanup(libcdio-paranoia install)
""",
        "flite": f"""\
ExternalProject_Add(flite
    GIT_REPOSITORY https://github.com/festvox/flite.git
    SOURCE_DIR ${{SOURCE_LOCATION}}
    GIT_CLONE_FLAGS "--filter=tree:0"
    UPDATE_COMMAND ""
    CONFIGURE_COMMAND ""
    BUILD_COMMAND ${{EXEC}} python3 {h} build_flite
        --src <SOURCE_DIR>
        --build <BINARY_DIR>
        --prefix ${{MINGW_INSTALL_PREFIX}}
        --jobs ${{MAKEJOBS}}
    INSTALL_COMMAND ""
    LOG_DOWNLOAD 1 LOG_UPDATE 1 LOG_CONFIGURE 1 LOG_BUILD 1 LOG_INSTALL 1
)

force_rebuild_git(flite)
cleanup(flite install)
""",
        "lv2": f"""\
ExternalProject_Add(lv2
    GIT_REPOSITORY https://gitlab.com/lv2/lv2.git
    GIT_TAG main
    SOURCE_DIR ${{SOURCE_LOCATION}}
    GIT_CLONE_FLAGS "--filter=tree:0"
    UPDATE_COMMAND ""
    CONFIGURE_COMMAND ${{EXEC}} CONF=1 python3 {h} meson_setup
        --src <SOURCE_DIR>
        --build <BINARY_DIR>
        --prefix ${{MINGW_INSTALL_PREFIX}}
        --cross ${{MESON_CROSS}}
        --opt docs=disabled
        --opt tests=disabled
        --opt plugins=disabled
    BUILD_COMMAND ${{EXEC}} ninja -C <BINARY_DIR>
    INSTALL_COMMAND ${{EXEC}} ninja -C <BINARY_DIR> install
    LOG_DOWNLOAD 1 LOG_UPDATE 1 LOG_CONFIGURE 1 LOG_BUILD 1 LOG_INSTALL 1
)

force_rebuild_git(lv2)
force_meson_configure(lv2)
cleanup(lv2 install)
""",
        "zix": f"""\
ExternalProject_Add(zix
    GIT_REPOSITORY https://gitlab.com/drobilla/zix.git
    GIT_TAG main
    SOURCE_DIR ${{SOURCE_LOCATION}}
    GIT_CLONE_FLAGS "--filter=tree:0"
    UPDATE_COMMAND ""
    CONFIGURE_COMMAND ${{EXEC}} CONF=1 python3 {h} meson_setup
        --src <SOURCE_DIR>
        --build <BINARY_DIR>
        --prefix ${{MINGW_INSTALL_PREFIX}}
        --cross ${{MESON_CROSS}}
        --opt docs=disabled
        --opt tests=disabled
        --opt tests_cpp=disabled
        --opt benchmarks=disabled
    BUILD_COMMAND ${{EXEC}} ninja -C <BINARY_DIR>
    INSTALL_COMMAND ${{EXEC}} ninja -C <BINARY_DIR> install
        COMMAND python3 {h} fix lv2 --prefix ${{MINGW_INSTALL_PREFIX}}
    LOG_DOWNLOAD 1 LOG_UPDATE 1 LOG_CONFIGURE 1 LOG_BUILD 1 LOG_INSTALL 1
)

force_rebuild_git(zix)
force_meson_configure(zix)
cleanup(zix install)
""",
        "serd": f"""\
ExternalProject_Add(serd
    DEPENDS
        zix
    GIT_REPOSITORY https://gitlab.com/drobilla/serd.git
    GIT_TAG main
    SOURCE_DIR ${{SOURCE_LOCATION}}
    GIT_CLONE_FLAGS "--filter=tree:0"
    UPDATE_COMMAND ""
    CONFIGURE_COMMAND ${{EXEC}} CONF=1 python3 {h} meson_setup
        --src <SOURCE_DIR>
        --build <BINARY_DIR>
        --prefix ${{MINGW_INSTALL_PREFIX}}
        --cross ${{MESON_CROSS}}
        --opt docs=disabled
        --opt tests=disabled
        --opt tools=disabled
    BUILD_COMMAND ${{EXEC}} ninja -C <BINARY_DIR>
    INSTALL_COMMAND ${{EXEC}} ninja -C <BINARY_DIR> install
        COMMAND python3 {h} fix lv2 --prefix ${{MINGW_INSTALL_PREFIX}}
    LOG_DOWNLOAD 1 LOG_UPDATE 1 LOG_CONFIGURE 1 LOG_BUILD 1 LOG_INSTALL 1
)

force_rebuild_git(serd)
force_meson_configure(serd)
cleanup(serd install)
""",
        "sord": f"""\
ExternalProject_Add(sord
    DEPENDS
        zix
        serd
    GIT_REPOSITORY https://gitlab.com/drobilla/sord.git
    GIT_TAG main
    SOURCE_DIR ${{SOURCE_LOCATION}}
    GIT_CLONE_FLAGS "--filter=tree:0"
    UPDATE_COMMAND ""
    CONFIGURE_COMMAND ${{EXEC}} CONF=1 python3 {h} meson_setup
        --src <SOURCE_DIR>
        --build <BINARY_DIR>
        --prefix ${{MINGW_INSTALL_PREFIX}}
        --cross ${{MESON_CROSS}}
        --opt docs=disabled
        --opt tests=disabled
        --opt tools=disabled
    BUILD_COMMAND ${{EXEC}} ninja -C <BINARY_DIR>
    INSTALL_COMMAND ${{EXEC}} ninja -C <BINARY_DIR> install
        COMMAND python3 {h} fix lv2 --prefix ${{MINGW_INSTALL_PREFIX}}
    LOG_DOWNLOAD 1 LOG_UPDATE 1 LOG_CONFIGURE 1 LOG_BUILD 1 LOG_INSTALL 1
)

force_rebuild_git(sord)
force_meson_configure(sord)
cleanup(sord install)
""",
        "sratom": f"""\
ExternalProject_Add(sratom
    DEPENDS
        lv2
        serd
        sord
    GIT_REPOSITORY https://gitlab.com/lv2/sratom.git
    GIT_TAG main
    SOURCE_DIR ${{SOURCE_LOCATION}}
    GIT_CLONE_FLAGS "--filter=tree:0"
    UPDATE_COMMAND ""
    CONFIGURE_COMMAND ${{EXEC}} CONF=1 python3 {h} meson_setup
        --src <SOURCE_DIR>
        --build <BINARY_DIR>
        --prefix ${{MINGW_INSTALL_PREFIX}}
        --cross ${{MESON_CROSS}}
        --opt docs=disabled
        --opt tests=disabled
    BUILD_COMMAND ${{EXEC}} ninja -C <BINARY_DIR>
    INSTALL_COMMAND ${{EXEC}} ninja -C <BINARY_DIR> install
        COMMAND python3 {h} fix lv2 --prefix ${{MINGW_INSTALL_PREFIX}}
    LOG_DOWNLOAD 1 LOG_UPDATE 1 LOG_CONFIGURE 1 LOG_BUILD 1 LOG_INSTALL 1
)

force_rebuild_git(sratom)
force_meson_configure(sratom)
cleanup(sratom install)
""",
        "lilv": f"""\
ExternalProject_Add(lilv
    DEPENDS
        lv2
        zix
        serd
        sord
        sratom
    GIT_REPOSITORY https://gitlab.com/lv2/lilv.git
    GIT_TAG main
    SOURCE_DIR ${{SOURCE_LOCATION}}
    GIT_CLONE_FLAGS "--filter=tree:0"
    UPDATE_COMMAND ""
    CONFIGURE_COMMAND ${{EXEC}} CONF=1 python3 {h} meson_setup
        --src <SOURCE_DIR>
        --build <BINARY_DIR>
        --prefix ${{MINGW_INSTALL_PREFIX}}
        --cross ${{MESON_CROSS}}
        --opt docs=disabled
        --opt tests=disabled
        --opt tools=disabled
        --opt bindings_py=disabled
    BUILD_COMMAND ${{EXEC}} ninja -C <BINARY_DIR>
    INSTALL_COMMAND ${{EXEC}} ninja -C <BINARY_DIR> install
        COMMAND python3 {h} fix lv2 --prefix ${{MINGW_INSTALL_PREFIX}}
    LOG_DOWNLOAD 1 LOG_UPDATE 1 LOG_CONFIGURE 1 LOG_BUILD 1 LOG_INSTALL 1
)

force_rebuild_git(lilv)
force_meson_configure(lilv)
cleanup(lilv install)
""",
        "libffi": """\
ExternalProject_Add(libffi
    GIT_REPOSITORY https://github.com/libffi/libffi.git
    SOURCE_DIR ${SOURCE_LOCATION}
    GIT_CLONE_FLAGS "--filter=tree:0"
    UPDATE_COMMAND ""
    CONFIGURE_COMMAND bash -c "cd '<SOURCE_DIR>' && autoreconf -fiv"
        COMMAND ${EXEC} CONF=1 <SOURCE_DIR>/configure
            --host=${TARGET_ARCH}
            --prefix=${MINGW_INSTALL_PREFIX}
            --enable-static
            --disable-shared
            --disable-docs
    BUILD_COMMAND ${MAKE}
    INSTALL_COMMAND ${MAKE} install
    LOG_DOWNLOAD 1 LOG_UPDATE 1 LOG_CONFIGURE 1 LOG_BUILD 1 LOG_INSTALL 1
)

force_rebuild_git(libffi)
cleanup(libffi install)
""",
        "pcre2": f"""\
ExternalProject_Add(pcre2
    GIT_REPOSITORY https://github.com/PCRE2Project/pcre2.git
    GIT_TAG main
    SOURCE_DIR ${{SOURCE_LOCATION}}
    GIT_CLONE_FLAGS "--filter=tree:0"
    UPDATE_COMMAND ""
    CONFIGURE_COMMAND ${{EXEC}} CONF=1 cmake -H<SOURCE_DIR> -B<BINARY_DIR>
        -G Ninja
        -DCMAKE_BUILD_TYPE=Release
        -DCMAKE_TOOLCHAIN_FILE=${{TOOLCHAIN_FILE}}
        -DCMAKE_INSTALL_PREFIX=${{MINGW_INSTALL_PREFIX}}
        -DCMAKE_FIND_ROOT_PATH=${{MINGW_INSTALL_PREFIX}}
        -DCMAKE_POLICY_VERSION_MINIMUM=3.5
        -DBUILD_SHARED_LIBS=OFF
        -DBUILD_STATIC_LIBS=ON
        -DPCRE2_BUILD_PCRE2GREP=OFF
        -DPCRE2_BUILD_TESTS=OFF
    BUILD_COMMAND ${{EXEC}} ninja -C <BINARY_DIR>
    INSTALL_COMMAND ${{EXEC}} ninja -C <BINARY_DIR> install
        COMMAND python3 {h} fix pcre2 --prefix ${{MINGW_INSTALL_PREFIX}}
    LOG_DOWNLOAD 1 LOG_UPDATE 1 LOG_CONFIGURE 1 LOG_BUILD 1 LOG_INSTALL 1
)

force_rebuild_git(pcre2)
cleanup(pcre2 install)
""",
        "proxy-libintl": f"""\
ExternalProject_Add(proxy-libintl
    GIT_REPOSITORY https://github.com/frida/proxy-libintl.git
    SOURCE_DIR ${{SOURCE_LOCATION}}
    GIT_CLONE_FLAGS "--filter=tree:0"
    UPDATE_COMMAND ""
    CONFIGURE_COMMAND ${{EXEC}} CONF=1 python3 {h} meson_setup
        --src <SOURCE_DIR>
        --build <BINARY_DIR>
        --prefix ${{MINGW_INSTALL_PREFIX}}
        --cross ${{MESON_CROSS}}
    BUILD_COMMAND ${{EXEC}} ninja -C <BINARY_DIR>
    INSTALL_COMMAND ${{EXEC}} ninja -C <BINARY_DIR> install
        COMMAND python3 {h} fix proxy-libintl --prefix ${{MINGW_INSTALL_PREFIX}}
    LOG_DOWNLOAD 1 LOG_UPDATE 1 LOG_CONFIGURE 1 LOG_BUILD 1 LOG_INSTALL 1
)

force_rebuild_git(proxy-libintl)
force_meson_configure(proxy-libintl)
cleanup(proxy-libintl install)
""",
        "glib": f"""\
ExternalProject_Add(glib
    DEPENDS
        zlib
        libffi
        pcre2
        libiconv
        proxy-libintl
    GIT_REPOSITORY https://github.com/GNOME/glib.git
    GIT_TAG main
    SOURCE_DIR ${{SOURCE_LOCATION}}
    GIT_CLONE_FLAGS "--filter=tree:0"
    UPDATE_COMMAND ""
    CONFIGURE_COMMAND ${{EXEC}} CONF=1 python3 {h} meson_setup
        --src <SOURCE_DIR>
        --build <BINARY_DIR>
        --prefix ${{MINGW_INSTALL_PREFIX}}
        --cross ${{MESON_CROSS}}
        --c-def G_INTL_STATIC_COMPILATION
        --opt tests=false
        --opt nls=disabled
        --opt glib_debug=disabled
        --opt libmount=disabled
        --opt selinux=disabled
        --opt introspection=disabled
        --opt sysprof=disabled
        --opt man-pages=disabled
        --opt documentation=false
        --opt bsdsymbolic=false
        --opt dtrace=false
        --opt systemtap=false
    BUILD_COMMAND ${{EXEC}} ninja -C <BINARY_DIR>
    INSTALL_COMMAND ${{EXEC}} ninja -C <BINARY_DIR> install
        COMMAND python3 {h} fix glib --prefix ${{MINGW_INSTALL_PREFIX}}
    LOG_DOWNLOAD 1 LOG_UPDATE 1 LOG_CONFIGURE 1 LOG_BUILD 1 LOG_INSTALL 1
)

force_rebuild_git(glib)
force_meson_configure(glib)
cleanup(glib install)
""",
        "pixman": f"""\
ExternalProject_Add(pixman
    GIT_REPOSITORY https://gitlab.freedesktop.org/pixman/pixman.git
    SOURCE_DIR ${{SOURCE_LOCATION}}
    GIT_CLONE_FLAGS "--filter=tree:0"
    UPDATE_COMMAND ""
    CONFIGURE_COMMAND ${{EXEC}} CONF=1 python3 {h} meson_setup
        --src <SOURCE_DIR>
        --build <BINARY_DIR>
        --prefix ${{MINGW_INSTALL_PREFIX}}
        --cross ${{MESON_CROSS}}
        --opt tests=disabled
        --opt demos=disabled
        --opt gtk=disabled
        --opt openmp=disabled
    BUILD_COMMAND ${{EXEC}} ninja -C <BINARY_DIR>
    INSTALL_COMMAND ${{EXEC}} ninja -C <BINARY_DIR> install
    LOG_DOWNLOAD 1 LOG_UPDATE 1 LOG_CONFIGURE 1 LOG_BUILD 1 LOG_INSTALL 1
)

force_rebuild_git(pixman)
force_meson_configure(pixman)
cleanup(pixman install)
""",
        "cairo": f"""\
ExternalProject_Add(cairo
    DEPENDS
        zlib
        libpng
        pixman
        freetype2
        fontconfig
        glib
    GIT_REPOSITORY https://gitlab.freedesktop.org/cairo/cairo.git
    SOURCE_DIR ${{SOURCE_LOCATION}}
    GIT_CLONE_FLAGS "--filter=tree:0"
    UPDATE_COMMAND ""
    CONFIGURE_COMMAND ${{EXEC}} CONF=1 python3 {h} meson_setup
        --src <SOURCE_DIR>
        --build <BINARY_DIR>
        --prefix ${{MINGW_INSTALL_PREFIX}}
        --cross ${{MESON_CROSS}}
        --c-def CAIRO_WIN32_STATIC_BUILD
        --opt freetype=enabled
        --opt fontconfig=enabled
        --opt glib=enabled
        --opt png=enabled
        --opt zlib=enabled
        --opt tests=disabled
        --opt spectre=disabled
        --opt symbol-lookup=disabled
        --opt tee=disabled
        --opt xcb=disabled
        --opt xlib=disabled
        --opt dwrite=disabled
        --opt gtk2-utils=disabled
        --opt gtk_doc=false
    BUILD_COMMAND ${{EXEC}} ninja -C <BINARY_DIR>
    INSTALL_COMMAND ${{EXEC}} ninja -C <BINARY_DIR> install
        COMMAND python3 {h} fix cairo --prefix ${{MINGW_INSTALL_PREFIX}}
    LOG_DOWNLOAD 1 LOG_UPDATE 1 LOG_CONFIGURE 1 LOG_BUILD 1 LOG_INSTALL 1
)

force_rebuild_git(cairo)
force_meson_configure(cairo)
cleanup(cairo install)
""",
        "lensfun": f"""\
ExternalProject_Add(lensfun
    DEPENDS
        glib
    GIT_REPOSITORY https://github.com/lensfun/lensfun.git
    SOURCE_DIR ${{SOURCE_LOCATION}}
    GIT_CLONE_FLAGS "--filter=tree:0"
    UPDATE_COMMAND ""
    CONFIGURE_COMMAND ${{EXEC}} CONF=1 cmake -H<SOURCE_DIR> -B<BINARY_DIR>
        -G Ninja
        -DCMAKE_BUILD_TYPE=Release
        -DCMAKE_TOOLCHAIN_FILE=${{TOOLCHAIN_FILE}}
        -DCMAKE_INSTALL_PREFIX=${{MINGW_INSTALL_PREFIX}}
        -DCMAKE_FIND_ROOT_PATH=${{MINGW_INSTALL_PREFIX}}
        -DCMAKE_POLICY_VERSION_MINIMUM=3.5
        -DCMAKE_INSTALL_DATAROOTDIR=share
        -DBUILD_STATIC=ON
        -DBUILD_TESTS=OFF
        -DBUILD_LENSTOOL=OFF
        -DBUILD_DOC=OFF
        -DINSTALL_PYTHON_MODULE=OFF
        -DINSTALL_HELPER_SCRIPTS=OFF
        -DBUILD_FOR_SSE=ON
        -DBUILD_FOR_SSE2=ON
    BUILD_COMMAND ${{EXEC}} ninja -C <BINARY_DIR>
    INSTALL_COMMAND ${{EXEC}} ninja -C <BINARY_DIR> install
        COMMAND python3 {h} fix lensfun --prefix ${{MINGW_INSTALL_PREFIX}}
    LOG_DOWNLOAD 1 LOG_UPDATE 1 LOG_CONFIGURE 1 LOG_BUILD 1 LOG_INSTALL 1
)

force_rebuild_git(lensfun)
cleanup(lensfun install)
""",
        "pango": f"""\
ExternalProject_Add(pango
    DEPENDS
        glib
        cairo
        harfbuzz
        fribidi
        fontconfig
        freetype2
    GIT_REPOSITORY https://github.com/GNOME/pango.git
    GIT_TAG main
    SOURCE_DIR ${{SOURCE_LOCATION}}
    GIT_CLONE_FLAGS "--filter=tree:0"
    UPDATE_COMMAND ""
    CONFIGURE_COMMAND ${{EXEC}} CONF=1 python3 {h} meson_setup
        --src <SOURCE_DIR>
        --build <BINARY_DIR>
        --prefix ${{MINGW_INSTALL_PREFIX}}
        --cross ${{MESON_CROSS}}
        --opt introspection=disabled
        --opt gtk_doc=false
        --opt documentation=false
        --opt build-testsuite=false
        --opt build-examples=false
        --opt fontconfig=enabled
        --opt freetype=enabled
    BUILD_COMMAND ${{EXEC}} ninja -C <BINARY_DIR>
    INSTALL_COMMAND ${{EXEC}} ninja -C <BINARY_DIR> install
    LOG_DOWNLOAD 1 LOG_UPDATE 1 LOG_CONFIGURE 1 LOG_BUILD 1 LOG_INSTALL 1
)

force_rebuild_git(pango)
force_meson_configure(pango)
cleanup(pango install)
""",
        "gdk-pixbuf": f"""\
ExternalProject_Add(gdk-pixbuf
    DEPENDS
        glib
        libpng
        libjpeg
        zlib
    GIT_REPOSITORY https://github.com/GNOME/gdk-pixbuf.git
    SOURCE_DIR ${{SOURCE_LOCATION}}
    GIT_CLONE_FLAGS "--filter=tree:0"
    UPDATE_COMMAND ""
    CONFIGURE_COMMAND ${{EXEC}} CONF=1 python3 {h} meson_setup
        --src <SOURCE_DIR>
        --build <BINARY_DIR>
        --prefix ${{MINGW_INSTALL_PREFIX}}
        --cross ${{MESON_CROSS}}
        --opt builtin_loaders=png,jpeg
        --opt png=enabled
        --opt jpeg=enabled
        --opt tiff=disabled
        --opt gif=disabled
        --opt others=disabled
        --opt man=false
        --opt documentation=false
        --opt gtk_doc=false
        --opt introspection=disabled
        --opt tests=false
        --opt installed_tests=false
        --opt relocatable=false
        --opt gio_sniffing=false
        --opt glycin=disabled
        --opt android=disabled
        --opt thumbnailer=disabled
        --opt native_windows_loaders=false
    BUILD_COMMAND ${{EXEC}} ninja -C <BINARY_DIR>
    INSTALL_COMMAND ${{EXEC}} ninja -C <BINARY_DIR> install
    LOG_DOWNLOAD 1 LOG_UPDATE 1 LOG_CONFIGURE 1 LOG_BUILD 1 LOG_INSTALL 1
)

force_rebuild_git(gdk-pixbuf)
force_meson_configure(gdk-pixbuf)
cleanup(gdk-pixbuf install)
""",
        "librsvg": f"""\
ExternalProject_Add(librsvg
    DEPENDS
        glib
        cairo
        pango
        gdk-pixbuf
        libxml2
        harfbuzz
        freetype2
        fontconfig
        rustup
    GIT_REPOSITORY https://github.com/GNOME/librsvg.git
    GIT_TAG main
    SOURCE_DIR ${{SOURCE_LOCATION}}
    GIT_CLONE_FLAGS "--filter=tree:0"
    UPDATE_COMMAND ""
    CONFIGURE_COMMAND ""
    BUILD_COMMAND ${{EXEC}} LD_PRELOAD= python3 {h} build_librsvg
        --src <SOURCE_DIR>
        --build <BINARY_DIR>
        --prefix ${{MINGW_INSTALL_PREFIX}}
        --cross ${{MESON_CROSS}}
        --rustup ${{RUSTUP_LOCATION}}
        --jobs ${{MAKEJOBS}}
    INSTALL_COMMAND ""
    LOG_DOWNLOAD 1 LOG_UPDATE 1 LOG_CONFIGURE 1 LOG_BUILD 1 LOG_INSTALL 1
)

force_rebuild_git(librsvg)
cleanup(librsvg install)
""",
        "imath": """\
ExternalProject_Add(imath
    GIT_REPOSITORY https://github.com/AcademySoftwareFoundation/Imath.git
    GIT_TAG main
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
        -DBUILD_TESTING=OFF
        -DPYTHON=OFF
        -DDOCS=OFF
    BUILD_COMMAND ${EXEC} ninja -C <BINARY_DIR>
    INSTALL_COMMAND ${EXEC} ninja -C <BINARY_DIR> install
    LOG_DOWNLOAD 1 LOG_UPDATE 1 LOG_CONFIGURE 1 LOG_BUILD 1 LOG_INSTALL 1
)

force_rebuild_git(imath)
cleanup(imath install)
""",
        "yaml-cpp": """\
ExternalProject_Add(yaml-cpp
    GIT_REPOSITORY https://github.com/jbeder/yaml-cpp.git
    SOURCE_DIR ${SOURCE_LOCATION}
    GIT_CLONE_FLAGS "--filter=tree:0"
    UPDATE_COMMAND ""
    CONFIGURE_COMMAND ${EXEC} CONF=1 cmake -H<SOURCE_DIR> -B<BINARY_DIR>
        -G Ninja
        -DCMAKE_BUILD_TYPE=Release
        -DCMAKE_TOOLCHAIN_FILE=${TOOLCHAIN_FILE}
        -DCMAKE_INSTALL_PREFIX=${MINGW_INSTALL_PREFIX}
        -DCMAKE_FIND_ROOT_PATH=${MINGW_INSTALL_PREFIX}
        -DCMAKE_POLICY_VERSION_MINIMUM=3.5
        -DBUILD_SHARED_LIBS=OFF
        -DYAML_BUILD_SHARED_LIBS=OFF
        -DYAML_CPP_BUILD_TESTS=OFF
        -DYAML_CPP_BUILD_TOOLS=OFF
        -DYAML_CPP_BUILD_CONTRIB=OFF
        -DYAML_CPP_INSTALL=ON
    BUILD_COMMAND ${EXEC} ninja -C <BINARY_DIR>
    INSTALL_COMMAND ${EXEC} ninja -C <BINARY_DIR> install
    LOG_DOWNLOAD 1 LOG_UPDATE 1 LOG_CONFIGURE 1 LOG_BUILD 1 LOG_INSTALL 1
)

force_rebuild_git(yaml-cpp)
cleanup(yaml-cpp install)
""",
        "pystring": f"""\
ExternalProject_Add(pystring
    GIT_REPOSITORY https://github.com/imageworks/pystring.git
    SOURCE_DIR ${{SOURCE_LOCATION}}
    GIT_CLONE_FLAGS "--filter=tree:0"
    UPDATE_COMMAND ""
    CONFIGURE_COMMAND ""
    BUILD_COMMAND ${{EXEC}} python3 {h} build_pystring
        --src <SOURCE_DIR>
        --build <BINARY_DIR>
        --prefix ${{MINGW_INSTALL_PREFIX}}
    INSTALL_COMMAND ""
    LOG_DOWNLOAD 1 LOG_UPDATE 1 LOG_CONFIGURE 1 LOG_BUILD 1 LOG_INSTALL 1
)

force_rebuild_git(pystring)
cleanup(pystring install)
""",
        "minizip-ng": """\
ExternalProject_Add(minizip-ng
    DEPENDS
        zlib
    GIT_REPOSITORY https://github.com/zlib-ng/minizip-ng.git
    GIT_TAG develop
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
        -DMZ_COMPAT=OFF
        -DMZ_ZLIB=ON
        -DMZ_BZIP2=OFF
        -DMZ_LZMA=OFF
        -DMZ_PPMD=OFF
        -DMZ_ZSTD=OFF
        -DMZ_OPENSSL=OFF
        -DMZ_WZAES=OFF
        -DMZ_PKCRYPT=OFF
        -DMZ_SIGNING=OFF
        -DMZ_FETCH_LIBS=OFF
        -DMZ_ICONV=OFF
        -DMZ_LIBBSD=OFF
        -DMZ_BUILD_TESTS=OFF
        -DMZ_BUILD_UNIT_TESTS=OFF
    BUILD_COMMAND ${EXEC} ninja -C <BINARY_DIR>
    INSTALL_COMMAND ${EXEC} ninja -C <BINARY_DIR> install
    LOG_DOWNLOAD 1 LOG_UPDATE 1 LOG_CONFIGURE 1 LOG_BUILD 1 LOG_INSTALL 1
)

force_rebuild_git(minizip-ng)
cleanup(minizip-ng install)
""",
        "opencolorio": f"""\
ExternalProject_Add(opencolorio
    DEPENDS
        expat
        zlib
        lcms2
        imath
        yaml-cpp
        pystring
        minizip-ng
    GIT_REPOSITORY https://github.com/AcademySoftwareFoundation/OpenColorIO.git
    GIT_TAG main
    SOURCE_DIR ${{SOURCE_LOCATION}}
    GIT_CLONE_FLAGS "--filter=tree:0"
    UPDATE_COMMAND ""
    CONFIGURE_COMMAND sed -i "s/Platform::filenameToUTF(filepath), mode/Platform::filenameToUTF(filepath).c_str(), mode/" <SOURCE_DIR>/src/OpenColorIO/transforms/FileTransform.cpp
        COMMAND ${{EXEC}} CONF=1 cmake -H<SOURCE_DIR> -B<BINARY_DIR>
        -G Ninja
        -DCMAKE_BUILD_TYPE=Release
        -DCMAKE_TOOLCHAIN_FILE=${{TOOLCHAIN_FILE}}
        -DCMAKE_INSTALL_PREFIX=${{MINGW_INSTALL_PREFIX}}
        -DCMAKE_FIND_ROOT_PATH=${{MINGW_INSTALL_PREFIX}}
        -DBUILD_SHARED_LIBS=OFF
        -DOCIO_INSTALL_EXT_PACKAGES=NONE
        -DOCIO_BUILD_APPS=OFF
        -DOCIO_BUILD_TESTS=OFF
        -DOCIO_BUILD_GPU_TESTS=OFF
        -DOCIO_BUILD_PYTHON=OFF
        -DOCIO_BUILD_DOCS=OFF
        -DOCIO_BUILD_JAVA=OFF
        -DOCIO_WARNING_AS_ERROR=OFF
        -DOCIO_USE_SSE2NEON=OFF
        -Dpystring_ROOT=${{MINGW_INSTALL_PREFIX}}
        -Dpystring_INCLUDE_DIR=${{MINGW_INSTALL_PREFIX}}/include
        -Dpystring_LIBRARY=${{MINGW_INSTALL_PREFIX}}/lib/libpystring.a
        -DImath_ROOT=${{MINGW_INSTALL_PREFIX}}
        -Dyaml-cpp_ROOT=${{MINGW_INSTALL_PREFIX}}
        -Dminizip-ng_ROOT=${{MINGW_INSTALL_PREFIX}}
        -DEXPAT_ROOT=${{MINGW_INSTALL_PREFIX}}
        -Dlcms2_ROOT=${{MINGW_INSTALL_PREFIX}}
        -DZLIB_USE_STATIC_LIBS=ON
    BUILD_COMMAND ${{EXEC}} ninja -C <BINARY_DIR>
    INSTALL_COMMAND ${{EXEC}} ninja -C <BINARY_DIR> install
        COMMAND python3 {h} fix opencolorio --prefix ${{MINGW_INSTALL_PREFIX}}
    LOG_DOWNLOAD 1 LOG_UPDATE 1 LOG_CONFIGURE 1 LOG_BUILD 1 LOG_INSTALL 1
)

force_rebuild_git(opencolorio)
cleanup(opencolorio install)
""",
        "whisper": f"""\
ExternalProject_Add(whisper
    DEPENDS
        vulkan
    GIT_REPOSITORY https://github.com/ggml-org/whisper.cpp.git
    SOURCE_DIR ${{SOURCE_LOCATION}}
    GIT_CLONE_FLAGS "--filter=tree:0"
    UPDATE_COMMAND ""
    CONFIGURE_COMMAND ""
    BUILD_COMMAND ${{EXEC}} python3 {h} build_whisper
        --src <SOURCE_DIR>
        --build <BINARY_DIR>
        --prefix ${{MINGW_INSTALL_PREFIX}}
        --toolchain ${{TOOLCHAIN_FILE}}
        --arch ${{GCC_ARCH}}
        --vulkan {whisper_vulkan_mode}
        --jobs ${{MAKEJOBS}}
    INSTALL_COMMAND ""
    LOG_DOWNLOAD 1 LOG_UPDATE 1 LOG_CONFIGURE 1 LOG_BUILD 1 LOG_INSTALL 1
)

force_rebuild_git(whisper)
cleanup(whisper install)
""",
    }


LIBSODIUM_OVERRIDE_RECIPE = """\
ExternalProject_Add(libsodium
    GIT_REPOSITORY https://github.com/jedisct1/libsodium.git
    GIT_TAG 1.0.20-FINAL
    SOURCE_DIR ${SOURCE_LOCATION}
    GIT_CLONE_FLAGS "--filter=tree:0"
    UPDATE_COMMAND ""
    CONFIGURE_COMMAND ${EXEC} <SOURCE_DIR>/autogen.sh -s -b && CONF=1 <SOURCE_DIR>/configure
        --host=${TARGET_ARCH}
        --prefix=${MINGW_INSTALL_PREFIX}
        --enable-static
        --disable-shared
        "CPPFLAGS='-U_FORTIFY_SOURCE -D_FORTIFY_SOURCE=0'"
    BUILD_COMMAND ${MAKE}
    INSTALL_COMMAND ${MAKE} install
    BUILD_IN_SOURCE 1
    LOG_DOWNLOAD 1 LOG_UPDATE 1 LOG_CONFIGURE 1 LOG_BUILD 1 LOG_INSTALL 1
)
"""


def write_text_lf(path: Path, content: str) -> None:
    normalized = content.replace("\r\n", "\n").replace("\r", "\n")
    if path.is_file() and path.read_text(encoding="utf-8") == normalized:
        return
    path.write_text(normalized, encoding="utf-8", newline="\n")


def patch_packages_cmakelists(
    path: Path,
    packages_dir: Path,
    active_pkgs: list[str],
    remove_all: bool,
) -> None:
    text = path.read_text(encoding="utf-8").replace("\r\n", "\n")
    ep_match = re.search(r"(list\s*\(\s*APPEND\s+ep\b[\s\S]*?\n\))", text)
    if not ep_match:
        raise RuntimeError(f"Could not locate list(APPEND ep ...) block in {path}")

    ep_block = ep_match.group(1)
    anchor = "    ffmpeg\n"
    if anchor not in ep_block:
        raise RuntimeError(f"Anchor {anchor!r} not found in list(APPEND ep ...) of {path}")

    wave3_set = set(WAVE3_TOPOLOGY)
    pre_lines = [
        ln for ln in ep_block.splitlines(keepends=True)
        if ln.strip() not in wave3_set
    ]
    ff_line_idx = next(i for i, ln in enumerate(pre_lines) if ln == anchor)

    if not remove_all and active_pkgs:
        # Insert any relocated upstream deps right before trailing Wave1/Wave2/VMAF overlays
        reloc_idx = ff_line_idx
        while reloc_idx > 0 and (pre_lines[reloc_idx - 1].strip() in PRIOR_OVERLAY_PKGS or not pre_lines[reloc_idx - 1].strip()):
            reloc_idx -= 1

        before_names = {ln.strip() for ln in pre_lines[:reloc_idx] if ln.strip()}
        after_lines = pre_lines[ff_line_idx:]
        after_names = {ln.strip() for ln in after_lines if ln.strip()}

        ensure_lines: list[str] = []
        relocated: set[str] = set()
        for upkg in UPSTREAM_ENSURE_BEFORE_FFMPEG:
            if not (packages_dir / f"{upkg}.cmake").is_file():
                continue
            if upkg not in before_names:
                ensure_lines.append(f"    {upkg}\n")
                relocated.add(upkg)

        # Strip duplicates from overlay window or post-ffmpeg tail when placing above reloc_idx
        mid_lines = [ln for ln in pre_lines[reloc_idx:ff_line_idx] if ln.strip() not in relocated]
        kept_after = [ln for ln in after_lines if ln.strip() not in relocated]
        wave3_lines = [f"    {pkg}\n" for pkg in active_pkgs]
        new_lines = pre_lines[:reloc_idx] + ensure_lines + mid_lines + wave3_lines + kept_after
        new_ep = "".join(new_lines)
    else:
        new_ep = "".join(pre_lines)

    updated = text[:ep_match.start(1)] + new_ep + text[ep_match.end(1):]
    write_text_lf(path, updated)


def patch_ffmpeg_cmake(
    path: Path,
    helper_path: str,
    active_deps: list[str],
    active_flags: list[str],
) -> None:
    text = path.read_text(encoding="utf-8").replace("\r\n", "\n")

    # 1. Manage DEPENDS block idempotently
    dep_match = re.search(
        r"(ExternalProject_Add\(ffmpeg\s*\n\s*DEPENDS\n)(.*?)(\n\s*GIT_REPOSITORY\b)",
        text,
        re.S,
    )
    if not dep_match:
        raise RuntimeError(f"Could not locate DEPENDS block in {path}")

    managed = set(ALL_WAVE3_FFMPEG_DEPS)
    existing_deps = [
        ln for ln in dep_match.group(2).splitlines()
        if ln.strip() and ln.strip() not in managed
    ]
    merged_deps = existing_deps + [f"        {d}" for d in active_deps]
    text = text[:dep_match.start(2)] + "\n".join(merged_deps) + text[dep_match.end(2):]

    # 2. Manage pre-configure curl static .pc hook idempotently
    text = re.sub(
        r"^([ \t]*CONFIGURE_COMMAND\s+)python3\s+\S*wave3_helper\.py\s+fix\s+curl\b[^\n]*\n[ \t]*COMMAND\s+",
        r"\1",
        text,
        flags=re.M,
    )
    if "--enable-libcurl" in active_flags:
        cfg_pat = re.compile(r"^([ \t]*CONFIGURE_COMMAND\s+)(\$\{EXEC\}\s+CONF=1\b)", re.M)
        if not cfg_pat.search(text):
            raise RuntimeError(f"Could not locate CONFIGURE_COMMAND ${{EXEC}} CONF=1 anchor in {path}")
        text = cfg_pat.sub(
            lambda m: f"{m.group(1)}python3 {helper_path} fix curl --prefix ${{MINGW_INSTALL_PREFIX}}\n        COMMAND {m.group(2)}",
            text,
            count=1,
        )

    # 3. Manage --enable-* flags and Rust multi-def ldflag idempotently before BUILD_COMMAND ${MAKE}
    old_rust_multidef_flag = "--extra-ldflags=-Wl,--allow-multiple-definition"
    rust_multidef_flag = "--extra-ldflags=-Wl,--allow-multiple-definition,--exclude-all-symbols"
    managed_flags = set(ALL_WAVE3_FFMPEG_FLAGS) | {old_rust_multidef_flag, rust_multidef_flag}
    filtered_lines = [
        ln for ln in text.splitlines(keepends=True)
        if ln.strip() not in managed_flags
    ]
    text = "".join(filtered_lines)

    if active_flags:
        build_anchor = "    BUILD_COMMAND ${MAKE}\n"
        if build_anchor not in text:
            raise RuntimeError(f"Expected BUILD_COMMAND anchor not found in {path}")
        emit_flags = list(active_flags)
        if "--enable-librsvg" in active_flags:
            emit_flags.append(rust_multidef_flag)
        flag_block = "".join(f"        {fl}\n" for fl in emit_flags)
        text = text.replace(build_anchor, flag_block + build_anchor, 1)

    write_text_lf(path, text)


def main() -> int:
    parser = argparse.ArgumentParser(description="Apply Wave 3 BtbN+Gyan parity overlay to mpv-winbuild-cmake.")
    parser.add_argument("--repo", required=True, type=Path, help="Path to mpv-winbuild-cmake clone")
    parser.add_argument(
        "--helper-path",
        default=Path(__file__).resolve().with_name("wave3_helper.py").as_posix(),
        help="Path to wave3_helper.py inside build environment",
    )
    parser.add_argument("--no-wave3", action="store_true", help="Remove Wave 3 recipes/flags cleanly")
    parser.add_argument("--no-whisper", action="store_true", help="Exclude whisper.cpp")
    parser.add_argument("--no-librsvg", action="store_true", help="Exclude librsvg (+ pango + gdk-pixbuf)")
    parser.add_argument("--no-opencolorio", action="store_true", help="Exclude OpenColorIO stack")
    parser.add_argument("--whisper-cpu-only", action="store_true", help="Build whisper.cpp without Vulkan GPU shaders")
    args = parser.parse_args()

    packages_dir = args.repo / "packages"
    if not packages_dir.is_dir():
        print(f"ERROR: {packages_dir} does not exist.", file=sys.stderr)
        return 1

    active_set: set[str] = set()
    if not args.no_wave3:
        active_set.update(LIB_GROUPS["core"])
        if not args.no_librsvg:
            active_set.update(LIB_GROUPS["librsvg"])
        if not args.no_opencolorio:
            active_set.update(LIB_GROUPS["opencolorio"])
        if not args.no_whisper:
            active_set.update(LIB_GROUPS["whisper"])

    active_pkgs = [p for p in WAVE3_TOPOLOGY if p in active_set]
    vulkan_mode = "off" if args.whisper_cpu_only else "auto"
    recipes = build_recipes(args.helper_path, vulkan_mode)
    assert set(recipes.keys()) == set(WAVE3_TOPOLOGY), "Recipe map out of sync with topology"

    for pkg in WAVE3_TOPOLOGY:
        cm_path = packages_dir / f"{pkg}.cmake"
        if pkg in active_set:
            write_text_lf(cm_path, recipes[pkg])
        elif cm_path.exists():
            cm_path.unlink()

    if "libzmq" in active_set:
        write_text_lf(packages_dir / "libsodium.cmake", LIBSODIUM_OVERRIDE_RECIPE)

    if args.no_wave3:
        active_ffmpeg_deps: list[str] = []
        active_ffmpeg_flags: list[str] = []
    else:
        skip_deps: set[str] = set()
        skip_flags: set[str] = set()
        if args.no_whisper:
            skip_deps.add("whisper")
            skip_flags.add("--enable-whisper")
        if args.no_librsvg:
            skip_deps.add("librsvg")
            skip_flags.add("--enable-librsvg")
        if args.no_opencolorio:
            skip_deps.add("opencolorio")
            skip_flags.add("--enable-libopencolorio")
        active_ffmpeg_deps = [d for d in ALL_WAVE3_FFMPEG_DEPS if d not in skip_deps]
        active_ffmpeg_flags = [f for f in ALL_WAVE3_FFMPEG_FLAGS if f not in skip_flags]

    patch_packages_cmakelists(packages_dir / "CMakeLists.txt", packages_dir, active_pkgs, args.no_wave3)
    patch_ffmpeg_cmake(packages_dir / "ffmpeg.cmake", args.helper_path, active_ffmpeg_deps, active_ffmpeg_flags)

    print(
        f"[wave3-overlay] active_pkgs={len(active_pkgs)}, ffmpeg_flags={len(active_ffmpeg_flags)}, "
        f"whisper={not args.no_whisper and not args.no_wave3} (vulkan={vulkan_mode}), "
        f"librsvg={not args.no_librsvg and not args.no_wave3}, ocio={not args.no_opencolorio and not args.no_wave3}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

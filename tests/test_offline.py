#!/usr/bin/env python3
"""Offline test suite for overlays, scripts, workflows, packaging compliance, and encoding."""

from __future__ import annotations

import json
import hashlib
import importlib.util
import io
import os
from pathlib import Path
import py_compile
import re
import shutil
import stat
import struct
import tarfile
import subprocess
import sys
import tempfile
import textwrap
from types import SimpleNamespace
import unittest
import zipfile
from unittest import mock
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent


def load_script_module(path: Path, module_name: str):
    spec = importlib.util.spec_from_file_location(module_name, path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Could not load {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


def make_minimal_pe64(path: Path, guard_cf: bool = True, valid_cfg_table: bool = True) -> None:
    """Create a valid minimal PE32+ (AMD64) binary with optional GUARD_CF and CFG table."""
    path.parent.mkdir(parents=True, exist_ok=True)
    e_lfanew = 0x80
    buf = bytearray(0x400)
    buf[0:2] = b"MZ"
    struct.pack_into("<I", buf, 0x3C, e_lfanew)
    buf[e_lfanew : e_lfanew + 4] = b"PE\x00\x00"
    coff_off = e_lfanew + 4
    # Machine=0x8664 (AMD64), NumberOfSections=1, SizeOfOptionalHeader=0xF0, Characteristics=0x0022
    struct.pack_into("<HHIIIHH", buf, coff_off, 0x8664, 1, 0, 0, 0, 0xF0, 0x0022)
    opt_off = coff_off + 20
    struct.pack_into("<H", buf, opt_off, 0x020B)  # PE32+
    dll_chars = 0x0020 | 0x0040 | 0x0100  # HIGH_ENTROPY_VA | DYNAMIC_BASE | NX_COMPAT
    if guard_cf:
        dll_chars |= 0x4000  # IMAGE_DLLCHARACTERISTICS_GUARD_CF
    struct.pack_into("<H", buf, opt_off + 70, dll_chars)
    struct.pack_into("<I", buf, opt_off + 108, 16)
    if guard_cf:
        struct.pack_into("<II", buf, opt_off + 112 + 10 * 8, 0x2000, 0x100)
    sec_off = opt_off + 0xF0
    struct.pack_into("<8sIIII", buf, sec_off, b".rdata\x00\x00", 0x200, 0x2000, 0x200, 0x200)
    if guard_cf:
        struct.pack_into("<I", buf, 0x200, 0x100)
        if valid_cfg_table:
            struct.pack_into("<QQQQI", buf, 0x200 + 0x70, 0x140002100, 0, 0x140002120, 1, 0x00000500)
        else:
            struct.pack_into("<QQQQI", buf, 0x200 + 0x70, 0, 0, 0, 0, 0)
    path.write_bytes(bytes(buf))


def add_pe_import(path: Path, dll_name: str, delay: bool = False) -> None:
    buf = bytearray(path.read_bytes())
    pe_offset = struct.unpack_from("<I", buf, 0x3C)[0]
    optional_offset = pe_offset + 24
    directory_base = optional_offset + 112
    struct.pack_into("<I", buf, optional_offset + 108, 16)
    if delay:
        descriptor_rva, descriptor_offset, name_rva, name_offset = 0x2140, 0x340, 0x2180, 0x380
        struct.pack_into("<II", buf, directory_base + 13 * 8, descriptor_rva, 64)
        struct.pack_into("<II", buf, descriptor_offset, 1, name_rva)
    else:
        descriptor_rva, descriptor_offset, name_rva, name_offset = 0x2100, 0x300, 0x2130, 0x330
        struct.pack_into("<II", buf, directory_base + 1 * 8, descriptor_rva, 40)
        struct.pack_into("<IIIII", buf, descriptor_offset, 0, 0, 0, name_rva, 0)
    raw_name = dll_name.encode("ascii") + b"\x00"
    buf[name_offset : name_offset + len(raw_name)] = raw_name
    path.write_bytes(bytes(buf))


def create_mock_upstream_repo(repo_dir: Path) -> None:
    """Populate a synthetic shinchiro/mpv-winbuild-cmake layout matching overlay anchors."""
    (repo_dir / "toolchain" / "llvm").mkdir(parents=True, exist_ok=True)
    (repo_dir / "cmake").mkdir(parents=True, exist_ok=True)
    (repo_dir / "packages").mkdir(parents=True, exist_ok=True)

    (repo_dir / "CMakeLists.txt").write_text(
        'cmake_minimum_required(VERSION 3.19.0)\n'
        'project(mpv-cross C)\n'
        'set(EXEC ${CMAKE_CURRENT_BINARY_DIR}/exec)\n'
        'set(MAKE ${EXEC} make -j${MAKEJOBS})\n',
        encoding="utf-8",
    )
    (repo_dir / "cmake" / "custom_steps.cmake").write_text(
        """function(force_rebuild_git _name)
file(WRITE ${stamp_dir}/reset_head.sh
"#!/bin/bash
set -e
if [[ ! -f \\"${stamp_dir}/${_name}-patch\\"  || \\"${stamp_dir}/${_name}-download\\" -nt \\"${stamp_dir}/${_name}-patch\\" || ! -f \\"${stamp_dir}/HEAD\\" || \\"$(cat ${stamp_dir}/HEAD)\\" != \\"$(git -C ${source_dir} rev-parse @{u})\\" ]]; then
    git -C ${source_dir} reset --hard ${reset} -q
fi")
endfunction()
""",
        encoding="utf-8",
    )
    (repo_dir / "toolchain" / "llvm" / "llvm.cmake").write_text(
        'set(clang_version "23")\n',
        encoding="utf-8",
    )
    (repo_dir / "packages" / "CMakeLists.txt").write_text(
        """list(APPEND ep
    zlib
    openssl
    x264
    x265
    fdk-aac
    mpeghdec
    dav1d
    aom
    svtav1
    rav1e
    libvpx
    kvazaar
    openjpeg
    libjxl
    libwebp
    libass
    harfbuzz
    glib
    libxml2
    libsdl2
    ffmpeg
    subrandr
    mpv
)
""",
        encoding="utf-8",
    )

    (repo_dir / "packages" / "ffmpeg.cmake").write_text(
        """ExternalProject_Add(ffmpeg
    DEPENDS
        amf-headers
        avisynth-headers
        nvcodec-headers
        fdk-aac
        mpeghdec
        libvpx
        x264
        x265
        aom
        svtav1
        rav1e
        dav1d
        kvazaar
        openjpeg
        libjxl
        libwebp
        libass
        libsdl2
    GIT_REPOSITORY https://github.com/FFmpeg/FFmpeg.git
    GIT_TAG master
    SOURCE_DIR ${SOURCE_LOCATION}
    CONFIGURE_COMMAND ${EXEC} CONF=1 <SOURCE_DIR>/configure
        --target-os=mingw32
        --arch=x86_64
        --enable-gpl
        --enable-version3
        --enable-nonfree
        --enable-libfdk-aac
        --enable-libmpeghdec
        --enable-libx264
        --enable-libx265
        --enable-libaom
        --enable-libsvtav1
        --enable-librav1e
        --enable-libdav1d
        --enable-libvpx
        --enable-libkvazaar
        --enable-libopenjpeg
        --enable-libjxl
        --enable-libwebp
        --enable-libass
        --enable-sdl2
        --enable-openssl
        --extra-cflags=-Wno-int-conversion
        --extra-ldflags=-Wl,--allow-multiple-definition
    BUILD_COMMAND ${MAKE}
    INSTALL_COMMAND ${MAKE} install
)
""",
        encoding="utf-8",
    )

    (repo_dir / "packages" / "x264.cmake").write_text(
        """ExternalProject_Add(x264
    GIT_REPOSITORY https://code.videolan.org/videolan/x264.git
    SOURCE_DIR ${SOURCE_LOCATION}
    CONFIGURE_COMMAND ${EXEC} CONF=1 <SOURCE_DIR>/configure
        --host=${TARGET_ARCH}
        --prefix=${MINGW_INSTALL_PREFIX}
        --enable-static
        --bit-depth=8
    BUILD_COMMAND ${MAKE}
    INSTALL_COMMAND ${MAKE} install
)
""",
        encoding="utf-8",
    )

    (repo_dir / "packages" / "x265.cmake").write_text(
        """set(ffmpeg_x265 "x265-8+10bit")
ExternalProject_Add(x265
    GIT_REPOSITORY https://bitbucket.org/multicoreware/x265_git.git
    SOURCE_DIR ${SOURCE_LOCATION}
    CONFIGURE_COMMAND ${EXEC} CONF=1 cmake -H<SOURCE_DIR>/source -B<BINARY_DIR>
        -G Ninja
        -DCMAKE_BUILD_TYPE=Release
        -DCMAKE_INSTALL_PREFIX=${MINGW_INSTALL_PREFIX}
        -DENABLE_SHARED=OFF
    BUILD_COMMAND ${EXEC} ninja -C <BINARY_DIR>
    INSTALL_COMMAND ${EXEC} ninja -C <BINARY_DIR> install
)
""",
        encoding="utf-8",
    )

    for simple in ("fdk-aac", "mpeghdec", "libsdl2", "dav1d", "svtav1", "rav1e", "libvpx", "kvazaar", "openjpeg", "libjxl", "libwebp", "libass", "harfbuzz", "glib", "libxml2", "zlib", "openssl", "libplacebo", "shaderc", "spirv-cross", "rubberband"):
        (repo_dir / "packages" / f"{simple}.cmake").write_text(
            f"""ExternalProject_Add({simple}
    GIT_REPOSITORY https://example.com/{simple}.git
    SOURCE_DIR ${{SOURCE_LOCATION}}
    CONFIGURE_COMMAND ${{EXEC}} CONF=1 meson setup <BINARY_DIR> <SOURCE_DIR> --cross-file=${{MESON_CROSS}}
    BUILD_COMMAND ${{EXEC}} ninja -C <BINARY_DIR>
    INSTALL_COMMAND ${{EXEC}} ninja -C <BINARY_DIR> install
)
""",
            encoding="utf-8",
        )

    (repo_dir / "packages" / "game-music-emu.cmake").write_text(
        """ExternalProject_Add(game-music-emu
    GIT_REPOSITORY https://bitbucket.org/mpyne/game-music-emu.git/
    SOURCE_DIR ${SOURCE_LOCATION}
    GIT_CLONE_FLAGS "--filter=tree:0"
    UPDATE_COMMAND ""
    CONFIGURE_COMMAND ${EXEC} CONF=1 cmake -H<SOURCE_DIR> -B<BINARY_DIR>
        -DCMAKE_BUILD_TYPE=Release
        -DCMAKE_TOOLCHAIN_FILE=${TOOLCHAIN_FILE}
        -DCMAKE_INSTALL_PREFIX=${MINGW_INSTALL_PREFIX}
        -DCMAKE_FIND_ROOT_PATH=${MINGW_INSTALL_PREFIX}
        -DBUILD_SHARED_LIBS=OFF
        -DGME_BUILD_STATIC=OFF
        -DGME_BUILD_STATIC=OFF
        -DENABLE_UBSAN=NO
    BUILD_COMMAND ${MAKE} -C <BINARY_DIR>
    INSTALL_COMMAND
        ${MAKE} -C <BINARY_DIR> install
        COMMAND ${CMAKE_COMMAND} -E echo install-extra
    LOG_DOWNLOAD 1 LOG_UPDATE 1 LOG_CONFIGURE 1 LOG_BUILD 1 LOG_INSTALL 1
)
""",
        encoding="utf-8",
    )

    (repo_dir / "packages" / "xz.cmake").write_text(
        """ExternalProject_Add(xz
    GIT_REPOSITORY https://github.com/tukaani-project/xz.git
    SOURCE_DIR ${SOURCE_LOCATION}
    CONFIGURE_COMMAND ${EXEC} CONF=1 cmake -H<SOURCE_DIR> -B<BINARY_DIR>
        -G Ninja
        -DCMAKE_BUILD_TYPE=Release
        -DCMAKE_TOOLCHAIN_FILE=${TOOLCHAIN_FILE}
        -DCMAKE_INSTALL_PREFIX=${MINGW_INSTALL_PREFIX}
        -DCMAKE_FIND_ROOT_PATH=${MINGW_INSTALL_PREFIX}
        -DBUILD_SHARED_LIBS=OFF
        -DXZ_THREADS=yes
        -DXZ_TOOL_LZMAINFO=OFF
        -DXZ_TOOL_LZMADEC=OFF
        -DXZ_TOOL_XZDEC=OFF
        -DXZ_TOOL_XZ=OFF
        -DXZ_TOOL_SCRIPTS=OFF
        -DXZ_DOC=OFF
    BUILD_COMMAND ${EXEC} ninja -C <BINARY_DIR>
    INSTALL_COMMAND ${EXEC} ninja -C <BINARY_DIR> install
)
""",
        encoding="utf-8",
    )

    (repo_dir / "packages" / "libzvbi.cmake").write_text(
        """ExternalProject_Add(libzvbi
    DEPENDS
        libpng
        libiconv
    GIT_REPOSITORY https://github.com/zapping-vbi/zvbi.git
    SOURCE_DIR ${SOURCE_LOCATION}
    GIT_CLONE_FLAGS "--filter=tree:0"
    GIT_REMOTE_NAME origin
    GIT_TAG main
    UPDATE_COMMAND ""
    CONFIGURE_COMMAND ${EXEC} <SOURCE_DIR>/autogen.sh && CONF=1 <SOURCE_DIR>/configure
        --host=${TARGET_ARCH}
        --prefix=${MINGW_INSTALL_PREFIX}
        --disable-shared
        --enable-static
    BUILD_COMMAND ${MAKE}
    INSTALL_COMMAND ${MAKE} install
    BUILD_IN_SOURCE 1
    LOG_DOWNLOAD 1 LOG_UPDATE 1 LOG_CONFIGURE 1 LOG_BUILD 1 LOG_INSTALL 1
)
""",
        encoding="utf-8",
    )

    (repo_dir / "packages" / "aom.cmake").write_text(
        """ExternalProject_Add(aom
    GIT_REPOSITORY https://aomedia.googlesource.com/aom
    SOURCE_DIR ${SOURCE_LOCATION}
    CONFIGURE_COMMAND ${EXEC} CONF=1 cmake -H<SOURCE_DIR> -B<BINARY_DIR>
        -G Ninja
        -DCONFIG_AV1_DECODER=0
    BUILD_COMMAND ${EXEC} ninja -C <BINARY_DIR>
    INSTALL_COMMAND ${EXEC} ninja -C <BINARY_DIR> install
)
""",
        encoding="utf-8",
    )

    (repo_dir / "packages" / "subrandr.cmake").write_text(
        """ExternalProject_Add(subrandr
    GIT_REPOSITORY https://github.com/afishhh/subrandr.git
    SOURCE_DIR ${SOURCE_LOCATION}
    BUILD_COMMAND ${EXEC} cargo cbuild --target=x86_64-pc-windows-gnu
    INSTALL_COMMAND ""
)
""",
        encoding="utf-8",
    )

    (repo_dir / "packages" / "mpv.cmake").write_text(
        """ExternalProject_Add(mpv
    DEPENDS
        ffmpeg
        libass
        libplacebo
    GIT_REPOSITORY https://github.com/mpv-player/mpv.git
    SOURCE_DIR ${SOURCE_LOCATION}
    CONFIGURE_COMMAND ${EXEC} CONF=1 meson setup <BINARY_DIR> <SOURCE_DIR> --cross-file=${MESON_CROSS}
        -Dpdf-build=enabled
    BUILD_COMMAND ${EXEC} ninja -C <BINARY_DIR>
    INSTALL_COMMAND ${EXEC} ninja -C <BINARY_DIR> install
        COMMAND ${CMAKE_COMMAND} -E copy <BINARY_DIR>/mpv.pdf ${MINGW_INSTALL_PREFIX}/manual.pdf
)
""",
        encoding="utf-8",
    )


def create_compliant_mpv_stage(stage_dir: Path, clang_ver: str = "23") -> Path:
    """Create a compliant curated-shaders mpv stage matching sync_mpv_shaders + bundle_licenses."""
    sys.path.insert(0, str(REPO_ROOT / "scripts"))
    import sync_mpv_shaders  # type: ignore

    make_minimal_pe64(stage_dir / "mpv.exe", guard_cf=True)
    make_minimal_pe64(stage_dir / "mpv.com", guard_cf=True)
    shutil.copy2(REPO_ROOT / "scripts" / "Sync-MpvShaders.ps1", stage_dir / "Sync-MpvShaders.ps1")
    (stage_dir / "README-MPV-SHADERS.txt").write_bytes(b"\xef\xbb\xbfmpv shaders readme\r\n")

    pcfg = stage_dir / "portable_config"
    pcfg.mkdir(parents=True, exist_ok=True)
    (pcfg / "mpv.conf").write_text("vo=gpu-next\ngpu-api=auto\nhwdec=auto-safe\n", encoding="utf-8")
    (pcfg / "SHADERS_CATALOG.md").write_text("# Catalog\n", encoding="utf-8")
    (pcfg / "mpv-shaders-presets.conf").write_text("[shader-igpu]\n", encoding="utf-8")
    (pcfg / "input-shaders.conf").write_text("# keys\n", encoding="utf-8")
    (pcfg / "shaders-lock.json").write_text('{"mode":"Official","shaders":[]}\n', encoding="utf-8")

    for spec in sync_mpv_shaders.OFFICIAL_MANIFEST:
        p = pcfg / "shaders" / spec["TargetRel"]
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(f"//!HOOK MAIN\n// mock {spec['Id']}\n", encoding="utf-8")

    anime4k_rels = (
        "Anime4K/Anime4K_Clamp_Highlights.glsl",
        "Anime4K/Anime4K_Restore_CNN_M.glsl",
        "Anime4K/Anime4K_Restore_CNN_S.glsl",
        "Anime4K/Anime4K_Upscale_CNN_x2_M.glsl",
        "Anime4K/Anime4K_Upscale_CNN_x2_S.glsl",
        "Anime4K/Anime4K_AutoDownscalePre_x2.glsl",
        "Anime4K/Anime4K_AutoDownscalePre_x4.glsl",
        "Anime4K/Anime4K_DarkLines_Fast.glsl",
    )
    for rel in anime4k_rels:
        p = pcfg / "shaders" / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(f"//!HOOK MAIN\n// mock {rel}\n", encoding="utf-8")

    lic_dir = stage_dir / "LICENSES" / "shaders"
    lic_dir.mkdir(parents=True, exist_ok=True)
    manifest_rows = [
        "# Bundled mpv GLSL Shader Licenses",
        "",
        "- **GPLv3 Section 5 Aggregate Notice:** Separate runtime-loaded resources.",
        "",
        "| Shader (`portable_config/shaders/...`) | Upstream / Author | Revision / Tag | SPDX License | License Text File |",
        "|---|---|---|---|---|",
    ]
    for spec in sync_mpv_shaders.OFFICIAL_MANIFEST:
        manifest_rows.append(
            f"| `{spec['TargetRel']}` | test | `rev1` | `{spec['License']}` | `mock.txt` |"
        )
    for rel in anime4k_rels:
        manifest_rows.append(
            f"| `{rel}` | bloc97/Anime4K | `v4.0.1` | `MIT` | `bloc97-Anime4K-MIT.txt` |"
        )
    (lic_dir / "SHADER_LICENSES_MANIFEST.md").write_text("\n".join(manifest_rows) + "\n", encoding="utf-8")
    for _o, _r, _b, lic_id, fname in sync_mpv_shaders.SHADER_REPO_LICENSES:
        (lic_dir / fname).write_text(f"{lic_id} License\n", encoding="utf-8")
    for gid, (lic_id, fname) in sync_mpv_shaders.GIST_LICENSE_FILES.items():
        (lic_dir / fname).write_text(f"// {gid} ({lic_id})\n", encoding="utf-8")

    rev_path = stage_dir / "revisions.json"
    rev_path.write_text(
        json.dumps(
            {
                "clang_version": clang_ver,
                "repo_sha": "deadbeef",
                "revisions": {"ffmpeg": "111111111111", "mpv": "222222222222", "mpv-winbuild-cmake": "333333333333"},
                "repo_urls": {"ffmpeg": "https://git.ffmpeg.org/ffmpeg.git"},
            }
        ),
        encoding="utf-8",
    )
    subprocess.run(
        [
            sys.executable,
            str(REPO_ROOT / "scripts" / "bundle_licenses.py"),
            "--repo-license",
            str(REPO_ROOT / "licenses" / "GPL-3.0.txt"),
            "--revisions",
            str(rev_path),
            "--out-dir",
            str(stage_dir),
            "--package",
            "mpv",
            "--license",
            "gpl",
            "--repo-sha",
            "deadbeef",
        ],
        check=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    return stage_dir


class OfflineSuiteTests(unittest.TestCase):
    def test_native_windows_steps_require_fresh_complete_reports(self) -> None:
        workflow = (REPO_ROOT / ".github/workflows/daily-build.yml").read_text(encoding="utf-8")
        steps = re.findall(r"^      - name: Verify [^\n]+natively on Windows\n.*?^        run: \|\n"
                           r"((?:          [^\n]*\n)+)", workflow, re.M | re.S)
        self.assertEqual(len(steps), 2)
        for pkg, body in zip(("ffmpeg", "mpv"), steps):
            self.assertIn(f"-License gpl -Package {pkg}", body)
            self.assertNotIn("$LASTEXITCODE", body)
        self.assertIn("-ExpectCuratedShaders", steps[1])
        pwsh = shutil.which("pwsh")
        if not pwsh:
            self.skipTest("pwsh required to exercise native workflow steps")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "scripts").mkdir()
            artifacts = root / "artifacts/x86-64"
            artifacts.mkdir(parents=True)
            for pkg in ("ffmpeg", "mpv"):
                (artifacts / f"{pkg}-gpl-win64-clang-x86-64-cfg-test.zip").touch()
            (root / "scripts/Verify-WindowsBuild.ps1").write_text("""
param($Target, $License, $Package, [switch]$AllowOpenCL, [switch]$ExpectCuratedShaders, $ReportPath)
if ($env:CASE -eq 'missing') { return }
$data = @{ Package=$Package; License=$License; Versions=@{ffmpeg='test'}; RequiredFlagsOk=$true
           RegistrationsOk=$true; SmokeTests=@{x265='PASS'; aac='PASS (packets=1)'}
           Mpv=@{Verified=$true}; CuratedShaders=@{CleanMpvConf=$true; GlslCount=25} }
if ($env:CASE -eq 'partial') { $data.CuratedShaders.GlslCount=24; $data.SmokeTests.aac='FAIL' }
$data | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath $ReportPath
if ($env:CASE -eq 'error') { exit 1 }
""", encoding="utf-8")
            for body in steps:
                for case in ("ok", "missing", "partial", "error"):
                    result = subprocess.run(
                        [pwsh, "-NoProfile", "-NonInteractive", "-Command", textwrap.dedent(body)], cwd=tmp,
                        env=dict(os.environ, MATRIX_ARCH="x86-64", RUNNER_TEMP=tmp, CASE=case),
                        capture_output=True, text=True, timeout=30,
                    )
                    self.assertEqual(result.returncode == 0, case == "ok", (case, result.stderr))

    def test_dated_release_pins_and_checks_tag_before_publish(self) -> None:
        daily = (REPO_ROOT / ".github/workflows/daily-build.yml").read_text(encoding="utf-8")
        step = daily.split("- name: Publish dated release as Latest", 1)[1].split("\n      - name:", 1)[0]
        body = textwrap.dedent(step.split("run: |\n", 1)[1])
        self.assertNotIn("--target \"main\"", body)
        bash = r"C:\Program Files\Git\bin\bash.exe" if os.name == "nt" else "bash"
        mocks = r"""
set -e
git() { echo "$CHECKOUT"; }
find() { echo 'a.zip'; }
python3() { "$PYTHON_EXE" "$@"; }
gh() {
    echo "$*" >&2
    case "$1 $2" in
        'release view') echo "$UPLOADED" ;;
        'api --method') return "$CREATE_RC" ;;
        'api '*) echo "$TAG_SHA_MOCK" ;;
    esac
}
"""
        for size, mode in ((40, "ok"), (64, "ok"), (64, "checkout"), (64, "assets"), (64, "403"), (64, "drift")):
            sha = "a" * size
            env = dict(os.environ, GH_SHA=sha, BUILD_STAMP="20260101-0000", GH_REPOSITORY="fixture/repo",
                       CHECKOUT="b" * size if mode == "checkout" else sha, CREATE_RC="1" if mode == "403" else "0",
                       TAG_SHA_MOCK="c" * size if mode == "drift" else sha)
            with tempfile.TemporaryDirectory() as tmp:
                summary = Path(tmp) / "summary.md"
                env.update(PYTHON_EXE=Path(sys.executable).as_posix(), UPLOADED="b.zip" if mode == "assets" else "a.zip",
                           GITHUB_ACTIONS="true", CI_RETRIES_LEFT="0", GITHUB_STEP_SUMMARY=summary.as_posix())
                result = subprocess.run([bash, "-c", mocks + body], capture_output=True, text=True, env=env,
                                        cwd=REPO_ROOT, timeout=20, check=False)
                expected = {"checkout": "checkout differs", "assets": "asset names do not match",
                            "drift": "Leaving release in draft"}.get(mode)
                if expected:
                    self.assertIn("::error title=Release blocked::[release]", result.stdout)
                    self.assertIn(expected, " ".join(summary.read_text(encoding="utf-8").split()))
                else:
                    self.assertFalse(summary.exists())
            self.assertEqual(result.returncode == 0, mode == "ok", (mode, result.stderr))
            self.assertEqual("release edit " in result.stderr, mode == "ok", result.stderr)
            if mode == "checkout":
                self.assertNotIn("release create", result.stderr)
            elif mode == "assets":
                self.assertNotIn("api --method", result.stderr)
            else:
                self.assertIn(f"--target {sha} --draft", result.stderr)
                self.assertIn(f"ref=refs/tags/build-20260101-0000 -f sha={sha}", result.stderr)

    def test_daily_cache_restore_and_prune_arch_boundaries(self) -> None:
        daily = (REPO_ROOT / ".github/workflows/daily-build.yml").read_text(encoding="utf-8")
        prefixes = re.findall(r"restore-keys: \|\n((?:            .+\n)+)", daily)
        self.assertEqual(len(prefixes), 2)
        rows = []
        expected = set()
        for template in prefixes:
            self.assertEqual(len(template.strip().splitlines()), 1)
            prefix = template.strip()
            self.assertEqual(daily.count("key: " + prefix + "${{ github.run_id }}"), 2)
            baseline, v3 = (prefix.replace("${{ matrix.arch }}", arch) for arch in ("x86-64", "x86-64-v3"))
            self.assertFalse(v3.startswith(baseline) or baseline.startswith(v3))
            for key in (baseline, v3):
                for suffix, ref in (("9", "main"), ("10", "main"), ("8", "other")):
                    row = {"id": len(rows) + 1, "key": key + suffix, "ref": "refs/heads/" + ref,
                           "size_in_bytes": 100}
                    rows.append(row)
                    if suffix == "9":
                        expected.add(f"{row['id']}\t{row['key']}")
                old_prefix = key.removesuffix("run-")
                for suffix, branch in (("8", "main"), ("10", "main"), ("11", "main"), ("7", "other"),
                                       ("1-unrelated", "main"), ("run-invalid", "main")):
                    old = {"id": len(rows) + 1, "key": old_prefix + suffix, "ref": "refs/heads/" + branch}
                    rows.append(old)
                    if suffix == "8":
                        expected.add(f"{old['id']}\t{old['key']}")
        code = daily.split("<<'PY_PRUNE_CACHE'\n", 1)[1].split("\n          PY_PRUNE_CACHE", 1)[0]
        pages = [{"actions_caches": rows[::2]}, {"actions_caches": rows[1::2]}]
        output = subprocess.check_output([sys.executable, "-c", textwrap.dedent(code)], text=True,
                                         env=dict(os.environ, GH_REF_NAME="main", CACHES_JSON=json.dumps(pages)))
        self.assertEqual(set(output.splitlines()), expected)
        # A newer key from another group, an empty upload or a malformed page cannot justify deletion.
        legacy = {"id": 101, "ref": "refs/heads/main", "key": "ccache-clang23-x86-64-7"}
        for key, size in (("cargo-registry-x86-64-run-9", 10), ("ccache-clang23-x86-64-v3-run-9", 10),
                          ("ccache-clang23-x86-64-run-9", 0), ("ccache-clang23-x86-64-run-9", None)):
            newer = dict(legacy, key=key, id=102, size_in_bytes=size)
            pages = [None, {"actions_caches": [legacy, newer, None, dict(legacy, id=False)]}]
            self.assertEqual(subprocess.check_output(
                [sys.executable, "-c", textwrap.dedent(code)], text=True,
                env=dict(os.environ, GH_REF_NAME="main", CACHES_JSON=json.dumps(pages))), "")

    def test_detect_vm_resources_profiles(self) -> None:
        vm = load_script_module(REPO_ROOT / "scripts" / "detect_vm_resources.py", "test_detect_vm_resources")
        cases = [
            (2, 12.7, 0.0, "TIGHT_FREE", 1, 2, 1, 1, "0"),
            (4, 15.6, 9.0, "CI_STANDARD_16G", 2, 2, 2, 2, "0"),
            (8, 24.0, 0.0, "MID_PRO", 2, None, None, None, "1"),
            (16, 52.0, 0.0, "HIGH_RAM", None, None, None, None, "2"),
            (32, 128.0, 0.0, "BEAST_TPU", None, None, None, None, "3"),
        ]
        for cpus, ram, swap, tier, top, sub, thin, cargo, full_tier in cases:
            with self.subTest(tier=tier):
                profile = vm.compute_profile(cpus, ram, ram, swap, 140.0)
                self.assertEqual(profile["AUTO_VM_TIER"], tier)
                if top is not None:
                    self.assertEqual(profile["AUTO_TOP_NINJA_JOBS"], top)
                if sub is not None:
                    self.assertEqual(profile["AUTO_SUB_MAKEJOBS"], sub)
                if thin is not None:
                    self.assertEqual(profile["AUTO_THINLTO_JOBS"], thin)
                if cargo is not None:
                    self.assertEqual(profile["AUTO_CARGO_BUILD_JOBS"], cargo)
                self.assertEqual(profile["AUTO_FULL_LTO_TIER"], full_tier)
                self.assertEqual(profile["AUTO_USE_MIMALLOC"], 0 if tier == "TIGHT_FREE" else 1)
                self.assertEqual(profile["AUTO_FULL_LTO_PARTITIONS"], 1)
                self.assertEqual(profile["AUTO_LLD_LTO_ALL_THREADS"], "OFF")
                self.assertEqual(profile["AUTO_RUST_LTO"], "thin")
        ci = vm.compute_profile(4, 15.6, 15.6, 9.0, 140.0)
        self.assertEqual(ci["AUTO_FULL_LTO_PARTITIONS"], 1)
        clean_gha = vm.compute_profile(4, 15.6, 12.5, 6.0, 140.0)
        self.assertEqual(clean_gha["AUTO_VM_TIER"], "CI_STANDARD_16G")
        self.assertEqual(clean_gha["AUTO_TOP_NINJA_JOBS"], 2)
        self.assertEqual(clean_gha["AUTO_SUB_MAKEJOBS"], 2)
        self.assertEqual(clean_gha["AUTO_THINLTO_JOBS"], 2)
        self.assertEqual(clean_gha["AUTO_TERMINAL_THINLTO_JOBS"], 3)
        self.assertEqual(clean_gha["AUTO_TERMINAL_FFMPEG_THINLTO_JOBS"], 4)
        shell = subprocess.check_output([
            sys.executable, "-B", str(REPO_ROOT / "scripts/detect_vm_resources.py"),
            "--simulate-cpus", "4", "--simulate-ram-gb", "15.61", "--simulate-swap-gb", "9",
            "--simulate-disk-gb", "96", "--shell",
        ], text=True).splitlines()
        for target in ("MPV", "FFMPEG"):
            self.assertIn(f"AUTO_TERMINAL_{target}_THINLTO_JOBS='4'", shell)
        for available, expected in ((13.0, 4), (12.99, 3), (9.9, 2)):
            profile = vm.compute_profile(4, 15.61, available, 6.0, 140.0)
            self.assertEqual(profile["AUTO_TERMINAL_MPV_THINLTO_JOBS"], expected)
        for avail_gb, expected_ff in ((12.0, 4), (11.9, 3), (10.0, 3), (9.9, 2)):
            p = vm.compute_profile(4, 15.61, avail_gb, 6.0, 140.0)
            self.assertEqual(p["AUTO_TERMINAL_FFMPEG_THINLTO_JOBS"], expected_ff)
        for cpus, ram, avail, swap in ((3, 15.61, 14, 6), (4, 15.61, 9.9, 6), (4, 15.61, 14, 0),
                                       (4, 14, 12, 8), (2, 16, 11, 6), (8, 24, 16, 0), (16, 52, 50, 0)):
            p = vm.compute_profile(cpus, ram, avail, swap, 100)
            self.assertEqual(p["AUTO_TERMINAL_THINLTO_JOBS"], p["AUTO_THINLTO_JOBS"])
            self.assertEqual(p["AUTO_TERMINAL_FFMPEG_THINLTO_JOBS"], p["AUTO_THINLTO_JOBS"])
        self.assertEqual(clean_gha["AUTO_CARGO_BUILD_JOBS"], 2)
        self.assertEqual(clean_gha["AUTO_FULL_LTO_TIER"], "0")
        busy_wsl = vm.compute_profile(8, 32.0, 7.0, 0.0, 140.0)
        self.assertEqual(busy_wsl["AUTO_TOP_NINJA_JOBS"], 1)
        self.assertEqual(busy_wsl["AUTO_SUB_MAKEJOBS"], 2)
        self.assertEqual(busy_wsl["AUTO_THINLTO_JOBS"], 1)
        self.assertEqual(busy_wsl["AUTO_CARGO_BUILD_JOBS"], 1)
        self.assertEqual(busy_wsl["AUTO_FULL_LTO_TIER"], "0")
        starved = vm.compute_profile(4, 16.0, 4.0, 0.0, 140.0)
        self.assertEqual(starved["AUTO_FULL_LTO_TIER"], "off")
        for cpus, ram, available in ((4, 15.61, 14), (4, 15.61, 7), (4, 15.61, 0), (3, 32, 32),
                                     (8, 24, 11), (16, 52, 50), (1, 100, 98), (32, 128, 120)):
            profile = vm.compute_profile(cpus, ram, available, 6, 100)
            top = profile["AUTO_TOP_NINJA_JOBS"]
            if available < 10:
                self.assertEqual(top, 1)
            for key in ("AUTO_SUB_MAKEJOBS", "AUTO_THINLTO_JOBS", "AUTO_CARGO_BUILD_JOBS"):
                self.assertGreaterEqual(profile[key], 1)
                self.assertLessEqual(top * profile[key], profile["AUTO_JOB_BUDGET"])
            self.assertLessEqual(profile["AUTO_JOB_BUDGET"], cpus)
        manual = vm.compute_profile(4, 15.6, 14, 6, 100, top_jobs=1)
        self.assertEqual((manual["AUTO_TOP_NINJA_JOBS"], manual["AUTO_SUB_MAKEJOBS"]), (1, 4))
        mid = vm.compute_profile(8, 24.0, 24.0, 0.0, 140.0)
        high = vm.compute_profile(16, 52.0, 52.0, 0.0, 140.0)
        beast = vm.compute_profile(32, 128.0, 128.0, 0.0, 140.0)
        self.assertIn("rav1e", mid["AUTO_FULL_LTO_RUST_PKGS"])
        self.assertIn("librsvg", high["AUTO_FULL_LTO_RUST_PKGS"])
        self.assertIn("ffmpeg", beast["AUTO_FULL_LTO_C_PKGS"])
        gpl = vm.compute_profile(32, 128.0, 128.0, 0.0, 140.0, license_mode="gpl")
        self.assertNotIn("fdk-aac", gpl["AUTO_FULL_LTO_C_PKGS"])
        self.assertNotIn("fdk-xhe-aac", gpl["AUTO_FULL_LTO_C_PKGS"])
        off = vm.compute_profile(8, 24.0, 24.0, 0.0, 140.0, full_lto_override="off")
        self.assertEqual(off["AUTO_FULL_LTO_C_PKGS"], ())
        self.assertEqual(off["AUTO_FULL_LTO_RUST_PKGS"], ())
        self.assertEqual(off["AUTO_FULL_LTO_PARTITIONS"], 0)
        with tempfile.TemporaryDirectory() as tmp:
            missing_work_dir = Path(tmp) / "not-created" / "nested"
            total_gb, free_gb = vm.detect_disk(missing_work_dir)
            self.assertGreater(total_gb, 0)
            self.assertGreater(free_gb, 0)

            memory = {
                "host_ram_gb": 16.0,
                "cgroup_ram_gb": 16.0,
                "eff_ram_gb": 16.0,
                "avail_ram_gb": 12.0,
                "swap_gb": 8.0,
                "cgroup_swap_gb": 2.0,
            }
            output = io.StringIO()
            with mock.patch.object(vm, "detect_cpus", return_value=(8, 8, 4.0, 4)) as detect_cpus, \
                    mock.patch.object(vm, "detect_memory", return_value=memory), \
                    mock.patch("sys.stdout", output):
                rc = vm.main(["--work-dir", str(missing_work_dir), "--json"])
            self.assertEqual(rc, 0)
            detect_cpus.assert_called_once()
            self.assertEqual(json.loads(output.getvalue())["swap_gb"], 2.0)
            output = io.StringIO()
            with mock.patch.object(vm, "detect_memory", return_value={**memory, "avail_ram_gb": 0.0}), \
                    mock.patch("sys.stdout", output):
                vm.main(["--work-dir", str(missing_work_dir), "--json"])
            exhausted = json.loads(output.getvalue())["profile"]
            self.assertEqual(exhausted["AUTO_AVAIL_RAM_GB"], 0)
            self.assertEqual(exhausted["AUTO_JOB_BUDGET"], 1)
            output = io.StringIO()
            with mock.patch("sys.stdout", output):
                rc = vm.main([
                    "--work-dir", str(missing_work_dir), "--full-lto-tier", "disabled",
                    "--simulate-cpus", "2", "--simulate-ram-gb", "12.7",
                    "--simulate-swap-gb", "0", "--simulate-disk-gb", "40", "--json",
                ])
            self.assertEqual(rc, 0)
            self.assertEqual(json.loads(output.getvalue())["profile"]["AUTO_FULL_LTO_TIER"], "off")

    def test_build_failure_context_and_redaction(self) -> None:
        diag = [sys.executable, str(REPO_ROOT / "scripts/build_diagnostics.py")]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            build = root / "build"
            stamp = build / "packages/pkg-prefix/src/pkg-stamp"
            stamp.mkdir(parents=True)
            out = stamp / "pkg-build-out.log"
            err = stamp / "pkg-build-err.log"
            out.write_text("make: *** [all] Error 2\n", encoding="utf-8")
            err.write_text("\n".join([
                "checking conftest.c: error: expected probe failure",
                *[f"before-{i:03d}" for i in range(45)],
                "file.c:10:7: \x1b[31mfatal error:\x1b[0m missing header",
                *[f"after-{i:03d}" for i in range(150)],
                "error: later failure", "Authorization: Bearer SECRET_MARKER",
                "::add-mask::fake", "tail-marker",
            ]), encoding="utf-8")
            outside = root / "outside-stamp"
            outside.mkdir()
            (outside / "p-build-err.log").write_text("outside-marker", encoding="utf-8")
            ninja = root / "ninja.log"
            ninja.write_text("FAILED: packages/pkg-prefix/src/pkg-stamp/pkg-build\n"
                             f"See also {outside.as_posix()}/p-build-err.log\n", encoding="utf-8")
            result = subprocess.run([*diag, "logs", str(build), str(ninja)], check=True,
                                    capture_output=True, text=True, timeout=10)
            summary, tail = result.stdout.split("--- [FAILED TARGET] Tail of", 1)
            self.assertIn("pkg-build-err.log:47", summary)
            self.assertIn("before-015", summary)
            self.assertNotIn("before-014", summary)
            self.assertIn("after-029", summary)
            self.assertNotIn("after-030", summary)
            self.assertNotIn("later failure", summary)
            self.assertIn("after-054", tail)
            self.assertNotIn("after-053", tail)
            self.assertIn("tail-marker", tail)
            self.assertNotIn("outside-marker", result.stdout)
            self.assertNotIn("SECRET_MARKER", result.stdout)
            self.assertNotIn("\n::", result.stdout)
            # Ignore a stale log on incremental builds and use the failing Ninja command instead.
            marker = root / "start"
            marker.touch()
            for path in (out, err):
                os.utime(path, (1, 1))
            ninja.write_text("FAILED: packages/pkg-prefix/src/pkg-stamp/pkg-build\n"
                             "error[E0425]: unknown name\nninja: build stopped.\n", encoding="utf-8")
            stale = subprocess.run([*diag, "logs", str(build), str(ninja), str(marker)],
                                   capture_output=True, text=True, check=True, timeout=10)
            self.assertNotIn("tail-marker", stale.stdout)
            self.assertIn("[FIRST ERROR] build console:2", stale.stdout)
            self.assertIn("ninja: build stopped", stale.stdout)

    def test_terminal_link_live_pressure_and_arguments(self) -> None:
        sys.path.insert(0, str(REPO_ROOT / "scripts"))
        self.addCleanup(sys.path.pop, 0)
        link = load_script_module(REPO_ROOT / "scripts/terminal_thinlto.py", "test_terminal_thinlto")
        ram = {"eff_ram_gb": 15.61, "avail_ram_gb": 14, "cgroup_ram_gb": None, "cgroup_swap_gb": None}
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(link.vm, "detect_memory", return_value=ram), \
                mock.patch.object(link.vm, "_meminfo_bytes", return_value=9 * 2**30), \
                mock.patch.object(link.vm, "detect_cpus", return_value=(8, 4, 4, 4)) as cpus:
            root = Path(tmp)
            events = root / "memory.events"
            self.assertEqual(link.live_limit(root)[0], 2)
            events.write_text("oom 0\noom_kill 0\n")
            self.assertEqual(link.live_limit(root), (3, "available"))
            cpus.return_value = (8, 4, 2, 2)
            self.assertEqual(link.live_limit(root)[0], 2)
            cpus.return_value = (8, 4, 4, 4)
            ram["cgroup_swap_gb"] = 0
            self.assertEqual(link.live_limit(root)[0], 2)
            ram["cgroup_swap_gb"] = 6
            (root / "memory.high").write_text(str(15 * 2**30))
            (root / "memory.current").write_text(str(8 * 2**30))
            self.assertEqual(link.live_limit(root), (2, "limited"))
            (root / "memory.current").write_text(str(3 * 2**30))
            self.assertEqual(link.live_limit(root)[0], 3)
            (root / "memory.swap.current").write_text("4096")
            self.assertEqual(link.live_limit(root), (2, "swap"))
            events.write_text("oom 1\noom_kill 0\n")
            self.assertEqual(link.live_limit(root), (2, "oom"))
            args = ["ld.lld", "input with space.o", "--thinlto-jobs=2", "--guard-cf", "-o", "out.exe"]
            trace = root / "trace"
            # Restoring os.environ wholesale drops empty Git config values on Windows.
            with mock.patch.object(link, "os", SimpleNamespace(environ={"CI_THINLTO_TRACE": str(trace)})), \
                    mock.patch.object(link, "live_limit", return_value=(3, "available")) as probe:
                for package, extra in (("x265", []), ("mpv", ["-r"]), ("ffmpeg", ["--version"]),
                                       ("mpv", ["--thinlto-jobs=1"])):
                    cmd = args + extra
                    link.adjust(cmd, package)
                    self.assertEqual(cmd, args + extra)
                probe.assert_not_called()
                for package in ("ffmpeg", "mpv"):
                    cmd = args.copy()
                    link.adjust(cmd, package)
                    self.assertEqual(cmd, [*args[:2], "--thinlto-jobs=3", *args[3:]])
                probe.side_effect = ValueError()
                cmd = args.copy()
                link.adjust(cmd, "ffmpeg")
                self.assertEqual(cmd, args)
            self.assertEqual(trace.read_text().splitlines(),
                             ["ffmpeg 3 available", "mpv 3 available", "ffmpeg 2 unknown"])

    def test_terminal_ffmpeg_four_job_policy_and_separation(self) -> None:
        sys.path.insert(0, str(REPO_ROOT / "scripts"))
        self.addCleanup(sys.path.pop, 0)
        link = load_script_module(REPO_ROOT / "scripts/terminal_thinlto.py", "test_terminal_thinlto_p1")

        def make_v2(root: Path, *, cpu_max: str = "max 100000", mem_max: str = "max", mem_high: str = "max",
                    mem_cur: str = str(2 * 2**30), swap_max: str = str(6 * 2**30), swap_cur: str = "0",
                    events: str = "oom 0\noom_kill 0\n") -> None:
            (root / "cpu.max").write_text(cpu_max)
            (root / "cpu.stat").write_text("usage_usec 5000000\nnr_throttled 1\nthrottled_usec 2500\n")
            (root / "memory.max").write_text(mem_max)
            (root / "memory.high").write_text(mem_high)
            (root / "memory.current").write_text(mem_cur)
            (root / "memory.swap.max").write_text(swap_max)
            (root / "memory.swap.current").write_text(swap_cur)
            (root / "memory.events").write_text(events)

        def make_v1(root: Path, *, quota: str = "-1", period: str = "100000", failcnt: str = "0",
                    limit: str = str(16 * 2**30), usage: str = str(2 * 2**30),
                    memsw_usage: str | None = None, memsw_limit: str | None = None) -> None:
            (root / "cpu").mkdir(exist_ok=True)
            (root / "cpuacct").mkdir(exist_ok=True)
            (root / "memory").mkdir(exist_ok=True)
            (root / "cpu/cpu.cfs_quota_us").write_text(quota)
            (root / "cpu/cpu.cfs_period_us").write_text(period)
            (root / "cpu/cpu.stat").write_text("nr_throttled 2\nthrottled_time 5000000\n")
            (root / "cpuacct/cpuacct.usage").write_text("9000000000\n")
            (root / "memory/memory.failcnt").write_text(failcnt)
            (root / "memory/memory.limit_in_bytes").write_text(limit)
            (root / "memory/memory.usage_in_bytes").write_text(usage)
            if memsw_usage is not None:
                (root / "memory/memory.memsw.usage_in_bytes").write_text(memsw_usage)
            if memsw_limit is not None:
                (root / "memory/memory.memsw.limit_in_bytes").write_text(memsw_limit)

        ram = {"eff_ram_gb": 15.61, "avail_ram_gb": 14.0, "cgroup_ram_gb": None, "cgroup_swap_gb": 6.0}
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(link.vm, "detect_memory", return_value=ram), \
                mock.patch.object(link.vm, "_meminfo_bytes", side_effect=lambda k: 14 * 2**30 if k == "MemAvailable" else 6 * 2**30), \
                mock.patch.object(link.vm, "detect_cpus", return_value=(4, 4, 4.0, 4)):
            v2 = Path(tmp) / "v2"
            v2.mkdir()
            make_v2(v2)
            for phase, pgo, expected in (("main", False, 4), ("pgo-gen", False, 3), ("main", True, 3)):
                self.assertEqual(link.link_limit("mpv", phase=phase, max_link_jobs=4,
                                                 budget_lock="/tmp/b", cgroup=v2, pgo_active=pgo)[0], expected)
            # Eligible FFmpeg main final link borrows 4 jobs.
            jobs, reason, snap = link.link_limit(
                "ffmpeg", phase="main", max_link_jobs=4, budget_lock="/tmp/b", cgroup=v2
            )
            self.assertEqual((jobs, reason), (4, "available"))
            self.assertEqual(snap["cgroup_mode"], "v2")
            self.assertTrue(snap["strict_accounting_ok"])
            # Compile policy is strictly capped at 3 even on abundant resources.
            self.assertEqual(link.compile_resource_limit(v2), (3, "available"))
            # Restoring os.environ in place drops empty Git config values on Windows.
            with mock.patch.object(os, "environ", dict(os.environ, CI_TERMINAL_FFMPEG_LINK_MAX="4",
                                                       CI_TERMINAL_MPV_LINK_MAX="4")):
                self.assertEqual(link.compile_resource_limit(v2), (3, "available"))

            # Non-eligible targets/phases/PGO/missing lock stay <= 3.
            for kwargs in (
                {"target": "mpv", "phase": "main", "max_link_jobs": 3, "budget_lock": "/tmp/b"},
                {"target": "ffmpeg", "phase": "pgo-gen", "max_link_jobs": 4, "budget_lock": "/tmp/b"},
                {"target": "ffmpeg", "phase": "main", "max_link_jobs": 3, "budget_lock": "/tmp/b"},
                {"target": "ffmpeg", "phase": "main", "max_link_jobs": 4, "budget_lock": ""},
                {"target": "ffmpeg", "phase": "main", "max_link_jobs": 4, "budget_lock": "/tmp/b", "pgo_active": True},
            ):
                self.assertEqual(link.link_limit(cgroup=v2, **kwargs)[:2], (3, "available"))

            # Cooldown & busy fallbacks stay at 3.
            self.assertEqual(
                link.link_limit("ffmpeg", phase="main", max_link_jobs=4, budget_lock="/tmp/b",
                                cgroup=v2, four_disabled=True)[:2],
                (3, "cooldown"),
            )
            self.assertEqual(
                link.link_limit("ffmpeg", phase="main", max_link_jobs=4, budget_lock="/tmp/b",
                                cgroup=v2, peer_busy=True)[:2],
                (3, "busy"),
            )

            # Tight memory.high (11 GiB free) -> 3 limited; very tight (7 GiB free) -> 2 limited.
            make_v2(v2, mem_high=str(13 * 2**30), mem_cur=str(2 * 2**30))
            self.assertEqual(
                link.link_limit("ffmpeg", phase="main", max_link_jobs=4, budget_lock="/tmp/b", cgroup=v2)[:2],
                (3, "limited"),
            )
            make_v2(v2, mem_high=str(9 * 2**30), mem_cur=str(2 * 2**30))
            self.assertEqual(
                link.link_limit("ffmpeg", phase="main", max_link_jobs=4, budget_lock="/tmp/b", cgroup=v2)[:2],
                (2, "limited"),
            )

            # CPU quota 3.5 -> 3 limited for link, 2 limited for compile.
            make_v2(v2, cpu_max="350000 100000")
            self.assertEqual(
                link.link_limit("ffmpeg", phase="main", max_link_jobs=4, budget_lock="/tmp/b", cgroup=v2)[:2],
                (2, "limited"),
            )
            make_v2(v2, cpu_max="399999 100000")
            self.assertEqual(link.compile_resource_limit(v2), (2, "limited"))

            # Missing cpu.max -> accounting fallback for 4-job link, unknown for compile.
            (v2 / "cpu.max").unlink()
            self.assertEqual(
                link.link_limit("ffmpeg", phase="main", max_link_jobs=4, budget_lock="/tmp/b", cgroup=v2)[:2],
                (3, "accounting"),
            )
            self.assertEqual(link.compile_resource_limit(v2), (2, "unknown"))

            # Swap and OOM fall back to 2.
            make_v2(v2, swap_cur="4096")
            self.assertEqual(
                link.link_limit("ffmpeg", phase="main", max_link_jobs=4, budget_lock="/tmp/b", cgroup=v2)[:2],
                (2, "swap"),
            )
            make_v2(v2, events="oom 1\noom_kill 0\n")
            self.assertEqual(
                link.link_limit("ffmpeg", phase="main", max_link_jobs=4, budget_lock="/tmp/b", cgroup=v2)[:2],
                (2, "oom"),
            )

            # Available RAM 11 GiB -> 3 limited for link; 9 GiB -> 2 limited.
            make_v2(v2)
            ram["avail_ram_gb"] = 11.0
            self.assertEqual(
                link.link_limit("ffmpeg", phase="main", max_link_jobs=4, budget_lock="/tmp/b", cgroup=v2)[:2],
                (3, "limited"),
            )
            ram["avail_ram_gb"] = 14.0

            # cgroup v1 healthy / failcnt / swap / missing limit.
            v1 = Path(tmp) / "v1"
            v1.mkdir()
            make_v1(v1, memsw_usage=str(2 * 2**30), memsw_limit=str(22 * 2**30))
            jobs_v1, reason_v1, snap_v1 = link.link_limit(
                "ffmpeg", phase="main", max_link_jobs=4, budget_lock="/tmp/b", cgroup=v1
            )
            self.assertEqual((jobs_v1, reason_v1, snap_v1["cgroup_mode"]), (4, "available", "v1"))
            self.assertEqual(link.compile_resource_limit(v1), (3, "available"))
            make_v1(v1, failcnt="3")
            self.assertEqual(
                link.link_limit("ffmpeg", phase="main", max_link_jobs=4, budget_lock="/tmp/b", cgroup=v1)[:2],
                (2, "pressure"),
            )
            self.assertEqual(link.compile_resource_limit(v1), (2, "pressure"))
            make_v1(v1, memsw_usage=str(2 * 2**30 + 4096), memsw_limit=str(22 * 2**30))
            self.assertEqual(
                link.link_limit("ffmpeg", phase="main", max_link_jobs=4, budget_lock="/tmp/b", cgroup=v1)[:2],
                (2, "swap"),
            )
            (v1 / "memory/memory.limit_in_bytes").unlink()
            self.assertEqual(link.compile_resource_limit(v1), (2, "unknown"))

            # Response-file and lldltojobs guards.
            clean_rsp = Path(tmp) / "clean.rsp"
            clean_rsp.write_text("a.o b.o\n", encoding="utf-8")
            conflict_rsp = Path(tmp) / "conflict.rsp"
            conflict_rsp.write_text("a.o --thinlto-jobs=1\n", encoding="utf-8")
            reloc_rsp = Path(tmp) / "reloc.rsp"
            reloc_rsp.write_text("a.o -r\n", encoding="utf-8")
            self.assertEqual(link.link_jobs(["ld.lld", f"@{clean_rsp}", "--thinlto-jobs=2"]), "2")
            for bad_args in (
                ["ld.lld", f"@{conflict_rsp}", "--thinlto-jobs=2"],
                ["ld.lld", f"@{reloc_rsp}", "--thinlto-jobs=2"],
                ["ld.lld", f"@{Path(tmp) / 'missing.rsp'}", "--thinlto-jobs=2"],
                ["ld.lld", "-Xlink=-opt:lldltojobs=1", "--thinlto-jobs=2"],
                ["ld.lld", "-Wl,--thinlto-jobs=2"],
                ["ld.lld", "--thinlto-jobs=2", "--relocatable"],
            ):
                self.assertIsNone(link.link_jobs(bad_args), bad_args)

            # High-RAM 16-CPU compile still capped at 3.
            ram["eff_ram_gb"] = 64.0
            ram["avail_ram_gb"] = 60.0
            with mock.patch.object(link.vm, "detect_cpus", return_value=(16, 16, 16.0, 16)):
                self.assertEqual(link.compile_resource_limit(v2), (3, "available"))

    def test_terminal_link_and_configure_trace_reporting(self) -> None:
        metrics = load_script_module(REPO_ROOT / "scripts/build_metrics.py", "test_p1_metrics")
        with mock.patch("sys.stdout", new_callable=io.StringIO) as output:
            metrics.terminal_report("main", [
                "configure ffmpeg 12.345678 4.500000 0.36 18.250 yes 45 12 0 0 0 11 3 5 0",
                "configure ffmpeg 1.000000 0.500000 na na unknown na na na na na na na na 2",
                "configure ffmpeg 1.000000 0.500000 0.50 1.000 no 1 1 0 0 0 0 0 0 0 ::error::SECRET",
                "configure mpv 1.000000 0.500000 0.50 1.000 no 1 1 0 0 0 0 0 0 0",
                "link ffmpeg 4 available 10.000000 30.000000 4096 0.500000 0",
                "linkres ffmpeg 2 4 available v2 4 max 14000 11500 10500 2000 4500 4800 max 15360 0 0 0 6144 6144 0 0 na 32.500 1 1200 0",
                "linkres ffmpeg 2 3 accounting none na na na na na na na na na na na na na na na na na na na na na 1",
                "linkres ffmpeg 2 4 available v2 4 max 1 1 1 1 1 1 max max 0 0 0 0 0 0 0 0 1.0 0 0 0 /secret/path",
                "linkres ffmpeg 2 4 available v2 4 nan 1 1 1 1 1 1 max max 0 0 0 0 0 0 0 0 1.0 0 0 0",
            ])
        text = output.getvalue()
        self.assertIn(
            "[ffmpeg-configure] phase=main target=ffmpeg wall_s=12.345678 child_cpu_s=4.500000 "
            "avg_cpus=0.36 cg_cpu_s=18.250 peer_overlap=yes cc_calls=45 ld_calls=12 "
            "cache_scope=configure-subprocess cache_hits=0 cache_misses=0 cache_uncacheable=0 "
            "shared_cache_scope=global-shared-window shared_cache_hits=11 shared_cache_misses=3 "
            "shared_cache_uncacheable=5 exit_code=0",
            text,
        )
        self.assertIn("avg_cpus=n/a cg_cpu_s=n/a peer_overlap=unknown cc_calls=n/a ld_calls=n/a", text)
        self.assertIn(
            "[thinlto-res] phase=main target=ffmpeg link=1 cg=v2 eff_cpus=4 cpu_quota=max "
            "base_jobs=2 jobs=4 reason=available mem_avail_mib=14000->11500(obs_min=10500) "
            "cg_mem_mib=2000->4500(obs_peak=4800,max=max,high=15360) "
            "cg_swap_mib=0->0(obs_peak=0) swap_free_mib=6144->6144 "
            "oom_delta=0 oom_kill_delta=0 failcnt_delta=n/a cg_cpu_s=32.500 "
            "nr_throttled_delta=1 throttled_usec_delta=1200 exit_code=0",
            text,
        )
        self.assertIn("link=2 cg=none eff_cpus=n/a cpu_quota=n/a base_jobs=2 jobs=3 reason=accounting", text)
        self.assertNotIn("SECRET", text)
        self.assertNotIn("/secret/path", text)
        self.assertNotIn("nan", text)
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(metrics, "CGROUP", Path(tmp)), \
                mock.patch.object(metrics, "probe", return_value=""), \
                mock.patch.object(metrics.time, "monotonic", side_effect=[1.0, 2.0]), \
                mock.patch.object(os, "environ", dict(os.environ, CI_THINLTO_TRACE=str(Path(tmp) / "trace"))), \
                mock.patch("sys.stdout", new_callable=io.StringIO) as stdout:
            (Path(tmp) / "trace").write_text(
                "ffmpeg 4 available\nffmpeg 3 busy\nffmpeg 3 cooldown\nffmpeg 3 accounting\n",
                encoding="utf-8",
            )
            log = Path(tmp) / ".ninja_log"
            log.write_bytes(b"")
            metrics.report("main", log, {"time": 1.0, "ccache": {}})
            rep = stdout.getvalue()
            for expected in ("jobs=4 reason=available", "jobs=3 reason=busy",
                             "jobs=3 reason=cooldown", "jobs=3 reason=accounting"):
                self.assertIn(expected, rep)

    def test_terminal_link_markers_preserve_compile_and_full_lto(self) -> None:
        limits = load_script_module(REPO_ROOT / "overlays/apply_build_limits.py", "test_terminal_limits")
        tiers = load_script_module(REPO_ROOT / "overlays/apply_full_lto_tiers.py", "test_terminal_tiers")
        for name, command in (("ffmpeg", "${MAKE}"), ("mpv", "${EXEC} LTO_JOB=1 PDB=1 ninja -C <BINARY_DIR>")):
            text = (f"ExternalProject_Add({name}\n    CONFIGURE_COMMAND ${{EXEC}} CONF=1 configure\n"
                    f"    BUILD_COMMAND {command}\n    INSTALL_COMMAND ${{MAKE}} install\n)\n"
                    'ExternalProject_Add(other\n    BUILD_COMMAND make\n)\n')
            patched, _ = limits.patch_commands(text, name)
            marker = f"env CI_THINLTO_TARGET={name} "
            self.assertEqual(patched.count(marker), 1)
            self.assertIn("BUILD_COMMAND " + marker, patched)
            self.assertEqual(limits.patch_commands(patched, name)[0], patched)
            self.assertNotIn("CI_THINLTO_TARGET", limits.patch_commands(text, "other")[0])
            if name == "ffmpeg":
                self.assertEqual(patched.count("env CI_CONFIGURE_TARGET=ffmpeg "), 1)
                self.assertIn("CONFIGURE_COMMAND env CI_CONFIGURE_TARGET=ffmpeg ${EXEC} CONF=1 configure", patched)
            else:
                self.assertNotIn("CI_CONFIGURE_TARGET", patched)
            self.assertNotIn("CI_CONFIGURE_TARGET", limits.patch_commands(text, "other")[0])
            if name == "mpv":
                self.assertIn("LTO_JOB=1 PDB=1 ninja -j${MAKEJOBS} -C", patched)
            promoted = tiers.mark_commands(patched, tiers.C_ENV_PREFIX)
            self.assertIn(marker + tiers.C_ENV_PREFIX, promoted)
            if name == "ffmpeg":
                self.assertIn("env CI_CONFIGURE_TARGET=ffmpeg " + tiers.C_ENV_PREFIX + " ${EXEC}", promoted)
            self.assertEqual(tiers.strip_markers(promoted), patched)
        # Wave-3 pre-configure curl hook keeps CI_CONFIGURE_TARGET=ffmpeg on the ${EXEC} COMMAND line.
        w3 = (
            "ExternalProject_Add(ffmpeg\n"
            "    CONFIGURE_COMMAND python3 wave3_helper.py fix curl --prefix ${MINGW_INSTALL_PREFIX}\n"
            "        COMMAND ${EXEC} CONF=1 <SOURCE_DIR>/configure\n"
            "    BUILD_COMMAND ${MAKE}\n"
            "    INSTALL_COMMAND ${MAKE} install\n"
            ")\n"
        )
        w3_patched, _ = limits.patch_commands(w3, "ffmpeg")
        self.assertEqual(w3_patched.count("env CI_CONFIGURE_TARGET=ffmpeg "), 1)
        self.assertIn("COMMAND env CI_CONFIGURE_TARGET=ffmpeg ${EXEC} CONF=1", w3_patched)
        self.assertEqual(limits.patch_commands(w3_patched, "ffmpeg")[0], w3_patched)
        w3_promoted = tiers.mark_commands(w3_patched, tiers.C_ENV_PREFIX)
        self.assertIn("env CI_CONFIGURE_TARGET=ffmpeg " + tiers.C_ENV_PREFIX + " ${EXEC}", w3_promoted)
        self.assertEqual(tiers.strip_markers(w3_promoted), w3_patched)

    def test_ccache_per_build_stats_and_reset(self) -> None:
        metrics = load_script_module(REPO_ROOT / "scripts/build_metrics.py", "test_cache_metrics")
        restored = dict(direct_cache_hit=73, preprocessed_cache_hit=103, cache_miss=12888,
                        stats_zeroed_timestamp=0, local_storage_write=100)
        current = dict(direct_cache_hit=80, preprocessed_cache_hit=104, cache_miss=12890,
                       stats_zeroed_timestamp=0, local_storage_write=103)
        self.assertEqual(metrics.cache_summary(restored, current),
                         "cacheable=10 hits=8 direct=7 preprocessed=1 misses=2 hit_rate=80.00% local_storage_write=3")
        self.assertIn("cacheable=0", metrics.cache_summary(restored, restored))
        for sample in ({}, restored, dict(current, cache_miss=0), dict(current, stats_zeroed_timestamp=3),
                       dict(current, direct_cache_hit=None)):
            self.assertIn("hit_rate=n/a", metrics.cache_summary(restored, sample))
        self.assertIn("hit_rate=n/a", metrics.cache_summary({}, current))
        self.assertEqual(metrics.counters("direct_cache_hit\t9\ncache_miss\toops\nother\t2", metrics.CACHE_KEYS),
                         {"direct_cache_hit": 9, "cache_miss": None})
        with mock.patch.object(metrics.subprocess, "check_output", side_effect=FileNotFoundError):
            self.assertEqual(metrics.probe("ccache", "--print-stats"), "")

    def test_isolated_package_stats_and_ninja_edges(self) -> None:
        metrics = load_script_module(REPO_ROOT / "scripts/build_metrics.py", "package_metrics")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            trace = root / "metrics"
            log = root / ".ninja_log"
            log.write_bytes(b"0\t99000\t0\taom-stamp/aom-build\t1\n")
            cursor = [log.stat().st_ino, log.stat().st_size]
            with log.open("ab") as stream:
                stream.write(b"0\t2100\t1\tpackages/openssl-prefix/src/openssl-stamp/openssl-build\t2\n"
                             b"100\t1100\t1\tlibjxl-stamp/libjxl-build\t3\n"
                             b"1100\t1150\t1\tlibjxl-stamp/libjxl-install\t4\n"
                             b"1200\t3200\t1\taom-stamp/aom-build\t5\n")
            times = metrics.build_times(log, cursor)
            self.assertEqual(times, {"openssl": "2.10", "libjxl": "1.00", "aom": "2.00"})
            (root / "metrics.openssl.ccache").write_text(
                "# /secret\ncache_miss\ndirect_cache_miss\ndirect_cache_hit\npreprocessed_cache_hit\n"
                "local_storage_write\n::error::token=PRIVATE_MARKER\n")
            (root / "metrics.libjxl.ccache").write_text("cache_miss\ncache_miss\n")
            # A failed build may have recorded cache events without a completed Ninja edge.
            (root / "metrics.harfbuzz.ccache").write_text("direct_cache_hit\n")
            with mock.patch("sys.stdout", new_callable=io.StringIO) as stdout:
                metrics.package_report(times, trace)
            text = stdout.getvalue()
            self.assertNotRegex(text, "secret|PRIVATE_MARKER|::error")
            self.assertIn("cacheable=3 hits=2 direct=1 preprocessed=1 misses=1 hit_rate=66.67% direct_rate=33.33%", text)
            self.assertRegex(text, r"target=libjxl build_s=1.00 .*cacheable=2 hits=0")
            self.assertRegex(text, r"target=aom build_s=2.00 .*cacheable=n/a")
            self.assertRegex(text, r"target=harfbuzz build_s=n/a .*cacheable=1 hits=1")

    def test_runner_and_phase_metrics(self) -> None:
        metrics = load_script_module(REPO_ROOT / "scripts/build_metrics.py", "test_runner_metrics")
        runner_os = SimpleNamespace(environ={"ImageVersion": "20261225.1", "TOKEN": "secret-value"}, cpu_count=lambda: 4)
        with mock.patch.object(metrics, "os", runner_os), \
                mock.patch.object(metrics, "probe", side_effect=[
                    "Model name: Test CPU\nThread(s) per core: 2\nSerial: secret-value\n",
                    "/dev/mapper/cow-root ext4\n", ""
                ]), mock.patch("sys.stdout", new_callable=io.StringIO) as stdout:
            metrics.runner()
            self.assertIn("image_version=20261225.1", stdout.getvalue())
            self.assertIn('cpu="Test CPU"', stdout.getvalue())
            self.assertIn("threads_per_core=2 root=cow-root fs=ext4", stdout.getvalue())
            self.assertNotIn("secret-value", stdout.getvalue())
        for mount, df, expected in (
            ("/dev/sda1 ext4", "/dev/root ext4", ("root", "ext4")),
            ("/dev/dm-3 xfs", "/dev/mapper/cow-root xfs", ("cow-root", "xfs")),
            ("", "/dev/root ext4", ("root", "ext4")),
            ("/dev/nvme0n1p2[/subvol] btrfs", "", ("nvme", "btrfs")),
            ("/dev/mapper/secret-value xfs", "", ("device-mapper", "xfs")),
            ("overlay overlay", "", ("overlay", "overlay")),
            ("UUID=secret-value unexpected", "", ("other", "n/a")),
            ("", "", ("other", "n/a")),
        ):
            with mock.patch.object(metrics, "probe", side_effect=[mount, "Filesystem Type\n" + df]):
                self.assertEqual(metrics.root_disk(), expected)
        with tempfile.TemporaryDirectory() as temp, mock.patch.object(metrics, "CGROUP", Path(temp)), \
                mock.patch.object(metrics, "probe") as probe, \
                mock.patch.object(metrics.time, "monotonic", side_effect=[2, 6]), \
                mock.patch("sys.stdout", new_callable=io.StringIO) as stdout:
            log = Path(temp) / ".ninja_log"
            log.write_bytes(b"# ninja log v5\n1\t6000\t2\told/mpv-stamp/mpv-build\tabc\n")
            cpu = Path(temp) / "cpu.stat"
            cpu.write_bytes(b"usage_usec 1000000\nnr_throttled 6\n")
            baseline = metrics.snapshot("pgo-gen", log)
            cpu.write_bytes(b"usage_usec 11000000\nnr_throttled 8\n")
            (Path(temp) / "memory.peak").write_bytes(b"2097152")
            with log.open("ab") as stream:
                stream.write(b"10\t1510\t3\tpackages/ffmpeg-prefix/src/ffmpeg-stamp/ffmpeg-build\tabc\n"
                             b"12\t1000\t4\tmpv-stamp/mpv-install\tabc\n")
            metrics.report("pgo-gen", log, baseline)
            output = stdout.getvalue()
            self.assertIn("phase=pgo-gen wall_s=4.00 avg_cpus=2.50 ffmpeg_build_s=1.50 mpv_build_s=n/a", output)
            self.assertIn("nr_throttled=2", output)
            self.assertIn("oom_kill=n/a cgroup_memory.peak_MiB=2", output)
            self.assertNotIn("[ccache]", output)
            probe.assert_not_called()
            log.write_bytes(b"")
            self.assertEqual(metrics.build_times(log, baseline["log"]), {})

    def test_failure_diagnostics_retry_and_resource_fallbacks(self) -> None:
        diag = load_script_module(REPO_ROOT / "scripts/build_diagnostics.py", "test_build_diagnostics")
        window = diag.Excerpt()
        for i, line in enumerate([
            "Text file busy", "[safe-make] Serial -j1 retry succeeded in /work",
            "FAILED: pkg", "make: *** [all] Error 2", "ld.lld: error: undefined symbol: symbol",
        ], 1):
            window.add(i, line)
        self.assertEqual(window.line, 5)
        self.assertEqual(len(list(diag.safe_lines(io.BytesIO(b"x" * 150000 + b"\nnext\n")))), 2)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "memory.events").write_text("oom 4\noom_kill 2\noom_group_kill 1\n", encoding="ascii")
            with mock.patch("sys.stdout", new_callable=io.StringIO) as output:
                diag.resource_summary(root, root)
                self.assertIn("oom=4 oom_kill=2 oom_group_kill=1", output.getvalue())
            (root / "memory.events").unlink()
            (root / "memory").mkdir()
            (root / "memory/memory.oom_control").write_text("oom_kill 3\n", encoding="ascii")
            with mock.patch("sys.stdout", new_callable=io.StringIO) as output:
                diag.resource_summary(root, root)
                self.assertIn("oom=n/a oom_kill=3", output.getvalue())
            stamp = root / "packages/pkg-prefix/src/pkg-stamp"
            stamp.mkdir(parents=True)
            (stamp / "pkg-install-out.log").write_text("error: stale success", encoding="utf-8")
            (stamp / "pkg-install").touch()
            (stamp / "pkg-build-err.log").write_text("error: relevant failure", encoding="utf-8")
            with mock.patch("sys.stdout", new_callable=io.StringIO) as output:
                diag.dump_logs(root, None)
                self.assertIn("UNFINISHED STEP", output.getvalue())
                self.assertNotIn("stale success", output.getvalue())

    def test_build_console_filter_and_status(self) -> None:
        diag = [sys.executable, str(REPO_ROOT / "scripts/build_diagnostics.py")]
        lines = [
            "https://name:SECRET_MARKER@example.com/repo", "https://example.com/a?sig=SECRET_MARKER",
            "Authorization: Basic SECRET_MARKER", 'config = {"password": "SECRET_MARKER"}',
            "ghp_SECRET_MARKER", "github_pat_SECRET_MARKER", "--token SECRET_MARKER",
            "credential=SECRET_MARKER", "ENV_VALUE_MARKER", "cookie: s=SECRET_MARKER",
            "-----BEGIN OPENSSH PRIVATE KEY-----", "PRIVATE_MARKER", "-----END OPENSSH PRIVATE KEY-----",
            "::error::unexpected", "##[warning]unexpected",
        ]
        env = dict(os.environ, GITHUB_ACTIONS="false", TEST_API_KEY="ENV_VALUE_MARKER", PGO_FAIL_ERROR_TAIL="\n".join(lines))
        child = ("import sys; print('normal progress'); print(" + repr("\n".join(lines)) + "); "
                 "print('ld.lld: error: missing definition', file=sys.stderr); sys.exit(37)")
        failed = subprocess.run([*diag, "run", "upstream-check", sys.executable, "-c", child], env=env,
                                capture_output=True, text=True, timeout=15)
        self.assertEqual(failed.returncode, 37, failed.stderr)
        self.assertIn("normal progress", failed.stdout)
        self.assertIn("[ci-failure] stage=upstream-check exit_code=37", failed.stdout)
        self.assertIn("[FIRST ERROR]", failed.stdout)
        self.assertIn("ld.lld: error: missing definition", failed.stdout)
        for key in ("RAM available/total", "swap free/total", "disk free/total", "oom_kill=", "exit_code=37"):
            self.assertIn(key, failed.stdout)
        self.assertNotRegex(failed.stdout + failed.stderr, r"_MARKER|(?m:^\s*::)|##\[")
        success = subprocess.run([*diag, "run", "container", sys.executable, "-c", "print('ok')"],
                                 capture_output=True, text=True, timeout=15, check=True)
        self.assertEqual(success.stdout.strip(), "ok")
        with tempfile.TemporaryDirectory() as tmp:
            status = Path(tmp) / "pgo.json"
            subprocess.run([*diag, "pgo-status", str(status), "x86-64", "token=SECRET_MARKER"],
                           check=True, env=env, timeout=10)
            self.assertNotIn("_MARKER", status.read_text(encoding="utf-8"))
        workflow = (REPO_ROOT / ".github/workflows/daily-build.yml").read_text(encoding="utf-8")
        self.assertIn("scripts/build_diagnostics.py run container docker run", workflow)
        self.assertIn("scripts/build_diagnostics.py run upstream-check python3 scripts/check_updates.py", workflow)
        self.assertEqual(workflow.count("uses: actions/upload-artifact@"), 2)

    def test_actions_failure_annotations_are_final_bounded_and_sanitized(self) -> None:
        def replay(stage: str, log: str, rc: int = 1, remaining: int = 0) -> str:
            cmd = [sys.executable, str(REPO_ROOT / "scripts/build_diagnostics.py"), "run", stage,
                   sys.executable, "-c", f"import sys; print({log!r}); sys.exit({rc})"]
            env = dict(os.environ, GITHUB_ACTIONS="true", CI_RETRIES_LEFT=str(remaining), TEST_TOKEN="ENV_SECRET")
            run = subprocess.run(cmd, capture_output=True, text=True, timeout=15, env=env)
            self.assertEqual(run.returncode, rc, run.stderr)
            self.assertNotRegex(run.stdout + run.stderr, r"ENV_SECRET|TOKEN_MARKER|##\[")
            commands = [s for s in run.stdout.splitlines() if s.lstrip().startswith("::")]
            if not rc or remaining:
                self.assertEqual(commands, [])
                return ""
            self.assertEqual(len(commands), 1, run.stdout)
            self.assertTrue(commands[0].startswith("::error title=CI failure::"))
            return commands[0]

        url = "https://codeberg.org/ccxvii/mujs.git"
        retry = "[check-updates] Retry wave 2/4 in 4s: mujs (fatal: Operation too slow.)"
        final = ("ERROR: [ci-check] Verification incomplete: unreachable upstream(s): mujs\n"
                 f"  - mujs [UNREACHABLE] {url} @ HEAD: fatal: unable to access '{url}/': "
                 "The requested URL returned error: 504")
        annotation = replay("upstream-check", retry + "\n" + final)
        self.assertIn(f"[upstream-check] mujs [UNREACHABLE] {url} @ HEAD - HTTP 504", annotation)
        self.assertNotIn("too slow", annotation)
        replay("upstream-check", retry + "\n[check-updates] Recovered 1 upstream(s)", rc=0)
        for status in ("MISSING_REF", "AMBIGUOUS_REF"):
            self.assertIn(status, replay("upstream-check", final.replace("UNREACHABLE", status)))
        replay("recipe-clone", "fatal: transient error", rc=128, remaining=1)
        self.assertIn("fatal: clone failed", replay("recipe-clone", "fatal: clone failed", rc=128))
        nested = ("fatal: earlier transient\n[ci-failure] stage=ninja file=build-ci.sh line=42 exit_code=17\n"
                  "[ci-cause] lib-build-err.log:7 ld.lld: error: undefined symbol: x\n"
                  "--- [FIRST ERROR] lib-build-err.log:7 (context +/-30) ---")
        self.assertIn("[ninja build-ci.sh:42] lib-build-err.log:7 ld.lld: error: undefined symbol: x",
                      replay("container", nested, rc=17))
        unsafe = ("::error::forged\n##[warning]forged\nerror: 90%0A ENV_SECRET ghp_TOKEN_MARKER "
                  "https://user:TOKEN_MARKER@example.org/repo " + "x" * 800)
        masked = replay("curated-shaders", unsafe)
        self.assertIn("90%250A", masked)
        self.assertLessEqual(len(masked), 630)
        self.assertTrue(masked.endswith("(exit 1)"))
        self.assertIn("[redacted credentials]", replay("image-pull", "error: password=TOKEN_MARKER"))
        self.assertIn("manifest unknown", replay("image-pull", "Error response from daemon: manifest unknown"))
        self.assertIn("ValueError: bad pin", replay("container", "Traceback (most recent call last):\nValueError: bad pin"))

    def test_release_revision_rejection_annotation_and_summary(self) -> None:
        workflow = (REPO_ROOT / ".github/workflows/daily-build.yml").read_text(encoding="utf-8")
        self.assertIn("scripts/build_diagnostics.py run release-revisions", workflow)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            summary, out = root / "summary.md", root / "merged.json"
            arches = ["x86-64-v3", "x86-64"]
            env = dict(os.environ, GITHUB_ACTIONS="true", CI_RETRIES_LEFT="0", GITHUB_STEP_SUMMARY=str(summary))
            cmd = [sys.executable, "scripts/build_diagnostics.py", "run", "release-revisions",
                   sys.executable, "scripts/release_revisions.py", "--dist", tmp, "--out", str(out),
                   "--matrix", json.dumps(arches), "--builder", "a" * 64, "--recipe", "b" * 40,
                   "--ffmpeg", "c" * 40, "--digest", "sha256:" + "d" * 64]

            def snapshot(arch, webp, mpv):
                folder = root / f"build-{arch}"
                folder.mkdir(exist_ok=True)
                commits = {"ffmpeg": "c" * 40, "mpv-winbuild-cmake": "b" * 40, "libwebp": webp, "mpv": mpv}
                data = json.dumps({
                    "verification_complete": True, "saved_utc": "2026-01-01T00:00:00Z",
                    "repo_sha": "a" * 64, "recipe_commit": "b" * 40, "ffmpeg_commit": "c" * 40,
                    "toolchain_digest": "sha256:" + "d" * 64, "upstream_commits": commits,
                    "revisions": {k: v[:12] for k, v in commits.items()},
                })
                (folder / "revisions.json").write_text(data, encoding="utf-8")
                for package in ("ffmpeg", "mpv"):
                    with zipfile.ZipFile(folder / f"{package}-gpl-win64-clang-{arch}-cfg-unit.zip", "w") as zf:
                        zf.writestr("revisions.json", data)

            snapshot("x86-64", "1" * 40, "2" * 40)
            snapshot("x86-64-v3", "3" * 40, "4" * 40)
            summary.write_text("Prior step\n", encoding="utf-8")
            run = subprocess.run(cmd, env=env, cwd=REPO_ROOT, capture_output=True, text=True, timeout=15, check=False)
            self.assertEqual(run.returncode, 1, run)
            self.assertFalse(out.exists())
            commands = [s for s in run.stdout.splitlines() if s.startswith("::")]
            self.assertEqual(len(commands), 1, run.stdout)
            self.assertTrue(commands[0].startswith("::error title=Release blocked::[release-revisions]"))
            report = summary.read_text(encoding="utf-8")
            self.assertTrue(report.startswith("Prior step\n\n### Release blocked"))
            for message in (commands[0], " ".join(report.split())):
                self.assertIn("cross-arch revision mismatch (x86-64 vs x86-64-v3)", message)
                self.assertIn("libwebp 111111111111 vs 333333333333", message)
                self.assertIn("mpv 222222222222 vs 444444444444", message)
                self.assertNotIn("Traceback", message)
            snapshot("x86-64-v3", "1" * 40, "2" * 40)
            ok = subprocess.run(cmd, env=env, cwd=REPO_ROOT, capture_output=True, text=True, timeout=15, check=True)
            self.assertEqual(ok.returncode, 0, ok)
            self.assertTrue(out.is_file())
            self.assertNotIn("::error", ok.stdout)
            self.assertEqual(summary.read_text(encoding="utf-8"), report)
            # Even identical snapshots cannot substitute a checkout newer than the shared pin.
            pins = json.loads(out.read_text(encoding="utf-8"))["upstream_commits"]
            out.unlink()
            pins["mpv"] = "5" * 40
            stale = subprocess.run([*cmd, "--upstream-pins", json.dumps(pins)], env=env, cwd=REPO_ROOT,
                                   capture_output=True, text=True, timeout=15, check=False)
            self.assertEqual(stale.returncode, 1)
            self.assertFalse(out.exists())
            self.assertIn("release: upstream matrix pin mismatch for mpv", stale.stdout)
            self.assertIn("upstream matrix pin mismatch for mpv", summary.read_text(encoding="utf-8"))

    def test_release_asset_rejection_is_filtered_and_preserves_failure(self) -> None:
        workflow = (REPO_ROOT / ".github/workflows/daily-build.yml").read_text(encoding="utf-8")
        self.assertIn("scripts/build_diagnostics.py run release-assets", workflow)
        body = textwrap.dedent(workflow.split("<<'PY_ASSETS'\n", 1)[1].split("\n          PY_ASSETS", 1)[0])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            summary = root / "summary.md"
            env = dict(os.environ, GITHUB_ACTIONS="true", CI_RETRIES_LEFT="0", GITHUB_STEP_SUMMARY=str(summary))
            cmd = [sys.executable, "scripts/build_diagnostics.py", "run", "release-assets",
                   sys.executable, "-", tmp, '["x86-64"]', "sha256:" + "d" * 64]
            for name in ("ffmpeg", "mpv"):
                with zipfile.ZipFile(root / f"{name}.zip", "w") as zf:
                    zf.writestr("ok", "ok")
            for name in ("a-```-%0A-ghp_TOKEN_MARKER", "b"):
                (root / f"build-report-{name}.json").write_text("{}", encoding="utf-8")
            for target in (str(summary), tmp, ""):
                run = subprocess.run(cmd, input=body, env=dict(env, GITHUB_STEP_SUMMARY=target),
                                     cwd=REPO_ROOT, capture_output=True, text=True, timeout=15, check=False)
                self.assertEqual(run.returncode, 1, run)
                self.assertIn("::error title=Release blocked::[release-assets] ERROR: Toolchain digest mismatch", run.stdout)
                self.assertIn("%250A", run.stdout)
                self.assertNotIn("TOKEN_MARKER", run.stdout + run.stderr)
            report = summary.read_text(encoding="utf-8")
            self.assertIn("Toolchain digest mismatch", report)
            self.assertNotIn("TOKEN_MARKER", report)
            self.assertEqual(report.count("```"), 2)
            (root / "mpv.zip").write_bytes(b"not a zip")
            broken = subprocess.run(cmd, input=body, env=env, cwd=REPO_ROOT, capture_output=True,
                                    text=True, timeout=15, check=False)
            self.assertEqual(broken.returncode, 1)
            self.assertIn("::error title=Release blocked::[release-assets] zipfile.BadZipFile", broken.stdout)
            self.assertIn("BadZipFile", summary.read_text(encoding="utf-8"))

    def test_package_job_limits_and_install_locks(self) -> None:
        limits = load_script_module(REPO_ROOT / "overlays/apply_build_limits.py", "test_build_limits")
        tiers = load_script_module(REPO_ROOT / "overlays/apply_full_lto_tiers.py", "test_limit_lto")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pkg = root / "packages"
            pkg.mkdir()
            top = root / "CMakeLists.txt"
            top.write_text("""cmake_minimum_required(VERSION 3.19)
project(offline NONE)
include(ExternalProject)
set(CPU_COUNT 32)
set(MAKEJOBS ${CPU_COUNT})
set(MINGW_INSTALL_PREFIX "${CMAKE_BINARY_DIR}/shared prefix")
include(packages/opus.cmake)
""", encoding="utf-8")
            recipe = pkg / "opus.cmake"
            recipe.write_text("""ExternalProject_Add(opus
    DOWNLOAD_COMMAND ""
    CONFIGURE_COMMAND ""
    BUILD_COMMAND ninja -C <BINARY_DIR>
    INSTALL_COMMAND ninja -C <BINARY_DIR> install
        COMMAND ${CMAKE_COMMAND} -E echo installed
    LOG_BUILD 1 LOG_INSTALL 1
)
""", encoding="utf-8")
            other = pkg / "other.cmake"
            other.write_text("""ExternalProject_Add(mixed
    BUILD_COMMAND ${EXEC}
        cargo -C <SOURCE_DIR> xtask install
        --prefix ${MINGW_INSTALL_PREFIX}
    INSTALL_COMMAND ""
)
ExternalProject_Add(nested
    BUILD_COMMAND ninja -C <BINARY_DIR> -j1
    INSTALL_COMMAND
        ${MAKE} install
        COMMAND python3 post_install.py
)
""", encoding="utf-8")
            for idx in range(2):
                self.assertEqual(limits.apply(root), 5)
                tiers.patch_packages(root, "gpl", ["opus"], [], False)
                actual = [p.read_text(encoding="utf-8") for p in (top, recipe, other)]
                if idx:
                    self.assertEqual(actual, previous)
                previous = actual
            self.assertIn("BUILD_COMMAND env FULL_LTO_PROMOTE=1 CCACHE_NAMESPACE=full-lto ninja -j${MAKEJOBS}", actual[1])
            self.assertIn("INSTALL_COMMAND " + limits.install_guard("opus") + " env FULL_LTO_PROMOTE=1", actual[1])
            self.assertIn("COMMAND " + limits.install_guard("opus") + " ${CMAKE_COMMAND}", actual[1])
            self.assertIn('INSTALL_COMMAND ""', actual[2])
            self.assertIn("BUILD_COMMAND " + limits.install_guard("mixed") + " ${EXEC}", actual[2])
            self.assertIn("BUILD_COMMAND ninja -C <BINARY_DIR> -j1", actual[2])
            self.assertIn("INSTALL_COMMAND " + limits.install_guard("nested") + " ${MAKE} install", actual[2])
            self.assertIn("COMMAND " + limits.install_guard("nested") + " python3 post_install.py", actual[2])
            if shutil.which("cmake") and shutil.which("ninja"):
                build = root / "build"
                for jobs in (2, 1):
                    subprocess.run(["cmake", "-S", str(root), "-B", str(build), "-G", "Ninja", f"-DMAKEJOBS={jobs}"],
                                   check=True, capture_output=True, timeout=30)
                    # CMake may put the install command in a separate *-impl
                    # script. Directory iteration order does not identify it.
                    scripts = (p.read_text(encoding="utf-8") for p in build.rglob("opus-install-*.cmake"))
                    commands = [s for s in scripts if "CI_INSTALL_LOCK_HELD=1" in s]
                    self.assertEqual(len(commands), 1)
                    command = commands[0]
                    self.assertIn(f"-j{jobs}", command)
                    self.assertIn("shared prefix/.ci-install.lock", command)
        build_script = (REPO_ROOT / "scripts/build-ci.sh").read_text(encoding="utf-8")
        self.assertLess(build_script.index("apply_wave3_parity.py"), build_script.index("apply_build_limits.py"))
        self.assertLess(build_script.index("apply_build_limits.py"), build_script.index("apply_full_lto_tiers.py"))
        self.assertIn('export CI_INSTALL_LOCK_FILE="$MINGW_PREFIX/.ci-install.lock"', build_script)

    def test_configure_scope_and_idempotence(self):
        limits = load_script_module(REPO_ROOT / "overlays/apply_build_limits.py", "configure_limits")
        for pkg in ("c-ares", "libarchive", "libsdl2", "ngtcp2", "curl", "cairo", "other"):
            base = "CONF=1 " if pkg in ("libarchive", "libsdl2", "cairo") else ""
            recipe = (f"ExternalProject_Add({pkg}\n    CONFIGURE_COMMAND\n"
                      "        ${EXEC} " + base + "${CMAKE_COMMAND} -GNinja\n"
                      "    BUILD_COMMAND ${EXEC} cmake --build .\n)\n")
            actual = limits.patch_commands(recipe, pkg)[0]
            self.assertEqual(actual, limits.patch_commands(actual, pkg)[0])
            self.assertEqual(actual.count("CONF=1"), int(bool(base) or pkg == "c-ares"))
            self.assertEqual(actual.count(f"CI_CONFIGURE_TARGET={pkg} "), int(pkg != "other"))
            self.assertIn("BUILD_COMMAND ${EXEC} cmake --build .", actual)
            self.assertIn("${CMAKE_COMMAND} -GNinja", actual)

    def test_extract_whisper_version_fallbacks(self) -> None:
        helper = load_script_module(REPO_ROOT / "overlays" / "wave3_helper.py", "test_wave3_whisper_version")
        self.assertEqual(helper._extract_whisper_version("project(whisper.cpp VERSION 1.7.6)"), "1.7.6")
        self.assertEqual(
            helper._extract_whisper_version(
                "set(WHISPER_VERSION_MAJOR 1)\n"
                "set(WHISPER_VERSION_MINOR 9)\n"
                "set(WHISPER_VERSION_PATCH 2)\n"
            ),
            "1.9.2",
        )
        self.assertEqual(helper._extract_whisper_version(""), "1.8.0")

    def test_apply_full_lto_tiers_idempotency_and_gpl_safety(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            packages = repo / "packages"
            packages.mkdir(parents=True)
            recipes = {
                "x264.cmake": "ExternalProject_Add(x264\n    CONFIGURE_COMMAND ${EXEC} CONF=1 cmake -S <SOURCE_DIR>\n    BUILD_COMMAND ${EXEC} ninja\n    INSTALL_COMMAND ${EXEC} ninja install\n)\n",
                "rav1e.cmake": "ExternalProject_Add(rav1e\n    INSTALL_COMMAND python3 helper.py --build-rav1e <SOURCE_DIR> ${MINGW_INSTALL_PREFIX}\n)\n",
                "librsvg.cmake": "ExternalProject_Add(librsvg\n    BUILD_COMMAND ${EXEC} LD_PRELOAD= python3 helper.py build_librsvg\n)\n",
                "fdk-aac.cmake": "ExternalProject_Add(fdk-aac\n    BUILD_COMMAND ${EXEC} make\n)\n",
                "libsoxr.cmake": "ExternalProject_Add(libsoxr\n    BUILD_COMMAND ${EXEC} make\n)\n",
                "libzimg.cmake": "ExternalProject_Add(libzimg\n    BUILD_COMMAND ${EXEC} make\n)\n",
                "freetype2.cmake": "ExternalProject_Add(freetype2\n    BUILD_COMMAND ${EXEC} make\n)\n",
            }
            for name, text in recipes.items():
                (packages / name).write_text(text, encoding="utf-8", newline="\n")
            cmd = [
                sys.executable, str(REPO_ROOT / "overlays" / "apply_full_lto_tiers.py"),
                "--repo", str(repo), "--license", "gpl", "--c-pkgs", "x264,soxr,zimg,freetype2,fdk-aac",
                "--rust-pkgs", "rav1e,librsvg",
            ]
            first = subprocess.run(cmd, capture_output=True, text=True)
            self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
            first_bytes = {p.name: p.read_bytes() for p in packages.glob("*.cmake")}
            second = subprocess.run(cmd, capture_output=True, text=True)
            self.assertEqual(second.returncode, 0, second.stdout + second.stderr)
            self.assertEqual(first_bytes, {p.name: p.read_bytes() for p in packages.glob("*.cmake")})
            self.assertIn(b"FULL_LTO_PROMOTE=1 CCACHE_NAMESPACE=full-lto", (packages / "x264.cmake").read_bytes())
            for package_file in ("libsoxr.cmake", "libzimg.cmake", "freetype2.cmake"):
                self.assertIn(
                    b"FULL_LTO_PROMOTE=1 CCACHE_NAMESPACE=full-lto",
                    (packages / package_file).read_bytes(),
                    f"missing C Full LTO marker in actual upstream stem {package_file}",
                )
            self.assertIn(b"CARGO_PROFILE_RELEASE_LTO=fat", (packages / "rav1e.cmake").read_bytes())
            self.assertIn(b"CARGO_PROFILE_RELEASE_LTO=fat", (packages / "librsvg.cmake").read_bytes())
            self.assertNotIn(b"FULL_LTO_PROMOTE=1", (packages / "fdk-aac.cmake").read_bytes())
            reset = subprocess.run(cmd + ["--reset-only"], capture_output=True, text=True)
            self.assertEqual(reset.returncode, 0, reset.stdout + reset.stderr)
            for p in packages.glob("*.cmake"):
                self.assertNotIn(b"FULL_LTO_PROMOTE=1", p.read_bytes())
                self.assertNotIn(b"CARGO_PROFILE_RELEASE_LTO=fat", p.read_bytes())

    def test_verify_toolchain_symlink_and_hardlink_auditing(self) -> None:
        verifier = load_script_module(REPO_ROOT / "scripts" / "verify_toolchain_release.py", "test_toolchain_link_audit")
        self.assertEqual(
            verifier.audit_verbose_listing(
                ["lrwxrwxrwx user/group 0 2026-12-10 12:00 bin/cc -> clang"], 120000
            ),
            1,
        )
        with self.assertRaisesRegex(ValueError, "bin/cc.*absolute target"):
            verifier.audit_verbose_listing(
                ["lrwxrwxrwx user/group 0 2026-12-10 12:00 bin/cc -> /usr/bin/clang"], 120000
            )
        with self.assertRaisesRegex(ValueError, "bin/evil.*escapes extraction root"):
            verifier.audit_verbose_listing(
                ["lrwxrwxrwx user/group 0 2026-12-10 12:00 bin/evil -> ../../etc/passwd"], 120000
            )
        with self.assertRaisesRegex(ValueError, "traversal"):
            verifier.audit_verbose_listing(
                ["hrw-r--r-- user/group 0 2026-12-10 12:00 a link to ../b"], 120000
            )

    def test_verify_toolchain_release_manifest_and_safe_extract(self) -> None:
        verifier = load_script_module(REPO_ROOT / "scripts" / "verify_toolchain_release.py", "test_verify_toolchain_release")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            archive = b"synthetic-archive"
            digest = hashlib.sha256(archive).hexdigest()
            sums = root / "SHA256SUMS-toolchain.txt"
            sums.write_text(f"{digest}  toolchain-llvm23-host.tar.zst\n", encoding="ascii", newline="\n")
            metadata = root / "toolchain-metadata.json"
            meta_obj = {
                "repository": "TSAI82118/FFMPEG-MPV-CLANG23-BUILD",
                "clang_version": "23",
                "recipe_commit": "a" * 40,
                "archives": {"toolchain-llvm23-host.tar.zst": {"sha256": digest, "size_bytes": len(archive)}},
            }
            metadata.write_text(json.dumps(meta_obj), encoding="utf-8")
            args = SimpleNamespace(
                sums_file=str(sums), metadata_file=str(metadata), repo="tsai82118/ffmpeg-mpv-clang23-build",
                expected_sums_sha256=hashlib.sha256(sums.read_bytes()).hexdigest(), expected_clang_ver="23", check_glibc=False,
                require_archive=["toolchain-llvm23-host.tar.zst"],
            )
            self.assertIn("toolchain-llvm23-host.tar.zst", verifier.verify_manifest(args)["archives"])
            args.require_archive = ["toolchain-llvm23-rustup.tar.zst"]
            with self.assertRaisesRegex(ValueError, "required archive.*rustup"):
                verifier.verify_manifest(args)
            args.require_archive = ["toolchain-llvm23-host.tar.zst"]
            args.expected_sums_sha256 = "0" * 64
            with self.assertRaisesRegex(ValueError, "expected-sums-sha256"):
                verifier.verify_manifest(args)
            args.expected_sums_sha256 = ""
            meta_obj["archives"]["toolchain-llvm23-host.tar.zst"]["sha256"] = "b" * 64
            metadata.write_text(json.dumps(meta_obj), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "digest mismatch"):
                verifier.verify_manifest(args)
            meta_obj["archives"] = {}
            metadata.write_text(json.dumps(meta_obj), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "exactly match"):
                verifier.verify_manifest(args)

            fake_archive = root / "valid.tar.zst"
            fake_archive.write_bytes(archive)
            destination = root / "extracted"
            listing = "-rw-r--r-- user/group 4 2026-12-10 12:00 safe.txt\n"

            def fake_tar_run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
                if "-tvf" in cmd:
                    return subprocess.CompletedProcess(cmd, 0, listing, "")
                target = Path(cmd[cmd.index("-C") + 1]) / "safe.txt"
                target.write_text("safe", encoding="utf-8")
                return subprocess.CompletedProcess(cmd, 0, "", "")

            extract_args = SimpleNamespace(
                archive=str(fake_archive), dest=str(destination), expected_sha256=hashlib.sha256(archive).hexdigest(),
                expected_size=len(archive), max_files=120000,
            )
            with mock.patch.object(verifier.subprocess, "run", side_effect=fake_tar_run):
                result = verifier.safe_extract(extract_args)
            self.assertEqual(result["members"], 1)
            self.assertEqual((destination / "safe.txt").read_text(encoding="utf-8"), "safe")
            with self.assertRaisesRegex(ValueError, "traversal"):
                verifier.audit_verbose_listing(["-rw-r--r-- user/group 1 2026-12-10 12:00 ../evil"], 120000)
            with self.assertRaisesRegex(ValueError, "special file"):
                verifier.audit_verbose_listing(["brw-r--r-- user/group 1 2026-12-10 12:00 device"], 120000)

    def test_verify_build_cfg_load_config_and_stray_dll_and_zip_guards(self) -> None:
        verify_build = load_script_module(REPO_ROOT / "scripts" / "verify_build.py", "test_verify_build_imports")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bad_cfg_stage = root / "bad-cfg"
            for name in ("ffmpeg.exe", "ffprobe.exe", "ffplay.exe"):
                make_minimal_pe64(bad_cfg_stage / name, guard_cf=True, valid_cfg_table=False)
            result = subprocess.run(
                [sys.executable, str(REPO_ROOT / "scripts" / "verify_build.py"), "--stage-dir", str(bad_cfg_stage),
                 "--package", "ffmpeg", "--no-report", "--allow-no-lto", "--allow-no-vmaf"],
                capture_output=True, text=True,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("valid instrumented CFG", result.stderr)

            stray_stage = root / "stray"
            for name in ("ffmpeg.exe", "ffprobe.exe", "ffplay.exe"):
                make_minimal_pe64(stray_stage / name)
            (stray_stage / "extra.dll").write_bytes(b"stray")
            result = subprocess.run(
                [sys.executable, str(REPO_ROOT / "scripts" / "verify_build.py"), "--stage-dir", str(stray_stage),
                 "--package", "ffmpeg", "--no-report", "--allow-no-lto", "--allow-no-vmaf"],
                capture_output=True, text=True,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("Unexpected PE", result.stderr)

            symlink_zip = root / "symlink.zip"
            with zipfile.ZipFile(symlink_zip, "w") as zf:
                zf.writestr("mpv-root/mpv.exe", b"pe")
                zf.writestr("mpv-root/mpv.com", b"pe")
                info = zipfile.ZipInfo("mpv-root/link.dll")
                info.create_system = 3
                info.external_attr = (stat.S_IFLNK | 0o777) << 16
                zf.writestr(info, "../target.dll")
            with self.assertRaisesRegex(ValueError, "symlink or special-file"):
                verify_build.resolve_stage_dir(symlink_zip, package="mpv")

            imported = root / "imports.exe"
            make_minimal_pe64(imported)
            add_pe_import(imported, "kernel32.dll")
            add_pe_import(imported, "vapoursynth.dll", delay=True)
            info = verify_build.parse_pe_info(imported)
            self.assertEqual(info["Direct"], ["kernel32.dll"])
            self.assertEqual(info["Delay"], ["vapoursynth.dll"])
            self.assertEqual(verify_build.classify_import("kernel32.dll"), "windows_inbox")
            self.assertEqual(verify_build.classify_import("vulkan-1.dll"), "graphics_loader")
            self.assertEqual(verify_build.classify_import("opencl.dll", allow_opencl=True), "opencl_loader")
            self.assertIsNone(verify_build.classify_import("opencl.exe", allow_opencl=True))
            self.assertEqual(verify_build.classify_import("vapoursynth.dll", is_delay=True), "optional_delay_load")
            self.assertIsNone(verify_build.classify_import("vapoursynth.dll"))

    def test_build_ci_full_lto_wrapper_and_overlay_contracts(self) -> None:
        build_ci = (REPO_ROOT / "scripts" / "build-ci.sh").read_text(encoding="utf-8")
        self.assertIn("FULL_LTO_WRAPPED_TOOLS=(", build_ci)
        self.assertIn("restore_full_lto_clang_wrappers()", build_ci)
        self.assertIn("[[ -w \"$CLANG_ROOT/bin\" ]]", build_ci)
        for tool in ("clang", "clang++", "gcc", "g++", "c++"):
            self.assertIn(f"x86_64-w64-mingw32-{tool}", build_ci)
        self.assertIn("detect_vm_resources.py", build_ci)
        self.assertIn("apply_full_lto_tiers.py", build_ci)
        wave3 = (REPO_ROOT / "overlays" / "apply_wave3_parity.py").read_text(encoding="utf-8")
        self.assertIn('"CPPFLAGS=\'-U_FORTIFY_SOURCE -D_FORTIFY_SOURCE=0\'"', wave3)
        self.assertNotIn("BUILD_COMMAND ${MAKE} CFLAGS=", wave3)
        self.assertIn("--exclude-all-symbols", wave3)
        self.assertIn('--full-lto-tier "$FULL_LTO_TIER"', build_ci)
        self.assertIn('-Xlink=-opt:lldltopartitions=1', build_ci)
        self.assertIn("BUILD_INCREMENTAL_OK=1", build_ci)
        self.assertIn("--ffmpeg-commit", build_ci)
        self.assertIn('git -C "$FFMPEG_SRC_DIR" rev-parse HEAD', build_ci)
        self.assertIn('"$ACTUAL_FFMPEG_HEAD" != "$FFMPEG_COMMIT"', build_ci)
        self.assertIn('=~ ^[0-9a-f]{40}$', build_ci)
        self.assertNotIn("chmod -R a+rwX", build_ci)
        self.assertIn('chown -R "${target_uid}:${target_gid}" "$dir" || true', build_ci)
        self.assertIn("chmod -R u+rwX,go+rX,go-w", build_ci)
        self.assertIn('FULL_LTO_TIER="$AUTO_FULL_LTO_TIER"', build_ci)
        self.assertIn('THINLTO_CACHE_DIR="$BUILD_DIR/thinlto-cache"', build_ci)
        self.assertIn('BUILD_DIR="$WORK_DIR/build64-clang-${GCC_ARCH}"', build_ci)
        self.assertIn("cleanup_thinlto_cache()", build_ci)
        self.assertIn('"${AUTO_AUTO_PRUNE_BUILD:-0}" == "1"', build_ci)
        build_done_pos = build_ci.index('if ! ninja -C "$BUILD_DIR" -j "$TOP_NINJA_JOBS" mpv')
        prune_pos = build_ci.index("cleanup_thinlto_cache\nreport_ccache_stats", build_done_pos)
        success_prune_pos = build_ci.index(
            "fi\nfinish_build_metrics main\nBUILD_INCREMENTAL_OK=1\nstop_ci_heartbeat\ncleanup_thinlto_cache",
            build_done_pos,
        )
        stage_pos = build_ci.index("# Stage TWO independent archives", build_done_pos)
        self.assertLess(build_done_pos, prune_pos)
        self.assertLess(success_prune_pos, stage_pos)
        self.assertLess(prune_pos, stage_pos)
        self.assertIn('ln -sfn "$CCACHE_DIR" "$MINGW_PREFIX/ccache"', build_ci)
        self.assertEqual(build_ci.count("export CCACHE_DIR"), 2)
        self.assertIn("verify_ccache_setup()", build_ci)
        self.assertIn("\nverify_ccache_setup\n", build_ci)
        self.assertLess(build_ci.index("\nverify_ccache_setup\n"), build_done_pos)
        self.assertIn("report_ccache_stats()", build_ci)
        self.assertEqual(build_ci.count("report_ccache_stats || true"), 2)
        self.assertIn('CCACHE_DIR="$CCACHE_DIR" ccache --get-config=cache_dir', build_ci)
        self.assertIn('CCACHE_DIR="$CCACHE_DIR" ccache --show-config', build_ci)
        self.assertIn('CCACHE_DIR="$CCACHE_DIR" ccache --show-stats --verbose', build_ci)
        self.assertNotIn('CCACHE_CONFIGPATH="$MINGW_PREFIX/ccache/ccache.conf" ccache -s 2>/dev/null ||', build_ci)
        self.assertNotIn("CCACHE_CONFIGPATH", build_ci)
        for flag in (
            "--top-jobs", "--lto-jobs", "--cargo-jobs", "--no-fast-opt",
            "--auto-fetch-toolchain", "--toolchain-sums-sha256", "preflight_hybrid_full_lto",
            "-Xlink=-opt:lldlto=3", "-DLLD_LTO_ALL_THREADS=OFF", '-j "$TOP_NINJA_JOBS"',
        ):
            self.assertIn(flag, build_ci)
        self.assertIn('if [[ ! "${AUTO_FULL_LTO_PARTITIONS:-}" =~ ^(0|1)$ ]]', build_ci)
        cmake_pos = build_ci.index("cmake -G Ninja")
        llvm_wrapper_pos = build_ci.index('ninja -C "$BUILD_DIR" -j "$SUB_MAKEJOBS" llvm-wrapper', cmake_pos)
        compiler_loop_pos = build_ci.index('for compiler in "$HOST_CLANG" "$CROSS_CLANG"; do', llvm_wrapper_pos)
        preflight_pos = build_ci.index("preflight_hybrid_full_lto && install_full_lto_clang_wrappers", cmake_pos)
        self.assertLess(cmake_pos, llvm_wrapper_pos)
        self.assertLess(llvm_wrapper_pos, compiler_loop_pos)
        self.assertLess(compiler_loop_pos, preflight_pos)
        self.assertNotIn(
            "preflight_hybrid_full_lto && install_full_lto_clang_wrappers",
            build_ci[:cmake_pos],
        )
        early_relocate_pos = build_ci.index('relocate_clang_symlinks "$CLANG_ROOT/bin"')
        self.assertNotIn('"$CROSS_CLANG" --version', build_ci[early_relocate_pos:cmake_pos])
        self.assertIn('CCACHE_DISABLE=1 "$HOST_CLANG" --version 2>&1', build_ci[:cmake_pos])
        self.assertIn('CCACHE_DISABLE=1 "$compiler" --version 2>&1', build_ci)
        self.assertIn("preview", build_ci)
        self.assertIn('CCACHE_DISABLE=1 "$CROSS_CLANG"', build_ci)
        self.assertIn("-Wl,-Xlink=-opt:lldltopartitions=1", build_ci)
        self.assertIn(r'b"\x7fELF"', build_ci)
        self.assertIn("p.symlink_to(cand_name)", build_ci)
        self.assertIn('ninja -C "$BUILD_DIR" -t query llvm-wrapper', build_ci)
        self.assertNotIn("-t targets all", build_ci)
        self.assertIn("discard_stale_full_lto_backups", build_ci)
        self.assertIn('if [[ "$FULL_LTO_WRAPPERS_ACTIVE" -eq 1 ]]; then', build_ci)
        self.assertIn(".ci-full-${tool}", build_ci)
        self.assertIn("sed 's/-flto=thin/-flto=full/g'", build_ci)
        self.assertIn(r'exec -a "\$0" "\$full_orig"', build_ci)
        self.assertIn(r'exec -a "\$0" "\$orig" "\$@"', build_ci)
        self.assertIn('FULL_LTO_WRAPPERS_ACTIVE=1\n    for tool in', build_ci)
        self.assertIn('[[ -L "$path" ]]', build_ci)
        self.assertIn('link_target_name="$(basename "$(readlink "$path")")"', build_ci)
        self.assertIn('"${CROSS_CLANG}++" -### -x c++', build_ci)
        self.assertIn('WORK_DIR="$(realpath -m "$WORK_DIR")"', build_ci)
        self.assertIn('TOOLCHAIN_DIR="$(realpath -m "$TOOLCHAIN_DIR")"', build_ci)
        self.assertIn("=()`<>|&]", build_ci)
        self.assertIn(
            'FULL_LTO_PROMOTE=1 CCACHE_DISABLE=1 "$CROSS_CLANG" -### -c "$BUILD_DIR/.full-lto-preflight/a1.c" 2>&1',
            build_ci,
        )
        self.assertIn('grep -Fq -- "-march=$GCC_ARCH"', build_ci)
        self.assertIn('grep -Fq -- "$MINGW_PREFIX"', build_ci)
        self.assertIn("full_lto_vsprintf_ref)(char *, const char *, va_list)", build_ci)
        self.assertNotIn("full_lto_vsprintf_ref)(char *, const char *, ...)", build_ci)
        self.assertIn("#include <stdarg.h>", build_ci)
        self.assertIn("va_start(ap, fmt)", build_ci)
        self.assertIn('LTO=0 CCACHE_DISABLE=1 "$CROSS_CLANG"', build_ci)
        self.assertIn(r'LTO=0 exec -a "\$0" "\$orig"', build_ci)
        self.assertIn(r'"\$orig" "\${args[@]}" -flto=full', build_ci)
        self.assertEqual(build_ci.count('FULL_LTO_TIER="off"'), 2)
        self.assertIn(
            'if [[ -z "$ACTIVE_FULL_LTO_C_PKGS" && -z "$ACTIVE_FULL_LTO_RUST_PKGS" ]]; then',
            build_ci,
        )
        fetch_toolchain = (REPO_ROOT / "scripts" / "fetch-toolchain.sh").read_text(encoding="utf-8")
        for needle in (
            "--expected-sums-sha256", "verify_toolchain_release.py", "verify-manifest", "safe-extract",
            "--proto '=https' --proto-redir '=https' --tlsv1.2",
        ):
            self.assertIn(needle, fetch_toolchain)
        self.assertIn('CCACHE_DISABLE=1 "$clang_bin" --version 2>&1', fetch_toolchain)
        self.assertIn("preview", fetch_toolchain)
        self.assertIn("clang_root[^/", fetch_toolchain)
        self.assertIn('data.startswith(b"#!")', fetch_toolchain)
        self.assertIn(r'b"\x7fELF"', fetch_toolchain)
        self.assertIn("for cmd in curl tar zstd python3", fetch_toolchain)
        self.assertNotIn('"$CLANG_BIN" --version | head', fetch_toolchain)
        self.assertIn("sysroot-x86-64(?:-v3)?", fetch_toolchain)
        self.assertIn("sysroot-x86-64(?:-v3)?", build_ci)
        curl_lines = [line.strip() for line in fetch_toolchain.splitlines() if re.match(r"^\s*curl\b", line)]
        self.assertTrue(curl_lines)
        self.assertTrue(all("--proto '=https' --proto-redir '=https' --tlsv1.2" in line for line in curl_lines))
        vmaf = (REPO_ROOT / "overlays" / "apply_vmaf_overlay.py").read_text(encoding="utf-8")
        self.assertIn("COMMAND python3 @WAVE3_HELPER@ fix vmaf", vmaf)
        self.assertNotIn("COMMAND bash -c", vmaf)
        wave3_helper = (REPO_ROOT / "overlays" / "wave3_helper.py").read_text(encoding="utf-8")
        self.assertIn("def _safe_https_fetch(", wave3_helper)
        self.assertIn("def safe_extract_tar_files(", wave3_helper)
        self.assertNotIn("curl -fsSL https://github.com/lu-zero/cargo-c/releases/latest/download", wave3_helper)
        extra_codecs = (REPO_ROOT / "overlays" / "apply_extra_codecs.py").read_text(encoding="utf-8")
        self.assertIn('env.setdefault("CARGO_PROFILE_RELEASE_LTO", "thin")', extra_codecs)
        windows_verify = (REPO_ROOT / "scripts" / "Verify-WindowsBuild.ps1").read_bytes().decode("utf-8-sig")
        self.assertIn("sine=f=440:d=3.0", windows_verify)

    def test_relocate_clang_wrappers_rewrites_text_scripts_and_skips_elf(self) -> None:
        build_ci = (REPO_ROOT / "scripts" / "build-ci.sh").read_text(encoding="utf-8")
        start = build_ci.index("<<'FIXSYM'\n") + len("<<'FIXSYM'\n")
        end = build_ci.index("\nFIXSYM\n", start)
        reloc_src = build_ci[start:end]
        elf_bytes = b"\x7fELF\x02\x01\x01\x00/tmp/toolchain-out/clang_root_23/bin/clang\x00"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bin_dir = root / "clang_root_23" / "bin"
            bin_dir.mkdir(parents=True)
            stale_mingw = root / "stale" / "x86_64-w64-mingw32"
            stale_mingw.mkdir(parents=True)
            wrapper = bin_dir / "x86_64-w64-mingw32-clang"
            wrapper.write_text(
                "#!/bin/sh\n"
                'exec /tmp/toolchain-out/clang_root_23/bin/clang "$@"\n'
                'PATH="/usr/bin:/tmp/toolchain-out/clang_root_23/bin:$PATH"\n'
                'CLANG_ROOT="/tmp/toolchain-out/clang_root_23"\n'
                'ROOT="$(dirname /tmp/toolchain-out/clang_root_23)"\n'
                'PKG_CONFIG_LIBDIR="/work/old/build/x86_64-w64-mingw32/lib/pkgconfig:/work/old/build/x86_64-w64-mingw32/share/pkgconfig"\n'
                f'exec {stale_mingw.as_posix()}/bin/clang "$@"\n'
                'exec /usr/x86_64-w64-mingw32/bin/clang "$@"\n'
                'exec /opt/toolchain/sysroot-x86-64-v3/bin/clang "$@"\n'
                'exec /tmp/toolchain-out/sysroot-x86-64/bin/clang "$@"\n',
                encoding="utf-8",
                newline="\n",
            )
            wrapper.chmod(0o755)
            elf_file = bin_dir / "clang"
            elf_file.write_bytes(elf_bytes)
            elf_file.chmod(0o755)
            reloc_py = root / "relocate_clang_symlinks.py"
            reloc_py.write_text(reloc_src, encoding="utf-8", newline="\n")
            env = os.environ.copy()
            env.update(
                {
                    "PATH": "",
                    "CLANG_ROOT": "/opt/toolchain/clang_root_23",
                    "MINGW_PREFIX": "/work/build64-clang-x86-64-v3/x86_64-w64-mingw32",
                }
            )
            result = subprocess.run(
                [sys.executable, str(reloc_py), str(bin_dir)],
                capture_output=True,
                text=True,
                env=env,
                cwd=str(root),
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            expected_clang = os.path.abspath("/opt/toolchain/clang_root_23")
            expected_mingw = os.path.abspath("/work/build64-clang-x86-64-v3/x86_64-w64-mingw32")
            rewritten = wrapper.read_text(encoding="utf-8")
            self.assertIn(f"exec {expected_clang}/bin/clang", rewritten)
            self.assertIn('PATH="/usr/bin:' + expected_clang + '/bin:$PATH"', rewritten)
            self.assertIn(f'CLANG_ROOT="{expected_clang}"', rewritten)
            self.assertNotIn(f'CLANG_ROOT="{expected_clang}/"', rewritten)
            self.assertIn(f'ROOT="$(dirname {expected_clang})"', rewritten)
            self.assertIn(
                f'PKG_CONFIG_LIBDIR="{expected_mingw}/lib/pkgconfig:{expected_mingw}/share/pkgconfig"',
                rewritten,
            )
            self.assertIn(f"{expected_mingw}/bin/clang", rewritten)
            self.assertNotIn(stale_mingw.as_posix(), rewritten)
            self.assertNotIn("sysroot-x86-64-v3", rewritten)
            self.assertNotIn("/tmp/toolchain-out/sysroot-x86-64", rewritten)
            self.assertIn("/usr/x86_64-w64-mingw32/bin/clang", rewritten)
            self.assertNotIn("/tmp/toolchain-out/clang_root_23", rewritten)
            self.assertNotIn("/work/old/build/x86_64-w64-mingw32", rewritten)
            self.assertEqual(elf_file.read_bytes(), elf_bytes)
            if os.name == "posix":
                self.assertTrue(wrapper.stat().st_mode & 0o111)

            rel_wrapper = bin_dir / "rel-clang"
            rel_wrapper.write_text(
                "#!/bin/sh\n"
                'exec /tmp/toolchain-out/clang_root_23/bin/clang "$@"\n'
                'CLANG_ROOT="/tmp/toolchain-out/clang_root_23"\n',
                encoding="utf-8",
                newline="\n",
            )
            rel_wrapper.chmod(0o755)
            env_rel = os.environ.copy()
            env_rel.update({"PATH": "", "CLANG_ROOT": "relative/clang_root_99", "MINGW_PREFIX": ""})
            rel_result = subprocess.run(
                [sys.executable, str(reloc_py), str(bin_dir)],
                capture_output=True,
                text=True,
                env=env_rel,
                cwd=str(root),
            )
            self.assertEqual(rel_result.returncode, 0, rel_result.stdout + rel_result.stderr)
            expected_rel_clang = str(root / "relative" / "clang_root_99")
            self.assertTrue(os.path.isabs(expected_rel_clang))
            rewritten_rel = rel_wrapper.read_text(encoding="utf-8")
            self.assertIn(f"exec {expected_rel_clang}/bin/clang", rewritten_rel)
            self.assertIn(f'CLANG_ROOT="{expected_rel_clang}"', rewritten_rel)
            self.assertEqual(elf_file.read_bytes(), elf_bytes)

    def test_fetch_toolchain_wrapper_relocation_rewrites_colon_lists_and_sysroot(self) -> None:
        fetch = (REPO_ROOT / "scripts" / "fetch-toolchain.sh").read_text(encoding="utf-8")
        marker = "<<'PY_RELOCATE_WRAPPERS'\n"
        start = fetch.index(marker) + len(marker)
        end = fetch.index("\nPY_RELOCATE_WRAPPERS\n", start)
        reloc_src = fetch[start:end]
        elf_bytes = b"\x7fELF\x02\x01\x01\x00/tmp/toolchain-out/clang_root_23/bin/clang\x00"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bin_dir = root / "clang_root_23" / "bin"
            bin_dir.mkdir(parents=True)
            wrapper = bin_dir / "x86_64-w64-mingw32-clang"
            wrapper.write_text(
                "#!/bin/sh\n"
                'exec /tmp/toolchain-out/clang_root_23/bin/clang "$@"\n'
                'PATH="/usr/bin:/tmp/toolchain-out/clang_root_23/bin:$PATH"\n'
                'CLANG_ROOT="/tmp/toolchain-out/clang_root_23"\n'
                'ROOT="$(dirname /tmp/toolchain-out/clang_root_23)"\n'
                'PKG_CONFIG_LIBDIR="/work/old/build/x86_64-w64-mingw32/lib/pkgconfig:/work/old/build/x86_64-w64-mingw32/share/pkgconfig"\n'
                'exec /usr/x86_64-w64-mingw32/bin/clang "$@"\n'
                'exec /opt/toolchain/sysroot-x86-64/bin/clang "$@"\n'
                'exec /tmp/toolchain-out/sysroot-x86-64/bin/clang "$@"\n',
                encoding="utf-8",
                newline="\n",
            )
            wrapper.chmod(0o755)
            elf_file = bin_dir / "clang"
            elf_file.write_bytes(elf_bytes)
            elf_file.chmod(0o755)
            reloc_py = root / "relocate_fetch_wrappers.py"
            reloc_py.write_text(reloc_src, encoding="utf-8", newline="\n")
            env = os.environ.copy()
            env["PATH"] = ""
            result = subprocess.run(
                [
                    sys.executable,
                    str(reloc_py),
                    str(bin_dir),
                    "relout/clang_root_23",
                    "relout/sysroot-x86-64-v3",
                ],
                capture_output=True,
                text=True,
                env=env,
                cwd=str(root),
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            expected_clang = str(root / "relout" / "clang_root_23")
            expected_sysroot = str(root / "relout" / "sysroot-x86-64-v3")
            self.assertTrue(os.path.isabs(expected_clang))
            self.assertTrue(os.path.isabs(expected_sysroot))
            rewritten = wrapper.read_text(encoding="utf-8")
            self.assertIn(f"exec {expected_clang}/bin/clang", rewritten)
            self.assertIn('PATH="/usr/bin:' + expected_clang + '/bin:$PATH"', rewritten)
            self.assertIn(f'CLANG_ROOT="{expected_clang}"', rewritten)
            self.assertIn(f'ROOT="$(dirname {expected_clang})"', rewritten)
            self.assertIn(
                f'PKG_CONFIG_LIBDIR="{expected_sysroot}/lib/pkgconfig:{expected_sysroot}/share/pkgconfig"',
                rewritten,
            )
            self.assertIn(f"{expected_sysroot}/bin/clang", rewritten)
            self.assertNotIn("/opt/toolchain/sysroot-x86-64/", rewritten)
            self.assertNotIn("/tmp/toolchain-out/sysroot-x86-64", rewritten)
            self.assertIn("/usr/x86_64-w64-mingw32/bin/clang", rewritten)
            self.assertNotIn("/tmp/toolchain-out/clang_root_23", rewritten)
            self.assertNotIn("/work/old/build/x86_64-w64-mingw32", rewritten)
            self.assertEqual(elf_file.read_bytes(), elf_bytes)

    def test_toolchain_repackage_python_relocates_text_wrappers(self) -> None:
        tc_txt = (REPO_ROOT / ".github" / "workflows" / "toolchain.yml").read_text(encoding="utf-8")
        anchor = tc_txt.index('CLANG_BIN="/tmp/toolchain-out/clang_root_${CLANG_VER}/bin"')
        marker = "python3 -c '\n"
        start = tc_txt.index(marker, anchor) + len(marker)
        end_marker = "\n" + " " * 10 + "' \"$CLANG_VER\" \"$CLANG_BIN\""
        end = tc_txt.index(end_marker, start)
        raw_block = tc_txt[start:end]
        code = "\n".join(
            line[10:] if line.startswith(" " * 10) else line
            for line in raw_block.splitlines()
        ) + "\n"
        elf_bytes = b"\x7fELF\x02\x01\x01\x00/opt/toolchain/clang_root_23/bin/clang\x00"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bin_dir = root / "clang_root_23" / "bin"
            bin_dir.mkdir(parents=True)
            wrapper = bin_dir / "x86_64-w64-mingw32-clang"
            wrapper.write_text(
                "#!/bin/bash\n"
                'exec /opt/toolchain/clang_root_23/bin/clang "$@"\n'
                'exec /opt/toolchain/sysroot-x86-64-v3/bin/clang "$@"\n'
                'exec /opt/toolchain/sysroot-x86-64/bin/clang "$@"\n'
                'PKG_CONFIG_LIBDIR="/opt/toolchain/sysroot-x86-64/lib/pkgconfig:/opt/toolchain/sysroot-x86-64/share/pkgconfig"\n'
                'PATH="/usr/bin:/opt/toolchain/clang_root_23/bin:$PATH"\n'
                'ROOT="$(dirname /opt/toolchain/clang_root_23)"\n'
                'exec /usr/x86_64-w64-mingw32/bin/clang "$@"\n',
                encoding="utf-8",
                newline="\n",
            )
            wrapper.chmod(0o755)
            elf_file = bin_dir / "clang"
            elf_file.write_bytes(elf_bytes)
            elf_file.chmod(0o755)
            link = bin_dir / "clang-link"
            try:
                link.symlink_to("/opt/toolchain/clang_root_23/bin/clang")
            except OSError:
                link = None
            reloc_py = root / "repackage_relocate.py"
            reloc_py.write_text(code, encoding="utf-8", newline="\n")
            env = os.environ.copy()
            env["PATH"] = ""
            result = subprocess.run(
                [sys.executable, str(reloc_py), "23", str(bin_dir)],
                capture_output=True,
                text=True,
                env=env,
                cwd=str(root),
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            expected_clang = str(root / "clang_root_23")
            expected_sysroot = str(root / "sysroot-x86-64")
            expected_sysroot_v3 = str(root / "sysroot-x86-64-v3")
            rewritten = wrapper.read_text(encoding="utf-8")
            self.assertIn(f"exec {expected_clang}/bin/clang", rewritten)
            self.assertIn(f"exec {expected_sysroot_v3}/bin/clang", rewritten)
            self.assertIn(f"exec {expected_sysroot}/bin/clang", rewritten)
            self.assertIn(
                f'PKG_CONFIG_LIBDIR="{expected_sysroot}/lib/pkgconfig:{expected_sysroot}/share/pkgconfig"',
                rewritten,
            )
            self.assertIn('PATH="/usr/bin:' + expected_clang + '/bin:$PATH"', rewritten)
            self.assertIn(f'ROOT="$(dirname {expected_clang})"', rewritten)
            self.assertIn("/usr/x86_64-w64-mingw32/bin/clang", rewritten)
            self.assertNotIn("/opt/toolchain/", rewritten)
            self.assertEqual(elf_file.read_bytes(), elf_bytes)
            if link is not None:
                self.assertEqual(os.readlink(link), "clang")

    def test_install_full_lto_wrappers_alias_skip_and_argv0_preservation(self) -> None:
        if os.name == "nt":
            git_bash = Path(r"C:\Program Files\Git\bin\bash.exe")
            bash_bin = str(git_bash) if git_bash.is_file() else None
        else:
            bash_bin = shutil.which("bash")
        if bash_bin is None:
            self.skipTest("install_full_lto_clang_wrappers runtime test requires a POSIX or Git Bash runtime")
        try:
            bash_probe = subprocess.run([bash_bin, "--version"], capture_output=True, text=True, timeout=5)
        except (OSError, subprocess.SubprocessError) as exc:
            self.skipTest(f"Bash runtime cannot be started in this environment: {exc}")
        if bash_probe.returncode != 0:
            self.skipTest(f"Bash runtime is restricted in this environment: {bash_probe.stderr.strip()}")

        script = r"""
          to_posix_path() {
            if command -v cygpath >/dev/null 2>&1; then
              cygpath -u "$1"
            else
              printf '%s' "$1"
            fi
          }
          TEST_REPO="$(to_posix_path "$TEST_REPO")"
          TEST_CLANG_ROOT="$(to_posix_path "$TEST_CLANG_ROOT")"
          TEST_BUILD_DIR="$(to_posix_path "$TEST_BUILD_DIR")"
          cat > "$TEST_CLANG_ROOT/bin/x86_64-w64-mingw32-clang" <<'MOCK_SCRIPT_EOF'
#!/bin/bash
flags=""
if [ "$LTO" != "0" ]; then flags="-flto=thin"; fi
echo "ARGV0=$0 FLAGS=$flags ARGS=$*"
MOCK_SCRIPT_EOF
          chmod +x "$TEST_CLANG_ROOT/bin/x86_64-w64-mingw32-clang"
          ln -sfn x86_64-w64-mingw32-clang "$TEST_CLANG_ROOT/bin/x86_64-w64-mingw32-clang++"
          ln -sfn x86_64-w64-mingw32-clang "$TEST_CLANG_ROOT/bin/x86_64-w64-mingw32-gcc"
          ln -sfn x86_64-w64-mingw32-clang++ "$TEST_CLANG_ROOT/bin/x86_64-w64-mingw32-g++"
          ln -sfn x86_64-w64-mingw32-clang++ "$TEST_CLANG_ROOT/bin/x86_64-w64-mingw32-c++"
          source "$TEST_REPO/scripts/build-ci.sh"
          CLANG_ROOT="$TEST_CLANG_ROOT"
          BUILD_DIR="$TEST_BUILD_DIR"
          CROSS_CLANG="$CLANG_ROOT/bin/x86_64-w64-mingw32-clang"
          install_full_lto_clang_wrappers || { echo PHASEA_INSTALL_FAIL; exit 3; }
          echo PHASEA_INSTALL_OK
          if [[ -f "$CLANG_ROOT/bin/.ci-full-x86_64-w64-mingw32-clang" ]]; then echo FULL_EXISTS; else echo FULL_MISSING; fi
          echo ---phaseA clang promote---
          FULL_LTO_PROMOTE=1 "$CLANG_ROOT/bin/x86_64-w64-mingw32-clang" -c foo.c
          restore_full_lto_clang_wrappers
          MOCK_CC=""
          for cand in cc gcc clang; do
            if command -v "$cand" >/dev/null 2>&1; then MOCK_CC="$cand"; break; fi
          done
          if [[ -z "$MOCK_CC" ]]; then echo SKIP_NO_CC; exit 0; fi
          cat > "$TEST_BUILD_DIR/mock.c" <<'MOCK_C_EOF'
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
int main(int argc, char **argv) {
    const char *lto = getenv("LTO");
    printf("ARGV0=%s FLAGS=%s ARGS=", argv[0], (lto && strcmp(lto, "0") == 0) ? "(none)" : "-flto=thin");
    for (int i = 1; i < argc; i++) {
        printf("%s%s", i > 1 ? " " : "", argv[i]);
    }
    printf("\n");
    return 0;
}
MOCK_C_EOF
          "$MOCK_CC" -O2 -o "$CLANG_ROOT/bin/x86_64-w64-mingw32-clang" "$TEST_BUILD_DIR/mock.c" || { echo MOCK_COMPILE_FAIL; exit 4; }
          chmod +x "$CLANG_ROOT/bin/x86_64-w64-mingw32-clang"
          ln -sfn x86_64-w64-mingw32-clang "$CLANG_ROOT/bin/x86_64-w64-mingw32-clang++"
          ln -sfn x86_64-w64-mingw32-clang "$CLANG_ROOT/bin/x86_64-w64-mingw32-gcc"
          ln -sfn x86_64-w64-mingw32-clang++ "$CLANG_ROOT/bin/x86_64-w64-mingw32-g++"
          ln -sfn x86_64-w64-mingw32-clang++ "$CLANG_ROOT/bin/x86_64-w64-mingw32-c++"
          install_full_lto_clang_wrappers || { echo PHASEB_INSTALL_FAIL; exit 3; }
          echo PHASEB_INSTALL_OK
          echo ---phaseB clangpp promote---
          FULL_LTO_PROMOTE=1 "$CLANG_ROOT/bin/x86_64-w64-mingw32-clang++" -c foo.cpp
          echo ---phaseB gcc no promote---
          "$CLANG_ROOT/bin/x86_64-w64-mingw32-gcc" -c foo.c
          restore_full_lto_clang_wrappers
          for alias in x86_64-w64-mingw32-clang++ x86_64-w64-mingw32-gcc x86_64-w64-mingw32-g++ x86_64-w64-mingw32-c++; do
            if [[ -L "$CLANG_ROOT/bin/$alias" ]]; then
              echo "LINK $alias symlink $(readlink "$CLANG_ROOT/bin/$alias")"
            else
              echo "LINK $alias regular"
            fi
          done
          leftovers="$(find "$CLANG_ROOT/bin" \( -name '.ci-orig-*' -o -name '.ci-full-*' \) | wc -l | tr -d ' ')"
          echo "LEFTOVERS=$leftovers"
          echo DONE
        """

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bin_dir = root / "bin"
            bin_dir.mkdir(parents=True)
            build_dir = root / "build"
            preflight_dir = build_dir / ".full-lto-preflight"
            preflight_dir.mkdir(parents=True)
            (preflight_dir / "a1.c").write_text("int main(void) { return 0; }\n", encoding="utf-8", newline="\n")
            env = os.environ.copy()
            env.update(
                {
                    "TEST_REPO": str(REPO_ROOT),
                    "TEST_CLANG_ROOT": str(root),
                    "TEST_BUILD_DIR": str(build_dir),
                }
            )
            result = subprocess.run(
                [bash_bin, "-c", script],
                capture_output=True,
                text=True,
                env=env,
                timeout=120,
            )
            if "SKIP_NO_CC" in result.stdout:
                self.skipTest("no C compiler available to build the argv0 mock")
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("PHASEA_INSTALL_OK", result.stdout)
            self.assertIn("FULL_EXISTS", result.stdout)
            self.assertIn("PHASEB_INSTALL_OK", result.stdout)
            self.assertIn("LEFTOVERS=0", result.stdout)
            lines = result.stdout.splitlines()
            clangpp_line = next(line for line in lines if "foo.cpp" in line)
            clangpp_argv0 = clangpp_line.split(" FLAGS=")[0]
            self.assertIn("x86_64-w64-mingw32-clang++", clangpp_argv0)
            self.assertIn("-flto=full", clangpp_line)
            self.assertNotIn("-flto=thin", clangpp_line)
            foo_c_lines = [line for line in lines if "foo.c" in line and "foo.cpp" not in line]
            self.assertGreaterEqual(len(foo_c_lines), 2)
            gcc_line = foo_c_lines[-1]
            gcc_argv0 = gcc_line.split(" FLAGS=")[0]
            self.assertIn("x86_64-w64-mingw32-gcc", gcc_argv0)
            self.assertIn("-flto=thin", gcc_line)
            clang_path = bin_dir / "x86_64-w64-mingw32-clang"
            self.assertIn(b"-flto=thin", clang_path.read_bytes())
            leftovers = sorted(bin_dir.glob(".ci-orig-*")) + sorted(bin_dir.glob(".ci-full-*"))
            self.assertEqual(leftovers, [])
            expected_links = {
                "x86_64-w64-mingw32-clang++": "x86_64-w64-mingw32-clang",
                "x86_64-w64-mingw32-gcc": "x86_64-w64-mingw32-clang",
                "x86_64-w64-mingw32-g++": "x86_64-w64-mingw32-clang++",
                "x86_64-w64-mingw32-c++": "x86_64-w64-mingw32-clang++",
            }
            if os.name == "posix":
                for name, target in expected_links.items():
                    link_path = bin_dir / name
                    self.assertTrue(link_path.is_symlink(), f"alias is not a symlink: {name}")
                    self.assertEqual(os.readlink(link_path), target)
                    self.assertIn(f"LINK {name} symlink {target}", result.stdout)
            else:
                for name in expected_links:
                    self.assertTrue((bin_dir / name).is_file(), f"alias file missing after restore: {name}")

    def test_encoding_eol_and_py_compile(self) -> None:
        ps1_files = [
            REPO_ROOT / "scripts" / "Sync-MpvShaders.ps1",
            REPO_ROOT / "scripts" / "Verify-WindowsBuild.ps1",
        ]
        for p in ps1_files:
            raw = p.read_bytes()
            self.assertTrue(raw.startswith(b"\xef\xbb\xbf"), f"Missing UTF-8 BOM: {p}")
            lone_lf = raw.count(b"\n") - raw.count(b"\r\n")
            self.assertEqual(lone_lf, 0, f"Bare LF detected in {p}")
            raw[3:].decode("utf-8")

        lf_paths = (
            list((REPO_ROOT / "overlays").glob("*.py"))
            + list((REPO_ROOT / "overlays").glob("*.sh"))
            + list((REPO_ROOT / "scripts").glob("*.py"))
            + list((REPO_ROOT / "scripts").glob("*.sh"))
            + list((REPO_ROOT / "tests").glob("*.py"))
            + list((REPO_ROOT / ".github" / "workflows").glob("*.yml"))
            + [
                REPO_ROOT / "docker" / "Dockerfile.toolchain",
                REPO_ROOT / "LICENSE",
                REPO_ROOT / "licenses" / "GPL-3.0.txt",
                REPO_ROOT / "README.md",
                REPO_ROOT / "toolchain.lock.json",
                REPO_ROOT / "CONTRIBUTORS.md",
                REPO_ROOT / "AGENTS.md",
                REPO_ROOT / ".gitignore",
            ]
        )
        root_lic_txt = (REPO_ROOT / "LICENSE").read_text(encoding="utf-8")
        for needle in ("MIT License", "Permission is hereby granted, free of charge", "Peter Tsai"):
            self.assertIn(needle, root_lic_txt)
        self.assertNotIn("GNU GENERAL PUBLIC LICENSE", root_lic_txt)

        gpl_archive_lic_txt = (REPO_ROOT / "licenses" / "GPL-3.0.txt").read_text(encoding="utf-8")
        for needle in ("GNU GENERAL PUBLIC LICENSE", "Version 3, 29 June 2007"):
            self.assertIn(needle, gpl_archive_lic_txt)
        self.assertNotIn("Permission is hereby granted, free of charge", gpl_archive_lic_txt)
        contrib_txt = (REPO_ROOT / "CONTRIBUTORS.md").read_text(encoding="utf-8")
        self.assertIn("tsai82118", contrib_txt)
        self.assertIn("Antigravity", contrib_txt)
        for sh_name in ("build-toolchain.sh", "build-ci.sh"):
            sh_txt = (REPO_ROOT / "scripts" / sh_name).read_text(encoding="utf-8")
            self.assertIn("ci_heartbeat.sh", sh_txt)
            self.assertIn("start_ci_heartbeat", sh_txt)
            self.assertIn("stop_ci_heartbeat", sh_txt)
            self.assertIn("relocate_clang_symlinks", sh_txt)
            self.assertIn("p.symlink_to(cand_name)", sh_txt)
        dockerfile_txt = (REPO_ROOT / "docker" / "Dockerfile.toolchain").read_text(encoding="utf-8")
        for pkg in (
            "python3-jinja2",
            "python3-yaml",
            "python3-setuptools",
            "python3-docutils",
            "python3-lxml",
            "libglib2.0-dev-bin",
            "libltdl-dev",
            "autoconf-archive",
            "libgdk-pixbuf2.0-bin",
            "gawk",
            "perl",
            "wget",
            "jq",
            "xsltproc",
            "libxml2-utils",
            "procps",
        ):
            self.assertIn(pkg, dockerfile_txt, f"Missing container package in Dockerfile.toolchain: {pkg}")
        ci_txt = (REPO_ROOT / "scripts" / "build-ci.sh").read_text(encoding="utf-8")
        for needle in (
            "dump_failed_logs",
            "ensure_host_deps",
            "python3-jinja2",
            "libglib2.0-dev-bin",
            "libltdl-dev",
            "/usr/share/aclocal/ltdl.m4",
            "autoconf-archive",
            "libgdk-pixbuf2.0-bin",
            "NINJA_LOG=",
            'dump_failed_logs "$BUILD_DIR" "$NINJA_LOG"',
            'cp -a "$SRC_RUSTUP/.rustup" "$RUSTUP_DIR/.rustup"',
            "toolchain/rustup.cmake",
            'ln -sfn "$CCACHE_DIR" "$MINGW_PREFIX/ccache"',
            '--repo-license "$REPO_ROOT/licenses/GPL-3.0.txt"',
        ):
            self.assertIn(needle, ci_txt, f"Missing expected contract in build-ci.sh: {needle}")
        self.assertNotIn('ln -sfn "$SRC_RUSTUP/.rustup"', ci_txt)
        self.assertNotIn('--repo-license "$REPO_ROOT/LICENSE"', ci_txt)
        for p in lf_paths:
            self.assertTrue(p.is_file(), f"Expected file missing: {p}")
            raw = p.read_bytes()
            self.assertFalse(raw.startswith(b"\xef\xbb\xbf"), f"Unexpected BOM in {p}")
            self.assertNotIn(b"\r\n", raw, f"Unexpected CRLF in {p}")
            txt = raw.decode("utf-8")
            if p.suffix in (".py", ".sh"):
                self.assertNotIn("/con" + "tent/", txt, f"Hardcoded colab path left in {p}")
            if p.suffix == ".py":
                py_compile.compile(str(p), doraise=True)

    def test_toolchain_update_watcher_helpers(self) -> None:
        sys.path.insert(0, str(REPO_ROOT / "scripts"))
        import check_toolchain_updates as checker  # type: ignore
        import sync_toolchain_watch_issue as issue_sync  # type: ignore
        import update_toolchain_lock as lock_updater  # type: ignore

        llvm_tags = "\n".join((
            "a" * 40 + "\trefs/tags/llvmorg-23.1.8",
            "b" * 40 + "\trefs/tags/llvmorg-23.1.9",
            "c" * 40 + "\trefs/tags/llvmorg-24.0.0-rc1",
            "d" * 40 + "\trefs/tags/llvmorg-24.0.0-init",
            "e" * 40 + "\trefs/tags/llvmorg-24.1.0",
        ))
        stable_llvm = checker.parse_versions(llvm_tags, checker.LLVM_TAG_RE)
        self.assertEqual(stable_llvm[-1], (24, 1, 0), "pre-release LLVM tags must not be selected")
        rust_tags = "\n".join((
            "a" * 40 + "\trefs/tags/1.100.1",
            "b" * 40 + "\trefs/tags/1.101.0-rc1",
            "c" * 40 + "\trefs/tags/nightly-2026-12-09",
        ))
        self.assertEqual(checker.parse_versions(rust_tags, checker.RUST_TAG_RE), [(1, 100, 1)])

        lock = {
            "clang_version": "23",
            "clang_full_version": "23.1.8",
            "recipe_commit": "f" * 40,
            "rust_release_version": "1.100.1",
            "mingw_version": "v14.0.0",
            "cargo_c_version": "v0.10.28",
        }
        with mock.patch.object(checker, "git_output", return_value=llvm_tags):
            llvm_updates = checker.check_llvm(lock)
        self.assertEqual({item["severity"] for item in llvm_updates}, {"CRITICAL/RELEASE", "MAJOR"})
        self.assertEqual({item["latest"] for item in llvm_updates}, {"23.1.9", "24.1.0"})
        with mock.patch.object(checker, "git_output", return_value=llvm_tags.rsplit("\n", 1)[0]):
            self.assertEqual([u["latest"] for u in checker.check_llvm(lock)], ["23.1.9"])
        upgraded = {**lock, "clang_version": "24", "clang_full_version": "24.1.0"}
        with mock.patch.object(checker, "git_output", return_value=llvm_tags):
            self.assertEqual(checker.check_llvm(upgraded), [])
        with mock.patch.object(checker, "git_output", return_value=rust_tags):
            self.assertEqual(checker.check_rust(lock), [])
        with mock.patch.object(checker, "git_output", return_value="a" * 40 + "\trefs/tags/v14.0.0\n"):
            self.assertEqual(
                checker.check_versioned_release(lock, field="mingw_version", component="MinGW-w64", url="unused"),
                [],
            )
        with mock.patch.object(
            checker,
            "git_output",
            return_value="a" * 40 + "\trefs/tags/v0.10.29\n" + "b" * 40 + "\trefs/tags/v0.10.30-rc1\n",
        ):
            cargo_updates = checker.check_versioned_release(
                lock, field="cargo_c_version", component="cargo-c", url="unused"
            )
        self.assertEqual(cargo_updates[0]["severity"], "RELEASE")
        self.assertEqual(cargo_updates[0]["latest"], "v0.10.29")

        with mock.patch.object(
            checker.subprocess,
            "run",
            return_value=subprocess.CompletedProcess(["git"], 0, "", ""),
        ) as git_run:
            checker.run_git(["ls-remote", "https://example.invalid/repo.git"])
            self.assertEqual(git_run.call_args.kwargs["env"]["GIT_TERMINAL_PROMPT"], "0")
        with mock.patch.object(checker.subprocess, "run", side_effect=subprocess.TimeoutExpired("git", 1)):
            with self.assertRaises(checker.VerificationError):
                checker.run_git(["ls-remote", "https://example.invalid/repo.git"], timeout=1)
        with mock.patch.object(checker.subprocess, "run", side_effect=OSError("network unavailable")):
            with self.assertRaises(checker.VerificationError):
                checker.run_git(["ls-remote", "https://example.invalid/repo.git"])

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dockerfile = root / "docker" / "Dockerfile.toolchain"
            build_script = root / "scripts" / "build-toolchain.sh"
            dockerfile.parent.mkdir(parents=True)
            build_script.parent.mkdir(parents=True)
            dockerfile.write_bytes(b"FROM scratch\n")
            build_script.write_bytes(b"echo toolchain\n")
            expected_hash = __import__("hashlib").sha256(b"FROM scratch\n\necho toolchain\n").hexdigest()
            self.assertEqual(checker.definition_sha256(root), expected_hash)
            self.assertEqual(checker.check_definition_drift({"definition_sha256": "stale"}, root)[0]["severity"], "BUILD-DEF-CHANGED")
            self.assertEqual(checker.check_definition_drift({"definition_sha256": expected_hash}, root), [])
            with mock.patch.object(
                checker,
                "latest_tracking_versions",
                return_value={
                    "rust_release_version": "1.100.1",
                    "mingw_version": "v14.0.0",
                    "cargo_c_version": "v0.10.28",
                },
            ):
                updated = lock_updater.build_updated_lock(
                    {"extra_preserved_key": "kept"},
                    image_repo="ghcr.io/tsai82118/ffmpeg-mpv-clang23-build/toolchain",
                    image_digest="sha256:" + "a" * 64,
                    clang_version="23",
                    clang_full_version="23.1.8",
                    llvm_commit="b" * 40,
                    rust_toolchain="nightly-2026-12-09",
                    recipe_commit="c" * 40,
                    repo_root=root,
                )
            self.assertEqual(updated["definition_sha256"], expected_hash)
            self.assertEqual(updated["extra_preserved_key"], "kept")
            for key in ("image_repo", "image_digest", "clang_version", "clang_full_version", "llvm_commit", "rust_toolchain", "recipe_commit", "rust_release_version", "mingw_version", "cargo_c_version", "definition_sha256"):
                self.assertIn(key, updated)
            base_lock_path = root / "base-lock.json"
            output_lock_path = root / "toolchain-lock-updated.json"
            summary_path = root / "step-summary.md"
            base_lock_path.write_text('{"preserved":"value"}\n', encoding="utf-8")
            with mock.patch.object(
                lock_updater.check_toolchain_updates,
                "latest_tracking_versions",
                return_value={
                    "rust_release_version": "1.100.1",
                    "mingw_version": "v14.0.0",
                    "cargo_c_version": "v0.10.28",
                },
            ):
                update_rc = lock_updater.main([
                    "--lock", str(base_lock_path), "--out", str(output_lock_path),
                    "--repo-root", str(root), "--image-repo", "ghcr.io/tsai82118/ffmpeg-mpv-clang23-build/toolchain",
                    "--image-digest", "sha256:" + "a" * 64, "--clang-version", "23",
                    "--clang-full-version", "23.1.8", "--llvm-commit", "b" * 40,
                    "--rust-toolchain", "nightly-2026-12-09", "--recipe-commit", "c" * 40,
                    "--summary", str(summary_path),
                ])
            self.assertEqual(update_rc, 0)
            generated_lock = json.loads(output_lock_path.read_text(encoding="utf-8"))
            serialized_lock = json.dumps(generated_lock, indent=2, ensure_ascii=False)
            self.assertIn(serialized_lock, summary_path.read_text(encoding="utf-8"))
            self.assertEqual(generated_lock["preserved"], "value")

            incomplete_lock = root / "lock.json"
            incomplete_lock.write_text("{}\n", encoding="utf-8")
            report_path = root / "report.json"
            with mock.patch.object(checker, "check_all", return_value=([], ["LLVM/Clang: timeout"])):
                rc = checker.main([
                    "--lock", str(incomplete_lock), "--repo-root", str(root),
                    "--repo-slug", "tsai82118/ffmpeg-mpv-clang23-build", "--json-out", str(report_path),
                ])
            self.assertNotEqual(rc, 0)
            incomplete_report = json.loads(report_path.read_text(encoding="utf-8"))
            self.assertFalse(incomplete_report["verification_complete"])
            self.assertTrue(incomplete_report["errors"])

            recipe = root / "recipe"
            recipe.mkdir()
            subprocess.run(["git", "init", str(recipe)], check=True, capture_output=True, text=True)
            subprocess.run(["git", "-C", str(recipe), "config", "user.name", "Offline Test"], check=True)
            subprocess.run(["git", "-C", str(recipe), "config", "user.email", "offline@example.invalid"], check=True)
            (recipe / "toolchain" / "llvm").mkdir(parents=True)
            (recipe / "toolchain" / "mingw-w64").mkdir(parents=True)
            (recipe / "packages").mkdir()
            (recipe / "toolchain" / "rustup.cmake").write_text("# rust toolchain\n", encoding="utf-8")
            (recipe / "toolchain" / "llvm" / "llvm.cmake").write_text('set(clang_version "23")\n', encoding="utf-8")
            (recipe / "toolchain" / "mingw-w64" / "mingw.cmake").write_text("# mingw v1\n", encoding="utf-8")
            (recipe / "packages" / "demo.cmake").write_text("# package v1\n", encoding="utf-8")

            def commit_recipe(message: str) -> str:
                subprocess.run(["git", "-C", str(recipe), "add", "--all"], check=True)
                subprocess.run(["git", "-C", str(recipe), "commit", "-m", message], check=True, capture_output=True, text=True)
                return subprocess.run(
                    ["git", "-C", str(recipe), "rev-parse", "HEAD"], check=True, capture_output=True, text=True
                ).stdout.strip()

            pinned_recipe = commit_recipe("base recipe")
            local_lock = {**lock, "recipe_commit": pinned_recipe, "clang_version": "23"}
            (recipe / "packages" / "demo.cmake").write_text("# package v2\n", encoding="utf-8")
            commit_recipe("packages-only change")
            self.assertEqual(checker.inspect_recipe_checkout(recipe, local_lock), [], "packages-only commits must be ignored")
            (recipe / "toolchain" / "llvm" / "llvm.cmake").write_text('set(clang_version "24")\n', encoding="utf-8")
            (recipe / "toolchain" / "mingw-w64" / "mingw.cmake").write_text("# mingw v2\n", encoding="utf-8")
            commit_recipe("toolchain definitions change")
            recipe_updates = checker.inspect_recipe_checkout(recipe, local_lock)
            self.assertEqual({item["severity"] for item in recipe_updates}, {"MAJOR", "CRITICAL/RECIPE"})

        updates = [
            {"component": "Rust stable", "severity": "CRITICAL/SECURITY", "current": "1.100.1", "latest": "1.100.2", "details": "patch"},
            {"component": "LLVM/Clang major", "severity": "MAJOR", "current": "23.1.8", "latest": "24.1.0", "details": "major"},
        ]
        report_a = checker.build_report(updates, [])
        report_b = checker.build_report(reversed(updates), [])
        self.assertEqual(report_a["fingerprint"], report_b["fingerprint"])
        self.assertIn("<!-- toolchain-watch-fingerprint: " + report_a["fingerprint"] + " -->", report_a["markdown_body"])
        self.assertIn("gh workflow run toolchain.yml --repo tsai82118/ffmpeg-mpv-clang23-build --ref main `", report_a["markdown_body"])
        self.assertIn("gh workflow run toolchain.yml --repo tsai82118/ffmpeg-mpv-clang23-build --ref main \\", report_a["markdown_body"])

        issue_report = checker.build_report(updates[:1], [])
        issue_marker = f"<!-- toolchain-watch-fingerprint: {issue_report['fingerprint']} -->"
        issue_calls: list[list[str]] = []

        def fake_gh_same(args: list[str], **_kwargs: Any) -> str:
            issue_calls.append(args)
            if args[:2] == ["label", "list"]:
                return json.dumps([{"name": issue_sync.LABEL}])
            if args[:2] == ["issue", "list"]:
                return json.dumps([{"number": 17, "title": "existing", "body": issue_marker}])
            return ""

        with mock.patch.object(issue_sync, "run_gh", side_effect=fake_gh_same), mock.patch.object(issue_sync, "send_webhook") as webhook:
            self.assertEqual(
                issue_sync.sync_report(issue_report, repo="tsai82118/ffmpeg-mpv-clang23-build", owner="tsai82118", webhook_url="https://example.invalid/hook"),
                "unchanged",
            )
        self.assertEqual([call[:2] for call in issue_calls], [["label", "list"], ["issue", "list"]])
        webhook.assert_not_called()

        empty_report = checker.build_report([], [])
        closing_calls: list[list[str]] = []

        def fake_gh_close(args: list[str], **_kwargs: Any) -> str:
            closing_calls.append(args)
            if args[:2] == ["label", "list"]:
                return json.dumps([{"name": issue_sync.LABEL}])
            if args[:2] == ["issue", "list"]:
                return json.dumps([
                    {"number": 19, "title": "old one", "body": "old"},
                    {"number": 20, "title": "old two", "body": "old"},
                ])
            return ""

        with mock.patch.object(issue_sync, "run_gh", side_effect=fake_gh_close):
            self.assertEqual(
                issue_sync.sync_report(empty_report, repo="tsai82118/ffmpeg-mpv-clang23-build", owner="tsai82118"),
                "closed",
            )
        self.assertEqual(sum(call[:2] == ["issue", "comment"] for call in closing_calls), 2)
        self.assertEqual(sum(call[:2] == ["issue", "close"] for call in closing_calls), 2)

        changed_issue_calls: list[list[str]] = []

        def fake_gh_changed(args: list[str], **_kwargs: Any) -> str:
            changed_issue_calls.append(args)
            if args[:2] == ["label", "list"]:
                return json.dumps([{"name": issue_sync.LABEL}])
            if args[:2] == ["issue", "list"]:
                return json.dumps([{"number": 18, "title": "old", "body": "old fingerprint"}])
            if args[:2] == ["issue", "edit"]:
                body_path = Path(args[args.index("--body-file") + 1])
                self.assertIn(issue_marker, body_path.read_text(encoding="utf-8"))
            return ""

        with mock.patch.object(issue_sync, "run_gh", side_effect=fake_gh_changed), mock.patch.object(issue_sync, "send_webhook") as webhook:
            self.assertEqual(
                issue_sync.sync_report(issue_report, repo="tsai82118/ffmpeg-mpv-clang23-build", owner="tsai82118", webhook_url="https://example.invalid/hook"),
                "updated",
            )
        self.assertTrue(any(call[:2] == ["issue", "edit"] for call in changed_issue_calls))
        self.assertTrue(any(call[:2] == ["issue", "comment"] for call in changed_issue_calls))
        webhook.assert_called_once()

        create_issue_calls: list[list[str]] = []

        def fake_gh_create(args: list[str], **_kwargs: Any) -> str:
            create_issue_calls.append(args)
            if args[:2] == ["label", "list"]:
                return json.dumps([{"name": issue_sync.LABEL}])
            if args[:2] == ["issue", "list"]:
                return "[]"
            return ""

        with mock.patch.object(issue_sync, "run_gh", side_effect=fake_gh_create), mock.patch.object(issue_sync, "send_webhook") as webhook:
            self.assertEqual(
                issue_sync.sync_report(issue_report, repo="tsai82118/ffmpeg-mpv-clang23-build", owner="tsai82118", webhook_url="https://example.invalid/hook"),
                "created",
            )
        create_call = next(call for call in create_issue_calls if call[:2] == ["issue", "create"])
        self.assertEqual(create_call[create_call.index("--assignee") + 1], "tsai82118")
        self.assertIn(issue_sync.LABEL, create_call)
        webhook.assert_called_once()

    def test_workflows_syntax_and_contracts(self) -> None:
        wf_dir = REPO_ROOT / ".github" / "workflows"
        toolchain_yml = (wf_dir / "toolchain.yml").read_text(encoding="utf-8")
        daily_yml = (wf_dir / "daily-build.yml").read_text(encoding="utf-8")
        watcher_yml = (wf_dir / "toolchain-watch.yml").read_text(encoding="utf-8")

        try:
            import yaml  # type: ignore
        except ImportError:
            yaml = None

        if yaml is not None:
            tc_data = yaml.safe_load(toolchain_yml)
            db_data = yaml.safe_load(daily_yml)
            watch_data = yaml.safe_load(watcher_yml)
            tc_on = tc_data.get("on", tc_data.get(True))
            db_on = db_data.get("on", db_data.get(True))
            watch_on = watch_data.get("on", watch_data.get(True))
            self.assertEqual(set(tc_on), {"workflow_dispatch"})
            tc_inputs = tc_on["workflow_dispatch"]["inputs"]
            self.assertIs(tc_inputs["track_upstream"]["default"], True)
            self.assertIs(tc_inputs["update_lockfile"]["default"], True)
            full_lto_input = db_on["workflow_dispatch"]["inputs"]["full_lto_tier"]
            self.assertEqual(full_lto_input["default"], "auto")
            # PyYAML (YAML 1.1) parses the unquoted choice option `off` as boolean False.
            normalized_options = ["off" if option is False else option for option in full_lto_input["options"]]
            self.assertEqual(normalized_options, ["auto", "off", "0", "1", "2", "3"])
            self.assertEqual(tc_data["permissions"], {"contents": "read"})
            self.assertEqual(
                tc_data["jobs"]["build-toolchain"]["permissions"],
                {"contents": "write", "packages": "write"},
            )
            self.assertIn("schedule", db_on)
            self.assertIn("workflow_dispatch", db_on)
            self.assertIn("schedule", watch_on)
            self.assertIn("workflow_dispatch", watch_on)
            self.assertEqual(watch_data["permissions"], {"contents": "read"})
            self.assertEqual(
                watch_data["jobs"]["watch-toolchain"]["permissions"],
                {"contents": "read", "issues": "write"},
            )
            self.assertEqual(db_data["permissions"], {"contents": "read"})
            self.assertEqual(db_data["jobs"]["check-updates"]["permissions"], {"contents": "read", "packages": "read"})
            self.assertEqual(db_data["jobs"]["build"]["permissions"], {"contents": "read", "packages": "read"})
            self.assertEqual(db_data["jobs"]["verify-windows"]["permissions"], {"contents": "read"})
            self.assertEqual(db_data["jobs"]["publish-pgo"]["permissions"], {"contents": "write"})
            self.assertEqual(db_data["jobs"]["release"]["permissions"], {"contents": "write", "actions": "write"})
            self.assertEqual(set(db_data["jobs"].keys()), {"check-updates", "build", "verify-windows", "publish-pgo", "release"})

            eval_step = next(
                step for step in db_data["jobs"]["check-updates"]["steps"]
                if step.get("name") == "Evaluate upstream deltas and matrix"
            )
            eval_run = eval_step["run"]
            overlay_commands = (
                'python3 overlays/apply_overlay.py --repo /tmp/recipe --license gpl --ffmpeg-ref "$FFMPEG_REF" --x265-12bit',
                "python3 overlays/apply_wave2_codecs.py /tmp/recipe/packages",
                "python3 overlays/apply_compat_fixes.py /tmp/recipe/packages --license gpl",
                "python3 overlays/apply_vmaf_overlay.py --repo /tmp/recipe",
                "python3 overlays/apply_wave3_parity.py --repo /tmp/recipe --helper-path overlays/wave3_helper.py",
            )
            overlay_positions = [eval_run.index(command) for command in overlay_commands]
            check_updates_pos = eval_run.index("python3 scripts/check_updates.py")
            self.assertEqual(overlay_positions, sorted(overlay_positions))
            self.assertLess(max(overlay_positions), check_updates_pos)

            build_step = next(
                step for step in db_data["jobs"]["build"]["steps"]
                if step.get("name", "").startswith("Build dual GPLv3 archives")
            )
            self.assertEqual(
                build_step["env"]["INPUT_FULL_LTO_TIER"],
                "${{ inputs.full_lto_tier || 'auto' }}",
            )
            self.assertIn('--full-lto-tier "$FULL_LTO_TIER"', build_step["run"])
            self.assertIn('if [[ ! "$FULL_LTO_TIER" =~ ^(auto|off|0|1|2|3)$ ]]', build_step["run"])
            self.assertEqual(
                db_data["jobs"]["check-updates"]["outputs"]["ffmpeg_commit"],
                "${{ steps.eval.outputs.ffmpeg_commit }}",
            )
            self.assertEqual(
                build_step["env"]["INPUT_FFMPEG_COMMIT"],
                "${{ needs.check-updates.outputs.ffmpeg_commit }}",
            )
            self.assertIn('FFMPEG_COMMIT="$INPUT_FFMPEG_COMMIT"', build_step["run"])
            self.assertIn('--ffmpeg-commit "$FFMPEG_COMMIT"', build_step["run"])
            self.assertIn('-e HOST_UID="$(id -u)"', build_step["run"])
            self.assertIn('-e HOST_GID="$(id -g)"', build_step["run"])

            build_job = db_data["jobs"]["build"]
            self.assertGreaterEqual(build_job.get("timeout-minutes", 0), 300)
            build_steps = build_job["steps"]
            free_disk_idx = next(i for i, step in enumerate(build_steps) if step.get("name") == "Free runner disk space")
            swap_idx = next(i for i, step in enumerate(build_steps) if step.get("name") == "Configure 6 GB swapfile")
            build_idx = next(
                i for i, step in enumerate(build_steps)
                if step.get("name", "").startswith("Build dual GPLv3 archives")
            )
            self.assertLess(free_disk_idx, swap_idx)
            self.assertLess(swap_idx, build_idx)
            free_disk_run = build_steps[free_disk_idx]["run"]
            for path in ("/usr/share/dotnet", "/opt/ghc", "/usr/local/lib/android", "/usr/local/.ghcup"):
                self.assertIn(path, free_disk_run)
            swap_run = build_steps[swap_idx]["run"]
            self.assertIn("fallocate -l 6G /swapfile-ci", swap_run)
            self.assertIn("count=6144", swap_run)
            self.assertIn("docker pull", build_steps[build_idx]["run"])

            release_steps = db_data["jobs"]["release"]["steps"]
            publish_idx = next(i for i, step in enumerate(release_steps) if step.get("name") == "Publish dated release as Latest")
            prune_idx = next(i for i, step in enumerate(release_steps) if step.get("name") == "Prune dated releases beyond newest 14")
            self.assertLess(publish_idx, prune_idx)
            self.assertIn('gh release edit "$TAG" -R "$GH_REPOSITORY" --draft=false --latest', release_steps[publish_idx]["run"])
            self.assertIn("rows[14:]", release_steps[prune_idx]["run"])
            self.assertIn('gh release delete "$old"', release_steps[prune_idx]["run"])

            tc_release_step = next(
                step for step in tc_data["jobs"]["build-toolchain"]["steps"]
                if step.get("name") == "Publish prebuilt toolchain release (toolchain-latest)"
            )
            tc_release_run = tc_release_step["run"]
            archive_uploads = [
                match.start() for match in re.finditer(r'gh release upload toolchain-latest "\$\{ARCHIVES\[@\]\}"', tc_release_run)
            ]
            final_uploads = [
                match.start() for match in re.finditer(r'gh release upload toolchain-latest "\$\{FINAL_ASSETS\[@\]\}"', tc_release_run)
            ]
            self.assertEqual(len(archive_uploads), 2)
            self.assertEqual(len(final_uploads), 2)
            for archive_pos, final_pos in zip(archive_uploads, final_uploads):
                self.assertLess(archive_pos, final_pos)
            self.assertIn('FINAL_ASSETS=("$DIST/toolchain-metadata.json" "$DIST/SHA256SUMS-toolchain.txt")', tc_release_run)
            manifest_verify_pos = tc_release_run.index("verify_toolchain_release.py verify-manifest")
            self.assertLess(manifest_verify_pos, min(archive_uploads))
            for archive in ("host", "sysroot-x86-64-v3", "sysroot-x86-64", "rustup", "licenses"):
                self.assertIn(f'--require-archive "toolchain-llvm${{CLANG_VER}}-{archive}.tar.zst"', tc_release_run)

            tc_steps = tc_data["jobs"]["build-toolchain"]["steps"]
            tc_build_idx = next(
                i for i, step in enumerate(tc_steps)
                if str(step.get("name", "")).startswith("Build Clang + dual MinGW-w64 sysroots")
            )
            tc_release_idx = next(
                i for i, step in enumerate(tc_steps)
                if step.get("name") == "Publish prebuilt toolchain release (toolchain-latest)"
            )
            tc_commit_idx = next(
                i for i, step in enumerate(tc_steps)
                if step.get("name") == "Commit updated toolchain.lock.json to repository"
            )
            self.assertLess(tc_release_idx, tc_commit_idx)
            tc_build_run = tc_steps[tc_build_idx]["run"]
            self.assertIn('if [[ "$TRACK_UPSTREAM" == "false" ]]', tc_build_run)
            self.assertIn('BUILD_ARGS+=(--use-lock "$GITHUB_WORKSPACE/toolchain.lock.json")', tc_build_run)
            self.assertIn("BUILD_ARGS+=(--track-upstream)", tc_build_run)
            tc_commit_step = tc_steps[tc_commit_idx]
            self.assertEqual(
                tc_commit_step["if"],
                "${{ inputs.repackage_only != true && inputs.update_lockfile != false }}",
            )
            tc_commit_run = tc_commit_step["run"]
            self.assertIn('GH_REF_TYPE" != "branch"', tc_commit_run)
            self.assertIn('\\xef\\xbb\\xbf', tc_commit_run)
            self.assertIn('b"\\r\\n" in raw', tc_commit_run)
            self.assertIn('data["image_digest"] != expected_digest', tc_commit_run)
            self.assertIn("git add -- toolchain.lock.json", tc_commit_run)
            self.assertIn("41898282+github-actions[bot]@users.noreply.github.com", tc_commit_run)
            self.assertIn('git push origin "HEAD:refs/heads/${TARGET_BRANCH}"', tc_commit_run)
            self.assertIn("for attempt in 1 2 3; do", tc_commit_run)
        else:
            self.assertIn("workflow_dispatch:", toolchain_yml)
            self.assertNotIn("  schedule:", toolchain_yml)
            self.assertIn("schedule:", watcher_yml)
            self.assertIn("check-updates:", daily_yml)
            self.assertIn("verify-windows:", daily_yml)
            self.assertIn("release:", daily_yml)

        self.assertIn("actions/checkout@v7", toolchain_yml)
        self.assertIn("actions/checkout@v7", daily_yml)
        self.assertNotIn("actions/checkout@v4", toolchain_yml)
        self.assertNotIn("actions/checkout@v4", daily_yml)
        self.assertIn("/swapfile-ci", toolchain_yml)
        self.assertIn("/swapfile-ci", daily_yml)
        self.assertNotIn("fallocate -l 6G /swapfile\n", toolchain_yml)
        self.assertNotIn("fallocate -l 6G /swapfile\n", daily_yml)
        self.assertNotIn("RELNOTES_EOF", daily_yml)
        for wf_name, wf_txt in (("toolchain.yml", toolchain_yml), ("daily-build.yml", daily_yml), ("toolchain-watch.yml", watcher_yml)):
            in_run_block = False
            run_indent = 0
            for lineno, line in enumerate(wf_txt.splitlines(), 1):
                if not line.strip():
                    continue
                indent = len(line) - len(line.lstrip(" "))
                if in_run_block:
                    if indent <= run_indent:
                        in_run_block = False
                        self.assertTrue(
                            line.lstrip().startswith("-") or ":" in line.lstrip(),
                            f"{wf_name}:{lineno}: unexpected unindented line inside YAML run block: {line!r}",
                        )
                    else:
                        self.assertNotRegex(
                            line,
                            r"\$\{\{\s*(?:inputs\.|github\.event\.inputs\.|needs\.[A-Za-z0-9_-]+\.outputs\.)",
                            f"{wf_name}:{lineno}: dynamic workflow value is interpolated directly inside run:",
                        )
                if not in_run_block and line.lstrip().startswith("run: |"):
                    in_run_block = True
                    run_indent = indent
        self.assertIn("toolchain=/tmp/toolchain-out", toolchain_yml)
        self.assertNotIn("schedule:", toolchain_yml)
        self.assertNotIn('EVENT_NAME" == "schedule"', toolchain_yml)
        self.assertIn("Generate complete updated toolchain.lock.json", toolchain_yml)
        self.assertIn("actions/upload-artifact@v7", toolchain_yml)
        self.assertIn("name: toolchain-lock-updated", toolchain_yml)
        self.assertIn("--summary \"$GITHUB_STEP_SUMMARY\"", toolchain_yml)
        self.assertIn("scripts/update_toolchain_lock.py", toolchain_yml)
        self.assertIn("python3 scripts/check_toolchain_updates.py", watcher_yml)
        self.assertIn('--repo-slug "$GH_REPOSITORY"', watcher_yml)
        self.assertIn("python3 scripts/sync_toolchain_watch_issue.py", watcher_yml)
        self.assertIn("GH_TOKEN: ${{ secrets.GITHUB_TOKEN }}", watcher_yml)
        self.assertIn("TOOLCHAIN_NOTIFY_WEBHOOK_URL: ${{ secrets.TOOLCHAIN_NOTIFY_WEBHOOK_URL }}", watcher_yml)
        self.assertIn("--user --no-cache-dir", toolchain_yml)
        self.assertIn("python3-jinja2", toolchain_yml)
        self.assertIn("tr '[:upper:]' '[:lower:]'", toolchain_yml)
        self.assertIn('.get("reason"', daily_yml)
        self.assertNotIn('["summary"]', daily_yml)
        for line in daily_yml.splitlines():
            if "echo " in line and line.strip().startswith('echo "'):
                self.assertNotIn("`ffmpeg.exe`", line, "Unescaped backticks inside double-quoted echo")
        self.assertIn("--license gpl", daily_yml)
        self.assertNotIn("--license nonfree", daily_yml)
        self.assertIn("actions/cache/restore@v6", daily_yml)
        self.assertIn("actions/cache/save@v6", daily_yml)
        self.assertIn("ccache-check", daily_yml)
        self.assertNotIn("save-always:", daily_yml)
        self.assertIn("-Package ffmpeg -AllowOpenCL", daily_yml)
        self.assertIn("-Package mpv -ExpectCuratedShaders", daily_yml)
        self.assertIn("rows[14:]", daily_yml)
        for needle in ("x86-64-v3 Prerequisites", "AVX2", "Haswell", "STATUS_ILLEGAL_INSTRUCTION"):
            self.assertIn(needle, daily_yml, f"Missing x86-64-v3 prerequisite in daily-build.yml: {needle}")
        for needle in (
            "GNU GPL-3.0-or-later",
            "GPLv3 §5 aggregate",
            "Corresponding Source (GPLv3 §6(d))",
            "lcevc_dec",
            "BSD-3-Clause-Clear",
            "Project build scripts are `MIT`",
            "licenses/GPL-3.0.txt",
        ):
            self.assertIn(needle, daily_yml, f"Missing licensing contract in daily-build.yml: {needle}")
        for needle in (
            "contents: write",
            "repackage_only",
            "toolchain-latest",
            "SHA256SUMS-toolchain.txt",
            "toolchain-metadata.json",
            "--latest=false",
            "Extract existing GHCR :latest toolchain",
            "bundle_toolchain_licenses.py",
            "TOOLCHAIN_LICENSES.md",
            "-licenses.tar.zst",
            "LICENSES-toolchain/",
            "Not Relicensed Under MIT or GPL-3.0",
        ):
            self.assertIn(needle, toolchain_yml, f"Missing release distribution contract in toolchain.yml: {needle}")
        self.assertIn('--target "$GH_SHA"', daily_yml.split("\n  release:\n", 1)[1])
        self.assertIn('--target "main"', toolchain_yml)
        self.assertNotIn('--target "${{ github.sha }}"', daily_yml)
        self.assertNotIn('--target "${{ github.sha }}"', toolchain_yml)
        self.assertIn("    permissions:\n      contents: write\n      actions: write\n", daily_yml)
        self.assertIn("    permissions:\n      contents: write\n      packages: write\n", toolchain_yml)
        self.assertIn("gh release download -R", daily_yml)
        self.assertNotIn("gh release download latest", daily_yml)
        self.assertNotIn("gh release create latest", daily_yml)
        self.assertNotIn('RELEASE_TAG="toolchain-llvm', toolchain_yml)
        self.assertIn("繁體中文簡明說明 (zh-TW)", daily_yml)
        self.assertIn("繁體中文簡明說明 (zh-TW)", toolchain_yml)

        for wf_name, wf_data in (
            ("daily-build.yml", db_data if yaml is not None else None),
            ("toolchain.yml", tc_data if yaml is not None else None),
            ("toolchain-watch.yml", watch_data if yaml is not None else None),
        ):
            if wf_data is None:
                continue
            for job_name, job in wf_data.get("jobs", {}).items():
                for step in job.get("steps", []):
                    run_text = step.get("run", "")
                    self.assertNotRegex(
                        run_text,
                        r"\$\{\{\s*(?:inputs\.|github\.event\.inputs\.|needs\.[A-Za-z0-9_-]+\.outputs\.)",
                        f"{wf_name}:{job_name} interpolates a dynamic value directly in run:",
                    )
                    if step.get("name", "").startswith("Build dual GPLv3 archives"):
                        self.assertRegex(run_text, r"docker run[\s\S]*?\"\$IMAGE\"")
                        self.assertNotRegex(run_text, r"(?i)\b(?:GITHUB_TOKEN|GH_TOKEN)\b")

        lock_data = json.loads((REPO_ROOT / "toolchain.lock.json").read_text(encoding="utf-8"))
        self.assertEqual(lock_data["image_repo"], "ghcr.io/tsai82118/ffmpeg-mpv-clang23-build/toolchain")
        self.assertRegex(lock_data["image_digest"], r"^sha256:[0-9a-f]{64}$")
        self.assertRegex(lock_data["clang_version"], r"^[0-9]{1,3}$")
        self.assertRegex(lock_data["clang_full_version"], r"^[0-9]{1,3}\.[0-9]+\.[0-9]+$")
        self.assertRegex(lock_data["llvm_commit"], r"^[0-9a-f]{40}$")
        self.assertRegex(lock_data["recipe_commit"], r"^[0-9a-f]{40}$")
        self.assertRegex(lock_data["rust_toolchain"], r"^(?:(?:nightly|beta)-\d{4}-\d{2}-\d{2}|\d+\.\d+\.\d+)$")
        self.assertRegex(lock_data["rust_release_version"], r"^\d+\.\d+\.\d+$")
        self.assertRegex(lock_data["mingw_version"], r"^v\d+\.\d+\.\d+$")
        self.assertRegex(lock_data["cargo_c_version"], r"^v\d+\.\d+\.\d+$")
        self.assertTrue(lock_data["definition_sha256"] == "stale" or re.fullmatch(r"[0-9a-f]{64}", lock_data["definition_sha256"]))
        self.assertTrue(lock_data["rust_toolchain"])

        self.assertNotIn('gh release delete "$TAG"', daily_yml)
        self.assertIn('gh release create "$TAG" -R "$GH_REPOSITORY"', daily_yml)
        self.assertIn("--draft", daily_yml)
        self.assertIn("gh release view", daily_yml)
        self.assertIn("--draft=false --latest", daily_yml)
        self.assertIn('IMAGE="ghcr.io/${REPO_LOWER}/toolchain@${TOOLCHAIN_DIGEST}"', daily_yml)
        self.assertIn("--toolchain-digest \"$TOOLCHAIN_DIGEST\"", daily_yml)
        self.assertIn('printf -- \'- **Toolchain Image Digest:** `%s`\\n\' "$TOOLCHAIN_DIGEST"', daily_yml)
        self.assertIn("toolchain.lock.json", daily_yml)
        self.assertNotIn("toolchain:latest", daily_yml)
        self.assertIn('"") TOOLCHAIN_DIGEST="$LOCK_DIGEST" ;;', daily_yml)
        self.assertIn('TOOLCHAIN_DIGEST="$INPUT_TOOLCHAIN_REF"', daily_yml)
        self.assertLess(daily_yml.index("name: Validate workflow inputs"), daily_yml.index("name: Checkout repository"))
        self.assertIn("Invalid ffmpeg_ref input", daily_yml)
        self.assertIn('gh release delete "$old"', daily_yml)
        daily_docker_step = daily_yml.split("name: Build dual GPLv3 archives", 1)[1].split("name: Check ccache contents", 1)[0]
        self.assertNotRegex(daily_docker_step, r"(?i)\b(?:GITHUB_TOKEN|GH_TOKEN)\b")
        self.assertNotIn("gh release delete toolchain-latest", toolchain_yml)
        self.assertIn("ARCHIVES=(\"$DIST\"/*.tar.zst)", toolchain_yml)
        self.assertIn("sha256sum -c SHA256SUMS-toolchain.txt", toolchain_yml)
        self.assertIn("tar --zstd -tf", toolchain_yml)
        self.assertIn("--track-upstream", toolchain_yml)
        self.assertIn("--use-lock", toolchain_yml)
        self.assertIn("toolchain.lock.json", toolchain_yml)
        self.assertIn('if [[ "$TRACK_UPSTREAM" == "false" ]]', toolchain_yml)
        self.assertIn("update_lockfile:", toolchain_yml)
        self.assertIn("Commit updated toolchain.lock.json to repository", toolchain_yml)
        self.assertIn("git add -- toolchain.lock.json", toolchain_yml)
        self.assertIn('git push origin "HEAD:refs/heads/${TARGET_BRANCH}"', toolchain_yml)
        self.assertIn("$GITHUB_STEP_SUMMARY", toolchain_yml)
        self.assertIn("@${TOOLCHAIN_DIGEST}", daily_yml)
        self.assertIn("if \"\\n\" in v or \"\\r\" in v", daily_yml)
        self.assertIn("secrets.token_hex(16)", daily_yml)
        self.assertIn("if \"\\n\" in v or \"\\r\" in v", toolchain_yml)
        self.assertIn("sha256:[0-9a-f]{64}", daily_yml)

        bt_txt = (REPO_ROOT / "scripts" / "build-toolchain.sh").read_text(encoding="utf-8")
        self.assertIn("toolchain-llvm${CLANG_VER}-rustup.tar.zst", bt_txt)
        self.assertIn("Existing toolchain cache has no matching lock fingerprint", bt_txt)
        self.assertIn('"$OUT_DIR/.toolchain-lock.sha256"', bt_txt)
        self.assertIn('RUST_TOOLCHAIN="nightly-$RUST_DATE"', bt_txt)

        fetch_path = REPO_ROOT / "scripts" / "fetch-toolchain.sh"
        self.assertTrue(fetch_path.exists(), "Missing scripts/fetch-toolchain.sh")
        fetch_txt = fetch_path.read_text(encoding="utf-8")
        for needle in (
            "toolchain-latest",
            "SHA256SUMS-toolchain.txt",
            "toolchain-metadata.json",
            "--require-archive",
            "verify-manifest",
            "--arch",
            "--out-dir",
            "--no-verify",
            "relocate_clang_symlinks",
            "glibc",
        ):
            self.assertIn(needle, fetch_txt, f"Missing expected contract in fetch-toolchain.sh: {needle}")

        version_sources = {
            "toolchain.yml": toolchain_yml,
            "build-ci.sh": (REPO_ROOT / "scripts" / "build-ci.sh").read_text(encoding="utf-8"),
            "build-toolchain.sh": bt_txt,
            "fetch-toolchain.sh": fetch_txt,
        }
        for name, source in version_sources.items():
            self.assertIn('=~ ^[0-9]{1,3}$', source, f"{name} must validate CLANG_VER before constructing paths")
            self.assertIn(
                'm = re.search(r"\\bclang version\\s+(\\d+)", text)',
                source,
                f"{name} must parse the reported Clang major version",
            )
            expected_arg = "sys.argv[1]" if name == "toolchain.yml" else "expected"
            self.assertIn(
                f"m.group(1) != {expected_arg}",
                source,
                f"{name} must compare reported Clang major to CLANG_VER",
            )

        ci_build_txt = version_sources["build-ci.sh"]
        self.assertIn('for compiler in "$HOST_CLANG" "$CROSS_CLANG"; do', ci_build_txt)
        self.assertIn('"$compiler" --version 2>&1', ci_build_txt)

        readme_txt = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
        contributors_txt = (REPO_ROOT / "CONTRIBUTORS.md").read_text(encoding="utf-8")
        for needle in (
            "為什麼值得做",
            "x86-64-v3",
            "STATUS_ILLEGAL_INSTRUCTION",
            "scripts/fetch-toolchain.sh",
            "toolchain-latest",
            "Google Colab",
            "GUARD_CF",
            "ThinLTO",
            "repackage_only=true",
            "Licensing, Redistribution & Patent Notice",
            "Project Build Scripts — `MIT`",
            "licenses/GPL-3.0.txt",
            "v9-libvvdec.patch",
            "LGPL-2.1-or-later",
            "GPL-3.0-or-later",
            "Apache-2.0 WITH LLVM-exception",
            "BSD-3-Clause-Clear",
            "lcevc_dec",
            "No Warranty",
            "toolchain-llvm23-licenses.tar.zst",
            "Codex (OpenAI)",
            "toolchain-watch.yml",
            "僅能手動執行",
        ):
            self.assertIn(needle, readme_txt, f"Missing expected section/keyword in README.md: {needle}")
        for needle in (
            "Codex (OpenAI)",
            "chatgpt-codex-connector[bot]",
            "Co-authored-by: codex <codex@openai.com>",
            "check_toolchain_updates.py",
        ):
            self.assertIn(needle, contributors_txt, f"Missing Codex contributor credit in CONTRIBUTORS.md: {needle}")
        self.assertIn("Gemini (Google)", readme_txt)
        self.assertIn("Gemini (Google)", contributors_txt)
        self.assertIn("Neon (AI Studio)", readme_txt)
        self.assertIn("Neon (AI Studio)", contributors_txt)
        self.assertIn("Meta Muse Ember 1.1", readme_txt)
        self.assertIn("Meta Muse Ember 1.1", contributors_txt)
        self.assertIn("OpenCode", readme_txt)
        self.assertIn("OpenCode", contributors_txt)
        self.assertIn(
            "Co-authored-by: opencode-agent[bot] <219766164+opencode-agent[bot]@users.noreply.github.com>",
            contributors_txt,
        )
        self.assertIn(
            "Co-authored-by: Meta Muse Ember 1.1 <noreply@meta.ai>",
            contributors_txt,
        )
        self.assertIn('CCACHE_DISABLE=1 "$compiler" --version 2>&1', toolchain_yml)
        self.assertIn("preview", toolchain_yml)
        self.assertIn("id: repackage", toolchain_yml)
        self.assertIn("docker inspect --format='{{index .RepoDigests 0}}'", toolchain_yml)
        self.assertIn("sha256:[0-9a-f]{64}", toolchain_yml)
        self.assertEqual(
            toolchain_yml.count("${{ steps.image-push.outputs.digest || steps.repackage.outputs.digest }}"),
            2,
        )
        self.assertIn(r'b"\x7fELF"', toolchain_yml)
        self.assertIn("clang_root[^/", toolchain_yml)
        self.assertIn("sysroot-x86-64(?:-v3)?", toolchain_yml)
        self.assertIn("""awk '$1 == "Digest:" && !found { print $2; found=1 }'""", daily_yml)
        self.assertIn("find /tmp/ccache -type f -size +0c 2>/dev/null -print -quit", daily_yml)
        self.assertNotIn("-name 'revisions.json' -print -quit", daily_yml)
        self.assertIn('scripts/release_revisions.py --dist /tmp/dist --matrix "$MATRIX_JSON"', daily_yml)
        self.assertNotIn("| head -n1", daily_yml)
        self.assertIn('- "off"', daily_yml)
        self.assertNotRegex(daily_yml, r"(?m)^\s+- off$")
        self.assertNotRegex(readme_txt, r"\|\s*`(GPL-3\.0|LGPL-3\.0)`\s*\|")

    def test_workflows_artifact_retention_and_cleanup_contracts(self) -> None:
        wf_dir = REPO_ROOT / ".github" / "workflows"
        daily_yml = (wf_dir / "daily-build.yml").read_text(encoding="utf-8")
        toolchain_yml = (wf_dir / "toolchain.yml").read_text(encoding="utf-8")

        # Top-level permissions stay read-only; actions: write is granted only to the release job.
        top_permissions = re.search(r"(?m)^permissions:\n((?:  [^\n]*\n)+)", daily_yml)
        self.assertIsNotNone(top_permissions, "daily-build.yml top-level permissions block not found")
        self.assertIn("contents: read", top_permissions.group(1))  # type: ignore[union-attr]
        self.assertNotIn("actions: write", top_permissions.group(1))  # type: ignore[union-attr]
        self.assertEqual(daily_yml.count("actions: write"), 1)

        # Build job artifact upload retains for 1 day only.
        build_segment = daily_yml.split("Upload build artifacts", 1)[1].split("verify-windows:", 1)[0]
        self.assertIn("retention-days: 1", build_segment)
        self.assertNotIn("retention-days: 5", daily_yml)

        # Release job permissions and the superseded-artifact cleanup step (after Publish + Prune).
        release_segment = daily_yml.split("\n  release:\n", 1)[1]
        self.assertIn("permissions:\n      contents: write\n      actions: write\n", release_segment)
        publish_pos = release_segment.index("- name: Publish dated release as Latest")
        prune_pos = release_segment.index("- name: Prune dated releases beyond newest 14")
        delete_pos = release_segment.index("- name: Delete superseded build artifacts")
        self.assertLess(publish_pos, prune_pos)
        self.assertLess(prune_pos, delete_pos)
        delete_segment = release_segment[delete_pos:]
        self.assertIn('.name == "build-x86-64-v3"', delete_segment)
        self.assertIn('.name == "build-x86-64"', delete_segment)
        self.assertIn("actions/artifacts?per_page=100", delete_segment)
        self.assertIn("actions/artifacts/${art_id}", delete_segment)
        self.assertIn('art_branch" == "$GH_REF_NAME"', delete_segment)
        self.assertIn("art_run_id < GH_RUN_ID", delete_segment)
        self.assertNotIn("toolchain-lock-updated", delete_segment)

        # Toolchain lockfile artifact explicitly retains for 14 days.
        lock_segment = toolchain_yml.split("Upload updated toolchain lockfile", 1)[1]
        self.assertIn("retention-days: 14", lock_segment.split("- name:", 1)[0])

        try:
            import yaml  # type: ignore
        except ImportError:
            yaml = None
        if yaml is not None:
            db_data = yaml.safe_load(daily_yml)
            tc_data = yaml.safe_load(toolchain_yml)
            self.assertEqual(db_data["permissions"], {"contents": "read"})
            self.assertEqual(
                db_data["jobs"]["release"]["permissions"],
                {"contents": "write", "actions": "write"},
            )
            upload_step = next(
                step
                for step in db_data["jobs"]["build"]["steps"]
                if str(step.get("name", "")).startswith("Upload build artifacts")
            )
            self.assertEqual(upload_step["with"]["retention-days"], 1)
            release_step_names = [step.get("name", "") for step in db_data["jobs"]["release"]["steps"]]
            self.assertIn("Delete superseded build artifacts", release_step_names)
            self.assertLess(
                release_step_names.index("Publish dated release as Latest"),
                release_step_names.index("Delete superseded build artifacts"),
            )
            lock_step = next(
                step
                for step in tc_data["jobs"]["build-toolchain"]["steps"]
                if step.get("name") == "Upload updated toolchain lockfile"
            )
            self.assertEqual(lock_step["with"]["retention-days"], 14)

    def test_toolchain_2026_12_09_checksum_snapshot(self) -> None:
        expected = (
            "cb5563944812972cd2907a14c8812167a9ae3d9e1ed5733e16d53bad74440ca7  toolchain-llvm23-host.tar.zst\n"
            "9df543ca7862012ddcf1ed21b5fd99e2b26a7315bb9a1e75780060f28c5ac856  toolchain-llvm23-licenses.tar.zst\n"
            "3e7b8b3f442f49c0dbbb29a6095c23d3bef585316b1be5bd480cc73572d8feb4  toolchain-llvm23-rustup.tar.zst\n"
            "1e8f9eef530d16e68f600d5c61b9b290c4d0400caf85906b04a7fe60353977d0  toolchain-llvm23-sysroot-x86-64-v3.tar.zst\n"
            "ae420ebc3cf9d277cd3f20c4bc3f0195681e7811e0145cd24de48ac391de7cef  toolchain-llvm23-sysroot-x86-64.tar.zst\n"
        )
        manifest_path = REPO_ROOT / "SHA256SUMS-toolchain-2026-12-09.txt"
        self.assertEqual(manifest_path.read_text(encoding="utf-8"), expected)
        readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn("SHA256SUMS-toolchain-2026-12-09.txt", readme)

    def test_patch_mpv_com_cfg_inserts_link_flags_idempotently(self) -> None:
        meson_text = """mpv = executable('mpv', main_fn_source, objects: libmpv.extract_all_objects(recursive: true), dependencies: dependencies,
                     win_subsystem: get_option('win32-subsystem'), install: true)

if win32
    if get_option('win32-subsystem') != 'console'
        wrapper_sources = 'osdep/win32-console-wrapper.c'
        executable('mpv', wrapper_sources, c_args: ['-municode', '-fno-asynchronous-unwind-tables', '-fno-stack-protector', '-Os'],
                   link_args: ['-municode', '-nostartfiles', '-nodefaultlibs'],
                   override_options: ['b_sanitize=none'],
                   name_suffix: 'com', install: true)
    endif
endif
"""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src_dir = root / "mpv-src"
            src_dir.mkdir()
            meson_path = src_dir / "meson.build"
            meson_path.write_text(meson_text, encoding="utf-8", newline="\n")
            cmd = [sys.executable, str(REPO_ROOT / "overlays" / "apply_overlay.py"), "--patch-mpv-com-cfg", str(src_dir)]

            first = subprocess.run(cmd, capture_output=True, text=True)
            self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
            after_first = meson_path.read_bytes()
            patched = after_first.decode("utf-8")
            self.assertIn(
                "link_args: ['-municode', '-nostartfiles', '-nodefaultlibs', '-Wl,-u,_load_config_used', '-lmingwex']",
                patched,
            )
            self.assertEqual(patched.count("-Wl,-u,_load_config_used"), 1)
            self.assertEqual(patched.count("-lmingwex"), 1)
            exe_segment = patched.split("executable('mpv', wrapper_sources")[0]
            self.assertNotIn("_load_config_used", exe_segment)
            self.assertNotIn("-lmingwex", exe_segment)

            second = subprocess.run(cmd, capture_output=True, text=True)
            self.assertEqual(second.returncode, 0, second.stdout + second.stderr)
            self.assertEqual(meson_path.read_bytes(), after_first, "--patch-mpv-com-cfg must be idempotent")

            missing_link_args = root / "mpv-bad-link-args"
            missing_link_args.mkdir()
            (missing_link_args / "meson.build").write_text(
                "executable('mpv', wrapper_sources, name_suffix: 'com', install: true)\n",
                encoding="utf-8",
                newline="\n",
            )
            bad = subprocess.run(
                [sys.executable, str(REPO_ROOT / "overlays" / "apply_overlay.py"), "--patch-mpv-com-cfg", str(missing_link_args)],
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(bad.returncode, 0)
            self.assertIn("link_args", bad.stderr)

            missing_target = root / "mpv-bad-no-target"
            missing_target.mkdir()
            (missing_target / "meson.build").write_text(
                "executable('mpv', main_fn_source, install: true)\n",
                encoding="utf-8",
                newline="\n",
            )
            bad_target = subprocess.run(
                [sys.executable, str(REPO_ROOT / "overlays" / "apply_overlay.py"), "--patch-mpv-com-cfg", str(missing_target)],
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(bad_target.returncode, 0)
            self.assertIn("mpv.com", bad_target.stderr)

    def test_overlays_gpl_and_nonfree_idempotency(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            gpl_repo = Path(tmp) / "repo-gpl"
            create_mock_upstream_repo(gpl_repo)

            for iteration in (1, 2):
                for cmd in (
                    [sys.executable, str(REPO_ROOT / "overlays" / "apply_overlay.py"), "--repo", str(gpl_repo), "--license", "gpl", "--ffmpeg-ref", "master", "--x265-12bit"],
                    [sys.executable, str(REPO_ROOT / "overlays" / "apply_wave2_codecs.py"), str(gpl_repo / "packages")],
                    [sys.executable, str(REPO_ROOT / "overlays" / "apply_compat_fixes.py"), str(gpl_repo / "packages"), "--license", "gpl"],
                    [sys.executable, str(REPO_ROOT / "overlays" / "apply_vmaf_overlay.py"), "--repo", str(gpl_repo)],
                    [sys.executable, str(REPO_ROOT / "overlays" / "apply_wave3_parity.py"), "--repo", str(gpl_repo), "--helper-path", str(REPO_ROOT / "overlays" / "wave3_helper.py")],
                ):
                    res = subprocess.run(cmd, capture_output=True, text=True)
                    self.assertEqual(res.returncode, 0, f"iter {iteration} failed {cmd}:\n{res.stdout}\n{res.stderr}")

                ffmpeg_txt = (gpl_repo / "packages" / "ffmpeg.cmake").read_text(encoding="utf-8")
                pkg_list_txt = (gpl_repo / "packages" / "CMakeLists.txt").read_text(encoding="utf-8")
                self.assertFalse((gpl_repo / "packages" / "fdk-aac.cmake").exists(), f"iter {iteration}: fdk-aac.cmake leaked")
                self.assertFalse((gpl_repo / "packages" / "mpeghdec.cmake").exists(), f"iter {iteration}: mpeghdec.cmake leaked")
                for forbidden in ("--enable-nonfree", "--enable-libfdk-aac", "--enable-libfdk-xhe-aac", "--enable-libmpeghdec", "/con" + "tent/"):
                    self.assertNotIn(forbidden, ffmpeg_txt, f"iter {iteration}: forbidden {forbidden} in ffmpeg.cmake")
                    self.assertNotIn(forbidden, pkg_list_txt, f"iter {iteration}: forbidden {forbidden} in CMakeLists.txt")
                for required in ("--enable-gpl", "--enable-version3", "--enable-openssl", "--enable-opencl", "--enable-libvmaf", "--enable-liboapv", "--enable-libxeve", "--enable-libxevd", "--enable-libsvtjpegxs", "--enable-whisper", "--enable-librsvg", "--enable-libopencolorio"):
                    self.assertIn(required, ffmpeg_txt, f"iter {iteration}: missing {required}")

                gme_txt = (gpl_repo / "packages" / "game-music-emu.cmake").read_text(encoding="utf-8")
                self.assertIn("https://github.com/libgme/game-music-emu.git", gme_txt)
                self.assertNotIn("bitbucket.org", gme_txt)
                self.assertNotIn("-DENABLE_UBSAN=NO", gme_txt)
                self.assertIn("--patch-gme", gme_txt)
                self.assertIn("--fix-gme-pc", gme_txt)
                self.assertLess(
                    gme_txt.index("COMMAND ${CMAKE_COMMAND} -E echo install-extra"),
                    gme_txt.index("--fix-gme-pc"),
                    "GME pc fixer must follow the entire multi-line INSTALL_COMMAND",
                )
                self.assertLess(gme_txt.index("--fix-gme-pc"), gme_txt.index("LOG_DOWNLOAD 1"))
                self.assertNotIn("\n\n", gme_txt, "Removing duplicate GME flags must not leave blank lines")
                for gme_flag in (
                    "-DCMAKE_CXX_STANDARD=14",
                    "-DCMAKE_CXX_STANDARD_REQUIRED=ON",
                    "-DBUILD_SHARED_LIBS=OFF",
                    "-DGME_BUILD_SHARED=OFF",
                    "-DGME_BUILD_STATIC=ON",
                    "-DGME_BUILD_TESTING=OFF",
                    "-DGME_BUILD_EXAMPLES=OFF",
                    "-DGME_ENABLE_UBSAN=OFF",
                    "-DENABLE_UBSAN=OFF",
                    "-DGME_YM2612_EMU=Nuked",
                ):
                    self.assertEqual(
                        gme_txt.count(gme_flag),
                        1,
                        f"iter {iteration}: expected exact count 1 for {gme_flag} in:\n{gme_txt}",
                    )
                mpv_cmake_txt = (gpl_repo / "packages" / "mpv.cmake").read_text(encoding="utf-8")
                self.assertIn(
                    "--patch-mpv-com-cfg <SOURCE_DIR>",
                    mpv_cmake_txt,
                    f"iter {iteration}: mpv.com CFG patch wiring missing from mpv.cmake",
                )
                self.assertEqual(
                    mpv_cmake_txt.count("--patch-mpv-com-cfg <SOURCE_DIR>"),
                    1,
                    f"iter {iteration}: mpv.com CFG patch wiring must be idempotent in mpv.cmake:\n{mpv_cmake_txt}",
                )
                xz_txt = (gpl_repo / "packages" / "xz.cmake").read_text(encoding="utf-8")
                self.assertEqual(xz_txt.count("-DXZ_NLS=OFF"), 1, f"iter {iteration}: missing/duplicate -DXZ_NLS=OFF in:\n{xz_txt}")
                cs_txt = (gpl_repo / "cmake" / "custom_steps.cmake").read_text(encoding="utf-8")
                self.assertEqual(cs_txt.count("upstream_rev="), 1, f"iter {iteration}: custom_steps.cmake patch missing/duplicated:\n{cs_txt}")
                self.assertIn("reset_target=", cs_txt)
                self.assertNotIn("$(git -C ${source_dir} rev-parse @{u})", cs_txt)

                top_cmake_txt = (gpl_repo / "CMakeLists.txt").read_text(encoding="utf-8")
                self.assertEqual(top_cmake_txt.count("safe_make.sh"), 1, f"iter {iteration}: CMakeLists.txt safe_make routing missing/duplicated:\n{top_cmake_txt}")
                self.assertIn("set(MAKE ${EXEC} bash ", top_cmake_txt)
                zvbi_txt = (gpl_repo / "packages" / "libzvbi.cmake").read_text(encoding="utf-8")
                self.assertEqual(zvbi_txt.count("--patch-libzvbi <SOURCE_DIR>"), 1, f"iter {iteration}: libzvbi.cmake patch missing/duplicated:\n{zvbi_txt}")
                self.assertIn("BUILD_COMMAND ${MAKE}", zvbi_txt)
                self.assertIn("BUILD_COMMAND ${MAKE}", ffmpeg_txt)

            xz_on = gpl_repo / "packages" / "xz.cmake"
            xz_on.write_text(
                "ExternalProject_Add(xz\n    CONFIGURE_COMMAND cmake\n        -DXZ_NLS=ON\n        -DXZ_NLS=ON\n        -DXZ_DOC=OFF\n)\n",
                encoding="utf-8",
            )
            subprocess.run(
                [sys.executable, str(REPO_ROOT / "overlays" / "apply_compat_fixes.py"), str(gpl_repo / "packages"), "--license", "gpl"],
                check=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            xz_norm_txt = xz_on.read_text(encoding="utf-8")
            self.assertEqual(xz_norm_txt.count("-DXZ_NLS=OFF"), 1)
            self.assertNotIn("-DXZ_NLS=ON", xz_norm_txt)

            gme_prefix = Path(tmp) / "gme-prefix"
            (gme_prefix / "lib" / "pkgconfig").mkdir(parents=True)
            (gme_prefix / "bin").mkdir()
            (gme_prefix / "lib" / "libgme.a").write_bytes(b"static archive")
            (gme_prefix / "lib" / "libc++.a").write_bytes(b"libc++")
            (gme_prefix / "lib" / "libgme.dll.a").write_bytes(b"import archive")
            (gme_prefix / "bin" / "libgme-0.dll").write_bytes(b"shared library")
            gme_pc = gme_prefix / "lib" / "pkgconfig" / "libgme.pc"
            gme_pc.write_text(
                "prefix=${pcfiledir}/../..\nLibs: -L${libdir} -lgme\nLibs.private: -lstdc++ -lz\n",
                encoding="utf-8",
            )
            fix_gme = [sys.executable, str(REPO_ROOT / "overlays" / "apply_compat_fixes.py"), "--fix-gme-pc", str(gme_prefix)]
            for _ in range(2):
                fixed = subprocess.run(fix_gme, capture_output=True, text=True)
                self.assertEqual(fixed.returncode, 0, f"GME post-install fixer failed:\n{fixed.stdout}\n{fixed.stderr}")
            self.assertFalse((gme_prefix / "bin" / "libgme-0.dll").exists())
            self.assertFalse((gme_prefix / "lib" / "libgme.dll.a").exists())
            self.assertTrue((gme_prefix / "lib" / "libgme.a").is_file())
            self.assertEqual(gme_pc.read_text(encoding="utf-8").count("-lc++"), 1)
            self.assertNotIn("-lstdc++", gme_pc.read_text(encoding="utf-8"))

            clang_prefix = Path(tmp) / "clang-prefix"
            (clang_prefix / "lib" / "pkgconfig").mkdir(parents=True)
            clang_pc = clang_prefix / "lib" / "pkgconfig" / "libgme.pc"
            clang_pc.write_text("Libs.private: -lstdc++ -lz\n", encoding="utf-8")
            clang_fixed = subprocess.run(
                [sys.executable, str(REPO_ROOT / "overlays" / "apply_compat_fixes.py"), "--fix-gme-pc", str(clang_prefix)],
                capture_output=True,
                text=True,
            )
            self.assertEqual(clang_fixed.returncode, 0, clang_fixed.stdout + clang_fixed.stderr)
            self.assertIn("-lc++", clang_pc.read_text(encoding="utf-8"))
            self.assertNotIn("-lstdc++", clang_pc.read_text(encoding="utf-8"))

            nf_repo = Path(tmp) / "repo-nonfree"
            create_mock_upstream_repo(nf_repo)
            subprocess.run(
                [sys.executable, str(REPO_ROOT / "overlays" / "apply_overlay.py"), "--repo", str(nf_repo), "--license", "nonfree", "--ffmpeg-ref", "master", "--x265-12bit"],
                check=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            subprocess.run(
                [sys.executable, str(REPO_ROOT / "overlays" / "apply_wave2_codecs.py"), str(nf_repo / "packages")],
                check=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            subprocess.run(
                [sys.executable, str(REPO_ROOT / "overlays" / "apply_compat_fixes.py"), str(nf_repo / "packages"), "--license", "nonfree"],
                check=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            nf_ffmpeg = (nf_repo / "packages" / "ffmpeg.cmake").read_text(encoding="utf-8")
            self.assertIn("--enable-nonfree", nf_ffmpeg)
            self.assertIn("--enable-libfdk-aac", nf_ffmpeg)
            self.assertIn("--enable-libmpeghdec", nf_ffmpeg)

            sys.path.insert(0, str(REPO_ROOT / "overlays"))
            import apply_overlay  # type: ignore

            for valid_ref in ("master", "release/7.1", "v8.1", "a" * 40):
                self.assertEqual(apply_overlay.validate_ffmpeg_ref(valid_ref), valid_ref)
            for invalid_ref in (
                "-master", "/master", "master/", ".hidden", "master.", "release/../main",
                "release//7.1", "refs/@{bad}", "main.lock", "main\n--help", "main;touch x",
                "$(whoami)", "main\\branch", "main\tbranch", "main'branch", 'main"branch',
            ):
                with self.assertRaises(ValueError, msg=f"Unsafe FFmpeg ref accepted: {invalid_ref!r}"):
                    apply_overlay.validate_ffmpeg_ref(invalid_ref)

            for ref in ("release/7.1", "master"):
                switched = subprocess.run(
                    [sys.executable, str(REPO_ROOT / "overlays" / "apply_overlay.py"), "--repo", str(gpl_repo), "--license", "gpl", "--ffmpeg-ref", ref, "--x265-12bit"],
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(switched.returncode, 0, f"Could not switch FFmpeg ref to {ref}: {switched.stderr}")
                ffmpeg_txt = (gpl_repo / "packages" / "ffmpeg.cmake").read_text(encoding="utf-8")
                if ref == "master":
                    self.assertNotIn("GIT_TAG release/7.1", ffmpeg_txt)
                else:
                    self.assertIn("GIT_TAG release/7.1", ffmpeg_txt)

            ffmpeg_cmake = gpl_repo / "packages" / "ffmpeg.cmake"
            ffmpeg_txt = ffmpeg_cmake.read_text(encoding="utf-8")
            ffmpeg_cmake.write_text(
                ffmpeg_txt.replace(
                    "    GIT_REPOSITORY https://github.com/FFmpeg/FFmpeg.git\n",
                    "    GIT_REPOSITORY https://github.com/FFmpeg/FFmpeg.git\n    GIT_SHALLOW 1\n",
                    1,
                ),
                encoding="utf-8",
                newline="\n",
            )
            pinned_commit = "d" * 40
            pinned = subprocess.run(
                [sys.executable, str(REPO_ROOT / "overlays" / "apply_overlay.py"), "--repo", str(gpl_repo),
                 "--license", "gpl", "--ffmpeg-ref", "master", "--ffmpeg-commit", pinned_commit, "--x265-12bit"],
                capture_output=True,
                text=True,
            )
            self.assertEqual(pinned.returncode, 0, pinned.stdout + pinned.stderr)
            pinned_text = ffmpeg_cmake.read_text(encoding="utf-8")
            self.assertIn(f"GIT_TAG {pinned_commit}", pinned_text)
            self.assertNotIn("GIT_SHALLOW", pinned_text)
            self.assertIn('UPDATE_COMMAND ""', pinned_text)
            bad_pin = subprocess.run(
                [sys.executable, str(REPO_ROOT / "overlays" / "apply_overlay.py"), "--repo", str(gpl_repo),
                 "--license", "gpl", "--ffmpeg-ref", "master", "--ffmpeg-commit", pinned_commit[:12]],
                capture_output=True,
                text=True,
            )
            self.assertEqual(bad_pin.returncode, 2)

    def test_gme_pc_fixer_fallback_after_multiline_install_command(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            pkg_dir = Path(tmp) / "packages"
            pkg_dir.mkdir()
            gme_file = pkg_dir / "game-music-emu.cmake"
            gme_file.write_text(
                """ExternalProject_Add(game-music-emu
    GIT_REPOSITORY https://bitbucket.org/mpyne/game-music-emu.git/
    CONFIGURE_COMMAND cmake -S <SOURCE_DIR> -B <BINARY_DIR>
        -DCMAKE_BUILD_TYPE=Release
    INSTALL_COMMAND
        ${MAKE} -C <BINARY_DIR> install
        COMMAND ${CMAKE_COMMAND} -E echo install-extra
    TEST_COMMAND ${CMAKE_COMMAND} -E echo test
)
""",
                encoding="utf-8",
            )
            patched = subprocess.run(
                [sys.executable, str(REPO_ROOT / "overlays" / "apply_compat_fixes.py"), str(pkg_dir), "--license", "gpl"],
                capture_output=True,
                text=True,
                env={**os.environ, "ENABLE_EXTRA_CODECS": "0"},
            )
            self.assertEqual(patched.returncode, 0, patched.stdout + patched.stderr)
            text = gme_file.read_text(encoding="utf-8")
            self.assertIn("https://github.com/libgme/game-music-emu.git", text)
            self.assertNotIn("bitbucket.org", text)
            self.assertLess(text.index("COMMAND ${CMAKE_COMMAND} -E echo install-extra"), text.index("--fix-gme-pc"))
            self.assertLess(text.index("--fix-gme-pc"), text.index("TEST_COMMAND"))

    def test_build_ci_copy_exe_fresh_scope_conflicts_and_strip_errors(self) -> None:
        bash_bin = shutil.which("bash")
        if os.name == "nt":
            git_bash = Path(r"C:\Program Files\Git\bin\bash.exe")
            bash_bin = str(git_bash) if git_bash.is_file() else None
        if bash_bin is None:
            self.skipTest("copy_exe source-level test requires a POSIX or Git Bash runtime")
        try:
            bash_probe = subprocess.run([bash_bin, "--version"], capture_output=True, text=True, timeout=5)
        except (OSError, subprocess.SubprocessError) as exc:
            self.skipTest(f"Bash runtime cannot be started in this environment: {exc}")
        if bash_probe.returncode != 0:
            self.skipTest(f"Bash runtime is restricted in this environment: {bash_probe.stderr.strip()}")

        script = """
          to_posix_path() {
            if command -v cygpath >/dev/null 2>&1; then
              cygpath -u "$1"
            else
              printf '%s' "$1"
            fi
          }
          TEST_REPO="$(to_posix_path "$TEST_REPO")"
          TEST_BUILD="$(to_posix_path "$TEST_BUILD")"
          TEST_PREFIX="$(to_posix_path "$TEST_PREFIX")"
          TEST_STAMP="$(to_posix_path "$TEST_STAMP")"
          TEST_STRIP="$(to_posix_path "$TEST_STRIP")"
          TEST_DEST="$(to_posix_path "$TEST_DEST")"
          TEST_CANDIDATE_DIR="$(to_posix_path "$TEST_CANDIDATE_DIR")"
          if [[ -n "${TEST_CANDIDATE_DIR2:-}" ]]; then
            TEST_CANDIDATE_DIR2="$(to_posix_path "$TEST_CANDIDATE_DIR2")"
          fi
          source "$TEST_REPO/scripts/build-ci.sh"
          BUILD_DIR="$TEST_BUILD"
          MINGW_PREFIX="$TEST_PREFIX"
          BUILD_START_STAMP="$TEST_STAMP"
          BUILD_INCREMENTAL_OK="${TEST_INCREMENTAL:-0}"
          STRIP_BIN="$TEST_STRIP"
          if [[ -n "${TEST_CANDIDATE_DIR2:-}" ]]; then
            copy_exe sample.exe "$TEST_DEST" "$TEST_CANDIDATE_DIR" "$TEST_CANDIDATE_DIR2"
          else
            copy_exe sample.exe "$TEST_DEST" "$TEST_CANDIDATE_DIR"
          fi
        """

        def run_copy(
            root: Path,
            candidate_dir: Path,
            strip_path: Path,
            stamp: Path,
            candidate_dir2: Path | None = None,
            incremental: bool = False,
        ) -> subprocess.CompletedProcess[str]:
            env = os.environ.copy()
            env.update(
                {
                    "TEST_REPO": str(REPO_ROOT),
                    "TEST_BUILD": str(root / "build"),
                    "TEST_PREFIX": str(root / "prefix"),
                    "TEST_STAMP": str(stamp),
                    "TEST_STRIP": str(strip_path),
                    "TEST_DEST": str(root / "copied.exe"),
                    "TEST_CANDIDATE_DIR": str(candidate_dir),
                    "TEST_INCREMENTAL": "1" if incremental else "0",
                }
            )
            if candidate_dir2 is not None:
                env["TEST_CANDIDATE_DIR2"] = str(candidate_dir2)
            return subprocess.run([bash_bin, "-c", script], capture_output=True, text=True, env=env)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            build = root / "build"
            prefix = root / "prefix"
            outside = root / "outside"
            for directory in (build, prefix, outside):
                directory.mkdir()
            install_bin = prefix / "bin"
            install_bin.mkdir()
            candidate = build / "sample.exe"
            stamp = build / ".build-start-stamp"
            strip_ok = root / "strip-ok.sh"
            strip_ok.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            strip_ok.chmod(0o755)

            candidate.write_bytes(b"stale")
            stamp.write_text("build started\n", encoding="utf-8")
            os.utime(candidate, (100, 100))
            os.utime(stamp, (200, 200))
            stale = run_copy(root, build, strip_ok, stamp)
            self.assertNotEqual(stale.returncode, 0)
            self.assertIn("No fresh sample.exe", stale.stderr)

            candidate.write_bytes(b"fresh-a")
            prefix_candidate = prefix / "sample.exe"
            prefix_candidate.write_bytes(b"fresh-b")
            os.utime(candidate, (300, 300))
            os.utime(prefix_candidate, (300, 300))
            conflict = run_copy(root, build, strip_ok, stamp, prefix)
            self.assertNotEqual(conflict.returncode, 0)
            self.assertIn("Conflicting fresh sample.exe", conflict.stderr)

            prefix_candidate.unlink()
            outside_candidate = outside / "sample.exe"
            outside_candidate.write_bytes(b"outside")
            os.utime(outside_candidate, (400, 400))
            out_of_scope = run_copy(root, outside, strip_ok, stamp)
            self.assertNotEqual(out_of_scope.returncode, 0)
            self.assertIn("outside this build/install tree", out_of_scope.stderr)

            installed_candidate = install_bin / "sample.exe"
            installed_candidate.write_bytes(b"stripped install copy")
            os.utime(candidate, (500, 500))
            os.utime(installed_candidate, (500, 500))
            preferred_install = run_copy(root, build, strip_ok, stamp)
            self.assertEqual(preferred_install.returncode, 0, preferred_install.stdout + preferred_install.stderr)
            self.assertEqual(
                (root / "copied.exe").read_bytes(),
                b"stripped install copy",
                "A fresh install binary must win over a conflicting build-tree binary",
            )
            installed_candidate.unlink()

            candidate.write_bytes(b"valid no-op build output")
            os.utime(candidate, (100, 100))
            os.utime(stamp, (200, 200))
            incremental_copy = run_copy(root, build, strip_ok, stamp, incremental=True)
            self.assertEqual(incremental_copy.returncode, 0, incremental_copy.stdout + incremental_copy.stderr)
            self.assertEqual((root / "copied.exe").read_bytes(), b"valid no-op build output")

            installed_candidate.write_bytes(b"stale installed binary")
            os.utime(installed_candidate, (100, 100))
            candidate.write_bytes(b"fresh build binary")
            os.utime(candidate, (300, 300))
            fresh_build_wins = run_copy(root, build, strip_ok, stamp, incremental=True)
            self.assertEqual(fresh_build_wins.returncode, 0, fresh_build_wins.stdout + fresh_build_wins.stderr)
            self.assertEqual((root / "copied.exe").read_bytes(), b"fresh build binary")

            strip_fail = root / "strip-fail.sh"
            strip_fail.write_text("#!/bin/sh\nexit 23\n", encoding="utf-8")
            strip_fail.chmod(0o755)
            strip_error = run_copy(root, build, strip_fail, stamp)
            self.assertNotEqual(strip_error.returncode, 0)
            self.assertIn("Strip tool failed", strip_error.stderr)
            self.assertFalse((root / "copied.exe").exists())

            copied = run_copy(root, build, strip_ok, stamp)
            self.assertEqual(copied.returncode, 0, copied.stdout + copied.stderr)
            self.assertEqual((root / "copied.exe").read_bytes(), b"fresh build binary")

        build_script = (REPO_ROOT / "scripts" / "build-ci.sh").read_text(encoding="utf-8")
        self.assertIn("for exe in ffmpeg.exe ffprobe.exe ffplay.exe; do", build_script)
        self.assertIn('if [[ "$exe" == "ffplay.exe" ]]; then', build_script)
        self.assertIn('touch "$BUILD_DIR/.build-start-stamp"', build_script)
        self.assertIn('for tier in install build; do', build_script)
        self.assertIn('for freshness in fresh existing; do', build_script)
        self.assertIn('search_dirs=("$MINGW_PREFIX/bin")', build_script)
        self.assertIn('"$BUILD_DIR"/mpv-x86_64* "$BUILD_DIR/packages/mpv-prefix/src/mpv-build"', build_script)

    def test_build_ci_ffmpeg_ref_shell_validation(self) -> None:
        bash_bin = shutil.which("bash")
        if os.name == "nt":
            git_bash = Path(r"C:\Program Files\Git\bin\bash.exe")
            bash_bin = str(git_bash) if git_bash.is_file() else None
        if bash_bin is None:
            self.skipTest("build-ci.sh ref validation requires a POSIX or Git Bash runtime")
        try:
            bash_probe = subprocess.run([bash_bin, "--version"], capture_output=True, text=True, timeout=5)
        except (OSError, subprocess.SubprocessError) as exc:
            self.skipTest(f"Bash runtime cannot be started in this environment: {exc}")
        if bash_probe.returncode != 0:
            self.skipTest(f"Bash runtime is restricted in this environment: {bash_probe.stderr.strip()}")

        script = """
          if command -v cygpath >/dev/null 2>&1; then
            TEST_REPO="$(cygpath -u "$TEST_REPO")"
          fi
          source "$TEST_REPO/scripts/build-ci.sh"
          validate_ffmpeg_ref "$TEST_REF"
        """
        for valid in ("master", "release/7.1", "a" * 40):
            with self.subTest(valid=valid):
                result = subprocess.run(
                    [bash_bin, "-c", script],
                    capture_output=True,
                    text=True,
                    env={**os.environ, "TEST_REPO": str(REPO_ROOT), "TEST_REF": valid},
                )
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        for invalid in ("-master", "release/../main", "refs/@{bad}", "main\n--help", "$(touch x)", "main(foo)"):
            with self.subTest(invalid=invalid):
                result = subprocess.run(
                    [bash_bin, "-c", script],
                    capture_output=True,
                    text=True,
                    env={**os.environ, "TEST_REPO": str(REPO_ROOT), "TEST_REF": invalid},
                )
                self.assertNotEqual(result.returncode, 0, f"Unsafe shell FFmpeg ref accepted: {invalid!r}")
                self.assertIn("Invalid --ffmpeg-ref", result.stderr)

        commit_script = """
          if command -v cygpath >/dev/null 2>&1; then
            TEST_REPO="$(cygpath -u "$TEST_REPO")"
          fi
          source "$TEST_REPO/scripts/build-ci.sh"
          parse_args --ffmpeg-commit "$TEST_COMMIT"
        """
        for commit, valid in (("a" * 40, True), ("a" * 12, False), ("A" * 40, False)):
            result = subprocess.run(
                [bash_bin, "-c", commit_script],
                capture_output=True,
                text=True,
                env={**os.environ, "TEST_REPO": str(REPO_ROOT), "TEST_COMMIT": commit},
            )
            self.assertEqual(result.returncode == 0, valid, result.stdout + result.stderr)

    def test_verify_build_zip_safety_and_mpv_root_unwrap(self) -> None:
        sys.path.insert(0, str(REPO_ROOT / "scripts"))
        import verify_build  # type: ignore

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            mpv_zip = root / "wrapped-mpv.zip"
            with zipfile.ZipFile(mpv_zip, "w") as zf:
                zf.writestr("mpv-root/mpv.exe", b"mpv")
                zf.writestr("mpv-root/mpv.com", b"mpv-console")
            stage, source_type, tmp_ctx = verify_build.resolve_stage_dir(mpv_zip, package="mpv")
            try:
                self.assertEqual(source_type, "zip")
                self.assertEqual(stage.name, "mpv-root")
                self.assertTrue((stage / "mpv.exe").is_file())
                self.assertTrue((stage / "mpv.com").is_file())
            finally:
                if tmp_ctx is not None:
                    tmp_ctx.cleanup()

            malicious = root / "zip-slip.zip"
            with zipfile.ZipFile(malicious, "w") as zf:
                zf.writestr("../escaped.txt", b"blocked")
            with self.assertRaisesRegex(ValueError, "Zip Slip rejected"):
                verify_build.resolve_stage_dir(malicious, package="mpv")

    def test_verify_build_ffmpeg_gpl_pass_and_leak_fail(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            stage = Path(tmp) / "ffmpeg-gpl-win64-clang-x86-64-v3-cfg-20261206-0000"
            for exe in ("ffmpeg.exe", "ffprobe.exe", "ffplay.exe"):
                make_minimal_pe64(stage / exe, guard_cf=True)

            mock_src = Path(tmp) / "src"
            (mock_src / "lcevcdec").mkdir(parents=True, exist_ok=True)
            (mock_src / "lcevcdec" / "LICENSE.md").write_text("The Clear BSD License\n", encoding="utf-8")
            (mock_src / "lcevcdec" / "COPYING").write_text(
                "BSD-3-Clause-Clear\nLCEVCdec is a stand-alone project and is NOT A CONTRIBUTION to any other project.\n",
                encoding="utf-8",
            )
            (mock_src / "vvenc").mkdir(parents=True, exist_ok=True)
            (mock_src / "vvenc" / "LICENSE.txt").write_text("The Clear BSD License (VVenC)\n", encoding="utf-8")
            (mock_src / "vvdec").mkdir(parents=True, exist_ok=True)
            (mock_src / "vvdec" / "LICENSE.txt").write_text("The Clear BSD License (VVdeC)\n", encoding="utf-8")

            rev = stage / "revisions.json"
            rev.write_text(
                json.dumps(
                    {
                        "clang_version": "23",
                        "ffmpeg_ref": "release/7.1",
                        "ffmpeg_commit": "d" * 40,
                        "recipe_commit": "b" * 40,
                        "toolchain_digest": "sha256:" + "c" * 64,
                        "revisions": {"ffmpeg": "aaaa"},
                        "repo_urls": {},
                    }
                ),
                encoding="utf-8",
            )
            subprocess.run(
                [
                    sys.executable,
                    str(REPO_ROOT / "scripts" / "bundle_licenses.py"),
                    "--repo-license", str(REPO_ROOT / "licenses" / "GPL-3.0.txt"),
                    "--revisions", str(rev),
                    "--out-dir", str(stage),
                    "--package", "ffmpeg",
                    "--license", "gpl",
                    "--repo-sha", "abc",
                    "--src-dir", str(mock_src),
                ],
                check=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            lic_md = (stage / "THIRD_PARTY_LICENSES.md").read_text(encoding="utf-8")
            for needle in (
                "GPL-3.0-or-later",
                "Project Build Scripts License:** `MIT`",
                "LGPL-2.1-or-later",
                "v9-libvvdec.patch",
                "BSD-3-Clause-Clear",
                "NOT A CONTRIBUTION",
                "legal@v-nova.com",
                "Patent Notice",
                "No Warranty",
                "https://github.com/tsai82118/ffmpeg-mpv-clang23-build/tree/abc",
                "**FFmpeg Ref:** `release/7.1`",
                f"**FFmpeg Commit:** `{'d' * 40}`",
                f"**mpv-winbuild-cmake Recipe Commit:** `{'b' * 40}`",
                f"**Toolchain Image Digest:** `{'sha256:' + 'c' * 64}`",
                "/issues",
            ):
                self.assertIn(needle, lic_md, f"Missing license notice in THIRD_PARTY_LICENSES.md: {needle}")
            for fname in ("lcevcdec-LICENSE.md", "lcevcdec-COPYING.txt", "vvenc-LICENSE.txt", "vvdec-LICENSE.txt"):
                self.assertTrue((stage / "LICENSES" / "third-party" / fname).is_file(), f"Missing copied third-party license: {fname}")

            sys.path.insert(0, str(REPO_ROOT / "overlays"))
            import apply_wave3_parity  # type: ignore

            opts = [
                "--enable-gpl", "--enable-version3", "--enable-opencl", "--enable-libvmaf",
                "--enable-libx264", "--enable-libx265", "--enable-liboapv", "--enable-libxeve", "--enable-libxevd", "--enable-libsvtjpegxs",
            ]
            opts.extend(apply_wave3_parity.ALL_WAVE3_FFMPEG_FLAGS)
            cfg_yes = (
                "CONFIG_GPL", "CONFIG_VERSION3", "CONFIG_LIBX264", "CONFIG_LIBX265", "CONFIG_LIBSVTAV1",
                "CONFIG_LIBAOM", "CONFIG_LIBDAV1D", "CONFIG_LIBRAV1E", "CONFIG_LIBVVENC", "CONFIG_LIBVVDEC",
                "CONFIG_LIBOAPV", "CONFIG_LIBXEVE", "CONFIG_LIBXEVD", "CONFIG_LIBSVTJPEGXS", "CONFIG_LIBKVAZAAR",
                "CONFIG_LIBOPENH264", "CONFIG_LIBLC3", "CONFIG_LIBOPENJPEG", "CONFIG_LIBARIBCAPTION",
                "CONFIG_LIBARIBB24", "CONFIG_LIBPLACEBO", "CONFIG_LIBZIMG", "CONFIG_LIBSOXR", "CONFIG_LIBJXL",
                "CONFIG_OPENSSL", "CONFIG_AVISYNTH", "CONFIG_VAPOURSYNTH", "CONFIG_AMF", "CONFIG_LIBVPL",
                "CONFIG_FFNVCODEC", "CONFIG_NVENC", "CONFIG_NVDEC", "CONFIG_CUDA_LLVM", "CONFIG_VULKAN",
                "CONFIG_LIBVMAF", "CONFIG_GMP", "CONFIG_LIBCURL", "CONFIG_FREI0R", "CONFIG_LADSPA",
                "CONFIG_OPENCL", "CONFIG_LIBVIDSTAB", "CONFIG_LIBQRENCODE", "CONFIG_LIBQUIRC",
                "CONFIG_CHROMAPRINT", "CONFIG_LIBRIST", "CONFIG_LIBZMQ", "CONFIG_LIBRABBITMQ",
                "CONFIG_LIBCACA", "CONFIG_LIBCDIO", "CONFIG_LIBFLITE", "CONFIG_LV2", "CONFIG_CAIRO",
                "CONFIG_LIBLENSFUN", "CONFIG_LIBRSVG", "CONFIG_LIBOPENCOLORIO", "CONFIG_WHISPER",
            )
            gpl_config_mak = Path(tmp) / "config-gpl.mak"
            gpl_config_mak.write_text(
                "CC=x86_64-w64-mingw32-clang\n"
                "CFLAGS=-O3 -flto=thin -mguard=cf\n"
                f"FFMPEG_CONFIGURATION={' '.join(opts)}\n"
                + "".join(f"{k}=yes\n" for k in cfg_yes),
                encoding="utf-8",
            )

            mingw = Path(tmp) / "mingw"
            (mingw / "lib").mkdir(parents=True, exist_ok=True)
            (mingw / "lib" / "libx265_main12.a").write_bytes(b"!<arch>\n")

            pass_res = subprocess.run(
                [
                    sys.executable,
                    str(REPO_ROOT / "scripts" / "verify_build.py"),
                    "--stage-dir", str(stage),
                    "--license", "gpl",
                    "--package", "ffmpeg",
                    "--config-mak", str(gpl_config_mak),
                    "--mingw-prefix", str(mingw),
                    "--expect-wave3",
                    "--allow-opencl",
                    "--toolchain-digest", "sha256:" + "a" * 64,
                    "--ffmpeg-commit", "d" * 40,
                ],
                capture_output=True,
                text=True,
            )
            self.assertEqual(pass_res.returncode, 0, pass_res.stdout + "\n" + pass_res.stderr)
            self.assertEqual(json.loads((stage / "build-report.json").read_text(encoding="utf-8"))["ToolchainDigest"], "sha256:" + "a" * 64)
            self.assertEqual(json.loads((stage / "build-report.json").read_text(encoding="utf-8"))["FFmpegCommit"], "d" * 40)

            invalid_commit = subprocess.run(
                [sys.executable, str(REPO_ROOT / "scripts" / "verify_build.py"),
                 "--stage-dir", str(stage), "--package", "ffmpeg", "--no-report", "--ffmpeg-commit", "d" * 12],
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(invalid_commit.returncode, 0)
            self.assertIn("--ffmpeg-commit must be a full 40-character lowercase SHA", invalid_commit.stderr)

            for bad_line in (
                "FFMPEG_CONFIGURATION=--enable-gpl --enable-version3 --enable-nonfree\n",
                "CONFIG_LIBFDK_AAC=yes\n",
                "CONFIG_LIBFDK_XHE_AAC=yes\n",
                "CONFIG_LIBMPEGHDEC=yes\n",
                "CONFIG_LIBNPP=yes\n",
            ):
                bad_mak = Path(tmp) / "config-bad.mak"
                bad_mak.write_text(f"CC=x86_64-w64-mingw32-clang\n{bad_line}", encoding="utf-8")
                fail_res = subprocess.run(
                    [
                        sys.executable,
                        str(REPO_ROOT / "scripts" / "verify_build.py"),
                        "--stage-dir", str(stage),
                        "--license", "gpl",
                        "--package", "ffmpeg",
                        "--config-mak", str(bad_mak),
                        "--mingw-prefix", str(mingw),
                    ],
                    capture_output=True,
                    text=True,
                )
                self.assertNotEqual(fail_res.returncode, 0, f"Leak check unexpectedly passed for: {bad_line}")

            tp_lic = stage / "THIRD_PARTY_LICENSES.md"
            tp_bak = tp_lic.read_text(encoding="utf-8")
            tp_lic.unlink()
            missing_doc = subprocess.run(
                [
                    sys.executable,
                    str(REPO_ROOT / "scripts" / "verify_build.py"),
                    "--stage-dir", str(stage),
                    "--license", "gpl",
                    "--package", "ffmpeg",
                    "--config-mak", str(gpl_config_mak),
                    "--mingw-prefix", str(mingw),
                    "--expect-wave3",
                    "--allow-opencl",
                ],
                capture_output=True,
                text=True,
            )
            tp_lic.write_text(tp_bak, encoding="utf-8")
            self.assertNotEqual(missing_doc.returncode, 0, "Missing THIRD_PARTY_LICENSES.md must fail verification")

            # Negative 1: bundle_licenses.py must reject passing root MIT LICENSE for --license gpl
            leak_stage = Path(tmp) / "mit-leak-stage"
            mit_bundle = subprocess.run(
                [
                    sys.executable,
                    str(REPO_ROOT / "scripts" / "bundle_licenses.py"),
                    "--repo-license", str(REPO_ROOT / "LICENSE"),
                    "--revisions", str(rev),
                    "--out-dir", str(leak_stage),
                    "--package", "ffmpeg",
                    "--license", "gpl",
                    "--repo-sha", "abc",
                ],
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(mit_bundle.returncode, 0, "bundle_licenses.py unexpectedly accepted root MIT LICENSE for gpl mode")

            # Negative 2: verify_build.py must fail if LICENSE.txt in FFmpeg GPL stage contains MIT text
            lic_txt_path = stage / "LICENSE.txt"
            lic_txt_bak = lic_txt_path.read_text(encoding="utf-8")
            lic_txt_path.write_text((REPO_ROOT / "LICENSE").read_text(encoding="utf-8"), encoding="utf-8")
            bad_lic_res = subprocess.run(
                [
                    sys.executable,
                    str(REPO_ROOT / "scripts" / "verify_build.py"),
                    "--stage-dir", str(stage),
                    "--license", "gpl",
                    "--package", "ffmpeg",
                    "--config-mak", str(gpl_config_mak),
                    "--mingw-prefix", str(mingw),
                    "--expect-wave3",
                    "--allow-opencl",
                ],
                capture_output=True,
                text=True,
            )
            lic_txt_path.write_text(lic_txt_bak, encoding="utf-8")
            self.assertNotEqual(bad_lic_res.returncode, 0, "verify_build.py unexpectedly accepted MIT LICENSE.txt in FFmpeg GPL archive")

    def test_verify_build_mpv_curated_shaders_pass_and_leak_fail(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            stage = create_compliant_mpv_stage(Path(tmp) / "mpv-gpl-win64-clang-x86-64-v3-cfg-20261206-0000")

            pass_res = subprocess.run(
                [
                    sys.executable,
                    str(REPO_ROOT / "scripts" / "verify_build.py"),
                    "--stage-dir", str(stage),
                    "--license", "gpl",
                    "--package", "mpv",
                    "--expect-curated-shaders",
                ],
                capture_output=True,
                text=True,
            )
            self.assertEqual(pass_res.returncode, 0, pass_res.stdout + "\n" + pass_res.stderr)

            # Negative 1: unlicensed input_plus.lua
            sdir = stage / "portable_config" / "scripts"
            sdir.mkdir(parents=True, exist_ok=True)
            lua = sdir / "input_plus.lua"
            lua.write_text("-- illegal\n", encoding="utf-8")
            bad1 = subprocess.run(
                [sys.executable, str(REPO_ROOT / "scripts" / "verify_build.py"), "--stage-dir", str(stage), "--license", "gpl", "--package", "mpv", "--expect-curated-shaders"],
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(bad1.returncode, 0)
            lua.unlink()

            # Negative 2: PlayKit directory
            pk = stage / "portable_config" / "shaders" / "PlayKit"
            pk.mkdir(parents=True, exist_ok=True)
            bad2 = subprocess.run(
                [sys.executable, str(REPO_ROOT / "scripts" / "verify_build.py"), "--stage-dir", str(stage), "--license", "gpl", "--package", "mpv", "--expect-curated-shaders"],
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(bad2.returncode, 0)
            pk.rmdir()

            # Negative 3: active glsl-shaders in mpv.conf
            (stage / "portable_config" / "mpv.conf").write_text('vo=gpu-next\nglsl-shaders="~~/shaders/AMD/CAS-scaled.glsl"\n', encoding="utf-8")
            bad3 = subprocess.run(
                [sys.executable, str(REPO_ROOT / "scripts" / "verify_build.py"), "--stage-dir", str(stage), "--license", "gpl", "--package", "mpv", "--expect-curated-shaders"],
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(bad3.returncode, 0)
            (stage / "portable_config" / "mpv.conf").write_text("vo=gpu-next\ngpu-api=auto\nhwdec=auto-safe\n", encoding="utf-8")

            # Negative 4: disallowed or ambiguous shader SPDX cell in manifest
            manifest_p = stage / "LICENSES" / "shaders" / "SHADER_LICENSES_MANIFEST.md"
            orig_manifest = manifest_p.read_text(encoding="utf-8")
            for bad_spdx in ("GPL-2.0-only", "SSPL", "UNLICENSED", "GPL-3.0"):
                manifest_p.write_text(
                    orig_manifest + f"| `bad/BadShader.glsl` | bad | `v1` | `{bad_spdx}` | `bad.txt` |\n",
                    encoding="utf-8",
                )
                bad4 = subprocess.run(
                    [sys.executable, str(REPO_ROOT / "scripts" / "verify_build.py"), "--stage-dir", str(stage), "--license", "gpl", "--package", "mpv", "--expect-curated-shaders"],
                    capture_output=True,
                    text=True,
                )
                self.assertNotEqual(bad4.returncode, 0, f"Manifest SPDX gate unexpectedly passed for {bad_spdx}")

            # Negative 5: MIT LICENSE.txt inside mpv GPL stage must fail verification
            mpv_lic_path = stage / "LICENSE.txt"
            mpv_lic_bak = mpv_lic_path.read_text(encoding="utf-8")
            mpv_lic_path.write_text((REPO_ROOT / "LICENSE").read_text(encoding="utf-8"), encoding="utf-8")
            bad5 = subprocess.run(
                [sys.executable, str(REPO_ROOT / "scripts" / "verify_build.py"), "--stage-dir", str(stage), "--license", "gpl", "--package", "mpv", "--expect-curated-shaders"],
                capture_output=True,
                text=True,
            )
            mpv_lic_path.write_text(mpv_lic_bak, encoding="utf-8")
            self.assertNotEqual(bad5.returncode, 0, "verify_build.py unexpectedly accepted MIT LICENSE.txt in mpv GPL archive")

    def test_verified_mirror_recovery_needs_live_matching_head(self) -> None:
        sys.path.insert(0, str(REPO_ROOT / "scripts"))
        self.addCleanup(sys.path.pop, 0)
        import check_updates as updates
        import verified_mirrors as mirrors

        source = mirrors.MIRRORS["mujs"]
        sha = "a" * 40
        meta = {"full_name": source.project, "default_branch": "next"}
        refs = [{"ref": "refs/heads/next", "object": {"type": "commit", "sha": sha}}]
        failed = updates.RemoteQueryResult("mujs", "HEAD", "UNREACHABLE", "UNREACHABLE", "", "HTTP 504")
        urls = {"mujs": source.origin}
        with mock.patch.object(mirrors, "_read_api") as api:
            for other in (failed._replace(ref="v1"), failed._replace(name="other"),
                          failed._replace(status="OK"), failed._replace(status="MISSING_REF"),
                          failed._replace(status="AMBIGUOUS_REF")):
                self.assertEqual(updates.recover_verified_mirrors([other], urls), {})
            self.assertEqual(updates.recover_verified_mirrors([failed], {"mujs": source.url}), {})
            api.assert_not_called()
        for invalid in ([], 2 * refs, [{"ref": "refs/heads/master", "object": refs[0]["object"]}],
                        [{"ref": "refs/heads/next", "object": {"type": "commit", "sha": sha[:12]}}]):
            with mock.patch.object(mirrors, "_read_api", side_effect=[meta, invalid]), \
                    mock.patch.object(updates, "query_remote") as probe:
                self.assertEqual(updates.recover_verified_mirrors([failed], urls), {})
                probe.assert_not_called()

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            output = root / "check.json"
            previous = root / "previous.json"
            previous.write_text(json.dumps({"revisions": {"mujs": sha[:12]}, "upstream_commits": {"mujs": sha}}))
            calls = []

            def fake_git(args, timeout=None):
                if args[0] != "ls-remote":
                    return 1, "", ""
                calls.append(args[1])
                if args[1] == source.origin:
                    return 128, "", "HTTP 504"
                return 0, f"{sha}\t{args[2]}\n", ""

            (root / "packages").mkdir()
            (root / "packages/mujs.cmake").write_text(
                f'ExternalProject_Add(mujs\n    GIT_REPOSITORY {source.origin}\n    UPDATE_COMMAND ""\n)\n')
            with mock.patch.object(updates, "run_git", side_effect=fake_git), \
                    mock.patch.object(updates, "_sleep"), \
                    mock.patch.object(mirrors, "_read_api", side_effect=[meta, refs]) as api:
                rc = updates.ci_check(root, previous, "new", output, allow_verified_mirrors=True)
            self.assertEqual(rc, 0)
            self.assertEqual(calls.count(source.origin), 4)
            self.assertEqual(calls[-1], source.url)
            self.assertTrue(api.call_args.args[0].endswith("/git/refs/heads/next"))
            checked = json.loads(output.read_text())
            self.assertTrue(checked["verification_complete"])
            self.assertEqual(checked["mirror_pins"], {"mujs": sha})
            self.assertNotIn("mujs", checked["changed_packages"])

            # Neither a past release nor a short-SHA match authorizes a fallback.
            stale = failed._replace(status="OK", full_sha=sha[:-1] + "b", sha=sha[:12])
            for answer, remote in (([TimeoutError()], stale), ([meta, refs], stale), ([meta, refs], failed)):
                with mock.patch.object(mirrors, "_read_api", side_effect=answer), \
                        mock.patch.object(updates, "query_all_upstream", return_value=([failed], urls)), \
                        mock.patch.object(updates, "query_remote", return_value=remote):
                    rc = updates.ci_check(root, previous, "new", output, allow_verified_mirrors=True)
                self.assertEqual(rc, 1)
                checked = json.loads(output.read_text())
                self.assertFalse(checked["should_build"])
                self.assertEqual(checked["error_details"]["mujs"]["error"], "HTTP 504")

    def test_verified_mirror_api_transient_retry_only(self) -> None:
        sys.path.insert(0, str(REPO_ROOT / "scripts"))
        self.addCleanup(sys.path.pop, 0)
        import verified_mirrors as mirrors

        with mock.patch.object(mirrors.time, "sleep") as pause:
            for exc in (TimeoutError(), mirrors.HTTPError("url", 504, "timeout", {}, None)):
                with mock.patch.object(mirrors, "_read_api_once", side_effect=[exc, {"ok": True}]) as read:
                    self.assertEqual(mirrors._read_api("url"), {"ok": True})
                    self.assertEqual(read.call_count, 2)
            self.assertEqual(pause.call_count, 2)
            for exc in (ValueError(), mirrors.HTTPError("url", 403, "denied", {}, None), TimeoutError()):
                with (mock.patch.object(mirrors, "_read_api_once", side_effect=exc) as read,
                      self.assertRaises(type(exc))):
                    mirrors._read_api("url")
                self.assertEqual(read.call_count, 2 if isinstance(exc, TimeoutError) else 1)

    def test_verified_mirror_selected_when_origin_refs_succeed(self) -> None:
        sys.path.insert(0, str(REPO_ROOT / "scripts"))
        self.addCleanup(sys.path.pop, 0)
        import check_updates as updates
        import verified_mirrors as mirrors

        source = mirrors.MIRRORS["mujs"]
        sha = "a" * 40
        ok = updates.RemoteQueryResult("mujs", "HEAD", "OK", sha[:12], sha)
        urls = {"mujs": source.origin}
        with (mock.patch.object(mirrors, "codeberg_head", side_effect=AssertionError("second origin lookup")),
              mock.patch.object(updates, "query_remote", return_value=ok) as probe):
            for other in (ok._replace(name="other"), ok._replace(ref="v1"), ok._replace(full_sha=sha[:12]),
                          ok._replace(status="MISSING_REF"), ok._replace(status="AMBIGUOUS_REF")):
                self.assertEqual(updates.recover_verified_mirrors([other], urls), {})
            self.assertEqual(updates.recover_verified_mirrors([ok], {"mujs": source.url}), {})
            probe.assert_not_called()
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                out = root / "check.json"
                for enabled, mirror, expected in (
                    (False, ok, {}),
                    (True, ok, {"mujs": sha}),
                    (True, ok._replace(full_sha=sha[:-1] + "b"), {}),
                    (True, ok._replace(status="UNREACHABLE", full_sha=""), {}),
                ):
                    probe.reset_mock()
                    probe.return_value = mirror
                    with (mock.patch.object(updates, "query_all_upstream", return_value=([ok], urls)),
                          mock.patch.object(updates, "git_out", return_value="b" * 40)):
                        rc = updates.ci_check(root, root / "previous", "builder", out, allow_verified_mirrors=enabled)
                    self.assertEqual(rc, 0)
                    check = json.loads(out.read_text())
                    self.assertEqual(check["mirror_pins"], expected)
                    self.assertEqual(check["upstream_pins"]["mujs"], sha)
                    if enabled:
                        probe.assert_called_once_with("mujs", source.url, "HEAD")
                    else:
                        probe.assert_not_called()

    def test_verified_mirror_prefetch_retries_only_fresh_transport_failures(self) -> None:
        sys.path.insert(0, str(REPO_ROOT / "scripts"))
        self.addCleanup(sys.path.pop, 0)
        import verified_mirrors as mirrors

        source = mirrors.MIRRORS["mujs"]
        with tempfile.TemporaryDirectory() as tmp:
            build = Path(tmp)
            log = build / "packages/mujs-prefix/src/mujs-stamp/mujs-download-err.log"
            log.parent.mkdir(parents=True)
            for message, statuses in (
                ("", [0]), ("", [1]), ("fatal: reference is not a tree", [1]),
                ("HTTP 504\nCloning into 'mujs'...\nfatal: reference is not a tree", [1]),
                ("HTTP 403", [1]), ("error: RPC failed; HTTP 504 curl 22", [1, 0]),
                ("fatal: unable to access repository: The requested URL returned error: 504", [1, 7]),
                ("Connection reset by peer", [1, 0]),
            ):
                log.write_text("stale HTTP 504")
                os.utime(log, (100, 100))
                calls = []

                def fake_run(command, *, env, calls=calls, statuses=statuses, message=message, **kwargs):
                    self.assertEqual(command, ["ninja", "-C", str(build), "mujs-download"])
                    if not calls and message:
                        log.write_text(message)
                    calls.append(env.copy())
                    return subprocess.CompletedProcess(command, statuses[len(calls) - 1], b"", b"")

                fake_env = dict(os.environ, GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="test.existing",
                                GIT_CONFIG_VALUE_0="keep", GIT_HTTP_LOW_SPEED_TIME="60")
                with (mock.patch.object(os, "environ", fake_env),
                      mock.patch.object(mirrors.subprocess, "run", side_effect=fake_run)):
                    self.assertEqual(mirrors.prefetch(build, {"mujs": "a" * 40}), statuses[-1])
                    self.assertEqual(os.environ["GIT_CONFIG_COUNT"], "1")
                self.assertEqual(len(calls), len(statuses))
                self.assertEqual(calls[0]["GIT_CONFIG_COUNT"], "1")
                self.assertEqual(calls[0]["GIT_HTTP_LOW_SPEED_TIME"], "25")
                if len(calls) == 2:
                    self.assertEqual(calls[1]["GIT_CONFIG_COUNT"], "2")
                    self.assertEqual(calls[1]["GIT_CONFIG_VALUE_0"], "keep")
                    self.assertEqual(calls[1]["GIT_CONFIG_KEY_1"], f"url.{source.origin}.insteadOf")
                    self.assertEqual(calls[1]["GIT_CONFIG_VALUE_1"], source.url)

    def test_verified_mirror_pin_reaches_build_and_snapshot(self) -> None:
        sys.path.insert(0, str(REPO_ROOT / "scripts"))
        self.addCleanup(sys.path.pop, 0)
        import check_updates as updates
        import verified_mirrors as mirrors

        source = mirrors.MIRRORS["mujs"]
        sha = "b" * 40
        pins = mirrors.parse_pins(json.dumps({"mujs": sha}))
        for bad in ({"other": sha}, {"mujs": "HEAD"}, {"mujs": sha[:12]}, {"mujs": source.url}, []):
            with self.assertRaises(ValueError):
                mirrors.parse_pins(json.dumps(bad))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            recipe = root / "packages/mujs.cmake"
            recipe.parent.mkdir()
            text = (f'ExternalProject_Add(mujs\n    GIT_REPOSITORY {source.origin}\n'
                    '    PATCH_COMMAND safe_git_patch.sh\n    UPDATE_COMMAND ""\n)\n')
            for drift in (text.replace(source.origin, "https://example.com/other.git"),
                          text.replace("UPDATE_COMMAND", "GIT_TAG release\n    UPDATE_COMMAND"),
                          text.replace('UPDATE_COMMAND ""', 'UPDATE_COMMAND git pull')):
                recipe.write_text(drift)
                with self.assertRaises(ValueError):
                    mirrors.apply_pins(root, pins)
                self.assertEqual(recipe.read_text(), drift)
            recipe.write_text(text)
            mirrors.apply_pins(root, pins)
            self.assertEqual(updates.parse_packages(recipe.parent)["mujs"], (source.url, sha))
            self.assertIn("PATCH_COMMAND safe_git_patch.sh", recipe.read_text())
            out = root / "snapshot.json"
            with mock.patch.object(updates, "_query_remote_batch") as remote:
                with self.assertRaisesRegex(ValueError, "verified mirror pin"):
                    updates.save_snapshot(root, root / "src", out, recipe_commit="e" * 40, mirror_pins=pins)
                remote.assert_not_called()
            (root / "src/mujs/.git").mkdir(parents=True)
            stamp = root / "build/packages/mujs-prefix/src/mujs-stamp/HEAD"
            stamp.parent.mkdir(parents=True)
            stamp.write_text(sha + "\n")
            with mock.patch.object(updates, "run_git", return_value=(0, "c" * 40, "")), \
                    mock.patch.object(updates, "_checkout_revision", return_value=(sha, "d" * 64)):
                rc = updates.save_snapshot(root, root / "src", out, recipe_commit="e" * 40,
                                           build_dir=root / "build", mirror_pins=pins)
                self.assertEqual(rc, 0)
                snapshot = json.loads(out.read_text())
                self.assertEqual(snapshot["upstream_commits"]["mujs"], sha)
                self.assertEqual(snapshot["repo_urls"]["mujs"], source.url)
                self.assertEqual(snapshot["patched_heads"]["mujs"], "c" * 40)
            with mock.patch.object(updates, "run_git", return_value=(0, "c" * 40, "")), \
                    self.assertRaisesRegex(ValueError, "verified mirror pin"):
                updates.save_snapshot(root, root / "src", out, recipe_commit="e" * 40, mirror_pins=pins)

        workflow = (REPO_ROOT / ".github/workflows/daily-build.yml").read_text(encoding="utf-8")
        build = (REPO_ROOT / "scripts/build-ci.sh").read_text(encoding="utf-8")
        self.assertIn("--allow-verified-mirrors", workflow)
        self.assertIn("steps.eval.outputs.mirror_pins", workflow)
        self.assertIn("needs.check-updates.outputs.mirror_pins", workflow)
        self.assertIn('-e CI_MIRROR_PINS="', workflow)
        self.assertIn('verified_mirrors.py" "$REPO_DIR" "$CI_MIRROR_PINS"', build)
        self.assertIn('MIRROR_ARGS=(--mirror-pins "$CI_MIRROR_PINS")', build)
        self.assertIn('MIRROR_ARGS[@]', build)
        self.assertLess(build.index('--prefetch "$BUILD_DIR" "$CI_MIRROR_PINS"'), build.index("start_build_metrics main"))
        self.assertIn('if (( ${#MIRROR_ARGS[@]} )); then', build)

    def test_matrix_git_pins_dependency_aliases_and_checkout_contract(self) -> None:
        sys.path.insert(0, str(REPO_ROOT / "scripts"))
        import check_updates as updates
        import upstream_pins as matrix

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            packages = root / "packages"
            packages.mkdir()
            (root / "cmake").mkdir()
            (root / "cmake/packages_check.cmake").write_text('set(optional_codec "codec")\n')
            (packages / "CMakeLists.txt").write_text("include(ffmpeg.cmake)\n")
            recipe = packages / "ffmpeg.cmake"
            recipe.write_text("""
ExternalProject_Add(ffmpeg
    DEPENDS ${optional_codec}
    GIT_REPOSITORY https://example.test/ffmpeg.git
    GIT_TAG master
    UPDATE_COMMAND ""
)
ExternalProject_Add(mpv
    DEPENDS ffmpeg
    GIT_REPOSITORY https://example.test/mpv.git
    GIT_SHALLOW 1
    GIT_CLONE_FLAGS "--depth=1 --sparse --filter=tree:0"
    GIT_SUBMODULES ""
    UPDATE_COMMAND ""
)
ExternalProject_Add(codec
    GIT_REPOSITORY https://example.test/codec.git
    GIT_TAG main
    GIT_RESET aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa # upstream commit
    UPDATE_COMMAND ""
)
ExternalProject_Add(unused
    GIT_REPOSITORY https://example.test/unused.git
)
""")
            expected = {"ffmpeg": "b" * 40, "mpv": "c" * 40, "codec": "a" * 40, matrix.RECIPE: "d" * 40}
            found = updates.parse_packages(packages)
            self.assertEqual(set(found), {"codec", "mpv", "ffmpeg"})
            results = [updates.RemoteQueryResult(k, "HEAD", "OK", v[:12], v) for k, v in expected.items()]
            # check-updates cloned the recipe before the remote moved.
            results[-1] = updates.RemoteQueryResult(matrix.RECIPE, "master", "OK", "e" * 12, "e" * 40)
            output = root / "check.json"
            with mock.patch.object(updates, "query_all_upstream", return_value=(results, {})), \
                    mock.patch.object(updates, "git_out", return_value=expected[matrix.RECIPE]):
                self.assertEqual(updates.ci_check(root, root / "prev", "builder", output), 0)
                pins = json.loads(output.read_text())["upstream_pins"]
                self.assertEqual(pins, expected)
                results[1] = updates.RemoteQueryResult("mpv", "abcdef0", "OK", "abcdef0", "")
                self.assertEqual(updates.ci_check(root, root / "prev", "builder", output), 1)
                self.assertEqual(json.loads(output.read_text())["missing_ref_packages"], ["mpv"])
            for invalid in ({}, dict(pins, mpv="1" * 12), dict(pins, **{"../evil": "1" * 40})):
                with self.assertRaises(ValueError):
                    matrix.parse_pins(json.dumps(invalid))
            with self.assertRaisesRegex(ValueError, "duplicate"):
                matrix.parse_pins('{"mpv":"bad",' + json.dumps(pins)[1:])
            before = recipe.read_bytes()
            for bad in (dict(pins, codec="4" * 40), dict(pins, extra="5" * 40),
                        dict(pins, ffmpeg="6" * 40), {k: v for k, v in pins.items() if k != "mpv"}):
                with self.assertRaises(ValueError):
                    matrix.apply(root, found, bad, expected[matrix.RECIPE], expected["ffmpeg"])
                self.assertEqual(recipe.read_bytes(), before)
            matrix.apply(root, found, pins, expected[matrix.RECIPE], expected["ffmpeg"])
            after = recipe.read_text()
            self.assertEqual(after.count("GIT_TAG "), 3)
            self.assertIn(f"GIT_RESET {pins['codec']} # upstream commit", after)
            self.assertNotIn("--depth", after)
            self.assertNotIn("GIT_SHALLOW", after)
            self.assertIn('GIT_CLONE_FLAGS "--sparse --filter=tree:0"', after)
            self.assertIn('GIT_SUBMODULES ""', after)
            self.assertEqual({name: ref for name, (_, ref) in updates.parse_packages(packages).items()},
                             {k: v for k, v in pins.items() if k != matrix.RECIPE})
            matrix.apply(root, updates.parse_packages(packages), pins, expected[matrix.RECIPE], expected["ffmpeg"])
            self.assertEqual(recipe.read_text(), after)
            self.assertEqual((packages / "CMakeLists.txt").read_text().count("ci-checkout"), 1)
            with (mock.patch.object(updates, "_query_remote_batch", side_effect=AssertionError("unexpected fallback")),
                  self.assertRaisesRegex(ValueError, "missing pinned Git checkout")):
                updates.save_snapshot(root, root / "src", output, recipe_commit=pins[matrix.RECIPE], matrix_pins=pins)
            workflow = (REPO_ROOT / ".github/workflows/daily-build.yml").read_text(encoding="utf-8")
            self.assertIn("steps.eval.outputs.upstream_pins", workflow)
            self.assertEqual(workflow.count("needs.check-updates.outputs.upstream_pins"), 2)
            self.assertIn('-e CI_UPSTREAM_PINS="${CI_UPSTREAM_PINS:?', workflow)
            self.assertIn('--upstream-pins "$CI_UPSTREAM_PINS"', workflow)
            build = (REPO_ROOT / "scripts/build-ci.sh").read_text(encoding="utf-8")
            self.assertLess(build.index("verified_mirrors.py"), build.index("--pin-matrix"))
            self.assertLess(build.index("--pin-matrix"), build.index("apply_build_limits.py"))
            self.assertEqual(build.count('"${PIN_ARGS[@]}"'), 3)
            self.assertLess(build.index("--prefetch"), build.index("--verify-pins"))
            self.assertLess(build.index("--verify-pins"), build.index("start_build_metrics main"))

    def test_mirror_preflight_and_snapshot_diagnose_each_field_without_remote_fallback(self) -> None:
        sys.path.insert(0, str(REPO_ROOT / "scripts"))
        self.addCleanup(sys.path.pop, 0)
        import check_updates as updates
        import upstream_pins as matrix
        import verified_mirrors as mirrors

        source = mirrors.MIRRORS["mujs"]
        sha, other, recipe = "1" * 40, "2" * 40, "3" * 40
        pins = {"mujs": sha}
        manifest = {**pins, matrix.RECIPE: recipe}
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(updates, "_query_remote_batch", side_effect=AssertionError("remote fallback")), \
                mock.patch.object(updates, "run_git", return_value=(0, sha, "")) as git:
            root = Path(tmp)
            src, build = root / "src", root / "build"
            cmake = root / "packages/mujs.cmake"
            cmake.parent.mkdir()
            text = f"ExternalProject_Add(mujs\n  GIT_REPOSITORY {source.url}\n  GIT_TAG {sha}\n)\n"
            cmake.write_text(text)
            stamp = build / "packages/mujs-prefix/src/mujs-stamp/HEAD"
            stamp.parent.mkdir(parents=True)
            target = root / "snapshot.json"

            def preflight():
                updates.verify_pins(root, src, build, recipe, pins, manifest)

            def snapshot():
                updates.save_snapshot(root, src, target, recipe_commit=recipe, build_dir=build,
                                      mirror_pins=pins, matrix_pins=manifest)

            with self.assertRaisesRegex(ValueError, "checkout=missing"):
                preflight()
            (src / "mujs/.git").mkdir(parents=True)
            preflight()  # Downloaded, write-head has not run yet.
            with self.assertRaisesRegex(ValueError, "stamp=missing"):
                snapshot()
            git.return_value = (0, other, "")
            with self.assertRaisesRegex(ValueError, "download.*observed_base_sha=" + other):
                preflight()
            stamp.write_text(other)
            with self.assertRaisesRegex(ValueError, "expected_base_sha=" + sha + " observed_base_sha=" + other):
                snapshot()  # Run 35 overwrote the pre-patch stamp with the patched HEAD.
            git.return_value = (0, sha, "")
            stamp.write_text("invalid-secret")
            with self.assertRaisesRegex(ValueError, "observed_base_sha=invalid") as exc:
                snapshot()
            self.assertNotIn("invalid-secret", str(exc.exception))
            stamp.write_text(sha)
            for bad, detail in (
                (text.replace(source.url, source.origin), f"observed_url={source.origin}"),
                (text.replace(sha, "HEAD"), "observed_ref=HEAD"),
                (text.replace(source.url, "https://user:secret@example.org/pkg.git?token=hidden"),
                 "observed_url=[redacted]"),
            ):
                cmake.write_text(bad)
                for check in (preflight, snapshot):
                    with self.assertRaisesRegex(ValueError, "verified mirror pin") as exc:
                        check()
                    message = str(exc.exception)
                    self.assertIn(detail, message)
                    self.assertIn("expected_url=" + source.url, message)
                    self.assertIn("expected_ref=" + sha, message)
                    self.assertNotRegex(message, r"secret|hidden")
            cmake.write_text(text)
            manifest["mujs"] = other
            with self.assertRaisesRegex(ValueError, "matrix"):
                preflight()
            self.assertFalse(target.exists())

    def test_check_updates_remote_ref_resolution_and_outages(self) -> None:
        sys.path.insert(0, str(REPO_ROOT / "scripts"))
        import check_updates  # type: ignore

        annotated = "a" * 40
        tag_object = "b" * 40
        lightweight = "c" * 40
        branch = "d" * 40
        ambiguous_a = "abcdef0" + "1" * 33
        ambiguous_b = "abcdef0" + "2" * 33

        def fake_git(args: list[str], timeout: int = 25) -> tuple[int, str, str]:
            if args[0] != "ls-remote":
                return 2, "", "unexpected command"
            if len(args) == 2:
                if args[1].endswith("offline-short.git"):
                    return 128, "", "Could not resolve host"
                if args[1].endswith("ambiguous.git"):
                    return 0, f"{ambiguous_a}\trefs/heads/one\n{ambiguous_b}\trefs/heads/two\n", ""
                return 0, f"{branch}\trefs/heads/main\n", ""
            ref_specs = args[2:]
            if "refs/heads/offline" in ref_specs:
                return 128, "", "Could not resolve host"
            if "refs/heads/missing" in ref_specs:
                return 0, f"{branch}\trefs/heads/main\n", ""
            if "refs/heads/release/7.1" in ref_specs:
                return 0, f"{branch}\trefs/heads/release/7.1\n", ""
            if "refs/tags/light" in ref_specs:
                return 0, f"{lightweight}\trefs/tags/light\n", ""
            peeled = next((ref for ref in ref_specs if ref.endswith("^{}")), None)
            if peeled:
                ref_name = peeled[:-3]
                return 0, f"{tag_object}\t{ref_name}\n{annotated}\t{ref_name}^{{}}\n", ""
            return 0, "", ""

        with mock.patch.object(check_updates, "run_git", side_effect=fake_git):
            self.assertEqual(check_updates.query_remote("pkg", "https://example.test/repo.git", "v1").full_sha, annotated)
            self.assertEqual(check_updates.query_remote("pkg", "https://example.test/repo.git", "light").full_sha, lightweight)
            self.assertEqual(check_updates.query_remote("pkg", "https://example.test/repo.git", "release/7.1").full_sha, branch)
            missing = check_updates.query_remote("pkg", "https://example.test/repo.git", "missing")
            self.assertEqual(missing.status, "MISSING_REF")
            unreachable = check_updates.query_remote("pkg", "https://example.test/repo.git", "offline")
            self.assertEqual(unreachable.status, "UNREACHABLE")
            self.assertIn("Could not resolve host", unreachable.error)
            short_commit = check_updates.query_remote("pkg", "https://example.test/repo.git", branch[:12])
            self.assertEqual(short_commit.full_sha, branch)
            historical_prefix = "e123456789abc"
            historical = check_updates.query_remote("pkg", "https://example.test/repo.git", historical_prefix)
            self.assertEqual(historical.status, "OK")
            self.assertEqual(historical.sha, historical_prefix[:12])
            self.assertEqual(historical.full_sha, "")
            strict_missing = check_updates.query_remote(
                "ffmpeg", "https://example.test/repo.git", historical_prefix, strict_prefix=True
            )
            self.assertEqual(strict_missing.status, "MISSING_REF")
            self.assertEqual(strict_missing.full_sha, "")
            ambiguous = check_updates.query_remote("pkg", "https://example.test/ambiguous.git", "abcdef0")
            self.assertEqual(ambiguous.status, "AMBIGUOUS_REF")
            self.assertEqual(ambiguous.full_sha, "")
            unreachable_short = check_updates.query_remote("pkg", "https://example.test/offline-short.git", "e123456")
            self.assertEqual(unreachable_short.status, "UNREACHABLE")
            self.assertEqual(check_updates.query_remote("pkg", "unused", annotated).full_sha, annotated)

        timeout = subprocess.TimeoutExpired("git ls-remote", 25, output=b"partial", stderr=b"deadline")
        with mock.patch.object(check_updates.subprocess, "run", side_effect=timeout):
            rc, stdout, stderr = check_updates.run_git(["ls-remote", "https://example.test/repo.git"])
        self.assertEqual(rc, 124)
        self.assertEqual(stdout, "partial")
        self.assertEqual(stderr, "deadline")

        with mock.patch.object(check_updates.subprocess, "run", side_effect=OSError("git missing")):
            rc, stdout, stderr = check_updates.run_git(["ls-remote", "https://example.test/repo.git"])
        self.assertEqual((rc, stdout), (124, ""))
        self.assertIn("git missing", stderr)

    def test_check_updates_package_dependency_closure_and_local_snapshot(self) -> None:
        sys.path.insert(0, str(REPO_ROOT / "scripts"))
        import check_updates  # type: ignore

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pkg_dir = root / "recipe" / "packages"
            pkg_dir.mkdir(parents=True)
            recipes = {
                "ffmpeg.cmake": """ExternalProject_Add(ffmpeg
    DEPENDS
        zlib
        tls-stack
    GIT_REPOSITORY https://example.test/ffmpeg.git
    GIT_TAG master
)
""",
                "mpv.cmake": """ExternalProject_Add(mpv
    DEPENDS ffmpeg image-stack
    GIT_REPOSITORY https://example.test/mpv.git
    GIT_TAG master
)
""",
                "zlib.cmake": """ExternalProject_Add(zlib
    DEPENDS codec-lib
    URL https://example.test/zlib.tar.xz
)
""",
                "tls-stack.cmake": """ExternalProject_Add(tls-stack
    DEPENDS mbedtls
    URL https://example.test/tls-stack.tar.xz
)
""",
                "image-stack.cmake": """ExternalProject_Add(image-stack
    DEPENDS libpng
    URL https://example.test/image-stack.tar.xz
)
""",
                "codec-lib.cmake": """ExternalProject_Add(codec-lib
    GIT_REPOSITORY https://example.test/codec-lib.git
    GIT_RESET 8a1b2c3
    GIT_TAG v1.2.3
)
""",
                "mbedtls.cmake": """ExternalProject_Add(mbedtls
    GIT_REPOSITORY https://example.test/mbedtls.git
    GIT_RESET ${MBEDTLS_COMMIT}
    GIT_TAG v3.6.2
)
""",
                "libpng.cmake": """ExternalProject_Add(libpng
    GIT_REPOSITORY https://example.test/libpng.git
    GIT_TAG v1.6.44
)
""",
                "opus-tools.cmake": """ExternalProject_Add(opus-tools
    GIT_REPOSITORY https://example.test/opus-tools.git
    GIT_TAG master
)
""",
            }
            for name, body in recipes.items():
                (pkg_dir / name).write_text(body, encoding="utf-8")

            pkgs = check_updates.parse_packages(pkg_dir)
            self.assertEqual(
                set(pkgs),
                {"ffmpeg", "mpv", "codec-lib", "mbedtls", "libpng"},
                "Only Git recipes in the mpv/FFmpeg transitive dependency closure should remain",
            )
            self.assertEqual(pkgs["codec-lib"][1], "8a1b2c3", "Static GIT_RESET must take priority over GIT_TAG")
            self.assertEqual(pkgs["mbedtls"][1], "v3.6.2", "Dynamic GIT_RESET should fall back to static GIT_TAG")

            minimal_dir = root / "minimal"
            minimal_dir.mkdir()
            for name in ("ffmpeg", "mpv", "optional"):
                (minimal_dir / f"{name}.cmake").write_text(
                    f"ExternalProject_Add({name}\n    GIT_REPOSITORY https://example.test/{name}.git\n)\n",
                    encoding="utf-8",
                )
            self.assertEqual(set(check_updates.parse_packages(minimal_dir)), {"ffmpeg", "mpv", "optional"})

            src_dir = root / "src"
            local_pkg = src_dir / "codec-lib"
            local_pkg.mkdir(parents=True)
            subprocess.run(["git", "-C", str(local_pkg), "init"], check=True, stdout=subprocess.PIPE)
            subprocess.run(["git", "-C", str(local_pkg), "config", "user.name", "test"], check=True)
            subprocess.run(["git", "-C", str(local_pkg), "config", "user.email", "test@local"], check=True)
            (local_pkg / "source.c").write_text("int codec_lib;\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(local_pkg), "add", "-A"], check=True, stdout=subprocess.PIPE)
            subprocess.run(["git", "-C", str(local_pkg), "commit", "-m", "built source"], check=True, stdout=subprocess.PIPE)
            local_sha = subprocess.run(
                ["git", "-C", str(local_pkg), "rev-parse", "HEAD"], check=True, capture_output=True, text=True
            ).stdout.strip()
            queried: list[str] = []

            def fake_query(name: str, _url: str, ref: str, *, strict_prefix: bool = False) -> check_updates.RemoteQueryResult:
                queried.append(name)
                full = "a" * 40
                return check_updates.RemoteQueryResult(name, ref, "OK", full[:12], full, "")

            output = root / "snapshot.json"
            with mock.patch.object(check_updates, "query_remote", side_effect=fake_query):
                result = check_updates.save_snapshot(
                    root / "recipe", src_dir, output, recipe_commit="b" * 40
                )
            self.assertEqual(result, 0)
            self.assertNotIn("codec-lib", queried, "save_snapshot should use local transitive Git checkouts")
            saved = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual(saved["revisions"]["codec-lib"], local_sha[:12])

            def ambiguous_query(
                name: str, url: str, ref: str, *, strict_prefix: bool = False
            ) -> check_updates.RemoteQueryResult:
                if name == "ffmpeg":
                    return check_updates.RemoteQueryResult(
                        name, ref, "AMBIGUOUS_REF", "AMBIGUOUS_REF", "", "ambiguous test prefix"
                    )
                sha = "a" * 40
                return check_updates.RemoteQueryResult(name, ref, "OK", sha[:12], sha, "")

            with mock.patch.object(check_updates, "query_remote", side_effect=ambiguous_query):
                incomplete_rc = check_updates.save_snapshot(
                    root / "recipe", src_dir, output, recipe_commit="b" * 40, prev_revisions=output
                )
            incomplete = json.loads(output.read_text(encoding="utf-8"))
            self.assertNotEqual(incomplete_rc, 0)
            self.assertFalse(incomplete["verification_complete"])
            self.assertEqual(incomplete["ambiguous_ref_packages"], ["ffmpeg"])

    def test_prepatch_snapshot_and_cross_arch_release(self) -> None:
        sys.path.insert(0, str(REPO_ROOT / "scripts"))
        import check_updates as updates
        import release_revisions

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            packages = root / "recipe/packages"
            packages.mkdir(parents=True)
            (packages / "ffmpeg.cmake").write_text("""
set(codec_choice "codec-10bit")
set(codec_choice "codec-8+10+12bit")
ExternalProject_Add(ffmpeg
    DEPENDS ${codec_choice}
    GIT_REPOSITORY https://example.test/ffmpeg.git
)
ExternalProject_Add(codec-10bit
    DEPENDS x265 optional
)
ExternalProject_Add(codec-8+10+12bit
    DEPENDS x265
)
ExternalProject_Add(optional
    GIT_REPOSITORY https://example.test/optional.git
)
""", encoding="utf-8")
            (packages / "x265.cmake").write_text("""
ExternalProject_Add(x265
    GIT_REPOSITORY https://example.test/x265.git
    PATCH_COMMAND safe_git_patch.sh
)
""", encoding="utf-8")
            self.assertEqual(set(updates.parse_packages(packages)), {"x265", "ffmpeg"})
            src = root / "src"
            checkout = src / "x265"
            checkout.mkdir(parents=True)
            stamp = root / "build/packages/x265-prefix/src/x265-stamp/HEAD"
            stamp.parent.mkdir(parents=True)

            def git(*args: str) -> str:
                env = dict(os.environ, GIT_AUTHOR_NAME="Fixture", GIT_AUTHOR_EMAIL="test@example.test",
                           GIT_COMMITTER_NAME="Fixture", GIT_COMMITTER_EMAIL="test@example.test")
                return subprocess.check_output(["git", "-c", "core.autocrlf=false", *args],
                                               cwd=checkout, env=env, text=True).strip()

            git("init", "--quiet", "--object-format=sha1")
            source = checkout / "file.bin"
            source.write_bytes(b"\0base")
            git("add", "file.bin")
            git("commit", "-qm", "base")
            base = git("rev-parse", "HEAD")
            stamp.write_text(base, encoding="ascii")
            opts = dict(builder="a" * 64, recipe="b" * 40, ffmpeg="c" * 40, digest="sha256:" + "d" * 64)
            paths = {arch: root / f"build-{arch}" / "revisions.json" for arch in ("x86-64", "x86-64-v3")}
            remote = updates.RemoteQueryResult("ffmpeg", "master", "OK", "c" * 12, opts["ffmpeg"])

            def snapshot(arch: str, content: bytes) -> None:
                source.write_bytes(content)
                git("add", "file.bin")
                # Different local commit IDs with the same parent and optional identical content.
                head = git("commit-tree", git("write-tree"), "-p", base, "-m", arch)
                git("update-ref", "HEAD", head)
                with mock.patch.object(updates, "_query_remote_batch", return_value=[remote]):
                    rc = updates.save_snapshot(
                        packages.parent, src, paths[arch], repo_sha=opts["builder"], recipe_commit=opts["recipe"],
                        toolchain_digest=opts["digest"], ffmpeg_ref="master", build_dir=root / "build",
                    )
                self.assertEqual(rc, 0)
                data = json.loads(paths[arch].read_text(encoding="utf-8"))
                self.assertEqual(data["upstream_commits"]["x265"], base)
                self.assertEqual(data["patched_heads"]["x265"], head)

            for arch in paths:
                snapshot(arch, b"\0patch\xff")
            merged = release_revisions.merge_revisions(paths, **opts)
            self.assertEqual(merged["revisions"]["x265"], base[:12])
            self.assertEqual(len({h["x265"] for h in merged["patched_heads_by_arch"].values()}), 2)
            previous = root / "previous.json"
            for arch, path in paths.items():
                for pkg in ("ffmpeg", "mpv"):
                    archive = path.parent / f"{pkg}-gpl-win64-clang-{arch}-cfg-test.zip"
                    with zipfile.ZipFile(archive, "w") as zf:
                        zf.writestr(f"{pkg}/revisions.json", path.read_bytes())
            (root / "pgo-x86-64").mkdir()
            (root / "pgo-x86-64/revisions.json").write_text("{}", encoding="utf-8")
            subprocess.run([sys.executable, release_revisions.__file__, "--dist", str(root),
                            "--matrix", json.dumps(list(paths)), "--out", str(previous),
                            "--builder", opts["builder"], "--recipe", opts["recipe"],
                            "--ffmpeg", opts["ffmpeg"], "--digest", opts["digest"]], check=True)
            self.assertEqual(json.loads(previous.read_text(encoding="utf-8")), merged)
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr("mpv/revisions.json", "{}")
            with self.assertRaisesRegex(ValueError, "Bundled revisions.json mismatch"):
                release_revisions.check_archives(paths)
            release_revisions.check_archives({"x86-64": paths["x86-64"]})
            result = root / "result.json"
            for sha, expected in ((base, []), ("f" * 40, ["x265"])):
                upstream = updates.RemoteQueryResult("x265", "HEAD", "OK", sha[:12], sha)
                with mock.patch.object(updates, "query_all_upstream", return_value=([remote, upstream], {})), \
                        mock.patch.object(updates, "git_out", return_value=opts["recipe"]):
                    self.assertEqual(updates.ci_check(packages.parent, previous, opts["builder"], result,
                                                     "master", opts["digest"]), 0)
                decision = json.loads(result.read_text(encoding="utf-8"))
                self.assertEqual(decision["changed_packages"], expected)
                self.assertEqual(decision["should_build"], bool(expected))

            snapshot("x86-64", b"\0patch\xfe")
            with self.assertRaisesRegex(ValueError, "committed_patch_sha256"):
                release_revisions.merge_revisions(paths, **opts)
            for key, value in (("verification_complete", False), ("repo_sha", "b" * 64), ("upstream_commits", {})):
                data = json.loads(paths["x86-64-v3"].read_text(encoding="utf-8"))
                data[key] = value
                paths["x86-64"].write_text(json.dumps(data), encoding="utf-8")
                with self.assertRaises(ValueError):
                    release_revisions.merge_revisions({"x86-64": paths["x86-64"]}, **opts)
            for invalid, error in (("bad", "invalid"), ("1" * 40, "not an ancestor"), ("", "missing")):
                if invalid:
                    stamp.write_text(invalid, encoding="ascii")
                else:
                    stamp.unlink()
                with self.assertRaisesRegex(ValueError, error):
                    snapshot("x86-64", b"\0patch")

    def test_pgo_descriptor_checks_pass_zero_and_records_upstream(self) -> None:
        build = (REPO_ROOT / "scripts/build-ci.sh").read_text(encoding="utf-8")
        code = build.split("<<'WRITE_PGO_DESC'\n", 1)[1].split("\nWRITE_PGO_DESC", 1)[0]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            prof = root / "pgo-clang23-x86-64.profdata"
            prof.write_bytes(b"fixture")
            desc = root / "pgo-arch-x86-64.json"
            snapshot = root / "revisions.json"
            packages = ("x265", "ffmpeg", "mpv", "vmaf", "libplacebo")
            base = {name: str(i) * 40 for i, name in enumerate(packages)}
            heads = {**base, "x265": "a" * 40}
            for name in packages:
                (root / name / ".git").mkdir(parents=True)
            snapshot.write_text(json.dumps({"upstream_commits": base, "patched_heads": {"x265": heads["x265"]}}),
                                encoding="utf-8")
            args = ["-", str(prof), str(desc), "x86-64", "23", "23.1.8", "", "sha256:" + "d" * 64, "b" * 40,
                    "2026-12-16T12:00:00Z", "0", tmp, tmp, str(snapshot)]

            def rev_parse(argv: list[str], **_kwargs: Any) -> subprocess.CompletedProcess[str]:
                return subprocess.CompletedProcess(argv, 0, heads[Path(argv[2]).name], "")

            with mock.patch.object(sys, "argv", args), mock.patch.object(subprocess, "run", side_effect=rev_parse):
                exec(code, {})
                self.assertEqual(json.loads(desc.read_text(encoding="utf-8"))["upstream_commits"]["x265"], base["x265"])
                heads["mpv"] = "e" * 40
                with self.assertRaisesRegex(SystemExit, "mpv changed after Pass 0"):
                    exec(code, {})

    def test_check_updates_ci_check(self) -> None:
        sys.path.insert(0, str(REPO_ROOT / "scripts"))
        import check_updates  # type: ignore

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            recipe = root / "recipe"
            (recipe / "toolchain" / "llvm").mkdir(parents=True, exist_ok=True)
            (recipe / "toolchain" / "llvm" / "llvm.cmake").write_text('set(clang_version "23")\n', encoding="utf-8")
            (recipe / "packages").mkdir(parents=True, exist_ok=True)
            (recipe / "packages" / "ffmpeg.cmake").write_text(
                "ExternalProject_Add(ffmpeg\n    GIT_REPOSITORY https://git.ffmpeg.org/ffmpeg.git\n    SOURCE_DIR ${SOURCE_LOCATION}\n)\n",
                encoding="utf-8",
            )
            (recipe / "packages" / "mpv.cmake").write_text(
                "ExternalProject_Add(mpv\n    GIT_REPOSITORY https://github.com/mpv-player/mpv.git\n    SOURCE_DIR ${SOURCE_LOCATION}\n)\n",
                encoding="utf-8",
            )
            subprocess.run(["git", "-C", str(recipe), "init"], check=True, stdout=subprocess.PIPE)
            subprocess.run(["git", "-C", str(recipe), "config", "user.name", "test"], check=True)
            subprocess.run(["git", "-C", str(recipe), "config", "user.email", "test@local"], check=True)
            subprocess.run(["git", "-C", str(recipe), "add", "-A"], check=True)
            subprocess.run(["git", "-C", str(recipe), "commit", "-m", "init"], check=True, stdout=subprocess.PIPE)
            init_full_sha = subprocess.run(
                ["git", "-C", str(recipe), "rev-parse", "HEAD"],
                check=True, capture_output=True, text=True,
            ).stdout.strip()
            init_sha = init_full_sha[:12]

            src_dir = root / "src"
            local_ffmpeg = src_dir / "ffmpeg"
            local_ffmpeg.mkdir(parents=True, exist_ok=True)
            subprocess.run(["git", "-C", str(local_ffmpeg), "init"], check=True, stdout=subprocess.PIPE)
            subprocess.run(["git", "-C", str(local_ffmpeg), "config", "user.name", "test"], check=True)
            subprocess.run(["git", "-C", str(local_ffmpeg), "config", "user.email", "test@local"], check=True)
            (local_ffmpeg / "source.c").write_text("int ffmpeg_source;\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(local_ffmpeg), "add", "-A"], check=True, stdout=subprocess.PIPE)
            subprocess.run(["git", "-C", str(local_ffmpeg), "commit", "-m", "built source"], check=True, stdout=subprocess.PIPE)
            local_ffmpeg_sha = subprocess.run(
                ["git", "-C", str(local_ffmpeg), "rev-parse", "HEAD"],
                check=True, capture_output=True, text=True,
            ).stdout.strip()

            mock_shas = {
                "ffmpeg": local_ffmpeg_sha,
                "mpv": "222222222222" + "0" * 28,
                "mpv-winbuild-cmake": "333333333333" + "0" * 28,
            }
            orig_query = check_updates.query_remote
            try:
                queried_during_save: list[str] = []
                def fake_query(n: str, _u: str, r: str, *, strict_prefix: bool = False) -> check_updates.RemoteQueryResult:
                    queried_during_save.append(n)
                    fsha = mock_shas[n]
                    return check_updates.RemoteQueryResult(n, r, "OK", fsha[:12], fsha, "")

                check_updates.query_remote = fake_query
                prev_json = root / "prev.json"
                check_updates.save_snapshot(
                    recipe,
                    src_dir,
                    prev_json,
                    repo_sha="sha111",
                    repo_url="https://github.com/tsai82118/ffmpeg-mpv-clang23-build",
                    ffmpeg_ref="master",
                    recipe_commit=init_full_sha,
                    toolchain_digest="sha256:" + "a" * 64,
                )
                self.assertNotIn("ffmpeg", queried_during_save, "save_snapshot should use the local checkout commit")
                saved = json.loads(prev_json.read_text(encoding="utf-8"))
                self.assertEqual(saved["repo_url"], "https://github.com/tsai82118/ffmpeg-mpv-clang23-build")
                self.assertEqual(
                    saved["repo_commit_url"],
                    "https://github.com/tsai82118/ffmpeg-mpv-clang23-build/tree/sha111",
                )
                self.assertEqual(saved["ffmpeg_ref"], "master")
                self.assertEqual(saved["ffmpeg_commit"], mock_shas["ffmpeg"])
                self.assertEqual(saved["recipe_commit"], init_full_sha)
                self.assertEqual(saved["toolchain_digest"], "sha256:" + "a" * 64)
                self.assertTrue(saved["verification_complete"])

                out1 = root / "out1.json"
                rc1 = check_updates.ci_check(recipe, prev_json, "sha111", out1)
                self.assertEqual(rc1, 0)
                first_check = json.loads(out1.read_text(encoding="utf-8"))
                self.assertFalse(first_check["should_build"])
                self.assertEqual(first_check["recipe_commit"], init_full_sha)

                out2 = root / "out2.json"
                rc2 = check_updates.ci_check(recipe, prev_json, "sha222", out2)
                self.assertEqual(rc2, 0)
                self.assertTrue(json.loads(out2.read_text(encoding="utf-8"))["should_build"])

                mock_shas["ffmpeg"] = "999999999999" + "0" * 28
                out3 = root / "out3.json"
                rc3 = check_updates.ci_check(recipe, prev_json, "sha111", out3)
                self.assertEqual(rc3, 0)
                d3 = json.loads(out3.read_text(encoding="utf-8"))
                self.assertTrue(d3["should_build"])
                self.assertEqual(d3["changed_packages"], ["ffmpeg"])

                snapshot_bytes = prev_json.read_bytes()
                for status in ("UNREACHABLE", "MISSING_REF", "AMBIGUOUS_REF"):
                    def failed_query(
                        n: str, _u: str, r: str, *, strict_prefix: bool = False, failure: str = status
                    ) -> check_updates.RemoteQueryResult:
                        if n == "ffmpeg":
                            return check_updates.RemoteQueryResult(n, r, failure, failure, "", "offline test")
                        sha = mock_shas[n]
                        return check_updates.RemoteQueryResult(n, r, "OK", sha[:12], sha, "")

                    check_updates.query_remote = failed_query
                    failed_out = root / f"{status.lower()}.json"
                    failed_rc = check_updates.ci_check(recipe, prev_json, "sha111", failed_out)
                    failed_data = json.loads(failed_out.read_text(encoding="utf-8"))
                    self.assertNotEqual(failed_rc, 0)
                    self.assertFalse(failed_data["verification_complete"])
                    self.assertFalse(failed_data["should_build"])
                    self.assertEqual(failed_data["ffmpeg_ref"], "master")
                    self.assertEqual(failed_data["recipe_commit"], init_full_sha)
                    key = {
                        "UNREACHABLE": "unreachable_packages",
                        "MISSING_REF": "missing_ref_packages",
                        "AMBIGUOUS_REF": "ambiguous_ref_packages",
                    }[status]
                    self.assertEqual(failed_data[key], ["ffmpeg"])
                    self.assertEqual(prev_json.read_bytes(), snapshot_bytes, "Incomplete check overwrote previous snapshot")

                def invalid_ffmpeg_query(
                    n: str, _u: str, r: str, *, strict_prefix: bool = False
                ) -> check_updates.RemoteQueryResult:
                    if n == "ffmpeg":
                        return check_updates.RemoteQueryResult(n, r, "OK", "badsha", "badsha", "")
                    sha = mock_shas[n]
                    return check_updates.RemoteQueryResult(n, r, "OK", sha[:12], sha, "")

                check_updates.query_remote = invalid_ffmpeg_query
                invalid_out = root / "invalid-ffmpeg-commit.json"
                invalid_rc = check_updates.ci_check(recipe, prev_json, "sha111", invalid_out)
                invalid_data = json.loads(invalid_out.read_text(encoding="utf-8"))
                self.assertNotEqual(invalid_rc, 0)
                self.assertFalse(invalid_data["verification_complete"])
                self.assertEqual(invalid_data["missing_ref_packages"], ["ffmpeg"])

                check_updates.query_remote = fake_query
                release_out = root / "release-ref.json"
                release_rc = check_updates.ci_check(recipe, prev_json, "sha111", release_out, ffmpeg_ref="release/7.1")
                self.assertEqual(release_rc, 0)
                self.assertTrue(json.loads(release_out.read_text(encoding="utf-8"))["should_build"])
                check_updates.save_snapshot(
                    recipe,
                    root / "empty-src",
                    prev_json,
                    ffmpeg_ref="release/7.1",
                    recipe_commit=init_full_sha,
                )
                master_out = root / "master-ref.json"
                master_rc = check_updates.ci_check(recipe, prev_json, "sha111", master_out, ffmpeg_ref="master")
                self.assertEqual(master_rc, 0)
                master_data = json.loads(master_out.read_text(encoding="utf-8"))
                self.assertTrue(master_data["should_build"])
                self.assertIn("ffmpeg_ref changed", master_data["reason"])
            finally:
                check_updates.query_remote = orig_query

    @mock.patch.object(os, "putenv", side_effect=AssertionError("must not rewrite native Git environment"))
    @mock.patch.object(os, "unsetenv", side_effect=AssertionError("must not clear native Git environment"))
    def test_check_updates_resilience_retry_throttling_and_diagnostics(self, _unset: Any, _put: Any) -> None:
        import contextlib
        import threading
        import time

        sys.path.insert(0, str(REPO_ROOT / "scripts"))
        import check_updates  # type: ignore

        mujs_url = "https://codeberg.org/ccxvii/mujs.git"
        ok_ffmpeg = "1" * 40
        ok_mpv = "2" * 40
        ok_mujs = "a968144dcf3516635e3cb02d1849ccb4401d3668"

        # 1. run_git() env hardening & thread-local timeout without altering git argv.
        captured_calls: list[tuple[list[str], dict[str, Any]]] = []

        def fake_subprocess_run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
            captured_calls.append((cmd, kwargs))
            return subprocess.CompletedProcess(cmd, 0, f"{ok_mujs}\tHEAD\n", "")

        # Restoring os.environ wholesale on Windows can drop empty Git config values
        # from the native environment inherited by later subprocesses.
        inherited = dict(os.environ, GIT_HTTP_LOW_SPEED_TIME="60")
        with mock.patch.object(check_updates, "os", SimpleNamespace(environ=inherited)), \
                mock.patch.object(check_updates.subprocess, "run", side_effect=fake_subprocess_run):
            rc, _out, _err = check_updates.run_git(["ls-remote", mujs_url, "HEAD"], timeout=30)
        self.assertEqual(rc, 0)
        self.assertEqual(len(captured_calls), 1)
        cmd, kwargs = captured_calls[0]
        self.assertEqual(cmd, ["git", "ls-remote", mujs_url, "HEAD"])
        self.assertEqual(kwargs["timeout"], 30)
        self.assertEqual(kwargs["env"]["GIT_TERMINAL_PROMPT"], "0")
        self.assertEqual(kwargs["env"]["GIT_HTTP_LOW_SPEED_LIMIT"], "1")
        self.assertLessEqual(int(kwargs["env"]["GIT_HTTP_LOW_SPEED_TIME"]), 25)
        self.assertLess(int(kwargs["env"]["GIT_HTTP_LOW_SPEED_TIME"]), 30)

        captured_calls.clear()
        clean_env = dict(os.environ)
        clean_env.pop("GIT_HTTP_LOW_SPEED_TIME", None)
        clean_env.pop("GIT_HTTP_LOW_SPEED_LIMIT", None)
        with mock.patch.object(check_updates, "os", SimpleNamespace(environ=clean_env)), \
                mock.patch.object(check_updates.subprocess, "run", side_effect=fake_subprocess_run):
            check_updates._THREAD_STATE.git_timeout = 45
            try:
                rc, _out, _err = check_updates.run_git(["ls-remote", mujs_url, "HEAD"])
            finally:
                check_updates._THREAD_STATE.git_timeout = None
        self.assertEqual(rc, 0)
        self.assertEqual(captured_calls[0][1]["timeout"], 45)
        self.assertEqual(captured_calls[0][1]["env"]["GIT_HTTP_LOW_SPEED_LIMIT"], "1")
        self.assertEqual(captured_calls[0][1]["env"]["GIT_HTTP_LOW_SPEED_TIME"], "40")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            recipe = root / "recipe"
            (recipe / "toolchain" / "llvm").mkdir(parents=True, exist_ok=True)
            (recipe / "toolchain" / "llvm" / "llvm.cmake").write_text('set(clang_version "23")\n', encoding="utf-8")
            (recipe / "packages").mkdir(parents=True, exist_ok=True)
            (recipe / "packages" / "ffmpeg.cmake").write_text(
                "ExternalProject_Add(ffmpeg\n    GIT_REPOSITORY https://git.ffmpeg.org/ffmpeg.git\n)\n",
                encoding="utf-8",
            )
            (recipe / "packages" / "mpv.cmake").write_text(
                "ExternalProject_Add(mpv\n    DEPENDS ffmpeg mujs\n    GIT_REPOSITORY https://github.com/mpv-player/mpv.git\n)\n",
                encoding="utf-8",
            )
            (recipe / "packages" / "mujs.cmake").write_text(
                f"ExternalProject_Add(mujs\n    GIT_REPOSITORY {mujs_url}\n)\n",
                encoding="utf-8",
            )
            prev_json = root / "prev.json"
            prev_json.write_text(
                json.dumps(
                    {
                        "clang_version": "23",
                        "ffmpeg_ref": "master",
                        "revisions": {
                            "ffmpeg": ok_ffmpeg[:12],
                            "mpv": ok_mpv[:12],
                            "mujs": ok_mujs[:12],
                            "mpv-winbuild-cmake": "3" * 12,
                        },
                    }
                ),
                encoding="utf-8",
            )

            # 2. Transient UNREACHABLE on wave 1 recovers on wave 2 with progressive timeouts.
            sleeps: list[float] = []
            mujs_timeouts: list[int | None] = []
            mujs_attempts = 0
            lock = threading.Lock()

            def transient_git(args: list[str], timeout: int | None = None) -> tuple[int, str, str]:
                nonlocal mujs_attempts
                if args[:2] == ["-C", str(recipe)]:
                    return 0, "3" * 40 + "\n", ""
                url = args[1]
                eff_timeout = timeout if timeout is not None else getattr(check_updates._THREAD_STATE, "git_timeout", None)
                if url == mujs_url:
                    with lock:
                        mujs_attempts += 1
                        attempt = mujs_attempts
                        mujs_timeouts.append(eff_timeout)
                    if attempt == 1:
                        return 124, "", f"git command timed out after {eff_timeout}s"
                    return 0, f"{ok_mujs}\tHEAD\n", ""
                if "mpv-winbuild-cmake" in url:
                    return 0, f"{'3' * 40}\trefs/heads/master\n", ""
                if "ffmpeg" in url:
                    return 0, f"{ok_ffmpeg}\trefs/heads/master\n", ""
                return 0, f"{ok_mpv}\tHEAD\n", ""

            out_recovered = root / "recovered.json"
            stderr_buf = io.StringIO()
            with mock.patch.object(check_updates, "_sleep", side_effect=sleeps.append), \
                    mock.patch.object(check_updates, "run_git", side_effect=transient_git), \
                    contextlib.redirect_stderr(stderr_buf):
                rc = check_updates.ci_check(recipe, prev_json, "sha1", out_recovered)
            self.assertEqual(rc, 0, stderr_buf.getvalue())
            recovered = json.loads(out_recovered.read_text(encoding="utf-8"))
            self.assertTrue(recovered["verification_complete"])
            self.assertEqual(recovered["unreachable_packages"], [])
            self.assertEqual(recovered["error_details"], {})
            self.assertEqual(sleeps, [4.0])
            self.assertEqual(mujs_timeouts, [30, 45])
            self.assertIn("Recovered 1 upstream(s)", stderr_buf.getvalue())

            # 3. Persistent UNREACHABLE fails closed after all 4 waves with detailed diagnostics.
            sleeps.clear()
            mujs_timeouts.clear()

            def persistent_git(args: list[str], timeout: int | None = None) -> tuple[int, str, str]:
                if args[:2] == ["-C", str(recipe)]:
                    return 0, "3" * 40 + "\n", ""
                url = args[1]
                eff_timeout = timeout if timeout is not None else getattr(check_updates._THREAD_STATE, "git_timeout", None)
                if url == mujs_url:
                    with lock:
                        mujs_timeouts.append(eff_timeout)
                    return 124, "", "git command timed out on codeberg"
                if "mpv-winbuild-cmake" in url:
                    return 0, f"{'3' * 40}\trefs/heads/master\n", ""
                if "ffmpeg" in url:
                    return 0, f"{ok_ffmpeg}\trefs/heads/master\n", ""
                return 0, f"{ok_mpv}\tHEAD\n", ""

            out_failed = root / "failed.json"
            stderr_buf = io.StringIO()
            with mock.patch.object(check_updates, "_sleep", side_effect=sleeps.append), \
                    mock.patch.object(check_updates, "run_git", side_effect=persistent_git), \
                    contextlib.redirect_stderr(stderr_buf):
                rc = check_updates.ci_check(recipe, prev_json, "sha1", out_failed)
            self.assertEqual(rc, 1)
            failed = json.loads(out_failed.read_text(encoding="utf-8"))
            self.assertFalse(failed["verification_complete"])
            self.assertFalse(failed["should_build"])
            self.assertEqual(failed["unreachable_packages"], ["mujs"])
            self.assertEqual(sleeps, [4.0, 10.0, 20.0])
            self.assertEqual(mujs_timeouts, [30, 45, 60, 60])
            self.assertEqual(
                failed["error_details"]["mujs"],
                {
                    "url": mujs_url,
                    "ref": "HEAD",
                    "status": "UNREACHABLE",
                    "error": "git command timed out on codeberg",
                },
            )
            stderr_text = stderr_buf.getvalue()
            self.assertIn(mujs_url, stderr_text)
            self.assertIn("git command timed out on codeberg", stderr_text)

            # 4. Deterministic MISSING_REF / AMBIGUOUS_REF are NOT retried.
            for det_status, list_key in (
                ("MISSING_REF", "missing_ref_packages"),
                ("AMBIGUOUS_REF", "ambiguous_ref_packages"),
            ):
                sleeps.clear()
                calls: list[str] = []

                def det_query(
                    name: str,
                    _url: str,
                    ref: str,
                    *,
                    strict_prefix: bool = False,
                    _status: str = det_status,
                ) -> check_updates.RemoteQueryResult:
                    with lock:
                        calls.append(name)
                    if name == "mujs":
                        return check_updates.RemoteQueryResult(name, ref, _status, _status, "", f"det {_status}")
                    sha = ok_ffmpeg if name == "ffmpeg" else ok_mpv
                    return check_updates.RemoteQueryResult(name, ref, "OK", sha[:12], sha, "")

                out_det = root / f"{det_status.lower()}.json"
                with mock.patch.object(check_updates, "_sleep", side_effect=sleeps.append), \
                        mock.patch.object(check_updates, "query_remote", side_effect=det_query):
                    rc = check_updates.ci_check(recipe, prev_json, "sha1", out_det)
                self.assertEqual(rc, 1)
                self.assertEqual(sleeps, [])
                self.assertEqual(calls.count("mujs"), 1)
                det_data = json.loads(out_det.read_text(encoding="utf-8"))
                self.assertEqual(det_data[list_key], ["mujs"])
                self.assertEqual(det_data["error_details"]["mujs"]["status"], det_status)

            # 5. Per-host semaphore caps concurrent non-GitHub host queries.
            active_on_codeberg = 0
            peak_on_codeberg = 0
            codeberg_items = [
                (f"pkg-{i}", f"https://codeberg.org/org/repo-{i}.git", "HEAD")
                for i in range(6)
            ]

            def slow_codeberg_query(
                name: str, _url: str, ref: str, *, strict_prefix: bool = False
            ) -> check_updates.RemoteQueryResult:
                nonlocal active_on_codeberg, peak_on_codeberg
                with lock:
                    active_on_codeberg += 1
                    peak_on_codeberg = max(peak_on_codeberg, active_on_codeberg)
                try:
                    time.sleep(0.05)
                    return check_updates.RemoteQueryResult(name, ref, "OK", ok_mujs[:12], ok_mujs, "")
                finally:
                    with lock:
                        active_on_codeberg -= 1

            with mock.patch.object(check_updates, "query_remote", side_effect=slow_codeberg_query):
                batch_results = check_updates._query_remote_batch(codeberg_items, wave_timeouts=(30,), retry_delays=())
            self.assertEqual(len(batch_results), 6)
            self.assertTrue(all(r.status == "OK" for r in batch_results))
            self.assertLessEqual(peak_on_codeberg, check_updates.DEFAULT_OTHER_HOST_CONCURRENCY)

            # 6. save_snapshot() also retries transient UNREACHABLE remotes cleanly.
            sleeps.clear()
            snap_attempts = 0

            def snap_query(
                name: str, _url: str, ref: str, *, strict_prefix: bool = False
            ) -> check_updates.RemoteQueryResult:
                nonlocal snap_attempts
                if name == "mujs":
                    with lock:
                        snap_attempts += 1
                        attempt = snap_attempts
                    if attempt == 1:
                        return check_updates.RemoteQueryResult(name, ref, "UNREACHABLE", "UNREACHABLE", "", "timeout")
                    return check_updates.RemoteQueryResult(name, ref, "OK", ok_mujs[:12], ok_mujs, "")
                sha = ok_ffmpeg if name == "ffmpeg" else ok_mpv
                return check_updates.RemoteQueryResult(name, ref, "OK", sha[:12], sha, "")

            snap_out = root / "snap.json"
            with mock.patch.object(check_updates, "_sleep", side_effect=sleeps.append), \
                    mock.patch.object(check_updates, "query_remote", side_effect=snap_query):
                snap_rc = check_updates.save_snapshot(recipe, root / "no-src", snap_out, recipe_commit="3" * 40)
            self.assertEqual(snap_rc, 0)
            self.assertEqual(sleeps, [4.0])
            snap_data = json.loads(snap_out.read_text(encoding="utf-8"))
            self.assertTrue(snap_data["verification_complete"])
            self.assertEqual(snap_data["unreachable_packages"], [])
            self.assertEqual(snap_data["error_details"], {})

        # 7. build-ci.sh and daily-build.yml expose git low-speed abort and clone retries.
        build_ci = (REPO_ROOT / "scripts" / "build-ci.sh").read_text(encoding="utf-8")
        self.assertIn('export GIT_TERMINAL_PROMPT="${GIT_TERMINAL_PROMPT:-0}"', build_ci)
        self.assertIn('export GIT_HTTP_LOW_SPEED_LIMIT="${GIT_HTTP_LOW_SPEED_LIMIT:-1}"', build_ci)
        self.assertIn('export GIT_HTTP_LOW_SPEED_TIME="${GIT_HTTP_LOW_SPEED_TIME:-60}"', build_ci)

        daily_yml = (REPO_ROOT / ".github" / "workflows" / "daily-build.yml").read_text(encoding="utf-8")
        clone_marker = "- name: Clone shinchiro/mpv-winbuild-cmake (shallow)"
        clone_start = daily_yml.index(clone_marker)
        clone_section = daily_yml[clone_start:clone_start + 700]
        self.assertIn("for attempt in 1 2 3; do", clone_section)
        self.assertIn("GIT_HTTP_LOW_SPEED_TIME=", clone_section)

    def test_bundle_toolchain_licenses_and_spdx_precision(self) -> None:
        sys.path.insert(0, str(REPO_ROOT / "scripts"))
        import sync_mpv_shaders  # type: ignore

        allowed = {"MIT", "BSD-2-Clause", "LGPL-3.0-or-later"}
        for item in sync_mpv_shaders.OFFICIAL_MANIFEST:
            self.assertIn(item["License"], allowed, f"Non-exact or disallowed shader SPDX in manifest: {item}")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            tc = root / "toolchain"
            work = root / "work"
            for sub in ("clang_root_23/bin", "sysroot-x86-64-v3", "sysroot-x86-64"):
                (tc / sub).mkdir(parents=True, exist_ok=True)
            rust_doc = tc / "rustup" / ".rustup" / "toolchains" / "stable-x86_64" / "share" / "doc" / "rust"
            rust_doc.mkdir(parents=True, exist_ok=True)
            for rf in ("COPYRIGHT", "LICENSE-APACHE", "LICENSE-MIT"):
                (rust_doc / rf).write_text(f"Rust {rf}\n", encoding="utf-8")

            (work / "src" / "llvm" / "llvm").mkdir(parents=True, exist_ok=True)
            (work / "src" / "llvm" / "llvm" / "LICENSE.TXT").write_text("Apache-2.0 WITH LLVM-exception\n", encoding="utf-8")
            (work / "mingw-w64").mkdir(parents=True, exist_ok=True)
            (work / "mingw-w64" / "COPYING.MinGW-w64.txt").write_text("MinGW COPYING\n", encoding="utf-8")
            (work / "mingw-w64" / "COPYING.MinGW-w64-runtime.txt").write_text("MinGW runtime COPYING\n", encoding="utf-8")
            (work / "mingw-w64" / "DISCLAIMER").write_text("ZPL-2.1 Disclaimer\n", encoding="utf-8")
            (work / "mingw-w64" / "DISCLAIMER.PD").write_text("Public Domain Disclaimer\n", encoding="utf-8")
            (work / "cargo-c").mkdir(parents=True, exist_ok=True)
            (work / "cargo-c" / "LICENSE").write_text("MIT License (cargo-c)\n", encoding="utf-8")
            (work / "mimalloc").mkdir(parents=True, exist_ok=True)
            (work / "mimalloc" / "LICENSE").write_text("MIT License (mimalloc)\n", encoding="utf-8")

            res = subprocess.run(
                [
                    sys.executable,
                    str(REPO_ROOT / "scripts" / "bundle_toolchain_licenses.py"),
                    "--toolchain-dir", str(tc),
                    "--work-dir", str(work),
                    "--embed-into-subdirs",
                    "--strict",
                ],
                capture_output=True,
                text=True,
            )
            self.assertEqual(res.returncode, 0, res.stdout + "\n" + res.stderr)

            md = (tc / "LICENSES" / "TOOLCHAIN_LICENSES.md").read_text(encoding="utf-8")
            for needle in ("NOT relicensed under GNU GPL-3.0", "Apache-2.0 WITH LLVM-exception", "MIT OR Apache-2.0", "ZPL-2.1"):
                self.assertIn(needle, md)
            for sub in ("clang_root_23", "sysroot-x86-64-v3", "sysroot-x86-64", "rustup"):
                self.assertTrue((tc / sub / "LICENSES-toolchain" / "TOOLCHAIN_LICENSES.md").is_file(), f"Missing embedded manifest in {sub}")
                self.assertTrue((tc / sub / "LICENSES-toolchain" / "llvm-LICENSE.txt").is_file(), f"Missing embedded llvm license in {sub}")

    def test_pgo_train_workloads_and_acceptance_gate(self) -> None:
        pgo_train = load_script_module(REPO_ROOT / "scripts" / "pgo_train.py", "test_pgo_train_module")
        self.assertEqual(pgo_train.compute_step_timeout(1), 480)
        self.assertEqual(pgo_train.compute_step_timeout(2), 480)
        self.assertEqual(pgo_train.compute_step_timeout(3), 300)
        self.assertEqual(pgo_train.compute_step_timeout(4), 300)
        self.assertEqual(pgo_train.compute_step_timeout(8), 180)
        wine_path = pgo_train.posix_to_wine_path(Path("/tmp/pgo/raw"))
        self.assertTrue(wine_path.startswith("Z:"))
        self.assertIn("raw", wine_path)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cpuinfo_avx2 = root / "cpuinfo_avx2"
            cpuinfo_avx2.write_text("processor\t: 0\nflags\t\t: fpu sse4_2 avx avx2 fma\n", encoding="utf-8")
            cpuinfo_no_avx2 = root / "cpuinfo_base"
            cpuinfo_no_avx2.write_text("processor\t: 0\nflags\t\t: fpu sse4_2 avx512_dummy\n", encoding="utf-8")
            self.assertTrue(pgo_train.host_supports_avx2(cpuinfo_avx2))
            self.assertFalse(pgo_train.host_supports_avx2(cpuinfo_no_avx2))

            work = root / "work"
            work.mkdir()
            steps_vmaf = pgo_train.build_training_steps(work, has_vmaf=True)
            steps_no_vmaf = pgo_train.build_training_steps(work, has_vmaf=False)
            self.assertEqual(len(steps_vmaf), len(steps_no_vmaf) + 1)
            self.assertTrue((work / "subs.ass").is_file())
            self.assertTrue(any("libvmaf" in lbl for lbl, _, _ in steps_vmaf))
            self.assertFalse(any("libvmaf" in lbl for lbl, _, _ in steps_no_vmaf))
            joined_args = " ".join(" ".join(args) for _, _, args in steps_vmaf)
            self.assertIn("testsrc2=", joined_args)
            self.assertIn("sine=", joined_args)
            self.assertNotIn("fdk", joined_args.lower())

            bin_dir = root / "bin"
            bin_dir.mkdir()
            for exe_name in ("ffmpeg.exe", "ffprobe.exe", "mpv.exe"):
                (bin_dir / exe_name).write_bytes(b"MZ")
            raw_dir = root / "raw"
            llvm_profdata = root / "llvm-profdata"
            llvm_profdata.write_text("#!/bin/sh\n", encoding="utf-8")
            out_profdata = root / "out" / "merged.profdata"

            with mock.patch.object(pgo_train, "host_supports_avx2", return_value=False):
                rc_avx2 = pgo_train.main([
                    "--bin-dir", str(bin_dir),
                    "--raw-dir", str(raw_dir),
                    "--llvm-profdata", str(llvm_profdata),
                    "--out-profdata", str(out_profdata),
                    "--require-avx2",
                ])
                self.assertEqual(rc_avx2, 1)

            seen_cmds: list[list[str]] = []
            seen_envs: list[dict[str, str]] = []

            def make_fake_run(*, fail_x265: bool = False, fail_all: bool = False):
                def _fake_run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
                    seen_cmds.append(list(cmd))
                    if "env" in kwargs and kwargs["env"]:
                        seen_envs.append(dict(kwargs["env"]))
                    exe_str = cmd[0]
                    if exe_str.endswith("llvm-profdata"):
                        out_idx = cmd.index("-o") + 1
                        Path(cmd[out_idx]).write_bytes(b"PROFDATA-OK")
                        return subprocess.CompletedProcess(cmd, 0, "", "")
                    if "wineserver" in exe_str:
                        return subprocess.CompletedProcess(cmd, 0, "", "")
                    if fail_all:
                        return subprocess.CompletedProcess(cmd, 1, "boom", "")
                    if fail_x265 and "libx265" in cmd:
                        return subprocess.CompletedProcess(cmd, 1, "x265 failed", "")
                    (raw_dir / f"pgo-{len(seen_cmds)}.profraw").write_bytes(b"RAW")
                    return subprocess.CompletedProcess(cmd, 0, "", "")

                return _fake_run

            def fake_which(name: str) -> str | None:
                if name in ("wine64", "wineserver"):
                    return f"/usr/bin/{name}"
                return None

            with mock.patch.object(pgo_train, "host_supports_avx2", return_value=True), \
                 mock.patch.object(pgo_train.shutil, "which", side_effect=fake_which), \
                 mock.patch.object(pgo_train.subprocess, "run", side_effect=make_fake_run()):
                rc_ok = pgo_train.main([
                    "--bin-dir", str(bin_dir),
                    "--raw-dir", str(raw_dir),
                    "--llvm-profdata", str(llvm_profdata),
                    "--out-profdata", str(out_profdata),
                    "--cpus", "4",
                    "--require-avx2",
                ])
            self.assertEqual(rc_ok, 0)
            self.assertEqual(out_profdata.read_bytes(), b"PROFDATA-OK")
            self.assertTrue(any("wineserver" in cmd[0] and "-k" in cmd for cmd in seen_cmds))
            merge_cmd = next(cmd for cmd in seen_cmds if cmd[0].endswith("llvm-profdata"))
            self.assertEqual(merge_cmd[1:4], ["merge", "-sparse", "-o"])
            wine_env = next(e for e in seen_envs if "WINEDLLOVERRIDES" in e)
            self.assertEqual(wine_env["WINEDLLOVERRIDES"], "mscoree,mshtml=;winemenubuilder.exe=d")
            self.assertEqual(wine_env["SDL_VIDEODRIVER"], "dummy")
            self.assertEqual(wine_env["SDL_AUDIODRIVER"], "dummy")

            seen_cmds.clear()
            out_fail = root / "out" / "fail.profdata"
            with mock.patch.object(pgo_train.shutil, "which", side_effect=fake_which), \
                 mock.patch.object(pgo_train.subprocess, "run", side_effect=make_fake_run(fail_x265=True)):
                rc_missing_core = pgo_train.main([
                    "--bin-dir", str(bin_dir),
                    "--raw-dir", str(raw_dir),
                    "--llvm-profdata", str(llvm_profdata),
                    "--out-profdata", str(out_fail),
                    "--cpus", "4",
                ])
            self.assertEqual(rc_missing_core, 1, "Failing core x265 workload must fail acceptance gate")
            self.assertFalse(out_fail.exists())
            self.assertTrue(any("wineserver" in cmd[0] and "-k" in cmd for cmd in seen_cmds))

            seen_cmds.clear()
            with mock.patch.object(pgo_train.shutil, "which", side_effect=fake_which), \
                 mock.patch.object(pgo_train.subprocess, "run", side_effect=make_fake_run(fail_all=True)):
                rc_low_pass = pgo_train.main([
                    "--bin-dir", str(bin_dir),
                    "--raw-dir", str(raw_dir),
                    "--llvm-profdata", str(llvm_profdata),
                    "--out-profdata", str(out_fail),
                    "--cpus", "4",
                ])
            self.assertEqual(rc_low_pass, 1)
            self.assertTrue(any("wineserver" in cmd[0] and "-k" in cmd for cmd in seen_cmds))

    def test_pgo_release_decide_assemble_and_verify(self) -> None:
        sys.path.insert(0, str(REPO_ROOT / "scripts"))
        pgo_rel = load_script_module(REPO_ROOT / "scripts" / "pgo_release.py", "test_pgo_release_module")
        digest_a = "sha256:" + "a" * 64
        digest_b = "sha256:" + "b" * 64
        recipe_sha = "1" * 40
        builder_sha = "2" * 40
        commits = {
            "mpv_winbuild_cmake": recipe_sha,
            "ffmpeg": "3" * 40,
            "mpv": "4" * 40,
            "x265": "5" * 40,
            "vmaf": "6" * 40,
            "libplacebo": "7" * 40,
        }

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            prev_meta = root / "prev" / "pgo-metadata.json"
            missing_dec = pgo_rel.decide_pgo(
                mode="auto",
                prev_metadata=prev_meta,
                clang_version="23",
                toolchain_digest=digest_a,
                now_utc="2026-12-16T12:00:00Z",
            )
            self.assertTrue(missing_dec["should_pgo"])

            self.assertFalse(
                pgo_rel.decide_pgo(
                    mode="skip",
                    prev_metadata=prev_meta,
                    clang_version="23",
                    toolchain_digest=digest_a,
                )["should_pgo"]
            )
            self.assertTrue(
                pgo_rel.decide_pgo(
                    mode="always",
                    prev_metadata=prev_meta,
                    clang_version="23",
                    toolchain_digest=digest_a,
                )["should_pgo"]
            )

            prev_meta.parent.mkdir(parents=True)
            base_prev = {
                "schema_version": 1,
                "repository": "tsai82118/ffmpeg-mpv-clang23-build",
                "built_utc": "2026-12-10T00:00:00Z",
                "clang_version": "23",
                "toolchain_digest": digest_a,
                "fp_contract_mode": "on",
                "cfg_enabled": True,
                "license": "gplv3-synthetic-lavfi",
                "archives": {
                    "pgo-clang23-x86-64-v3.profdata": {"sha256": "c" * 64, "size_bytes": 100},
                    "pgo-clang23-x86-64.profdata": {"sha256": "d" * 64, "size_bytes": 100},
                },
            }
            prev_meta.write_text(json.dumps(base_prev), encoding="utf-8")

            fresh = pgo_rel.decide_pgo(
                mode="auto",
                prev_metadata=prev_meta,
                clang_version="23",
                toolchain_digest=digest_a,
                max_age_days=7,
                expected_archs=["x86-64-v3", "x86-64"],
                now_utc="2026-12-16T12:00:00Z",
            )
            self.assertFalse(fresh["should_pgo"], fresh)
            self.assertAlmostEqual(fresh["age_days"], 6.5)

            stale = pgo_rel.decide_pgo(
                mode="auto",
                prev_metadata=prev_meta,
                clang_version="23",
                toolchain_digest=digest_a,
                max_age_days=7,
                expected_archs=["x86-64-v3", "x86-64"],
                now_utc="2026-12-17T02:24:00Z",
            )
            self.assertTrue(stale["should_pgo"])

            self.assertTrue(
                pgo_rel.decide_pgo(
                    mode="auto",
                    prev_metadata=prev_meta,
                    clang_version="23",
                    toolchain_digest=digest_b,
                    now_utc="2026-12-16T12:00:00Z",
                )["should_pgo"]
            )
            self.assertTrue(
                pgo_rel.decide_pgo(
                    mode="auto",
                    prev_metadata=prev_meta,
                    clang_version="24",
                    toolchain_digest=digest_a,
                    now_utc="2026-12-16T12:00:00Z",
                )["should_pgo"]
            )

            partial_prev = {**base_prev, "archives": {"pgo-clang23-x86-64-v3.profdata": {"sha256": "c" * 64, "size_bytes": 100}}}
            prev_meta.write_text(json.dumps(partial_prev), encoding="utf-8")
            self.assertTrue(
                pgo_rel.decide_pgo(
                    mode="auto",
                    prev_metadata=prev_meta,
                    clang_version="23",
                    toolchain_digest=digest_a,
                    expected_archs=["x86-64-v3", "x86-64"],
                    now_utc="2026-12-16T12:00:00Z",
                )["should_pgo"]
            )

            empty_in = root / "empty-in"
            empty_in.mkdir()
            (empty_in / "pgo-status-x86-64.json").write_text('{"arch":"x86-64","status":"failed","reason":"ninja dry-run verification failed"}\n', encoding="utf-8")
            empty_result_json = root / "empty-result.json"
            empty_rc = pgo_rel.main([
                "assemble",
                "--in-dir", str(empty_in),
                "--out-dir", str(root / "empty-out"),
                "--repository", "tsai82118/ffmpeg-mpv-clang23-build",
                "--clang-version", "23",
                "--toolchain-digest", digest_a,
                "--recipe-commit", recipe_sha,
                "--builder-commit", builder_sha,
                "--date-tag", "20261216",
                "--built-utc", "2026-12-16T12:00:00Z",
                "--result-json", str(empty_result_json),
            ])
            self.assertEqual(empty_rc, 3)
            self.assertEqual(json.loads(empty_result_json.read_text(encoding="utf-8"))["count"], 0)

            in_dir = root / "pgo-dist"
            out_dir = root / "pgo-out"

            def write_arch_artifact(arch: str, payload: bytes, *, override: dict[str, Any] | None = None) -> Path:
                adir = in_dir / f"pgo-{arch}"
                adir.mkdir(parents=True, exist_ok=True)
                fname = f"pgo-clang23-{arch}.profdata"
                prof = adir / fname
                prof.write_bytes(payload)
                desc: dict[str, Any] = {
                    "arch": arch,
                    "filename": fname,
                    "sha256": hashlib.sha256(payload).hexdigest(),
                    "size_bytes": len(payload),
                    "clang_version": "23",
                    "clang_full_version": "23.1.8",
                    "llvm_commit": "0" * 40,
                    "toolchain_digest": digest_a,
                    "fp_contract_mode": "on",
                    "cfg_enabled": True,
                    "license": "gplv3-synthetic-lavfi",
                    "hot_targets": ["x265", "vmaf", "libplacebo", "ffmpeg", "mpv"],
                    "built_utc": "2026-12-16T11:55:00Z",
                    "upstream_commits": dict(commits),
                }
                if override:
                    desc.update(override)
                (adir / f"pgo-arch-{arch}.json").write_text(json.dumps(desc), encoding="utf-8")
                return adir

            v3_dir = write_arch_artifact("x86-64-v3", b"PROF-V3")
            x64_dir = write_arch_artifact("x86-64", b"PROF-X64")

            def write_snapshots(builder: str) -> None:
                upstream = {("mpv-winbuild-cmake" if k == "mpv_winbuild_cmake" else k): v for k, v in commits.items()}
                for directory in (v3_dir, x64_dir):
                    (directory / "revisions.json").write_text(json.dumps({
                        "saved_utc": "2026-12-16T11:00:00Z", "repo_sha": builder,
                        "recipe_commit": recipe_sha, "ffmpeg_commit": commits["ffmpeg"],
                        "verification_complete": True, "toolchain_digest": digest_a,
                        "upstream_commits": upstream, "revisions": {k: v[:12] for k, v in upstream.items()},
                    }), encoding="utf-8")

            write_snapshots(builder_sha)

            def assemble(source: Path) -> tuple[int, dict[str, Any]]:
                return pgo_rel.assemble_pgo_release(
                    in_dir=source, out_dir=out_dir, repository="tsai82118/ffmpeg-mpv-clang23-build",
                    clang_version="23", toolchain_digest=digest_a, recipe_commit=recipe_sha,
                    builder_commit=builder_sha, date_tag="20261216", built_utc="2026-12-16T12:00:00Z",
                )

            out_dir.mkdir()
            sentinel = out_dir / "pgo-metadata.json"
            sentinel.write_bytes(b"previous")
            for source, missing in ((v3_dir, "x86-64"), (x64_dir, "x86-64-v3")):
                rc, partial = assemble(source)
                self.assertEqual((rc, partial["missing"], partial["files"]), (3, [missing], []))
            failure = x64_dir / "pgo-status-x86-64.json"
            failure.write_text('{"reason":"training failed"}', encoding="utf-8")
            rc, partial = assemble(in_dir)
            self.assertEqual((rc, partial["failure_reports"]), (3, [failure.name]))
            failure.unlink()
            for directory in (v3_dir, x64_dir):
                path = directory / "revisions.json"
                snap = json.loads(path.read_text(encoding="utf-8"))
                snap["upstream_commits"]["mpv"] = "e" * 40
                snap["revisions"]["mpv"] = "e" * 12
                path.write_text(json.dumps(snap), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "differs from Pass 0"):
                assemble(in_dir)
            self.assertEqual(sentinel.read_bytes(), b"previous")
            write_snapshots(builder_sha)
            res_json = root / "assemble-ok.json"
            ok_rc = pgo_rel.main([
                "assemble",
                "--in-dir", str(in_dir),
                "--out-dir", str(out_dir),
                "--repository", "tsai82118/ffmpeg-mpv-clang23-build",
                "--clang-version", "23",
                "--toolchain-digest", digest_a,
                "--recipe-commit", recipe_sha,
                "--builder-commit", builder_sha,
                "--date-tag", "20261216",
                "--built-utc", "2026-12-16T12:00:00Z",
                "--result-json", str(res_json),
            ])
            self.assertEqual(ok_rc, 0)
            self.assertEqual(json.loads(res_json.read_text(encoding="utf-8"))["count"], 2)
            self.assertTrue((out_dir / "revisions-pgo.json").is_file())
            self.assertTrue((out_dir / "SHA256SUMS-pgo.txt").is_file())
            self.assertTrue((out_dir / "pgo-metadata.json").is_file())
            meta = json.loads((out_dir / "pgo-metadata.json").read_text(encoding="utf-8"))
            self.assertEqual(meta["upstream_commits"], commits)
            self.assertEqual(meta["license"], "gplv3-synthetic-lavfi")

            verify_rc = pgo_rel.main([
                "verify-manifest",
                "--dir", str(out_dir),
                "--sums-file", str(out_dir / "SHA256SUMS-pgo.txt"),
                "--metadata-file", str(out_dir / "pgo-metadata.json"),
                "--repo", "tsai82118/ffmpeg-mpv-clang23-build",
                "--expected-clang-ver", "23",
                "--expected-toolchain-digest", digest_a,
            ])
            self.assertEqual(verify_rc, 0)

            # Even mutually consistent sums and metadata cannot omit an arch.
            removed = "pgo-clang23-x86-64.profdata"
            meta["archives"].pop(removed)
            partial_meta = root / "partial-meta.json"
            partial_meta.write_text(json.dumps(meta), encoding="utf-8")
            partial_sums = root / "partial-sums.txt"
            sums = (out_dir / "SHA256SUMS-pgo.txt").read_text(encoding="ascii")
            partial_sums.write_text("".join(line for line in sums.splitlines(True) if removed not in line), encoding="ascii")
            with self.assertRaisesRegex(ValueError, "Incomplete pgo-latest"):
                pgo_rel.verify_pgo_manifest(
                    stage_dir=out_dir, sums_file=partial_sums, metadata_file=partial_meta,
                    repo="tsai82118/ffmpeg-mpv-clang23-build", expected_clang_ver="23",
                    expected_toolchain_digest=digest_a,
                )

            # Git SHA-256 (64-char) builder_commit must also assemble and verify cleanly
            builder_sha256 = "54bbadd0e012420418eaa1f4567f5aa093abb7f9ab83d6b17b7331371babaad4"
            write_snapshots(builder_sha256)
            out_dir_sha256 = root / "pgo-out-sha256"
            ok_sha256_rc = pgo_rel.main([
                "assemble",
                "--in-dir", str(in_dir),
                "--out-dir", str(out_dir_sha256),
                "--repository", "tsai82118/ffmpeg-mpv-clang23-build",
                "--clang-version", "23",
                "--toolchain-digest", digest_a,
                "--recipe-commit", recipe_sha,
                "--builder-commit", builder_sha256,
                "--date-tag", "20261217",
                "--built-utc", "2026-12-17T09:00:00Z",
            ])
            self.assertEqual(ok_sha256_rc, 0)
            meta_sha256 = json.loads((out_dir_sha256 / "pgo-metadata.json").read_text(encoding="utf-8"))
            self.assertEqual(meta_sha256["builder_commit"], builder_sha256)
            self.assertEqual(
                pgo_rel.main([
                    "verify-manifest",
                    "--dir", str(out_dir_sha256),
                    "--sums-file", str(out_dir_sha256 / "SHA256SUMS-pgo.txt"),
                    "--metadata-file", str(out_dir_sha256 / "pgo-metadata.json"),
                    "--repo", "tsai82118/ffmpeg-mpv-clang23-build",
                    "--expected-clang-ver", "23",
                    "--expected-toolchain-digest", digest_a,
                ]),
                0,
            )

            # Negative: cross-arch commit mismatch
            write_snapshots(builder_sha)
            write_arch_artifact(
                "x86-64",
                b"PROF-X64",
                override={"upstream_commits": {**commits, "ffmpeg": "f" * 40}},
            )
            self.assertEqual(
                pgo_rel.main([
                    "assemble",
                    "--in-dir", str(in_dir),
                    "--out-dir", str(out_dir),
                    "--repository", "tsai82118/ffmpeg-mpv-clang23-build",
                    "--clang-version", "23",
                    "--toolchain-digest", digest_a,
                    "--recipe-commit", recipe_sha,
                    "--builder-commit", builder_sha,
                    "--date-tag", "20261216",
                    "--built-utc", "2026-12-16T12:00:00Z",
                ]),
                2,
            )

            # Negative: non-gpl license rejected
            write_arch_artifact("x86-64", b"PROF-X64", override={"license": "nonfree"})
            with self.assertRaisesRegex(ValueError, "license"):
                pgo_rel.assemble_pgo_release(
                    in_dir=in_dir,
                    out_dir=out_dir,
                    repository="tsai82118/ffmpeg-mpv-clang23-build",
                    clang_version="23",
                    toolchain_digest=digest_a,
                    recipe_commit=recipe_sha,
                    builder_commit=builder_sha,
                    date_tag="20261216",
                    built_utc="2026-12-16T12:00:00Z",
                )

            # Negative: bad 12-char commit SHA rejected
            write_arch_artifact(
                "x86-64",
                b"PROF-X64",
                override={"upstream_commits": {**commits, "x265": "5" * 12}},
            )
            with self.assertRaisesRegex(ValueError, "40-character"):
                pgo_rel.assemble_pgo_release(
                    in_dir=in_dir,
                    out_dir=out_dir,
                    repository="tsai82118/ffmpeg-mpv-clang23-build",
                    clang_version="23",
                    toolchain_digest=digest_a,
                    recipe_commit=recipe_sha,
                    builder_commit=builder_sha,
                    date_tag="20261216",
                    built_utc="2026-12-16T12:00:00Z",
                )

            # Negative: malformed builder_commit (neither 40- nor 64-char hex) rejected
            write_arch_artifact("x86-64", b"PROF-X64")
            for bad_builder_sha in ("5" * 12, "a" * 50, "g" * 64):
                with self.assertRaisesRegex(ValueError, "40- or 64-character"):
                    pgo_rel.assemble_pgo_release(
                        in_dir=in_dir,
                        out_dir=out_dir,
                        repository="tsai82118/ffmpeg-mpv-clang23-build",
                        clang_version="23",
                        toolchain_digest=digest_a,
                        recipe_commit=recipe_sha,
                        builder_commit=bad_builder_sha,
                        date_tag="20261216",
                        built_utc="2026-12-16T12:00:00Z",
                    )

            # Negative: sha256 tamper rejected on assemble & verify
            (x64_dir / "pgo-arch-x86-64.json").unlink()
            (x64_dir / "pgo-clang23-x86-64.profdata").unlink()
            (v3_dir / "pgo-clang23-x86-64-v3.profdata").write_bytes(b"TAMPERED")
            with self.assertRaisesRegex(ValueError, "size_bytes|sha256"):
                pgo_rel.assemble_pgo_release(
                    in_dir=in_dir,
                    out_dir=out_dir,
                    repository="tsai82118/ffmpeg-mpv-clang23-build",
                    clang_version="23",
                    toolchain_digest=digest_a,
                    recipe_commit=recipe_sha,
                    builder_commit=builder_sha,
                    date_tag="20261216",
                    built_utc="2026-12-16T12:00:00Z",
                )

            # Negative: verify_pgo_manifest rejects tampered archive in out_dir (same-len hash mismatch & size mismatch)
            (out_dir / "pgo-clang23-x86-64-v3.profdata").write_bytes(b"TAMPER7")
            with self.assertRaisesRegex(ValueError, "SHA-256 mismatch"):
                pgo_rel.verify_pgo_manifest(
                    stage_dir=out_dir,
                    sums_file=out_dir / "SHA256SUMS-pgo.txt",
                    metadata_file=out_dir / "pgo-metadata.json",
                    repo="tsai82118/ffmpeg-mpv-clang23-build",
                    expected_clang_ver="23",
                    expected_toolchain_digest=digest_a,
                )
            (out_dir / "pgo-clang23-x86-64-v3.profdata").write_bytes(b"TAMPER-SIZE-CHANGED")
            with self.assertRaisesRegex(ValueError, "size mismatch"):
                pgo_rel.verify_pgo_manifest(
                    stage_dir=out_dir,
                    sums_file=out_dir / "SHA256SUMS-pgo.txt",
                    metadata_file=out_dir / "pgo-metadata.json",
                    repo="tsai82118/ffmpeg-mpv-clang23-build",
                    expected_clang_ver="23",
                    expected_toolchain_digest=digest_a,
                )

    def test_build_ci_lld_wrapper_and_pgo_contracts(self) -> None:
        sys.path.insert(0, str(REPO_ROOT / "overlays"))
        import apply_overlay  # type: ignore

        build_ci = (REPO_ROOT / "scripts" / "build-ci.sh").read_text(encoding="utf-8")
        daily_yml = (REPO_ROOT / ".github" / "workflows" / "daily-build.yml").read_text(encoding="utf-8")

        def extract_heredoc(marker_line: str, end_marker: str) -> str:
            start = build_ci.index(marker_line) + len(marker_line)
            end = build_ci.index(f"\n{end_marker}\n", start)
            return build_ci[start:end]

        lld_py = extract_heredoc("<<'REWRITE_LLVMLD'\n", "REWRITE_LLVMLD")
        compiler_py = extract_heredoc("<<'PATCH_COMPILER_IN'\n", "PATCH_COMPILER_IN")
        mpv_pgo_py = extract_heredoc("<<'PATCH_MPV_COM_PGO'\n", "PATCH_MPV_COM_PGO")
        verify_plan_py = extract_heredoc("<<'VERIFY_PGO_NINJA_PLAN'\n", "VERIFY_PGO_NINJA_PLAN")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            mock_repo = root / "repo"
            create_mock_upstream_repo(mock_repo)
            for _ in range(2):
                apply_overlay.patch_mpv_cmake(mock_repo / "packages" / "mpv.cmake")
            mpv_cm = (mock_repo / "packages" / "mpv.cmake").read_text(encoding="utf-8")
            self.assertEqual(mpv_cm.count("-Dbackend_max_links=1"), 1)
            self.assertIn("-Dpdf-build=disabled\n", mpv_cm)

            lld_script = root / "rewrite_lld.py"
            lld_script.write_text(lld_py, encoding="utf-8", newline="\n")
            mock_ld = root / "llvm-ld.in"
            mock_ld.write_text(
                '#!/bin/bash\n'
                'PROG=@CMAKE_INSTALL_PREFIX@/bin/ld.lld\n'
                'POLICY="cache_size_bytes=1g:prune_interval=1m"\n'
                'FLAGS="$FLAGS --thinlto-cache-dir=/a --thinlto-cache-policy=$POLICY --thinlto-cache-dir=/b"\n'
                '"$PROG" "$@" $FLAGS\n',
                encoding="utf-8",
                newline="\n",
            )
            for _ in range(2):
                res = subprocess.run(
                    [sys.executable, str(lld_script), str(mock_ld), "/work/thinlto-cache", "cache_size_bytes=8g:prune_interval=1h", "wrapper", "/work/.lld-link.lock"],
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            ld_txt = mock_ld.read_text(encoding="utf-8")
            self.assertEqual(ld_txt.count("--thinlto-cache-dir="), 1)
            self.assertIn("--thinlto-cache-dir=/work/thinlto-cache", ld_txt)
            self.assertIn('POLICY="cache_size_bytes=8g:prune_interval=1h"', ld_txt)
            self.assertEqual(ld_txt.count("# CI_PGO_LLD_BEGIN"), 1)
            self.assertEqual(ld_txt.count("# CI_CONFIGURE_LD_BEGIN"), 1)
            self.assertIn("CI_CONFIGURE_COUNTER", ld_txt)
            self.assertIn("CI_PGO_LLD_FLAGS", ld_txt)
            pgo_lld_block = ld_txt.split("# CI_PGO_LLD_BEGIN", 1)[1].split("# CI_PGO_LLD_END", 1)[0]
            self.assertNotIn("CONF:-0", pgo_lld_block)
            self.assertEqual(ld_txt.count("# CI_LLD_SERIALIZE_BEGIN"), 1)
            ser_lld_block = ld_txt.split("# CI_LLD_SERIALIZE_BEGIN", 1)[1].split("# CI_LLD_SERIALIZE_END", 1)[0]
            self.assertIn('if [ "${CONF:-0}" != "1" ]', ser_lld_block)
            self.assertIn('exec flock -x -o -- "$_CI_LLD_LOCK" "$PROG" "$@" $FLAGS', ld_txt)

            mock_ld_noflags = root / "llvm-ld-noflags.in"
            mock_ld_noflags.write_text(
                '#!/bin/bash\n'
                'PROG=@CMAKE_INSTALL_PREFIX@/bin/ld.lld\n'
                '"$PROG" "$@"\n',
                encoding="utf-8",
                newline="\n",
            )
            for _ in range(2):
                res_nf = subprocess.run(
                    [sys.executable, str(lld_script), str(mock_ld_noflags), "/work/thinlto-cache", "cache_size_bytes=8g:prune_interval=1h", "wrapper", "/work/.lld-link.lock"],
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(res_nf.returncode, 0, res_nf.stdout + res_nf.stderr)
            ld_nf_txt = mock_ld_noflags.read_text(encoding="utf-8")
            self.assertEqual(ld_nf_txt.count("# CI_PGO_LLD_BEGIN"), 1)
            self.assertEqual(ld_nf_txt.count(" $_CI_PGO_LD"), 2)
            self.assertIn('"$PROG" "$@" $_CI_PGO_LD', ld_nf_txt)
            self.assertIn('exec flock -x -o -- "$_CI_LLD_LOCK" "$PROG" "$@" $_CI_PGO_LD', ld_nf_txt)
            self.assertNotIn('FLAGS="${FLAGS:-} $_CI_PGO_LD"', ld_nf_txt)

            comp_script = root / "patch_comp.py"
            comp_script.write_text(compiler_py, encoding="utf-8", newline="\n")
            mock_comp = root / "llvm-compiler.in"
            mock_comp.write_text(
                '#!/bin/bash\n'
                'PROG=@CMAKE_INSTALL_PREFIX@/bin/clang\n'
                '$CCACHE "$PROG" $LTO_FLAGS $ARCH_FLAGS "$@" $FLAGS $CLANG_GC @CLANG_FLAGS@ @linker@ $SKIP_OPT\n',
                encoding="utf-8",
                newline="\n",
            )
            for _ in range(2):
                res = subprocess.run([sys.executable, str(comp_script), str(mock_comp)], capture_output=True, text=True)
                self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            comp_txt = mock_comp.read_text(encoding="utf-8")
            self.assertEqual(comp_txt.count("# CI_NO_PROFILE_OPT_GUARD"), 2)  # begin + end marker prefix
            self.assertEqual(comp_txt.count("# CI_NO_PROFILE_OPT_GUARD\n"), 1)
            self.assertEqual(comp_txt.count("# CI_NO_PROFILE_OPT_GUARD_END"), 1)
            self.assertEqual(comp_txt.count("CI_CONFIGURE_COUNTER"), 2)
            self.assertEqual(comp_txt.count("CI_PGO_CLANG_FLAGS"), 3)
            self.assertEqual(comp_txt.count("$_CI_PGO_C"), 1)
            self.assertEqual(comp_txt.count("${_CI_PGO_C}"), 1)
            self.assertIn("@CLANG_FLAGS@ $_CI_PGO_C", comp_txt)
            self.assertIn("-nostartfiles|-nodefaultlibs|-nostdlib)", comp_txt)
            self.assertIn("-fno-profile-generate)", comp_txt)
            self.assertIn("unset CI_PGO_LLD_FLAGS", comp_txt)

            # Verify upgrade path from legacy # CI_NO_PROFILE_OPT_GUARD template (without CI_PGO_CLANG_FLAGS)
            legacy_comp = root / "legacy-compiler.in"
            legacy_comp.write_text(
                '#!/bin/bash\n'
                'PROG=@CMAKE_INSTALL_PREFIX@/bin/clang\n'
                '# CI_NO_PROFILE_OPT_GUARD\n'
                'case " @CLANG_FLAGS@ " in\n'
                '    *" -fprofile-generate "*) ;;\n'
                'esac\n'
                '$CCACHE "$PROG" $LTO_FLAGS $ARCH_FLAGS "$@" $FLAGS $CLANG_GC @CLANG_FLAGS@ @linker@ $SKIP_OPT\n',
                encoding="utf-8",
                newline="\n",
            )
            res = subprocess.run([sys.executable, str(comp_script), str(legacy_comp)], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            legacy_txt = legacy_comp.read_text(encoding="utf-8")
            self.assertEqual(legacy_txt.count("# CI_NO_PROFILE_OPT_GUARD\n"), 1)
            self.assertEqual(legacy_txt.count("# CI_NO_PROFILE_OPT_GUARD_END"), 1)
            self.assertIn("CI_PGO_CLANG_FLAGS", legacy_txt)
            self.assertIn("unset CI_PGO_LLD_FLAGS", legacy_txt)
            self.assertIn("@CLANG_FLAGS@ $_CI_PGO_C", legacy_txt)

            # Verify upgrade path from intermediate template (has CI_PGO_CLANG_FLAGS & $_CI_PGO_C, lacks unset CI_PGO_LLD_FLAGS)
            inter_comp = root / "intermediate-compiler.in"
            inter_comp.write_text(
                '#!/bin/bash\n'
                'PROG=@CMAKE_INSTALL_PREFIX@/bin/clang\n'
                '# CI_NO_PROFILE_OPT_GUARD\n'
                '_CI_PGO_C=""\n'
                'if [ "${CONF:-0}" != "1" ] && [ -n "${CI_PGO_CLANG_FLAGS:-}" ]; then\n'
                '    _CI_PGO_C="${CI_PGO_CLANG_FLAGS}"\n'
                'fi\n'
                'case " @CLANG_FLAGS@ ${_CI_PGO_C} " in\n'
                '    *" -fprofile-generate "*) ;;\n'
                'esac\n'
                '$CCACHE "$PROG" $LTO_FLAGS $ARCH_FLAGS "$@" $FLAGS $CLANG_GC @CLANG_FLAGS@ $_CI_PGO_C @linker@ $SKIP_OPT\n',
                encoding="utf-8",
                newline="\n",
            )
            for _ in range(2):
                res_i = subprocess.run([sys.executable, str(comp_script), str(inter_comp)], capture_output=True, text=True)
                self.assertEqual(res_i.returncode, 0, res_i.stdout + res_i.stderr)
            inter_txt = inter_comp.read_text(encoding="utf-8")
            self.assertEqual(inter_txt.count("# CI_NO_PROFILE_OPT_GUARD\n"), 1)
            self.assertEqual(inter_txt.count("# CI_NO_PROFILE_OPT_GUARD_END"), 1)
            self.assertEqual(inter_txt.count("$_CI_PGO_C"), 1)
            self.assertIn("unset CI_PGO_LLD_FLAGS", inter_txt)

            plan_script = root / "verify_plan.py"
            plan_script.write_text(verify_plan_py, encoding="utf-8", newline="\n")
            hot_targets_args = ["x265-10bit-lib", "x265-12bit-lib", "x265-8+10+12bit", "x265-8+10bit", "x265-10bit", "vmaf", "libplacebo", "ffmpeg", "mpv"]
            good_plan = (
                "[1/8] cd /work/build64-clang-x86-64-v3/packages/x265-10bit-lib-prefix/src/x265-10bit-lib-build && "
                "cmake -E copy libx265.a /work/build64-clang-x86-64-v3/packages/x265-prefix/src/x265-build/libx265_main10.a && "
                "cmake -E touch /work/build64-clang-x86-64-v3/packages/x265-10bit-lib-prefix/src/x265-10bit-lib-stamp/x265-10bit-lib-install\n"
                "[2/8] cmake -E touch /work/build64-clang-x86-64-v3/packages/x265-12bit-lib-prefix/src/x265-12bit-lib-stamp/x265-12bit-lib-build\n"
                "[3/8] cmake -E touch /work/build64-clang-x86-64-v3/packages/x265-8+10+12bit-prefix/src/x265-8+10+12bit-stamp/x265-8+10+12bit-done\n"
                "[4/8] cmake -E touch /work/build64-clang-x86-64-v3/packages/vmaf-prefix/src/vmaf-stamp/vmaf-build\n"
                "[5/8] cmake -E touch /work/build64-clang-x86-64-v3/packages/libplacebo-prefix/src/libplacebo-stamp/libplacebo-build\n"
                "[6/8] cmake -E touch /work/build64-clang-x86-64-v3/packages/ffmpeg-prefix/src/ffmpeg-stamp/ffmpeg-build\n"
                "[7/8] cmake -E touch /work/build64-clang-x86-64-v3/packages/mpv-prefix/src/mpv-stamp/mpv-build\n"
                "[8/8] cmake -E touch /work/build64-clang-x86-64-v3/packages/CMakeFiles/mpv-complete\n"
            )
            ok_plan = subprocess.run([sys.executable, str(plan_script), *hot_targets_args], input=good_plan, capture_output=True, text=True)
            self.assertEqual(ok_plan.returncode, 0, ok_plan.stdout + ok_plan.stderr)
            self.assertIn("8 step(s)", ok_plan.stdout)

            bad_xz_plan = good_plan + "[9/9] cmake -E touch /work/build/packages/xz-prefix/src/xz-stamp/xz-configure\n"
            bad_xz = subprocess.run([sys.executable, str(plan_script), *hot_targets_args], input=bad_xz_plan, capture_output=True, text=True)
            self.assertNotEqual(bad_xz.returncode, 0)
            self.assertIn("xz", bad_xz.stderr)

            bad_ilbc_plan = good_plan + "[9/9] cmake -E touch /work/build/packages/ilbc-prefix/src/ilbc-stamp/ilbc-download\n"
            bad_ilbc = subprocess.run([sys.executable, str(plan_script), *hot_targets_args], input=bad_ilbc_plan, capture_output=True, text=True)
            self.assertNotEqual(bad_ilbc.returncode, 0)
            self.assertIn("ilbc", bad_ilbc.stderr)

            empty_plan = subprocess.run([sys.executable, str(plan_script), *hot_targets_args], input="ninja: no work to do.\n", capture_output=True, text=True)
            self.assertNotEqual(empty_plan.returncode, 0)
            self.assertIn("zero PGO hot targets", empty_plan.stderr)
            self.assertIn("ninja: no work to do", empty_plan.stderr)

            desc_plan = subprocess.run(
                [sys.executable, str(plan_script), *hot_targets_args],
                input=(
                    "[1/4] Performing patch step for 'ffmpeg'\n"
                    "[2/4] Performing configure step for 'ffmpeg'\n"
                    "[3/4] Performing build step for 'mpv'\n"
                    "[4/4] Completed 'libplacebo'\n"
                ),
                capture_output=True,
                text=True,
            )
            self.assertEqual(desc_plan.returncode, 0, desc_plan.stdout + desc_plan.stderr)
            self.assertIn("packages=ffmpeg,libplacebo,mpv", desc_plan.stdout)

            patch_stamp_plan = subprocess.run(
                [sys.executable, str(plan_script), *hot_targets_args, "--required", "ffmpeg"],
                input=(
                    "[1/2] Performing patch step for 'ffmpeg'\n"
                    "[2/2] cmake -E touch /work/build/packages/ffmpeg-prefix/src/ffmpeg-stamp/ffmpeg-patch\n"
                ),
                capture_output=True,
                text=True,
            )
            self.assertEqual(patch_stamp_plan.returncode, 0, patch_stamp_plan.stdout + patch_stamp_plan.stderr)
            self.assertIn("packages=ffmpeg", patch_stamp_plan.stdout)

            bad_patch_plan = subprocess.run(
                [sys.executable, str(plan_script), *hot_targets_args],
                input="[1/1] Performing patch step for 'xz'\n",
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(bad_patch_plan.returncode, 0)
            self.assertIn("xz", bad_patch_plan.stderr)

            missing_req_plan = subprocess.run(
                [sys.executable, str(plan_script), *hot_targets_args, "--required", "ffmpeg", "mpv", "vmaf"],
                input=(
                    "[1/2] cmake -E touch /work/build/packages/ffmpeg-prefix/src/ffmpeg-stamp/ffmpeg-build\n"
                    "[2/2] cmake -E touch /work/build/packages/mpv-prefix/src/mpv-stamp/mpv-build\n"
                ),
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(missing_req_plan.returncode, 0)
            self.assertIn("missing required hot targets", missing_req_plan.stderr)
            self.assertIn("vmaf", missing_req_plan.stderr)

            regen_plan = subprocess.run(
                [sys.executable, str(plan_script), *hot_targets_args],
                input="[1/1] Re-running CMake --regenerate-during-build\n",
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(regen_plan.returncode, 0)
            self.assertIn("Re-running CMake", regen_plan.stderr)
            self.assertIn("--regenerate-during-build", regen_plan.stderr)

            mpv_pgo_script = root / "patch_mpv_pgo.py"
            mpv_pgo_script.write_text(mpv_pgo_py, encoding="utf-8", newline="\n")
            meson_path = root / "meson.build"
            meson_path.write_text(
                "mpv = executable('mpv', main_fn_source, install: true)\n"
                "executable('mpv', wrapper_sources, c_args: ['-municode', '-Os'],\n"
                "           link_args: ['-municode', '-nostartfiles', '-nodefaultlibs', '-Wl,-u,_load_config_used', '-lmingwex'],\n"
                "           name_suffix: 'com', install: true)\n",
                encoding="utf-8",
                newline="\n",
            )
            for _ in range(2):
                res = subprocess.run([sys.executable, str(mpv_pgo_script), str(meson_path)], capture_output=True, text=True)
                self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            meson_txt = meson_path.read_text(encoding="utf-8")
            self.assertEqual(meson_txt.count("-fno-profile-generate"), 1)
            self.assertIn("c_args: ['-municode', '-Os', '-fno-profile-generate']", meson_txt)
            self.assertIn("link_args: ['-municode', '-nostartfiles', '-nodefaultlibs', '-Wl,-u,_load_config_used', '-lmingwex']", meson_txt)
            self.assertNotIn("-fno-profile-generate", meson_txt.split("wrapper_sources")[0])

        bash_bin = shutil.which("bash")
        if os.name == "nt":
            git_bash = Path(r"C:\Program Files\Git\bin\bash.exe")
            bash_bin = str(git_bash) if git_bash.is_file() else None
        if bash_bin is not None:
            try:
                bash_probe = subprocess.run([bash_bin, "--version"], capture_output=True, text=True, timeout=5)
            except (OSError, subprocess.SubprocessError):
                bash_probe = None
            if bash_probe is not None and bash_probe.returncode == 0:
                with tempfile.TemporaryDirectory() as tmp:
                    root = Path(tmp)
                    bdir = root / "build"
                    prefix = root / "prefix"
                    (prefix / "lib").mkdir(parents=True)
                    (prefix / "lib" / "libx265.a").write_bytes(b"!<arch>\n")
                    (bdir / "packages" / "x265-prefix" / "src" / "x265-build").mkdir(parents=True)
                    (bdir / "packages" / "x265-prefix" / "src" / "x265-build" / "libx265_main10.a").write_bytes(b"pass0")
                    (bdir / "packages" / "CMakeFiles").mkdir(parents=True)
                    for pkg in ("x265-10bit-lib", "x265-12bit-lib", "x265-8+10+12bit", "vmaf", "libplacebo", "ffmpeg", "mpv", "xz", "ilbc", "zlib"):
                        pbuild = bdir / "packages" / f"{pkg}-prefix" / "src" / f"{pkg}-build"
                        pbuild.mkdir(parents=True)
                        (pbuild / "stale.o").write_text("stale\n", encoding="utf-8")
                        (bdir / "packages" / "CMakeFiles" / f"{pkg}-complete").write_text("complete\n", encoding="utf-8")
                        sdir = bdir / "packages" / f"{pkg}-prefix" / "src" / f"{pkg}-stamp"
                        sdir.mkdir(parents=True)
                        for step in (
                            "mkdir", "download", "update", "ci-checkout", "write-head",
                            "patch", "force-meson-configure", "configure",
                            "build", "install", "postremovebuild", "removebuild", "delete-dir", "done",
                            "remove-build", "delete-build", "strip", "strip-binary",
                            "copy-binary", "move", "copy-package-dir",
                        ):
                            (sdir / f"{pkg}-{step}").write_text("ok\n", encoding="utf-8")
                        (sdir / f"{pkg}-keep.cmake").write_text("keep\n", encoding="utf-8")
                        (sdir / f"{pkg}-build.log").write_text("keep\n", encoding="utf-8")
                        (sdir / f"{pkg}-notes.txt").write_text("keep\n", encoding="utf-8")
                        (sdir / "HEAD").write_text("keep\n", encoding="utf-8")
                    # Prepare rendered compiler & lld wrapper scripts to verify env-var gating under bash
                    fake_prog = root / "echo_prog.sh"
                    fake_prog.write_text('#!/bin/bash\nprintf "ARGS:%s|LLD:%s\\n" "$*" "${CI_PGO_LLD_FLAGS:-<unset>}"\n', encoding="utf-8", newline="\n")
                    comp_wrapper = root / "clang-wrapper.sh"
                    comp_wrapper.write_text(
                        comp_txt.replace("@CMAKE_INSTALL_PREFIX@/bin/clang", str(fake_prog.name))
                        .replace("@CLANG_FLAGS@", "-mguard=cf")
                        .replace("@linker@", ""),
                        encoding="utf-8",
                        newline="\n",
                    )
                    ld_wrapper = root / "ld-wrapper.sh"
                    ld_wrapper.write_text(
                        ld_txt.replace("@CMAKE_INSTALL_PREFIX@/bin/ld.lld", str(fake_prog.name)),
                        encoding="utf-8",
                        newline="\n",
                    )
                    bash_test = """
                      set -e
                      if command -v cygpath >/dev/null 2>&1; then
                        TEST_REPO="$(cygpath -u "$TEST_REPO")"
                        TEST_BUILD="$(cygpath -u "$TEST_BUILD")"
                        TEST_PREFIX="$(cygpath -u "$TEST_PREFIX")"
                        TEST_ROOT="$(cygpath -u "$TEST_ROOT")"
                      fi
                      chmod +x "$TEST_ROOT/echo_prog.sh" "$TEST_ROOT/clang-wrapper.sh" "$TEST_ROOT/ld-wrapper.sh"
                      sed -i "s|PROG=echo_prog.sh|PROG=\\"$TEST_ROOT/echo_prog.sh\\"|" "$TEST_ROOT/clang-wrapper.sh" "$TEST_ROOT/ld-wrapper.sh"

                      out_p0="$("$TEST_ROOT/clang-wrapper.sh" -c foo.c)"
                      echo "P0=$out_p0"
                      [[ "$out_p0" != *"-fprofile-generate"* && "$out_p0" != *"-fno-profile-generate"* ]]

                      out_p1="$(CI_PGO_CLANG_FLAGS="-fprofile-generate" CI_PGO_LLD_FLAGS="/pgo/libclang_rt.profile-x86_64.a" "$TEST_ROOT/clang-wrapper.sh" -c foo.c)"
                      echo "P1=$out_p1"
                      [[ "$out_p1" == *"-fprofile-generate"* && "$out_p1" == *"|LLD:/pgo/libclang_rt.profile-x86_64.a" ]]

                      out_conf="$(CONF=1 CI_PGO_CLANG_FLAGS="-fprofile-generate" CI_PGO_LLD_FLAGS="/pgo/libclang_rt.profile-x86_64.a" "$TEST_ROOT/clang-wrapper.sh" -c foo.c)"
                      echo "CONF=$out_conf"
                      [[ "$out_conf" != *"-fprofile-generate"* && "$out_conf" == *"|LLD:/pgo/libclang_rt.profile-x86_64.a" ]]

                      out_mpvcom="$(CI_PGO_CLANG_FLAGS="-fprofile-generate" CI_PGO_LLD_FLAGS="/pgo/libclang_rt.profile-x86_64.a" "$TEST_ROOT/clang-wrapper.sh" -o mpv.com wrapper.o -municode -nostartfiles -nodefaultlibs -Wl,-u,_load_config_used -lmingwex)"
                      echo "MPVCOM=$out_mpvcom"
                      [[ "$out_mpvcom" == *"-fno-profile-generate"* && "$out_mpvcom" != *" -fprofile-generate"* && "$out_mpvcom" == *"|LLD:<unset>" ]]

                      out_mpvcom_ord="$(CI_PGO_CLANG_FLAGS="-fprofile-generate" CI_PGO_LLD_FLAGS="/pgo/libclang_rt.profile-x86_64.a" "$TEST_ROOT/clang-wrapper.sh" -fno-profile-generate -nodefaultlibs -o mpv.com wrapper.o)"
                      echo "MPVCOM_ORD=$out_mpvcom_ord"
                      [[ "$out_mpvcom_ord" == *"-fno-profile-generate"* && "$out_mpvcom_ord" != *" -fprofile-generate"* && "$out_mpvcom_ord" == *"|LLD:<unset>" ]]

                      out_conf_nostdlib="$(CONF=1 CI_PGO_CLANG_FLAGS="-fprofile-generate" CI_PGO_LLD_FLAGS="/pgo/libclang_rt.profile-x86_64.a" "$TEST_ROOT/clang-wrapper.sh" -nostdlib foo.o)"
                      [[ "$out_conf_nostdlib" == *"|LLD:<unset>" ]]

                      for crtfree_flag in -nostartfiles -nodefaultlibs -nostdlib; do
                        out_cf="$(CI_PGO_LLD_FLAGS="/pgo/libclang_rt.profile-x86_64.a" "$TEST_ROOT/clang-wrapper.sh" "$crtfree_flag" foo.o)"
                        [[ "$out_cf" == *"|LLD:<unset>" ]] || { echo "UNEXPECTED_LLD_FOR:$crtfree_flag:$out_cf"; exit 13; }
                      done

                      out_noprof="$(CI_PGO_CLANG_FLAGS="-fprofile-generate" CI_PGO_LLD_FLAGS="/pgo/libclang_rt.profile-x86_64.a" "$TEST_ROOT/clang-wrapper.sh" -fno-profile-generate -c wrapper.c)"
                      echo "NOPROF=$out_noprof"
                      [[ "$out_noprof" == *"-fno-profile-generate"* && "$out_noprof" != *" -fprofile-generate"* && "$out_noprof" == *"|LLD:/pgo/libclang_rt.profile-x86_64.a" ]]

                      out_ld_p1="$(CONF=0 CI_PGO_LLD_FLAGS="/pgo/libclang_rt.profile-x86_64.a" CI_LLD_LOCK_FILE="" "$TEST_ROOT/ld-wrapper.sh" foo.o)"
                      echo "LDP1=$out_ld_p1"
                      [[ "${out_ld_p1%%|LLD:*}" == *"/pgo/libclang_rt.profile-x86_64.a"* ]]

                      out_ld_conf="$(CONF=1 CI_PGO_LLD_FLAGS="/pgo/libclang_rt.profile-x86_64.a" CI_LLD_LOCK_FILE="" "$TEST_ROOT/ld-wrapper.sh" foo.o)"
                      echo "LDCONF=$out_ld_conf"
                      [[ "${out_ld_conf%%|LLD:*}" == *"/pgo/libclang_rt.profile-x86_64.a"* ]]

                      out_ld_conf_vo="$(CONF=1 CI_PGO_LLD_FLAGS="/pgo/libclang_rt.profile-x86_64.a" CI_LLD_LOCK_FILE="" "$TEST_ROOT/ld-wrapper.sh" -v -o out.exe foo.o)"
                      [[ "${out_ld_conf_vo%%|LLD:*}" == *"/pgo/libclang_rt.profile-x86_64.a"* ]]

                      out_ld_conf_rsp="$(CONF=1 CI_PGO_LLD_FLAGS="/pgo/libclang_rt.profile-x86_64.a" CI_LLD_LOCK_FILE="" "$TEST_ROOT/ld-wrapper.sh" -v @args.rsp)"
                      [[ "${out_ld_conf_rsp%%|LLD:*}" == *"/pgo/libclang_rt.profile-x86_64.a"* ]]

                      for skip_args in "--version" "-version" "--help" "-help" "-r foo.o" "--relocatable foo.o" "-v" "-V" ""; do
                        if [[ -z "$skip_args" ]]; then
                          out_skip="$(CONF=1 CI_PGO_LLD_FLAGS="/pgo/libclang_rt.profile-x86_64.a" CI_LLD_LOCK_FILE="" "$TEST_ROOT/ld-wrapper.sh")"
                        else
                          # shellcheck disable=SC2086
                          out_skip="$(CONF=1 CI_PGO_LLD_FLAGS="/pgo/libclang_rt.profile-x86_64.a" CI_LLD_LOCK_FILE="" "$TEST_ROOT/ld-wrapper.sh" $skip_args)"
                        fi
                        [[ "${out_skip%%|LLD:*}" != *"/pgo/libclang_rt.profile-x86_64.a"* ]] || { echo "UNEXPECTED_PGO_RT_FOR:$skip_args:$out_skip"; exit 12; }
                      done

                      source "$TEST_REPO/scripts/build-ci.sh"
                      if (parse_args --license nonfree --emit-pgo-profdata); then
                        echo "NONFREE_PGO_UNEXPECTED_OK"; exit 9
                      fi
                      (parse_args --license gpl --emit-pgo-profdata) || exit 10
                      BUILD_DIR="$TEST_BUILD"
                      MINGW_PREFIX="$TEST_PREFIX"
                      reset_hot_targets_for_pgo || exit 11
                    """
                    res = subprocess.run(
                        [bash_bin, "-c", bash_test],
                        capture_output=True,
                        text=True,
                        env={**os.environ, "TEST_REPO": str(REPO_ROOT), "TEST_BUILD": str(bdir), "TEST_PREFIX": str(prefix), "TEST_ROOT": str(root)},
                    )
                    self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
                    self.assertNotIn("NONFREE_PGO_UNEXPECTED_OK", res.stdout)
                    for hot in ("x265-10bit-lib", "x265-12bit-lib", "x265-8+10+12bit", "vmaf", "libplacebo", "ffmpeg", "mpv"):
                        sdir = bdir / "packages" / f"{hot}-prefix" / "src" / f"{hot}-stamp"
                        bsub = bdir / "packages" / f"{hot}-prefix" / "src" / f"{hot}-build"
                        self.assertTrue(bsub.is_dir(), f"{hot}-build dir must be recreated empty")
                        self.assertEqual(list(bsub.iterdir()), [], f"{hot}-build dir must be empty")
                        self.assertFalse((bdir / "packages" / "CMakeFiles" / f"{hot}-complete").exists(), f"{hot}-complete")
                        for deleted_step in ("patch", "configure", "build", "install", "postremovebuild", "removebuild", "delete-dir", "done", "remove-build", "delete-build", "strip", "strip-binary", "copy-binary", "move", "copy-package-dir"):
                            self.assertFalse((sdir / f"{hot}-{deleted_step}").exists(), f"{hot}-{deleted_step}")
                        for kept_step in ("mkdir", "download", "update", "ci-checkout", "write-head", "force-meson-configure"):
                            self.assertTrue((sdir / f"{hot}-{kept_step}").is_file(), f"{hot}-{kept_step}")
                        for kept_file in (f"{hot}-keep.cmake", f"{hot}-build.log", f"{hot}-notes.txt", "HEAD"):
                            self.assertTrue((sdir / kept_file).is_file(), f"{hot}/{kept_file}")
                    for cold in ("xz", "ilbc", "zlib"):
                        csdir = bdir / "packages" / f"{cold}-prefix" / "src" / f"{cold}-stamp"
                        cbsub = bdir / "packages" / f"{cold}-prefix" / "src" / f"{cold}-build"
                        self.assertTrue((cbsub / "stale.o").is_file(), cold)
                        self.assertTrue((csdir / f"{cold}-done").is_file(), cold)
                        self.assertTrue((csdir / f"{cold}-configure").is_file(), cold)
                        self.assertTrue((bdir / "packages" / "CMakeFiles" / f"{cold}-complete").is_file(), cold)
                    self.assertTrue((bdir / "packages" / "x265-prefix" / "src" / "x265-build").is_dir())
                    self.assertFalse((bdir / "packages" / "x265-prefix" / "src" / "x265-build" / "libx265_main10.a").exists())
                    self.assertFalse((prefix / "lib" / "libx265.a").exists())

        pgo_func_seg = build_ci.split("run_pgo_pass1_export() {", 1)[1].split("\nmain() {", 1)[0]
        self.assertNotIn("cmake -B", pgo_func_seg)
        self.assertIn("verify_pgo_ninja_plan", pgo_func_seg)
        self.assertIn('CI_PGO_CLANG_FLAGS="-fprofile-generate"', pgo_func_seg)
        self.assertIn('CI_PGO_LLD_FLAGS="$PGO_PROFILE_RT_LIB"', pgo_func_seg)
        ordered_calls = [
            "reset_hot_targets_for_pgo",
            "verify_pgo_ninja_plan",
            "reapply_pgo_hot_target_patch ffmpeg",
            "verify_pgo_ffmpeg_patch",
            "reapply_pgo_hot_target_patch mpv",
            'patch_mpv_com_no_profile "$mpv_meson"',
            """grep -Fq -- '-fno-profile-generate' "$mpv_meson\"""",
        ]
        positions = [pgo_func_seg.index(needle) for needle in ordered_calls]
        self.assertEqual(positions, sorted(positions), f"Out-of-order calls in run_pgo_pass1_export: {list(zip(ordered_calls, positions))}")
        self.assertIn("awk '/^FAILED:/ { print $2; exit }'", pgo_func_seg)
        self.assertIn("Pass 1 instrumented build failed at ${failed_target}", pgo_func_seg)
        self.assertIn("PGO_ACTIVE_TARGETS", build_ci)
        self.assertIn('FULL_LTO_PROMOTE=1 CCACHE_DISABLE=1 CI_PGO_CLANG_FLAGS="-fprofile-generate"', build_ci)
        self.assertIn('PGO_FAIL_REASON="preflight failed: FULL_LTO_PROMOTE=1 probe lacked -fprofile-instrument="', build_ci)
        self.assertIn("preflight failed: CONF=1 link against instrumented static archive failed", build_ci)
        self.assertIn("preflight failed: ld --version/-v broke under CI_PGO_LLD_FLAGS", build_ci)
        self.assertIn("preflight failed: -nostartfiles -nodefaultlibs PDB=1 link failed", build_ci)
        self.assertIn("x86_64-pc-windows-gnu/libclang_rt.profile.a", build_ci)
        self.assertIn('build_diagnostics.py" pgo-status', build_ci)
        self.assertIn("extract_pgo_error_tail", build_ci)
        self.assertIn("PGO_FAIL_ERROR_TAIL", build_ci)

        diagnostics = [sys.executable, str(REPO_ROOT / "scripts/build_diagnostics.py")]
        with tempfile.TemporaryDirectory() as tmp:
            troot = Path(tmp)
            fb_bdir = troot / "build"
            ff_stamp = fb_bdir / "packages" / "ffmpeg-prefix" / "src" / "ffmpeg-stamp"
            ff_cfg = fb_bdir / "packages" / "ffmpeg-prefix" / "src" / "ffmpeg-build" / "ffbuild"
            ff_stamp.mkdir(parents=True)
            ff_cfg.mkdir(parents=True)
            (ff_stamp / "ffmpeg-configure-out.log").write_text("ERROR: libplacebo >= 7.351.0 not found using pkg-config\n", encoding="utf-8", newline="\n")
            (ff_stamp / "ffmpeg-configure-err.log").write_text("Command failed (1)\n", encoding="utf-8", newline="\n")
            (ff_cfg / "config.log").write_text("check_ld\nld.lld: error: undefined symbol: __llvm_profile_runtime\n", encoding="utf-8", newline="\n")
            ninja_log = troot / "ninja.log"
            ninja_log.write_text(
                "FAILED: packages/ffmpeg-prefix/src/ffmpeg-stamp/ffmpeg-configure /work/build/packages/ffmpeg-prefix/src/ffmpeg-stamp/ffmpeg-configure\n",
                encoding="utf-8",
                newline="\n",
            )
            r_dump = subprocess.run([*diagnostics, "logs", str(fb_bdir), str(ninja_log)], capture_output=True, text=True)
            self.assertEqual(r_dump.returncode, 0, r_dump.stdout + r_dump.stderr)
            self.assertIn("ffbuild/config.log", r_dump.stdout.replace("\\", "/"))
            self.assertIn("undefined symbol: __llvm_profile_runtime", r_dump.stdout)

            four_sec = "\n".join(
                [
                    "--- [FAILED TARGET] Tail of /work/a.log ---",
                    *[f"a{i}" for i in range(10)],
                    "--- [FAILED TARGET] Tail of /work/b.log ---",
                    *[f"b{i}" for i in range(10)],
                    "--- [FAILED TARGET] Tail of /work/c.log ---",
                    *[f"c{i}" for i in range(10)],
                    "--- [FAILED TARGET] Tail of /work/ffbuild/config.log ---",
                    "ld.lld: error: undefined symbol: __llvm_profile_runtime",
                ]
            )
            r_tail4 = subprocess.run(
                [*diagnostics, "pgo-tail", ""],
                capture_output=True,
                text=True,
                input=four_sec,
            )
            self.assertEqual(r_tail4.returncode, 0, r_tail4.stdout + r_tail4.stderr)
            self.assertIn("ffbuild/config.log", r_tail4.stdout)
            self.assertIn("undefined symbol: __llvm_profile_runtime", r_tail4.stdout)
        readme_txt = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn("pgo-status-<arch>.json", readme_txt)
        self.assertIn("error_tail", readme_txt)
        with tempfile.TemporaryDirectory() as tmp:
            base_env = {k: v for k, v in os.environ.items() if k != "PGO_FAIL_ERROR_TAIL"}

            out_no_tail = Path(tmp) / "pgo-status-plain.json"
            r_plain = subprocess.run(
                [*diagnostics, "pgo-status", str(out_no_tail), "x86-64-v3", "preflight failed"],
                capture_output=True,
                text=True,
                env=base_env,
            )
            self.assertEqual(r_plain.returncode, 0, r_plain.stdout + r_plain.stderr)
            plain_data = json.loads(out_no_tail.read_text(encoding="utf-8"))
            self.assertEqual(
                plain_data,
                {"arch": "x86-64-v3", "status": "failed", "reason": "preflight failed"},
            )
            self.assertNotIn("error_tail", plain_data)

            out_with_tail = Path(tmp) / "pgo-status-tail.json"
            noisy_lines = [f"err line {i}" for i in range(1, 36)] + ["", "   "]
            r_tail = subprocess.run(
                [*diagnostics, "pgo-status", str(out_with_tail), "x86-64", "Pass 1 instrumented build failed at ffmpeg-configure"],
                capture_output=True,
                text=True,
                env={**base_env, "PGO_FAIL_ERROR_TAIL": "\n".join(noisy_lines)},
            )
            self.assertEqual(r_tail.returncode, 0, r_tail.stdout + r_tail.stderr)
            tail_data = json.loads(out_with_tail.read_text(encoding="utf-8"))
            self.assertEqual(tail_data["arch"], "x86-64")
            self.assertEqual(tail_data["status"], "failed")
            self.assertEqual(tail_data["reason"], "Pass 1 instrumented build failed at ffmpeg-configure")
            self.assertEqual(tail_data["error_tail"], [f"err line {i}" for i in range(6, 36)])
        self.assertIn("Re-running CMake", build_ci)
        self.assertIn("--regenerate-during-build", build_ci)

        self.assertIn("pgo_mode:", daily_yml)
        self.assertIn("scripts/pgo_release.py decide", daily_yml)
        self.assertIn("scripts/pgo_release.py assemble", daily_yml)
        self.assertIn("scripts/pgo_release.py verify-manifest", daily_yml)
        self.assertNotIn("gh release delete pgo-latest", daily_yml)
        self.assertIn("--emit-pgo-profdata --pgo-out-dir /pgo-out", daily_yml)
        self.assertIn("name: pgo-${{ matrix.arch }}", daily_yml)
        self.assertIn("if-no-files-found: ignore", daily_yml)
        pgo_pub_seg = daily_yml.split("\n  publish-pgo:\n", 1)[1].split("\n  release:\n", 1)[0]
        self.assertIn("    permissions:\n      contents: write\n", pgo_pub_seg)
        self.assertNotIn("actions: write", pgo_pub_seg)
        self.assertIn("--latest=false", pgo_pub_seg)
        self.assertLess(
            pgo_pub_seg.index('gh release upload pgo-latest "${PROFILES[@]}"'),
            pgo_pub_seg.index('gh release upload pgo-latest "${FINAL_ASSETS[@]}"'),
        )
        self.assertIn("pgo-status-*.json", pgo_pub_seg)
        self.assertIn("find /tmp/pgo-dist -name 'pgo-status-*.json'", pgo_pub_seg)
        self.assertIn('cat "$status_file" >&2', pgo_pub_seg)
        self.assertIn(r"printf '\n```\n'", pgo_pub_seg)
        self.assertIn("GITHUB_STEP_SUMMARY", pgo_pub_seg)

    def test_pgo_verify_plan_fake_ninja_and_reset_allowlist(self) -> None:
        bash_bin = shutil.which("bash")
        if os.name == "nt":
            git_bash = Path(r"C:\Program Files\Git\bin\bash.exe")
            bash_bin = str(git_bash) if git_bash.is_file() else None
        if bash_bin is None:
            self.skipTest("PGO fake-ninja bash test requires a bash runtime")
        bash_probe = subprocess.run([bash_bin, "--version"], capture_output=True, text=True, timeout=5)
        if bash_probe.returncode != 0:
            self.skipTest("PGO fake-ninja bash test requires a working bash runtime")

        # Realistic --x265-12bit Pass 0: only these packages were actually
        # built (prefixes on disk). packages/x265.cmake also defines
        # x265-8+10bit / x265-10bit, but mpv does not depend on them, so
        # they have no prefix directory and must not become required
        # PGO targets merely because fake ninja lists them.
        hot = (
            "x265-10bit-lib", "x265-12bit-lib", "x265-8+10+12bit",
            "vmaf", "libplacebo", "ffmpeg", "mpv",
        )
        unused_x265 = ("x265-8+10bit", "x265-10bit")
        kept_steps = ("mkdir", "download", "update", "ci-checkout", "write-head", "force-meson-configure")
        deleted_steps = (
            "patch", "configure", "build", "install", "done", "remove-build", "delete-build",
            "strip", "strip-binary", "copy-binary", "move", "copy-package-dir",
            "postremovebuild", "removebuild", "delete-dir",
        )
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bdir = root / "build"
            prefix = root / "prefix"
            (bdir / "build.ninja").parent.mkdir(parents=True)
            (bdir / "build.ninja").write_text("# dummy build.ninja\n", encoding="utf-8", newline="\n")
            (bdir / "packages" / "CMakeFiles").mkdir(parents=True)
            (prefix / "ccache").mkdir(parents=True)
            (prefix / "ccache" / "ccache.conf").write_text('cache_dir = "/ccache"\n', encoding="utf-8", newline="\n")
            clang_bin = root / "clangroot" / "bin"
            clang_bin.mkdir(parents=True)
            (clang_bin / "x86_64-w64-mingw32-clang").write_text("#!/bin/bash\n# CI_PGO_CLANG_FLAGS hook\n", encoding="utf-8", newline="\n")
            (clang_bin / "x86_64-w64-mingw32-ld").write_text("#!/bin/bash\n# CI_PGO_LLD_FLAGS hook\n", encoding="utf-8", newline="\n")
            for pkg in (*hot, "xz"):
                pbuild = bdir / "packages" / f"{pkg}-prefix" / "src" / f"{pkg}-build"
                pbuild.mkdir(parents=True)
                (pbuild / "stale.o").write_text("stale\n", encoding="utf-8")
                (bdir / "packages" / "CMakeFiles" / f"{pkg}-complete").write_text("complete\n", encoding="utf-8")
                sdir = bdir / "packages" / f"{pkg}-prefix" / "src" / f"{pkg}-stamp"
                sdir.mkdir(parents=True)
                for step in (*kept_steps, *deleted_steps):
                    (sdir / f"{pkg}-{step}").write_text("ok\n", encoding="utf-8")
                (sdir / f"{pkg}-keep.cmake").write_text("keep\n", encoding="utf-8")
                (sdir / f"{pkg}-build.log").write_text("keep\n", encoding="utf-8")
                (sdir / f"{pkg}-notes.txt").write_text("keep\n", encoding="utf-8")
                (sdir / "HEAD").write_text("keep\n", encoding="utf-8")

            def stamp_plan(names: tuple[str, ...]) -> str:
                lines = [
                    f"[{i}/{len(names)}] cmake -E touch /work/build/packages/{name}-prefix/src/{name}-stamp/{name}-build\n"
                    for i, name in enumerate(names, start=1)
                ]
                return "".join(lines)

            good_v_names = tuple(name for name in hot if name != "vmaf")
            good_v = stamp_plan(good_v_names) + "[7/7] cmake -E touch /work/build/packages/CMakeFiles/mpv-complete\n"
            plans = {
                "good_v.txt": good_v,
                "good_plain.txt": (
                    "[1/4] Performing patch step for 'ffmpeg'\n"
                    "[2/4] cmake -E touch /work/build/packages/ffmpeg-prefix/src/ffmpeg-stamp/ffmpeg-patch\n"
                    "[3/4] Performing build step for 'vmaf'\n"
                    "[4/4] Completed 'mpv'\n"
                ),
                "empty.txt": "",
                "nowork.txt": "ninja: no work to do.\n",
                "bad_xz.txt": good_v + "[8/8] cmake -E touch /work/build/packages/xz-prefix/src/xz-stamp/xz-configure\n",
                "missing_mpv.txt": stamp_plan(tuple(name for name in good_v_names if name != "mpv")),
                "regen.txt": "[1/1] Re-running CMake --regenerate-during-build -S /work/src -B /work/build\n",
            }
            for fname, content in plans.items():
                (root / fname).write_text(content, encoding="utf-8", newline="\n")

            bash_test = r"""
              if command -v cygpath >/dev/null 2>&1; then
                TEST_REPO="$(cygpath -u "$TEST_REPO")"
                TEST_BUILD="$(cygpath -u "$TEST_BUILD")"
                TEST_PREFIX="$(cygpath -u "$TEST_PREFIX")"
                TEST_ROOT="$(cygpath -u "$TEST_ROOT")"
              fi
              source "$TEST_REPO/scripts/build-ci.sh"
              BUILD_DIR="$TEST_BUILD"
              MINGW_PREFIX="$TEST_PREFIX"
              ENABLE_VMAF=1
              CLANG_ROOT="$TEST_ROOT/clangroot"
              CROSS_CLANG="$CLANG_ROOT/bin/x86_64-w64-mingw32-clang"
              export CLANG_ROOT CROSS_CLANG
              export FAKE_COUNTER="$TEST_ROOT/refresh-count"
              ninja() {
                local _args=" $* " _p _c=0
                if [[ "$_args" == *" -t targets "* ]]; then
                  for _p in x265-10bit-lib x265-12bit-lib 'x265-8+10+12bit' 'x265-8+10bit' x265-10bit vmaf libplacebo ffmpeg mpv xz; do
                    printf 'packages/%s-prefix/src/%s-stamp/%s-build:\n' "$_p" "$_p" "$_p"
                  done
                  return 0
                fi
                if [[ "$_args" == *" -d explain "* ]]; then
                  echo "EXPLAIN-MARKER for: $*"
                  return 0
                fi
                if [[ "$_args" != *" -n "* && "$*" == *"build.ninja"* ]]; then
                  if [[ -f "$FAKE_COUNTER" ]]; then _c="$(cat "$FAKE_COUNTER")"; fi
                  _c=$((_c + 1))
                  printf '%s\n' "$_c" > "$FAKE_COUNTER"
                  echo "REFRESHED build.ninja"
                  return 0
                fi
                if [[ "$_args" == *" -v "* ]]; then
                  if [[ -f "$FAKE_COUNTER" && -n "${FAKE_PLAN_V_AFTER:-}" ]]; then
                    cat "$FAKE_PLAN_V_AFTER"
                  else
                    cat "$FAKE_PLAN_V"
                  fi
                  return 0
                fi
                if [[ -n "${FAKE_PLAIN_RC:-}" && "${FAKE_PLAIN_RC}" != "0" ]]; then
                  cat "$FAKE_PLAN_PLAIN"
                  return "$FAKE_PLAIN_RC"
                fi
                cat "$FAKE_PLAN_PLAIN"
                return 0
              }
              reset_hot_targets_for_pgo || exit 11
              echo "ACTIVE_TARGETS=${PGO_ACTIVE_TARGETS[*]}"
              [[ "${PGO_ACTIVE_TARGETS[*]}" == "x265-10bit-lib x265-12bit-lib x265-8+10+12bit vmaf libplacebo ffmpeg mpv" ]] || exit 28
              for _t in "${PGO_ACTIVE_TARGETS[@]}"; do
                [[ "$_t" != "x265-8+10bit" && "$_t" != "x265-10bit" ]] || exit 28
              done
              echo RESET_OK
              export FAKE_PLAN_V="$TEST_ROOT/good_v.txt"
              export FAKE_PLAN_V_AFTER="$TEST_ROOT/good_v.txt"
              export FAKE_PLAN_PLAIN="$TEST_ROOT/good_plain.txt"
              rm -f "$FAKE_COUNTER"
              if ! verify_pgo_ninja_plan >"$TEST_ROOT/out-good.txt" 2>&1; then cat "$TEST_ROOT/out-good.txt"; exit 12; fi
              cat "$TEST_ROOT/out-good.txt"
              export FAKE_PLAN_V="$TEST_ROOT/nowork.txt"
              export FAKE_PLAN_V_AFTER="$TEST_ROOT/nowork.txt"
              export FAKE_PLAN_PLAIN="$TEST_ROOT/nowork.txt"
              if verify_pgo_ninja_plan >"$TEST_ROOT/out-nowork.txt" 2>&1; then echo UNEXPECTED_OK_NOWORK; exit 13; fi
              cat "$TEST_ROOT/out-nowork.txt"
              grep -q "zero PGO hot targets" "$TEST_ROOT/out-nowork.txt" || exit 14
              grep -q "ninja: no work to do" "$TEST_ROOT/out-nowork.txt" || exit 15
              grep -q "EXPLAIN-MARKER" "$TEST_ROOT/out-nowork.txt" || exit 16
              grep -q "mpv-mkdir" "$TEST_ROOT/out-nowork.txt" || exit 17
              export FAKE_PLAN_V="$TEST_ROOT/bad_xz.txt"
              export FAKE_PLAN_V_AFTER="$TEST_ROOT/bad_xz.txt"
              export FAKE_PLAN_PLAIN="$TEST_ROOT/empty.txt"
              if verify_pgo_ninja_plan >"$TEST_ROOT/out-xz.txt" 2>&1; then echo UNEXPECTED_OK_XZ; exit 18; fi
              cat "$TEST_ROOT/out-xz.txt"
              grep -q "non-hot" "$TEST_ROOT/out-xz.txt" || exit 19
              grep -q "xz" "$TEST_ROOT/out-xz.txt" || exit 19
              export FAKE_PLAN_V="$TEST_ROOT/missing_mpv.txt"
              export FAKE_PLAN_V_AFTER="$TEST_ROOT/missing_mpv.txt"
              export FAKE_PLAN_PLAIN="$TEST_ROOT/empty.txt"
              if verify_pgo_ninja_plan >"$TEST_ROOT/out-miss.txt" 2>&1; then echo UNEXPECTED_OK_MISS; exit 20; fi
              cat "$TEST_ROOT/out-miss.txt"
              grep -q "missing required hot targets" "$TEST_ROOT/out-miss.txt" || exit 21
              grep -q "mpv" "$TEST_ROOT/out-miss.txt" || exit 21
              grep -q "EXPLAIN-MARKER" "$TEST_ROOT/out-miss.txt" || exit 22
              rm -f "$FAKE_COUNTER"
              export FAKE_PLAN_V="$TEST_ROOT/regen.txt"
              export FAKE_PLAN_V_AFTER="$TEST_ROOT/good_v.txt"
              export FAKE_PLAN_PLAIN="$TEST_ROOT/good_plain.txt"
              if ! verify_pgo_ninja_plan >"$TEST_ROOT/out-regen-ok.txt" 2>&1; then cat "$TEST_ROOT/out-regen-ok.txt"; exit 23; fi
              cat "$TEST_ROOT/out-regen-ok.txt"
              [[ -f "$FAKE_COUNTER" ]] || exit 24
              grep -q "refreshing build.ninja" "$TEST_ROOT/out-regen-ok.txt" || exit 25
              grep -q "Verified Ninja Pass 1 plan" "$TEST_ROOT/out-regen-ok.txt" || exit 25
              rm -f "$FAKE_COUNTER"
              export FAKE_PLAN_V="$TEST_ROOT/regen.txt"
              export FAKE_PLAN_V_AFTER="$TEST_ROOT/regen.txt"
              export FAKE_PLAN_PLAIN="$TEST_ROOT/empty.txt"
              if verify_pgo_ninja_plan >"$TEST_ROOT/out-regen-bad.txt" 2>&1; then echo UNEXPECTED_OK_REGEN; exit 26; fi
              cat "$TEST_ROOT/out-regen-bad.txt"
              grep -q "still requires CMake regeneration" "$TEST_ROOT/out-regen-bad.txt" || exit 27
              grep -q "Re-running CMake" "$TEST_ROOT/out-regen-bad.txt" || exit 27
              for _u in x265-8+10bit x265-10bit; do
                mkdir -p "$TEST_BUILD/packages/${_u}-prefix/src/${_u}-build" \
                         "$TEST_BUILD/packages/${_u}-prefix/src/${_u}-stamp" \
                         "$TEST_BUILD/packages/${_u}-prefix/tmp"
                : > "$TEST_BUILD/packages/${_u}-prefix/src/${_u}-stamp/${_u}-custominfo.txt"
                : > "$TEST_BUILD/packages/${_u}-prefix/tmp/${_u}-mkdirs.cmake"
                : > "$TEST_BUILD/packages/${_u}-prefix/tmp/${_u}-cfgcmd.txt"
              done
              PGO_ACTIVE_TARGETS=()
              resolve_pgo_active_targets
              echo "SKELETON_ACTIVE_TARGETS=${PGO_ACTIVE_TARGETS[*]}"
              [[ "${PGO_ACTIVE_TARGETS[*]}" == "x265-10bit-lib x265-12bit-lib x265-8+10+12bit vmaf libplacebo ffmpeg mpv" ]] || exit 29
              export FAKE_PLAN_V="$TEST_ROOT/good_v.txt"
              export FAKE_PLAN_V_AFTER="$TEST_ROOT/good_v.txt"
              export FAKE_PLAN_PLAIN="$TEST_ROOT/good_plain.txt"
              export FAKE_PLAIN_RC=0
              if ! verify_pgo_ninja_plan >"$TEST_ROOT/out-skeleton.txt" 2>&1; then cat "$TEST_ROOT/out-skeleton.txt"; exit 30; fi
              cat "$TEST_ROOT/out-skeleton.txt"
              echo SKELETON_VERIFY_OK
              export FAKE_PLAN_V="$TEST_ROOT/good_v.txt"
              export FAKE_PLAN_V_AFTER="$TEST_ROOT/good_v.txt"
              export FAKE_PLAN_PLAIN="$TEST_ROOT/nowork.txt"
              export FAKE_PLAIN_RC=7
              PGO_FAIL_REASON=""
              if verify_pgo_ninja_plan >"$TEST_ROOT/out-plain-fail.txt" 2>&1; then echo UNEXPECTED_OK_PLAIN_FAIL; exit 31; fi
              cat "$TEST_ROOT/out-plain-fail.txt"
              grep -q "non-verbose companion" "$TEST_ROOT/out-plain-fail.txt" || exit 32
              grep -q "EXPLAIN-MARKER" "$TEST_ROOT/out-plain-fail.txt" || exit 33
              [[ "$PGO_FAIL_REASON" == *"ninja -n mpv exit 7"* ]] || exit 34
              export FAKE_PLAIN_RC=0
              echo ALL_VERIFY_OK
              """
            res = subprocess.run(
                [bash_bin, "-c", bash_test],
                capture_output=True,
                text=True,
                env={
                    **os.environ,
                    "TEST_REPO": str(REPO_ROOT),
                    "TEST_BUILD": str(bdir),
                    "TEST_PREFIX": str(prefix),
                    "TEST_ROOT": str(root),
                },
            )
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            self.assertIn("RESET_OK", res.stdout)
            self.assertIn("ALL_VERIFY_OK", res.stdout)
            self.assertIn("Verified Ninja Pass 1 plan", res.stdout)
            expected_active = "x265-10bit-lib x265-12bit-lib x265-8+10+12bit vmaf libplacebo ffmpeg mpv"
            self.assertIn(f"ACTIVE_TARGETS={expected_active}", res.stdout)
            self.assertIn(f"SKELETON_ACTIVE_TARGETS={expected_active}", res.stdout)
            self.assertIn("SKELETON_VERIFY_OK", res.stdout)
            active_lines = [
                ln for ln in res.stdout.splitlines()
                if ln.startswith(("ACTIVE_TARGETS=", "SKELETON_ACTIVE_TARGETS="))
            ]
            self.assertEqual(len(active_lines), 2, res.stdout)
            for unused in unused_x265:
                for line in active_lines:
                    self.assertNotIn(unused, line.split("=", 1)[1].split())
                self.assertFalse((bdir / "packages" / "CMakeFiles" / f"{unused}-complete").exists(), unused)
            self.assertTrue((root / "refresh-count").is_file())
            self.assertEqual(
                (prefix / "ccache" / "ccache.conf").read_text(encoding="utf-8"),
                "cache_dir = /ccache\n",
            )
            for pkg in hot:
                sdir = bdir / "packages" / f"{pkg}-prefix" / "src" / f"{pkg}-stamp"
                bsub = bdir / "packages" / f"{pkg}-prefix" / "src" / f"{pkg}-build"
                self.assertTrue(bsub.is_dir(), pkg)
                self.assertEqual(list(bsub.iterdir()), [], pkg)
                self.assertFalse((bdir / "packages" / "CMakeFiles" / f"{pkg}-complete").exists(), pkg)
                for step in deleted_steps:
                    self.assertFalse((sdir / f"{pkg}-{step}").exists(), f"{pkg}-{step}")
                for step in kept_steps:
                    self.assertTrue((sdir / f"{pkg}-{step}").is_file(), f"{pkg}-{step}")
                for kept_file in (f"{pkg}-keep.cmake", f"{pkg}-build.log", f"{pkg}-notes.txt", "HEAD"):
                    self.assertTrue((sdir / kept_file).is_file(), f"{pkg}/{kept_file}")
            self.assertTrue((bdir / "packages" / "xz-prefix" / "src" / "xz-build" / "stale.o").is_file())
            self.assertTrue((bdir / "packages" / "CMakeFiles" / "xz-complete").is_file())

    def test_pgo_prepatch_order_and_ffmpeg_failfast(self) -> None:
        bash_bin = shutil.which("bash")
        if os.name == "nt":
            git_bash = Path(r"C:\Program Files\Git\bin\bash.exe")
            bash_bin = str(git_bash) if git_bash.is_file() else None
        if bash_bin is None:
            self.skipTest("PGO pre-patch bash test requires a bash runtime")
        bash_probe = subprocess.run([bash_bin, "--version"], capture_output=True, text=True, timeout=5)
        if bash_probe.returncode != 0:
            self.skipTest("PGO pre-patch bash test requires a working bash runtime")

        clean_meson = (
            "mpv = executable('mpv', main_fn_source, install: true)\n"
            "executable('mpv', wrapper_sources, c_args: ['-municode', '-Os'],\n"
            "           link_args: ['-municode', '-nostartfiles', '-nodefaultlibs'],\n"
            "           name_suffix: 'com', install: true)\n"
        )
        polluted_meson = clean_meson.replace("'-municode', '-Os'", "'-municode', '-Os', '-fno-profile-generate'")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bdir = root / "build"
            src_dir = root / "src"
            mpv_src = src_dir / "mpv"
            ffmpeg_src = src_dir / "ffmpeg"
            (bdir / "packages" / "mpv-prefix" / "src" / "mpv-stamp").mkdir(parents=True)
            (bdir / "packages" / "ffmpeg-prefix" / "src" / "ffmpeg-stamp").mkdir(parents=True)
            (bdir / "build.ninja").write_text("# dummy build.ninja\n", encoding="utf-8", newline="\n")
            mpv_src.mkdir(parents=True)
            ffmpeg_src.mkdir(parents=True)
            (mpv_src / "meson.build").write_text(polluted_meson, encoding="utf-8", newline="\n")
            (root / "clean_meson.build").write_text(clean_meson, encoding="utf-8", newline="\n")
            (ffmpeg_src / "configure").write_text("#!/bin/sh\necho base\n", encoding="utf-8", newline="\n")
            (root / "sample_ninja.log").write_text(
                "[1/5] Performing build step for 'vmaf'\n"
                "FAILED: packages/ffmpeg-prefix/src/ffmpeg-stamp/ffmpeg-configure /work/build/packages/ffmpeg-prefix/src/ffmpeg-stamp/ffmpeg-configure\n"
                "ninja: build stopped: subcommand failed.\n",
                encoding="utf-8",
                newline="\n",
            )
            runner = root / "mpv_patch_runner.sh"
            runner.write_text(
                '#!/usr/bin/env bash\n'
                'set -euo pipefail\n'
                'cp -f "$CLEAN_MESON" "$MPV_SRC/meson.build"\n'
                'python3 "$TEST_REPO/overlays/apply_overlay.py" --patch-mpv-com-cfg "$MPV_SRC"\n'
                'touch "$TEST_BUILD/packages/mpv-prefix/src/mpv-stamp/mpv-patch"\n',
                encoding="utf-8",
                newline="\n",
            )
            bash_test = r"""
              set -e
              if command -v cygpath >/dev/null 2>&1; then
                TEST_REPO="$(cygpath -u "$TEST_REPO")"
                TEST_BUILD="$(cygpath -u "$TEST_BUILD")"
                TEST_SRC="$(cygpath -u "$TEST_SRC")"
                TEST_ROOT="$(cygpath -u "$TEST_ROOT")"
              fi
              chmod +x "$TEST_ROOT/mpv_patch_runner.sh"
              source "$TEST_REPO/scripts/build-ci.sh"
              BUILD_DIR="$TEST_BUILD"
              SRC_DIR="$TEST_SRC"
              export TEST_REPO TEST_BUILD
              export CLEAN_MESON="$TEST_ROOT/clean_meson.build"
              export MPV_SRC="$TEST_SRC/mpv"
              export FAKE_MODE="ok"
              export FAKE_CMD=""
              ninja() {
                local _args=" $* "
                if [[ "$_args" == *" -t query "* ]]; then
                  if [[ "$FAKE_MODE" == "missing" ]]; then
                    echo "unknown target"
                    return 1
                  fi
                  echo "target: ok"
                  return 0
                fi
                if [[ "$_args" == *" -t commands -s "* ]]; then
                  printf '%s\n' "$FAKE_CMD"
                  return 0
                fi
                return 1
              }

              # 1. Pre-apply mpv-patch (which resets meson.build + applies CFG fix),
              #    then run patch_mpv_com_no_profile so both fixes coexist and stamp exists.
              FAKE_CMD="$TEST_ROOT/mpv_patch_runner.sh"
              PGO_FAIL_REASON=""
              reapply_pgo_hot_target_patch mpv || exit 11
              [[ -f "$BUILD_DIR/packages/mpv-prefix/src/mpv-stamp/mpv-patch" ]] || exit 12
              patch_mpv_com_no_profile "$MPV_SRC/meson.build" || exit 13
              grep -Fq -- '-Wl,-u,_load_config_used' "$MPV_SRC/meson.build" || exit 14
              grep -Fq -- '-fno-profile-generate' "$MPV_SRC/meson.build" || exit 15
              echo MPV_ORDER_OK

              # 2. Negative guards for reapply_pgo_hot_target_patch
              MARKER="$TEST_ROOT/should-not-run"
              rm -f "$MARKER"
              FAKE_MODE="missing"
              PGO_FAIL_REASON=""
              if reapply_pgo_hot_target_patch ffmpeg >/dev/null 2>&1; then exit 16; fi
              [[ "$PGO_FAIL_REASON" == *"target missing in build.ninja"* ]] || exit 17

              FAKE_MODE="ok"
              FAKE_CMD="$(printf 'touch "%s"\necho second' "$MARKER")"
              PGO_FAIL_REASON=""
              if reapply_pgo_hot_target_patch ffmpeg >/dev/null 2>&1; then exit 18; fi
              [[ ! -e "$MARKER" ]] || exit 19
              [[ "$PGO_FAIL_REASON" == *"unexpected multi-step command"* ]] || exit 20

              FAKE_CMD="touch \"$MARKER\" && cmake -E touch packages/xz-prefix/src/xz-stamp/xz-patch"
              PGO_FAIL_REASON=""
              if reapply_pgo_hot_target_patch ffmpeg >/dev/null 2>&1; then exit 21; fi
              [[ ! -e "$MARKER" ]] || exit 22
              [[ "$PGO_FAIL_REASON" == *"unexpected packages (xz)"* ]] || exit 23

              FAKE_CMD="touch \"$MARKER\" && cmake --regenerate-during-build"
              PGO_FAIL_REASON=""
              if reapply_pgo_hot_target_patch ffmpeg >/dev/null 2>&1; then exit 24; fi
              [[ ! -e "$MARKER" ]] || exit 25
              [[ "$PGO_FAIL_REASON" == *"requires CMake regeneration"* ]] || exit 26
              echo PATCH_GUARDS_OK

              # 3. Fail-fast verify_pgo_ffmpeg_patch checks
              CFG_IMPL="$BUILD_DIR/packages/ffmpeg-prefix/src/ffmpeg-stamp/ffmpeg-configure--impl.cmake"
              echo 'set(cmd --enable-libvvdec)' > "$CFG_IMPL"
              PGO_FAIL_REASON=""
              if verify_pgo_ffmpeg_patch >/dev/null 2>&1; then exit 27; fi
              [[ "$PGO_FAIL_REASON" == "ffmpeg-patch verification failed: --enable-libvvdec missing from configure" ]] || exit 28
              echo '  --enable-libvvdec enable vvdec' >> "$SRC_DIR/ffmpeg/configure"
              PGO_FAIL_REASON=""
              verify_pgo_ffmpeg_patch || exit 29
              echo 'set(cmd --enable-gpl)' > "$CFG_IMPL"
              echo '#!/bin/sh' > "$SRC_DIR/ffmpeg/configure"
              verify_pgo_ffmpeg_patch || exit 30
              echo FFMPEG_FAILFAST_OK

              # 4. FAILED: target extraction matches Ninja log format
              ft="$(awk '/^FAILED:/ { print $2; exit }' "$TEST_ROOT/sample_ninja.log")"
              [[ "$ft" == "packages/ffmpeg-prefix/src/ffmpeg-stamp/ffmpeg-configure" ]] || exit 31
              echo FAILED_TARGET_OK

              # 5. extract_pgo_error_tail & failing patch error_tail capture
              DUMP_SAMPLE="$(printf '%s\n' \
                '--- [FAILED TARGET] Tail of /work/ffmpeg-configure-out.log ---' \
                'Unknown option "--enable-libvvdec".' \
                'See /work/src/ffmpeg/configure --help for available options.' \
                '--- [FAILED TARGET] Tail of /work/ffmpeg-configure-err.log ---' \
                'Command failed (1)')"
              tail_sec="$(extract_pgo_error_tail "$DUMP_SAMPLE" "$TEST_ROOT/sample_ninja.log")"
              [[ "$tail_sec" == *"--- [FAILED TARGET] Tail of /work/ffmpeg-configure-out.log ---"* ]] || exit 32
              [[ "$tail_sec" == *'Unknown option "--enable-libvvdec".'* ]] || exit 33
              [[ "$tail_sec" == *"Command failed (1)"* ]] || exit 34

              tail_fb="$(extract_pgo_error_tail "" "$TEST_ROOT/sample_ninja.log")"
              [[ "$tail_fb" == *"FAILED: packages/ffmpeg-prefix/src/ffmpeg-stamp/ffmpeg-configure"* ]] || exit 35

              FAKE_MODE="ok"
              FAKE_CMD='echo BOOM_PATCH_ERROR_LINE >&2; exit 1'
              PGO_FAIL_REASON=""
              PGO_FAIL_ERROR_TAIL=""
              if reapply_pgo_hot_target_patch ffmpeg >/dev/null 2>&1; then exit 36; fi
              [[ "$PGO_FAIL_REASON" == "ffmpeg-patch failed before Pass 1 build" ]] || exit 37
              [[ "$PGO_FAIL_ERROR_TAIL" == *"BOOM_PATCH_ERROR_LINE"* ]] || exit 38
              echo ERROR_TAIL_OK
            """
            res = subprocess.run(
                [bash_bin, "-c", bash_test],
                capture_output=True,
                text=True,
                env={
                    **os.environ,
                    "TEST_REPO": str(REPO_ROOT),
                    "TEST_BUILD": str(bdir),
                    "TEST_SRC": str(src_dir),
                    "TEST_ROOT": str(root),
                },
            )
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            for token in ("MPV_ORDER_OK", "PATCH_GUARDS_OK", "FFMPEG_FAILFAST_OK", "FAILED_TARGET_OK", "ERROR_TAIL_OK"):
                self.assertIn(token, res.stdout)

    def test_compat_patch_reapply_after_reset_head_with_untracked_files(self) -> None:
        import contextlib
        import io

        sys.path.insert(0, str(REPO_ROOT / "overlays"))
        import apply_compat_fixes  # type: ignore

        git_bin = shutil.which("git")
        if git_bin is None:
            self.skipTest("git is required for patch idempotency test")

        # Sub-test 5A: REAL overlays/patches/v9-libvvdec.patch applied -> reset --hard (leaving untracked libvvdec.c) -> re-applied via git apply
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "ffmpeg"
            (repo / "libavcodec").mkdir(parents=True)

            def build_padded(hunks: list[tuple[int, list[str]]], total: int) -> str:
                lines = [f"/* pad {i} */" for i in range(1, total + 1)]
                for start_line, body in hunks:
                    for offset, text in enumerate(body):
                        lines[start_line - 1 + offset] = text
                return "\n".join(lines) + "\n"

            configure_txt = build_padded(
                [
                    (296, [
                        "External library support:",
                        "                           native implementation exists [no]",
                        "  --enable-libvpx          enable VP8 and VP9 de/encoding via libvpx [no]",
                        "  --enable-libvvenc        enable H.266/VVC encoding via vvenc [no]",
                        "  --enable-libwebp         enable WebP encoding via libwebp [no]",
                        "  --enable-libx264         enable H.264 encoding via x264 [no]",
                        "  --enable-libx265         enable HEVC encoding via x265 [no]",
                    ]),
                    (2139, [
                        "    libvorbis",
                        "    libvpx",
                        "    libvvenc",
                        "    libwebp",
                        "    libxevd",
                        "    libxevdb",
                    ]),
                    (3881, [
                        'libvpx_vp8_encoder_deps="libvpx"',
                        'libvpx_vp9_decoder_deps="libvpx"',
                        'libvpx_vp9_encoder_deps="libvpx"',
                        'libvvenc_encoder_deps="libvvenc"',
                        'libwebp_encoder_deps="libwebp"',
                        'libwebp_anim_encoder_deps="libwebp"',
                        'libx262_encoder_deps="libx262"',
                    ]),
                    (7484, [
                        "}",
                        "",
                        'enabled libvvenc          && require_pkg_config libvvenc "libvvenc >= 1.6.1" "vvenc/vvenc.h" vvenc_get_version',
                        "enabled libwebp           && {",
                        "    enabled libwebp_encoder      && require_pkg_config libwebp \"libwebp >= 0.2.0\" webp/encode.h WebPGetEncoderVersion",
                        "    enabled libwebp_anim_encoder && check_pkg_config libwebp_anim_encoder \"libwebpmux >= 0.4.0\" webp/mux.h WebPAnimEncoderOptionsInit; }",
                    ]),
                ],
                total=7495,
            )
            makefile_txt = build_padded(
                [(1216, [
                    "OBJS-$(CONFIG_LIBVPX_VP8_ENCODER)         += libvpxenc.o",
                    "OBJS-$(CONFIG_LIBVPX_VP9_DECODER)         += libvpxdec.o",
                    "OBJS-$(CONFIG_LIBVPX_VP9_ENCODER)         += libvpxenc.o",
                    "OBJS-$(CONFIG_LIBVVENC_ENCODER)           += libvvenc.o",
                    "OBJS-$(CONFIG_LIBWEBP_ENCODER)            += libwebpenc_common.o libwebpenc.o",
                    "OBJS-$(CONFIG_LIBWEBP_ANIM_ENCODER)       += libwebpenc_common.o libwebpenc_animencoder.o",
                    "OBJS-$(CONFIG_LIBX262_ENCODER)            += libx264.o",
                ])],
                total=1226,
            )
            allcodecs_txt = build_padded(
                [(814, [
                    "extern const FFCodec ff_libvpx_vp8_decoder;",
                    "extern const FFCodec ff_libvpx_vp9_encoder;",
                    "extern const FFCodec ff_libvpx_vp9_decoder;",
                    "extern const FFCodec ff_libvvenc_encoder;",
                    "/* preferred over libwebp */",
                    "extern const FFCodec ff_libwebp_anim_encoder;",
                    "extern const FFCodec ff_libwebp_encoder;",
                ])],
                total=824,
            )
            (repo / "configure").write_text(configure_txt, encoding="utf-8", newline="\n")
            (repo / "libavcodec" / "Makefile").write_text(makefile_txt, encoding="utf-8", newline="\n")
            (repo / "libavcodec" / "allcodecs.c").write_text(allcodecs_txt, encoding="utf-8", newline="\n")

            subprocess.run([git_bin, "-C", str(repo), "init", "-q"], check=True)
            subprocess.run([git_bin, "-C", str(repo), "config", "user.name", "Test"], check=True)
            subprocess.run([git_bin, "-C", str(repo), "config", "user.email", "test@local"], check=True)
            subprocess.run([git_bin, "-C", str(repo), "add", "."], check=True)
            subprocess.run([git_bin, "-C", str(repo), "commit", "-q", "-m", "base"], check=True)

            buf1 = io.StringIO()
            with contextlib.redirect_stdout(buf1):
                apply_compat_fixes.patch_ffmpeg_vvdec(repo)
            self.assertIn("via git apply", buf1.getvalue())
            self.assertIn("--enable-libvvdec", (repo / "configure").read_text(encoding="utf-8"))
            self.assertTrue((repo / "libavcodec" / "libvvdec.c").is_file())

            # Idempotent while already applied
            buf2 = io.StringIO()
            with contextlib.redirect_stdout(buf2):
                apply_compat_fixes.patch_ffmpeg_vvdec(repo)
            self.assertIn("already applied", buf2.getvalue())

            # Simulate reset_head.sh (git reset --hard without git clean -fd)
            subprocess.run([git_bin, "-C", str(repo), "reset", "--hard", "HEAD", "-q"], check=True)
            self.assertNotIn("libvvdec", (repo / "configure").read_text(encoding="utf-8"))
            self.assertTrue((repo / "libavcodec" / "libvvdec.c").is_file())

            # Must cleanly re-apply via git apply despite leftover untracked libavcodec/libvvdec.c
            buf3 = io.StringIO()
            with contextlib.redirect_stdout(buf3):
                apply_compat_fixes.patch_ffmpeg_vvdec(repo)
            self.assertIn("via git apply", buf3.getvalue())
            self.assertIn("--enable-libvvdec", (repo / "configure").read_text(encoding="utf-8"))
            self.assertTrue((repo / "libavcodec" / "libvvdec.c").is_file())

        # Sub-test 5B: overlays/safe_git_patch.sh re-applies patch adding a new file even when untracked remnant exists
        bash_bin = shutil.which("bash")
        if os.name == "nt":
            git_bash = Path(r"C:\Program Files\Git\bin\bash.exe")
            bash_bin = str(git_bash) if git_bash.is_file() else None
        if bash_bin is None:
            self.skipTest("safe_git_patch bash test requires a bash runtime")
        bash_probe = subprocess.run([bash_bin, "--version"], capture_output=True, text=True, timeout=5)
        if bash_probe.returncode != 0:
            self.skipTest("safe_git_patch bash test requires a working bash runtime")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = root / "demo"
            patch_dir = root / "patches"
            repo.mkdir()
            patch_dir.mkdir()
            (repo / "foo.txt").write_text("line1\nline2\n", encoding="utf-8", newline="\n")
            subprocess.run([git_bin, "-C", str(repo), "init", "-q"], check=True)
            subprocess.run([git_bin, "-C", str(repo), "config", "user.name", "Test"], check=True)
            subprocess.run([git_bin, "-C", str(repo), "config", "user.email", "test@local"], check=True)
            subprocess.run([git_bin, "-C", str(repo), "add", "."], check=True)
            subprocess.run([git_bin, "-C", str(repo), "commit", "-q", "-m", "init"], check=True)
            base_sha = subprocess.check_output([git_bin, "-C", str(repo), "rev-parse", "HEAD"], text=True).strip()

            (repo / "foo.txt").write_text("line1\nline2 patched\n", encoding="utf-8", newline="\n")
            (repo / "new_helper.c").write_text("int helper(void) { return 42; }\n", encoding="utf-8", newline="\n")
            subprocess.run([git_bin, "-C", str(repo), "add", "."], check=True)
            subprocess.run([git_bin, "-C", str(repo), "commit", "-q", "-m", "add helper"], check=True)
            patch_content = subprocess.check_output(
                [git_bin, "-C", str(repo), "format-patch", "-1", "--stdout", "HEAD"],
                text=True,
            )
            patch_file = patch_dir / "demo-0001-add-file.patch"
            patch_file.write_text(patch_content, encoding="utf-8", newline="\n")

            # Reset to base, apply via git apply (leaving new_helper.c untracked), then reset --hard (simulating reset_head.sh)
            subprocess.run([git_bin, "-C", str(repo), "reset", "--hard", base_sha, "-q"], check=True)
            subprocess.run([git_bin, "-C", str(repo), "clean", "-fdq"], check=True)
            subprocess.run([git_bin, "-C", str(repo), "apply", "--whitespace=fix", str(patch_file)], check=True)
            subprocess.run([git_bin, "-C", str(repo), "reset", "--hard", "HEAD", "-q"], check=True)
            self.assertNotIn("patched", (repo / "foo.txt").read_text(encoding="utf-8"))
            self.assertTrue((repo / "new_helper.c").is_file())

            run_safe = r"""
              set -e
              if command -v cygpath >/dev/null 2>&1; then
                TEST_REPO="$(cygpath -u "$TEST_REPO")"
                DEMO_SRC="$(cygpath -u "$DEMO_SRC")"
                PATCH_DIR="$(cygpath -u "$PATCH_DIR")"
              fi
              bash "$TEST_REPO/overlays/safe_git_patch.sh" "$DEMO_SRC" "$PATCH_DIR" demo
              bash "$TEST_REPO/overlays/safe_git_patch.sh" "$DEMO_SRC" "$PATCH_DIR" demo
            """
            env = {**os.environ, "TEST_REPO": str(REPO_ROOT), "DEMO_SRC": str(repo), "PATCH_DIR": str(patch_dir)}
            r1 = subprocess.run([bash_bin, "-c", run_safe], capture_output=True, text=True, env=env)
            self.assertEqual(r1.returncode, 0, r1.stdout + r1.stderr)
            self.assertIn("patched", (repo / "foo.txt").read_text(encoding="utf-8"))
            self.assertTrue((repo / "new_helper.c").is_file())
            self.assertIn("Already applied in HEAD", r1.stdout)

            # Reset back to initial commit (leaving untracked new_helper.c) and re-run once more
            subprocess.run([git_bin, "-C", str(repo), "reset", "--hard", base_sha, "-q"], check=True)
            (repo / "new_helper.c").write_text("stale untracked\n", encoding="utf-8", newline="\n")
            r2 = subprocess.run([bash_bin, "-c", run_safe], capture_output=True, text=True, env=env)
            self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
            self.assertIn("patched", (repo / "foo.txt").read_text(encoding="utf-8"))
            self.assertIn("return 42;", (repo / "new_helper.c").read_text(encoding="utf-8"))

    def test_safe_make_and_libzvbi_parallel_race_fixes(self) -> None:
        sys.path.insert(0, str(REPO_ROOT / "overlays"))
        import apply_compat_fixes  # type: ignore

        with tempfile.TemporaryDirectory() as tmp:
            troot = Path(tmp)
            # 1. patch_libzvbi_source: isolates shared xbmfont-tmp per target & is idempotent
            zvbi_src = troot / "zvbi"
            (zvbi_src / "src").mkdir(parents=True)
            mk_am = zvbi_src / "src" / "Makefile.am"
            mk_am.write_text(
                "ccfont2.xbm: xbmfont.c ccfont2.glyphs\n"
                "\t$(CC_FOR_BUILD) $(CFLAGS_FOR_BUILD) -o xbmfont-tmp $(srcdir)/xbmfont.c\n"
                "\t./xbmfont-tmp < $(srcdir)/ccfont2.glyphs > $@.tmp\n"
                "\tmv $@.tmp $@\n"
                "\trm -f xbmfont-tmp xbmfont-tmp.exe\n"
                "\n"
                "wstfont2.xbm: xbmfont.c wstfont2.glyphs\n"
                "\t$(CC_FOR_BUILD) $(CFLAGS_FOR_BUILD) -o xbmfont-tmp $(srcdir)/xbmfont.c\n"
                "\t./xbmfont-tmp < $(srcdir)/wstfont2.glyphs > $@.tmp\n"
                "\tmv $@.tmp $@\n"
                "\trm -f xbmfont-tmp xbmfont-tmp.exe\n"
                "\n"
                "CLEANFILES = ccfont2.xbm.tmp wstfont2.xbm.tmp xbmfont-tmp xbmfont-tmp.exe\n",
                encoding="utf-8",
                newline="\n",
            )
            apply_compat_fixes.patch_libzvbi_source(zvbi_src)
            patched_am = mk_am.read_text(encoding="utf-8")
            self.assertEqual(patched_am.count("-o xbmfont-$@-tmp "), 2)
            self.assertEqual(patched_am.count("./xbmfont-$@-tmp "), 2)
            self.assertEqual(patched_am.count("rm -f xbmfont-$@-tmp xbmfont-$@-tmp.exe"), 2)
            self.assertIn("CLEANFILES = ccfont2.xbm.tmp wstfont2.xbm.tmp xbmfont-tmp xbmfont-tmp.exe", patched_am)
            # Second run must be a no-op
            apply_compat_fixes.patch_libzvbi_source(zvbi_src)
            self.assertEqual(mk_am.read_text(encoding="utf-8"), patched_am)
            # Upstream-fixed Makefile.am without xbmfont-tmp must be a clean no-op
            mk_am_fixed = "ccfont2.xbm: xbmfont.c\n\t./gen-ccfont > $@\n"
            mk_am.write_text(mk_am_fixed, encoding="utf-8", newline="\n")
            apply_compat_fixes.patch_libzvbi_source(zvbi_src)
            self.assertEqual(mk_am.read_text(encoding="utf-8"), mk_am_fixed)

            # 2. Direct make -j${MAKEJOBS} rewrite (e.g. x264.cmake) is idempotent
            mock_repo = troot / "mock-repo"
            (mock_repo / "packages").mkdir(parents=True)
            (mock_repo / "CMakeLists.txt").write_text(
                "set(MAKE ${EXEC} make -j${MAKEJOBS})\n",
                encoding="utf-8",
                newline="\n",
            )
            x264_cmake = mock_repo / "packages" / "x264.cmake"
            x264_cmake.write_text(
                "ExternalProject_Add(x264\n"
                "    BUILD_COMMAND ${EXEC} LTO=0 make -j${MAKEJOBS}\n"
                "    INSTALL_COMMAND ${MAKE} install\n"
                ")\n",
                encoding="utf-8",
                newline="\n",
            )
            old_env = os.environ.get("ENABLE_EXTRA_CODECS")
            os.environ["ENABLE_EXTRA_CODECS"] = "0"
            try:
                for _ in range(2):
                    apply_compat_fixes.patch_packages(mock_repo / "packages", license_mode="gpl")
            finally:
                if old_env is None:
                    os.environ.pop("ENABLE_EXTRA_CODECS", None)
                else:
                    os.environ["ENABLE_EXTRA_CODECS"] = old_env
            x264_txt = x264_cmake.read_text(encoding="utf-8")
            self.assertEqual(x264_txt.count("safe_make.sh -j${MAKEJOBS}"), 1)
            self.assertIn("BUILD_COMMAND ${EXEC} LTO=0 bash ", x264_txt)
            self.assertIn("INSTALL_COMMAND ${MAKE} install", x264_txt)
            self.assertEqual((mock_repo / "CMakeLists.txt").read_text(encoding="utf-8").count("safe_make.sh"), 1)

            # 3. Runtime behavior of overlays/safe_make.sh across all 9 scenarios
            bash_bin = shutil.which("bash")
            if os.name == "nt":
                git_bash = Path(r"C:\Program Files\Git\bin\bash.exe")
                bash_bin = str(git_bash) if git_bash.is_file() else None
            if bash_bin is None:
                self.skipTest("safe_make.sh runtime test requires a bash runtime")
            bash_probe = subprocess.run([bash_bin, "--version"], capture_output=True, text=True, timeout=5)
            if bash_probe.returncode != 0:
                self.skipTest("safe_make.sh runtime test requires a working bash runtime")

            mock_make = troot / "mock_make.sh"
            mock_make.write_text(
                '#!/usr/bin/env bash\n'
                'set -euo pipefail\n'
                'c=0\n'
                'if [[ -f "$MOCK_COUNT" ]]; then c="$(cat "$MOCK_COUNT")"; fi\n'
                'c=$((c + 1))\n'
                'printf "%s" "$c" > "$MOCK_COUNT"\n'
                '{\n'
                '  printf "CALL%d:" "$c"\n'
                '  for a in "$@"; do printf "<%s>" "$a"; done\n'
                '  printf "|MF:%s\\n" "${MAKEFLAGS:-}"\n'
                '} >> "$MOCK_LOG"\n'
                'rc_key="MOCK_RC_${c}"\n'
                'if [[ $c == 1 ]]; then printf "%s\\n" "${MOCK_ERROR:-}" >&2; fi\n'
                'exit "${!rc_key:-0}"\n',
                encoding="utf-8",
                newline="\n",
            )
            bash_test = r"""
              set -euo pipefail
              if command -v cygpath >/dev/null 2>&1; then
                TEST_REPO="$(cygpath -u "$TEST_REPO")"
                TEST_ROOT="$(cygpath -u "$TEST_ROOT")"
              fi
              SAFE_MAKE="$TEST_REPO/overlays/safe_make.sh"
              export CI_SAFE_MAKE_BIN="$TEST_ROOT/mock_make.sh"
              chmod +x "$CI_SAFE_MAKE_BIN"
              export MOCK_LOG="$TEST_ROOT/calls.log"
              export MOCK_COUNT="$TEST_ROOT/calls.cnt"
              reset_mock() { rm -f "$MOCK_LOG" "$MOCK_COUNT"; }

              # Case 1: normal -j4 pass (1 call, exit 0)
              reset_mock
              MOCK_RC_1=0 bash "$SAFE_MAKE" -j4
              [[ "$(cat "$MOCK_COUNT")" == "1" ]] || exit 11
              grep -Fq 'CALL1:<--eval=.DELETE_ON_ERROR:><-j4>' "$MOCK_LOG" || exit 12

              # Case 2: parallel race recovery (-j4 rc=2 -> -j1 rc=0; preserves -C dir, CFLAGS=..., empty SHARED_LIB=)
              reset_mock
              err2="$(MOCK_ERROR='generator: Text file busy' MOCK_RC_1=2 MOCK_RC_2=0 bash "$SAFE_MAKE" -j4 -C dir CFLAGS=-D_FORTIFY_SOURCE=0 SHARED_LIB= 2>&1)"
              [[ "$(cat "$MOCK_COUNT")" == "2" ]] || exit 21
              grep -Fq 'CALL1:<--eval=.DELETE_ON_ERROR:><-j4><-C><dir><CFLAGS=-D_FORTIFY_SOURCE=0><SHARED_LIB=>' "$MOCK_LOG" || exit 22
              grep -Fq 'CALL2:<--eval=.DELETE_ON_ERROR:><-B><-j1><-C><dir><CFLAGS=-D_FORTIFY_SOURCE=0><SHARED_LIB=>' "$MOCK_LOG" || exit 23
              [[ "$err2" == *"Serial -j1 retry succeeded"* ]] || exit 24

              # Case 3: deterministic failures never become successful stale builds.
              for msg in '' 'fatal error: bad source' 'Killed' 'No space left on device' $'Text file busy\nerror: bad source'; do
                  reset_mock
                  rc3=0; MOCK_ERROR="$msg" MOCK_RC_1=2 MOCK_RC_2=0 bash "$SAFE_MAKE" -j4 2>/dev/null || rc3=$?
                  [[ "$rc3" -eq 2 && "$(cat "$MOCK_COUNT")" == "1" ]] || exit 31
              done
              reset_mock
              rc3=0; MOCK_ERROR=ETXTBSY MOCK_RC_1=2 MOCK_RC_2=17 bash "$SAFE_MAKE" -j4 2>/dev/null || rc3=$?
              [[ "$rc3" -eq 17 && "$(cat "$MOCK_COUNT")" == "2" ]] || exit 32
              reset_mock
              rc3=0; CI_SAFE_MAKE_NO_RETRY=1 MOCK_ERROR=ETXTBSY MOCK_RC_1=2 bash "$SAFE_MAKE" -j4 2>/dev/null || rc3=$?
              [[ "$rc3" -eq 2 && "$(cat "$MOCK_COUNT")" == "1" ]] || exit 33

              # Case 4: signal/OOM death (rc=137; NO retry, 1 call only)
              reset_mock
              rc4=0; MOCK_RC_1=137 bash "$SAFE_MAKE" -j4 2>/dev/null || rc4=$?
              [[ "$rc4" -eq 137 && "$(cat "$MOCK_COUNT")" == "1" ]] || exit 41

              # Case 5: pure install* targets serialize directly to -j1 (1 call each)
              for spec in "-j4 install" "-j4 install_sw" "-j4 -C libtwolame install" "-j4 install-pkgconfigDATA"; do
                reset_mock
                # shellcheck disable=SC2086
                MOCK_RC_1=0 bash "$SAFE_MAKE" $spec
                [[ "$(cat "$MOCK_COUNT")" == "1" ]] || { echo "CASE5_CNT:$spec"; exit 51; }
                grep -Fq 'CALL1:<-j1>' "$MOCK_LOG" || { echo "CASE5_J1:$spec:$(cat "$MOCK_LOG")"; exit 52; }
              done

              # Case 6: non-install and mixed targets stay parallel (-j4 on try 1)
              for spec in "-j4 build_sw" "-j4 all install"; do
                reset_mock
                # shellcheck disable=SC2086
                MOCK_RC_1=0 bash "$SAFE_MAKE" $spec
                [[ "$(cat "$MOCK_COUNT")" == "1" ]] || exit 61
                grep -Fq '<-j4>' "$MOCK_LOG" || { echo "CASE6_J4:$spec:$(cat "$MOCK_LOG")"; exit 62; }
              done

              # Case 7: already-serial (-j1 and -j4 -j1) failing with rc=2 do NOT retry
              for spec in "-j1" "-j4 -j1"; do
                reset_mock
                rc7=0
                # shellcheck disable=SC2086
                MOCK_RC_1=2 bash "$SAFE_MAKE" $spec 2>/dev/null || rc7=$?
                [[ "$rc7" -eq 2 && "$(cat "$MOCK_COUNT")" == "1" ]] || { echo "CASE7:$spec:$rc7:$(cat "$MOCK_COUNT")"; exit 71; }
              done

              # Case 8: re-entrancy guard passes straight through (1 call only)
              reset_mock
              rc8=0; CI_SAFE_MAKE_ACTIVE=1 MOCK_RC_1=2 bash "$SAFE_MAKE" -j4 || rc8=$?
              [[ "$rc8" -eq 2 && "$(cat "$MOCK_COUNT")" == "1" ]] || exit 81

              # Case 9: MAKEFLAGS jobserver/-j4 stripped on serial -j1 retry while preserving -w
              reset_mock
              MAKEFLAGS="--jobserver-auth=3,4 -j4 -w" MOCK_ERROR=ETXTBSY MOCK_RC_1=2 MOCK_RC_2=0 bash "$SAFE_MAKE" -j4 2>/dev/null
              [[ "$(cat "$MOCK_COUNT")" == "2" ]] || exit 91
              call2="$(grep '^CALL2:' "$MOCK_LOG")"
              [[ "$call2" != *"--jobserver-auth"* && "$call2" != *"-j4"* && "$call2" == *"|MF:-w" ]] || { echo "CASE9:$call2"; exit 92; }

              echo SAFE_MAKE_ALL_9_OK
            """
            res = subprocess.run(
                [bash_bin, "-c", bash_test],
                capture_output=True,
                text=True,
                env={**os.environ, "TEST_REPO": str(REPO_ROOT), "TEST_ROOT": str(troot)},
            )
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            self.assertIn("SAFE_MAKE_ALL_9_OK", res.stdout)

    def test_phase1_speedups_and_cache_hygiene_contracts(self) -> None:
        build_ci = (REPO_ROOT / "scripts" / "build-ci.sh").read_text(encoding="utf-8")
        daily_yml = (REPO_ROOT / ".github" / "workflows" / "daily-build.yml").read_text(encoding="utf-8")

        # build-ci.sh contracts
        self.assertIn('CARGO_CACHE_DIR="${CARGO_CACHE_DIR:-}"', build_ci)
        self.assertIn("--cargo-cache-dir", build_ci)
        self.assertIn('for dir in "$OUT_DIR" "$CCACHE_DIR" "${CARGO_CACHE_DIR:-}" "${PGO_OUT_DIR:-}"; do', build_ci)
        self.assertIn('export CCACHE_COMPRESS="${CCACHE_COMPRESS:-1}"', build_ci)
        self.assertIn('export CCACHE_COMPRESSLEVEL="${CCACHE_COMPRESSLEVEL:-6}"', build_ci)
        self.assertIn('ln -sfn "$CARGO_CACHE_DIR/registry" "$RUSTUP_DIR/.cargo/registry"', build_ci)
        self.assertIn('ln -sfn "$CARGO_CACHE_DIR/git" "$RUSTUP_DIR/.cargo/git"', build_ci)
        self.assertIn("archive_stage_zip()", build_ci)
        self.assertIn("7z a -tzip -mx=7 -mmt=on -bd", build_ci)
        self.assertIn("zip -9 -r -q", build_ci)

        # daily-build.yml contracts
        free_marker = "- name: Free runner disk space"
        free_start = daily_yml.index(free_marker)
        free_section = daily_yml[free_start:].split("\n      - name:", 1)[0]
        for req_path in (
            "/usr/share/dotnet",
            "/usr/local/lib/android",
            "/opt/ghc",
            "/usr/local/share/boost",
            "/usr/local/.ghcup",
        ):
            self.assertIn(req_path, free_section)
        self.assertIn('workers=1', free_section)
        self.assertNotIn('xargs', free_section)
        self.assertIn('sudo rm -rf -- "$path"', free_section)
        self.assertIn('exit "$cleanup_rc"', free_section)
        self.assertIn('elapsed_s=%s exit=%s', free_section)
        self.assertLess(daily_yml.index("scripts/build_metrics.py runner"), free_start)
        self.assertIn("steps.restore-ccache.outputs.cache-matched-key", daily_yml)
        self.assertIn("source_run_id=", daily_yml)
        self.assertIn("start_build_metrics main", build_ci)
        self.assertIn("finish_build_metrics main", build_ci)
        self.assertIn("start_build_metrics pgo-gen", build_ci)
        self.assertIn("finish_build_metrics pgo-gen", build_ci)
        self.assertNotIn("ccache --zero-stats", build_ci)

        self.assertIn("- name: Restore Cargo registry cache (${{ matrix.arch }})", daily_yml)
        self.assertIn("cargo-registry-${{ matrix.arch }}-run-${{ github.run_id }}", daily_yml)
        self.assertIn('-v "/tmp/cargo-cache:/cargo-cache"', daily_yml)
        self.assertIn("--cargo-cache-dir /cargo-cache", daily_yml)
        self.assertNotIn("--top-jobs", daily_yml)
        self.assertIn('PROFILE_ARGS+=(--top-jobs "$USER_TOP_JOBS_OVERRIDE")', build_ci)
        self.assertIn("- name: Prepare and check Cargo registry cache (${{ matrix.arch }})", daily_yml)
        self.assertIn("rm -rf /tmp/cargo-cache/registry/src /tmp/cargo-cache/git/checkouts", daily_yml)
        self.assertIn("- name: Save Cargo registry cache (${{ matrix.arch }})", daily_yml)

        release_seg = daily_yml.split("\n  release:\n", 1)[1]
        delete_art_pos = release_seg.index("- name: Delete superseded build artifacts")
        prune_cache_pos = release_seg.index("- name: Prune superseded Actions caches")
        self.assertLess(delete_art_pos, prune_cache_pos)
        prune_seg = release_seg[prune_cache_pos:]
        self.assertIn("actions/caches?per_page=100", prune_seg)
        self.assertIn("actions/caches/${cache_id}", prune_seg)
        self.assertIn("rows[1:]", prune_seg)
        self.assertIn("ccache-clang23|cargo-registry", prune_seg)

        # Functional test of archive_stage_zip (7z path + zip fallback)
        bash_bin = shutil.which("bash")
        if os.name == "nt":
            git_bash = Path(r"C:\Program Files\Git\bin\bash.exe")
            bash_bin = str(git_bash) if git_bash.is_file() else None
        self.assertIsNotNone(bash_bin, "bash is required to validate archive_stage_zip")
        assert bash_bin is not None

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            stage_root = root / "stage"
            pkg_dir = stage_root / "demo-pkg"
            (pkg_dir / "nested").mkdir(parents=True)
            (pkg_dir / "nested" / "hello.txt").write_text("hello archive\n", encoding="utf-8")
            fake_bin_7z = root / "bin-7z"
            fake_bin_zip = root / "bin-zip"
            fake_bin_7z.mkdir()
            fake_bin_zip.mkdir()
            log_7z = root / "7z.args"
            log_zip = root / "zip.args"
            out_7z = root / "out-7z.zip"
            out_zip = root / "out-zip.zip"

            helper_py = root / "make_zip.py"
            helper_py.write_text(
                "import pathlib, sys, zipfile\n"
                "out = pathlib.Path(sys.argv[1])\n"
                "folder = pathlib.Path(sys.argv[2])\n"
                "with zipfile.ZipFile(out, 'w', compression=zipfile.ZIP_DEFLATED) as zf:\n"
                "    for p in sorted(folder.rglob('*')):\n"
                "        if p.is_file():\n"
                "            zf.write(p, p.as_posix())\n",
                encoding="utf-8",
                newline="\n",
            )
            (fake_bin_7z / "7z").write_text(
                "#!/bin/bash\n"
                f"printf '%s\\n' \"$*\" > '{log_7z.as_posix()}'\n"
                f"'{Path(sys.executable).as_posix()}' '{helper_py.as_posix()}' \"$6\" \"$7\"\n",
                encoding="utf-8",
                newline="\n",
            )
            (fake_bin_zip / "zip").write_text(
                "#!/bin/bash\n"
                f"printf '%s\\n' \"$*\" > '{log_zip.as_posix()}'\n"
                f"'{Path(sys.executable).as_posix()}' '{helper_py.as_posix()}' \"$4\" \"$5\"\n",
                encoding="utf-8",
                newline="\n",
            )
            os.chmod(fake_bin_7z / "7z", 0o755)
            os.chmod(fake_bin_zip / "zip", 0o755)

            bash_script = f"""
set -euo pipefail
BIN_7Z='{fake_bin_7z.as_posix()}'
BIN_ZIP='{fake_bin_zip.as_posix()}'
if command -v cygpath >/dev/null 2>&1; then
  BIN_7Z="$(cygpath -u "$BIN_7Z")"
  BIN_ZIP="$(cygpath -u "$BIN_ZIP")"
fi
source '{(REPO_ROOT / "scripts" / "build-ci.sh").as_posix()}'
PATH="$BIN_7Z:$PATH" archive_stage_zip '{stage_root.as_posix()}' 'demo-pkg' '{out_7z.as_posix()}'
(
  RM_BIN="$(command -v rm)"
  rm() {{ "$RM_BIN" "$@"; }}
  PATH="$BIN_ZIP" archive_stage_zip '{stage_root.as_posix()}' 'demo-pkg' '{out_zip.as_posix()}'
)
"""
            res = subprocess.run([bash_bin, "-c", bash_script], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            self.assertIn("a -tzip -mx=7 -mmt=on -bd", log_7z.read_text(encoding="utf-8"))
            self.assertIn("-9 -r -q", log_zip.read_text(encoding="utf-8"))
            for zip_path in (out_7z, out_zip):
                with zipfile.ZipFile(zip_path) as zf:
                    self.assertIsNone(zf.testzip())
                    self.assertIn("demo-pkg/nested/hello.txt", zf.namelist())

    def test_toolchain_watch_phase2_enhancement_checklist(self) -> None:
        sys.path.insert(0, str(REPO_ROOT / "scripts"))
        import check_toolchain_updates as checker  # type: ignore
        import sync_toolchain_watch_issue as issue_sync  # type: ignore

        tmp_repo = tempfile.TemporaryDirectory()
        self.addCleanup(tmp_repo.cleanup)
        root = Path(tmp_repo.name)
        (root / "scripts").mkdir()
        (root / "docker").mkdir()
        builder = root / "scripts/build-toolchain.sh"
        image = root / "docker/Dockerfile.toolchain"
        builder.write_text("# -DCOMPILER_RT_BUILD_PROFILE=ON\ncmake -DCOMPILER_RT_BUILD_PROFILE=OFF\n", encoding="utf-8")
        image.write_text("# install sccache\nRUN echo sccache\n", encoding="utf-8")
        pending_live = issue_sync.detect_pending_phase2_enhancements(root)
        self.assertEqual(
            [item["id"] for item in pending_live],
            ["prebuild-libclang-rt-profile", "preinstall-sccache"],
        )

        report = checker.build_report(
            [
                {
                    "component": "LLVM/Clang current major",
                    "severity": "CRITICAL/RELEASE",
                    "current": "23.1.8",
                    "latest": "23.1.9",
                    "details": "patch release",
                }
            ],
            [],
        )
        marker = f"<!-- toolchain-watch-fingerprint: {report['fingerprint']} -->"
        enriched = issue_sync.render_issue_body(report, repo_root=root)
        self.assertIn(marker, enriched)
        self.assertIn("Planned Phase 2 toolchain image enhancements", enriched)
        self.assertIn("libclang_rt.profile", enriched)
        self.assertIn("sccache", enriched)
        for expected in ("lib/windows/libclang_rt.profile-x86_64.a",
                         "lib/x86_64-pc-windows-gnu/libclang_rt.profile.a", "update_lockfile=true"):
            self.assertIn(expected, enriched)
        self.assertEqual(issue_sync.render_issue_body(report, repo_root=None), report["markdown_body"])

        with tempfile.TemporaryDirectory() as tmp:
            done_repo = Path(tmp)
            (done_repo / "scripts").mkdir()
            (done_repo / "docker").mkdir()
            (done_repo / "scripts" / "build-toolchain.sh").write_text(
                "-DCOMPILER_RT_BUILD_PROFILE=ON\n", encoding="utf-8"
            )
            (done_repo / "docker" / "Dockerfile.toolchain").write_text(
                "RUN apt-get install -y sccache\n", encoding="utf-8"
            )
            self.assertEqual(issue_sync.detect_pending_phase2_enhancements(done_repo), [])
            self.assertEqual(issue_sync.render_issue_body(report, repo_root=done_repo), report["markdown_body"])

        captured_bodies: list[str] = []

        def fake_gh(args: list[str], **_kwargs: Any) -> str:
            if args[:2] == ["label", "list"]:
                return json.dumps([{"name": issue_sync.LABEL}])
            if args[:2] == ["issue", "list"]:
                return json.dumps([])
            if args[:2] == ["issue", "create"]:
                body_path = Path(args[args.index("--body-file") + 1])
                captured_bodies.append(body_path.read_text(encoding="utf-8"))
            return ""

        with mock.patch.object(issue_sync, "run_gh", side_effect=fake_gh):
            self.assertEqual(
                issue_sync.sync_report(
                    report,
                    repo="tsai82118/ffmpeg-mpv-clang23-build",
                    owner="tsai82118",
                    repo_root=root,
                ),
                "created",
            )
            self.assertEqual(
                issue_sync.sync_report(
                    report,
                    repo="tsai82118/ffmpeg-mpv-clang23-build",
                    owner="tsai82118",
                    repo_root=None,
                ),
                "created",
            )
        self.assertEqual(len(captured_bodies), 2)
        self.assertIn("Planned Phase 2 toolchain image enhancements", captured_bodies[0])
        self.assertNotIn("Planned Phase 2 toolchain image enhancements", captured_bodies[1])

        # The same release fingerprint can outlive one or both image changes.
        original_body = report["markdown_body"] + "\n\nOperator note"
        issue = {"number": 7, "title": "existing", "body": original_body}
        edits = []

        def existing(args: list[str], **_kwargs: Any) -> str:
            if args[:2] == ["issue", "list"]:
                return json.dumps([issue])
            if args[:2] == ["issue", "edit"]:
                self.assertNotIn("--title", args)
                issue["body"] = Path(args[args.index("--body-file") + 1]).read_text(encoding="utf-8")
                edits.append(issue["body"])
                return ""
            self.assertEqual(args[:2], ["label", "list"])
            return json.dumps([{"name": issue_sync.LABEL}])

        def sync() -> str:
            return issue_sync.sync_report(report, repo="owner/test", owner="owner", repo_root=root)

        with mock.patch.object(issue_sync, "run_gh", side_effect=existing), mock.patch.object(issue_sync, "send_webhook") as webhook:
            self.assertEqual(sync(), "refreshed")
            self.assertEqual(sync(), "unchanged")
            self.assertEqual(issue["body"].count(marker), 1)
            builder.write_text("cmake \\\n -DCOMPILER_RT_BUILD_PROFILE:BOOL=ON\n", encoding="utf-8")
            self.assertEqual(sync(), "refreshed")
            self.assertNotIn("libclang_rt.profile", issue["body"])
            self.assertIn("sccache", issue["body"])
            image.write_text("RUN apt-get update && apt-get install -y \\\n    sccache \\\n    ninja-build\n", encoding="utf-8")
            self.assertEqual(sync(), "refreshed")
            self.assertEqual(issue["body"], original_body)
            self.assertEqual(sync(), "unchanged")
            self.assertEqual(len(edits), 3)
            issue["body"] = (original_body + "\n\n" + issue_sync.PHASE2_HEADER
                             + "\n\nBundle these pending improvements before triggering ...\n\n- [ ] **Old** reminder")
            self.assertEqual(sync(), "refreshed")
            self.assertEqual(issue["body"], original_body)
            webhook.assert_not_called()

        watcher_yml = (REPO_ROOT / ".github" / "workflows" / "toolchain-watch.yml").read_text(encoding="utf-8")
        self.assertIn("--repo-root .", watcher_yml.split("scripts/sync_toolchain_watch_issue.py", 1)[1])

    def test_toolchain_watch_changelog_html(self) -> None:
        sys.path.insert(0, str(REPO_ROOT / "scripts"))
        self.addCleanup(sys.path.pop, 0)
        import toolchain_changelog as cl

        clean = cl.sanitize_external_markdown
        for closing in ("</script>", "</script >", "</ScRiPt\t>", "</script\n  >"):
            with self.subTest(closing=closing):
                self.assertEqual(clean('before<ScRiPt title="a > b">\nignored\n' + closing + "after"),
                                 "beforeafter")
        self.assertEqual(clean("before<script>unfinished"), "before")
        self.assertEqual(clean("before<style>ignored</style >after"), "beforeafter")
        notes = cl._format_rust_release_notes(
            "<script>\n## Compiler\n- ignored\n</script >\n## Language\n- visible\n"
        )
        self.assertIn("visible", notes)
        self.assertNotIn("ignored", notes)
        self.assertEqual(clean('<details open><summary>Title</summary >Body</details >'), "TitleBody")
        self.assertEqual(clean('<!-- note --><a title="a > b">label</a >'), "label")
        self.assertEqual(clean("&#39; &amp; <https://example.org/doc?a=1&b=2>"),
                         "&#39; &amp; <https://example.org/doc?a=1&b=2>")
        code = "`Vec<T>` and `vector<int>`\n```rust\nif a < b { Vec<T> }\n```"
        self.assertEqual(clean(code), code)
        self.assertEqual(clean("Use Vec<T>"), "Use Vec&lt;T>")
        self.assertEqual(clean("<https://github.com/org/repo/issues/42> @dev"), "`#42` `@dev`")
        section = cl.render_changelog_section([{
            "component": "example", "details": "first<script>ignored</script >last",
        }])
        self.assertIn("firstlast", section)
        self.assertNotIn("ignored", section)
        self.assertEqual(section.count("<details>"), 1)
        self.assertEqual(section.count("</details>"), 1)
        self.assertTrue(section.endswith(cl.CHANGELOG_END))

    def test_toolchain_watch_changelog_enrichment(self) -> None:
        import base64

        sys.path.insert(0, str(REPO_ROOT / "scripts"))
        import check_toolchain_updates as checker  # type: ignore
        import sync_toolchain_watch_issue as issue_sync  # type: ignore
        import toolchain_changelog as cl  # type: ignore

        # 1. Sanitization: @mentions, #issue, GH-N, owner/repo#N, PR/issue links, comments, unsafe tags.
        raw_md = (
            '<a id="1.101.0"></a>\n'
            "<!-- toolchain-watch-fingerprint: deadbeef -->\n"
            "<script>alert(1)</script><details><summary>hi</summary>\n"
            "- Thanks @alice and @rust-lang/compiler (cc:@bob), email me@example.com.\n"
            "- Avoid ping in https://example.com/@keepme and `@already`.\n"
            "- Fix #1, (#238829), GH-42, and llvm/llvm-project#99; entity &#39; stays.\n"
            "- [Stabilize the `#[optimize]` attribute](https://github.com/rust-lang/rust/pull/157273)\n"
            "- [Allow `#[inline(always)]` with `#[target_feature(enable = \"x\")]`](https://github.com/rust-lang/rust/pull/162460)\n"
            "- [Already #55 here](https://github.com/org/repo/issues/55)\n"
            "- Raw https://github.com/org/repo/pull/77 and angle <https://github.com/org/repo/issues/88>\n"
            "- Docs: [RFC 3127](https://rust-lang.github.io/rfcs/3127-trim-paths.html)\n"
            "```text\n@keep_in_code #123\n```\n"
        )
        sanitized = cl.sanitize_external_markdown(raw_md)
        self.assertNotIn("<!--", sanitized)
        self.assertNotIn("<script", sanitized)
        self.assertNotIn("<details", sanitized)
        self.assertNotIn("<summary", sanitized)
        self.assertNotIn("<a ", sanitized)
        self.assertIn("`@alice`", sanitized)
        self.assertIn("`@rust-lang/compiler`", sanitized)
        self.assertIn("`@bob`", sanitized)
        self.assertIn("me@example.com", sanitized)
        self.assertIn("https://example.com/@keepme", sanitized)
        self.assertIn("`@already`", sanitized)
        self.assertIn("`#1`", sanitized)
        self.assertIn("(`#238829`)", sanitized)
        self.assertIn("`GH-42`", sanitized)
        self.assertIn("`llvm/llvm-project#99`", sanitized)
        self.assertIn("&#39;", sanitized)
        self.assertIn("Stabilize the `#[optimize]` attribute (`#157273`)", sanitized)
        self.assertIn("Allow `#[inline(always)]` with `#[target_feature(enable = \"x\")]` (`#162460`)", sanitized)
        self.assertIn("Already `#55` here", sanitized)
        self.assertNotIn("github.com/rust-lang/rust/pull/", sanitized)
        self.assertNotIn("github.com/org/repo/", sanitized)
        self.assertIn("Raw `#77` and angle `#88`", sanitized)
        self.assertNotIn("<`#88`>", sanitized)
        self.assertIn("https://rust-lang.github.io/rfcs/3127-trim-paths.html", sanitized)
        self.assertIn("```text\n@keep_in_code #123\n```", sanitized)

        # Truncation closes dangling code fence cleanly.
        long_fenced = "```rust\n" + "\n".join(f"let x{i} = {i};" for i in range(40)) + "\n```"
        truncated = cl.truncate_markdown(long_fenced, 120)
        self.assertLessEqual(len(truncated), 120)
        self.assertEqual(truncated.count("```"), 2)

        # 2. Rust nightly manifest parsing & 4 comparison states.
        manifest_tmpl = '[pkg.cargo]\nversion = "0.103.0-nightly (17f7fa48a 2026-12-05)"\n\n[pkg.rustc]\nversion = "{ver}"\n'
        parsed = cl.parse_rust_nightly_manifest(manifest_tmpl.format(ver="1.102.0-nightly (3839a756d 2026-12-08)"))
        self.assertEqual(parsed["rustc_semver"], (1, 102, 0))
        self.assertTrue(parsed["cargo_version"].startswith("0.103.0-nightly"))

        lock_nightly = {"rust_toolchain": "nightly-2026-12-09", "llvm_commit": "07d1eed783f3672af9c2d126a13339cad0fe0273"}
        ahead = cl.describe_rust_nightly_relation(
            lock_nightly, "1.101.0", fetch_url=lambda _u: manifest_tmpl.format(ver="1.102.0-nightly (abc 2026-12-08)")
        )
        same = cl.describe_rust_nightly_relation(
            lock_nightly, "1.101.0", fetch_url=lambda _u: manifest_tmpl.format(ver="1.101.0-nightly (abc 2026-11-01)")
        )
        behind = cl.describe_rust_nightly_relation(
            lock_nightly, "1.101.0", fetch_url=lambda _u: manifest_tmpl.format(ver="1.100.0-nightly (abc 2026-10-01)")
        )
        failed = cl.describe_rust_nightly_relation(
            lock_nightly, "1.101.0", fetch_url=lambda _u: (_ for _ in ()).throw(OSError("offline"))
        )
        self.assertIn("already ahead", ahead)
        self.assertIn("same minor/patch train", same)
        self.assertIn("behind", behind)
        self.assertIn("could not fetch nightly manifest", failed)

        # 3-6. All upstream extractors + section filtering + prioritization + fallback.
        clang_rn = (
            "# C/C++ Language Potentially Breaking Changes\n"
            "- Breaking flag change thanks @dev\n"
            "## Unrelated Section\n"
            "- Ignored bullet\n"
            "### Modified Compiler Flags\n"
            "- Flag `-foo` updated (#123)\n"
        )
        lld_rn = "# COFF\n- COFF fix (#456)\n# ELF\n- Ignored ELF bullet\n"

        def fake_api(endpoint: str) -> Any:
            if endpoint == "repos/rust-lang/rust/releases/tags/1.101.0":
                return {
                    "body": (
                        "## Language\n- [Stabilize `#[optimize]`](https://github.com/rust-lang/rust/pull/157273)\n"
                        "## Compiler\n- Compiler tweak by @rustdev\n"
                        "## Stabilized APIs\n- api_one\n- api_two\n"
                        "## Cargo\n- Cargo profile option\n"
                        "## Compatibility Notes\n- Native TLS on windows-gnu\n"
                        "## Libraries\n- Vec guaranteed in-place\n"
                    )
                }
            if endpoint == "repos/llvm/llvm-project/compare/llvmorg-23.1.8...llvmorg-23.1.9":
                return {
                    "commits": [
                        {"sha": "1" * 40, "commit": {"message": "[AArch64] arm tweak\nbody"}},
                        {"sha": "2" * 40, "commit": {"message": "[X86] fix mask (#10)"}},
                        {"sha": "3" * 40, "commit": {"message": "[LLD][COFF] relocator check"}},
                        {"sha": "4" * 40, "commit": {"message": "[WinEH] async nop"}},
                        {"sha": "5" * 40, "commit": {"message": "[PowerPC] ppc tweak"}},
                    ]
                }
            if endpoint.startswith("repos/llvm/llvm-project/contents/clang/docs/ReleaseNotes.md"):
                return {"content": base64.b64encode(clang_rn.encode("utf-8")).decode("ascii")}
            if endpoint.startswith("repos/llvm/llvm-project/contents/lld/docs/ReleaseNotes.md"):
                return {"content": base64.b64encode(lld_rn.encode("utf-8")).decode("ascii")}
            if endpoint == "repos/shinchiro/mpv-winbuild-cmake/compare/aaa...bbb":
                return {
                    "commits": [{"sha": "a" * 40, "commit": {"message": "llvm: bump to 24.x"}}],
                    "files": [
                        {"filename": "toolchain/llvm/llvm.cmake"},
                        {"filename": "packages/ffmpeg.cmake"},
                    ],
                }
            if endpoint == "repos/lu-zero/cargo-c/releases/tags/v0.10.29":
                return {"body": ""}
            if endpoint == "repos/lu-zero/cargo-c/compare/v0.10.28...v0.10.29":
                return {"commits": [{"sha": "c" * 40, "commit": {"message": "fix windows build"}}]}
            if endpoint == "repos/mingw-w64/mingw-w64/compare/v14.0.0...v14.0.1":
                return {
                    "total_commits": 3,
                    "commits": [
                        {"sha": "d" * 40, "commit": {"message": "misc cleanup"}},
                        {"sha": "e" * 40, "commit": {"message": "crt: guard cfg fix"}},
                        {"sha": "f" * 40, "commit": {"message": "winpthreads: tls fix"}},
                    ],
                }
            raise RuntimeError(f"unexpected endpoint: {endpoint}")

        all_updates = [
            {"component": "Rust stable", "severity": "MAJOR/MINOR", "current": "1.100.1", "latest": "1.101.0", "details": ""},
            {"component": "LLVM/Clang current major", "severity": "CRITICAL/RELEASE", "current": "23.1.8", "latest": "23.1.9", "details": ""},
            {"component": "LLVM/Clang major", "severity": "MAJOR", "current": "23.1.8", "latest": "24.1.0", "details": ""},
            {"component": "mpv-winbuild-cmake toolchain definitions", "severity": "CRITICAL/RECIPE", "current": "aaa", "latest": "bbb", "details": ""},
            {"component": "cargo-c", "severity": "RELEASE", "current": "v0.10.28", "latest": "v0.10.29", "details": ""},
            {"component": "MinGW-w64", "severity": "RELEASE", "current": "v14.0.0", "latest": "v14.0.1", "details": ""},
        ]
        section = cl.render_changelog_section(
            all_updates,
            lock=lock_nightly,
            gh_api=fake_api,
            fetch_url=lambda _u: manifest_tmpl.format(ver="1.102.0-nightly (3839a756d 2026-12-08)"),
        )
        self.assertIn(cl.CHANGELOG_START, section)
        self.assertIn(cl.CHANGELOG_END, section)
        self.assertEqual(section.count("<details>"), section.count("</details>"))
        self.assertIn("already ahead", section)
        self.assertIn("Stabilized APIs: 2 item(s)", section)
        self.assertNotIn("- api_one", section)
        self.assertIn("`@rustdev`", section)
        self.assertIn("Toolchain-relevant commits (3)", section)
        self.assertLess(section.index("[X86] fix mask"), section.index("[AArch64] arm tweak"))
        self.assertIn("Breaking flag change thanks `@dev`", section)
        self.assertIn("COFF fix (`#456`)", section)
        self.assertNotIn("Ignored bullet", section)
        self.assertNotIn("Ignored ELF bullet", section)
        self.assertIn("`toolchain/llvm/llvm.cmake`", section)
        self.assertNotIn("`packages/ffmpeg.cmake`", section)
        self.assertIn("release body was empty", section)
        self.assertIn("fix windows build", section)
        self.assertIn("Total commits reported: **3**.", section)
        self.assertLess(section.index("crt: guard cfg fix"), section.index("misc cleanup"))
        self.assertNotIn("github.com/rust-lang/rust/pull/", section)

        # 7. Best-effort degradation when API throws.
        degraded = cl.render_changelog_section(
            all_updates[:2],
            lock=lock_nightly,
            gh_api=lambda _e: (_ for _ in ()).throw(RuntimeError("rate limited")),
            fetch_url=lambda _u: (_ for _ in ()).throw(OSError("timeout")),
        )
        self.assertIn("https://github.com/rust-lang/rust/releases/tag/1.101.0", degraded)
        self.assertIn("https://github.com/llvm/llvm-project/releases/tag/llvmorg-23.1.9", degraded)
        self.assertIn("Could not fetch", degraded)

        # 8. Balanced <details> tags under max_total_chars truncation.
        capped = cl.render_changelog_section(
            all_updates,
            lock=lock_nightly,
            gh_api=fake_api,
            fetch_url=lambda _u: manifest_tmpl.format(ver="1.102.0-nightly (3839a756d 2026-12-08)"),
            max_total_chars=600,
        )
        self.assertLessEqual(len(capped), 600)
        self.assertTrue(capped.endswith(cl.CHANGELOG_END))
        self.assertEqual(capped.count("<details>"), capped.count("</details>"))

        # 9. End-to-end sync_report with enrich_changelog=True preserves fingerprint, notes, and Phase 2 checklist.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "scripts").mkdir()
            (root / "docker").mkdir()
            (root / "scripts" / "build-toolchain.sh").write_text("cmake -DCOMPILER_RT_BUILD_PROFILE=OFF\n", encoding="utf-8")
            (root / "docker" / "Dockerfile.toolchain").write_text("RUN echo hi\n", encoding="utf-8")

            report = checker.build_report(all_updates[:1], [])
            marker = f"<!-- toolchain-watch-fingerprint: {report['fingerprint']} -->"
            issue = {"number": 42, "title": "existing", "body": report["markdown_body"] + "\n\nOperator note"}
            edits: list[str] = []

            def fake_gh(args: list[str], **_kwargs: Any) -> str:
                if args[:2] == ["label", "list"]:
                    return json.dumps([{"name": issue_sync.LABEL}])
                if args[:2] == ["issue", "list"]:
                    return json.dumps([issue])
                if args[:2] == ["issue", "edit"]:
                    issue["body"] = Path(args[args.index("--body-file") + 1]).read_text(encoding="utf-8")
                    edits.append(issue["body"])
                return ""

            with (
                mock.patch.object(issue_sync, "run_gh", side_effect=fake_gh),
                mock.patch.object(issue_sync, "send_webhook") as webhook,
                mock.patch.object(issue_sync.toolchain_changelog, "render_changelog_section", return_value=section) as render_mock,
            ):
                self.assertEqual(
                    issue_sync.sync_report(
                        report,
                        repo="owner/test",
                        owner="owner",
                        repo_root=root,
                        lock=lock_nightly,
                        enrich_changelog=True,
                    ),
                    "refreshed",
                )
                self.assertEqual(
                    issue_sync.sync_report(
                        report,
                        repo="owner/test",
                        owner="owner",
                        repo_root=root,
                        lock=lock_nightly,
                        enrich_changelog=True,
                    ),
                    "unchanged",
                )
                self.assertEqual(render_mock.call_count, 2)
                webhook.assert_not_called()
            self.assertEqual(len(edits), 1)
            self.assertEqual(issue["body"].count(marker), 1)
            self.assertIn("Operator note", issue["body"])
            self.assertIn(cl.CHANGELOG_START, issue["body"])
            self.assertIn(issue_sync.PHASE2_START, issue["body"])
            self.assertLess(issue["body"].index("Operator note"), issue["body"].index(cl.CHANGELOG_START))
            self.assertLess(issue["body"].index(cl.CHANGELOG_START), issue["body"].index(issue_sync.PHASE2_START))

        # 10. Workflow contract check.
        watcher_yml = (REPO_ROOT / ".github" / "workflows" / "toolchain-watch.yml").read_text(encoding="utf-8")
        sync_step = watcher_yml.split("scripts/sync_toolchain_watch_issue.py", 1)[1]
        self.assertIn("--lock toolchain.lock.json", sync_step)
        self.assertIn("--enrich-changelog", sync_step)

    def test_stage1_standalone_toolchain_builder_contracts(self) -> None:
        sys.path.insert(0, str(REPO_ROOT / "scripts"))
        import check_toolchain_updates as checker  # type: ignore
        import sync_toolchain_watch_issue as issue_sync  # type: ignore
        import update_toolchain_lock as lock_updater  # type: ignore
        import verify_toolchain_release as verifier  # type: ignore

        bt_txt = (REPO_ROOT / "scripts" / "build-toolchain.sh").read_text(encoding="utf-8")
        self.assertNotIn("shinchiro/mpv-winbuild-cmake", bt_txt)
        for needle in (
            "--clang-version",
            "--llvm-ref",
            "--mingw-ref",
            "--no-cppwinrt",
            "https://github.com/llvm/llvm-project.git",
            "https://github.com/mingw-w64/mingw-w64.git",
            "https://github.com/microsoft/cppwinrt.git",
            "https://sh.rustup.rs",
            "-DCOMPILER_RT_BUILD_PROFILE=ON",
            "lib/windows/libclang_rt.profile-x86_64.a",
            "libclang_rt.profile.a",
            "standalone-mit",
            "mingw-commit.txt",
            "toolchain-builder.txt",
            "smoke-pgo.exe",
        ):
            self.assertIn(needle, bt_txt, f"Missing Stage 1 contract in build-toolchain.sh: {needle}")

        # Phase 2 detector automatically clears prebuild-libclang-rt-profile while keeping sccache.
        pending = issue_sync.detect_pending_phase2_enhancements(REPO_ROOT)
        self.assertEqual([item["id"] for item in pending], ["preinstall-sccache"])

        # update_toolchain_lock supports standalone-mit locks without recipe_commit and removes stale recipe_commit.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docker").mkdir()
            (root / "scripts").mkdir()
            (root / "docker" / "Dockerfile.toolchain").write_bytes(b"FROM scratch\n")
            (root / "scripts" / "build-toolchain.sh").write_bytes(b"echo standalone\n")
            with mock.patch.object(
                checker,
                "latest_tracking_versions",
                return_value={
                    "rust_release_version": "1.101.0",
                    "mingw_version": "v14.0.0",
                    "cargo_c_version": "v0.10.28",
                },
            ):
                updated = lock_updater.build_updated_lock(
                    {"recipe_commit": "f" * 40, "extra": "kept"},
                    image_repo="ghcr.io/tsai82118/ffmpeg-mpv-clang23-build/toolchain",
                    image_digest="sha256:" + "a" * 64,
                    clang_version="24",
                    clang_full_version="24.1.0",
                    llvm_commit="b" * 40,
                    rust_toolchain="nightly-2027-02-23",
                    recipe_commit="",
                    mingw_commit="c" * 40,
                    toolchain_builder="standalone-mit",
                    repo_root=root,
                )
            self.assertEqual(updated["toolchain_builder"], "standalone-mit")
            self.assertEqual(updated["mingw_commit"], "c" * 40)
            self.assertNotIn("recipe_commit", updated)
            self.assertEqual(updated["extra"], "kept")
            with self.assertRaisesRegex(ValueError, "either recipe_commit or mingw_commit"):
                lock_updater.build_updated_lock(
                    {},
                    image_repo="ghcr.io/tsai82118/ffmpeg-mpv-clang23-build/toolchain",
                    image_digest="sha256:" + "a" * 64,
                    clang_version="24",
                    clang_full_version="24.1.0",
                    llvm_commit="b" * 40,
                    rust_toolchain="nightly-2027-02-23",
                    recipe_commit="",
                    mingw_commit="",
                    repo_root=root,
                )

            # verify_manifest accepts standalone metadata without recipe_commit, rejects malformed SHAs.
            archive = b"test"
            digest = hashlib.sha256(archive).hexdigest()
            sums = root / "SHA256SUMS-toolchain.txt"
            sums.write_text(f"{digest}  toolchain-llvm24-host.tar.zst\n", encoding="ascii", newline="\n")
            metadata = root / "toolchain-metadata.json"
            meta_obj = {
                "repository": "tsai82118/ffmpeg-mpv-clang23-build",
                "clang_version": "24",
                "toolchain_builder": "standalone-mit",
                "mingw_commit": "c" * 40,
                "archives": {"toolchain-llvm24-host.tar.zst": {"sha256": digest, "size_bytes": len(archive)}},
            }
            metadata.write_text(json.dumps(meta_obj), encoding="utf-8")
            args = SimpleNamespace(
                sums_file=str(sums),
                metadata_file=str(metadata),
                repo="tsai82118/ffmpeg-mpv-clang23-build",
                expected_sums_sha256="",
                expected_clang_ver="24",
                check_glibc=False,
                require_archive=["toolchain-llvm24-host.tar.zst"],
            )
            verified = verifier.verify_manifest(args)
            self.assertEqual(verified["mingw_commit"], "c" * 40)
            self.assertEqual(verified["recipe_commit"], "")
            meta_obj["mingw_commit"] = "not-a-sha"
            metadata.write_text(json.dumps(meta_obj), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "mingw_commit"):
                verifier.verify_manifest(args)

            # check_toolchain_updates skips mpv-winbuild-cmake when toolchain_builder == standalone-mit.
            standalone_lock = {
                "clang_version": "24",
                "clang_full_version": "24.1.0",
                "toolchain_builder": "standalone-mit",
                "mingw_commit": "c" * 40,
                "rust_release_version": "1.101.0",
                "mingw_version": "v14.0.0",
                "cargo_c_version": "v0.10.28",
                "definition_sha256": checker.definition_sha256(root),
            }
            with (
                mock.patch.object(checker, "check_llvm", return_value=[]),
                mock.patch.object(checker, "check_recipe", side_effect=AssertionError("must not query shinchiro")) as recipe_mock,
                mock.patch.object(checker, "check_rust", return_value=[]),
                mock.patch.object(checker, "check_versioned_release", return_value=[]),
            ):
                updates, errors = checker.check_all(standalone_lock, root)
            self.assertEqual(updates, [])
            self.assertEqual(errors, [])
            recipe_mock.assert_not_called()

        # toolchain.yml exposes clang_version / llvm_ref inputs safely and wires --mingw-commit / --toolchain-builder.
        tc_yml = (REPO_ROOT / ".github" / "workflows" / "toolchain.yml").read_text(encoding="utf-8")
        for needle in (
            "clang_version:",
            "llvm_ref:",
            "INPUT_CLANG_VERSION: ${{ inputs.clang_version }}",
            "INPUT_LLVM_REF: ${{ inputs.llvm_ref }}",
            "--clang-version",
            "--llvm-ref",
            "--mingw-commit",
            "--toolchain-builder",
            "toolchain_builder",
            "mingw_commit",
        ):
            self.assertIn(needle, tc_yml, f"Missing Stage 1 contract in toolchain.yml: {needle}")
        # fetch-toolchain.sh reads mingw_commit and toolchain_builder metadata.
        fetch_txt = (REPO_ROOT / "scripts" / "fetch-toolchain.sh").read_text(encoding="utf-8")
        self.assertIn("mingw-commit.txt", fetch_txt)
        self.assertIn("toolchain-builder.txt", fetch_txt)


if __name__ == "__main__":
    unittest.main(verbosity=2)

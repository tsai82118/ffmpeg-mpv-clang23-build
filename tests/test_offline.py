#!/usr/bin/env python3
"""Offline test suite for overlays, scripts, workflows, packaging compliance, and encoding."""

from __future__ import annotations

import json
import os
from pathlib import Path
import py_compile
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
import zipfile
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent


def make_minimal_pe64(path: Path, guard_cf: bool = True) -> None:
    """Create a valid minimal PE32+ (AMD64) binary with optional GUARD_CF flag."""
    path.parent.mkdir(parents=True, exist_ok=True)
    e_lfanew = 0x80
    buf = bytearray(0x220)
    buf[0:2] = b"MZ"
    struct.pack_into("<I", buf, 0x3C, e_lfanew)
    buf[e_lfanew : e_lfanew + 4] = b"PE\x00\x00"
    coff_off = e_lfanew + 4
    # Machine=0x8664 (AMD64), NumberOfSections=0, SizeOfOptionalHeader=0xF0, Characteristics=0x0022
    struct.pack_into("<HHIIIHH", buf, coff_off, 0x8664, 0, 0, 0, 0, 0xF0, 0x0022)
    opt_off = coff_off + 20
    struct.pack_into("<H", buf, opt_off, 0x020B)  # PE32+
    dll_chars = 0x0020 | 0x0040 | 0x0100  # HIGH_ENTROPY_VA | DYNAMIC_BASE | NX_COMPAT
    if guard_cf:
        dll_chars |= 0x4000  # IMAGE_DLLCHARACTERISTICS_GUARD_CF
    struct.pack_into("<H", buf, opt_off + 70, dll_chars)
    path.write_bytes(bytes(buf))


def create_mock_upstream_repo(repo_dir: Path) -> None:
    """Populate a synthetic shinchiro/mpv-winbuild-cmake layout matching overlay anchors."""
    (repo_dir / "toolchain" / "llvm").mkdir(parents=True, exist_ok=True)
    (repo_dir / "packages").mkdir(parents=True, exist_ok=True)

    (repo_dir / "CMakeLists.txt").write_text(
        'cmake_minimum_required(VERSION 3.19.0)\nproject(mpv-cross C)\n',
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
    GIT_REPOSITORY https://bitbucket.org/mpyne/game-music-emu.git
    SOURCE_DIR ${SOURCE_LOCATION}
    GIT_CLONE_FLAGS "--filter=tree:0"
    UPDATE_COMMAND ""
    CONFIGURE_COMMAND ${EXEC} CONF=1 cmake -H<SOURCE_DIR> -B<BINARY_DIR>
        -DCMAKE_BUILD_TYPE=Release
        -DCMAKE_TOOLCHAIN_FILE=${TOOLCHAIN_FILE}
        -DCMAKE_INSTALL_PREFIX=${MINGW_INSTALL_PREFIX}
        -DCMAKE_FIND_ROOT_PATH=${MINGW_INSTALL_PREFIX}
        -DBUILD_SHARED_LIBS=OFF
        -DENABLE_UBSAN=NO
    BUILD_COMMAND ${MAKE} -C <BINARY_DIR>
    INSTALL_COMMAND ${MAKE} -C <BINARY_DIR> install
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

    def test_workflows_syntax_and_contracts(self) -> None:
        wf_dir = REPO_ROOT / ".github" / "workflows"
        toolchain_yml = (wf_dir / "toolchain.yml").read_text(encoding="utf-8")
        daily_yml = (wf_dir / "daily-build.yml").read_text(encoding="utf-8")

        try:
            import yaml  # type: ignore
        except ImportError:
            yaml = None

        if yaml is not None:
            tc_data = yaml.safe_load(toolchain_yml)
            db_data = yaml.safe_load(daily_yml)
            tc_on = tc_data.get("on", tc_data.get(True))
            db_on = db_data.get("on", db_data.get(True))
            self.assertIn("schedule", tc_on)
            self.assertIn("workflow_dispatch", tc_on)
            self.assertEqual(tc_data["permissions"], {"contents": "read"})
            self.assertEqual(
                tc_data["jobs"]["build-toolchain"]["permissions"],
                {"contents": "write", "packages": "write"},
            )
            self.assertIn("schedule", db_on)
            self.assertIn("workflow_dispatch", db_on)
            self.assertEqual(db_data["permissions"], {"contents": "read"})
            self.assertEqual(db_data["jobs"]["check-updates"]["permissions"], {"contents": "read", "packages": "read"})
            self.assertEqual(db_data["jobs"]["build"]["permissions"], {"contents": "read", "packages": "read"})
            self.assertEqual(db_data["jobs"]["verify-windows"]["permissions"], {"contents": "read"})
            self.assertEqual(db_data["jobs"]["release"]["permissions"], {"contents": "write"})
            self.assertEqual(set(db_data["jobs"].keys()), {"check-updates", "build", "verify-windows", "release"})
        else:
            self.assertIn("workflow_dispatch:", toolchain_yml)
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
        for wf_name, wf_txt in (("toolchain.yml", toolchain_yml), ("daily-build.yml", daily_yml)):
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
                            r"\$\{\{\s*(?:inputs\.|github\.event\.inputs\.)",
                            f"{wf_name}:{lineno}: workflow input is interpolated directly inside run:",
                        )
                if not in_run_block and line.lstrip().startswith("run: |"):
                    in_run_block = True
                    run_indent = indent
        self.assertIn("toolchain=/tmp/toolchain-out", toolchain_yml)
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
        self.assertIn('--target "main"', daily_yml)
        self.assertIn('--target "main"', toolchain_yml)
        self.assertNotIn('--target "${{ github.sha }}"', daily_yml)
        self.assertNotIn('--target "${{ github.sha }}"', toolchain_yml)
        self.assertIn("    permissions:\n      contents: write\n", daily_yml)
        self.assertIn("    permissions:\n      contents: write\n      packages: write\n", toolchain_yml)
        self.assertIn("gh release download -R", daily_yml)
        self.assertNotIn("gh release download latest", daily_yml)
        self.assertNotIn("gh release create latest", daily_yml)
        self.assertNotIn('RELEASE_TAG="toolchain-llvm', toolchain_yml)
        self.assertIn("繁體中文簡明說明 (zh-TW)", daily_yml)
        self.assertIn("繁體中文簡明說明 (zh-TW)", toolchain_yml)

        for wf_name, wf_data in (("daily-build.yml", db_data if yaml is not None else None), ("toolchain.yml", tc_data if yaml is not None else None)):
            if wf_data is None:
                continue
            for job_name, job in wf_data.get("jobs", {}).items():
                for step in job.get("steps", []):
                    run_text = step.get("run", "")
                    self.assertNotRegex(
                        run_text,
                        r"\$\{\{\s*(?:inputs\.|github\.event\.inputs\.)",
                        f"{wf_name}:{job_name} interpolates workflow input directly in run:",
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
        self.assertRegex(lock_data["rust_toolchain"], r"^(?:stable|beta|nightly)-\d{4}-\d{2}-\d{2}$")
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
            "--arch",
            "--out-dir",
            "--no-verify",
            "relocate_clang_symlinks",
            "glibc",
        ):
            self.assertIn(needle, fetch_txt, f"Missing expected contract in fetch-toolchain.sh: {needle}")

        readme_txt = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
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
        ):
            self.assertIn(needle, readme_txt, f"Missing expected section/keyword in README.md: {needle}")
        self.assertNotRegex(readme_txt, r"\|\s*`(GPL-3\.0|LGPL-3\.0)`\s*\|")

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

    def test_build_ci_copy_exe_fresh_scope_conflicts_and_strip_errors(self) -> None:
        bash_bin = shutil.which("bash")
        if os.name == "nt":
            git_bash = Path(r"C:\Program Files\Git\bin\bash.exe")
            bash_bin = str(git_bash) if git_bash.is_file() else None
        if bash_bin is None:
            self.skipTest("copy_exe source-level test requires a POSIX or Git Bash runtime")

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

            strip_fail = root / "strip-fail.sh"
            strip_fail.write_text("#!/bin/sh\nexit 23\n", encoding="utf-8")
            strip_fail.chmod(0o755)
            strip_error = run_copy(root, build, strip_fail, stamp)
            self.assertNotEqual(strip_error.returncode, 0)
            self.assertIn("Strip tool failed", strip_error.stderr)
            self.assertFalse((root / "copied.exe").exists())

            copied = run_copy(root, build, strip_ok, stamp)
            self.assertEqual(copied.returncode, 0, copied.stdout + copied.stderr)
            self.assertEqual((root / "copied.exe").read_bytes(), b"fresh-a")

        build_script = (REPO_ROOT / "scripts" / "build-ci.sh").read_text(encoding="utf-8")
        self.assertIn("for exe in ffmpeg.exe ffprobe.exe ffplay.exe; do", build_script)
        self.assertIn('if [[ "$exe" == "ffplay.exe" ]]; then', build_script)
        self.assertIn('touch "$BUILD_DIR/.build-start-stamp"', build_script)

    def test_build_ci_ffmpeg_ref_shell_validation(self) -> None:
        bash_bin = shutil.which("bash")
        if os.name == "nt":
            git_bash = Path(r"C:\Program Files\Git\bin\bash.exe")
            bash_bin = str(git_bash) if git_bash.is_file() else None
        if bash_bin is None:
            self.skipTest("build-ci.sh ref validation requires a POSIX or Git Bash runtime")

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
            rev.write_text(json.dumps({"clang_version": "23", "revisions": {"ffmpeg": "aaaa"}, "repo_urls": {}}), encoding="utf-8")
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
                ],
                capture_output=True,
                text=True,
            )
            self.assertEqual(pass_res.returncode, 0, pass_res.stdout + "\n" + pass_res.stderr)
            self.assertEqual(json.loads((stage / "build-report.json").read_text(encoding="utf-8"))["ToolchainDigest"], "sha256:" + "a" * 64)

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

    def test_check_updates_remote_ref_resolution_and_outages(self) -> None:
        sys.path.insert(0, str(REPO_ROOT / "scripts"))
        import check_updates  # type: ignore

        annotated = "a" * 40
        tag_object = "b" * 40
        lightweight = "c" * 40
        branch = "d" * 40

        def fake_git(args: list[str], timeout: int = 25) -> tuple[int, str, str]:
            if args[0] != "ls-remote":
                return 2, "", "unexpected command"
            if len(args) == 2:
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
                "mpv-winbuild-cmake": init_full_sha,
            }
            orig_query = check_updates.query_remote
            try:
                queried_during_save: list[str] = []
                def fake_query(n: str, _u: str, r: str) -> check_updates.RemoteQueryResult:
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
                self.assertFalse(json.loads(out1.read_text(encoding="utf-8"))["should_build"])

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
                for status in ("UNREACHABLE", "MISSING_REF"):
                    def failed_query(n: str, _u: str, r: str, *, failure: str = status) -> check_updates.RemoteQueryResult:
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
                    key = "unreachable_packages" if status == "UNREACHABLE" else "missing_ref_packages"
                    self.assertEqual(failed_data[key], ["ffmpeg"])
                    self.assertEqual(prev_json.read_bytes(), snapshot_bytes, "Incomplete check overwrote previous snapshot")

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


if __name__ == "__main__":
    unittest.main(verbosity=2)

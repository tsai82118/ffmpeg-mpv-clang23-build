#!/usr/bin/env python3
from pathlib import Path
import argparse
import os
import re
import shutil
import subprocess
import sys

SCRIPT_DIR = Path(__file__).resolve().parent
EXTRA_SCRIPT = Path(__file__).resolve().as_posix()
WAVE2_POST_SCRIPT = (SCRIPT_DIR / "wave2_post_install.py").as_posix()


def _strip_shared_artifacts(install_prefix: Path, patterns: list[str]) -> None:
    for sub in ("bin", "lib"):
        base = install_prefix / sub
        if not base.is_dir():
            continue
        for pat in patterns:
            for f in base.rglob(pat):
                if f.is_file() or f.is_symlink():
                    f.unlink()
                    print(f"[extra] Removed shared artifact: {f}")


def _ensure_pc_in_lib(install_prefix: Path, pc_name: str) -> Path | None:
    lib_pc = install_prefix / "lib" / "pkgconfig" / pc_name
    share_pc = install_prefix / "share" / "pkgconfig" / pc_name
    if not lib_pc.is_file() and share_pc.is_file():
        lib_pc.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(share_pc, lib_pc)
    return lib_pc if lib_pc.is_file() else None


def _ensure_pc_cflag(pc_path: Path, flag: str) -> None:
    txt = pc_path.read_text(encoding="utf-8")
    if flag in txt:
        return
    if re.search(r"(?m)^Cflags:", txt):
        txt = re.sub(
            r"(?m)^Cflags:(.*)$",
            lambda m: f"Cflags: {flag} {m.group(1).strip()}" if m.group(1).strip() else f"Cflags: {flag}",
            txt,
            count=1,
        )
    else:
        txt = txt.rstrip() + f"\nCflags: {flag}\n"
    pc_path.write_text(txt, encoding="utf-8")
    print(f"[extra] Added {flag} to {pc_path}")


def _ensure_pc_libs_private(pc_path: Path, extra_libs: list[str]) -> None:
    txt = pc_path.read_text(encoding="utf-8")
    missing = [lib for lib in extra_libs if lib not in txt]
    if not missing:
        return
    add = " ".join(missing)
    if re.search(r"(?m)^Libs\.private:", txt):
        txt = re.sub(r"(?m)^Libs\.private:(.*)$", lambda m: f"Libs.private:{m.group(1)} {add}", txt, count=1)
    else:
        txt = txt.rstrip() + f"\nLibs.private: {add}\n"
    pc_path.write_text(txt, encoding="utf-8")
    print(f"[extra] Appended '{add}' to Libs.private in {pc_path}")


def fix_pkg(pkg: str, prefix: Path, src_dir: Path, build_dir: Path) -> None:
    if pkg == "openapv":
        _strip_shared_artifacts(prefix, ["*oapv*.dll", "*oapv*.dll.a"])
        pc = _ensure_pc_in_lib(prefix, "oapv.pc")
        for lib_a in (prefix / "lib").rglob("liboapv.a"):
            top = prefix / "lib" / "liboapv.a"
            if lib_a != top and not top.exists():
                shutil.copy2(lib_a, top)
        if pc:
            _ensure_pc_libs_private(pc, ["-lpthread", "-lm"])
            # 若 header 定義了 OAPV_STATIC_DEFINE，自動補進 Cflags
            for h in (prefix / "include").rglob("*oapv*export*.h"):
                if "OAPV_STATIC_DEFINE" in h.read_text(encoding="utf-8", errors="replace"):
                    _ensure_pc_cflag(pc, "-DOAPV_STATIC_DEFINE")
                    break

    elif pkg in ("xeve", "xevd"):
        _strip_shared_artifacts(prefix, [f"*{pkg}*.dll", f"*{pkg}*.dll.a"])
        pc = _ensure_pc_in_lib(prefix, f"{pkg}.pc")
        # 確保 lib/lib<pkg>.a 與 include/<pkg>/<pkg>.h 均可被 pkg-config 找到
        lib_matches = list((prefix / "lib").rglob(f"lib{pkg}*.a"))
        if not lib_matches:
            lib_matches = list(build_dir.rglob(f"lib{pkg}*.a"))
        if lib_matches:
            top_a = prefix / "lib" / f"lib{pkg}.a"
            if lib_matches[0] != top_a:
                shutil.copy2(lib_matches[0], top_a)
            sub_a = prefix / "lib" / pkg / f"lib{pkg}.a"
            if sub_a.parent.is_dir() and not sub_a.exists():
                shutil.copy2(top_a, sub_a)
        if pc:
            txt = pc.read_text(encoding="utf-8")
            # 確保 -I${includedir}/<pkg> 與 -l<pkg> 正確
            if f"/{pkg}" not in txt and (prefix / "include" / pkg / f"{pkg}.h").is_file():
                _ensure_pc_cflag(pc, f"-I${{includedir}}/{pkg}")
            _ensure_pc_libs_private(pc, ["-lpthread", "-lm"])
            macro = f"{pkg.upper()}_STATIC_DEFINE"
            for h in (prefix / "include").rglob(f"*{pkg}*export*.h"):
                if macro in h.read_text(encoding="utf-8", errors="replace"):
                    _ensure_pc_cflag(pc, f"-D{macro}")
                    break

    elif pkg == "svtjpegxs":
        _strip_shared_artifacts(prefix, ["*SvtJpegxs*.dll", "*SvtJpegxs*.dll.a"])
        pc = _ensure_pc_in_lib(prefix, "SvtJpegxs.pc")
        if pc:
            _ensure_pc_libs_private(pc, ["-lpthread", "-lm"])

    elif pkg == "kvazaar":
        _strip_shared_artifacts(prefix, ["*kvazaar*.dll", "*kvazaar*.dll.a"])
        pc = _ensure_pc_in_lib(prefix, "kvazaar.pc")
        if pc:
            _ensure_pc_cflag(pc, "-DKVZ_STATIC_LIB")
            _ensure_pc_libs_private(pc, ["-lpthread", "-lm"])

    elif pkg == "openjpeg":
        _strip_shared_artifacts(prefix, ["*openjp2*.dll", "*openjp2*.dll.a"])
        pc = _ensure_pc_in_lib(prefix, "libopenjp2.pc")
        if pc:
            _ensure_pc_cflag(pc, "-DOPJ_STATIC")
            _ensure_pc_libs_private(pc, ["-lm"])

    elif pkg == "astc-encoder":
        inc_dir = prefix / "include" / "astcenc"
        inc_dir.mkdir(parents=True, exist_ok=True)
        src_h = src_dir / "Source" / "astcenc.h"
        if not src_h.is_file():
            matches = list(src_dir.rglob("astcenc.h"))
            assert matches, f"astcenc.h not found under {src_dir}"
            src_h = matches[0]
        shutil.copy2(src_h, inc_dir / "astcenc.h")
        shutil.copy2(src_h, prefix / "include" / "astcenc.h")

        lib_candidates = sorted(build_dir.rglob("libastcenc*static*.a")) + sorted(build_dir.rglob("libastcenc*.a"))
        if not lib_candidates:
            lib_candidates = sorted((prefix / "lib").rglob("libastcenc*.a"))
        assert lib_candidates, f"No libastcenc*.a found in {build_dir} or {prefix / 'lib'}"
        shutil.copy2(lib_candidates[0], prefix / "lib" / "libastcenc.a")
        print(f"[extra] Installed {lib_candidates[0].name} -> {prefix / 'lib' / 'libastcenc.a'}")


def build_rav1e(src_dir: Path, prefix: Path, rustup_dir: Path) -> None:
    is_clang = (prefix / "lib" / "libc++.a").is_file() or "clang" in str(prefix)
    clang_bin = None
    if os.environ.get("CLANG_ROOT"):
        cand = Path(os.environ["CLANG_ROOT"]) / "bin"
        if cand.is_dir():
            clang_bin = cand
    if clang_bin is None:
        which_clang = shutil.which("x86_64-w64-mingw32-clang") or shutil.which("clang")
        if which_clang:
            clang_bin = Path(which_clang).parent
    if clang_bin is None:
        clang_bin = prefix.parent.parent / "clang_root" / "bin"
    install_bin = clang_bin if (is_clang and clang_bin.is_dir()) else (prefix.parent / "bin")
    cargo_bin = rustup_dir / ".cargo" / "bin"

    env = os.environ.copy()
    env.pop("LD_PRELOAD", None)
    env["RUSTUP_HOME"] = str(rustup_dir / ".rustup")
    env["CARGO_HOME"] = str(rustup_dir / ".cargo")
    env["PATH"] = f"{cargo_bin}:{install_bin}:{env.get('PATH', '')}"
    env.setdefault("CARGO_PROFILE_RELEASE_OPT_LEVEL", "3")
    env.setdefault("CARGO_PROFILE_RELEASE_LTO", "thin")
    env.setdefault("CARGO_PROFILE_RELEASE_CODEGEN_UNITS", "4")
    if os.environ.get("CARGO_BUILD_JOBS"):
        env["CARGO_BUILD_JOBS"] = os.environ["CARGO_BUILD_JOBS"]

    if is_clang:
        rust_target = "x86_64-pc-windows-gnullvm"
        env["CARGO_TARGET_X86_64_PC_WINDOWS_GNULLVM_LINKER"] = "x86_64-w64-mingw32-clang"
        env["CARGO_TARGET_X86_64_PC_WINDOWS_GNULLVM_AR"] = "x86_64-w64-mingw32-ar"
        env["CC_x86_64_pc_windows_gnullvm"] = "x86_64-w64-mingw32-clang"
        env["AR_x86_64_pc_windows_gnullvm"] = "x86_64-w64-mingw32-ar"
    else:
        rust_target = "x86_64-pc-windows-gnu"
        env["CARGO_TARGET_X86_64_PC_WINDOWS_GNU_LINKER"] = "x86_64-w64-mingw32-gcc"
        env["CARGO_TARGET_X86_64_PC_WINDOWS_GNU_AR"] = "x86_64-w64-mingw32-ar"
        env["CC_x86_64_pc_windows_gnu"] = "x86_64-w64-mingw32-gcc"
        env["AR_x86_64_pc_windows_gnu"] = "x86_64-w64-mingw32-ar"

    if not (cargo_bin / "cargo-cinstall").is_file():
        cargo_bin.mkdir(parents=True, exist_ok=True)
        dl = subprocess.run(
            [
                "bash",
                "-c",
                f"curl -fsSL https://github.com/lu-zero/cargo-c/releases/latest/download/cargo-c-x86_64-unknown-linux-musl.tar.gz | tar -xz -C '{cargo_bin}'",
            ],
            env=env,
        )
        if dl.returncode != 0 or not (cargo_bin / "cargo-cinstall").is_file():
            subprocess.run(["cargo", "install", "--locked", "cargo-c"], env=env, check=True)

    subprocess.run(["rustup", "target", "add", rust_target], env=env, check=True)

    cmd = [
        "cargo", "cinstall",
        "--manifest-path", str(src_dir / "Cargo.toml"),
        "--release",
        "--library-type=staticlib",
        "--crt-static",
        f"--target={rust_target}",
        f"--prefix={prefix}",
        f"--libdir={prefix / 'lib'}",
        f"--includedir={prefix / 'include'}",
        "--no-default-features",
        "--features=asm",
    ]
    print("[extra] Running:", " ".join(cmd))
    subprocess.run(cmd, cwd=str(src_dir), env=env, check=True)

    _strip_shared_artifacts(prefix, ["*rav1e*.dll", "*rav1e*.dll.a"])
    pc = _ensure_pc_in_lib(prefix, "rav1e.pc")
    if pc:
        _ensure_pc_libs_private(pc, ["-lws2_32", "-luserenv", "-lbcrypt", "-lntdll"])

def detect_meson_cross_arg(pkg_dir: Path) -> str:
    for cand in ("zstd.cmake", "libplacebo.cmake", "libva.cmake"):
        p = pkg_dir / cand
        if p.is_file():
            m = re.search(r"--cross-file=\S+", p.read_text(encoding="utf-8"))
            if m:
                return m.group(0)
    return "--cross-file=${MESON_CROSS}"


def make_recipes(meson_cross_arg: str) -> dict[str, tuple[str, str]]:
    """回傳 {pkg_name: (ffmpeg_enable_flag, cmake_content)}"""
    recipes: dict[str, tuple[str, str]] = {}

    recipes["openapv"] = (
        "--enable-liboapv",
        f"""ExternalProject_Add(openapv
    GIT_REPOSITORY https://github.com/AcademySoftwareFoundation/openapv.git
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
        -DOAPV_BUILD_STATIC_LIB=ON
        -DOAPV_BUILD_SHARED_LIB=OFF
        -DOAPV_BUILD_APPS=OFF
    BUILD_COMMAND ${{EXEC}} ninja -C <BINARY_DIR>
    INSTALL_COMMAND ${{EXEC}} ninja -C <BINARY_DIR> install
            COMMAND python3 {EXTRA_SCRIPT} --fix-pkg openapv ${{MINGW_INSTALL_PREFIX}} <SOURCE_DIR> <BINARY_DIR>
    LOG_DOWNLOAD 1 LOG_UPDATE 1 LOG_CONFIGURE 1 LOG_BUILD 1 LOG_INSTALL 1
)

force_rebuild_git(openapv)
cleanup(openapv install)
""",
    )

    recipes["xeve"] = (
        "--enable-libxeve",
        f"""ExternalProject_Add(xeve
    GIT_REPOSITORY https://github.com/mpeg5/xeve.git
    GIT_TAG master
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
        -DSET_PROF=MAIN
        -DXEVE_APP_STATIC_BUILD=ON
    BUILD_COMMAND ${{EXEC}} ninja -C <BINARY_DIR>
    INSTALL_COMMAND ${{EXEC}} ninja -C <BINARY_DIR> install
            COMMAND python3 {EXTRA_SCRIPT} --fix-pkg xeve ${{MINGW_INSTALL_PREFIX}} <SOURCE_DIR> <BINARY_DIR>
    LOG_DOWNLOAD 1 LOG_UPDATE 1 LOG_CONFIGURE 1 LOG_BUILD 1 LOG_INSTALL 1
)

force_rebuild_git(xeve)
cleanup(xeve install)
""",
    )

    recipes["xevd"] = (
        "--enable-libxevd",
        f"""ExternalProject_Add(xevd
    GIT_REPOSITORY https://github.com/mpeg5/xevd.git
    GIT_TAG master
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
        -DSET_PROF=MAIN
        -DXEVD_APP_STATIC_BUILD=ON
    BUILD_COMMAND ${{EXEC}} ninja -C <BINARY_DIR>
    INSTALL_COMMAND ${{EXEC}} ninja -C <BINARY_DIR> install
            COMMAND python3 {EXTRA_SCRIPT} --fix-pkg xevd ${{MINGW_INSTALL_PREFIX}} <SOURCE_DIR> <BINARY_DIR>
    LOG_DOWNLOAD 1 LOG_UPDATE 1 LOG_CONFIGURE 1 LOG_BUILD 1 LOG_INSTALL 1
)

force_rebuild_git(xevd)
cleanup(xevd install)
""",
    )

    recipes["svtjpegxs"] = (
        "--enable-libsvtjpegxs",
        f"""ExternalProject_Add(svtjpegxs
    GIT_REPOSITORY https://github.com/OpenVisualCloud/SVT-JPEG-XS.git
    GIT_TAG main
    SOURCE_DIR ${{SOURCE_LOCATION}}
    GIT_CLONE_FLAGS "--filter=tree:0"
    UPDATE_COMMAND ""
    CONFIGURE_COMMAND python3 {WAVE2_POST_SCRIPT} patch-svtjpegxs-src <SOURCE_DIR>
        COMMAND ${{EXEC}} CONF=1 cmake -H<SOURCE_DIR> -B<BINARY_DIR>
        -G Ninja
        -DCMAKE_BUILD_TYPE=Release
        -DCMAKE_TOOLCHAIN_FILE=${{TOOLCHAIN_FILE}}
        -DCMAKE_INSTALL_PREFIX=${{MINGW_INSTALL_PREFIX}}
        -DCMAKE_FIND_ROOT_PATH=${{MINGW_INSTALL_PREFIX}}
        -DBUILD_SHARED_LIBS=OFF
        -DBUILD_TESTING=OFF
        -DBUILD_APPS=OFF
        -DJPEGXS_LTO=OFF
    BUILD_COMMAND ${{EXEC}} ninja -C <BINARY_DIR>
    INSTALL_COMMAND ${{EXEC}} ninja -C <BINARY_DIR> install
            COMMAND python3 {EXTRA_SCRIPT} --fix-pkg svtjpegxs ${{MINGW_INSTALL_PREFIX}} <SOURCE_DIR> <BINARY_DIR>
    LOG_DOWNLOAD 1 LOG_UPDATE 1 LOG_CONFIGURE 1 LOG_BUILD 1 LOG_INSTALL 1
)

force_rebuild_git(svtjpegxs)
cleanup(svtjpegxs install)
""",
    )

    recipes["kvazaar"] = (
        "--enable-libkvazaar",
        f"""ExternalProject_Add(kvazaar
    GIT_REPOSITORY https://github.com/ultravideo/kvazaar.git
    GIT_TAG master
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
        -DBUILD_TESTS=OFF
        -DBUILD_KVAZAAR_BINARY=OFF
    BUILD_COMMAND ${{EXEC}} ninja -C <BINARY_DIR>
    INSTALL_COMMAND ${{EXEC}} ninja -C <BINARY_DIR> install
            COMMAND python3 {EXTRA_SCRIPT} --fix-pkg kvazaar ${{MINGW_INSTALL_PREFIX}} <SOURCE_DIR> <BINARY_DIR>
    LOG_DOWNLOAD 1 LOG_UPDATE 1 LOG_CONFIGURE 1 LOG_BUILD 1 LOG_INSTALL 1
)

force_rebuild_git(kvazaar)
cleanup(kvazaar install)
""",
    )

    recipes["liblc3"] = (
        "--enable-liblc3",
        f"""ExternalProject_Add(liblc3
    GIT_REPOSITORY https://github.com/google/liblc3.git
    GIT_TAG main
    SOURCE_DIR ${{SOURCE_LOCATION}}
    GIT_CLONE_FLAGS "--filter=tree:0"
    UPDATE_COMMAND ""
    CONFIGURE_COMMAND ${{EXEC}} CONF=1 meson setup <BINARY_DIR> <SOURCE_DIR>
        --prefix=${{MINGW_INSTALL_PREFIX}}
        --libdir=${{MINGW_INSTALL_PREFIX}}/lib
        {meson_cross_arg}
        --buildtype=release
        --default-library=static
        -Db_lto=false
        -Dtools=false
        -Dpython=false
    BUILD_COMMAND ${{EXEC}} ninja -C <BINARY_DIR>
    INSTALL_COMMAND ${{EXEC}} ninja -C <BINARY_DIR> install
    LOG_DOWNLOAD 1 LOG_UPDATE 1 LOG_CONFIGURE 1 LOG_BUILD 1 LOG_INSTALL 1
)

force_rebuild_git(liblc3)
force_meson_configure(liblc3)
cleanup(liblc3 install)
""",
    )

    recipes["openjpeg"] = (
        "--enable-libopenjpeg",
        f"""ExternalProject_Add(openjpeg
    GIT_REPOSITORY https://github.com/uclouvain/openjpeg.git
    GIT_TAG master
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
        -DBUILD_STATIC_LIBS=ON
        -DBUILD_CODEC=OFF
        -DBUILD_TESTING=OFF
        -DBUILD_DOC=OFF
        -DBUILD_PKGCONFIG_FILES=ON
    BUILD_COMMAND ${{EXEC}} ninja -C <BINARY_DIR>
    INSTALL_COMMAND ${{EXEC}} ninja -C <BINARY_DIR> install
            COMMAND python3 {EXTRA_SCRIPT} --fix-pkg openjpeg ${{MINGW_INSTALL_PREFIX}} <SOURCE_DIR> <BINARY_DIR>
    LOG_DOWNLOAD 1 LOG_UPDATE 1 LOG_CONFIGURE 1 LOG_BUILD 1 LOG_INSTALL 1
)

force_rebuild_git(openjpeg)
cleanup(openjpeg install)
""",
    )

    recipes["snappy"] = (
        "--enable-libsnappy",
        """ExternalProject_Add(snappy
    GIT_REPOSITORY https://github.com/google/snappy.git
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
        -DSNAPPY_BUILD_TESTS=OFF
        -DSNAPPY_BUILD_BENCHMARKS=OFF
        -DSNAPPY_FUZZING_BUILD=OFF
    BUILD_COMMAND ${EXEC} ninja -C <BINARY_DIR>
    INSTALL_COMMAND ${EXEC} ninja -C <BINARY_DIR> install
    LOG_DOWNLOAD 1 LOG_UPDATE 1 LOG_CONFIGURE 1 LOG_BUILD 1 LOG_INSTALL 1
)

force_rebuild_git(snappy)
cleanup(snappy install)
""",
    )

    recipes["astc-encoder"] = (
        "--enable-libastcenc",
        f"""ExternalProject_Add(astc-encoder
    GIT_REPOSITORY https://github.com/ARM-software/astc-encoder.git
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
        -DASTCENC_CLI=OFF
        -DASTCENC_SHAREDLIB=OFF
        -DASTCENC_ISA_SSE2=ON
        -DASTCENC_ISA_SSE41=OFF
        -DASTCENC_ISA_AVX2=OFF
        -DASTCENC_ISA_NATIVE=OFF
        -DASTCENC_UNITTEST=OFF
    BUILD_COMMAND ${{EXEC}} ninja -C <BINARY_DIR>
    INSTALL_COMMAND python3 {EXTRA_SCRIPT} --fix-pkg astc-encoder ${{MINGW_INSTALL_PREFIX}} <SOURCE_DIR> <BINARY_DIR>
    LOG_DOWNLOAD 1 LOG_UPDATE 1 LOG_CONFIGURE 1 LOG_BUILD 1 LOG_INSTALL 1
)

force_rebuild_git(astc-encoder)
cleanup(astc-encoder install)
""",
    )

    recipes["rav1e"] = (
        "--enable-librav1e",
        f"""ExternalProject_Add(rav1e
    GIT_REPOSITORY https://github.com/xiph/rav1e.git
    GIT_TAG master
    SOURCE_DIR ${{SOURCE_LOCATION}}
    GIT_CLONE_FLAGS "--filter=tree:0"
    UPDATE_COMMAND ""
    CONFIGURE_COMMAND ""
    BUILD_COMMAND ""
    INSTALL_COMMAND python3 {EXTRA_SCRIPT} --build-rav1e <SOURCE_DIR> ${{MINGW_INSTALL_PREFIX}} ${{RUSTUP_LOCATION}}
    LOG_DOWNLOAD 1 LOG_UPDATE 1 LOG_CONFIGURE 1 LOG_BUILD 1 LOG_INSTALL 1
)

force_rebuild_git(rav1e)
cleanup(rav1e install)
""",
    )

    return recipes


def apply_extra_codecs(pkg_dir: Path, license_mode: str = "gpl") -> None:
    skip = {s.strip() for s in os.environ.get("SKIP_EXTRA_CODECS", "").split(",") if s.strip()}
    meson_cross_arg = detect_meson_cross_arg(pkg_dir)
    recipes = make_recipes(meson_cross_arg)

    enabled_pkgs: list[str] = []
    enabled_flags: list[str] = ["--enable-libfdk-xhe-aac"] if license_mode == "nonfree" else []

    for pkg, (ff_flag, content) in recipes.items():
        if pkg in skip:
            continue
        (pkg_dir / f"{pkg}.cmake").write_text(content, encoding="utf-8", newline="\n")
        enabled_pkgs.append(pkg)
        enabled_flags.append(ff_flag)

    # 註冊進 packages/CMakeLists.txt（插在 ffmpeg 之前）
    cm_path = pkg_dir / "CMakeLists.txt"
    cm_txt = cm_path.read_text(encoding="utf-8")
    to_add = [p for p in enabled_pkgs if not re.search(rf"(?m)^\s*{re.escape(p)}\s*$", cm_txt)]
    if to_add:
        insert_block = "".join(f"    {p}\n" for p in to_add)
        cm_txt_new, n = re.subn(r"(?m)^([ \t]*ffmpeg[ \t]*)$", lambda m: insert_block + m.group(1), cm_txt, count=1)
        assert n == 1, "Failed to insert extra packages before ffmpeg in packages/CMakeLists.txt"
        cm_path.write_text(cm_txt_new, encoding="utf-8", newline="\n")

    # 修補 packages/ffmpeg.cmake：加入 DEPENDS、移除 --disable-decoder=libaom_av1、加入所有 --enable-lib*
    ff_path = pkg_dir / "ffmpeg.cmake"
    ft = ff_path.read_text(encoding="utf-8")

    # 0. 修補 aom.cmake：開啟 AV1 解碼器（上游預設 CONFIG_AV1_DECODER=0）
    aom_path = pkg_dir / "aom.cmake"
    if aom_path.is_file():
        at = aom_path.read_text(encoding="utf-8")
        at_new, n = re.subn(r"-DCONFIG_AV1_DECODER=(?:0|OFF)", "-DCONFIG_AV1_DECODER=1", at)
        if n > 0:
            aom_path.write_text(at_new, encoding="utf-8", newline="\n")
            print("[extra] Patched aom.cmake (CONFIG_AV1_DECODER=1)")
        elif "-DCONFIG_AV1_DECODER=1" not in at:
            raise RuntimeError("CONFIG_AV1_DECODER option not found in aom.cmake; inspect packages/aom.cmake")

    # 1. 移除 --disable-decoder=libaom_av1，並在 gpl 模式下強制移除 --enable-libfdk-xhe-aac
    ft = re.sub(r"(?m)^[ \t]*--disable-decoder=libaom_av1[ \t]*\r?\n", "", ft)
    if license_mode != "nonfree":
        ft = re.sub(r"(?m)^[ \t]*--enable-libfdk-xhe-aac[ \t]*\r?\n", "", ft)

    # 2. 加入 DEPENDS（優先插在 libsdl2 / mpeghdec / fdk-aac 之後，否則插在 GIT_REPOSITORY 之前）
    dep_add = [p for p in enabled_pkgs if not re.search(rf"(?m)^\s*{re.escape(p)}\s*$", ft)]
    if dep_add:
        dep_block = "".join(f"        {p}\n" for p in dep_add)
        ft_new, n = re.subn(
            r"(?m)^([ \t]*(?:libsdl2|mpeghdec|fdk-aac)[ \t]*\r?\n)",
            lambda m: m.group(1) + dep_block,
            ft,
            count=1,
        )
        if n == 0:
            ft_new, n = re.subn(
                r"(?m)^([ \t]*GIT_REPOSITORY\b)",
                lambda m: dep_block + m.group(1),
                ft,
                count=1,
            )
        assert n == 1, "Failed to inject DEPENDS into ffmpeg.cmake"
        ft = ft_new

    # 3. 加入 configure flags（優先插在 --enable-sdl2 / --enable-libmpeghdec / --enable-libfdk-aac 之後，否則插在 BUILD_COMMAND 前）
    flag_add = [f for f in enabled_flags if not re.search(rf"(?m)^\s*{re.escape(f)}\s*$", ft)]
    if flag_add:
        flag_block = "".join(f"        {f}\n" for f in flag_add)
        ft_new, n = re.subn(
            r"(?m)^([ \t]*--enable-(?:sdl2|libmpeghdec|libfdk-aac)[ \t]*\r?\n)",
            lambda m: m.group(1) + flag_block,
            ft,
            count=1,
        )
        if n == 0:
            ft_new, n = re.subn(
                r"(?m)^([ \t]*BUILD_COMMAND\s+\$\{MAKE\})",
                lambda m: flag_block + m.group(1),
                ft,
                count=1,
            )
        assert n == 1, "Failed to inject --enable flags into ffmpeg.cmake"
        ft = ft_new

    ff_path.write_text(ft, encoding="utf-8", newline="\n")
    # 4. 修補 mpv.cmake：允許雙 Rust staticlib（librav1e + libsubrandr）共用的 core/std 重複符號
    mpv_path = pkg_dir / "mpv.cmake"
    if mpv_path.is_file():
        mt = mpv_path.read_text(encoding="utf-8")
        if "--allow-multiple-definition" not in mt:
            lines = mt.splitlines(keepends=True)
            patched = False
            for idx, ln in enumerate(lines):
                if "-Dc_link_args=" in ln:
                    stripped = ln.rstrip("\r\n")
                    eol = ln[len(stripped):]
                    if stripped.endswith("]"):
                        lines[idx] = stripped[:-1] + ", '-Wl,--allow-multiple-definition']" + eol
                    elif stripped.endswith(("'", '"')):
                        q = stripped[-1]
                        lines[idx] = stripped[:-1] + " -Wl,--allow-multiple-definition" + q + eol
                    else:
                        lines[idx] = stripped + " -Wl,--allow-multiple-definition" + eol
                    patched = True
                    break
            if not patched:
                for idx, ln in enumerate(lines):
                    if ln.lstrip().startswith("BUILD_COMMAND"):
                        indent = ln[: len(ln) - len(ln.lstrip())]
                        lines.insert(idx, indent + "    -Dc_link_args='-Wl,--allow-multiple-definition'" + ln[len(ln.rstrip("\r\n")):])
                        lines.insert(idx + 1, indent + "    -Dcpp_link_args='-Wl,--allow-multiple-definition'" + ln[len(ln.rstrip("\r\n")):])
                        patched = True
                        break
            assert patched, "Failed to inject --allow-multiple-definition into mpv.cmake"
            mpv_path.write_text("".join(lines), encoding="utf-8", newline="\n")
            print("[extra] Patched mpv.cmake (added -Wl,--allow-multiple-definition for Rust staticlibs)")

    print(f"[extra] Applied Wave 1 codecs (license={license_mode}, +{len(enabled_pkgs)} libs, +{len(enabled_flags)} FFmpeg flags, libaom_av1 decoder enabled)")


def main() -> int:
    if len(sys.argv) == 6 and sys.argv[1] == "--fix-pkg":
        fix_pkg(sys.argv[2], Path(sys.argv[3]), Path(sys.argv[4]), Path(sys.argv[5]))
        return 0
    if len(sys.argv) == 5 and sys.argv[1] == "--build-rav1e":
        build_rav1e(Path(sys.argv[2]), Path(sys.argv[3]), Path(sys.argv[4]))
        return 0
    parser = argparse.ArgumentParser(description="Apply Wave 1b extra codecs overlay to mpv-winbuild-cmake.")
    parser.add_argument("packages_dir", type=Path, help="Path to mpv-winbuild-cmake/packages")
    parser.add_argument("--license", choices=["gpl", "nonfree"], default="gpl", help="License mode (default: gpl)")
    args = parser.parse_args()
    apply_extra_codecs(args.packages_dir, license_mode=args.license)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

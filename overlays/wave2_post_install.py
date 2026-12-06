#!/usr/bin/env python3
"""Post-install static-link & pkg-config fixups for Wave 2 codecs."""

from __future__ import annotations

import sys
from pathlib import Path


def ensure_libs_private(pc_path: Path, flags: list[str]) -> None:
    if not pc_path.is_file():
        return
    txt = pc_path.read_text(encoding="utf-8")
    lines = txt.splitlines()
    idx = next((i for i, ln in enumerate(lines) if ln.startswith("Libs.private:")), None)
    if idx is None:
        lines.append("Libs.private: " + " ".join(flags))
    else:
        existing = lines[idx].split()
        add = [f for f in flags if f not in existing]
        if add:
            lines[idx] = lines[idx].rstrip() + " " + " ".join(add)
    pc_path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")


def fix_twolame(prefix: Path) -> None:
    hdr = prefix / "include" / "twolame.h"
    assert hdr.is_file(), f"Missing {hdr}"
    txt = hdr.read_text(encoding="utf-8")
    marker = "/* wave2-static-guard */"
    if marker not in txt:
        guard = (
            f"{marker}\n"
            "#ifndef LIBTWOLAME_STATIC\n"
            "#define LIBTWOLAME_STATIC 1\n"
            "#endif\n\n"
        )
        hdr.write_text(guard + txt, encoding="utf-8", newline="\n")

    pc = prefix / "lib" / "pkgconfig" / "twolame.pc"
    if pc.is_file():
        pt = pc.read_text(encoding="utf-8")
        if "-DLIBTWOLAME_STATIC" not in pt:
            pt = pt.replace("Cflags:", "Cflags: -DLIBTWOLAME_STATIC", 1)
            pc.write_text(pt, encoding="utf-8", newline="\n")
    print("[wave2-post] twolame static guard applied")


def fix_opencore_amr(prefix: Path) -> None:
    for name in ("opencore-amrnb.pc", "opencore-amrwb.pc"):
        pc = prefix / "lib" / "pkgconfig" / name
        assert pc.is_file(), f"Missing {pc}"
        ensure_libs_private(pc, ["-lstdc++", "-lm"])
    print("[wave2-post] opencore-amrnb/wb .pc updated")


def fix_aribb24(prefix: Path) -> None:
    pc = prefix / "lib" / "pkgconfig" / "aribb24.pc"
    assert pc.is_file(), f"Missing {pc}"
    txt = pc.read_text(encoding="utf-8")
    if "libpng" not in txt and "-lpng" not in txt:
        txt = txt.rstrip() + "\nRequires.private: libpng\n"
    pc.write_text(txt, encoding="utf-8", newline="\n")
    print("[wave2-post] aribb24.pc verified")


def fix_xavs2(prefix: Path) -> None:
    pc_dir = prefix / "lib" / "pkgconfig"
    pc_dir.mkdir(parents=True, exist_ok=True)
    pc = pc_dir / "xavs2.pc"
    if not pc.is_file():
        pc.write_text(
            f"prefix={prefix}\n"
            "exec_prefix=${prefix}\n"
            "libdir=${exec_prefix}/lib\n"
            "includedir=${prefix}/include\n\n"
            "Name: xavs2\n"
            "Description: AVS2-P2/IEEE1857.4 video encoder\n"
            "Version: 1.4.0\n"
            "Libs: -L${libdir} -lxavs2\n"
            "Libs.private: -lstdc++ -lpthread -lm\n"
            "Cflags: -I${includedir}\n",
            encoding="utf-8",
            newline="\n",
        )
    else:
        ensure_libs_private(pc, ["-lstdc++", "-lpthread", "-lm"])
    print("[wave2-post] xavs2.pc verified")


def fix_lcevc_dec(prefix: Path) -> None:
    pc = prefix / "lib" / "pkgconfig" / "lcevc_dec.pc"
    if not pc.is_file():
        alt = prefix / "share" / "pkgconfig" / "lcevc_dec.pc"
        if alt.is_file():
            pc.parent.mkdir(parents=True, exist_ok=True)
            pc.write_text(alt.read_text(encoding="utf-8"), encoding="utf-8", newline="\n")
    assert pc.is_file(), f"Missing lcevc_dec.pc under {prefix}"
    ensure_libs_private(pc, ["-lstdc++", "-lm"])
    print("[wave2-post] lcevc_dec.pc verified:")
    print(pc.read_text(encoding="utf-8").strip())


def patch_svtjpegxs_src(src_dir: Path) -> None:
    import re
    simd_flags = {
        "ASM_SSE4_1": "-msse4.1",
        "ASM_SSE4_2": "-msse4.2 -mpopcnt",
        "ASM_AVX2": "-mavx2 -mfma -mbmi -mbmi2 -mpopcnt -mlzcnt",
        "ASM_AVX512": "-mavx2 -mfma -mbmi -mbmi2 -mpopcnt -mlzcnt -mavx512f -mavx512bw -mavx512cd -mavx512dq -mavx512vl",
    }
    count = 0
    for sub, flags in simd_flags.items():
        marker = f"# wave2-clang-v2-{sub.lower()}"
        for cm in sorted(src_dir.glob(f"Source/Lib/*/{sub}/CMakeLists.txt")):
            txt = cm.read_text(encoding="utf-8")
            if marker not in txt:
                txt = re.sub(
                    r"^# wave2-clang-[^\n]*\nif\(NOT MSVC\)\n[^\n]*\nendif\(\)\n+",
                    "",
                    txt,
                )
                patch = (
                    f"{marker}\n"
                    "if(NOT MSVC)\n"
                    f"    add_compile_options({flags})\n"
                    "endif()\n\n"
                )
                cm.write_text(patch + txt, encoding="utf-8", newline="\n")
            count += 1
    assert count > 0, f"No ASM_* CMakeLists.txt found under {src_dir}"
    print(f"[wave2-post] svtjpegxs patched {count} SIMD CMakeLists.txt files (v2: SSE4.1/AVX2/AVX512+BMI2)")

def patch_lcevc_src(src_dir: Path) -> None:
    hdr = src_dir / "src" / "common" / "include" / "LCEVC" / "common" / "detail" / "threads_win32.h"
    assert hdr.is_file(), f"Missing {hdr}"
    txt = hdr.read_text(encoding="utf-8")
    if "<errno.h>" not in txt:
        txt = "#include <errno.h>\n" + txt
        hdr.write_text(txt, encoding="utf-8", newline="\n")
    pl = src_dir / "src" / "api_utility" / "src" / "picture_layout.cpp"
    if pl.is_file():
        pt = pl.read_text(encoding="utf-8")
        if "<cstdlib>" not in pt:
            pt = "#include <cstdlib>\n" + pt
            pl.write_text(pt, encoding="utf-8", newline="\n")
    print("[wave2-post] lcevc_dec patched (<errno.h> + <cstdlib> for Clang/libc++)")


def patch_codec2_src(src_dir: Path) -> None:
    lsp_h = src_dir / "src" / "lsp.h"
    assert lsp_h.is_file(), f"Missing {lsp_h}"
    txt = lsp_h.read_text(encoding="utf-8")
    marker = "/* wave2-codec2-ns */"
    if marker not in txt:
        guard = (
            f"{marker}\n"
            "#ifndef lpc_to_lsp\n"
            "#define lpc_to_lsp codec2_lpc_to_lsp\n"
            "#endif\n"
            "#ifndef lsp_to_lpc\n"
            "#define lsp_to_lpc codec2_lsp_to_lpc\n"
            "#endif\n\n"
        )
        lsp_h.write_text(guard + txt, encoding="utf-8", newline="\n")
    print("[wave2-post] codec2 src/lsp.h namespaced for GCC & Clang ThinLTO")


def fix_codec2(prefix: Path) -> None:
    import shutil
    import subprocess
    lib = prefix / "lib" / "libcodec2.a"
    lib64 = prefix / "lib64" / "libcodec2.a"
    if not lib.is_file() and lib64.is_file():
        lib.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(lib64, lib)
    hdr = prefix / "include" / "codec2" / "codec2.h"
    assert lib.is_file(), f"Missing {lib}"
    assert hdr.is_file(), f"Missing {hdr}"

    nm = shutil.which(f"{prefix.name}-nm") or str(prefix.parent / "bin" / f"{prefix.name}-nm")
    if Path(nm).is_file():
        res = subprocess.run([nm, str(lib)], capture_output=True, text=True)
        if "codec2_lpc_to_lsp" not in res.stdout and " lpc_to_lsp" in res.stdout:
            objcopy = shutil.which(f"{prefix.name}-objcopy") or str(prefix.parent / "bin" / f"{prefix.name}-objcopy")
            ranlib = shutil.which(f"{prefix.name}-ranlib") or str(prefix.parent / "bin" / f"{prefix.name}-ranlib")
            subprocess.run(
                [objcopy, "--redefine-sym", "lpc_to_lsp=codec2_lpc_to_lsp", "--redefine-sym", "lsp_to_lpc=codec2_lsp_to_lpc", str(lib)],
                check=True,
            )
            subprocess.run([ranlib, str(lib)], check=True)
    print("[wave2-post] codec2 static lib & header verified (ThinLTO-safe)")

def main() -> int:
    if len(sys.argv) != 3:
        print("Usage: wave2_post_install.py <pkg> <prefix>", file=sys.stderr)
        return 2
    pkg, prefix = sys.argv[1], Path(sys.argv[2])
    handlers = {
        "twolame": fix_twolame,
        "opencore-amr": fix_opencore_amr,
        "aribb24": fix_aribb24,
        "xavs2": fix_xavs2,
        "lcevc_dec": fix_lcevc_dec,
        "codec2": fix_codec2,
        "patch-codec2-src": patch_codec2_src,
        "patch-lcevc-src": patch_lcevc_src,
        "patch-svtjpegxs-src": patch_svtjpegxs_src,
    }
    if pkg not in handlers:
        raise ValueError(f"Unknown package: {pkg}")
    handlers[pkg](prefix)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

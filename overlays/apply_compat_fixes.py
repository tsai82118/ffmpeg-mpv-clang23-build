#!/usr/bin/env python3
from pathlib import Path
import argparse
import os
import re
import shutil
import subprocess
import sys

SCRIPT_DIR = Path(__file__).resolve().parent
COMPAT_SCRIPT = Path(__file__).resolve().as_posix()
SAFE_PATCH_SCRIPT = (SCRIPT_DIR / "safe_git_patch.sh").as_posix()


def patch_gme_source(src_dir: Path) -> None:
    header = src_dir / "gme" / "blargg_source.h"
    if not header.is_file():
        return
    txt = header.read_text(encoding="utf-8", errors="replace")
    if "debug_printf(...)" in txt:
        return
    guard = (
        "\n#ifndef debug_printf\n"
        "#define debug_printf(...) do { } while (0)\n"
        "#endif\n"
    )
    header.write_text(txt + guard, encoding="utf-8")
    print(f"[compat] Added debug_printf guard to {header}")


def fix_mpeghdec_pc(install_prefix: Path) -> None:
    share_pc_dir = install_prefix / "share" / "pkgconfig"
    lib_pc_dir = install_prefix / "lib" / "pkgconfig"
    pc_files = []
    for d in (share_pc_dir, lib_pc_dir):
        if d.is_dir():
            pc_files.extend(sorted(d.glob("*mpeghdec*.pc")))

    if not pc_files:
        print(f"[compat] Warning: no *mpeghdec*.pc found under {install_prefix}")
        return

    def _add_static_flag(m: re.Match) -> str:
        rest = m.group(1).strip()
        return f"Cflags: -DMPEGHDEC_STATIC {rest}" if rest else "Cflags: -DMPEGHDEC_STATIC"

    for pc in pc_files:
        txt = pc.read_text(encoding="utf-8")
        if "MPEGHDEC_STATIC" not in txt:
            if re.search(r"(?m)^Cflags:", txt):
                txt = re.sub(r"(?m)^Cflags:(.*)$", _add_static_flag, txt, count=1)
            else:
                txt = txt.rstrip() + "\nCflags: -DMPEGHDEC_STATIC\n"
            pc.write_text(txt, encoding="utf-8")
            print(f"[compat] Added -DMPEGHDEC_STATIC to {pc}")

    lib_pc_dir.mkdir(parents=True, exist_ok=True)
    for pc in sorted(share_pc_dir.glob("*mpeghdec*.pc")):
        dst = lib_pc_dir / pc.name
        shutil.copy2(pc, dst)
        print(f"[compat] Synced {pc} -> {dst}")


def patch_ffmpeg_vvdec(src_dir: Path) -> None:
    patch_file = SCRIPT_DIR / "patches" / "v9-libvvdec.patch"
    if not patch_file.is_file():
        alt_patch = SCRIPT_DIR / "v9-libvvdec.patch"
        if alt_patch.is_file():
            patch_file = alt_patch
    if not patch_file.is_file():
        raise SystemExit(f"Missing patch file: {patch_file}")

    cfg = src_dir / "configure"
    dec_c = src_dir / "libavcodec" / "libvvdec.c"
    if dec_c.is_file() and cfg.is_file() and "libvvdec" in cfg.read_text(encoding="utf-8", errors="replace"):
        print("[compat] libvvdec patch already applied to ffmpeg")
        return

    # 優先使用 git apply（原子操作）
    res = subprocess.run(
        ["git", "-C", str(src_dir), "apply", "--whitespace=fix", str(patch_file)],
        capture_output=True,
        text=True,
    )
    if res.returncode == 0:
        print("[compat] Applied v9-libvvdec.patch to ffmpeg via git apply")
        return

    # 若 FFmpeg master 上下文微調，改用 GNU patch --fuzz=3 容錯套用
    subprocess.run(["git", "-C", str(src_dir), "checkout", "--", "."], check=False)
    if dec_c.exists():
        dec_c.unlink()

    res2 = subprocess.run(
        ["patch", "-p1", "--fuzz=3", "--batch", "--forward", "-d", str(src_dir), "-i", str(patch_file)],
        capture_output=True,
        text=True,
    )
    if res2.returncode == 0:
        print("[compat] Applied v9-libvvdec.patch to ffmpeg via patch --fuzz=3")
        return

    print("=== git apply stderr ===", file=sys.stderr)
    print(res.stderr, file=sys.stderr)
    print("=== patch stdout/stderr ===", file=sys.stderr)
    print(res2.stdout, res2.stderr, file=sys.stderr)
    for rej in sorted(src_dir.rglob("*.rej")):
        print(f"=== REJECT: {rej} ===", file=sys.stderr)
        print(rej.read_text(encoding="utf-8", errors="replace"), file=sys.stderr)
    raise SystemExit(1)


def patch_packages(pkg_dir: Path, license_mode: str = "gpl") -> None:
    if not pkg_dir.is_dir():
        raise SystemExit(f"Package directory not found: {pkg_dir}")

    # A. game-music-emu: C++14 + debug_printf fallback macro
    gme_cmake = pkg_dir / "game-music-emu.cmake"
    if gme_cmake.is_file():
        s = gme_cmake.read_text(encoding="utf-8")
        changed = False
        if "-DCMAKE_CXX_STANDARD=14" not in s:
            m = re.search(r"^([ \t]*)-DCMAKE_BUILD_TYPE=Release\r?$", s, flags=re.M)
            if m:
                indent = m.group(1)
                repl = (
                    f"{indent}-DCMAKE_BUILD_TYPE=Release\n"
                    f"{indent}-DCMAKE_CXX_STANDARD=14\n"
                    f"{indent}-DCMAKE_CXX_STANDARD_REQUIRED=ON"
                )
                s = s[: m.start()] + repl + s[m.end() :]
                changed = True

        gme_patch_line = (
            f"    PATCH_COMMAND python3 {COMPAT_SCRIPT} "
            "--patch-gme <SOURCE_DIR>"
        )
        if "apply_compat_fixes.py --patch-gme" not in s:
            if re.search(r'^[ \t]*PATCH_COMMAND\s+""\s*$', s, flags=re.M):
                s = re.sub(r'^[ \t]*PATCH_COMMAND\s+""\s*$', lambda _: gme_patch_line, s, count=1, flags=re.M)
                changed = True
            elif "PATCH_COMMAND" not in s:
                s, n = re.subn(
                    r"^([ \t]*)CONFIGURE_COMMAND\b",
                    lambda m: f"{gme_patch_line}\n{m.group(1)}CONFIGURE_COMMAND",
                    s,
                    count=1,
                    flags=re.M,
                )
                if n > 0:
                    changed = True

        if changed:
            gme_cmake.write_text(s, encoding="utf-8")
            print("[compat] Patched game-music-emu.cmake")

    # A2. mpeghdec: 預設分支改為 main + Python 修補 mpeghdec.pc
    mpegh_cmake = pkg_dir / "mpeghdec.cmake"
    if mpegh_cmake.is_file():
        mt = mpegh_cmake.read_text(encoding="utf-8")
        m_changed = False
        if "GIT_TAG " not in mt:
            out_lines = []
            added = False
            for line in mt.splitlines(keepends=True):
                out_lines.append(line)
                if not added and "GIT_REPOSITORY " in line:
                    indent = line[: len(line) - len(line.lstrip(" \t"))]
                    out_lines.append(f"{indent}GIT_TAG main\n")
                    added = True
            if added:
                mt = "".join(out_lines)
                m_changed = True

        mt, n = re.subn(
            r'^([ \t]*)COMMAND\s+bash\s+-c\s+"[^\n]*MPEGHDEC_STATIC[^\n]*"[ \t]*$',
            lambda m: f"{m.group(1)}COMMAND python3 {COMPAT_SCRIPT} --fix-mpeghdec-pc ${{MINGW_INSTALL_PREFIX}}",
            mt,
            flags=re.M,
        )
        if n > 0:
            m_changed = True

        if m_changed:
            mpegh_cmake.write_text(mt, encoding="utf-8")
            print("[compat] Patched mpeghdec.cmake (GIT_TAG main + Python pc fixer)")

    # A3. ngtcp2: 將靜態相依函式庫移至 CMAKE_C_STANDARD_LIBRARIES（解決 GNU ld 連結順序）
    ngtcp2_cmake = pkg_dir / "ngtcp2.cmake"
    if ngtcp2_cmake.is_file():
        nt = ngtcp2_cmake.read_text(encoding="utf-8")
        if "CMAKE_C_STANDARD_LIBRARIES" not in nt:
            out_lines = []
            replaced = False
            for line in nt.splitlines(keepends=True):
                if "-DCMAKE_C_FLAGS=" in line and "-lz" in line:
                    indent = line[: len(line) - len(line.lstrip(" \t"))]
                    out_lines.append(indent + "-DCMAKE_TRY_COMPILE_PLATFORM_VARIABLES=CMAKE_C_STANDARD_LIBRARIES\n")
                    out_lines.append(
                        indent + '"-DCMAKE_C_STANDARD_LIBRARIES=\'-lz -lbrotlienc -lbrotlidec -lbrotlicommon -lzstd '
                        '-lws2_32 -lbcrypt -lcrypt32 -lkernel32 -luser32 -lgdi32 -lwinspool -lshell32 '
                        '-lole32 -loleaut32 -luuid -lcomdlg32 -ladvapi32\'"\n'
                    )
                    replaced = True
                else:
                    out_lines.append(line)
            if replaced:
                ngtcp2_cmake.write_text("".join(out_lines), encoding="utf-8")
                print("[compat] Patched ngtcp2.cmake (moved static deps to CMAKE_C_STANDARD_LIBRARIES)")

    # A4. curl: 僅留巨集在 CMAKE_C_FLAGS，將靜態相依函式庫移至 CMAKE_C_STANDARD_LIBRARIES
    curl_cmake = pkg_dir / "curl.cmake"
    if curl_cmake.is_file():
        ct = curl_cmake.read_text(encoding="utf-8")
        if "CMAKE_C_STANDARD_LIBRARIES" not in ct:
            out_lines = []
            replaced = False
            for line in ct.splitlines(keepends=True):
                if "-DCMAKE_C_FLAGS=" in line and "-DNGHTTP3_STATICLIB" in line:
                    indent = line[: len(line) - len(line.lstrip(" \t"))]
                    out_lines.append(
                        indent + '"-DCMAKE_C_FLAGS=\'-DNGHTTP3_STATICLIB -DNGHTTP2_STATICLIB -DNGTCP2_STATICLIB\'"\n'
                    )
                    out_lines.append(indent + "-DCMAKE_TRY_COMPILE_PLATFORM_VARIABLES=CMAKE_C_STANDARD_LIBRARIES\n")
                    out_lines.append(
                        indent + '"-DCMAKE_C_STANDARD_LIBRARIES=\'-lz -lbrotlienc -lbrotlidec -lbrotlicommon -lzstd '
                        '-lws2_32 -lbcrypt -lcrypt32 -lsecur32 -lkernel32 -luser32 -lgdi32 -lwinspool -lshell32 '
                        '-lole32 -loleaut32 -luuid -lcomdlg32 -ladvapi32\'"\n'
                    )
                    replaced = True
                else:
                    out_lines.append(line)
            if replaced:
                curl_cmake.write_text("".join(out_lines), encoding="utf-8")
                print("[compat] Patched curl.cmake (moved static deps to CMAKE_C_STANDARD_LIBRARIES)")

    # A5. ffmpeg: 保留 --enable-libvvdec、套用 v9-libvvdec.patch，並補上 --extra-ldflags 外層雙引號
    ffmpeg_cmake = pkg_dir / "ffmpeg.cmake"
    if ffmpeg_cmake.is_file():
        ft = ffmpeg_cmake.read_text(encoding="utf-8")
        f_changed = False

        # 修正 --extra-ldflags 未加外層雙引號導致被 CMake 拆參數的問題
        out_lines = []
        for line in ft.splitlines(keepends=True):
            if line.strip() == "--extra-ldflags='-static -static-libgcc -static-libstdc++'":
                indent = line[: len(line) - len(line.lstrip(" \t"))]
                out_lines.append(indent + '"--extra-ldflags=\'-static -static-libgcc -static-libstdc++\'"\n')
                f_changed = True
            else:
                out_lines.append(line)
        ft = "".join(out_lines)

        ff_patch_line = (
            f"    PATCH_COMMAND python3 {COMPAT_SCRIPT} "
            "--patch-ffmpeg-vvdec <SOURCE_DIR>"
        )
        if "--patch-ffmpeg-vvdec" not in ft:
            if re.search(r'^[ \t]*PATCH_COMMAND\s+""\s*$', ft, flags=re.M):
                ft = re.sub(r'^[ \t]*PATCH_COMMAND\s+""\s*$', lambda _: ff_patch_line, ft, count=1, flags=re.M)
                f_changed = True
            elif "PATCH_COMMAND" not in ft:
                ft, n = re.subn(
                    r"^([ \t]*)CONFIGURE_COMMAND\b",
                    lambda m: f"{ff_patch_line}\n{m.group(1)}CONFIGURE_COMMAND",
                    ft,
                    count=1,
                    flags=re.M,
                )
                if n > 0:
                    f_changed = True

        if f_changed:
            ffmpeg_cmake.write_text(ft, encoding="utf-8")
            print("[compat] Patched ffmpeg.cmake (v9-libvvdec.patch + quoted --extra-ldflags)")

    # B. 將所有 git am --3way <pkg>-*.patch 改為冪等且容錯的 safe_git_patch.sh
    git_am_re = re.compile(
        r"^([ \t]*)PATCH_COMMAND\s+\$\{EXEC\}\s+git\s+am\s+--3way\s+"
        r"\$\{CMAKE_CURRENT_SOURCE_DIR\}/([A-Za-z0-9_.+-]+)-\*\.patch[ \t]*$",
        flags=re.M,
    )
    patched_git_am = []
    for cf in sorted(pkg_dir.glob("*.cmake")):
        ct = cf.read_text(encoding="utf-8")
        new_ct, count = git_am_re.subn(
            lambda m: f"{m.group(1)}PATCH_COMMAND {SAFE_PATCH_SCRIPT} <SOURCE_DIR> ${{CMAKE_CURRENT_SOURCE_DIR}} {m.group(2)}",
            ct,
        )
        if count > 0 and new_ct != ct:
            cf.write_text(new_ct, encoding="utf-8")
            patched_git_am.append(cf.name)

    if patched_git_am:
        print(f"[compat] Routed PATCH_COMMAND through safe_git_patch.sh ({len(patched_git_am)} files)")

    extra_script = SCRIPT_DIR / "apply_extra_codecs.py"
    if extra_script.is_file() and os.environ.get("ENABLE_EXTRA_CODECS", "1") != "0":
        subprocess.run([sys.executable, str(extra_script), str(pkg_dir), "--license", license_mode], check=True)


def main() -> int:
    if len(sys.argv) == 3 and sys.argv[1] == "--patch-gme":
        patch_gme_source(Path(sys.argv[2]))
        return 0
    if len(sys.argv) == 3 and sys.argv[1] == "--fix-mpeghdec-pc":
        fix_mpeghdec_pc(Path(sys.argv[2]))
        return 0
    if len(sys.argv) == 3 and sys.argv[1] == "--patch-ffmpeg-vvdec":
        patch_ffmpeg_vvdec(Path(sys.argv[2]))
        return 0
    parser = argparse.ArgumentParser(description="Apply compatibility and extra codec fixes to mpv-winbuild-cmake packages.")
    parser.add_argument("packages_dir", type=Path, help="Path to mpv-winbuild-cmake/packages")
    parser.add_argument("--license", choices=["gpl", "nonfree"], default="gpl", help="License mode (default: gpl)")
    args = parser.parse_args()
    patch_packages(args.packages_dir, license_mode=args.license)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

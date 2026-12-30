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
SAFE_MAKE_SCRIPT = (SCRIPT_DIR / "safe_make.sh").as_posix()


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


def fix_gme_pc(install_prefix: Path) -> None:
    for sub in ("bin", "lib", "lib64"):
        d = install_prefix / sub
        if not d.is_dir():
            continue
        for pat in ("*gme*.dll", "*gme*.dll.a"):
            for artifact in d.rglob(pat):
                if artifact.is_file() or artifact.is_symlink():
                    artifact.unlink()
                    print(f"[compat] Removed shared artifact: {artifact}")

    lib_a = install_prefix / "lib" / "libgme.a"
    lib64_a = install_prefix / "lib64" / "libgme.a"
    if not lib_a.is_file() and lib64_a.is_file():
        lib_a.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(lib64_a, lib_a)
        print(f"[compat] Copied {lib64_a} -> {lib_a}")

    lib_pc_dir = install_prefix / "lib" / "pkgconfig"
    dst_pc = lib_pc_dir / "libgme.pc"
    if not dst_pc.is_file():
        for alt_dir in (install_prefix / "lib64" / "pkgconfig", install_prefix / "share" / "pkgconfig"):
            cand = alt_dir / "libgme.pc"
            if cand.is_file():
                lib_pc_dir.mkdir(parents=True, exist_ok=True)
                shutil.copy2(cand, dst_pc)
                print(f"[compat] Synced {cand} -> {dst_pc}")
                break

    if dst_pc.is_file():
        use_libcxx = (install_prefix / "lib" / "libc++.a").is_file() or ("clang" in str(install_prefix))
        target_cxx_lib = "-lc++" if use_libcxx else "-lstdc++"
        txt = dst_pc.read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n")
        lines = txt.splitlines()
        idx = next((i for i, ln in enumerate(lines) if ln.startswith("Libs.private:")), None)
        if idx is None:
            lines.append(f"Libs.private: {target_cxx_lib}")
        else:
            raw_val = lines[idx][len("Libs.private:") :].strip()
            new_tokens: list[str] = []
            for tok in raw_val.split():
                mapped = "-lc++" if (use_libcxx and tok == "-lstdc++") else tok
                if mapped not in new_tokens:
                    new_tokens.append(mapped)
            if target_cxx_lib not in new_tokens:
                new_tokens.append(target_cxx_lib)
            lines[idx] = "Libs.private: " + " ".join(new_tokens)
        dst_pc.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
        print(f"[compat] Normalized {dst_pc} (Libs.private uses {target_cxx_lib})")


def _extract_patch_new_files(patch_file: Path) -> list[str]:
    new_files: list[str] = []
    saw_dev_null = False
    for line in patch_file.read_text(encoding="utf-8", errors="replace").splitlines():
        if line == "--- /dev/null":
            saw_dev_null = True
            continue
        if saw_dev_null and line.startswith("+++ b/"):
            rel = line[len("+++ b/"):].strip()
            if rel and not rel.startswith("/") and ".." not in Path(rel).parts:
                new_files.append(rel)
        saw_dev_null = False
    return new_files


def _remove_untracked_patch_new_files(src_dir: Path, relpaths: list[str]) -> None:
    for rel in relpaths:
        target = src_dir / rel
        if not target.exists():
            continue
        tracked = subprocess.run(
            ["git", "-C", str(src_dir), "ls-files", "--error-unmatch", "--", rel],
            capture_output=True,
            text=True,
        )
        if tracked.returncode != 0:
            target.unlink()


def patch_ffmpeg_vvdec(src_dir: Path) -> None:
    patch_file = SCRIPT_DIR / "patches" / "v9-libvvdec.patch"
    if not patch_file.is_file():
        alt_patch = SCRIPT_DIR / "v9-libvvdec.patch"
        if alt_patch.is_file():
            patch_file = alt_patch
    if not patch_file.is_file():
        raise SystemExit(f"Missing patch file: {patch_file}")

    cfg = src_dir / "configure"
    makefile = src_dir / "libavcodec" / "Makefile"
    allcodecs = src_dir / "libavcodec" / "allcodecs.c"
    dec_c = src_dir / "libavcodec" / "libvvdec.c"

    rev_check = subprocess.run(
        ["git", "-C", str(src_dir), "apply", "--reverse", "--check", str(patch_file)],
        capture_output=True,
        text=True,
    )
    if rev_check.returncode == 0 or (
        dec_c.is_file()
        and cfg.is_file()
        and makefile.is_file()
        and allcodecs.is_file()
        and "libvvdec" in cfg.read_text(encoding="utf-8", errors="replace")
        and "libvvdec" in makefile.read_text(encoding="utf-8", errors="replace")
        and "libvvdec" in allcodecs.read_text(encoding="utf-8", errors="replace")
    ):
        print("[compat] libvvdec patch already applied to ffmpeg")
        return

    new_files = _extract_patch_new_files(patch_file) or ["libavcodec/libvvdec.c"]
    _remove_untracked_patch_new_files(src_dir, new_files)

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
    _remove_untracked_patch_new_files(src_dir, new_files)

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


def patch_libzvbi_source(src_dir: Path) -> None:
    makefile_am = src_dir / "src" / "Makefile.am"
    if not makefile_am.is_file():
        return
    orig = makefile_am.read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n")
    out_lines: list[str] = []
    changed = False
    for line in orig.splitlines(keepends=True):
        if line.startswith("\t"):
            updated = (
                line.replace("-o xbmfont-tmp ", "-o xbmfont-$@-tmp ")
                .replace("./xbmfont-tmp ", "./xbmfont-$@-tmp ")
                .replace("rm -f xbmfont-tmp xbmfont-tmp.exe", "rm -f xbmfont-$@-tmp xbmfont-$@-tmp.exe")
            )
            if updated != line:
                changed = True
            out_lines.append(updated)
        else:
            out_lines.append(line)
    if changed:
        makefile_am.write_text("".join(out_lines), encoding="utf-8", newline="\n")
        print("[compat] Patched libzvbi src/Makefile.am (per-target xbmfont-$@-tmp for parallel safety)")


def patch_packages(pkg_dir: Path, license_mode: str = "gpl") -> None:
    if not pkg_dir.is_dir():
        raise SystemExit(f"Package directory not found: {pkg_dir}")

    # A. game-music-emu: GitHub mirror (bitbucket deactivated), static-only Clang/LGPL flags, debug_printf & pc fixer
    gme_cmake = pkg_dir / "game-music-emu.cmake"
    if gme_cmake.is_file():
        s = gme_cmake.read_text(encoding="utf-8").replace("\r\n", "\n")
        orig_s = s

        s = re.sub(
            r"https://bitbucket\.org/mpyne/game-music-emu(?:\.git)?/?",
            "https://github.com/libgme/game-music-emu.git",
            s,
        )

        gme_flags = [
            ("CMAKE_CXX_STANDARD", "14"),
            ("CMAKE_CXX_STANDARD_REQUIRED", "ON"),
            ("BUILD_SHARED_LIBS", "OFF"),
            ("GME_BUILD_SHARED", "OFF"),
            ("GME_BUILD_STATIC", "ON"),
            ("GME_BUILD_TESTING", "OFF"),
            ("GME_BUILD_EXAMPLES", "OFF"),
            ("GME_ENABLE_UBSAN", "OFF"),
            ("ENABLE_UBSAN", "OFF"),
            ("GME_YM2612_EMU", "Nuked"),
        ]
        missing_flags: list[str] = []
        for key, val in gme_flags:
            flag_re = re.compile(rf"^([ \t]*)-D{re.escape(key)}=[^\r\n]*(\r?\n)?", flags=re.M)
            found = False

            def _normalize_flag(m: re.Match[str], *, flag_val: str = val) -> str:
                nonlocal found
                if found:
                    return ""
                found = True
                return f"{m.group(1)}-D{key}={flag_val}{m.group(2) or ''}"

            s = flag_re.sub(_normalize_flag, s)
            if not found:
                missing_flags.append(f"-D{key}={val}")

        if missing_flags:
            m = re.search(r"^([ \t]*)-DCMAKE_BUILD_TYPE=Release\r?$", s, flags=re.M)
            if not m:
                raise SystemExit(f"Could not locate CMAKE_BUILD_TYPE=Release in {gme_cmake}; cannot enforce static LGPL flags")
            indent = m.group(1)
            repl = f"{indent}-DCMAKE_BUILD_TYPE=Release\n" + "\n".join(
                f"{indent}{flg}" for flg in missing_flags
            )
            s = s[: m.start()] + repl + s[m.end() :]

        gme_patch_line = (
            f"    PATCH_COMMAND python3 {COMPAT_SCRIPT} "
            "--patch-gme <SOURCE_DIR>"
        )
        if "apply_compat_fixes.py --patch-gme" not in s:
            if re.search(r'^[ \t]*PATCH_COMMAND\s+""\s*$', s, flags=re.M):
                s = re.sub(r'^[ \t]*PATCH_COMMAND\s+""\s*$', lambda _: gme_patch_line, s, count=1, flags=re.M)
            elif "PATCH_COMMAND" not in s:
                s, _ = re.subn(
                    r"^([ \t]*)CONFIGURE_COMMAND\b",
                    lambda m: f"{gme_patch_line}\n{m.group(1)}CONFIGURE_COMMAND",
                    s,
                    count=1,
                    flags=re.M,
                )

        if "--fix-gme-pc" not in s:
            fixer_command = f"COMMAND python3 {COMPAT_SCRIPT} --fix-gme-pc ${{MINGW_INSTALL_PREFIX}}"
            log_download = re.search(r"(?m)^([ \t]*)LOG_DOWNLOAD\b[^\r\n]*(?:\r?\n)?", s)
            install_command = re.search(r"(?m)^([ \t]*)INSTALL_COMMAND\b", s)
            if log_download:
                indent = log_download.group(1) + "    "
                insert_at = log_download.start()
            elif install_command:
                block_close = re.search(r"(?m)^[ \t]*\)\s*$", s[install_command.end() :])
                if block_close:
                    block_end = install_command.end() + block_close.start()
                    property_re = re.compile(
                        r"(?m)^([ \t]*)(?:"
                        r"PREFIX|TMP_DIR|STAMP_DIR|LOG_DIR|DOWNLOAD_DIR|SOURCE_DIR|BINARY_DIR|INSTALL_DIR|"
                        r"DOWNLOAD_COMMAND|URL|URL_HASH|DOWNLOAD_NAME|DOWNLOAD_NO_EXTRACT|"
                        r"GIT_REPOSITORY|GIT_TAG|GIT_RESET|GIT_SUBMODULES|GIT_SHALLOW|GIT_PROGRESS|GIT_CONFIG|"
                        r"UPDATE_COMMAND|PATCH_COMMAND|CONFIGURE_COMMAND|BUILD_COMMAND|TEST_COMMAND|"
                        r"BUILD_IN_SOURCE|BUILD_ALWAYS|BUILD_BYPRODUCTS|TEST_BEFORE_INSTALL|TEST_AFTER_INSTALL|"
                        r"TEST_EXCLUDE_FROM_MAIN|CMAKE_ARGS|CMAKE_CACHE_ARGS|CMAKE_CACHE_DEFAULT_ARGS|LIST_SEPARATOR|"
                        r"DEPENDS|LOG_[A-Z_]+|USES_TERMINAL_[A-Z_]+|JOB_SERVER_AWARE)\b",
                    )
                    next_property = property_re.search(s[install_command.end() : block_end])
                    insert_at = (
                        install_command.end() + next_property.start()
                        if next_property
                        else block_end
                    )
                    indent = (next_property.group(1) + "    ") if next_property else (install_command.group(1) + "    ")
                else:
                    insert_at = install_command.end()
                    indent = install_command.group(1) + "    "
            else:
                insert_at = -1
                indent = "        "

            if insert_at >= 0:
                s = s[:insert_at] + f"{indent}{fixer_command}\n" + s[insert_at:]

        if s != orig_s:
            gme_cmake.write_text(s, encoding="utf-8", newline="\n")
            print("[compat] Patched game-music-emu.cmake (GitHub mirror + static/LGPL flags + post-install pc fixer)")

    # A1b. xz: force -DXZ_NLS=OFF so sysroot proxy-libintl cannot flip NLS ON during re-configures
    xz_cmake = pkg_dir / "xz.cmake"
    if xz_cmake.is_file():
        xs = xz_cmake.read_text(encoding="utf-8").replace("\r\n", "\n")
        orig_xs = xs
        nls_re = re.compile(r"^([ \t]*)-DXZ_NLS=[^\r\n]*(\r?\n)?", flags=re.M)
        found_nls = False

        def _norm_xz_nls(m: re.Match[str]) -> str:
            nonlocal found_nls
            if found_nls:
                return ""
            found_nls = True
            return f"{m.group(1)}-DXZ_NLS=OFF{m.group(2) or ''}"

        xs = nls_re.sub(_norm_xz_nls, xs)
        if not found_nls:
            anchor = re.search(r"^([ \t]*)-DXZ_DOC=OFF\r?$", xs, flags=re.M) or re.search(
                r"^([ \t]*)-DCMAKE_BUILD_TYPE=Release\r?$", xs, flags=re.M
            )
            if not anchor:
                raise SystemExit(f"Could not locate -DXZ_DOC=OFF or -DCMAKE_BUILD_TYPE=Release in {xz_cmake}")
            indent = anchor.group(1)
            xs = xs[: anchor.end()] + f"\n{indent}-DXZ_NLS=OFF" + xs[anchor.end() :]
        if xs != orig_xs:
            xz_cmake.write_text(xs, encoding="utf-8", newline="\n")
            print("[compat] Patched xz.cmake (added -DXZ_NLS=OFF)")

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

    # A6. cmake/custom_steps.cmake: detached-HEAD safe reset_head.sh (avoid deleting stamps on pinned repos like ilbc/ffmpeg)
    custom_steps = pkg_dir.parent / "cmake" / "custom_steps.cmake"
    if custom_steps.is_file():
        cs_txt = custom_steps.read_text(encoding="utf-8").replace("\r\n", "\n")
        if "upstream_rev=" not in cs_txt and "rev-parse @{u}" in cs_txt:
            old_re = re.compile(
                r'if \[\[ ! -f \\"\$\{stamp_dir\}/\$\{_name\}-patch\\"\s*\|\|\s*\\"\$\{stamp_dir\}/\$\{_name\}-download\\" -nt \\"\$\{stamp_dir\}/\$\{_name\}-patch\\"\s*\|\|\s*! -f \\"\$\{stamp_dir\}/HEAD\\"\s*\|\|\s*\\"\$\(cat \$\{stamp_dir\}/HEAD\)\\" != \\"\$\(git -C \$\{source_dir\} rev-parse @\{u\}\)\\" \]\]; then\n'
                r'([ \t]*)git -C \$\{source_dir\} reset --hard \$\{reset\} -q',
            )

            def _repl_cs(m: re.Match[str]) -> str:
                ind = m.group(1)
                return (
                    # A pinned checkout may have local git-am commits. Normal
                    # post-install cleanup must discard worktree changes only.
                    # Leave the actual write-head evidence intact, even if it is
                    # missing or wrong. The snapshot must reject that case.
                    'pin=\\"${git_tag}\\"\n'
                    'if [[ \\"$pin\\" =~ ^[0-9a-f]{40}$ && -f \\"${stamp_dir}/${_name}-patch\\" '
                    '&& ! \\"${stamp_dir}/${_name}-download\\" -nt \\"${stamp_dir}/${_name}-patch\\" ]]; then\n'
                    f'{ind}git -C \\"${{source_dir}}\\" reset --hard -q\n'
                    f'{ind}exit 0\n'
                    'fi\n'
                    'upstream_rev=\\"$(git -C \\"${source_dir}\\" rev-parse --verify -q \'@{u}\' 2>/dev/null || git -C \\"${source_dir}\\" rev-parse HEAD)\\"\n'
                    'reset_target=\\"${reset}\\"\n'
                    'if [[ \\"$reset_target\\" == \\"@{u}\\" ]] && ! git -C \\"${source_dir}\\" rev-parse --verify -q \'@{u}\' >/dev/null 2>&1; then\n'
                    f'{ind}reset_target=\\"HEAD\\"\n'
                    'fi\n'
                    'if [[ ! -f \\"${stamp_dir}/${_name}-patch\\" || \\"${stamp_dir}/${_name}-download\\" -nt \\"${stamp_dir}/${_name}-patch\\" || ! -f \\"${stamp_dir}/HEAD\\" || \\"$(cat \\"${stamp_dir}/HEAD\\")\\" != \\"$upstream_rev\\" ]]; then\n'
                    f'{ind}git -C ${{source_dir}} reset --hard $reset_target -q'
                )

            cs_new, n = old_re.subn(_repl_cs, cs_txt, count=1)
            assert n == 1, f"Failed to patch reset_head.sh detached-HEAD check in {custom_steps}"
            # write-head and checkout verification must observe the same
            # completed update, including on clean parallel Ninja builds.
            cs_new = re.sub(
                r'(?m)^([ \t]*)ExternalProject_Add_Step\(\$\{_name\} write-head\n([ \t]*)DEPENDERS patch$',
                r'\1ExternalProject_Add_Step(${_name} write-head\n\2DEPENDEES update\n\2DEPENDERS patch',
                cs_new,
            )
            custom_steps.write_text(cs_new, encoding="utf-8", newline="\n")
            print("[compat] Patched cmake/custom_steps.cmake (detached-HEAD safe reset_head.sh; preserves pinned stamps)")

    # A7. CMakeLists.txt: route MAKE through safe_make.sh (serial install + bounded -j1 retry on parallel make races)
    # Keep BUILD_COMMAND ${MAKE} untouched in packages/*.cmake so overlay anchors stay intact.
    top_cmake = pkg_dir.parent / "CMakeLists.txt"
    if top_cmake.is_file():
        tc_txt = top_cmake.read_text(encoding="utf-8").replace("\r\n", "\n")
        tc_new, tc_count = re.subn(
            r"(?m)^([ \t]*set\(MAKE[ \t]+\$\{EXEC\}[ \t]+)make([ \t]+-j\$\{MAKEJOBS\}\)[ \t]*)$",
            lambda m: f"{m.group(1)}bash {SAFE_MAKE_SCRIPT}{m.group(2)}",
            tc_txt,
        )
        if tc_count > 0 and tc_new != tc_txt:
            top_cmake.write_text(tc_new, encoding="utf-8", newline="\n")
            print("[compat] Patched CMakeLists.txt (routed MAKE through safe_make.sh)")

    # A8. Route direct `${EXEC} [VAR=VAL ...] make -j${MAKEJOBS}` calls (e.g., x264.cmake) through safe_make.sh
    direct_make_re = re.compile(
        r"^([ \t]*(?:BUILD_COMMAND|INSTALL_COMMAND|COMMAND)\s+\$\{EXEC\}\s+(?:[A-Za-z_][A-Za-z0-9_]*=\S+\s+)*)make(\s+-j\$\{MAKEJOBS\}(?=\s|$).*)$",
        flags=re.M,
    )
    patched_direct_make = []
    for cf in sorted(pkg_dir.glob("*.cmake")):
        ct = cf.read_text(encoding="utf-8").replace("\r\n", "\n")
        new_ct, count = direct_make_re.subn(
            lambda m: f"{m.group(1)}bash {SAFE_MAKE_SCRIPT}{m.group(2)}",
            ct,
        )
        if count > 0 and new_ct != ct:
            cf.write_text(new_ct, encoding="utf-8", newline="\n")
            patched_direct_make.append(cf.name)
    if patched_direct_make:
        print(f"[compat] Routed direct make -j${{MAKEJOBS}} through safe_make.sh ({len(patched_direct_make)} files)")

    # A9. libzvbi: fix shared xbmfont-tmp race in src/Makefile.am at patch time (Layer 2 root-cause fix)
    zvbi_cmake = pkg_dir / "libzvbi.cmake"
    if zvbi_cmake.is_file():
        zt = zvbi_cmake.read_text(encoding="utf-8").replace("\r\n", "\n")
        z_patch_line = f"    PATCH_COMMAND python3 {COMPAT_SCRIPT} --patch-libzvbi <SOURCE_DIR>"
        if "--patch-libzvbi" not in zt:
            z_new = zt
            z_changed = False
            if re.search(r'^[ \t]*PATCH_COMMAND\s+""\s*$', z_new, flags=re.M):
                z_new = re.sub(r'^[ \t]*PATCH_COMMAND\s+""\s*$', lambda _: z_patch_line, z_new, count=1, flags=re.M)
                z_changed = True
            elif "PATCH_COMMAND" not in z_new:
                z_new, zn = re.subn(
                    r"^([ \t]*)CONFIGURE_COMMAND\b",
                    lambda m: f"{z_patch_line}\n{m.group(1)}CONFIGURE_COMMAND",
                    z_new,
                    count=1,
                    flags=re.M,
                )
                z_changed = zn > 0
            if z_changed and z_new != zt:
                zvbi_cmake.write_text(z_new, encoding="utf-8", newline="\n")
                print("[compat] Patched libzvbi.cmake (parallel-safe xbmfont-$@-tmp patch)")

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
    if len(sys.argv) == 3 and sys.argv[1] == "--fix-gme-pc":
        fix_gme_pc(Path(sys.argv[2]))
        return 0
    if len(sys.argv) == 3 and sys.argv[1] == "--fix-mpeghdec-pc":
        fix_mpeghdec_pc(Path(sys.argv[2]))
        return 0
    if len(sys.argv) == 3 and sys.argv[1] == "--patch-ffmpeg-vvdec":
        patch_ffmpeg_vvdec(Path(sys.argv[2]))
        return 0
    if len(sys.argv) == 3 and sys.argv[1] == "--patch-libzvbi":
        patch_libzvbi_source(Path(sys.argv[2]))
        return 0
    parser = argparse.ArgumentParser(description="Apply compatibility and extra codec fixes to mpv-winbuild-cmake packages.")
    parser.add_argument("packages_dir", type=Path, help="Path to mpv-winbuild-cmake/packages")
    parser.add_argument("--license", choices=["gpl", "nonfree"], default="gpl", help="License mode (default: gpl)")
    args = parser.parse_args()
    patch_packages(args.packages_dir, license_mode=args.license)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""Static cross-build & pkg-config/header helper for Wave 3 BtbN+Gyan parity libraries."""

from __future__ import annotations

import argparse
import ast
from contextlib import contextmanager
import hashlib
import hmac
import glob
import io
import os
from pathlib import Path
from pathlib import PurePosixPath
import re
import shlex
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.error
import urllib.request
from urllib.parse import urlparse


class _HttpsOnlyRedirectHandler(urllib.request.HTTPRedirectHandler):
    _SENSITIVE_HEADERS = {"authorization", "cookie", "proxy-authorization"}

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if urlparse(newurl).scheme.lower() != "https":
            raise urllib.error.HTTPError(newurl, code, "Refusing non-HTTPS redirect", headers, fp)
        safe_headers = {
            key: value for key, value in req.header_items()
            if key.lower() not in self._SENSITIVE_HEADERS
        }
        return urllib.request.Request(newurl, data=req.data, headers=safe_headers, method=req.get_method())


def _safe_https_fetch(url: str, timeout: int = 60, expected_sha256: str = "") -> bytes:
    if urlparse(url).scheme.lower() != "https":
        raise ValueError(f"Refusing non-HTTPS URL: {url}")
    opener = urllib.request.build_opener(_HttpsOnlyRedirectHandler())
    request = urllib.request.Request(url, headers={"User-Agent": "ffmpeg-mpv-build-helper/1"})
    with opener.open(request, timeout=timeout) as response:
        final_url = response.geturl()
        if urlparse(final_url).scheme.lower() != "https":
            raise ValueError(f"Refusing non-HTTPS final URL: {final_url}")
        data = response.read()
    if expected_sha256:
        if not re.fullmatch(r"[0-9a-fA-F]{64}", expected_sha256):
            raise ValueError("expected_sha256 must be 64 hexadecimal characters")
        actual = hashlib.sha256(data).hexdigest()
        if not hmac.compare_digest(actual.lower(), expected_sha256.lower()):
            raise ValueError("download SHA-256 does not match expected_sha256")
    return data


def safe_extract_tar_files(
    tar_bytes: bytes,
    dest_dir: Path,
    allowed_basenames: set[str] | None = None,
    executable: bool = False,
) -> list[Path]:
    dest_dir.mkdir(parents=True, exist_ok=True)
    root = dest_dir.resolve()
    extracted: list[Path] = []
    with tarfile.open(fileobj=io.BytesIO(tar_bytes), mode="r:*") as archive:
        for member in archive.getmembers():
            path = PurePosixPath(member.name.replace("\\", "/"))
            if path.is_absolute() or ".." in path.parts or "\x00" in member.name:
                raise ValueError(f"Unsafe tar member path: {member.name!r}")
            if member.issym() or member.islnk() or member.isdev() or member.isfifo():
                raise ValueError(f"Unsafe tar member type: {member.name!r}")
            if member.isdir():
                target_dir = (dest_dir / Path(*path.parts)).resolve()
                if target_dir != root and root not in target_dir.parents:
                    raise ValueError(f"Tar member escapes extraction root: {member.name!r}")
                target_dir.mkdir(parents=True, exist_ok=True)
                continue
            if not member.isfile():
                raise ValueError(f"Unsupported tar member type: {member.name!r}")
            if allowed_basenames is not None and path.name not in allowed_basenames:
                continue
            target = (dest_dir / Path(*path.parts)).resolve()
            if target != root and root not in target.parents:
                raise ValueError(f"Tar member escapes extraction root: {member.name!r}")
            target.parent.mkdir(parents=True, exist_ok=True)
            source = archive.extractfile(member)
            if source is None:
                raise ValueError(f"Could not read tar member: {member.name!r}")
            with source, target.open("wb") as out:
                shutil.copyfileobj(source, out)
            target.chmod(0o755 if executable else 0o644)
            extracted.append(target)
    return extracted


def _install_cargo_c_safely(cargo_bin: Path, env: dict[str, str], required_binary: str) -> bool:
    url = "https://github.com/lu-zero/cargo-c/releases/latest/download/cargo-c-x86_64-unknown-linux-musl.tar.gz"
    allowed = {"cargo-cbuild", "cargo-cinstall", "cargo-capi"}
    try:
        archive = _safe_https_fetch(url, timeout=120)
        extracted = safe_extract_tar_files(archive, cargo_bin, allowed_basenames=allowed, executable=True)
        candidate = cargo_bin / required_binary
        if candidate.is_file() and candidate.read_bytes()[:4] == b"\x7fELF":
            log(f"installed verified ELF {required_binary} from cargo-c release archive")
            return True
        for path in extracted:
            path.unlink(missing_ok=True)
        log(f"cargo-c archive did not contain a valid ELF {required_binary}; using cargo install fallback")
    except Exception as exc:
        log(f"safe cargo-c download/extraction failed ({exc}); using cargo install fallback")
    return False


def log(msg: str) -> None:
    print(f"[wave3] {msg}", flush=True)


def write_text_lf(path: Path, text: str) -> None:
    norm = text.replace("\r\n", "\n").replace("\r", "\n")
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_file() and path.read_text(encoding="utf-8", errors="replace") == norm:
        return
    path.write_text(norm, encoding="utf-8", newline="\n")


def find_pc_files(prefix: Path, names: list[str]) -> list[Path]:
    pc_dir = prefix / "lib" / "pkgconfig"
    found: list[Path] = []
    if not pc_dir.is_dir():
        return found
    for name in names:
        exact = pc_dir / name
        if exact.is_file():
            found.append(exact)
        else:
            stem = name[:-3] if name.endswith(".pc") else name
            for p in sorted(pc_dir.glob(f"{stem}*.pc")):
                if p not in found:
                    found.append(p)
    return found


def ensure_pc_tokens(pc_path: Path, section: str, tokens: list[str], prepend: bool = False) -> None:
    if not pc_path.is_file() or not tokens:
        return
    txt = pc_path.read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n")
    lines = txt.splitlines()
    sec_key = f"{section}:"
    idx = next((i for i, ln in enumerate(lines) if ln.startswith(sec_key)), None)
    if idx is None:
        lines.append(f"{sec_key} " + " ".join(tokens))
    else:
        raw_val = lines[idx][len(sec_key) :].strip()
        existing = raw_val.split()
        missing = [t for t in tokens if t not in existing]
        if not missing:
            return
        merged = (missing + existing) if prepend else (existing + missing)
        lines[idx] = f"{sec_key} " + " ".join(merged)
    write_text_lf(pc_path, "\n".join(lines) + "\n")


def replace_pc_token(pc_path: Path, old_tok: str, new_tok: str) -> None:
    if not pc_path.is_file():
        return
    txt = pc_path.read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n")
    out_lines: list[str] = []
    changed = False
    for ln in txt.splitlines():
        if ln.startswith(("Libs:", "Libs.private:", "Cflags:")):
            key, val = ln.split(":", 1)
            toks = [new_tok if t == old_tok else t for t in val.split()]
            new_ln = f"{key}: " + " ".join(toks) if toks else f"{key}:"
            if new_ln != ln:
                changed = True
            out_lines.append(new_ln)
        else:
            out_lines.append(ln)
    if changed:
        write_text_lf(pc_path, "\n".join(out_lines) + "\n")


def write_pc(pc_path: Path, prefix: Path, name: str, desc: str, version: str, libs: str, libs_private: str = "", cflags: str = "-I${includedir}", requires_private: str = "") -> None:
    lines = [
        f"prefix={prefix}",
        "exec_prefix=${prefix}",
        "libdir=${prefix}/lib",
        "includedir=${prefix}/include",
        "",
        f"Name: {name}",
        f"Description: {desc}",
        f"Version: {version}",
    ]
    if requires_private:
        lines.append(f"Requires.private: {requires_private}")
    lines.append(f"Libs: {libs}")
    if libs_private:
        lines.append(f"Libs.private: {libs_private}")
    if cflags:
        lines.append(f"Cflags: {cflags}")
    write_text_lf(pc_path, "\n".join(lines) + "\n")


def prepend_header_guard(hdr_path: Path, marker: str, macro: str) -> None:
    if not hdr_path.is_file():
        return
    txt = hdr_path.read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n")
    if marker in txt:
        return
    guard = (
        f"/* {marker} */\n"
        f"#ifndef {macro}\n"
        f"#define {macro} 1\n"
        "#endif\n\n"
    )
    write_text_lf(hdr_path, guard + txt)


def strip_shared_artifacts(prefix: Path, globs: list[str]) -> None:
    for sub in ("bin", "lib", "lib64"):
        d = prefix / sub
        if not d.is_dir():
            continue
        for pat in globs:
            for p in d.glob(pat):
                if p.is_file() or p.is_symlink():
                    p.unlink()
                    log(f"removed shared artifact {p.name} from {sub}/")


def normalize_static_lib(lib_dir: Path, canonical: str, patterns: list[str]) -> Path | None:
    target = lib_dir / canonical
    if target.is_file():
        return target
    for pat in patterns:
        cands = sorted(
            p for p in lib_dir.glob(pat)
            if p.is_file() and not p.name.endswith(".dll.a") and p.name != canonical
        )
        if cands:
            shutil.copy2(cands[-1], target)
            log(f"normalized static archive {cands[-1].name} -> {canonical}")
            return target
    return None


def parse_meson_declared_options(src_dir: Path) -> set[str] | None:
    for fname in ("meson.options", "meson_options.txt"):
        opt_file = src_dir / fname
        if opt_file.is_file():
            txt = opt_file.read_text(encoding="utf-8", errors="replace")
            return set(re.findall(r"\boption\s*\(\s*['\"]([^'\"]+)['\"]", txt))
    return None


def read_cross_built_in_args(cross_file: Path, key: str) -> list[str]:
    if not cross_file.is_file():
        return []
    txt = cross_file.read_text(encoding="utf-8", errors="replace")
    m = re.search(rf"^\s*{re.escape(key)}\s*=\s*(\[[^\n]*\])", txt, re.M)
    if not m:
        return []
    try:
        val = ast.literal_eval(m.group(1))
        if isinstance(val, list):
            return [str(x) for x in val]
    except Exception:
        pass
    return []


def _split_tool(env_var: str, fallback: str) -> list[str]:
    val = os.environ.get(env_var, "").strip()
    return shlex.split(val) if val else [fallback]


def _merge_meson_flags(cross_file: Path, cross_key: str, env_var: str, defs: list[str]) -> list[str]:
    merged: list[str] = []
    sources = [
        *read_cross_built_in_args(cross_file, cross_key),
        *shlex.split(os.environ.get(env_var, "")),
        *(d if d.startswith("-D") else f"-D{d}" for d in defs),
    ]
    for tok in sources:
        if tok and tok not in merged:
            merged.append(tok)
    return merged


def run_meson_setup(
    src_dir: Path,
    build_dir: Path,
    prefix: Path,
    cross_file: Path,
    opts: list[str],
    default_library: str = "static",
    buildtype: str = "release",
    c_defs: list[str] | None = None,
    cpp_defs: list[str] | None = None,
    prefer_static: bool = True,
    env: dict[str, str] | None = None,
) -> None:
    declared = parse_meson_declared_options(src_dir)
    cmd = [
        "meson", "setup",
        str(build_dir), str(src_dir),
        f"--prefix={prefix}",
        f"--libdir={prefix / 'lib'}",
        f"--cross-file={cross_file}",
        f"--buildtype={buildtype}",
        f"--default-library={default_library}",
    ]
    if prefer_static:
        cmd.append("--prefer-static")

    if c_defs:
        merged_c = _merge_meson_flags(cross_file, "c_args", "CFLAGS", c_defs)
        cmd.append("-Dc_args=" + " ".join(merged_c))
    if cpp_defs:
        merged_cpp = _merge_meson_flags(cross_file, "cpp_args", "CXXFLAGS", cpp_defs)
        cmd.append("-Dcpp_args=" + " ".join(merged_cpp))

    skipped: list[str] = []
    for kv in opts:
        key = kv.split("=", 1)[0]
        if declared is None or key in declared:
            cmd.append(f"-D{kv}")
        else:
            skipped.append(kv)
    if skipped:
        log(f"meson_setup ({src_dir.name}) skipped unsupported options: {', '.join(skipped)}")

    if (build_dir / "build.ninja").is_file():
        cmd.append("--reconfigure")
    elif (build_dir / "meson-private").exists():
        shutil.rmtree(build_dir, ignore_errors=True)

    log(f"Running: {' '.join(cmd)}")
    subprocess.run(cmd, env=env, check=True)


def cmd_meson_setup(args: argparse.Namespace) -> int:
    src_dir = args.src / args.srcdir_sub if args.srcdir_sub else args.src
    run_meson_setup(
        src_dir=src_dir,
        build_dir=args.build,
        prefix=args.prefix,
        cross_file=args.cross,
        opts=args.opt,
        default_library=args.default_library,
        buildtype=args.buildtype,
        c_defs=args.c_def,
        cpp_defs=args.cpp_def,
        prefer_static=not args.no_prefer_static,
    )
    return 0


def cmd_install_frei0r(args: argparse.Namespace) -> int:
    hdr_src = args.src / "include" / "frei0r.h"
    if not hdr_src.is_file():
        raise FileNotFoundError(f"Missing {hdr_src}")
    hdr_dst = args.prefix / "include" / "frei0r.h"
    hdr_dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(hdr_src, hdr_dst)

    txt = hdr_src.read_text(encoding="utf-8", errors="replace")
    maj = re.search(r"#define\s+FREI0R_MAJOR_VERSION\s+(\d+)", txt)
    mnr = re.search(r"#define\s+FREI0R_MINOR_VERSION\s+(\d+)", txt)
    ver = f"{maj.group(1)}.{mnr.group(1)}.0" if (maj and mnr) else "1.8.0"
    write_pc(
        args.prefix / "lib" / "pkgconfig" / "frei0r.pc",
        args.prefix,
        name="frei0r",
        desc="Frei0r minimalist plugin API for video sources and filters",
        version=ver,
        libs="",
        cflags="-I${includedir}",
    )
    log(f"installed frei0r.h and frei0r.pc (version={ver})")
    return 0


def cmd_install_ladspa(args: argparse.Namespace) -> int:
    dst = args.prefix / "include" / "ladspa.h"
    dst.parent.mkdir(parents=True, exist_ok=True)
    content: str | None = None
    candidates = [Path("/usr/include/ladspa.h"), Path("/usr/local/include/ladspa.h")]
    if args.src:
        candidates.insert(0, args.src / "src" / "ladspa.h")
        candidates.insert(0, args.src / "ladspa.h")
    for cand in candidates:
        if cand.is_file():
            txt = cand.read_text(encoding="utf-8", errors="replace")
            if "LADSPA_Descriptor" in txt:
                content = txt
                log(f"loaded ladspa.h from {cand}")
                break

    if content is None:
        url = "https://www.ladspa.org/download/ladspa_sdk_1.17.tgz"
        log(f"host ladspa.h not found; downloading fallback from {url}")
        raw = _safe_https_fetch(url, timeout=60)
        with tarfile.open(fileobj=io.BytesIO(raw), mode="r:gz") as tf:
            for member in tf.getmembers():
                member_path = PurePosixPath(member.name.replace("\\", "/"))
                if (
                    member.isfile()
                    and not member.issym()
                    and not member.islnk()
                    and not member_path.is_absolute()
                    and ".." not in member_path.parts
                    and member.name.endswith("ladspa.h")
                ):
                    f = tf.extractfile(member)
                    if f is not None:
                        txt = f.read().decode("utf-8", errors="replace")
                        if "LADSPA_Descriptor" in txt:
                            content = txt
                            break

    if not content:
        raise RuntimeError("Could not obtain valid ladspa.h from host packages or upstream tarball.")
    write_text_lf(dst, content)
    log(f"installed {dst}")
    return 0


def report_stage_jobs(tool, jobs):
    if os.environ.get("CI_STAGE_ID") and os.environ.get("CI_THINLTO_TRACE"):
        try:
            with open(os.environ["CI_THINLTO_TRACE"], "a", encoding="ascii") as stream:
                print("stage-jobs", os.environ["CI_STAGE_ID"], tool, jobs, file=stream)
        except (OSError, ValueError):
            pass


@contextmanager
def install_lock(package: str = "wave3"):
    """Share the ExternalProject lock only while writing the target sysroot."""
    path = os.environ.get("CI_INSTALL_LOCK_FILE")
    if not path or os.environ.get("CI_INSTALL_LOCK_HELD") == "1":
        yield
        return
    from install_lock import timed_lock
    with timed_lock(path, package):
        yield


def cmd_build_quirc(args: argparse.Namespace) -> int:
    lib_dir_src = args.src / "lib"
    c_files = sorted(lib_dir_src.glob("*.c"))
    if not c_files or not (lib_dir_src / "quirc.h").is_file():
        raise FileNotFoundError(f"Invalid quirc source tree at {args.src}")

    cc_cmd = _split_tool("CC", shutil.which("x86_64-w64-mingw32-clang") or "x86_64-w64-mingw32-gcc")
    ar_cmd = _split_tool("AR", shutil.which("x86_64-w64-mingw32-ar") or shutil.which("llvm-ar") or "ar")
    ranlib_cmd = _split_tool("RANLIB", shutil.which("x86_64-w64-mingw32-ranlib") or shutil.which("llvm-ranlib") or "ranlib")
    cflags = shlex.split(os.environ.get("CFLAGS", ""))

    obj_dir = args.build / "obj"
    obj_dir.mkdir(parents=True, exist_ok=True)
    objs: list[str] = []
    for cf in c_files:
        obj = obj_dir / f"{cf.stem}.o"
        cmd = [*cc_cmd, *cflags, "-O3", f"-I{lib_dir_src}", "-c", str(cf), "-o", str(obj)]
        subprocess.run(cmd, check=True)
        objs.append(str(obj))

    archive = args.build / "libquirc.a"
    if archive.exists():
        archive.unlink()
    subprocess.run([*ar_cmd, "rcs", str(archive), *objs], check=True)
    subprocess.run([*ranlib_cmd, str(archive)], check=True)

    return _install_quirc(args, archive, lib_dir_src)


@install_lock("quirc")
def _install_quirc(args: argparse.Namespace, archive: Path, lib_dir_src: Path) -> int:
    dst_lib = args.prefix / "lib" / "libquirc.a"
    dst_hdr = args.prefix / "include" / "quirc.h"
    dst_lib.parent.mkdir(parents=True, exist_ok=True)
    dst_hdr.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(archive, dst_lib)
    shutil.copy2(lib_dir_src / "quirc.h", dst_hdr)

    ver = "1.2.0"
    mk = args.src / "Makefile"
    if mk.is_file():
        m = re.search(r"LIB_VERSION\s*:?=\s*([0-9]+(?:\.[0-9]+)*)", mk.read_text(encoding="utf-8", errors="replace"))
        if m:
            ver = m.group(1)
            if "." not in ver:
                ver = f"{ver}.2.0"
    write_pc(
        args.prefix / "lib" / "pkgconfig" / "quirc.pc",
        args.prefix,
        name="quirc",
        desc="QR decoder library",
        version=ver,
        libs="-L${libdir} -lquirc",
        libs_private="-lm",
    )
    log(f"installed static quirc {ver}")
    return 0


def cmd_build_flite(args: argparse.Namespace) -> int:
    work_src = args.build / "src"
    if work_src.exists():
        shutil.rmtree(work_src)
    work_src.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(args.src, work_src, ignore=shutil.ignore_patterns(".git"))

    env = os.environ.copy()
    cc = env.get("CC") or shutil.which("x86_64-w64-mingw32-clang") or "x86_64-w64-mingw32-gcc"
    ar = env.get("AR") or shutil.which("x86_64-w64-mingw32-ar") or shutil.which("llvm-ar") or "x86_64-w64-mingw32-ar"
    ranlib = env.get("RANLIB") or shutil.which("x86_64-w64-mingw32-ranlib") or shutil.which("llvm-ranlib") or "x86_64-w64-mingw32-ranlib"
    extra_cflags = "-O2 -Wno-error=implicit-function-declaration -Wno-error=int-conversion -Wno-error=incompatible-pointer-types"
    env["CC"] = cc
    env["AR"] = ar
    env["RANLIB"] = ranlib
    env["CFLAGS"] = f"{env.get('CFLAGS', '')} {extra_cflags}".strip()
    env["BUILD_CC"] = shutil.which("gcc") or shutil.which("clang") or "/usr/bin/gcc"
    env["CC_FOR_BUILD"] = env["BUILD_CC"]

    subprocess.run(
        [
            "sh", "./configure",
            "--host=x86_64-w64-mingw32",
            f"--prefix={args.prefix}",
            "--disable-shared",
            "--with-audio=none",
        ],
        cwd=work_src,
        env=env,
        check=True,
    )

    jobs = str(max(1, args.jobs))
    for subdir in ("include", "src", "lang"):
        mk_cmd = ["bash", str(Path(__file__).with_name("safe_make.sh")), f"-j{jobs}", "-C", subdir]
        log(f"Building flite/{subdir} ({' '.join(mk_cmd)})")
        subprocess.run(mk_cmd, cwd=work_src, env=env, check=True)

    return _install_flite(args, work_src, ranlib)


@install_lock("flite")
def _install_flite(args: argparse.Namespace, work_src: Path, ranlib: str) -> int:
    req_libs = [
        "libflite.a",
        "libflite_cmulex.a",
        "libflite_usenglish.a",
        "libflite_cmu_time_awb.a",
        "libflite_cmu_us_awb.a",
        "libflite_cmu_us_kal.a",
        "libflite_cmu_us_kal16.a",
        "libflite_cmu_us_rms.a",
        "libflite_cmu_us_slt.a",
    ]
    lib_dst = args.prefix / "lib"
    inc_dst = args.prefix / "include" / "flite"
    lib_dst.mkdir(parents=True, exist_ok=True)
    inc_dst.mkdir(parents=True, exist_ok=True)

    found_archives = {p.name: p for p in (work_src / "build").rglob("libflite*.a")}
    missing = [name for name in req_libs if name not in found_archives]
    if missing:
        raise RuntimeError(f"Missing expected flite static archives: {', '.join(missing)}")

    for name, src_a in found_archives.items():
        out_a = lib_dst / name
        shutil.copy2(src_a, out_a)
        subprocess.run([ranlib, str(out_a)], check=True)

    for hdr in sorted((work_src / "include").glob("*.h")):
        shutil.copy2(hdr, inc_dst / hdr.name)
    for gen_hdr in sorted((work_src / "build").rglob("*.h")):
        shutil.copy2(gen_hdr, inc_dst / gen_hdr.name)

    strip_shared_artifacts(args.prefix, ["*flite*.dll", "*flite*.dll.a"])
    log(f"installed {len(found_archives)} static flite archives + headers")
    return 0


def cmd_build_pystring(args: argparse.Namespace) -> int:
    cpp_src = args.src / "pystring.cpp"
    hdr_src = args.src / "pystring.h"
    if not cpp_src.is_file() or not hdr_src.is_file():
        raise FileNotFoundError(f"Missing pystring.cpp/pystring.h in {args.src}")

    cxx_cmd = _split_tool("CXX", shutil.which("x86_64-w64-mingw32-clang++") or "x86_64-w64-mingw32-g++")
    ar_cmd = _split_tool("AR", shutil.which("x86_64-w64-mingw32-ar") or shutil.which("llvm-ar") or "ar")
    ranlib_cmd = _split_tool("RANLIB", shutil.which("x86_64-w64-mingw32-ranlib") or shutil.which("llvm-ranlib") or "ranlib")
    cxxflags = shlex.split(os.environ.get("CXXFLAGS", ""))

    args.build.mkdir(parents=True, exist_ok=True)
    obj = args.build / "pystring.o"
    archive = args.build / "libpystring.a"
    subprocess.run([*cxx_cmd, *cxxflags, "-O3", "-std=c++17", f"-I{args.src}", "-c", str(cpp_src), "-o", str(obj)], check=True)
    if archive.exists():
        archive.unlink()
    subprocess.run([*ar_cmd, "rcs", str(archive), str(obj)], check=True)
    subprocess.run([*ranlib_cmd, str(archive)], check=True)

    return _install_pystring(args, archive, hdr_src)


@install_lock("pystring")
def _install_pystring(args: argparse.Namespace, archive: Path, hdr_src: Path) -> int:
    (args.prefix / "lib").mkdir(parents=True, exist_ok=True)
    (args.prefix / "include" / "pystring").mkdir(parents=True, exist_ok=True)
    shutil.copy2(archive, args.prefix / "lib" / "libpystring.a")
    shutil.copy2(hdr_src, args.prefix / "include" / "pystring" / "pystring.h")
    shutil.copy2(hdr_src, args.prefix / "include" / "pystring.h")

    cmake_dir = args.prefix / "lib" / "cmake" / "pystring"
    cmake_dir.mkdir(parents=True, exist_ok=True)
    write_text_lf(cmake_dir / "pystringConfig.cmake", f"""\
if(NOT TARGET pystring::pystring)
    add_library(pystring::pystring STATIC IMPORTED)
    set_target_properties(pystring::pystring PROPERTIES
        IMPORTED_LOCATION "{args.prefix}/lib/libpystring.a"
        INTERFACE_INCLUDE_DIRECTORIES "{args.prefix}/include"
    )
endif()
if(NOT TARGET pystring)
    add_library(pystring ALIAS pystring::pystring)
endif()
set(pystring_FOUND TRUE)
set(pystring_INCLUDE_DIR "{args.prefix}/include")
set(pystring_INCLUDE_DIRS "{args.prefix}/include")
set(pystring_LIBRARY "{args.prefix}/lib/libpystring.a")
set(pystring_LIBRARIES pystring::pystring)
""")
    write_text_lf(cmake_dir / "pystringConfigVersion.cmake", """\
set(PACKAGE_VERSION "1.1.4")
if(PACKAGE_VERSION VERSION_LESS PACKAGE_FIND_VERSION)
    set(PACKAGE_VERSION_COMPATIBLE FALSE)
else()
    set(PACKAGE_VERSION_COMPATIBLE TRUE)
    if(PACKAGE_FIND_VERSION STREQUAL PACKAGE_VERSION)
        set(PACKAGE_VERSION_EXACT TRUE)
    endif()
endif()
""")
    write_pc(
        args.prefix / "lib" / "pkgconfig" / "pystring.pc",
        args.prefix,
        name="pystring",
        desc="C++ functions matching Python string methods",
        version="1.1.4",
        libs="-L${libdir} -lpystring",
        libs_private="-lc++",
    )
    log("installed static pystring + CMake config + .pc")
    return 0


def _locate_clang_bin(prefix: Path) -> Path | None:
    for tok in shlex.split(os.environ.get("CC", "")):
        if tok == "ccache" or "clang" not in Path(tok).name:
            continue
        p = Path(tok)
        if p.is_file():
            return p.resolve().parent
        resolved = shutil.which(tok)
        if resolved:
            return Path(resolved).resolve().parent
    which_clang = shutil.which("x86_64-w64-mingw32-clang")
    if which_clang:
        return Path(which_clang).resolve().parent
    work_root = prefix.parent.parent
    for cand in sorted(work_root.glob("clang_root*")):
        if (cand / "bin" / "x86_64-w64-mingw32-clang").is_file():
            return cand / "bin"
    return None


def cmd_build_librsvg(args: argparse.Namespace) -> int:
    env = os.environ.copy()
    env.pop("LD_PRELOAD", None)

    is_clang = ("clang" in env.get("CC", "")) or ("clang" in str(args.prefix)) or (shutil.which("x86_64-w64-mingw32-clang") is not None)
    clang_bin = _locate_clang_bin(args.prefix) if is_clang else None
    install_bin = clang_bin or (args.prefix.parent / "bin")

    cargo_bin = args.rustup / ".cargo" / "bin"
    if not cargo_bin.is_dir() and (args.rustup / "bin").is_dir():
        cargo_bin = args.rustup / "bin"
    cargo_bin.mkdir(parents=True, exist_ok=True)

    if (args.rustup / ".rustup").is_dir():
        env["RUSTUP_HOME"] = str(args.rustup / ".rustup")
    if (args.rustup / ".cargo").is_dir():
        env["CARGO_HOME"] = str(args.rustup / ".cargo")
    env["PATH"] = f"{cargo_bin}:{install_bin}:{args.prefix / 'bin'}:{env.get('PATH', '')}"
    raw_cargo_jobs = os.environ.get("CARGO_BUILD_JOBS", "").strip()
    if raw_cargo_jobs:
        try:
            effective_jobs = min(max(1, args.jobs), max(1, int(raw_cargo_jobs)))
        except ValueError as exc:
            raise ValueError("CARGO_BUILD_JOBS must be a positive integer") from exc
    else:
        effective_jobs = max(1, args.jobs)
    env["CARGO_BUILD_JOBS"] = str(effective_jobs)
    env.setdefault("CARGO_PROFILE_RELEASE_OPT_LEVEL", "3")
    env.setdefault("CARGO_PROFILE_RELEASE_LTO", "thin")
    env.setdefault("CARGO_PROFILE_RELEASE_CODEGEN_UNITS", "4")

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

    pc_dir = str(args.prefix / "lib" / "pkgconfig")
    env["PKG_CONFIG_ALLOW_CROSS"] = "1"
    env["PKG_CONFIG_ALL_STATIC"] = "1"
    env["SYSTEM_DEPS_LINK"] = "static"
    env["PKG_CONFIG_LIBDIR"] = pc_dir
    env["PKG_CONFIG_PATH"] = pc_dir

    if not (cargo_bin / "cargo-cbuild").is_file() and not shutil.which("cargo-cbuild", path=env["PATH"]):
        log("Installing cargo-c for librsvg build")
        if not _install_cargo_c_safely(cargo_bin, env, "cargo-cbuild"):
            subprocess.run(["cargo", "install", "--locked", "cargo-c"], env=env, check=True)

    if shutil.which("rustup", path=env["PATH"]):
        subprocess.run(["rustup", "target", "add", rust_target], env=env, check=True)

    run_meson_setup(
        src_dir=args.src,
        build_dir=args.build,
        prefix=args.prefix,
        cross_file=args.cross,
        opts=[
            f"triplet={rust_target}",
            "rsvg-convert=disabled",
            "pixbuf-loader=disabled",
            "vala=disabled",
            "docs=disabled",
            "introspection=disabled",
            "tests=false",
            "avif=disabled",
        ],
        default_library="static",
        buildtype="release",
        prefer_static=True,
        env=env,
    )

    jobs = str(effective_jobs)
    report_stage_jobs("meson", jobs)
    subprocess.run(["meson", "compile", "-C", str(args.build), "-j", jobs], env=env, check=True)
    return _install_librsvg(args, env)


@install_lock("librsvg")
def _install_librsvg(args: argparse.Namespace, env: dict[str, str]) -> int:
    subprocess.run(["meson", "install", "-C", str(args.build), "--no-rebuild"], env=env, check=True)

    strip_shared_artifacts(args.prefix, ["*rsvg*.dll", "*rsvg*.dll.a"])
    for pc in find_pc_files(args.prefix, ["librsvg-2.0.pc"]):
        ensure_pc_tokens(
            pc,
            "Libs.private",
            [
                "-lws2_32", "-luserenv", "-lbcrypt", "-lntdll", "-ldbghelp",
                "-lsynchronization", "-lgdi32", "-lmsimg32", "-ladvapi32",
                "-lshell32", "-lole32", "-lshlwapi", "-luuid", "-lc++", "-lm",
            ],
        )
    for pc in find_pc_files(args.prefix, ["gdk-pixbuf-2.0.pc"]):
        ensure_pc_tokens(pc, "Cflags", ["-DGDK_PIXBUF_STATIC_COMPILATION"])
    log("installed static librsvg + fixed librsvg-2.0.pc")
    return 0


def _extract_whisper_version(cm_txt: str) -> str:
    vm = re.search(r"project\([^)]*VERSION\s+([0-9]+(?:\.[0-9]+)*)", cm_txt)
    if vm:
        return vm.group(1)
    parts: list[str] = []
    for part in ("MAJOR", "MINOR", "PATCH"):
        match = re.search(rf"set\(\s*WHISPER_VERSION_{part}\s+\"?(\d+)\"?\s*\)", cm_txt)
        if not match:
            return "1.8.0"
        parts.append(match.group(1))
    return ".".join(parts)


def cmd_build_whisper(args: argparse.Namespace) -> int:
    lib_dir = args.prefix / "lib"
    has_vulkan_target = (
        any(lib_dir.glob("libvulkan*.a"))
        or (lib_dir / "pkgconfig" / "vulkan.pc").is_file()
    )
    glslc_bin = shutil.which("glslc")

    use_vulkan = False
    if args.vulkan == "on":
        if not glslc_bin:
            raise RuntimeError("WHISPER_VULKAN=on requested, but 'glslc' is missing on host.")
        if not has_vulkan_target:
            raise RuntimeError(f"WHISPER_VULKAN=on requested, but Vulkan target artifacts missing in {lib_dir}.")
        use_vulkan = True
    elif args.vulkan == "auto":
        use_vulkan = bool(glslc_bin and has_vulkan_target)
        if not use_vulkan:
            log(f"whisper Vulkan backend skipped (glslc={bool(glslc_bin)}, vulkan_target={has_vulkan_target}); using CPU backend")

    isa_flags = [
        "-DGGML_NATIVE=OFF",
        "-DGGML_OPENMP=OFF",
        "-DGGML_AVX512=OFF",
        "-DGGML_AVX512_VBMI=OFF",
        "-DGGML_AVX512_VNNI=OFF",
        "-DGGML_AVX512_BF16=OFF",
        "-DGGML_AMX_TILE=OFF",
        "-DGGML_AMX_INT8=OFF",
        "-DGGML_AMX_BF16=OFF",
    ]
    if args.arch == "x86-64-v3":
        isa_flags.extend([
            "-DGGML_AVX=ON",
            "-DGGML_AVX2=ON",
            "-DGGML_FMA=ON",
            "-DGGML_F16C=ON",
            "-DGGML_BMI2=ON",
        ])
    else:
        isa_flags.extend([
            "-DGGML_AVX=OFF",
            "-DGGML_AVX2=OFF",
            "-DGGML_FMA=OFF",
            "-DGGML_F16C=OFF",
            "-DGGML_BMI2=OFF",
        ])

    base_cmake = [
        "cmake", "-H" + str(args.src), "-B" + str(args.build),
        "-G", "Ninja",
        "-DCMAKE_BUILD_TYPE=Release",
        f"-DCMAKE_TOOLCHAIN_FILE={args.toolchain}",
        f"-DCMAKE_INSTALL_PREFIX={args.prefix}",
        f"-DCMAKE_FIND_ROOT_PATH={args.prefix}",
        "-DBUILD_SHARED_LIBS=OFF",
        "-DGGML_STATIC=ON",
        "-DGGML_CCACHE=OFF",
        "-DWHISPER_BUILD_EXAMPLES=OFF",
        "-DWHISPER_BUILD_TESTS=OFF",
        "-DWHISPER_BUILD_SERVER=OFF",
        *isa_flags,
    ]

    host_c = shutil.which("gcc") or shutil.which("clang") or "/usr/bin/gcc"
    host_cxx = shutil.which("g++") or shutil.which("clang++") or "/usr/bin/g++"
    host_tc = args.build / "host-native-toolchain.cmake"
    if use_vulkan:
        args.build.mkdir(parents=True, exist_ok=True)
        write_text_lf(host_tc, f"""\
set(CMAKE_SYSTEM_NAME Linux)
set(CMAKE_SYSTEM_PROCESSOR x86_64)
set(CMAKE_C_COMPILER "{host_c}")
set(CMAKE_CXX_COMPILER "{host_cxx}")
set(CMAKE_C_FLAGS "" CACHE STRING "" FORCE)
set(CMAKE_CXX_FLAGS "" CACHE STRING "" FORCE)
set(CMAKE_EXE_LINKER_FLAGS "" CACHE STRING "" FORCE)
""")
        vk_flags = [
            "-DGGML_VULKAN=ON",
            f"-DGGML_VULKAN_SHADERS_GEN_TOOLCHAIN={host_tc}",
            f"-DVulkan_INCLUDE_DIR={args.prefix / 'include'}",
        ]
        log(f"Configuring whisper.cpp (arch={args.arch}, vulkan=ON, glslc={glslc_bin})")
        res = subprocess.run([*base_cmake, *vk_flags])
        if res.returncode != 0:
            if args.vulkan == "on":
                raise RuntimeError("whisper.cpp Vulkan CMake configure failed with --vulkan=on.")
            log("whisper.cpp Vulkan configure failed in auto mode; cleaning and retrying CPU-only")
            shutil.rmtree(args.build, ignore_errors=True)
            use_vulkan = False

    if not use_vulkan:
        log(f"Configuring whisper.cpp (arch={args.arch}, vulkan=OFF)")
        subprocess.run([*base_cmake, "-DGGML_VULKAN=OFF"], check=True)

    jobs = str(max(1, args.jobs))
    report_stage_jobs("ninja", jobs)
    subprocess.run(["ninja", "-C", str(args.build), "-j", jobs], check=True)
    return _install_whisper(args, lib_dir)


@install_lock("whisper")
def _install_whisper(args: argparse.Namespace, lib_dir: Path) -> int:
    report_stage_jobs("install", 1)
    subprocess.run(["ninja", "-C", str(args.build), "-j1", "install"], check=True)

    strip_shared_artifacts(args.prefix, ["*whisper*.dll*", "*ggml*.dll*"])

    cm_txt = (args.src / "CMakeLists.txt").read_text(encoding="utf-8", errors="replace")
    ver = _extract_whisper_version(cm_txt)

    for raw_ggml in sorted(lib_dir.glob("ggml*.a")):
        if not raw_ggml.name.startswith("lib"):
            dst_ggml = lib_dir / f"lib{raw_ggml.name}"
            shutil.move(str(raw_ggml), str(dst_ggml))

    ggml_order = ["ggml", "ggml-vulkan", "ggml-cpu", "ggml-base"]
    existing_ggml = {p.stem[3:] for p in lib_dir.glob("libggml*.a") if p.stem.startswith("lib")}
    ordered = [g for g in ggml_order if g in existing_ggml]
    for g in sorted(existing_ggml):
        if g not in ordered:
            ordered.append(g)

    libs_priv = [f"-l{g}" for g in ordered] + ["-lc++", "-lpthread", "-lm"]
    req_priv = "vulkan" if "ggml-vulkan" in existing_ggml else ""
    if "ggml-vulkan" in existing_ggml:
        libs_priv.extend(["-lcfgmgr32", "-lsetupapi", "-lshlwapi", "-ladvapi32"])

    write_pc(
        args.prefix / "lib" / "pkgconfig" / "whisper.pc",
        args.prefix,
        name="whisper",
        desc="Port of OpenAI's Whisper model in C/C++",
        version=ver,
        libs="-L${libdir} -lwhisper",
        libs_private=" ".join(libs_priv),
        requires_private=req_priv,
    )
    log(f"installed static whisper {ver} (ggml={ordered})")
    return 0


def cmd_fix(args: argparse.Namespace) -> int:
    pkg = args.pkg
    prefix = args.prefix
    lib_dir = prefix / "lib"
    inc_dir = prefix / "include"

    if pkg == "curl":
        strip_shared_artifacts(prefix, ["*curl*.dll", "*curl*.dll.a"])
        for pc in find_pc_files(prefix, ["libcurl.pc"]):
            ensure_pc_tokens(pc, "Cflags", ["-DCURL_STATICLIB"])
            ensure_pc_tokens(pc, "Libs.private", ["-lws2_32", "-lcrypt32", "-lwldap32", "-lbcrypt", "-liphlpapi"])
    elif pkg == "opencl":
        strip_shared_artifacts(prefix, ["*OpenCL*.dll*", "*opencl*.dll*"])
        normalize_static_lib(lib_dir, "libOpenCL.a", ["OpenCL.a", "libOpenCL*.a"])
        write_pc(
            prefix / "lib" / "pkgconfig" / "OpenCL.pc",
            prefix,
            name="OpenCL",
            desc="Khronos OpenCL ICD Loader (static)",
            version="3.0.0",
            libs="-L${libdir} -lOpenCL",
            libs_private="-lcfgmgr32 -lole32 -lsetupapi -lshlwapi -lgdi32 -luuid",
        )
    elif pkg == "vidstab":
        strip_shared_artifacts(prefix, ["*vidstab*.dll*"])
        for pc in find_pc_files(prefix, ["vidstab.pc"]):
            ensure_pc_tokens(pc, "Libs.private", ["-lm"])
    elif pkg == "qrencode":
        strip_shared_artifacts(prefix, ["*qrencode*.dll*"])
    elif pkg == "chromaprint":
        strip_shared_artifacts(prefix, ["*chromaprint*.dll*"])
        for pc in find_pc_files(prefix, ["libchromaprint.pc"]):
            ensure_pc_tokens(pc, "Cflags", ["-DCHROMAPRINT_NODLL"])
            ensure_pc_tokens(pc, "Libs.private", ["-lc++", "-lm"])
    elif pkg == "librist":
        strip_shared_artifacts(prefix, ["*rist*.dll*"])
        for pc in find_pc_files(prefix, ["librist.pc"]):
            ensure_pc_tokens(pc, "Libs.private", ["-lmbedcrypto", "-lws2_32", "-liphlpapi", "-lbcrypt", "-lpthread"])
    elif pkg == "libzmq":
        strip_shared_artifacts(prefix, ["*zmq*.dll*"])
        normalize_static_lib(lib_dir, "libzmq.a", ["libzmq*.a"])
        for pc in find_pc_files(prefix, ["libzmq.pc"]):
            ensure_pc_tokens(pc, "Cflags", ["-DZMQ_STATIC"])
            replace_pc_token(pc, "-lstdc++", "-lc++")
            ensure_pc_tokens(pc, "Libs.private", ["-lsodium", "-lws2_32", "-liphlpapi", "-lrpcrt4", "-lc++", "-lpthread"])
    elif pkg == "rabbitmq":
        strip_shared_artifacts(prefix, ["*rabbitmq*.dll*"])
        normalize_static_lib(lib_dir, "librabbitmq.a", ["liblibrabbitmq*.a", "librabbitmq*.a"])
        for pc in find_pc_files(prefix, ["librabbitmq.pc"]):
            txt = pc.read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n")
            fixed = re.sub(r"-llibrabbitmq(?:\.[0-9]+)?\b", "-lrabbitmq", txt)
            if fixed != txt:
                write_text_lf(pc, fixed)
            ensure_pc_tokens(pc, "Cflags", ["-DAMQP_STATIC"])
            ensure_pc_tokens(pc, "Libs.private", ["-lssl", "-lcrypto", "-lws2_32", "-lcrypt32", "-lbcrypt"])
    elif pkg == "libcaca":
        strip_shared_artifacts(prefix, ["*caca*.dll*"])
        prepend_header_guard(inc_dir / "caca.h", "wave3-caca-static-guard", "CACA_STATIC")
        for pc in find_pc_files(prefix, ["caca.pc"]):
            ensure_pc_tokens(pc, "Cflags", ["-DCACA_STATIC"])
    elif pkg == "libcdio":
        strip_shared_artifacts(prefix, ["*cdio*.dll*"])
        for pc in find_pc_files(prefix, ["libcdio.pc"]):
            ensure_pc_tokens(pc, "Libs.private", ["-lwinmm", "-liconv", "-lm"])
        for pc in find_pc_files(prefix, ["libcdio_cdda.pc"]):
            ensure_pc_tokens(pc, "Requires.private", ["libcdio"])
            ensure_pc_tokens(pc, "Libs.private", ["-lwinmm", "-liconv", "-lm"])
        for pc in find_pc_files(prefix, ["libcdio_paranoia.pc"]):
            ensure_pc_tokens(pc, "Requires.private", ["libcdio_cdda", "libcdio"])
            ensure_pc_tokens(pc, "Libs.private", ["-lwinmm", "-liconv", "-lm"])
    elif pkg == "lv2":
        strip_shared_artifacts(prefix, ["*zix*.dll*", "*serd*.dll*", "*sord*.dll*", "*sratom*.dll*", "*lilv*.dll*"])
        static_defs = {
            "zix": "-DZIX_STATIC",
            "serd": "-DSERD_STATIC",
            "sord": "-DSORD_STATIC",
            "sratom": "-DSRATOM_STATIC",
            "lilv": "-DLILV_STATIC",
        }
        for stem, macro in static_defs.items():
            for pc in find_pc_files(prefix, [f"{stem}-0.pc"]):
                ensure_pc_tokens(pc, "Cflags", [macro])
                ensure_pc_tokens(pc, "Libs.private", ["-lm"])
    elif pkg == "pcre2":
        strip_shared_artifacts(prefix, ["*pcre2*.dll*"])
        for pc in find_pc_files(prefix, ["libpcre2-8.pc", "libpcre2-16.pc", "libpcre2-32.pc", "libpcre2-posix.pc"]):
            ensure_pc_tokens(pc, "Cflags", ["-DPCRE2_STATIC"])
    elif pkg == "proxy-libintl":
        strip_shared_artifacts(prefix, ["*intl*.dll*"])
        prepend_header_guard(inc_dir / "libintl.h", "wave3-libintl-static-guard", "G_INTL_STATIC_COMPILATION")
    elif pkg == "glib":
        strip_shared_artifacts(prefix, ["*glib*.dll*", "*gobject*.dll*", "*gio*.dll*", "*gmodule*.dll*", "*gthread*.dll*", "*intl*.dll*"])
        win32_libs = ["-lintl", "-liconv", "-lffi", "-lpcre2-8", "-lz", "-lws2_32", "-lole32", "-lwinmm", "-lshlwapi", "-luuid", "-ldnsapi", "-liphlpapi", "-ladvapi32", "-lshell32"]
        pc_macros = {
            "glib-2.0.pc": ["-DGLIB_STATIC_COMPILATION"],
            "gobject-2.0.pc": ["-DGOBJECT_STATIC_COMPILATION", "-DGLIB_STATIC_COMPILATION"],
            "gio-2.0.pc": ["-DGIO_STATIC_COMPILATION", "-DGOBJECT_STATIC_COMPILATION", "-DGLIB_STATIC_COMPILATION"],
            "gmodule-2.0.pc": ["-DGMODULE_STATIC_COMPILATION", "-DGLIB_STATIC_COMPILATION"],
            "gthread-2.0.pc": ["-DGLIB_STATIC_COMPILATION"],
        }
        for pc_name, macros in pc_macros.items():
            for pc in find_pc_files(prefix, [pc_name]):
                ensure_pc_tokens(pc, "Cflags", macros)
                ensure_pc_tokens(pc, "Libs.private", win32_libs)
    elif pkg == "cairo":
        strip_shared_artifacts(prefix, ["*cairo*.dll*"])
        for pc in find_pc_files(prefix, ["cairo.pc"]):
            ensure_pc_tokens(pc, "Cflags", ["-DCAIRO_WIN32_STATIC_BUILD"])
            ensure_pc_tokens(pc, "Libs.private", ["-lgdi32", "-lmsimg32", "-lusp10", "-lole32", "-lshlwapi"])
    elif pkg == "lensfun":
        strip_shared_artifacts(prefix, ["*lensfun*.dll*"])
        for pc in find_pc_files(prefix, ["lensfun.pc"]):
            ensure_pc_tokens(pc, "Cflags", ["-DCONF_LENSFUN_STATIC"])
            ensure_pc_tokens(pc, "Requires.private", ["glib-2.0"])
            ensure_pc_tokens(pc, "Libs.private", ["-lc++", "-lm"])
    elif pkg == "opencolorio":
        strip_shared_artifacts(prefix, ["*OpenColorIO*.dll*", "*Imath*.dll*", "*yaml-cpp*.dll*", "*minizip*.dll*"])
        imath_libs = [f"-l{p.stem[3:]}" for p in sorted(lib_dir.glob("libImath*.a")) if p.stem.startswith("lib")]
        mz_libs = [f"-l{p.stem[3:]}" for p in sorted(lib_dir.glob("libminizip*.a")) if p.stem.startswith("lib")]
        extra_libs = [
            *imath_libs, *mz_libs, "-lexpat", "-lyaml-cpp", "-lpystring", "-llcms2", "-lz",
            "-lbcrypt", "-lcrypt32", "-ladvapi32", "-lshlwapi", "-lc++", "-lm",
        ]
        for pc in find_pc_files(prefix, ["OpenColorIO.pc"]):
            ensure_pc_tokens(pc, "Cflags", ["-DOpenColorIO_SKIP_IMPORTS"])
            replace_pc_token(pc, "-lstdc++", "-lc++")
            ensure_pc_tokens(pc, "Libs.private", extra_libs)
    elif pkg == "vmaf":
        strip_shared_artifacts(prefix, ["*vmaf*.dll*"])
        for pc in find_pc_files(prefix, ["libvmaf.pc"]):
            replace_pc_token(pc, "-lstdc++", "-lc++")
            ensure_pc_tokens(pc, "Libs.private", ["-lc++", "-lpthread", "-lm"])
    else:
        raise ValueError(f"Unknown fix target: {pkg}")

    log(f"applied static .pc/archive fixup for {pkg}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Wave 3 parity cross-build and pkg-config helper.")
    sub = p.add_subparsers(dest="cmd", required=True)

    pm = sub.add_parser("meson_setup")
    pm.add_argument("--src", required=True, type=Path)
    pm.add_argument("--build", required=True, type=Path)
    pm.add_argument("--prefix", required=True, type=Path)
    pm.add_argument("--cross", required=True, type=Path)
    pm.add_argument("--srcdir-sub", default="")
    pm.add_argument("--default-library", default="static")
    pm.add_argument("--buildtype", default="release")
    pm.add_argument("--c-def", action="append", default=[])
    pm.add_argument("--cpp-def", action="append", default=[])
    pm.add_argument("--opt", action="append", default=[])
    pm.add_argument("--no-prefer-static", action="store_true")
    pm.set_defaults(func=cmd_meson_setup)

    pf = sub.add_parser("install_frei0r")
    pf.add_argument("--src", required=True, type=Path)
    pf.add_argument("--prefix", required=True, type=Path)
    pf.set_defaults(func=cmd_install_frei0r)

    pl = sub.add_parser("install_ladspa")
    pl.add_argument("--prefix", required=True, type=Path)
    pl.add_argument("--src", type=Path, default=None)
    pl.set_defaults(func=cmd_install_ladspa)

    pq = sub.add_parser("build_quirc")
    pq.add_argument("--src", required=True, type=Path)
    pq.add_argument("--build", required=True, type=Path)
    pq.add_argument("--prefix", required=True, type=Path)
    pq.set_defaults(func=cmd_build_quirc)

    pfl = sub.add_parser("build_flite")
    pfl.add_argument("--src", required=True, type=Path)
    pfl.add_argument("--build", required=True, type=Path)
    pfl.add_argument("--prefix", required=True, type=Path)
    pfl.add_argument("--jobs", type=int, default=4)
    pfl.set_defaults(func=cmd_build_flite)

    pp = sub.add_parser("build_pystring")
    pp.add_argument("--src", required=True, type=Path)
    pp.add_argument("--build", required=True, type=Path)
    pp.add_argument("--prefix", required=True, type=Path)
    pp.set_defaults(func=cmd_build_pystring)

    pr = sub.add_parser("build_librsvg")
    pr.add_argument("--src", required=True, type=Path)
    pr.add_argument("--build", required=True, type=Path)
    pr.add_argument("--prefix", required=True, type=Path)
    pr.add_argument("--cross", required=True, type=Path)
    pr.add_argument("--rustup", required=True, type=Path)
    pr.add_argument("--jobs", type=int, default=4)
    pr.set_defaults(func=cmd_build_librsvg)

    pw = sub.add_parser("build_whisper")
    pw.add_argument("--src", required=True, type=Path)
    pw.add_argument("--build", required=True, type=Path)
    pw.add_argument("--prefix", required=True, type=Path)
    pw.add_argument("--toolchain", required=True, type=Path)
    pw.add_argument("--arch", default="x86-64-v3")
    pw.add_argument("--vulkan", choices=["auto", "on", "off"], default="auto")
    pw.add_argument("--jobs", type=int, default=4)
    pw.set_defaults(func=cmd_build_whisper)

    px = sub.add_parser("fix")
    px.add_argument("pkg")
    px.add_argument("--prefix", required=True, type=Path)
    px.set_defaults(func=cmd_fix)

    return p


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())

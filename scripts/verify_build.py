#!/usr/bin/env python3
"""Static PE/DLL/config.mak/x264_config.h audit and optional headless Wine64 smoke test for Windows Clang builds."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import mmap
import os
from pathlib import Path
import re
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
import zipfile
from pathlib import PurePosixPath

SYSTEM_DLLS = {
    "advapi32", "amsi", "avicap32", "avifil32", "avrt", "bcrypt", "bcryptprimitives",
    "cabinet", "cfgmgr32", "clbcatq", "comctl32", "comdlg32", "combase", "crypt32",
    "cryptbase", "cryptsp", "cryptui", "d2d1", "d3d9", "d3d10", "d3d10_1", "d3d10core",
    "d3d11", "d3d12", "d3dcompiler_47", "dbghelp", "dcomp", "dinput8", "dnsapi",
    "dsound", "dwmapi", "dwrite", "dxgi", "dxva2", "evr", "faultrep", "fwpuclnt",
    "gdi32", "gdiplus", "glu32", "hid", "imagehlp", "imm32", "iphlpapi", "k32",
    "kernel32", "kernelbase", "ksuser", "mf", "mfcore", "mfplat", "mfreadwrite",
    "mfuuid", "mmdevapi", "mpr", "msacm32", "msasn1", "msimg32", "msvcp_win",
    "msvcrt", "mswsock", "ncrypt", "netapi32", "normaliz", "ntdll", "ole32",
    "oleacc", "oleaut32", "opengl32", "powrprof", "propsys", "psapi", "rpcrt4",
    "runtimeobject", "secur32", "setupapi", "shcore", "shell32", "shlwapi",
    "strmiids", "ucrtbase", "user32", "userenv", "usp10", "uxtheme", "version",
    "vfw32", "vulkan-1", "wevtapi", "windowscodecs", "winhttp", "wininet", "winmm", "winspool",
    "wintrust", "winusb", "wlanapi", "wldap32", "ws2_32", "wsock32", "wtsapi32",
    "xaudio2_9", "xinput1_4", "xinput9_1_0",
}
GRAPHICS_LOADER_DLLS = {
    "vulkan-1", "d3d9", "d3d10", "d3d10_1", "d3d10core", "d3d11", "d3d12",
    "dxgi", "dxva2", "opengl32",
}
OPENCL_LOADER_DLLS = {"opencl"}
OPTIONAL_DELAY_LOAD_DLLS = {"vapoursynth", "vsscript"}
WINDOWS_INBOX_DLLS = SYSTEM_DLLS - GRAPHICS_LOADER_DLLS
MAX_ZIP_FILES = 5000
MAX_ZIP_MEMBER_BYTES = 512 * 1024 * 1024
MAX_ZIP_TOTAL_BYTES = 2 * 1024 * 1024 * 1024

SEC_FLAGS = [
    (0x0020, "HIGH_ENTROPY_VA"),
    (0x0040, "DYNAMIC_BASE"),
    (0x0100, "NX_COMPAT"),
    (0x4000, "GUARD_CF"),
]


def is_windows_system_dll(name: str, allow_opencl: bool = False, is_delay: bool = False) -> bool:
    return classify_import(name, allow_opencl=allow_opencl, is_delay=is_delay) is not None


def classify_import(name: str, allow_opencl: bool = False, is_delay: bool = False) -> str | None:
    lower = name.lower()
    if re.match(r"^(api|ext)-ms-win-[a-z0-9-]+\.dll$", lower):
        return "windows_inbox"
    if lower == "winspool.drv":
        return "windows_inbox"
    if not re.match(r"^[a-z0-9_.-]+\.dll$", lower):
        return None
    stem = Path(lower).stem
    if stem in GRAPHICS_LOADER_DLLS:
        return "graphics_loader"
    if allow_opencl and stem in OPENCL_LOADER_DLLS:
        return "opencl_loader"
    if is_delay and stem in OPTIONAL_DELAY_LOAD_DLLS:
        return "optional_delay_load"
    return "windows_inbox" if stem in WINDOWS_INBOX_DLLS else None


def parse_pe_info(file_path: Path) -> dict:
    file_size = file_path.stat().st_size
    if file_size <= 0:
        raise ValueError(f"Empty PE file: {file_path}")
    with file_path.open("rb") as fh, mmap.mmap(fh.fileno(), 0, access=mmap.ACCESS_READ) as data:
        if file_size < 0x40 or data[:2] != b"MZ":
            raise ValueError(f"Missing MZ signature: {file_path}")
        pe_offset = struct.unpack_from("<I", data, 0x3C)[0]
        if pe_offset <= 0 or pe_offset + 24 > file_size:
            raise ValueError(f"Invalid PE header offset in {file_path}")
        if data[pe_offset : pe_offset + 4] != b"PE\x00\x00":
            raise ValueError(f"Invalid PE signature: {file_path}")

        machine, num_sections, _, _, _, optional_size, _ = struct.unpack_from("<HHIIIHH", data, pe_offset + 4)
        optional_offset = pe_offset + 24
        if optional_offset + optional_size > file_size or optional_size < 96:
            raise ValueError(f"Invalid optional header bounds in {file_path}")
        magic = struct.unpack_from("<H", data, optional_offset)[0]
        if magic == 0x20B:  # PE32+
            image_base = struct.unpack_from("<Q", data, optional_offset + 24)[0]
            dir_offset = optional_offset + 112
            count_offset = optional_offset + 108
        elif magic == 0x10B:  # PE32
            image_base = struct.unpack_from("<I", data, optional_offset + 28)[0]
            dir_offset = optional_offset + 96
            count_offset = optional_offset + 92
        else:
            raise ValueError(f"Unsupported PE header magic 0x{magic:x} in {file_path}")
        if count_offset + 4 > optional_offset + optional_size:
            raise ValueError(f"Optional header has no data-directory count in {file_path}")

        dll_characteristics = struct.unpack_from("<H", data, optional_offset + 70)[0]
        security_flags = [name for bit, name in SEC_FLAGS if dll_characteristics & bit]
        rva_count = struct.unpack_from("<I", data, count_offset)[0]
        sections_offset = optional_offset + optional_size
        if sections_offset + num_sections * 40 > file_size:
            raise ValueError(f"Invalid section table bounds in {file_path}")
        sections = []
        for i in range(num_sections):
            sec_off = sections_offset + i * 40
            _, vsize, va, raw_size, raw_ptr = struct.unpack_from("<8sIIII", data, sec_off)
            if raw_ptr + raw_size > file_size:
                raise ValueError(f"Section raw data exceeds file bounds in {file_path}")
            sections.append((va, max(vsize, raw_size), raw_ptr, raw_size))

        def rva_to_offset(rva: int, length: int = 1) -> int:
            for va, span, raw_ptr, raw_size in sections:
                if va <= rva < va + span:
                    offset = raw_ptr + (rva - va)
                    if offset < raw_ptr or offset + length > raw_ptr + raw_size or offset + length > file_size:
                        raise ValueError(f"RVA 0x{rva:x} exceeds section raw data in {file_path}")
                    return offset
            raise ValueError(f"Invalid RVA 0x{rva:x} in {file_path}")

        def read_cstr(offset: int) -> str:
            if offset < 0 or offset >= file_size:
                raise ValueError(f"Invalid import DLL name offset 0x{offset:x} in {file_path}")
            end = data.find(b"\x00", offset, min(file_size, offset + 260))
            if end == -1:
                raise ValueError(f"Unterminated import DLL name at 0x{offset:x} in {file_path}")
            return data[offset:end].decode("ascii", errors="replace")

        tables: dict[int, list[str]] = {1: [], 13: []}
        for index in (1, 13):
            if rva_count <= index or dir_offset + (index + 1) * 8 > optional_offset + optional_size:
                continue
            rva, size = struct.unpack_from("<II", data, dir_offset + 8 * index)
            if rva == 0 or size == 0:
                continue
            stride = 20 if index == 1 else 32
            table_off = rva_to_offset(rva, min(size, stride))
            names: set[str] = set()
            for pos in range(0, size - stride + 1, stride):
                entry_off = table_off + pos
                if entry_off + stride > file_size:
                    raise ValueError(f"Import table exceeds file bounds in {file_path}")
                if index == 1:
                    ilt_rva, _, _, name_rva, iat_rva = struct.unpack_from("<IIIII", data, entry_off)
                    if ilt_rva == 0 and name_rva == 0 and iat_rva == 0:
                        break
                else:
                    attrs, name_rva = struct.unpack_from("<II", data, entry_off)
                    if name_rva == 0:
                        break
                    if not (attrs & 1):
                        name_rva -= image_base
                if name_rva:
                    names.add(read_cstr(rva_to_offset(name_rva)))
            tables[index] = sorted(names, key=str.lower)

        cfg: dict[str, object] = {
            "Present": False, "GuardFlags": "0x00000000", "Instrumented": False,
            "FunctionTablePresent": False, "GuardCFFunctionTable": "0x0",
            "GuardCFFunctionCount": 0, "GuardCFCheckFunctionPointer": "0x0",
        }
        if magic == 0x20B and rva_count > 10 and dir_offset + 11 * 8 <= optional_offset + optional_size:
            lc_rva, lc_size = struct.unpack_from("<II", data, dir_offset + 10 * 8)
            if lc_rva and lc_size:
                lc_off = rva_to_offset(lc_rva, min(lc_size, 4))
                if lc_off + 4 <= file_size:
                    struct_size = struct.unpack_from("<I", data, lc_off)[0]
                    if struct_size >= 0x94 and lc_off + 0x94 <= file_size:
                        cf_check_ptr, _, cf_fn_tbl, cf_fn_cnt, guard_flags = struct.unpack_from("<QQQQI", data, lc_off + 0x70)
                        cfg = {
                            "Present": True,
                            "GuardFlags": f"0x{guard_flags:08X}",
                            "Instrumented": bool(guard_flags & 0x00000100),
                            "FunctionTablePresent": bool(guard_flags & 0x00000400),
                            "GuardCFFunctionTable": f"0x{cf_fn_tbl:X}",
                            "GuardCFFunctionCount": int(cf_fn_cnt),
                            "GuardCFCheckFunctionPointer": f"0x{cf_check_ptr:X}",
                        }

    return {
        "Machine": machine,
        "Magic": magic,
        "DllCharacteristics": f"0x{dll_characteristics:04X}",
        "SecurityFlags": security_flags,
        "Direct": tables[1],
        "Delay": tables[13],
        "CfgMetadata": cfg,
    }


def parse_config_mak(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if line.startswith("CONFIG_") and "=" in line:
            key, val = line.split("=", 1)
            values[key.strip()] = val.strip()
    return values


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest().upper()


def has_registration(lines: list[str], name: str) -> bool:
    pat = re.compile(r"^\s*[A-Za-z.]{1,8}\s+" + re.escape(name) + r"(?:\s|$)")
    return any(pat.match(ln) for ln in lines)


def assert_registration(lines: list[str], name: str, category: str) -> None:
    if not has_registration(lines, name):
        raise RuntimeError(f"Missing {category} '{name}' in built ffmpeg.exe.")


def verify_curated_shaders(stage_dir: Path) -> dict[str, object]:
    portable = stage_dir / "portable_config"
    mpv_conf = portable / "mpv.conf"
    if not mpv_conf.is_file():
        raise RuntimeError(f"Missing required starter config: {mpv_conf}")
    conf_txt = mpv_conf.read_text(encoding="utf-8", errors="replace").lstrip("\ufeff")
    if re.search(r"(?m)^\s*glsl-shaders\s*=", conf_txt):
        raise RuntimeError("portable_config/mpv.conf must stay clean (found active glsl-shaders= assignment).")

    shaders_dir = portable / "shaders"
    if not shaders_dir.is_dir():
        raise RuntimeError(f"Missing curated shaders directory: {shaders_dir}")
    if (shaders_dir / "PlayKit").exists():
        raise RuntimeError("Forbidden directory portable_config/shaders/PlayKit found in public curated-shader archive.")
    if (portable / "scripts" / "input_plus.lua").exists():
        raise RuntimeError("Forbidden UNLICENSED script portable_config/scripts/input_plus.lua found in public curated-shader archive.")

    glsl_files = sorted(shaders_dir.rglob("*.glsl"))
    if len(glsl_files) != 25:
        raise RuntimeError(f"Expected exactly 25 curated .glsl shaders under {shaders_dir}, found {len(glsl_files)}.")

    for req_rel in (
        "SHADERS_CATALOG.md",
        "mpv-shaders-presets.conf",
        "input-shaders.conf",
        "shaders-lock.json",
    ):
        req_p = portable / req_rel
        if not req_p.is_file():
            raise RuntimeError(f"Missing curated shader metadata/config file: {req_p}")

    for root_req in ("Sync-MpvShaders.ps1", "README-MPV-SHADERS.txt"):
        rp = stage_dir / root_req
        if not rp.is_file():
            raise RuntimeError(f"Missing curated shader helper/guide file: {rp}")

    shader_lic_dir = stage_dir / "LICENSES" / "shaders"
    manifest_p = shader_lic_dir / "SHADER_LICENSES_MANIFEST.md"
    if not manifest_p.is_file():
        raise RuntimeError(f"Missing shader licenses manifest: {manifest_p}")
    lic_txts = sorted(shader_lic_dir.glob("*.txt"))
    if len(lic_txts) < 10:
        raise RuntimeError(f"Expected >= 10 verbatim shader license .txt files under {shader_lic_dir}, found {len(lic_txts)}.")

    allowed_spdx = {
        "MIT",
        "BSD-2-Clause",
        "BSD-3-Clause",
        "LGPL-3.0-or-later",
        "GPL-3.0-or-later",
        "GPL-3.0-only",
        "ISC",
        "Apache-2.0",
        "Zlib",
    }
    manifest_rows = 0
    for raw_ln in manifest_p.read_text(encoding="utf-8", errors="replace").splitlines():
        ln = raw_ln.strip()
        if not ln.startswith("|"):
            continue
        cells = [c.strip() for c in ln.strip("|").split("|")]
        if len(cells) < 5:
            continue
        if cells[0].startswith("---") or cells[0].startswith("Shader ("):
            continue
        spdx_cell = cells[3].strip("` ").strip()
        if spdx_cell not in allowed_spdx:
            raise RuntimeError(
                f"Disallowed or ambiguous shader SPDX license in SHADER_LICENSES_MANIFEST.md: {spdx_cell!r}"
            )
        manifest_rows += 1
    if manifest_rows == 0:
        raise RuntimeError(f"No shader license table rows found in {manifest_p}")

    print(
        f"  [SHADERS OK] Verified 25 curated .glsl, clean mpv.conf, 4 config/catalog files, "
        f"manifest ({manifest_rows} SPDX rows) + {len(lic_txts)} license .txt files (PlayKit & input_plus excluded)"
    )
    return {"GlslCount": len(glsl_files), "LicenseTxtCount": len(lic_txts), "CleanMpvConf": True}


def assert_protocol(lines: list[str], name: str) -> None:
    protos = {ln.strip() for ln in lines if ln.strip() and not ln.strip().endswith(":")}
    if name not in protos:
        raise RuntimeError(f"Missing protocol '{name}' in built ffmpeg.exe.")


def _validate_zip_member_path(member_name: str) -> None:
    normalized = member_name.replace("\\", "/")
    member_path = PurePosixPath(normalized)
    if (
        not normalized
        or normalized.startswith("/")
        or re.match(r"^[A-Za-z]:", normalized)
        or member_path.is_absolute()
        or ".." in member_path.parts
        or "\x00" in normalized
    ):
        raise ValueError(f"Unsafe ZIP member path (Zip Slip rejected): {member_name!r}")


def resolve_stage_dir(
    raw_target: Path,
    package: str = "combined",
) -> tuple[Path, str, tempfile.TemporaryDirectory | None]:
    if not raw_target.exists():
        raise FileNotFoundError(f"Verification target does not exist: {raw_target}")
    if raw_target.is_dir():
        return raw_target, "dir", None
    if raw_target.is_file() and raw_target.suffix.lower() == ".zip":
        tmp = tempfile.TemporaryDirectory(prefix="ffverify_zip_")
        tmp_path = Path(tmp.name)
        try:
            with zipfile.ZipFile(raw_target, "r") as zf:
                infos = zf.infolist()
                if len(infos) > MAX_ZIP_FILES:
                    raise ValueError(f"ZIP contains {len(infos)} members (limit {MAX_ZIP_FILES})")
                total_size = 0
                seen_files: set[str] = set()
                for info in infos:
                    _validate_zip_member_path(info.filename)
                    if info.file_size > MAX_ZIP_MEMBER_BYTES:
                        raise ValueError(f"ZIP member exceeds {MAX_ZIP_MEMBER_BYTES} bytes: {info.filename}")
                    total_size += info.file_size
                    if total_size > MAX_ZIP_TOTAL_BYTES:
                        raise ValueError(f"ZIP uncompressed size exceeds {MAX_ZIP_TOTAL_BYTES} bytes")
                    mode = (info.external_attr >> 16) & 0xFFFF
                    if stat.S_ISLNK(mode) or stat.S_ISCHR(mode) or stat.S_ISBLK(mode) or stat.S_ISFIFO(mode):
                        raise ValueError(f"ZIP contains a symlink or special-file entry: {info.filename}")
                    normalized = PurePosixPath(info.filename.replace("\\", "/")).as_posix().rstrip("/")
                    if not info.is_dir():
                        normalized_key = normalized.casefold()
                        if normalized_key in seen_files:
                            raise ValueError(f"ZIP contains duplicate normalized member path: {info.filename}")
                        seen_files.add(normalized_key)
                bad_crc = zf.testzip()
                if bad_crc is not None:
                    raise ValueError(f"ZIP CRC validation failed for member: {bad_crc}")
                zf.extractall(tmp_path)
        except Exception:
            tmp.cleanup()
            raise
        stage_dir = tmp_path

        def contains_package_binaries(directory: Path) -> bool:
            if package == "mpv":
                required = ("mpv.exe", "mpv.com")
            elif package in ("combined", "ffmpeg"):
                required = ("ffmpeg.exe",)
            else:
                raise ValueError(f"Unknown package scope: {package}")
            return all((directory / name).is_file() for name in required)

        if not contains_package_binaries(stage_dir):
            subdirs = [d for d in tmp_path.iterdir() if d.is_dir()]
            if len(subdirs) == 1 and contains_package_binaries(subdirs[0]):
                stage_dir = subdirs[0]
        return stage_dir, "zip", tmp
    raise ValueError(f"Verification target must be a directory or .zip file: {raw_target}")


def run_wine_smoke(stage_dir: Path, args: argparse.Namespace) -> dict:
    wine_bin = shutil.which("wine64") or shutil.which("wine")
    if not wine_bin:
        if args.require_smoke:
            raise RuntimeError("wine64/wine not found in PATH (--require-smoke set).")
        print("  [SMOKE SKIPPED] wine64 not installed; skipping headless runtime smoke tests.")
        return {"Verified": False, "Reason": "wine64 not installed"}

    xvfb_bin = shutil.which("xvfb-run")
    prefix_cmd = [xvfb_bin, "-a", wine_bin] if xvfb_bin else [wine_bin]

    with tempfile.TemporaryDirectory(prefix="ffwine_prefix_") as prefix_dir, \
         tempfile.TemporaryDirectory(prefix="ffwine_smoke_") as smoke_dir_str:
        smoke_dir = Path(smoke_dir_str)
        env = os.environ.copy()
        env["WINEPREFIX"] = prefix_dir
        env["WINEARCH"] = "win64"
        env["WINEDEBUG"] = "-all"
        env["WINEDLLOVERRIDES"] = "mscoree,mshtml="
        env["SDL_VIDEODRIVER"] = "dummy"
        env["SDL_AUDIODRIVER"] = "dummy"
        if xvfb_bin:
            env.pop("DISPLAY", None)

        wineboot_bin = shutil.which("wineboot")
        if wineboot_bin:
            init_cmd = ([xvfb_bin, "-a", wineboot_bin, "--init"] if xvfb_bin else [wineboot_bin, "--init"])
            subprocess.run(init_cmd, env=env, cwd=smoke_dir, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=120)

        def run_exe(exe_name: str, cli_args: list[str], timeout: int = 120) -> subprocess.CompletedProcess[str]:
            exe_path = str((stage_dir / exe_name).resolve())
            return subprocess.run(
                [*prefix_cmd, exe_path, *cli_args],
                env=env,
                cwd=smoke_dir,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
            )

        check_ffmpeg = args.package in ("combined", "ffmpeg")
        check_mpv = args.package in ("combined", "mpv") and (not args.no_mpv)

        versions: dict[str, str] = {}
        compiler_info = ""
        smoke_results: dict[str, str] = {}
        if check_ffmpeg:
            # 1. Version match across ffmpeg / ffprobe / ffplay
            for tool in ("ffmpeg", "ffprobe", "ffplay"):
                res = run_exe(f"{tool}.exe", ["-hide_banner", "-version"], timeout=60)
                if res.returncode != 0:
                    raise RuntimeError(f"Wine {tool}.exe -version failed ({res.returncode}): {res.stderr}")
                combined = res.stdout + "\n" + res.stderr
                m = re.search(rf"^{tool}\s+version\s+(\S+)", combined, re.M)
                if not m:
                    raise RuntimeError(f"Unexpected -version output from {tool}.exe: {combined}")
                versions[tool] = m.group(1)
                if tool == "ffmpeg":
                    cm = re.search(r"^(built with .+)$", combined, re.M)
                    if cm:
                        compiler_info = cm.group(1).strip()
            if len(set(versions.values())) != 1:
                raise RuntimeError(f"Version mismatch across ffmpeg/ffprobe/ffplay: {versions}")
            print(f"  [WINE CLI OK] Version={versions['ffmpeg']} | {compiler_info}")

            # 2. -buildconf flags + GPL anti-license-leak gate
            bc = run_exe("ffmpeg.exe", ["-hide_banner", "-buildconf"], timeout=60)
            if bc.returncode != 0:
                raise RuntimeError(f"Wine ffmpeg.exe -buildconf failed ({bc.returncode})")
            bc_text = " ".join((bc.stdout + "\n" + bc.stderr).splitlines())
            if args.license == "gpl":
                forbidden_flags = [
                    "--enable-nonfree", "--enable-libfdk-aac",
                    "--enable-libfdk-xhe-aac", "--enable-libmpeghdec",
                    "--enable-libnpp", "--enable-cuda-nvcc",
                    "--enable-decklink", "--enable-libndi-newtek",
                ]
                leaked = [f for f in forbidden_flags if re.search(r"(?<!\S)" + re.escape(f) + r"(?!\S)", bc_text)]
                if leaked:
                    raise RuntimeError(f"GPL license leak detected in ffmpeg.exe -buildconf: {', '.join(leaked)}")

            req_flags = [
                "--enable-gpl", "--enable-version3",
                "--enable-libx264", "--enable-libx265", "--enable-libsvtav1", "--enable-libaom",
                "--enable-libdav1d", "--enable-librav1e", "--enable-libvvenc", "--enable-libvvdec",
                "--enable-liboapv", "--enable-libxeve", "--enable-libxevd", "--enable-libsvtjpegxs",
                "--enable-libkvazaar", "--enable-libopenh264", "--enable-liblc3", "--enable-libopenjpeg",
                "--enable-libaribcaption", "--enable-libaribb24", "--enable-libplacebo",
                "--enable-avisynth", "--enable-vapoursynth", "--enable-amf", "--enable-libvpl",
                "--enable-nvenc", "--enable-nvdec", "--enable-cuda-llvm",
            ]
            if args.license == "nonfree":
                req_flags.extend([
                    "--enable-nonfree", "--enable-libfdk-aac",
                    "--enable-libfdk-xhe-aac", "--enable-libmpeghdec",
                ])
            if not args.allow_no_lto:
                req_flags.append("--enable-lto=thin")
            if not args.allow_no_vmaf:
                req_flags.append("--enable-libvmaf")
            if args.expect_wave3:
                req_flags.extend([
                    "--enable-gmp", "--enable-libcurl", "--enable-frei0r", "--enable-ladspa",
                    "--enable-opencl", "--enable-libvidstab", "--enable-libqrencode", "--enable-libquirc",
                    "--enable-chromaprint", "--enable-librist", "--enable-libzmq", "--enable-librabbitmq",
                    "--enable-libcaca", "--enable-libcdio", "--enable-libflite", "--enable-lv2",
                    "--enable-cairo", "--enable-liblensfun",
                ])
                if not args.allow_no_librsvg:
                    req_flags.append("--enable-librsvg")
                if not args.allow_no_opencolorio:
                    req_flags.append("--enable-libopencolorio")
                if not args.allow_no_whisper:
                    req_flags.append("--enable-whisper")
            missing_flags = [f for f in req_flags if not re.search(r"(?<!\S)" + re.escape(f) + r"(?!\S)", bc_text)]
            if missing_flags:
                raise RuntimeError(f"Missing flag(s) in ffmpeg.exe -buildconf: {', '.join(missing_flags)}")
            print(f"  [WINE CONF OK] All {len(req_flags)} configure flags present (license={args.license})")

            # 3. Registrations
            enc_lines   = (run_exe("ffmpeg.exe", ["-hide_banner", "-encoders"]).stdout).splitlines()
            dec_lines   = (run_exe("ffmpeg.exe", ["-hide_banner", "-decoders"]).stdout).splitlines()
            flt_lines   = (run_exe("ffmpeg.exe", ["-hide_banner", "-filters"]).stdout).splitlines()
            mux_lines   = (run_exe("ffmpeg.exe", ["-hide_banner", "-muxers"]).stdout).splitlines() if args.expect_wave3 else []
            dev_lines   = (run_exe("ffmpeg.exe", ["-hide_banner", "-devices"]).stdout).splitlines() if args.expect_wave3 else []
            proto_lines = (run_exe("ffmpeg.exe", ["-hide_banner", "-protocols"]).stdout).splitlines() if args.expect_wave3 else []
            hw_lines    = (run_exe("ffmpeg.exe", ["-hide_banner", "-hwaccels"]).stdout).splitlines()

            if args.license == "gpl":
                for bad_enc in ("libfdk_aac", "libfdk_xhe_aac"):
                    if has_registration(enc_lines, bad_enc):
                        raise RuntimeError(f"GPL license leak: forbidden non-free encoder '{bad_enc}' registered!")
                if has_registration(dec_lines, "libmpeghdec"):
                    raise RuntimeError("GPL license leak: forbidden non-free decoder 'libmpeghdec' registered!")

            req_encoders = [
                "libx264", "libx265", "libsvtav1", "librav1e",
                "libvvenc", "liboapv", "libxeve", "libsvtjpegxs", "libkvazaar", "libopenh264",
                "liblc3", "libtwolame", "libshine", "libcodec2", "libilbc",
            ]
            if args.license == "nonfree":
                req_encoders = ["libfdk_aac", "libfdk_xhe_aac"] + req_encoders
            for enc in req_encoders:
                assert_registration(enc_lines, enc, "encoder")

            x264_h = run_exe("ffmpeg.exe", ["-hide_banner", "-h", "encoder=libx264"])
            if x264_h.returncode != 0 or not re.search(r"\byuv444p10le\b", x264_h.stdout):
                raise RuntimeError("libx264 encoder does not advertise 10-bit yuv444p10le (--bit-depth=all missing).")

            req_decoders = [
                "libvvdec", "libxevd", "libsvtjpegxs",
                "libaribcaption", "libaribb24", "libcodec2", "libilbc",
            ]
            if args.license == "nonfree":
                req_decoders.append("libmpeghdec")
            for dec in req_decoders:
                assert_registration(dec_lines, dec, "decoder")

            if not args.allow_no_vmaf:
                assert_registration(flt_lines, "libvmaf", "filter")

            if args.expect_wave3:
                for flt in (
                    "flite", "qrencode", "quirc", "lensfun", "vidstabdetect",
                    "vidstabtransform", "frei0r", "ladspa", "lv2", "drawvg",
                ):
                    assert_registration(flt_lines, flt, "filter")
                if not args.allow_no_opencolorio:
                    assert_registration(flt_lines, "ocio", "filter")
                if not args.allow_no_whisper:
                    assert_registration(flt_lines, "whisper", "filter")
                if not args.allow_no_librsvg:
                    assert_registration(dec_lines, "librsvg", "decoder")
                assert_registration(mux_lines, "chromaprint", "muxer")
                for dev in ("libcdio", "caca"):
                    assert_registration(dev_lines, dev, "device")
                for proto in ("rist", "zmq", "amqp"):
                    assert_protocol(proto_lines, proto)

            hw_joined = " ".join(ln.strip() for ln in hw_lines)
            req_hw = ["d3d11va", "d3d12va", "dxva2", "cuda", "qsv", "vulkan", "amf"]
            if args.expect_wave3:
                req_hw.append("opencl")
            for hw in req_hw:
                if not re.search(rf"\b{re.escape(hw)}\b", hw_joined):
                    raise RuntimeError(f"Missing hwaccel '{hw}' in ffmpeg -hwaccels.")
            print(
                f"  [WINE REG OK] Encoders (x264-10bit=OK), Decoders, "
                f"{'libvmaf, ' if not args.allow_no_vmaf else ''}"
                f"{'Wave3-Parity, ' if args.expect_wave3 else ''}Hwaccels verified"
            )

            # 4. Synthetic lavfi smoke tests
            aac_codec = "libfdk_aac" if args.license == "nonfree" else "aac"
            aac_smoke_file = "fdk_smoke.m4a" if args.license == "nonfree" else "aac_smoke.m4a"
            aac_result_key = "fdk_aac_roundtrip" if args.license == "nonfree" else "aac_roundtrip"
            r_enc = run_exe(
                "ffmpeg.exe",
                ["-nostdin", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=1000:sample_rate=48000:duration=0.25",
                 "-c:a", aac_codec, "-b:a", "96k", aac_smoke_file],
            )
            if r_enc.returncode != 0:
                raise RuntimeError(f"Wine {aac_codec} encode failed ({r_enc.returncode}): {r_enc.stderr}")

            r_probe = run_exe(
                "ffprobe.exe",
                ["-v", "error", "-select_streams", "a:0", "-count_packets",
                 "-show_entries", "stream=codec_name,nb_read_packets", "-of", "json", aac_smoke_file],
            )
            if r_probe.returncode != 0:
                raise RuntimeError(f"Wine ffprobe failed ({r_probe.returncode}): {r_probe.stderr}")
            probe_start = r_probe.stdout.find("{")
            if probe_start < 0:
                raise RuntimeError(f"Wine ffprobe returned no JSON object: {r_probe.stdout!r}")
            probe_data, _ = json.JSONDecoder().raw_decode(r_probe.stdout, probe_start)
            streams = probe_data.get("streams", [])
            if len(streams) != 1 or streams[0].get("codec_name") != "aac" or int(streams[0].get("nb_read_packets", 0)) < 1:
                raise RuntimeError(f"Wine ffprobe validation failed on {aac_smoke_file}: {r_probe.stdout}")

            r_dec = run_exe("ffmpeg.exe", ["-nostdin", "-v", "error", "-xerror", "-i", aac_smoke_file, "-map", "0:a:0", "-f", "null", "-"])
            if r_dec.returncode != 0:
                raise RuntimeError(f"Wine {aac_codec} decode failed ({r_dec.returncode}): {r_dec.stderr}")
            smoke_results[aac_result_key] = f"PASS (packets={streams[0]['nb_read_packets']})"

            x265_pix = "yuv420p" if args.no_x265_12bit else "yuv420p12le"
            matrix = [
                ("x264",       ["-nostdin", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=320x240:d=0.5", "-c:v", "libx264", "-f", "null", "-"]),
                ("x264_10bit", ["-nostdin", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=320x240:d=0.5", "-pix_fmt", "yuv444p10le", "-c:v", "libx264", "-f", "null", "-"]),
                ("x265",       ["-nostdin", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=320x240:d=0.5", "-pix_fmt", x265_pix, "-c:v", "libx265", "-f", "null", "-"]),
                ("svtav1",     ["-nostdin", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=320x240:d=0.5", "-c:v", "libsvtav1", "-f", "null", "-"]),
                ("rav1e",      ["-nostdin", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=320x240:d=0.5", "-c:v", "librav1e", "-speed", "10", "-f", "null", "-"]),
                ("twolame",    ["-nostdin", "-v", "error", "-f", "lavfi", "-i", "sine=f=440:d=0.5", "-c:a", "libtwolame", "-f", "null", "-"]),
                ("speex",      ["-nostdin", "-v", "error", "-f", "lavfi", "-i", "sine=f=440:r=16000:d=0.5", "-c:a", "libspeex", "-f", "null", "-"]),
                ("codec2",     ["-nostdin", "-v", "error", "-f", "lavfi", "-i", "sine=f=440:r=8000:d=0.5", "-c:a", "libcodec2", "-f", "codec2", "smoke.c2"]),
                ("ilbc",       ["-nostdin", "-v", "error", "-f", "lavfi", "-i", "sine=f=440:r=8000:d=0.5", "-c:a", "libilbc", "-f", "null", "-"]),
            ]
            if not args.allow_no_vmaf:
                matrix.append((
                    "libvmaf_builtin",
                    ["-nostdin", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=320x240:d=0.2",
                     "-f", "lavfi", "-i", "testsrc2=s=320x240:d=0.2",
                     "-lavfi", "[0:v][1:v]libvmaf=model=version=vmaf_v0.6.1", "-f", "null", "-"],
                ))
            if args.expect_wave3:
                matrix.extend([
                    ("wave3_flite",          ["-nostdin", "-v", "error", "-f", "lavfi", "-i", "flite=text=test:voice=slt", "-t", "0.2", "-f", "null", "-"]),
                    ("wave3_drawvg",         ["-nostdin", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=160x120:d=0.1", "-vf", "drawvg='moveto 10 10 lineto 100 100 stroke'", "-f", "null", "-"]),
                    ("wave3_qrencode_quirc", ["-nostdin", "-v", "error", "-f", "lavfi", "-i", "qrencodesrc=text=test", "-t", "0.1", "-vf", "quirc", "-f", "null", "-"]),
                    ("wave3_vidstab",        ["-nostdin", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=160x120:d=0.2", "-vf", "vidstabdetect=result=vidstab.trf", "-f", "null", "-"]),
                    ("wave3_chromaprint",    ["-nostdin", "-v", "error", "-f", "lavfi", "-i", "sine=f=440:d=3.0", "-f", "chromaprint", "-"]),
                ])
            for test_name, test_args in matrix:
                rt = run_exe("ffmpeg.exe", test_args, timeout=180)
                if rt.returncode != 0:
                    raise RuntimeError(f"Wine smoke test '{test_name}' failed ({rt.returncode}): {rt.stderr}")
                smoke_results[test_name] = "PASS"
            print(f"  [WINE SMOKE OK] Passed {len(smoke_results)} lavfi encode/decode/VMAF checks")

        # 5. mpv.com check
        mpv_info: dict = {"Verified": False}
        if check_mpv:
            mv = run_exe("mpv.com", ["--no-config", "--version"], timeout=60)
            if mv.returncode != 0 or not mv.stdout.strip():
                raise RuntimeError(f"Wine mpv.com --version failed ({mv.returncode}): {mv.stderr}")
            mvo = run_exe("mpv.com", ["--no-config", "--vo=help"], timeout=60)
            if mvo.returncode != 0 or not re.search(r"\bgpu-next\b", mvo.stdout):
                raise RuntimeError("Wine mpv.com lacks gpu-next video output.")
            mhw = run_exe("mpv.com", ["--no-config", "--hwdec=help"], timeout=60)
            if mhw.returncode != 0 or not re.search(r"\bd3d11va\b", mhw.stdout) or not re.search(r"\bvulkan\b", mhw.stdout):
                raise RuntimeError("Wine mpv.com lacks d3d11va or vulkan hwdec support.")
            mpv_info = {
                "Verified": True,
                "Version": next(
                    (ln.strip() for ln in mv.stdout.splitlines() if ln.strip().startswith("mpv ")),
                    mv.stdout.splitlines()[0].strip() if mv.stdout.splitlines() else "",
                ),
                "HasGpuNext": True,
                "HasD3D11Vulkan": True,
                "HasStarterConf": (stage_dir / "portable_config" / "mpv.conf").is_file(),
            }
            print(f"  [WINE MPV OK] {mpv_info['Version']} | vo=gpu-next | hwdec=d3d11va+vulkan")

        return {
            "Verified": True,
            "WineBinary": wine_bin,
            "Compiler": compiler_info,
            "Versions": versions,
            "SmokeTests": smoke_results,
            "Mpv": mpv_info,
        }


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify cross-compiled Windows FFmpeg/mpv artifacts.")
    parser.add_argument("--stage-dir", type=Path, help="Staged Windows binary folder")
    parser.add_argument("--target", type=Path, help="Directory or .zip archive to verify (alias for --stage-dir)")
    parser.add_argument("--config-mak", type=Path, help="Path to FFmpeg ffbuild/config.mak")
    parser.add_argument("--mingw-prefix", type=Path, help="Path to MinGW sysroot prefix (checks x264_config.h)")
    parser.add_argument("--license", choices=["gpl", "nonfree"], default="gpl", help="Expected license tier (default: gpl)")
    parser.add_argument("--package", choices=["combined", "ffmpeg", "mpv"], default="combined", help="Archive scope (default: combined)")
    parser.add_argument("--expect-curated-shaders", action="store_true", help="Verify 25 curated license-audited shaders, clean mpv.conf, and LICENSES/shaders/")
    parser.add_argument("--no-mpv", action="store_true", help="Do not require mpv.exe / mpv.com")
    parser.add_argument("--allow-no-cfg", action="store_true", help="Do not require GUARD_CF and validated Load Config metadata")
    parser.add_argument("--allow-no-lto", action="store_true", help="Do not require ThinLTO flags")
    parser.add_argument("--allow-no-vmaf", action="store_true", help="Do not require libvmaf")
    parser.add_argument("--expect-wave3", action="store_true", help="Require Wave 3 BtbN+Gyan parity libraries")
    parser.add_argument("--allow-no-whisper", action="store_true", help="When --expect-wave3 is set, do not require whisper")
    parser.add_argument("--allow-no-librsvg", action="store_true", help="When --expect-wave3 is set, do not require librsvg")
    parser.add_argument("--allow-no-opencolorio", action="store_true", help="When --expect-wave3 is set, do not require opencolorio")
    parser.add_argument("--no-x265-12bit", action="store_true", help="Use 8-bit yuv420p for x265 smoke test")
    parser.add_argument("--allow-opencl", action="store_true", help="Permit direct opencl.dll import")
    parser.add_argument("--smoke", action="store_true", help="Run headless Wine64 smoke tests if Wine is available")
    parser.add_argument("--require-smoke", action="store_true", help="Implies --smoke and fails if Wine is unavailable")
    parser.add_argument("--verify-existing-sums", action="store_true", help="Verify against existing SHA256SUMS.txt instead of writing it")
    parser.add_argument("--no-report", action="store_true", help="Skip writing build-report.json and SHA256SUMS.txt")
    parser.add_argument("--gcc-arch", default="clang-x86-64-v3", help="Architecture label recorded in report")
    parser.add_argument("--ffmpeg-ref", default="master", help="FFmpeg git ref recorded in report")
    parser.add_argument("--ffmpeg-commit", default="", help="Resolved FFmpeg commit recorded in report")
    parser.add_argument("--recipe-commit", default="", help="mpv-winbuild-cmake git commit")
    parser.add_argument("--toolchain-digest", default="", help="Immutable toolchain container digest")
    parser.add_argument("--full-lto-tier", default="off", choices=["off", "0", "1", "2", "3"])
    parser.add_argument("--full-lto-c-pkgs", default="")
    parser.add_argument("--full-lto-rust-pkgs", default="")
    parser.add_argument("--opt-profile", default="")
    args = parser.parse_args()

    raw_target = args.target or args.stage_dir
    if not raw_target:
        parser.error("Either --stage-dir or --target is required.")
    if args.require_smoke:
        args.smoke = True
    if args.toolchain_digest and not re.fullmatch(r"sha256:[0-9a-f]{64}", args.toolchain_digest):
        parser.error("--toolchain-digest must match sha256:<64 lowercase hex characters>")
    if args.ffmpeg_commit and not re.fullmatch(r"[0-9a-f]{40}", args.ffmpeg_commit):
        parser.error("--ffmpeg-commit must be a full 40-character lowercase SHA")

    tmp_ctx = None
    try:
        stage_dir, source_type, tmp_ctx = resolve_stage_dir(raw_target, package=args.package)
        print(f"==> Verifying build at {stage_dir} (source={source_type})")

        required_files: list[str] = []
        if args.package in ("combined", "ffmpeg"):
            required_files.extend(["ffmpeg.exe", "ffprobe.exe", "ffplay.exe"])
        if args.package in ("combined", "mpv") and not args.no_mpv:
            required_files.extend(["mpv.exe", "mpv.com"])
        if not required_files:
            raise ValueError("No executables selected to verify (--package mpv with --no-mpv).")

        required_set = set(required_files)
        stray_pe = sorted(
            str(path.relative_to(stage_dir)).replace("\\", "/")
            for path in stage_dir.rglob("*")
            if path.is_file() and path.suffix.lower() in {".exe", ".dll", ".drv", ".ocx", ".com"}
            and str(path.relative_to(stage_dir)).replace("\\", "/") not in required_set
        )
        if stray_pe:
            raise RuntimeError(f"Unexpected PE executable/library file(s) in stage: {', '.join(stray_pe)}")

        pe_report: dict[str, dict] = {}
        hashes: dict[str, str] = {}
        for name in required_files:
            target = stage_dir / name
            if not target.is_file():
                raise FileNotFoundError(f"Missing required output executable: {target}")
            pe = parse_pe_info(target)
            if pe["Machine"] != 0x8664 or pe["Magic"] != 0x20B:
                raise RuntimeError(f"{name} is not Windows x64 PE32+ (machine=0x{pe['Machine']:x}, magic=0x{pe['Magic']:x})")
            always_required = {"HIGH_ENTROPY_VA", "DYNAMIC_BASE", "NX_COMPAT"}
            missing_mitigations = sorted(always_required - set(pe["SecurityFlags"]))
            if missing_mitigations:
                raise RuntimeError(f"{name} is missing required PE mitigations: {', '.join(missing_mitigations)}")
            if not args.allow_no_cfg:
                if "GUARD_CF" not in pe["SecurityFlags"]:
                    raise RuntimeError(f"{name} is missing GUARD_CF in DllCharacteristics ({pe['DllCharacteristics']}).")
                cfg = pe["CfgMetadata"]
                if not (
                    cfg["Present"] and cfg["Instrumented"] and cfg["FunctionTablePresent"]
                    and int(cfg["GuardCFFunctionCount"]) > 0
                ):
                    raise RuntimeError(f"{name} has GUARD_CF set but no valid instrumented CFG function table: {cfg}")
            import_categories: dict[str, dict[str, list[str]]] = {"Direct": {}, "Delay": {}}
            for table, is_delay in (("Direct", False), ("Delay", True)):
                bad: list[str] = []
                for dll in pe[table]:
                    category = classify_import(dll, allow_opencl=args.allow_opencl, is_delay=is_delay)
                    if category is None:
                        bad.append(dll)
                    else:
                        import_categories[table].setdefault(category, []).append(dll)
                if bad:
                    kind = "delay-load" if is_delay else "direct"
                    raise RuntimeError(f"{name} {kind} imports non-allowed DLL(s): {', '.join(bad)}")
            pe["ImportCategories"] = import_categories
            digest = sha256_file(target)
            hashes[name] = digest
            pe_report[name] = pe
            print(f"  [PE OK]   {name:11s} Flags=[{', '.join(pe['SecurityFlags'])}] Imports={len(pe['Direct']) + len(pe['Delay']):2d} SHA256={digest[:12]}")

        sums_path = stage_dir / "SHA256SUMS.txt"
        if (args.verify_existing_sums or source_type == "zip") and sums_path.is_file():
            checked = 0
            for ln in sums_path.read_text(encoding="utf-8", errors="replace").splitlines():
                m = re.match(r"^\s*([A-Fa-f0-9]{64})\s+\*?(.+?)\s*$", ln)
                if not m:
                    continue
                exp, fname = m.group(1).upper(), Path(m.group(2).strip()).name
                if fname in hashes:
                    if hashes[fname] != exp:
                        raise RuntimeError(f"SHA256SUMS.txt mismatch for {fname}: expected {exp}, got {hashes[fname]}")
                    checked += 1
            print(f"  [HASH OK] Verified {checked} binary hash(es) against SHA256SUMS.txt")
        elif source_type == "dir" and not args.no_report and not args.verify_existing_sums:
            sum_lines = [f"{hashes[n]}  {n}\n" for n in required_files]
            sums_path.write_text("".join(sum_lines), encoding="utf-8", newline="\n")
            print(f"  [HASH OK] Wrote {sums_path.name}")

        config_summary: dict[str, bool] = {}
        if args.config_mak and args.package in ("combined", "ffmpeg"):
            if not args.config_mak.is_file():
                raise FileNotFoundError(f"config.mak not found: {args.config_mak}")
            cm_text = args.config_mak.read_text(encoding="utf-8", errors="replace")
            cfg = parse_config_mak(args.config_mak)

            if args.license == "gpl":
                forbidden_cfg = [
                    "CONFIG_NONFREE", "CONFIG_LIBFDK_AAC",
                    "CONFIG_LIBFDK_XHE_AAC", "CONFIG_LIBMPEGHDEC",
                    "CONFIG_LIBNPP", "CONFIG_DECKLINK",
                ]
                leaked_cfg = [k for k in forbidden_cfg if cfg.get(k) in {"yes", "1"}]
                if leaked_cfg:
                    raise RuntimeError(f"GPL license leak detected in {args.config_mak}: {', '.join(leaked_cfg)}")

            required_cfg = [
                "CONFIG_GPL", "CONFIG_VERSION3",
                "CONFIG_LIBX264", "CONFIG_LIBX265", "CONFIG_LIBSVTAV1", "CONFIG_LIBAOM",
                "CONFIG_LIBDAV1D", "CONFIG_LIBRAV1E", "CONFIG_LIBVVENC", "CONFIG_LIBVVDEC",
                "CONFIG_LIBOAPV", "CONFIG_LIBXEVE", "CONFIG_LIBXEVD", "CONFIG_LIBSVTJPEGXS",
                "CONFIG_LIBKVAZAAR", "CONFIG_LIBOPENH264", "CONFIG_LIBLC3", "CONFIG_LIBOPENJPEG",
                "CONFIG_LIBARIBCAPTION", "CONFIG_LIBARIBB24", "CONFIG_LIBPLACEBO",
                "CONFIG_LIBZIMG", "CONFIG_LIBSOXR", "CONFIG_LIBJXL", "CONFIG_OPENSSL",
                "CONFIG_AVISYNTH", "CONFIG_VAPOURSYNTH", "CONFIG_AMF", "CONFIG_LIBVPL",
                "CONFIG_FFNVCODEC", "CONFIG_NVENC", "CONFIG_NVDEC", "CONFIG_CUDA_LLVM", "CONFIG_VULKAN",
            ]
            if args.license == "nonfree":
                required_cfg.extend([
                    "CONFIG_NONFREE", "CONFIG_LIBFDK_AAC",
                    "CONFIG_LIBFDK_XHE_AAC", "CONFIG_LIBMPEGHDEC",
                ])
            if not args.allow_no_vmaf:
                required_cfg.append("CONFIG_LIBVMAF")
            if args.expect_wave3:
                required_cfg.extend([
                    "CONFIG_GMP", "CONFIG_LIBCURL", "CONFIG_FREI0R", "CONFIG_LADSPA",
                    "CONFIG_OPENCL", "CONFIG_LIBVIDSTAB", "CONFIG_LIBQRENCODE", "CONFIG_LIBQUIRC",
                    "CONFIG_CHROMAPRINT", "CONFIG_LIBRIST", "CONFIG_LIBZMQ", "CONFIG_LIBRABBITMQ",
                    "CONFIG_LIBCACA", "CONFIG_LIBCDIO", "CONFIG_LIBFLITE", "CONFIG_LV2",
                    "CONFIG_CAIRO", "CONFIG_LIBLENSFUN",
                ])
                if not args.allow_no_librsvg:
                    required_cfg.append("CONFIG_LIBRSVG")
                if not args.allow_no_opencolorio:
                    required_cfg.append("CONFIG_LIBOPENCOLORIO")
                if not args.allow_no_whisper:
                    required_cfg.append("CONFIG_WHISPER")

            missing_cfg = []
            for key in required_cfg:
                enabled = cfg.get(key) in {"yes", "1"}
                config_summary[key] = enabled
                if not enabled:
                    missing_cfg.append(key)
            if missing_cfg:
                raise RuntimeError(f"Missing required features in {args.config_mak}: {', '.join(missing_cfg)}")

            if not args.allow_no_lto:
                config_h = args.config_mak.parent.parent / "config.h"
                cfg_h_txt = config_h.read_text(encoding="utf-8", errors="replace") if config_h.is_file() else ""
                has_lto = ("-flto=thin" in cm_text) or ("--enable-lto=thin" in cm_text) or ("--enable-lto=thin" in cfg_h_txt)
                config_summary["THIN_LTO"] = has_lto
                if not has_lto:
                    raise RuntimeError("ThinLTO flags (-flto=thin / --enable-lto=thin) not found in config.mak/config.h.")

            opencl_enabled = cfg.get("CONFIG_OPENCL") in {"yes", "1"}
            config_summary["CONFIG_OPENCL"] = opencl_enabled
            if not args.allow_opencl and not args.expect_wave3 and opencl_enabled:
                raise RuntimeError(f"Found CONFIG_OPENCL enabled in {args.config_mak}. Pass --allow-opencl if intentional.")
            print(f"  [CONF OK] All {len(required_cfg)} config.mak features verified")

        x264_multilib_ok = None
        if args.mingw_prefix:
            x264_hdr = args.mingw_prefix / "include" / "x264_config.h"
            if x264_hdr.is_file():
                htxt = x264_hdr.read_text(encoding="utf-8", errors="replace")
                m_bd = re.search(r"^\s*#define\s+X264_BIT_DEPTH\s+(\d+)\b", htxt, re.M)
                if not m_bd or m_bd.group(1) != "0":
                    found_bd = m_bd.group(1) if m_bd else "missing"
                    raise RuntimeError(f"Expected #define X264_BIT_DEPTH 0 (8+10-bit) in {x264_hdr}, found {found_bd}")
                x264_multilib_ok = True
                print("  [HDR OK]  x264_config.h defines X264_BIT_DEPTH 0 (8+10-bit multilib)")

        if args.license == "gpl" and args.package in ("ffmpeg", "mpv"):
            for req_doc in ("LICENSE.txt", "THIRD_PARTY_LICENSES.md", "revisions.json"):
                doc_p = stage_dir / req_doc
                if not doc_p.is_file() or doc_p.stat().st_size == 0:
                    raise RuntimeError(f"Missing required GPLv3 distribution notice/metadata file: {doc_p}")
            lic_txt = (stage_dir / "LICENSE.txt").read_text(encoding="utf-8", errors="replace")
            first_lines = [ln.strip() for ln in lic_txt.lstrip("\ufeff").splitlines() if ln.strip()][:5]
            has_gpl3 = ("GNU GENERAL PUBLIC LICENSE" in lic_txt) and ("Version 3, 29 June 2007" in lic_txt)
            has_mit = ("Permission is hereby granted, free of charge" in lic_txt) or any(
                ln == "MIT License" for ln in first_lines
            )
            if not has_gpl3 or has_mit:
                raise RuntimeError(
                    f"LICENSE.txt in GPLv3 archive ({stage_dir}) must contain the full GNU GPLv3 text, not MIT or another license."
                )

        shaders_info: dict | None = None
        if args.expect_curated_shaders and args.package in ("combined", "mpv"):
            shaders_info = verify_curated_shaders(stage_dir)

        wine_res = {"Verified": False, "Reason": "not requested"}
        if args.smoke:
            wine_res = run_wine_smoke(stage_dir, args)

        if source_type == "dir" and not args.no_report:
            published = sorted(
                str(p.relative_to(stage_dir)).replace("\\", "/")
                for p in stage_dir.rglob("*")
                if p.is_file() and p.name != "build-report.json"
            ) + ["build-report.json"]
            report = {
                "BuilderFormat": "ffmpeg-builder/2",
                "Target": "win64",
                "Package": args.package,
                "License": args.license,
                "Variant": f"{args.license}-clang",
                "GccArch": args.gcc_arch,
                "FFmpegRef": args.ffmpeg_ref,
                "FFmpegCommit": args.ffmpeg_commit,
                "RecipeCommit": args.recipe_commit,
                "ToolchainDigest": args.toolchain_digest,
                "FullLtoTier": args.full_lto_tier,
                "FullLtoCPackages": [item for item in args.full_lto_c_pkgs.split(",") if item],
                "FullLtoRustPackages": [item for item in args.full_lto_rust_pkgs.split(",") if item],
                "OptimizationProfile": args.opt_profile,
                "HasLibvmaf": (not args.allow_no_vmaf) if args.package in ("combined", "ffmpeg") else None,
                "HasWave3Parity": bool(args.expect_wave3) if args.package in ("combined", "ffmpeg") else None,
                "X264BitDepthMultilib": x264_multilib_ok,
                "CuratedShaders": shaders_info,
                "RuntimeVerified": bool(wine_res.get("Verified")),
                "SHA256": hashes,
                "PE": pe_report,
                "ConfigFlags": config_summary,
                "WineSmoke": wine_res,
                "PublishedFiles": published,
                "BuiltAtUtc": datetime.now(timezone.utc).isoformat(),
            }
            report_path = stage_dir / "build-report.json"
            report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8", newline="\n")
            print(f"  [REPORT]  Wrote {report_path}")

        print("==> VERIFICATION PASSED")
        return 0
    finally:
        if tmp_ctx is not None:
            tmp_ctx.cleanup()


if __name__ == "__main__":
    raise SystemExit(main())

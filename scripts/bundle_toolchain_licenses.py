#!/usr/bin/env python3
"""Collect verbatim upstream licenses/notices for prebuilt LLVM/Clang, MinGW-w64, Rust, cargo-c, and mimalloc."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
from pathlib import Path
import shutil
import sys
import urllib.error
import urllib.request


# (output_filename, required, candidate_glob_patterns, upstream_raw_url, component_label, spdx_expr)
TOOLCHAIN_LICENSE_SPECS: list[tuple[str, bool, list[str], str, str, str]] = [
    (
        "llvm-LICENSE.txt",
        True,
        [
            "src/llvm/llvm/LICENSE.TXT",
            "src/llvm-project/llvm/LICENSE.TXT",
            "src/llvm/LICENSE.TXT",
            "**/llvm/LICENSE.TXT",
        ],
        "https://raw.githubusercontent.com/llvm/llvm-project/main/llvm/LICENSE.TXT",
        "LLVM / Clang / LLD / compiler-rt / libc++ / libunwind",
        "Apache-2.0 WITH LLVM-exception",
    ),
    (
        "mingw-w64-COPYING.txt",
        True,
        [
            "**/COPYING.MinGW-w64.txt",
            "mingw-w64/COPYING.MinGW-w64.txt",
        ],
        "https://raw.githubusercontent.com/mingw-w64/mingw-w64/master/COPYING.MinGW-w64/COPYING.MinGW-w64.txt",
        "MinGW-w64 (top-level copying notice)",
        "ZPL-2.1 AND MIT (and Public Domain)",
    ),
    (
        "mingw-w64-runtime-COPYING.txt",
        True,
        [
            "**/COPYING.MinGW-w64-runtime.txt",
            "mingw-w64/COPYING.MinGW-w64-runtime.txt",
        ],
        "https://raw.githubusercontent.com/mingw-w64/mingw-w64/master/COPYING.MinGW-w64-runtime/COPYING.MinGW-w64-runtime.txt",
        "MinGW-w64 Runtime & winpthreads",
        "ZPL-2.1 AND MIT (and Public Domain)",
    ),
    (
        "mingw-w64-DISCLAIMER.txt",
        True,
        [
            "**/mingw-w64*/DISCLAIMER",
            "mingw-w64/DISCLAIMER",
        ],
        "https://raw.githubusercontent.com/mingw-w64/mingw-w64/master/DISCLAIMER",
        "MinGW-w64 ZPL-2.1 Disclaimer",
        "ZPL-2.1",
    ),
    (
        "mingw-w64-DISCLAIMER.PD.txt",
        True,
        [
            "**/mingw-w64*/DISCLAIMER.PD",
            "mingw-w64/DISCLAIMER.PD",
        ],
        "https://raw.githubusercontent.com/mingw-w64/mingw-w64/master/DISCLAIMER.PD",
        "MinGW-w64 Public Domain Disclaimer",
        "Public Domain",
    ),
    (
        "rust-COPYRIGHT.txt",
        True,
        [
            "rustup/.rustup/toolchains/*/share/doc/rust/COPYRIGHT",
            "rust/COPYRIGHT",
            "**/share/doc/rust/COPYRIGHT",
        ],
        "https://raw.githubusercontent.com/rust-lang/rust/master/COPYRIGHT",
        "Rust Compiler & Standard Library (COPYRIGHT)",
        "MIT OR Apache-2.0",
    ),
    (
        "rust-LICENSE-APACHE.txt",
        True,
        [
            "rustup/.rustup/toolchains/*/share/doc/rust/LICENSE-APACHE",
            "rust/LICENSE-APACHE",
            "**/share/doc/rust/LICENSE-APACHE",
        ],
        "https://raw.githubusercontent.com/rust-lang/rust/master/LICENSE-APACHE",
        "Rust / Cargo (Apache-2.0 License)",
        "Apache-2.0",
    ),
    (
        "rust-LICENSE-MIT.txt",
        True,
        [
            "rustup/.rustup/toolchains/*/share/doc/rust/LICENSE-MIT",
            "rust/LICENSE-MIT",
            "**/share/doc/rust/LICENSE-MIT",
        ],
        "https://raw.githubusercontent.com/rust-lang/rust/master/LICENSE-MIT",
        "Rust / Cargo (MIT License)",
        "MIT",
    ),
    (
        "cargo-LICENSE-THIRD-PARTY.txt",
        False,
        [
            "rustup/.rustup/toolchains/*/share/doc/cargo/LICENSE-THIRD-PARTY",
            "**/share/doc/cargo/LICENSE-THIRD-PARTY",
        ],
        "",
        "Cargo Bundled Crates (Third-Party Notices)",
        "Various permissive open-source licenses",
    ),
    (
        "cargo-c-LICENSE.txt",
        True,
        [
            "cargo-c/LICENSE",
            "**/cargo-c*/LICENSE",
        ],
        "https://raw.githubusercontent.com/lu-zero/cargo-c/master/LICENSE",
        "cargo-c (C-ABI Cargo integration)",
        "MIT",
    ),
    (
        "mimalloc-LICENSE.txt",
        True,
        [
            "mimalloc/LICENSE",
            "**/mimalloc*/LICENSE",
        ],
        "https://raw.githubusercontent.com/microsoft/mimalloc/main/LICENSE",
        "Microsoft mimalloc allocator",
        "MIT",
    ),
    (
        "cppwinrt-LICENSE.txt",
        False,
        [
            "src/cppwinrt/LICENSE",
            "**/cppwinrt*/LICENSE",
        ],
        "https://raw.githubusercontent.com/microsoft/cppwinrt/master/LICENSE",
        "Microsoft C++/WinRT projection tool & headers",
        "MIT",
    ),
    (
        "windows-rs-LICENSE-APACHE.txt",
        False,
        [
            "src/windows-rs/license-apache-2.0",
            "**/windows-rs*/license-apache-2.0",
        ],
        "https://raw.githubusercontent.com/microsoft/windows-rs/master/license-apache-2.0",
        "Microsoft windows-rs Windows.winmd metadata",
        "Apache-2.0",
    ),
]


def write_utf8_lf(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    norm = text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    if not norm.endswith("\n"):
        norm += "\n"
    path.write_text(norm, encoding="utf-8", newline="\n")


def find_local_file(roots: list[Path], patterns: list[str]) -> Path | None:
    for root in roots:
        if not root or not root.is_dir():
            continue
        for pat in patterns:
            try:
                for match in sorted(root.glob(pat)):
                    if match.is_file() and match.stat().st_size > 0:
                        return match
            except OSError:
                continue
    return None


def fetch_text(url: str, timeout: int = 30) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": "bundle-toolchain-licenses/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="replace")


def collect_toolchain_licenses(
    toolchain_dir: Path,
    work_dir: Path | None,
    fetch_upstream: bool,
    embed_into_subdirs: bool,
    strict: bool,
) -> int:
    toolchain_dir = toolchain_dir.resolve()
    lic_dir = toolchain_dir / "LICENSES"
    lic_dir.mkdir(parents=True, exist_ok=True)

    search_roots = [toolchain_dir]
    if work_dir is not None and work_dir.is_dir():
        search_roots.append(work_dir.resolve())

    present: dict[str, str] = {}
    missing_required: list[str] = []

    for fname, required, patterns, url, _comp, _spdx in TOOLCHAIN_LICENSE_SPECS:
        dest = lic_dir / fname
        src_path = find_local_file(search_roots, patterns)
        if src_path is not None:
            write_utf8_lf(dest, src_path.read_text(encoding="utf-8", errors="replace"))
            present[fname] = f"local:{src_path}"
            continue

        if dest.is_file() and dest.stat().st_size > 0:
            present[fname] = "existing"
            continue

        if fetch_upstream and url:
            try:
                txt = fetch_text(url)
                if txt.strip():
                    write_utf8_lf(dest, txt)
                    present[fname] = f"fetched:{url}"
                    continue
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                print(f"WARN: Failed to fetch {fname} from {url}: {exc}", file=sys.stderr)

        if required:
            missing_required.append(fname)

    if strict and missing_required:
        print(
            f"ERROR: Missing required upstream toolchain license file(s): {', '.join(missing_required)}",
            file=sys.stderr,
        )
        return 1

    utc_now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    md_lines = [
        "# Prebuilt Toolchain Upstream Licenses, Notices & Exceptions",
        "",
        f"- **Generated (UTC):** `{utc_now}`",
        "- **Non-Relicensing Notice:** The separately distributed **LLVM/Clang**, **LLD**, **compiler-rt**, **libc++**, **libunwind**, **MinGW-w64**, **Rust**, **Cargo**, **cargo-c**, and **mimalloc** components in these toolchain archives/containers are governed solely by their respective upstream open-source licenses. **These components are NOT relicensed under GNU GPL-3.0 or this repository's MIT license merely by being built or distributed by this project.**",
        "",
        "## Included Upstream Components & License Files",
        "",
        "| Component | SPDX License | Bundled License / Notice File |",
        "|---|---|---|",
    ]
    for fname, _req, _pats, url, comp, spdx in TOOLCHAIN_LICENSE_SPECS:
        if fname in present:
            file_cell = f"[`{fname}`](./{fname})"
        elif url:
            file_cell = f"(not bundled; upstream: {url})"
        else:
            file_cell = "-"
        md_lines.append(f"| {comp} | `{spdx}` | {file_cell} |")

    md_lines.extend([
        "",
        "## Apache-2.0 NOTICE & LLVM Exception Preservation",
        "",
        "- LLVM / Clang / LLD / compiler-rt / libc++ / libunwind are licensed under **Apache-2.0 WITH LLVM-exception** (`llvm-LICENSE.txt`).",
        "- Rust and Cargo are dual-licensed under **MIT OR Apache-2.0** (`rust-COPYRIGHT.txt`, `rust-LICENSE-APACHE.txt`, `rust-LICENSE-MIT.txt`); third-party crate attributions inside the installed Cargo doc tree are preserved in `cargo-LICENSE-THIRD-PARTY.txt` when present.",
        "- MinGW-w64 headers, runtime (`winpthreads`, CRT startup objects) and disclaimers are governed by **ZPL-2.1**, **MIT**, and **Public Domain** terms (`mingw-w64-COPYING.txt`, `mingw-w64-runtime-COPYING.txt`, `mingw-w64-DISCLAIMER.txt`, `mingw-w64-DISCLAIMER.PD.txt`), which also govern static runtime objects linked into cross-compiled Windows binaries.",
        "",
        "## Patent Notice & No Warranty",
        "",
        "- No patent licenses beyond the explicit grants stated in the respective upstream licenses (e.g., Apache-2.0 Section 3) are granted or implied by this project.",
        "- All toolchain binaries and libraries are provided AS IS, without additional warranties or patent assurances.",
    ])

    write_utf8_lf(lic_dir / "TOOLCHAIN_LICENSES.md", "\n".join(md_lines) + "\n")
    print(f"[toolchain-licenses] Bundled {len(present)} license/notice file(s) and TOOLCHAIN_LICENSES.md into {lic_dir}")

    if embed_into_subdirs:
        embedded_dirs: list[str] = []
        for entry in sorted(toolchain_dir.iterdir()):
            if not entry.is_dir():
                continue
            if entry.name.startswith("clang_root_") or entry.name in ("sysroot-x86-64-v3", "sysroot-x86-64", "rustup"):
                dst = entry / "LICENSES-toolchain"
                if dst.exists():
                    shutil.rmtree(dst)
                shutil.copytree(lic_dir, dst)
                embedded_dirs.append(entry.name)
        print(f"[toolchain-licenses] Embedded LICENSES-toolchain/ into: {', '.join(embedded_dirs) or '(none)'}")

    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Bundle upstream license and NOTICE files for prebuilt toolchain packages.")
    parser.add_argument("--toolchain-dir", required=True, type=Path, help="Toolchain root containing clang_root_*, sysroot-*, rustup/")
    parser.add_argument("--work-dir", default=None, type=Path, help="Optional toolchain build work directory containing local upstream clones")
    parser.add_argument("--fetch-upstream", action="store_true", help="Fetch missing upstream license texts over HTTPS")
    parser.add_argument("--embed-into-subdirs", action="store_true", help="Copy LICENSES/ into LICENSES-toolchain/ inside clang_root_*, sysroot-*, and rustup/")
    parser.add_argument("--strict", action="store_true", help="Exit non-zero if any required license/notice file could not be collected")
    args = parser.parse_args()

    if not args.toolchain_dir.is_dir():
        print(f"ERROR: Toolchain directory does not exist: {args.toolchain_dir}", file=sys.stderr)
        return 1

    return collect_toolchain_licenses(
        toolchain_dir=args.toolchain_dir,
        work_dir=args.work_dir,
        fetch_upstream=args.fetch_upstream,
        embed_into_subdirs=args.embed_into_subdirs,
        strict=args.strict,
    )


if __name__ == "__main__":
    raise SystemExit(main())

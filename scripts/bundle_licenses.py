#!/usr/bin/env python3
"""Bundle GPLv3 LICENSE, upstream revisions snapshot, and THIRD_PARTY_LICENSES.md for CI stages."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import shutil
import sys


CORE_NOTES_BY_PACKAGE: dict[str, list[tuple[str, str, str]]] = {
    "toolchain": [
        ("LLVM / Clang / LLD / compiler-rt / libc++ / libunwind", "Apache-2.0 WITH LLVM-exception", "https://github.com/llvm/llvm-project"),
        ("MinGW-w64 runtime & winpthreads", "ZPL-2.1 / MIT / Public Domain", "https://www.mingw-w64.org/"),
        ("mpv-winbuild-cmake build orchestration", "ISC / MIT", "https://github.com/shinchiro/mpv-winbuild-cmake"),
    ],
    "ffmpeg": [
        ("FFmpeg (ffmpeg.exe, ffprobe.exe, ffplay.exe)", "GPL-3.0-or-later", "https://git.ffmpeg.org/ffmpeg.git"),
    ],
    "mpv": [
        ("mpv media player (mpv.exe, mpv.com)", "GPL-3.0-or-later (linked with GPLv3 libraries)", "https://github.com/mpv-player/mpv"),
        ("Bundled 25 curated GLSL shaders", "MIT / BSD-2-Clause / LGPL-3.0 / GPL-3.0 (see LICENSES/shaders/)", "LICENSES/shaders/SHADER_LICENSES_MANIFEST.md"),
    ],
}


def write_utf8_lf(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    norm = text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    if not norm.endswith("\n"):
        norm += "\n"
    path.write_text(norm, encoding="utf-8", newline="\n")


def main() -> int:
    parser = argparse.ArgumentParser(description="Bundle license documentation and corresponding-source manifest into staging dir.")
    parser.add_argument("--repo-license", required=True, type=Path, help="Path to GPLv3 LICENSE file")
    parser.add_argument("--revisions", required=True, type=Path, help="Path to revisions.json")
    parser.add_argument("--out-dir", required=True, type=Path, help="Destination staging directory")
    parser.add_argument("--package", required=True, choices=["ffmpeg", "mpv"], help="Target archive type")
    parser.add_argument("--license", default="gpl", choices=["gpl", "nonfree"], help="Build license variant")
    parser.add_argument("--repo-url", default="https://github.com/tsai82118/ffmpeg-mpv-clang23-build", help="Builder repository URL")
    parser.add_argument("--repo-sha", default="unknown", help="Builder git commit SHA")
    args = parser.parse_args()

    if not args.repo_license.is_file():
        print(f"ERROR: License file not found: {args.repo_license}", file=sys.stderr)
        return 1
    if not args.revisions.is_file():
        print(f"ERROR: Revisions file not found: {args.revisions}", file=sys.stderr)
        return 1

    args.out_dir.mkdir(parents=True, exist_ok=True)
    license_text = args.repo_license.read_text(encoding="utf-8", errors="replace")
    write_utf8_lf(args.out_dir / "LICENSE.txt", license_text)

    rev_dst = args.out_dir / "revisions.json"
    if args.revisions.resolve() != rev_dst.resolve():
        shutil.copy2(args.revisions, rev_dst)

    rev_data = json.loads(args.revisions.read_text(encoding="utf-8"))
    revisions: dict[str, str] = rev_data.get("revisions", {})
    repo_urls: dict[str, str] = rev_data.get("repo_urls", {})
    clang_ver = rev_data.get("clang_version", "unknown")
    saved_utc = rev_data.get("saved_utc", datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))

    license_label = "GPLv3 (`--enable-gpl --enable-version3`, redistributable)" if args.license == "gpl" else "Non-free (personal build only, unredistributable)"
    lines: list[str] = [
        f"# Third-Party Licenses & Corresponding Source Notice ({args.package})",
        "",
        f"- **License Scope:** {license_label}",
        f"- **Full License Text:** See [`LICENSE.txt`](./LICENSE.txt) (GNU General Public License v3.0)",
        f"- **Snapshot Timestamp (UTC):** `{saved_utc}` | **Compiler:** LLVM/Clang `{clang_ver}`",
        "",
        "## GNU GPLv3 Section 6 Corresponding Source Notice",
        "",
        "This binary distribution contains copyrighted free software licensed under the GNU General Public License (GPLv3) alongside compatible open-source libraries (MIT, BSD, ISC, Apache-2.0, Zlib, LGPL-2.1/3.0, GPL-2.0+/3.0).",
        "",
        f"- **Exact Build Scripts & Recipes:** {args.repo_url} (commit `{args.repo_sha}`)",
        "- **Upstream Dependency Commits:** Recorded verbatim in [`revisions.json`](./revisions.json) included in this archive so the exact corresponding source revisions can be reproduced without ambiguity.",
        "",
    ]
    if args.license == "gpl":
        lines.extend([
            "> Non-free codecs (`libfdk-aac`, `libfdk-xhe-aac`, `libmpeghdec`) are intentionally omitted from this public GPLv3 release.",
            "",
        ])

    lines.extend([
        "## Runtime, Toolchain & Core Component Licenses",
        "",
        "| Component | License | Reference |",
        "|---|---|---|",
    ])
    for comp, lic, ref in CORE_NOTES_BY_PACKAGE["toolchain"] + CORE_NOTES_BY_PACKAGE[args.package]:
        lines.append(f"| {comp} | `{lic}` | {ref} |")

    if args.package == "mpv":
        lines.extend([
            "",
            "## Bundled GLSL Shaders & Notices",
            "",
            "- Strictly limited to 25 curated upstream shaders verified under MIT, BSD-2-Clause, LGPL-3.0, or GPL-3.0.",
            "- Complete per-file license table and verbatim upstream license texts are stored in [`LICENSES/shaders/SHADER_LICENSES_MANIFEST.md`](./LICENSES/shaders/SHADER_LICENSES_MANIFEST.md).",
            "- Unlicensed/ambiguous third-party collections (`hooke007/mpv_PlayKit`, `scripts/input_plus.lua`) are excluded from this distribution archive.",
        ])

    lines.extend([
        "",
        "## Bundled Upstream Repositories (`revisions.json`)",
        "",
        f"Total tracked repositories/recipes: **{len(revisions)}**",
        "",
        "| Package / Recipe | Git Commit SHA | Upstream Repository URL |",
        "|---|---|---|",
    ])
    for name in sorted(revisions.keys()):
        sha = revisions[name]
        url = repo_urls.get(name, "-")
        lines.append(f"| `{name}` | `{sha}` | {url} |")

    write_utf8_lf(args.out_dir / "THIRD_PARTY_LICENSES.md", "\n".join(lines) + "\n")
    print(f"[licenses] Bundled LICENSE.txt, revisions.json, and THIRD_PARTY_LICENSES.md into {args.out_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

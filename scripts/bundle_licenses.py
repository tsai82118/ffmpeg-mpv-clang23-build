#!/usr/bin/env python3
"""Bundle GPLv3 LICENSE.txt, upstream revisions snapshot, and THIRD_PARTY_LICENSES.md for CI stages."""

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
        ("MinGW-w64 runtime & winpthreads", "ZPL-2.1 AND MIT (and Public Domain)", "https://www.mingw-w64.org/"),
        ("Rust / Cargo", "MIT OR Apache-2.0", "https://github.com/rust-lang/rust"),
        ("mpv-winbuild-cmake build recipes (cloned dynamically at build time)", "Upstream repo (no top-level LICENSE)", "https://github.com/shinchiro/mpv-winbuild-cmake"),
    ],
    "ffmpeg": [
        ("FFmpeg (ffmpeg.exe, ffprobe.exe, ffplay.exe)", "GPL-3.0-or-later (effective combined binary license)", "https://git.ffmpeg.org/ffmpeg.git"),
        ("V-Nova LCEVCdec (lcevc_dec)", "BSD-3-Clause-Clear (with V-Nova Additional Terms; no patent license)", "https://github.com/v-novaltd/LCEVCdec"),
        ("Fraunhofer VVenC / VVdeC (libvvenc, libvvdec)", "BSD-3-Clause-Clear (no patent license)", "https://github.com/fraunhoferhhi/vvenc"),
    ],
    "mpv": [
        ("mpv media player (mpv.exe, mpv.com)", "GPL-3.0-or-later (effective combined binary license)", "https://github.com/mpv-player/mpv"),
        ("Bundled 25 curated GLSL shaders (GPLv3 §5 Aggregate)", "MIT / BSD-2-Clause / LGPL-3.0-or-later (retain upstream licenses; see LICENSES/shaders/)", "LICENSES/shaders/SHADER_LICENSES_MANIFEST.md"),
    ],
}


def write_utf8_lf(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    norm = text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    if not norm.endswith("\n"):
        norm += "\n"
    path.write_text(norm, encoding="utf-8", newline="\n")


def copy_third_party_notices(src_dir: Path | None, out_dir: Path) -> list[str]:
    """Copy verbatim upstream license/notice files for special-terms packages when source checkouts exist."""
    if src_dir is None or not src_dir.is_dir():
        return []
    targets = [
        (("lcevcdec", "lcevc_dec", "LCEVCdec"), "LICENSE.md", "lcevcdec-LICENSE.md"),
        (("lcevcdec", "lcevc_dec", "LCEVCdec"), "COPYING", "lcevcdec-COPYING.txt"),
        (("vvenc",), "LICENSE.txt", "vvenc-LICENSE.txt"),
        (("vvdec",), "LICENSE.txt", "vvdec-LICENSE.txt"),
    ]
    copied: list[str] = []
    dest_dir = out_dir / "LICENSES" / "third-party"
    for dir_names, src_rel, dst_name in targets:
        for dname in dir_names:
            cand = src_dir / dname / src_rel
            if cand.is_file():
                write_utf8_lf(dest_dir / dst_name, cand.read_text(encoding="utf-8", errors="replace"))
                copied.append(dst_name)
                break
    return copied


def main() -> int:
    parser = argparse.ArgumentParser(description="Bundle license documentation and corresponding-source manifest into staging dir.")
    parser.add_argument("--repo-license", required=True, type=Path, help="Path to binary archive GPLv3 license file (e.g., licenses/GPL-3.0.txt)")
    parser.add_argument("--revisions", required=True, type=Path, help="Path to revisions.json")
    parser.add_argument("--out-dir", required=True, type=Path, help="Destination staging directory")
    parser.add_argument("--package", required=True, choices=["ffmpeg", "mpv"], help="Target archive type")
    parser.add_argument("--license", default="gpl", choices=["gpl", "nonfree"], help="Build license variant")
    parser.add_argument("--repo-url", default="https://github.com/tsai82118/ffmpeg-mpv-clang23-build", help="Builder repository URL")
    parser.add_argument("--repo-sha", default="unknown", help="Builder git commit SHA")
    parser.add_argument("--src-dir", default=None, type=Path, help="Optional upstream source checkout root for copying third-party LICENSE/COPYING notices")
    args = parser.parse_args()

    if not args.repo_license.is_file():
        print(f"ERROR: License file not found: {args.repo_license}", file=sys.stderr)
        return 1
    if not args.revisions.is_file():
        print(f"ERROR: Revisions file not found: {args.revisions}", file=sys.stderr)
        return 1

    args.out_dir.mkdir(parents=True, exist_ok=True)
    license_text = args.repo_license.read_text(encoding="utf-8", errors="replace")
    if args.license == "gpl":
        first_lines = [ln.strip() for ln in license_text.lstrip("\ufeff").splitlines()[:5]]
        has_gpl3 = ("GNU GENERAL PUBLIC LICENSE" in license_text) and ("Version 3, 29 June 2007" in license_text)
        has_mit = ("Permission is hereby granted, free of charge" in license_text) or any(
            ln.startswith("MIT License") for ln in first_lines
        )
        if not has_gpl3 or has_mit:
            print(
                f"ERROR: --repo-license for --license gpl must be the full GNU GPLv3 text "
                f"(pass licenses/GPL-3.0.txt, not the repository root MIT LICENSE): {args.repo_license}",
                file=sys.stderr,
            )
            return 1
    write_utf8_lf(args.out_dir / "LICENSE.txt", license_text)

    copied_third_party = copy_third_party_notices(args.src_dir, args.out_dir)

    rev_dst = args.out_dir / "revisions.json"
    if args.revisions.resolve() != rev_dst.resolve():
        shutil.copy2(args.revisions, rev_dst)

    rev_data = json.loads(args.revisions.read_text(encoding="utf-8"))
    revisions: dict[str, str] = rev_data.get("revisions", {})
    repo_urls: dict[str, str] = rev_data.get("repo_urls", {})
    clang_ver = rev_data.get("clang_version", "unknown")
    saved_utc = rev_data.get("saved_utc", datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))

    repo_base = args.repo_url.rstrip("/")
    commit_link = (
        f"[`{args.repo_sha}`]({repo_base}/tree/{args.repo_sha})"
        if args.repo_sha and args.repo_sha != "unknown"
        else f"`{args.repo_sha}`"
    )
    license_label = (
        "GNU `GPL-3.0-or-later` (`--enable-gpl --enable-version3`, redistributable; effective combined binary license subject to linked libraries)"
        if args.license == "gpl"
        else "Non-free (personal build only, unredistributable)"
    )
    build_metadata_lines = []
    for key, label in (
        ("ffmpeg_ref", "FFmpeg Ref"),
        ("ffmpeg_commit", "FFmpeg Commit"),
        ("recipe_commit", "mpv-winbuild-cmake Recipe Commit"),
        ("toolchain_digest", "Toolchain Image Digest"),
    ):
        value = rev_data.get(key)
        if value:
            build_metadata_lines.append(f"- **{label}:** `{value}`")
    lines: list[str] = [
        f"# Third-Party Licenses, Corresponding Source & Patent Notice ({args.package})",
        "",
        f"- **Binary Distribution License:** {license_label}",
        f"- **Project Build Scripts License:** `MIT` ([{repo_base}]({repo_base})) (third-party patch `overlays/patches/v9-libvvdec.patch` retains upstream `LGPL-2.1-or-later`)",
        f"- **Full License Text:** See [`LICENSE.txt`](./LICENSE.txt) (GNU General Public License v3.0)",
        f"- **Snapshot Timestamp (UTC):** `{saved_utc}` | **Compiler:** LLVM/Clang `{clang_ver}`",
        *build_metadata_lines,
        "",
        "> **Actual Binary License & Dependency Audit Note:** The effective license of any compiled executable depends on the exact libraries compiled in, static/dynamic linkage mode, and exact versions recorded in [`revisions.json`](./revisions.json), `build-report.json`, and `ffmpeg -buildconf`. Summary lists do not substitute for full dependency verification.",
        "",
        "## GNU GPLv3 Section 6(d) Corresponding Source Notice",
        "",
        "This binary distribution contains copyrighted free software intended to be licensed under **GNU GPL-3.0-or-later** alongside compatible open-source libraries (MIT, BSD-2-Clause, BSD-3-Clause, BSD-3-Clause-Clear, ISC, Apache-2.0, Zlib, LGPL-2.1/3.0-or-later, GPL-2.0-or-later/3.0-or-later).",
        "",
        f"- **Exact Builder Repository, Patches (`overlays/`) & Scripts:** {repo_base} (commit {commit_link})",
        "- **Upstream Dependency Revisions:** Recorded verbatim in [`revisions.json`](./revisions.json) bundled in this archive so all upstream sources and patches can be reproduced cleanly.",
        f"- **Source Availability Safeguard (GPLv3 §6(d)):** Corresponding source references remain maintained for as long as the corresponding binaries remain available (automated dated releases are pruned beyond the newest 14). If any third-party upstream commit link becomes unavailable (due to force-push, rename, or removal), open an issue at {repo_base}/issues to request the corresponding source snapshot for that release.",
        "",
    ]
    if args.license == "gpl":
        lines.extend([
            "> Non-free components (`libfdk-aac`, `libfdk-xhe-aac`, `libmpeghdec`, `libnpp`, `decklink`, `libndi-newtek`) are intentionally excluded from this public GPLv3 release.",
            "",
        ])

    lines.extend([
        "## Runtime, Toolchain & Core Component Licenses",
        "",
        "| Component | License | Reference |",
        "|---|---|---|",
    ])
    rows = (
        [
            ("Project build scripts, CI workflows, Docker & overlays", "MIT", repo_base),
            ("Third-party FFmpeg libvvdec patch (overlays/patches/v9-libvvdec.patch)", "LGPL-2.1-or-later", f"{repo_base}/blob/main/overlays/patches/v9-libvvdec.patch"),
        ]
        + CORE_NOTES_BY_PACKAGE["toolchain"]
        + CORE_NOTES_BY_PACKAGE[args.package]
    )
    for comp, lic, ref in rows:
        lines.append(f"| {comp} | `{lic}` | {ref} |")

    lines.extend([
        "",
        "## Special Third-Party Terms: V-Nova `lcevc_dec` & Fraunhofer `libvvenc`/`libvvdec` (`BSD-3-Clause-Clear`)",
        "",
        "- **V-Nova LCEVCdec (`lcevc_dec`, BSD-3-Clause-Clear):** Copyright (c) V-Nova International Limited 2014-2026. All rights reserved. Per V-Nova's upstream `COPYING` / `LICENSE.md` terms, **LCEVCdec is a stand-alone project and is NOT A CONTRIBUTION to any other project. When incorporated into another project, the terms of the BSD-3-Clause-Clear license and its additional licensing information must be maintained, and the software does not and must not adopt the license of the incorporating project. Any onward distribution remains subject to the exclusion of patent licenses provision (`NO EXPRESS OR IMPLIED LICENSES TO ANY PARTY'S PATENT RIGHTS ARE GRANTED`; patent enquiries: `legal@v-nova.com`).**",
        "- **Fraunhofer VVenC / VVdeC (`libvvenc`, `libvvdec`, BSD-3-Clause-Clear):** Copyright (c) Fraunhofer-Gesellschaft & Authors. Copyright-compatible with GPLv3 binaries, while explicitly granting **no express or implied patent licenses**.",
    ])
    if copied_third_party:
        listed = ", ".join(f"[`{fname}`](./LICENSES/third-party/{fname})" for fname in copied_third_party)
        lines.append(f"- **Bundled Verbatim Upstream Notices (`LICENSES/third-party/`):** {listed}")

    lines.extend([
        "",
        "## Patent Notice & No Warranty",
        "",
        "- **No Patent License:** This distribution is provided solely under the respective open-source copyright licenses of its components. **No patent license is granted or implied** for any third-party technologies or standards, including **H.264/AVC**, **H.265/HEVC**, **H.266/VVC**, and **MPEG-5 LCEVC**. Users are independently responsible for evaluating and obtaining any patent licenses required for their intended use, distribution, or commercial deployment in applicable jurisdictions.",
        "- **No Warranty:** All software is provided strictly AS IS under its respective upstream licenses and warranty disclaimers, without any additional warranties or patent assurances.",
    ])

    if args.package == "mpv":
        lines.extend([
            "",
            "## Bundled GLSL Shaders & Aggregate Notices",
            "",
            "- Strictly limited to 25 curated upstream shaders verified under `MIT`, `BSD-2-Clause`, or `LGPL-3.0-or-later`.",
            "- Distributed as separate runtime-loaded text resources (an aggregate under GNU GPLv3 Section 5), NOT statically linked into `mpv.exe`, and NOT relicensed under GPL-3.0.",
            "- Complete per-file SPDX table and verbatim upstream license texts are stored in [`LICENSES/shaders/SHADER_LICENSES_MANIFEST.md`](./LICENSES/shaders/SHADER_LICENSES_MANIFEST.md).",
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

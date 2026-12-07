#!/usr/bin/env python3
"""Check upstream git revisions for mpv-winbuild-cmake, FFmpeg, mpv, and all 132 packages."""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path


def git_out(args: list[str], timeout: int = 25) -> str:
    r = subprocess.run(["git", *args], capture_output=True, text=True, timeout=timeout)
    return r.stdout.strip() if r.returncode == 0 else ""


def parse_packages(pkg_dir: Path) -> dict[str, tuple[str, str]]:
    """Return {pkg_name: (git_url, git_tag_or_HEAD)} from packages/*.cmake."""
    pkgs: dict[str, tuple[str, str]] = {}
    for cm in sorted(pkg_dir.glob("*.cmake")):
        txt = cm.read_text(encoding="utf-8", errors="ignore")
        for m in re.finditer(r"ExternalProject_Add\(\s*([^\s\)]+)([\s\S]*?)\n\)", txt):
            name, body = m.group(1), m.group(2)
            url_m = re.search(r"^\s*GIT_REPOSITORY\s+(\S+)", body, re.M)
            if not url_m:
                continue
            url = url_m.group(1)
            if "${" in url:
                continue
            tag_m = re.search(r"^\s*GIT_TAG\s+(\S+)", body, re.M)
            ref = tag_m.group(1) if (tag_m and "${" not in tag_m.group(1)) else "HEAD"
            pkgs[name] = (url, ref)
    return pkgs


def query_remote(name: str, url: str, ref: str) -> tuple[str, str, str]:
    if re.fullmatch(r"[0-9a-fA-F]{7,40}", ref):
        return name, ref[:12], ref[:12].lower()

    if ref == "HEAD":
        out = git_out(["ls-remote", url, "HEAD"])
    else:
        out = git_out([
            "ls-remote", url,
            f"refs/heads/{ref}",
            f"refs/tags/{ref}^{{}}",
            f"refs/tags/{ref}",
        ])
        if not out:
            out = git_out(["ls-remote", url, ref])
        if not out:
            out = git_out(["ls-remote", url, "HEAD"])

    if not out:
        return name, ref, "UNREACHABLE"

    lines = [ln for ln in out.splitlines() if "\t" in ln]
    deref = [ln for ln in lines if ln.endswith("^{}")]
    chosen = deref[0] if deref else lines[0]
    sha = chosen.split()[0][:12]
    return name, ref, sha


def detect_clang_version(repo_dir: Path) -> str:
    llvm_cm = repo_dir / "toolchain" / "llvm" / "llvm.cmake"
    if llvm_cm.is_file():
        m = re.search(r'set\(clang_version\s+"([^"]+)"\)', llvm_cm.read_text(encoding="utf-8"))
        if m:
            return m.group(1)
    return "unknown"


def query_all_upstream(repo_dir: Path) -> tuple[list[tuple[str, str, str]], dict[str, str]]:
    pkgs = parse_packages(repo_dir / "packages")
    repo_urls: dict[str, str] = {
        "mpv-winbuild-cmake": "https://github.com/shinchiro/mpv-winbuild-cmake.git"
    }
    items = [("mpv-winbuild-cmake", repo_urls["mpv-winbuild-cmake"], "master")]
    for k, v in pkgs.items():
        repo_urls[k] = v[0]
        items.append((k, v[0], v[1]))

    results: list[tuple[str, str, str]] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=16) as ex:
        futs = [ex.submit(query_remote, n, u, r) for n, u, r in items]
        for f in concurrent.futures.as_completed(futs):
            results.append(f.result())
    results.sort(key=lambda x: x[0])
    return results, repo_urls


def save_snapshot(
    repo_dir: Path,
    src_dir: Path,
    out_json: Path,
    repo_sha: str = "",
    repo_url: str = "",
) -> None:
    results, repo_urls = query_all_upstream(repo_dir)
    revs: dict[str, str] = {}
    for name, _ref, sha in results:
        if sha != "UNREACHABLE":
            revs[name] = sha
    local_recipe = git_out(["-C", str(repo_dir), "rev-parse", "--short=12", "HEAD"])
    if local_recipe:
        revs["mpv-winbuild-cmake"] = local_recipe

    clang_ver = detect_clang_version(repo_dir)
    payload: dict[str, object] = {
        "saved_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "clang_version": clang_ver,
        "revisions": revs,
        "repo_urls": {k: repo_urls[k] for k in sorted(revs) if k in repo_urls},
    }
    if repo_sha:
        payload["repo_sha"] = repo_sha
    if repo_url:
        payload["repo_url"] = repo_url
        if repo_sha and repo_sha != "unknown":
            payload["repo_commit_url"] = f"{repo_url.rstrip('/')}/tree/{repo_sha}"
    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    print(f"[snapshot] Saved {len(revs)} upstream git revisions (clang {clang_ver}) to {out_json}")


def ci_check(repo_dir: Path, prev_json: Path, repo_sha: str, json_out: Path) -> None:
    cur_clang = detect_clang_version(repo_dir)
    results, _repo_urls = query_all_upstream(repo_dir)
    reachable_revs = {name: sha for name, _ref, sha in results if sha != "UNREACHABLE"}
    unreachable = sorted(name for name, _ref, sha in results if sha == "UNREACHABLE")

    prev_data: dict = {}
    prev_ok = False
    if prev_json.is_file():
        try:
            prev_data = json.loads(prev_json.read_text(encoding="utf-8"))
            prev_ok = isinstance(prev_data.get("revisions"), dict)
        except Exception:
            prev_ok = False

    prev_revs: dict[str, str] = prev_data.get("revisions", {}) if prev_ok else {}
    prev_repo_sha = str(prev_data.get("repo_sha") or "") if prev_ok else ""
    prev_clang = str(prev_data.get("clang_version") or "") if prev_ok else ""

    changed_packages: list[str] = []
    added_packages: list[str] = []
    if prev_ok:
        for name, sha in sorted(reachable_revs.items()):
            if name not in prev_revs:
                added_packages.append(name)
            elif prev_revs[name] != sha:
                changed_packages.append(name)

    reasons: list[str] = []
    if not prev_ok:
        reasons.append("no previous revisions.json")
    else:
        if repo_sha and prev_repo_sha != repo_sha:
            reasons.append(f"builder repo SHA changed ({prev_repo_sha[:12] or 'none'} -> {repo_sha[:12]})")
        if prev_clang and prev_clang != cur_clang:
            reasons.append(f"LLVM/Clang version changed ({prev_clang} -> {cur_clang})")
        if changed_packages:
            reasons.append(f"{len(changed_packages)} updated package(s)")
        if added_packages:
            reasons.append(f"{len(added_packages)} added package(s)")

    should_build = len(reasons) > 0
    reason = "; ".join(reasons) if reasons else "no upstream or builder changes"
    out_payload = {
        "should_build": should_build,
        "reason": reason,
        "changed_count": len(changed_packages) + len(added_packages),
        "changed_packages": changed_packages,
        "added_packages": added_packages,
        "unreachable_packages": unreachable,
        "clang_version": cur_clang,
        "repo_sha": repo_sha,
        "prev_repo_sha": prev_repo_sha,
        "checked_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    json_out.parent.mkdir(parents=True, exist_ok=True)
    json_out.write_text(json.dumps(out_payload, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(f"[ci-check] should_build={should_build} ({reason})")


def check_updates(repo_dir: Path, snapshot_json: Path) -> None:
    prev = {}
    prev_clang = None
    prev_time = "never"
    if snapshot_json.is_file():
        data = json.loads(snapshot_json.read_text(encoding="utf-8"))
        prev = data.get("revisions", {})
        prev_clang = data.get("clang_version")
        prev_time = data.get("saved_utc", "unknown")

    cur_clang = detect_clang_version(repo_dir)
    print(f"=== 上次建置快照: {prev_time} (已記錄 {len(prev)} 個 repo, LLVM/Clang={prev_clang}) ===")
    print(f"=== 上游 recipe 目前 LLVM/Clang 版本: {cur_clang} ===")
    if prev_clang and prev_clang != cur_clang:
        print(f"  [!] 注意：上游 LLVM 版本已從 {prev_clang} 升級為 {cur_clang}，重編時將自動建立新 LLVM {cur_clang} 快取")

    ff_heads = git_out(["ls-remote", "--heads", "https://github.com/FFmpeg/FFmpeg.git", "release/*"])
    rel_branches = sorted(
        (ln.split("\t")[1].replace("refs/heads/", "") for ln in ff_heads.splitlines() if "\t" in ln),
        key=lambda s: [int(x) if x.isdigit() else x for x in re.split(r"(\d+)", s)],
    )[-6:]
    ff_tags = git_out(["ls-remote", "--tags", "https://github.com/FFmpeg/FFmpeg.git", "n[0-9]*"])
    rel_tags = sorted(
        {ln.split("\t")[1].replace("refs/tags/", "").rstrip("^{}") for ln in ff_tags.splitlines() if "\t" in ln and "-dev" not in ln},
        key=lambda s: [int(x) if x.isdigit() else x for x in re.split(r"(\d+)", s)],
    )[-6:]
    print("\n=== FFmpeg 上游最新分支與版本標籤 ===")
    print("  最新 release 分支:", ", ".join(rel_branches) or "(none)")
    print("  最新 release 標籤:", ", ".join(rel_tags) or "(none)")

    results, _ = query_all_upstream(repo_dir)
    print(f"\n=== 並行查詢 {len(results)} 個上游 Git 儲存庫完成 ===")

    updated, unchanged, new_pkgs, failed = [], [], [], []
    for name, ref, sha in results:
        if sha == "UNREACHABLE":
            failed.append((name, ref))
        elif name not in prev:
            new_pkgs.append((name, ref, sha))
        elif prev[name] != sha:
            updated.append((name, ref, prev[name], sha))
        else:
            unchanged.append(name)

    print(f"\n=== 檢查結果總覽 ===")
    print(f"  有更新: {len(updated)} | 無變動: {len(unchanged)} | 未曾記錄/新增: {len(new_pkgs)} | 無法連線: {len(failed)}")

    if updated:
        print("\n--- 有更新的套件 ---")
        for name, ref, old, new in updated:
            print(f"  [UPDATED] {name:22s} ({ref:12s})  {old} -> {new}")
    if new_pkgs:
        print("\n--- 新增套件 ---")
        for name, ref, sha in new_pkgs:
            print(f"  [NEW]     {name:22s} ({ref:12s})  {sha}")
    if failed:
        print("\n--- 查詢失敗（稍後重試即可）---")
        for name, ref in failed:
            print(f"  [FAILED]  {name:22s} ({ref})")


def main() -> int:
    if len(sys.argv) < 2:
        print(
            "Usage: check_updates.py --check <repo_dir> <snapshot_json> | "
            "--save <repo_dir> <src_dir> <snapshot_json> [--repo-sha <sha>] | "
            "--ci-check <repo_dir> <prev_revisions_json> --repo-sha <sha> --json-out <file>"
        )
        return 2
    mode = sys.argv[1]
    if mode == "--check":
        check_updates(Path(sys.argv[2]), Path(sys.argv[3]))
    elif mode == "--save":
        parser = argparse.ArgumentParser()
        parser.add_argument("--save", nargs=3, metavar=("REPO_DIR", "SRC_DIR", "OUT_JSON"), required=True)
        parser.add_argument("--repo-sha", default="")
        parser.add_argument("--repo-url", default="")
        ns = parser.parse_args()
        save_snapshot(
            Path(ns.save[0]),
            Path(ns.save[1]),
            Path(ns.save[2]),
            repo_sha=ns.repo_sha,
            repo_url=ns.repo_url,
        )
    elif mode == "--ci-check":
        parser = argparse.ArgumentParser()
        parser.add_argument("--ci-check", nargs=2, metavar=("REPO_DIR", "PREV_JSON"), required=True)
        parser.add_argument("--repo-sha", default="")
        parser.add_argument("--json-out", required=True, type=Path)
        ns = parser.parse_args()
        ci_check(Path(ns.ci_check[0]), Path(ns.ci_check[1]), ns.repo_sha, ns.json_out)
    else:
        raise ValueError(f"Unknown mode: {mode}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

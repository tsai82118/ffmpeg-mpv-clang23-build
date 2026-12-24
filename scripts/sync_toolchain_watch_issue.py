#!/usr/bin/env python3
"""Create or update one deduplicated GitHub Issue for toolchain updates."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any


LABEL = "toolchain-update"
FINGERPRINT_RE = re.compile(r"^[0-9a-f]{64}$")
REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
OWNER_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9-]{0,38}$")


class IssueSyncError(RuntimeError):
    """GitHub CLI or watcher report could not be processed safely."""


def run_gh(args: list[str], *, timeout: int = 60) -> str:
    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"
    try:
        result = subprocess.run(
            ["gh", *args],
            capture_output=True,
            text=True,
            env=env,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise IssueSyncError(f"gh {' '.join(args[:2])} timed out") from exc
    except OSError as exc:
        raise IssueSyncError(f"could not run gh: {exc}") from exc
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip().replace("\r", " ").replace("\n", " ")
        if len(detail) > 400:
            detail = detail[:397] + "..."
        raise IssueSyncError(f"gh {' '.join(args[:2])} failed ({result.returncode}): {detail or 'no details'}")
    return result.stdout


def _validate_report(report: dict[str, Any]) -> None:
    if report.get("verification_complete") is not True:
        raise IssueSyncError("refusing to update issues from an incomplete verification report")
    if not FINGERPRINT_RE.fullmatch(str(report.get("fingerprint", ""))):
        raise IssueSyncError("report fingerprint must be a lowercase SHA-256")
    if not isinstance(report.get("updates"), list) or not isinstance(report.get("markdown_body"), str):
        raise IssueSyncError("report is missing updates or markdown_body")
    if not isinstance(report.get("has_updates"), bool):
        raise IssueSyncError("report has_updates must be a boolean")
    if bool(report.get("has_updates")) != bool(report["updates"]):
        raise IssueSyncError("report has_updates does not match its updates list")
    marker = f"<!-- toolchain-watch-fingerprint: {report['fingerprint']} -->"
    if marker not in report["markdown_body"]:
        raise IssueSyncError("report markdown_body is missing its fingerprint marker")


def _issue_title(updates: list[dict[str, Any]]) -> str:
    severities = sorted({str(item.get("severity", "UPDATE")) for item in updates})
    components = sorted({str(item.get("component", "toolchain")) for item in updates})
    title = "[Toolchain Update] " + ", ".join(severities) + ": " + ", ".join(components)
    return title[:256]


def _webhook_summary(updates: list[dict[str, Any]]) -> str:
    rows = [
        f"{item.get('severity', 'UPDATE')}: {item.get('component', 'toolchain')} "
        f"{item.get('current', '?')} → {item.get('latest', '?')}"
        for item in updates
    ]
    summary = "\n".join(rows)
    return summary[:3500]


def send_webhook(url: str, updates: list[dict[str, Any]]) -> None:
    if not url:
        return
    if not url.startswith("https://"):
        print("WARNING: private toolchain webhook URL must use HTTPS; delivery skipped.", file=sys.stderr)
        return
    payload = json.dumps({
        "text": "Toolchain updates detected",
        "content": _webhook_summary(updates),
    }, ensure_ascii=False)
    try:
        result = subprocess.run(
            [
                "curl", "--fail", "--silent", "--show-error", "--max-time", "15",
                "--header", "Content-Type: application/json", "--data-binary", "@-", url,
            ],
            input=payload,
            capture_output=True,
            text=True,
            timeout=17,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        print("WARNING: private toolchain webhook delivery failed (URL redacted).", file=sys.stderr)
        return
    if result.returncode != 0:
        print("WARNING: private toolchain webhook delivery failed (URL redacted).", file=sys.stderr)


def ensure_label(repo: str) -> None:
    labels = json.loads(run_gh(["label", "list", "--repo", repo, "--limit", "1000", "--json", "name"]))
    if any(item.get("name") == LABEL for item in labels if isinstance(item, dict)):
        return
    try:
        run_gh([
            "label", "create", LABEL, "--repo", repo,
            "--color", "1d76db", "--description", "High-signal toolchain updates",
        ])
    except IssueSyncError:
        # A concurrent watcher may have created the label after the initial list.
        labels = json.loads(run_gh(["label", "list", "--repo", repo, "--limit", "1000", "--json", "name"]))
        if not any(item.get("name") == LABEL for item in labels if isinstance(item, dict)):
            raise


def _open_issues(repo: str) -> list[dict[str, Any]]:
    payload = json.loads(run_gh([
        "issue", "list", "--repo", repo, "--state", "open", "--label", LABEL,
        "--limit", "1000", "--json", "number,title,body",
    ]))
    if not isinstance(payload, list):
        raise IssueSyncError("gh issue list did not return a JSON array")
    return sorted((item for item in payload if isinstance(item, dict)), key=lambda item: int(item.get("number", 0)))


def detect_pending_phase2_enhancements(repo_root: Path | None) -> list[dict[str, str]]:
    if repo_root is None:
        return []
    pending: list[dict[str, str]] = []
    build_toolchain = repo_root / "scripts" / "build-toolchain.sh"
    if build_toolchain.is_file():
        bt_text = build_toolchain.read_text(encoding="utf-8", errors="replace")
        if "COMPILER_RT_BUILD_PROFILE=ON" not in bt_text:
            pending.append({
                "id": "prebuild-libclang-rt-profile",
                "title": "Prebuild `libclang_rt.profile` (<1 MB)",
                "file": "scripts/build-toolchain.sh",
                "details": (
                    "Build `compiler-rt` profile runtime on the baseline `x86-64` sysroot and install to both "
                    "`lib/windows/libclang_rt.profile-x86_64.a` and `lib/x86_64-pc-windows-gnu/libclang_rt.profile.a` "
                    "(removes the per-build PGO `llvm-project` sparse clone and saves ~17-22s on PGO runs)."
                ),
            })
    dockerfile = repo_root / "docker" / "Dockerfile.toolchain"
    if dockerfile.is_file():
        df_text = dockerfile.read_text(encoding="utf-8", errors="replace")
        if "sccache" not in df_text:
            pending.append({
                "id": "preinstall-sccache",
                "title": "Preinstall `sccache` (~15 MB)",
                "file": "docker/Dockerfile.toolchain",
                "details": (
                    "Install `sccache` into the toolchain image to enable Rust compilation caching "
                    "for `librsvg`, `rav1e`, `subrandr`, and `libdovi`."
                ),
            })
    return pending


def render_issue_body(report: dict[str, Any], repo_root: Path | None = None) -> str:
    body = str(report["markdown_body"])
    pending = detect_pending_phase2_enhancements(repo_root)
    if not pending:
        return body
    lines = [
        "",
        "",
        "### Planned Phase 2 toolchain image enhancements (bundle before rebuilding)",
        "",
        "Bundle these pending improvements before triggering `toolchain.yml` so `definition_sha256` and `toolchain.lock.json` are updated in a single rebuild (items disappear automatically once merged):",
        "",
    ]
    for item in pending:
        lines.append(f"- [ ] **{item['title']}** (`{item['file']}`): {item['details']}")
    return body + "\n".join(lines)


def sync_report(
    report: dict[str, Any],
    *,
    repo: str,
    owner: str,
    webhook_url: str = "",
    repo_root: Path | None = None,
) -> str:
    _validate_report(report)
    if not REPO_RE.fullmatch(repo):
        raise IssueSyncError("GH_REPOSITORY must contain exactly an owner/repository name")
    if not OWNER_RE.fullmatch(owner):
        raise IssueSyncError("GH_REPO_OWNER is invalid")

    ensure_label(repo)
    issues = _open_issues(repo)
    updates = report["updates"]
    fingerprint = report["fingerprint"]

    if not updates:
        for issue in issues:
            number = str(int(issue["number"]))
            run_gh(["issue", "comment", number, "--repo", repo, "--body", "The toolchain check found `toolchain.lock.json` up to date. Closing this alert."])
            run_gh(["issue", "close", number, "--repo", repo, "--reason", "completed"])
        return "closed" if issues else "current"

    marker = f"<!-- toolchain-watch-fingerprint: {fingerprint} -->"
    if any(marker in str(issue.get("body") or "") for issue in issues):
        return "unchanged"

    title = _issue_title(updates)
    body = render_issue_body(report, repo_root=repo_root)
    with tempfile.TemporaryDirectory(prefix="toolchain-watch-issue-") as temp_dir:
        body_path = Path(temp_dir) / "issue-body.md"
        body_path.write_text(body, encoding="utf-8", newline="\n")
        if issues:
            number = str(int(issues[0]["number"]))
            run_gh(["issue", "edit", number, "--repo", repo, "--title", title, "--body-file", str(body_path)])
            run_gh([
                "issue", "comment", number, "--repo", repo,
                "--body", f"Toolchain updates changed. This issue now contains fingerprint `{fingerprint[:12]}` and the latest details.",
            ])
            for duplicate in issues[1:]:
                run_gh(["issue", "close", str(int(duplicate["number"])), "--repo", repo, "--reason", "not planned"])
            outcome = "updated"
        else:
            run_gh([
                "issue", "create", "--repo", repo, "--title", title,
                "--label", LABEL, "--assignee", owner, "--body-file", str(body_path),
            ])
            outcome = "created"
    send_webhook(webhook_url, updates)
    return outcome


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", required=True, type=Path)
    parser.add_argument("--repo-root", type=Path, default=None)
    args = parser.parse_args(argv)
    try:
        report = json.loads(args.report.read_text(encoding="utf-8"))
        if not isinstance(report, dict):
            raise IssueSyncError("report root must be a JSON object")
        outcome = sync_report(
            report,
            repo=os.environ.get("GH_REPOSITORY", ""),
            owner=os.environ.get("GH_REPO_OWNER", ""),
            webhook_url=os.environ.get("TOOLCHAIN_NOTIFY_WEBHOOK_URL", ""),
            repo_root=args.repo_root,
        )
        print(f"Toolchain watcher issue outcome: {outcome}")
        return 0
    except (OSError, json.JSONDecodeError, IssueSyncError) as exc:
        print(f"ERROR: toolchain watcher issue sync failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

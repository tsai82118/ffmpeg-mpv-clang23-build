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

try:
    import toolchain_changelog
except ImportError:
    _scripts_dir = str(Path(__file__).resolve().parent)
    if _scripts_dir not in sys.path:
        sys.path.insert(0, _scripts_dir)
    import toolchain_changelog


LABEL = "toolchain-update"
FINGERPRINT_RE = re.compile(r"^[0-9a-f]{64}$")
REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
OWNER_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9-]{0,38}$")
PHASE2_HEADER = "### Planned Phase 2 toolchain image enhancements (bundle before rebuilding)"
PHASE2_START = "<!-- toolchain-watch-phase2:start -->"
PHASE2_END = "<!-- toolchain-watch-phase2:end -->"
CHANGELOG_START = toolchain_changelog.CHANGELOG_START
CHANGELOG_END = toolchain_changelog.CHANGELOG_END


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


def _recipe_lines(path: Path) -> str:
    # Ignore commented examples and join Dockerfile / shell continuations.
    lines = path.read_text(encoding="utf-8").splitlines()
    return "\n".join(re.sub(r"(?:^|\s)#.*$", "", line) for line in lines
                     if not line.lstrip().startswith("#")).replace("\\\n", " ")


def detect_pending_phase2_enhancements(repo_root: Path | None) -> list[dict[str, str]]:
    if repo_root is None:
        return []
    pending: list[dict[str, str]] = []
    build_toolchain = repo_root / "scripts" / "build-toolchain.sh"
    if build_toolchain.is_file():
        bt_text = _recipe_lines(build_toolchain)
        if not re.search(r"""(?m)^(?!\s*(?:echo|printf)\b).*?(?:^|[\s("'=])(?:-D\s*)?COMPILER_RT_BUILD_PROFILE(?::BOOL)?=["']?ON\b""", bt_text):
            pending.append({
                "id": "prebuild-libclang-rt-profile",
                "title": "Prebuild `libclang_rt.profile` (<1 MB)",
                "file": "scripts/build-toolchain.sh",
                "details": (
                    "Enable `-DCOMPILER_RT_BUILD_PROFILE=ON` for the baseline `x86-64` sysroot and install to both "
                    "`lib/windows/libclang_rt.profile-x86_64.a` and `lib/x86_64-pc-windows-gnu/libclang_rt.profile.a` "
                    "in the Clang resource directory. Verify both with the PGO link and Wine smoke tests."
                ),
            })
    dockerfile = repo_root / "docker" / "Dockerfile.toolchain"
    if dockerfile.is_file():
        df_text = _recipe_lines(dockerfile)
        if not re.search(r"(?im)^\s*(?:RUN\s+.*?\b(?:install|add|cp|mv)\b|COPY\b)[^;&|]*?(?:\s|/)sccache(?=[\s;&|=]|$)", df_text):
            pending.append({
                "id": "preinstall-sccache",
                "title": "Preinstall `sccache` (~15 MB)",
                "file": "docker/Dockerfile.toolchain",
                "details": (
                    "Install `sccache` for Rust builds and verify `sccache --version`. "
                    "Check `RUSTC_WRAPPER` and cache persistence before measuring cache hits."
                ),
            })
    return pending


def _refresh_checklist(body: str, repo_root: Path | None) -> str:
    if repo_root is None:
        return body
    pending = detect_pending_phase2_enhancements(repo_root)
    # Preserve operator notes and the update fingerprint. Also migrate the
    # original unmarked checklist on already-open issues.
    body = re.sub(r"\n\n" + re.escape(PHASE2_START) + r".*?" + re.escape(PHASE2_END), "", body, flags=re.S)
    body = re.sub(r"\n\n" + re.escape(PHASE2_HEADER)
                  + r"\n\nBundle these pending improvements[^\n]*\n(?:\n- \[[ xX]\] \*\*[^\n]+)+", "", body)
    if not pending:
        return body
    lines = [
        "",
        "",
        PHASE2_START,
        PHASE2_HEADER,
        "",
        "Merge the pending changes together before the next routine upgrade. Run `toolchain.yml` once "
        "with `repackage_only=false` and `update_lockfile=true`. Verify the new image digest and "
        "`definition_sha256` in `toolchain.lock.json`.",
        "",
    ]
    for item in pending:
        lines.append(f"- [ ] **{item['title']}** (`{item['file']}`) — {item['details']}")
    lines.append(PHASE2_END)
    return body + "\n".join(lines)


def _refresh_changelog(
    body: str,
    updates: list[dict[str, Any]],
    *,
    lock: dict[str, Any] | None = None,
    enrich_changelog: bool = False,
    changelog_section: str | None = None,
) -> str:
    if not enrich_changelog and changelog_section is None:
        return body
    cleaned = re.sub(
        r"\n{1,2}" + re.escape(CHANGELOG_START) + r".*?" + re.escape(CHANGELOG_END),
        "",
        body,
        flags=re.S,
    )
    cleaned = re.sub(
        r"^" + re.escape(CHANGELOG_START) + r".*?" + re.escape(CHANGELOG_END) + r"\n{0,2}",
        "",
        cleaned,
        flags=re.S,
    )
    section = (
        changelog_section
        if changelog_section is not None
        else toolchain_changelog.render_changelog_section(updates, lock=lock)
    )
    if not section:
        return cleaned
    if PHASE2_START in cleaned:
        before, after = cleaned.split(PHASE2_START, 1)
        return f"{before.rstrip()}\n\n{section}\n\n{PHASE2_START}{after}"
    return f"{cleaned.rstrip()}\n\n{section}" if cleaned.strip() else section


def render_issue_body(
    report: dict[str, Any],
    repo_root: Path | None = None,
    *,
    lock: dict[str, Any] | None = None,
    enrich_changelog: bool = False,
    changelog_section: str | None = None,
) -> str:
    body = _refresh_changelog(
        str(report["markdown_body"]),
        report.get("updates", []),
        lock=lock,
        enrich_changelog=enrich_changelog,
        changelog_section=changelog_section,
    )
    return _refresh_checklist(body, repo_root)


def sync_report(
    report: dict[str, Any],
    *,
    repo: str,
    owner: str,
    webhook_url: str = "",
    repo_root: Path | None = None,
    lock: dict[str, Any] | None = None,
    enrich_changelog: bool = False,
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

    changelog_section: str | None = None
    if enrich_changelog:
        changelog_section = toolchain_changelog.render_changelog_section(updates, lock=lock)

    marker = f"<!-- toolchain-watch-fingerprint: {fingerprint} -->"
    matching = next((i for i in issues if marker in str(i.get("body") or "")), None)
    if matching is not None:
        old = str(matching["body"]).replace("\r\n", "\n")
        body = _refresh_changelog(
            old,
            updates,
            lock=lock,
            enrich_changelog=enrich_changelog,
            changelog_section=changelog_section,
        )
        body = _refresh_checklist(body, repo_root)
        if body == old:
            return "unchanged"
        # A checklist-only or changelog-only change must not send another release alert.
        with tempfile.TemporaryDirectory(prefix="toolchain-watch-issue-") as temp_dir:
            path = Path(temp_dir) / "issue-body.md"
            path.write_text(body, encoding="utf-8", newline="\n")
            run_gh(["issue", "edit", str(int(matching["number"])), "--repo", repo, "--body-file", str(path)])
        return "refreshed"

    title = _issue_title(updates)
    body = render_issue_body(
        report,
        repo_root=repo_root,
        lock=lock,
        enrich_changelog=enrich_changelog,
        changelog_section=changelog_section,
    )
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


def _load_lock_best_effort(lock_path: Path | None) -> dict[str, Any] | None:
    if lock_path is None:
        return None
    try:
        loaded = json.loads(lock_path.read_text(encoding="utf-8"))
        if not isinstance(loaded, dict):
            raise ValueError("lockfile root must be a JSON object")
        return loaded
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        print(f"WARNING: could not load {lock_path} for changelog enrichment: {exc}", file=sys.stderr)
        return None


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", required=True, type=Path)
    parser.add_argument("--repo-root", type=Path, default=None)
    parser.add_argument("--lock", type=Path, default=None)
    parser.add_argument("--enrich-changelog", action="store_true")
    args = parser.parse_args(argv)
    try:
        report = json.loads(args.report.read_text(encoding="utf-8"))
        if not isinstance(report, dict):
            raise IssueSyncError("report root must be a JSON object")
        lock: dict[str, Any] | None = None
        if args.enrich_changelog:
            lock_path = args.lock
            if lock_path is None and args.repo_root is not None:
                lock_path = args.repo_root / "toolchain.lock.json"
            lock = _load_lock_best_effort(lock_path)
        outcome = sync_report(
            report,
            repo=os.environ.get("GH_REPOSITORY", ""),
            owner=os.environ.get("GH_REPO_OWNER", ""),
            webhook_url=os.environ.get("TOOLCHAIN_NOTIFY_WEBHOOK_URL", ""),
            repo_root=args.repo_root,
            lock=lock,
            enrich_changelog=args.enrich_changelog,
        )
        print(f"Toolchain watcher issue outcome: {outcome}")
        return 0
    except (OSError, json.JSONDecodeError, IssueSyncError) as exc:
        print(f"ERROR: toolchain watcher issue sync failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

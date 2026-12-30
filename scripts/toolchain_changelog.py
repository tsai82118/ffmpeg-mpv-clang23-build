#!/usr/bin/env python3
"""Best-effort, pure-rule upstream changelog enrichment for toolchain-watch issues."""

from __future__ import annotations

import base64
import json
import os
import re
import subprocess
import urllib.error
import urllib.request
from html.parser import HTMLParser
from typing import Any, Callable


CHANGELOG_START = "<!-- toolchain-watch-changelog:start -->"
CHANGELOG_END = "<!-- toolchain-watch-changelog:end -->"
CHANGELOG_HEADER = "### Upstream changelogs & highlights"
DEFAULT_MAX_COMPONENT_CHARS = 3500
DEFAULT_MAX_TOTAL_CHARS = 20000
MAX_MANIFEST_BYTES = 4 * 1024 * 1024

GhApiFn = Callable[[str], Any]
FetchUrlFn = Callable[[str], str]

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_NIGHTLY_RE = re.compile(r"^nightly-(\d{4}-\d{2}-\d{2})$")
_SEMVER_RE = re.compile(r"(\d+)\.(\d+)\.(\d+)")
_ENDPOINT_RE = re.compile(r"^repos/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/\S+$")
_FENCE_RE = re.compile(r"^(\s{0,3})(`{3,}|~{3,})")

_GH_PR_ISSUE_MD_LINK_RE = re.compile(
    r"\[((?:[^\[\]]|\[[^\[\]]*\])+)\]\("
    r"https?://github\.com/[^/\s)]+/[^/\s)]+/(?:pull|issues)/(\d+)(?:[?#][^)\s]*)?"
    r"\)",
    re.IGNORECASE,
)
_TOKEN_RE = re.compile(
    r"(`+)(?!`)(.*?)(?<!`)\1(?!`)"
    r"|(?P<gh_angle><https?://github\.com/[^/\s<>()]+/[^/\s<>()]+/(?:pull|issues)/(?P<gh_num_angle>\d+)(?:[^\s<>()]*)>)"
    r"|(?P<gh_url>https?://github\.com/[^/\s<>()]+/[^/\s<>()]+/(?:pull|issues)/(?P<gh_num>\d+)(?:[^\s<>()]*))"
    r"|<https?://[^\s<>]+>"
    r"|(?P<url>https?://[^\s<>()]+)",
    re.IGNORECASE,
)
_MENTION_RE = re.compile(
    r"(?<![A-Za-z0-9_`./])@([A-Za-z0-9](?:[A-Za-z0-9-]{0,38})(?:/[A-Za-z0-9_-]+(?:[.-][A-Za-z0-9_-]+)*)?)"
)
_CROSS_REPO_REF_RE = re.compile(
    r"(?<![A-Za-z0-9_/`.-])([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+#\d+)\b"
)
_ISSUE_REF_RE = re.compile(r"(?<![A-Za-z0-9_/`&])(#\d+)\b")
_GH_REF_RE = re.compile(r"(?<![A-Za-z0-9_/`-])(GH-\d+)\b", re.IGNORECASE)

_RUST_KEEP_SECTIONS = (
    "security",
    "important",
    "language",
    "compiler",
    "cargo",
    "compatibility notes",
    "libraries",
)
_RUST_SUMMARIZE_SECTIONS = (
    "stabilized apis",
    "these previously stable apis are now stable in const contexts",
)

_LLVM_RELEVANT_RE = re.compile(
    r"\[(?:x86|clang|lld|coff|mingw|wineh|win64|windows|libc\+\+|compiler-rt|"
    r"libunwind|lto|thinlto|pgo|profile|instcombine|slp|codegen|cfg)\]"
    r"|\b(?:mingw|coff|guard[-_ ]?cf|windows|x86[_-]?64|thinlto|wineh)\b",
    re.IGNORECASE,
)
_MINGW_RELEVANT_RE = re.compile(
    r"\b(?:crt|headers?|winpthreads?|widl|gendef|ucrt|cfg|guard|tls|clang|llvm)\b",
    re.IGNORECASE,
)
_CLANG_RN_HEADING_RE = re.compile(
    r"\b(?:breaking changes|compiler flags|windows|mingw|lto|optimization|code ?gen(?:eration)?)\b",
    re.IGNORECASE,
)
_LLD_RN_HEADING_RE = re.compile(
    r"\b(?:breaking|coff|mingw|windows|lto|thinlto)\b",
    re.IGNORECASE,
)
_RST_UNDERLINE_RE = re.compile(r"^([=\-~^\"`#*+])\1{2,}\s*$")
_RECIPE_PREFIXES = ("toolchain/llvm/", "toolchain/mingw-w64/", "toolchain/rustup.cmake")


def _default_gh_api(endpoint: str, timeout: int = 30) -> Any:
    if not _ENDPOINT_RE.fullmatch(endpoint) or any(ch in endpoint for ch in ("\r", "\n", "\x00")):
        raise ValueError(f"Unsupported GitHub API endpoint: {endpoint!r}")
    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"
    result = subprocess.run(
        ["gh", "api", endpoint],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        timeout=timeout,
        check=False,
    )
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip().replace("\r", " ").replace("\n", " ")
        raise RuntimeError(f"gh api {endpoint} failed ({result.returncode}): {detail[:200]}")
    raw = result.stdout.lstrip("\ufeff")
    return json.loads(raw)


def _default_fetch_url(url: str, timeout: int = 15) -> str:
    if not url.startswith("https://"):
        raise ValueError(f"Refusing non-HTTPS URL: {url!r}")
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "ffmpeg-mpv-clang23-build-toolchain-watch/1.0"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = resp.read(MAX_MANIFEST_BYTES)
    return data.decode("utf-8", errors="replace")


def _sanitize_plain_segment(segment: str) -> str:
    # Escape remaining angle brackets in prose, but keep code spans,
    # fenced examples and Markdown autolinks literal.
    segment = segment.replace("<", "&lt;")
    segment = _MENTION_RE.sub(r"`@\1`", segment)
    segment = _CROSS_REPO_REF_RE.sub(r"`\1`", segment)
    segment = _ISSUE_REF_RE.sub(r"`\1`", segment)
    segment = _GH_REF_RE.sub(r"`\1`", segment)
    return segment


def _rewrite_gh_pr_issue_link(match: re.Match[str]) -> str:
    label = match.group(1).strip()
    num = match.group(2)
    if re.search(rf"(?:^|[\s(`])#{re.escape(num)}(?=$|[\s)`.,;:])", label):
        return label
    return f"{label} (`#{num}`)"


def _sanitize_inline_line(line: str) -> str:
    line = _GH_PR_ISSUE_MD_LINK_RE.sub(_rewrite_gh_pr_issue_link, line)
    parts: list[str] = []
    pos = 0
    for match in _TOKEN_RE.finditer(line):
        if match.start() > pos:
            parts.append(_sanitize_plain_segment(line[pos : match.start()]))
        gh_num = match.group("gh_num") or match.group("gh_num_angle")
        if gh_num is not None:
            parts.append(f"`#{gh_num}`")
        else:
            parts.append(match.group(0))
        pos = match.end()
    if pos < len(line):
        parts.append(_sanitize_plain_segment(line[pos:]))
    return "".join(parts)


class _ChangelogParser(HTMLParser):
    """Keep Markdown text without importing upstream HTML into the issue."""

    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self.hidden = ""

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in {"script", "style"}:
            self.hidden = tag
        elif not self.hidden:
            # HTMLParser also treats Markdown autolinks as start tags.
            raw = (self.get_starttag_text() or "").replace("&amp;", "&")
            if re.fullmatch(r"<https?://[^\s<>]+>", raw, re.IGNORECASE):
                self.parts.append(raw)
            elif tag not in {"a", "details", "summary"} and raw[1:-1].isidentifier():
                # Rust and C++ type arguments such as Vec<T> look like tags.
                self.parts.append(raw)

    def handle_endtag(self, tag: str) -> None:
        if tag == self.hidden:
            self.hidden = ""

    def handle_data(self, data: str) -> None:
        if not self.hidden:
            self.parts.append(data)


def _strip_external_html(text: str) -> str:
    cleaned = text.replace("\r\n", "\n").replace("\r", "\n")
    if "<" not in cleaned:
        return cleaned
    parser = _ChangelogParser()
    # Preserve existing Markdown entities and URL query strings through
    # HTMLParser's single character-reference decoding pass.
    parser.feed(cleaned.replace("&", "&amp;"))
    parser.close()
    return "".join(parser.parts)


def sanitize_external_markdown(text: str) -> str:
    """Neutralize comments, unsafe tags, @mentions, #issue refs, and upstream PR/issue links."""
    if not text:
        return ""
    cleaned = _strip_external_html(text)

    out_lines: list[str] = []
    fence_char = ""
    fence_len = 0
    for line in cleaned.split("\n"):
        fence_match = _FENCE_RE.match(line)
        if fence_match:
            marker = fence_match.group(2)
            if not fence_char:
                fence_char = marker[0]
                fence_len = len(marker)
            elif marker[0] == fence_char and len(marker) >= fence_len:
                fence_char = ""
                fence_len = 0
            out_lines.append(line)
            continue
        if fence_char:
            out_lines.append(line)
        else:
            out_lines.append(_sanitize_inline_line(line))

    result = "\n".join(out_lines)
    result = re.sub(r"\n{3,}", "\n\n", result)
    return result.strip()


def _unclosed_fence_marker(text: str) -> str:
    fence_char = ""
    fence_len = 0
    for line in text.split("\n"):
        match = _FENCE_RE.match(line)
        if not match:
            continue
        marker = match.group(2)
        if not fence_char:
            fence_char = marker[0]
            fence_len = len(marker)
        elif marker[0] == fence_char and len(marker) >= fence_len:
            fence_char = ""
            fence_len = 0
    return fence_char * fence_len if fence_char else ""


def truncate_markdown(text: str, max_chars: int, suffix: str = "\n\n_…truncated._") -> str:
    """Truncate markdown cleanly at a line boundary and close any dangling code fence."""
    if max_chars <= 0:
        return ""
    if len(text) <= max_chars:
        return text
    reserve = len(suffix) + 12
    budget = max(1, max_chars - reserve)
    sliced = text[:budget]
    cut = sliced.rfind("\n")
    if cut >= budget // 2:
        sliced = sliced[:cut]
    sliced = sliced.rstrip()
    closing = _unclosed_fence_marker(sliced)
    if closing:
        sliced = f"{sliced}\n{closing}"
    result = f"{sliced}{suffix}"
    if len(result) > max_chars:
        hard_budget = max(0, max_chars - len(suffix))
        result = text[:hard_budget].rstrip() + suffix
    return result[:max_chars]


def _parse_semver(text: str) -> tuple[int, int, int] | None:
    match = _SEMVER_RE.search(text or "")
    if not match:
        return None
    return (int(match.group(1)), int(match.group(2)), int(match.group(3)))


def parse_rust_nightly_manifest(toml_text: str) -> dict[str, Any]:
    """Extract rustc/cargo versions from a channel-rust-nightly.toml manifest."""
    rustc_version = ""
    cargo_version = ""
    try:
        import tomllib  # type: ignore[attr-defined]

        data = tomllib.loads(toml_text)
        pkg = data.get("pkg", {}) if isinstance(data, dict) else {}
        if isinstance(pkg, dict):
            rustc = pkg.get("rustc", {})
            cargo = pkg.get("cargo", {})
            if isinstance(rustc, dict) and isinstance(rustc.get("version"), str):
                rustc_version = rustc["version"].strip()
            if isinstance(cargo, dict) and isinstance(cargo.get("version"), str):
                cargo_version = cargo["version"].strip()
    except Exception:
        section = ""
        for raw_line in toml_text.replace("\r\n", "\n").splitlines():
            line = raw_line.strip()
            if line.startswith("[") and line.endswith("]"):
                section = line[1:-1].strip()
                continue
            if section in ("pkg.rustc", "pkg.cargo") and line.startswith("version"):
                match = re.match(r'^version\s*=\s*"([^"]+)"', line)
                if match:
                    if section == "pkg.rustc" and not rustc_version:
                        rustc_version = match.group(1).strip()
                    elif section == "pkg.cargo" and not cargo_version:
                        cargo_version = match.group(1).strip()
    return {
        "rustc_version": rustc_version,
        "rustc_semver": _parse_semver(rustc_version) if rustc_version else None,
        "cargo_version": cargo_version,
    }


def fetch_rust_nightly_manifest(
    date_str: str,
    *,
    fetch_url: FetchUrlFn | None = None,
    timeout: int = 15,
) -> str:
    if not _DATE_RE.fullmatch(date_str):
        raise ValueError(f"Invalid nightly date: {date_str!r}")
    url = f"https://static.rust-lang.org/dist/{date_str}/channel-rust-nightly.toml"
    fetcher = fetch_url or (lambda target: _default_fetch_url(target, timeout=timeout))
    return fetcher(url)


def describe_rust_nightly_relation(
    lock: dict[str, Any] | None,
    latest_stable: str,
    *,
    fetch_url: FetchUrlFn | None = None,
    timeout: int = 15,
) -> str:
    """Compare locked rust_toolchain (e.g. nightly-YYYY-MM-DD) against latest stable Rust."""
    rust_toolchain = str((lock or {}).get("rust_toolchain", "")).strip()
    if not rust_toolchain:
        return ""
    match = _NIGHTLY_RE.fullmatch(rust_toolchain)
    if not match:
        return f"Locked toolchain (`toolchain.lock.json`): `{rust_toolchain}`."
    date_str = match.group(1)
    latest_ver = _parse_semver(latest_stable)
    try:
        manifest_text = fetch_rust_nightly_manifest(date_str, fetch_url=fetch_url, timeout=timeout)
        info = parse_rust_nightly_manifest(manifest_text)
    except Exception as exc:
        reason = sanitize_external_markdown(str(exc)).replace("\n", " ")[:120]
        return (
            f"Locked `{rust_toolchain}` (could not fetch nightly manifest to compare with "
            f"Rust `{latest_stable}` stable: `{reason}`)."
        )

    rustc_ver_str = str(info.get("rustc_version") or "").strip()
    cargo_ver_str = str(info.get("cargo_version") or "").strip()
    rustc_semver = info.get("rustc_semver")
    if not rustc_ver_str or rustc_semver is None or latest_ver is None:
        return (
            f"Locked `{rust_toolchain}` (manifest parsed without a comparable `rustc` version "
            f"against `{latest_stable}`)."
        )

    cargo_note = f" / `cargo {cargo_ver_str}`" if cargo_ver_str else ""
    if rustc_semver > latest_ver:
        return (
            f"Locked `{rust_toolchain}` (`rustc {rustc_ver_str}`{cargo_note}) is **already ahead** "
            f"of Rust `{latest_stable}` stable; most features and fixes from `{latest_stable}` are "
            f"already present — check only late beta backports or security advisories before rebuilding."
        )
    if rustc_semver == latest_ver:
        return (
            f"Locked `{rust_toolchain}` (`rustc {rustc_ver_str}`{cargo_note}) is on the **same "
            f"minor/patch train** as Rust `{latest_stable}` stable; late beta/release backports "
            f"after `{date_str}` may be missing."
        )
    return (
        f"Locked `{rust_toolchain}` (`rustc {rustc_ver_str}`{cargo_note}) is **behind** "
        f"Rust `{latest_stable}` stable."
    )


def _split_markdown_h2_sections(body: str) -> list[tuple[str, str]]:
    cleaned = _strip_external_html(body)
    sections: list[tuple[str, str]] = []
    heading = ""
    buf: list[str] = []
    for line in cleaned.split("\n"):
        if line.startswith("## "):
            if heading:
                sections.append((heading, "\n".join(buf).strip()))
            heading = line[3:].strip()
            buf = []
        elif heading:
            buf.append(line)
    if heading:
        sections.append((heading, "\n".join(buf).strip()))
    return sections


def _count_top_level_bullets(text: str) -> int:
    return sum(1 for line in text.split("\n") if re.match(r"^[-*]\s+", line))


def _format_rust_release_notes(body: str) -> str:
    sections = _split_markdown_h2_sections(body)
    if not sections:
        return sanitize_external_markdown(body)
    parts: list[str] = []
    summary_counts: list[str] = []
    for heading, content in sections:
        key = heading.lower().strip()
        if any(key == target or key.startswith(target) for target in _RUST_KEEP_SECTIONS):
            sanitized = sanitize_external_markdown(content)
            if sanitized:
                parts.append(f"#### {sanitize_external_markdown(heading)}\n\n{sanitized}")
        elif any(key.startswith(target) for target in _RUST_SUMMARIZE_SECTIONS):
            count = _count_top_level_bullets(content)
            summary_counts.append(f"- {sanitize_external_markdown(heading)}: {count} item(s) — see full release notes")
    if summary_counts:
        parts.append("#### Summarized API sections\n\n" + "\n".join(summary_counts))
    return "\n\n".join(parts) if parts else sanitize_external_markdown(body)


def _commit_first_line(commit: dict[str, Any]) -> tuple[str, str]:
    sha = str(commit.get("sha") or "")[:10]
    msg = str(((commit.get("commit") or {}) if isinstance(commit.get("commit"), dict) else {}).get("message") or "")
    title = msg.splitlines()[0].strip() if msg else ""
    return sha, sanitize_external_markdown(title)


def _format_commit_bullet(commit: dict[str, Any]) -> str:
    sha, title = _commit_first_line(commit)
    return f"- `{sha}` {title}" if sha else f"- {title}"


def _extract_heading_bullets_from_markdown(text: str, heading_re: re.Pattern[str], *, per_heading: int = 6, max_total: int = 30) -> list[str]:
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    out: list[str] = []
    current_heading = ""
    matched = False
    collected = 0
    total = 0

    for idx, line in enumerate(lines):
        md_match = re.match(r"^(#{1,4})\s+(.*?)\s*$", line)
        rst_heading = ""
        if md_match:
            rst_heading = md_match.group(2)
        elif idx + 1 < len(lines) and line.strip() and not line.lstrip().startswith(("-", "*", " ")):
            underline = _RST_UNDERLINE_RE.match(lines[idx + 1])
            if underline and len(lines[idx + 1].strip()) >= min(3, len(line.strip())):
                rst_heading = line.strip()

        if rst_heading:
            if heading_re.search(rst_heading):
                current_heading = sanitize_external_markdown(rst_heading)
                matched = True
                collected = 0
            elif matched:
                matched = False
                current_heading = ""
            continue

        if not matched or total >= max_total or collected >= per_heading:
            continue
        bullet_match = re.match(r"^[-*]\s+(.*)$", line)
        if bullet_match:
            item = sanitize_external_markdown(bullet_match.group(1).strip())
            if item:
                if collected == 0 and current_heading:
                    out.append(f"**{current_heading}**")
                out.append(f"- {item}")
                collected += 1
                total += 1
    return out


def _decode_github_content(payload: Any) -> str:
    if not isinstance(payload, dict):
        raise ValueError("GitHub contents response is not a JSON object")
    content = payload.get("content")
    if not isinstance(content, str):
        raise ValueError("GitHub contents response is missing content")
    return base64.b64decode(content).decode("utf-8", errors="replace")


def _fetch_llvm_release_notes(gh_api: GhApiFn, project: str, tag: str) -> tuple[str, str]:
    last_exc: Exception | None = None
    for ext in ("md", "rst"):
        path = f"{project}/docs/ReleaseNotes.{ext}"
        try:
            payload = gh_api(f"repos/llvm/llvm-project/contents/{path}?ref={tag}")
            return path, _decode_github_content(payload)
        except Exception as exc:
            last_exc = exc
    raise RuntimeError(f"could not fetch {project} release notes: {last_exc}")


def _extract_rust_entry(
    update: dict[str, Any],
    lock: dict[str, Any] | None,
    gh_api: GhApiFn,
    fetch_url: FetchUrlFn | None,
    max_chars: int,
) -> tuple[str, str]:
    latest = str(update.get("latest", "")).strip()
    release_url = f"https://github.com/rust-lang/rust/releases/tag/{latest}"
    callout = describe_rust_nightly_relation(lock, latest, fetch_url=fetch_url)
    links = f"Links: [Rust {latest} release]({release_url}) · [Rust blog](https://blog.rust-lang.org/)"
    try:
        payload = gh_api(f"repos/rust-lang/rust/releases/tags/{latest}")
        raw_body = str(payload.get("body") or "") if isinstance(payload, dict) else ""
        if raw_body.strip():
            formatted = _format_rust_release_notes(raw_body)
            content = f"{links}\n\n{formatted}"
        else:
            content = f"{links}\n\n_Release notes body was empty._"
    except Exception as exc:
        err = sanitize_external_markdown(str(exc)).replace("\n", " ")[:180]
        content = f"{links}\n\n_Could not fetch upstream release notes automatically (`{err}`)._"
    return callout, truncate_markdown(content, max_chars)


def _extract_llvm_minor_entry(
    update: dict[str, Any],
    lock: dict[str, Any] | None,
    gh_api: GhApiFn,
    max_chars: int,
) -> str:
    current = str(update.get("current", "")).strip()
    latest = str(update.get("latest", "")).strip()
    release_url = f"https://github.com/llvm/llvm-project/releases/tag/llvmorg-{latest}"
    compare_url = f"https://github.com/llvm/llvm-project/compare/llvmorg-{current}...llvmorg-{latest}"
    llvm_commit = str((lock or {}).get("llvm_commit", "")).strip()
    note_lines = [f"Links: [LLVM {latest} release]({release_url}) · [Compare `llvmorg-{current}...llvmorg-{latest}`]({compare_url})"]
    if llvm_commit:
        note_lines.append(f"Locked `llvm_commit`: `{llvm_commit[:10]}`.")
    header = "\n\n".join(note_lines)
    try:
        payload = gh_api(f"repos/llvm/llvm-project/compare/llvmorg-{current}...llvmorg-{latest}")
        commits = payload.get("commits", []) if isinstance(payload, dict) else []
        relevant: list[dict[str, Any]] = []
        other: list[dict[str, Any]] = []
        for commit in commits:
            if not isinstance(commit, dict):
                continue
            _, title = _commit_first_line(commit)
            if _LLVM_RELEVANT_RE.search(title):
                relevant.append(commit)
            else:
                other.append(commit)
        sections = [header]
        if relevant:
            lines = [f"**Toolchain-relevant commits ({len(relevant)}):**"]
            lines.extend(_format_commit_bullet(c) for c in relevant[:25])
            if len(relevant) > 25:
                lines.append(f"- _…and {len(relevant) - 25} more relevant commit(s)._")
            sections.append("\n".join(lines))
        if other:
            if len(relevant) < 5:
                lines = [f"**Other target/subproject commits ({len(other)}):**"]
                lines.extend(_format_commit_bullet(c) for c in other[:8])
                if len(other) > 8:
                    lines.append(f"- _…and {len(other) - 8} more commit(s)._")
                sections.append("\n".join(lines))
            else:
                sections.append(f"_Other targets/subprojects: {len(other)} commit(s) — see compare link above._")
        if not relevant and not other:
            sections.append("_No commits listed in compare response._")
        content = "\n\n".join(sections)
    except Exception as exc:
        err = sanitize_external_markdown(str(exc)).replace("\n", " ")[:180]
        content = f"{header}\n\n_Could not fetch LLVM compare summary automatically (`{err}`)._"
    return truncate_markdown(content, max_chars)


def _extract_llvm_major_entry(update: dict[str, Any], gh_api: GhApiFn, max_chars: int) -> str:
    latest = str(update.get("latest", "")).strip()
    tag = f"llvmorg-{latest}"
    release_url = f"https://github.com/llvm/llvm-project/releases/tag/{tag}"
    clang_url = f"https://github.com/llvm/llvm-project/blob/{tag}/clang/docs/ReleaseNotes.md"
    llvm_url = f"https://github.com/llvm/llvm-project/blob/{tag}/llvm/docs/ReleaseNotes.md"
    lld_url = f"https://github.com/llvm/llvm-project/blob/{tag}/lld/docs/ReleaseNotes.md"
    sections = [
        f"Links: [LLVM {latest} release]({release_url}) · "
        f"[Clang ReleaseNotes]({clang_url}) · [LLVM ReleaseNotes]({llvm_url}) · [LLD ReleaseNotes]({lld_url})"
    ]
    for project, label, heading_re in (
        ("clang", "Clang ReleaseNotes highlights", _CLANG_RN_HEADING_RE),
        ("lld", "LLD ReleaseNotes highlights", _LLD_RN_HEADING_RE),
    ):
        try:
            _path, doc_text = _fetch_llvm_release_notes(gh_api, project, tag)
            bullets = _extract_heading_bullets_from_markdown(doc_text, heading_re)
            if bullets:
                sections.append(f"#### {label}\n\n" + "\n".join(bullets))
            else:
                sections.append(f"#### {label}\n\n_No matching high-signal headings found; see full ReleaseNotes link above._")
        except Exception as exc:
            err = sanitize_external_markdown(str(exc)).replace("\n", " ")[:180]
            sections.append(f"#### {label}\n\n_Could not fetch release notes automatically (`{err}`)._")
    return truncate_markdown("\n\n".join(sections), max_chars)


def _extract_recipe_entry(update: dict[str, Any], gh_api: GhApiFn, max_chars: int) -> str:
    current = str(update.get("current", "")).strip()
    latest = str(update.get("latest", "")).strip()
    compare_url = f"https://github.com/shinchiro/mpv-winbuild-cmake/compare/{current}...{latest}"
    header = f"Links: [Compare `{current[:10]}...{latest[:10]}`]({compare_url})"
    try:
        payload = gh_api(f"repos/shinchiro/mpv-winbuild-cmake/compare/{current}...{latest}")
        commits = payload.get("commits", []) if isinstance(payload, dict) else []
        files = payload.get("files", []) if isinstance(payload, dict) else []
        toolchain_files = [
            str(f.get("filename") or "")
            for f in files
            if isinstance(f, dict) and str(f.get("filename") or "").startswith(_RECIPE_PREFIXES)
        ]
        sections = [header]
        if toolchain_files:
            sections.append("**Changed toolchain files:** " + ", ".join(f"`{f}`" for f in toolchain_files[:20]))
        if commits:
            lines = [f"**Commits ({len(commits)}):**"]
            lines.extend(_format_commit_bullet(c) for c in commits[:15] if isinstance(c, dict))
            if len(commits) > 15:
                lines.append(f"- _…and {len(commits) - 15} more commit(s)._")
            sections.append("\n".join(lines))
        else:
            sections.append("_No commits listed in compare response._")
        content = "\n\n".join(sections)
    except Exception as exc:
        err = sanitize_external_markdown(str(exc)).replace("\n", " ")[:180]
        content = f"{header}\n\n_Could not fetch recipe compare summary automatically (`{err}`)._"
    return truncate_markdown(content, max_chars)


def _extract_cargo_c_entry(update: dict[str, Any], gh_api: GhApiFn, max_chars: int) -> str:
    current = str(update.get("current", "")).strip()
    latest = str(update.get("latest", "")).strip()
    release_url = f"https://github.com/lu-zero/cargo-c/releases/tag/{latest}"
    compare_url = f"https://github.com/lu-zero/cargo-c/compare/{current}...{latest}"
    header = f"Links: [cargo-c {latest} release]({release_url}) · [Compare `{current}...{latest}`]({compare_url})"
    try:
        rel_payload = gh_api(f"repos/lu-zero/cargo-c/releases/tags/{latest}")
        raw_body = str(rel_payload.get("body") or "") if isinstance(rel_payload, dict) else ""
        if raw_body.strip():
            return truncate_markdown(f"{header}\n\n{sanitize_external_markdown(raw_body)}", max_chars)
    except Exception:
        pass
    try:
        cmp_payload = gh_api(f"repos/lu-zero/cargo-c/compare/{current}...{latest}")
        commits = cmp_payload.get("commits", []) if isinstance(cmp_payload, dict) else []
        if commits:
            lines = [f"**Commits ({len(commits)}; release body was empty):**"]
            lines.extend(_format_commit_bullet(c) for c in commits[:15] if isinstance(c, dict))
            if len(commits) > 15:
                lines.append(f"- _…and {len(commits) - 15} more commit(s)._")
            return truncate_markdown(f"{header}\n\n" + "\n".join(lines), max_chars)
        return truncate_markdown(f"{header}\n\n_Release body was empty and no commits were listed._", max_chars)
    except Exception as exc:
        err = sanitize_external_markdown(str(exc)).replace("\n", " ")[:180]
        return truncate_markdown(f"{header}\n\n_Could not fetch cargo-c changelog automatically (`{err}`)._", max_chars)


def _extract_mingw_entry(update: dict[str, Any], gh_api: GhApiFn, max_chars: int) -> str:
    current = str(update.get("current", "")).strip()
    latest = str(update.get("latest", "")).strip()
    compare_url = f"https://github.com/mingw-w64/mingw-w64/compare/{current}...{latest}"
    header = f"Links: [Compare `{current}...{latest}`]({compare_url})"
    try:
        payload = gh_api(f"repos/mingw-w64/mingw-w64/compare/{current}...{latest}")
        total = int(payload.get("total_commits") or 0) if isinstance(payload, dict) else 0
        commits = payload.get("commits", []) if isinstance(payload, dict) else []
        if total == 0:
            total = len(commits)
        relevant: list[dict[str, Any]] = []
        other: list[dict[str, Any]] = []
        for commit in commits:
            if not isinstance(commit, dict):
                continue
            _, title = _commit_first_line(commit)
            if _MINGW_RELEVANT_RE.search(title):
                relevant.append(commit)
            else:
                other.append(commit)
        chosen = (relevant + other)[:15]
        sections = [header, f"Total commits reported: **{total}**."]
        if chosen:
            lines = [f"**Selected commits (prioritizing crt/headers/winpthreads/clang, up to 15):**"]
            lines.extend(_format_commit_bullet(c) for c in chosen)
            if total > len(chosen):
                lines.append(f"- _…and {total - len(chosen)} more commit(s)._")
            sections.append("\n".join(lines))
        return truncate_markdown("\n\n".join(sections), max_chars)
    except Exception as exc:
        err = sanitize_external_markdown(str(exc)).replace("\n", " ")[:180]
        return truncate_markdown(f"{header}\n\n_Could not fetch MinGW-w64 compare summary automatically (`{err}`)._", max_chars)


def _escape_html_text(value: str) -> str:
    return value.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def render_changelog_section(
    updates: list[dict[str, Any]],
    lock: dict[str, Any] | None = None,
    *,
    gh_api: GhApiFn | None = None,
    fetch_url: FetchUrlFn | None = None,
    max_component_chars: int = DEFAULT_MAX_COMPONENT_CHARS,
    max_total_chars: int = DEFAULT_MAX_TOTAL_CHARS,
) -> str:
    """Render a sanitized, collapsible upstream changelog section for toolchain-watch issues."""
    if not updates:
        return ""
    api = gh_api or _default_gh_api
    ordered = sorted(
        (dict(item) for item in updates if isinstance(item, dict)),
        key=lambda item: (str(item.get("component", "")), str(item.get("severity", "")), str(item.get("latest", ""))),
    )
    if not ordered:
        return ""

    blocks: list[str] = [
        CHANGELOG_START,
        CHANGELOG_HEADER,
        "",
        "_Best-effort rule-based summary from upstream releases/commits "
        "(`@mentions`, `#issue` references, and GitHub PR/issue URLs are neutralized "
        "to avoid accidental pings or cross-repo links)._",
    ]

    for item in ordered:
        component = str(item.get("component", "toolchain")).strip()
        current = str(item.get("current", "")).strip()
        latest = str(item.get("latest", "")).strip()
        callout = ""

        if component == "Rust stable":
            callout, details_body = _extract_rust_entry(item, lock, api, fetch_url, max_component_chars)
        elif component == "LLVM/Clang current major":
            details_body = _extract_llvm_minor_entry(item, lock, api, max_component_chars)
        elif component == "LLVM/Clang major":
            details_body = _extract_llvm_major_entry(item, api, max_component_chars)
        elif component == "mpv-winbuild-cmake toolchain definitions":
            details_body = _extract_recipe_entry(item, api, max_component_chars)
        elif component == "mpv-winbuild-cmake Clang major":
            details_body = (
                "Upstream `toolchain/llvm/llvm.cmake` updated `clang_version`.\n\n"
                "Links: [toolchain/llvm/llvm.cmake]"
                "(https://github.com/shinchiro/mpv-winbuild-cmake/blob/master/toolchain/llvm/llvm.cmake)"
            )
        elif component == "cargo-c":
            details_body = _extract_cargo_c_entry(item, api, max_component_chars)
        elif component == "MinGW-w64":
            details_body = _extract_mingw_entry(item, api, max_component_chars)
        elif component == "Toolchain build definition":
            details_body = (
                "Local `docker/Dockerfile.toolchain` or `scripts/build-toolchain.sh` changed relative to "
                "`definition_sha256` in `toolchain.lock.json`. Inspect `git log` for details."
            )
        else:
            details_body = sanitize_external_markdown(str(item.get("details") or "No changelog extractor configured."))

        if callout:
            blocks.append("")
            blocks.append(f"> **Rust nightly check:** {callout}")

        summary = (
            f"<summary><strong>{_escape_html_text(component)}</strong> "
            f"(<code>{_escape_html_text(current)}</code> → <code>{_escape_html_text(latest)}</code>)</summary>"
        )
        blocks.append("")
        blocks.append("<details>")
        blocks.append(summary)
        blocks.append("")
        blocks.append(details_body)
        blocks.append("")
        blocks.append("</details>")

    blocks.append(CHANGELOG_END)
    rendered = "\n".join(blocks)
    if len(rendered) > max_total_chars:
        base_suffix = "\n\n_…changelog section truncated to stay within GitHub Issue limits._"
        close_suffix = "\n</details>"
        overhead = len(CHANGELOG_END) + len(base_suffix) + len(close_suffix) + 12
        trimmed = truncate_markdown(
            rendered[: -len(CHANGELOG_END)].rstrip(),
            max(0, max_total_chars - overhead),
            suffix="",
        ).rstrip()
        needs_close = trimmed.count("<details>") > trimmed.count("</details>")
        suffix = base_suffix + (close_suffix if needs_close else "")
        rendered = f"{trimmed}{suffix}\n{CHANGELOG_END}"
    return rendered

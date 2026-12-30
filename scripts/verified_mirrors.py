#!/usr/bin/env python3
"""Pin approved mirrors and isolate download failover to a verified Git target."""

from __future__ import annotations

import argparse
import http.client
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import NamedTuple
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


class Mirror(NamedTuple):
    project: str
    url: str

    @property
    def origin(self) -> str:
        return f"https://codeberg.org/{self.project}.git"


# Only package names and full SHAs cross the job boundary. Never take a URL
# from a workflow output, an API response, or a previous release.
MIRRORS = {
    "mujs": Mirror("ccxvii/mujs", "https://github.com/ArtifexSoftware/mujs.git"),
}


def _read_api_once(url: str):
    request = Request(url, headers={"Accept": "application/json", "Cache-Control": "no-cache"})
    with urlopen(request, timeout=15) as response:
        data = response.read(65537)
        if response.geturl() != url or len(data) > 65536:
            raise ValueError("unexpected Codeberg API response")
        return json.loads(data)


def _read_api(url: str):
    """Retry a transient transport error once, never an invalid verification response."""
    try:
        return _read_api_once(url)
    except HTTPError as exc:
        if exc.code not in {408, 502, 503, 504}:
            raise
    except (TimeoutError, ConnectionError, http.client.IncompleteRead):
        pass
    except URLError as exc:
        if not isinstance(exc.reason, (TimeoutError, ConnectionError)):
            raise
    print("[mirror] transient Codeberg API failure, retrying in 2s", file=sys.stderr)
    time.sleep(2)
    return _read_api_once(url)


def codeberg_head(source: Mirror) -> str:
    endpoint = f"https://codeberg.org/api/v1/repos/{source.project}"
    repo = _read_api(endpoint)
    if not isinstance(repo, dict) or repo.get("full_name") != source.project:
        raise ValueError("unexpected Codeberg repository")
    branch = repo.get("default_branch")
    if not isinstance(branch, str) or not re.fullmatch(r"[\w.-]+(?:/[\w.-]+)*", branch) or ".." in branch:
        raise ValueError("invalid Codeberg default branch")
    refs = _read_api(f"{endpoint}/git/refs/heads/{branch}")
    if not isinstance(refs, list) or not refs:
        raise ValueError("invalid Codeberg refs")
    matches = [r.get("object") for r in refs if isinstance(r, dict) and r.get("ref") == f"refs/heads/{branch}"]
    if len(matches) != 1 or not isinstance(matches[0], dict) or matches[0].get("type") != "commit":
        raise ValueError("missing or ambiguous Codeberg HEAD")
    sha = matches[0].get("sha")
    if not isinstance(sha, str) or not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise ValueError("invalid Codeberg commit")
    return sha


def parse_pins(raw: str) -> dict[str, str]:
    pins = json.loads(raw)
    if not isinstance(pins, dict) or any(
        name not in MIRRORS or not isinstance(sha, str) or not re.fullmatch(r"[0-9a-f]{40}", sha)
        for name, sha in pins.items()
    ):
        raise ValueError("invalid verified mirror pins")
    return pins


def apply_pins(repo: Path, pins: dict[str, str]) -> None:
    for name, sha in pins.items():
        source = MIRRORS[name]
        path = repo / "packages" / f"{name}.cmake"
        text = path.read_text(encoding="utf-8")
        # Refuse recipe drift, including a new branch, a shallow clone or a
        # custom update step that might move the checkout off the verified SHA.
        if (re.findall(r"ExternalProject_Add\(\s*([^\s)]+)", text) != [name]
                or re.search(r"(?m)^[ \t]*GIT_(?:TAG|RESET|SHALLOW)\b", text)
                or re.findall(r"(?m)^[ \t]*UPDATE_COMMAND[ \t]+(.*)$", text) != ['""']
                or re.findall(r"(?m)^[ \t]*GIT_REPOSITORY[ \t]+(.*)$", text) != [source.origin]):
            raise ValueError(f"{name}: expected an unpinned {source.origin} checkout with updates disabled")
        text = re.sub(
            r"(?m)^([ \t]*)GIT_REPOSITORY[ \t]+.*$",
            rf"\g<1>GIT_REPOSITORY {source.url}\n\g<1>GIT_TAG {sha}", text, count=1,
        )
        path.write_text(text, encoding="utf-8", newline="\n")
        print(f"[mirror] {name} pinned to {source.url} @ {sha}")


TRANSPORT_ERROR = re.compile(
    r"HTTP (?:408|429|5\d\d)\b|returned error: (?:408|429|5\d\d)\b|"
    r"could not resolve host|failed to connect|connection (?:reset|timed out)|"
    r"operation (?:too slow|timed out)|early EOF|remote end hung up unexpectedly",
    re.IGNORECASE,
)


def prefetch(build: Path, pins: dict[str, str]) -> int:
    """Run only the existing download edge. Ninja reuses its stamp during the main build."""
    for name, sha in pins.items():
        source = MIRRORS[name]
        command = ["ninja", "-C", str(build), f"{name}-download"]
        log = build / "packages" / f"{name}-prefix/src/{name}-stamp/{name}-download-err.log"
        previous = log.stat().st_mtime_ns if log.is_file() else None
        env = os.environ.copy()
        env.setdefault("GIT_HTTP_LOW_SPEED_LIMIT", "1")
        limit = env.get("GIT_HTTP_LOW_SPEED_TIME", "")
        if not limit.isdecimal() or not 0 < int(limit) <= 25:
            env["GIT_HTTP_LOW_SPEED_TIME"] = "25"
        print(f"[mirror] {name}: fetching verified commit {sha} from {source.url}", flush=True)
        first = subprocess.run(command, env=env, capture_output=True, check=False)
        if first.returncode == 0:
            continue
        # Never retry a checkout mismatch, patch failure, or stale download log.
        error = ""
        if log.is_file() and log.stat().st_mtime_ns != previous:
            error = log.read_text(encoding="utf-8", errors="replace")
        # CMake may record several clone attempts in one log. An earlier
        # network error must not mask a later invalid ref or permanent denial.
        last_attempt = error.rsplit("Cloning into ", 1)[-1]
        reason = TRANSPORT_ERROR.search(last_attempt)
        if not reason:
            print((first.stdout + first.stderr).decode("utf-8", errors="replace"), end="")
            return first.returncode
        # Both endpoints were verified against the same SHA. Redirect only
        # this subprocess, leaving the recipe, pins and Git config unchanged.
        index = int(env.get("GIT_CONFIG_COUNT", "0"))
        env[f"GIT_CONFIG_KEY_{index}"] = f"url.{source.origin}.insteadOf"
        env[f"GIT_CONFIG_VALUE_{index}"] = source.url
        env["GIT_CONFIG_COUNT"] = str(index + 1)
        print(f"[mirror] {name}: {reason[0]}, retrying {source.origin} at {sha}", flush=True)
        retry = subprocess.run(command, env=env, check=False)
        if retry.returncode:
            return retry.returncode
        print(f"[mirror] {name}: pinned download recovered via origin", flush=True)
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prefetch", action="store_true", help="Download verified targets from a configured Ninja tree")
    parser.add_argument("directory", type=Path)
    parser.add_argument("pins", type=parse_pins)
    args = parser.parse_args()
    if args.prefetch:
        sys.exit(prefetch(args.directory, args.pins))
    apply_pins(args.directory, args.pins)

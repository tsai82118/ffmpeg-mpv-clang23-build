#!/usr/bin/env python3
"""Verify Codeberg HEAD independently of Git transport and pin an approved mirror."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
from typing import NamedTuple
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


def _read_api(url: str):
    request = Request(url, headers={"Accept": "application/json", "Cache-Control": "no-cache"})
    with urlopen(request, timeout=15) as response:
        data = response.read(65537)
        if response.geturl() != url or len(data) > 65536:
            raise ValueError("unexpected Codeberg API response")
        return json.loads(data)


def codeberg_head(source: Mirror) -> str:
    endpoint = f"https://codeberg.org/api/v1/repos/{source.project}"
    repo = _read_api(endpoint)
    if not isinstance(repo, dict) or repo.get("full_name") != source.project:
        raise ValueError("unexpected Codeberg repository")
    branch = repo.get("default_branch")
    if not isinstance(branch, str) or not re.fullmatch(r"[\w.-]+(?:/[\w.-]+)*", branch) or ".." in branch:
        raise ValueError("invalid Codeberg default branch")
    refs = _read_api(f"{endpoint}/git/refs/heads/{branch}")
    if not isinstance(refs, list):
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
            lambda m: f"{m[1]}GIT_REPOSITORY {source.url}\n{m[1]}GIT_TAG {sha}", text, count=1,
        )
        path.write_text(text, encoding="utf-8", newline="\n")
        print(f"[mirror] {name} pinned to {source.url} @ {sha}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path)
    parser.add_argument("pins", type=parse_pins)
    args = parser.parse_args()
    apply_pins(args.repo, args.pins)

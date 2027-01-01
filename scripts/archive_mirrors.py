#!/usr/bin/env python3
"""Verified GNU release archives for CMake ExternalProject (no Git changes)."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time

# Only literal HTTPS URLs, safe path components and pinned SHA-256 archives.
GNU = re.compile(r"https://ftp\.gnu\.org/(?:pub/)?gnu/"
                 r"((?:[A-Za-z0-9][A-Za-z0-9._+-]*/)+[A-Za-z0-9][A-Za-z0-9._+-]*"
                 r"\.(?:tar\.(?:xz|gz|bz2|zst)|tgz|zip))")
MIRRORS = ("mirrors.kernel.org", "mirror.csclub.uwaterloo.ca")
COOLDOWN = 300
# Match only simple, standalone recipe blocks. Leave custom commands,
# alternate URLs, authentication and explicit transport policies intact.
PROJECT = re.compile(r"(?ms)^ExternalProject_Add\(([A-Za-z0-9_][\w.+-]{0,95})[ \t]*\n(.*?)^\)[ \t]*$", re.ASCII)
SOURCE = re.compile(r'(?m)^([ \t]+)URL[ \t]+("?)(https://\S+?)\2[ \t]*\n'
                    r'[ \t]+URL_HASH[ \t]+("?)SHA256=([0-9a-fA-F]{64})\4[ \t]*$')
CUSTOM = re.compile(r"(?<!\S)(?:DOWNLOAD_(?!DIR\b)\w+|HTTP_\w+|TLS_\w+|NETRC\w*|"
                    r"TIMEOUT|INACTIVITY_TIMEOUT|GIT_REPOSITORY|URL_MD5|GIT_TAG)\b")


def patch(text, helper):
    def replace(match):
        package, body = match.groups()
        source = SOURCE.search(body)
        if (not source or not GNU.fullmatch(source[3]) or CUSTOM.search(body)
                or len(re.findall(r"(?m)^\s*URL(?:_HASH)?\b", body)) != 2):
            return match[0]
        url, digest = source[3], source[5].lower()
        # The digest also invalidates the fetch byproduct on a recipe update.
        dest = f'${{CMAKE_CURRENT_BINARY_DIR}}/ci-archives/{package}/{digest}/{url.rsplit("/", 1)[1]}'
        begin = match.start(2) - match.start() + source.start(3)
        block = match[0][:begin] + dest + match[0][begin + len(url):]
        return block + f"""
ExternalProject_Add_Step({package} archive
    COMMAND python3 -B "{helper}" fetch "{package}" "{url}" "{digest}" "{dest}"
    DEPENDS "{helper}"
    BYPRODUCTS "{dest}"
    DEPENDEES mkdir
    DEPENDERS download
    INDEPENDENT TRUE
    LOG 1
)"""
    return PROJECT.sub(replace, text)


def apply(directory):
    helper = Path(__file__).resolve().as_posix()
    changed = 0
    for path in sorted(directory.glob("*.cmake")):
        if path.is_symlink():
            continue
        original = path.read_text(encoding="utf-8")
        if "ftp.gnu.org/" not in original:
            continue
        updated = patch(original, helper)
        if original != updated:
            path.write_text(updated, encoding="utf-8", newline="\n")
            changed += 1
    print(f"[archive-mirror] patched_recipes={changed}")


def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def transfer(url, path):
    # One bounded attempt per configured source. No implicit curl config, credentials or HTTP downgrade.
    try:
        proc = subprocess.run(
            ["curl", "-q", "--silent", "--fail", "--location", "--max-redirs", "4",
             "--proto", "=https", "--proto-redir", "=https", "--connect-timeout", "12",
             "--max-time", "90", "--speed-limit", "1", "--speed-time", "30",
             "--output", str(path), "--write-out", "%{http_code}", url],
            capture_output=True, timeout=95, check=False,
        )
    except subprocess.TimeoutExpired:
        return "timeout-28"
    except OSError:
        return "local-error"
    if proc.returncode == 0:
        return "ok"
    if proc.returncode == 22 and re.fullmatch(rb"[45]\d\d", proc.stdout):
        return "http-" + proc.stdout.decode("ascii")
    return {6: "dns-6", 7: "connect-7", 23: "local-error", 28: "timeout-28",
            35: "tls-35", 60: "tls-60"}.get(proc.returncode, f"curl-{proc.returncode}")


def fetch(package, url, digest, dest):
    match = GNU.fullmatch(url)
    if not match or not re.fullmatch("[a-f0-9]{64}", digest) or not re.fullmatch(
            r"[A-Za-z0-9_][A-Za-z0-9_.+-]{0,95}", package):
        raise ValueError("invalid pinned GNU source")
    trace = os.environ.get("CI_THINLTO_TRACE")
    attempts = []

    def finish(result):
        detail = ",".join(attempts) or "local"
        if trace:
            try:
                with open(trace, "a", encoding="ascii") as stream:
                    stream.write(f"archive {package} {result} {detail}\n")
            except OSError:
                pass
        if result == "failed":
            print(f"ERROR: archive {package} failed {detail}", file=sys.stderr)
            return 1
        return 0

    try:
        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.is_file() and not dest.is_symlink() and sha256(dest) == digest:
            return finish("cached")
        candidates = [("ftp.gnu.org", url)] + [(h, f"https://{h}/gnu/{match[1]}") for h in MIRRORS]
        # Defer cooling hosts until healthy alternatives have been tried.
        # Independent marker files avoid read-modify-write races between jobs.
        ready, deferred = [], []
        for host, address in candidates:
            marker = Path(f"{trace}.archive-{host}") if trace else None
            try:
                cooling = marker and 0 <= time.time() - marker.stat().st_mtime < COOLDOWN
            except OSError:
                cooling = False
            if cooling:
                attempts.append(f"{host}=cooldown")
            (deferred if cooling else ready).append((host, address, marker))
        for host, address, marker in ready + deferred:
            with tempfile.TemporaryDirectory(dir=dest.parent) as temp:
                part = Path(temp) / "download"
                reason = transfer(address, part)
                if reason == "ok":
                    if sha256(part) == digest:
                        os.replace(part, dest)
                        attempts.append(f"{host}=verified")
                        return finish("primary" if host == "ftp.gnu.org" else "recovered")
                    reason = "sha256-mismatch"
                attempts.append(f"{host}={reason}")
                if reason == "local-error":
                    break
                if marker and (reason in {"timeout-28", "connect-7", "dns-6", "http-429", "http-408",
                                          "curl-52", "curl-56"} or reason.startswith("http-5")):
                    try:
                        marker.touch()
                    except OSError:
                        pass
    except OSError:
        attempts.append("local=io-error")
    return finish("failed")


if __name__ == "__main__":
    if sys.argv[1] == "apply":
        apply(Path(sys.argv[2]))
    elif sys.argv[1] == "fetch":
        sys.exit(fetch(*sys.argv[2:5], Path(sys.argv[5])))
    else:
        sys.exit("expected apply or fetch")

"""Reconcile a dated draft against a verified local release, then publish once."""
import hashlib
import json
import os
import re
import subprocess
import time
from email.utils import parsedate_to_datetime
from pathlib import Path

from build_diagnostics import publication_event

ARCHES = ["x86-64", "x86-64-v3"]
BACKOFF = (2, 5, 10)


class Failure(Exception):
    def __init__(self, detail, rc=1, status=None, retry_after=None):
        super().__init__(detail)
        self.rc, self.status, self.retry_after = rc, status, retry_after


def require(condition, reason):
    if not condition:
        raise Failure(reason)


def retry_delay(status, rc, headers):
    exhausted = headers.get("x-ratelimit-remaining") == "0"
    delay = headers.get("retry-after")
    if status == 403 and not (delay or exhausted):
        return None
    if status >= 400 and status not in (403, 429) and not 500 <= status < 600:
        return None
    if status < 400 and rc not in (6, 7, 18, 28, 52, 55, 56, 92):
        return None
    try:
        if delay:
            return int(delay) if delay.isdigit() else parsedate_to_datetime(delay).timestamp() - time.time()
        if exhausted:
            return int(headers["x-ratelimit-reset"]) - time.time() + 1
        return 0
    except (ValueError, KeyError, TypeError, OverflowError):
        return None


def request(method, path, deadline, *, data=None, upload=None, optional=False):
    remaining = deadline - time.monotonic()
    require(remaining > 1, "Publication deadline exceeded")
    host = "uploads" if upload else "api"
    url = f"https://{host}.github.com/repos/{os.environ['GH_REPOSITORY']}/{path}"
    # No automatic retry or redirect. Keep authorization off the command line.
    cmd = ["curl", "--disable", "--silent", "--show-error", "--fail-with-body",
           "--include", "--suppress-connect-headers", "--max-time", str(int(remaining)),
           "--connect-timeout", "15", "--header", "@-", "--header", "Expect:",
           "--request", method, url]
    if upload:
        cmd.extend(["--header", "Content-Type: application/octet-stream", "--upload-file", str(upload)])
    elif data is not None:
        cmd.extend(["--header", "Content-Type: application/json", "--data-binary", json.dumps(data)])
    auth = f"Authorization: Bearer {os.environ['GH_TOKEN']}\n".encode()
    result = subprocess.run(cmd, input=auth, capture_output=True)
    head, _, body = result.stdout.partition(b"\r\n\r\n")
    lines = head.decode("latin1").splitlines()
    status = int(lines[0].split()[1]) if lines else 0
    headers = {k.lower(): v.strip() for k, _, v in (line.partition(":") for line in lines[1:])}
    if optional and status == 404 and result.returncode == 22:
        return None
    if result.returncode or not 200 <= status < 300:
        rc = result.returncode or 1
        raise Failure(result.stderr.decode(errors="replace") or "Unexpected HTTP response",
                      rc if rc > 0 else 128 - rc, status, retry_delay(status, rc, headers))
    try:
        return json.loads(body)
    except ValueError:
        raise Failure("Incomplete API response", status=status, retry_after=0) from None


def manifest(root, stamp, sha):
    rev = json.loads((root / "revisions.json").read_bytes())
    require(rev["repo_sha"] == sha and sorted(rev["patched_heads_by_arch"]) == ARCHES,
            "Builder or architecture mismatch in revisions.json")
    names = {"revisions.json", "SHA256SUMS.txt"}
    for arch in ARCHES:
        for package in ("ffmpeg", "mpv"):
            name = f"build-report-{package}-{arch}.json"
            names.update([name, f"{package}-gpl-win64-clang-{arch}-cfg-{stamp}.zip"])
            report = json.loads((root / name).read_bytes())
            expected = dict(Package=package, GccArch=arch, License="gpl",
                            ToolchainDigest=rev["toolchain_digest"], FFmpegCommit=rev["ffmpeg_commit"],
                            RecipeCommit=rev["recipe_commit"])
            require(expected.items() <= report.items(), f"Identity mismatch in {name}")
    require({p.name for p in root.iterdir()} == names, "Unexpected release file set")
    files = {}
    for name in sorted(names):
        path = root / name
        require(path.is_file() and not path.is_symlink() and path.stat().st_size, f"Invalid {name}")
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
        files[name] = (path.stat().st_size, "sha256:" + digest.hexdigest())
    checksums = (root / "SHA256SUMS.txt").read_text(encoding="utf-8")
    require(sorted(checksums.splitlines()) == sorted(
        f"{digest[7:]}  {name}" for name, (_, digest) in files.items() if name != "SHA256SUMS.txt"
    ), "SHA256SUMS.txt does not match local assets")
    return files, checksums


class Publisher:
    def __init__(self):
        self.phase = "preflight"
        self.deadline = time.monotonic() + 720
        self.release_id = None
        self.pending_write = False

    def prepare(self, root, notes):
        self.root = root
        stamp, self.sha = os.environ["BUILD_STAMP"], os.environ["GH_SHA"]
        self.tag = "build-" + stamp
        require(re.fullmatch(r"[0-9]{8}-[0-9]{4}", stamp) and
                re.fullmatch(r"[0-9a-f]{40}([0-9a-f]{24})?", self.sha) and
                re.fullmatch(r"[\w.-]+/[\w.-]+", os.environ["GH_REPOSITORY"]) and
                os.environ["GITHUB_RUN_ID"].isdigit(), "Invalid release identity")
        require(sorted(json.loads(os.environ["MATRIX_JSON"])) == ARCHES and
                os.environ["UPSTREAM_RESULTS"] == "success success success",
                "Latest requires both builds and successful upstream and Windows verification")
        checkout = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True)
        if checkout.returncode:
            raise Failure(checkout.stderr, checkout.returncode)
        require(checkout.stdout.strip() == self.sha, "Release checkout differs from the workflow commit")
        self.files, checksums = manifest(root, stamp, self.sha)
        body = notes.read_text(encoding="utf-8")
        require(self.sha in body and stamp in body and checksums in body, "Release notes mismatch")
        marker = f"<!-- run={os.environ['GITHUB_RUN_ID']} manifest={self.files['SHA256SUMS.txt'][1]} -->"
        self.identity = dict(tag_name=self.tag, target_commitish=self.sha, prerelease=False,
                             name=f"Clang 23 GPLv3 Build ({stamp})", body=body.rstrip() + "\n\n" + marker)

    def api(self, phase, method, path, **kwargs):
        self.phase = phase
        self.pending_write = method != "GET"
        result = request(method, path, self.deadline, **kwargs)
        self.pending_write = False
        return result

    def pinned(self):
        ref = self.api("read-tag", "GET", "git/ref/tags/" + self.tag, optional=True)
        if ref is None:
            return False
        require(ref["ref"] == "refs/tags/" + self.tag and ref["object"]["type"] == "commit"
                and ref["object"]["sha"] == self.sha, "Existing tag differs from workflow commit")
        return True

    def find(self):
        # The authenticated list includes drafts, unlike a public tag lookup.
        found = []
        for page in range(1, 21):
            rows = self.api("find-draft", "GET", f"releases?per_page=100&page={page}")
            require(isinstance(rows, list), "Invalid release list")
            for row in rows:
                tag = row["tag_name"]
                if tag == self.tag:
                    found.append(row)
                elif re.fullmatch(r"build-\d{8}-\d{4}", tag) and not row["draft"]:
                    require(tag < self.tag, "A newer dated release exists")
            if len(rows) < 100:
                require(len(found) <= 1, "Duplicate releases for tag")
                return found[0] if found else None
        raise Failure("Could not establish unique draft identity")

    def check(self, row):
        require(type(row["id"]) is int and row["id"] > 0 and
                self.release_id in (None, row["id"]) and type(row["draft"]) is bool,
                "Invalid or changed release ID/state")
        for key, value in self.identity.items():
            actual = row[key].replace("\r\n", "\n") if key == "body" else row[key]
            require(actual == value, f"Release {key} mismatch")
        self.release_id = row["id"]

    def missing(self):
        assets = self.api("read-assets", "GET", f"releases/{self.release_id}/assets?per_page=100")
        require(isinstance(assets, list), "Invalid asset list")
        missing = set(self.files)
        for asset in assets:
            name = asset["name"]
            require(name in missing, "Unknown or duplicate remote asset")
            require(asset["state"] == "uploaded" and
                    (asset["size"], asset["digest"]) == self.files[name], f"Unverified upload for {name}")
            missing.remove(name)
        return sorted(missing)

    def inspect_exhausted_write(self):
        """One read-only snapshot for recovery. Never replace the original error."""
        try:
            pinned = self.pinned()
            row = self.find()
            if row is None:
                return f"tag_present={pinned} release absent"
            self.check(row)
            missing = self.missing()
            if row["draft"]:
                return f"tag_present={pinned} draft missing={len(missing)}"
            self.check(self.api("verify-latest", "GET", "releases/latest"))
            return f"tag_present={pinned} Latest missing={len(missing)}"
        except (Failure, OSError, ValueError, TypeError, KeyError, AttributeError, IndexError):
            return "remote state could not be verified"

    def reconcile(self):
        pinned = self.pinned()
        row = self.find()
        if row is None:
            require(not pinned and self.release_id is None, "Ref without matching release or lost draft")
            row = self.api("create-draft", "POST", "releases",
                           data=dict(self.identity, draft=True, make_latest="false"))
            require(row["draft"] is True, "Expected draft")
        self.check(row)
        path = f"releases/{self.release_id}"
        missing = self.missing()
        if row["draft"]:
            for name in missing:
                self.api("upload-" + name, "POST", f"{path}/assets?name={name}", upload=self.root / name)
            draft = self.api("verify-draft", "GET", path)
            self.check(draft)
            require(draft["draft"], "Draft changed during upload")
            require(not self.missing(), "Incomplete remote manifest")
            if not pinned and not self.pinned():
                self.api("create-tag", "POST", "git/refs",
                         data=dict(ref="refs/tags/" + self.tag, sha=self.sha))
            require(self.pinned(), "Missing release tag")
            current = self.find()
            require(current is not None, "Lost release before publish")
            self.check(current)
            if current["draft"]:
                self.api("publish", "PATCH", path, data=dict(draft=False, make_latest="true"))
        else:
            require(pinned and not missing, "Incomplete published release")
        require(self.pinned(), "Missing published tag")
        latest = self.api("verify-latest", "GET", "releases/latest")
        self.check(latest)
        require(latest["draft"] is False and not self.missing(), "Latest is draft or incomplete")

    def run(self, root, notes, output):
        for attempt in range(1, len(BACKOFF) + 2):
            try:
                if attempt == 1:
                    self.prepare(root, notes)
                self.reconcile()
                self.phase = "cleanup-gate"
                with output.open("a", encoding="utf-8") as stream:
                    stream.write("verified=true\n")
                print(f"Verified Latest {self.tag} with {len(self.files)} assets on attempt {attempt}")
                return 0
            except Failure as exc:
                error = exc
            except (OSError, ValueError, TypeError, KeyError, AttributeError, IndexError) as exc:
                error = Failure(f"Invalid publication input or response ({type(exc).__name__})")
            phase, detail = self.phase, str(error)
            delay = max(error.retry_after or 0, BACKOFF[attempt - 1] if attempt <= len(BACKOFF) else 0)
            can_read = error.retry_after is not None and time.monotonic() + delay + 1 < self.deadline
            retry = can_read and attempt <= len(BACKOFF)
            if self.pending_write and can_read and not retry:
                time.sleep(delay)
                detail = f"{self.inspect_exhausted_write()}. {detail}"
            publication_event(phase, attempt, error.status, error.rc, detail, warning=retry)
            if not retry:
                return error.rc
            time.sleep(delay)


if __name__ == "__main__":
    raise SystemExit(Publisher().run(Path("/tmp/release-assets"), Path("/tmp/release-notes.md"),
                                     Path(os.environ["GITHUB_OUTPUT"])))

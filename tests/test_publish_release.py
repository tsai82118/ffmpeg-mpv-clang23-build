"""Fault-inject GitHub responses at the curl boundary. Never touch GitHub."""
import hashlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import publish_release as pub


class PublicationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        self.root, self.notes, self.output, self.summary = (base / x for x in ("assets", "notes", "out", "summary"))
        self.root.mkdir()
        self.stamp = "20270102-0958"
        self.tag = "build-" + self.stamp
        env = patch.dict(os.environ, dict(GH_TOKEN="test-secret-abcdef", GH_REPOSITORY="owner/demo",
                         BUILD_STAMP=self.stamp, GITHUB_RUN_ID="53281497102", GITHUB_ACTIONS="true",
                         GITHUB_STEP_SUMMARY=str(self.summary), CI_RETRIES_LEFT="0",
                         MATRIX_JSON=json.dumps(pub.ARCHES), UPSTREAM_RESULTS="success success success"))
        env.start()
        self.addCleanup(env.stop)
        self.fixture(64)
        self.release = self.ref = None
        self.assets, self.writes, self.faults = [], [], {}
        self.latest_id = 42

    def fixture(self, length):
        self.head = os.environ["GH_SHA"] = "a" * length
        rev = dict(repo_sha=self.head, patched_heads_by_arch=dict.fromkeys(pub.ARCHES, {}),
                   toolchain_digest="sha256:" + "b" * 64, ffmpeg_commit="c"*40, recipe_commit="d"*40)
        (self.root / "revisions.json").write_text(json.dumps(rev))
        for arch in pub.ARCHES:
            for package in ("ffmpeg", "mpv"):
                report = dict(Package=package, GccArch=arch, License="gpl", ToolchainDigest=rev["toolchain_digest"],
                              FFmpegCommit=rev["ffmpeg_commit"], RecipeCommit=rev["recipe_commit"])
                (self.root / f"build-report-{package}-{arch}.json").write_text(json.dumps(report))
                (self.root / f"{package}-gpl-win64-clang-{arch}-cfg-{self.stamp}.zip").write_bytes(b"fixture")
        sums = "".join(f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.name}\n"
                       for p in self.root.iterdir() if p.name != "SHA256SUMS.txt")
        (self.root / "SHA256SUMS.txt").write_bytes(sums.encode())
        self.notes.write_text(self.head + self.stamp + "\n" + sums)

    def fake(self, cmd, **kwargs):
        if cmd[0] == "git":
            return subprocess.CompletedProcess(cmd, 0, self.head, "")
        self.assertNotIn(os.environ["GH_TOKEN"], str(cmd))
        self.assertIn(os.environ["GH_TOKEN"].encode(), kwargs["input"])
        self.assertNotIn("--retry", cmd)
        method, url = cmd[cmd.index("--request")+1:cmd.index("--request")+3]
        path = url.split("/repos/owner/demo/")[1]
        data = json.loads(cmd[cmd.index("--data-binary")+1]) if "--data-binary" in cmd else {}
        if method != "GET":
            self.writes.append((method, path))

        def response(value, code=200, headers=""):
            if not code:
                return subprocess.CompletedProcess(cmd, 56, b"", b"connection reset")
            raw = f"HTTP/2 {code}\r\n{headers}\r\n".encode() + json.dumps(value).encode()
            return subprocess.CompletedProcess(cmd, 22 if code >= 400 else 0, raw,
                                               b"curl: failure test-secret-abcdef ghp_supersecret")

        key = (method, path.split("?")[0])
        events = self.faults.get(key, [])
        fault = events.pop(0) if events else None
        if fault and not fault[0]:
            return response({}, *fault[1:])
        if path.startswith("git/ref/"):
            return response(self.ref, 200 if self.ref else 404)
        if path.startswith("releases?"):
            return response([self.release] if self.release else [])
        if path == "releases":
            self.assertIsNone(self.release)
            self.assertEqual(data["target_commitish"], self.head)
            self.assertTrue(data["draft"])
            self.release = dict(data, id=42)
        elif path == "git/refs":
            self.assertIsNone(self.ref)
            self.assertEqual(data, dict(ref="refs/tags/"+self.tag, sha=self.head))
            self.ref = dict(ref=data["ref"], object=dict(type="commit", sha=self.head))
        elif path.startswith("releases/42/assets?"):
            if method == "GET":
                return response(self.assets)
            self.assertTrue(url.startswith("https://uploads.github.com/"))
            asset = Path(cmd[cmd.index("--upload-file")+1])
            self.assertTrue(path.endswith("?name="+asset.name))
            self.assertNotIn(asset.name, [a["name"] for a in self.assets])
            self.assets.append(dict(name=asset.name, size=asset.stat().st_size, state="uploaded",
                                    digest="sha256:"+hashlib.sha256(asset.read_bytes()).hexdigest()))
        elif path == "releases/42":
            if method == "PATCH":
                self.assertEqual(self.ref["object"]["sha"], self.head)
                self.assertEqual(len(self.assets), 10)
                self.assertEqual(data, dict(draft=False, make_latest="true"))
                self.release.update(data)
        elif path == "releases/latest":
            return response(dict(self.release, id=self.latest_id))
        else:
            self.fail(path)
        return response({}, *fault[1:]) if fault else response(self.release)

    def execute(self, expected):
        self.output.unlink(missing_ok=True)
        with patch.object(pub.subprocess, "run", self.fake), patch.object(pub.time, "sleep") as sleep, \
                redirect_stdout(io.StringIO()) as console:
            rc = pub.Publisher().run(self.root, self.notes, self.output)
        self.assertEqual(rc, expected, console.getvalue())
        if expected:
            self.assertFalse(self.output.exists())
            self.assertIn("::error title=Release blocked", console.getvalue())
            self.assertIn("before build artifacts expire", " ".join(self.summary.read_text().split()))
        else:
            self.assertEqual(self.output.read_text().strip(), "verified=true")
        self.console = console.getvalue()
        return [c.args[0] for c in sleep.call_args_list]

    def test_create_500_then_success(self):
        self.fixture(40)
        self.faults["POST", "releases"] = [(False, 500)]
        self.assertEqual(self.execute(0), [2])
        self.assertIn("::warning", self.console)
        for text in (self.console, self.summary.read_text()):
            for field in ("HTTP=500", "attempt=1", self.tag, "phase=create-draft", "53281497102", "curl"):
                self.assertIn(field, text)
            self.assertNotIn("test-secret", text)
            self.assertNotIn("ghp_supersecret", text)

    def test_exhaustion_and_permissions(self):
        self.faults["POST", "releases"] = [(False, 503)] * 4
        self.assertEqual(self.execute(22), [2, 5, 10, 0])
        self.assertEqual(len(self.writes), 4)
        self.assertIn("release absent", self.console)
        self.assertIn("attempt=4", self.console)
        for status in (401, 403, 422):
            self.faults["POST", "releases"] = [(False, status)]
            self.assertEqual(self.execute(22), [])

    def test_explicit_rate_limit_and_deadline(self):
        self.faults["POST", "releases"] = [(False, 429, "Retry-After: 900\r\n")]
        self.assertEqual(self.execute(22), [])
        self.faults["POST", "releases"] = [(False, 403, "Retry-After: 12\r\n")]
        self.assertEqual(self.execute(0), [12])

    def test_lost_responses_are_reconciled(self):
        for key in [("POST", "releases"), ("POST", "releases/42/assets"), ("PATCH", "releases/42")]:
            self.faults[key] = [(True, 0)]
        self.assertEqual(self.execute(0), [2, 5, 10])
        self.assertEqual(len(self.writes), 13)
        self.execute(0)
        self.assertEqual(len(self.writes), 13)

    def test_partial_restart_and_tag_failure(self):
        self.faults["POST", "releases/42/assets"] = [None, (False, 403)]
        self.execute(22)
        self.assertEqual(len(self.assets), 1)
        self.faults["POST", "git/refs"] = [(True, 502)]
        self.assertEqual(self.execute(0), [2])
        self.assertEqual(self.writes.count(("POST", "git/refs")), 1)

    def test_final_lost_write_is_read_only_until_rerun(self):
        self.faults["PATCH", "releases/42"] = [(False, 500)] * 3 + [(True, 0)]
        self.execute(56)
        self.assertIn("Latest missing=0", self.console)
        count = len(self.writes)
        self.execute(0)
        self.assertEqual(len(self.writes), count)

    def test_invalid_remote_identity_and_assets(self):
        self.faults["POST", "git/refs"] = [(False, 403)]
        self.execute(22)
        writes = len(self.writes)
        for key, value in [("size", 0), ("digest", "wrong"), ("state", "starter"), ("name", "extra")]:
            with patch.dict(self.assets[0], {key: value}):
                self.execute(1)
        with patch.dict(self.release, target_commitish="b"*64):
            self.execute(1)
        with patch.dict(os.environ, GITHUB_RUN_ID="123"):
            self.execute(1)
        self.ref = dict(ref="refs/tags/"+self.tag, object=dict(type="commit", sha="e"*64))
        self.execute(1)
        self.assertEqual(len(self.writes), writes)

    def test_post_publish_gate(self):
        self.latest_id = 43
        self.execute(1)
        self.latest_id = 42
        self.assets.pop()
        self.execute(1)
        self.assertEqual(len(self.writes), 13)

    def test_local_gate(self):
        for env in [dict(UPSTREAM_RESULTS="success success failure"), dict(MATRIX_JSON='["x86-64"]'),
                    dict(GH_SHA="b"*64)]:
            with patch.dict(os.environ, env):
                self.execute(1)
        next(self.root.glob("*.zip")).write_bytes(b"modified")
        self.execute(1)
        self.assertFalse(self.writes)


if __name__ == "__main__":
    unittest.main()

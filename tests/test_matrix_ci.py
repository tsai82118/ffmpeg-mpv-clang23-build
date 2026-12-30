#!/usr/bin/env python3
"""Offline integration of matrix pins and parallel ExternalProject statistics."""

import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from contextlib import redirect_stdout
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT / "overlays")]

import apply_build_limits as limits
import apply_compat_fixes as compat
import apply_full_lto_tiers as tiers
import build_metrics as metrics
import check_updates as updates
import upstream_pins as pins
import verified_mirrors as mirrors


@unittest.skipUnless(sys.platform == "linux" and shutil.which("cmake") and shutil.which("ninja"),
                     "requires Linux, CMake and Ninja")
class MatrixBuildTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.repo = self.root / "recipe"
        self.packages = self.repo / "packages"
        self.packages.mkdir(parents=True)
        self.build = self.root / "build"
        self.env = dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1",
                        GIT_AUTHOR_NAME="Fixture", GIT_AUTHOR_EMAIL="fixture@example.test",
                        GIT_COMMITTER_NAME="Fixture", GIT_COMMITTER_EMAIL="fixture@example.test")
        (self.repo / "CMakeLists.txt").write_text("""cmake_minimum_required(VERSION 3.20)
project(matrix NONE)
include(ExternalProject)
set(EXEC "${CMAKE_SOURCE_DIR}/exec.in")
set(MINGW_INSTALL_PREFIX "${CMAKE_BINARY_DIR}")
add_subdirectory(packages)
""")

    def execute(self, *args, fail=False):
        result = subprocess.run(args, cwd=self.root, env=self.env, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True, timeout=40, check=False)
        self.assertEqual(result.returncode == 0, not fail, result.stdout)
        return result.stdout

    def configure(self):
        self.execute("cmake", "-G", "Ninja", "-S", self.repo, "-B", self.build)

    def test_verified_download_survives_http_504_on_either_endpoint(self):
        requests = []

        class Unavailable(BaseHTTPRequestHandler):
            def do_GET(self):
                requests.append(self.path)
                self.send_response(504)
                self.end_headers()

            def log_message(self, *args):
                pass

        server = HTTPServer(("127.0.0.1", 0), Unavailable)
        self.addCleanup(server.server_close)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        down = f"http://127.0.0.1:{server.server_port}/mujs.git"
        origin = self.root / "upstream"
        self.execute("git", "init", "-q", "--object-format=sha1", "-b", "main", origin)
        self.execute("git", "-C", origin, "commit", "--allow-empty", "-qm", "verified")
        sha = self.execute("git", "-C", origin, "rev-parse", "HEAD").strip()
        self.execute("git", "-C", origin, "commit", "--allow-empty", "-qm", "newer")
        self.env.update(NO_PROXY="127.0.0.1", no_proxy="127.0.0.1", GIT_CONFIG_COUNT="0")
        for side, expected_requests in (("origin", False), ("mirror", True)):
            self.build = self.root / side
            requests.clear()
            source = SimpleNamespace(origin=down if side == "origin" else origin.as_uri(),
                                     url=down if side == "mirror" else origin.as_uri())
            (self.packages / "CMakeLists.txt").write_text(
                "set_property(DIRECTORY PROPERTY EP_STEP_TARGETS download)\ninclude(mujs.cmake)\n")
            (self.packages / "mujs.cmake").write_text(f"""
ExternalProject_Add(mujs
    GIT_REPOSITORY {source.origin}
    UPDATE_COMMAND ""
    LOG_DOWNLOAD 1
    PATCH_COMMAND ${{CMAKE_COMMAND}} -E touch <SOURCE_DIR>/patched
    CONFIGURE_COMMAND ""
    BUILD_COMMAND ""
    INSTALL_COMMAND ""
)
""")
            with (mock.patch.dict(mirrors.MIRRORS, mujs=source), mock.patch.dict(os.environ, self.env, clear=True)):
                mirrors.apply_pins(self.repo, {"mujs": sha})
                self.configure()
                self.assertEqual(mirrors.prefetch(self.build, {"mujs": sha}), 0)
            path = self.build / "packages/mujs-prefix/src/mujs"
            self.assertEqual(bool(requests), expected_requests)
            self.assertEqual(self.execute("git", "-C", path, "rev-parse", "HEAD").strip(), sha)
            self.assertFalse((path / "patched").exists())
            requests.clear()
            self.execute("ninja", "-C", self.build, "mujs")
            self.assertTrue((path / "patched").exists())
            self.assertFalse(requests, "the main build must reuse the successful download stamp")

    def test_pinned_git_am_survives_post_install_cleanup_and_snapshot(self):
        # Exercise the Run 35 failure with a different package, a local
        # mirror and a real git-am commit on top of a detached checkout.
        origin = self.root / "upstream"
        self.execute("git", "init", "-q", "--object-format=sha1", "-b", "main", origin)
        git = ("git", "-C", origin)
        (origin / "version").write_text("upstream\n")
        self.execute(*git, "add", "version")
        self.execute(*git, "commit", "-qm", "base")
        sha = self.execute(*git, "rev-parse", "HEAD").strip()
        (origin / "version").write_text("patched\n")
        self.execute(*git, "commit", "-qam", "package patch")
        (self.packages / "opus-1.patch").write_text(self.execute(*git, "format-patch", "-1", "--stdout"))
        source = SimpleNamespace(origin="https://upstream.invalid/opus.git", url=origin.as_uri())
        mirror = {"opus": sha}
        matrix = {**mirror, "ffmpeg": sha, "mpv": sha, pins.RECIPE: "a" * 40}
        (self.repo / "cmake").mkdir()
        # Minimal upstream template. The compatibility overlay must patch
        # the same reset condition used by the real postremovebuild step.
        (self.repo / "cmake/custom_steps.cmake").write_text(r"""
function(force_rebuild_git _name)
    get_property(git_tag TARGET ${_name} PROPERTY _EP_GIT_TAG)
    get_property(stamp_dir TARGET ${_name} PROPERTY _EP_STAMP_DIR)
    get_property(source_dir TARGET ${_name} PROPERTY _EP_SOURCE_DIR)
    file(WRITE ${stamp_dir}/reset_head.sh
"#!/bin/bash
set -e
if [[ ! -f \"${stamp_dir}/${_name}-patch\" || \"${stamp_dir}/${_name}-download\" -nt \"${stamp_dir}/${_name}-patch\" || ! -f \"${stamp_dir}/HEAD\" || \"$(cat ${stamp_dir}/HEAD)\" != \"$(git -C ${source_dir} rev-parse @{u})\" ]]; then
    git -C ${source_dir} reset --hard ${reset} -q
    git -C ${source_dir} rev-parse HEAD > ${stamp_dir}/HEAD
else
    git -C ${source_dir} reset --hard -q
fi")
    ExternalProject_Add_Step(${_name} write-head
        DEPENDERS patch
        INDEPENDENT TRUE
        WORKING_DIRECTORY <SOURCE_DIR>
        COMMAND bash -c "git rev-parse HEAD > ${stamp_dir}/HEAD"
    )
    ExternalProject_Add_Step(${_name} postremovebuild
        DEPENDEES install
        COMMAND ${CMAKE_COMMAND} -E rm -f <BINARY_DIR>/compiled
        COMMAND bash ${stamp_dir}/reset_head.sh
    )
endfunction()
""")
        (self.packages / "CMakeLists.txt").write_text("""
include(../cmake/custom_steps.cmake)
set_property(DIRECTORY PROPERTY EP_STEP_TARGETS download)
include(opus.cmake)
include(ffmpeg.cmake)
include(mpv.cmake)
""")
        (self.packages / "opus.cmake").write_text(f"""
ExternalProject_Add(opus
    GIT_REPOSITORY {source.origin}
    UPDATE_COMMAND ""
    PATCH_COMMAND bash "{compat.SAFE_PATCH_SCRIPT}" <SOURCE_DIR> ${{CMAKE_CURRENT_SOURCE_DIR}} opus
    CONFIGURE_COMMAND ""
    BUILD_COMMAND cmake -E touch <BINARY_DIR>/compiled
    INSTALL_COMMAND cmake -E copy <SOURCE_DIR>/version ${{CMAKE_BINARY_DIR}}/installed
)
force_rebuild_git(opus)
""")
        for target in ("ffmpeg", "mpv"):
            (self.packages / f"{target}.cmake").write_text(f"""
ExternalProject_Add({target}
    DEPENDS {"opus" if target == "ffmpeg" else "ffmpeg"}
    GIT_REPOSITORY {origin.as_uri()}
    UPDATE_COMMAND ""
    PATCH_COMMAND cmake -E true
    CONFIGURE_COMMAND ""
    BUILD_COMMAND ""
    INSTALL_COMMAND ""
)
""")
        src = self.build / "src"
        prefix = self.build / "packages/opus-prefix/src"
        stamp = prefix / "opus-stamp/HEAD"
        checkout = prefix / "opus"
        with (mock.patch.dict(os.environ, dict(self.env, ENABLE_EXTRA_CODECS="0"), clear=True),
              mock.patch.dict(mirrors.MIRRORS, opus=source),
              mock.patch.object(updates, "_query_remote_batch", side_effect=AssertionError("remote fallback"))):
            compat.patch_packages(self.packages)
            mirrors.apply_pins(self.repo, mirror)
            pins.apply(self.repo, updates.parse_packages(self.packages), matrix, matrix[pins.RECIPE], sha)
            self.assertEqual(limits.apply(self.repo), 1)
            self.assertEqual(tiers.patch_packages(self.repo, "gpl", ["opus"], [], False), 1)
            self.configure()
            self.assertEqual(mirrors.prefetch(self.build, mirror), 0)
            updates.verify_pins(self.repo, src, self.build, matrix[pins.RECIPE], mirror, matrix)
            self.assertFalse(stamp.exists())
            # A damaged write-head must stop the matrix guard
            # before git am, configure or build. Re-run the real write step.
            written = stamp.with_name("opus-write-head")
            self.execute("ninja", "-C", self.build, written.relative_to(self.build))
            stamp.write_text("0" * 40)
            error = self.execute("ninja", "-C", self.build, "opus", fail=True)
            self.assertIn("pre-patch stamp mismatch", error)
            self.assertFalse(stamp.with_name("opus-patch").exists())
            self.assertFalse((self.build / "installed").exists())
            written.unlink()
            self.execute("ninja", "-C", self.build, "-j4", "mpv")
            self.assertEqual((self.build / "installed").read_text(), "patched\n")
            self.assertFalse((prefix / "opus-build/compiled").exists())
            head = self.execute("git", "-C", checkout, "rev-parse", "HEAD").strip()
            self.assertNotEqual(head, sha)
            self.assertEqual(stamp.read_text().strip(), sha)
            updates.verify_pins(self.repo, src, self.build, matrix[pins.RECIPE], mirror, matrix)
            snapshot = self.build / "revisions.json"

            def save():
                return updates.save_snapshot(self.repo, src, snapshot, recipe_commit=matrix[pins.RECIPE],
                                             build_dir=self.build, mirror_pins=mirror, matrix_pins=matrix)

            self.assertEqual(save(), 0)
            data = json.loads(snapshot.read_text())
            self.assertEqual(data["upstream_commits"], matrix)
            self.assertEqual(data["patched_heads"], {"opus": head})
            self.assertEqual(len(data["committed_patch_sha256"]["opus"]), 64)
            snapshot.unlink()
            stamp.write_text(head)
            self.execute("bash", stamp.with_name("reset_head.sh"))
            self.assertEqual(stamp.read_text(), head, "cleanup must not manufacture evidence from the pin")
            with self.assertRaisesRegex(ValueError, "observed_base_sha=" + head):
                save()
            stamp.write_text(sha)
            unrelated = self.execute("git", "-C", checkout, "commit-tree", "HEAD^{tree}", "-m", "unrelated")
            self.execute("git", "-C", checkout, "checkout", "--detach", unrelated.strip())
            with self.assertRaisesRegex(ValueError, "ancestry.*observed_base_sha=" + sha):
                save()
            self.assertFalse(snapshot.exists())

    def test_branch_moves_between_builds_and_wrong_checkout_cannot_patch(self):
        origin = self.root / "origin"
        self.execute("git", "init", "-q", "--object-format=sha1", "-b", "main", origin)
        source = origin / "version"
        source.write_text("first")
        self.execute("git", "-C", origin, "add", "version")
        self.execute("git", "-C", origin, "commit", "-qm", "first")
        for target in ("ffmpeg", "mpv", "unused"):
            dep = "DEPENDS ffmpeg" if target == "mpv" else ""
            (self.packages / f"{target}.cmake").write_text(f"""
ExternalProject_Add({target}
    {dep}
    GIT_REPOSITORY {origin.as_uri()}
    GIT_TAG main
    GIT_SHALLOW TRUE
    UPDATE_COMMAND ""
    PATCH_COMMAND ${{CMAKE_COMMAND}} -E touch <SOURCE_DIR>/patched
    CONFIGURE_COMMAND ""
    BUILD_COMMAND ""
    INSTALL_COMMAND ""
)
""")
        (self.packages / "CMakeLists.txt").write_text("include(ffmpeg.cmake)\ninclude(mpv.cmake)\ninclude(unused.cmake)\n")
        packages = updates.parse_packages(self.packages)
        sha = updates.query_remote("ffmpeg", origin.as_uri(), "main").full_sha
        manifest = {pins.RECIPE: "a" * 40, "ffmpeg": sha, "mpv": sha}
        pins.apply(self.repo, packages, manifest, "a" * 40, sha)
        for arch in ("base", "v3"):
            self.build = self.root / arch
            self.configure()
            self.execute("ninja", "-C", self.build, "mpv")
            for name in packages:
                path = self.build / "packages" / f"{name}-prefix/src/{name}"
                self.assertEqual((path / "version").read_text(), "first")
                self.assertTrue((path / "patched").is_file())
            snapshot = self.build / "revisions.json"
            save = (sys.executable, "-B", updates.__file__, "--save", self.repo, self.root / "src", snapshot,
                    "--build-dir", self.build, "--recipe-commit", manifest[pins.RECIPE], "--ffmpeg-commit", sha,
                    "--upstream-pins", json.dumps(manifest))
            self.execute(*save)
            self.assertEqual(json.loads(snapshot.read_text())["upstream_commits"], manifest)
            if arch == "base":
                source.write_text("second")
                self.execute("git", "-C", origin, "commit", "-qam", "second")
        # A local checkout can change after the download guard but before packaging.
        snapshot.unlink()
        checkout = self.build / "packages/mpv-prefix/src/mpv"
        self.execute("git", "-C", checkout, "checkout", "--detach", "origin/main")
        self.assertIn("snapshot: upstream matrix pin mismatch for mpv", self.execute(*save, fail=True))
        self.assertFalse(snapshot.exists())
        self.assertIn("missing from the upstream matrix pins",
                      self.execute("ninja", "-C", self.build, "unused", fail=True))
        recipe = self.packages / "mpv.cmake"
        recipe.write_text(recipe.read_text().replace(sha, "main"))
        self.build = self.root / "drift"
        self.configure()
        self.assertIn("differs from matrix pin", self.execute("ninja", "-C", self.build, "mpv", fail=True))
        self.assertFalse((self.build / "packages/mpv-prefix/src/mpv/patched").exists())

    @unittest.skipUnless(shutil.which("ccache") and shutil.which("gcc"), "requires ccache and GCC")
    def test_two_parallel_builds_share_cache_but_not_statistics(self):
        trace = self.root / "trace"
        trace.touch()
        self.env.update(CCACHE_DIR=str(self.root / "cache"), CI_BUILD_PHASE="main",
                        CI_THINLTO_TRACE=str(trace), TEST_ROOT=str(self.root))
        for key in ("CCACHE_DISABLE", "CCACHE_STATSLOG", "CI_TERMINAL_DRIVER", "CCACHE_NODIRECT"):
            self.env.pop(key, None)
        launcher = self.repo / "exec.in"
        launcher.write_text('#!/bin/bash\nexec "$@"\n')
        launcher.chmod(0o755)
        (self.packages / "CMakeLists.txt").write_text("include(openssl.cmake)\ninclude(libjxl.cmake)\n")
        for target, other in (("openssl", "libjxl"), ("libjxl", "openssl")):
            (self.packages / f"{target}.cmake").write_text(f"""
ExternalProject_Add({target}
    DOWNLOAD_COMMAND ""
    UPDATE_COMMAND ""
    CONFIGURE_COMMAND ""
    BUILD_COMMAND ${{EXEC}} bash {self.root}/compile {target} {other}
    INSTALL_COMMAND ${{EXEC}} true
)
""")
        # A barrier makes a serial implementation fail instead of hiding contamination.
        (self.root / "compile").write_text("""set -eu
cd "$TEST_ROOT"
touch "$1.ready"
for i in {1..100}; do if [[ -e "$2.ready" ]]; then break; fi; sleep .05; done
test -e "$2.ready"
ccache gcc -c "$1.c"
if [[ $1 == openssl ]]; then ccache gcc -c "$1.c"; fi
""")
        (self.root / "openssl.c").write_text("int first;")
        (self.root / "libjxl.c").write_text("int second;")
        limits.apply(self.repo)
        self.configure()
        log = self.build / ".ninja_log"
        cursor = metrics.snapshot("main", log)["log"]
        self.execute("ninja", "-C", self.build, "-j2", "all")
        times = metrics.build_times(log, cursor)
        self.assertEqual(set(times), {"openssl", "libjxl"})
        out = io.StringIO()
        with redirect_stdout(out):
            metrics.package_report(times, trace)
        rows = out.getvalue().splitlines()
        self.assertEqual(len(rows), 2)
        self.assertIn("target=openssl", rows[0])
        self.assertIn("cacheable=2 hits=1", rows[0])
        self.assertIn("target=libjxl", rows[1])
        self.assertIn("cacheable=1 hits=0", rows[1])
        self.assertNotIn(str(self.root), out.getvalue())


if __name__ == "__main__":
    unittest.main(verbosity=2)

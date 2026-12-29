#!/usr/bin/env python3
"""Offline integration of matrix pins and parallel ExternalProject statistics."""

import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT / "overlays")]

import apply_build_limits as limits
import build_metrics as metrics
import check_updates as updates
import upstream_pins as pins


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

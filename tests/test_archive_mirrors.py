"""Offline GNU mirror policy and end-to-end CMake/Ninja failure fixtures."""
import contextlib
import hashlib
import io
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import archive_mirrors as mirrors
import build_diagnostics as diag
import build_metrics as metrics

URL = "https://ftp.gnu.org/pub/gnu/demo/demo-2.0.zip"
SHA = hashlib.sha256(b"good").hexdigest()


def recipe(pkg="demo", url=URL, digest=SHA):
    return f"""ExternalProject_Add({pkg}
    URL {url}
    URL_HASH SHA256={digest}
    DOWNLOAD_DIR "${{CMAKE_BINARY_DIR}}/src/{pkg}"
    CONFIGURE_COMMAND "" BUILD_COMMAND "" INSTALL_COMMAND ""
    LOG_DOWNLOAD 1
)
"""


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.trace = self.root / "trace"
        env = mock.patch.object(os, "environ", dict(os.environ, CI_THINLTO_TRACE=str(self.trace)))
        env.start()
        self.addCleanup(env.stop)
        self.dest = self.root / "out" / "demo.zip"

    def test_strict_recipe_scope_and_idempotence(self):
        for url in (URL, URL.replace("/pub/", "/"), URL.replace("2.0.zip", "9.1.tar.xz")):
            text = recipe(url=url, digest=SHA.upper())
            patched = mirrors.patch(text, "helper")
            self.assertIn("URL_HASH SHA256=" + SHA.upper(), patched)
            self.assertIn("ExternalProject_Add_Step(demo archive", patched)
            self.assertEqual(patched, mirrors.patch(patched, "helper"))
        for text in (recipe(digest="abc"), recipe().replace("SHA256", "MD5"),
                     recipe().replace("URL_HASH", "DOWNLOAD_COMMAND secret\n URL_HASH"),
                     recipe().replace("URL_HASH", "https://example.org/demo.zip\n URL_HASH"),
                     recipe().replace("DOWNLOAD_DIR", "HTTP_HEADER Authorization\n DOWNLOAD_DIR"),
                     recipe(url=URL + "?key=private"), recipe(url=URL.replace("https:", "http:")),
                     recipe(url=URL.replace("ftp.", "user@ftp.")), recipe(url=URL.replace("demo/", "../")),
                     recipe(url=URL.replace("ftp.gnu.org", "other.example"))):
            self.assertEqual(mirrors.patch(text, "helper"), text)

    def simulate(self, outcomes, pkg="demo"):
        calls = []

        def transfer(url, path):
            calls.append(url)
            value = outcomes[len(calls) - 1]
            if isinstance(value, bytes):
                path.write_bytes(value)
                return "ok"
            path.write_bytes(b"partial")
            return value

        with mock.patch.object(mirrors, "transfer", side_effect=transfer), \
                contextlib.redirect_stderr(io.StringIO()) as err:
            rc = mirrors.fetch(pkg, URL, SHA, self.dest)
        return rc, calls, err.getvalue()

    def test_primary_cache_and_atomic_failure(self):
        self.assertEqual(self.simulate([b"good"]), (0, [URL], ""))
        self.assertEqual(self.simulate([]), (0, [], ""))
        self.dest.write_bytes(b"corrupt")
        rc, calls, err = self.simulate([b"bad", "http-404", "tls-60"])
        self.assertEqual((rc, len(calls)), (1, 3))
        self.assertIn("sha256-mismatch", err)
        self.assertEqual(self.dest.read_bytes(), b"corrupt")
        self.assertEqual(list(self.dest.parent.iterdir()), [self.dest])
        self.assertFalse(list(self.root.glob("trace.archive-*")))
        self.assertEqual(self.simulate([b"bad", b"good"])[0], 0)
        self.assertEqual(self.dest.read_bytes(), b"good")

    def test_shared_cooldown_expiry_and_summary(self):
        rc, calls, err = self.simulate(["timeout-28", b"good"])
        self.assertEqual((rc, err), (0, ""))
        self.assertEqual(calls, [URL, "https://mirrors.kernel.org/gnu/demo/demo-2.0.zip"])
        self.dest.unlink()
        self.assertEqual(self.simulate([b"good"], "other")[1], calls[1:])
        self.dest.unlink()
        os.utime(self.root / "trace.archive-ftp.gnu.org", (1, 1))
        self.assertEqual(self.simulate([b"good"])[1], [URL])
        with contextlib.redirect_stdout(io.StringIO()) as output:
            metrics.archive_report("main", self.trace.read_text().splitlines() + ["archive demo failed ::private"])
        self.assertIn("primary=1 recovered=2 failed=0 cooldowns=1", output.getvalue())
        self.assertNotIn("private", output.getvalue())

    def test_cooling_host_is_last_resort_and_local_errors_stop(self):
        marker = self.root / "trace.archive-ftp.gnu.org"
        marker.touch()
        rc, calls, err = self.simulate(["http-404", "http-502", b"good"])
        self.assertEqual((rc, calls[-1], err), (0, URL, ""))
        self.dest.unlink()
        self.assertEqual(len(self.simulate(["local-error"])[1]), 1)
        self.assertFalse(self.dest.exists())

    def test_transport_limits_and_classification(self):
        for code, status, expected in ((28, b"000", "timeout-28"), (6, b"000", "dns-6"),
                                       (60, b"000", "tls-60"), (23, b"000", "local-error"),
                                       *((22, str(n).encode(), f"http-{n}") for n in (429, 502, 503, 504))):
            with mock.patch.object(subprocess, "run", return_value=subprocess.CompletedProcess(
                    [], code, status, b"private")) as run:
                self.assertEqual(mirrors.transfer(URL, self.dest), expected)
                cmd = run.call_args.args[0]
                self.assertEqual(cmd[cmd.index("--proto-redir") + 1], "=https")
                self.assertEqual(cmd[cmd.index("--connect-timeout") + 1], "12")
                self.assertLessEqual(run.call_args.kwargs["timeout"], 95)
                self.assertNotIn("-k", cmd)

    def test_run38_legacy_multi_target_annotation(self):
        ninja = self.root / "ninja.log"
        targets = []
        for pkg in ("gmp", "libiconv"):
            folder = f"packages/{pkg}-prefix/src/{pkg}-stamp"
            (self.root / folder).mkdir(parents=True)
            targets.append(f"FAILED: {folder}/{pkg}-download")
            (self.root / folder / f"{pkg}-download-err.log").write_text(
                "CMake Error at download.cmake:163 (message):\nEach download failed!\n"
                "error: downloading 'https://ftp.gnu.org/gnu/name.zip' failed\n"
                'status_code: 28\nstatus_string: "Timeout was reached"\nAuthorization: private\n')
        ninja.write_text("\n".join(targets))
        with contextlib.redirect_stdout(io.StringIO()) as output:
            diag.dump_logs(self.root, ninja)
        result = output.getvalue()
        self.assertNotIn("private", result)
        cause = next(line for line in result.splitlines() if line.startswith("[ci-cause]"))
        for pkg in ("gmp", "libiconv"):
            self.assertIn(f"{pkg}-download: ftp.gnu.org timeout (curl 28)", cause)

        ninja.write_text(targets[0])
        with contextlib.redirect_stdout(io.StringIO()) as output:
            diag.dump_logs(self.root, ninja)
        self.assertIn("gmp-download-err.log:1 ftp.gnu.org timeout (curl 28)", output.getvalue())

    @unittest.skipUnless(sys.platform == "linux" and shutil.which("cmake") and shutil.which("ninja"),
                         "requires Linux CMake and Ninja")
    def test_ninja_fail_recover_reverify(self):
        pkgs = self.root / "packages"
        pkgs.mkdir()
        (self.root / "CMakeLists.txt").write_text("cmake_minimum_required(VERSION 3.24)\nproject(ci NONE)\n"
                                                "include(ExternalProject)\nadd_subdirectory(packages)\n")
        archive = self.root / "test.zip"
        with zipfile.ZipFile(archive, "w") as stream:
            stream.writestr("source/test.txt", "verified")
        (pkgs / "CMakeLists.txt").write_text("include(gmp.cmake)\ninclude(libiconv.cmake)\n")
        for pkg in ("gmp", "libiconv"):
            (pkgs / f"{pkg}.cmake").write_text(recipe(pkg, digest=mirrors.sha256(archive)))
        mirrors.apply(pkgs)
        curl = self.root / "curl"
        curl.write_text("""#!/bin/sh
case "$*" in
  *ftp.gnu.org*) exit 28 ;;
esac
test "$GOOD" = yes || { printf 503; exit 22; }
while test "$1" != --output; do shift; done
cp "$FIXTURE" "$2"
""")
        curl.chmod(0o755)
        env = dict(os.environ, PATH=f"{self.root}:{os.environ['PATH']}", FIXTURE=str(archive), GOOD="no")
        build = self.root / "out"

        def run(*cmd, success=True):
            result = subprocess.run(cmd, cwd=self.root, env=env, text=True, timeout=30,
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            self.assertEqual(result.returncode == 0, success, result.stdout)
            return result.stdout

        run("cmake", "-S", ".", "-B", "out", "-G", "Ninja")
        ninja = self.root / "ninja.log"
        ninja.write_text(run("ninja", "-C", "out", "-k0", "-j2", success=False))
        with contextlib.redirect_stdout(io.StringIO()) as output:
            diag.dump_logs(build, ninja)
        result = output.getvalue()
        self.assertIn("ftp.gnu.org=timeout-28", result)
        print_log = "print('[ci-failure] stage=ninja file=build-ci.sh line=1 exit_code=1');print(" + repr(result) + ");exit(1)"
        env["GITHUB_ACTIONS"] = "true"
        log = run(sys.executable, "-B", str(ROOT / "scripts/build_diagnostics.py"), "run", "container",
                  sys.executable, "-c", print_log, success=False)
        annotations = [line for line in log.splitlines() if line.startswith("::error")]
        self.assertEqual(len(annotations), 1, log)
        for pkg in ("gmp", "libiconv"):
            self.assertIn(f"{pkg} failed", annotations[0])
        self.assertIn("http-503", annotations[0])
        env["GOOD"] = "yes"
        run("ninja", "-C", "out", "-j2")
        self.assertEqual(len(list(build.rglob("test.txt"))), 2)
        self.assertIn("no work to do", run("ninja", "-C", "out"))
        dest = next((build / "packages/ci-archives/gmp").rglob("*.zip"))
        dest.write_bytes(b"tampered")
        stamp = build / "packages/gmp-prefix/src/gmp-stamp"
        (stamp / "gmp-download").unlink()
        run("ninja", "-C", "out", "gmp", success=False)
        self.assertIn("hash", (stamp / "gmp-download-err.log").read_text().lower())


if __name__ == "__main__":
    unittest.main(verbosity=2)

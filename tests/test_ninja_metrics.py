"""Small console diagnostics fixtures. No network, compiler or project builds."""
import contextlib
import io
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import build_metrics as metrics


class NinjaMetricsTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.log = self.root / ".ninja_log"

    def report(self, cursor):
        with contextlib.redirect_stdout(io.StringIO()) as output:
            metrics.ninja_report("main", self.root, *metrics.ninja_edges(self.log, cursor))
        return output.getvalue()

    def test_intervals_aliases_and_manifest(self):
        self.log.write_bytes(b"# ninja log v5\n0\t1000\t0\told-stamp/old-build\t1\n")
        cursor = [self.log.stat().st_ino, self.log.stat().st_size]
        with self.log.open("ab") as stream:
            stream.write(b"0\t100\t0\ta-stamp/a-configure\t1\n"
                         b"0\t100\t0\t/private/a-stamp/a-configure\t1\n"
                         b"50\t150\t0\tb-stamp/b-build\t2\n"
                         b"200\t230\t0\tb-stamp/b-install\t3\n"
                         b"230\t230\t0\tb-stamp/b-done\t4\n"
                         b"bad\n4\t2\t0\tinvalid\t1\n0\t200\t0\t/private/file.o\t1\n")
        (self.root / "build.ninja").write_text(
            "build a-stamp/a-configure: CUSTOM_COMMAND\n  pool = console\n"
            "build b-stamp/b-build: CUSTOM_COMMAND\n  COMMAND = echo pool = console\n"
            "build another $\n  b-stamp/b-install: CUSTOM_COMMAND\n  pool = private_pool\n")
        output = self.report(cursor)
        self.assertIn("packages=2 edges=4 malformed=2", output)
        self.assertIn("pool_mapped=3 console_declared=1 console_executed=1", output)
        self.assertIn("peak=2 gap_ms=50 solo_ms=130 overlap_ms=50", output)
        self.assertIn("most_solo=a/configure solo_ms=50 console_solo_ms=50", output)
        self.assertNotIn("private", output)
        self.assertNotIn("old-stamp", output)
        self.assertIn('["configure",0,100,50,"console"]', output)
        self.assertIn('["install",200,30,30,"custom"]', output)
        self.assertIn('["done",230,0,0,"unknown"]', output)

    def test_missing_empty_reset_and_unmapped(self):
        self.assertIn("status=missing-cursor", self.report(None))
        self.assertIn("status=missing-log", self.report([None, 0]))
        self.log.write_bytes(b"# ninja log v7\n")
        self.assertIn("status=no-new-stamps", self.report([None, 0]))
        self.assertIn("status=log-reset", self.report([self.log.stat().st_ino, 300]))
        self.log.write_bytes(b"0\t20\t0\tlib-a-stamp/lib-a-build\t123\n")
        self.assertIn('["build",0,20,20,"unknown"]', self.report([None, 0]))

    def test_optional_report_failure_preserves_base_metrics(self):
        with mock.patch.object(metrics, "ninja_report", side_effect=ValueError("private")), \
                contextlib.redirect_stdout(io.StringIO()) as output:
            metrics.report("pgo-gen", self.log, metrics.snapshot("pgo-gen", self.log))
        self.assertIn("[build-perf] phase=pgo-gen", output.getvalue())
        self.assertIn("[ninja-summary] phase=pgo-gen status=diagnostics-unavailable", output.getvalue())
        self.assertNotIn("private", output.getvalue())

    def test_inventory_no_commands_or_paths_leaked(self):
        cache = self.root / "thinlto-cache"
        cache.mkdir()
        (cache / "llvmcache-private").write_bytes(b"one")
        (cache / "llvmcache.timestamp").touch()
        stats = {"stats": {"cache_hits": {"counts": {"Rust": 4}}, "cache_misses": 2,
                           "compile_requests": 7, "non_cacheable_compilations": 1, "other": "private"}}
        with mock.patch.object(metrics.shutil, "which", return_value="sccache"), \
                mock.patch.object(metrics, "probe", side_effect=[json.dumps(stats), "private"]), \
                contextlib.redirect_stdout(io.StringIO()) as output:
            metrics.cache_inventory(self.root)
            metrics.cache_inventory(self.root)
        text = output.getvalue()
        self.assertNotIn("private", text)
        self.assertIn("thinlto_files=1", text)
        self.assertIn("requests=7 hits=4 misses=2 non_cacheable=1", text)
        self.assertIn("stats-unavailable", text)

    @unittest.skipUnless(shutil.which("cmake") and shutil.which("ninja"), "requires CMake and Ninja")
    def test_real_cmake_ninja_console_and_incremental(self):
        (self.root / "CMakeLists.txt").write_text("""cmake_minimum_required(VERSION 3.20)
project(probes NONE)
include(ExternalProject)
foreach(pkg alpha beta)
  set(options "")
  if(pkg STREQUAL "alpha")
    set(options USES_TERMINAL_BUILD TRUE)
  endif()
  ExternalProject_Add(${pkg} SOURCE_DIR "${CMAKE_SOURCE_DIR}"
    DOWNLOAD_COMMAND "" UPDATE_COMMAND "" PATCH_COMMAND ""
    CONFIGURE_COMMAND "${CMAKE_COMMAND}" -E true
    BUILD_COMMAND "${CMAKE_COMMAND}" -E true INSTALL_COMMAND "" ${options})
endforeach()
""")

        def run(*cmd):
            return subprocess.check_output(cmd, cwd=self.root, text=True, timeout=30)


        run("cmake", "-S", ".", "-B", "out", "-G", "Ninja")
        cli = [sys.executable, "-B", str(ROOT / "scripts/build_metrics.py")]
        for phase in ("main", "pgo-gen"):
            start = run(*cli, "start", phase, "out").strip()
            run("ninja", "-C", "out", "-j2")
            output = run(*cli, "finish", phase, "out", start)
            if phase == "pgo-gen":
                self.assertIn("phase=pgo-gen status=no-new-stamps", output)
                self.assertNotIn("[ninja-package]", output)
                continue
            self.assertIn("phase=main status=ok", output)
            self.assertIn("console_executed=1", output)
            rows = [json.loads(line.split(" ", 1)[1]) for line in output.splitlines()
                    if line.startswith("[ninja-package] ")]
            pools = {row["package"]: step[-1] for row in rows for step in row["steps"] if step[0] == "build"}
            self.assertEqual(pools, {"alpha": "console", "beta": "default"})
            self.assertNotIn("diagnostics-unavailable", output)


if __name__ == "__main__":
    unittest.main(verbosity=2)

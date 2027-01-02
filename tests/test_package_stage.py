"""Offline stage attribution, real CMake/Ninja/Make boundaries and fail-open behavior."""

import contextlib
import io
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import build_metrics
import package_stage as stage
from package_stage_report import stage_report

PROBE = [sys.executable, "-B", "-S", str(ROOT / "scripts/package_stage.py")]
MAKE = str(ROOT / "overlays/safe_make.sh")


def render(lines, manifest, origin=0):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        stage_report("main", lines, origin, 4, manifest, [])
    return buf.getvalue()


class StageReportTests(unittest.TestCase):
    def test_empty_placeholder_never_starts_a_sample(self):
        with tempfile.TemporaryDirectory() as tmp:
            trace = Path(tmp) / "trace"
            for enabled in ("", str(trace)):
                for args in ([], [""], ["", "not-a-tool"]):
                    result = subprocess.run(
                        [*PROBE, "pkg", "configure", *args], capture_output=True, text=True,
                        env=dict(os.environ, CI_THINLTO_TRACE=enabled, CI_STAGE_ID=""), timeout=10)
                    self.assertEqual(result.returncode, 126 if len(args) > 1 else 0, result.stderr)
                    self.assertNotIn("Traceback", result.stderr)
            self.assertFalse(trace.exists())

    def test_denominators_dynamic_and_strict_input(self):
        lines = [
            "stage-start 1-1 pkg build 0 2",
            "stage-start 2-2 other build 0 1",
            "stage-start 3-3 pkg build 1 0",
            "stage-start 4-4 pkg build 0 2",
            "stage-start 5-5 pkg build 0 2",
            "stage-jobs 3-3 objects 3",
            "stage-jobs 3-3 make 2",
            "stage-ld 3-3 2",
            "stage-link 3-3 4 0.125",
            "stage-wait 3-3 0.250",
            "stage-end 2-2 0.0 1.0 1.8 0.1 1024 0 0 0 2 4",
            "stage-end 1-1 0.0 1.0 1.8 0.1 1024 0 0 0 2 4",
            "stage-end 3-3 0.0 1.0 1.8 0.1 1024 2048 1 0 2 4",
            "stage-end 4-4 0.0 1.0 nan 0.1 1 0 0 0 2 4",
            "stage-end 5-5 0.0 1.0 1.8 0.1 1 0 0 999 2 4",
            "stage-start 6-6 SECRET build 0 2",
            "stage-end 6-6 0.0 1.0 1.8 0.1 1024 0 0 0 2 4",
            "stage-start 7-7 pkg build 0 2 ::error::SECRET",
        ]
        out = render(lines, {("pkg", "build"), ("other", "build")})
        self.assertIn("inblock=2 oublock=4", out)
        self.assertIn("use_allocated_pct=95.000 use_runner_pct=47.500", out)
        self.assertIn("use_allocated_pct=190.000", out)
        self.assertIn("allocated_jobs=n/a job_events=objects:3,make:2 backend_jobs=4 lld_flag_jobs=2", out)
        self.assertIn("install_wait_s=0.250 lld_wait_s=0.125", out)
        self.assertIn("observed=3 started=5 unknown_jobs=1 combined=1", out)
        self.assertNotIn("SECRET", out)

    def test_classification(self):
        for command in ("cargo xtask install", "cargo cinstall", "python3 helper --build-rav1e",
                        "python3 wave3_helper.py build_librsvg", "make all install"):
            self.assertTrue(stage.classify("build", command.split())[0])
        self.assertEqual(stage.classify("build", ["exec", "ninja", "-C", ".", "-j", "4"]), (False, 4))
        self.assertEqual(stage.classify("configure", ["configure", "--jobs=8"]), (False, 0))
        self.assertEqual(stage.classify("install", ["cmake", "--install", "."]), (False, 0))


@unittest.skipUnless(sys.platform == "linux", "requires Linux child accounting")
class StageTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.origin = time.monotonic()
        self.root = Path(temp.name)
        self.trace = self.root / "trace"
        self.env = dict(os.environ, CI_THINLTO_TRACE=str(self.trace), CI_BUILD_PHASE="main")
        self.env.pop("CI_STAGE_ID", None)

    def call(self, cmd, **kwargs):
        return subprocess.run(cmd, cwd=self.root, env=self.env, text=True, capture_output=True,
                              timeout=25, **kwargs)

    def test_nonzero_nested_argv_and_jobserver_fds(self):
        read, write = os.pipe()
        self.addCleanup(os.close, read)
        self.addCleanup(os.close, write)
        self.env["MAKEFLAGS"] = f"--jobserver-auth={read},{write}"
        code = ("import os,sys; assert sys.argv[1:]==['two words','$HOME','']; "
                "r,w=map(int,os.environ['MAKEFLAGS'].split('=')[1].split(',')); "
                "os.write(w,b'x'); assert os.read(r,1)==b'x'; "
                "print('output'); print('diagnostic',file=sys.stderr); sys.exit(37)")
        res = self.call([*PROBE, "pkg", "build", *PROBE, "inner", "build",
                         sys.executable, "-c", code, "two words", "$HOME", ""], pass_fds=(read, write))
        self.assertEqual((res.returncode, res.stdout, res.stderr), (37, "output\n", "diagnostic\n"))
        self.assertEqual(len(self.trace.read_text().splitlines()), 2)
        self.assertNotIn("HOME", self.trace.read_text())
        self.assertIn("exit_code=37", render(self.trace.read_text().splitlines(), {("pkg", "build")}, self.origin))

    def test_spawn_failure_missing_proc_and_trace(self):
        self.assertEqual(self.call([*PROBE, "pkg", "build", "/no-such-tool"]).returncode, 127)
        code = ("import sys,pathlib; sys.path.insert(0,sys.argv[1]); import package_stage as s; "
                "sys.exit(s.measure('pkg','install',['true'],pathlib.Path('absent')))")
        self.call([sys.executable, "-c", code, str(ROOT / "scripts")], check=True)
        out = render(self.trace.read_text().splitlines(), {("pkg", "install"), ("pkg", "build")}, self.origin)
        self.assertIn("exit_code=127", out)
        self.assertIn("observed_tree_rss_peak_mib=n/a samples=0", out)
        self.env["CI_THINLTO_TRACE"] = str(self.root)
        res = self.call([*PROBE, "pkg", "build", "bash", "-c", "echo run >>count; exit 31"])
        self.assertEqual(res.returncode, 31)
        self.assertEqual((self.root / "count").read_text(), "run\n")

    def test_combined_and_serial_install(self):
        (self.root / "Makefile").write_text("all install:\n\t@echo done\n")
        for step, goals in (("build", ["all", "install"]), ("install", ["install"])):
            self.call([*PROBE, "pkg", step, "bash", MAKE, "-j4", *goals], check=True)
        out = render(self.trace.read_text().splitlines(), {("pkg", "build"), ("pkg", "install")}, self.origin)
        self.assertIn("step=combined", out)
        self.assertIn("allocated_jobs=4 job_events=make:4", out)
        self.assertIn("allocated_jobs=1 job_events=install:1", out)
        self.assertIn("observed=2 started=2", out)

    def test_forward_signals(self):
        for sig in (signal.SIGTERM, signal.SIGINT):
            ready = self.root / str(sig)
            cmd = [*PROBE, "pkg", "build", "bash", "-c", f"touch {ready.name}; exec sleep 6"]
            with subprocess.Popen(cmd, cwd=self.root, env=self.env) as p:
                for _ in range(200):
                    if ready.exists():
                        break
                    time.sleep(0.01)
                self.assertTrue(ready.exists())
                p.send_signal(sig)
                self.assertEqual(p.wait(timeout=3), 128 + sig)
            self.assertEqual(self.trace.read_text().split()[-3], str(128 + sig))

    def test_file_io_counts(self):
        code = ("import os; f=open('output', 'wb'); f.write(b'x' * 1048576); "
                "f.flush(); os.fsync(f.fileno()); f.close()")
        self.call([*PROBE, "pkg", "build", sys.executable, "-c", code], check=True)
        self.assertEqual((self.root / "output").stat().st_size, 1048576)
        out = render(self.trace.read_text().splitlines(), {("pkg", "build")}, self.origin)
        # tmpfs and page cache may legitimately leave the block counters at zero.
        self.assertRegex(out, r"inblock=[0-9]+ oublock=[0-9]+")
        self.assertIn("allocated_jobs=n/a", out)

    def test_simultaneous_cpu_sleep_and_tree(self):
        cpu = [*PROBE, "cpu", "build", sys.executable, "-c",
               "import time; end=time.process_time()+0.35\nwhile time.process_time()<end: pass"]
        sleeper = [*PROBE, "slow", "build", "bash", "-c", "sleep 1.9 & wait"]
        with subprocess.Popen(sleeper, env=self.env) as child:
            self.call(cpu, check=True)
            self.assertEqual(child.wait(timeout=5), 0)
        out = render(self.trace.read_text().splitlines(), {("cpu", "build"), ("slow", "build")}, self.origin)
        rows = [dict(x.split("=", 1) for x in line.split()[1:]) for line in out.splitlines()
                if line.startswith("[package-stage-perf]")]
        values = {row["package"]: row for row in rows}
        self.assertGreater(float(values["cpu"]["cpu_s"]), 0.30)
        self.assertLess(float(values["slow"]["cpu_s"]), 0.15)
        if hasattr(os, "pidfd_open") and Path("/proc/self/task").exists():
            self.assertGreater(int(values["slow"]["samples"]), 0)
            self.assertGreater(float(values["slow"]["observed_tree_rss_peak_mib"]), 0)

    def prepare_external_project(self):
        for name in ("packages", "cmake"):
            (self.root / name).mkdir()
        (self.root / "cmake/download_externalproject.cmake").write_text(
            'include(${CMAKE_CURRENT_BINARY_DIR}/cmake/Modules/ExternalProject.cmake)\n')
        (self.root / "CMakeLists.txt").write_text("""
cmake_minimum_required(VERSION 3.19)
project(stages NONE)
file(COPY "${CMAKE_ROOT}/Modules/ExternalProject.cmake" "${CMAKE_ROOT}/Modules/ExternalProject"
     DESTINATION "${CMAKE_BINARY_DIR}/cmake/Modules")
include(cmake/download_externalproject.cmake)
set(MINGW_INSTALL_PREFIX "${CMAKE_BINARY_DIR}")
add_subdirectory(packages)
""")
        (self.root / "packages/CMakeLists.txt").write_text("include(steps.cmake)\n")
        return self.root / "packages/steps.cmake"

    @unittest.skipUnless(shutil.which("cmake") and shutil.which("ninja"), "requires CMake/Ninja")
    def test_empty_primary_with_continuations(self):
        # Run #39: an empty CONFIGURE_COMMAND, then a prerequisite and setup.
        # Also exercise a direct (unlogged) command and an install continuation.
        recipes = self.prepare_external_project()
        recipes.write_text("""
ExternalProject_Add(example
    DOWNLOAD_COMMAND ""
    PATCH_COMMAND ""
    CONFIGURE_COMMAND ""
        COMMAND bash -c "echo first >> order"
        COMMAND bash -c "echo second >> order"
    BUILD_COMMAND ""
        COMMAND bash -c "echo third >> order"
    INSTALL_COMMAND ""
        COMMAND bash -c "echo fourth >> order"
    LOG_CONFIGURE 1 LOG_INSTALL 1
)
""")
        self.call([sys.executable, str(ROOT / "overlays/apply_build_limits.py"), "--repo", "."], check=True)
        self.call(["cmake", "-S", ".", "-B", "b", "-G", "Ninja"], check=True)
        src = self.root / "b/packages/example-prefix/src"
        impl = next((src / "example-stamp").glob("example-configure-*-impl.cmake"))
        commands = [s for s in impl.read_text().splitlines() if s.startswith("set(command ")]
        self.assertEqual(len(commands), 2, commands)
        for line in commands:
            self.assertEqual(line.count("package_stage.py;example;configure;bash;"), 1, line)
        self.call(["ninja", "-C", "b"], check=True)
        self.assertEqual((src / "example-build/order").read_text().splitlines(),
                         ["first", "second", "third", "fourth"])
        lines = self.trace.read_text().splitlines()
        self.assertEqual([s.split()[3] for s in lines if s.startswith("stage-start ")],
                         ["configure", "configure", "build", "install"])
        self.assertEqual(sum(s.startswith("stage-end ") for s in lines), 4)

    @unittest.skipUnless(shutil.which("cmake") and shutil.which("ninja"), "requires CMake/Ninja")
    def test_failed_first_continuation_stops_the_step(self):
        recipes = self.prepare_external_project()
        recipes.write_text("""
ExternalProject_Add(broken
    DOWNLOAD_COMMAND ""
    CONFIGURE_COMMAND ""
        COMMAND bash -c "exit 37"
        COMMAND ${CMAKE_COMMAND} -E touch <BINARY_DIR>/unexpected
    BUILD_COMMAND ""
    INSTALL_COMMAND ${CMAKE_COMMAND} -E echo install
    LOG_CONFIGURE 1
)
""")
        self.call([sys.executable, str(ROOT / "overlays/apply_build_limits.py"), "--repo", "."], check=True)
        self.call(["cmake", "-S", ".", "-B", "b", "-G", "Ninja"], check=True)
        result = self.call(["ninja", "-C", "b"])
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(list((self.root / "b").rglob("unexpected")))
        lines = self.trace.read_text().splitlines()
        self.assertEqual(len(lines), 2, lines)
        self.assertIn(" broken configure ", lines[0])
        self.assertIn("exit_code=37", render(lines, {("broken", "configure")}, self.origin))

    @unittest.skipUnless(all(shutil.which(x) for x in ("cmake", "ninja", "make")), "requires build tools")
    def test_external_project_commands(self):
        recipes = self.prepare_external_project()
        (self.root / "Makefile").write_text("all: a b c d\na b c d:\n\t@sleep 0.06\n")
        recipes.write_text("".join(f"""
ExternalProject_Add(pkg{n}
    DOWNLOAD_COMMAND ${{CMAKE_COMMAND}} -E echo start
    PATCH_COMMAND ""
    CONFIGURE_COMMAND ${{CMAKE_COMMAND}} -E echo config
        COMMAND ${{CMAKE_COMMAND}} -E echo second
    BUILD_COMMAND bash "{MAKE}" -j{n} -f "{self.root}/Makefile"
    INSTALL_COMMAND ${{CMAKE_COMMAND}} -E sleep 0.45
    LOG_CONFIGURE 1 LOG_BUILD 1 LOG_INSTALL 1
)
""" for n in (1, 2, 4)))
        for _ in range(2):
            self.call([sys.executable, str(ROOT / "overlays/apply_build_limits.py"), "--repo", "."], check=True)
        self.call(["cmake", "-S", ".", "-B", "b", "-G", "Ninja"], check=True)
        tool = [sys.executable, str(ROOT / "scripts/build_metrics.py")]
        before = self.call([*tool, "start", "main", "b"], check=True).stdout
        result = self.call(["ninja", "-C", "b", "-j3"])
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        out = self.call([*tool, "finish", "main", "b", before], check=True).stdout
        self.assertIn("observed=15 started=15", out)
        self.assertNotIn("step=patch", out)
        self.assertIn("[ninja-summary]", out)
        for n in (1, 2, 4):
            self.assertIn(f"allocated_jobs={n} job_events=make:{n}", out)
        self.assertRegex(out, r"install_wait_s=[1-9]|install_wait_s=0\.[1-9]")
        self.assertNotIn(str(self.root), out)
        original = self.trace.read_bytes()
        self.call(["ninja", "-C", "b"], check=True)
        self.assertEqual(original, self.trace.read_bytes())


if __name__ == "__main__":
    unittest.main(verbosity=2)

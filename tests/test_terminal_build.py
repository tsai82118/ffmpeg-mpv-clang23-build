#!/usr/bin/env python3
"""Offline terminal telemetry tests. Run on Linux for real Make, Bash and flock."""

import contextlib
import io
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT / "overlays")]
import apply_build_limits as limits
import build_metrics as metrics

if sys.platform == "linux":
    import fcntl

    import terminal_build as terminal


class TerminalMetricsTests(unittest.TestCase):
    def test_concurrent_probes_and_install_summary(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            metrics.terminal_report("main", [
                "probe c zero off none none 0 0 1.0 0.3 0.4 123",
                "probe c other on none none 0 0 2.0 0.1 0.1 456",
                "configure curl 2.0 1.0 0.50 na yes 1 0 na na na na na na 0 456",
                "configure c-ares 1.0 1.0 1.00 na yes 1 0 na na na na na na 0 123",
            ])
            metrics.install_report("main", [
                "install rav1e 0.001 10.000", "install rav1e 0.004 1.000",
                "install c-ares 9.0 0.05", "install secret 1.0 1.0 ::error::secret",
            ])
        text = output.getvalue()
        self.assertIn("[curl-configure-compiler] phase=main timed=1/1 wall_sum_s=2.000", text)
        self.assertIn("[c-ares-configure-compiler] phase=main timed=1/1 wall_sum_s=1.000", text)
        self.assertIn("package=rav1e calls=2 wait_s=0.005 held_s=11.000 max_wait_s=0.004", text)
        self.assertIn("packages=2 calls=3 wait_sum_s=9.005 held_sum_s=11.050", text)
        self.assertNotIn("secret", text)

    def test_overlap_idle_gaps_failures_and_untrusted_fields(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            metrics.terminal_report("main", [
                "cc ffmpeg 10.0 2.0 1.5 0.5",
                "cc ffmpeg 11.0 2.0 1.5 0.5",
                "cc mpv 10,0 1,0 0,5 0,5",
                "link ffmpeg 3 available 3.000000 8.000000 2048 1.200000 0",
                "cc ffmpeg 16.0 1.0 0.8 0.2",
                "link ffmpeg 2 oom 2.000000 3.000000 1024 0.250000 37",
                "build ffmpeg 3 available 1.100000 120 7 37",
                "link mpv 2 fixed 2.0 1.0 3072 0.0 0",
                "build mpv 2 fixed 0.000000 na na 0",
                "link ffmpeg 3 available 1.0 1.0 2048 0.0 0 ::error::secret",
                "build ffmpeg 3 token=secret 2.000000 0 0 0",
                "cc ffmpeg 1.0 nan 1.0 0.0",
            ])
        text = output.getvalue()
        self.assertIn("calls=3 wall_s=4.000 span_s=7.000 cpu_s=5.000 avg_cpus=1.25", text)
        self.assertIn("cache_hits=120 cache_misses=7 build_exit=37", text)
        self.assertIn("calls=1 wall_s=1.000", text)
        self.assertIn("cache_hits=n/a cache_misses=n/a", text)
        self.assertIn("lock_wait_s=0.250000 exit_code=37", text)
        self.assertIn("target=ffmpeg links=2 total_wall_s=5.000 max_rss_mib=2.00 fallback_count=1 failed=1", text)
        self.assertIn("target=mpv links=1 total_wall_s=2.000 max_rss_mib=3.00 fallback_count=0", text)
        self.assertNotIn("secret", text)
        self.assertIn("calls=0 wall_s=n/a", metrics.compile_summary([]))
        self.assertIn("avg_cpus=n/a", metrics.compile_summary([(10, 0, 0, 0)]))

    def test_overlay_launcher_idempotent_and_build_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "packages").mkdir()
            (root / "CMakeLists.txt").write_text("set(MAKEJOBS ${CPU_COUNT})\n")
            recipe = root / "packages/ffmpeg.cmake"
            recipe.write_text("ExternalProject_Add(ffmpeg\n  BUILD_COMMAND ${MAKE}\n"
                              "  INSTALL_COMMAND ${MAKE} install\n)\n")
            launcher = root / "exec.in"
            launcher.write_text("#!/bin/bash\neval $*\n")
            for _ in range(2):
                limits.apply(root)
            self.assertEqual(launcher.read_text().count("# CI_TERMINAL_EXEC"), 1)
            self.assertEqual(recipe.read_text().count("CI_THINLTO_TARGET=ffmpeg"), 1)
            self.assertIn("INSTALL_COMMAND " + limits.install_guard("ffmpeg"), recipe.read_text())


@unittest.skipUnless(sys.platform == "linux" and shutil.which("make") and shutil.which("flock"),
                     "requires Linux, GNU Make and flock")
class TerminalBuildTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.script = ROOT / "scripts/build-ci.sh"
        self.trace = self.root / "trace"
        self.trace.touch()
        self.launcher = self.root / "exec"
        self.launcher.write_text("#!/bin/bash\n" + limits.EXEC_GUARD + 'exec env "$@"\n')
        self.launcher.chmod(0o755)
        self.command = [str(self.launcher), "bash", str(ROOT / "overlays/safe_make.sh"), "-j2"]
        (self.root / "ffbuild").mkdir()
        (self.root / "ffbuild/config.mak").write_text("CONFIG_STATIC=yes\nLD=cross-clang\nHOSTLD=gcc\n")
        self.env = {
            "PATH": os.environ["PATH"], "HOME": str(self.root), "CI_THINLTO_TARGET": "ffmpeg",
            "CI_THINLTO_HELPER": str(ROOT / "scripts/terminal_thinlto.py"),
            "CI_LLD_LOCK_FILE": str(self.root / "link.lock"), "CI_BUILD_PHASE": "main",
            "CI_THINLTO_TRACE": str(self.trace), "CI_BUILD_BUDGET_LOCK": str(self.trace),
            "CI_TERMINAL_DRIVER": str(ROOT / "scripts/terminal_build.py"),
        }

    def invoke(self, *cmd, **overrides):
        return subprocess.run(cmd, cwd=self.root, env={**self.env, **overrides}, timeout=15,
                              capture_output=True, text=True, check=False)

    def test_real_shell_profile_drives_mpv_link_cap(self):
        source = self.script.read_text()
        snippet = source[source.index('PROFILE_SHELL="$(python3'):source.index("export CI_TERMINAL_FFMPEG_LINK_MAX")]
        for override, expected in (("", "4"), ("2", "3")):
            result = self.invoke("bash", "-euc", """
                REPO_ROOT=$1
                SCRIPT_DIR=$1/scripts
                PROFILE_ARGS=(--simulate-cpus 4 --simulate-ram-gb 15.61 --simulate-swap-gb 9 --simulate-disk-gb 96)
                USER_JOBS_OVERRIDE=$2 USER_TOP_JOBS_OVERRIDE= USER_LTO_JOBS_OVERRIDE=
                ENABLE_FAST_OPT=1 SERIALIZE_LLD_LINKS=1 CI_THINLTO_HELPER=
            """ + snippet + """
                PYTHONPATH=$SCRIPT_DIR python3 -c 'import terminal_thinlto as t; print(t.link_cap("mpv"))'
            """, "_", str(ROOT), override)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.strip(), expected)

    def test_live_resource_gates_and_unsupported_commands(self):
        vm = terminal.thin.vm
        ram = {"eff_ram_gb": 15.61, "avail_ram_gb": 14, "cgroup_ram_gb": None, "cgroup_swap_gb": 6}
        swap = self.root / "memory.swap.current"
        events = self.root / "memory.events"
        with contextlib.chdir(self.root), mock.patch.dict(os.environ, self.env, clear=True), \
                mock.patch.object(vm, "detect_memory", return_value=ram), \
                mock.patch.object(vm, "_meminfo_bytes", return_value=6 * 2**30), \
                mock.patch.object(vm, "detect_cpus", return_value=(4, 4, 4, 4)) as cpus:
            def limit():
                return terminal.compile_limit(self.command, self.root)
            self.assertEqual(limit()[0], 2)
            events.write_text("oom 0\noom_kill 0\n")
            swap.write_text("0")
            for name in ("memory.max", "memory.high", "memory.swap.max"):
                (self.root / name).write_text("max")
            (self.root / "memory.current").write_text("3000")
            self.assertEqual(limit(), (2, "unknown"))
            (self.root / "cpu.max").write_text("max 100000")
            self.assertEqual(limit(), (3, "available"))
            with open(self.env["CI_LLD_LOCK_FILE"], "a") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                self.assertEqual(limit(), (2, "busy"))
            config = self.root / "ffbuild/config.mak"
            original = config.read_text()
            for variant in (original + "CONFIG_SHARED=yes\n", original.replace("gcc", "cross-clang"), ""):
                config.write_text(variant)
                self.assertEqual(limit(), (2, "config"))
            config.write_text(original)
            for override in ({"CI_BUILD_PHASE": "pgo-gen"}, {"CI_PGO_CLANG_FLAGS": "-fprofile-generate"},
                             {"CONF": "1"}, {"FULL_LTO_PROMOTE": "1"}, {"CI_LLD_LOCK_FILE": ""}):
                with mock.patch.dict(os.environ, override):
                    self.assertEqual(limit()[0], 2)
            for args in (self.command + ["install"], self.command[:-1] + ["-j1"], ["ninja", "-j2"]):
                self.assertEqual(terminal.compile_limit(args, self.root)[0], 2)
            ram["avail_ram_gb"] = 9.99
            self.assertEqual(limit(), (2, "limited"))
            ram["avail_ram_gb"] = 14
            cpus.return_value = (4, 4, 3, 3)
            self.assertEqual(limit()[0], 2)
            swap.write_text("4096")
            self.assertEqual(limit(), (2, "swap"))
            swap.write_text("0")
            events.write_text("oom 0\noom_kill 1\n")
            self.assertEqual(limit(), (2, "oom"))
            events.write_text("invalid")
            self.assertEqual(limit(), (2, "unknown"))

    def test_objects_only_borrow_one_slot_and_failure_is_final(self):
        fake = self.root / "healthy.py"
        fake.write_text(textwrap.dedent(f"""\
            import sys
            sys.path.insert(0, {str(ROOT / 'scripts')!r})
            import terminal_build as build
            build.compile_limit = lambda argv: (3, 'available')
            sys.exit(build.build('ffmpeg', sys.argv[2:]))
        """))
        makefile = self.root / "Makefile"
        makefile.write_text(
            "FF_STATIC_DEP_LIBS := lib.a\nAVPROGS-yes := tool\nOBJS-tool := a.o b.o\n"
            "all: lib.a a.o b.o\n"
            "\t@echo link $(MAKEFLAGS) >> phases\n"
            "\t@flock -s -n \"$(CI_THINLTO_TRACE)\" true\n"
            "lib.a a.o b.o:\n"
            "\t@echo $@ $(MAKEFLAGS) >> phases; touch $@\n"
            "\t@! flock -s -n \"$(CI_THINLTO_TRACE)\" true\n"
            "\t@for i in $$(seq 100); do if test -f lib.a && test -f a.o && test -f b.o; then "
            "exit 0; fi; sleep 0.01; done; exit 1\n")
        result = self.invoke(*self.command, CI_TERMINAL_DRIVER=str(fake))
        self.assertEqual(result.returncode, 0, result.stderr)
        phases = (self.root / "phases").read_text().splitlines()
        self.assertEqual(len(phases), 4)
        self.assertTrue(all("-j3" in row for row in phases[:-1]), phases)
        self.assertIn("link", phases[-1])
        self.assertIn("-j2", phases[-1])
        self.assertIn("build ffmpeg 3 available", self.trace.read_text())
        makefile.write_text("FF_STATIC_DEP_LIBS := fail.a\nall:\n\t@touch unexpected\nfail.a:\n\t@false\n")
        failed = self.invoke(*self.command, CI_TERMINAL_DRIVER=str(fake))
        self.assertEqual(failed.returncode, 2, failed.stderr)
        self.assertFalse((self.root / "unexpected").exists())
        self.assertTrue(self.trace.read_text().endswith(" 2\n"))

    def test_contending_package_stays_parallel_and_mpv_unchanged(self):
        (self.root / "Makefile").write_text("all:\n\t@echo $(MAKEFLAGS)\n")
        with self.trace.open("a") as lease:
            fcntl.flock(lease, fcntl.LOCK_SH)
            result = self.invoke(*self.command)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("-j2", result.stdout)
            self.assertIn("build ffmpeg 2 busy", self.trace.read_text())
            other = self.invoke(str(self.launcher), "echo", "parallel", CI_THINLTO_TARGET="")
            self.assertEqual(other.stdout, "parallel\n")
        mpv = self.invoke(str(self.launcher), "echo", "ninja", "-j2", "-C", "folder name",
                          CI_THINLTO_TARGET="mpv")
        self.assertEqual(mpv.stdout, "ninja -j2 -C folder name\n")
        self.assertIn("build mpv 2 fixed", self.trace.read_text())

    def test_normal_launcher_shares_lease_until_command_exits(self):
        plain = dict(self.env, CI_THINLTO_TARGET="")
        with subprocess.Popen([str(self.launcher), "bash", "-c", "echo ready; read -r done"],
                              cwd=self.root, env=plain, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              text=True) as peer:
            try:
                self.assertEqual(peer.stdout.readline(), "ready\n")
                with self.trace.open("a") as lease:
                    with self.assertRaises(BlockingIOError):
                        fcntl.flock(lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    fcntl.flock(lease, fcntl.LOCK_SH | fcntl.LOCK_NB)
            finally:
                peer.communicate("done\n", timeout=5)
        with self.trace.open("a") as lease:
            fcntl.flock(lease, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def test_budget_requires_auto_main_and_four_slots(self):
        driver = """
source "$1"
WORK_DIR="$PWD"
BUILD_DIR="$PWD"
SUB_MAKEJOBS=2
start_build_metrics "$2"
echo "lease=$CI_BUILD_BUDGET_LOCK"
finish_build_metrics "$2"
"""
        for phase, budget, extra in (("main", "4", {}), ("main", "3", {}), ("pgo-gen", "4", {}),
                                     ("main", "4", {"JOBS": "2"}), ("main", "4", {"CI_THINLTO_HELPER": ""})):
            result = self.invoke("bash", "-eu", "-c", driver, "_", str(self.script), phase,
                                 AUTO_JOB_BUDGET=budget, **extra)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual("lease=/" in result.stdout, phase == "main" and budget == "4" and not extra)
            self.assertFalse(list(self.root.glob(".ci-thinlto.*")))

    def test_compiler_timer_keeps_stderr_and_exit_code(self):
        llvm = self.root / "toolchain/llvm"
        llvm.mkdir(parents=True)
        template = llvm / "llvm-compiler.in"
        template.write_text('#!/bin/bash\nPROG="$PWD/mock-cc"\n$CCACHE "$PROG" "$@"\n')
        cc = self.root / "mock-cc"
        cc.write_text('#!/bin/bash\necho "$*" >&2\nsleep 0.02\nexit 25\n')
        cc.chmod(0o755)
        setup = 'source "$1"; REPO_DIR=$PWD; patch_llvm_compiler_template; patch_llvm_compiler_template'
        result = self.invoke("bash", "-ec", setup, "_", str(self.script))
        self.assertEqual(result.returncode, 0, result.stderr)
        for args in (["-c", "private name.c"], ["-o", "private.exe"]):
            result = self.invoke("bash", str(template), *args)
            self.assertEqual(result.returncode, 25, result.stderr)
            self.assertEqual(result.stderr, " ".join(args) + "\n")
        line = self.trace.read_text().strip()
        self.assertIsNotNone(metrics.COMPILE.fullmatch(line), line)
        self.assertNotIn("private", line)
        self.assertGreater(float(line.split()[3]), 0)
        failed = self.invoke("bash", str(template), "-c", "source.c", CI_THINLTO_TRACE=str(self.root))
        self.assertEqual(failed.returncode, 25)

    def test_real_lld_lock_wait_and_failed_link_status(self):
        wrapper = self.root / "ld"
        wrapper.write_text('#!/bin/bash\nPROG="$PWD/mock ld"\nFLAGS="--guard-cf"\n'
                           '"$PROG" "$@" $FLAGS --thinlto-jobs=2\n')
        wrapper.chmod(0o755)
        fake = self.root / "mock ld"
        fake.write_text('#!/bin/bash\nif flock -x -n "$CI_LLD_LOCK_FILE" true; then exit 5; fi\n'
                        'echo "$@"\nsleep 0.02\nexit 37\n')
        fake.chmod(0o755)
        setup = ('source "$1"; THINLTO_CACHE_DIR="$PWD"; LLD_LINK_LOCK_FILE="$CI_LLD_LOCK_FILE"; '
                 'rewrite_llvm_ld_wrapper ld template; rewrite_llvm_ld_wrapper ld wrapper')
        self.invoke("bash", "-euc", setup, "_", str(self.script)).check_returncode()
        driver = self.root / "wait.py"
        driver.write_text(textwrap.dedent(f"""\
            import sys
            sys.path.insert(0, {str(ROOT / 'scripts')!r})
            import terminal_build as build
            from pathlib import Path
            def available():
                with open(sys.argv[2], 'a') as lock:
                    try:
                        build.fcntl.flock(lock, build.fcntl.LOCK_EX | build.fcntl.LOCK_NB)
                    except BlockingIOError:
                        return 3, 'available'
                    raise AssertionError("live check ran outside the LLD lock")
            build.thin.live_limit = available
            Path('ready').touch()
            sys.exit(build.link('ffmpeg', sys.argv[2], sys.argv[3:]))
        """))
        with open(self.env["CI_LLD_LOCK_FILE"], "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            proc = subprocess.Popen([str(wrapper), "private input.o", "-o", "out.exe"], cwd=self.root,
                                    env=dict(self.env, CI_TERMINAL_DRIVER=str(driver)), stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE, text=True)
            for _ in range(250):
                if (self.root / "ready").exists() or proc.poll() is not None:
                    break
                time.sleep(0.01)
            time.sleep(0.2)
            self.assertIsNone(proc.poll())
        out, err = proc.communicate(timeout=10)
        self.assertEqual(proc.returncode, 37, err)
        self.assertEqual(out, "private input.o -o out.exe --guard-cf --thinlto-jobs=3\n")
        lines = self.trace.read_text().splitlines()
        self.assertEqual(lines[0], "ffmpeg 3 available")
        match = metrics.LINK.fullmatch(lines[1])
        self.assertIsNotNone(match, self.trace.read_text())
        self.assertGreater(float(match[7]), 0.1)
        self.assertGreater(int(match[6]), 0)
        self.assertEqual(match[8], "37")
        fixed = self.invoke(str(wrapper), "input.o", CI_THINLTO_HELPER="", CI_THINLTO_TARGET="mpv",
                            CI_PGO_LLD_FLAGS="profile.a")
        self.assertEqual(fixed.returncode, 37, fixed.stderr)
        self.assertEqual(fixed.stdout, "input.o --guard-cf profile.a --thinlto-jobs=2\n")
        self.assertIn("link mpv 2 fixed", self.trace.read_text())

    def test_four_job_peer_lease_no_deadlock_and_circuit_breaker(self):
        cg = self.root / "cg"
        cg.mkdir()
        (cg / "cpu.max").write_text("max 100000\n")
        (cg / "cpu.stat").write_text("usage_usec 1000000\nnr_throttled 0\nthrottled_usec 0\n")
        (cg / "memory.max").write_text("max\n")
        (cg / "memory.high").write_text(str(15 * 2**30) + "\n")
        (cg / "memory.current").write_text(str(2 * 2**30) + "\n")
        (cg / "memory.swap.max").write_text(str(6 * 2**30) + "\n")
        (cg / "memory.swap.current").write_text("0\n")
        (cg / "memory.events").write_text("oom 0\noom_kill 0\n")
        (self.root / "peer_gate").write_text("")

        mock_ld = self.root / "mock-ld4"
        mock_ld.write_text(textwrap.dedent("""\
            #!/usr/bin/env python3
            import os, sys, time
            from pathlib import Path
            with open("ld.args", "a") as f:
                f.write(" ".join(sys.argv[1:]) + "\\n")
            if os.environ.get("CHECK_PEER_HELD") == "1":
                Path("link_started").touch()
                time.sleep(0.25)
            rc = int(os.environ.get("FAKE_RC", "0"))
            if os.environ.get("SIM_OOM_AFTER") == "1":
                Path(os.environ["SIM_CG_EVENTS"]).write_text("oom 1\\noom_kill 0\\n")
            sys.exit(rc)
        """))
        mock_ld.chmod(0o755)

        driver = self.root / "drv4.py"
        driver.write_text(textwrap.dedent(f"""\
            import os, sys
            from pathlib import Path
            sys.path.insert(0, {str(ROOT / 'scripts')!r})
            import terminal_build as build
            import terminal_thinlto as thin
            cg = Path(os.environ["FAKE_CG"])
            ram = {{"eff_ram_gb": 15.61, "avail_ram_gb": 14.0, "cgroup_ram_gb": None, "cgroup_swap_gb": 6.0}}
            thin.vm.detect_memory = lambda: ram
            thin.vm._meminfo_bytes = lambda k: 14 * 2**30 if k == "MemAvailable" else 6 * 2**30
            thin.vm.detect_cpus = lambda: (4, 4, 4.0, 4)
            sys.exit(build.link(os.environ.get("TEST_TARGET", "ffmpeg"), sys.argv[2], sys.argv[3:], cgroup=cg))
        """))
        env4 = dict(self.env, CI_TERMINAL_FFMPEG_LINK_MAX="4", FAKE_CG=str(cg),
                    SIM_CG_EVENTS=str(cg / "memory.events"))
        ld_cmd = [sys.executable, "-B", str(driver), "link", self.env["CI_LLD_LOCK_FILE"],
                  str(mock_ld), "a.o", "--thinlto-jobs=2"]

        # 1) No peer active -> 4 jobs, holds .peers exclusive until link exits.
        with subprocess.Popen(ld_cmd, cwd=self.root, env=dict(env4, CHECK_PEER_HELD="1"),
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as proc:
            for _ in range(100):
                if (self.root / "link_started").exists():
                    break
                time.sleep(0.01)
            self.assertTrue((self.root / "link_started").exists())
            peer_file = Path(self.env["CI_BUILD_BUDGET_LOCK"] + ".peers")
            with peer_file.open("a") as pfd, self.assertRaises(BlockingIOError):
                fcntl.flock(pfd, fcntl.LOCK_SH | fcntl.LOCK_NB)
            # Spawn a concurrent ordinary package launcher; it must wait until the 4-job link ends.
            t0 = time.monotonic()
            with subprocess.Popen([str(self.launcher), "echo", "peer-done"], cwd=self.root,
                                  env=dict(self.env, CI_THINLTO_TARGET=""), stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, text=True) as peer_proc:
                _, proc_err = proc.communicate(timeout=10)
                self.assertEqual(proc.returncode, 0, proc_err)
                peer_out, peer_err = peer_proc.communicate(timeout=10)
                self.assertEqual(peer_proc.returncode, 0, peer_err)
        self.assertEqual(peer_out, "peer-done\n")
        self.assertGreater(time.monotonic() - t0, 0.15)
        self.assertIn("--thinlto-jobs=4", (self.root / "ld.args").read_text().splitlines()[-1])
        self.assertIn("linkres ffmpeg 2 4 available v2 4 max", self.trace.read_text())

        # 2) Peer ALREADY holds .peers -> immediate 3 busy fallback, no wait or deadlock.
        with peer_file.open("a") as pfd:
            fcntl.flock(pfd, fcntl.LOCK_SH)
            t1 = time.monotonic()
            res_busy = subprocess.run(ld_cmd, check=False, cwd=self.root, env=env4, capture_output=True, text=True, timeout=5)
            self.assertEqual(res_busy.returncode, 0, res_busy.stderr)
            self.assertLess(time.monotonic() - t1, 2.0)
        self.assertIn("--thinlto-jobs=3", (self.root / "ld.args").read_text().splitlines()[-1])
        self.assertIn("ffmpeg 3 busy", self.trace.read_text())

        # 3) Parent FFmpeg build holding LOCK_SH on budget lock (NOT .peers) -> zero self-deadlock, 4 jobs.
        with self.trace.open("a") as bfd:
            fcntl.flock(bfd, fcntl.LOCK_SH)
            res_parent = subprocess.run(ld_cmd, check=False, cwd=self.root, env=env4, capture_output=True, text=True, timeout=5)
            self.assertEqual(res_parent.returncode, 0, res_parent.stderr)
        self.assertIn("--thinlto-jobs=4", (self.root / "ld.args").read_text().splitlines()[-1])

        mpv_env = dict(env4, TEST_TARGET="mpv", CI_TERMINAL_MPV_LINK_MAX="4")

        def check_link(env, expected):
            subprocess.run(ld_cmd, check=True, cwd=self.root, env=env, capture_output=True, timeout=5)
            self.assertIn(f"--thinlto-jobs={expected}", (self.root / "ld.args").read_text().splitlines()[-1])

        # Exercise the actual parent lease through the overlay launcher too.
        parent = subprocess.run([str(self.launcher), *ld_cmd], cwd=self.root, timeout=10,
                                env=dict(mpv_env, CI_THINLTO_TARGET="mpv"), capture_output=True, text=True)
        self.assertEqual(parent.returncode, 0, parent.stderr)
        self.assertIn("--thinlto-jobs=4", (self.root / "ld.args").read_text().splitlines()[-1])
        for target, own, other in (("mpv", mpv_env, env4), ("ffmpeg", env4, mpv_env)):
            with open(f"{self.trace}.{target}.active", "a") as active:
                fcntl.flock(active, fcntl.LOCK_SH)
                check_link(own, 4)
                check_link(other, 3)
        check_link(dict(env4, TEST_TARGET="mpv"), 3)
        check_link(dict(mpv_env, CI_PGO_LLD_FLAGS="enabled"), 3)

        # 4) Ordinary linker failure (rc=37, healthy resources) does NOT trip circuit breaker.
        res_ord = subprocess.run(ld_cmd, check=False, cwd=self.root, env=dict(env4, FAKE_RC="37"),
                                 capture_output=True, text=True, timeout=5)
        self.assertEqual(res_ord.returncode, 37)
        self.assertFalse(Path(f"{self.trace}.no4").exists())
        res_after_ord = subprocess.run(ld_cmd, check=False, cwd=self.root, env=env4,
                                       capture_output=True, text=True, timeout=5)
        self.assertEqual(res_after_ord.returncode, 0)
        self.assertIn("--thinlto-jobs=4", (self.root / "ld.args").read_text().splitlines()[-1])

        # 5) Resource failure (oom delta > 0 with rc=137) trips .no4 -> next link forced to 3 cooldown.
        res_oom = subprocess.run(ld_cmd, check=False, cwd=self.root, env=dict(env4, FAKE_RC="137", SIM_OOM_AFTER="1"),
                                 capture_output=True, text=True, timeout=5)
        self.assertEqual(res_oom.returncode, 137)
        self.assertTrue(Path(f"{self.trace}.no4").exists())
        (cg / "memory.events").write_text("oom 0\noom_kill 0\n")
        res_cool = subprocess.run(ld_cmd, check=False, cwd=self.root, env=env4, capture_output=True, text=True, timeout=5)
        self.assertEqual(res_cool.returncode, 0)
        self.assertIn("--thinlto-jobs=3", (self.root / "ld.args").read_text().splitlines()[-1])
        self.assertIn("ffmpeg 3 cooldown", self.trace.read_text())
        check_link(mpv_env, 3)
        self.assertIn("mpv 3 cooldown", self.trace.read_text())

        # 6) Diagnostic failure (unreadable/corrupt cgroup) degrades to n/a without masking rc.
        bad_cg = self.root / "missing_cg"
        res_diag = subprocess.run(ld_cmd, check=False, cwd=self.root, env=dict(env4, FAKE_CG=str(bad_cg), FAKE_RC="29"),
                                  capture_output=True, text=True, timeout=5)
        self.assertEqual(res_diag.returncode, 29)
        self.assertIn("linkres ffmpeg 2 3 ", self.trace.read_text())

        # 7) FFmpeg object pass remains capped at -j3 even when CI_TERMINAL_FFMPEG_LINK_MAX=4.
        fake_obj = self.root / "obj4.py"
        fake_obj.write_text(textwrap.dedent(f"""\
            import sys
            sys.path.insert(0, {str(ROOT / 'scripts')!r})
            import terminal_build as build
            build.compile_limit = lambda argv: (3, 'available')
            sys.exit(build.build('ffmpeg', sys.argv[2:]))
        """))
        (self.root / "Makefile").write_text(
            "FF_STATIC_DEP_LIBS := obj.a\nall: obj.a\n\t@echo main $(MAKEFLAGS) >> obj.phases\n"
            "obj.a:\n\t@echo pre $(MAKEFLAGS) >> obj.phases; touch obj.a\n"
        )
        res_obj = self.invoke(*self.command, CI_TERMINAL_DRIVER=str(fake_obj), CI_TERMINAL_FFMPEG_LINK_MAX="4")
        self.assertEqual(res_obj.returncode, 0, res_obj.stderr)
        obj_phases = (self.root / "obj.phases").read_text().splitlines()
        self.assertIn("-j3", obj_phases[0])
        self.assertNotIn("-j4", obj_phases[0])
        self.assertIn("-j2", obj_phases[1])

    def test_configure_ld_scope_without_metrics_and_serialized_probes(self):
        wrapper = self.root / "cfg-ld"
        wrapper.write_text('#!/bin/bash\nPROG="$PWD/mock-ld"\n'
                           'exec "$PROG" "$@" -Xlink=-opt:lldlto=3 -Xlink=-opt:lldltocgo=3 --thinlto-jobs=2\n')
        linker = self.root / "mock-ld"
        linker.write_text('#!/bin/bash\nif [[ "$CONF" != 1 ]] && flock -n "$CI_LLD_LOCK_FILE" true; '
                          'then exit 90; fi\nprintf "%s\\n" "$@"\nexit 37\n')
        linker.chmod(0o755)
        self.invoke("bash", "-euc", 'source "$1"; THINLTO_CACHE_DIR="$PWD"; '
                    'LLD_LINK_LOCK_FILE="$CI_LLD_LOCK_FILE"; rewrite_llvm_ld_wrapper cfg-ld wrapper',
                    "_", str(self.script)).check_returncode()
        for target, conf in (("ffmpeg", "1"), ("ffmpeg", "0"), ("c-ares", "1"), ("curl", "0")):
            for timed in (False, True):
                result = self.invoke("bash", str(wrapper), "two words", "-Xlink=-opt:lldlto=2",
                                     CI_THINLTO_TARGET="", CONF=conf, CI_CONFIGURE_TARGET=target,
                                     CI_CONFIGURE_COUNTER=str(self.root / "cnt") if timed else "",
                                     CI_CONFIGURE_TIMER=str(ROOT / "scripts/configure_probe.sh"))
                self.assertEqual(result.returncode, 37, result.stderr)
                expected = ["two words", "-Xlink=-opt:lldlto=2"]
                if (target, conf) != ("ffmpeg", "1"):
                    expected += ["-Xlink=-opt:lldlto=3", "-Xlink=-opt:lldltocgo=3"]
                self.assertEqual(result.stdout.splitlines(), expected + ["--thinlto-jobs=2"])
        self.assertEqual(self.trace.read_text().count("probe l "), 4)

    def test_ffmpeg_configure_independent_timing_and_counters(self):
        llvm = self.root / "toolchain/llvm"
        llvm.mkdir(parents=True)
        cc_tmpl = llvm / "llvm-compiler.in"
        cc_tmpl.write_text('#!/bin/bash\nPROG="$PWD/cfg-cc"\n$CCACHE "$PROG" "$@"\n')
        ld_tmpl = self.root / "cfg-ld"
        ld_tmpl.write_text('#!/bin/bash\nPROG="$PWD/cfg-ld-bin"\n"$PROG" "$@"\n')
        ld_tmpl.chmod(0o755)
        cfg_cc = self.root / "cfg-cc"
        cfg_cc.write_text('#!/bin/bash\n[ "${CONF:-0}" = "1" ] || exit 91\nsleep 0.01\nexit 0\n')
        cfg_cc.chmod(0o755)
        cfg_ld = self.root / "cfg-ld-bin"
        cfg_ld.write_text('#!/bin/bash\n[ "${CONF:-0}" = "1" ] || exit 92\nexit 0\n')
        cfg_ld.chmod(0o755)
        setup = (
            'source "$1"; REPO_DIR=$PWD; THINLTO_CACHE_DIR="$PWD"; '
            'LLD_LINK_LOCK_FILE="$CI_LLD_LOCK_FILE"; '
            'patch_llvm_compiler_template; patch_llvm_compiler_template; '
            'rewrite_llvm_ld_wrapper cfg-ld template; rewrite_llvm_ld_wrapper cfg-ld wrapper'
        )
        self.invoke("bash", "-euc", setup, "_", str(self.script)).check_returncode()

        mini_cfg = self.root / "mini_configure"
        mini_cfg.write_text(textwrap.dedent("""\
            #!/bin/bash
            set -e
            echo "argv=$*"
            echo "stderr-check" >&2
            CONF=1 bash "$PWD/toolchain/llvm/llvm-compiler.in" -c probe1.c -O3 -flto -O0 -fno-lto -DPRIVATE_VALUE
            CONF=1 bash "$PWD/toolchain/llvm/llvm-compiler.in" -c probe2.c -O0 -fno-lto -O3 @private.rsp
            CONF=1 bash "$PWD/cfg-ld" probe.o --thinlto-jobs=2 -o probe.exe -O0 --lto-O0 --lto-CGO0
            CONF=1 bash "$PWD/cfg-ld" -Xlink=-opt:lldlto=3 -O0 --lto-O0 --lto-CGO0
            exit "${CFG_RC:-0}"
        """))
        mini_cfg.chmod(0o755)

        cfg_env = dict(self.env, CI_THINLTO_TARGET="", CI_CONFIGURE_TARGET="ffmpeg",
                       CI_TERMINAL_FFMPEG_LINK_MAX="4")
        res = subprocess.run([str(self.launcher), "bash", str(mini_cfg), "--enable-test"],
                             check=False, cwd=self.root, env=cfg_env, capture_output=True, text=True, timeout=10)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("argv=--enable-test", res.stdout)
        self.assertIn("stderr-check", res.stderr)
        lines = self.trace.read_text().splitlines()
        # No final-link or clang-c lines emitted for CONF=1 configure probes.
        self.assertFalse(any(line.startswith(("link ", "linkres ", "cc ", "ffmpeg ")) for line in lines), lines)
        cfg_lines = [line for line in lines if line.startswith("configure ffmpeg ")]
        self.assertEqual(len(cfg_lines), 1, lines)
        match = metrics.CONFIGURE.fullmatch(cfg_lines[0])
        self.assertIsNotNone(match, cfg_lines[0])
        self.assertGreater(float(match[2]), 0)
        self.assertEqual(match[7], "2")
        self.assertEqual(match[8], "2")
        self.assertEqual(match[15], "0")

        report = io.StringIO()
        with contextlib.redirect_stdout(report):
            metrics.terminal_report("main", lines)
        summary = report.getvalue()
        self.assertIn("[ffmpeg-configure-compiler] phase=main timed=2/2", summary)
        self.assertIn("expected=O0,fno-lto matched=1 unverified=1 rsp=1", summary)
        self.assertIn("[ffmpeg-configure-linker] phase=main timed=2/2", summary)
        self.assertIn("expected=O0,lto-O0,lto-CGO0 matched=2 unverified=0 rsp=0 xlink_lto=0 O0=2 lto_O0=2 lto_CGO0=2", summary)
        self.assertIn("O0=1 fno_lto=2", summary)
        self.assertNotIn("PRIVATE_VALUE", self.trace.read_text())
        self.assertNotIn("private.rsp", self.trace.read_text())
        self.assertGreater(sum(float(m[8]) for line in lines if (m := metrics.PROBE.fullmatch(line))), 0)

        # Peer holding budget lock -> peer_overlap=yes, and failing configure preserves exact rc.
        with self.trace.open("a") as lease:
            fcntl.flock(lease, fcntl.LOCK_SH)
            failed = subprocess.run([str(self.launcher), "bash", str(mini_cfg)],
                                    check=False, cwd=self.root, env=dict(cfg_env, CFG_RC="42"),
                                    capture_output=True, text=True, timeout=10)
        self.assertEqual(failed.returncode, 42)
        cfg_lines = [line for line in self.trace.read_text().splitlines() if line.startswith("configure ffmpeg ")]
        self.assertEqual(len(cfg_lines), 2)
        match2 = metrics.CONFIGURE.fullmatch(cfg_lines[1])
        self.assertIsNotNone(match2, cfg_lines[1])
        self.assertEqual(match2[6], "yes")
        self.assertEqual(match2[15], "42")
        # Per-invocation temporary counter/statslog files are cleaned up.
        self.assertEqual(list(self.root.glob("trace.ffmpeg-cfg.*")), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)

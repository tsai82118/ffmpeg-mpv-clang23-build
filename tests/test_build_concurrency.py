#!/usr/bin/env python3
"""Run with GNU Make and util-linux flock on the Linux build host."""

import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest


ROOT = Path(__file__).resolve().parents[1]
MAKE = ["bash", str(ROOT / "overlays/safe_make.sh")]


@unittest.skipUnless(sys.platform == "linux" and shutil.which("make") and shutil.which("flock"),
                     "requires Linux, GNU Make and flock")
class BuildConcurrencyTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.env = {k: v for k, v in os.environ.items()
                    if not k.startswith(("CI_SAFE_MAKE", "CI_INSTALL_LOCK", "MAKEFLAGS", "MFLAGS"))}
        self.env["CI_INSTALL_LOCK_FILE"] = str(self.root / "shared prefix.lock")

    def make(self, makefile):
        (self.root / "Makefile").write_text(makefile, encoding="utf-8")
        return subprocess.run([*MAKE, "-j4", "out"], cwd=self.root, env=self.env, timeout=15,
                              text=True, capture_output=True)

    def test_partial_target_cannot_hide_error(self):
        result = self.make("out:\n\t@echo broken > out; echo compile-error >&2; exit 1\n")
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("compile-error", result.stderr)
        self.assertNotIn("retry", result.stderr)
        self.assertFalse((self.root / "out").exists())

    def test_normal_compile_keeps_parallel_jobs(self):
        result = self.make(
            "out: a b\n"
            "a b:\n"
            "\t@touch $@; for i in $$(seq 100); do "
            "if test -f a && test -f b; then exit 0; fi; sleep 0.02; done; exit 1\n"
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("retry", result.stderr)

    def test_transient_failure_forces_rebuild_even_if_precious(self):
        result = self.make(
            ".PRECIOUS: out\nout:\n"
            "\t@if ! test -f out; then echo broken > out; echo 'Text file busy' >&2; exit 1; fi\n"
            "\t@echo complete > out\n"
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.root / "out").read_text().strip(), "complete")
        self.assertEqual(result.stderr.count("forcing one serial rebuild"), 1)

    def test_retry_trace_records_both_outcomes(self):
        trace = self.root / "retries"
        self.env["CI_RETRY_LOG"] = str(trace)
        for again in ("true", "false"):
            with self.subTest(again=again):
                trace.write_text("")
                (self.root / "attempt").unlink(missing_ok=True)
                result = self.make(
                    "out:\n\t@if ! test -f attempt; then touch attempt; echo ETXTBSY >&2; exit 1; fi\n"
                    f"\t@{again}\n"
                )
                expected = 0 if again == "true" else 2
                self.assertEqual(result.returncode, expected, result.stderr)
                start, end = trace.read_text().splitlines()
                self.assertIn("first_exit=2 reason=ETXTBSY", start)
                self.assertIn(f"retry_exit={expected}", end)
                self.assertEqual(start.split()[0], end.split()[0])

    def test_exit_trap_preserves_failure_and_cleanup(self):
        # A real build-ci entry point with no dependencies installed or downloaded.
        script = ROOT / "scripts/build-ci.sh"
        args = ["--work-dir", str(self.root), "--ccache-dir", str(self.root / "cache"),
                "--out-dir", str(self.root / "out")]
        driver = """
source "$1"
shift
ensure_host_deps() {
    FULL_LTO_WRAPPERS_ACTIVE=1
    printf '%s\\n' 'first_exit=2 reason=ETXTBSY' 'retry_exit=2' > "$CI_RETRY_LOG"
    bash -c 'exit 37'
}
restore_full_lto_clang_wrappers() { echo restored; }
fix_host_ownership() { echo ownership; }
main "$@"
"""
        result = subprocess.run(["bash", "-c", driver, "_", str(script), *args],
                                cwd=self.root, env=self.env, capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 37, result.stderr)
        self.assertIn("stage=host-dependencies file=build-ci.sh line=7 exit_code=37", result.stderr)
        self.assertIn("[retry] retry_exit=2", result.stderr)
        self.assertIn("oom_kill=", result.stderr)
        self.assertIn("restored", result.stdout)
        self.assertIn("ownership", result.stdout)
        self.assertFalse(list(self.root.glob(".ci-retry.*")))
        invalid = subprocess.run(["bash", str(script), "--bad-option"], cwd=self.root, env=self.env,
                                 capture_output=True, text=True, timeout=15)
        self.assertEqual(invalid.returncode, 2)
        source = script.read_text().splitlines()
        location = next(i for i, line in enumerate(source, 1) if "Unknown arg:" in line)
        self.assertIn(f"stage=arguments file=build-ci.sh line={location} exit_code=2", invalid.stderr)
        help_run = subprocess.run(["bash", str(script), "--help"], cwd=self.root, env=self.env,
                                  capture_output=True, text=True, timeout=15, check=True)
        self.assertNotIn("[ci-failure]", help_run.stderr)

    def test_ninja_failure_context_before_prune(self):
        script = ROOT / "scripts/build-ci.sh"
        source = script.read_text()
        # Exercise the actual pipeline and the EXIT trap without building the full toolchain.
        start = source.index("CI_STAGE=ninja\n")
        end = source.index("BUILD_INCREMENTAL_OK=1", start)
        driver = """
source "$1"
shift
fix_host_ownership() { :; }
cleanup_thinlto_cache() { echo pruned >&2; }
report_ccache_stats() { :; }
ninja() {
    mkdir -p "$BUILD_DIR/packages/pkg-prefix/src/pkg-stamp"
    echo 'cc: fatal error: missing.h' > "$BUILD_DIR/packages/pkg-prefix/src/pkg-stamp/pkg-build-err.log"
    echo 'FAILED: packages/pkg-prefix/src/pkg-stamp/pkg-build'
    return 42
}
ensure_host_deps() {
    TOP_NINJA_JOBS=2
    HEARTBEAT_INTERVAL=0
    if [[ -n "${CI_MIRROR_PINS:-}" ]]; then MIRROR_ARGS=(--mirror-pins "$CI_MIRROR_PINS"); fi
""" + source[start:end] + """
}
main "$@"
"""
        result = subprocess.run(["bash", "-c", driver, "_", str(script), "--work-dir", str(self.root),
                                 "--ccache-dir", str(self.root / "cache"), "--out-dir", str(self.root / "out")],
                                cwd=self.root, env=self.env, capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 42, result.stderr)
        self.assertIn("stage=ninja", result.stderr)
        self.assertIn("exit_code=42", result.stderr)
        self.assertIn("cc: fatal error: missing.h", result.stderr)
        self.assertLess(result.stderr.index("[FIRST ERROR]"), result.stderr.index("pruned"))
        self.assertIn("[build-perf] phase=main", result.stdout)
        self.assertIn("[ccache] phase=main delta", result.stdout)

        # A failed prefetch must preserve both the actual download error and
        # the fallback status through tee and EXIT without starting mpv.
        fake_ninja = self.root / "ninja"
        fake_ninja.write_text("""#!/bin/bash
set -eu
[[ "$3" == mujs-download ]]
stamp=packages/mujs-prefix/src/mujs-stamp
mkdir -p "$2/$stamp"
echo "FAILED: $stamp/mujs-download"
if [[ -z "${GIT_CONFIG_COUNT:-}" || "$GIT_CONFIG_COUNT" == 0 ]]; then
    echo "fatal: HTTP 504" > "$2/$stamp/mujs-download-err.log"
    exit 1
fi
echo "fatal: HTTP 503" > "$2/$stamp/mujs-download-err.log"
exit 37
""")
        fake_ninja.chmod(0o755)
        env = dict(self.env, CI_MIRROR_PINS=json.dumps({"mujs": "a" * 40}),
                   GIT_CONFIG_COUNT="0", PATH=f"{self.root}:{self.env['PATH']}")
        result = subprocess.run(["bash", "-c", driver, "_", str(script), "--work-dir", str(self.root),
                                 "--ccache-dir", str(self.root / "cache"), "--out-dir", str(self.root / "out")],
                                cwd=self.root, env=env, capture_output=True, text=True, timeout=15, check=False)
        self.assertEqual(result.returncode, 37, result.stderr)
        self.assertIn("HTTP 504, retrying", result.stdout)
        self.assertIn("exit_code=37", result.stderr)
        self.assertIn("mujs-download-err.log:1 fatal: HTTP 503", result.stderr)
        self.assertNotIn("[build-perf] phase=main", result.stdout)
        self.assertNotIn("missing.h", result.stderr)

        # A successful download process is not proof of a checkout. Exercise
        # the real preflight and outer Actions filter before any compilation.
        fake_ninja.write_text("#!/bin/bash\nexit 0\n")
        packages = self.root / "mpv-winbuild-cmake/packages"
        packages.mkdir(parents=True)
        (packages / "mujs.cmake").write_text("""ExternalProject_Add(mujs
    GIT_REPOSITORY https://user:sentinel@example.invalid/lib.git?token=hidden
    GIT_TAG HEAD
)
""")
        env.update(RECIPE_COMMIT="b" * 40, GITHUB_ACTIONS="true", CI_RETRIES_LEFT="0")
        result = subprocess.run(
            [sys.executable, "-B", ROOT / "scripts/build_diagnostics.py", "run", "build",
             "bash", "-c", driver, "_", script, "--work-dir", self.root,
             "--ccache-dir", self.root / "cache", "--out-dir", self.root / "out"],
            cwd=self.root, env=env, capture_output=True, text=True, timeout=15, check=False,
        )
        self.assertEqual(result.returncode, 1, result.stdout)
        errors = [line for line in result.stdout.splitlines() if line.startswith("::error ")]
        self.assertEqual(len(errors), 1, result.stdout)
        for field in ("revision-preflight", "mujs", "observed_url=[redacted]", "observed_ref=HEAD",
                      "observed_base_sha=", "checkout=missing", "stamp=missing", "(exit 1)"):
            self.assertIn(field, errors[0])
        self.assertNotRegex(result.stdout + result.stderr, r"sentinel|hidden|missing\.h|phase=main")

    def test_terminal_link_probe_runs_inside_lock_and_preserves_flags(self):
        script = ROOT / "scripts/build-ci.sh"
        wrapper = self.root / "ld"
        wrapper.write_text('#!/bin/bash\nPROG="$PWD/mock ld"\nFLAGS="--guard-cf"\n'
                           '"$PROG" "$@" $FLAGS --thinlto-jobs=2\n')
        wrapper.chmod(0o755)
        fake = self.root / "mock ld"
        fake.write_text("#!/usr/bin/env python3\nimport json,sys\nprint(json.dumps(sys.argv[1:]))\n"
                        "sys.exit(37 if 'bad.o' in sys.argv else 0)\n")
        fake.chmod(0o755)
        helper = self.root / "probe.py"
        helper.write_text(textwrap.dedent(f"""\
            import fcntl, os, runpy, sys
            sys.path.insert(0, {str(script.parent)!r})
            import detect_vm_resources as vm
            with open("link.lock", "a") as lock:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    pass
                else:
                    raise AssertionError("resource probe outside LLD lock")
            vm.detect_memory = lambda: dict(eff_ram_gb=15.61, avail_ram_gb=int(os.environ["FREE_GB"]),
                                            cgroup_ram_gb=None, cgroup_swap_gb=6)
            vm.detect_cpus = lambda: (4, 4, 4, 4)
            vm._meminfo_bytes = lambda key: 6 * 2**30
            vm._read_text = lambda path: "oom 0\\noom_kill 0" if path.name == "memory.events" else ""
            runpy.run_path({str(script.parent / "terminal_thinlto.py")!r}, run_name="__main__")
        """))
        env = dict(self.env, CI_LLD_LOCK_FILE=str(self.root / "link.lock"), CI_THINLTO_HELPER=str(helper),
                   CI_THINLTO_TRACE=str(self.root / "trace"), FREE_GB="14", CI_THINLTO_TARGET="ffmpeg",
                   FULL_LTO_PROMOTE="0", LTO="1", CONF="0", CI_PGO_LLD_FLAGS="")
        setup = """
source "$1"
THINLTO_CACHE_DIR="$PWD"
LLD_LINK_LOCK_FILE="$CI_LLD_LOCK_FILE"
rewrite_llvm_ld_wrapper ld template
rewrite_llvm_ld_wrapper ld wrapper
"""
        subprocess.run(["bash", "-eu", "-c", setup, "_", str(script)], cwd=self.root, env=env,
                       capture_output=True, timeout=10, check=True)
        self.assertEqual(wrapper.read_text().count("CI_THINLTO_TARGET"), 1)
        for overrides, jobs in [
                ({}, 3), ({"CI_THINLTO_TARGET": "mpv", "CI_PGO_LLD_FLAGS": "profile.a"}, 3),
                ({"FREE_GB": "5"}, 2), ({"CI_THINLTO_TARGET": "opus"}, 2), ({"CONF": "1"}, 2),
                ({"CI_LLD_LOCK_FILE": ""}, 2), ({"FULL_LTO_PROMOTE": "1"}, 2), ({"LTO": "0"}, 2),
                ({"CI_THINLTO_HELPER": ""}, 2)]:
            with self.subTest(overrides=overrides):
                result = subprocess.run([str(wrapper), "test input.o", "-o", "out.exe"], cwd=self.root,
                                        env=dict(env, **overrides), capture_output=True, text=True, timeout=10)
                self.assertEqual(result.returncode, 0, result.stderr)
                expected = ["test input.o", "-o", "out.exe", "--guard-cf"]
                if overrides.get("CI_PGO_LLD_FLAGS"):
                    expected.append("profile.a")
                self.assertEqual(json.loads(result.stdout), expected + [f"--thinlto-jobs={jobs}"])
        failed = subprocess.run([str(wrapper), "bad.o"], cwd=self.root, env=env,
                                capture_output=True, text=True, timeout=10)
        self.assertEqual(failed.returncode, 37, failed.stderr)
        self.assertEqual((self.root / "trace").read_text().splitlines(),
                         ["ffmpeg 3 available", "mpv 3 available", "ffmpeg 2 limited", "ffmpeg 3 available"])

    def test_terminal_link_manual_limits_and_console_trace(self):
        script = ROOT / "scripts/build-ci.sh"
        source = script.read_text()
        start = source.index('THINLTO_JOBS="${USER_LTO_JOBS_OVERRIDE')
        end = source.index("export CI_THINLTO_HELPER", start) + len("export CI_THINLTO_HELPER")
        body = """
source "$1"
shift
parse_args "$@"
CI_THINLTO_HELPER=""
AUTO_THINLTO_JOBS=2
AUTO_TERMINAL_THINLTO_JOBS=3
""" + source[start:end] + """
echo "jobs=$THINLTO_JOBS limit=$TERMINAL_THINLTO_JOBS"
if [[ -n "$CI_THINLTO_HELPER" ]]; then
    WORK_DIR="$PWD"
    BUILD_DIR="$PWD"
    start_build_metrics pgo-gen
    printf '%s\\n' 'mpv 3 available' 'mpv 3 available' 'ffmpeg 2 oom' 'secret-line' > "$CI_THINLTO_TRACE"
    finish_build_metrics pgo-gen
fi
"""
        for args, lock, expected in [([], "1", "2 limit=3"), (["--lto-jobs", "2"], "1", "2 limit=2"),
                                     (["--lto-jobs", "1"], "1", "1 limit=1"), ([], "0", "2 limit=2"),
                                     (["--no-fast-opt"], "1", "2 limit=2")]:
            run = subprocess.run(["bash", "-eu", "-c", body, "_", str(script), *args], cwd=self.root,
                                 env=dict(self.env, SERIALIZE_LLD_LINKS=lock), capture_output=True, text=True, timeout=10)
            self.assertEqual(run.returncode, 0, run.stderr)
            self.assertIn("jobs=" + expected, run.stdout)
            self.assertNotIn("secret-line", run.stdout)
            if expected.endswith("3"):
                self.assertIn("[thinlto] phase=pgo-gen target=mpv jobs=3 reason=available links=2", run.stdout)
                self.assertIn("target=ffmpeg jobs=2 reason=oom links=1", run.stdout)
                self.assertFalse(list(self.root.glob(".ci-thinlto.*")))
            else:
                self.assertNotIn("[thinlto]", run.stdout)

    def test_terminal_ffmpeg_four_job_export_gating(self):
        script = ROOT / "scripts/build-ci.sh"
        source = script.read_text()
        start = source.index('THINLTO_JOBS="${USER_LTO_JOBS_OVERRIDE')
        end = source.index("export CI_TERMINAL_FFMPEG_LINK_MAX", start) + len("export CI_TERMINAL_FFMPEG_LINK_MAX")
        body = """
source "$1"
shift
parse_args "$@"
CI_THINLTO_HELPER=""
AUTO_THINLTO_JOBS=2
AUTO_TERMINAL_THINLTO_JOBS=3
AUTO_TERMINAL_MPV_THINLTO_JOBS="${FAKE_MPV_MAX:-4}"
AUTO_TERMINAL_FFMPEG_THINLTO_JOBS="${FAKE_FF_MAX:-4}"
SUB_MAKEJOBS="${USER_JOBS_OVERRIDE:-2}"
AUTO_JOB_BUDGET="${FAKE_BUDGET:-4}"
""" + source[start:end] + """
echo "mpv_limit=$TERMINAL_MPV_THINLTO_JOBS env=${CI_TERMINAL_MPV_LINK_MAX:-off}"
echo "ff_limit=$TERMINAL_FFMPEG_THINLTO_JOBS env=${CI_TERMINAL_FFMPEG_LINK_MAX:-off}"
"""
        cases = [
            ([], {}, "ff_limit=4 env=4"),
            (["--jobs", "2"], {}, "ff_limit=3 env=off"),
            (["--top-jobs", "2"], {}, "ff_limit=3 env=off"),
            (["--lto-jobs", "2"], {}, "ff_limit=2 env=off"),
            (["--cargo-jobs", "2"], {}, "ff_limit=3 env=off"),
            ([], {"CARGO_BUILD_JOBS": "2"}, "ff_limit=3 env=off"),
            (["--no-fast-opt"], {}, "ff_limit=2 env=off"),
            ([], {"SERIALIZE_LLD_LINKS": "0"}, "ff_limit=2 env=off"),
            ([], {"FAKE_BUDGET": "3"}, "ff_limit=3 env=off"),
            ([], {"FAKE_MPV_MAX": "3"}, "ff_limit=4 env=4"),
            ([], {"FAKE_FF_MAX": "3"}, "ff_limit=3 env=off"),
        ]
        for args, extra, expected in cases:
            with self.subTest(args=args, extra=extra):
                env = dict(self.env, **extra)
                if "CARGO_BUILD_JOBS" in extra:
                    env["USER_CARGO_JOBS_ENV"] = extra["CARGO_BUILD_JOBS"]
                run = subprocess.run(["bash", "-eu", "-c", body, "_", str(script), *args], check=False, cwd=self.root,
                                     env=env, capture_output=True, text=True, timeout=10)
                self.assertEqual(run.returncode, 0, run.stderr)
                self.assertIn(expected, run.stdout)
                mpv = expected.replace("ff_limit", "mpv_limit")
                if "FAKE_MPV_MAX" in extra:
                    mpv = "mpv_limit=3 env=off"
                if "FAKE_FF_MAX" in extra:
                    mpv = "mpv_limit=4 env=4"
                self.assertIn(mpv, run.stdout)

    def test_cpu_heartbeat_interval_and_phase_reset(self):
        body = """
source "$1"
date() { echo "$now"; }
_hb_cpu_usage_usec() { echo "$fake_usage"; }
_hb_top_summary() { :; }
_hb_latest_subbuild_log() { :; }
sleep() { return 1; }
now=100 fake_usage=5000000
ci_heartbeat_sample .
now=190 fake_usage=230000000
ci_heartbeat_sample .
now=280 fake_usage=400
ci_heartbeat_sample .
now=370 fake_usage=""
ci_heartbeat_sample .
now=460 fake_usage=5000000
ci_heartbeat_sample .
now=550 fake_usage=95000000
start_ci_heartbeat . 90 pgo
stop_ci_heartbeat
"""
        run = subprocess.run(["bash", "-eu", "-c", body, "_", str(ROOT / "scripts/ci_heartbeat.sh")],
                             cwd=self.root, env=self.env, text=True, capture_output=True, timeout=10, check=True)
        values = [line.split("interval_avg_cpus=")[1].split()[0] for line in run.stdout.splitlines()]
        self.assertEqual(values, ["n/a", "2.50", "n/a", "n/a", "n/a", "n/a"])

    def test_workflow_cleanup_serial_timing_and_failures(self):
        workflow = (ROOT / ".github/workflows/daily-build.yml").read_text()
        step = workflow.split("- name: Free runner disk space", 1)[1].split("run: |\n", 1)[1]
        body = textwrap.dedent(step.split("\n      - name:", 1)[0])
        # Isolate PATH completely. Neither a real sudo nor rm is available to this step.
        for tool in ("bash", "df"):
            (self.root / tool).symlink_to(shutil.which(tool))
        sudo = self.root / "sudo"
        sudo.write_text(f"#!{sys.executable}\n" + textwrap.dedent("""\
            import os, sys, time
            from pathlib import Path
            def record(event):
                with open("events", "a") as out:
                    print(event, file=out)
            if sys.argv[1:] == ["docker", "image", "prune", "-af"]:
                record("prune")
                sys.exit(7)
            assert sys.argv[1:4] == ["rm", "-rf", "--"]
            path = sys.argv[4]
            record("start " + path)
            time.sleep(0.05)
            record("end " + path)
            sys.exit(9 if path == os.environ["FAIL_PATH"] else 0)
        """))
        sudo.chmod(0o755)
        paths = ["/usr/share/dotnet", "/usr/local/lib/android", "/opt/ghc", "/usr/local/share/boost",
                 "/usr/local/.ghcup"]
        events = self.root / "events"
        for failed in ("", paths[0]):
            events.write_text("")
            env = dict(self.env, PATH=str(self.root), FAIL_PATH=failed)
            run = subprocess.run(["bash", "-e", "-c", body], env=env, cwd=self.root, timeout=10,
                                 capture_output=True, text=True)
            self.assertEqual(run.returncode, 9 if failed else 0, run.stderr)
            self.assertIn("prune_exit=7", run.stdout)
            self.assertIn("workers=1", run.stdout)
            self.assertEqual(run.stdout.count("[cleanup] path="), len(paths))
            for path in paths:
                self.assertRegex(run.stdout, rf"path={path} elapsed_s=\d+ exit={9 if path == failed else 0}")
            if failed:
                self.assertIn("exit=9", run.stdout)
            rows = events.read_text().splitlines()
            self.assertEqual(rows.pop(), "prune")
            self.assertEqual(rows, [f"{event} {path}" for path in paths for event in ("start", "end")])

    def test_workflow_clone_retry_and_masking(self):
        workflow = (ROOT / ".github/workflows/daily-build.yml").read_text()
        step = workflow.split("- name: Clone shinchiro/", 1)[1].split("run: |\n", 1)[1].split("\n      - name:", 1)[0]
        # Isolate all paths and use a fake Git. No network or real retry delays.
        tools = self.root / "tools"
        tools.mkdir()
        git = tools / "git"
        git.write_text("#!/bin/sh\n"
                       "if test -f attempted && test \"$RECOVER\" = yes; then exit 0; fi\n"
                       "touch attempted\necho 'fatal: https://name:PRIVATE_MARKER@example.org' >&2\nexit 128\n")
        git.chmod(0o755)
        (self.root / "scripts").mkdir()
        shutil.copy2(ROOT / "scripts/build_diagnostics.py", self.root / "scripts")
        body = "sleep() { :; }\n" + textwrap.dedent(step).replace("/tmp/recipe", "./recipe")
        for recover, exit_code, attempt in (("yes", 0, 2), ("no", 128, 3)):
            (self.root / "attempted").unlink(missing_ok=True)
            env = dict(self.env, PATH=f"{tools}:{self.env['PATH']}", RECOVER=recover, GITHUB_ACTIONS="true")
            run = subprocess.run(["bash", "-eo", "pipefail", "-c", body], cwd=self.root, env=env,
                                 capture_output=True, text=True, timeout=15)
            self.assertEqual(run.returncode, exit_code, run.stderr)
            self.assertNotIn("PRIVATE_MARKER", run.stdout + run.stderr)
            self.assertEqual(run.stdout.count("::error title=CI failure::"), int(exit_code != 0))
            self.assertIn("attempt=1 exit_code=128", run.stderr)
            self.assertIn(f"attempt={attempt} exit_code={exit_code}", run.stdout + run.stderr)

    def test_shared_prefix_lock_preserves_build_parallelism(self):
        import fcntl
        sys.path.insert(0, str(ROOT / "overlays"))
        self.addCleanup(sys.path.pop, 0)
        from apply_build_limits import install_guard

        (self.root / "Makefile").write_text(
            "install:\n\t@echo installed >> result\n"
            "compile:\n\t@echo compiled > build\n", encoding="utf-8")
        trace = self.root / "install.trace"
        self.env["CI_THINLTO_TRACE"] = str(trace)
        guard = shlex.split(install_guard("fixture").replace("${MINGW_INSTALL_PREFIX}/.ci-install.lock", self.env["CI_INSTALL_LOCK_FILE"]))
        helper = ("import sys; sys.path.insert(0,sys.argv[1]); from wave3_helper import install_lock\n"
                  "with install_lock():\n    open('helper', 'w').close()")
        # A Python helper, a standalone make and a CMake-wrapped make must
        # contend for one lock. A compile can finish before it is released.
        commands = [[*MAKE, "-j4", "install"], [*guard, *MAKE, "-j4", "install"],
                    [sys.executable, "-B", "-c", helper, str(ROOT / "overlays")]]
        workers = []
        try:
            with open(self.env["CI_INSTALL_LOCK_FILE"], "a") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                for cmd in commands:
                    workers.append(subprocess.Popen(cmd, cwd=self.root, env=self.env))
                subprocess.run([*MAKE, "-j4", "compile"], cwd=self.root, env=self.env, check=True, timeout=10)
                self.assertTrue((self.root / "build").is_file())
                independent = self.root / "independent"
                independent.mkdir()
                (independent / "Makefile").write_text("install:\n\t@touch installed\n", encoding="utf-8")
                other_env = dict(self.env, CI_INSTALL_LOCK_FILE=str(independent / "another.lock"))
                subprocess.run([*MAKE, "-j4", "install"], cwd=independent, env=other_env, check=True, timeout=10)
                self.assertTrue((independent / "installed").exists())
                for proc in workers:
                    with self.assertRaises(subprocess.TimeoutExpired):
                        proc.wait(timeout=0.15)
                self.assertFalse((self.root / "result").exists())
                self.assertFalse((self.root / "helper").exists())
            for proc in workers:
                self.assertEqual(proc.wait(timeout=10), 0)
            self.assertEqual((self.root / "result").read_text().splitlines(), ["installed"] * 2)
            self.assertTrue((self.root / "helper").exists())
            samples = [line.split() for line in trace.read_text().splitlines()]
            self.assertCountEqual([row[1] for row in samples], ["fixture", "safe-make", "safe-make", "wave3"])
            self.assertGreaterEqual(sum(float(row[2]) > 0.1 for row in samples), 3)
            self.assertTrue(all(float(row[3]) >= 0 for row in samples))
            for dest in (trace, self.root):
                result = subprocess.run([*guard, "bash", "-c", "exit 37"], cwd=self.root,
                                        env=dict(self.env, CI_THINLTO_TRACE=str(dest)), timeout=10)
                self.assertEqual(result.returncode, 37)
            self.assertEqual(len(trace.read_text().splitlines()), 5)
        finally:
            for proc in workers:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait()


if __name__ == "__main__":
    unittest.main(verbosity=2)

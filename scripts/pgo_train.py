#!/usr/bin/env python3
"""Run a balanced, deterministic Wine64 training suite to collect LLVM PGO profiles (.profraw -> .profdata)."""

from __future__ import annotations

import argparse
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time


def posix_to_wine_path(p: Path) -> str:
    resolved = str(p.resolve())
    return "Z:" + resolved.replace("/", "\\")


def _read_first_line(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="ignore").strip().splitlines()[0].strip()
    except (OSError, IndexError):
        return ""


def detect_effective_cpus() -> int:
    """Detect effective host/cgroup vCPU count."""
    physical = max(1, int(os.cpu_count() or 2))
    try:
        affinity = len(os.sched_getaffinity(0))
    except (AttributeError, OSError):
        affinity = physical

    cgroup_cpus: float | None = None
    cpu_max = _read_first_line(Path("/sys/fs/cgroup/cpu.max"))
    if cpu_max:
        parts = cpu_max.split()
        if len(parts) == 2 and parts[0] != "max":
            try:
                quota, period = int(parts[0]), int(parts[1])
                if quota > 0 and period > 0:
                    cgroup_cpus = quota / period
            except ValueError:
                pass
    else:
        q_str = _read_first_line(Path("/sys/fs/cgroup/cpu/cpu.cfs_quota_us"))
        p_str = _read_first_line(Path("/sys/fs/cgroup/cpu/cpu.cfs_period_us"))
        if q_str and p_str:
            try:
                quota, period = int(q_str), int(p_str)
                if quota > 0 and period > 0:
                    cgroup_cpus = quota / period
            except ValueError:
                pass

    eff = min(physical, affinity)
    if cgroup_cpus is not None:
        eff = min(eff, max(1, int(math.floor(cgroup_cpus + 0.05))))
    return max(1, eff)


def compute_step_timeout(eff_cpus: int) -> int:
    """Scale per-workload Wine64 timeout for lower vCPU VMs (Free Colab 2 vCPU / GHA 4 vCPU)."""
    if eff_cpus <= 2:
        return 480
    if eff_cpus <= 4:
        return 300
    return 180


def host_supports_avx2(cpuinfo_path: Path = Path("/proc/cpuinfo")) -> bool:
    """Check whether the Linux host CPU exposes AVX2 flags required to run x86-64-v3 binaries under Wine64."""
    try:
        text = cpuinfo_path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return False
    for line in text.splitlines():
        if line.lower().startswith("flags"):
            flags = set(line.split(":", 1)[-1].split())
            if "avx2" in flags:
                return True
    return False


class SharedXvfb:
    """Start one lightweight Xvfb server for the entire Wine64 training session."""

    def __init__(self) -> None:
        self.proc: subprocess.Popen[bytes] | None = None
        self.display: str | None = None

    def __enter__(self) -> str | None:
        if os.environ.get("DISPLAY"):
            return os.environ["DISPLAY"]
        xvfb = shutil.which("Xvfb")
        if not xvfb:
            return None
        for disp_num in range(95, 115):
            lock_file = Path(f"/tmp/.X{disp_num}-lock")
            if lock_file.exists():
                continue
            disp = f":{disp_num}"
            proc = subprocess.Popen(
                [xvfb, disp, "-screen", "0", "1280x720x24", "-nolisten", "tcp"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            time.sleep(0.35)
            if proc.poll() is None:
                self.proc = proc
                self.display = disp
                return disp
        return None

    def __exit__(self, *_exc: object) -> None:
        if self.proc is not None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
            self.proc = None


def run_wine(
    wine_bin: str,
    exe: Path,
    args: list[str],
    env: dict[str, str],
    cwd: Path,
    timeout: int = 180,
) -> tuple[int, str]:
    cmd = [wine_bin, str(exe), *args]
    try:
        res = subprocess.run(
            cmd,
            cwd=cwd,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            errors="replace",
            timeout=timeout,
        )
        return res.returncode, res.stdout
    except subprocess.TimeoutExpired:
        return 124, "TIMEOUT"


def build_training_steps(work_dir: Path, has_vmaf: bool) -> list[tuple[str, str, list[str]]]:
    """Return list of (label, exe_name, args) covering encode, decode, filters, VMAF, probe, and mpv playback."""
    ass_path = work_dir / "subs.ass"
    ass_path.write_text(
        "[Script Info]\n"
        "ScriptType: v4.00+\n"
        "PlayResX: 1920\n"
        "PlayResY: 1080\n\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
        "Style: Default,DejaVu Sans,54,&H00FFFFFF,&H000000FF,&H00000000,&H64000000,0,0,0,0,100,100,0,0,1,2,1,2,20,20,24,1\n\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
        "Dialogue: 0,0:00:00.00,0:00:03.00,Default,,0,0,0,,PGO Training Subtitle Line 1\n",
        encoding="utf-8",
        newline="\n",
    )

    # Use bare relative filenames in cwd=work_dir so Windows PE binaries under Wine64 never choke on POSIX paths.
    src_y4m = "src_1080p.y4m"
    src_wav = "src_audio.wav"
    ass_file = "subs.ass"
    out_h264 = "out_h264.mp4"
    out_x265_10 = "out_x265_10bit.mkv"
    out_av1 = "out_av1.mkv"
    out_vp9 = "out_vp9.webm"
    out_filt = "out_filtered.mp4"
    out_4k_hevc = "out_4k10.mkv"
    out_aom = "out_aom.mkv"
    out_rav1e = "out_rav1e.mkv"

    steps: list[tuple[str, str, list[str]]] = [
        (
            "generate synthetic 1080p high-motion source + stereo audio",
            "ffmpeg.exe",
            [
                "-y", "-hide_banner", "-loglevel", "error",
                "-f", "lavfi", "-i", "testsrc2=size=1920x1080:rate=30:duration=2.0",
                "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=2.0",
                "-map", "0:v", "-pix_fmt", "yuv420p", src_y4m,
                "-map", "1:a", "-c:a", "pcm_s16le", src_wav,
            ],
        ),
        (
            "x264 8-bit + AAC MP4 encode",
            "ffmpeg.exe",
            [
                "-y", "-hide_banner", "-loglevel", "error",
                "-i", src_y4m, "-i", src_wav,
                "-c:v", "libx264", "-preset", "medium", "-crf", "22",
                "-c:a", "aac", "-b:a", "192k", out_h264,
            ],
        ),
        (
            "x265 10-bit + Opus + ASS MKV encode (exercises C++ RDO/CABAC/lookahead)",
            "ffmpeg.exe",
            [
                "-y", "-hide_banner", "-loglevel", "error",
                "-i", src_y4m, "-i", src_wav, "-i", ass_file,
                "-map", "0:v", "-map", "1:a", "-map", "2:s",
                "-c:v", "libx265", "-pix_fmt", "yuv420p10le", "-preset", "medium", "-crf", "24",
                "-c:a", "libopus", "-b:a", "128k",
                "-c:s", "ass", out_x265_10,
            ],
        ),
        (
            "SVT-AV1 + FLAC MKV encode",
            "ffmpeg.exe",
            [
                "-y", "-hide_banner", "-loglevel", "error",
                "-i", src_y4m, "-i", src_wav,
                "-c:v", "libsvtav1", "-preset", "8", "-crf", "32",
                "-c:a", "flac", out_av1,
            ],
        ),
        (
            "VP9 WebM encode",
            "ffmpeg.exe",
            [
                "-y", "-hide_banner", "-loglevel", "error",
                "-i", src_y4m, "-i", src_wav,
                "-c:v", "libvpx-vp9", "-deadline", "realtime", "-cpu-used", "6", "-crf", "34", "-b:v", "0",
                "-c:a", "libopus", out_vp9,
            ],
        ),
        (
            "heavy filtergraph (zscale + hqdn3d + unsharp + soxr) + H.264 10-bit",
            "ffmpeg.exe",
            [
                "-y", "-hide_banner", "-loglevel", "error",
                "-i", out_x265_10,
                "-vf", "zscale=1280:720:filter=lanczos,hqdn3d=2:1.5:3:2,unsharp=5:5:0.6:3:3:0.0,format=yuv420p10le",
                "-af", "aresample=44100:resampler=soxr",
                "-c:v", "libx264", "-preset", "fast", "-crf", "23",
                "-c:a", "aac", out_filt,
            ],
        ),
        (
            "decode benchmark across H.264/HEVC/AV1/VP9",
            "ffmpeg.exe",
            [
                "-hide_banner", "-loglevel", "error",
                "-i", out_x265_10, "-i", out_av1, "-i", out_vp9,
                "-map", "0:v", "-map", "1:v", "-map", "2:v",
                "-f", "null", "-",
            ],
        ),
        (
            "4K 10-bit HEVC encode + zscale 4K->1080p HDR-path downscale",
            "ffmpeg.exe",
            [
                "-y", "-hide_banner", "-loglevel", "error",
                "-f", "lavfi", "-i", "testsrc2=size=3840x2160:rate=24:duration=1",
                "-vf", "format=yuv420p10le",
                "-c:v", "libx265", "-preset", "ultrafast", "-crf", "28",
                "-x265-params", "log-level=error:pools=2",
                out_4k_hevc,
            ],
        ),
        (
            "libaom-av1 encode (AV1 reference encoder path)",
            "ffmpeg.exe",
            [
                "-y", "-hide_banner", "-loglevel", "error",
                "-i", src_y4m, "-t", "1",
                "-c:v", "libaom-av1", "-cpu-used", "8", "-row-mt", "1", "-crf", "36", "-b:v", "0",
                "-an", out_aom,
            ],
        ),
        (
            "librav1e AV1 encode + seek/remux check (FFmpeg <-> Rust FFI path)",
            "ffmpeg.exe",
            [
                "-y", "-hide_banner", "-loglevel", "error",
                "-ss", "0.25", "-i", src_y4m, "-t", "1",
                "-c:v", "librav1e", "-speed", "10", "-qp", "120",
                "-an", out_rav1e,
            ],
        ),
    ]

    if has_vmaf:
        steps.append((
            "libvmaf perceptual scoring pass",
            "ffmpeg.exe",
            [
                "-hide_banner", "-loglevel", "error",
                "-i", out_x265_10, "-i", src_y4m,
                "-lavfi", "[0:v]format=yuv420p[d];[d][1:v]libvmaf=n_threads=2",
                "-f", "null", "-",
            ],
        ))

    steps.extend([
        (
            "ffprobe stream/frame demux inspection",
            "ffprobe.exe",
            ["-v", "error", "-show_format", "-show_streams", "-count_frames", out_x265_10],
        ),
        (
            "mpv headless playback (demux + HEVC10 decode + ASS subtitles + filter path)",
            "mpv.exe",
            [
                "--no-config", "--vo=null", "--ao=null", "--hwdec=no",
                "--frames=50", "--msg-level=all=warn",
                out_x265_10,
            ],
        ),
        (
            "mpv headless playback (AV1 decode + software scalers)",
            "mpv.exe",
            [
                "--no-config", "--vo=null", "--ao=null", "--hwdec=no",
                "--frames=50", "--msg-level=all=warn",
                out_av1,
            ],
        ),
    ])
    return steps


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run Wine64 multi-workload PGO training and merge .profdata.")
    parser.add_argument("--bin-dir", required=True, type=Path, help="Directory containing instrumented ffmpeg.exe/ffprobe.exe/mpv.exe")
    parser.add_argument("--raw-dir", required=True, type=Path, help="Directory to store raw .profraw files")
    parser.add_argument("--llvm-profdata", required=True, type=Path, help="Path to llvm-profdata executable")
    parser.add_argument("--out-profdata", required=True, type=Path, help="Output merged .profdata path")
    parser.add_argument("--no-vmaf", action="store_true", help="Skip libvmaf training step")
    parser.add_argument(
        "--step-timeout",
        type=int,
        default=0,
        help="Per-workload Wine64 timeout in seconds (0 = auto-scale by effective vCPUs: <=2 -> 480s, 3-4 -> 300s, >=5 -> 180s)",
    )
    parser.add_argument(
        "--cpus",
        type=int,
        default=0,
        help="Override effective vCPU count for auto step-timeout calculation",
    )
    parser.add_argument(
        "--require-avx2",
        action="store_true",
        help="Fail before launching Wine64 if /proc/cpuinfo does not report AVX2",
    )
    args = parser.parse_args(argv)

    if args.require_avx2 and not host_supports_avx2():
        print("ERROR: Host CPU does not report avx2 in /proc/cpuinfo; refusing AVX2 Wine64 PGO training.", file=sys.stderr)
        return 1

    eff_cpus = args.cpus if args.cpus > 0 else detect_effective_cpus()
    step_timeout = args.step_timeout if args.step_timeout > 0 else compute_step_timeout(eff_cpus)
    timeout_src = "explicit" if args.step_timeout > 0 else "auto"
    print(f"[PGO] Training config: eff_cpus={eff_cpus}, step_timeout={step_timeout}s ({timeout_src})")

    wine_bin = shutil.which("wine64") or shutil.which("wine")
    if not wine_bin:
        print("ERROR: wine64 not found on PATH.", file=sys.stderr)
        return 1
    if not args.llvm_profdata.is_file():
        print(f"ERROR: llvm-profdata not found at {args.llvm_profdata}", file=sys.stderr)
        return 1

    if args.raw_dir.exists():
        shutil.rmtree(args.raw_dir)
    args.raw_dir.mkdir(parents=True, exist_ok=True)

    wine_profile_pattern = posix_to_wine_path(args.raw_dir) + "\\pgo-%p-%m.profraw"

    with tempfile.TemporaryDirectory(prefix="pgo_train_") as tmp:
        work_dir = Path(tmp)
        wineprefix = work_dir / "wineprefix"
        wineprefix.mkdir(parents=True, exist_ok=True)

        env = os.environ.copy()
        env["WINEPREFIX"] = str(wineprefix)
        env["WINEARCH"] = "win64"
        env["WINEDEBUG"] = "-all"
        env["WINEDLLOVERRIDES"] = "mscoree,mshtml=;winemenubuilder.exe=d"
        env["DISPLAY"] = ""
        env["SDL_VIDEODRIVER"] = "dummy"
        env["SDL_AUDIODRIVER"] = "dummy"
        env["LLVM_PROFILE_FILE"] = wine_profile_pattern
        env["WINEPATH"] = posix_to_wine_path(args.bin_dir)

        steps = build_training_steps(work_dir, has_vmaf=not args.no_vmaf)
        passed = 0
        passed_labels: list[str] = []
        try:
            with SharedXvfb() as disp:
                if disp:
                    env["DISPLAY"] = disp
                for label, exe_name, exe_args in steps:
                    exe_path = args.bin_dir / exe_name
                    if not exe_path.is_file():
                        print(f"  [PGO-SKIP] {label} ({exe_name} missing)")
                        continue
                    t0 = time.monotonic()
                    rc, out = run_wine(wine_bin, exe_path, exe_args, env=env, cwd=work_dir, timeout=step_timeout)
                    dt = time.monotonic() - t0
                    if rc == 0:
                        passed += 1
                        passed_labels.append(label)
                        print(f"  [PGO-OK]   {label} ({dt:.1f}s)")
                    else:
                        tail = " | ".join(out.strip().splitlines()[-3:])
                        print(f"  [PGO-WARN] {label} rc={rc} ({dt:.1f}s): {tail}")
        finally:
            wineserver = shutil.which("wineserver")
            if wineserver:
                try:
                    subprocess.run(
                        [wineserver, "-k"],
                        env=env,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        timeout=15,
                    )
                except Exception:
                    pass

        # Enforce strict PGO profile acceptance gate: >=75% pass rate + core x265/decode/mpv workloads
        min_required = math.ceil(len(steps) * 0.75)
        required_substrings = ("x265 10-bit", "decode benchmark", "mpv headless playback")
        missing_core = [sub for sub in required_substrings if not any(sub in lbl for lbl in passed_labels)]
        if passed < min_required or missing_core:
            print(
                f"ERROR: PGO acceptance gate failed ({passed}/{len(steps)} passed, need >= {min_required}; "
                f"missing core={missing_core}). Refusing partial profile.",
                file=sys.stderr,
            )
            return 1

    raw_files = sorted(p for p in args.raw_dir.glob("*.profraw") if p.is_file() and p.stat().st_size > 0)
    if not raw_files:
        print("ERROR: No non-empty .profraw files were generated during Wine64 training.", file=sys.stderr)
        return 1

    args.out_profdata.parent.mkdir(parents=True, exist_ok=True)
    tmp_out = args.out_profdata.with_suffix(".profdata.tmp")
    merge_cmd = [str(args.llvm_profdata), "merge", "-sparse", "-o", str(tmp_out), *(str(f) for f in raw_files)]
    res = subprocess.run(merge_cmd, capture_output=True, text=True)
    if res.returncode != 0 or not tmp_out.is_file() or tmp_out.stat().st_size == 0:
        print(f"ERROR: llvm-profdata merge failed: {res.stderr}", file=sys.stderr)
        return 1

    os.replace(tmp_out, args.out_profdata)
    print(
        f"[PGO] Merged {len(raw_files)} raw profile(s) from {passed}/{len(steps)} workloads "
        f"-> {args.out_profdata} ({args.out_profdata.stat().st_size / 1024:.1f} KiB)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

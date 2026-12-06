#!/usr/bin/env bash
set -euo pipefail

export PATH="$HOME/.local/bin:/usr/local/bin:$PATH"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"

GCC_ARCH="x86-64-v3"
LICENSE="gpl"
FFMPEG_REF="master"
X265_12BIT=1
ENABLE_VMAF=1
ENABLE_WAVE3=1
ENABLE_WHISPER=1
ENABLE_LIBRSVG=1
ENABLE_OCIO=1
WHISPER_CPU_ONLY=0
TOOLCHAIN_DIR="${CLANG_TOOLCHAIN_DIR:-/opt/toolchain}"
WORK_DIR="/work"
CCACHE_DIR="/ccache"
OUT_DIR="/out"
STAMP="$(date -u +%Y%m%d-%H%M%S)"
JOBS="$(nproc)"
REPO_URL="https://github.com/tsai82118/ffmpeg-mpv-clang23-build"
REPO_SHA="$(git -C "$REPO_ROOT" rev-parse HEAD 2>/dev/null || echo unknown)"
HEARTBEAT_INTERVAL="${CI_HEARTBEAT_INTERVAL:-90}"
SKIP_SMOKE=0

show_help() {
cat <<'EOF'
CI Builder: Dual Independent Windows x64 Archives (FFmpeg + mpv, Clang 23 + ThinLTO + GUARD_CF)
==================================================================================================

Usage:
  bash scripts/build-ci.sh [options]

Options:
  --arch <x86-64|x86-64-v3>   Target CPU ISA                        [x86-64-v3]
  --license <gpl|nonfree>     License variant (default: gpl)        [gpl]
  --ffmpeg-ref <ref>          FFmpeg branch, tag, or commit         [master]
  --x265-12bit                Enable x265 8+10+12-bit multilib      [enabled]
  --no-x265-12bit             Disable x265 12-bit (8+10-bit only)
  --no-vmaf                   Disable Netflix libvmaf filter
  --no-wave3                  Disable Wave 3 BtbN+Gyan parity
  --no-whisper                Disable whisper filter / whisper.cpp
  --no-librsvg                Disable librsvg SVG decoder
  --no-opencolorio            Disable OpenColorIO LUT filter
  --whisper-cpu-only          Build whisper.cpp without Vulkan backend
  --toolchain-dir <dir>       Prebuilt toolchain directory          [$CLANG_TOOLCHAIN_DIR|/opt/toolchain]
  --work-dir <dir>            Scratch build directory               [/work]
  --ccache-dir <dir>          Persisted ccache directory            [/ccache]
  --out-dir <dir>             Output artifact directory             [/out]
  --stamp <UTCSTAMP>          Release timestamp tag                 [YYYYMMDD-HHMMSS]
  --jobs <N>                  Parallel ninja/make jobs              [nproc]
  --repo-url <url>            Corresponding-source repository URL
  --repo-sha <sha>            Repository commit SHA
  --heartbeat <sec>           VM/sub-build monitor interval seconds [90]
  --skip-smoke                Skip Wine smoke tests during verify_build.py
  -h, --help                  Show this help and exit
EOF
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        --arch) GCC_ARCH="$2"; shift 2 ;;
        --license) LICENSE="$2"; shift 2 ;;
        --ffmpeg-ref) FFMPEG_REF="$2"; shift 2 ;;
        --x265-12bit) X265_12BIT=1; shift ;;
        --no-x265-12bit) X265_12BIT=0; shift ;;
        --no-vmaf) ENABLE_VMAF=0; shift ;;
        --no-wave3) ENABLE_WAVE3=0; shift ;;
        --no-whisper) ENABLE_WHISPER=0; shift ;;
        --no-librsvg) ENABLE_LIBRSVG=0; shift ;;
        --no-opencolorio) ENABLE_OCIO=0; shift ;;
        --whisper-cpu-only) WHISPER_CPU_ONLY=1; shift ;;
        --toolchain-dir) TOOLCHAIN_DIR="$2"; shift 2 ;;
        --work-dir) WORK_DIR="$2"; shift 2 ;;
        --ccache-dir) CCACHE_DIR="$2"; shift 2 ;;
        --out-dir) OUT_DIR="$2"; shift 2 ;;
        --stamp) STAMP="$2"; shift 2 ;;
        --jobs) JOBS="$2"; shift 2 ;;
        --repo-url) REPO_URL="$2"; shift 2 ;;
        --repo-sha) REPO_SHA="$2"; shift 2 ;;
        --heartbeat) HEARTBEAT_INTERVAL="$2"; shift 2 ;;
        --skip-smoke) SKIP_SMOKE=1; shift ;;
        -h|--help) show_help; exit 0 ;;
        *) echo "Unknown arg: $1" >&2; exit 2 ;;
    esac
done

case "$GCC_ARCH" in
    x86-64|x86-64-v3) ;;
    *) echo "ERROR: Invalid --arch '$GCC_ARCH' (expected x86-64 or x86-64-v3)" >&2; exit 2 ;;
esac

case "$LICENSE" in
    gpl|nonfree) ;;
    *) echo "ERROR: Invalid --license '$LICENSE' (expected gpl or nonfree)" >&2; exit 2 ;;
esac

if [[ -f "$SCRIPT_DIR/ci_heartbeat.sh" ]]; then
    source "$SCRIPT_DIR/ci_heartbeat.sh"
else
    start_ci_heartbeat() { :; }
    stop_ci_heartbeat() { :; }
fi

on_exit() {
    stop_ci_heartbeat
    chmod -R a+rwX "$OUT_DIR" "$CCACHE_DIR" 2>/dev/null || true
}
trap on_exit EXIT

log() { printf '\n==> [ci:%s:%s] %s\n' "$LICENSE" "$GCC_ARCH" "$*"; }

relocate_clang_symlinks() {
    local bin_dir="$1"
    python3 - "$bin_dir" <<'FIXSYM'
import os
import re
import shutil
import sys
from pathlib import Path

bdir = Path(sys.argv[1])
if not bdir.is_dir():
    sys.exit(0)

fixed = 0
for p in sorted(bdir.iterdir()):
    if not p.is_symlink():
        continue
    target = os.readlink(p)
    m = re.match(r'^.*/clang_root[^/]*/bin/([^/]+)$', target)
    cand_name = m.group(1) if m else (Path(target).name if not p.exists() else "")
    if cand_name and (bdir / cand_name).exists() and target != cand_name:
        p.unlink()
        p.symlink_to(cand_name)
        fixed += 1

pkgconf_bin = shutil.which("pkgconf") or shutil.which("pkg-config")
if pkgconf_bin:
    for wrapper_name in ("x86_64-w64-mingw32-pkgconf", "x86_64-w64-mingw32-pkg-config"):
        wp = bdir / wrapper_name
        if wp.is_symlink() and not wp.exists():
            wp.unlink()
            wp.symlink_to(pkgconf_bin)
            fixed += 1
        elif not wp.exists():
            wp.symlink_to(pkgconf_bin)
            fixed += 1

if fixed:
    print(f"  [ci] Relocated/repaired {fixed} toolchain symlink(s) in {bdir}")
FIXSYM
}

dump_failed_logs() {
    local bdir="$1"
    python3 - "$bdir" <<'DUMPLOG'
import os
import sys
from pathlib import Path

bdir = Path(sys.argv[1])
if not bdir.is_dir():
    sys.exit(0)

candidates = []
for p in bdir.rglob("*"):
    if not p.is_file():
        continue
    name = p.name
    if (
        name.endswith(("-configure-out.log", "-configure-err.log", "-build-out.log", "-build-err.log", "-install-out.log", "-install-err.log"))
        or name == "meson-log.txt"
    ):
        try:
            candidates.append((p.stat().st_mtime, p))
        except OSError:
            pass

candidates.sort(reverse=True)
for _mtime, lp in candidates[:4]:
    print(f"\n--- Tail of {lp} ---")
    try:
        lines = lp.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError as exc:
        print(f"(unable to read: {exc})")
        continue
    for ln in lines[-80:]:
        print(ln)
DUMPLOG
}

REPO_DIR="$WORK_DIR/mpv-winbuild-cmake"
SRC_DIR="$WORK_DIR/src"
BUILD_DIR="$WORK_DIR/build64-clang-${GCC_ARCH}"
MINGW_PREFIX="$BUILD_DIR/x86_64-w64-mingw32"
RUSTUP_DIR="$WORK_DIR/rustup"

mkdir -p "$WORK_DIR" "$SRC_DIR" "$BUILD_DIR" "$MINGW_PREFIX" "$CCACHE_DIR" "$OUT_DIR"

if [[ "$ENABLE_VMAF" -eq 1 ]] && ! command -v xxd >/dev/null 2>&1; then
    echo "ERROR: Missing 'xxd' (required by libvmaf -Dbuilt_in_models=true)." >&2
    exit 1
fi

if [[ ! -d "$REPO_DIR/.git" ]]; then
    log "Cloning shinchiro/mpv-winbuild-cmake into $REPO_DIR"
    git clone --depth 1 https://github.com/shinchiro/mpv-winbuild-cmake.git "$REPO_DIR"
else
    log "Resetting existing shinchiro/mpv-winbuild-cmake checkout"
    git -C "$REPO_DIR" reset --hard HEAD
    git -C "$REPO_DIR" clean -fd
fi
RECIPE_COMMIT="$(git -C "$REPO_DIR" rev-parse HEAD)"

CLANG_VER=""
if [[ -f "$TOOLCHAIN_DIR/clang-version.txt" ]]; then
    CLANG_VER="$(tr -d '[:space:]' < "$TOOLCHAIN_DIR/clang-version.txt")"
fi
if [[ -z "$CLANG_VER" && -f "$REPO_DIR/toolchain/llvm/llvm.cmake" ]]; then
    CLANG_VER="$(sed -n 's/^set(clang_version "\([^"]*\)").*/\1/p' "$REPO_DIR/toolchain/llvm/llvm.cmake" | head -n1)"
fi
CLANG_VER="${CLANG_VER:-23}"

# Wire prebuilt Clang + sysroot + Rust toolchain from image
SRC_CLANG_ROOT="$TOOLCHAIN_DIR/clang_root_${CLANG_VER}"
SRC_SYSROOT="$TOOLCHAIN_DIR/sysroot-${GCC_ARCH}"
SRC_RUSTUP="$TOOLCHAIN_DIR/rustup"

for req_dir in "$SRC_CLANG_ROOT" "$SRC_SYSROOT" "$SRC_RUSTUP"; do
    if [[ ! -d "$req_dir" ]]; then
        echo "ERROR: Required prebuilt toolchain directory missing: $req_dir" >&2
        exit 1
    fi
done

if [[ -w "$SRC_CLANG_ROOT/bin" ]]; then
    CLANG_ROOT="$SRC_CLANG_ROOT"
else
    log "Copying read-only CLANG_ROOT into writable $WORK_DIR/clang_root_${CLANG_VER}"
    CLANG_ROOT="$WORK_DIR/clang_root_${CLANG_VER}"
    rm -rf "$CLANG_ROOT"
    cp -a "$SRC_CLANG_ROOT" "$CLANG_ROOT"
fi

log "Copying prebuilt sysroot-${GCC_ARCH} into writable $MINGW_PREFIX"
cp -a "$SRC_SYSROOT/." "$MINGW_PREFIX/"

rm -rf "$RUSTUP_DIR"
mkdir -p "$RUSTUP_DIR"
ln -sfn "$SRC_RUSTUP/.rustup" "$RUSTUP_DIR/.rustup"
cp -a "$SRC_RUSTUP/.cargo" "$RUSTUP_DIR/.cargo"

export CLANG_ROOT
export CARGO_BUILD_JOBS="${CARGO_BUILD_JOBS:-2}"
export PATH="$CLANG_ROOT/bin:$PATH"

relocate_clang_symlinks "$CLANG_ROOT/bin"

# Verify prebuilt toolchain completeness before touching packages
if [[ ! -x "$CLANG_ROOT/bin/clang" ]] \
    || [[ ! -x "$CLANG_ROOT/bin/clang++" ]] \
    || [[ ! -x "$CLANG_ROOT/bin/ld.lld" ]] \
    || [[ ! -f "$CLANG_ROOT/lib/clang/${CLANG_VER}/lib/x86_64-pc-windows-gnu/libclang_rt.builtins.a" ]] \
    || [[ ! -f "$MINGW_PREFIX/lib/libc++.a" ]] \
    || [[ ! -f "$MINGW_PREFIX/lib/libstdc++.a" ]] \
    || [[ ! -f "$MINGW_PREFIX/lib/libwinpthread.a" ]] \
    || [[ ! -f "$MINGW_PREFIX/.llvm-clang-toolchain-complete" ]]; then
    echo "ERROR: Prebuilt toolchain verification failed for Clang ${CLANG_VER} (${GCC_ARCH})" >&2
    exit 1
fi
for cross_bin in x86_64-w64-mingw32-ar x86_64-w64-mingw32-ranlib x86_64-w64-mingw32-strip x86_64-w64-mingw32-windres x86_64-w64-mingw32-dlltool x86_64-w64-mingw32-pkgconf; do
    if [[ ! -x "$CLANG_ROOT/bin/$cross_bin" ]]; then
        echo "ERROR: Broken or missing cross tool symlink: $CLANG_ROOT/bin/$cross_bin" >&2
        ls -la "$CLANG_ROOT/bin/$cross_bin" >&2 || true
        exit 1
    fi
done

log "Using prebuilt LLVM/Clang: $("$CLANG_ROOT/bin/clang" --version | head -n1)"

# Apply all 5 overlays cleanly in dependency order
log "Applying Wave 1+1b + Wave 2 + Compat + VMAF + Wave 3 overlays (license=$LICENSE, ffmpeg_ref=$FFMPEG_REF)"
OVERLAY_ARGS=(--repo "$REPO_DIR" --license "$LICENSE" --ffmpeg-ref "$FFMPEG_REF")
if [[ "$X265_12BIT" -eq 1 ]]; then
    OVERLAY_ARGS+=(--x265-12bit)
fi
python3 "$REPO_ROOT/overlays/apply_overlay.py" "${OVERLAY_ARGS[@]}"
python3 "$REPO_ROOT/overlays/apply_wave2_codecs.py" "$REPO_DIR/packages"
python3 "$REPO_ROOT/overlays/apply_compat_fixes.py" "$REPO_DIR/packages" --license "$LICENSE"

VMAF_ARGS=(--repo "$REPO_DIR")
if [[ "$ENABLE_VMAF" -eq 0 ]]; then
    VMAF_ARGS+=(--no-vmaf)
fi
python3 "$REPO_ROOT/overlays/apply_vmaf_overlay.py" "${VMAF_ARGS[@]}"

WAVE3_ARGS=(--repo "$REPO_DIR" --helper-path "$REPO_ROOT/overlays/wave3_helper.py")
if [[ "$ENABLE_WAVE3" -eq 0 ]]; then
    WAVE3_ARGS+=(--no-wave3)
fi
if [[ "$ENABLE_WHISPER" -eq 0 ]]; then
    WAVE3_ARGS+=(--no-whisper)
fi
if [[ "$ENABLE_LIBRSVG" -eq 0 ]]; then
    WAVE3_ARGS+=(--no-librsvg)
fi
if [[ "$ENABLE_OCIO" -eq 0 ]]; then
    WAVE3_ARGS+=(--no-opencolorio)
fi
if [[ "$WHISPER_CPU_ONLY" -eq 1 ]]; then
    WAVE3_ARGS+=(--whisper-cpu-only)
fi
python3 "$REPO_ROOT/overlays/apply_wave3_parity.py" "${WAVE3_ARGS[@]}"

# Configure CMake
CMAKE_EXTRA=(-DCLANG_PACKAGES_LTO=ON)
if [[ -f "/usr/lib/x86_64-linux-gnu/libmimalloc.so.2" ]]; then
    CMAKE_EXTRA+=(-DMALLOC=/usr/lib/x86_64-linux-gnu/libmimalloc.so.2 -DLLD_LTO_ALL_THREADS=ON)
elif [[ -f "/usr/lib/libmimalloc.so" ]]; then
    CMAKE_EXTRA+=(-DMALLOC=/usr/lib/libmimalloc.so -DLLD_LTO_ALL_THREADS=ON)
fi
if ! grep -rnq 'mguard=cf' "$REPO_DIR/CMakeLists.txt" "$REPO_DIR/toolchain"; then
    CMAKE_EXTRA+=(-DCLANG_FLAGS=-mguard=cf -DLLD_FLAGS=--guard-cf)
fi

log "Configuring CMake (arch=$GCC_ARCH, ccache=$CCACHE_DIR, jobs=$JOBS)"
cmake -G Ninja \
    -B "$BUILD_DIR" \
    -S "$REPO_DIR" \
    -DTARGET_ARCH=x86_64-w64-mingw32 \
    -DCOMPILER_TOOLCHAIN=clang \
    -DGCC_ARCH="$GCC_ARCH" \
    -DMAKEJOBS="$JOBS" \
    -DCMAKE_INSTALL_PREFIX="$CLANG_ROOT" \
    -DMINGW_INSTALL_PREFIX="$MINGW_PREFIX" \
    -DSINGLE_SOURCE_LOCATION="$SRC_DIR" \
    -DRUSTUP_LOCATION="$RUSTUP_DIR" \
    -DENABLE_CCACHE=ON \
    -DCCACHE_MAXSIZE=2.5G \
    -DCCACHE_DIR="$CCACHE_DIR" \
    "${CMAKE_EXTRA[@]}"

log "Building FFmpeg + mpv + dependencies (ninja mpv)"
start_ci_heartbeat "$BUILD_DIR" "$HEARTBEAT_INTERVAL" "ci:${LICENSE}:${GCC_ARCH}"
if ! ninja -C "$BUILD_DIR" -j "$JOBS" mpv; then
    stop_ci_heartbeat
    dump_failed_logs "$BUILD_DIR"
    exit 1
fi
stop_ci_heartbeat
CCACHE_DIR="$MINGW_PREFIX/ccache" ccache -s 2>/dev/null || true

# Snapshot exact upstream revisions
REVISIONS_JSON="$WORK_DIR/revisions.json"
python3 "$REPO_ROOT/scripts/check_updates.py" \
    --save "$REPO_DIR" "$SRC_DIR" "$REVISIONS_JSON" \
    --repo-sha "$REPO_SHA"

# Stage TWO independent archives: ffmpeg and mpv
STAGE_ROOT="$WORK_DIR/stage"
FFMPEG_NAME="ffmpeg-${LICENSE}-win64-clang-${GCC_ARCH}-cfg-${STAMP}"
MPV_NAME="mpv-${LICENSE}-win64-clang-${GCC_ARCH}-cfg-${STAMP}"
FFMPEG_STAGE="$STAGE_ROOT/$FFMPEG_NAME"
MPV_STAGE="$STAGE_ROOT/$MPV_NAME"

rm -rf "$FFMPEG_STAGE" "$MPV_STAGE"
mkdir -p "$FFMPEG_STAGE" "$MPV_STAGE"

STRIP_BIN="$CLANG_ROOT/bin/x86_64-w64-mingw32-strip"
if [[ ! -x "$STRIP_BIN" ]]; then
    STRIP_BIN="$CLANG_ROOT/bin/llvm-strip"
fi

copy_exe() {
    local name="$1"
    local dst="$2"
    shift 2
    local found=""
    for dir in "$@"; do
        if [[ -n "$dir" && -f "$dir/$name" ]]; then
            found="$dir/$name"
            break
        fi
    done
    if [[ -z "$found" ]]; then
        found="$(find "$BUILD_DIR" "$MINGW_PREFIX" -type f -name "$name" 2>/dev/null | head -n1 || true)"
    fi
    if [[ -z "$found" || ! -f "$found" ]]; then
        return 1
    fi
    cp -f "$found" "$dst"
    "$STRIP_BIN" --strip-unneeded "$dst" 2>/dev/null || true
    return 0
}

log "Staging FFmpeg archive: $FFMPEG_NAME"
for exe in ffmpeg.exe ffprobe.exe ffplay.exe; do
    if ! copy_exe "$exe" "$FFMPEG_STAGE/$exe" \
        "$MINGW_PREFIX/bin" \
        "$BUILD_DIR/packages/ffmpeg-prefix/src/ffmpeg-build"; then
        if [[ "$exe" == "ffplay.exe" ]]; then
            echo "WARNING: ffplay.exe not found (continuing)" >&2
        else
            echo "ERROR: Required FFmpeg binary missing: $exe" >&2
            exit 1
        fi
    fi
done

python3 "$REPO_ROOT/scripts/bundle_licenses.py" \
    --repo-license "$REPO_ROOT/LICENSE" \
    --revisions "$REVISIONS_JSON" \
    --out-dir "$FFMPEG_STAGE" \
    --package ffmpeg \
    --license "$LICENSE" \
    --repo-url "$REPO_URL" \
    --repo-sha "$REPO_SHA"

log "Staging mpv archive: $MPV_NAME"
MPV_CAND_DIRS=()
for d in "$BUILD_DIR"/mpv-x86_64* "$MINGW_PREFIX/bin" "$BUILD_DIR/packages/mpv-prefix/src/mpv-build"; do
    [[ -d "$d" ]] && MPV_CAND_DIRS+=("$d")
done
copy_exe "mpv.exe" "$MPV_STAGE/mpv.exe" "${MPV_CAND_DIRS[@]}" || { echo "ERROR: Missing mpv.exe" >&2; exit 1; }
copy_exe "mpv.com" "$MPV_STAGE/mpv.com" "${MPV_CAND_DIRS[@]}" || echo "WARNING: mpv.com not found (continuing)" >&2

cp -f "$REPO_ROOT/scripts/Sync-MpvShaders.ps1" "$MPV_STAGE/Sync-MpvShaders.ps1"

mkdir -p "$MPV_STAGE/portable_config"
cat > "$MPV_STAGE/portable_config/mpv.conf" <<'MPVCONF_EOF'
# Portable mpv starter config (CPU + AMD + Intel + NVIDIA)
vo=gpu-next
gpu-api=auto
hwdec=auto-safe
MPVCONF_EOF

SHADER_ARGS=(
    --mpv-dir "$MPV_STAGE"
    --mode Official
    --skip-input-plus
    --export-licenses-dir "$MPV_STAGE/LICENSES/shaders"
)
if [[ -n "${GITHUB_TOKEN:-}" ]]; then
    SHADER_ARGS+=(--github-token "$GITHUB_TOKEN")
fi
log "Pre-bundling 25 license-audited curated shaders and verbatim license files"
python3 "$REPO_ROOT/scripts/sync_mpv_shaders.py" "${SHADER_ARGS[@]}"

python3 - "$MPV_STAGE/README-MPV-SHADERS.txt" <<'README_EOF'
import sys
from pathlib import Path

text = """mpv Portable GLSL Shaders & Quick-Start Guide / mpv 可攜式着色器使用說明
========================================================================

1. Pre-bundled Content (Redistributable Open-Source Shaders)
   本發佈包已預設預載 25 支經嚴格授權稽核（MIT / BSD-2-Clause / LGPL-3.0 / GPL-3.0）
   之精選升頻與畫質增強 GLSL 着色器，與各自原始授權全文：
   - Shaders:                  portable_config\\shaders\\ (25 .glsl files)
   - Per-file Licenses:        LICENSES\\shaders\\ (14 license .txt + SHADER_LICENSES_MANIFEST.md)
   - Shader Catalog & Presets: portable_config\\SHADERS_CATALOG.md
                               portable_config\\mpv-shaders-presets.conf
                               portable_config\\input-shaders.conf
                               portable_config\\shaders-lock.json
   - Default Configuration:    portable_config\\mpv.conf (clean baseline: vo=gpu-next, no auto-enabled shaders)

2. Clean Default Behavior
   `portable_config\\mpv.conf` maintains clean baseline playback defaults (`vo=gpu-next`,
   `gpu-api=auto`, `hwdec=auto-safe`) and intentionally does NOT activate heavy GPU
   shaders globally. Copy preset blocks from `mpv-shaders-presets.conf` or bind hotkeys
   from `input-shaders.conf` as needed.

3. Updating Shaders or Fetching Optional Third-Party Packs (Windows PowerShell)
   Run the included `Sync-MpvShaders.ps1` script from the mpv root folder:
   - Check/update the 25 curated redistributable shaders cleanly:
       .\\Sync-MpvShaders.ps1 -Mode Official -SkipInputPlus
   - Verify local hashes offline without downloading:
       .\\Sync-MpvShaders.ps1 -Mode Official -SkipInputPlus -CheckOnly
   - Optional personal/local setup including `hooke007/mpv_PlayKit` + `input_plus.lua`
     (excluded from public distribution due to upstream licensing):
       .\\Sync-MpvShaders.ps1 -Mode Hybrid
"""

norm = text.lstrip("\ufeff").replace("\r\n", "\n").replace("\n", "\r\n")
Path(sys.argv[1]).write_bytes(b"\xef\xbb\xbf" + norm.encode("utf-8"))
README_EOF

python3 "$REPO_ROOT/scripts/bundle_licenses.py" \
    --repo-license "$REPO_ROOT/LICENSE" \
    --revisions "$REVISIONS_JSON" \
    --out-dir "$MPV_STAGE" \
    --package mpv \
    --license "$LICENSE" \
    --repo-url "$REPO_URL" \
    --repo-sha "$REPO_SHA"

# Verify both stages independently with verify_build.py
FFMPEG_CONFIG_MAK="$BUILD_DIR/packages/ffmpeg-prefix/src/ffmpeg-build/ffbuild/config.mak"
VERIFY_COMMON_FFMPEG=(
    --stage-dir "$FFMPEG_STAGE"
    --license "$LICENSE"
    --package ffmpeg
    --mingw-prefix "$MINGW_PREFIX"
    --gcc-arch "$GCC_ARCH"
    --ffmpeg-ref "$FFMPEG_REF"
    --recipe-commit "$RECIPE_COMMIT"
    --allow-opencl
)
if [[ -f "$FFMPEG_CONFIG_MAK" ]]; then
    VERIFY_COMMON_FFMPEG+=(--config-mak "$FFMPEG_CONFIG_MAK")
fi
if [[ "$X265_12BIT" -eq 0 ]]; then
    VERIFY_COMMON_FFMPEG+=(--no-x265-12bit)
fi
if [[ "$ENABLE_WAVE3" -eq 1 ]]; then
    VERIFY_COMMON_FFMPEG+=(--expect-wave3)
fi
if [[ "$ENABLE_WHISPER" -eq 0 || "$ENABLE_WAVE3" -eq 0 ]]; then
    VERIFY_COMMON_FFMPEG+=(--allow-no-whisper)
fi
if [[ "$ENABLE_LIBRSVG" -eq 0 || "$ENABLE_WAVE3" -eq 0 ]]; then
    VERIFY_COMMON_FFMPEG+=(--allow-no-librsvg)
fi
if [[ "$ENABLE_OCIO" -eq 0 || "$ENABLE_WAVE3" -eq 0 ]]; then
    VERIFY_COMMON_FFMPEG+=(--allow-no-opencolorio)
fi
if [[ "$SKIP_SMOKE" -eq 0 ]]; then
    VERIFY_COMMON_FFMPEG+=(--smoke)
fi

log "Verifying FFmpeg stage (${FFMPEG_NAME})"
python3 "$REPO_ROOT/scripts/verify_build.py" "${VERIFY_COMMON_FFMPEG[@]}"

VERIFY_COMMON_MPV=(
    --stage-dir "$MPV_STAGE"
    --license "$LICENSE"
    --package mpv
    --expect-curated-shaders
    --gcc-arch "$GCC_ARCH"
    --ffmpeg-ref "$FFMPEG_REF"
    --recipe-commit "$RECIPE_COMMIT"
)
if [[ "$SKIP_SMOKE" -eq 0 ]]; then
    VERIFY_COMMON_MPV+=(--smoke)
fi

log "Verifying mpv stage (${MPV_NAME})"
python3 "$REPO_ROOT/scripts/verify_build.py" "${VERIFY_COMMON_MPV[@]}"

# Archive both packages independently + publish reports & hashes
log "Archiving independent FFmpeg & mpv zip packages into $OUT_DIR"
rm -f "$OUT_DIR/${FFMPEG_NAME}.zip" "$OUT_DIR/${MPV_NAME}.zip"
(cd "$STAGE_ROOT" && zip -9 -r -q "$OUT_DIR/${FFMPEG_NAME}.zip" "$FFMPEG_NAME")
(cd "$STAGE_ROOT" && zip -9 -r -q "$OUT_DIR/${MPV_NAME}.zip" "$MPV_NAME")

cp -f "$REVISIONS_JSON" "$OUT_DIR/revisions.json"
cp -f "$FFMPEG_STAGE/build-report.json" "$OUT_DIR/build-report-ffmpeg-${GCC_ARCH}.json"
cp -f "$MPV_STAGE/build-report.json" "$OUT_DIR/build-report-mpv-${GCC_ARCH}.json"
(cd "$OUT_DIR" && sha256sum "${FFMPEG_NAME}.zip" "${MPV_NAME}.zip" > "$OUT_DIR/SHA256SUMS-${GCC_ARCH}.txt")

log "Completed! Outputs in $OUT_DIR:"
ls -lh "$OUT_DIR/${FFMPEG_NAME}.zip" "$OUT_DIR/${MPV_NAME}.zip" "$OUT_DIR/SHA256SUMS-${GCC_ARCH}.txt"

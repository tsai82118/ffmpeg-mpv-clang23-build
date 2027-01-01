#!/usr/bin/env bash

export PATH="$HOME/.local/bin:/usr/local/bin:$PATH"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"

GCC_ARCH="${GCC_ARCH:-x86-64-v3}"
LICENSE="${LICENSE:-gpl}"
FFMPEG_REF="${FFMPEG_REF:-master}"
FFMPEG_COMMIT="${FFMPEG_COMMIT:-}"
X265_12BIT="${X265_12BIT:-1}"
ENABLE_VMAF="${ENABLE_VMAF:-1}"
ENABLE_WAVE3="${ENABLE_WAVE3:-1}"
ENABLE_WHISPER="${ENABLE_WHISPER:-1}"
ENABLE_LIBRSVG="${ENABLE_LIBRSVG:-1}"
ENABLE_OCIO="${ENABLE_OCIO:-1}"
WHISPER_CPU_ONLY="${WHISPER_CPU_ONLY:-0}"
TOOLCHAIN_DIR="${CLANG_TOOLCHAIN_DIR:-/opt/toolchain}"
WORK_DIR="${WORK_DIR:-/work}"
CCACHE_DIR="${CCACHE_DIR:-/ccache}"
export CCACHE_DIR
export GIT_TERMINAL_PROMPT="${GIT_TERMINAL_PROMPT:-0}"
export GIT_HTTP_LOW_SPEED_LIMIT="${GIT_HTTP_LOW_SPEED_LIMIT:-1}"
export GIT_HTTP_LOW_SPEED_TIME="${GIT_HTTP_LOW_SPEED_TIME:-60}"
CARGO_CACHE_DIR="${CARGO_CACHE_DIR:-}"
OUT_DIR="${OUT_DIR:-/out}"
STAMP="${STAMP:-$(date -u +%Y%m%d-%H%M%S)}"
USER_JOBS_OVERRIDE="${JOBS:-}"
JOBS="${JOBS:-$(nproc)}"
USER_CARGO_JOBS_ENV="${CARGO_BUILD_JOBS:-}"
USER_TOP_JOBS_OVERRIDE=""
USER_LTO_JOBS_OVERRIDE=""
USER_CARGO_JOBS_OVERRIDE=""
USER_FULL_LTO_TIER="${FULL_LTO_TIER:-auto}"
ENABLE_FAST_OPT=1
AUTO_FETCH_TOOLCHAIN=0
TOOLCHAIN_SUMS_SHA256="${TOOLCHAIN_SUMS_SHA256:-}"
REPO_URL="${REPO_URL:-https://github.com/tsai82118/ffmpeg-mpv-clang23-build}"
REPO_SHA="${REPO_SHA:-$(git -C "$REPO_ROOT" rev-parse HEAD 2>/dev/null || echo unknown)}"
PINNED_RECIPE_COMMIT="${PINNED_RECIPE_COMMIT:-}"
PREBUILT_SHADERS_DIR="${PREBUILT_SHADERS_DIR:-}"
TOOLCHAIN_DIGEST="${TOOLCHAIN_DIGEST:-}"
HOST_UID="${HOST_UID:-}"
HOST_GID="${HOST_GID:-}"
BUILD_INCREMENTAL_OK=0
HEARTBEAT_INTERVAL="${CI_HEARTBEAT_INTERVAL:-90}"
SKIP_SMOKE="${SKIP_SMOKE:-0}"
THINLTO_CACHE_POLICY="${THINLTO_CACHE_POLICY:-cache_size_bytes=8g:prune_interval=1h}"
SERIALIZE_LLD_LINKS="${SERIALIZE_LLD_LINKS:-1}"
EMIT_PGO_PROFDATA="${EMIT_PGO_PROFDATA:-0}"
PGO_FAIL_REASON="${PGO_FAIL_REASON:-}"
PGO_FAIL_ERROR_TAIL="${PGO_FAIL_ERROR_TAIL:-}"
PGO_OUT_DIR="${PGO_OUT_DIR:-}"
PGO_STEP_TIMEOUT="${PGO_STEP_TIMEOUT:-0}"
PGO_STRICT="${PGO_STRICT:-0}"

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
  --ffmpeg-commit <sha40>     Pin FFmpeg to a resolved full commit  [none]
  --toolchain-digest <digest>  Immutable toolchain image digest      [from environment]
  --prebuilt-shaders-dir <d>  Pre-staged curated shader dir         [none]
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
  --cargo-cache-dir <dir>     Persisted Cargo registry/git cache    [none]
  --out-dir <dir>             Output artifact directory             [/out]
  --stamp <UTCSTAMP>          Release timestamp tag                 [YYYYMMDD-HHMMSS]
  --jobs <N>                  Parallel ninja/make jobs              [nproc]
  --top-jobs <N>              Parallel top-level Ninja jobs          [auto]
  --lto-jobs <N>              ThinLTO backend jobs                   [auto]
  --cargo-jobs <N>             Cargo build jobs                      [auto]
  --full-lto-tier <auto|off|0|1|2|3>  Selective Full LTO tier          [auto]
  --no-fast-opt                Disable extra section/LLD/Rust optimizations
  --auto-fetch-toolchain       Fetch toolchain when the configured directory is incomplete
  --toolchain-sums-sha256 <64-hex>  Pin the fetched SHA256SUMS manifest
  --repo-url <url>            Corresponding-source repository URL
  --repo-sha <sha>            Repository commit SHA
  --recipe-commit <sha40>     Pin shinchiro/mpv-winbuild-cmake commit [HEAD]
  --heartbeat <sec>           VM/sub-build monitor interval seconds [90]
  --skip-smoke                Skip Wine smoke tests during verify_build.py
  --emit-pgo-profdata         Run isolated post-build PGO Pass 1 training
  --pgo-out-dir <dir>         Output directory for .profdata & metadata
  --pgo-step-timeout <sec>    Override Wine64 per-workload PGO timeout [auto]
  --pgo-strict                Fail build if optional PGO generation fails
  -h, --help                  Show this help and exit
EOF
}

validate_ffmpeg_ref() {
    local ref="${1:-}"
    if [[ -z "$ref" ]] || [[ ${#ref} -gt 128 ]] \
        || [[ "$ref" == *$'\n'* ]] || [[ "$ref" == *$'\r'* ]] \
        || [[ ! "$ref" =~ ^[A-Za-z0-9._/-]+$ ]] \
        || [[ "$ref" == -* ]] || [[ "$ref" == /* ]] || [[ "$ref" == .* ]] \
        || [[ "$ref" == */ ]] || [[ "$ref" == *. ]] \
        || [[ "$ref" == *..* ]] || [[ "$ref" == *//* ]] \
        || [[ "$ref" == *@\{* ]] || [[ "$ref" == *.lock* ]]; then
        echo "ERROR: Invalid --ffmpeg-ref '${ref}'" >&2
        return 2
    fi
    return 0
}

parse_args() {
    while [[ $# -gt 0 ]]; do
        case "$1" in
            --arch) GCC_ARCH="$2"; shift 2 ;;
            --license) LICENSE="$2"; shift 2 ;;
            --ffmpeg-ref) FFMPEG_REF="$2"; shift 2 ;;
            --ffmpeg-commit) FFMPEG_COMMIT="$2"; shift 2 ;;
            --prebuilt-shaders-dir) PREBUILT_SHADERS_DIR="$2"; shift 2 ;;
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
            --cargo-cache-dir) CARGO_CACHE_DIR="$2"; shift 2 ;;
            --out-dir) OUT_DIR="$2"; shift 2 ;;
            --stamp) STAMP="$2"; shift 2 ;;
            --jobs) JOBS="$2"; USER_JOBS_OVERRIDE="$2"; shift 2 ;;
            --top-jobs) USER_TOP_JOBS_OVERRIDE="$2"; shift 2 ;;
            --lto-jobs) USER_LTO_JOBS_OVERRIDE="$2"; shift 2 ;;
            --cargo-jobs) USER_CARGO_JOBS_OVERRIDE="$2"; shift 2 ;;
            --full-lto-tier) USER_FULL_LTO_TIER="$2"; shift 2 ;;
            --no-fast-opt) ENABLE_FAST_OPT=0; shift ;;
            --auto-fetch-toolchain) AUTO_FETCH_TOOLCHAIN=1; shift ;;
            --toolchain-sums-sha256) TOOLCHAIN_SUMS_SHA256="$2"; shift 2 ;;
            --repo-url) REPO_URL="$2"; shift 2 ;;
            --repo-sha) REPO_SHA="$2"; shift 2 ;;
            --recipe-commit) PINNED_RECIPE_COMMIT="$2"; shift 2 ;;
            --toolchain-digest) TOOLCHAIN_DIGEST="$2"; shift 2 ;;
            --heartbeat) HEARTBEAT_INTERVAL="$2"; shift 2 ;;
            --skip-smoke) SKIP_SMOKE=1; shift ;;
            --emit-pgo-profdata) EMIT_PGO_PROFDATA=1; shift ;;
            --pgo-out-dir) PGO_OUT_DIR="$2"; shift 2 ;;
            --pgo-step-timeout) PGO_STEP_TIMEOUT="$2"; shift 2 ;;
            --pgo-strict) PGO_STRICT=1; shift ;;
            -h|--help) show_help; exit 0 ;;
            *) echo "Unknown arg: $1" >&2; build_exit 2 ;;
        esac
    done

    case "$GCC_ARCH" in
        x86-64|x86-64-v3) ;;
        *) echo "ERROR: Invalid --arch '$GCC_ARCH' (expected x86-64 or x86-64-v3)" >&2; build_exit 2 ;;
    esac

    case "$LICENSE" in
        gpl|nonfree) ;;
        *) echo "ERROR: Invalid --license '$LICENSE' (expected gpl or nonfree)" >&2; build_exit 2 ;;
    esac

    validate_ffmpeg_ref "$FFMPEG_REF"

    if [[ -n "$FFMPEG_COMMIT" ]] && [[ ! "$FFMPEG_COMMIT" =~ ^[0-9a-f]{40}$ ]]; then
        echo "ERROR: Invalid --ffmpeg-commit (expected 40 lowercase hex characters)." >&2
        return 2
    fi

    for jobs_value in "$JOBS" "$USER_TOP_JOBS_OVERRIDE" "$USER_LTO_JOBS_OVERRIDE" "$USER_CARGO_JOBS_OVERRIDE" "$USER_CARGO_JOBS_ENV"; do
        if [[ -n "$jobs_value" && ! "$jobs_value" =~ ^[1-9][0-9]*$ ]]; then
            echo "ERROR: Job counts must be positive decimal integers (got '$jobs_value')." >&2
            return 2
        fi
    done
    case "$USER_FULL_LTO_TIER" in
        auto|off|0|1|2|3) ;;
        *) echo "ERROR: Invalid --full-lto-tier '$USER_FULL_LTO_TIER'" >&2; return 2 ;;
    esac
    if [[ -n "$TOOLCHAIN_SUMS_SHA256" && ! "$TOOLCHAIN_SUMS_SHA256" =~ ^[0-9a-fA-F]{64}$ ]]; then
        echo "ERROR: --toolchain-sums-sha256 must be 64 hexadecimal characters." >&2
        return 2
    fi

    if [[ -n "$PINNED_RECIPE_COMMIT" ]] && [[ ! "$PINNED_RECIPE_COMMIT" =~ ^[0-9a-f]{40}$ ]]; then
        echo "ERROR: Invalid --recipe-commit '${PINNED_RECIPE_COMMIT}' (expected 40 lowercase hex chars)" >&2
        return 2
    fi

    if [[ -n "$TOOLCHAIN_DIGEST" ]] && [[ ! "$TOOLCHAIN_DIGEST" =~ ^sha256:[0-9a-f]{64}$ ]]; then
        echo "ERROR: Invalid --toolchain-digest (expected sha256:<64 lowercase hex characters>)" >&2
        return 2
    fi

    if [[ "$EMIT_PGO_PROFDATA" -eq 1 && "$LICENSE" != "gpl" ]]; then
        echo "ERROR: --emit-pgo-profdata is only permitted with --license gpl." >&2
        return 2
    fi

    if [[ ! "$PGO_STEP_TIMEOUT" =~ ^[0-9]+$ ]]; then
        echo "ERROR: --pgo-step-timeout must be a non-negative integer (got '$PGO_STEP_TIMEOUT')." >&2
        return 2
    fi
}

if [[ -f "$SCRIPT_DIR/ci_heartbeat.sh" ]]; then
    source "$SCRIPT_DIR/ci_heartbeat.sh"
else
    start_ci_heartbeat() { :; }
    stop_ci_heartbeat() { :; }
fi

fix_host_ownership() {
    [[ "$(id -u)" -eq 0 ]] || return 0
    local dir target_uid target_gid stat_uid stat_gid
    for dir in "$OUT_DIR" "$CCACHE_DIR" "${CARGO_CACHE_DIR:-}" "${PGO_OUT_DIR:-}"; do
        [[ -n "$dir" && -d "$dir" ]] || continue
        target_uid=""
        target_gid=""
        if [[ "$HOST_UID" =~ ^[0-9]+$ && "$HOST_GID" =~ ^[0-9]+$ ]] \
            && [[ "$HOST_UID:$HOST_GID" != "0:0" ]]; then
            target_uid="$HOST_UID"
            target_gid="$HOST_GID"
        else
            stat_uid="$(stat -c '%u' "$dir" 2>/dev/null || true)"
            stat_gid="$(stat -c '%g' "$dir" 2>/dev/null || true)"
            if [[ "$stat_uid" =~ ^[0-9]+$ && "$stat_gid" =~ ^[0-9]+$ ]] \
                && [[ "$stat_uid:$stat_gid" != "0:0" ]]; then
                target_uid="$stat_uid"
                target_gid="$stat_gid"
            fi
        fi
        if [[ -n "$target_uid" && -n "$target_gid" ]]; then
            chown -R "${target_uid}:${target_gid}" "$dir" || true
            chmod -R u+rwX,go+rX,go-w "$dir" || true
        fi
    done
}

build_exit() {
    CI_ERROR_LINE="${BASH_LINENO[0]}"
    exit "$1"
}

report_failure() {
    printf '\n[ci-failure] stage=%s file=build-ci.sh line=%s exit_code=%s\n' "$CI_STAGE" "$2" "$1" >&2
    python3 "$SCRIPT_DIR/build_diagnostics.py" resources "$WORK_DIR" "$CI_RETRY_LOG" >&2 ||
        echo "[ci] Resource diagnostics unavailable." >&2
}

on_exit() {
    local rc="$1" line="${CI_ERROR_LINE:-$2}"
    trap - ERR EXIT
    # Diagnostics and cleanup must not replace the original command's status.
    if (( rc != 0 )); then set +e; fi
    stop_ci_heartbeat
    if (( rc != 0 )); then
        report_failure "$rc" "$line"
        if [[ "$CI_STAGE" == ninja && -n "${NINJA_LOG:-}" ]]; then
            dump_failed_logs "$BUILD_DIR" "$NINJA_LOG" "${BUILD_START_STAMP:-}" >&2
            cleanup_thinlto_cache
            report_ccache_stats || true
        fi
    fi
    if [[ "$FULL_LTO_WRAPPERS_ACTIVE" -eq 1 ]]; then
        restore_full_lto_clang_wrappers
    fi
    [[ -z "$CI_RETRY_LOG" ]] || rm -f -- "$CI_RETRY_LOG"
    cleanup_build_metrics
    if [[ "$CI_STAGE" != arguments ]]; then
        fix_host_ownership
    fi
    exit "$rc"
}

log() { printf '\n==> [ci:%s:%s] %s\n' "$LICENSE" "$GCC_ARCH" "$*"; }

relocate_clang_symlinks() {
    local bin_dir="$1"
    CLANG_ROOT="${CLANG_ROOT:-}" MINGW_PREFIX="${MINGW_PREFIX:-}" python3 - "$bin_dir" <<'FIXSYM'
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

new_clang_root = os.path.abspath(os.environ.get("CLANG_ROOT") or str(bdir.parent)).rstrip("/")
new_mingw_prefix = os.path.abspath(os.environ["MINGW_PREFIX"]).rstrip("/") if os.environ.get("MINGW_PREFIX") else ""
clang_root_re = re.compile(r"(?:/[^\s\"':;=,()`<>|&/]+)*/clang_root[^/\s\"':;=,()`<>|&*]*(?=$|[\s\"'/:;,=()`<>|&])")
mingw_re = re.compile(r"(?:/[^\s\"':;=,()`<>|&/]+)*/(?:x86_64-w64-mingw32|sysroot-x86-64(?:-v3)?)(?=$|[\s\"'/:;,=()`<>|&])")
for p in sorted(bdir.iterdir()):
    if p.is_symlink() or not p.is_file():
        continue
    try:
        mode = p.stat().st_mode
    except OSError:
        continue
    if os.name == "posix" and not mode & 0o111:
        continue
    data = p.read_bytes()
    if data.startswith(b"\x7fELF"):
        continue
    if not data.startswith(b"#!"):
        continue
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        continue
    new_text = clang_root_re.sub(lambda m: new_clang_root, text)
    if new_mingw_prefix:
        def _mingw_repl(m, _prefix=new_mingw_prefix):
            matched = m.group(0)
            if matched == _prefix or matched == "/usr" or matched.startswith("/usr/"):
                return matched
            return _prefix
        new_text = mingw_re.sub(_mingw_repl, new_text)
    if new_text != text:
        p.write_bytes(new_text.encode("utf-8"))
        os.chmod(p, mode & 0o7777)
        fixed += 1

if fixed:
    print(f"  [ci] Relocated/repaired {fixed} toolchain symlink(s) in {bdir}")
FIXSYM
}

dump_failed_logs() {
    python3 "$SCRIPT_DIR/build_diagnostics.py" logs "$1" "${2:-}" "${3:-}" ||
        echo "[ci] Log diagnostics unavailable." >&2
}

ensure_host_deps() {
    local missing_raw
    missing_raw="$(python3 - "$ENABLE_VMAF" <<'CHKDEPS'
import importlib
from pathlib import Path
import shutil
import sys

enable_vmaf = sys.argv[1] == "1"
py_mod_to_apt = [
    ("jinja2", "python3-jinja2"),
    ("yaml", "python3-yaml"),
    ("setuptools", "python3-setuptools"),
    ("docutils", "python3-docutils"),
    ("lxml", "python3-lxml"),
    ("mako", "python3-mako"),
    ("jsonschema", "python3-jsonschema"),
    ("packaging", "python3-packaging"),
]
bin_to_apt = [
    ("glib-mkenums", "libglib2.0-dev-bin"),
    ("glib-compile-resources", "libglib2.0-dev-bin"),
    ("gdk-pixbuf-pixdata", "libgdk-pixbuf2.0-bin"),
    ("ps", "procps"),
    ("flock", "util-linux"),
    ("wget", "wget"),
    ("jq", "jq"),
    ("gawk", "gawk"),
    ("xsltproc", "xsltproc"),
    ("xmllint", "libxml2-utils"),
]
file_to_apt = [
    ("/usr/share/aclocal/ltdl.m4", "libltdl-dev"),
    ("/usr/share/aclocal/ax_check_compile_flag.m4", "autoconf-archive"),
]
if enable_vmaf:
    bin_to_apt.append(("xxd", "xxd"))

missing: list[str] = []
def add_pkg(pkg: str) -> None:
    if pkg not in missing:
        missing.append(pkg)

for mod, pkg in py_mod_to_apt:
    try:
        importlib.import_module(mod)
    except Exception:
        add_pkg(pkg)

for cmd_name, pkg in bin_to_apt:
    if shutil.which(cmd_name) is None:
        add_pkg(pkg)

for fpath, pkg in file_to_apt:
    if not Path(fpath).is_file():
        add_pkg(pkg)

print(" ".join(missing))
CHKDEPS
)"
    if [[ -n "$missing_raw" ]]; then
        local -a missing=()
        read -r -a missing <<< "$missing_raw"
        log "Installing missing host build dependencies: ${missing[*]}"
        if [[ "$(id -u)" -eq 0 ]]; then
            DEBIAN_FRONTEND=noninteractive apt-get update -qq
            DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends "${missing[@]}"
        elif command -v sudo >/dev/null 2>&1; then
            sudo env DEBIAN_FRONTEND=noninteractive apt-get update -qq
            sudo env DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends "${missing[@]}"
        else
            echo "ERROR: Missing host dependencies (${missing[*]}) and cannot elevate to install. Run: sudo apt-get install -y --no-install-recommends ${missing[*]}" >&2
            build_exit 1
        fi
    fi

    if ! python3 -c 'import jinja2, mako, jsonschema, yaml, packaging, setuptools, docutils, lxml'; then
        echo "ERROR: Required Python build modules failed import verification." >&2
        build_exit 1
    fi

    if [[ ! -f /usr/share/aclocal/ltdl.m4 ]]; then
        echo "ERROR: Missing /usr/share/aclocal/ltdl.m4 (libltdl-dev) required by libffi autoreconf." >&2
        build_exit 1
    fi
}

copy_exe() {
    local name="$1"
    local dst="$2"
    shift 2
    local stamp="${BUILD_START_STAMP:-${BUILD_DIR:-}/.build-start-stamp}"
    local candidate resolved allowed root root_real dir tier freshness
    local found=""
    local search_dirs=()
    local candidates=()

    if [[ "$name" == */* || "$name" == *\\* ]]; then
        echo "ERROR: Refusing executable name with path components: $name" >&2
        return 2
    fi
    if [[ -z "${BUILD_DIR:-}" || -z "${MINGW_PREFIX:-}" ]]; then
        echo "ERROR: copy_exe requires BUILD_DIR and MINGW_PREFIX to define the allowed search roots." >&2
        return 2
    fi
    if [[ ! -f "$stamp" ]]; then
        echo "ERROR: Build-start marker is missing: $stamp" >&2
        return 2
    fi

    for freshness in fresh existing; do
        [[ "$freshness" != "existing" || "$BUILD_INCREMENTAL_OK" == "1" ]] || break
        for tier in install build; do
            candidates=()
            if [[ "$tier" == "install" ]]; then
                search_dirs=("$MINGW_PREFIX/bin")
            else
                search_dirs=("$@")
            fi

            for dir in "${search_dirs[@]}"; do
                if [[ "$tier" == "build" && "$dir" == "$MINGW_PREFIX/bin" ]]; then
                    continue
                fi
                candidate="$dir/$name"
                [[ -f "$candidate" ]] || continue
                resolved="$(realpath -e -- "$candidate" 2>/dev/null)" || {
                    echo "ERROR: Could not resolve executable candidate: $candidate" >&2
                    return 2
                }
                allowed=0
                for root in "$BUILD_DIR" "$MINGW_PREFIX"; do
                    root_real="$(realpath -e -- "$root" 2>/dev/null)" || continue
                    if [[ "$resolved" == "$root_real"/* ]]; then
                        allowed=1
                        break
                    fi
                done
                if [[ "$allowed" -ne 1 ]]; then
                    echo "ERROR: Executable candidate is outside this build/install tree: $candidate -> $resolved" >&2
                    return 2
                fi
                if [[ "$freshness" == "fresh" ]]; then
                    [[ "$resolved" -nt "$stamp" ]] || continue
                else
                    [[ ! "$resolved" -nt "$stamp" ]] || continue
                fi
                candidates+=("$resolved")
            done

            if [[ "${#candidates[@]}" -gt 0 ]]; then
                found="${candidates[0]}"
                for candidate in "${candidates[@]:1}"; do
                    if ! cmp -s -- "$found" "$candidate"; then
                        echo "ERROR: Conflicting $freshness $name candidates found in $tier tier: $found and $candidate" >&2
                        return 2
                    fi
                done
                break 2
            fi
        done
    done

    if [[ -z "$found" ]]; then
        echo "ERROR: No fresh $name candidate newer than $stamp in the explicit build/install locations (BUILD_INCREMENTAL_OK=$BUILD_INCREMENTAL_OK)." >&2
        return 1
    fi

    if [[ -z "${STRIP_BIN:-}" || ! -x "$STRIP_BIN" ]]; then
        echo "ERROR: Required strip tool is missing or not executable: ${STRIP_BIN:-<unset>}" >&2
        return 2
    fi

    cp -f "$found" "$dst"
    if ! "$STRIP_BIN" --strip-unneeded "$dst"; then
        echo "ERROR: Strip tool failed for $dst: $STRIP_BIN --strip-unneeded" >&2
        rm -f "$dst"
        return 2
    fi
    return 0
}

FULL_LTO_WRAPPED_TOOLS=(
    x86_64-w64-mingw32-clang
    x86_64-w64-mingw32-clang++
    x86_64-w64-mingw32-gcc
    x86_64-w64-mingw32-g++
    x86_64-w64-mingw32-c++
)
FULL_LTO_WRAPPERS_ACTIVE=0

restore_full_lto_clang_wrappers() {
    local tool orig wrapper full_orig
    [[ -n "${CLANG_ROOT:-}" ]] || return 0
    for tool in "${FULL_LTO_WRAPPED_TOOLS[@]}"; do
        orig="$CLANG_ROOT/bin/.ci-orig-${tool}"
        wrapper="$CLANG_ROOT/bin/$tool"
        full_orig="$CLANG_ROOT/bin/.ci-full-${tool}"
        if [[ -e "$orig" || -L "$orig" ]]; then
            rm -f "$wrapper"
            mv -f "$orig" "$wrapper"
        fi
        rm -f "$full_orig"
    done
    FULL_LTO_WRAPPERS_ACTIVE=0
}

discard_stale_full_lto_backups() {
    local tool orig
    [[ -n "${CLANG_ROOT:-}" ]] || return 0
    for tool in "${FULL_LTO_WRAPPED_TOOLS[@]}"; do
        for orig in "$CLANG_ROOT/bin/.ci-orig-${tool}" "$CLANG_ROOT/bin/.ci-full-${tool}"; do
            if [[ -e "$orig" || -L "$orig" ]]; then
                log "Discarding stale Full LTO wrapper backup from a previous run: $orig"
                rm -f "$orig"
            fi
        done
    done
    FULL_LTO_WRAPPERS_ACTIVE=0
}

install_full_lto_clang_wrappers() {
    local tool path orig full_orig lto_probe_output wrapped_tool link_target_name is_wrapped_alias
    [[ -w "$CLANG_ROOT/bin" ]] || return 1
    restore_full_lto_clang_wrappers
    FULL_LTO_WRAPPERS_ACTIVE=1
    for tool in "${FULL_LTO_WRAPPED_TOOLS[@]}"; do
        path="$CLANG_ROOT/bin/$tool"
        orig="$CLANG_ROOT/bin/.ci-orig-${tool}"
        full_orig="$CLANG_ROOT/bin/.ci-full-${tool}"
        if [[ ! -e "$path" && ! -L "$path" ]]; then
            echo "ERROR: Cannot install Full LTO wrapper; original compiler is missing: $path" >&2
            restore_full_lto_clang_wrappers
            return 1
        fi
        is_wrapped_alias=0
        if [[ -L "$path" ]]; then
            link_target_name="$(basename "$(readlink "$path")")"
            for wrapped_tool in "${FULL_LTO_WRAPPED_TOOLS[@]}"; do
                if [[ "$link_target_name" == "$wrapped_tool" ]]; then
                    is_wrapped_alias=1
                    break
                fi
            done
        fi
        if [[ "$is_wrapped_alias" -eq 1 ]]; then
            continue
        fi
        if ! mv -f "$path" "$orig"; then
            restore_full_lto_clang_wrappers
            return 1
        fi
        rm -f "$full_orig"
        if [[ -f "$orig" ]] && grep -q '^#!' "$orig" && grep -q -- '-flto=thin' "$orig"; then
            if ! sed 's/-flto=thin/-flto=full/g' "$orig" > "$full_orig"; then
                rm -f "$full_orig"
                restore_full_lto_clang_wrappers
                return 1
            fi
            chmod "$(stat -c '%a' "$orig" 2>/dev/null || printf 755)" "$full_orig"
        fi
        cat > "$path" <<WRAPPER_EOF
#!/usr/bin/env bash
set -euo pipefail
tool_dir="\$(cd "\$(dirname "\${BASH_SOURCE[0]}")" && pwd)"
orig="\$tool_dir/.ci-orig-${tool}"
full_orig="\$tool_dir/.ci-full-${tool}"
args=("\$@")
promote=1
if [[ "\${FULL_LTO_PROMOTE:-0}" != "1" || "\${LTO:-1}" == "0" || "\${CONF:-0}" == "1" ]]; then promote=0; fi
for arg in "\${args[@]}"; do
    case "\$arg" in
        -fno-lto|-E|-M|-MM|-S|--version|-version|*.s|*.S|*.asm) promote=0 ;;
    esac
done
if [[ "\$promote" -eq 1 ]]; then
    for i in "\${!args[@]}"; do
        if [[ "\${args[i]}" == "-flto=thin" ]]; then
            args[i]="-flto=full"
        fi
    done
    if [[ -x "\$full_orig" ]]; then
        exec -a "\$0" "\$full_orig" "\${args[@]}"
    fi
    # LTO=0 only suppresses the inner wrapper's injected -flto=thin/-flto-jobs; its sysroot/arch/linker flags are unchanged.
    LTO=0 exec -a "\$0" "\$orig" "\${args[@]}" -flto=full
fi
exec -a "\$0" "\$orig" "\$@"
WRAPPER_EOF
        chmod +x "$path"
    done
    if [[ -n "${BUILD_DIR:-}" && -f "$BUILD_DIR/.full-lto-preflight/a1.c" ]]; then
        if ! lto_probe_output="$(FULL_LTO_PROMOTE=1 CCACHE_DISABLE=1 "$CROSS_CLANG" -### -c "$BUILD_DIR/.full-lto-preflight/a1.c" 2>&1)"; then
            echo "ERROR: Full-LTO promotion probe failed for $CROSS_CLANG; disabling C Full LTO." >&2
            restore_full_lto_clang_wrappers
            return 1
        fi
        if [[ "$lto_probe_output" != *"-flto=full"* ]]; then
            echo "ERROR: Full-LTO promotion probe for $CROSS_CLANG does not contain -flto=full; disabling C Full LTO." >&2
            restore_full_lto_clang_wrappers
            return 1
        fi
        if [[ "$lto_probe_output" == *"-flto=thin"* ]]; then
            echo "ERROR: Full-LTO promotion probe for $CROSS_CLANG still contains -flto=thin; disabling C Full LTO." >&2
            restore_full_lto_clang_wrappers
            return 1
        fi
        if [[ -x "${CROSS_CLANG}++" ]]; then
            if ! lto_probe_output="$(FULL_LTO_PROMOTE=1 CCACHE_DISABLE=1 "${CROSS_CLANG}++" -### -x c++ -c "$BUILD_DIR/.full-lto-preflight/a1.c" 2>&1)"; then
                echo "ERROR: Full-LTO promotion probe failed for ${CROSS_CLANG}++; disabling C Full LTO." >&2
                restore_full_lto_clang_wrappers
                return 1
            fi
            if [[ "$lto_probe_output" != *"-flto=full"* ]]; then
                echo "ERROR: Full-LTO promotion probe for ${CROSS_CLANG}++ does not contain -flto=full; disabling C Full LTO." >&2
                restore_full_lto_clang_wrappers
                return 1
            fi
            if [[ "$lto_probe_output" == *"-flto=thin"* ]]; then
                echo "ERROR: Full-LTO promotion probe for ${CROSS_CLANG}++ still contains -flto=thin; disabling C Full LTO." >&2
                restore_full_lto_clang_wrappers
                return 1
            fi
        fi
    fi
    FULL_LTO_WRAPPERS_ACTIVE=1
}

preflight_hybrid_full_lto() {
    local test_dir="$BUILD_DIR/.full-lto-preflight"
    mkdir -p "$test_dir"
    cat > "$test_dir/a1.c" <<'FULL_LTO_A1'
#include <stdarg.h>
#include <stdio.h>
int (*volatile full_lto_vsprintf_ref)(char *, const char *, va_list) = vsprintf;
static int full_lto_vformat_a1(char *out, const char *fmt, ...) {
    va_list ap;
    va_start(ap, fmt);
    int rc = full_lto_vsprintf_ref(out, fmt, ap);
    va_end(ap);
    return rc;
}
int full_lto_a1(char *out) { return full_lto_vformat_a1(out, "%s", "full"); }
FULL_LTO_A1
    cat > "$test_dir/a2.c" <<'FULL_LTO_A2'
#include <stdarg.h>
#include <stdio.h>
static int full_lto_vformat_a2(char *out, const char *fmt, ...) {
    va_list ap;
    va_start(ap, fmt);
    int rc = vsnprintf(out, 8, fmt, ap);
    va_end(ap);
    return rc;
}
int full_lto_a2(char *out) { return full_lto_vformat_a2(out, "%s", "lto"); }
FULL_LTO_A2
    cat > "$test_dir/b.c" <<'FULL_LTO_B'
extern int full_lto_a1(char *);
extern int full_lto_a2(char *);
int main(void) { char out[16] = {0}; return full_lto_a1(out) < 0 || full_lto_a2(out) < 0; }
FULL_LTO_B
    if ! LTO=0 CCACHE_DISABLE=1 "$CROSS_CLANG" -O3 -mguard=cf -flto=full -ffunction-sections -fdata-sections -c "$test_dir/a1.c" -o "$test_dir/a1.o" \
        || ! LTO=0 CCACHE_DISABLE=1 "$CROSS_CLANG" -O3 -mguard=cf -flto=full -ffunction-sections -fdata-sections -c "$test_dir/a2.c" -o "$test_dir/a2.o" \
        || ! LTO=0 CCACHE_DISABLE=1 "$CROSS_CLANG" -O3 -mguard=cf -flto=thin -ffunction-sections -fdata-sections -c "$test_dir/b.c" -o "$test_dir/b.o"; then
        return 1
    fi
    LTO=0 CCACHE_DISABLE=1 "$CROSS_CLANG" -O3 -mguard=cf -flto=full \
        -Wl,--guard-cf -Wl,--gc-sections -Wl,--icf=safe \
        -Wl,-Xlink=-opt:lldlto=3 -Wl,-Xlink=-opt:lldltocgo=3 -Wl,-Xlink=-opt:lldltopartitions=1 \
        "$test_dir/a1.o" "$test_dir/a2.o" "$test_dir/b.o" -o "$test_dir/full-lto-preflight.exe"
}

full_lto_wrappers_installed() {
    local tool path
    for tool in "${FULL_LTO_WRAPPED_TOOLS[@]}"; do
        path="$CLANG_ROOT/bin/$tool"
        [[ -x "$path" ]] && grep -q 'FULL_LTO_PROMOTE' "$path" || return 1
    done
    return 0
}

verify_ccache_setup() {
    local effective_cache_dir="" resolved_link resolved_ccache canonical_effective
    log "Verifying ccache setup (CCACHE_DIR=$CCACHE_DIR)"
    if ! command -v ccache >/dev/null 2>&1; then
        echo "WARNING: ccache binary not found; ccache persistence unavailable." >&2
        return 0
    fi
    if [[ ! -d "$CCACHE_DIR" || ! -w "$CCACHE_DIR" ]]; then
        echo "WARNING: ccache directory $CCACHE_DIR does not exist or is not writable; cache persistence may fail." >&2
    fi
    resolved_ccache="$(realpath -m "$CCACHE_DIR")"
    if [[ -d "$MINGW_PREFIX/ccache" ]]; then
        resolved_link="$(realpath -e "$MINGW_PREFIX/ccache" || true)"
        if [[ -n "$resolved_link" && "$resolved_link" != "$resolved_ccache" ]]; then
            echo "WARNING: $MINGW_PREFIX/ccache resolves to $resolved_link, expected $resolved_ccache." >&2
        fi
    else
        echo "WARNING: $MINGW_PREFIX/ccache symlink is missing; cache persistence may fail." >&2
    fi
    if [[ ! -f "$MINGW_PREFIX/ccache/ccache.conf" ]]; then
        echo "WARNING: ccache config not found: $MINGW_PREFIX/ccache/ccache.conf" >&2
    fi
    effective_cache_dir="$(CCACHE_DIR="$CCACHE_DIR" ccache --get-config=cache_dir || true)"
    if [[ -z "$effective_cache_dir" ]]; then
        effective_cache_dir="$(CCACHE_DIR="$CCACHE_DIR" ccache --show-config | sed -n 's/^.*cache_dir[[:space:]]*=[[:space:]]*//p' || true)"
    fi
    CCACHE_DIR="$CCACHE_DIR" ccache --show-config || echo "WARNING: ccache --show-config failed." >&2
    if [[ -z "$effective_cache_dir" ]]; then
        echo "WARNING: Could not determine effective ccache cache_dir (expected $resolved_ccache)." >&2
    else
        canonical_effective="$(realpath -m "$effective_cache_dir")"
        if [[ "$canonical_effective" != "$resolved_ccache" ]]; then
            echo "WARNING: Effective ccache cache_dir $effective_cache_dir (canonical $canonical_effective) differs from CCACHE_DIR $resolved_ccache." >&2
        fi
    fi
    return 0
}

# Keep only numeric counters in the shell. A missing probe must never fail a build.
cleanup_build_metrics() {
    [[ -z "${CI_THINLTO_TRACE:-}" ]] || rm -f -- "$CI_THINLTO_TRACE" "$CI_THINLTO_TRACE".* || true
}

start_build_metrics() {
    CI_THINLTO_TRACE="$(mktemp "$WORK_DIR/.ci-thinlto.XXXXXXXX")" || CI_THINLTO_TRACE=""
    CI_TERMINAL_DRIVER=""
    CI_BUILD_BUDGET_LOCK=""
    CI_BUILD_PHASE="$1"
    if [[ -n "$CI_THINLTO_TRACE" ]]; then
        CI_TERMINAL_DRIVER="$SCRIPT_DIR/terminal_build.py"
        # Advisory package leases on this invocation's private file are
        # independent of the existing LLD and install locks.
        if [[ "$1" == main && -n "${CI_THINLTO_HELPER:-}" && -n "${CI_LLD_LOCK_FILE:-}" &&
              -z "${USER_JOBS_OVERRIDE:-}${USER_TOP_JOBS_OVERRIDE:-}${USER_LTO_JOBS_OVERRIDE:-}" &&
              -z "${USER_CARGO_JOBS_OVERRIDE:-}${USER_CARGO_JOBS_ENV:-}" &&
              "${SUB_MAKEJOBS:-}" == 2 && "${AUTO_JOB_BUDGET:-0}" -ge 4 ]] && command -v flock >/dev/null; then
            CI_BUILD_BUDGET_LOCK="$CI_THINLTO_TRACE"
        fi
    fi
    export CI_THINLTO_TRACE CI_TERMINAL_DRIVER CI_BUILD_BUDGET_LOCK CI_BUILD_PHASE
    CI_METRICS_START="$(python3 -B "$SCRIPT_DIR/build_metrics.py" start "$1" "$BUILD_DIR" 2>/dev/null)" ||
        CI_METRICS_START=""
}

finish_build_metrics() {
    if [[ -z "${CI_METRICS_START:-}" ]] ||
        ! python3 -B "$SCRIPT_DIR/build_metrics.py" finish "$1" "$BUILD_DIR" "$CI_METRICS_START" 2>/dev/null; then
        echo "[build-perf] phase=$1 unavailable"
    fi
    CI_METRICS_START=""
    cleanup_build_metrics
    CI_THINLTO_TRACE=""
    CI_TERMINAL_DRIVER=""
    CI_BUILD_BUDGET_LOCK=""
    CI_BUILD_PHASE=""
}

report_ccache_stats() {
    local effective_cache_dir=""
    if ! command -v ccache >/dev/null 2>&1; then
        echo "WARNING: ccache binary not found; cannot report cache statistics." >&2
        return 0
    fi
    effective_cache_dir="$(CCACHE_DIR="$CCACHE_DIR" ccache --get-config=cache_dir || true)"
    echo "[ccache] cumulative cache_dir: ${effective_cache_dir:-<unknown>} (CCACHE_DIR=$CCACHE_DIR)"
    if ! CCACHE_DIR="$CCACHE_DIR" ccache --show-stats --verbose; then
        echo "WARNING: ccache --show-stats --verbose failed; falling back to ccache -s." >&2
        CCACHE_DIR="$CCACHE_DIR" ccache -s || true
    fi
    return 0
}

rewrite_llvm_ld_wrapper() {
    local target_file="$1"
    local mode="$2"
    [[ -f "$target_file" && ! -L "$target_file" ]] || return 0
    python3 - "$target_file" "$THINLTO_CACHE_DIR" "$THINLTO_CACHE_POLICY" "$mode" "${LLD_LINK_LOCK_FILE:-}" <<'REWRITE_LLVMLD'
import os
import re
import sys
from pathlib import Path

p = Path(sys.argv[1])
cache_dir = sys.argv[2]
policy = sys.argv[3]
mode = sys.argv[4]
lock_file = sys.argv[5] if len(sys.argv) > 5 else ""

orig_mode = p.stat().st_mode
orig = p.read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n")
txt = orig

txt = re.sub(
    r'(?ms)^[ \t]*# CI_PGO_LLD_BEGIN\n.*?^[ \t]*# CI_PGO_LLD_END\n',
    "",
    txt,
)

# Restore the vendor invocation before reapplying the wrapper.
ld_prefix = '"${_ci_ld_prefix[@]}" '
exec_prefix = '"${_ci_ld_exec[@]}" '
txt = txt.replace(ld_prefix + '"$PROG"', '"$PROG"').replace(exec_prefix + '"$PROG"', 'exec "$PROG"')
txt = re.sub(
    r'(?ms)^[ \t]*# CI_CONFIGURE_LD_BEGIN\n.*?^[ \t]*# CI_CONFIGURE_LD_END\n',
    "",
    txt,
)

txt = re.sub(
    r'(?ms)^[ \t]*# CI_LLD_SERIALIZE_BEGIN\n.*?^[ \t]*# CI_LLD_SERIALIZE_END\n',
    "",
    txt,
)

txt = re.sub(r'[ \t]+\$_CI_PGO_LD(?=[ \t]*(?:\n|$))', "", txt)

if re.search(r'(?m)^POLICY="[^"]*"$', txt):
    txt = re.sub(r'(?m)^POLICY="[^"]*"$', f'POLICY="{policy}"', txt, count=1)
elif "--thinlto-cache-policy=" in txt:
    txt = re.sub(r'--thinlto-cache-policy=[^\s"]+', f'--thinlto-cache-policy={policy}', txt)

parts = list(re.finditer(r'--thinlto-cache-dir=[^\s"]+', txt))
if parts and cache_dir:
    first = parts[0]
    out = txt[: first.start()] + f"--thinlto-cache-dir={cache_dir}"
    pos = first.end()
    for dup in parts[1:]:
        gap = txt[pos : dup.start()]
        if gap.endswith(" "):
            gap = gap[:-1]
        out += gap
        pos = dup.end()
    out += txt[pos:]
    txt = out

m_prog_pgo = re.search(r'(?m)^([ \t]*)(?:exec[ \t]+)?("\$PROG"[ \t]+[^\n]+)$', txt)
if m_prog_pgo:
    pgo_indent = m_prog_pgo.group(1)
    cmd_body_pgo = m_prog_pgo.group(2)
    uses_flags = ("$FLAGS" in cmd_body_pgo) or ("${FLAGS}" in cmd_body_pgo)
    pgo_assign = (
        f'{pgo_indent}        FLAGS="${{FLAGS:-}} $_CI_PGO_LD"\n'
        if uses_flags
        else ""
    )
    pgo_block = (
        f"{pgo_indent}# CI_PGO_LLD_BEGIN\n"
        f'{pgo_indent}_CI_PGO_LD=""\n'
        f'{pgo_indent}if [ -n "${{CI_PGO_LLD_FLAGS:-}}" ] && [ "$#" -gt 0 ]; then\n'
        f"{pgo_indent}    _ci_pgo_ld_ok=1\n"
        f"{pgo_indent}    _ci_pgo_has_v=0\n"
        f"{pgo_indent}    _ci_pgo_has_out=0\n"
        f'{pgo_indent}    for _ci_ld_arg in "$@"; do\n'
        f'{pgo_indent}        case "$_ci_ld_arg" in\n'
        f"{pgo_indent}            --version|-version|--help|-help|-r|--relocatable)\n"
        f"{pgo_indent}                _ci_pgo_ld_ok=0\n"
        f"{pgo_indent}                break\n"
        f"{pgo_indent}                ;;\n"
        f"{pgo_indent}            -v|-V)\n"
        f"{pgo_indent}                _ci_pgo_has_v=1\n"
        f"{pgo_indent}                ;;\n"
        f"{pgo_indent}            -o|-o*|--output|--output=*|@*)\n"
        f"{pgo_indent}                _ci_pgo_has_out=1\n"
        f"{pgo_indent}                ;;\n"
        f"{pgo_indent}        esac\n"
        f"{pgo_indent}    done\n"
        f'{pgo_indent}    if [ "$_ci_pgo_has_v" = "1" ] && [ "$_ci_pgo_has_out" = "0" ]; then\n'
        f"{pgo_indent}        _ci_pgo_ld_ok=0\n"
        f"{pgo_indent}    fi\n"
        f'{pgo_indent}    if [ "$_ci_pgo_ld_ok" = "1" ]; then\n'
        f'{pgo_indent}        _CI_PGO_LD="${{CI_PGO_LLD_FLAGS}}"\n'
        f"{pgo_assign}"
        f"{pgo_indent}    fi\n"
        f"{pgo_indent}fi\n"
        f"{pgo_indent}# CI_PGO_LLD_END\n"
    )
    if uses_flags:
        txt = txt[: m_prog_pgo.start()] + pgo_block + txt[m_prog_pgo.start() :]
    else:
        txt = (
            txt[: m_prog_pgo.start()]
            + pgo_block
            + txt[m_prog_pgo.start() : m_prog_pgo.end()]
            + " $_CI_PGO_LD"
            + txt[m_prog_pgo.end() :]
        )

m_prog_cfg = re.search(r'(?m)^([ \t]*)(?:exec[ \t]+)?("\$PROG"[ \t]+[^\n]+)$', txt)
if m_prog_cfg:
    cfg_indent = m_prog_cfg.group(1)
    # A literal wrapper flag is only a configured limit. Terminal drivers
    # report the final backend decision independently after acquiring LLD.
    limits = re.findall(r"(?<!\S)--thinlto-jobs=([1-9][0-9]{0,3})(?=\s|$)", m_prog_cfg[2])
    limit = limits[0] if len(limits) == 1 else "na"
    cfg_block = (
        f"{cfg_indent}# CI_CONFIGURE_LD_BEGIN\n"
        f'{cfg_indent}if [[ -n "${{CI_STAGE_ID:-}}" && -n "${{CI_THINLTO_TRACE:-}}" ]]; then\n'
        f"""    {{ printf 'stage-ld %s {limit}\\n' "$CI_STAGE_ID" >> "$CI_THINLTO_TRACE"; }} 2>/dev/null || true\n"""
        f"{cfg_indent}fi\n"
        f"{cfg_indent}_ci_ld_prefix=()\n"
        f"{cfg_indent}_ci_ld_exec=(exec)\n"
        f'{cfg_indent}if [ -n "${{CI_CONFIGURE_COUNTER:-}}" ]; then\n'
        f"{cfg_indent}    printf 'l\\n' >> \"$CI_CONFIGURE_COUNTER\" 2>/dev/null || true\n"
        + r"""    if [ -r "${CI_CONFIGURE_TIMER:-}" ] && . "$CI_CONFIGURE_TIMER"; then
        _ci_ld_prefix=(_ci_probe l)
        _ci_ld_exec=(_ci_probe l)
    fi
fi
# MinGW forwards Xlink options after translating --lto-O0/--lto-CGO0.
# Filter only the fast-build overrides for FFmpeg feature checks, even
# when counters are unavailable. Keep all other arguments in order.
if [[ "${CI_CONFIGURE_TARGET:-}" == ffmpeg && "${CONF:-0}" == 1 ]]; then
    _ci_ffmpeg_probe_ld() {
        local arg
        local -a args=()
        for arg in "$@"; do
            case "$arg" in
                -Xlink=-opt:lldlto=3|-Xlink=-opt:lldltocgo=3) continue ;;
            esac
            args+=("$arg")
        done
        "${_ci_probe_prefix[@]}" "${args[@]}"
    }
    _ci_probe_prefix=("${_ci_ld_prefix[@]}")
    _ci_ld_prefix=(_ci_ffmpeg_probe_ld)
    _ci_ld_exec=(_ci_ffmpeg_probe_ld)
fi
"""
        + f"{cfg_indent}# CI_CONFIGURE_LD_END\n"
    )
    txt = txt[: m_prog_cfg.start()] + cfg_block + txt[m_prog_cfg.start() :]

if lock_file:
    m_prog = re.search(r'(?m)^([ \t]*)(?:exec[ \t]+)?("\$PROG"[ \t]+[^\n]+)$', txt)
    if m_prog:
        indent = m_prog.group(1)
        cmd_body = m_prog.group(2)
        guard_block = (
            f"{indent}# CI_LLD_SERIALIZE_BEGIN\n"
            f'{indent}_CI_LLD_LOCK="${{CI_LLD_LOCK_FILE-{lock_file}}}"\n'
            f'{indent}if [ "${{CONF:-0}}" != "1" ] && [ -n "$_CI_LLD_LOCK" ] && command -v flock >/dev/null 2>&1; then\n'
            f'{indent}    _ci_timed=0\n'
            f'{indent}    case "${{CI_THINLTO_TARGET:-}}" in\n'
            f'{indent}        ffmpeg|mpv)\n'
            f'{indent}            if [ "${{FULL_LTO_PROMOTE:-0}}" != "1" ] && [ "${{LTO:-1}}" != "0" ]; then\n'
            # The timed path takes the same flock in Python to measure just its wait.
            f'{indent}                if [ -f "${{CI_TERMINAL_DRIVER:-}}" ]; then\n'
            f'{indent}                    set -- -B "$CI_TERMINAL_DRIVER" link "$_CI_LLD_LOCK" "$PROG" "$@"\n'
            f'{indent}                    PROG=python3\n'
            f'{indent}                    _ci_timed=1\n'
            # Prepend the live check inside flock. Preserve the wrapper's normal flags and argument order.
            f'{indent}                elif [ -f "${{CI_THINLTO_HELPER:-}}" ]; then\n'
            f'{indent}                    set -- -B "$CI_THINLTO_HELPER" "$PROG" "$@"\n'
            f'{indent}                    PROG=python3\n'
            f'{indent}                fi\n'
            f'{indent}            fi ;;\n'
            f'{indent}    esac\n'
            f'{indent}    if [ "$_ci_timed" = 0 ]; then\n'
            # Timed non-CONF probes (curl/ngtcp2) include the existing LLD lock wait.
            f'{indent}        if (( ${{#_ci_ld_prefix[@]}} )); then\n'
            f'{indent}            set -- -x -o -- "$_CI_LLD_LOCK" "$PROG" "$@"\n'
            f'{indent}            PROG=flock\n'
            f'{indent}        else\n'
            f'{indent}            exec flock -x -o -- "$_CI_LLD_LOCK" {cmd_body}\n'
            f'{indent}        fi\n'
            f'{indent}    fi\n'
            f"{indent}fi\n"
            f"{indent}# CI_LLD_SERIALIZE_END\n"
        )
        txt = txt[: m_prog.start()] + guard_block + txt[m_prog.start() :]

if m_prog_cfg:
    # Preserve exec outside Configure, but use a shell function for timed probes.
    txt = re.sub(r'(?m)^([ \t]*)(exec[ \t]+)?("\$PROG"[ \t]+[^\n]+)$',
                 lambda m: m[1] + (exec_prefix if m[2] else ld_prefix) + m[3], txt, count=1)

if txt != orig:
    p.write_text(txt, encoding="utf-8", newline="\n")
    if mode == "wrapper":
        os.chmod(p, orig_mode | 0o755)
    print(f"  [lld-cache] Updated {p} (policy={policy}, dir={cache_dir}, lock={lock_file or 'off'})")
REWRITE_LLVMLD
}

patch_llvm_ld_template() {
    rewrite_llvm_ld_wrapper "$REPO_DIR/toolchain/llvm/llvm-ld.in" "template"
}

sanitize_llvm_ld_wrapper() {
    rewrite_llvm_ld_wrapper "$CLANG_ROOT/bin/x86_64-w64-mingw32-ld" "wrapper"
}

patch_llvm_compiler_template() {
    local tmpl="$REPO_DIR/toolchain/llvm/llvm-compiler.in"
    [[ -f "$tmpl" && ! -L "$tmpl" ]] || return 0
    python3 - "$tmpl" <<'PATCH_COMPILER_IN'
import re
import sys
from pathlib import Path

p = Path(sys.argv[1])
orig = p.read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n")
marker = "# CI_NO_PROFILE_OPT_GUARD"
end_marker = "# CI_NO_PROFILE_OPT_GUARD_END"
counter_start = r"""if [[ -n "${CI_CONFIGURE_COUNTER:-}" ]]; then
    printf 'c\n' >> "$CI_CONFIGURE_COUNTER" 2>/dev/null || true
"""
counter = counter_start + "fi\n"
hook = counter_start + r"""
    if [[ -r "${CI_CONFIGURE_TIMER:-}" ]] && source "$CI_CONFIGURE_TIMER"; then
        CCACHE="_ci_probe c ${CCACHE:-}"
    fi
fi
"""
if (
    marker in orig
    and end_marker in orig
    and "CI_PGO_CLANG_FLAGS" in orig
    and "unset CI_PGO_LLD_FLAGS" in orig
    and "$_CI_PGO_C" in orig
    and "# CI_COMPILE_TIMING" in orig
):
    if "CI_CONFIGURE_TIMER" not in orig:
        anchor = "# CI_COMPILE_TIMING\n"
        upgraded = orig.replace(counter, "", 1).replace(anchor, anchor + hook, 1)
        p.write_text(upgraded, encoding="utf-8", newline="\n")
    sys.exit(0)

txt = re.sub(
    r'(?ms)^[ \t]*# CI_NO_PROFILE_OPT_GUARD\n.*?^[ \t]*# CI_NO_PROFILE_OPT_GUARD_END\n',
    "",
    orig,
)
txt = re.sub(
    r'(?ms)^[ \t]*# CI_NO_PROFILE_OPT_GUARD\n.*?^esac\n',
    "",
    txt,
)

anchor = re.search(r'(?m)^([ \t]*\$CCACHE[ \t]+"\$PROG"[^\n]+)$', txt)
if not anchor:
    sys.exit(0)

cmd_line = anchor.group(1)
if "$_CI_PGO_C" not in cmd_line:
    if "@CLANG_FLAGS@" in cmd_line:
        cmd_line = cmd_line.replace("@CLANG_FLAGS@", "@CLANG_FLAGS@ $_CI_PGO_C", 1)
    else:
        cmd_line = cmd_line + " $_CI_PGO_C"

guard = (
    f"{marker}\n"
    '_CI_PGO_C=""\n'
    'if [ "${CONF:-0}" != "1" ] && [ -n "${CI_PGO_CLANG_FLAGS:-}" ]; then\n'
    '    _CI_PGO_C="${CI_PGO_CLANG_FLAGS}"\n'
    'fi\n'
    '_ci_pgo_active=0\n'
    'if [ -n "${CI_PGO_CLANG_FLAGS:-}${CI_PGO_LLD_FLAGS:-}" ]; then\n'
    '    _ci_pgo_active=1\n'
    'else\n'
    '    case " @CLANG_FLAGS@ " in\n'
    '        *" -fprofile-generate "*) _ci_pgo_active=1 ;;\n'
    '    esac\n'
    'fi\n'
    'if [ "$_ci_pgo_active" = "1" ]; then\n'
    '    _ci_pgo_disable_c=0\n'
    '    _ci_pgo_disable_ld=0\n'
    '    for _ci_arg in "$@"; do\n'
    '        case "$_ci_arg" in\n'
    '            -nostartfiles|-nodefaultlibs|-nostdlib)\n'
    '                _ci_pgo_disable_c=1\n'
    '                _ci_pgo_disable_ld=1\n'
    '                break\n'
    '                ;;\n'
    '            -fno-profile-generate)\n'
    '                _ci_pgo_disable_c=1\n'
    '                ;;\n'
    '        esac\n'
    '    done\n'
    '    if [ "$_ci_pgo_disable_c" = "1" ]; then\n'
    '        case " @CLANG_FLAGS@ ${_CI_PGO_C} " in\n'
    '            *" -fprofile-generate "*)\n'
    '                _CI_PGO_C=""\n'
    '                SKIP_OPT="$SKIP_OPT -fno-profile-generate"\n'
    '                ;;\n'
    '        esac\n'
    '    fi\n'
    '    if [ "$_ci_pgo_disable_ld" = "1" ] && [ -n "${CI_PGO_LLD_FLAGS:-}" ]; then\n'
    '        unset CI_PGO_LLD_FLAGS\n'
    '    fi\n'
    'fi\n'
    f"{end_marker}\n"
)
# Use Bash's built-in timer. Never launch a Python process per object, or
# redirect compiler stderr into the trace. Keep the vendor command verbatim.
timed = "# CI_COMPILE_TIMING\n" + hook + r"""_ci_compile() {""" + "\n" + cmd_line + r"""
}
if [[ -n "${CI_TERMINAL_DRIVER:-}" && -n "${EPOCHREALTIME:-}" &&
      "${CI_THINLTO_TARGET:-}" =~ ^(ffmpeg|mpv)$ && "${CONF:-0}" != 1 &&
      " $* " == *" -c "* ]] && { exec {_ci_fd}>>"$CI_THINLTO_TRACE"; } 2>/dev/null; then
    TIMEFORMAT="cc $CI_THINLTO_TARGET $EPOCHREALTIME %3R %3U %3S"
    { { time _ci_compile "$@" 2>&3; } 2>&"$_ci_fd"; } 3>&2
else
    _ci_compile "$@"
fi"""
new_txt = txt[: anchor.start()] + guard + timed + txt[anchor.end() :]
if new_txt != orig:
    p.write_text(new_txt, encoding="utf-8", newline="\n")
    print(f"  [ci-pgo] Guarded @CLANG_FLAGS@ and CI_PGO_CLANG_FLAGS in {p}")
PATCH_COMPILER_IN
}

PGO_RESET_TARGETS=(
    x265-10bit-lib
    x265-12bit-lib
    x265-8+10+12bit
    x265-8+10bit
    x265-10bit
    vmaf
    libplacebo
    ffmpeg
    mpv
)
PGO_ACTIVE_TARGETS=()

# Check Pass-0 execution stamps rather than bare packages/<pkg>-prefix/, because
# CMake ExternalProject_Add runs <pkg>-mkdirs.cmake at configure time and creates
# empty <pkg>-prefix/ skeletons even for unused x265 variants that ninja mpv never built.
# <pkg>-complete is created only on Pass-0 completion; <pkg>-mkdir survives stamp reset.
_pgo_pkg_exists() {
    local pkg="$1"
    local sdir="${BUILD_DIR:-}/packages/${pkg}-prefix/src/${pkg}-stamp"
    if [[ -n "${BUILD_DIR:-}" && ( \
        -e "$BUILD_DIR/packages/CMakeFiles/${pkg}-complete" \
        || -e "$sdir/${pkg}-done" \
        || -e "$sdir/${pkg}-install" \
        || -e "$sdir/${pkg}-build" \
        || -e "$sdir/${pkg}-configure" \
        || -e "$sdir/${pkg}-mkdir" \
    ) ]]; then
        return 0
    fi
    return 1
}

resolve_pgo_active_targets() {
    PGO_ACTIVE_TARGETS=()
    local pkg
    for pkg in x265-10bit-lib x265-12bit-lib x265-8+10+12bit x265-8+10bit x265-10bit; do
        if _pgo_pkg_exists "$pkg"; then
            PGO_ACTIVE_TARGETS+=("$pkg")
        fi
    done
    if [[ "${ENABLE_VMAF:-1}" == "1" ]] && _pgo_pkg_exists "vmaf"; then
        PGO_ACTIVE_TARGETS+=("vmaf")
    fi
    for pkg in libplacebo ffmpeg mpv; do
        PGO_ACTIVE_TARGETS+=("$pkg")
    done
}

reset_hot_targets_for_pgo() {
    local pkg pfx removed total_removed=0 stamp_file base
    local ffmpeg_removed=-1 mpv_removed=-1 bad_pkg
    if [[ -z "${BUILD_DIR:-}" ]]; then
        echo "ERROR: reset_hot_targets_for_pgo requires BUILD_DIR" >&2
        PGO_FAIL_REASON="stamp reset failed: BUILD_DIR is not set"
        return 2
    fi
    resolve_pgo_active_targets
    for pkg in "${PGO_RESET_TARGETS[@]}"; do
        pfx="$BUILD_DIR/packages/${pkg}-prefix"
        if ! _pgo_pkg_exists "$pkg"; then
            if [[ "$pkg" == "ffmpeg" && -d "$pfx" ]]; then
                ffmpeg_removed=0
            elif [[ "$pkg" == "mpv" && -d "$pfx" ]]; then
                mpv_removed=0
            fi
            continue
        fi
        removed=0
        if [[ -e "$BUILD_DIR/packages/CMakeFiles/${pkg}-complete" ]]; then
            rm -f "$BUILD_DIR/packages/CMakeFiles/${pkg}-complete"
            removed=$((removed + 1))
        fi
        if [[ -d "$pfx/src/${pkg}-stamp" ]]; then
            for stamp_file in "$pfx/src/${pkg}-stamp"/*; do
                [[ -f "$stamp_file" ]] || continue
                base="$(basename "$stamp_file")"
                case "$base" in
                    *.cmake|*.log|*.txt|"${pkg}-mkdir"|"${pkg}-download"|"${pkg}-update"|"${pkg}-ci-checkout"|"${pkg}-write-head"|"${pkg}-force-meson-configure")
                        continue
                        ;;
                esac
                case "$base" in
                    "${pkg}-"*)
                        rm -f "$stamp_file"
                        removed=$((removed + 1))
                        ;;
                esac
            done
        fi
        if [[ -d "$pfx" ]]; then
            rm -rf "$pfx/src/${pkg}-build"
            mkdir -p "$pfx/src/${pkg}-build"
        fi
        echo "  [ci-pgo] Reset '${pkg}': removed ${removed} stamp(s)"
        total_removed=$((total_removed + removed))
        case "$pkg" in
            ffmpeg) ffmpeg_removed=$removed ;;
            mpv) mpv_removed=$removed ;;
        esac
    done
    if [[ -d "$BUILD_DIR/packages/x265-prefix/src/x265-build" ]]; then
        rm -f "$BUILD_DIR/packages/x265-prefix/src/x265-build"/libx265*.a 2>/dev/null || true
    fi
    if [[ -n "${MINGW_PREFIX:-}" && -d "$MINGW_PREFIX/lib" ]]; then
        rm -f "$MINGW_PREFIX/lib"/libx265*.a 2>/dev/null || true
    fi
    rm -rf "$BUILD_DIR"/mpv-* "$BUILD_DIR/packages/mpv-package" "$BUILD_DIR/packages/mpv-debug" "$BUILD_DIR/packages/mpv-dev" 2>/dev/null || true
    if [[ "$total_removed" -le 0 ]]; then
        echo "ERROR: reset_hot_targets_for_pgo removed zero stamps across PGO hot targets." >&2
        for pkg in ffmpeg mpv; do
            if [[ -d "$BUILD_DIR/packages/${pkg}-prefix/src/${pkg}-stamp" ]]; then
                ls -la "$BUILD_DIR/packages/${pkg}-prefix/src/${pkg}-stamp" >&2 || true
            fi
        done
        PGO_FAIL_REASON="stamp reset removed zero stamps (total=0)"
        return 1
    fi
    bad_pkg=""
    if [[ "$ffmpeg_removed" -eq 0 ]]; then
        bad_pkg="ffmpeg"
    elif [[ "$mpv_removed" -eq 0 ]]; then
        bad_pkg="mpv"
    fi
    if [[ -n "$bad_pkg" ]]; then
        echo "ERROR: reset_hot_targets_for_pgo removed zero stamps for '${bad_pkg}'." >&2
        if [[ -d "$BUILD_DIR/packages/${bad_pkg}-prefix/src/${bad_pkg}-stamp" ]]; then
            ls -la "$BUILD_DIR/packages/${bad_pkg}-prefix/src/${bad_pkg}-stamp" >&2 || true
        fi
        PGO_FAIL_REASON="stamp reset removed zero stamps for ${bad_pkg}"
        return 1
    fi
    return 0
}

verify_pgo_ninja_plan() {
    local plan_out plan_rc=0 plain_rc=0 plain_out="" explain_out="" plan_file="" verify_rc=0
    local active_wrapper="" ld_wrapper=""
    local -a required_targets=()
    if [[ -z "${BUILD_DIR:-}" || ! -f "$BUILD_DIR/build.ninja" ]]; then
        echo "ERROR: verify_pgo_ninja_plan requires a configured $BUILD_DIR/build.ninja" >&2
        PGO_FAIL_REASON="ninja dry-run verification failed: missing build.ninja"
        return 2
    fi
    if [[ "${#PGO_ACTIVE_TARGETS[@]}" -eq 0 ]]; then
        resolve_pgo_active_targets
    fi
    required_targets=("${PGO_ACTIVE_TARGETS[@]}")
    plan_out="$(ninja -C "$BUILD_DIR" -n -v mpv 2>&1)" || plan_rc=$?
    if [[ "$plan_rc" -ne 0 ]]; then
        echo "ERROR: ninja -n -v mpv dry-run failed:" >&2
        printf '%s\n' "$plan_out" >&2
        PGO_FAIL_REASON="ninja dry-run failed (ninja -n -v mpv exit ${plan_rc})"
        return 1
    fi
    if [[ "$plan_out" == *"--regenerate-during-build"* || "$plan_out" == *"Re-running CMake"* ]]; then
        echo "  [ci-pgo] Ninja dry-run requires CMake regeneration; refreshing build.ninja before Pass 1..." >&2
        explain_out="$(ninja -C "$BUILD_DIR" -n -d explain build.ninja 2>&1 | head -n 40 || true)"
        printf '%s\n' "$explain_out" >&2
        if ! CCACHE_DISABLE=1 ninja -C "$BUILD_DIR" build.ninja; then
            echo "ERROR: Failed to refresh stale build.ninja via CCACHE_DISABLE=1 ninja build.ninja" >&2
            PGO_FAIL_REASON="ninja dry-run verification failed: build.ninja refresh failed"
            return 1
        fi
        if [[ -n "${MINGW_PREFIX:-}" && -f "$MINGW_PREFIX/ccache/ccache.conf" ]]; then
            sed -i -E 's|^([[:space:]]*cache_dir[[:space:]]*=[[:space:]]*)"(.*)"[[:space:]]*$|\1\2|' "$MINGW_PREFIX/ccache/ccache.conf" || true
        fi
        active_wrapper="${CROSS_CLANG:-}"
        if [[ -n "${CLANG_ROOT:-}" && -f "$CLANG_ROOT/bin/.ci-orig-x86_64-w64-mingw32-clang" ]]; then
            active_wrapper="$CLANG_ROOT/bin/.ci-orig-x86_64-w64-mingw32-clang"
        elif [[ -z "$active_wrapper" && -n "${CLANG_ROOT:-}" ]]; then
            active_wrapper="$CLANG_ROOT/bin/x86_64-w64-mingw32-clang"
        fi
        if [[ -n "$active_wrapper" && -f "$active_wrapper" ]] && ! grep -q 'CI_PGO_CLANG_FLAGS' "$active_wrapper" 2>/dev/null; then
            echo "ERROR: Active Clang wrapper lacks CI_PGO_CLANG_FLAGS hook after build.ninja refresh: $active_wrapper" >&2
            PGO_FAIL_REASON="ninja dry-run verification failed: CI_PGO_CLANG_FLAGS hook missing after refresh"
            return 1
        fi
        if [[ -n "${CLANG_ROOT:-}" ]]; then
            ld_wrapper="$CLANG_ROOT/bin/x86_64-w64-mingw32-ld"
        elif [[ -n "${CROSS_CLANG:-}" ]]; then
            ld_wrapper="$(dirname "$CROSS_CLANG")/x86_64-w64-mingw32-ld"
        fi
        if [[ -n "$ld_wrapper" && -f "$ld_wrapper" ]] && ! grep -q 'CI_PGO_LLD_FLAGS' "$ld_wrapper" 2>/dev/null; then
            echo "ERROR: Active LLD wrapper lacks CI_PGO_LLD_FLAGS hook after build.ninja refresh: $ld_wrapper" >&2
            PGO_FAIL_REASON="ninja dry-run verification failed: CI_PGO_LLD_FLAGS hook missing after refresh"
            return 1
        fi
        plan_rc=0
        plan_out="$(ninja -C "$BUILD_DIR" -n -v mpv 2>&1)" || plan_rc=$?
        if [[ "$plan_rc" -ne 0 ]]; then
            echo "ERROR: ninja -n -v mpv dry-run failed after build.ninja refresh:" >&2
            printf '%s\n' "$plan_out" >&2
            PGO_FAIL_REASON="ninja dry-run failed after build.ninja refresh (exit ${plan_rc})"
            return 1
        fi
        if [[ "$plan_out" == *"--regenerate-during-build"* || "$plan_out" == *"Re-running CMake"* ]]; then
            echo "ERROR: Ninja dry-run still requires CMake regeneration after build.ninja refresh:" >&2
            printf '%s\n' "$plan_out" >&2
            explain_out="$(ninja -C "$BUILD_DIR" -n -d explain build.ninja 2>&1 | head -n 40 || true)"
            printf '%s\n' "$explain_out" >&2
            PGO_FAIL_REASON="ninja dry-run verification failed: stale build.ninja still requires CMake regeneration"
            return 1
        fi
    fi
    plain_rc=0
    plain_out="$(ninja -C "$BUILD_DIR" -n mpv 2>&1)" || plain_rc=$?
    if [[ "$plain_rc" -ne 0 ]]; then
        echo "ERROR: ninja -n mpv (non-verbose companion) dry-run failed:" >&2
        printf '%s\n' "$plain_out" >&2
        echo "--- Ninja dry-run diagnostics: ninja -n -d explain mpv (first 80 lines) ---" >&2
        ninja -C "$BUILD_DIR" -n -d explain mpv 2>&1 | head -n 80 >&2 || true
        PGO_FAIL_REASON="ninja dry-run failed (ninja -n mpv exit ${plain_rc})"
        return 1
    fi
    if [[ -n "$plain_out" ]]; then
        plan_out="${plan_out}"$'\n'"${plain_out}"
    fi
    plan_file="$(mktemp "$BUILD_DIR/.pgo-plan.XXXXXX" 2>/dev/null || mktemp 2>/dev/null || true)"
    if [[ -z "$plan_file" || ! -f "$plan_file" ]]; then
        echo "ERROR: verify_pgo_ninja_plan could not create a temporary plan file" >&2
        PGO_FAIL_REASON="ninja dry-run verification failed: could not create plan file"
        return 1
    fi
    printf '%s\n' "$plan_out" > "$plan_file"
    verify_rc=0
    { PGO_PLAN_FILE="$plan_file" python3 - "${PGO_RESET_TARGETS[@]}" --required "${required_targets[@]}" <<'VERIFY_PGO_NINJA_PLAN'
import os
import re
import sys
from pathlib import Path

args = sys.argv[1:]
if "--required" in args:
    sep = args.index("--required")
    allowed = set(args[:sep])
    required = set(args[sep + 1:])
else:
    allowed = set(args)
    required = set()

plan_file = os.environ.get("PGO_PLAN_FILE", "")
if plan_file:
    plan_text = Path(plan_file).read_text(encoding="utf-8", errors="replace")
else:
    plan_text = sys.stdin.read()

stamp_pkgs = set(
    m.group(1)
    for m in re.finditer(r"packages/([A-Za-z0-9_.+-]+)-prefix/src/\1-stamp/", plan_text)
)
complete_pkgs = set(
    m.group(1)
    for m in re.finditer(r"CMakeFiles/([A-Za-z0-9_.+-]+)-complete\b", plan_text)
)
performing_pkgs = set(
    m.group(1)
    for m in re.finditer(r"Performing (?:patch|configure|build|install) step for '([A-Za-z0-9_.+-]+)'", plan_text)
)
completed_pkgs = set(
    m.group(1)
    for m in re.finditer(r"Completed '([A-Za-z0-9_.+-]+)'", plan_text)
)
scheduled = stamp_pkgs | complete_pkgs | performing_pkgs | completed_pkgs
step_matches = re.findall(r"(?m)^\[(\d+)/(\d+)\]\s+", plan_text)
step_count = max((int(m[1]) for m in step_matches), default=0)

def print_plan_excerpt() -> None:
    print("--- Ninja dry-run plan (first 80 lines) ---", file=sys.stderr)
    lines = plan_text.splitlines()[:80]
    if lines:
        for line in lines:
            print(line, file=sys.stderr)
    else:
        print("(empty plan output)", file=sys.stderr)

if "--regenerate-during-build" in plan_text or "Re-running CMake" in plan_text:
    print(
        "ERROR: Ninja dry-run plan still requires CMake regeneration "
        "(--regenerate-during-build / Re-running CMake); build.ninja is stale.",
        file=sys.stderr,
    )
    print_plan_excerpt()
    raise SystemExit(1)

if not scheduled:
    print("ERROR: Ninja dry-run scheduled zero PGO hot targets (unexpected no-op).", file=sys.stderr)
    print_plan_excerpt()
    raise SystemExit(1)

unexpected = sorted(scheduled - allowed)
if unexpected:
    print(
        f"ERROR: PGO Pass 1 Ninja plan unexpectedly includes non-hot targets: {unexpected} "
        f"(scheduled={sorted(scheduled)}, allowed={sorted(allowed)}, steps={step_count})",
        file=sys.stderr,
    )
    raise SystemExit(1)

missing = sorted(required - scheduled)
if missing:
    print(
        f"ERROR: PGO Pass 1 Ninja plan is missing required hot targets: {missing} "
        f"(scheduled={sorted(scheduled)}, required={sorted(required)}, steps={step_count})",
        file=sys.stderr,
    )
    print_plan_excerpt()
    raise SystemExit(1)

print(
    f"  [ci-pgo] Verified Ninja Pass 1 plan: {step_count} step(s), "
    f"packages={','.join(sorted(scheduled))}"
)
VERIFY_PGO_NINJA_PLAN
    } || verify_rc=$?
    rm -f "$plan_file"
    if [[ "$verify_rc" -ne 0 ]]; then
        echo "--- Ninja dry-run diagnostics: ninja -n -d explain mpv (first 80 lines) ---" >&2
        ninja -C "$BUILD_DIR" -n -d explain mpv 2>&1 | head -n 80 >&2 || true
        echo "--- Ninja dry-run diagnostics: mpv stamps / *-complete flags ---" >&2
        ls -la "$BUILD_DIR/packages/mpv-prefix/src/mpv-stamp" "$BUILD_DIR"/packages/CMakeFiles/*complete 2>&1 | head -n 60 >&2 || true
        if [[ -z "${PGO_FAIL_REASON:-}" ]]; then
            PGO_FAIL_REASON="ninja dry-run verification failed"
        fi
        return 1
    fi
    return 0
}

extract_pgo_error_tail() {
    printf '%s\n' "$1" | python3 "$SCRIPT_DIR/build_diagnostics.py" pgo-tail "${2:-}" || true
}

reapply_pgo_hot_target_patch() {
    local pkg="$1"
    local patch_stamp="packages/${pkg}-prefix/src/${pkg}-stamp/${pkg}-patch"
    local query_out="" query_rc=0 patch_cmd="" cmd_rc=0 cmd_lines=0 other_pkgs=""
    local patch_log="" patch_rc=0 pgo_dump_out=""
    if [[ -z "${BUILD_DIR:-}" || ! -f "$BUILD_DIR/build.ninja" ]]; then
        echo "ERROR: reapply_pgo_hot_target_patch requires a configured $BUILD_DIR/build.ninja" >&2
        PGO_FAIL_REASON="${pkg}-patch failed before Pass 1 build: missing build.ninja"
        return 2
    fi
    query_out="$(ninja -C "$BUILD_DIR" -t query "$patch_stamp" 2>&1)" || query_rc=$?
    if [[ "$query_rc" -ne 0 ]]; then
        echo "ERROR: Required Ninja patch target not found for '${pkg}': ${patch_stamp}" >&2
        printf '%s\n' "$query_out" >&2
        PGO_FAIL_REASON="${pkg}-patch failed before Pass 1 build: target missing in build.ninja"
        return 1
    fi
    patch_cmd="$(ninja -C "$BUILD_DIR" -t commands -s "$patch_stamp" 2>&1)" || cmd_rc=$?
    if [[ "$cmd_rc" -ne 0 || -z "$patch_cmd" ]]; then
        echo "ERROR: Failed to resolve isolated Ninja command for '${patch_stamp}' (exit ${cmd_rc}):" >&2
        printf '%s\n' "$patch_cmd" >&2
        PGO_FAIL_REASON="${pkg}-patch failed before Pass 1 build: could not resolve patch command"
        return 1
    fi
    if [[ "$patch_cmd" == *"--regenerate-during-build"* || "$patch_cmd" == *"Re-running CMake"* ]]; then
        echo "ERROR: '${patch_stamp}' command unexpectedly triggers CMake regeneration:" >&2
        printf '%s\n' "$patch_cmd" >&2
        PGO_FAIL_REASON="${pkg}-patch failed before Pass 1 build: stale build.ninja requires CMake regeneration"
        return 1
    fi
    cmd_lines="$(printf '%s\n' "$patch_cmd" | awk 'NF { c++ } END { print c + 0 }')"
    if [[ "$cmd_lines" -ne 1 ]]; then
        echo "ERROR: Expected exactly 1 isolated command for '${patch_stamp}', got ${cmd_lines}:" >&2
        printf '%s\n' "$patch_cmd" >&2
        PGO_FAIL_REASON="${pkg}-patch failed before Pass 1 build: unexpected multi-step command (${cmd_lines} lines)"
        return 1
    fi
    other_pkgs="$(python3 - "$pkg" "$patch_cmd" <<'CHK_PATCH_CMD'
import re, sys
pkg, cmd = sys.argv[1], sys.argv[2]
found = set(re.findall(r"packages/([A-Za-z0-9_.+-]+)-prefix/src/\1-stamp/", cmd))
found |= set(re.findall(r"CMakeFiles/([A-Za-z0-9_.+-]+)-complete\b", cmd))
extra = sorted(p for p in found if p != pkg)
if extra:
    print(",".join(extra))
CHK_PATCH_CMD
)"
    if [[ -n "$other_pkgs" ]]; then
        echo "ERROR: '${patch_stamp}' command unexpectedly references other packages: ${other_pkgs}" >&2
        printf '%s\n' "$patch_cmd" >&2
        PGO_FAIL_REASON="${pkg}-patch failed before Pass 1 build: unexpected packages (${other_pkgs})"
        return 1
    fi
    patch_log="$(mktemp "$BUILD_DIR/.pgo-patch-${pkg}.XXXXXX" 2>/dev/null || mktemp 2>/dev/null || true)"
    echo "  [ci-pgo] Pre-applying '${pkg}' patch step before Pass 1 build..."
    if [[ -n "$patch_log" ]]; then
        (cd "$BUILD_DIR" && CCACHE_DISABLE=1 sh -c "$patch_cmd") >"$patch_log" 2>&1 || patch_rc=$?
        if [[ -s "$patch_log" ]]; then
            cat "$patch_log"
        fi
    else
        (cd "$BUILD_DIR" && CCACHE_DISABLE=1 sh -c "$patch_cmd") || patch_rc=$?
    fi
    if [[ "$patch_rc" -ne 0 ]]; then
        pgo_dump_out="$(dump_failed_logs "$BUILD_DIR" "$patch_log" "$patch_log" 2>&1 || true)"
        if [[ -n "$pgo_dump_out" ]]; then
            printf '%s\n' "$pgo_dump_out"
        fi
        PGO_FAIL_REASON="${pkg}-patch failed before Pass 1 build"
        PGO_FAIL_ERROR_TAIL="$(extract_pgo_error_tail "$pgo_dump_out" "$patch_log")"
        [[ -n "$patch_log" ]] && rm -f "$patch_log"
        return 1
    fi
    [[ -n "$patch_log" ]] && rm -f "$patch_log"
    if [[ ! -f "$BUILD_DIR/$patch_stamp" ]]; then
        echo "ERROR: '${pkg}' patch command succeeded without creating stamp: $BUILD_DIR/$patch_stamp" >&2
        PGO_FAIL_REASON="${pkg}-patch failed before Pass 1 build: missing patch stamp after execution"
        return 1
    fi
    return 0
}

verify_pgo_ffmpeg_patch() {
    local ffmpeg_src="" cand="" cfg_impl=""
    for cand in "${SRC_DIR:-}/ffmpeg" "${BUILD_DIR:-}/packages/ffmpeg-prefix/src/ffmpeg"; do
        if [[ -n "$cand" && -f "$cand/configure" ]]; then
            ffmpeg_src="$cand"
            break
        fi
    done
    cfg_impl="${BUILD_DIR:-}/packages/ffmpeg-prefix/src/ffmpeg-stamp/ffmpeg-configure--impl.cmake"
    if [[ -f "$cfg_impl" ]] && grep -Fq -- '--enable-libvvdec' "$cfg_impl"; then
        if [[ -z "$ffmpeg_src" ]] || ! grep -Fq -- 'libvvdec' "$ffmpeg_src/configure"; then
            echo "ERROR: ffmpeg-configure requires --enable-libvvdec, but 'libvvdec' is missing from ${ffmpeg_src:-<missing>}/configure after ffmpeg-patch." >&2
            PGO_FAIL_REASON="ffmpeg-patch verification failed: --enable-libvvdec missing from configure"
            return 1
        fi
        echo "  [ci-pgo] Verified ffmpeg configure contains libvvdec support"
    fi
    return 0
}

patch_mpv_com_no_profile() {
    local meson_build="$1"
    python3 - "$meson_build" <<'PATCH_MPV_COM_PGO'
import re
import sys
from pathlib import Path

path = Path(sys.argv[1])
if not path.is_file():
    raise SystemExit(f"ERROR: mpv meson.build not found: {path}")

text = path.read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n")

def find_matching_paren(src: str, open_idx: int) -> int:
    depth = 0
    in_s = False
    in_d = False
    i = open_idx
    while i < len(src):
        ch = src[i]
        if in_d:
            if ch == "\\":
                i += 2
                continue
            if ch == '"':
                in_d = False
        elif in_s:
            if ch == "'":
                in_s = False
        elif ch == '"':
            in_d = True
        elif ch == "'":
            in_s = True
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return -1

suffix_m = re.search(r"name_suffix\s*:\s*['\"]com['\"]", text)
if not suffix_m:
    raise SystemExit(f"ERROR: mpv.com target (name_suffix 'com') not found in {path}")
exec_start = text.rfind("executable(", 0, suffix_m.start())
if exec_start < 0:
    raise SystemExit(f"ERROR: mpv.com executable() block not found in {path}")
block_end = find_matching_paren(text, exec_start + len("executable"))
if block_end < 0:
    raise SystemExit(f"ERROR: Unterminated mpv.com executable() block in {path}")

block = text[exec_start : block_end + 1]
if "-fno-profile-generate" in block:
    sys.exit(0)

cargs_m = re.search(r"c_args\s*:\s*\[([^\]]*)\]", block, flags=re.S)
if cargs_m:
    inner = cargs_m.group(1)
    stripped = inner.rstrip()
    trail = inner[len(stripped):]
    sep = "" if not stripped else (", " if not stripped.endswith(",") else " ")
    new_inner = stripped + f"{sep}'-fno-profile-generate'" + trail
    new_block = block[: cargs_m.start(1)] + new_inner + block[cargs_m.end(1) :]
else:
    new_block = block[: suffix_m.start() - exec_start] + "c_args: ['-fno-profile-generate'], " + block[suffix_m.start() - exec_start :]

path.write_text(text[:exec_start] + new_block + text[block_end + 1 :], encoding="utf-8", newline="\n")
print(f"  [ci-pgo] Injected -fno-profile-generate into mpv.com c_args in {path}")
PATCH_MPV_COM_PGO
}

ensure_pgo_profile_runtime_and_preflight() {
    local profdata_bin res_dir rt_dir rt_lib crt_src crt_build built_rt llvm_pin pf_dir pf_link_ok wine_bin wine_pf pf_raw
    profdata_bin="$CLANG_ROOT/bin/llvm-profdata"
    [[ -x "$profdata_bin" ]] || profdata_bin="$(command -v llvm-profdata || true)"
    if [[ -z "$profdata_bin" || ! -x "$profdata_bin" ]]; then
        echo "ERROR: PGO requires llvm-profdata, which was not found." >&2
        return 1
    fi
    wine_bin="$(command -v wine64 || command -v wine || true)"
    if [[ -z "$wine_bin" ]]; then
        echo "ERROR: PGO requires wine64/wine for synthetic training." >&2
        return 1
    fi

    res_dir="$(CCACHE_DISABLE=1 "$CLANG_ROOT/bin/clang" --print-resource-dir 2>/dev/null || true)"
    rt_dir="${res_dir}/lib/windows"
    rt_lib="${rt_dir}/libclang_rt.profile-x86_64.a"
    PGO_PROFILE_RT_LIB="$(find "$CLANG_ROOT" "$WORK_DIR/pgo-rt" -type f -name 'libclang_rt.profile*.a' 2>/dev/null | head -n1 || true)"

    if [[ -z "$PGO_PROFILE_RT_LIB" ]]; then
        log "PGO: libclang_rt.profile-x86_64.a missing from prebuilt toolchain; building tiny compiler-rt profile runtime"
        crt_src="$SRC_DIR/llvm-pgo-rt"
        crt_build="$WORK_DIR/build-crt-profile-${GCC_ARCH}"
        rm -rf "$crt_src" "$crt_build"
        mkdir -p "$WORK_DIR/pgo-rt"
        llvm_pin=""
        if [[ -f "$TOOLCHAIN_DIR/llvm-commit.txt" ]]; then
            llvm_pin="$(tr -d '[:space:]' < "$TOOLCHAIN_DIR/llvm-commit.txt" | tr '[:upper:]' '[:lower:]')"
        fi
        if [[ "$llvm_pin" =~ ^[0-9a-f]{40}$ ]]; then
            git clone --depth 1 --filter=blob:none --sparse \
                https://github.com/llvm/llvm-project.git "$crt_src" || return 1
            git -C "$crt_src" fetch --depth 1 origin "$llvm_pin" || return 1
            git -C "$crt_src" checkout --detach "$llvm_pin" || return 1
        else
            git clone --depth 1 --branch "release/${CLANG_VER}.x" --filter=blob:none --sparse \
                https://github.com/llvm/llvm-project.git "$crt_src" || return 1
        fi
        git -C "$crt_src" sparse-checkout set cmake llvm/cmake compiler-rt || return 1

        if CCACHE_DISABLE=1 LTO=0 FULL_LTO_PROMOTE=0 cmake -S "$crt_src/compiler-rt" -B "$crt_build" -G Ninja \
            -DCMAKE_SYSTEM_NAME=Windows \
            -DCMAKE_C_COMPILER="$CROSS_CLANG" \
            -DCMAKE_CXX_COMPILER="${CROSS_CLANG}++" \
            -DCMAKE_AR="$CLANG_ROOT/bin/llvm-ar" \
            -DCMAKE_RANLIB="$CLANG_ROOT/bin/llvm-ranlib" \
            -DCMAKE_FIND_ROOT_PATH="$MINGW_PREFIX" \
            -DCMAKE_C_COMPILER_TARGET="x86_64-w64-mingw32" \
            -DCMAKE_ASM_COMPILER_TARGET="x86_64-w64-mingw32" \
            -DCMAKE_C_COMPILER_WORKS=1 \
            -DCMAKE_CXX_COMPILER_WORKS=1 \
            -DCMAKE_TRY_COMPILE_TARGET_TYPE=STATIC_LIBRARY \
            -DCOMPILER_RT_DEFAULT_TARGET_ONLY=ON \
            -DCOMPILER_RT_USE_BUILTINS_LIBRARY=ON \
            -DCOMPILER_RT_BUILD_BUILTINS=OFF \
            -DCOMPILER_RT_BUILD_SANITIZERS=OFF \
            -DCOMPILER_RT_BUILD_XRAY=OFF \
            -DCOMPILER_RT_BUILD_LIBFUZZER=OFF \
            -DCOMPILER_RT_BUILD_MEMPROF=OFF \
            -DCOMPILER_RT_BUILD_ORC=OFF \
            -DCOMPILER_RT_BUILD_CTX_PROFILE=OFF \
            -DCOMPILER_RT_BUILD_PROFILE=ON \
            && CCACHE_DISABLE=1 LTO=0 FULL_LTO_PROMOTE=0 ninja -C "$crt_build" -j "$SUB_MAKEJOBS" profile; then
            built_rt="$(find "$crt_build" -type f -name 'libclang_rt.profile*.a' | head -n1 || true)"
            if [[ -n "$built_rt" ]]; then
                cp -f "$built_rt" "$WORK_DIR/pgo-rt/libclang_rt.profile-x86_64.a"
                PGO_PROFILE_RT_LIB="$WORK_DIR/pgo-rt/libclang_rt.profile-x86_64.a"
                if [[ -n "$res_dir" && -w "$res_dir" ]]; then
                    mkdir -p "$rt_dir"
                    cp -f "$built_rt" "$rt_lib" || true
                    if [[ -d "${res_dir}/lib/x86_64-pc-windows-gnu" ]]; then
                        cp -f "$built_rt" "${res_dir}/lib/x86_64-pc-windows-gnu/libclang_rt.profile.a" || true
                    fi
                fi
                log "PGO: Built profile runtime archive: $PGO_PROFILE_RT_LIB"
            fi
        fi
        rm -rf "$crt_src" "$crt_build"
    fi

    if [[ -z "$PGO_PROFILE_RT_LIB" || ! -f "$PGO_PROFILE_RT_LIB" ]]; then
        echo "ERROR: libclang_rt.profile archive missing after compiler-rt build." >&2
        return 1
    fi

    pf_dir="$WORK_DIR/pgo-preflight-${GCC_ARCH}"
    rm -rf "$pf_dir"
    mkdir -p "$pf_dir"
    cat > "$pf_dir/t.c" <<'PGOTEST'
#include <stdio.h>
int main(void) { volatile int s = 0; for (int i = 0; i < 100; ++i) s += i; return s == 4950 ? 0 : 1; }
PGOTEST
    pf_link_ok=0
    if FULL_LTO_PROMOTE=0 CCACHE_DISABLE=1 CI_PGO_CLANG_FLAGS="-fprofile-generate" "$CROSS_CLANG" -O2 -mguard=cf -ffp-contract=on -c "$pf_dir/t.c" -o "$pf_dir/t.o" \
        && FULL_LTO_PROMOTE=0 CCACHE_DISABLE=1 CI_PGO_CLANG_FLAGS="-fprofile-generate" CI_PGO_LLD_FLAGS="$PGO_PROFILE_RT_LIB" "$CROSS_CLANG" "$pf_dir/t.o" -Wl,--guard-cf -o "$pf_dir/t.exe"; then
        pf_link_ok=1
    fi
    if [[ "$pf_link_ok" -ne 1 ]]; then
        echo "ERROR: PGO preflight compile/link failed with $PGO_PROFILE_RT_LIB" >&2
        rm -rf "$pf_dir"
        return 1
    fi

    local gen_probe conf_probe nostdlib_probe full_lto_probe
    gen_probe="$(FULL_LTO_PROMOTE=0 CCACHE_DISABLE=1 CI_PGO_CLANG_FLAGS="-fprofile-generate" "$CROSS_CLANG" -### -c "$pf_dir/t.c" 2>&1 || true)"
    if [[ "$gen_probe" != *"-fprofile-instrument="* ]]; then
        echo "ERROR: PGO preflight Clang wrapper did not enable instrumentation when CI_PGO_CLANG_FLAGS=-fprofile-generate." >&2
        rm -rf "$pf_dir"
        return 1
    fi
    conf_probe="$(FULL_LTO_PROMOTE=0 CONF=1 CCACHE_DISABLE=1 CI_PGO_CLANG_FLAGS="-fprofile-generate" "$CROSS_CLANG" -### -c "$pf_dir/t.c" 2>&1 || true)"
    if [[ "$conf_probe" == *"-fprofile-instrument="* || "$conf_probe" == *"-fprofile-generate"* ]]; then
        echo "ERROR: PGO preflight CONF=1 probe unexpectedly retained -fprofile-generate instrumentation." >&2
        rm -rf "$pf_dir"
        return 1
    fi
    nostdlib_probe="$(FULL_LTO_PROMOTE=0 CCACHE_DISABLE=1 CI_PGO_CLANG_FLAGS="-fprofile-generate" "$CROSS_CLANG" -### -nostartfiles -nodefaultlibs -c "$pf_dir/t.c" 2>&1 || true)"
    if [[ "$nostdlib_probe" == *"-fprofile-instrument="* || "$nostdlib_probe" == *"-fprofile-generate"* ]]; then
        echo "ERROR: PGO preflight -nostartfiles -nodefaultlibs probe failed to suppress instrumentation for mpv.com." >&2
        rm -rf "$pf_dir"
        return 1
    fi
    if [[ "${FULL_LTO_WRAPPERS_ACTIVE:-0}" -eq 1 ]]; then
        full_lto_probe="$(FULL_LTO_PROMOTE=1 CCACHE_DISABLE=1 CI_PGO_CLANG_FLAGS="-fprofile-generate" "$CROSS_CLANG" -### -c "$pf_dir/t.c" 2>&1 || true)"
        if [[ "$full_lto_probe" != *"-fprofile-instrument="* ]]; then
            echo "ERROR: PGO preflight FULL_LTO_PROMOTE=1 probe did not enable instrumentation; Full LTO hot packages (vmaf/libplacebo) would miss Pass 1 profiling." >&2
            rm -rf "$pf_dir"
            PGO_FAIL_REASON="preflight failed: FULL_LTO_PROMOTE=1 probe lacked -fprofile-instrument="
            return 1
        fi
    fi

    # Verify CONF=1 configure probes can link against already-instrumented static archives
    # (exact scenario of ffmpeg/configure -> libplacebo.a / libvmaf.a / libx265.a and mpv -> libav*).
    cat > "$pf_dir/inst_lib.c" <<'PGOLIB'
int pgo_inst_lib_fn(int x) { return x > 0 ? x * 3 + 1 : 0; }
PGOLIB
    cat > "$pf_dir/conf_caller.c" <<'PGOCALLER'
extern int pgo_inst_lib_fn(int);
int main(void) { return pgo_inst_lib_fn(1) == 4 ? 0 : 1; }
PGOCALLER
    local inst_lto_promote=0
    if [[ "${FULL_LTO_WRAPPERS_ACTIVE:-0}" -eq 1 ]]; then
        inst_lto_promote=1
    fi
    local ar_bin="$CLANG_ROOT/bin/llvm-ar"
    [[ -x "$ar_bin" ]] || ar_bin="$CLANG_ROOT/bin/x86_64-w64-mingw32-ar"
    if ! FULL_LTO_PROMOTE="$inst_lto_promote" CCACHE_DISABLE=1 CI_PGO_CLANG_FLAGS="-fprofile-generate" \
            "$CROSS_CLANG" -O2 -mguard=cf -c "$pf_dir/inst_lib.c" -o "$pf_dir/inst_lib.o" \
        || ! "$ar_bin" rcs "$pf_dir/libinst_pf.a" "$pf_dir/inst_lib.o" \
        || ! FULL_LTO_PROMOTE=0 CONF=1 CCACHE_DISABLE=1 CI_PGO_CLANG_FLAGS="-fprofile-generate" CI_PGO_LLD_FLAGS="$PGO_PROFILE_RT_LIB" \
            "$CROSS_CLANG" "$pf_dir/conf_caller.c" "$pf_dir/libinst_pf.a" -o "$pf_dir/conf_caller.exe"; then
        echo "ERROR: PGO preflight CONF=1 link against instrumented static archive failed." >&2
        rm -rf "$pf_dir"
        PGO_FAIL_REASON="preflight failed: CONF=1 link against instrumented static archive failed"
        return 1
    fi
    if ! CONF=1 CI_PGO_LLD_FLAGS="$PGO_PROFILE_RT_LIB" "$CLANG_ROOT/bin/x86_64-w64-mingw32-ld" --version >/dev/null 2>&1 \
        || ! CONF=1 CI_PGO_LLD_FLAGS="$PGO_PROFILE_RT_LIB" "$CLANG_ROOT/bin/x86_64-w64-mingw32-ld" -v >/dev/null 2>&1; then
        echo "ERROR: PGO preflight ld --version/-v failed with CI_PGO_LLD_FLAGS active." >&2
        rm -rf "$pf_dir"
        PGO_FAIL_REASON="preflight failed: ld --version/-v broke under CI_PGO_LLD_FLAGS"
        return 1
    fi

    # Verify CRT-free -nostartfiles -nodefaultlibs link under PDB=1 (exact mpv.com scenario):
    # PDB=1 enables --pdb= (BuildIDHash::PDB), causing lld/COFF to resolve __buildid and pull
    # InstrProfilingPlatformWindows.c.obj / InstrProfilingWriter.c.obj from libclang_rt.profile
    # unless the compiler wrapper unsets CI_PGO_LLD_FLAGS for -nostartfiles/-nodefaultlibs/-nostdlib.
    cat > "$pf_dir/nostdlib_com.c" <<'PGOCOM'
int mainCRTStartup(void) { return 0; }
PGOCOM
    local mpv_com_cc="$CLANG_ROOT/bin/x86_64-w64-mingw32-gcc"
    [[ -x "$mpv_com_cc" ]] || mpv_com_cc="$CROSS_CLANG"
    if ! FULL_LTO_PROMOTE=0 CCACHE_DISABLE=1 CI_PGO_CLANG_FLAGS="-fprofile-generate" \
            "$mpv_com_cc" -Os -mguard=cf -fno-asynchronous-unwind-tables -fno-stack-protector -fno-profile-generate -c "$pf_dir/nostdlib_com.c" -o "$pf_dir/nostdlib_com.o" \
        || ! FULL_LTO_PROMOTE=0 PDB=1 CCACHE_DISABLE=1 CI_PGO_CLANG_FLAGS="-fprofile-generate" CI_PGO_LLD_FLAGS="$PGO_PROFILE_RT_LIB" \
            "$mpv_com_cc" "$pf_dir/nostdlib_com.o" -municode -nostartfiles -nodefaultlibs -Wl,-u,_load_config_used -Wl,--start-group -lmingwex -lkernel32 -Wl,--end-group -Wl,--subsystem,console -Wl,-e,mainCRTStartup -o "$pf_dir/nostdlib_com.com"; then
        echo "ERROR: PGO preflight -nostartfiles -nodefaultlibs PDB=1 link (mpv.com scenario) failed." >&2
        rm -rf "$pf_dir"
        PGO_FAIL_REASON="preflight failed: -nostartfiles -nodefaultlibs PDB=1 link failed"
        return 1
    fi

    wine_pf="Z:$(echo "$pf_dir" | sed 's|/|\\|g')\\pf-%p.profraw"
    WINEARCH=win64 WINEPREFIX="$pf_dir/wp" WINEDEBUG=-all WINEDLLOVERRIDES="mscoree,mshtml=;winemenubuilder.exe=d" \
        DISPLAY="" SDL_VIDEODRIVER=dummy SDL_AUDIODRIVER=dummy LLVM_PROFILE_FILE="$wine_pf" \
        timeout 30 "$wine_bin" "$pf_dir/t.exe" </dev/null >/dev/null 2>&1 || true
    if command -v wineserver >/dev/null 2>&1; then
        WINEARCH=win64 WINEPREFIX="$pf_dir/wp" wineserver -k >/dev/null 2>&1 || true
    fi
    pf_raw="$(find "$pf_dir" -maxdepth 1 -type f -name 'pf-*.profraw' -size +0c | head -n1 || true)"
    if [[ -z "$pf_raw" ]] || ! "$profdata_bin" merge -sparse "$pf_raw" -o "$pf_dir/pf.profdata"; then
        echo "ERROR: PGO preflight Wine64 .profraw capture/merge failed" >&2
        rm -rf "$pf_dir"
        return 1
    fi
    rm -rf "$pf_dir"
    LLVM_PROFDATA_BIN="$profdata_bin"
    log "PGO preflight PASSED (libclang_rt.profile + CFG + Wine64 + llvm-profdata verified)"
    return 0
}

run_pgo_pass1_export() {
    local pgo_dir pgo_inst_bin pgo_prof_out pgo_arch_json pgo_stamp mpv_meson
    local pgo_ninja_log pgo_ninja_line cand_bin active_clang_wrapper failed_target="" pgo_dump_out=""
    local -a failed_steps
    local clang_full_ver llvm_commit_meta built_utc desc_rc=0 pgo_train_args=()

    if [[ "$LICENSE" != "gpl" ]]; then
        echo "ERROR: Refusing PGO emission in non-gpl license mode ($LICENSE)." >&2
        PGO_FAIL_REASON="refusing PGO emission in non-gpl license mode (${LICENSE})"
        return 2
    fi
    if [[ "$GCC_ARCH" == "x86-64-v3" ]] && ! grep -qw avx2 /proc/cpuinfo 2>/dev/null; then
        echo "ERROR: Host /proc/cpuinfo lacks AVX2 flag required to run x86-64-v3 PGO training in Wine64." >&2
        PGO_FAIL_REASON="preflight failed: host lacks AVX2 for x86-64-v3 PGO training"
        return 1
    fi

    active_clang_wrapper="$CROSS_CLANG"
    if [[ -f "$CLANG_ROOT/bin/.ci-orig-x86_64-w64-mingw32-clang" ]]; then
        active_clang_wrapper="$CLANG_ROOT/bin/.ci-orig-x86_64-w64-mingw32-clang"
    fi
    if ! grep -q 'CI_PGO_CLANG_FLAGS' "$active_clang_wrapper" 2>/dev/null; then
        echo "ERROR: Active Clang wrapper lacks CI_PGO_CLANG_FLAGS hook: $active_clang_wrapper" >&2
        PGO_FAIL_REASON="preflight failed: active Clang wrapper lacks CI_PGO_CLANG_FLAGS hook"
        return 1
    fi
    if ! grep -q 'CI_PGO_LLD_FLAGS' "$CLANG_ROOT/bin/x86_64-w64-mingw32-ld" 2>/dev/null; then
        echo "ERROR: Active LLD wrapper lacks CI_PGO_LLD_FLAGS hook: $CLANG_ROOT/bin/x86_64-w64-mingw32-ld" >&2
        PGO_FAIL_REASON="preflight failed: active LLD wrapper lacks CI_PGO_LLD_FLAGS hook"
        return 1
    fi

    PGO_OUT_DIR="${PGO_OUT_DIR:-$OUT_DIR/pgo}"
    mkdir -p "$PGO_OUT_DIR"
    pgo_dir="$WORK_DIR/pgo-${GCC_ARCH}"
    pgo_inst_bin="$pgo_dir/inst-bin"
    pgo_prof_out="$PGO_OUT_DIR/pgo-clang${CLANG_VER}-${GCC_ARCH}.profdata"
    pgo_arch_json="$PGO_OUT_DIR/pgo-arch-${GCC_ARCH}.json"
    rm -rf "$pgo_dir"
    mkdir -p "$pgo_dir" "$THINLTO_CACHE_DIR"

    ensure_pgo_profile_runtime_and_preflight || { if [[ -z "${PGO_FAIL_REASON:-}" ]]; then PGO_FAIL_REASON="preflight failed"; fi; return 1; }

    reset_hot_targets_for_pgo || { if [[ -z "${PGO_FAIL_REASON:-}" ]]; then PGO_FAIL_REASON="stamp reset failed"; fi; return 1; }
    verify_pgo_ninja_plan || { if [[ -z "${PGO_FAIL_REASON:-}" ]]; then PGO_FAIL_REASON="ninja dry-run verification failed"; fi; return 1; }

    reapply_pgo_hot_target_patch ffmpeg || { if [[ -z "${PGO_FAIL_REASON:-}" ]]; then PGO_FAIL_REASON="ffmpeg-patch failed before Pass 1 build"; fi; return 1; }
    verify_pgo_ffmpeg_patch || { if [[ -z "${PGO_FAIL_REASON:-}" ]]; then PGO_FAIL_REASON="ffmpeg-patch verification failed: --enable-libvvdec missing from configure"; fi; return 1; }
    reapply_pgo_hot_target_patch mpv || { if [[ -z "${PGO_FAIL_REASON:-}" ]]; then PGO_FAIL_REASON="mpv-patch failed before Pass 1 build"; fi; return 1; }

    mpv_meson=""
    for cand_meson in "$SRC_DIR/mpv/meson.build" "$BUILD_DIR/packages/mpv-prefix/src/mpv/meson.build"; do
        if [[ -f "$cand_meson" ]]; then
            mpv_meson="$cand_meson"
            break
        fi
    done
    if [[ -z "$mpv_meson" ]]; then
        echo "ERROR: Could not locate mpv meson.build to protect -nodefaultlibs mpv.com during PGO Pass 1." >&2
        PGO_FAIL_REASON="mpv.com patch failed: mpv meson.build not found"
        return 1
    fi
    patch_mpv_com_no_profile "$mpv_meson" || { if [[ -z "${PGO_FAIL_REASON:-}" ]]; then PGO_FAIL_REASON="mpv.com patch failed"; fi; return 1; }
    if ! grep -Fq -- '-fno-profile-generate' "$mpv_meson"; then
        echo "ERROR: mpv meson.build is missing -fno-profile-generate after patch_mpv_com_no_profile: $mpv_meson" >&2
        PGO_FAIL_REASON="mpv.com patch verification failed: -fno-profile-generate missing from meson.build"
        return 1
    fi

    pgo_ninja_log="$WORK_DIR/ninja-${GCC_ARCH}-pgo-gen.log"
    rm -f "$pgo_ninja_log"
    pgo_stamp="$BUILD_DIR/.pgo-start-stamp"
    touch "$pgo_stamp"
    log "Building PGO Pass 1 instrumented hot targets via env injection (${PGO_RESET_TARGETS[*]}) with CCACHE_DISABLE=1"
    start_ci_heartbeat "$BUILD_DIR" "$HEARTBEAT_INTERVAL" "ci:pgo:${GCC_ARCH}"
    start_build_metrics pgo-gen
    pgo_ninja_line=$((LINENO + 1))
    if ! CI_PGO_CLANG_FLAGS="-fprofile-generate" \
        CI_PGO_LLD_FLAGS="$PGO_PROFILE_RT_LIB" \
        CCACHE_DISABLE=1 \
        ninja -C "$BUILD_DIR" -j "$TOP_NINJA_JOBS" mpv 2>&1 | tee "$pgo_ninja_log"; then
        failed_steps=("${PIPESTATUS[@]}")
        PGO_FAIL_LINE="$pgo_ninja_line"
        finish_build_metrics pgo-gen
        stop_ci_heartbeat
        pgo_dump_out="$(dump_failed_logs "$BUILD_DIR" "$pgo_ninja_log" "$pgo_stamp" 2>&1 || true)"
        if [[ -n "$pgo_dump_out" ]]; then
            printf '%s\n' "$pgo_dump_out"
        fi
        failed_target="$(awk '/^FAILED:/ { print $2; exit }' "$pgo_ninja_log" 2>/dev/null || true)"
        if [[ -n "$failed_target" ]]; then
            PGO_FAIL_REASON="Pass 1 instrumented build failed at ${failed_target} (see ninja-${GCC_ARCH}-pgo-gen.log)"
        else
            PGO_FAIL_REASON="Pass 1 instrumented build failed (see ninja-${GCC_ARCH}-pgo-gen.log)"
        fi
        PGO_FAIL_ERROR_TAIL="$(extract_pgo_error_tail "$pgo_dump_out" "$pgo_ninja_log")"
        if (( failed_steps[0] != 0 )); then return "${failed_steps[0]}"; fi
        return "${failed_steps[1]}"
    fi
    finish_build_metrics pgo-gen
    stop_ci_heartbeat

    rm -rf "$pgo_inst_bin"
    mkdir -p "$pgo_inst_bin"
    for exe in ffmpeg.exe ffprobe.exe; do
        cand_bin=""
        for d in "$MINGW_PREFIX/bin" "$BUILD_DIR/packages/ffmpeg-prefix/src/ffmpeg-build"; do
            if [[ -f "$d/$exe" && "$d/$exe" -nt "$pgo_stamp" ]]; then
                cand_bin="$d/$exe"
                break
            fi
        done
        if [[ -z "$cand_bin" ]]; then
            echo "ERROR: Missing freshly built Pass-1 instrumented $exe" >&2
            PGO_FAIL_REASON="missing instrumented executable: ${exe}"
            return 1
        fi
        cp -f "$cand_bin" "$pgo_inst_bin/$exe"
    done
    cand_bin=""
    for d in "$BUILD_DIR"/mpv-x86_64* "$BUILD_DIR/packages/mpv-prefix/src/mpv-build"; do
        [[ -d "$d" ]] || continue
        if [[ -f "$d/mpv.exe" && "$d/mpv.exe" -nt "$pgo_stamp" ]]; then
            cand_bin="$d/mpv.exe"
            break
        fi
    done
    if [[ -z "$cand_bin" ]]; then
        echo "ERROR: Missing freshly built Pass-1 instrumented mpv.exe" >&2
        PGO_FAIL_REASON="missing instrumented executable: mpv.exe"
        return 1
    fi
    cp -f "$cand_bin" "$pgo_inst_bin/mpv.exe"

    pgo_train_args=(
        --bin-dir "$pgo_inst_bin"
        --raw-dir "$pgo_dir/raw"
        --llvm-profdata "$LLVM_PROFDATA_BIN"
        --out-profdata "$pgo_prof_out"
        --cpus "$AUTO_EFF_CPUS"
    )
    if [[ "$PGO_STEP_TIMEOUT" -gt 0 ]]; then
        pgo_train_args+=(--step-timeout "$PGO_STEP_TIMEOUT")
    fi
    if [[ "$ENABLE_VMAF" -eq 0 ]]; then
        pgo_train_args+=(--no-vmaf)
    fi
    if [[ "$GCC_ARCH" == "x86-64-v3" ]]; then
        pgo_train_args+=(--require-avx2)
    fi
    log "Running synthetic Wine64 PGO training suite -> $pgo_prof_out"
    if ! python3 "$REPO_ROOT/scripts/pgo_train.py" "${pgo_train_args[@]}"; then
        rm -rf "$pgo_inst_bin" "$pgo_dir/raw"
        PGO_FAIL_REASON="pgo_train.py failed"
        return 1
    fi
    rm -rf "$pgo_inst_bin" "$pgo_dir/raw"

    clang_full_ver=""
    if [[ -f "$TOOLCHAIN_DIR/clang-full-version.txt" ]]; then
        clang_full_ver="$(tr -d '[:space:]' < "$TOOLCHAIN_DIR/clang-full-version.txt")"
    else
        clang_full_ver="$(CCACHE_DISABLE=1 "$HOST_CLANG" --version | sed -n 's/.*clang version \([0-9][0-9.]*\).*/\1/p' | head -n1)"
    fi
    llvm_commit_meta=""
    if [[ -f "$TOOLCHAIN_DIR/llvm-commit.txt" ]]; then
        llvm_commit_meta="$(tr -d '[:space:]' < "$TOOLCHAIN_DIR/llvm-commit.txt" | tr '[:upper:]' '[:lower:]')"
    else
        llvm_commit_meta="$(CCACHE_DISABLE=1 "$HOST_CLANG" --version | sed -n 's/.*llvm-project\.git \([0-9a-fA-F]\{40\}\).*/\1/p' | head -n1 | tr '[:upper:]' '[:lower:]')"
    fi
    built_utc="$(date -u +%Y-%m-%dT%H:%M:%SZ)"

    python3 - "$pgo_prof_out" "$pgo_arch_json" "$GCC_ARCH" "$CLANG_VER" "$clang_full_ver" \
        "$llvm_commit_meta" "$TOOLCHAIN_DIGEST" "$RECIPE_COMMIT" "$built_utc" "$FULL_LTO_TIER" \
        "$SRC_DIR" "$BUILD_DIR" "$REVISIONS_JSON" <<'WRITE_PGO_DESC'
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

(
    prof_path_str,
    desc_path_str,
    arch,
    clang_ver,
    clang_full_ver,
    llvm_commit,
    toolchain_digest,
    recipe_commit,
    built_utc,
    full_lto_tier,
    src_dir_str,
    build_dir_str,
    revisions_path,
) = sys.argv[1:]

prof_path = Path(prof_path_str)
src_dir = Path(src_dir_str)
build_dir = Path(build_dir_str)
snapshot = json.loads(Path(revisions_path).read_text(encoding="utf-8"))

def upstream_commit(pkg: str) -> str:
    base = snapshot["upstream_commits"][pkg]
    expected = snapshot["patched_heads"].get(pkg, base)
    for cand in (src_dir / pkg, build_dir / "packages" / f"{pkg}-prefix" / "src" / pkg):
        if (cand / ".git").exists():
            r = subprocess.run(["git", "-C", str(cand), "rev-parse", "HEAD"], capture_output=True, text=True)
            sha = r.stdout.strip().lower() if r.returncode == 0 else ""
            if re.fullmatch(r"[0-9a-f]{40}", sha):
                if sha != expected:
                    raise SystemExit(f"ERROR: PGO checkout {pkg} changed after Pass 0 ({expected} -> {sha})")
                return base
    raise SystemExit(f"ERROR: Could not resolve 40-char git HEAD for PGO target checkout {pkg}")

h = hashlib.sha256()
with prof_path.open("rb") as fh:
    for chunk in iter(lambda: fh.read(1024 * 1024), b""):
        h.update(chunk)

desc = {
    "arch": arch,
    "filename": prof_path.name,
    "sha256": h.hexdigest(),
    "size_bytes": prof_path.stat().st_size,
    "clang_version": clang_ver,
    "clang_full_version": clang_full_ver,
    "llvm_commit": llvm_commit,
    "toolchain_digest": toolchain_digest,
    "fp_contract_mode": "on",
    "cfg_enabled": True,
    "full_lto_tier": full_lto_tier,
    "license": "gplv3-synthetic-lavfi",
    "hot_targets": ["x265", "vmaf", "libplacebo", "ffmpeg", "mpv"],
    "built_utc": built_utc,
    "upstream_commits": {
        "mpv_winbuild_cmake": recipe_commit,
        "ffmpeg": upstream_commit("ffmpeg"),
        "mpv": upstream_commit("mpv"),
        "x265": upstream_commit("x265"),
        "vmaf": upstream_commit("vmaf"),
        "libplacebo": upstream_commit("libplacebo"),
    },
}
out_p = Path(desc_path_str)
out_p.parent.mkdir(parents=True, exist_ok=True)
out_p.write_text(json.dumps(desc, indent=2) + "\n", encoding="utf-8", newline="\n")
print(f"  [ci-pgo] Wrote descriptor: {out_p} (size={desc['size_bytes']} bytes, sha256={desc['sha256'][:12]}...)")
WRITE_PGO_DESC
    desc_rc=$?
    if [[ "$desc_rc" -ne 0 ]]; then
        PGO_FAIL_REASON="descriptor write failed (pgo-arch-${GCC_ARCH}.json generator exit ${desc_rc})"
        return 1
    fi
    if ! cp -f "$REVISIONS_JSON" "$PGO_OUT_DIR/revisions.json"; then
        PGO_FAIL_REASON="descriptor write failed (revisions.json copy)"
        return 1
    fi
    return 0
}

archive_stage_zip() {
    local stage_root="$1" folder_name="$2" out_zip="$3"
    rm -f "$out_zip"
    if command -v 7z >/dev/null 2>&1; then
        (cd "$stage_root" && 7z a -tzip -mx=7 -mmt=on -bd "$out_zip" "$folder_name" >/dev/null)
    else
        (cd "$stage_root" && zip -9 -r -q "$out_zip" "$folder_name")
    fi
}

main() {
set -Eeuo pipefail
CI_STAGE=arguments
local -a MIRROR_ARGS=()
local -a PIN_ARGS=()
CI_THINLTO_TRACE=""
CI_THINLTO_HELPER=""
unset CI_STAGE_ID CI_CONFIGURE_ID CI_THINLTO_TARGET CI_BUDGET_HELD CI_TERMINAL_DRIVER CI_BUILD_BUDGET_LOCK CI_BUILD_PHASE CI_PROFILE_PACKAGE CI_TERMINAL_FFMPEG_LINK_MAX CI_TERMINAL_MPV_LINK_MAX CI_CONFIGURE_TIMER CI_CONFIGURE_TARGET CI_CONFIGURE_COUNTER
CI_ERROR_LINE=""
CI_RETRY_LOG=""
trap 'CI_ERROR_LINE=${CI_ERROR_LINE:-$LINENO}' ERR
trap 'on_exit "$?" "$LINENO"' EXIT
parse_args "$@"
CI_STAGE=workspace

mkdir -p "$WORK_DIR" "$WORK_DIR/src" "$WORK_DIR/build64-clang-${GCC_ARCH}" "$WORK_DIR/build64-clang-${GCC_ARCH}/x86_64-w64-mingw32" "$CCACHE_DIR" "$OUT_DIR"

WORK_DIR="$(realpath -m "$WORK_DIR")"
CCACHE_DIR="$(realpath -m "$CCACHE_DIR")"
export CCACHE_DIR
OUT_DIR="$(realpath -m "$OUT_DIR")"
TOOLCHAIN_DIR="$(realpath -m "$TOOLCHAIN_DIR")"

REPO_DIR="$WORK_DIR/mpv-winbuild-cmake"
SRC_DIR="$WORK_DIR/src"
BUILD_DIR="$WORK_DIR/build64-clang-${GCC_ARCH}"
MINGW_PREFIX="$BUILD_DIR/x86_64-w64-mingw32"
RUSTUP_DIR="$WORK_DIR/rustup"

CI_RETRY_LOG="$(mktemp "$WORK_DIR/.ci-retry.XXXXXXXX")" || CI_RETRY_LOG=""
export CI_RETRY_LOG
CI_STAGE=host-dependencies
ensure_host_deps
if ! command -v flock >/dev/null 2>&1; then
    echo "ERROR: util-linux flock is required for shared prefix installs." >&2
    build_exit 1
fi
export CI_INSTALL_LOCK_FILE="$MINGW_PREFIX/.ci-install.lock"
unset CI_INSTALL_LOCK_HELD

CI_STAGE=toolchain-fetch
if [[ "$AUTO_FETCH_TOOLCHAIN" -eq 1 ]] && {
    [[ ! -f "$TOOLCHAIN_DIR/clang-version.txt" ]] || ! compgen -G "$TOOLCHAIN_DIR/clang_root_*" >/dev/null;
}; then
    log "Configured toolchain is incomplete; auto-fetching prebuilt toolchain into $TOOLCHAIN_DIR"
    FETCH_ARGS=(--arch "$GCC_ARCH" --out-dir "$TOOLCHAIN_DIR")
    if [[ -n "$TOOLCHAIN_SUMS_SHA256" ]]; then
        FETCH_ARGS+=(--expected-sums-sha256 "$TOOLCHAIN_SUMS_SHA256")
    fi
    bash "$SCRIPT_DIR/fetch-toolchain.sh" "${FETCH_ARGS[@]}"
fi

CI_STAGE=resource-profile
PROFILE_ARGS=(
    --work-dir "$WORK_DIR"
    --license "$LICENSE"
    --full-lto-tier "$USER_FULL_LTO_TIER"
    --report "$WORK_DIR/vm-resource-report.json"
)
if [[ -n "$USER_TOP_JOBS_OVERRIDE" ]]; then
    PROFILE_ARGS+=(--top-jobs "$USER_TOP_JOBS_OVERRIDE")
fi
PROFILE_SHELL="$(python3 "$REPO_ROOT/scripts/detect_vm_resources.py" "${PROFILE_ARGS[@]}" --shell)" || {
    echo "ERROR: VM resource profile detection failed." >&2
    build_exit 1
}
eval "$PROFILE_SHELL"
if [[ ! "${AUTO_FULL_LTO_PARTITIONS:-}" =~ ^(0|1)$ ]]; then
    echo "ERROR: AUTO_FULL_LTO_PARTITIONS must be 0 or 1 (LLD COFF SplitModule conflicts with MinGW-w64 UCRT vsprintf above 1)." >&2
    build_exit 2
fi
TOP_NINJA_JOBS="${USER_TOP_JOBS_OVERRIDE:-$AUTO_TOP_NINJA_JOBS}"
SUB_MAKEJOBS="${USER_JOBS_OVERRIDE:-$AUTO_SUB_MAKEJOBS}"
THINLTO_JOBS="${USER_LTO_JOBS_OVERRIDE:-$AUTO_THINLTO_JOBS}"
TERMINAL_THINLTO_JOBS="$THINLTO_JOBS"
if [[ -z "$USER_LTO_JOBS_OVERRIDE" && "$ENABLE_FAST_OPT" == 1 && "$SERIALIZE_LLD_LINKS" == 1 &&
      "$THINLTO_JOBS" == 2 && "$AUTO_TERMINAL_THINLTO_JOBS" == 3 ]]; then
    TERMINAL_THINLTO_JOBS=3
    CI_THINLTO_HELPER="$SCRIPT_DIR/terminal_thinlto.py"
fi
export CI_THINLTO_HELPER
TERMINAL_FFMPEG_THINLTO_JOBS="$TERMINAL_THINLTO_JOBS"
TERMINAL_MPV_THINLTO_JOBS="$TERMINAL_THINLTO_JOBS"
CI_TERMINAL_MPV_LINK_MAX=""
CI_TERMINAL_FFMPEG_LINK_MAX=""
if [[ -n "${CI_THINLTO_HELPER:-}" && -z "${USER_JOBS_OVERRIDE:-}${USER_TOP_JOBS_OVERRIDE:-}${USER_LTO_JOBS_OVERRIDE:-}" &&
      -z "${USER_CARGO_JOBS_OVERRIDE:-}${USER_CARGO_JOBS_ENV:-}" &&
      "${SUB_MAKEJOBS:-}" == 2 && "${AUTO_JOB_BUDGET:-0}" -ge 4 ]]; then
    if [[ "${AUTO_TERMINAL_FFMPEG_THINLTO_JOBS:-}" == 4 ]]; then
        TERMINAL_FFMPEG_THINLTO_JOBS=4
        CI_TERMINAL_FFMPEG_LINK_MAX=4
    fi
    if [[ "${AUTO_TERMINAL_MPV_THINLTO_JOBS:-}" == 4 ]]; then
        TERMINAL_MPV_THINLTO_JOBS=4
        CI_TERMINAL_MPV_LINK_MAX=4
    fi
fi
export CI_TERMINAL_MPV_LINK_MAX
export CI_TERMINAL_FFMPEG_LINK_MAX
CARGO_BUILD_JOBS="${USER_CARGO_JOBS_OVERRIDE:-${USER_CARGO_JOBS_ENV:-$AUTO_CARGO_BUILD_JOBS}}"
FULL_LTO_TIER="$AUTO_FULL_LTO_TIER"
FULL_LTO_PARTITIONS="$AUTO_FULL_LTO_PARTITIONS"
ACTIVE_FULL_LTO_C_PKGS="$AUTO_FULL_LTO_C_PKGS"
ACTIVE_FULL_LTO_RUST_PKGS="$AUTO_FULL_LTO_RUST_PKGS"
OPT_PROFILE_DESC="${AUTO_VM_TIER}; ram=${AUTO_EFF_RAM_GB}GiB; cpus=${AUTO_EFF_CPUS}; fast_opt=${ENABLE_FAST_OPT}"
RUST_TARGET_CPU="x86-64"
[[ "$GCC_ARCH" == "x86-64-v3" ]] && RUST_TARGET_CPU="x86-64-v3"

export CARGO_BUILD_JOBS
export CMAKE_BUILD_PARALLEL_LEVEL="$SUB_MAKEJOBS"
export CARGO_PROFILE_RELEASE_OPT_LEVEL=3
export CARGO_PROFILE_RELEASE_LTO="${AUTO_RUST_LTO:-thin}"
export CARGO_PROFILE_RELEASE_CODEGEN_UNITS="${USER_CARGO_CODEGEN_UNITS:-$AUTO_CARGO_CODEGEN_UNITS}"
export MIMALLOC_PURGE_DELAY="$AUTO_MIMALLOC_PURGE_DELAY"
export CCACHE_MAXSIZE="$AUTO_CCACHE_MAXSIZE"
export CCACHE_COMPRESS="${CCACHE_COMPRESS:-1}"
export CCACHE_COMPRESSLEVEL="${CCACHE_COMPRESSLEVEL:-6}"
if [[ "$ENABLE_FAST_OPT" -eq 1 ]]; then
    if [[ -n "${RUSTFLAGS:-}" ]]; then
        export RUSTFLAGS="$RUSTFLAGS -C target-cpu=$RUST_TARGET_CPU -C opt-level=3"
    else
        export RUSTFLAGS="-C target-cpu=$RUST_TARGET_CPU -C opt-level=3"
    fi
fi
log "VM profile=$AUTO_VM_TIER cpus=$AUTO_EFF_CPUS ram=${AUTO_EFF_RAM_GB}GiB jobs(top/sub/lto/cargo)=$TOP_NINJA_JOBS/$SUB_MAKEJOBS/$THINLTO_JOBS/$CARGO_BUILD_JOBS FullLTO=$FULL_LTO_TIER"
log "Available memory=${AUTO_AVAIL_RAM_GB}GiB automatic job budget=$AUTO_JOB_BUDGET"

if [[ "$ENABLE_VMAF" -eq 1 ]] && ! command -v xxd >/dev/null 2>&1; then
    echo "ERROR: Missing 'xxd' (required by libvmaf -Dbuilt_in_models=true)." >&2
    build_exit 1
fi

CI_STAGE=recipe-checkout
if [[ -n "$PINNED_RECIPE_COMMIT" ]]; then
    log "Pinning shinchiro/mpv-winbuild-cmake to exact commit $PINNED_RECIPE_COMMIT"
    if [[ ! -d "$REPO_DIR/.git" ]]; then
        mkdir -p "$REPO_DIR"
        git -C "$REPO_DIR" init
        git -C "$REPO_DIR" remote add origin https://github.com/shinchiro/mpv-winbuild-cmake.git
    else
        git -C "$REPO_DIR" reset --hard HEAD
        git -C "$REPO_DIR" clean -fd
    fi
    if ! git -C "$REPO_DIR" cat-file -e "${PINNED_RECIPE_COMMIT}^{commit}" 2>/dev/null; then
        git -C "$REPO_DIR" fetch --depth 1 origin "$PINNED_RECIPE_COMMIT" || {
            fetch_rc=$?
            echo "[retry] recipe fetch first_exit=$fetch_rc retry=fetch-origin" >&2
            fetch_rc=0
            git -C "$REPO_DIR" fetch origin || fetch_rc=$?
            echo "[retry] recipe fetch retry_exit=$fetch_rc" >&2
            (( fetch_rc == 0 )) || build_exit "$fetch_rc"
        }
    fi
    git -C "$REPO_DIR" checkout --detach "$PINNED_RECIPE_COMMIT"
elif [[ ! -d "$REPO_DIR/.git" ]]; then
    log "Cloning shinchiro/mpv-winbuild-cmake into $REPO_DIR"
    git clone --depth 1 https://github.com/shinchiro/mpv-winbuild-cmake.git "$REPO_DIR"
else
    log "Resetting existing shinchiro/mpv-winbuild-cmake checkout"
    git -C "$REPO_DIR" reset --hard HEAD
    git -C "$REPO_DIR" clean -fd
fi
RECIPE_COMMIT="$(git -C "$REPO_DIR" rev-parse HEAD)"
if [[ -n "$PINNED_RECIPE_COMMIT" && "$RECIPE_COMMIT" != "$PINNED_RECIPE_COMMIT" ]]; then
    echo "ERROR: Pinned recipe commit mismatch (expected $PINNED_RECIPE_COMMIT, got $RECIPE_COMMIT)" >&2
    build_exit 1
fi

CI_STAGE=toolchain-setup
CLANG_VER=""
if [[ -f "$TOOLCHAIN_DIR/clang-version.txt" ]]; then
    CLANG_VER="$(tr -d '[:space:]' < "$TOOLCHAIN_DIR/clang-version.txt")"
fi
if [[ -z "$CLANG_VER" && -f "$REPO_DIR/toolchain/llvm/llvm.cmake" ]]; then
    CLANG_VER="$(sed -n 's/^set(clang_version "\([^"]*\)").*/\1/p' "$REPO_DIR/toolchain/llvm/llvm.cmake" | head -n1)"
fi
CLANG_VER="${CLANG_VER:-23}"
if [[ ! "$CLANG_VER" =~ ^[0-9]{1,3}$ ]]; then
    echo "ERROR: Invalid Clang major version '${CLANG_VER}' (expected 1-3 decimal digits)." >&2
    build_exit 1
fi

# Wire prebuilt Clang + sysroot + Rust toolchain from image
SRC_CLANG_ROOT="$TOOLCHAIN_DIR/clang_root_${CLANG_VER}"
SRC_SYSROOT="$TOOLCHAIN_DIR/sysroot-${GCC_ARCH}"
SRC_RUSTUP="$TOOLCHAIN_DIR/rustup"

for req_dir in "$SRC_CLANG_ROOT" "$SRC_SYSROOT" "$SRC_RUSTUP"; do
    if [[ ! -d "$req_dir" ]]; then
        echo "ERROR: Required prebuilt toolchain directory missing: $req_dir" >&2
        build_exit 1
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
if [[ -n "${CCACHE_DIR:-}" ]]; then
    log "Linking $MINGW_PREFIX/ccache -> $CCACHE_DIR"
    mkdir -p "$CCACHE_DIR"
    rm -rf "$MINGW_PREFIX/ccache"
    ln -sfn "$CCACHE_DIR" "$MINGW_PREFIX/ccache"
fi

log "Copying prebuilt Rust toolchain into writable $RUSTUP_DIR"
rm -rf "$RUSTUP_DIR"
mkdir -p "$RUSTUP_DIR"
cp -a "$SRC_RUSTUP/.rustup" "$RUSTUP_DIR/.rustup"
cp -a "$SRC_RUSTUP/.cargo" "$RUSTUP_DIR/.cargo"

if [[ -n "$CARGO_CACHE_DIR" ]]; then
    mkdir -p "$CARGO_CACHE_DIR/registry" "$CARGO_CACHE_DIR/git"
    rm -rf "$RUSTUP_DIR/.cargo/registry" "$RUSTUP_DIR/.cargo/git"
    ln -sfn "$CARGO_CACHE_DIR/registry" "$RUSTUP_DIR/.cargo/registry"
    ln -sfn "$CARGO_CACHE_DIR/git" "$RUSTUP_DIR/.cargo/git"
    log "Linking $RUSTUP_DIR/.cargo/{registry,git} -> $CARGO_CACHE_DIR"
fi

export CLANG_ROOT
export CARGO_BUILD_JOBS="${CARGO_BUILD_JOBS:-2}"
export PATH="$CLANG_ROOT/bin:$PATH"

relocate_clang_symlinks "$CLANG_ROOT/bin"

HOST_CLANG="$CLANG_ROOT/bin/clang"
CROSS_CLANG="$CLANG_ROOT/bin/x86_64-w64-mingw32-clang"
if [[ ! -x "$HOST_CLANG" ]]; then
    echo "ERROR: Missing Clang compiler: $HOST_CLANG" >&2
    build_exit 1
fi
if ! CCACHE_DISABLE=1 "$HOST_CLANG" --version 2>&1 | python3 -c '
import re, sys
expected = sys.argv[1]
text = sys.stdin.read()
m = re.search(r"\bclang version\s+(\d+)", text)
if not m:
    preview = "\n".join(text.splitlines()[:20]) or "<empty output>"
    print(f"ERROR: Could not parse Clang version output:\n{preview}", file=sys.stderr)
    raise SystemExit(1)
if m.group(1) != expected:
    print(f"ERROR: Clang major version {m.group(1)} does not match CLANG_VER {expected}", file=sys.stderr)
    raise SystemExit(1)
print(f"Clang major version verified: {m.group(1)}")
' "$CLANG_VER"; then
    echo "ERROR: Failed to validate $HOST_CLANG version." >&2
    build_exit 1
fi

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
    build_exit 1
fi
for cross_bin in x86_64-w64-mingw32-ar x86_64-w64-mingw32-ranlib x86_64-w64-mingw32-strip x86_64-w64-mingw32-windres x86_64-w64-mingw32-dlltool x86_64-w64-mingw32-pkgconf; do
    if [[ ! -x "$CLANG_ROOT/bin/$cross_bin" ]]; then
        echo "ERROR: Broken or missing cross tool symlink: $CLANG_ROOT/bin/$cross_bin" >&2
        ls -la "$CLANG_ROOT/bin/$cross_bin" >&2 || true
        build_exit 1
    fi
done

if [[ ! -x "$RUSTUP_DIR/.cargo/bin/cargo" || ! -x "$RUSTUP_DIR/.cargo/bin/rustc" ]]; then
    echo "ERROR: Prebuilt Rust toolchain incomplete in $RUSTUP_DIR" >&2
    build_exit 1
fi

if [[ -f "$REPO_DIR/toolchain/rustup.cmake" ]]; then
    cat > "$REPO_DIR/toolchain/rustup.cmake" <<'RUSTUP_NOOP_EOF'
ExternalProject_Add(rustup
    DOWNLOAD_COMMAND ""
    UPDATE_COMMAND ""
    PATCH_COMMAND ""
    SOURCE_DIR rustup-prefix/src
    CONFIGURE_COMMAND ""
    BUILD_COMMAND ""
    INSTALL_COMMAND ""
)

cleanup(rustup install)
RUSTUP_NOOP_EOF
fi

log "Using prebuilt LLVM/Clang: $("$CLANG_ROOT/bin/clang" --version | head -n1)"

# Apply all 5 overlays cleanly in dependency order
CI_STAGE=overlays
log "Applying Wave 1+1b + Wave 2 + Compat + VMAF + Wave 3 overlays (license=$LICENSE, ffmpeg_ref=$FFMPEG_REF)"
OVERLAY_ARGS=(--repo "$REPO_DIR" --license "$LICENSE" --ffmpeg-ref "$FFMPEG_REF")
if [[ -n "$FFMPEG_COMMIT" ]]; then
    OVERLAY_ARGS+=(--ffmpeg-commit "$FFMPEG_COMMIT")
fi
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
if [[ -n "${CI_MIRROR_PINS:-}" && "$CI_MIRROR_PINS" != '{}' ]]; then
    python3 "$SCRIPT_DIR/verified_mirrors.py" "$REPO_DIR" "$CI_MIRROR_PINS"
    MIRROR_ARGS=(--mirror-pins "$CI_MIRROR_PINS")
fi
if [[ -v CI_UPSTREAM_PINS ]]; then
    CI_STAGE=upstream-pins
    PIN_ARGS=(--upstream-pins "${CI_UPSTREAM_PINS:?Missing matrix upstream pins}")
    python3 "$SCRIPT_DIR/check_updates.py" --pin-matrix "$REPO_DIR" "${PIN_ARGS[@]}" \
        --recipe-commit "$RECIPE_COMMIT" --ffmpeg-commit "$FFMPEG_COMMIT"
    unset CI_UPSTREAM_PINS
fi
python3 "$SCRIPT_DIR/archive_mirrors.py" apply "$REPO_DIR/packages"
python3 "$REPO_ROOT/overlays/apply_build_limits.py" --repo "$REPO_DIR"

CI_STAGE=lto-setup
log "Applying selective Full LTO recipe tiers (tier=$FULL_LTO_TIER, C='$ACTIVE_FULL_LTO_C_PKGS', Rust='$ACTIVE_FULL_LTO_RUST_PKGS')"
python3 "$REPO_ROOT/overlays/apply_full_lto_tiers.py" \
    --repo "$REPO_DIR" \
    --license "$LICENSE" \
    --c-pkgs "$ACTIVE_FULL_LTO_C_PKGS" \
    --rust-pkgs "$ACTIVE_FULL_LTO_RUST_PKGS"

# Configure CMake
CMAKE_EXTRA=(-DCLANG_PACKAGES_LTO=ON -DLLD_LTO_ALL_THREADS=OFF)
CLANG_FLAGS="-mguard=cf"
LLD_FLAGS="--guard-cf"
THINLTO_CACHE_DIR="$BUILD_DIR/thinlto-cache"
mkdir -p "$THINLTO_CACHE_DIR"
cleanup_thinlto_cache() {
    if [[ "${AUTO_AUTO_PRUNE_BUILD:-0}" == "1" && -n "${THINLTO_CACHE_DIR:-}" ]]; then
        log "Pruning ThinLTO cache to reclaim runner disk space: $THINLTO_CACHE_DIR"
        rm -rf "$THINLTO_CACHE_DIR"
    fi
}
if [[ "$ENABLE_FAST_OPT" -eq 1 ]]; then
    CLANG_FLAGS="-mguard=cf -ffunction-sections -fdata-sections -fno-math-errno -fno-trapping-math -ffp-contract=on -Wno-unused-command-line-argument"
    LLD_FLAGS="--guard-cf --gc-sections --icf=safe -Xlink=-opt:lldlto=3 -Xlink=-opt:lldltocgo=3"
    if ! grep -rnq 'thinlto-jobs' "$REPO_DIR/CMakeLists.txt" "$REPO_DIR/toolchain"; then
        LLD_FLAGS+=" --thinlto-jobs=$THINLTO_JOBS"
    fi
    if ! grep -rnq 'thinlto-cache-dir' "$REPO_DIR/CMakeLists.txt" "$REPO_DIR/toolchain"; then
        LLD_FLAGS+=" --thinlto-cache-dir=$THINLTO_CACHE_DIR"
    fi
fi
LLD_LINK_LOCK_FILE=""
if [[ "$SERIALIZE_LLD_LINKS" -eq 1 ]]; then
    LLD_LINK_LOCK_FILE="$WORK_DIR/.lld-link.lock"
    export CI_LLD_LOCK_FILE="$LLD_LINK_LOCK_FILE"
else
    export CI_LLD_LOCK_FILE=""
fi
if [[ "$FULL_LTO_TIER" != "off" && "$FULL_LTO_PARTITIONS" == "1" ]]; then
    # MinGW-w64 UCRT's vsprintf must not be split across LLD COFF Full LTO partitions.
    LLD_FLAGS+=" -Xlink=-opt:lldltopartitions=1"
fi
if [[ "$AUTO_USE_MIMALLOC" -eq 1 ]]; then
    if [[ -f "/usr/lib/x86_64-linux-gnu/libmimalloc.so.2" ]]; then
        CMAKE_EXTRA+=("-DMALLOC=/usr/lib/x86_64-linux-gnu/libmimalloc.so.2")
    elif [[ -f "/usr/lib/libmimalloc.so" ]]; then
        CMAKE_EXTRA+=("-DMALLOC=/usr/lib/libmimalloc.so")
    else
        log "VM profile requested mimalloc, but its shared library is absent; using the default allocator"
    fi
fi
CMAKE_EXTRA+=("-DCLANG_FLAGS=$CLANG_FLAGS" "-DLLD_FLAGS=$LLD_FLAGS")

patch_llvm_ld_template
patch_llvm_compiler_template
CI_STAGE=configure
log "Configuring CMake (arch=$GCC_ARCH, ccache=$CCACHE_DIR, jobs=$SUB_MAKEJOBS, top_jobs=$TOP_NINJA_JOBS)"
cmake -G Ninja \
    -B "$BUILD_DIR" \
    -S "$REPO_DIR" \
    -DTARGET_ARCH=x86_64-w64-mingw32 \
    -DCOMPILER_TOOLCHAIN=clang \
    -DGCC_ARCH="$GCC_ARCH" \
    -DMAKEJOBS="$SUB_MAKEJOBS" \
    -DCMAKE_INSTALL_PREFIX="$CLANG_ROOT" \
    -DMINGW_INSTALL_PREFIX="$MINGW_PREFIX" \
    -DSINGLE_SOURCE_LOCATION="$SRC_DIR" \
    -DRUSTUP_LOCATION="$RUSTUP_DIR" \
    -DENABLE_CCACHE=ON \
    -DCCACHE_MAXSIZE="$CCACHE_MAXSIZE" \
    -DCCACHE_DIR="$CCACHE_DIR" \
    "${CMAKE_EXTRA[@]}"

# ccache 4.9.1 treats quotes literally in cache_dir (ccache --show-config showed cache_dir = "/ccache"
# and --get-config=cache_dir returned "/ccache" including quotes), breaking CONFIGPATH readers; strip them.
if [[ -f "$MINGW_PREFIX/ccache/ccache.conf" ]]; then
    sed -i -E 's|^([[:space:]]*cache_dir[[:space:]]*=[[:space:]]*)"(.*)"[[:space:]]*$|\1\2|' "$MINGW_PREFIX/ccache/ccache.conf"
fi

if ! ninja -C "$BUILD_DIR" -t query llvm-wrapper >/dev/null 2>&1; then
    echo "ERROR: Required 'llvm-wrapper' ninja target not found in $BUILD_DIR; refusing to build with stale prebuilt cross-compiler wrappers." >&2
    build_exit 1
fi
discard_stale_full_lto_backups
CI_STAGE=compiler-wrappers
log "Building llvm-wrapper target to generate live cross-compiler wrappers"
ninja -C "$BUILD_DIR" -j "$SUB_MAKEJOBS" llvm-wrapper
relocate_clang_symlinks "$CLANG_ROOT/bin"
sanitize_llvm_ld_wrapper
if [[ -f "$CROSS_CLANG" ]] && grep -q '^#!' "$CROSS_CLANG"; then
    if ! grep -Fq -- "-march=$GCC_ARCH" "$CROSS_CLANG"; then
        echo "ERROR: Regenerated cross-compiler wrapper $CROSS_CLANG does not reference -march=$GCC_ARCH; refusing to build with stale wrappers." >&2
        build_exit 1
    fi
    if ! grep -Fq -- "$MINGW_PREFIX" "$CROSS_CLANG"; then
        echo "ERROR: Regenerated cross-compiler wrapper $CROSS_CLANG does not reference active MINGW_PREFIX $MINGW_PREFIX; refusing to build with stale wrappers." >&2
        build_exit 1
    fi
fi

verify_ccache_setup

for compiler in "$HOST_CLANG" "$CROSS_CLANG"; do
    if [[ ! -x "$compiler" ]]; then
        echo "ERROR: Missing Clang compiler: $compiler" >&2
        build_exit 1
    fi
done
for compiler in "$HOST_CLANG" "$CROSS_CLANG"; do
    if ! CCACHE_DISABLE=1 "$compiler" --version 2>&1 | python3 -c '
import re, sys
expected = sys.argv[1]
text = sys.stdin.read()
m = re.search(r"\bclang version\s+(\d+)", text)
if not m:
    preview = "\n".join(text.splitlines()[:20]) or "<empty output>"
    print(f"ERROR: Could not parse Clang version output:\n{preview}", file=sys.stderr)
    raise SystemExit(1)
if m.group(1) != expected:
    print(f"ERROR: Clang major version {m.group(1)} does not match CLANG_VER {expected}", file=sys.stderr)
    raise SystemExit(1)
print(f"Clang major version verified: {m.group(1)}")
' "$CLANG_VER"; then
        echo "ERROR: Failed to validate $compiler version." >&2
        build_exit 1
    fi
done

if [[ "$FULL_LTO_TIER" != "off" ]]; then
    if [[ -w "$CLANG_ROOT/bin" ]]; then
        CI_STAGE=lto-preflight
        log "Running hybrid Full LTO preflight (tier=$FULL_LTO_TIER, partitions=$FULL_LTO_PARTITIONS)"
        if preflight_hybrid_full_lto && install_full_lto_clang_wrappers; then
            log "Hybrid Full LTO preflight passed; compiler wrappers are active"
        else
            echo "WARNING: Hybrid Full LTO preflight or wrapper installation failed; disabling C Full LTO and continuing with ThinLTO. Rust package Full LTO remains eligible." >&2
            restore_full_lto_clang_wrappers
            ACTIVE_FULL_LTO_C_PKGS=""
            if [[ -z "$ACTIVE_FULL_LTO_C_PKGS" && -z "$ACTIVE_FULL_LTO_RUST_PKGS" ]]; then
                FULL_LTO_TIER="off"
            fi
            python3 "$REPO_ROOT/overlays/apply_full_lto_tiers.py" --repo "$REPO_DIR" --license "$LICENSE" \
                --c-pkgs "" --rust-pkgs "$ACTIVE_FULL_LTO_RUST_PKGS"
            cmake -B "$BUILD_DIR" -S "$REPO_DIR"
        fi
    else
        echo "WARNING: CLANG_ROOT/bin is read-only; disabling C Full LTO and continuing with ThinLTO. Rust package Full LTO remains eligible." >&2
        ACTIVE_FULL_LTO_C_PKGS=""
        if [[ -z "$ACTIVE_FULL_LTO_C_PKGS" && -z "$ACTIVE_FULL_LTO_RUST_PKGS" ]]; then
            FULL_LTO_TIER="off"
        fi
        python3 "$REPO_ROOT/overlays/apply_full_lto_tiers.py" --repo "$REPO_DIR" --license "$LICENSE" \
            --c-pkgs "" --rust-pkgs "$ACTIVE_FULL_LTO_RUST_PKGS"
        cmake -B "$BUILD_DIR" -S "$REPO_DIR"
    fi
fi

log "[lto] requested=$USER_FULL_LTO_TIER effective_tier=$FULL_LTO_TIER full_c=${ACTIVE_FULL_LTO_C_PKGS:-none} full_rust=${ACTIVE_FULL_LTO_RUST_PKGS:-none} thin_jobs=$THINLTO_JOBS terminal_thin_limit=$TERMINAL_THINLTO_JOBS ffmpeg_link_limit=$TERMINAL_FFMPEG_THINLTO_JOBS mpv_link_limit=$TERMINAL_MPV_THINLTO_JOBS"
CI_STAGE=ninja
local -a failed_steps
NINJA_LOG="$WORK_DIR/ninja-${GCC_ARCH}.log"
rm -f "$NINJA_LOG"
log "Building FFmpeg + mpv + dependencies (ninja mpv)"
start_ci_heartbeat "$BUILD_DIR" "$HEARTBEAT_INTERVAL" "ci:${LICENSE}:${GCC_ARCH}"
touch "$BUILD_DIR/.build-start-stamp"
BUILD_START_STAMP="$BUILD_DIR/.build-start-stamp"
if (( ${#MIRROR_ARGS[@]} )); then
    python3 "$SCRIPT_DIR/verified_mirrors.py" --prefetch "$BUILD_DIR" "$CI_MIRROR_PINS" 2>&1 | tee "$NINJA_LOG"
fi
if (( ${#MIRROR_ARGS[@]} || ${#PIN_ARGS[@]} )); then
    CI_STAGE=revision-preflight
    python3 "$SCRIPT_DIR/check_updates.py" --verify-pins "$REPO_DIR" "$SRC_DIR" \
        --build-dir "$BUILD_DIR" --recipe-commit "$RECIPE_COMMIT" \
        "${MIRROR_ARGS[@]}" "${PIN_ARGS[@]}" 2>&1 | tee -a "$NINJA_LOG"
    CI_STAGE=ninja
fi
start_build_metrics main
ninja_line=$((LINENO + 1))
if ! ninja -C "$BUILD_DIR" -j "$TOP_NINJA_JOBS" mpv 2>&1 | tee "$NINJA_LOG"; then
    failed_steps=("${PIPESTATUS[@]}")
    CI_ERROR_LINE="$ninja_line"
    finish_build_metrics main
    if (( failed_steps[0] != 0 )); then exit "${failed_steps[0]}"; fi
    exit "${failed_steps[1]}"
fi
finish_build_metrics main
BUILD_INCREMENTAL_OK=1
stop_ci_heartbeat
cleanup_thinlto_cache
report_ccache_stats || true

CI_STAGE=revision-check
ACTUAL_FFMPEG_HEAD=""
FFMPEG_SRC_DIR=""
for candidate in "$SRC_DIR/ffmpeg" "$BUILD_DIR/packages/ffmpeg-prefix/src/ffmpeg"; do
    if [[ -d "$candidate" ]] && git -C "$candidate" rev-parse --git-dir >/dev/null 2>&1; then
        FFMPEG_SRC_DIR="$candidate"
        break
    fi
done
if [[ -n "$FFMPEG_SRC_DIR" ]]; then
    if ! ACTUAL_FFMPEG_HEAD="$(git -C "$FFMPEG_SRC_DIR" rev-parse HEAD)"; then
        echo "ERROR: Could not resolve HEAD in the built FFmpeg source checkout: $FFMPEG_SRC_DIR." >&2
        build_exit 1
    fi
fi
if [[ -n "$FFMPEG_COMMIT" ]]; then
    if [[ ! "$ACTUAL_FFMPEG_HEAD" =~ ^[0-9a-f]{40}$ ]]; then
        echo "ERROR: Could not read a full FFmpeg git commit from the built source checkout." >&2
        build_exit 1
    fi
    if [[ "$ACTUAL_FFMPEG_HEAD" != "$FFMPEG_COMMIT" ]]; then
        echo "ERROR: Built FFmpeg commit mismatch: expected $FFMPEG_COMMIT, got $ACTUAL_FFMPEG_HEAD ($FFMPEG_SRC_DIR)." >&2
        build_exit 1
    fi
fi

# Snapshot exact upstream revisions
REVISIONS_JSON="$WORK_DIR/revisions.json"
python3 "$REPO_ROOT/scripts/check_updates.py" \
    --save "$REPO_DIR" "$SRC_DIR" "$REVISIONS_JSON" \
    --build-dir "$BUILD_DIR" \
    "${MIRROR_ARGS[@]}" \
    "${PIN_ARGS[@]}" \
    --repo-sha "$REPO_SHA" \
    --repo-url "$REPO_URL" \
    --ffmpeg-ref "$FFMPEG_REF" \
    --ffmpeg-commit "${ACTUAL_FFMPEG_HEAD:-$FFMPEG_COMMIT}" \
    --recipe-commit "$RECIPE_COMMIT" \
    --toolchain-digest "$TOOLCHAIN_DIGEST"

CI_STAGE=stage-ffmpeg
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

log "Staging FFmpeg archive: $FFMPEG_NAME"
for exe in ffmpeg.exe ffprobe.exe ffplay.exe; do
    if ! copy_exe "$exe" "$FFMPEG_STAGE/$exe" \
        "$BUILD_DIR/packages/ffmpeg-prefix/src/ffmpeg-build"; then
        if [[ "$exe" == "ffplay.exe" ]]; then
            echo "ERROR: Required FFmpeg binary missing: ffplay.exe" >&2
            build_exit 1
        else
            echo "ERROR: Required FFmpeg binary missing: $exe" >&2
            build_exit 1
        fi
    fi
done

CI_STAGE=licenses-ffmpeg
python3 "$REPO_ROOT/scripts/bundle_licenses.py" \
    --repo-license "$REPO_ROOT/licenses/GPL-3.0.txt" \
    --revisions "$REVISIONS_JSON" \
    --out-dir "$FFMPEG_STAGE" \
    --package ffmpeg \
    --license "$LICENSE" \
    --repo-url "$REPO_URL" \
    --repo-sha "$REPO_SHA" \
    --src-dir "$SRC_DIR"

CI_STAGE=stage-mpv
log "Staging mpv archive: $MPV_NAME"
MPV_CAND_DIRS=()
for d in "$BUILD_DIR"/mpv-x86_64* "$BUILD_DIR/packages/mpv-prefix/src/mpv-build"; do
    [[ -d "$d" ]] && MPV_CAND_DIRS+=("$d")
done
copy_exe "mpv.exe" "$MPV_STAGE/mpv.exe" "${MPV_CAND_DIRS[@]}" || { echo "ERROR: Missing mpv.exe" >&2; build_exit 1; }
copy_exe "mpv.com" "$MPV_STAGE/mpv.com" "${MPV_CAND_DIRS[@]}" || echo "WARNING: mpv.com not found (continuing)" >&2

cp -f "$REPO_ROOT/scripts/Sync-MpvShaders.ps1" "$MPV_STAGE/Sync-MpvShaders.ps1"

mkdir -p "$MPV_STAGE/portable_config"
cat > "$MPV_STAGE/portable_config/mpv.conf" <<'MPVCONF_EOF'
# Portable mpv starter config (CPU + AMD + Intel + NVIDIA)
vo=gpu-next
gpu-api=auto
hwdec=auto-safe
MPVCONF_EOF

CI_STAGE=curated-shaders
if [[ -n "$PREBUILT_SHADERS_DIR" ]]; then
    log "Using pre-staged curated shaders from $PREBUILT_SHADERS_DIR (isolated from build container)"
    if [[ ! -d "$PREBUILT_SHADERS_DIR/portable_config/shaders" ]] \
        || [[ ! -f "$PREBUILT_SHADERS_DIR/LICENSES/shaders/SHADER_LICENSES_MANIFEST.md" ]]; then
        echo "ERROR: Incomplete --prebuilt-shaders-dir: $PREBUILT_SHADERS_DIR" >&2
        build_exit 1
    fi
    if [[ -e "$PREBUILT_SHADERS_DIR/portable_config/shaders/PlayKit" ]] \
        || [[ -e "$PREBUILT_SHADERS_DIR/portable_config/scripts/input_plus.lua" ]]; then
        echo "ERROR: Forbidden PlayKit/input_plus artifact found in --prebuilt-shaders-dir: $PREBUILT_SHADERS_DIR" >&2
        build_exit 1
    fi
    for req_cfg in SHADERS_CATALOG.md mpv-shaders-presets.conf input-shaders.conf shaders-lock.json; do
        if [[ ! -f "$PREBUILT_SHADERS_DIR/portable_config/$req_cfg" ]]; then
            echo "ERROR: Missing $req_cfg in --prebuilt-shaders-dir: $PREBUILT_SHADERS_DIR" >&2
            build_exit 1
        fi
        cp -f "$PREBUILT_SHADERS_DIR/portable_config/$req_cfg" "$MPV_STAGE/portable_config/$req_cfg"
    done
    rm -rf "$MPV_STAGE/portable_config/shaders" "$MPV_STAGE/LICENSES/shaders"
    mkdir -p "$MPV_STAGE/portable_config" "$MPV_STAGE/LICENSES"
    cp -a "$PREBUILT_SHADERS_DIR/portable_config/shaders" "$MPV_STAGE/portable_config/shaders"
    cp -a "$PREBUILT_SHADERS_DIR/LICENSES/shaders" "$MPV_STAGE/LICENSES/shaders"
else
    SHADER_ARGS=(
        --mpv-dir "$MPV_STAGE"
        --mode Official
        --skip-input-plus
        --export-licenses-dir "$MPV_STAGE/LICENSES/shaders"
    )
    log "Pre-bundling 25 license-audited curated shaders and verbatim license files"
    python3 "$REPO_ROOT/scripts/sync_mpv_shaders.py" "${SHADER_ARGS[@]}"
fi

python3 - "$MPV_STAGE/README-MPV-SHADERS.txt" <<'README_EOF'
import sys
from pathlib import Path

text = """mpv Portable GLSL Shaders & Quick-Start Guide / mpv 可攜式着色器使用說明
========================================================================

1. Pre-bundled Content (Redistributable Open-Source Shaders — GPLv3 Section 5 Aggregate)
   本發佈包已預設預載 25 支經嚴格授權稽核（MIT / BSD-2-Clause / LGPL-3.0-or-later）
   之精選升頻與畫質增強 GLSL 着色器，與各自原始授權全文；此等著色器為執行期外部載入之獨立文字資源（未靜態連結至 mpv.exe），維持各自原授權，不適用 GPL-3.0 傳染性：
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

CI_STAGE=licenses-mpv
python3 "$REPO_ROOT/scripts/bundle_licenses.py" \
    --repo-license "$REPO_ROOT/licenses/GPL-3.0.txt" \
    --revisions "$REVISIONS_JSON" \
    --out-dir "$MPV_STAGE" \
    --package mpv \
    --license "$LICENSE" \
    --repo-url "$REPO_URL" \
    --repo-sha "$REPO_SHA" \
    --src-dir "$SRC_DIR"

# Verify both stages independently with verify_build.py
CI_STAGE=verification-setup
FFMPEG_CONFIG_MAK="$BUILD_DIR/packages/ffmpeg-prefix/src/ffmpeg-build/ffbuild/config.mak"
VERIFY_COMMON_FFMPEG=(
    --stage-dir "$FFMPEG_STAGE"
    --license "$LICENSE"
    --package ffmpeg
    --mingw-prefix "$MINGW_PREFIX"
    --gcc-arch "$GCC_ARCH"
    --ffmpeg-ref "$FFMPEG_REF"
    --toolchain-digest "$TOOLCHAIN_DIGEST"
    --recipe-commit "$RECIPE_COMMIT"
    --full-lto-tier "$FULL_LTO_TIER"
    --full-lto-c-pkgs "$ACTIVE_FULL_LTO_C_PKGS"
    --full-lto-rust-pkgs "$ACTIVE_FULL_LTO_RUST_PKGS"
    --opt-profile "$OPT_PROFILE_DESC"
    --allow-opencl
)
if [[ -n "${ACTUAL_FFMPEG_HEAD:-$FFMPEG_COMMIT}" ]]; then
    VERIFY_COMMON_FFMPEG+=(--ffmpeg-commit "${ACTUAL_FFMPEG_HEAD:-$FFMPEG_COMMIT}")
fi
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

CI_STAGE=verify-ffmpeg
log "Verifying FFmpeg stage (${FFMPEG_NAME})"
python3 "$REPO_ROOT/scripts/verify_build.py" "${VERIFY_COMMON_FFMPEG[@]}"

VERIFY_COMMON_MPV=(
    --stage-dir "$MPV_STAGE"
    --license "$LICENSE"
    --package mpv
    --expect-curated-shaders
    --gcc-arch "$GCC_ARCH"
    --ffmpeg-ref "$FFMPEG_REF"
    --toolchain-digest "$TOOLCHAIN_DIGEST"
    --recipe-commit "$RECIPE_COMMIT"
    --full-lto-tier "$FULL_LTO_TIER"
    --full-lto-c-pkgs "$ACTIVE_FULL_LTO_C_PKGS"
    --full-lto-rust-pkgs "$ACTIVE_FULL_LTO_RUST_PKGS"
    --opt-profile "$OPT_PROFILE_DESC"
)
if [[ -n "${ACTUAL_FFMPEG_HEAD:-$FFMPEG_COMMIT}" ]]; then
    VERIFY_COMMON_MPV+=(--ffmpeg-commit "${ACTUAL_FFMPEG_HEAD:-$FFMPEG_COMMIT}")
fi
if [[ "$SKIP_SMOKE" -eq 0 ]]; then
    VERIFY_COMMON_MPV+=(--smoke)
fi

CI_STAGE=verify-mpv
log "Verifying mpv stage (${MPV_NAME})"
python3 "$REPO_ROOT/scripts/verify_build.py" "${VERIFY_COMMON_MPV[@]}"

CI_STAGE=archive
# Archive both packages independently + publish reports & hashes
log "Archiving independent FFmpeg & mpv zip packages into $OUT_DIR"
rm -f "$OUT_DIR/${FFMPEG_NAME}.zip" "$OUT_DIR/${MPV_NAME}.zip"
if command -v 7z >/dev/null 2>&1; then
    archive_stage_zip "$STAGE_ROOT" "$FFMPEG_NAME" "$OUT_DIR/${FFMPEG_NAME}.zip"
    archive_stage_zip "$STAGE_ROOT" "$MPV_NAME" "$OUT_DIR/${MPV_NAME}.zip"
else
    (archive_stage_zip "$STAGE_ROOT" "$FFMPEG_NAME" "$OUT_DIR/${FFMPEG_NAME}.zip") &
    pid_ff=$!
    (archive_stage_zip "$STAGE_ROOT" "$MPV_NAME" "$OUT_DIR/${MPV_NAME}.zip") &
    pid_mpv=$!
    archive_rc=0
    wait "$pid_ff" || archive_rc=$?
    wait "$pid_mpv" || { second_rc=$?; if (( ! archive_rc )); then archive_rc=$second_rc; fi; }
    [[ "$archive_rc" -eq 0 ]] || build_exit "$archive_rc"
fi

CI_STAGE=publish-reports
cp -f "$REVISIONS_JSON" "$OUT_DIR/revisions.json"
cp -f "$FFMPEG_STAGE/build-report.json" "$OUT_DIR/build-report-ffmpeg-${GCC_ARCH}.json"
cp -f "$MPV_STAGE/build-report.json" "$OUT_DIR/build-report-mpv-${GCC_ARCH}.json"
(cd "$OUT_DIR" && sha256sum "${FFMPEG_NAME}.zip" "${MPV_NAME}.zip" > "$OUT_DIR/SHA256SUMS-${GCC_ARCH}.txt")

log "Completed! Outputs in $OUT_DIR:"
ls -lh "$OUT_DIR/${FFMPEG_NAME}.zip" "$OUT_DIR/${MPV_NAME}.zip" "$OUT_DIR/SHA256SUMS-${GCC_ARCH}.txt"

if [[ "$EMIT_PGO_PROFDATA" -eq 1 ]]; then
    CI_STAGE=pgo
    log "Running isolated post-packaging PGO Pass 1 training (${GCC_ARCH})"
    PGO_FAIL_REASON=""
    PGO_FAIL_ERROR_TAIL=""
    pgo_rc=0
    PGO_FAIL_LINE=$((LINENO + 1))
    run_pgo_pass1_export || pgo_rc=$?
    if (( pgo_rc != 0 )); then
        PGO_OUT_DIR="${PGO_OUT_DIR:-$OUT_DIR/pgo}"
        mkdir -p "$PGO_OUT_DIR"
        rm -f "$PGO_OUT_DIR/pgo-arch-${GCC_ARCH}.json" "$PGO_OUT_DIR/pgo-clang${CLANG_VER}-${GCC_ARCH}.profdata"
        PGO_FAIL_ERROR_TAIL="${PGO_FAIL_ERROR_TAIL:-}" python3 "$SCRIPT_DIR/build_diagnostics.py" pgo-status \
            "$PGO_OUT_DIR/pgo-status-${GCC_ARCH}.json" "$GCC_ARCH" "${PGO_FAIL_REASON:-}"
        if [[ "$PGO_STRICT" -eq 1 ]]; then
            echo "ERROR: PGO Pass 1 generation failed under --pgo-strict (${PGO_FAIL_REASON:-unknown})." >&2
            CI_ERROR_LINE="$PGO_FAIL_LINE"
            exit "$pgo_rc"
        fi
        report_failure "$pgo_rc" "$PGO_FAIL_LINE"
        echo "WARNING: Optional PGO Pass 1 generation failed for ${GCC_ARCH}; Pass-0 GPLv3 archives remain valid and unaffected." >&2
    fi
fi
}

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
    main "$@"
fi

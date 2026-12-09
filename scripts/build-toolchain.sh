#!/usr/bin/env bash
set -euo pipefail

export PATH="$HOME/.local/bin:/usr/local/bin:$PATH"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

OUT_DIR="/opt/toolchain"
WORK_DIR="/tmp/toolchain-work"
JOBS="$(nproc)"
SEED_CACHE_DIR=""
HEARTBEAT_INTERVAL="${CI_HEARTBEAT_INTERVAL:-90}"
CLEANUP=1
LOCK_FILE=""
TRACK_UPSTREAM=0

show_help() {
cat <<'EOF'
Build LLVM/Clang + Dual MinGW-w64 Sysroots (x86-64-v3 & x86-64) + Rust Toolchain
==================================================================================

Usage:
  bash scripts/build-toolchain.sh [options]

Options:
  --out-dir <dir>         Destination toolchain directory         [/opt/toolchain]
  --work-dir <dir>        Temporary build workspace               [/tmp/toolchain-work]
  --jobs <N>              Parallel ninja jobs                     [nproc]
  --seed-cache-dir <dir>  Optional folder with prebuilt .tar.zst  [none]
                          toolchain archives to skip compilation
  --use-lock <file>       Pin recipe, LLVM, Clang, and Rust from JSON lock
  --track-upstream        Follow current mpv-winbuild-cmake / LLVM / Rust upstream
  --heartbeat <sec>       VM/sub-build monitor interval seconds    [90]
                          (0 disables background monitor)
  --no-cleanup            Keep --work-dir after completion
  -h, --help              Show this help and exit
EOF
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        --out-dir) OUT_DIR="$2"; shift 2 ;;
        --work-dir) WORK_DIR="$2"; shift 2 ;;
        --jobs) JOBS="$2"; shift 2 ;;
        --seed-cache-dir) SEED_CACHE_DIR="$2"; shift 2 ;;
        --heartbeat) HEARTBEAT_INTERVAL="$2"; shift 2 ;;
        --no-cleanup) CLEANUP=0; shift ;;
        --use-lock) LOCK_FILE="$2"; shift 2 ;;
        --track-upstream) TRACK_UPSTREAM=1; shift ;;
        -h|--help) show_help; exit 0 ;;
        *) echo "Unknown arg: $1" >&2; exit 2 ;;
    esac
done

log() { printf '\n==> [toolchain] %s\n' "$*"; }

if [[ -n "$LOCK_FILE" && "$TRACK_UPSTREAM" -eq 1 ]]; then
    echo "ERROR: --use-lock and --track-upstream are mutually exclusive." >&2
    exit 2
fi

LOCK_RECIPE_COMMIT=""
LOCK_LLVM_COMMIT=""
LOCK_CLANG_VER=""
LOCK_CLANG_FULL_VERSION=""
LOCK_RUST_TOOLCHAIN=""
LOCK_FINGERPRINT=""
if [[ -n "$LOCK_FILE" ]]; then
    LOCK_LINES="$(python3 - "$LOCK_FILE" <<'PY_LOCK'
import json, re, sys
from pathlib import Path

data = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
fields = {
    "clang_version": str(data.get("clang_version", "")),
    "clang_full_version": str(data.get("clang_full_version", "")),
    "llvm_commit": str(data.get("llvm_commit", "")).lower(),
    "rust_toolchain": str(data.get("rust_toolchain", "")),
    "recipe_commit": str(data.get("recipe_commit", "")).lower(),
}
if not re.fullmatch(r"ghcr\.io/[a-z0-9._/-]+", str(data.get("image_repo", ""))):
    raise SystemExit("ERROR: toolchain lock image_repo is invalid")
if not re.fullmatch(r"sha256:[0-9a-f]{64}", str(data.get("image_digest", ""))):
    raise SystemExit("ERROR: toolchain lock image_digest must be sha256:<64 lowercase hex characters>")
if not re.fullmatch(r"[0-9]{1,3}", fields["clang_version"]):
    raise SystemExit("ERROR: toolchain lock clang_version must be 1-3 decimal digits")
if not re.fullmatch(r"[0-9]{1,3}\.[0-9]+\.[0-9]+", fields["clang_full_version"]):
    raise SystemExit("ERROR: toolchain lock clang_full_version must be major.minor.patch")
if fields["clang_full_version"].split(".", 1)[0] != fields["clang_version"]:
    raise SystemExit("ERROR: toolchain lock clang_full_version major does not match clang_version")
if not re.fullmatch(r"[0-9a-f]{40}", fields["llvm_commit"]):
    raise SystemExit("ERROR: toolchain lock llvm_commit must be a full 40-character SHA")
if not re.fullmatch(r"[A-Za-z0-9._-]{1,64}", fields["rust_toolchain"]):
    raise SystemExit("ERROR: toolchain lock rust_toolchain is invalid")
if not re.fullmatch(r"[0-9a-f]{40}", fields["recipe_commit"]):
    raise SystemExit("ERROR: toolchain lock recipe_commit must be a full 40-character SHA")
print("\n".join(fields[k] for k in ("clang_version", "clang_full_version", "llvm_commit", "rust_toolchain", "recipe_commit")))
PY_LOCK
)" || exit 2
    mapfile -t LOCK_FIELDS <<< "$LOCK_LINES"
    LOCK_CLANG_VER="${LOCK_FIELDS[0]}"
    LOCK_CLANG_FULL_VERSION="${LOCK_FIELDS[1]}"
    LOCK_LLVM_COMMIT="${LOCK_FIELDS[2]}"
    LOCK_RUST_TOOLCHAIN="${LOCK_FIELDS[3]}"
    LOCK_RECIPE_COMMIT="${LOCK_FIELDS[4]}"
    LOCK_FINGERPRINT="$(sha256sum "$LOCK_FILE" | awk '{print $1}')"
fi

if [[ -f "$SCRIPT_DIR/ci_heartbeat.sh" ]]; then
    source "$SCRIPT_DIR/ci_heartbeat.sh"
else
    start_ci_heartbeat() { :; }
    stop_ci_heartbeat() { :; }
fi
trap 'stop_ci_heartbeat' EXIT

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
    if p.is_symlink():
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
        if (wp.is_symlink() and not wp.exists()) or not wp.exists():
            if wp.is_symlink():
                wp.unlink()
            wp.symlink_to(pkgconf_bin)
            fixed += 1
if fixed:
    print(f"  Relocated {fixed} cached toolchain symlink(s) to relative targets in {bdir}")
FIXSYM
}

mkdir -p "$OUT_DIR" "$WORK_DIR"
if [[ -z "$LOCK_FILE" ]]; then
    rm -f "$OUT_DIR/.toolchain-lock.sha256"
fi
REPO_DIR="$WORK_DIR/mpv-winbuild-cmake"
SRC_DIR="$WORK_DIR/src"
RUSTUP_DIR="$OUT_DIR/rustup"
mkdir -p "$SRC_DIR" "$RUSTUP_DIR"

if [[ ! -d "$REPO_DIR/.git" ]]; then
    log "Cloning shinchiro/mpv-winbuild-cmake into $REPO_DIR"
    git clone --depth 1 https://github.com/shinchiro/mpv-winbuild-cmake.git "$REPO_DIR"
fi

if [[ -n "$LOCK_RECIPE_COMMIT" ]]; then
    log "Pinning upstream recipe to toolchain.lock.json commit $LOCK_RECIPE_COMMIT"
    git -C "$REPO_DIR" fetch --depth 1 origin "$LOCK_RECIPE_COMMIT"
    git -C "$REPO_DIR" checkout --detach "$LOCK_RECIPE_COMMIT"
elif [[ "$TRACK_UPSTREAM" -eq 1 ]]; then
    log "Refreshing upstream recipe master"
    git -C "$REPO_DIR" fetch --depth 1 origin master
    git -C "$REPO_DIR" checkout --force master
    git -C "$REPO_DIR" reset --hard FETCH_HEAD
    git -C "$REPO_DIR" clean -fd
fi

RECIPE_COMMIT="$(git -C "$REPO_DIR" rev-parse HEAD)"
CLANG_VER="$(sed -n 's/^set(clang_version "\([^"]*\)").*/\1/p' "$REPO_DIR/toolchain/llvm/llvm.cmake" | head -n1)"
CLANG_VER="${CLANG_VER:-23}"
if [[ -n "$LOCK_CLANG_VER" ]]; then
    CLANG_VER="$LOCK_CLANG_VER"
fi
if [[ ! "$CLANG_VER" =~ ^[0-9]{1,3}$ ]]; then
    echo "ERROR: Invalid Clang major version '${CLANG_VER}' (expected 1-3 decimal digits)." >&2
    exit 1
fi

RUST_TOOLCHAIN="${LOCK_RUST_TOOLCHAIN:-nightly}"
if [[ -n "$LOCK_LLVM_COMMIT" ]]; then
    python3 - "$REPO_DIR/toolchain/llvm/llvm.cmake" "$LOCK_LLVM_COMMIT" <<'PIN_LLVM'
import re, sys
from pathlib import Path

path = Path(sys.argv[1])
text = path.read_text(encoding="utf-8")
text, count = re.subn(r"(?m)^(\s*GIT_TAG\s+)\S+", rf"\g<1>{sys.argv[2]}", text, count=1)
if count != 1:
    raise SystemExit(f"ERROR: Could not set pinned LLVM GIT_TAG in {path}")
path.write_text(text, encoding="utf-8", newline="\n")
PIN_LLVM
    python3 - "$REPO_DIR/toolchain/rustup.cmake" "$RUST_TOOLCHAIN" <<'PIN_RUST'
import re, sys
from pathlib import Path

path = Path(sys.argv[1])
text = path.read_text(encoding="utf-8")
channel = sys.argv[2]
text, default_count = re.subn(r"(--default-toolchain\s+)\S+", rf"\g<1>{channel}", text, count=1)
text, update_count = re.subn(
    r"(?m)^(\s*BUILD_COMMAND\s+\$\{EXEC\}\s+)rustup update\s*$",
    rf"\g<1>rustup toolchain install {channel}",
    text,
    count=1,
)
if default_count != 1 or update_count != 1:
    raise SystemExit(f"ERROR: Could not pin Rust toolchain commands in {path}")
path.write_text(text, encoding="utf-8", newline="\n")
PIN_RUST
fi
CLANG_ROOT="$OUT_DIR/clang_root_${CLANG_VER}"
mkdir -p "$CLANG_ROOT"

if [[ -n "$LOCK_FILE" ]]; then
    HAS_CACHED_TOOLCHAIN=0
    for cached_path in \
        "$CLANG_ROOT/bin/clang" \
        "$OUT_DIR/sysroot-x86-64-v3/.llvm-clang-toolchain-complete" \
        "$OUT_DIR/sysroot-x86-64/.llvm-clang-toolchain-complete" \
        "$RUSTUP_DIR/.cargo/bin/cargo"; do
        if [[ -e "$cached_path" ]]; then
            HAS_CACHED_TOOLCHAIN=1
            break
        fi
    done
    LOCK_MARKER="$OUT_DIR/.toolchain-lock.sha256"
    if [[ "$HAS_CACHED_TOOLCHAIN" -eq 1 ]]; then
        if [[ ! -f "$LOCK_MARKER" ]] || [[ "$(<"$LOCK_MARKER")" != "$LOCK_FINGERPRINT" ]]; then
            echo "ERROR: Existing toolchain cache has no matching lock fingerprint. Use a fresh --out-dir or remove the stale output before building with --use-lock." >&2
            exit 2
        fi
    fi
fi

log "Upstream recipe commit: $RECIPE_COMMIT | clang_version: $CLANG_VER | jobs: $JOBS"

# Optional offline/local seed cache extraction (never used by GitHub Actions CI)
if [[ -n "$SEED_CACHE_DIR" && -d "$SEED_CACHE_DIR" && -z "$LOCK_FILE" ]]; then
    HOST_ARCHIVE="$SEED_CACHE_DIR/toolchain-llvm${CLANG_VER}-host.tar.zst"
    if [[ -f "$HOST_ARCHIVE" && ! -x "$CLANG_ROOT/bin/clang" ]]; then
        log "Extracting host compiler seed archive: $HOST_ARCHIVE"
        tar --zstd -xf "$HOST_ARCHIVE" -C "$CLANG_ROOT"
        relocate_clang_symlinks "$CLANG_ROOT/bin"
    fi
    for arch in x86-64-v3 x86-64; do
        SYSROOT_ARCHIVE="$SEED_CACHE_DIR/toolchain-llvm${CLANG_VER}-sysroot-${arch}.tar.zst"
        SYSROOT_DIR="$OUT_DIR/sysroot-${arch}"
        mkdir -p "$SYSROOT_DIR"
        if [[ -f "$SYSROOT_ARCHIVE" && ! -f "$SYSROOT_DIR/.llvm-clang-toolchain-complete" ]]; then
            log "Extracting sysroot seed archive (${arch}): $SYSROOT_ARCHIVE"
            tar --zstd -xf "$SYSROOT_ARCHIVE" -C "$SYSROOT_DIR"
            touch "$SYSROOT_DIR/.llvm-clang-toolchain-complete"
        fi
    done
    RUSTUP_ARCHIVE="$SEED_CACHE_DIR/toolchain-llvm${CLANG_VER}-rustup.tar.zst"
    if [[ -f "$RUSTUP_ARCHIVE" && ! -x "$RUSTUP_DIR/.cargo/bin/cargo" ]]; then
        log "Extracting Rust toolchain seed archive: $RUSTUP_ARCHIVE"
        mkdir -p "$RUSTUP_DIR"
        tar --zstd -xf "$RUSTUP_ARCHIVE" -C "$RUSTUP_DIR"
    fi
fi

CMAKE_COMMON=(
    -G Ninja
    -DTARGET_ARCH=x86_64-w64-mingw32
    -DCOMPILER_TOOLCHAIN=clang
    -DMAKEJOBS="$JOBS"
    -DCMAKE_INSTALL_PREFIX="$CLANG_ROOT"
    -DSINGLE_SOURCE_LOCATION="$SRC_DIR"
    -DRUSTUP_LOCATION="$RUSTUP_DIR"
    -DLLVM_ENABLE_LTO=OFF
    -DCLANG_PACKAGES_LTO=ON
    -DENABLE_CCACHE=OFF
)

if [[ -f "/usr/lib/x86_64-linux-gnu/libmimalloc.so.2" ]]; then
    CMAKE_COMMON+=(-DMALLOC=/usr/lib/x86_64-linux-gnu/libmimalloc.so.2 -DLLD_LTO_ALL_THREADS=ON)
elif [[ -f "/usr/lib/libmimalloc.so" ]]; then
    CMAKE_COMMON+=(-DMALLOC=/usr/lib/libmimalloc.so -DLLD_LTO_ALL_THREADS=ON)
fi

if ! grep -rnq 'mguard=cf' "$REPO_DIR/CMakeLists.txt" "$REPO_DIR/toolchain"; then
    CMAKE_COMMON+=(-DCLANG_FLAGS=-mguard=cf -DLLD_FLAGS=--guard-cf)
fi

configure_arch() {
    local arch="$1"
    local bdir="$WORK_DIR/build-${arch}"
    local sysroot="$OUT_DIR/sysroot-${arch}"
    mkdir -p "$bdir" "$sysroot"
    cmake -B "$bdir" -S "$REPO_DIR" \
        "${CMAKE_COMMON[@]}" \
        -DGCC_ARCH="$arch" \
        -DMINGW_INSTALL_PREFIX="$sysroot"
}

# 1. Host LLVM/Clang + LLD
start_ci_heartbeat "$WORK_DIR" "$HEARTBEAT_INTERVAL" "toolchain"
configure_arch "x86-64"
if [[ ! -x "$CLANG_ROOT/bin/clang" || ! -x "$CLANG_ROOT/bin/clang++" || ! -x "$CLANG_ROOT/bin/ld.lld" ]]; then
    log "Building host LLVM/Clang ${CLANG_VER} + LLD (ninja llvm)"
    rm -rf "$SRC_DIR/llvm"
    ninja -C "$WORK_DIR/build-x86-64" -j "$JOBS" llvm
else
    log "Using existing host LLVM/Clang ${CLANG_VER}: $("$CLANG_ROOT/bin/clang" --version | head -n1)"
fi

relocate_clang_symlinks "$CLANG_ROOT/bin"
export PATH="$CLANG_ROOT/bin:$PATH"

sysroot_ready() {
    local sysroot="$1"
    [[ -f "$sysroot/.llvm-clang-toolchain-complete" ]] \
        && [[ -f "$sysroot/lib/libc++.a" ]] \
        && [[ -f "$sysroot/lib/libstdc++.a" ]] \
        && [[ -f "$sysroot/lib/libwinpthread.a" ]] \
        && [[ -f "$CLANG_ROOT/lib/clang/${CLANG_VER}/lib/x86_64-pc-windows-gnu/libclang_rt.builtins.a" ]]
}

# 2. Dual sysroots: build x86-64-v3 FIRST and x86-64 SECOND so shared
# compiler-rt builtins in CLANG_ROOT remain baseline x86-64 compatible.
for arch in x86-64-v3 x86-64; do
    SYSROOT_DIR="$OUT_DIR/sysroot-${arch}"
    BDIR="$WORK_DIR/build-${arch}"
    configure_arch "$arch"
    if ! sysroot_ready "$SYSROOT_DIR"; then
        if [[ ! -d "$SRC_DIR/llvm/compiler-rt" ]]; then
            if [[ -n "$LOCK_LLVM_COMMIT" ]]; then
                log "Sparse-cloning llvm-project runtimes at $LOCK_LLVM_COMMIT"
            else
                log "Sparse-cloning llvm-project runtimes (release/${CLANG_VER}.x)"
            fi
            rm -rf "$SRC_DIR/llvm"
            if [[ -n "$LOCK_LLVM_COMMIT" ]]; then
                git clone --depth 1 --filter=blob:none --sparse \
                    https://github.com/llvm/llvm-project.git "$SRC_DIR/llvm"
                git -C "$SRC_DIR/llvm" fetch --depth 1 origin "$LOCK_LLVM_COMMIT"
                git -C "$SRC_DIR/llvm" checkout --detach "$LOCK_LLVM_COMMIT"
            else
                git clone --depth 1 --branch "release/${CLANG_VER}.x" --filter=blob:none --sparse \
                    https://github.com/llvm/llvm-project.git "$SRC_DIR/llvm"
            fi
            git -C "$SRC_DIR/llvm" sparse-checkout set \
                cmake llvm/cmake llvm/utils/llvm-lit compiler-rt libcxx libcxxabi libunwind libc runtimes third-party
        fi
        log "Building MinGW-w64 + libc++ + compiler-rt sysroot for ${arch} (ninja llvm-clang)"
        ninja -C "$BDIR" -j "$JOBS" llvm-clang
        touch "$SYSROOT_DIR/.llvm-clang-toolchain-complete"
    else
        log "Sysroot already ready for ${arch}: $SYSROOT_DIR"
    fi
done

# Ensure baseline x86-64 llvm-wrapper symlinks/scripts & builtins are present
configure_arch "x86-64"
for req_bin in clang clang++ ld.lld x86_64-w64-mingw32-ar x86_64-w64-mingw32-strip x86_64-w64-mingw32-clang; do
    if [[ ! -e "$CLANG_ROOT/bin/$req_bin" ]]; then
        log "Refreshing llvm-wrapper symlinks ($req_bin missing)"
        ninja -C "$WORK_DIR/build-x86-64" -j "$JOBS" llvm-wrapper
        break
    fi
done

BUILTINS_A="$CLANG_ROOT/lib/clang/${CLANG_VER}/lib/x86_64-pc-windows-gnu/libclang_rt.builtins.a"
if [[ ! -f "$BUILTINS_A" ]]; then
    echo "ERROR: Missing compiler-rt builtins archive: $BUILTINS_A" >&2
    exit 1
fi

relocate_clang_symlinks "$CLANG_ROOT/bin"

CROSS_CLANG="$CLANG_ROOT/bin/x86_64-w64-mingw32-clang"
if [[ ! -x "$CROSS_CLANG" ]]; then
    echo "ERROR: Missing cross Clang compiler: $CROSS_CLANG" >&2
    exit 1
fi
if ! "$CROSS_CLANG" --version 2>&1 | python3 -c '
import re, sys
expected = sys.argv[1]
text = sys.stdin.read()
m = re.search(r"\bclang version\s+(\d+)", text)
if not m:
    print("ERROR: Could not parse cross Clang version output", file=sys.stderr)
    raise SystemExit(1)
if m.group(1) != expected:
    print(f"ERROR: Cross Clang major version {m.group(1)} does not match CLANG_VER {expected}", file=sys.stderr)
    raise SystemExit(1)
print(f"Cross Clang major version verified: {m.group(1)}")
' "$CLANG_VER"; then
    echo "ERROR: Failed to validate $CROSS_CLANG version." >&2
    exit 1
fi

# 3. Rust + targets + cargo-c
if [[ ! -x "$RUSTUP_DIR/.cargo/bin/cargo" ]]; then
    log "Installing Rust toolchain into $RUSTUP_DIR (ninja rustup)"
    ninja -C "$WORK_DIR/build-x86-64" -j "$JOBS" rustup
fi

export RUSTUP_HOME="$RUSTUP_DIR/.rustup"
export CARGO_HOME="$RUSTUP_DIR/.cargo"
export PATH="$CARGO_HOME/bin:$PATH"

log "Ensuring Rust toolchain $RUST_TOOLCHAIN and Windows GNU targets"
"$CARGO_HOME/bin/rustup" toolchain install "$RUST_TOOLCHAIN"
"$CARGO_HOME/bin/rustup" default "$RUST_TOOLCHAIN"
"$CARGO_HOME/bin/rustup" target add --toolchain "$RUST_TOOLCHAIN" x86_64-pc-windows-gnu x86_64-pc-windows-gnullvm

if [[ -z "$LOCK_RUST_TOOLCHAIN" ]]; then
    RUST_VERSION_LINE="$("$CARGO_HOME/bin/rustc" +nightly --version)"
    RUST_DATE="$(python3 -c '
import re, sys
m = re.search(r"\(([0-9a-f]{8,12}) (\d{4}-\d{2}-\d{2})\)", sys.argv[1])
if not m:
    raise SystemExit(f"ERROR: Could not identify the installed nightly Rust date: {sys.argv[1]}")
print(m.group(2))
' "$RUST_VERSION_LINE")"
    RUST_TOOLCHAIN="nightly-$RUST_DATE"
fi

if [[ ! -x "$CARGO_HOME/bin/cargo-cinstall" ]]; then
    log "Installing prebuilt cargo-c into $CARGO_HOME/bin"
    mkdir -p "$CARGO_HOME/bin"
    if ! curl -fsSL https://github.com/lu-zero/cargo-c/releases/latest/download/cargo-c-x86_64-unknown-linux-musl.tar.gz \
        | tar -xz -C "$CARGO_HOME/bin"; then
        log "Prebuilt cargo-c download failed; falling back to cargo install --locked cargo-c"
        "$CARGO_HOME/bin/cargo" install --locked cargo-c
    fi
fi

# 4. Upstream toolchain license & notice bundle + Metadata markers
stop_ci_heartbeat
python3 "$SCRIPT_DIR/bundle_toolchain_licenses.py" \
    --toolchain-dir "$OUT_DIR" \
    --work-dir "$WORK_DIR" \
    --fetch-upstream \
    --embed-into-subdirs \
    --strict
printf '%s\n' "$CLANG_VER" > "$OUT_DIR/clang-version.txt"
printf '%s\n' "$RECIPE_COMMIT" > "$OUT_DIR/recipe-commit.txt"
printf '%s\n' "$RUST_TOOLCHAIN" > "$OUT_DIR/rust-toolchain.txt"
CLANG_FULL_VERSION="$("$CLANG_ROOT/bin/clang" --version | sed -n 's/.*clang version \([0-9][0-9.]*\).*/\1/p' | head -n1)"
if [[ -z "$CLANG_FULL_VERSION" || "$CLANG_FULL_VERSION" != "${CLANG_VER}."* ]]; then
    echo "ERROR: Could not verify full Clang version '${CLANG_FULL_VERSION}' against major ${CLANG_VER}." >&2
    exit 1
fi
if [[ -n "$LOCK_CLANG_FULL_VERSION" && "$CLANG_FULL_VERSION" != "$LOCK_CLANG_FULL_VERSION" ]]; then
    echo "ERROR: Built Clang version $CLANG_FULL_VERSION does not match toolchain.lock.json ($LOCK_CLANG_FULL_VERSION)." >&2
    exit 1
fi
printf '%s\n' "$CLANG_FULL_VERSION" > "$OUT_DIR/clang-full-version.txt"
ACTUAL_LLVM_COMMIT="$LOCK_LLVM_COMMIT"
if git -C "$SRC_DIR" rev-parse --is-inside-work-tree >/dev/null 2>&1; then
    ACTUAL_LLVM_COMMIT="$(git -C "$SRC_DIR" rev-parse HEAD)"
elif git -C "$SRC_DIR/llvm" rev-parse --is-inside-work-tree >/dev/null 2>&1; then
    ACTUAL_LLVM_COMMIT="$(git -C "$SRC_DIR/llvm" rev-parse HEAD)"
fi
if [[ -n "$ACTUAL_LLVM_COMMIT" && ! "$ACTUAL_LLVM_COMMIT" =~ ^[0-9a-f]{40}$ ]]; then
    echo "ERROR: Invalid LLVM source commit recorded: $ACTUAL_LLVM_COMMIT" >&2
    exit 1
fi
printf '%s\n' "$ACTUAL_LLVM_COMMIT" > "$OUT_DIR/llvm-commit.txt"
date -u +%Y-%m-%dT%H:%M:%SZ > "$OUT_DIR/built-utc.txt"
if [[ -n "$LOCK_FILE" ]]; then
    printf '%s\n' "$LOCK_FINGERPRINT" > "$OUT_DIR/.toolchain-lock.sha256"
fi

log "Toolchain build complete:"
log "  CLANG_ROOT:  $CLANG_ROOT ($("$CLANG_ROOT/bin/clang" --version | head -n1))"
log "  SYSROOTS:    $OUT_DIR/sysroot-x86-64-v3 , $OUT_DIR/sysroot-x86-64"
log "  RUST:        $($CARGO_HOME/bin/cargo --version)"
log "  CARGO-C:     $($CARGO_HOME/bin/cargo-cinstall --version)"

if [[ "$CLEANUP" -eq 1 ]]; then
    log "Cleaning temporary work directory: $WORK_DIR"
    rm -rf "$WORK_DIR"
fi

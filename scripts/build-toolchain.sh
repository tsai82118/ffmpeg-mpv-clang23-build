#!/usr/bin/env bash
set -euo pipefail

# Clean-room MIT standalone builder for LLVM/Clang + Dual MinGW-w64 Sysroots
# (x86-64-v3 & x86-64) + compiler-rt (builtins + profile) + libc++ + cppwinrt
# + Rust + cargo-c. Standalone builder; no external build-recipe repo required.

export PATH="$HOME/.local/bin:/usr/local/bin:$PATH"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"

LLVM_REPO_URL="https://github.com/llvm/llvm-project.git"
MINGW_REPO_URL="https://github.com/mingw-w64/mingw-w64.git"
CPPWINRT_REPO_URL="https://github.com/microsoft/cppwinrt.git"
WINMD_URL="https://github.com/microsoft/windows-rs/raw/master/crates/libs/default/Windows.winmd"
CARGO_C_URL="https://github.com/lu-zero/cargo-c/releases/latest/download/cargo-c-x86_64-unknown-linux-musl.tar.gz"
TARGET_ARCH="x86_64-w64-mingw32"
RUST_TARGET_TRIPLE="x86_64-pc-windows-gnu"

OUT_DIR="/opt/toolchain"
WORK_DIR="/tmp/toolchain-work"
JOBS="$(nproc)"
SEED_CACHE_DIR=""
HEARTBEAT_INTERVAL="${CI_HEARTBEAT_INTERVAL:-90}"
CLEANUP=1
LOCK_FILE=""
TRACK_UPSTREAM=0
REQUESTED_CLANG_VER=""
REQUESTED_LLVM_REF=""
REQUESTED_MINGW_REF=""
ENABLE_CPPWINRT=1

show_help() {
cat <<'EOF'
Standalone LLVM/Clang + Dual MinGW-w64 Sysroots (x86-64-v3 & x86-64) + Rust Builder
===================================================================================

Usage:
  bash scripts/build-toolchain.sh [options]

Options:
  --out-dir <dir>           Destination toolchain directory           [/opt/toolchain]
  --work-dir <dir>          Temporary build workspace                 [/tmp/toolchain-work]
  --jobs <N>                Parallel ninja/make jobs                  [nproc]
  --seed-cache-dir <dir>    Optional folder with prebuilt .tar.zst    [none]
                            toolchain archives to skip compilation
  --use-lock <file>         Pin LLVM, Clang, MinGW-w64, and Rust from JSON lock
  --track-upstream          Follow upstream LLVM / MinGW-w64 / Rust
  --clang-version <N|latest> Target Clang major version or 'latest' stable tag
  --llvm-ref <ref>          Explicit llvm-project branch, tag, or 40-char SHA
  --mingw-ref <ref>         Explicit mingw-w64 branch, tag, or 40-char SHA [master]
  --no-cppwinrt             Skip building cppwinrt and WinRT headers
  --heartbeat <sec>         VM/sub-build monitor interval seconds     [90]
                            (0 disables background monitor)
  --no-cleanup              Keep --work-dir after completion
  -h, --help                Show this help and exit
EOF
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        --out-dir) OUT_DIR="$2"; shift 2 ;;
        --work-dir) WORK_DIR="$2"; shift 2 ;;
        --jobs) JOBS="$2"; shift 2 ;;
        --seed-cache-dir) SEED_CACHE_DIR="$2"; shift 2 ;;
        --clang-version) REQUESTED_CLANG_VER="$2"; shift 2 ;;
        --llvm-ref) REQUESTED_LLVM_REF="$2"; shift 2 ;;
        --mingw-ref) REQUESTED_MINGW_REF="$2"; shift 2 ;;
        --no-cppwinrt) ENABLE_CPPWINRT=0; shift ;;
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
if [[ -n "$LOCK_FILE" && ( -n "$REQUESTED_CLANG_VER" || -n "$REQUESTED_LLVM_REF" || -n "$REQUESTED_MINGW_REF" ) ]]; then
    echo "ERROR: --use-lock cannot be combined with --clang-version, --llvm-ref, or --mingw-ref." >&2
    exit 2
fi

validate_git_ref() {
    local ref="$1" label="$2"
    if [[ -z "$ref" ]]; then
        echo "ERROR: Empty ${label}." >&2
        exit 2
    fi
    if [[ ! "$ref" =~ ^[A-Za-z0-9._/-]{1,128}$ ]] \
        || [[ "$ref" == -* || "$ref" == /* || "$ref" == .* || "$ref" == */ || "$ref" == *. ]] \
        || [[ "$ref" == *..* || "$ref" == *//* || "$ref" == *'@{'* || "$ref" == *.lock* ]]; then
        echo "ERROR: Invalid ${label} '${ref}'." >&2
        exit 2
    fi
}

LOCK_LLVM_COMMIT=""
LOCK_MINGW_COMMIT=""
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
    "mingw_commit": str(data.get("mingw_commit", "")).lower(),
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
if fields["mingw_commit"] and not re.fullmatch(r"[0-9a-f]{40}", fields["mingw_commit"]):
    raise SystemExit("ERROR: toolchain lock mingw_commit must be a full 40-character SHA when present")
print("\n".join(fields[k] for k in ("clang_version", "clang_full_version", "llvm_commit", "rust_toolchain", "mingw_commit")))
PY_LOCK
)" || exit 2
    mapfile -t LOCK_FIELDS <<< "$LOCK_LINES"
    LOCK_CLANG_VER="${LOCK_FIELDS[0]}"
    LOCK_CLANG_FULL_VERSION="${LOCK_FIELDS[1]}"
    LOCK_LLVM_COMMIT="${LOCK_FIELDS[2]}"
    LOCK_RUST_TOOLCHAIN="${LOCK_FIELDS[3]}"
    LOCK_MINGW_COMMIT="${LOCK_FIELDS[4]:-}"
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

resolve_latest_llvm_tag() {
    git ls-remote --tags --refs "$LLVM_REPO_URL" | python3 -c '
import re, sys
pat = re.compile(r"^refs/tags/llvmorg-(\d+)\.(\d+)\.(\d+)$")
versions = set()
for line in sys.stdin:
    parts = line.split()
    if len(parts) != 2:
        continue
    m = pat.fullmatch(parts[1])
    if m:
        versions.add(tuple(int(x) for x in m.groups()))
if not versions:
    raise SystemExit("ERROR: No stable llvmorg-X.Y.Z tags found upstream.")
latest = sorted(versions)[-1]
print(f"{latest[0]} llvmorg-{latest[0]}.{latest[1]}.{latest[2]}")
'
}

fetch_sparse_llvm() {
    local dest="$1" ref="$2"
    rm -rf "$dest"
    mkdir -p "$dest"
    git -C "$dest" init
    git -C "$dest" remote add origin "$LLVM_REPO_URL"
    git -C "$dest" sparse-checkout init --cone
    git -C "$dest" sparse-checkout set \
        cmake llvm clang lld compiler-rt libcxx libcxxabi libunwind runtimes third-party
    git -C "$dest" fetch --depth 1 --filter=blob:none origin "$ref"
    git -C "$dest" checkout --detach FETCH_HEAD
}

fetch_mingw_src() {
    local dest="$1" ref="$2"
    rm -rf "$dest"
    mkdir -p "$dest"
    git -C "$dest" init
    git -C "$dest" remote add origin "$MINGW_REPO_URL"
    git -C "$dest" fetch --depth 1 --filter=blob:none origin "$ref"
    git -C "$dest" checkout --detach FETCH_HEAD
}

install_cross_wrappers() {
    local arch="$1" sysroot="$2" clang_root="$3"
    local bdir="$clang_root/bin"
    mkdir -p "$bdir" "$sysroot/lib"

    local pair src dst
    for pair in \
        "llvm-ar:${TARGET_ARCH}-ar" \
        "llvm-ar:${TARGET_ARCH}-llvm-ar" \
        "llvm-ar:${TARGET_ARCH}-ranlib" \
        "llvm-ar:${TARGET_ARCH}-llvm-ranlib" \
        "llvm-ar:${TARGET_ARCH}-dlltool" \
        "llvm-objcopy:${TARGET_ARCH}-objcopy" \
        "llvm-objcopy:${TARGET_ARCH}-strip" \
        "llvm-size:${TARGET_ARCH}-size" \
        "llvm-strings:${TARGET_ARCH}-strings" \
        "llvm-nm:${TARGET_ARCH}-nm" \
        "llvm-readelf:${TARGET_ARCH}-readelf" \
        "llvm-rc:${TARGET_ARCH}-windres" \
        "llvm-addr2line:${TARGET_ARCH}-addr2line"; do
        src="${pair%%:*}"
        dst="${pair#*:}"
        ln -sfn "$src" "$bdir/$dst"
    done

    local pkgconf_bin
    pkgconf_bin="$(command -v pkgconf || command -v pkg-config || true)"
    if [[ -n "$pkgconf_bin" ]]; then
        ln -sfn "$pkgconf_bin" "$bdir/${TARGET_ARCH}-pkg-config"
        ln -sfn "$pkgconf_bin" "$bdir/${TARGET_ARCH}-pkgconf"
    fi

    local compiler clang_compiler driver_mode linker
    for compiler in clang++ g++ c++ clang gcc as; do
        driver_mode=""
        linker=""
        if [[ "$compiler" == "g++" || "$compiler" == "c++" ]]; then
            clang_compiler="clang++"
            driver_mode="--driver-mode=g++ -pthread"
        elif [[ "$compiler" == "clang++" ]]; then
            clang_compiler="clang++"
            driver_mode="--driver-mode=g++"
            linker="-lc++abi"
        else
            clang_compiler="clang"
        fi
        cat > "$bdir/${TARGET_ARCH}-${compiler}" <<WRAP_EOF
#!/usr/bin/env bash
PROG="${clang_root}/bin/${clang_compiler}"
FLAGS="-target ${RUST_TARGET_TRIPLE} ${driver_mode} --sysroot ${sysroot} -fuse-ld=lld --ld-path=${TARGET_ARCH}-ld -Wno-unused-command-line-argument"
ARCH_FLAGS="-march=${arch} -mtune=generic"
SKIP_OPT=""
CLANG_GC=""
LTO_FLAGS=""
OPT_FLAGS=""
if [[ "\${CONF:-}" == "1" ]]; then
    SKIP_OPT="-g0 -O0 -fno-lto -fno-data-sections -fno-function-sections"
else
    OPT_FLAGS="-O3 -mguard=cf"
    if [[ "\${GC:-1}" != "0" ]]; then
        CLANG_GC="-fdata-sections -ffunction-sections"
    fi
    if [[ "\${LTO:-1}" != "0" ]]; then
        LTO_FLAGS="-flto=thin"
    fi
fi
exec "\$PROG" \$LTO_FLAGS \$ARCH_FLAGS "\$@" \$FLAGS \$OPT_FLAGS \$CLANG_GC ${linker} \$SKIP_OPT
WRAP_EOF
        chmod 755 "$bdir/${TARGET_ARCH}-${compiler}"
    done

    cat > "$bdir/${TARGET_ARCH}-ld" <<LD_EOF
#!/usr/bin/env bash
PROG="${clang_root}/bin/ld.lld"
FLAGS="-m i386pep --thinlto-cache-dir=${sysroot}/thinlto --thinlto-cache-policy=cache_size_bytes=1g:prune_interval=1m"
SKIP_OPT=""
LLD_GC=""
if [[ "\${CONF:-}" == "1" ]]; then
    SKIP_OPT="-O0 --lto-O0 --lto-CGO0 --no-gc-sections --no-guard-cf --build-id=none"
else
    FLAGS="\$FLAGS -O3 --lto-O3 --lto-CGO3 -s -Xlink=-release --no-guard-longjmp --guard-cf"
    if [[ "\${GC:-1}" != "0" ]]; then
        LLD_GC="--gc-sections --icf=safe"
    fi
    if [[ "\${PDB:-}" == "1" ]]; then
        FLAGS="\$FLAGS --pdb="
    fi
fi
exec "\$PROG" "\$@" \$FLAGS \$LLD_GC \$SKIP_OPT
LD_EOF
    chmod 755 "$bdir/${TARGET_ARCH}-ld"
}

mkdir -p "$OUT_DIR" "$WORK_DIR"
if [[ -z "$LOCK_FILE" ]]; then
    rm -f "$OUT_DIR/.toolchain-lock.sha256"
fi
SRC_DIR="$WORK_DIR/src"
RUSTUP_DIR="$OUT_DIR/rustup"
mkdir -p "$SRC_DIR" "$RUSTUP_DIR"

# Resolve target LLVM ref, Clang major version, and MinGW-w64 ref
CLANG_VER=""
LLVM_REF=""
MINGW_REF=""
if [[ -n "$LOCK_FILE" ]]; then
    CLANG_VER="$LOCK_CLANG_VER"
    LLVM_REF="$LOCK_LLVM_COMMIT"
    if [[ -n "$LOCK_MINGW_COMMIT" ]]; then
        MINGW_REF="$LOCK_MINGW_COMMIT"
    else
        MINGW_REF="master"
        log "NOTE: Lockfile has no mingw_commit; falling back to mingw-w64 master."
    fi
else
    MINGW_REF="${REQUESTED_MINGW_REF:-master}"
    validate_git_ref "$MINGW_REF" "mingw-ref"
    if [[ "$REQUESTED_CLANG_VER" == "latest" ]]; then
        read -r RESOLVED_MAJOR RESOLVED_TAG < <(resolve_latest_llvm_tag)
        CLANG_VER="$RESOLVED_MAJOR"
        LLVM_REF="${REQUESTED_LLVM_REF:-$RESOLVED_TAG}"
        log "Resolved latest stable LLVM tag: $RESOLVED_TAG (Clang $CLANG_VER)"
    elif [[ -n "$REQUESTED_CLANG_VER" ]]; then
        if [[ ! "$REQUESTED_CLANG_VER" =~ ^[0-9]{1,3}$ ]]; then
            echo "ERROR: Invalid --clang-version '${REQUESTED_CLANG_VER}' (expected 1-3 decimal digits or 'latest')." >&2
            exit 2
        fi
        CLANG_VER="$REQUESTED_CLANG_VER"
        LLVM_REF="${REQUESTED_LLVM_REF:-release/${CLANG_VER}.x}"
    elif [[ -n "$REQUESTED_LLVM_REF" ]]; then
        LLVM_REF="$REQUESTED_LLVM_REF"
        if [[ "$LLVM_REF" =~ ^llvmorg-([0-9]{1,3})\. ]]; then
            CLANG_VER="${BASH_REMATCH[1]}"
        elif [[ "$LLVM_REF" =~ ^release/([0-9]{1,3})\.x$ ]]; then
            CLANG_VER="${BASH_REMATCH[1]}"
        fi
    else
        if [[ -f "$REPO_ROOT/toolchain.lock.json" ]]; then
            CLANG_VER="$(python3 - "$REPO_ROOT/toolchain.lock.json" <<'PY_DEF_VER'
import json, sys
from pathlib import Path
try:
    d = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    print(str(d.get("clang_version", "")).strip())
except Exception:
    print("")
PY_DEF_VER
)"
        fi
        CLANG_VER="${CLANG_VER:-23}"
        LLVM_REF="release/${CLANG_VER}.x"
    fi
    validate_git_ref "$LLVM_REF" "llvm-ref"
fi

# If --llvm-ref was e.g. 'main' or a 40-char SHA without --clang-version, clone first to read LLVM_VERSION_MAJOR.
LLVM_SRC="$SRC_DIR/llvm"
if [[ -z "$CLANG_VER" ]]; then
    log "Sparse-cloning llvm-project at $LLVM_REF to detect LLVM major version"
    fetch_sparse_llvm "$LLVM_SRC" "$LLVM_REF"
    CLANG_VER="$(sed -n 's/^[[:space:]]*set(LLVM_VERSION_MAJOR[[:space:]]*\([0-9]\{1,3\}\)).*/\1/p' "$LLVM_SRC/cmake/Modules/LLVMVersion.cmake" | head -n1)"
fi

if [[ ! "$CLANG_VER" =~ ^[0-9]{1,3}$ ]]; then
    echo "ERROR: Invalid Clang major version '${CLANG_VER}' (expected 1-3 decimal digits)." >&2
    exit 1
fi

RUST_TOOLCHAIN="${LOCK_RUST_TOOLCHAIN:-nightly}"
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

log "Standalone MIT builder | clang_version: $CLANG_VER | llvm_ref: $LLVM_REF | mingw_ref: $MINGW_REF | jobs: $JOBS"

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

MIMALLOC_SO=""
if [[ -f "/usr/lib/x86_64-linux-gnu/libmimalloc.so.2" ]]; then
    MIMALLOC_SO="/usr/lib/x86_64-linux-gnu/libmimalloc.so.2"
elif [[ -f "/usr/lib/libmimalloc.so" ]]; then
    MIMALLOC_SO="/usr/lib/libmimalloc.so"
fi

start_ci_heartbeat "$WORK_DIR" "$HEARTBEAT_INTERVAL" "toolchain"

# 1. Fetch LLVM/Clang source & build Host LLVM/Clang + LLD
if [[ ! -d "$LLVM_SRC/llvm" ]]; then
    log "Sparse-cloning llvm-project at $LLVM_REF"
    fetch_sparse_llvm "$LLVM_SRC" "$LLVM_REF"
fi
ACTUAL_LLVM_COMMIT="$(git -C "$LLVM_SRC" rev-parse HEAD)"
if [[ ! "$ACTUAL_LLVM_COMMIT" =~ ^[0-9a-f]{40}$ ]]; then
    echo "ERROR: Invalid LLVM source commit recorded: $ACTUAL_LLVM_COMMIT" >&2
    exit 1
fi

if [[ ! -x "$CLANG_ROOT/bin/clang" || ! -x "$CLANG_ROOT/bin/clang++" || ! -x "$CLANG_ROOT/bin/ld.lld" ]]; then
    log "Building host LLVM/Clang ${CLANG_VER} + LLD from $ACTUAL_LLVM_COMMIT"
    LLVM_BUILD="$WORK_DIR/build-llvm-host"
    rm -rf "$LLVM_BUILD"
    mkdir -p "$LLVM_BUILD"
    LD_PRELOAD_ARGS=()
    [[ -n "$MIMALLOC_SO" ]] && LD_PRELOAD_ARGS=(env "LD_PRELOAD=$MIMALLOC_SO")
    cmake -S "$LLVM_SRC/llvm" -B "$LLVM_BUILD" -G Ninja \
        -DCMAKE_BUILD_TYPE=Release \
        -DCMAKE_INSTALL_PREFIX="$CLANG_ROOT" \
        -DCMAKE_C_COMPILER=clang \
        -DCMAKE_CXX_COMPILER=clang++ \
        -DCMAKE_CXX_STANDARD=20 \
        -DCMAKE_CXX_SCAN_FOR_MODULES=OFF \
        -DCMAKE_CXX_COMPILER_CLANG_SCAN_DEPS=OFF \
        -DCMAKE_BUILD_WITH_INSTALL_RPATH=OFF \
        -DLLVM_INSTALL_TOOLCHAIN_ONLY=ON \
        -DLLVM_TARGETS_TO_BUILD="X86;NVPTX" \
        -DLLVM_ENABLE_PROJECTS="clang;lld" \
        -DLLVM_ENABLE_ASSERTIONS=OFF \
        -DLLVM_ENABLE_LIBCXX=ON \
        -DLLVM_ENABLE_LLD=ON \
        -DLLVM_ENABLE_PIC=OFF \
        -DLLVM_ENABLE_UNWIND_TABLES=OFF \
        -DLLVM_ENABLE_LIBXML2=OFF \
        -DLLVM_ENABLE_LIBEDIT=OFF \
        -DLLVM_ENABLE_LIBPFM=OFF \
        -DLLVM_ENABLE_LTO=OFF \
        -DCLANG_ENABLE_STATIC_ANALYZER=OFF \
        -DCLANG_ENABLE_ARCMT=OFF \
        -DLLVM_INCLUDE_TESTS=OFF \
        -DLLVM_INCLUDE_EXAMPLES=OFF \
        -DLLVM_INCLUDE_DOCS=OFF \
        -DCLANG_INCLUDE_DOCS=OFF \
        -DLLVM_ENABLE_OCAMLDOC=OFF \
        -DLLVM_ENABLE_TELEMETRY=OFF \
        -DLLVM_INCLUDE_UTILS=OFF \
        -DLLVM_INCLUDE_RUNTIMES=OFF \
        -DLLVM_BUILD_RUNTIMES=OFF \
        -DLLVM_INCLUDE_BENCHMARKS=OFF \
        -DCLANG_DEFAULT_RTLIB=compiler-rt \
        -DCLANG_DEFAULT_UNWINDLIB=libunwind \
        -DCLANG_DEFAULT_CXX_STDLIB=libc++ \
        -DCLANG_DEFAULT_LINKER=lld \
        -DLLD_DEFAULT_LD_LLD_IS_MINGW=ON \
        -DLLVM_LINK_LLVM_DYLIB=OFF \
        -DLLVM_BUILD_LLVM_DYLIB=OFF \
        -DBUILD_SHARED_LIBS=OFF \
        -DLLVM_TOOL_LLVM_DRIVER_BUILD=ON \
        -DCLANG_TOOL_CLANG_SCAN_DEPS_BUILD=ON \
        -DCMAKE_C_FLAGS="-g0 -ftls-model=local-exec" \
        -DCMAKE_CXX_FLAGS="-g0 -ftls-model=local-exec" \
        -DCMAKE_EXE_LINKER_FLAGS="-fuse-ld=lld -Wl,-s -Wl,--icf=all" \
        -DLLVM_TOOLCHAIN_TOOLS="llvm-driver;llvm-ar;llvm-ranlib;llvm-objdump;llvm-rc;llvm-cvtres;llvm-nm;llvm-strings;llvm-readobj;llvm-dlltool;llvm-pdbutil;llvm-objcopy;llvm-strip;llvm-cov;llvm-profdata;llvm-addr2line;llvm-symbolizer;llvm-windres;llvm-ml;llvm-readelf;llvm-size;llvm-config"
    "${LD_PRELOAD_ARGS[@]}" ninja -C "$LLVM_BUILD" -j "$JOBS"
    ninja -C "$LLVM_BUILD" -j "$JOBS" install
    rm -rf "$LLVM_BUILD"
else
    log "Using existing host LLVM/Clang ${CLANG_VER}: $("$CLANG_ROOT/bin/clang" --version | head -n1)"
fi

relocate_clang_symlinks "$CLANG_ROOT/bin"
export PATH="$CLANG_ROOT/bin:$PATH"

# 2. Fetch MinGW-w64 source & build host gendef + widl
MINGW_SRC="$SRC_DIR/mingw-w64"
ACTUAL_MINGW_COMMIT="$LOCK_MINGW_COMMIT"
sysroot_ready() {
    local sysroot="$1"
    [[ -f "$sysroot/.llvm-clang-toolchain-complete" ]] \
        && [[ -f "$sysroot/lib/libc++.a" ]] \
        && [[ -f "$sysroot/lib/libstdc++.a" ]] \
        && [[ -f "$sysroot/lib/libwinpthread.a" ]] \
        && [[ -f "$CLANG_ROOT/lib/clang/${CLANG_VER}/lib/${RUST_TARGET_TRIPLE}/libclang_rt.builtins.a" ]]
}

NEED_SYSROOTS=0
for arch in x86-64-v3 x86-64; do
    if ! sysroot_ready "$OUT_DIR/sysroot-${arch}"; then
        NEED_SYSROOTS=1
        break
    fi
done

if [[ "$NEED_SYSROOTS" -eq 1 || ! -x "$CLANG_ROOT/bin/gendef" || ! -x "$CLANG_ROOT/bin/${TARGET_ARCH}-widl" ]]; then
    if [[ ! -d "$MINGW_SRC/mingw-w64-headers" ]]; then
        log "Cloning mingw-w64 at $MINGW_REF"
        fetch_mingw_src "$MINGW_SRC" "$MINGW_REF"
    fi
    ACTUAL_MINGW_COMMIT="$(git -C "$MINGW_SRC" rev-parse HEAD)"
    if [[ ! "$ACTUAL_MINGW_COMMIT" =~ ^[0-9a-f]{40}$ ]]; then
        echo "ERROR: Invalid MinGW-w64 source commit recorded: $ACTUAL_MINGW_COMMIT" >&2
        exit 1
    fi
fi

if [[ ! -x "$CLANG_ROOT/bin/gendef" ]]; then
    log "Building host gendef"
    GENDEF_BUILD="$WORK_DIR/build-gendef"
    rm -rf "$GENDEF_BUILD"
    mkdir -p "$GENDEF_BUILD"
    (
        cd "$GENDEF_BUILD"
        "$MINGW_SRC/mingw-w64-tools/gendef/configure" --prefix="$CLANG_ROOT"
        make -j "$JOBS"
        make install-strip
    )
    rm -rf "$GENDEF_BUILD"
fi

if [[ ! -x "$CLANG_ROOT/bin/${TARGET_ARCH}-widl" ]]; then
    log "Building host widl"
    WIDL_BUILD="$WORK_DIR/build-widl"
    rm -rf "$WIDL_BUILD"
    mkdir -p "$WIDL_BUILD"
    (
        cd "$WIDL_BUILD"
        "$MINGW_SRC/mingw-w64-tools/widl/configure" --prefix="$CLANG_ROOT" --target="$TARGET_ARCH"
        make -j "$JOBS"
        make install-strip
    )
    rm -rf "$WIDL_BUILD"
fi

# Optionally build host cppwinrt once and fetch Windows.winmd (needed by mpv SMTC)
CPPWINRT_SRC="$SRC_DIR/cppwinrt"
WINMD_FILE="$WORK_DIR/cppwinrt/Windows.winmd"
if [[ "$ENABLE_CPPWINRT" -eq 1 && "$NEED_SYSROOTS" -eq 1 ]]; then
    if [[ ! -x "$CLANG_ROOT/bin/cppwinrt" ]]; then
        log "Cloning and building host cppwinrt"
        rm -rf "$CPPWINRT_SRC"
        git clone --depth 1 "$CPPWINRT_REPO_URL" "$CPPWINRT_SRC"
        CPPWINRT_BUILD="$WORK_DIR/build-cppwinrt"
        rm -rf "$CPPWINRT_BUILD"
        cmake -S "$CPPWINRT_SRC" -B "$CPPWINRT_BUILD" -G Ninja \
            -DCMAKE_BUILD_TYPE=Release \
            -DBUILD_SHARED_LIBS=OFF \
            -DCMAKE_INSTALL_PREFIX="$CLANG_ROOT" \
            -DCMAKE_C_COMPILER=clang \
            -DCMAKE_CXX_COMPILER=clang++
        ninja -C "$CPPWINRT_BUILD" -j "$JOBS"
        ninja -C "$CPPWINRT_BUILD" -j "$JOBS" install
        rm -rf "$CPPWINRT_BUILD"
    fi
    if [[ ! -s "$WINMD_FILE" ]]; then
        mkdir -p "$(dirname "$WINMD_FILE")"
        log "Downloading Windows.winmd for cppwinrt headers"
        curl -fsSL --proto '=https' --proto-redir '=https' --tlsv1.2 --retry 3 --retry-delay 2 \
            -o "$WINMD_FILE" "$WINMD_URL"
    fi
fi

# 3. Dual sysroots: build x86-64-v3 FIRST and x86-64 SECOND so shared
# compiler-rt builtins and profile runtime in CLANG_ROOT remain baseline x86-64 compatible.
CRT_AUTORECONF_DONE=0
RES_DIR="$(CCACHE_DISABLE=1 "$CLANG_ROOT/bin/clang" --print-resource-dir)"
for arch in x86-64-v3 x86-64; do
    SYSROOT_DIR="$OUT_DIR/sysroot-${arch}"
    mkdir -p "$SYSROOT_DIR"
    install_cross_wrappers "$arch" "$SYSROOT_DIR" "$CLANG_ROOT"
    if sysroot_ready "$SYSROOT_DIR"; then
        log "Sysroot already ready for ${arch}: $SYSROOT_DIR"
        continue
    fi

    log "Building MinGW-w64 + compiler-rt builtins + libc++ + winpthreads sysroot for ${arch}"

    # 3a. mingw-w64-headers
    HDR_BUILD="$WORK_DIR/build-mingw-headers-${arch}"
    rm -rf "$HDR_BUILD"
    mkdir -p "$HDR_BUILD"
    (
        cd "$HDR_BUILD"
        "$MINGW_SRC/mingw-w64-headers/configure" \
            --host="$TARGET_ARCH" \
            --prefix="$SYSROOT_DIR" \
            --enable-sdk=all \
            --enable-idl \
            --with-default-msvcrt=ucrt
        make -j "$JOBS" install-strip
    )
    rm -rf "$HDR_BUILD"

    # 3b. mingw-w64-crt (with Control Flow Guard enabled)
    if [[ "$CRT_AUTORECONF_DONE" -eq 0 ]]; then
        (cd "$MINGW_SRC/mingw-w64-crt" && autoreconf -fi)
        CRT_AUTORECONF_DONE=1
    fi
    CRT_BUILD="$WORK_DIR/build-mingw-crt-${arch}"
    rm -rf "$CRT_BUILD"
    mkdir -p "$CRT_BUILD"
    (
        cd "$CRT_BUILD"
        CONF=1 CC="${TARGET_ARCH}-clang" AR="${TARGET_ARCH}-ar" RANLIB="${TARGET_ARCH}-ranlib" \
            DLLTOOL="${TARGET_ARCH}-dlltool" LD="${TARGET_ARCH}-ld" AS="${TARGET_ARCH}-as" \
            "$MINGW_SRC/mingw-w64-crt/configure" \
            --host="$TARGET_ARCH" \
            --prefix="$SYSROOT_DIR" \
            --with-sysroot="$SYSROOT_DIR" \
            --with-default-msvcrt=ucrt \
            --disable-lib32 \
            --enable-lib64 \
            --enable-cfguard
        LTO=0 GC=0 make -j "$JOBS"
        LTO=0 GC=0 make -j "$JOBS" install
    )
    rm -rf "$CRT_BUILD"

    # 3c. compiler-rt builtins
    BUILTINS_BUILD="$WORK_DIR/build-compiler-rt-builtins-${arch}"
    rm -rf "$BUILTINS_BUILD"
    CONF=1 cmake -S "$LLVM_SRC/compiler-rt/lib/builtins" -B "$BUILTINS_BUILD" -G Ninja \
        -DCMAKE_BUILD_TYPE=Release \
        -DCMAKE_INSTALL_PREFIX="$CLANG_ROOT/lib/clang/${CLANG_VER}" \
        -DCMAKE_C_COMPILER="${TARGET_ARCH}-clang" \
        -DCMAKE_CXX_COMPILER="${TARGET_ARCH}-clang++" \
        -DCMAKE_SYSTEM_NAME=Windows \
        -DCMAKE_AR="$CLANG_ROOT/bin/llvm-ar" \
        -DCMAKE_RANLIB="$CLANG_ROOT/bin/llvm-ranlib" \
        -DCMAKE_C_COMPILER_WORKS=1 \
        -DCMAKE_CXX_COMPILER_WORKS=1 \
        -DCMAKE_C_COMPILER_TARGET="$RUST_TARGET_TRIPLE" \
        -DCOMPILER_RT_DEFAULT_TARGET_ONLY=TRUE \
        -DCOMPILER_RT_USE_BUILTINS_LIBRARY=TRUE \
        -DCOMPILER_RT_BUILD_BUILTINS=TRUE \
        -DCOMPILER_RT_INCLUDE_TESTS=FALSE \
        -DCOMPILER_RT_EXCLUDE_ATOMIC_BUILTIN=FALSE \
        -DLLVM_ENABLE_PER_TARGET_RUNTIME_DIR=TRUE \
        -DCMAKE_FIND_ROOT_PATH="$SYSROOT_DIR" \
        -DCMAKE_FIND_ROOT_PATH_MODE_INCLUDE=ONLY \
        -DCMAKE_FIND_ROOT_PATH_MODE_PACKAGE=ONLY \
        -DSANITIZER_CXX_ABI=libc++
    LTO=0 ninja -C "$BUILTINS_BUILD" -j "$JOBS"
    LTO=0 ninja -C "$BUILTINS_BUILD" -j "$JOBS" install
    rm -rf "$BUILTINS_BUILD"

    # 3d. libunwind + libc++abi + libc++ (static, Win32 threads)
    LIBCXX_BUILD="$WORK_DIR/build-libcxx-${arch}"
    rm -rf "$LIBCXX_BUILD"
    CONF=1 cmake -S "$LLVM_SRC/runtimes" -B "$LIBCXX_BUILD" -G Ninja \
        -DCMAKE_BUILD_TYPE=Release \
        -DCMAKE_INSTALL_PREFIX="$SYSROOT_DIR" \
        -DCMAKE_C_COMPILER="${TARGET_ARCH}-clang" \
        -DCMAKE_CXX_COMPILER="${TARGET_ARCH}-clang++" \
        -DCMAKE_SYSTEM_NAME=Windows \
        -DCMAKE_AR="$CLANG_ROOT/bin/llvm-ar" \
        -DCMAKE_RANLIB="$CLANG_ROOT/bin/llvm-ranlib" \
        -DCMAKE_C_COMPILER_WORKS=1 \
        -DCMAKE_CXX_COMPILER_WORKS=1 \
        -DCMAKE_C_COMPILER_TARGET="$RUST_TARGET_TRIPLE" \
        -DCMAKE_CXX_COMPILER_TARGET="$RUST_TARGET_TRIPLE" \
        -DLLVM_ENABLE_RUNTIMES="libunwind;libcxxabi;libcxx" \
        -DLIBUNWIND_USE_COMPILER_RT=TRUE \
        -DLIBUNWIND_ENABLE_SHARED=OFF \
        -DLIBUNWIND_ENABLE_STATIC=ON \
        -DLIBCXX_USE_COMPILER_RT=ON \
        -DLIBCXX_ENABLE_SHARED=OFF \
        -DLIBCXX_ENABLE_STATIC=ON \
        -DLIBCXX_ENABLE_STATIC_ABI_LIBRARY=TRUE \
        -DLIBCXX_CXX_ABI=libcxxabi \
        -DLIBCXX_LIBDIR_SUFFIX="" \
        -DLIBCXX_INCLUDE_TESTS=FALSE \
        -DLIBCXXABI_INCLUDE_TESTS=FALSE \
        -DLIBUNWIND_INCLUDE_TESTS=FALSE \
        -DLIBCXX_ENABLE_ABI_LINKER_SCRIPT=FALSE \
        -DLIBCXX_HAS_WIN32_THREAD_API=ON \
        -DLIBCXXABI_HAS_WIN32_THREAD_API=ON \
        -DLIBCXXABI_USE_COMPILER_RT=ON \
        -DLIBCXXABI_USE_LLVM_UNWINDER=ON \
        -DLIBCXXABI_ENABLE_SHARED=OFF \
        -DLIBCXXABI_LIBDIR_SUFFIX=""
    LTO=0 ninja -C "$LIBCXX_BUILD" -j "$JOBS"
    LTO=0 ninja -C "$LIBCXX_BUILD" -j "$JOBS" install
    cp -f "$SYSROOT_DIR/lib/libc++.a" "$SYSROOT_DIR/lib/libstdc++.a"
    rm -rf "$LIBCXX_BUILD"

    # 3e. winpthreads (static)
    WP_BUILD="$WORK_DIR/build-winpthreads-${arch}"
    rm -rf "$WP_BUILD"
    mkdir -p "$WP_BUILD"
    (
        cd "$WP_BUILD"
        CONF=1 CC="${TARGET_ARCH}-clang" AR="${TARGET_ARCH}-ar" RANLIB="${TARGET_ARCH}-ranlib" \
            DLLTOOL="${TARGET_ARCH}-dlltool" LD="${TARGET_ARCH}-ld" AS="${TARGET_ARCH}-as" \
            "$MINGW_SRC/mingw-w64-libraries/winpthreads/configure" \
            --host="$TARGET_ARCH" \
            --prefix="$SYSROOT_DIR" \
            --disable-shared \
            --enable-static
        LTO=0 GC=0 make -j "$JOBS"
        LTO=0 GC=0 make -j "$JOBS" install
    )
    rm -rf "$WP_BUILD"

    # 3f. WinRT headers for mpv SMTC support
    if [[ "$ENABLE_CPPWINRT" -eq 1 ]]; then
        log "Generating cppwinrt headers into $SYSROOT_DIR/include"
        "$CLANG_ROOT/bin/cppwinrt" -input "$WINMD_FILE" -output "$SYSROOT_DIR/include/"
    fi

    touch "$SYSROOT_DIR/.llvm-clang-toolchain-complete"
done

# 3g. Prebuild compiler-rt profile runtime on baseline x86-64 sysroot and install to both paths
PROFILE_WIN_PATH="${RES_DIR}/lib/windows/libclang_rt.profile-x86_64.a"
PROFILE_GNU_PATH="${RES_DIR}/lib/${RUST_TARGET_TRIPLE}/libclang_rt.profile.a"
if [[ ! -f "$PROFILE_WIN_PATH" || ! -f "$PROFILE_GNU_PATH" ]]; then
    log "Prebuilding libclang_rt.profile runtime (baseline x86-64)"
    PROF_BUILD="$WORK_DIR/build-compiler-rt-profile"
    rm -rf "$PROF_BUILD"
    CONF=1 LTO=0 cmake -S "$LLVM_SRC/compiler-rt" -B "$PROF_BUILD" -G Ninja \
        -DCMAKE_BUILD_TYPE=Release \
        -DCMAKE_SYSTEM_NAME=Windows \
        -DCMAKE_C_COMPILER="${TARGET_ARCH}-clang" \
        -DCMAKE_CXX_COMPILER="${TARGET_ARCH}-clang++" \
        -DCMAKE_AR="$CLANG_ROOT/bin/llvm-ar" \
        -DCMAKE_RANLIB="$CLANG_ROOT/bin/llvm-ranlib" \
        -DCMAKE_FIND_ROOT_PATH="$OUT_DIR/sysroot-x86-64" \
        -DCMAKE_C_COMPILER_TARGET="$RUST_TARGET_TRIPLE" \
        -DCMAKE_CXX_COMPILER_TARGET="$RUST_TARGET_TRIPLE" \
        -DCMAKE_ASM_COMPILER_TARGET="$RUST_TARGET_TRIPLE" \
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
        -DCOMPILER_RT_BUILD_PROFILE=ON
    LTO=0 GC=0 ninja -C "$PROF_BUILD" -j "$JOBS" profile
    BUILT_PROFILE_RT="$(find "$PROF_BUILD" -type f -name 'libclang_rt.profile*.a' | head -n1 || true)"
    if [[ -z "$BUILT_PROFILE_RT" || ! -f "$BUILT_PROFILE_RT" ]]; then
        echo "ERROR: libclang_rt.profile archive not produced by compiler-rt build." >&2
        exit 1
    fi
    mkdir -p "$(dirname "$PROFILE_WIN_PATH")" "$(dirname "$PROFILE_GNU_PATH")"
    cp -f "$BUILT_PROFILE_RT" "$PROFILE_WIN_PATH"
    cp -f "$BUILT_PROFILE_RT" "$PROFILE_GNU_PATH"
    rm -rf "$PROF_BUILD"
    log "Installed profile runtime to $PROFILE_WIN_PATH and $PROFILE_GNU_PATH"
fi

BUILTINS_A="$CLANG_ROOT/lib/clang/${CLANG_VER}/lib/${RUST_TARGET_TRIPLE}/libclang_rt.builtins.a"
if [[ ! -f "$BUILTINS_A" ]]; then
    echo "ERROR: Missing compiler-rt builtins archive: $BUILTINS_A" >&2
    exit 1
fi

relocate_clang_symlinks "$CLANG_ROOT/bin"

CROSS_CLANG="$CLANG_ROOT/bin/${TARGET_ARCH}-clang"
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

# 4. Cross-compile + CFG + PGO-profile link smoke tests (baseline x86-64)
log "Running cross-compile C, C++, CFG, and PGO-profile link smoke tests"
SMOKE_DIR="$WORK_DIR/smoke"
rm -rf "$SMOKE_DIR"
mkdir -p "$SMOKE_DIR"
cat > "$SMOKE_DIR/smoke.c" <<'SMOKE_C'
#include <stdio.h>
int main(void) { volatile int s = 0; for (int i = 0; i < 10; ++i) s += i; return s == 45 ? 0 : 1; }
SMOKE_C
cat > "$SMOKE_DIR/smoke.cpp" <<'SMOKE_CPP'
#include <thread>
#include <vector>
int main() { std::vector<int> v{1, 2, 3}; int out = 0; std::thread t([&]{ out = v[2]; }); t.join(); return out == 3 ? 0 : 1; }
SMOKE_CPP
LTO=0 "$CROSS_CLANG" -mguard=cf "$SMOKE_DIR/smoke.c" -Wl,--guard-cf -o "$SMOKE_DIR/smoke-c.exe"
LTO=0 "${TARGET_ARCH}-clang++" -std=c++20 -mguard=cf "$SMOKE_DIR/smoke.cpp" -Wl,--guard-cf -o "$SMOKE_DIR/smoke-cpp.exe"
LTO=0 "$CROSS_CLANG" -O2 -fprofile-generate -mguard=cf -c "$SMOKE_DIR/smoke.c" -o "$SMOKE_DIR/smoke-pgo.o"
LTO=0 "$CROSS_CLANG" "$SMOKE_DIR/smoke-pgo.o" "$PROFILE_GNU_PATH" -Wl,--guard-cf -o "$SMOKE_DIR/smoke-pgo.exe"
rm -rf "$SMOKE_DIR"

# 5. Rust + targets + cargo-c
export RUSTUP_HOME="$RUSTUP_DIR/.rustup"
export CARGO_HOME="$RUSTUP_DIR/.cargo"
export PATH="$CARGO_HOME/bin:$PATH"

if [[ ! -x "$CARGO_HOME/bin/cargo" ]]; then
    log "Installing Rust toolchain via rustup into $RUSTUP_DIR"
    curl -fsSL --proto '=https' --proto-redir '=https' --tlsv1.2 https://sh.rustup.rs \
        | sh -s -- -y --default-toolchain "$RUST_TOOLCHAIN" \
            --target x86_64-pc-windows-gnu,x86_64-pc-windows-gnullvm \
            --no-modify-path --profile minimal
fi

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
    if ! curl -fsSL "$CARGO_C_URL" | tar -xz -C "$CARGO_HOME/bin"; then
        log "Prebuilt cargo-c download failed; falling back to cargo install --locked cargo-c"
        "$CARGO_HOME/bin/cargo" install --locked cargo-c
    fi
fi

# 6. Upstream toolchain license & notice bundle + Metadata markers
stop_ci_heartbeat
python3 "$SCRIPT_DIR/bundle_toolchain_licenses.py" \
    --toolchain-dir "$OUT_DIR" \
    --work-dir "$WORK_DIR" \
    --fetch-upstream \
    --embed-into-subdirs \
    --strict

printf '%s\n' "standalone-mit" > "$OUT_DIR/toolchain-builder.txt"
printf '%s\n' "$CLANG_VER" > "$OUT_DIR/clang-version.txt"
printf '%s\n' "$ACTUAL_LLVM_COMMIT" > "$OUT_DIR/llvm-commit.txt"
printf '%s\n' "$ACTUAL_MINGW_COMMIT" > "$OUT_DIR/mingw-commit.txt"
printf '%s\n' "$RUST_TOOLCHAIN" > "$OUT_DIR/rust-toolchain.txt"
rm -f "$OUT_DIR/recipe-commit.txt"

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
date -u +%Y-%m-%dT%H:%M:%SZ > "$OUT_DIR/built-utc.txt"
if [[ -n "$LOCK_FILE" ]]; then
    printf '%s\n' "$LOCK_FINGERPRINT" > "$OUT_DIR/.toolchain-lock.sha256"
fi

log "Standalone toolchain build complete:"
log "  BUILDER:     standalone-mit"
log "  CLANG_ROOT:  $CLANG_ROOT ($("$CLANG_ROOT/bin/clang" --version | head -n1))"
log "  LLVM_COMMIT: $ACTUAL_LLVM_COMMIT"
log "  MINGW:       $ACTUAL_MINGW_COMMIT"
log "  PROFILE_RT:  $PROFILE_WIN_PATH , $PROFILE_GNU_PATH"
log "  SYSROOTS:    $OUT_DIR/sysroot-x86-64-v3 , $OUT_DIR/sysroot-x86-64"
log "  RUST:        $("$CARGO_HOME/bin/cargo" --version)"
log "  CARGO-C:     $("$CARGO_HOME/bin/cargo-cinstall" --version)"

if [[ "$CLEANUP" -eq 1 ]]; then
    log "Cleaning temporary work directory: $WORK_DIR"
    rm -rf "$WORK_DIR"
fi

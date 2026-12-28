#!/usr/bin/env bash
set -euo pipefail

# Download and extract the prebuilt LLVM/Clang 23 + dual MinGW-w64 sysroots + Rust
# toolchain archives (.tar.zst) published by build-toolchain workflow.
# Designed for Google Colab Free, Kaggle Notebooks, GitHub Actions, WSL2, and Linux CI.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ARCH="x86-64-v3"
OUT_DIR="/opt/toolchain"
TAG="toolchain-latest"
REPO="tsai82118/ffmpeg-mpv-clang23-build"
CLANG_VER=""
VERIFY=1
EXPECTED_SUMS_SHA256=""

show_help() {
    cat <<'EOF'
Usage: fetch-toolchain.sh [OPTIONS]

Download and extract the prebuilt LLVM/Clang + MinGW-w64 sysroot + Rust toolchain
without compiling LLVM from source (prevents long builds and OOM on cloud VMs).

Options:
  --arch <x86-64-v3|x86-64|both>  Sysroot target(s) to fetch (default: x86-64-v3)
  --out-dir <dir>                 Extraction destination       (default: /opt/toolchain)
  --tag <release-tag>             GitHub Release tag           (default: toolchain-latest)
  --repo <owner/repo>             Source GitHub repository     (default: tsai82118/ffmpeg-mpv-clang23-build)
  --clang-ver <ver>               Override Clang major version (default: auto from metadata or 23)
  --expected-sums-sha256 <sha256> Pin the SHA-256 of SHA256SUMS-toolchain.txt
  --no-verify                     Skip SHA-256 verification against SHA256SUMS-toolchain.txt
  -h, --help                      Show this help and exit

Host requirement:
  Ubuntu 24.04+ x86_64 or compatible Linux distribution with glibc >= 2.39.

Example (Google Colab / Cloud VM):
  bash scripts/fetch-toolchain.sh --arch x86-64-v3 --out-dir /opt/toolchain
  bash scripts/build-ci.sh --arch x86-64-v3 --toolchain-dir /opt/toolchain --skip-smoke
EOF
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        --arch) ARCH="$2"; shift 2 ;;
        --out-dir) OUT_DIR="$2"; shift 2 ;;
        --tag) TAG="$2"; shift 2 ;;
        --repo) REPO="$2"; shift 2 ;;
        --clang-ver) CLANG_VER="$2"; shift 2 ;;
        --expected-sums-sha256) EXPECTED_SUMS_SHA256="$2"; shift 2 ;;
        --no-verify) VERIFY=0; shift ;;
        -h|--help) show_help; exit 0 ;;
        *) echo "ERROR: Unknown argument: $1" >&2; show_help >&2; exit 2 ;;
    esac
done

if [[ -n "$EXPECTED_SUMS_SHA256" && ! "$EXPECTED_SUMS_SHA256" =~ ^[0-9a-fA-F]{64}$ ]]; then
    echo "ERROR: --expected-sums-sha256 must be exactly 64 hexadecimal characters." >&2
    exit 2
fi

case "$ARCH" in
    x86-64-v3|x86-64|both) ;;
    *) echo "ERROR: Invalid --arch '$ARCH' (expected x86-64-v3, x86-64, or both)" >&2; exit 2 ;;
esac

log() { printf '==> [fetch-toolchain] %s\n' "$*"; }
warn() { printf 'WARN: [fetch-toolchain] %s\n' "$*" >&2; }

HOST_ARCH="$(uname -m)"
if [[ "$HOST_ARCH" != "x86_64" ]]; then
    warn "Detected host architecture '$HOST_ARCH'; prebuilt binaries target x86_64 Linux."
fi

for cmd in curl tar zstd python3; do
    if ! command -v "$cmd" >/dev/null 2>&1; then
        echo "ERROR: Missing required tool '$cmd'. Install on Ubuntu/Debian with: sudo apt-get update && sudo apt-get install -y curl tar zstd python3" >&2
        exit 1
    fi
done

check_glibc_version() {
    local raw_ver ver_num major minor
    raw_ver="$(getconf GNU_LIBC_VERSION 2>/dev/null || ldd --version 2>&1 | head -n1 || true)"
    ver_num="$(printf '%s\n' "$raw_ver" | grep -oE '[0-9]+\.[0-9]+' | tail -n1 || true)"
    if [[ -n "$ver_num" ]]; then
        major="${ver_num%%.*}"
        minor="${ver_num#*.}"
        if [[ "$major" -lt 2 ]] || { [[ "$major" -eq 2 ]] && [[ "$minor" -lt 39 ]]; }; then
            warn "Host glibc is ${ver_num} (< 2.39). Prebuilt host Clang binaries were compiled on Ubuntu 24.04 (glibc 2.39) and may fail on older distros (e.g. Ubuntu 22.04)."
        else
            log "Host glibc check passed: ${ver_num} (>= 2.39)"
        fi
    fi
}
check_glibc_version

DL_DIR="$(mktemp -d /tmp/fetch-toolchain.XXXXXX)"
cleanup() {
    rm -rf "$DL_DIR"
}
trap cleanup EXIT

BASE_URL="https://github.com/${REPO}/releases/download/${TAG}"
META_FILE="$DL_DIR/toolchain-metadata.json"
SUMS_FILE="$DL_DIR/SHA256SUMS-toolchain.txt"
BUILT_UTC=""
RECIPE_COMMIT=""
MINGW_COMMIT=""
TOOLCHAIN_BUILDER=""

log "Fetching toolchain metadata from ${BASE_URL}/toolchain-metadata.json"
if curl -fsSL --proto '=https' --proto-redir '=https' --tlsv1.2 --retry 3 --retry-delay 2 -o "$META_FILE" "${BASE_URL}/toolchain-metadata.json"; then
    if command -v python3 >/dev/null 2>&1; then
        readarray -t META_FIELDS < <(python3 -c '
import json, sys
d = json.load(open(sys.argv[1], encoding="utf-8"))
print(d.get("clang_version", ""))
print(d.get("built_utc", ""))
print(d.get("recipe_commit", ""))
print(d.get("mingw_commit", ""))
print(d.get("toolchain_builder", ""))
' "$META_FILE")
        [[ -z "$CLANG_VER" && -n "${META_FIELDS[0]:-}" ]] && CLANG_VER="${META_FIELDS[0]}"
        BUILT_UTC="${META_FIELDS[1]:-}"
        RECIPE_COMMIT="${META_FIELDS[2]:-}"
        MINGW_COMMIT="${META_FIELDS[3]:-}"
        TOOLCHAIN_BUILDER="${META_FIELDS[4]:-}"
    else
        [[ -z "$CLANG_VER" ]] && CLANG_VER="$(grep -oE '"clang_version"[[:space:]]*:[[:space:]]*"[^"]+"' "$META_FILE" | head -n1 | sed -E 's/.*"([^"]+)"$/\1/' || true)"
    fi
else
    if [[ "$VERIFY" -eq 1 ]]; then
        echo "ERROR: Could not download toolchain-metadata.json from tag '${TAG}'." >&2
        exit 1
    fi
    warn "Could not download toolchain-metadata.json from tag '${TAG}'; falling back to --clang-ver or default 23."
fi

CLANG_VER="${CLANG_VER:-23}"
if [[ ! "$CLANG_VER" =~ ^[0-9]{1,3}$ ]]; then
    echo "ERROR: Invalid Clang major version '${CLANG_VER}' (expected 1-3 decimal digits)." >&2
    exit 2
fi
log "Resolved Clang major version: ${CLANG_VER}"

ARCHIVES=("toolchain-llvm${CLANG_VER}-host.tar.zst" "toolchain-llvm${CLANG_VER}-rustup.tar.zst")
SUBDIRS=("clang_root_${CLANG_VER}" "rustup")
SYSROOT_ARCHES=()

if [[ "$ARCH" == "x86-64-v3" || "$ARCH" == "both" ]]; then
    ARCHIVES+=("toolchain-llvm${CLANG_VER}-sysroot-x86-64-v3.tar.zst")
    SUBDIRS+=("sysroot-x86-64-v3")
    SYSROOT_ARCHES+=("x86-64-v3")
fi
if [[ "$ARCH" == "x86-64" || "$ARCH" == "both" ]]; then
    ARCHIVES+=("toolchain-llvm${CLANG_VER}-sysroot-x86-64.tar.zst")
    SUBDIRS+=("sysroot-x86-64")
    SYSROOT_ARCHES+=("x86-64")
fi

if [[ "$VERIFY" -eq 1 ]]; then
    log "Downloading SHA-256 manifest: ${BASE_URL}/SHA256SUMS-toolchain.txt"
    curl -fsSL --proto '=https' --proto-redir '=https' --tlsv1.2 --retry 3 --retry-delay 2 -o "$SUMS_FILE" "${BASE_URL}/SHA256SUMS-toolchain.txt"
    log "Verifying release manifest, required archive set, repository metadata, and host glibc"
    VERIFY_ARGS=(
        verify-manifest
        --sums-file "$SUMS_FILE"
        --metadata-file "$META_FILE"
        --repo "$REPO"
        --check-glibc
    )
    [[ -n "$EXPECTED_SUMS_SHA256" ]] && VERIFY_ARGS+=(--expected-sums-sha256 "$EXPECTED_SUMS_SHA256")
    [[ -n "$CLANG_VER" ]] && VERIFY_ARGS+=(--expected-clang-ver "$CLANG_VER")
    for archive in "${ARCHIVES[@]}"; do
        VERIFY_ARGS+=(--require-archive "$archive")
    done
    python3 "$SCRIPT_DIR/verify_toolchain_release.py" "${VERIFY_ARGS[@]}"
fi

CURL_PROGRESS=(-sS)
if [[ -t 1 ]]; then
    CURL_PROGRESS=(--progress-bar)
fi

for archive in "${ARCHIVES[@]}"; do
    log "Downloading ${archive}..."
    curl -fL --proto '=https' --proto-redir '=https' --tlsv1.2 --retry 3 --retry-delay 3 "${CURL_PROGRESS[@]}" \
        -o "${DL_DIR}/${archive}" \
        "${BASE_URL}/${archive}"
done

mkdir -p "$OUT_DIR"
for idx in "${!ARCHIVES[@]}"; do
    archive="${ARCHIVES[$idx]}"
    subdir="${SUBDIRS[$idx]}"
    dest="${OUT_DIR}/${subdir}"
    log "Extracting ${archive} -> ${dest}"
    EXTRACT_ARGS=(safe-extract --archive "${DL_DIR}/${archive}" --dest "$dest")
    if [[ "$VERIFY" -eq 1 ]]; then
        readarray -t ARCHIVE_META < <(python3 - "$META_FILE" "$archive" <<'PY_ARCHIVE_META'
import json, sys
with open(sys.argv[1], encoding="utf-8") as fh:
    data = json.load(fh)
item = data["archives"][sys.argv[2]]
print(item["sha256"])
print(item["size_bytes"])
PY_ARCHIVE_META
        )
        if [[ "${#ARCHIVE_META[@]}" -ne 2 ]]; then
            echo "ERROR: Could not read verified SHA-256 and size for ${archive}." >&2
            exit 1
        fi
        EXTRACT_ARGS+=(--expected-sha256 "${ARCHIVE_META[0]}" --expected-size "${ARCHIVE_META[1]}")
    fi
    python3 "$SCRIPT_DIR/verify_toolchain_release.py" "${EXTRACT_ARGS[@]}"
done

for sarch in "${SYSROOT_ARCHES[@]}"; do
    touch "${OUT_DIR}/sysroot-${sarch}/.llvm-clang-toolchain-complete"
done

printf '%s\n' "$CLANG_VER" > "${OUT_DIR}/clang-version.txt"
[[ -n "$BUILT_UTC" ]] && printf '%s\n' "$BUILT_UTC" > "${OUT_DIR}/built-utc.txt"
[[ -n "$RECIPE_COMMIT" ]] && printf '%s\n' "$RECIPE_COMMIT" > "${OUT_DIR}/recipe-commit.txt"
[[ -n "$MINGW_COMMIT" ]] && printf '%s\n' "$MINGW_COMMIT" > "${OUT_DIR}/mingw-commit.txt"
[[ -n "$TOOLCHAIN_BUILDER" ]] && printf '%s\n' "$TOOLCHAIN_BUILDER" > "${OUT_DIR}/toolchain-builder.txt"
if [[ -d "${OUT_DIR}/clang_root_${CLANG_VER}/LICENSES-toolchain" ]]; then
    rm -rf "${OUT_DIR}/LICENSES"
    cp -a "${OUT_DIR}/clang_root_${CLANG_VER}/LICENSES-toolchain" "${OUT_DIR}/LICENSES"
fi

relocate_clang_symlinks() {
    local bin_dir="$1"
    local link target base
    [[ -d "$bin_dir" ]] || return 0
    for link in "$bin_dir"/*; do
        [[ -L "$link" ]] || continue
        target="$(readlink "$link")"
        if [[ "$target" == /* ]]; then
            base="$(basename "$target")"
            if [[ -e "$bin_dir/$base" ]]; then
                ln -sfn "$base" "$link"
            fi
        fi
    done
}
relocate_clang_symlinks "${OUT_DIR}/clang_root_${CLANG_VER}/bin"

python3 - "${OUT_DIR}/clang_root_${CLANG_VER}/bin" "${OUT_DIR}/clang_root_${CLANG_VER}" "${OUT_DIR}/sysroot-${SYSROOT_ARCHES[0]}" <<'PY_RELOCATE_WRAPPERS'
import os
import re
import sys
from pathlib import Path

bdir = Path(sys.argv[1])
new_clang_root = os.path.abspath(sys.argv[2]).rstrip("/")
new_sysroot = os.path.abspath(sys.argv[3]).rstrip("/")
if bdir.is_dir():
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
        def _mingw_repl(m, _prefix=new_sysroot):
            matched = m.group(0)
            if matched == _prefix or matched == "/usr" or matched.startswith("/usr/"):
                return matched
            return _prefix
        new_text = mingw_re.sub(_mingw_repl, new_text)
        if new_text != text:
            p.write_bytes(new_text.encode("utf-8"))
            os.chmod(p, mode & 0o7777)
PY_RELOCATE_WRAPPERS

CLANG_BIN="${OUT_DIR}/clang_root_${CLANG_VER}/bin/clang"
CLANG_CROSS_BIN="${OUT_DIR}/clang_root_${CLANG_VER}/bin/x86_64-w64-mingw32-clang"
CARGO_BIN="${OUT_DIR}/rustup/.cargo/bin/cargo"
if [[ ! -x "$CLANG_BIN" || ! -x "$CLANG_CROSS_BIN" ]]; then
    echo "ERROR: Missing Clang or cross compiler after extraction: $CLANG_BIN / $CLANG_CROSS_BIN" >&2
    exit 1
fi
for clang_bin in "$CLANG_BIN" "$CLANG_CROSS_BIN"; do
    if ! CCACHE_DISABLE=1 "$clang_bin" --version 2>&1 | python3 -c '
import re, sys
expected = sys.argv[1]
text = sys.stdin.read()
m = re.search(r"\bclang version\s+(\d+)", text)
if not m:
    preview = "\n".join(text.splitlines()[:20]) or "<empty output>"
    print(f"ERROR: Could not parse Clang version output:\n{preview}", file=sys.stderr)
    raise SystemExit(1)
if m.group(1) != expected:
    print(f"ERROR: Clang major version {m.group(1)} does not match expected {expected}", file=sys.stderr)
    raise SystemExit(1)
print(f"Clang major version verified: {m.group(1)}")
' "$CLANG_VER"; then
        echo "ERROR: Failed executing or validating extracted Clang compiler ($clang_bin); check host glibc >= 2.39." >&2
        exit 1
    fi
done
if [[ -x "$CARGO_BIN" ]]; then
    "$CARGO_BIN" --version
fi

log "Prebuilt toolchain ready at: $OUT_DIR"
printf '\nNext step example (build inside current checkout):\n'
printf '  bash scripts/build-ci.sh --arch %s --toolchain-dir %s --work-dir /tmp/work --ccache-dir /tmp/ccache --out-dir /tmp/out --skip-smoke\n' \
    "${SYSROOT_ARCHES[0]}" "$OUT_DIR"

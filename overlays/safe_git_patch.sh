#!/usr/bin/env bash
set -euo pipefail

SRC_DIR="$1"
PATCH_DIR="$2"
PKG="$3"

shopt -s nullglob
patches=("$PATCH_DIR/${PKG}"-*.patch)
if [[ ${#patches[@]} -eq 0 ]]; then
    exit 0
fi

git -C "$SRC_DIR" am --abort >/dev/null 2>&1 || true
rm -rf "$SRC_DIR/.git/rebase-apply"

_clean_untracked_patch_new_files() {
    local patch_path="$1" nf=""
    while IFS= read -r nf; do
        [[ -n "$nf" && "$nf" != /* && "$nf" != *..* ]] || continue
        if [[ -e "$SRC_DIR/$nf" ]] && ! git -C "$SRC_DIR" ls-files --error-unmatch -- "$nf" >/dev/null 2>&1; then
            rm -f "$SRC_DIR/$nf"
        fi
    done < <(awk '
        /^--- \/dev\/null$/ { newf=1; next }
        newf && /^\+\+\+ b\// { sub(/^\+\+\+ b\//, ""); print; newf=0; next }
        { newf=0 }
    ' "$patch_path")
}

for p in "${patches[@]}"; do
    subj="$(sed -n 's/^Subject: \[PATCH[^]]*\] //p' "$p" | head -n 1)"
    if [[ -n "$subj" ]] && git -C "$SRC_DIR" log -n 10 --format='%s' | grep -Fxq -- "$subj"; then
        echo "[safe_git_patch] Already applied in HEAD ($PKG): $subj"
        continue
    fi

    if git -C "$SRC_DIR" apply --reverse --check "$p" >/dev/null 2>&1; then
        echo "[safe_git_patch] Patch changes already present ($PKG): $(basename "$p")"
        continue
    fi

    _clean_untracked_patch_new_files "$p"
    if git -C "$SRC_DIR" -c user.name="Builder" -c user.email="builder@local" am --3way "$p"; then
        continue
    fi

    git -C "$SRC_DIR" am --abort >/dev/null 2>&1 || true
    rm -rf "$SRC_DIR/.git/rebase-apply"
    _clean_untracked_patch_new_files "$p"

    if git -C "$SRC_DIR" apply --whitespace=fix "$p"; then
        echo "[safe_git_patch] Applied via git apply ($PKG): $(basename "$p")"
    elif git -C "$SRC_DIR" apply --3way --whitespace=fix "$p"; then
        echo "[safe_git_patch] Applied via git apply --3way ($PKG): $(basename "$p")"
    else
        echo "[safe_git_patch] ERROR: failed to apply $p to $SRC_DIR" >&2
        exit 1
    fi
done

#!/usr/bin/env bash
# Run after ExternalProject's update step and before any local patches.
set -eu
source_dir=$1
package=$2
expected=${3:-}
stamp=${4:-}
if [[ ! "$expected" =~ ^[0-9a-f]{40}$ ]]; then
    echo "ERROR: $package is missing from the upstream matrix pins" >&2
    exit 1
fi
if [[ ! -e "$source_dir/.git" ]] || ! actual=$(git -C "$source_dir" rev-parse --verify HEAD); then
    echo "ERROR: $package has no verifiable Git checkout" >&2
    exit 1
fi
if [[ "$actual" != "$expected" ]]; then
    echo "ERROR: $package pre-patch checkout $actual differs from matrix pin $expected" >&2
    exit 1
fi
if [[ -n "$stamp" ]]; then
    base=missing
    if [[ -f "$stamp" ]]; then
        base=$(<"$stamp")
        [[ "$base" =~ ^[0-9a-f]{40}$ ]] || base=invalid
    fi
    if [[ "$base" != "$actual" ]]; then
        echo "ERROR: $package pre-patch stamp mismatch expected_base_sha=$expected observed_base_sha=$base checkout=$actual stamp=$stamp" >&2
        exit 1
    fi
fi

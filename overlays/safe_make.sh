#!/usr/bin/env bash
set -euo pipefail

make_bin="${CI_SAFE_MAKE_BIN:-$(command -v make || true)}"
if [[ -z "$make_bin" ]]; then
    echo "ERROR: [safe-make] GNU make binary not found" >&2
    exit 127
fi

# Re-entrancy guard: nested invocations pass straight through to real make.
if [[ "${CI_SAFE_MAKE_ACTIVE:-0}" == "1" ]]; then
    exec "$make_bin" "$@"
fi

_sanitize_makeflags_serial() {
    local raw="${MAKEFLAGS:-}"
    local -a kept=()
    local tok="" skip_next=0
    # shellcheck disable=SC2086
    for tok in $raw; do
        if [[ "$skip_next" -eq 1 ]]; then
            skip_next=0
            if [[ "$tok" =~ ^[0-9]+([.][0-9]+)?$ ]]; then
                continue
            fi
        fi
        case "$tok" in
            -j|--jobs|-l|--load-average|--max-load)
                skip_next=1
                continue
                ;;
            -j*|--jobs=*|--jobserver-auth=*|--jobserver-fds=*|-l*|--load-average=*|--max-load=*)
                continue
                ;;
            *)
                kept+=("$tok")
                ;;
        esac
    done
    if [[ ${#kept[@]} -gt 0 ]]; then
        printf '%s' "${kept[*]}"
    fi
}

declare -a args=("$@")
declare -a serial_args=(-j1)
declare -a targets=()
effective_jobs=""
after_dd=0
i=0
n="${#args[@]}"

while [[ "$i" -lt "$n" ]]; do
    arg="${args[$i]}"
    if [[ "$after_dd" -eq 1 ]]; then
        serial_args+=("$arg")
        if [[ "$arg" != *=* ]]; then
            targets+=("$arg")
        fi
        i=$((i + 1))
        continue
    fi
    case "$arg" in
        --)
            after_dd=1
            serial_args+=("$arg")
            ;;
        -j|--jobs)
            if [[ $((i + 1)) -lt "$n" && "${args[$((i + 1))]}" =~ ^[0-9]+$ ]]; then
                effective_jobs="${args[$((i + 1))]}"
                i=$((i + 1))
            else
                effective_jobs="0"
            fi
            ;;
        -j[0-9]*)
            effective_jobs="${arg#-j}"
            ;;
        --jobs=[0-9]*)
            effective_jobs="${arg#--jobs=}"
            ;;
        --jobs=*)
            effective_jobs="0"
            ;;
        -C|-f|-I|-o|-W|-E|--directory|--file|--makefile|--include-dir|--old-file|--assume-old|--what-if|--new-file|--assume-new|--eval)
            serial_args+=("$arg")
            if [[ $((i + 1)) -lt "$n" ]]; then
                i=$((i + 1))
                serial_args+=("${args[$i]}")
            fi
            ;;
        -l|--load-average|--max-load)
            serial_args+=("$arg")
            if [[ $((i + 1)) -lt "$n" && "${args[$((i + 1))]}" =~ ^[0-9]+([.][0-9]+)?$ ]]; then
                i=$((i + 1))
                serial_args+=("${args[$i]}")
            fi
            ;;
        -O|--output-sync)
            serial_args+=("$arg")
            if [[ $((i + 1)) -lt "$n" && "${args[$((i + 1))]}" =~ ^(none|line|target|recurse)$ ]]; then
                i=$((i + 1))
                serial_args+=("${args[$i]}")
            fi
            ;;
        -*|*=*)
            serial_args+=("$arg")
            ;;
        *)
            serial_args+=("$arg")
            targets+=("$arg")
            ;;
    esac
    i=$((i + 1))
done

is_parallel=0
if [[ -n "$effective_jobs" ]] && (( 10#$effective_jobs == 0 || 10#$effective_jobs > 1 )); then
    is_parallel=1
fi

is_install_only=0
if [[ ${#targets[@]} -gt 0 ]]; then
    is_install_only=1
    for t in "${targets[@]}"; do
        case "$t" in
            install|install-*|install_*)
                ;;
            *)
                is_install_only=0
                break
                ;;
        esac
    done
fi

# Rule A: Serialize pure install* targets to prevent concurrent mkdir/install/libtool races.
if [[ "$is_install_only" -eq 1 && "$is_parallel" -eq 1 && "${CI_SAFE_MAKE_SERIAL_INSTALL:-1}" != "0" ]]; then
    clean_mf="$(_sanitize_makeflags_serial)"
    MAKEFLAGS="$clean_mf" MFLAGS="" CI_SAFE_MAKE_ACTIVE=1 exec "$make_bin" "${serial_args[@]}"
fi

# Rule B: Run full parallel build first; on recipe error (rc=2), retry once serially (-j1).
rc=0
CI_SAFE_MAKE_ACTIVE=1 "$make_bin" "$@" || rc=$?
if [[ "$rc" -eq 0 ]]; then
    exit 0
fi

if [[ "$is_parallel" -eq 1 && "$rc" -eq 2 && "${CI_SAFE_MAKE_NO_RETRY:-0}" != "1" ]]; then
    echo "[safe-make] Parallel make (rc=${rc}) failed in ${PWD}; retrying once serially with -j1 to recover from Makefile races..." >&2
    clean_mf="$(_sanitize_makeflags_serial)"
    retry_rc=0
    MAKEFLAGS="$clean_mf" MFLAGS="" CI_SAFE_MAKE_ACTIVE=1 "$make_bin" "${serial_args[@]}" || retry_rc=$?
    if [[ "$retry_rc" -eq 0 ]]; then
        echo "[safe-make] Serial -j1 retry succeeded in ${PWD} (recovered from parallel make race)" >&2
        exit 0
    fi
    exit "$retry_rc"
fi

exit "$rc"

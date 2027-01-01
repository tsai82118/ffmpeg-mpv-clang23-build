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
    local -a tokens=()
    read -r -a tokens <<<"$raw"
    for tok in "${tokens[@]}"; do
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
has_install=0
if [[ ${#targets[@]} -gt 0 ]]; then
    is_install_only=1
    for t in "${targets[@]}"; do
        case "$t" in
            install|install-*|install_*)
                has_install=1
                ;;
            *)
                is_install_only=0
                ;;
        esac
    done
fi

# The outer ExternalProject step normally owns this lock. Also protect direct
# invocations and mixed targets without taking the same lock recursively.
if [[ "$has_install" -eq 1 && -n "${CI_INSTALL_LOCK_FILE:-}" && "${CI_INSTALL_LOCK_HELD:-0}" != 1 ]]; then
    if [[ -n "${CI_THINLTO_TRACE:-}" ]]; then
        exec python3 -B "$(dirname "$0")/install_lock.py" "$CI_INSTALL_LOCK_FILE" safe-make env CI_INSTALL_LOCK_HELD=1 bash "$0" "$@"
    fi
    exec flock -x -o -- "$CI_INSTALL_LOCK_FILE" env CI_INSTALL_LOCK_HELD=1 bash "$0" "$@"
fi
stage_make_jobs() {
    if [[ -n "${CI_STAGE_ID:-}" && -n "${CI_THINLTO_TRACE:-}" && "$1" =~ ^[1-9][0-9]{0,3}$ ]]; then
        { printf 'stage-jobs %s %s %s\n' "$CI_STAGE_ID" "$2" "$1" >> "$CI_THINLTO_TRACE"; } 2>/dev/null || true
    fi
}
if [[ "$is_install_only" -eq 1 && "${CI_SAFE_MAKE_SERIAL_INSTALL:-1}" != "0" ]]; then
    stage_make_jobs 1 install
    clean_mf="$(_sanitize_makeflags_serial)"
    MAKEFLAGS="$clean_mf" MFLAGS="" CI_SAFE_MAKE_ACTIVE=1 exec "$make_bin" "${serial_args[@]}"
fi

if [[ " $* " == *" ci-terminal-objects "* ]]; then
    stage_make_jobs "$effective_jobs" objects
else
    stage_make_jobs "$effective_jobs" make
fi
# Never replay an install or a serial failure. GNU make returns 2 for all
# recipe failures, including compiler errors, OOM kills and disk exhaustion.
export CI_SAFE_MAKE_ACTIVE=1
if [[ "$is_parallel" != 1 || "$has_install" == 1 || "${CI_SAFE_MAKE_NO_RETRY:-0}" == 1 ]]; then
    exec "$make_bin" "$@"
fi

# Keep stdout untouched and stream stderr live. Wait for tee before reading
# the diagnostics. A failed log capture cannot establish a transient error.
diagnostics="$(mktemp "${TMPDIR:-/tmp}/safe-make.XXXXXXXX")"
trap 'rm -f -- "$diagnostics"' EXIT
{
    if "$make_bin" --eval='.DELETE_ON_ERROR:' "$@" 2>&1 >&3 | tee "$diagnostics" >&2; then
        exit 0
    else
        status=("${PIPESTATUS[@]}")
    fi
} 3>&1
rc="${status[0]}"
if (( status[1] != 0 )); then
    (( rc != 0 )) || rc=1
    exit "$rc"
fi
if (( rc != 2 )) || ! grep -Eiq 'Text file busy|(^|[^[:alnum:]_])ETXTBSY([^[:alnum:]_]|$)' "$diagnostics"; then
    exit "$rc"
fi
if grep -Eiv 'Text file busy|ETXTBSY' "$diagnostics" |
    grep -Ei '(^|[ :])(fatal )?error:|killed|out of memory|cannot allocate memory|no space left|undefined reference|no rule to make target|segmentation fault|permission denied' >/dev/null; then
    exit "$rc"
fi

# A failed recipe can leave a target newer than its inputs. Force the
# requested build graph to run again, even if a partial output survived.
trace_retry() {
    # One short append per event. No command arguments or environment dump.
    if [[ -n "${CI_RETRY_LOG:-}" ]]; then
        printf 'id=%s package=%s %s\n' "$BASHPID" "${PWD##*/}" "$1" >>"$CI_RETRY_LOG" || true
    fi
}
trace_retry "first_exit=$rc reason=ETXTBSY retry=-B,-j1"
echo "[safe-make] Text file busy in $PWD, forcing one serial rebuild (-B -j1)" >&2
clean_mf="$(_sanitize_makeflags_serial)"
stage_make_jobs 1 retry
retry_rc=0
MAKEFLAGS="$clean_mf" MFLAGS="" "$make_bin" --eval='.DELETE_ON_ERROR:' -B "${serial_args[@]}" || retry_rc=$?
trace_retry "retry_exit=$retry_rc"
if (( retry_rc != 0 )); then
    echo "[safe-make] Serial -j1 retry failed (exit=$retry_rc)" >&2
    exit "$retry_rc"
fi
echo "[safe-make] Serial -j1 retry succeeded in $PWD" >&2

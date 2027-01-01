#!/usr/bin/env bash
# Sourced only by selected Configure wrappers. The driver time includes any nested LLD.
_ci_probe() {
    local kind=$1 arg opt=none lto=none llvm=none cgo=none rsp=0 xlink=0 fd
    shift
    # Last explicit flag wins. Response files remain opaque.
    for arg in "$@"; do
        case "$arg" in
            -O0) opt=zero ;;
            -O*) opt=other ;;
            -fno-lto) lto=off ;;
            -flto|-flto=*) lto=on ;;
            --lto-O0) llvm=zero ;;
            --lto-O*) llvm=other ;;
            --lto-CGO0) cgo=zero ;;
            --lto-CGO*) cgo=other ;;
            -Xlink=-opt:lldlto=*|-Xlink=-opt:lldltocgo=*) xlink=1 ;;
            @*) rsp=1 ;;
        esac
    done
    if { exec {fd}>>"$CI_THINLTO_TRACE"; } 2>/dev/null; then
        local TIMEFORMAT="probe $kind $opt $lto $llvm $cgo $rsp $xlink %3R %3U %3S ${CI_CONFIGURE_ID:-0}"
        { { time "$@" 2>&3; } 2>&"$fd"; } 3>&2
    else
        "$@"
    fi
}

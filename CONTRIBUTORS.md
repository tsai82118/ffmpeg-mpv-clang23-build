# Contributors / 貢獻者名單

## Project Maintainer / 專案作者與維護者

- **Peter Tsai ([`@tsai82118`](https://github.com/tsai82118))**
  - Project originator, requirements architecture, hardware/runtime testing, GitHub repository & CI operations

## AI Co-Author & Engineering Assistant / AI 共同開發者

- **Antigravity (Google DeepMind)**
  - GitHub Actions dual-layer CI/CD pipelines ([`toolchain.yml`](./.github/workflows/toolchain.yml), [`daily-build.yml`](./.github/workflows/daily-build.yml)) & SHA-256 Git compatibility
  - Containerized toolchain & dual-architecture orchestration scripts ([`build-toolchain.sh`](./scripts/build-toolchain.sh), [`build-ci.sh`](./scripts/build-ci.sh), [`ci_heartbeat.sh`](./scripts/ci_heartbeat.sh))
  - Wave 1 + 1b + 2 + VMAF + Wave 3 (`BtbN` / `Gyan` parity) overlays with clean `--license gpl` / `--license nonfree` separation ([`overlays/`](./overlays/))
  - License-audited 25 curated mpv GLSL shader pipeline & manifest exporter ([`sync_mpv_shaders.py`](./scripts/sync_mpv_shaders.py), [`Sync-MpvShaders.ps1`](./scripts/Sync-MpvShaders.ps1), [`bundle_licenses.py`](./scripts/bundle_licenses.py))
  - Anti-license-leak & PE32+/`GUARD_CF` verification tooling and offline test suite ([`verify_build.py`](./scripts/verify_build.py), [`Verify-WindowsBuild.ps1`](./scripts/Verify-WindowsBuild.ps1), [`test_offline.py`](./tests/test_offline.py))
  - Systemic parallel-`make` race guard ([`safe_make.sh`](./overlays/safe_make.sh): serialized pure `install*` targets plus a single bounded `-j1` retry on `rc=2`, wired through [`apply_compat_fixes.py`](./overlays/apply_compat_fixes.py)), root-cause `libzvbi` per-target `xbmfont-$@-tmp` patch, and corresponding offline regression tests ([`test_offline.py`](./tests/test_offline.py))

- **Gemini (Google) / Neon (AI Studio)**
  - Architecture review, security/CI/LTO auditing, root-cause diagnostics, and remediation guidance — including VM resource tiering safety, Full LTO alias/wrapper lifecycle fixes, FFmpeg commit pinning design, and GitHub Actions free-tier limit analysis
  - Root-caused the live `daily-build.yml` cross-compiler failure where prebuilt `x86_64-w64-mingw32-clang` wrappers pointed at build-time `/tmp/toolchain-out/...` paths, and guided regenerating `llvm-wrapper` before cross-compiler validation
  - Multi-pass audit & diagnostics catching pre-merge CI/LTO regressions: `set -o pipefail` + `grep -Eq` SIGPIPE skipping `ninja llvm-wrapper`, greedy relocation regexes corrupting colon-separated `PKG_CONFIG_LIBDIR`/`PATH` and missing `sysroot-x86-64*`, invalid `vsprintf`/`vsnprintf` (`va_list`) preflight signatures, inner-wrapper `-flto=thin` override & symlink-alias `argv[0]` loss in `install_full_lto_clang_wrappers()`, stale `.ci-orig-*` crash recovery, relative path canonicalization, and `toolchain.yml` `repackage_only` digest & wrapper relocation

- **Codex (OpenAI)**
  - Manual-only toolchain build policy, high-signal upstream update watcher, deduplicated maintainer issues, complete toolchain lockfile generation, and offline regression coverage ([`toolchain-watch.yml`](./.github/workflows/toolchain-watch.yml), [`check_toolchain_updates.py`](./scripts/check_toolchain_updates.py), [`update_toolchain_lock.py`](./scripts/update_toolchain_lock.py), [`sync_toolchain_watch_issue.py`](./scripts/sync_toolchain_watch_issue.py))
  - cgroup-aware VM resource detection and tiering ([`detect_vm_resources.py`](./scripts/detect_vm_resources.py))
  - Selective Full LTO tiering ([`apply_full_lto_tiers.py`](./overlays/apply_full_lto_tiers.py))
  - Prebuilt toolchain archive verification ([`verify_toolchain_release.py`](./scripts/verify_toolchain_release.py))
  - FFmpeg resolved-commit pinning and incremental build handling
  - PE Load Config CFG (`GUARD_CF`) auditing
  - Wave 3 / VMAF static-link hardening
  - Pinned upstream revisions across both architecture builds and verified local checkouts before release. Added a verified MuJS Git mirror and SHA-256-checked GNU archive mirrors with bounded retries and host cooldowns ([`check_updates.py`](./scripts/check_updates.py), [`verified_mirrors.py`](./scripts/verified_mirrors.py), [`archive_mirrors.py`](./scripts/archive_mirrors.py))
  - Shared CPU and memory budgets for parallel builds, adaptive FFmpeg compilation and FFmpeg/mpv ThinLTO linking, and isolation of FFmpeg Configure probes from release LTO overrides ([`terminal_build.py`](./scripts/terminal_build.py), [`terminal_thinlto.py`](./scripts/terminal_thinlto.py))
  - GitHub Actions failure annotations and console diagnostics for Ninja timelines, ccache, Configure probes, install locks, and per-command CPU, memory and I/O usage ([`build_diagnostics.py`](./scripts/build_diagnostics.py), [`build_metrics.py`](./scripts/build_metrics.py), [`package_stage.py`](./scripts/package_stage.py))
  - Fixed ExternalProject instrumentation for empty commands and added offline regressions for command ordering, build concurrency and source consistency ([`test_package_stage.py`](./tests/test_package_stage.py), [`test_build_concurrency.py`](./tests/test_build_concurrency.py), [`test_matrix_ci.py`](./tests/test_matrix_ci.py))

- **OpenCode / Meta Muse Ember 1.1**
  - Guided implementation and iterative code edits executed under OpenCode harness (audited and reviewed against architecture specifications)
  - Implemented non-greedy toolchain wrapper relocation (`build-ci.sh`, `fetch-toolchain.sh`, `toolchain.yml`), `ninja -t query llvm-wrapper` regeneration flow, directory canonicalization, live `-march`/`MINGW_PREFIX` wrapper verification, and `CCACHE_DISABLE=1` version-check diagnostics
  - Implemented selective Full LTO C/C++ wrapper promotion (`.ci-full-*` generation, symlink-alias `exec -a "$0"` preservation, dual `clang`/`clang++` `-###` probes, `<stdarg.h>`/`va_list` preflight, stale backup cleanup, and `FULL_LTO_TIER="off"` fallback)
  - Wired `toolchain.yml` `repackage_only` immutable digest capture, `daily-build.yml` `pipefail` hygiene & quoted `"off"` choice, repository agent guidelines ([`AGENTS.md`](./AGENTS.md)), and expanded offline regression tests ([`test_offline.py`](./tests/test_offline.py))

> **Attribution Note:** AI-assisted commits may include the following trailers for transparent attribution and GitHub UI recognition:
> - `Co-authored-by: Antigravity (Google DeepMind) <noreply@google.com>`
> - `Co-authored-by: gemini-code-assist[bot] <176961590+gemini-code-assist[bot]@users.noreply.github.com>`
> - `Co-authored-by: gemini-cli[bot] <218312386+gemini-cli[bot]@users.noreply.github.com>`
> - `Co-authored-by: chatgpt-codex-connector[bot] <199175422+chatgpt-codex-connector[bot]@users.noreply.github.com>`
> - `Co-authored-by: codex <codex@openai.com>`
> - `Co-authored-by: opencode-agent[bot] <219766164+opencode-agent[bot]@users.noreply.github.com>`
> - `Co-authored-by: Meta Muse Ember 1.1 <noreply@meta.ai>`

## Upstream Foundations / 上游專案致謝

- [`shinchiro/mpv-winbuild-cmake`](https://github.com/shinchiro/mpv-winbuild-cmake) — MinGW-w64 / LLVM-Clang cross-compilation build system
- **FFmpeg**, **mpv**, **LLVM/Clang**, and all upstream open-source codec & GLSL shader authors listed in [`THIRD_PARTY_LICENSES.md`](./scripts/bundle_licenses.py) and `LICENSES/shaders/SHADER_LICENSES_MANIFEST.md` inside released archives

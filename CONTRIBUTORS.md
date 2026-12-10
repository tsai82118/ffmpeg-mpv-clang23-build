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

- **Gemini (Google)**
  - Architecture review, security/CI/LTO auditing, root-cause diagnostics, and remediation guidance — including VM resource tiering safety, Full LTO alias/wrapper lifecycle fixes, FFmpeg commit pinning design, and GitHub Actions free-tier limit analysis. Root-caused the live `daily-build.yml` cross-compiler failure where prebuilt `x86_64-w64-mingw32-clang` wrappers pointed at build-time `/tmp/toolchain-out/...` paths, and guided regenerating `llvm-wrapper` before cross-compiler validation

- **Codex (OpenAI)**
  - Manual-only toolchain build policy, high-signal upstream update watcher, deduplicated maintainer issues, complete toolchain lockfile generation, and offline regression coverage ([`toolchain-watch.yml`](./.github/workflows/toolchain-watch.yml), [`check_toolchain_updates.py`](./scripts/check_toolchain_updates.py), [`update_toolchain_lock.py`](./scripts/update_toolchain_lock.py), [`sync_toolchain_watch_issue.py`](./scripts/sync_toolchain_watch_issue.py))
  - cgroup-aware VM resource detection and tiering ([`detect_vm_resources.py`](./scripts/detect_vm_resources.py))
  - Selective Full LTO tiering ([`apply_full_lto_tiers.py`](./overlays/apply_full_lto_tiers.py))
  - Prebuilt toolchain archive verification ([`verify_toolchain_release.py`](./scripts/verify_toolchain_release.py))
  - FFmpeg resolved-commit pinning and incremental build handling
  - PE Load Config CFG (`GUARD_CF`) auditing
  - Wave 3 / VMAF static-link hardening

> **Attribution Note:** AI-assisted commits may include the following trailers for transparent attribution and GitHub UI recognition:
> - `Co-authored-by: Antigravity (Google DeepMind) <noreply@google.com>`
> - `Co-authored-by: gemini-code-assist[bot] <176961590+gemini-code-assist[bot]@users.noreply.github.com>`
> - `Co-authored-by: gemini-cli[bot] <218312386+gemini-cli[bot]@users.noreply.github.com>`
> - `Co-authored-by: chatgpt-codex-connector[bot] <199175422+chatgpt-codex-connector[bot]@users.noreply.github.com>`
> - `Co-authored-by: codex <codex@openai.com>`

## Upstream Foundations / 上游專案致謝

- [`shinchiro/mpv-winbuild-cmake`](https://github.com/shinchiro/mpv-winbuild-cmake) — MinGW-w64 / LLVM-Clang cross-compilation build system
- **FFmpeg**, **mpv**, **LLVM/Clang**, and all upstream open-source codec & GLSL shader authors listed in [`THIRD_PARTY_LICENSES.md`](./scripts/bundle_licenses.py) and `LICENSES/shaders/SHADER_LICENSES_MANIFEST.md` inside released archives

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

> **Attribution Note:** Git commits co-authored with Antigravity include the standard `Co-authored-by: Antigravity (Google DeepMind) <noreply@google.com>` trailer rather than a personal email address so unrelated GitHub accounts are never mislinked in the sidebar widget.

## Upstream Foundations / 上游專案致謝

- [`shinchiro/mpv-winbuild-cmake`](https://github.com/shinchiro/mpv-winbuild-cmake) — MinGW-w64 / LLVM-Clang cross-compilation build system
- **FFmpeg**, **mpv**, **LLVM/Clang**, and all upstream open-source codec & GLSL shader authors listed in [`THIRD_PARTY_LICENSES.md`](./scripts/bundle_licenses.py) and `LICENSES/shaders/SHADER_LICENSES_MANIFEST.md` inside released archives

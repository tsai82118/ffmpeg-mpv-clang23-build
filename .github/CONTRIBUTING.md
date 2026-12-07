# Contributing to `ffmpeg-mpv-clang23-build`

感謝你對本專案的興趣！在開立 Issue 或提交 Pull Request 前，請先閱讀本文件，確認問題是否屬於本專案的維護範圍。

Thank you for your interest in this project! Before opening an issue or submitting a pull request, please read this document to make sure your contribution falls within the project's maintenance scope.

## 1. 維護範圍 / Project Scope

本倉庫**僅維護建置系統、工具鏈整合與發行管線**，包含：

This repository maintains **the build system, toolchain integration, and release pipeline only**, including:

- LLVM/Clang 23 工具鏈建置與雙架構（`x86-64` / `x86-64-v3`）sysroot 隔離。
  - LLVM/Clang 23 toolchain builds and separate sysroots for the two target architectures (`x86-64` / `x86-64-v3`).
- 編譯與連結加固參數（ThinLTO、`GUARD_CF`、`mimalloc`）。
  - Compiler and linker hardening options (ThinLTO, `GUARD_CF`, and `mimalloc`).
- `overlays/`、`scripts/`、`docker/` 與 GitHub Actions CI 工作流程。
  - The `overlays/`, `scripts/`, and `docker/` directories, as well as GitHub Actions CI workflows.
- 授權合規驗證（`tests/test_offline.py`、`verify_build.py`、`Verify-WindowsBuild.ps1`）與著色器同步腳本。
  - License compliance checks (`tests/test_offline.py`, `verify_build.py`, and `Verify-WindowsBuild.ps1`) and shader synchronization scripts.

### Upstream software issues

本專案**不負責修復 FFmpeg、mpv 或其他上游軟體本身的程式碼缺陷**。

This project does **not** maintain or fix bugs in the upstream FFmpeg, mpv, or other third-party software themselves.

如果問題在使用主流 GCC 工具鏈的建置版本中也能重現，請優先向對應的上游專案回報。可參考 BtbN / Gyan.dev 的 FFmpeg 建置，以及 shinchiro 的 GCC 版 mpv。

If the issue is also reproducible in builds using mainstream GCC toolchains, please report it to the relevant upstream project first. You may use BtbN / Gyan.dev's FFmpeg builds and shinchiro's GCC-based mpv builds as references.

- FFmpeg: https://code.ffmpeg.org/FFmpeg/FFmpeg/issues
- mpv: https://github.com/mpv-player/mpv/issues
- mpv-winbuild-cmake: https://github.com/shinchiro/mpv-winbuild-cmake/issues

如果問題是由本專案的建置配方、Clang 特定設定、patch、工具鏈整合或 CI 工作流程所引起，則歡迎在本倉庫開立 Issue。

If the issue originates from this project's build recipes, Clang-specific configuration, patches, toolchain integration, or CI workflows, please open an issue in this repository.

## 2. Pull Request 規範 / Pull Request Guidelines

提交 PR 前，請確認符合以下條件：

Before submitting a pull request, please make sure that it satisfies the following requirements:

1. **維持 GPLv3 公開分發合規。**
   預設公開建置路徑（`--license gpl`）不得引入與 GPLv3 發行不相容的元件，例如 `GPLv2-only` 元件。不得在公開發行路徑中引入 FFmpeg 所定義的 `non-free` 組態，也不得將沒有明確再散布授權的 `UNLICENSED` 元件納入發行成品。

   **Maintain GPLv3 distribution compliance.**
   The default public build configuration (`--license gpl`) must not introduce components incompatible with GPLv3 distribution, such as `GPLv2-only` components. Do not introduce FFmpeg's `non-free` configuration into the public distribution path, or include `UNLICENSED` components without explicit redistribution permission.

2. **維持雙架構隔離。**
   不可破壞「先編譯 `x86-64-v3`、後編譯 `x86-64`」的安全順序，以避免 `libclang_rt.builtins.a` 等工具鏈產物互相覆蓋或污染。

   **Preserve dual-architecture isolation.**
   Do not change the required build order: compile `x86-64-v3` first, followed by `x86-64`. This order helps prevent toolchain artifacts such as `libclang_rt.builtins.a` from being overwritten or contaminated across architectures.

3. **通過離線回歸測試。**
   提交前請在本機執行：

   **Pass the offline regression tests.**
   Run the following command locally before submitting your changes:

   ```powershell
   python.exe .\tests\test_offline.py
   ```

4. **清楚描述變更內容。**
   PR 請說明修改的目錄或元件、修改原因，以及已執行的測試。若涉及第三方依賴或授權變更，請附上對應的上游版本、授權資訊及必要的來源連結。

   **Describe your changes clearly.**
   Explain which directories or components were modified, why the changes were necessary, and which tests were performed. If your changes affect third-party dependencies or licensing, include the relevant upstream versions, license information, and source references.

## 3. 授權與第三方元件 / Licensing and Third-Party Components

提交涉及第三方程式碼、函式庫、patch、著色器或其他資源的變更時，請確認其授權條款允許預定的使用與再散布方式。

When contributing third-party code, libraries, patches, shaders, or other resources, make sure their licenses permit the intended use and redistribution.

不得僅因某個元件能夠成功編譯或連結，就假設它可以納入公開發行成品。

Successful compilation or linking does not, by itself, establish that a component may be included in a public release.

請保留必要的版權聲明、授權文件及上游來源資訊。若不確定某項依賴的授權相容性，請先開立 Issue 討論，而不要直接將其加入預設公開建置路徑。

Preserve all required copyright notices, license texts, and upstream source information. If you are unsure whether a dependency is license-compatible, please open an issue for discussion before adding it to the default public build configuration.

---

感謝所有協助改善本專案的貢獻者！

Thank you to everyone who helps improve this project!
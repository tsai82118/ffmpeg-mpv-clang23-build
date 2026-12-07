pull_request_template.md

# Pull Request

## 1. 變更摘要 / Summary

<!-- 請簡述此 PR 解決的建置、工具鏈、CI 或腳本問題，以及主要變更內容。 -->

<!-- Briefly describe the build, toolchain, CI, or scripting issue addressed by this PR and summarize the main changes. -->

## 2. 變更類型 / Type of Change

- [ ] 工具鏈／編譯與連結參數調整（Clang 23 / ThinLTO / GUARD_CF / sysroot）
  - Toolchain / compiler and linker configuration (Clang 23 / ThinLTO / GUARD_CF / sysroot)
- [ ] `overlays/` 套件配方、第三方函式庫或依賴版本更新
  - `overlays/` package recipes, third-party libraries, or dependency version updates
- [ ] GitHub Actions CI / Docker / 建置與驗證腳本改進
  - GitHub Actions CI / Docker / build and verification script improvements
- [ ] 授權合規、第三方聲明或著色器清單更新
  - License compliance, third-party notices, or shader manifest updates
- [ ] 文件或其他維護工作
  - Documentation or other maintenance work

## 3. 提交前檢查 / Pre-submission Checklist

- [ ] 此變更屬於本倉庫的建置、工具鏈整合或打包維護範疇，而非應直接提交給 FFmpeg / mpv 上游的程式碼修復。
  - This change falls within this repository's build, toolchain integration, or packaging scope, rather than being an upstream FFmpeg / mpv code fix.

- [ ] 本機已通過離線回歸測試：
  `python.exe .\tests\test_offline.py`
  - The offline regression test has passed locally:
    `python.exe .\tests\test_offline.py`

- [ ] 確認預設公開發行模式（`gpl`）未引入不相容的 `GPLv2-only`、`non-free` 或未經授權的 `UNLICENSED` 元件。
  - Verified that the default public distribution configuration (`gpl`) does not introduce incompatible `GPLv2-only`, `non-free`, or unauthorized `UNLICENSED` components.

- [ ] 若新增或更新第三方依賴，已確認其版本、來源、授權相容性及必要的版權／授權聲明。
  - If third-party dependencies were added or updated, their versions, sources, license compatibility, and required copyright / license notices have been verified.

- [ ] 若更動 `toolchain.yml`、sysroot 或架構建置流程，已確認 `x86-64` 與 `x86-64-v3` 的 sysroot 隔離及必要建置順序未遭破壞（先編譯 `x86-64-v3`，再編譯 `x86-64`）。
  - If `toolchain.yml`, sysroots, or architecture build procedures were modified, verified that `x86-64` and `x86-64-v3` remain isolated and that the required build order is preserved (`x86-64-v3` first, followed by `x86-64`).

- [ ] 若更動發行流程或預編譯成品，已確認必要的安全性驗證、檔案完整性雜湊及發行內容正確。
  - If the release pipeline or prebuilt artifacts were modified, verified the required security checks, file integrity hashes, and release contents.

## 4. 其他說明 / Additional Notes

<!-- 如有未涵蓋於上述檢查項目的變更、測試結果或已知限制，請在此補充。 -->

<!-- Describe any additional changes, test results, or known limitations not covered above. -->
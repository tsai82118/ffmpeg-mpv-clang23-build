SECURITY.md
# Security Policy

# 安全性政策

## 1. Scope of This Repository / 本專案的安全維護範圍

本專案僅維護 **LLVM/Clang 23 建置配方、CI/CD 工作流程、工具鏈打包與二進位加固驗證**。本專案不負責修復 FFmpeg、mpv 或其他上游第三方軟體本身的安全漏洞。

This repository maintains **LLVM/Clang 23 build recipes, CI/CD workflows, toolchain packaging, and binary hardening verification only**. It is not responsible for fixing security vulnerabilities in FFmpeg, mpv, or other upstream third-party software.

### 1.1 請回報給本專案的安全性問題 / Report to This Repository

以下類型的安全問題屬於本專案的維護範圍：

The following security issues fall within the scope of this repository:

- **GitHub Actions 與 CI/CD 安全性：** 工作流程權限過度開放、腳本注入、快取投毒或其他可能影響建置環境與發行成品的漏洞。
  - **GitHub Actions and CI/CD security:** Excessive workflow permissions, script injection, cache poisoning, or other vulnerabilities that could compromise the build environment or release artifacts.
- **建置供應鏈完整性：** 第三方依賴來源遭竄改、固定版本或雜湊驗證失效，以及工具鏈或建置產物遭未授權修改。
  - **Build supply-chain integrity:** Tampered third-party dependency sources, failures in pinned-version or hash verification, and unauthorized modifications to toolchains or build artifacts.
- **預編譯成品安全性：** 非預期第三方 DLL、可疑執行檔，或應有的二進位安全防護設定失效（例如 PE `GUARD_CF` 未正確啟用）。
  - **Prebuilt artifact security:** Unexpected third-party DLLs, suspicious executables, or failures in expected binary security mitigations (for example, PE `GUARD_CF` not being properly enabled).
- **發行完整性與建置腳本：** `SHA256SUMS` 與實際成品不一致、發行檔案遭未授權替換，或 `Sync-MpvShaders.ps1` 等專案維護腳本存在可被利用的安全漏洞。
  - **Release integrity and build scripts:** Mismatches between `SHA256SUMS` and released artifacts, unauthorized replacement of release files, or exploitable security vulnerabilities in project-maintained scripts such as `Sync-MpvShaders.ps1`.

### 1.2 請直接回報上游的安全性問題 / Report Upstream Vulnerabilities

FFmpeg、mpv、LLVM/Clang 或其他多媒體編解碼器函式庫本身的安全漏洞，例如由特定影片或音訊檔案觸發的解析器記憶體破壞，應優先通報對應的上游安全團隊。

Security vulnerabilities originating in FFmpeg, mpv, LLVM/Clang, or other multimedia codec libraries—for example, parser memory corruption triggered by a specially crafted video or audio file—should be reported to the respective upstream security teams.

- **FFmpeg Security:** https://ffmpeg.org/security.html
- **mpv Security:** https://github.com/mpv-player/mpv/security
- **LLVM Security:** https://llvm.org/docs/Security.html

若上游漏洞同時涉及本專案的依賴版本選擇、建置設定或發行成品，亦可私下向本專案回報相關影響。

If an upstream vulnerability also affects this project's dependency versions, build configuration, or released artifacts, you may additionally report the relevant impact to this repository privately.

上游修復不代表本專案會立即取得修補版本。依賴版本更新、修補整合與後續建置均須經過維護者確認。

An upstream fix does not mean that this repository will immediately receive the patched version. Dependency updates, patch integration, and subsequent builds are subject to maintainer review.

## 2. Reporting a Vulnerability / 漏洞回報方式

**請勿在公開 Issues、Discussions 或 Pull Requests 揭露尚未修復的安全漏洞細節、概念驗證程式碼或可直接利用的攻擊方式。**

**Please do not disclose details of unpatched security vulnerabilities, proof-of-concept code, or directly exploitable attack methods in public Issues, Discussions, or Pull Requests.**

本專案使用 GitHub Private Vulnerability Reporting 接收私下漏洞回報：

This project uses GitHub Private Vulnerability Reporting for confidential vulnerability disclosures:

1. 前往本倉庫的 **Security → Advisories**。
2. 選擇 **Report a vulnerability**。
3. 提供漏洞影響範圍、受影響版本、重現步驟及其他有助於調查的資訊。

1. Navigate to this repository's **Security → Advisories** page.
2. Select **Report a vulnerability**.
3. Include the vulnerability's impact, affected versions, reproduction steps, and any other information useful for investigation.

請避免在回報內容中提供不必要的個人敏感資訊。

Please avoid including unnecessary personal or sensitive information in vulnerability reports.

所有回報均會由維護者視情況進行審查與調查，但本專案不保證特定的回應或修復時限。

All reports will be reviewed and investigated by the maintainer on a best-effort basis. However, no specific response or remediation timeframe is guaranteed.

## 3. Supported Versions / 支援版本

本專案採用滾動式每日建置模式，僅以下列最新發行標籤所對應的成品作為安全更新支援目標：

This project uses a rolling daily build model. Security updates are provided on a best-effort basis for artifacts associated with the following latest release tags:

| Release tag | Support status |
|---|---|
| `latest` | Supported on a best-effort basis |
| `toolchain-latest` | Supported on a best-effort basis |
| Historical date-based tags | Not supported |

- `latest`：最新的 FFmpeg / mpv 建置成品。
- `toolchain-latest`：最新的工具鏈發行成品。
- 歷史日期標籤：不提供回溯修補或個別安全更新。

- `latest`: The latest FFmpeg / mpv build artifacts.
- `toolchain-latest`: The latest toolchain release artifacts.
- Historical date-based tags: No backported fixes or individual security updates are provided.

建議使用者始終採用最新支援的發行成品。若發現歷史版本存在安全問題，請升級至最新支援版本。

Users are encouraged to use the latest supported release artifacts. If a security issue affects a historical build, please upgrade to the latest supported version.

---

Thank you for helping keep this project and its users safe.

感謝你協助維護本專案及使用者的安全。
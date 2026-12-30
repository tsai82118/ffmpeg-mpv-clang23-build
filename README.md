# FFmpeg + mpv Windows x64 Auto-Builder (LLVM/Clang 23 + ThinLTO + GUARD_CF, GPLv3)

每日自動於 GitHub Actions 建置基於 **LLVM/Clang 23 + ThinLTO + Control Flow Guard (`GUARD_CF`) + `mimalloc`** 的 Windows x64 **GPLv3** 可公開分發版本，補齊目前主流預編譯發行版（Gyan / BtbN 皆以 GCC 為主）之外的 Clang 23 雙架構（`x86-64` 與 `x86-64-v3`）選擇。

> Automated daily Windows x64 **GPLv3** builds of **FFmpeg** and **mpv** compiled with **LLVM/Clang 23 + ThinLTO + Control Flow Guard (`-mguard=cf` / `--guard-cf`) + `mimalloc`** for both `x86-64` and `x86-64-v3`.

---

## 為什麼值得做？ / Why This Build?

市面上已有許多優質的 Windows 預編譯版本（如 **BtbN/FFmpeg-Builds**、**Gyan.dev** 與 **shinchiro/mpv-winbuild-cmake**），但大多以 GCC 工具鏈為預設，或未同時涵蓋統一加固的雙架構 `FFmpeg` + `mpv` 組合。本專案的核心價值如下：

### 1. LLVM/Clang 23 相較傳統 GCC 工具鏈的優勢
- **ThinLTO 跨模組最佳化與極致連結效率：** 相較傳統逐檔最佳化，LLVM ThinLTO 在保持高並行編譯／連結速度 (`lld`) 的同時，能跨編譯單元進行函式內聯與死碼消除，特別有益於 FFmpeg 多層濾鏡管線與小型視訊／音訊 DSP 熱點。
- **Control Flow Guard (`GUARD_CF`) 全鏈路記憶體防護：** 從基底 MinGW-w64、`libc++`、`compiler-rt` sysroot 到所有第三方相依函式庫與最終 `ffmpeg.exe` / `mpv.exe`，統一啟用 `-mguard=cf` / `--guard-cf`（並由 `Verify-WindowsBuild.ps1` 實測驗證 PE `GUARD_CF` 旗標），緩解間接呼叫與函式指標劫持風險。
- **純 LLVM 執行期堆疊 + `mimalloc`：** 以 `Clang 23 + lld + libc++ + compiler-rt` 取代混編 GNU 執行期，提升現代 C++20/23 多媒體套件（`OpenColorIO`、`whisper.cpp`、`vvenc`、`libplacebo`）的編譯相容性，並以 `mimalloc` 降低多執行緒高併發記憶體配置競爭。
- **獨立雙 sysroot 編譯順序設計：** 先編 `x86-64-v3` 再編基準 `x86-64` 以保護共用 `libclang_rt.builtins.a` 不誤含 AVX2 指令，使兩個架構版本在同一工具鏈中乾淨隔離、各得其所。

### 2. 與主流預編譯版本之差異比較

| 比較項目 | 本專案 (`ffmpeg-mpv-clang23-build`) | 主流預編譯 FFmpeg (`BtbN` / `Gyan.dev`) | 主流 `mpv` 預編譯 (`shinchiro`) |
|---|---|---|---|
| **編譯器與連結器** | **LLVM/Clang 23 + `lld` + ThinLTO** | GCC (`x86_64-w64-mingw32-gcc`) | GCC / Clang-MinGW |
| **記憶體安全加固** | 全鏈路 **`GUARD_CF` (`-mguard=cf`)** + 驗證門檻 | 多未全鏈路啟用 `GUARD_CF` | 預設架構組建未統一強制驗證 `GUARD_CF` |
| **微架構分級** | **`x86-64-v3` (AVX2/FMA) + `x86-64` 雙版並發** | 主要為通用 `x86-64` | 雙架構 |
| **FFmpeg 覆蓋範圍** | `ffmpeg` + `ffprobe` + `ffplay` + **`libvmaf` / `whisper.cpp` / `librsvg` / `OpenColorIO` / Wave-3 parity** | 完整 `ffmpeg` / `ffprobe` / `ffplay` 與豐富擴充庫 | 以 `mpv` 為主 |
| **mpv 著色器與授權** | **25 支授權逐一稽核著色器** + 14 份原版授權全文 + 乾淨預設組態 + `Sync-MpvShaders.ps1` | 不適用 | 未預載本專案之 25 支授權稽核套件清單 |
| **可再用編譯工具鏈** | **提供 `toolchain-latest` `.tar.zst` 與 GHCR 容器**，免重編 LLVM | 內建於各自的 build env | 需自行執行 buildbot / bootstrap |

---

## 發佈產物設計 / Release Artifacts

每次建置皆於 GitHub Releases（採日期標籤 `build-YYYYMMDD-HHMM` 並直接標示為 GitHub `Latest`，不重複建立多餘複本；`/releases/latest` 自動指向最新版）產出兩組**各自獨立**的壓縮包，支援 `x86-64`（相容所有 x64 CPU）與 `x86-64-v3`（Haswell+ / Zen+，含 AVX2 / BMI2 / FMA 指令集優化）：

| Package | Contents | Architecture Matrix |
|---|---|---|
| `ffmpeg-gpl-win64-clang-<arch>-cfg-<stamp>.zip` | `ffmpeg.exe`, `ffprobe.exe`, `ffplay.exe`, `LICENSE.txt`, `THIRD_PARTY_LICENSES.md`, `revisions.json` | `x86-64-v3`, `x86-64` |
| `mpv-gpl-win64-clang-<arch>-cfg-<stamp>.zip` | `mpv.exe`, `mpv.com`, 25 curated GLSL shaders (`portable_config/shaders/`), `LICENSES/shaders/`, `Sync-MpvShaders.ps1`, 4 config/catalog files, clean `portable_config/mpv.conf`, `README-MPV-SHADERS.txt`, `LICENSE.txt`, `THIRD_PARTY_LICENSES.md`, `revisions.json` | `x86-64-v3`, `x86-64` |

日期版 tag 固定指向該次 workflow 的 builder commit。公開 Release 前會核對 tag、每個架構的 FFmpeg 與 mpv 原生驗證報告、ZIP 內外的版本紀錄，以及跨架構的上游 commit 和已提交補丁內容。任一檢查失敗就停止發佈。

壓縮包內的 `revisions.json` 用 `upstream_commits` 記錄完整上游 SHA，保留 `revisions` 短碼供更新檢查使用。`patched_heads` 記錄套用補丁後的本機 commit，`committed_patch_sha256` 以檔案模式、blob ID 和路徑比對已提交的變更。Release 附件將各架構的本機 commit 分列於 `patched_heads_by_arch`，避免 `git am` 的提交時間差觸發重建。

### 架構選擇與 x86-64-v3 硬體前提 / Architecture Selection & x86-64-v3 Prerequisites

| 版本 | 必要 CPU 指令集擴充 | 建議／支援處理器世代與系統條件 | 相容性備註 |
|---|---|---|---|
| **`x86-64-v3`** *(推薦現代 CPU 使用)* | `AVX`, `AVX2`, `BMI1`, `BMI2`, `F16C`, `FMA`, `LZCNT`, `MOVBE`, `OSXSAVE`（含 `SSE`–`SSE4.2`） | **Intel Haswell（第 4 代 Core, 2013）+**<br>**AMD Excavator（2015）/ Ryzen Zen 1（2017）+**<br>需開啟 `OSXSAVE`（Windows 10 / 11 x64 或 Windows Server 2016+） | 部分無 AVX2 的 Pentium / Celeron / Atom 低階晶片及未透傳 AVX2 的虛擬機不適用；誤用會立刻以 `STATUS_ILLEGAL_INSTRUCTION` (`0xC000001D`) 崩潰 |
| **`x86-64`** *(通用基準版)* | 標準 x86-64 (`SSE` / `SSE2`) | 幾乎所有 64 位元 x86 Windows 電腦與雲端 VM | 若執行 `x86-64-v3` 發生 `0xC000001D` 錯誤，請改用此版本 |

### 授權邊界、再分發與專利聲明 / Licensing, Redistribution & Patent Notice

本專案發佈物涵蓋四類性質不同的組件，其授權邊界各自獨立如下：

#### 1. 專案建置腳本（Project Build Scripts — `MIT`）
- 除另有明文標示者外，本倉庫自行撰寫之建置腳本、CI 工作流程、Docker 組態及 overlay 輔助腳本（`scripts/`、`overlays/`、`docker/`、`.github/workflows/`）均依根目錄 [`LICENSE`](./LICENSE) 採 **MIT License**（`MIT`）授權；`shinchiro/mpv-winbuild-cmake` 係於建置期動態 `git clone`，本倉庫未直接複製貼上任何上游 `.cmake` 配方檔。
- 第三方原始碼、套件及第三方 FFmpeg 補丁 [`overlays/patches/v9-libvvdec.patch`](./overlays/patches/v9-libvvdec.patch)（`LGPL-2.1-or-later`，Copyright (C) 2022 Thomas Siedel 等作者）仍維持其各自原始授權，不受倉庫層級 MIT 授權覆蓋。

#### 2. FFmpeg 與 mpv 二進位散佈包（Binary Distributions — `GNU GPL-3.0-or-later`）
- 公開發行之 `ffmpeg-*.zip` 與 `mpv-*.zip`（內含 `.exe` / `.com`）採 `--enable-gpl --enable-version3`（相容 OpenSSL 3.x `Apache-2.0`），嚴格排除不可再散佈元件（不含 `libfdk-aac`、`libfdk-xhe-aac`、`libmpeghdec`、`libnpp`、`decklink`、`libndi-newtek`），整體預期有效授權為 **GNU GPL-3.0-or-later**（實際合併授權仍視編入並連結之全部第三方函式庫、靜態／動態連結方式與精確版本而定），並固定將 [`licenses/GPL-3.0.txt`](./licenses/GPL-3.0.txt) 全文複製為壓縮包內的 `LICENSE.txt`（絕不將根目錄 MIT `LICENSE` 誤封裝進發行壓縮包；已由 `bundle_licenses.py`、`verify_build.py` 與 `Verify-WindowsBuild.ps1` 三道自動防呆閘門強制驗證）。
- **依賴稽核提醒：** README 所列套件清單僅供功能參考，不能替代實際依賴稽核；每次建置的精確組態與版本請以發佈包內 [`revisions.json`](./) 、`build-report-*.json` 及 `ffmpeg -buildconf` / `verify_build.py`（`Verify-WindowsBuild.ps1`）驗證結果為準。
- **既有元件與未來引入防呆：**
  - `libx265` 上游 `COPYING` 明定為 `GPL-2.0-or-later`（Debian 與 FFmpeg 官方皆依此認定可依第 3 條升級併入 GPLv3）。
  - 日後新增依賴時，除維持現有 non-free 攔截閘門外，亦須排除 `GPL-2.0-only`、`SSPL`、`AGPL`、`CC-NC` 與 `UNLICENSED` 套件。
  - 若需個人私下自編 non-free 版本，建置腳本仍保留 `--license nonfree` 參數（僅供本機個人測試，**嚴禁公開散布**）。

#### 3. mpv 精選 25 支 GLSL 著色器（Curated GLSL Shaders — GPLv3 第 5 條聚合資源）
- 隨附的 25 支 GLSL 著色器為純文字資源檔，僅於執行期由播放器／使用者另行載入，**並未靜態連結進 `mpv.exe`**，依 GNU GPLv3 第 5 條屬於獨立之**聚合（Aggregate）**資源，各自維持原上游授權（`MIT`、`BSD-2-Clause`、`LGPL-3.0-or-later`），**不因收錄於同一壓縮包而被重授權為 `GPL-3.0-or-later` 或 `MIT`**。
- 完整逐檔授權表、版權聲明與 15 份上游授權／標頭全文隨附於發佈包內 `LICENSES/shaders/` 與 `SHADER_LICENSES_MANIFEST.md`。

#### 4. 預編譯工具鏈散佈（Prebuilt Toolchain Distributions）
- 另行於 `toolchain-latest` 標籤下散佈之 `.tar.zst` 與 GHCR 容器映像內含 **LLVM/Clang 23 + LLD + libc++ + compiler-rt**（`Apache-2.0 WITH LLVM-exception`）、**MinGW-w64**（`ZPL-2.1 AND MIT` 與 `Public Domain`）、**Rust / Cargo**（`MIT OR Apache-2.0`）、**cargo-c**（`MIT`）與 **mimalloc**（`MIT`）。
- 上述工具鏈組件維持各自上游授權，**不因由本專案建置散佈而被重授權為 `MIT` 或 `GPL-3.0`**；上游完整授權條文、版權聲明、LLVM 例外條款與 NOTICE / DISCLAIMER 檔案均隨附於各工具鏈 `.tar.zst` 內的 `LICENSES-toolchain/`、獨立壓縮包 `toolchain-llvm23-licenses.tar.zst` 及 `TOOLCHAIN_LICENSES.md`。

#### 5. 對應原始碼（Corresponding Source — GNU GPLv3 第 6(d) 條）
- 每次公開發行之壓縮包皆隨附 [`LICENSE.txt`](./licenses/GPL-3.0.txt)、`THIRD_PARTY_LICENSES.md` 與 `revisions.json`，精確記錄本倉庫該次建置之 **commit SHA / URL**（涵蓋 `overlays/` 全數補丁與建置配方）以及上游相依儲存庫之精確 commit SHA。
- 依 GPLv3 第 6(d) 條，歷史發佈僅保留最新 **14** 份日期版以免留存無人維護之過期二進位檔；在二進位檔仍提供下載期間，對應原始碼參考皆維持可取得狀態，若任一第三方上游儲存庫發生 force-push、改名或移除導致連結失效，歡迎於 GitHub Issues 索取該版本原始碼快照。

#### 6. 專利聲明與 `BSD-3-Clause-Clear` 組件（Patent Notice）
- 本專案僅依各組件開源著作權授權提供軟體，**不授予亦不默示任何第三方技術之專利授權**。視訊與音訊編解碼標準及相關實作（包含但不限於 **H.264/AVC**、**H.265/HEVC**、**H.266/VVC** 與 **MPEG-5 LCEVC**）於特定司法管轄區可能涉及第三方標準必要專利（SEP）。
- **VVenC / VVdeC / LCEVCdec 邊界：** 本建置納入之 Fraunhofer `libvvenc` / `libvvdec` 與 V-Nova `lcevc_dec` 採用 `BSD-3-Clause-Clear`（著作權與 GPLv3 二進位整合相容，但條文**明確排除任何明示或默示專利授權**）。其中 V-Nova `LCEVCdec` 特別規定其為獨立專案而非貢獻予他專案，整合時須完整保留 `BSD-3-Clause-Clear` 與其附加授權／無專利條款（不採納整合方授權），該等條文與上游 `LICENSE.md` / `COPYING` 均於發佈包內 `THIRD_PARTY_LICENSES.md` 與 `LICENSES/third-party/` 完整保留。
- 下載者與商業使用／再散佈者須自行評估並向相關專利權人取得適用司法管轄區所需之一切專利授權。

#### 7. 無擔保聲明（No Warranty）
- 所有軟體均依其各自上游授權條款按「現狀（AS IS）」提供；除上游條款既有聲明外，本專案不提供任何額外品質保證、擔保或專利不侵權保證。

---

## mpv 精選 25 支着色器與使用說明 / Curated 25 GLSL Shaders for mpv

為確保公開發行版完全合規，`mpv` 壓縮包僅預載經逐一核對授權的 **25 支精選升頻 / 銳化 / 去振鈴着色器**（`--mode Official --skip-input-plus --export-licenses-dir`；屬於 GPLv3 §5 執行期獨立載入之聚合資源，維持各自原授權），並附完整上游授權／檔頭檔與 `LICENSES/shaders/SHADER_LICENSES_MANIFEST.md`：

| Upstream Source | Shaders | Verified SPDX License |
|---|---|---|
| `bloc97/Anime4K` (`v4.0.1`) | 8 shaders (`Clamp_Highlights`, `Restore_CNN_{M,L}`, `Upscale_CNN_x2_{S,M,L}`, `AutoDownscalePre_x2/x4`) | `MIT` |
| `Artoriuz` (`CfL_Prediction{,_Lite}`, `JointBilateral`, `PixelClipper`, `ArtCNN_C4F{16,32}`) | 6 shaders | `MIT` |
| `agyild` Gists (`FSR`, `CAS-scaled`, `NVScaler`) | 3 shaders | `MIT` |
| `funnyplanter/CuNNy` (`CuNNy-4x16-DS`, `CuNNy-4x16-DS-Q`) | 2 shaders | `LGPL-3.0-or-later` |
| `igv/FSRCNN-TensorFlow` (`8-0-4-1`, `16-0-4-1`) | 2 shaders *(release `.glsl` headers: `LGPL-3.0-or-later`; training repo root `LICENSE`: `GPL-3.0-only`)* | `LGPL-3.0-or-later` |
| `igv` Gists (`KrigBilateral`, `SSimSuperRes_RT`, `SSimDownscaler_RT`, `adaptive-sharpen_RT`) | 4 shaders (3× `LGPL-3.0-or-later`, 1× `BSD-2-Clause`) | `LGPL-3.0-or-later` / `BSD-2-Clause` |

*(完整 25 支檔案、雜湊與授權全文請見發佈包內 `LICENSES/shaders/SHADER_LICENSES_MANIFEST.md` 與 `portable_config/SHADERS_CATALOG.md`。)*

- **不包含 `hooke007/mpv_PlayKit` 與 `input_plus.lua`：** 上游 `LICENSE.MD` 規定未另列授權之腳本與檔案屬 `UNLICENSED`，故不納入公開分發壓縮包。
- **預設不強制啟用重型着色器：** `portable_config/mpv.conf` 保持乾淨基準設定（`vo=gpu-next`、`gpu-api=auto`、`hwdec=auto-safe`），不主動掛載 `glsl-shaders=`。使用者可參考 `portable_config/mpv-shaders-presets.conf` 與 `portable_config/input-shaders.conf` 自行開啟或以熱鍵切換。
- **本機同步 / 更新着色器（Windows PowerShell 5.1 / 7+）：**
  ```powershell
  # 僅同步與驗證公開授權 25 支精選着色器（預設合規模式）
  .\Sync-MpvShaders.ps1 -Mode Official -SkipInputPlus

  # 離線檢查雜湊完整性
  .\Sync-MpvShaders.ps1 -Mode Official -SkipInputPlus -CheckOnly

  # 個人本機可選安裝 PlayKit + input_plus.lua（僅供個人使用）
  .\Sync-MpvShaders.ps1 -Mode Hybrid
  ```

---

## 包含組件 / Codec & Filter Coverage (Wave 1 + 1b + 2 + VMAF + Wave 3 Parity)

- **Core:** FFmpeg (`master`) + mpv (`master`) + LLVM/Clang 23 ThinLTO + `GUARD_CF` + `mimalloc`
- **Hardware & Video Codecs:** NVENC / NVDEC / CUVID / QSV (`libvpl`) / AMF / D3D11VA / DXVA2 / Vulkan / OpenCL (`--enable-opencl`), `libx264` (8+10-bit), `libx265` (8+10+12-bit), `libaom`, `libsvtav1`, `librav1e`, `libdav1d`, `libvpx`, `libvvenc`, `libvvdec`, `libxevd`, `libxeve`, `liboapv`, `libsvtjpegxs`, `libkvazaar`, `libjxl`, `libwebp`, `libopenjpeg`, `libtheora`, `libxvid`, `lcevc_dec`
- **Filters, Audio & Subtitles:** `libvmaf` (內建 model), `libplacebo`, `libshaderc`, `libzimg`, `libass`, `harfbuzz`, `fribidi`, `libaribcaption`, `subrandr`, `libopus`, `libmp3lame`, `libvorbis`, `libsoxr`, `librubberband`, `libbs2b`, `libmysofa`, `libsnappy`, `libssh`, `libsrt`, `librist`, `libzmq`, Wave 3 BtbN/Gyan parity libraries (`whisper.cpp`, `librsvg`, `OpenColorIO`, `libcodec2`, `libflite`, `libgme`, `libgsm`, `libilbc`, `liblc3`, `libmodplug`, `libopencore-amr`, `libtwolame`, `libvo-amrwbenc`, `libdvdnav`/`libdvdread`, `libbluray`, `libcdio-paranoia`, `chromaprint`, `frei0r`, `ladspa`, `libvidstab`, `liblensfun`, `libsixel`, `libcaca`, etc.)

---

## 首次啟用 GitHub Actions 工作流程 / First-Time CI Setup

本倉庫採用「雙層 CI」架構以節省每日建置時間：

1. **步驟一：手動建置或重打包基礎工具鏈映像檔**
   建立包含 LLVM/Clang 23、雙架構 MinGW-w64 sysroot（先 `x86-64-v3` 後 `x86-64`，確保共用的 `libclang_rt.builtins.a` 相容基準 x64）與 Rust + `cargo-c` 的 GHCR 容器映像：
   ```powershell
   gh workflow run toolchain.yml -R tsai82118/ffmpeg-mpv-clang23-build
   ```
   *(`toolchain.yml` 僅手動執行；每週更新監看由 `toolchain-watch.yml` 發 issue 通知，不會自動重建工具鏈。等待手動 workflow 成功將映像推播至 GHCR。)*

2. **步驟二：執行每日雙架構 GPLv3 建置、原生 Windows 驗證與發佈**
   ```powershell
   gh workflow run daily-build.yml -R tsai82118/ffmpeg-mpv-clang23-build -f force_build=true -f archs=both
   ```
   之後排程會在每日 `02:00 UTC` 先執行 `check_updates.py --ci-check` 比對 `shinchiro/mpv-winbuild-cmake`、依賴 repo 與本倉庫 commit；僅當上游或建置配方有更新時才自動觸發完整建置、於 `windows-latest` 跑完 `Verify-WindowsBuild.ps1` 煙霧與合規檢查，並發佈最新日期版自動設為 `Latest` Release（保留最新 14 份歷史日期發佈）。

---

## 預編譯 Clang 23 工具鏈散佈與雲端 VM 使用指南 / Prebuilt Toolchain Distribution & Cloud VM Usage

從零編譯整套 **LLVM/Clang 23 + 雙架構 MinGW-w64 sysroot + Rust** 需耗時約 **1 小時 20 分鐘** 並消耗大量記憶體／swap，極易在 **Google Colab 免費版（約 12.7 GB RAM）** 或一般免費雲端 VM 觸發 LLVM OOM。因此 `toolchain.yml` 會同步把編譯好的工具鏈打包為 `.tar.zst` 散佈於 GitHub Releases（統一以滾動標籤 `toolchain-latest` 發佈並設為 non-latest 以免覆蓋 FFmpeg/mpv 的 `Latest` 標籤；各日期快照保留於 GHCR `:llvm23-YYYYMMDD`）。

Daily workflow 在排程與手動執行時都預設依根目錄 `toolchain.lock.json` 使用不可變 GHCR digest；手動執行時 `toolchain_ref` 可留空使用鎖定版本、設為 `latest` 解析一次當下 digest，或提供 `sha256:<64 位小寫十六進位>`。`ffmpeg_ref` 可指定經驗證的 FFmpeg 分支、標籤或提交，`pgo_mode` 可選 `auto`（預設：每 7 天或工具鏈更新時於 Pass 0 驗證打包後附掛產出純 GPLv3 `.profdata`）、`always` 或 `skip`。`toolchain.yml` 僅能手動執行，預設 `track_upstream=true`（追蹤上游；設為 `false` 則依 `toolchain.lock.json` 重編）且預設 `update_lockfile=true`（成功推送 GHCR 與 `toolchain-latest` 後自動回寫並推送更新後的 `toolchain.lock.json` 至目標分支，同時保留 `toolchain-lock-updated` artifact 與 Step Summary）。每週 `toolchain-watch.yml` 會檢查主要與重大工具鏈更新，並以去重 GitHub Issue 通知維護者及附上手動啟動命令。

鎖檔記錄 2026-12-09 成功建置的不可變映像 digest，`definition_sha256` 也與目前的 Dockerfile 和建置腳本相符。手動工具鏈建置產生的新鎖檔會記錄實際定義雜湊及最新穩定 Rust、MinGW-w64、cargo-c 標籤。

外部 VM、Colab 與 WSL2 可用 `scripts/detect_vm_resources.py` 依 cgroup、可用記憶體與磁碟空間選擇平行度。`scripts/build-ci.sh --full-lto-tier auto` 會按 RAM 選擇保守的 Full LTO 套件層級，並在需要時退回 ThinLTO。若已有工具鏈目錄不完整，可加 `--auto-fetch-toolchain`，並用 `--toolchain-sums-sha256` 固定下載 manifest。

**平行建置與失敗重試**

- 建置啟動時會依 CPU 配額與可用 RAM 分配平行工作數，並寫入 `vm-resource-report.json`。4 CPU、15.6 GiB RAM、6 GiB swap 且可用 RAM 充足時，預設同時建置兩個套件，每個套件分得兩個編譯工作。可用 RAM 低於 10 GiB 時，預設只建置一個套件。手動指定 `--top-jobs` 會重新分配子工作預算，明確指定的 `--jobs`、`--lto-jobs` 與 `--cargo-jobs` 優先。
- 主建置的 FFmpeg 若自動分得 2 jobs、總預算至少 4 且符合下列即時資源條件，會嘗試獨占套件建置額度，用 `-j3` 預建靜態庫與已啟用的命令列工具物件。完成後釋出額度，交回原本的 `-j2` 建置完整目標。其他套件正在使用額度、偵測到記憶體壓力、資料不足或手動指定平行度時，直接沿用原設定。mpv 編譯、PGO Pass 1 和安裝不借用額度。
- FFmpeg、mpv 的 build 步驟可在取得 LLD 互斥鎖後，將單次 ThinLTO 連結從 2 提升至 3 jobs。啟動時須有至少 4 個工作預算、14.5 GiB 有效 RAM、10 GiB 可用 RAM。有效 RAM 不足 16 GiB 時，另需至少 4 GiB swap。每次連結前會重新檢查 CPU、記憶體和 swap。偵測到記憶體壓力、OOM 記錄或資料不足時維持 2 jobs。此調整不改變編譯平行度、Full LTO 選級或分割數。指定 `--lto-jobs` 或停用連結互斥時不自動提升。
- 寫入同一個 MinGW prefix 的安裝命令會共用 `.ci-install.lock`，主機需提供 util-linux 的 `flock`。Wave 3 helper 在編譯完成後才取鎖。無法拆開編譯與安裝的命令會在整個執行期間持鎖。
- `safe_make.sh` 只在平行編譯回傳 2 且 stderr 出現 `Text file busy` 或 `ETXTBSY` 時考慮重試。已知的編譯、記憶體或磁碟錯誤會停止建置。重試使用 `-B -j1` 強制重建一次，安裝命令不會重試。可用 `CI_SAFE_MAKE_NO_RETRY=1` 停用重試。

**Daily Build 效能比較**

- 在各架構的 Actions console 搜尋 `[runner]`，先核對 CPU 型號、每核心執行緒、runner 映像版本、根裝置分類 `root` 和檔案系統 `fs`。分類會交叉檢查 `findmnt` 和 `df` 的結果。`Free runner disk space` 依序清理五個目錄，最後清 Docker 映像。`[cleanup]` 保留每個目錄的獨立秒數、退出碼與 `workers=1` 彙總。和先前平行清理對照時請比較整個步驟的時間。
- `[package-perf]` 列出 OpenSSL、libjxl、HarfBuzz、AOM、OpenAL Soft 與 SVT-AV1 各自的 Ninja build 步驟耗時。各套件的平行區間可能重疊，不能直接加總。主建置透過各自的 `CCACHE_STATSLOG` 計算 build 命令的直接命中、預處理命中與未命中次數。分母為可快取呼叫數，`direct_rate` 只計直接命中，`hit_rate` 包含兩類命中。沒有有效計數時顯示 `n/a`。暫存計數隨建置階段清除，只在 console 顯示彙總。
- `[ccache]` 列出還原來源 run ID。`phase=main delta` 只計算本次主建置，命中率為直接命中與預處理命中之和除以可快取呼叫數。`cumulative` 包含舊快取累積值。計數缺失、歸零或沒有可快取呼叫時顯示 `n/a`。PGO Pass 1 停用 ccache。
- `[build-perf]` 區分主建置與 PGO Pass 1。`avg_cpus` 是 cgroup CPU 用量除以經過時間。`[monitor]` 的 `interval_avg_cpus` 只涵蓋上次心跳至今，可對照 FFmpeg、mpv 與 `ld.lld` 的活動。限流與 OOM 為階段增量，記憶體峰值涵蓋 cgroup 的整個存續期，含檔案快取。FFmpeg 與 mpv 秒數來自本次 Ninja 的 build 步驟，含連結，不含 configure 與 install。無法取得時顯示 `n/a`。
- `[lto]` 列出預檢後的套件配置。自動模式在啟動時選級，`effective_tier=0` 仍會為所列套件啟用 Full LTO，`off` 才是關閉。比較不同日期時應分開看架構、快取命中率與 PGO 階段。上述資訊只印在 console，不新增 artifact 或快取。
- `terminal_thin_limit` 為啟動時的末端上限。`[thinlto]` 依階段、套件、實際 jobs 和原因彙總連結次數，供核對是否升至 3 jobs。暫存計數會在階段結束或腳本退出時清理。
- `[terminal-compile]` 記錄 FFmpeg 與 mpv 的編譯工作數和決策原因。`wall_s` 合併重疊的 Clang `-c` 呼叫區間，包含 ccache，不計空檔、獨立組譯器或連結。`span_s` 是首尾呼叫的跨度，`avg_cpus` 為編譯 CPU 秒數除以 `wall_s`。`object_pass_s` 是 FFmpeg 額外物件階段的實際時間，含組譯和封裝靜態庫。快取計數為該套件建置起訖間的差額，可能包含同時執行的其他套件。
- `[thinlto-perf]` 分列每次末端連結的 `lock_wait_s`、取得鎖並檢查資源後的 `wall_s`、`cpu_s`、單次 LLD 的 `max_rss_mib` 與退出碼。`[thinlto-summary]` 彙整連結耗時、最高 RSS、降級和失敗次數。編譯與連結可能有重疊，請用 `[build-perf]` 比較整體耗時。
- 發布後按分支、架構和快取用途分組，保留最新的 `-run-` 格式快取。只有同組最新快取非空，才會清除更舊的建置快取，包括舊命名格式的 ccache 和 Cargo registry。還原時仍只使用同架構的新格式。

**Daily Build 失敗診斷**

- 每日建置由 `check-updates` 一次解析啟用的 Git 套件與配方完整 SHA。矩陣使用同一份 `upstream_pins`，經核准的備援鏡像仍須通過原本的驗證。可搜尋 `[upstream-pins]` 查看鎖定數量。每個 Git 套件下載後、套用補丁前都會核對 checkout，封裝時只接受實際取得的本機版本。發布前仍比對架構與 ZIP 內容，並再次與矩陣的版本清單核對。未指定矩陣清單的本機建置沿用原有方式。
- 若發布因版本快照、ZIP、建置報告、SHA256SUMS、checkout、上傳清單或標籤比對失敗而停止，請在 Annotations 或 Job Summary 查看 `Release blocked`。跨架構版本不一致時會依顯示的架構順序列出差異套件和對應的提交或補丁雜湊。摘要經過濾且限制長度，詳細差異保留在該步驟的 console，不另存診斷 artifact。
- 在 Actions 的 Annotations 查看上游檢查、配方下載、shader 預備、映像下載與建置容器的最終失敗原因。上游檢查會列出失敗套件、狀態、來源、ref 和可辨識的 HTTP 錯誤。重試成功不會新增錯誤註記。GitHub Runner 仍可能另列退出碼。
- 上游 Git 查詢最多執行四輪。對允許清單中的 Codeberg 套件（目前為 `mujs`），即使查詢 `HEAD` 成功，Daily Build 也會核對 Artifex GitHub 鏡像。兩邊完整 SHA 相同才優先使用鏡像。若鏡像無法核對，保留已確認的原站版本。若原站 Git 持續無法連線，則須由 Codeberg API 確認預設分支，再與鏡像比對。API 遇到暫時性連線錯誤會重試一次，仍無法核實版本或 ref 有誤時停止建置。
- 兩個架構共用相同的版本和鏡像選擇。已驗證的鏡像套件會先執行 Ninja 的下載步驟，主建置沿用其完成紀錄。若鏡像下載出現 HTTP 504 等暫時性傳輸錯誤，僅該下載步驟改從原站重試一次，保留指定 SHA。套用補丁前、打包和發布時仍須核對版本。搜尋 `[mirror]` 可查看來源與重試結果。
- 在 Actions 的建置步驟搜尋 `[ci-failure]`，可查看失敗階段、`build-ci.sh` 行號和退出碼。`[FIRST ERROR]` 標出第一個可辨識的錯誤及前後各 30 行。失敗套件最多列出 8 份日誌，每份保留最後 100 行。找不到明確錯誤時可從 `Tail of` 追查。
- `[resources]` 列出失敗時的 RAM、swap、磁碟與 cgroup OOM 累計數。計數不代表本次一定發生 OOM。容器若被直接終止而無法執行 EXIT，會改列 runner 端的資源快照。
- `[retry]` 記錄首次失敗與重試結果。Make 以相同 ID 配對，失敗時最多印出最近 40 筆事件。成功建置不掃描套件日誌，暫存追蹤檔會在離開時清除。
- 配方下載、上游檢查、shader 預備、Docker 即時輸出、診斷節錄和既有 PGO 失敗狀態會過濾常見權杖、認證標頭、帶密碼的 URL 與私鑰。仍應避免把秘密放進命令列。診斷保留在 Actions console，錯誤註記只使用過濾後的摘要，不新增診斷 artifact。

**例行工具鏈更新**

`toolchain-watch.yml` 每週比對 LLVM 穩定版標籤、鎖定主版本的修補版及上游配方選用的 Clang 主版本。遇到新版時，先確認配方支援該版本。升級日期以正式標籤為準。提醒清單會依 `scripts/build-toolchain.sh` 的 profile 編譯選項及 `docker/Dockerfile.toolchain` 的 sccache 安裝命令更新，即使上游版本未再變更也會刷新。核心更新偵測仍維持純 Git 查詢；Issue 同步階段（`scripts/sync_toolchain_watch_issue.py --enrich-changelog`）會另以純規則最佳努力方式附上折疊的上游 changelog／重點與鎖定 Rust nightly 版本比對提示，並將 `@mention`、`#issue` 及上游 PR／issue 連結脫敏以避免誤 ping 或跨倉引用。

**獨立 MIT 工具鏈建置器（Stage 1）**：`scripts/build-toolchain.sh` 已改為直接從 `llvm/llvm-project`、`mingw-w64/mingw-w64`、`microsoft/cppwinrt`、`rustup` 與 `cargo-c` 建置的純 MIT 獨立腳本，**不再依賴 `shinchiro/mpv-winbuild-cmake`**，並預編 `libclang_rt.profile` 同時安裝至 `lib/windows/libclang_rt.profile-x86_64.a` 與 `lib/x86_64-pc-windows-gnu/libclang_rt.profile.a`（兩組 sysroot 均啟用 `-mguard=cf`）。手動觸發 `toolchain.yml` 時可透過 `clang_version`（如 `23`、`24` 或 `latest`）與 `llvm_ref`（如 `llvmorg-23.1.9`、`release/24.x`）直接建置新主版本工具鏈，不影響既有 `toolchain.lock.json` 直到新映像推送成功並更新鎖檔。

下次例行升級可將兩項變更一起合入，再手動執行一次 `toolchain.yml`（`track_upstream=true`、`repackage_only=false`、`update_lockfile=true`）。核對兩個 runtime 路徑、`sccache --version`、映像 digest 和 `toolchain.lock.json` 的 `definition_sha256`。清單僅檢查配方，實際快取命中仍須確認 Rust wrapper 與快取持久化設定。

> **主機執行前提（Host Requirement）：** 預編譯之 host 二進位檔建置於 **Ubuntu 24.04 LTS x86_64（`glibc >= 2.39`）**。可直接在 **Google Colab Free**、**GitHub Actions (`ubuntu-24.04`)**、**WSL2 Ubuntu 24.04** 等環境解壓即用；若宿主環境 `glibc < 2.39`（如 Ubuntu 22.04 或部分舊映像），請改用下方的 GHCR 容器映像。

### 散佈檔案清單（Release Tag: `toolchain-latest`）
- `toolchain-llvm23-host.tar.zst`：Host LLVM/Clang 23、`lld`、`llvm-ar` 與 MinGW 包裝腳本（解壓至 `clang_root_23/`）
- `toolchain-llvm23-sysroot-x86-64-v3.tar.zst`：`-march=x86-64-v3` MinGW-w64 + `libc++` + `compiler-rt` sysroot（解壓至 `sysroot-x86-64-v3/`）
- `toolchain-llvm23-sysroot-x86-64.tar.zst`：基準 `x86-64` MinGW-w64 + `libc++` + `compiler-rt` sysroot（解壓至 `sysroot-x86-64/`）
- `toolchain-llvm23-rustup.tar.zst`：預裝 `x86_64-pc-windows-gnu`、`x86_64-pc-windows-gnullvm` 與 `cargo-c` 之 Rust 工具鏈（解壓至 `rustup/`）
- `toolchain-llvm23-licenses.tar.zst` & `TOOLCHAIN_LICENSES.md`：完整上游工具鏈授權與 NOTICE 檔（亦已內嵌於各 `.tar.zst` 壓縮包內 `LICENSES-toolchain/`）
- `SHA256SUMS-toolchain.txt` & `toolchain-metadata.json`：完整性校驗雜湊與版本資訊

2026-12-09 重建之工具鏈 archive SHA-256 快照記錄於 [SHA256SUMS-toolchain-2026-12-09.txt](SHA256SUMS-toolchain-2026-12-09.txt)。這是日期快照；下載滾動標籤 `toolchain-latest` 時，仍請使用該次 Release 內的 `SHA256SUMS-toolchain.txt` 校驗。

### 方式一：使用 `scripts/fetch-toolchain.sh`（推薦用於 Google Colab / GitHub Actions / WSL2）

```bash
# 1. 安裝基本解壓與相依工具（若為乾淨 Ubuntu 24.04 VM / Colab）
sudo apt-get update -qq && sudo apt-get install -y --no-install-recommends curl tar zstd

# 2. 下載本倉庫並一鍵拉取 + 校驗 + 解壓預編譯工具鏈（預設抓取 x86-64-v3，可改 --arch x86-64 或 both）
git clone --depth 1 https://github.com/tsai82118/ffmpeg-mpv-clang23-build.git
cd ffmpeg-mpv-clang23-build
bash scripts/fetch-toolchain.sh --arch x86-64-v3 --out-dir /opt/toolchain

# 3. 直接開始編譯 FFmpeg + mpv，完全跳過 LLVM 編譯與 OOM 風險
bash scripts/build-ci.sh \
  --arch x86-64-v3 \
  --toolchain-dir /opt/toolchain \
  --work-dir /tmp/work \
  --ccache-dir /tmp/ccache \
  --out-dir /tmp/out \
  --skip-smoke
```

### 方式二：在自訂外部腳本中直接以 `curl | tar --zstd` 抓取（無須 clone 本倉庫）

```bash
TOOLCHAIN_DIR="/opt/toolchain"
BASE_URL="https://github.com/tsai82118/ffmpeg-mpv-clang23-build/releases/download/toolchain-latest"
mkdir -p "$TOOLCHAIN_DIR"/{clang_root_23,sysroot-x86-64-v3,rustup}

curl -fsSL "$BASE_URL/SHA256SUMS-toolchain.txt" -o /tmp/SHA256SUMS-toolchain.txt
for pkg in toolchain-llvm23-host.tar.zst toolchain-llvm23-sysroot-x86-64-v3.tar.zst toolchain-llvm23-rustup.tar.zst; do
  curl -fL --retry 3 "$BASE_URL/$pkg" -o "/tmp/$pkg"
  (cd /tmp && grep " $pkg\$" SHA256SUMS-toolchain.txt | sha256sum -c -)
done

tar --zstd --no-same-owner -xf /tmp/toolchain-llvm23-host.tar.zst -C "$TOOLCHAIN_DIR/clang_root_23"
tar --zstd --no-same-owner -xf /tmp/toolchain-llvm23-sysroot-x86-64-v3.tar.zst -C "$TOOLCHAIN_DIR/sysroot-x86-64-v3"
tar --zstd --no-same-owner -xf /tmp/toolchain-llvm23-rustup.tar.zst -C "$TOOLCHAIN_DIR/rustup"
printf '23\n' > "$TOOLCHAIN_DIR/clang-version.txt"

export PATH="$TOOLCHAIN_DIR/clang_root_23/bin:$TOOLCHAIN_DIR/rustup/.cargo/bin:$PATH"
export RUSTUP_HOME="$TOOLCHAIN_DIR/rustup/.rustup"
export CARGO_HOME="$TOOLCHAIN_DIR/rustup/.cargo"
clang --version
```

### 方式三：於支援 Docker 的環境直接使用 GHCR 容器（如 GitHub Actions / Kaggle Docker / 本機 Linux）

```bash
docker pull ghcr.io/tsai82118/ffmpeg-mpv-clang23-build/toolchain:latest
```

### 維護者快速重打包指令（免重編 LLVM，直接將現有 GHCR `:latest` 轉發為 `.tar.zst` Release）

```powershell
gh workflow run toolchain.yml -R tsai82118/ffmpeg-mpv-clang23-build -f repackage_only=true
```

---

## 預訓練純 GPLv3 LLVM PGO Profile 散佈（Release Tag: `pgo-latest`）

為節省 Colab / 免費雲端 VM 的 2-Pass PGO 重編時間，每日工作流程在滿足刷新條件（`pgo_mode=auto` 預設為距上次更新 `>= 7` 天、`toolchain_digest` / `clang_version` 變更或手動設為 `always`）時，會於正式 **Pass 0 GPLv3 壓縮包驗證打包完成後**，在同一容器隔離執行（`CCACHE_DISABLE=1`、失敗不阻斷每日發佈）Pass 1 插樁與純合成 `lavfi`（`testsrc2` / `sine`）Wine64 訓練（涵蓋 `x265`、`vmaf`、`libplacebo`、`ffmpeg`、`mpv`），並於獨立滾動標籤 **`pgo-latest`**（`--latest=false`）釋出：

- `pgo-clang23-x86-64-v3.profdata`、`pgo-clang23-x86-64.profdata`：對齊 `-mguard=cf` / `-ffp-contract=on` 與鎖定 `Clang 23` 的純計數 profile 檔（不含任何 non-free 編解碼器或外部影音素材）。
- `SHA256SUMS-pgo.txt` & `pgo-metadata.json`：含 `clang_version`、`toolchain_digest`、熱點清單與完整 40 碼上游 commit SHA，供外部建置腳本（例如 `--pgo-reuse`）進行完整簽章與新鮮度驗證。
- `pgo-status-<arch>.json`（僅 Pass 1 失敗時）：含 `arch`、`status: "failed"`、`reason`（例如前置檢查、stamp 重置、Ninja dry-run、`ffmpeg-patch`／`mpv-patch` 預套與驗證、插樁建置首個 `FAILED:` 目標或訓練失敗），以及選填的 `error_tail`（字串陣列，最多 30 行／4000 字元；僅在擷取到 `dump_failed_logs` 區段或 patch／Ninja 失敗日誌尾部時寫入）；`publish-pgo` 會將其內容寫入 Step Summary 與日誌，同時保留既有 `pgo-latest` 不更新且不阻斷每日 GPLv3 發佈。

只有同一次執行的兩個架構都完成訓練、通過雜湊驗證，且來源符合 Pass 0 的紀錄，才會更新 `pgo-latest`。手動只建置單一架構時，仍可從該次 Actions 的 `pgo-<arch>` artifact 下載成功產生的 profile。若缺少架構或有失敗報告，Step Summary 會列出原因，既有的共用版本維持不變。

```powershell
# 手動強制重訓兩個架構，通過驗證後更新 pgo-latest
gh workflow run daily-build.yml -R tsai82118/ffmpeg-mpv-clang23-build -f force_build=true -f archs=both -f pgo_mode=always
```

---

## 本機開發與測試 / Local Verification

在 Linux 或 WSL 可另跑 `python3 tests/test_build_concurrency.py` 與 `python3 tests/test_terminal_build.py`，使用 GNU Make、Bash 和 `flock` 測試重建、安裝互斥、末端工作額度與效能統計。

```powershell
# 執行離線單元與合規回歸測試（overlays 雙授權切換、YAML/編碼檢查、verify_build 防洩漏測試）
python.exe .\tests\test_offline.py

# 驗證既有的本機編譯成品或壓縮包
.\scripts\Verify-WindowsBuild.ps1 -Target <path-to-zip-or-dir> -License gpl -Package ffmpeg -AllowOpenCL
.\scripts\Verify-WindowsBuild.ps1 -Target <path-to-zip-or-dir> -License gpl -Package mpv -ExpectCuratedShaders
```

> 若要在區域端加速重編基礎工具鏈映像，可對 `scripts/build-toolchain.sh` 傳入 `--seed-cache-dir <path/to/ffmpeg-mpv-colab-cache>`，由既有的 `.tar.zst` 還原 Clang host 與雙 sysroot。

---

## 貢獻者與致謝 / Contributors & Credits

詳細名單與分工請見 [`CONTRIBUTORS.md`](./CONTRIBUTORS.md)：

- **Project Author & Maintainer:** [Peter Tsai (`@tsai82118`)](https://github.com/tsai82118)
- **AI Co-Author & Engineering Assistant:** **Antigravity (Google DeepMind)** — CI/CD architecture, GPLv3 compliance overlays, curated shader license auditing, live VM heartbeat telemetry, and cross-platform verification tooling
- **AI Co-Author & Engineering Assistant:** **Gemini (Google) / Neon (AI Studio)** — architecture review, security/CI/LTO auditing, root-cause diagnostics, and multi-pass remediation guidance (VM resource tiering safety, `llvm-wrapper` regeneration & `pipefail` SIGPIPE catch, non-greedy `PKG_CONFIG_LIBDIR`/`sysroot-x86-64*` wrapper relocation, Full LTO `va_list` preflight & symlink-alias `argv[0]` lifecycle fixes, `repackage_only` digest/wrapper auditing, FFmpeg commit pinning design, and GitHub Actions free-tier limit analysis)
- **AI Co-Author & Engineering Assistant:** **Codex (OpenAI)** — toolchain update watcher, manual-only toolchain policy, lockfile generation, cgroup-aware VM resource detection, selective Full LTO tiering, prebuilt toolchain archive verification, FFmpeg resolved-commit pinning, incremental build handling, PE Load Config CFG auditing, Wave 3/VMAF static-link hardening, and related offline regression tests
- **AI Co-Author & Engineering Assistant:** **OpenCode Agent / Meta Muse Ember 1.1** — guided implementation and iterative code edits under the OpenCode harness (toolchain wrapper relocation across `build-ci.sh`/`fetch-toolchain.sh`/`toolchain.yml`, `llvm-wrapper` regeneration & validation, Full LTO `.ci-full-*`/`exec -a "$0"` promotion & `va_list` preflight, `toolchain.yml`/`daily-build.yml` hardening, `AGENTS.md`, and offline regression tests)
- **Upstream Foundations:** [`shinchiro/mpv-winbuild-cmake`](https://github.com/shinchiro/mpv-winbuild-cmake), FFmpeg, mpv, LLVM/Clang, and the upstream GLSL shader authors

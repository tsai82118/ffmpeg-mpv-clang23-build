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

每次建置皆於 GitHub Releases（含日期標籤 `build-YYYYMMDD-HHMM` 與滾動更新 `latest`）產出兩組**各自獨立**的壓縮包，支援 `x86-64`（相容所有 x64 CPU）與 `x86-64-v3`（Haswell+ / Zen+，含 AVX2 / BMI2 / FMA 指令集優化）：

| Package | Contents | Architecture Matrix |
|---|---|---|
| `ffmpeg-gpl-win64-clang-<arch>-cfg-<stamp>.zip` | `ffmpeg.exe`, `ffprobe.exe`, `ffplay.exe`, `LICENSE.txt`, `THIRD_PARTY_LICENSES.md`, `revisions.json` | `x86-64-v3`, `x86-64` |
| `mpv-gpl-win64-clang-<arch>-cfg-<stamp>.zip` | `mpv.exe`, `mpv.com`, 25 curated GLSL shaders (`portable_config/shaders/`), `LICENSES/shaders/`, `Sync-MpvShaders.ps1`, 4 config/catalog files, clean `portable_config/mpv.conf`, `README-MPV-SHADERS.txt`, `LICENSE.txt`, `THIRD_PARTY_LICENSES.md`, `revisions.json` | `x86-64-v3`, `x86-64` |

### 架構選擇與 x86-64-v3 硬體前提 / Architecture Selection & x86-64-v3 Prerequisites

| 版本 | 必要 CPU 指令集擴充 | 建議／支援處理器世代與系統條件 | 相容性備註 |
|---|---|---|---|
| **`x86-64-v3`** *(推薦現代 CPU 使用)* | `AVX`, `AVX2`, `BMI1`, `BMI2`, `F16C`, `FMA`, `LZCNT`, `MOVBE`, `OSXSAVE`（含 `SSE`–`SSE4.2`） | **Intel Haswell（第 4 代 Core, 2013）+**<br>**AMD Excavator（2015）/ Ryzen Zen 1（2017）+**<br>需開啟 `OSXSAVE`（Windows 10 / 11 x64 或 Windows Server 2016+） | 部分無 AVX2 的 Pentium / Celeron / Atom 低階晶片及未透傳 AVX2 的虛擬機不適用；誤用會立刻以 `STATUS_ILLEGAL_INSTRUCTION` (`0xC000001D`) 崩潰 |
| **`x86-64`** *(通用基準版)* | 標準 x86-64 (`SSE` / `SSE2`) | 幾乎所有 64 位元 x86 Windows 電腦與雲端 VM | 若執行 `x86-64-v3` 發生 `0xC000001D` 錯誤，請改用此版本 |

### 授權邊界說明 / Licensing & GPLv3 Compliance

- **Public GPLv3 Distribution (`--enable-gpl --enable-version3`, NO `--enable-nonfree`):**
  本倉庫之公開發行版嚴格排除不具 GPL 再分發授權的元件（不含 `libfdk-aac`、`libfdk-xhe-aac` 與 `libmpeghdec`），並於 `scripts/verify_build.py` 與 `scripts/Verify-WindowsBuild.ps1` 內建防洩漏驗證門檻（若 `config.mak`、`-buildconf` 或 `-encoders`/`-decoders` 出現上述編解碼器立即判定失敗）。
  若需個人私下自編 non-free 版本，建置腳本仍保留 `--license nonfree` 參數供本機開發測試使用（嚴禁公開散布）。
- **OpenSSL 3.x + GPLv3 Compatibility:** 沿用上游 `shinchiro/mpv-winbuild-cmake` 的 OpenSSL 3.x（Apache-2.0），符合 FFmpeg `--enable-gpl --enable-version3 --enable-openssl` 相容規範。
- **GPLv3 Section 6 Corresponding Source:** 每份壓縮包均隨附 [`LICENSE.txt`](./LICENSE)、`THIRD_PARTY_LICENSES.md` 與精確記錄 `mpv-winbuild-cmake` 及全數依賴 git commit SHA 的 `revisions.json`。

---

## mpv 精選 25 支着色器與使用說明 / Curated 25 GLSL Shaders for mpv

為確保公開發行版完全合規，`mpv` 壓縮包僅預載經逐一核對授權的 **25 支精選升頻 / 銳化 / 去振鈴着色器**（`--mode Official --skip-input-plus --export-licenses-dir`），並附 14 份上游原始授權檔與 `LICENSES/shaders/SHADER_LICENSES_MANIFEST.md`：

| Upstream Source | Shaders | Verified License |
|---|---|---|
| `bloc97/Anime4K` (`v4.0.1`) | 8 shaders (`Clamp_Highlights`, `Restore_CNN_{M,L}`, `Upscale_CNN_x2_{S,M,L}`, `AutoDownscalePre_x2/x4`) | `MIT` |
| `Artoriuz` (`CfL_Prediction{,_Lite}`, `JointBilateral`, `PixelClipper`, `ArtCNN_C4F{16,32}`) | 6 shaders | `MIT` |
| `agyild` Gists (`FSR`, `CAS-scaled`, `NVScaler`) | 3 shaders | `MIT` |
| `funnyplanter/CuNNy` (`CuNNy-4x16-DS`, `CuNNy-4x16-DS-Q`) | 2 shaders | `LGPL-3.0` |
| `igv/FSRCNN-TensorFlow` (`8-0-4-1`, `16-0-4-1`) | 2 shaders | `GPL-3.0` |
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

1. **步驟一：建置基礎工具鏈映像檔（每週自動更新或手動執行一次）**
   建立包含 LLVM/Clang 23、雙架構 MinGW-w64 sysroot（先 `x86-64-v3` 後 `x86-64`，確保共用的 `libclang_rt.builtins.a` 相容基準 x64）與 Rust + `cargo-c` 的 GHCR 容器映像：
   ```powershell
   gh workflow run toolchain.yml -R tsai82118/ffmpeg-mpv-clang23-build
   ```
   *(等待 `toolchain.yml` 成功將映像推播至 `ghcr.io/tsai82118/ffmpeg-mpv-clang23-build/toolchain:latest`。)*

2. **步驟二：執行每日雙架構 GPLv3 建置、原生 Windows 驗證與發佈**
   ```powershell
   gh workflow run daily-build.yml -R tsai82118/ffmpeg-mpv-clang23-build -f force_build=true -f archs=both
   ```
   之後排程會在每日 `02:00 UTC` 先執行 `check_updates.py --ci-check` 比對 `shinchiro/mpv-winbuild-cmake`、依賴 repo 與本倉庫 commit；僅當上游或建置配方有更新時才自動觸發完整建置、於 `windows-latest` 跑完 `Verify-WindowsBuild.ps1` 煙霧與合規檢查，並更新日期版與 `latest` Release（保留最新 14 份歷史日期發佈）。

---

## 預編譯 Clang 23 工具鏈散佈與雲端 VM 使用指南 / Prebuilt Toolchain Distribution & Cloud VM Usage

從零編譯整套 **LLVM/Clang 23 + 雙架構 MinGW-w64 sysroot + Rust** 需耗時約 **1 小時 20 分鐘** 並消耗大量記憶體／swap，極易在 **Google Colab 免費版（約 12.7 GB RAM）** 或一般免費雲端 VM 觸發 LLVM OOM。因此 `toolchain.yml` 會同步把編譯好的工具鏈打包為 `.tar.zst` 散佈於 GitHub Releases（標籤 `toolchain-latest` 與日期標籤 `toolchain-llvm23-YYYYMMDD`，皆設定為 non-latest 以免覆蓋 FFmpeg/mpv `latest` 標籤）。

> **主機執行前提（Host Requirement）：** 預編譯之 host 二進位檔建置於 **Ubuntu 24.04 LTS x86_64（`glibc >= 2.39`）**。可直接在 **Google Colab Free**、**GitHub Actions (`ubuntu-24.04`)**、**WSL2 Ubuntu 24.04** 等環境解壓即用；若宿主環境 `glibc < 2.39`（如 Ubuntu 22.04 或部分舊映像），請改用下方的 GHCR 容器映像。

### 散佈檔案清單（Release Tag: `toolchain-latest`）
- `toolchain-llvm23-host.tar.zst`：Host LLVM/Clang 23、`lld`、`llvm-ar` 與 MinGW 包裝腳本（解壓至 `clang_root_23/`）
- `toolchain-llvm23-sysroot-x86-64-v3.tar.zst`：`-march=x86-64-v3` MinGW-w64 + `libc++` + `compiler-rt` sysroot（解壓至 `sysroot-x86-64-v3/`）
- `toolchain-llvm23-sysroot-x86-64.tar.zst`：基準 `x86-64` MinGW-w64 + `libc++` + `compiler-rt` sysroot（解壓至 `sysroot-x86-64/`）
- `toolchain-llvm23-rustup.tar.zst`：預裝 `x86_64-pc-windows-gnu`、`x86_64-pc-windows-gnullvm` 與 `cargo-c` 之 Rust 工具鏈（解壓至 `rustup/`）
- `SHA256SUMS-toolchain.txt` & `toolchain-metadata.json`：完整性校驗雜湊與版本資訊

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

## 本機開發與測試 / Local Verification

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
- **Upstream Foundations:** [`shinchiro/mpv-winbuild-cmake`](https://github.com/shinchiro/mpv-winbuild-cmake), FFmpeg, mpv, LLVM/Clang, and the upstream GLSL shader authors

# FFmpeg + mpv Windows x64 Auto-Builder (LLVM/Clang 23 + ThinLTO + GUARD_CF, GPLv3)

每日自動於 GitHub Actions 建置基於 **LLVM/Clang 23 + ThinLTO + Control Flow Guard (`GUARD_CF`) + `mimalloc`** 的 Windows x64 **GPLv3** 可公開分發版本，補齊目前主流預編譯發行版（Gyan / BtbN 皆以 GCC 為主）之外的 Clang 23 雙架構（`x86-64` 與 `x86-64-v3`）選擇。

> Automated daily Windows x64 **GPLv3** builds of **FFmpeg** and **mpv** compiled with **LLVM/Clang 23 + ThinLTO + Control Flow Guard (`-mguard=cf` / `--guard-cf`) + `mimalloc`** for both `x86-64` and `x86-64-v3`.

---

## 發佈產物設計 / Release Artifacts

每次建置皆於 GitHub Releases（含日期標籤 `build-YYYYMMDD-HHMM` 與滾動更新 `latest`）產出兩組**各自獨立**的壓縮包，支援 `x86-64`（相容所有 x64 CPU）與 `x86-64-v3`（Haswell+ / Zen+，含 AVX2 / BMI2 / FMA 指令集優化）：

| Package | Contents | Architecture Matrix |
|---|---|---|
| `ffmpeg-gpl-win64-clang-<arch>-cfg-<stamp>.zip` | `ffmpeg.exe`, `ffprobe.exe`, `ffplay.exe`, `LICENSE.txt`, `THIRD_PARTY_LICENSES.md`, `revisions.json` | `x86-64-v3`, `x86-64` |
| `mpv-gpl-win64-clang-<arch>-cfg-<stamp>.zip` | `mpv.exe`, `mpv.com`, 25 curated GLSL shaders (`portable_config/shaders/`), `LICENSES/shaders/`, `Sync-MpvShaders.ps1`, 4 config/catalog files, clean `portable_config/mpv.conf`, `README-MPV-SHADERS.txt`, `LICENSE.txt`, `THIRD_PARTY_LICENSES.md`, `revisions.json` | `x86-64-v3`, `x86-64` |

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

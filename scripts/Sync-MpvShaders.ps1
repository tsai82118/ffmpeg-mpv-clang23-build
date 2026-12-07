<#
.SYNOPSIS
    Hybrid (C-Mode) mpv GLSL Shader 同步、本地 _RT 自動補丁、依賴檢查與 GPU 分級清單產生器（相容 PowerShell 5.1 & 7.x）。

.DESCRIPTION
    本工具不會在您的 mpv.conf 預設啟用任何著色器，也不會覆蓋既有的 mpv.conf / input.conf。
    若省略 -MpvDir，腳本會依序自動偵測：啟動工作目錄（含上層 2 層）-> 腳本所在目錄（含上層 2 層）
    -> 上述兩者之第一層子資料夾 -> Downloads\ffmpeg-mpv-nonfree-win64-clang-* -> .\mpv-shaders-out
    （判定條件：目錄內含 mpv.exe、mpv.com 或 portable_config\mpv.conf）。
    同步後會把所有 .glsl 放進 <MpvDir>\portable_config\shaders\，並自動產生可直接匯入或參考的：
      - portable_config\SHADERS_CATALOG.md       （即時掃描各檔 //!HOOK / //!PARAM / GPU 建議 / 依賴與授權）
      - portable_config\mpv-shaders-presets.conf （[shader-igpu] / [shader-liveaction] / [shader-anime] / [shader-highend]）
      - portable_config\input-shaders.conf       （Ctrl+0~Ctrl+4 快捷鍵切換 + input_plus.lua 調參快捷鍵）
      - portable_config\shaders-lock.json        （版本追蹤與 SHA-256 鎖定檔）

    【三種同步模式 (-Mode)】
    - Hybrid（預設，C 模式）：主力超分/色度/銳化/降採樣直連原作者官方 GitHub（Artoriuz / igv / agyild / bloc97 / funnyplanter），
      並於本地自動為 igv 的 SSimDownscaler / SSimSuperRes / adaptive-sharpen 注入 //!PARAM 產生 *_RT.glsl
      （同時保有原作者最新修復＋播放中即時調參！）；若需要 PlayKit 的工具家族（如 Deband / USM / Canvas），可加 -PlayKitFamilies。
    - Official：只同步精選原作者官方倉庫（+ 本地 _RT 補丁）。
    - PlayKit ：直接同步 hooke007/mpv_PlayKit 的 portable_config/shaders 指定家族（或 -PlayKitFamilies ALL 全收）。

    【全面上游雷達（每次執行預設與 -CheckOnly 皆會自動檢查）】
    - 除下載已啟用的精選 GLSL 外，每次執行都會自動用 git ls-remote（零 GitHub API 配額消耗）一次巡檢：
      1) hooke007/mpv_PlayKit 全 39 個家族對應的原作者官方倉庫 / Gist（ACNetGLSL、mpv-prescalers、AN3223/dotfiles、
         AviSynthAiUpscale、deus0ww/mpv-conf、mpv-AnimeJaNai、edge、moonlight-web、snapdragon-gsr、sesr 等）
      2) Discussion #596 全 4 個特化專案（Alt scale、HDR Toys、mpv360、Retro）
    - 最新版本與說明皆會記錄進 shaders-lock.json 與 SHADERS_CATALOG.md，看到感興趣的新版隨時用 -PlayKitFamilies 或 -Include596 拉取。

    【input_plus.lua 用法說明（預設自動安裝到 portable_config\scripts\input_plus.lua）】
    1. mpv 啟動時會自動載入 portable_config\scripts\ 下的 Lua 腳本（免額外設定；若不想裝可加 -SkipInputPlus）。
    2. 搭配本工具產出的 input-shaders.conf（將內容貼進 input.conf，或在 mpv.conf 寫 input-conf=~~/input-shaders.conf 測試）：
         Alt+g              -> [按住/放開] 暫時清空/恢復全部 GLSL，秒做前後畫質對比 (script-binding input_plus/glsl_hold)
         Ctrl+Alt+Up / Down -> 即時步進微調 adaptive-sharpen_RT 銳化強度 STR（每次 +/-0.1，範圍 0.0~2.0）
         Ctrl+Alt+Right/Left-> 即時步進微調 CAS-scaled 銳化強度 Sharpness（每次 +/-0.1，範圍 0.0~1.0）
         F2                 -> 開啟控制台預填 "change-list glsl-shader-opts append " 方便手動輸入任意 //!PARAM 數值
       也可在 input.conf 自訂任意參數：
         <KEY> script-message glsl-param set <無副檔名着色器名> <參數名> <數值>
         <KEY> repeatable script-message glsl-param add <無副檔名着色器名> <參數名> <步進> <預設> <最小> <最大>
    3. 播放中驗證 Shader 與參數是否真的在跑：
       在 mpv 視窗按大寫 I（Shift+i）再按數字鍵 2，即可看到目前啟用的每個 GLSL Pass 與 GPU 耗時！
       ※ 注意：//!PARAM 與 input_plus 的 glsl-param 皆需要 vo=gpu-next（你的建置已預設開啟）。

.EXAMPLE
    .\Sync-MpvShaders.ps1 -Help
    顯示繁體中文速查表、input_plus.lua 用法與常用 Windows PowerShell 指令（PowerShell 5.1 & 7.x 皆適用）。

.EXAMPLE
    .\Sync-MpvShaders.ps1
    將腳本放在 mpv 資料夾內（或切換工作目錄到 mpv 資料夾後）不帶參數直接執行，自動偵測並同步 Hybrid 主力 GLSL 與設定範本。

.EXAMPLE
    .\Sync-MpvShaders.ps1 -CheckOnly
    不帶 -MpvDir 直接執行唯讀檢查：自動偵測目前目錄或腳本所在目錄的 mpv，比對 shaders-lock.json 與上游最新版本。

.EXAMPLE
    .\Sync-MpvShaders.ps1 -MpvDir "C:\Users\User\Downloads\ffmpeg-mpv-nonfree-win64-clang-x86-64-v3-cfg-20261201-094652"
    明確指定目標 mpv 路徑，以預設 Hybrid 模式同步精選主力 GLSL（含本地 _RT 補丁）與 input_plus.lua，並產出預設與快捷鍵範本。

.EXAMPLE
    .\Sync-MpvShaders.ps1 -MpvDir "C:\Users\User\Downloads\ffmpeg-mpv-nonfree-win64-clang-x86-64-v3-cfg-20261201-094652" -CheckOnly
    唯讀檢查全部上游是否有新版可更新（對比 shaders-lock.json 與本機檔案 SHA-256），不寫入任何檔案。

.EXAMPLE
    .\Sync-MpvShaders.ps1 -MpvDir "C:\path\to\mpv" -PlayKitFamilies Deband,USM -Include596
    在 Hybrid 主力之上，額外補拉 PlayKit 的 Deband 與 USM 家族，以及 #596（Alt scale / HDR Toys / mpv360 / Retro）特化專案。

.EXAMPLE
    .\Sync-MpvShaders.ps1 -Mode PlayKit -PlayKitFamilies ALL -MpvDir "C:\path\to\mpv"
    完整鏡像同步 hooke007/mpv_PlayKit 倉庫內全部 39 個家族（約 441 支 .glsl）。
#>
#requires -Version 5.1
[CmdletBinding()]
param(
    [ValidateSet('Hybrid', 'Official', 'PlayKit', 'Help')]
    [string]$Mode = 'Hybrid',

    [string]$MpvDir = '',
    [string[]]$PlayKitFamilies = @(),

    [switch]$Include596,
    [switch]$SkipInputPlus,
    [switch]$CheckOnly,
    [switch]$NoLocalRtPatch,
    [string]$GitHubToken = '',
    [switch]$Help
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

function Show-UsageGuide {
    $guide = @'
========================================================================
mpv GLSL Shader 混合雙軌管理與本地 _RT 補丁工具 (PS 5.1 & PS 7.x 相容)
========================================================================

[1] 同步模式 (-Mode)
  - Hybrid (預設 C 模式):
      主力超分/色度/銳化/降採樣直連原作者官方倉庫（最新修正），並於本地自動為
      SSimDownscaler / SSimSuperRes / adaptive-sharpen 注入 //!PARAM 產生 *_RT.glsl；
      若想再補 PlayKit 的其他工具家族（例如 Deband, USM），加 -PlayKitFamilies 即可。
  - Official: 只抓原作者官方精選 + 本地 _RT 補丁。
  - PlayKit : 直接抓 hooke007/mpv_PlayKit/portable_config/shaders（可用 -PlayKitFamilies ALL 全抓）。
  - 全面上游雷達：無論同步或 -CheckOnly，皆會自動巡檢 PlayKit 全 39 家族原作者與 #596 全 4 專案最新 commit。

[2] input_plus.lua 與動態調參速查（預設自動下載至 portable_config\scripts\input_plus.lua）
  1. 本腳本不會改動你原本的 mpv.conf / input.conf（也不會預設開啟任何 GLSL）。
  2. 產出的 reference 檔在 <MpvDir>\portable_config\：
       * mpv-shaders-presets.conf -> 可於 mpv.conf 加 `include="~~/mpv-shaders-presets.conf"`
       * input-shaders.conf       -> 可將內容貼進 input.conf（或臨時測試 `input-conf="~~/input-shaders.conf"`）
  3. input-shaders.conf 內建快捷鍵：
       Ctrl+0              清空所有 GLSL Shader
       Ctrl+1              內顯輕量（CfL_Prediction_Lite + CAS-scaled）
       Ctrl+2              寫實超分 + 銳化（FSRCNNX 8-0-4-1 + CfL + SSimDownscaler_RT + adaptive-sharpen_RT）
       Ctrl+3              動畫超分（Anime4K Mode A 成套鏈）
       Ctrl+4              高階神經網路（ArtCNN_C4F32 + CfL + SSimDownscaler_RT）
       Alt+g               [按住/放開] input_plus 暫時關閉/恢復 Shader 對比原圖
       Ctrl+Alt+Up / Down  input_plus 即時增減 adaptive-sharpen_RT 的 STR（+/-0.1）
       Ctrl+Alt+Right/Left input_plus 即時增減 CAS-scaled 的 Sharpness（+/-0.1）
       F2                  控制台預填 "change-list glsl-shader-opts append "
  4. 驗證是否生效：在 mpv 畫面按 Shift+I 再按數字鍵 2，可即時看活躍 Pass 數與 GPU 耗時。
     （註：//!PARAM 即時調參僅限 vo=gpu-next，你的建置預設已啟用）

[3] 常用 Windows PowerShell 指令（5.1 與 7.x 相同）
  # A. 放在 mpv 目錄內或 cd 進 mpv 目錄後，不帶參數自動偵測並同步
  .\Sync-MpvShaders.ps1

  # B. 不帶 -MpvDir 自動偵測並唯讀檢查上游有無新版（不動本機檔案）
  .\Sync-MpvShaders.ps1 -CheckOnly

  # C. 明確指定 -MpvDir 同步主力 Hybrid GLSL + input_plus.lua + 清單與快捷鍵檔
  .\Sync-MpvShaders.ps1 -MpvDir "C:\Users\User\Downloads\ffmpeg-mpv-nonfree-win64-clang-x86-64-v3-cfg-20261201-094652"

  # D. Hybrid + 補拉 PlayKit Deband/USM + #596 特化腳本資訊/檔案
  .\Sync-MpvShaders.ps1 -MpvDir "C:\path\to\mpv" -PlayKitFamilies Deband,USM -Include596

  # E. 若 GitHub API 遇到 60 req/hr 未登入限流，先設定 Token（或傳 -GitHubToken）
  $env:GITHUB_TOKEN = "github_pat_..."
========================================================================
'@
    Write-Output $guide
}

if ($Help -or $Mode -eq 'Help') {
    Show-UsageGuide
    exit 0
}

# PowerShell 5.1 compatibility: ensure TLS 1.2+ is enabled
try {
    $proto = [Net.ServicePointManager]::SecurityProtocol
    $tls12 = [Net.SecurityProtocolType]::Tls12
    [Net.ServicePointManager]::SecurityProtocol = $proto -bor $tls12
} catch {}

if ([string]::IsNullOrWhiteSpace($GitHubToken) -and -not [string]::IsNullOrWhiteSpace($env:GITHUB_TOKEN)) {
    $GitHubToken = $env:GITHUB_TOKEN
}

$gitCmd = Get-Command git.exe -ErrorAction SilentlyContinue
$script:GitExe = if ($null -ne $gitCmd) { $gitCmd.Source } else { $null }
$script:IsPs5 = ($PSVersionTable.PSVersion.Major -lt 6)
$script:Utf8NoBom = New-Object System.Text.UTF8Encoding($false)
$script:GhHeaders = @{
    'User-Agent' = 'Sync-MpvShaders-PS/1.0'
    'Accept'     = 'application/vnd.github+json'
}
if (-not [string]::IsNullOrWhiteSpace($GitHubToken)) {
    $script:GhHeaders['Authorization'] = "Bearer $GitHubToken"
}

function Get-PropOrDefault {
    param(
        $Obj,
        [Parameter(Mandatory)][string]$Name,
        $Default = $null
    )
    if ($null -eq $Obj) { return $Default }
    if ($Obj -is [System.Collections.IDictionary]) {
        if ($Obj.Contains($Name)) { return $Obj[$Name] }
        return $Default
    }
    $prop = $Obj.PSObject.Properties[$Name]
    if ($null -ne $prop) { return $prop.Value }
    return $Default
}

function Move-FileAtomic {
    param(
        [Parameter(Mandatory)][string]$TempPath,
        [Parameter(Mandatory)][string]$TargetPath
    )
    if ([System.IO.File]::Exists($TargetPath)) {
        [System.IO.File]::Replace($TempPath, $TargetPath, [NullString]::Value)
    } else {
        [System.IO.File]::Move($TempPath, $TargetPath)
    }
}

function Write-ExactBytes {
    param(
        [Parameter(Mandatory)][string]$Path,
        [Parameter(Mandatory)][byte[]]$Bytes
    )
    $parent = [System.IO.Path]::GetDirectoryName($Path)
    if (-not [string]::IsNullOrWhiteSpace($parent)) {
        [System.IO.Directory]::CreateDirectory($parent) | Out-Null
    }
    $tmp = "$Path." + [guid]::NewGuid().ToString('N') + '.tmp'
    try {
        [System.IO.File]::WriteAllBytes($tmp, $Bytes)
        Move-FileAtomic -TempPath $tmp -TargetPath $Path
    } finally {
        if ([System.IO.File]::Exists($tmp)) {
            try { [System.IO.File]::Delete($tmp) } catch {}
        }
    }
}

function Write-Utf8NoBomLf {
    param(
        [Parameter(Mandatory)][string]$Path,
        [Parameter(Mandatory)][string]$Text
    )
    $lf = ($Text -replace "`r`n", "`n" -replace "`r", "`n")
    if (-not $lf.EndsWith("`n")) { $lf += "`n" }
    Write-ExactBytes -Path $Path -Bytes ($script:Utf8NoBom.GetBytes($lf))
}

function Get-BytesSha256 {
    param([Parameter(Mandatory)][byte[]]$Bytes)
    $sha = [System.Security.Cryptography.SHA256]::Create()
    try {
        $hash = $sha.ComputeHash($Bytes)
        return ([System.BitConverter]::ToString($hash) -replace '-', '').ToLowerInvariant()
    } finally {
        $sha.Dispose()
    }
}

function Get-FileSha256Safe {
    param([Parameter(Mandatory)][string]$Path)
    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) { return $null }
    return (Get-BytesSha256 -Bytes ([System.IO.File]::ReadAllBytes($Path)))
}

function Invoke-HttpBytes {
    param(
        [Parameter(Mandatory)][string]$Uri,
        [hashtable]$Headers = $null
    )
    if ($null -eq $Headers) {
        if ($Uri -like 'https://api.github.com/*') {
            $Headers = $script:GhHeaders
        } else {
            $Headers = @{ 'User-Agent' = 'Sync-MpvShaders-PS/1.0' }
        }
    }
    $tmp = [System.IO.Path]::GetTempFileName()
    try {
        for ($attempt = 1; $attempt -le 3; $attempt++) {
            try {
                $iwrParams = @{
                    Uri        = $Uri
                    Headers    = $Headers
                    OutFile    = $tmp
                    TimeoutSec = 45
                }
                if ($script:IsPs5) {
                    $iwrParams['UseBasicParsing'] = $true
                }
                Invoke-WebRequest @iwrParams | Out-Null
                return [System.IO.File]::ReadAllBytes($tmp)
            } catch {
                $resp = Get-PropOrDefault $_.Exception 'Response' $null
                $statusObj = Get-PropOrDefault $resp 'StatusCode' $null
                $isTransient = $true
                if ($null -ne $statusObj) {
                    $code = $statusObj -as [int]
                    if ($null -ne $code -and $code -gt 0 -and $code -ne 429 -and $code -lt 500) {
                        $isTransient = $false
                    }
                }
                if (-not $isTransient -or $attempt -ge 3) {
                    throw
                }
                Start-Sleep -Seconds $attempt
            }
        }
    } finally {
        Remove-Item -LiteralPath $tmp -Force -ErrorAction SilentlyContinue
    }
}

function Invoke-GhJson {
    param([Parameter(Mandatory)][string]$Uri)
    try {
        $irmParams = @{
            Uri        = $Uri
            Headers    = $script:GhHeaders
            TimeoutSec = 30
        }
        if ($script:IsPs5) {
            $irmParams['UseBasicParsing'] = $true
        }
        return Invoke-RestMethod @irmParams
    } catch {
        $msg = $_.Exception.Message
        if ($msg -match '403|rate limit') {
            throw "GitHub API rate limit reached while querying $Uri. Pass -GitHubToken or set `$env:GITHUB_TOKEN to raise limit from 60 to 5000 req/hr. Raw error: $msg"
        }
        throw
    }
}

function Apply-LocalRtPatch {
    <#
    .SYNOPSIS
        Fail-safe //!PARAM injector for upstream shaders (e.g. igv's gists) so they remain newer than PlayKit while gaining runtime tuning.
    #>
    param(
        [Parameter(Mandatory)][string]$PatchId,
        [Parameter(Mandatory)][string]$RawText
    )
    $norm = ($RawText -replace "`r`n", "`n" -replace "`r", "`n")
    $hookIdx = $norm.IndexOf("//!HOOK")
    if ($hookIdx -lt 0) {
        return [pscustomobject]@{ Applied = $false; Text = $norm; Reason = "Missing //!HOOK marker" }
    }

    switch ($PatchId) {
        'ssim-thr-0.0' {
            $rx = [regex]'(?m)^(#define\s+oversharp\s+)([0-9]+(?:\.[0-9]+)?)(.*)$'
            if (-not $rx.IsMatch($norm)) {
                return [pscustomobject]@{ Applied = $false; Text = $norm; Reason = "Missing '#define oversharp' pattern" }
            }
            $paramHdr = "//!PARAM THR`n//!TYPE float`n//!MINIMUM 0.0`n//!MAXIMUM 1.0`n0.0`n`n"
            $patched = $norm.Substring(0, $hookIdx) + $paramHdr + $norm.Substring($hookIdx)
            $patched = $rx.Replace($patched, '${1}THR$3', 1)
            return [pscustomobject]@{ Applied = $true; Text = $patched; Reason = 'OK (THR 0.0..1.0, default 0.0)' }
        }
        'ssim-thr-0.5' {
            $rx = [regex]'(?m)^(#define\s+oversharp\s+)([0-9]+(?:\.[0-9]+)?)(.*)$'
            if (-not $rx.IsMatch($norm)) {
                return [pscustomobject]@{ Applied = $false; Text = $norm; Reason = "Missing '#define oversharp' pattern" }
            }
            $paramHdr = "//!PARAM THR`n//!TYPE float`n//!MINIMUM 0.0`n//!MAXIMUM 1.0`n0.5`n`n"
            $patched = $norm.Substring(0, $hookIdx) + $paramHdr + $norm.Substring($hookIdx)
            $patched = $rx.Replace($patched, '${1}THR$3', 1)
            return [pscustomobject]@{ Applied = $true; Text = $patched; Reason = 'OK (THR 0.0..1.0, default 0.5)' }
        }
        'adaptive-sharpen-str' {
            $rx = [regex]'(?m)^(#define\s+curve_height\s+)([0-9]+(?:\.[0-9]+)?)(.*)$'
            if (-not $rx.IsMatch($norm)) {
                return [pscustomobject]@{ Applied = $false; Text = $norm; Reason = "Missing '#define curve_height' pattern" }
            }
            $paramHdr = "//!PARAM STR`n//!TYPE float`n//!MINIMUM 0.0`n//!MAXIMUM 2.0`n1.0`n`n//!WHEN STR`n"
            # Note: //!PARAM must sit before //!HOOK; //!WHEN STR stays inside each pass or after //!BIND if added per-pass.
            # Keep safe: only inject global //!PARAM STR and rewrite #define curve_height -> STR (STR=0 produces zero sharpen cleanly).
            $paramHdr = "//!PARAM STR`n//!TYPE float`n//!MINIMUM 0.0`n//!MAXIMUM 2.0`n1.0`n`n"
            $patched = $norm.Substring(0, $hookIdx) + $paramHdr + $norm.Substring($hookIdx)
            $patched = $rx.Replace($patched, '${1}STR$3', 1)
            return [pscustomobject]@{ Applied = $true; Text = $patched; Reason = 'OK (STR 0.0..2.0, default 1.0)' }
        }
        default {
            return [pscustomobject]@{ Applied = $false; Text = $norm; Reason = "Unknown PatchId: $PatchId" }
        }
    }
}

function Resolve-WinPath {
    param([Parameter(Mandatory)][string]$Path)
    $unresolved = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Path)
    $full = [System.IO.Path]::GetFullPath($unresolved)
    $root = [System.IO.Path]::GetPathRoot($full)
    if ($full.Length -gt $root.Length) {
        return $full.TrimEnd('\', '/')
    }
    return $full
}

function Resolve-SafeSubPath {
    param(
        [Parameter(Mandatory)][string]$BaseDir,
        [Parameter(Mandatory)][string]$RelativePath
    )
    if ([string]::IsNullOrWhiteSpace($RelativePath) -or $RelativePath.IndexOf([char]0) -ge 0) {
        throw "Invalid empty or NUL-containing relative path."
    }
    $norm = $RelativePath -replace '/', '\'
    if ($norm.StartsWith('\') -or $norm.Contains(':')) {
        throw "Blocked non-relative path: $RelativePath"
    }
    foreach ($seg in ($norm -split '\\')) {
        if ($seg -eq '..') {
            throw "Blocked parent directory traversal in path: $RelativePath"
        }
    }
    $baseFull = Resolve-WinPath -Path $BaseDir
    $basePrefix = $baseFull.TrimEnd('\', '/') + '\'
    $candidate = [System.IO.Path]::GetFullPath((Join-Path $baseFull $norm))
    if (-not $candidate.StartsWith($basePrefix, [System.StringComparison]::OrdinalIgnoreCase)) {
        throw "Blocked unsafe path outside '$baseFull': $RelativePath"
    }
    return $candidate
}

function Test-IsMpvRoot {
    param([string]$Dir)
    if ([string]::IsNullOrWhiteSpace($Dir)) { return $false }
    if (-not (Test-Path -LiteralPath $Dir -PathType Container)) { return $false }
    if (Test-Path -LiteralPath (Join-Path $Dir 'mpv.exe') -PathType Leaf) { return $true }
    if (Test-Path -LiteralPath (Join-Path $Dir 'mpv.com') -PathType Leaf) { return $true }
    if (Test-Path -LiteralPath (Join-Path $Dir 'portable_config\mpv.conf') -PathType Leaf) { return $true }
    return $false
}

function Resolve-MpvDir {
    param(
        [string]$Requested,
        [string]$ScriptRoot = $PSScriptRoot,
        [string]$LaunchDir = (Get-Location).Path
    )
    if (-not [string]::IsNullOrWhiteSpace($Requested)) {
        return Resolve-WinPath -Path $Requested
    }

    $seen = New-Object 'System.Collections.Generic.HashSet[string]' ([System.StringComparer]::OrdinalIgnoreCase)

    $probeRoots = @(
        @{ Path = $LaunchDir;  SelfReason = 'launch working directory'; AncestorReason = 'launch directory ancestor' },
        @{ Path = $ScriptRoot; SelfReason = 'script directory';         AncestorReason = 'script directory ancestor' }
    )
    foreach ($entry in $probeRoots) {
        if ([string]::IsNullOrWhiteSpace($entry.Path)) { continue }
        $cur = ''
        try {
            $full = [System.IO.Path]::GetFullPath($entry.Path)
            $rootPart = [System.IO.Path]::GetPathRoot($full)
            $cur = if ($full.Length -gt $rootPart.Length) { $full.TrimEnd('\', '/') } else { $full }
        } catch {
            continue
        }
        for ($depth = 0; $depth -le 2; $depth++) {
            if ([string]::IsNullOrWhiteSpace($cur)) { break }
            if ($seen.Add($cur) -and (Test-IsMpvRoot -Dir $cur)) {
                $reason = if ($depth -eq 0) { $entry.SelfReason } else { $entry.AncestorReason }
                Write-Host "[INFO] Auto-detected MpvDir ($reason): $cur" -ForegroundColor Cyan
                return $cur
            }
            $parentObj = [System.IO.Directory]::GetParent($cur)
            if ($null -eq $parentObj) { break }
            $cur = $parentObj.FullName
        }
    }

    $parentDirs = @(
        @{ Path = $LaunchDir;  Reason = 'launch directory subfolder' },
        @{ Path = $ScriptRoot; Reason = 'script directory subfolder' }
    )
    foreach ($entry in $parentDirs) {
        if ([string]::IsNullOrWhiteSpace($entry.Path)) { continue }
        $baseFull = ''
        try {
            $full = [System.IO.Path]::GetFullPath($entry.Path)
            $rootPart = [System.IO.Path]::GetPathRoot($full)
            $baseFull = if ($full.Length -gt $rootPart.Length) { $full.TrimEnd('\', '/') } else { $full }
        } catch {
            continue
        }
        if (-not (Test-Path -LiteralPath $baseFull -PathType Container)) { continue }
        $children = @(
            Get-ChildItem -LiteralPath $baseFull -Directory -ErrorAction SilentlyContinue |
                Sort-Object LastWriteTime -Descending
        )
        foreach ($child in $children) {
            $childFull = [System.IO.Path]::GetFullPath($child.FullName)
            if ($seen.Add($childFull) -and (Test-IsMpvRoot -Dir $childFull)) {
                Write-Host "[INFO] Auto-detected MpvDir ($($entry.Reason)): $childFull" -ForegroundColor Cyan
                return $childFull
            }
        }
    }

    $dl = if (-not [string]::IsNullOrWhiteSpace($env:USERPROFILE)) { Join-Path $env:USERPROFILE 'Downloads' } else { '' }
    if (-not [string]::IsNullOrWhiteSpace($dl) -and (Test-Path -LiteralPath $dl -PathType Container)) {
        $cands = @(
            Get-ChildItem -LiteralPath $dl -Directory -Filter 'ffmpeg-mpv-nonfree-win64-clang-*' -ErrorAction SilentlyContinue |
                Sort-Object LastWriteTime -Descending
        )
        foreach ($cand in $cands) {
            $candFull = [System.IO.Path]::GetFullPath($cand.FullName)
            if (Test-IsMpvRoot -Dir $candFull) {
                Write-Host "[INFO] Auto-detected MpvDir (Downloads): $candFull" -ForegroundColor Cyan
                return $candFull
            }
        }
    }

    $baseOut = if (-not [string]::IsNullOrWhiteSpace($ScriptRoot)) {
        $ScriptRoot
    } elseif (-not [string]::IsNullOrWhiteSpace($LaunchDir)) {
        $LaunchDir
    } else {
        (Get-Location).Path
    }
    $fallback = Join-Path $baseOut 'mpv-shaders-out'
    Write-Host "[INFO] Using fallback MpvDir: $fallback" -ForegroundColor Yellow
    return $fallback
}

# Build curated official manifest
function Get-OfficialManifest {
    return @(
        @{
            Id = 'CfL_Prediction'; Category = 'Chroma 色度升採樣'
            TargetRel = 'CfL/CfL_Prediction.glsl'; SourceKind = 'GitHubFile'
            Owner = 'Artoriuz'; Repo = 'glsl-chroma-from-luma-prediction'; Branch = 'main'; RepoPath = 'CfL_Prediction.glsl'
            RawUrl = 'https://raw.githubusercontent.com/Artoriuz/glsl-chroma-from-luma-prediction/main/CfL_Prediction.glsl'
            License = 'MIT'; GpuTier = '強內顯 / 中階獨顯'; Deps = '需要 vo=gpu-next 支援內建 //!PARAM；4:2:0 色度升採樣自動觸發'
            Desc = 'AV1 CfL 靈感閉式線性迴歸色度重建（官方最新版已含防過度外推保護）'
        },
        @{
            Id = 'CfL_Prediction_Lite'; Category = 'Chroma 色度升採樣'
            TargetRel = 'CfL/CfL_Prediction_Lite.glsl'; SourceKind = 'GitHubFile'
            Owner = 'Artoriuz'; Repo = 'glsl-chroma-from-luma-prediction'; Branch = 'main'; RepoPath = 'CfL_Prediction_Lite.glsl'
            RawUrl = 'https://raw.githubusercontent.com/Artoriuz/glsl-chroma-from-luma-prediction/main/CfL_Prediction_Lite.glsl'
            License = 'MIT'; GpuTier = '內顯 iGPU（極輕量）'; Deps = '無額外依賴；4:2:0 片源自動啟用'
            Desc = 'CfL_Prediction 輕量化極速版，適合內顯 / 4K 影片高幀率播放'
        },
        @{
            Id = 'JointBilateral'; Category = 'Chroma 色度升採樣'
            TargetRel = 'CfL/JointBilateral.glsl'; SourceKind = 'GitHubFile'
            Owner = 'Artoriuz'; Repo = 'glsl-joint-bilateral'; Branch = 'main'; RepoPath = 'JointBilateral.glsl'
            RawUrl = 'https://raw.githubusercontent.com/Artoriuz/glsl-joint-bilateral/main/JointBilateral.glsl'
            License = 'MIT'; GpuTier = '內顯 iGPU'; Deps = '內建 //!PARAM (chroma_offset_x/y, distance_coeff, intensity_coeff)'
            Desc = '以亮度引導色度的聯合雙邊濾波色度升採樣，減少彩邊溢色'
        },
        @{
            Id = 'KrigBilateral'; Category = 'Chroma 色度升採樣'
            TargetRel = 'CfL/KrigBilateral.glsl'; SourceKind = 'Gist'
            GistOwner = 'igv'; GistId = 'a015fc885d5c22e6891820ad89555637'; GistFile = 'KrigBilateral.glsl'
            License = 'LGPL-3.0-or-later'; GpuTier = '中階獨顯'; Deps = '計算量高於 CfL_Lite；4:2:0 片源自動啟用'
            Desc = '經典 Kriging + 雙邊權重色度升採樣（igv 原版）'
        },
        @{
            Id = 'FSRCNNX_x2_8-0-4-1'; Category = '超解析（寫實/通用 2x）'
            TargetRel = 'FSRCNNX/FSRCNNX_x2_8-0-4-1.glsl'; SourceKind = 'ReleaseAsset'
            Owner = 'igv'; Repo = 'FSRCNN-TensorFlow'; AssetName = 'FSRCNNX_x2_8-0-4-1.glsl'
            License = 'LGPL-3.0-or-later'; GpuTier = '內顯 iGPU / 入門獨顯'; Deps = 'LUMA 2x 放大（建議放縮倍率 > 1.2x 時使用）'
            Desc = '經典寫實/通用 2x CNN 亮度超解析（畫質自然、效能親民）'
        },
        @{
            Id = 'FSRCNNX_x2_16-0-4-1'; Category = '超解析（寫實/通用 2x）'
            TargetRel = 'FSRCNNX/FSRCNNX_x2_16-0-4-1.glsl'; SourceKind = 'ReleaseAsset'
            Owner = 'igv'; Repo = 'FSRCNN-TensorFlow'; AssetName = 'FSRCNNX_x2_16-0-4-1.glsl'
            License = 'LGPL-3.0-or-later'; GpuTier = '中高階獨顯'; Deps = 'LUMA 2x 放大（建議放縮倍率 > 1.2x 時使用）'
            Desc = '16 特徵通道進階版 FSRCNNX 2x（細節比 8-0-4-1 更銳利豐富）'
        },
        @{
            Id = 'FSR'; Category = '放大＋銳化（AMD/NV 通用）'
            TargetRel = 'AMD/FSR.glsl'; SourceKind = 'Gist'
            GistOwner = 'agyild'; GistId = '82219c545228d70c5604f865ce0b0ce5'; GistFile = 'FSR.glsl'
            License = 'MIT'; GpuTier = '內顯 iGPU'; Deps = '原生內建 11 個 //!PARAM（Sharpness, UpscaleMode 等），需 vo=gpu-next'
            Desc = 'AMD FidelityFX Super Resolution 1.0 (EASU 放大 + RCAS 銳化完整即時調參版)'
        },
        @{
            Id = 'CAS-scaled'; Category = '銳化'
            TargetRel = 'AMD/CAS-scaled.glsl'; SourceKind = 'Gist'
            GistOwner = 'agyild'; GistId = 'bbb4e58298b2f86aa24da3032a0d2ee6'; GistFile = 'CAS-scaled.glsl'
            License = 'MIT'; GpuTier = '內顯 iGPU（極輕量）'; Deps = '原生內建 //!PARAM Sharpness (0.0~1.0)，需 vo=gpu-next'
            Desc = 'AMD Contrast Adaptive Sharpening 對比自適應銳化（幾乎不增加噪點）'
        },
        @{
            Id = 'NVScaler'; Category = '放大＋銳化（AMD/NV 通用）'
            TargetRel = 'NV/NVScaler.glsl'; SourceKind = 'Gist'
            GistOwner = 'agyild'; GistId = '7e8951915b2bf24526a9343d951db214'; GistFile = 'NVScaler.glsl'
            License = 'MIT'; GpuTier = '內顯 iGPU'; Deps = '原生內建 //!PARAM Sharpness；跨廠牌 GPU 皆可跑'
            Desc = 'NVIDIA Image Scaling (NIS) 邊緣自適應放大＋銳化單 Pass 版'
        },
        @{
            Id = 'SSimSuperRes_RT'; Category = '原版 Scale 畫質強化'
            TargetRel = 'SSim/SSimSuperRes_RT.glsl'; SourceKind = 'Gist'
            GistOwner = 'igv'; GistId = '2364ffa6e81540f29cb7ab4c9bc05b6b'; GistFile = 'SSimSuperRes.glsl'
            LocalRtPatch = 'ssim-thr-0.5'
            License = 'LGPL-3.0-or-later'; GpuTier = '內顯 iGPU'; Deps = '專為補強 mpv 內建 --scale 設計；本地自動注入 //!PARAM THR (0.0~1.0)'
            Desc = 'SSIM 結構相似感知反振鈴超分後處理（放大時自動修正邊緣銳利度）'
        },
        @{
            Id = 'SSimDownscaler_RT'; Category = '降採樣（4K 播於 1080p）'
            TargetRel = 'SSim/SSimDownscaler_RT.glsl'; SourceKind = 'Gist'
            GistOwner = 'igv'; GistId = '36508af3ffc84410fe39761d6969be10'; GistFile = 'SSimDownscaler.glsl'
            LocalRtPatch = 'ssim-thr-0.0'
            License = 'LGPL-3.0-or-later'; GpuTier = '內顯 iGPU'; Deps = '★ 強烈建議於 mpv.conf 設 linear-downscaling=no；本地注入 //!PARAM THR'
            Desc = '4K 影片縮小播放必備的高保真降採樣（減少摩爾紋與細節糊化）'
        },
        @{
            Id = 'adaptive-sharpen_RT'; Category = '銳化'
            TargetRel = 'Adaptive_sharpen/adaptive-sharpen_RT.glsl'; SourceKind = 'Gist'
            GistOwner = 'igv'; GistId = '8a77e4eb8276753b54bb94c1c50c317e'; GistFile = 'adaptive-sharpen.glsl'
            LocalRtPatch = 'adaptive-sharpen-str'
            License = 'BSD-2-Clause'; GpuTier = '內顯 iGPU / 入門獨顯'; Deps = '本地自動注入 //!PARAM STR (0.0~2.0, 預設 1.0)，需 vo=gpu-next'
            Desc = '依畫面局部對比動態決定銳化強度的經典自適應銳化'
        },
        @{
            Id = 'PixelClipper'; Category = '抗振鈴'
            TargetRel = 'ETC/PixelClipper.glsl'; SourceKind = 'GitHubFile'
            Owner = 'Artoriuz'; Repo = 'glsl-pixel-clipper'; Branch = 'main'; RepoPath = 'PixelClipper.glsl'
            RawUrl = 'https://raw.githubusercontent.com/Artoriuz/glsl-pixel-clipper/main/PixelClipper.glsl'
            License = 'MIT'; GpuTier = '內顯 iGPU'; Deps = '搭配銳利型縮放器 (如 Lanczos / EWA Lanczos Sharp) 抑制過沖振鈴'
            Desc = '輕量化邊緣過沖與色度振鈴裁切修正'
        },
        @{
            Id = 'ArtCNN_C4F16'; Category = '現代神經網路（推薦主力）'
            TargetRel = 'ArtCNN/ArtCNN_C4F16.glsl'; SourceKind = 'GitHubFile'
            Owner = 'Artoriuz'; Repo = 'ArtCNN'; Branch = 'main'; RepoPath = 'GLSL/ArtCNN_C4F16.glsl'
            RawUrl = 'https://raw.githubusercontent.com/Artoriuz/ArtCNN/main/GLSL/ArtCNN_C4F16.glsl'
            License = 'MIT'; GpuTier = '強內顯 / 中階獨顯'; Deps = '需 vo=gpu-next；Compute Shader 架構 (2x LUMA)'
            Desc = 'ArtCNN 輕量即時版（動畫優先，亦支援實景；畫質與效能平衡極佳）'
        },
        @{
            Id = 'ArtCNN_C4F32'; Category = '現代神經網路（高階）'
            TargetRel = 'ArtCNN/ArtCNN_C4F32.glsl'; SourceKind = 'GitHubFile'
            Owner = 'Artoriuz'; Repo = 'ArtCNN'; Branch = 'main'; RepoPath = 'GLSL/ArtCNN_C4F32.glsl'
            RawUrl = 'https://raw.githubusercontent.com/Artoriuz/ArtCNN/main/GLSL/ArtCNN_C4F32.glsl'
            License = 'MIT'; GpuTier = '中高階獨顯（如 RTX / RX）'; Deps = '需 vo=gpu-next；Compute Shader 架構 (2x LUMA)'
            Desc = 'ArtCNN 32 通道高畫質版（線條與紋理極為乾淨，極低偽影）'
        },
        @{
            Id = 'CuNNy-4x16-DS'; Category = '現代神經網路（2D 動畫）'
            TargetRel = 'CuNNy/CuNNy-4x16-DS.glsl'; SourceKind = 'GitHubFile'
            Owner = 'funnyplanter'; Repo = 'CuNNy'; Branch = 'master'; RepoPath = 'mpv/ds/CuNNy-4x16-DS.glsl'
            RawUrl = 'https://raw.githubusercontent.com/funnyplanter/CuNNy/master/mpv/ds/CuNNy-4x16-DS.glsl'
            License = 'LGPL-3.0-or-later'; GpuTier = '中階獨顯'; Deps = '需 vo=gpu-next；2x LUMA 帶降噪與銳化傾向'
            Desc = 'CuNNy 4層16通道去噪銳化動畫超分（D3D11 與 Vulkan 皆可用）'
        },
        @{
            Id = 'CuNNy-4x16-DS-Q'; Category = '現代神經網路（2D 動畫 DP4A）'
            TargetRel = 'CuNNy/CuNNy-4x16-DS-Q.glsl'; SourceKind = 'GitHubFile'
            Owner = 'funnyplanter'; Repo = 'CuNNy'; Branch = 'master'; RepoPath = 'mpv/ds/dp4a/CuNNy-4x16-DS-Q.glsl'
            RawUrl = 'https://raw.githubusercontent.com/funnyplanter/CuNNy/master/mpv/ds/dp4a/CuNNy-4x16-DS-Q.glsl'
            License = 'LGPL-3.0-or-later'; GpuTier = '中階獨顯（需 DP4A 硬體）'; Deps = '★ 必須搭配 vo=gpu-next 與 gpu-api=vulkan'
            Desc = 'CuNNy INT8 DP4A 加速版（支援 Vulkan DP4A 的顯卡速度大幅更快）'
        }
    )
}

function Get-Anime4KFiles {
    return @(
        'Anime4K_Clamp_Highlights.glsl',
        'Anime4K_Restore_CNN_M.glsl',
        'Anime4K_Restore_CNN_L.glsl',
        'Anime4K_Upscale_CNN_x2_S.glsl',
        'Anime4K_Upscale_CNN_x2_M.glsl',
        'Anime4K_Upscale_CNN_x2_L.glsl',
        'Anime4K_AutoDownscalePre_x2.glsl',
        'Anime4K_AutoDownscalePre_x4.glsl'
    )
}

function Get-596Specs {
    return @(
        @{
            Name = 'Alt-scale (garamond13/alt-scale)'; Owner = 'garamond13'; Repo = 'alt-scale'; Branch = 'main'
            SubDir = '596_alt-scale'; Deps = '純 .glsl，無額外 Lua 腳本依賴'
            Desc = 'mpv 內建縮放演算法的 GLSL 重新實作'
        },
        @{
            Name = 'HDR Toys (natural-harmonia-gropius/hdr-toys)'; Owner = 'natural-harmonia-gropius'; Repo = 'hdr-toys'; Branch = 'master'
            SubDir = '596_hdr-toys'; Deps = '★ 需要第三方 Lua 腳本（已附於倉庫內），且會接管 HDR->SDR 色調映射'
            Desc = '特化型進階 HDR 轉 SDR 色調映射與視覺調優管線'
        },
        @{
            Name = 'mpv360 (kasper93/mpv360)'; Owner = 'kasper93'; Repo = 'mpv360'; Branch = 'master'
            SubDir = '596_mpv360'; Deps = '★ 需要專屬 Lua 腳本（mpv360.lua）連動滑鼠/鍵盤轉向'
            Desc = '互動式 360 度全景影片觀看專項著色器與腳本'
        },
        @{
            Name = 'Retro (hhirtz/mpv-retro-shaders)'; Owner = 'hhirtz'; Repo = 'mpv-retro-shaders'; Branch = 'master'
            SubDir = '596_retro'; Deps = '純 .glsl（由 libretro/glsl-shaders 移植，低解析復古遊戲特化）'
            Desc = 'CRT 掃描線 / 掌機像素點陣風格復古著色器集合'
        }
    )
}

function Get-AllUpstreamRadar {
    return @(
        # Discussion #596 (4 specialized projects)
        @{ Id = 'alt-scale'; Group = '#596 特化'; Url = 'https://github.com/garamond13/alt-scale'; GitUrl = 'https://github.com/garamond13/alt-scale.git'; Families = '#596: Alt scale'; Gpu = '內顯 iGPU'; Notes = '純 .glsl，mpv 內建縮放重寫（可 -Include596 下載）' },
        @{ Id = 'hdr-toys'; Group = '#596 特化'; Url = 'https://github.com/natural-harmonia-gropius/hdr-toys'; GitUrl = 'https://github.com/natural-harmonia-gropius/hdr-toys.git'; Families = '#596: HDR Toys'; Gpu = '中階獨顯'; Notes = '進階 HDR→SDR（★ 需搭配倉庫內 Lua 腳本；可 -Include596 下載）' },
        @{ Id = 'mpv360'; Group = '#596 特化'; Url = 'https://github.com/kasper93/mpv360'; GitUrl = 'https://github.com/kasper93/mpv360.git'; Families = '#596: mpv360'; Gpu = '內顯 iGPU'; Notes = '360° 全景互動觀看（★ 需搭配 mpv360.lua；可 -Include596 下載）' },
        @{ Id = 'mpv-retro-shaders'; Group = '#596 特化'; Url = 'https://github.com/hhirtz/mpv-retro-shaders'; GitUrl = 'https://github.com/hhirtz/mpv-retro-shaders.git'; Families = '#596: Retro'; Gpu = '內顯~中階 GPU'; Notes = 'Libretro CRT/掌機復古濾鏡移植（純 .glsl；可 -Include596 下載）' },

        # PlayKit 39-family original author repos & gists
        @{ Id = 'ACNetGLSL'; Group = 'PlayKit 原作者'; Url = 'https://github.com/TianZerL/ACNetGLSL'; GitUrl = 'https://github.com/TianZerL/ACNetGLSL.git'; Families = 'ACNet (CNN/ARNet)'; Gpu = '強內顯~高階獨顯'; Notes = '2D 動畫超分降噪（B4~B64 多檔位）' },
        @{ Id = 'mpv-prescalers'; Group = 'PlayKit 原作者'; Url = 'https://github.com/bjin/mpv-prescalers'; GitUrl = 'https://github.com/bjin/mpv-prescalers.git'; Families = 'RAISR/RAVU, EDI (nnedi3), Pixel-art (superxbr)'; Gpu = '中階~高階獨顯'; Notes = '經典 RAVU / nnedi3 / superxbr 官方倉庫' },
        @{ Id = 'AN3223-dotfiles'; Group = 'PlayKit 原作者'; Url = 'https://github.com/AN3223/dotfiles'; GitUrl = 'https://github.com/AN3223/dotfiles.git'; Families = 'nlmeans, guided (Fast_Guided), Deband'; Gpu = '中階~高階獨顯'; Notes = 'AN3223 高品質 NLM 降噪與導向濾波原版' },
        @{ Id = 'Tsubajashi-mpv'; Group = 'PlayKit 原作者'; Url = 'https://github.com/Tsubajashi/mpv-settings'; GitUrl = 'https://github.com/Tsubajashi/mpv-settings.git'; Families = 'ETC (TsubaUP / FineSharp)'; Gpu = '強內顯 / 中階獨顯'; Notes = 'TsubaUP 與 FineSharp 等著色器原版' },
        @{ Id = 'deus0ww-mpv-conf'; Group = 'PlayKit 原作者'; Url = 'https://github.com/deus0ww/mpv-conf'; GitUrl = 'https://github.com/deus0ww/mpv-conf.git'; Families = 'CfL (bilateral), AMD (CAS 變體)'; Gpu = '內顯 iGPU'; Notes = 'deus0ww 雙邊/對比銳化上游倉庫' },
        @{ Id = 'AviSynthAiUpscale'; Group = 'PlayKit 原作者'; Url = 'https://github.com/Alexkral/AviSynthAiUpscale'; GitUrl = 'https://github.com/Alexkral/AviSynthAiUpscale.git'; Families = 'AiUpscale (2x/3x/4x LineArt & Photo)'; Gpu = '中階~高階獨顯'; Notes = '基於 FSRCNNX 的多倍率 2x/3x/4x 超分權重來源' },
        @{ Id = 'Unsharp-Gaussian'; Group = 'PlayKit 原作者'; Url = 'https://github.com/garamond13/Unsharp-mask-and-Gaussian-blur'; GitUrl = 'https://github.com/garamond13/Unsharp-mask-and-Gaussian-blur.git'; Families = 'USM, ETC (gaussian blur)'; Gpu = '內顯 iGPU'; Notes = 'GEGL Unsharp Mask / 高斯模糊 GLSL 原版' },
        @{ Id = 'HelpSeeker-FSRCNN'; Group = 'PlayKit 原作者'; Url = 'https://github.com/HelpSeeker/FSRCNN-TensorFlow'; GitUrl = 'https://github.com/HelpSeeker/FSRCNN-TensorFlow.git'; Families = 'FSRCNNX (LineArt / distort 變體)'; Gpu = '強內顯~高階獨顯'; Notes = '2D 動畫線條強化版 FSRCNNX 上游' },
        @{ Id = 'bacondither-AdaptiveSharpen'; Group = 'PlayKit 原作者'; Url = 'https://github.com/bacondither/Adaptive-sharpen'; GitUrl = 'https://github.com/bacondither/Adaptive-sharpen.git'; Families = 'Adaptive_sharpen'; Gpu = '內顯 iGPU'; Notes = 'Adaptive-sharpen 演算法原作者倉庫' },
        @{ Id = 'mpv-AnimeJaNai'; Group = 'PlayKit 原作者'; Url = 'https://github.com/the-database/mpv-AnimeJaNai'; GitUrl = 'https://github.com/the-database/mpv-AnimeJaNai.git'; Families = 'SPAN, ESRGAN (AnimeJaNai)'; Gpu = '中高階~旗艦獨顯'; Notes = '重型 AI 超分著色器（Compute/Pixel 混合，初回預編譯較久）' },
        @{ Id = 'jersobh-edge'; Group = 'PlayKit 原作者'; Url = 'https://github.com/jersobh/edge'; GitUrl = 'https://github.com/jersobh/edge.git'; Families = 'Edge (Edge_RT / Edge_NC_RT)'; Gpu = '內顯 iGPU'; Notes = 'EdgeScale 邊緣銳化與放大演算法上游' },
        @{ Id = 'moonlight-web-MWSR'; Group = 'PlayKit 原作者'; Url = 'https://github.com/linckosz/moonlight-web'; GitUrl = 'https://github.com/linckosz/moonlight-web.git'; Families = 'MWSR (up/down)'; Gpu = '內顯 iGPU'; Notes = 'MoonlightWeb 超高速縮放演算法上游' },
        @{ Id = 'snapdragon-gsr'; Group = 'PlayKit 原作者'; Url = 'https://github.com/SnapdragonStudios/snapdragon-gsr'; GitUrl = 'https://github.com/SnapdragonStudios/snapdragon-gsr.git'; Families = 'QCOM (SGSR)'; Gpu = '內顯 iGPU'; Notes = '高通 Snapdragon Game Super Resolution 官方算法源' },
        @{ Id = 'arm-sesr'; Group = 'PlayKit 原作者'; Url = 'https://github.com/ARM-software/sesr'; GitUrl = 'https://github.com/ARM-software/sesr.git'; Families = 'SESR (ARM_SESR_M5)'; Gpu = '中高階獨顯'; Notes = 'ARM Super-Efficient Super Resolution 官方算法源' },
        @{ Id = 'gist-agyild-SGSR'; Group = 'PlayKit 原作者 Gist'; Url = 'https://gist.github.com/agyild/7715b6b1f38427839d58f80884902cab'; GitUrl = 'https://gist.github.com/7715b6b1f38427839d58f80884902cab.git'; Families = 'QCOM (SGSR.glsl)'; Gpu = '內顯 iGPU'; Notes = 'agyild 移植的高通 SGSR mpv 原生參數版' },
        @{ Id = 'gist-kevinlekiller'; Group = 'PlayKit 原作者 Gist'; Url = 'https://gist.github.com/kevinlekiller/2ff6d0222fe6dcd81d63fd11e73ff9d1'; GitUrl = 'https://gist.github.com/2ff6d0222fe6dcd81d63fd11e73ff9d1.git'; Families = 'ETC / 社群濾鏡'; Gpu = '內顯 iGPU'; Notes = 'kevinlekiller mpv shader 實作 Gist' },
        @{ Id = 'gist-voltmtr-lumasharpen'; Group = 'PlayKit 原作者 Gist'; Url = 'https://gist.github.com/voltmtr/8b4404b4e23129b226b9e64863d3e28b'; GitUrl = 'https://gist.github.com/8b4404b4e23129b226b9e64863d3e28b.git'; Families = 'USM (LumaSharpen)'; Gpu = '內顯 iGPU'; Notes = 'SweetFX LumaSharpen 的 mpv GLSL 移植版 Gist' },
        @{ Id = 'hooke007-mpv_PlayKit'; Group = 'PlayKit 整合主倉庫'; Url = 'https://github.com/hooke007/mpv_PlayKit'; GitUrl = 'https://github.com/hooke007/mpv_PlayKit.git'; Families = 'Canvas, color, eq, mirror, plane, dehaasn, deint, LUT, AA, Deband, WarpSharp + input_plus.lua'; Gpu = '內顯~獨顯'; Notes = 'hooke007 自製/整合轉換的 39 家族大倉與 RT 腳本上游' }
    )
}

# Cache GitHub repo latest commit / release metadata during a single run
$script:RepoBranchShaCache = @{}
$script:ReleaseCache = @{}
$script:GistCache = @{}

function Get-GitRemoteRefSha {
    param(
        [Parameter(Mandatory)][string]$GitUrl,
        [string]$Ref = 'HEAD'
    )
    $cacheKey = "$GitUrl|$Ref"
    if ($script:RepoBranchShaCache.ContainsKey($cacheKey)) {
        return $script:RepoBranchShaCache[$cacheKey]
    }
    if ($null -ne $script:GitExe) {
        $oldPrompt = $env:GIT_TERMINAL_PROMPT
        $env:GIT_TERMINAL_PROMPT = '0'
        try {
            $lines = $null
            if ($Ref -eq 'HEAD' -or [string]::IsNullOrWhiteSpace($Ref)) {
                $lines = & $script:GitExe ls-remote $GitUrl HEAD 2>$null
            } else {
                $lines = & $script:GitExe ls-remote $GitUrl "refs/heads/$Ref" 2>$null
                if ($LASTEXITCODE -ne 0 -or -not $lines) {
                    $lines = & $script:GitExe ls-remote $GitUrl HEAD 2>$null
                }
            }
            if ($LASTEXITCODE -eq 0 -and $lines) {
                $first = @($lines) | Where-Object { $_ -match '^[0-9a-fA-F]{12,40}\s+' } | Select-Object -First 1
                if ($first) {
                    $sha = ($first -split '\s+')[0]
                    $shortSha = $sha.Substring(0, [Math]::Min(12, $sha.Length)).ToLowerInvariant()
                    $script:RepoBranchShaCache[$cacheKey] = $shortSha
                    return $shortSha
                }
            }
        } catch {
            # fall through to REST API if needed
        } finally {
            $env:GIT_TERMINAL_PROMPT = $oldPrompt
        }
    }
    return $null
}

function Get-GitHubBranchSha {
    param([string]$Owner, [string]$Repo, [string]$Branch = 'HEAD')
    $gitUrl = "https://github.com/$Owner/$Repo.git"
    $fastSha = Get-GitRemoteRefSha -GitUrl $gitUrl -Ref $Branch
    if ($fastSha) { return $fastSha }

    $key = "$Owner/$Repo@$Branch"
    if (-not $script:RepoBranchShaCache.ContainsKey($key)) {
        $info = Invoke-GhJson -Uri "https://api.github.com/repos/$Owner/$Repo/commits/$Branch"
        $sha = (Get-PropOrDefault $info 'sha' '')
        if ([string]::IsNullOrWhiteSpace($sha)) { $sha = 'unknown' }
        $script:RepoBranchShaCache[$key] = $sha.Substring(0, [Math]::Min(12, $sha.Length))
    }
    return $script:RepoBranchShaCache[$key]
}

function Get-GitHubLatestRelease {
    param([string]$Owner, [string]$Repo)
    $key = "$Owner/$Repo"
    if (-not $script:ReleaseCache.ContainsKey($key)) {
        $script:ReleaseCache[$key] = Invoke-GhJson -Uri "https://api.github.com/repos/$Owner/$Repo/releases/latest"
    }
    return $script:ReleaseCache[$key]
}

function Get-GistLatest {
    param([string]$GistId)
    if (-not $script:GistCache.ContainsKey($GistId)) {
        $script:GistCache[$GistId] = Invoke-GhJson -Uri "https://api.github.com/gists/$GistId"
    }
    return $script:GistCache[$GistId]
}

$resolvedMpvDir = Resolve-MpvDir -Requested $MpvDir
$portableDir = Join-Path $resolvedMpvDir 'portable_config'
$shadersDir = Join-Path $portableDir 'shaders'
$scriptsDir = Join-Path $portableDir 'scripts'
$lockPath = Join-Path $portableDir 'shaders-lock.json'

# Load existing lockfile if present
$prevLock = @{}
if (Test-Path -LiteralPath $lockPath -PathType Leaf) {
    try {
        $lockObj = ([System.IO.File]::ReadAllText($lockPath, $script:Utf8NoBom)) | ConvertFrom-Json
        $itemsObj = Get-PropOrDefault $lockObj 'items' $null
        if ($null -ne $itemsObj) {
            foreach ($p in $itemsObj.PSObject.Properties) {
                $prevLock[$p.Name] = $p.Value
            }
        }
    } catch {
        Write-Host "[WARN] Existing shaders-lock.json could not be parsed cleanly; treating as fresh state." -ForegroundColor Yellow
    }
}

$newLockItems = [ordered]@{}
$catalogRows = New-Object System.Collections.Generic.List[hashtable]
$cntUpToDate = 0
$cntUpdated = 0
$cntNew = 0
$cntFailed = 0
$cntRtPatched = 0
$cntRtWarn = 0

function Record-ItemStatus {
    param(
        [string]$LockKey,
        [string]$TargetPath,
        [string]$UpstreamRev,
        [byte[]]$PayloadBytes,
        [hashtable]$Meta
    )
    $localSha = Get-FileSha256Safe -Path $TargetPath
    $prevEntry = if ($prevLock.ContainsKey($LockKey)) { $prevLock[$LockKey] } else { $null }
    $prevRev = Get-PropOrDefault $prevEntry 'upstream_rev' ''
    $prevFileSha = Get-PropOrDefault $prevEntry 'sha256' ''

    if ($null -ne $PayloadBytes) {
        $newSha = Get-BytesSha256 -Bytes $PayloadBytes
        if ($null -eq $localSha) {
            $status = 'NEW'
            $script:cntNew++
        } elseif ($localSha -eq $newSha -and $prevRev -eq $UpstreamRev) {
            $status = 'UP-TO-DATE'
            $script:cntUpToDate++
        } else {
            $status = 'UPDATED'
            $script:cntUpdated++
        }
        if (-not $CheckOnly) {
            Write-ExactBytes -Path $TargetPath -Bytes $PayloadBytes
        }
        $finalSha = if ($CheckOnly -and $null -ne $localSha) { $localSha } else { $newSha }
    } else {
        # CheckOnly metadata-only compare (e.g. ZIP release tag)
        if ($null -eq $localSha) {
            $status = 'NEW'
            $script:cntNew++
        } elseif ($prevRev -eq $UpstreamRev -and $prevFileSha -eq $localSha) {
            $status = 'UP-TO-DATE'
            $script:cntUpToDate++
        } else {
            $status = 'UPDATE-AVAILABLE'
            $script:cntUpdated++
        }
        $finalSha = $localSha
    }

    $entry = [ordered]@{
        target       = $LockKey
        upstream_rev = $UpstreamRev
        sha256       = $finalSha
        source       = (Get-PropOrDefault $Meta 'SourceLabel' '')
        license      = (Get-PropOrDefault $Meta 'License' '')
        rt_patched   = (Get-PropOrDefault $Meta 'RtPatched' $false)
    }
    $newLockItems[$LockKey] = $entry
    return $status
}

Write-Host "=== Sync-MpvShaders (Mode=$Mode, CheckOnly=$CheckOnly, Target=$portableDir) ===" -ForegroundColor Cyan

# Check PlayKit repo HEAD once if Hybrid/PlayKit or input_plus.lua is involved
$playKitHeadSha = $null
if ($Mode -in @('Hybrid', 'PlayKit') -or (-not $SkipInputPlus)) {
    try {
        $playKitHeadSha = Get-GitHubBranchSha -Owner 'hooke007' -Repo 'mpv_PlayKit' -Branch 'main'
        Write-Host "  [UPSTREAM] hooke007/mpv_PlayKit (main): $playKitHeadSha" -ForegroundColor DarkGray
    } catch {
        Write-Host "  [WARN] Could not query hooke007/mpv_PlayKit HEAD: $($_.Exception.Message)" -ForegroundColor Yellow
    }
}

# 1. Official & Hybrid curated upstream manifest
if ($Mode -in @('Hybrid', 'Official')) {
    Write-Host "`n--- 1. 原作者官方精選 GLSL（含本地 _RT 自動補丁）---" -ForegroundColor Cyan
    $manifest = Get-OfficialManifest
    foreach ($item in $manifest) {
        $rel = $item.TargetRel
        $fullPath = Join-Path $shadersDir ($rel -replace '/', '\')
        try {
            $rev = ''
            $rawUrl = ''
            $rawBytes = $null
            if ($item.SourceKind -eq 'GitHubFile') {
                $rev = Get-GitHubBranchSha -Owner $item.Owner -Repo $item.Repo -Branch $item.Branch
                $rawUrl = $item.RawUrl
                $rawBytes = Invoke-HttpBytes -Uri $rawUrl
            } elseif ($item.SourceKind -eq 'ReleaseAsset') {
                $relObj = Get-GitHubLatestRelease -Owner $item.Owner -Repo $item.Repo
                $rev = (Get-PropOrDefault $relObj 'tag_name' 'release')
                $asset = @($relObj.assets) | Where-Object { $_.name -eq $item.AssetName } | Select-Object -First 1
                if ($null -eq $asset) { throw "Asset $($item.AssetName) not found in $($item.Owner)/$($item.Repo) latest release" }
                $rawUrl = $asset.browser_download_url
                $rawBytes = Invoke-HttpBytes -Uri $rawUrl
            } elseif ($item.SourceKind -eq 'Gist') {
                $gistGitUrl = "https://gist.github.com/$($item.GistId).git"
                $fastRev = Get-GitRemoteRefSha -GitUrl $gistGitUrl -Ref 'HEAD'
                if ($fastRev -and $item.ContainsKey('GistOwner') -and -not [string]::IsNullOrWhiteSpace($item.GistOwner)) {
                    $rev = $fastRev
                    $rawUrl = "https://gist.githubusercontent.com/$($item.GistOwner)/$($item.GistId)/raw/$($item.GistFile)"
                    $rawBytes = Invoke-HttpBytes -Uri $rawUrl
                } else {
                    $gist = Get-GistLatest -GistId $item.GistId
                    $hist = @($gist.history) | Select-Object -First 1
                    $v = (Get-PropOrDefault $hist 'version' 'gist')
                    $rev = $v.Substring(0, [Math]::Min(12, $v.Length))
                    $gf = $gist.files.PSObject.Properties[$item.GistFile]
                    if ($null -eq $gf) { throw "Gist file $($item.GistFile) not found in $($item.GistId)" }
                    $rawUrl = $gf.Value.raw_url
                    $rawBytes = Invoke-HttpBytes -Uri $rawUrl
                }
            }

            $rtPatched = $false
            $rtNote = ''
            if (-not $NoLocalRtPatch -and $item.ContainsKey('LocalRtPatch') -and -not [string]::IsNullOrWhiteSpace($item.LocalRtPatch)) {
                $rawTxt = [System.Text.Encoding]::UTF8.GetString($rawBytes)
                $res = Apply-LocalRtPatch -PatchId $item.LocalRtPatch -RawText $rawTxt
                if ($res.Applied) {
                    $rtPatched = $true
                    $cntRtPatched++
                    $rtNote = ' [local-RT]'
                    $lf = ($res.Text -replace "`r`n", "`n" -replace "`r", "`n")
                    if (-not $lf.EndsWith("`n")) { $lf += "`n" }
                    $rawBytes = $script:Utf8NoBom.GetBytes($lf)
                } else {
                    $cntRtWarn++
                    $rtNote = " [WARN: RT patch skipped: $($res.Reason)]"
                    Write-Host "  [WARN] $($item.Id): $($res.Reason); keeping clean unpatched upstream shader." -ForegroundColor Yellow
                }
            } else {
                # Normalize line endings on text shaders to pure LF without BOM for consistent SHA-256
                $rawTxt = ([System.Text.Encoding]::UTF8.GetString($rawBytes)).TrimStart([char]0xFEFF) -replace "`r`n", "`n" -replace "`r", "`n"
                if (-not $rawTxt.EndsWith("`n")) { $rawTxt += "`n" }
                $rawBytes = $script:Utf8NoBom.GetBytes($rawTxt)
            }

            $status = Record-ItemStatus -LockKey $rel -TargetPath $fullPath -UpstreamRev $rev -PayloadBytes $rawBytes -Meta @{
                SourceLabel = $rawUrl
                License     = $item.License
                RtPatched   = $rtPatched
            }
            $color = if ($status -eq 'UP-TO-DATE') { 'DarkGreen' } elseif ($status -eq 'NEW') { 'Green' } else { 'Yellow' }
            Write-Host ("  [{0,-10}] {1,-38} rev={2}{3}" -f $status, $rel, $rev, $rtNote) -ForegroundColor $color

            $catalogRows.Add(@{
                RelPath  = $rel
                Category = $item.Category
                GpuTier  = $item.GpuTier
                Deps     = $item.Deps
                Desc     = $item.Desc
                License  = $item.License
                Source   = if ($item.ContainsKey('Owner')) { "$($item.Owner)/$($item.Repo)" } else { "gist:$($item.GistId)" }
                Rev      = $rev
            })
        } catch {
            $cntFailed++
            Write-Host ("  [FAILED    ] {0,-38} {1}" -f $rel, $_.Exception.Message) -ForegroundColor Red
        }
    }

    # Anime4K curated subset from bloc97/Anime4K latest release ZIP
    try {
        $a4kRel = Get-GitHubLatestRelease -Owner 'bloc97' -Repo 'Anime4K'
        $a4kTag = (Get-PropOrDefault $a4kRel 'tag_name' 'v4')
        $a4kAsset = @($a4kRel.assets) | Where-Object { $_.name -match '\.zip$' } | Select-Object -First 1
        if ($null -eq $a4kAsset) { throw 'No .zip asset in bloc97/Anime4K latest release' }

        $wantedA4K = Get-Anime4KFiles
        $needZipFetch = $true
        if ($CheckOnly) {
            # If all wanted files already exist and lock matches tag, can still inspect ZIP or compare tag quickly
            $allMatchTag = $true
            foreach ($wf in $wantedA4K) {
                $relKey = "Anime4K/$wf"
                $p = Join-Path $shadersDir ("Anime4K\$wf")
                $lSha = Get-FileSha256Safe -Path $p
                $prevE = if ($prevLock.ContainsKey($relKey)) { $prevLock[$relKey] } else { $null }
                if ($null -eq $lSha -or (Get-PropOrDefault $prevE 'upstream_rev' '') -ne $a4kTag -or (Get-PropOrDefault $prevE 'sha256' '') -ne $lSha) {
                    $allMatchTag = $false
                    break
                }
            }
            if ($allMatchTag) { $needZipFetch = $false }
        }

        $extractedMap = @{}
        if ($needZipFetch) {
            Add-Type -AssemblyName System.IO.Compression.FileSystem
            $zipBytes = Invoke-HttpBytes -Uri $a4kAsset.browser_download_url
            $tmpZip = [System.IO.Path]::GetTempFileName()
            try {
                [System.IO.File]::WriteAllBytes($tmpZip, $zipBytes)
                $zip = [System.IO.Compression.ZipFile]::OpenRead($tmpZip)
                try {
                    foreach ($entry in $zip.Entries) {
                        if ($entry.FullName -match '^__MACOSX/' -or [string]::IsNullOrEmpty($entry.Name)) { continue }
                        $leaf = [System.IO.Path]::GetFileName($entry.FullName)
                        if ($wantedA4K -contains $leaf -and -not $extractedMap.ContainsKey($leaf)) {
                            $ms = New-Object System.IO.MemoryStream
                            $es = $entry.Open()
                            try {
                                $es.CopyTo($ms)
                            } finally {
                                $es.Dispose()
                            }
                            $txt = ([System.Text.Encoding]::UTF8.GetString($ms.ToArray())).TrimStart([char]0xFEFF) -replace "`r`n", "`n" -replace "`r", "`n"
                            if (-not $txt.EndsWith("`n")) { $txt += "`n" }
                            $extractedMap[$leaf] = $script:Utf8NoBom.GetBytes($txt)
                            $ms.Dispose()
                        }
                    }
                } finally {
                    $zip.Dispose()
                }
            } finally {
                Remove-Item -LiteralPath $tmpZip -Force -ErrorAction SilentlyContinue
            }
        }

        foreach ($wf in $wantedA4K) {
            $relKey = "Anime4K/$wf"
            $fp = Join-Path $shadersDir ("Anime4K\$wf")
            $bytes = if ($extractedMap.ContainsKey($wf)) { $extractedMap[$wf] } else { $null }
            $status = Record-ItemStatus -LockKey $relKey -TargetPath $fp -UpstreamRev $a4kTag -PayloadBytes $bytes -Meta @{
                SourceLabel = $a4kAsset.browser_download_url
                License     = 'MIT'
                RtPatched   = $false
            }
            $gpu = if ($wf -match '_L\.glsl$') { '中高階獨顯' } elseif ($wf -match '_M\.glsl$') { '強內顯 / 中階獨顯' } else { '內顯 iGPU' }
            $desc = switch -Wildcard ($wf) {
                '*Clamp_Highlights*' { '抑制動畫高光過沖振鈴（建議放鏈首）' }
                '*Restore_CNN*'      { '動畫線條去壓縮模糊與偽影修復（需與 Upscale 成套掛載）' }
                '*Upscale_CNN*'      { 'Anime4K CNN 2x 線條放大' }
                '*AutoDownscalePre*' { '兩次 2x 放大之間自動預縮放輔助' }
                Default              { 'Anime4K 動畫著色器' }
            }
            $color = if ($status -eq 'UP-TO-DATE') { 'DarkGreen' } elseif ($status -eq 'NEW') { 'Green' } else { 'Yellow' }
            Write-Host ("  [{0,-10}] {1,-38} tag={2}" -f $status, $relKey, $a4kTag) -ForegroundColor $color
            $catalogRows.Add(@{
                RelPath = $relKey; Category = '2D 動畫超分 (Anime4K)'; GpuTier = $gpu
                Deps = '需照 Clamp -> Restore -> Upscale 順序成套掛載'; Desc = $desc
                License = 'MIT'; Source = 'bloc97/Anime4K'; Rev = $a4kTag
            })
        }
    } catch {
        $cntFailed++
        Write-Host ("  [FAILED    ] Anime4K ZIP                            {0}" -f $_.Exception.Message) -ForegroundColor Red
    }
}

# 2. PlayKit family sync (PlayKit mode OR Hybrid + -PlayKitFamilies)
$targetFamilies = @()
if ($Mode -eq 'PlayKit') {
    if ($PlayKitFamilies.Count -gt 0) {
        $targetFamilies = $PlayKitFamilies
    } else {
        $targetFamilies = @('Adaptive_sharpen', 'AMD', 'ArtCNN', 'Anime4K', 'CfL', 'CuNNy', 'FSRCNNX', 'SSim')
    }
} elseif ($PlayKitFamilies.Count -gt 0) {
    $targetFamilies = $PlayKitFamilies
}

if ($targetFamilies.Count -gt 0) {
    Write-Host ("`n--- 2. hooke007/mpv_PlayKit 家族同步 ({0}) ---" -f ($targetFamilies -join ', ')) -ForegroundColor Cyan
    try {
        $treeRes = Invoke-GhJson -Uri 'https://api.github.com/repos/hooke007/mpv_PlayKit/git/trees/main?recursive=1'
        $allPkShaders = @(@($treeRes.tree) | Where-Object { $_.type -eq 'blob' -and $_.path -like 'portable_config/shaders/*/*.glsl' })
        $wantAll = ($targetFamilies -contains 'ALL')
        $famLookup = @{}
        foreach ($f in $targetFamilies) { $famLookup[$f.ToLowerInvariant()] = $true }

        $matched = @(@($allPkShaders) | Where-Object {
            $parts = $_.path -split '/'
            $fam = $parts[2]
            $wantAll -or $famLookup.ContainsKey($fam.ToLowerInvariant())
        })

        foreach ($m in $matched) {
            $relUnderShaders = $m.path.Substring('portable_config/shaders/'.Length)
            $destRel = if ($Mode -eq 'Hybrid') { "PlayKit/$relUnderShaders" } else { $relUnderShaders }
            $destFull = Resolve-SafeSubPath -BaseDir $shadersDir -RelativePath $destRel
            $rev = if ($playKitHeadSha) { $playKitHeadSha } else { 'main' }
            $rawUrl = "https://raw.githubusercontent.com/hooke007/mpv_PlayKit/main/$($m.path)"

            $prevE = if ($prevLock.ContainsKey($destRel)) { $prevLock[$destRel] } else { $null }
            $localSha = Get-FileSha256Safe -Path $destFull
            $needDownload = $true
            if ($null -ne $localSha -and (Get-PropOrDefault $prevE 'git_blob_sha' '') -eq $m.sha -and (Get-PropOrDefault $prevE 'sha256' '') -eq $localSha) {
                $needDownload = $false
            }

            if ($needDownload) {
                $rawBytes = Invoke-HttpBytes -Uri $rawUrl
                $txt = ([System.Text.Encoding]::UTF8.GetString($rawBytes)).TrimStart([char]0xFEFF) -replace "`r`n", "`n" -replace "`r", "`n"
                if (-not $txt.EndsWith("`n")) { $txt += "`n" }
                $payload = $script:Utf8NoBom.GetBytes($txt)
                $status = Record-ItemStatus -LockKey $destRel -TargetPath $destFull -UpstreamRev $rev -PayloadBytes $payload -Meta @{
                    SourceLabel = $rawUrl
                    License     = 'PlayKit (see file header)'
                    RtPatched   = $false
                }
                $newLockItems[$destRel]['git_blob_sha'] = $m.sha
            } else {
                $status = 'UP-TO-DATE'
                $script:cntUpToDate++
                $newLockItems[$destRel] = [ordered]@{
                    target       = $destRel
                    upstream_rev = $rev
                    sha256       = $localSha
                    git_blob_sha = $m.sha
                    source       = $rawUrl
                    license      = 'PlayKit (see file header)'
                    rt_patched   = $false
                }
            }

            $famName = ($m.path -split '/')[2]
            $gpuGuess = if ($famName -in @('ACNet', 'AiUpscale', 'Ani', 'CuNNy', 'ArtCNN', 'ESPCN', 'ESRGAN', 'RAISR', 'SESR', 'SPAN')) {
                '中階~高階獨顯'
            } else {
                '內顯 iGPU / 入門獨顯'
            }
            $catalogRows.Add(@{
                RelPath = $destRel; Category = "PlayKit ($famName)"; GpuTier = $gpuGuess
                Deps = if ($destRel -match '_RT\.glsl$') { 'PlayKit _RT 參數版，需 vo=gpu-next' } elseif ($destRel -match '_vk\.glsl$') { '需 gpu-api=vulkan' } else { '詳見檔頭 //!HOOK 與 PlayKit 4_GLSL Wiki' }
                Desc = "mpv_PlayKit $famName 家族"
                License = '見檔頭授權'; Source = 'hooke007/mpv_PlayKit'; Rev = $rev
            })
        }
        Write-Host ("  PlayKit 掃描完成：符合 {0} 支（總計 NEW={1}, UPDATED={2}, UP-TO-DATE={3}）" -f $matched.Count, $cntNew, $cntUpdated, $cntUpToDate) -ForegroundColor Green
    } catch {
        $cntFailed++
        Write-Host ("  [FAILED    ] PlayKit tree sync                      {0}" -f $_.Exception.Message) -ForegroundColor Red
    }
}

# 3. Helper script: input_plus.lua (from hooke007/mpv_PlayKit)
if (-not $SkipInputPlus) {
    Write-Host "`n--- 3. 輔助調參腳本 input_plus.lua ---" -ForegroundColor Cyan
    $ipRel = 'scripts/input_plus.lua'
    $ipFull = Join-Path $scriptsDir 'input_plus.lua'
    $ipUrl = 'https://raw.githubusercontent.com/hooke007/mpv_PlayKit/main/portable_config/scripts/input_plus.lua'
    try {
        $rev = if ($playKitHeadSha) { $playKitHeadSha } else { 'main' }
        $bytes = Invoke-HttpBytes -Uri $ipUrl
        $txt = ([System.Text.Encoding]::UTF8.GetString($bytes)).TrimStart([char]0xFEFF) -replace "`r`n", "`n" -replace "`r", "`n"
        if (-not $txt.EndsWith("`n")) { $txt += "`n" }
        $cleanBytes = $script:Utf8NoBom.GetBytes($txt)
        $status = Record-ItemStatus -LockKey $ipRel -TargetPath $ipFull -UpstreamRev $rev -PayloadBytes $cleanBytes -Meta @{
            SourceLabel = $ipUrl; License = 'mpv_PlayKit'; RtPatched = $false
        }
        $color = if ($status -eq 'UP-TO-DATE') { 'DarkGreen' } elseif ($status -eq 'NEW') { 'Green' } else { 'Yellow' }
        Write-Host ("  [{0,-10}] {1,-38} rev={2}" -f $status, $ipRel, $rev) -ForegroundColor $color
    } catch {
        $cntFailed++
        Write-Host ("  [FAILED    ] {0,-38} {1}" -f $ipRel, $_.Exception.Message) -ForegroundColor Red
    }
}

# 4. Optional Discussion #596 specialized shaders
$specs596 = Get-596Specs
if ($Include596) {
    Write-Host "`n--- 4. Discussion #596 未整合特化著色器檢查/同步 ---" -ForegroundColor Cyan
    foreach ($sp in $specs596) {
        try {
            $sha596 = Get-GitHubBranchSha -Owner $sp.Owner -Repo $sp.Repo -Branch $sp.Branch
            $tree596 = Invoke-GhJson -Uri ("https://api.github.com/repos/{0}/{1}/git/trees/{2}?recursive=1" -f $sp.Owner, $sp.Repo, $sp.Branch)
            $files596 = @(@($tree596.tree) | Where-Object { $_.type -eq 'blob' -and $_.path -match '\.(glsl|lua)$' })
            Write-Host ("  [596 INFO  ] {0} @ {1} ({2} .glsl/.lua files)" -f $sp.Name, $sha596, $files596.Count) -ForegroundColor Cyan
            foreach ($f5 in $files596) {
                $relKey = "$($sp.SubDir)/$($f5.path)"
                $dest = Resolve-SafeSubPath -BaseDir $shadersDir -RelativePath $relKey
                $rawUrl = "https://raw.githubusercontent.com/$($sp.Owner)/$($sp.Repo)/$($sp.Branch)/$($f5.path)"
                $prevE = if ($prevLock.ContainsKey($relKey)) { $prevLock[$relKey] } else { $null }
                $lSha = Get-FileSha256Safe -Path $dest
                if ($null -eq $lSha -or (Get-PropOrDefault $prevE 'git_blob_sha' '') -ne $f5.sha -or (Get-PropOrDefault $prevE 'sha256' '') -ne $lSha) {
                    $b = Invoke-HttpBytes -Uri $rawUrl
                    $t = ([System.Text.Encoding]::UTF8.GetString($b)).TrimStart([char]0xFEFF) -replace "`r`n", "`n" -replace "`r", "`n"
                    if (-not $t.EndsWith("`n")) { $t += "`n" }
                    $payload = $script:Utf8NoBom.GetBytes($t)
                    $null = Record-ItemStatus -LockKey $relKey -TargetPath $dest -UpstreamRev $sha596 -PayloadBytes $payload -Meta @{
                        SourceLabel = $rawUrl; License = 'See upstream repo'; RtPatched = $false
                    }
                    $newLockItems[$relKey]['git_blob_sha'] = $f5.sha
                } else {
                    $script:cntUpToDate++
                    $newLockItems[$relKey] = [ordered]@{
                        target = $relKey; upstream_rev = $sha596; sha256 = $lSha
                        git_blob_sha = $f5.sha; source = $rawUrl; license = 'See upstream repo'; rt_patched = $false
                    }
                }
            }
            $catalogRows.Add(@{
                RelPath = "$($sp.SubDir)/*"; Category = '#596 特化專案'; GpuTier = '視用途（通常中階 GPU+）'
                Deps = $sp.Deps; Desc = $sp.Desc; License = '見上游'; Source = "$($sp.Owner)/$($sp.Repo)"; Rev = $sha596
            })
        } catch {
            $cntFailed++
            Write-Host ("  [FAILED    ] {0}: {1}" -f $sp.Name, $_.Exception.Message) -ForegroundColor Red
        }
    }
}

# 5. Full Upstream Radar: Check ALL PlayKit 39-family original author repos/gists + #596 repos
Write-Host "`n--- 5. 全面上游原作者倉庫巡檢（涵蓋 PlayKit 全 39 家族與 #596）---" -ForegroundColor Cyan
$prevRadar = @{}
if (Test-Path -LiteralPath $lockPath -PathType Leaf) {
    try {
        $lockObj2 = ([System.IO.File]::ReadAllText($lockPath, $script:Utf8NoBom)) | ConvertFrom-Json
        $rObj = Get-PropOrDefault $lockObj2 'upstream_radar' $null
        if ($null -ne $rObj) {
            foreach ($rp in $rObj.PSObject.Properties) {
                $prevRadar[$rp.Name] = $rp.Value
            }
        }
    } catch {}
}

$radarSpecList = Get-AllUpstreamRadar
$newRadarLock = [ordered]@{}
$radarRows = New-Object System.Collections.Generic.List[hashtable]
$radarNew = 0
$radarUpdated = 0
$radarUpToDate = 0
$radarFailed = 0

foreach ($rs in $radarSpecList) {
    $rid = $rs.Id
    $prevR = if ($prevRadar.ContainsKey($rid)) { $prevRadar[$rid] } else { $null }
    $prevSha = Get-PropOrDefault $prevR 'sha' ''
    $curSha = Get-GitRemoteRefSha -GitUrl $rs.GitUrl -Ref 'HEAD'
    if (-not $curSha) {
        # Fallback via REST API if git ls-remote unavailable
        try {
            if ($rs.Url -match '^https://github\.com/([^/]+)/([^/]+)$') {
                $curSha = Get-GitHubBranchSha -Owner $matches[1] -Repo $matches[2] -Branch 'HEAD'
            } elseif ($rs.Url -match '^https://gist\.github\.com/[^/]+/([0-9a-fA-F]+)$') {
                $gObj = Get-GistLatest -GistId $matches[1]
                $h = @($gObj.history) | Select-Object -First 1
                $v = Get-PropOrDefault $h 'version' ''
                if ($v) { $curSha = $v.Substring(0, [Math]::Min(12, $v.Length)).ToLowerInvariant() }
            }
        } catch {}
    }

    if (-not $curSha) {
        $rStatus = 'FAILED'
        $radarFailed++
        $curShaDisp = if ($prevSha) { $prevSha } else { 'UNREACHABLE' }
        Write-Host ("  [FAILED    ] {0,-28} ({1})" -f $rid, $rs.Url) -ForegroundColor Red
    } elseif ([string]::IsNullOrWhiteSpace($prevSha)) {
        $rStatus = 'NEW'
        $radarNew++
        $curShaDisp = $curSha
        Write-Host ("  [NEW       ] {0,-28} rev={1}  ({2})" -f $rid, $curSha, $rs.Families) -ForegroundColor Green
    } elseif ($prevSha -ne $curSha) {
        $rStatus = 'UPDATED'
        $radarUpdated++
        $curShaDisp = $curSha
        Write-Host ("  [UPDATED   ] {0,-28} {1} -> {2}  ({3})" -f $rid, $prevSha, $curSha, $rs.Families) -ForegroundColor Yellow
    } else {
        $rStatus = 'UP-TO-DATE'
        $radarUpToDate++
        $curShaDisp = $curSha
        Write-Host ("  [UP-TO-DATE] {0,-28} rev={1}" -f $rid, $curSha) -ForegroundColor DarkGreen
    }

    $newRadarLock[$rid] = [ordered]@{
        id       = $rid
        group    = $rs.Group
        url      = $rs.Url
        families = $rs.Families
        sha      = $(if ($curSha) { $curSha } else { $prevSha })
    }
    $radarRows.Add(@{
        Id = $rid; Group = $rs.Group; Url = $rs.Url; Families = $rs.Families
        Gpu = $rs.Gpu; Notes = $rs.Notes; Sha = $curShaDisp; Status = $rStatus
    })
}

# 6. Live inspect mpv.conf dependencies and installed .glsl metadata (//!HOOK / //!PARAM / //!COMPUTE)
$mpvConfPath = Join-Path $portableDir 'mpv.conf'
$mpvConfText = if (Test-Path -LiteralPath $mpvConfPath -PathType Leaf) { [System.IO.File]::ReadAllText($mpvConfPath, $script:Utf8NoBom) } else { '' }
$hasGpuNext = ($mpvConfText -match '(?m)^\s*vo\s*=\s*gpu-next\b')
$hasVulkan = ($mpvConfText -match '(?m)^\s*gpu-api\s*=\s*vulkan\b')
$hasLinearDownNo = ($mpvConfText -match '(?m)^\s*linear-downscaling\s*=\s*no\b')

if (-not $CheckOnly) {
    # Save lockfile
    $lockPayload = [ordered]@{
        generated_utc  = (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ')
        mode           = $Mode
        playkit_head   = $playKitHeadSha
        upstream_radar = $newRadarLock
        items          = $newLockItems
    }
    Write-Utf8NoBomLf -Path $lockPath -Text ($lockPayload | ConvertTo-Json -Depth 6)

    # Scan actual installed .glsl files under portable_config\shaders for HOOKs, PARAMs, COMPUTE
    $parsedMeta = @{}
    if (Test-Path -LiteralPath $shadersDir -PathType Container) {
        Get-ChildItem -LiteralPath $shadersDir -Recurse -File -Filter '*.glsl' | ForEach-Object {
            $rel = $_.FullName.Substring($shadersDir.Length).TrimStart('\', '/') -replace '\\', '/'
            $txt = [System.IO.File]::ReadAllText($_.FullName, $script:Utf8NoBom)
            $hooks = [regex]::Matches($txt, '(?m)^//!HOOK\s+(\S+)') | ForEach-Object { $_.Groups[1].Value } | Select-Object -Unique
            $params = New-Object System.Collections.Generic.List[string]
            $pm = [regex]::Matches($txt, '(?ms)^//!PARAM\s+(\S+)\s*\r?\n(?://![^\r\n]*\r?\n)*[ \t]*([^\r\n/]+)')
            foreach ($m in $pm) {
                $params.Add(("{0}={1}" -f $m.Groups[1].Value.Trim(), $m.Groups[2].Value.Trim()))
            }
            $isCompute = ($txt -match '(?m)^//!COMPUTE\b')
            $parsedMeta[$rel] = [pscustomobject]@{
                Hooks   = ($hooks -join ', ')
                Params  = ($params -join '; ')
                Compute = $isCompute
            }
        }
    }

    # Build SHADERS_CATALOG.md
    $md = New-Object System.Text.StringBuilder
    [void]$md.AppendLine("# mpv GLSL 著色器管理清單與 GPU 分級指南")
    [void]$md.AppendLine("")
    [void]$md.AppendLine("- **更新時間 (UTC):** ``$((Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ'))`` | **模式:** ``$Mode``")
    [void]$md.AppendLine("- **本機狀態提醒:** 本腳本不會在 ``mpv.conf`` 預設掛載任何 Shader；請參考下方快捷鍵與 ``mpv-shaders-presets.conf`` 按需開啟。")
    [void]$md.AppendLine("")
    [void]$md.AppendLine("## 1. 依賴與環境檢查（偵測 ``portable_config/mpv.conf``）")
    [void]$md.AppendLine("")
    [void]$md.AppendLine(("- ``vo=gpu-next``（``ArtCNN`` / ``CuNNy`` / 全部 ``//!PARAM`` 即時調參必備）: **{0}**" -f $(if ($hasGpuNext) { 'OK（已設定）' } else { '尚未在 mpv.conf 看到，建議加上 `vo=gpu-next`' })))
    [void]$md.AppendLine(("- ``gpu-api=vulkan``（``CuNNy-*-Q`` DP4A 加速版必備）: **{0}**" -f $(if ($hasVulkan) { 'OK（已設定 Vulkan）' } else { '目前為 auto 或未鎖定 Vulkan；若要跑 -Q DP4A 版請設 `gpu-api=vulkan`' })))
    [void]$md.AppendLine(("- ``linear-downscaling=no``（``SSimDownscaler_RT`` 官方建議搭配）: **{0}**" -f $(if ($hasLinearDownNo) { 'OK（已設定）' } else { '未設定；使用 SSimDownscaler_RT 時建議於 mpv.conf 加入 `linear-downscaling=no`' })))
    [void]$md.AppendLine(("- ``scripts/input_plus.lua``（按住比對與步進調參輔助腳本）: **{0}**" -f $(if (Test-Path -LiteralPath (Join-Path $scriptsDir 'input_plus.lua')) { '已就緒' } else { '未安裝（移除 -SkipInputPlus 可自動補裝）' })))
    [void]$md.AppendLine("")
    [void]$md.AppendLine("## 2. GPU 等級建議速查")
    [void]$md.AppendLine("")
    [void]$md.AppendLine("| 等級 | 典型硬體 | 建議組合（已寫入 ``input-shaders.conf``） |")
    [void]$md.AppendLine("|---|---|---|")
    [void]$md.AppendLine("| **內顯 iGPU / 低功耗筆電** | AMD Radeon 780M / 680M、Intel Arc iGPU / UHD | ``Ctrl+1``：``CfL_Prediction_Lite`` + ``CAS-scaled``（日常極省電） |")
    [void]$md.AppendLine("| **寫實影片主力（強內顯 / 入門~中階獨顯）** | RTX 3050~4060、RX 6600~7600 | ``Ctrl+2``：``FSRCNNX_x2_8-0-4-1`` + ``CfL_Prediction`` + ``SSimDownscaler_RT`` + ``adaptive-sharpen_RT`` |")
    [void]$md.AppendLine("| **2D 動畫專用** | 強內顯 ~ 中階獨顯 | ``Ctrl+3``：``Anime4K`` Mode A（Clamp + Restore_CNN_M + Upscale_CNN_x2_M + AutoDownscalePre） |")
    [void]$md.AppendLine("| **高階神經網路** | RTX 3070 / 4070 / RX 7700 XT 以上 | ``Ctrl+4``：``ArtCNN_C4F32`` + ``CfL_Prediction`` + ``SSimDownscaler_RT`` |")
    [void]$md.AppendLine("")
    [void]$md.AppendLine("## 3. 已同步著色器明細")
    [void]$md.AppendLine("")
    [void]$md.AppendLine("| 檔案（``shaders/`` 相對路徑） | 分類 | HOOK 階段 | 即時參數 (``//!PARAM``) | 建議 GPU 等級 | 簡短說明與依賴 | 上游版本 / 授權 |")
    [void]$md.AppendLine("|---|---|---|---|---|---|---|")
    foreach ($row in $catalogRows) {
        $rel = $row.RelPath
        $meta = if ($parsedMeta.ContainsKey($rel)) { $parsedMeta[$rel] } else { $null }
        $hooksStr = if ($meta -and $meta.Hooks) { $meta.Hooks + $(if ($meta.Compute) { ' *(Compute)*' } else { '' }) } else { '-' }
        $paramsStr = if ($meta -and $meta.Params) { "``$($meta.Params)``" } else { '-' }
        $descCell = "$($row.Desc)<br/>*依賴/備註:* $($row.Deps)"
        [void]$md.AppendLine(("| ``{0}`` | {1} | {2} | {3} | {4} | {5} | ``{6}`` ({7}) |" -f $rel, $row.Category, $hooksStr, $paramsStr, $row.GpuTier, $descCell, $row.Rev, $row.License))
    }
    [void]$md.AppendLine("")
    [void]$md.AppendLine("## 4. 全部原作者官方倉庫巡檢表（涵蓋 PlayKit 全 39 家族＋#596 特化專案）")
    [void]$md.AppendLine("")
    [void]$md.AppendLine("以下倉庫於每次執行同步或 ``-CheckOnly`` 時自動以 ``git ls-remote`` 檢查最新 commit（免消耗 GitHub API 配額）；核心超分 9 倉已整合於第 3 節，其餘家族可隨時加上 ``-PlayKitFamilies <家族名稱>`` 或 ``-Include596`` 按需安裝。")
    [void]$md.AppendLine("")
    [void]$md.AppendLine("| 來源分類 | 原作者倉庫 / Gist | 涵蓋 PlayKit / #596 家族 | 最新 Commit | 建議 GPU 等級 | 依賴與說明 |")
    [void]$md.AppendLine("|---|---|---|---|---|---|")
    foreach ($rr in $radarRows) {
        [void]$md.AppendLine(("| {0} | [{1}]({2}) | {3} | ``{4}`` ({5}) | {6} | {7} |" -f $rr.Group, $rr.Id, $rr.Url, $rr.Families, $rr.Sha, $rr.Status, $rr.Gpu, $rr.Notes))
    }
    Write-Utf8NoBomLf -Path (Join-Path $portableDir 'SHADERS_CATALOG.md') -Text $md.ToString()

    # Build portable_config\mpv-shaders-presets.conf
    $presetsConf = @'
# ========================================================================
# mpv GLSL 著色器參考預設檔（預設不會被 mpv 自動讀取）
# 使用方式（任選一種）：
#   1) 臨時測試：mpv --include="~~/mpv-shaders-presets.conf" --profile=shader-liveaction "影片.mkv"
#   2) 長期引入：在 portable_config\mpv.conf 最底部加上一行：
#        include="~~/mpv-shaders-presets.conf"
#      需要搭配 SSimDownscaler_RT 時，建議同時於 mpv.conf 加上：
#        linear-downscaling=no
# ========================================================================

[shader-igpu]
profile-desc=內顯輕量組合（CfL 色度精簡版 + AMD CAS 對比銳化）
glsl-shaders="~~/shaders/CfL/CfL_Prediction_Lite.glsl;~~/shaders/AMD/CAS-scaled.glsl"

[shader-liveaction]
profile-desc=寫實影片超分＋銳化（FSRCNNX 8-0-4-1 + CfL + SSimDownscaler_RT + adaptive-sharpen_RT）
linear-downscaling=no
glsl-shaders="~~/shaders/FSRCNNX/FSRCNNX_x2_8-0-4-1.glsl;~~/shaders/CfL/CfL_Prediction.glsl;~~/shaders/SSim/SSimDownscaler_RT.glsl;~~/shaders/Adaptive_sharpen/adaptive-sharpen_RT.glsl"

[shader-anime]
profile-desc=2D 動畫超分（Anime4K Mode A 成套鏈 + CfL_Prediction_Lite）
glsl-shaders="~~/shaders/Anime4K/Anime4K_Clamp_Highlights.glsl;~~/shaders/Anime4K/Anime4K_Restore_CNN_M.glsl;~~/shaders/Anime4K/Anime4K_Upscale_CNN_x2_M.glsl;~~/shaders/Anime4K/Anime4K_AutoDownscalePre_x2.glsl;~~/shaders/Anime4K/Anime4K_AutoDownscalePre_x4.glsl;~~/shaders/Anime4K/Anime4K_Upscale_CNN_x2_S.glsl;~~/shaders/CfL/CfL_Prediction_Lite.glsl"

[shader-highend]
profile-desc=高階神經網路（ArtCNN_C4F32 + CfL + SSimDownscaler_RT）
linear-downscaling=no
glsl-shaders="~~/shaders/ArtCNN/ArtCNN_C4F32.glsl;~~/shaders/CfL/CfL_Prediction.glsl;~~/shaders/SSim/SSimDownscaler_RT.glsl"
'@
    Write-Utf8NoBomLf -Path (Join-Path $portableDir 'mpv-shaders-presets.conf') -Text $presetsConf

    # Build portable_config\input-shaders.conf
    $inputConf = @'
# ========================================================================
# mpv GLSL 著色器切換＆即時調參快捷鍵範本（預設不會覆蓋你的 input.conf）
# 使用方式（任選一種）：
#   1) 把下方想用的行複製貼進 portable_config\input.conf
#   2) 或啟動時加參數測試：mpv --input-conf="~~/input-shaders.conf" "影片.mkv"
# 驗證效果：播放中按 Shift+I 再按 2，可看到活躍的 GLSL Pass 與耗時。
# ========================================================================

# Ctrl+0：清空所有 GLSL Shader（回歸原始畫面）
Ctrl+0 no-osd change-list glsl-shaders clr ""; show-text "GLSL Shaders: 已清空（原始輸出）"

# Ctrl+1：內顯輕量（CfL_Prediction_Lite + CAS-scaled）
Ctrl+1 no-osd change-list glsl-shaders set "~~/shaders/CfL/CfL_Prediction_Lite.glsl;~~/shaders/AMD/CAS-scaled.glsl"; show-text "Shader [1]: 內顯輕量 (CfL_Lite + CAS)"

# Ctrl+2：寫實超分＋銳化（FSRCNNX_x2_8-0-4-1 + CfL_Prediction + SSimDownscaler_RT + adaptive-sharpen_RT）
Ctrl+2 no-osd change-list glsl-shaders set "~~/shaders/FSRCNNX/FSRCNNX_x2_8-0-4-1.glsl;~~/shaders/CfL/CfL_Prediction.glsl;~~/shaders/SSim/SSimDownscaler_RT.glsl;~~/shaders/Adaptive_sharpen/adaptive-sharpen_RT.glsl"; show-text "Shader [2]: 寫實超分 + 銳化 (FSRCNNX + CfL + SSimDown + AdaptiveSharpen_RT)"

# Ctrl+3：動畫超分（Anime4K Mode A 成套鏈）
Ctrl+3 no-osd change-list glsl-shaders set "~~/shaders/Anime4K/Anime4K_Clamp_Highlights.glsl;~~/shaders/Anime4K/Anime4K_Restore_CNN_M.glsl;~~/shaders/Anime4K/Anime4K_Upscale_CNN_x2_M.glsl;~~/shaders/Anime4K/Anime4K_AutoDownscalePre_x2.glsl;~~/shaders/Anime4K/Anime4K_AutoDownscalePre_x4.glsl;~~/shaders/Anime4K/Anime4K_Upscale_CNN_x2_S.glsl"; show-text "Shader [3]: 動畫超分 (Anime4K CNN_M)"

# Ctrl+4：高階神經網路（ArtCNN_C4F32 + CfL_Prediction + SSimDownscaler_RT）
Ctrl+4 no-osd change-list glsl-shaders set "~~/shaders/ArtCNN/ArtCNN_C4F32.glsl;~~/shaders/CfL/CfL_Prediction.glsl;~~/shaders/SSim/SSimDownscaler_RT.glsl"; show-text "Shader [4]: 高階神經網路 (ArtCNN_C4F32 + CfL + SSimDown)"

# --- 以下需搭配 scripts/input_plus.lua 與 vo=gpu-next ---
# Alt+g：按住暫時關閉全部 GLSL、放開恢復（快速 A/B 對比）
Alt+g script-binding input_plus/glsl_hold

# Ctrl+Alt+Up / Down：即時調整 adaptive-sharpen_RT 銳化強度 STR (步進 +/-0.1，預設 1.0，範圍 0.0~2.0)
Ctrl+Alt+Up   repeatable script-message glsl-param add adaptive-sharpen_RT STR  0.1 1.0 0.0 2.0
Ctrl+Alt+Down repeatable script-message glsl-param add adaptive-sharpen_RT STR -0.1 1.0 0.0 2.0

# Ctrl+Alt+Right / Left：即時調整 CAS-scaled 銳化強度 Sharpness (步進 +/-0.1，預設 0.0，範圍 0.0~1.0)
Ctrl+Alt+Right repeatable script-message glsl-param add CAS-scaled Sharpness  0.1 0.0 0.0 1.0
Ctrl+Alt+Left  repeatable script-message glsl-param add CAS-scaled Sharpness -0.1 0.0 0.0 1.0

# F2：開啟控制台預填原生 glsl-shader-opts 指令
F2 script-message-to console type "change-list glsl-shader-opts append "
'@
    Write-Utf8NoBomLf -Path (Join-Path $portableDir 'input-shaders.conf') -Text $inputConf
}

Write-Host "`n=== 同步檢查總覽 ===" -ForegroundColor Cyan
Write-Host ("  核心/選配檔案 : NEW={0} | UPDATED={1} | UP-TO-DATE={2} | FAILED={3} | LocalRT={4} (Warn={5})" -f $cntNew, $cntUpdated, $cntUpToDate, $cntFailed, $cntRtPatched, $cntRtWarn)
Write-Host ("  全倉庫上游雷達: NEW={0} | UPDATED={1} | UP-TO-DATE={2} | FAILED={3} (涵蓋 PlayKit 39 家族與 #596)" -f $radarNew, $radarUpdated, $radarUpToDate, $radarFailed)
if (-not $hasLinearDownNo) {
    Write-Host "  [TIP] 你的 mpv.conf 目前未設 linear-downscaling=no；使用 SSimDownscaler_RT 時建議加上它。" -ForegroundColor Yellow
}
if ($cntFailed -gt 0 -or $radarFailed -gt 0) {
    throw "Completed with $cntFailed file download failures and $radarFailed upstream radar failures."
}

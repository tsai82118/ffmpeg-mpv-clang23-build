<#
.SYNOPSIS
    Windows 端 FFmpeg + Portable mpv（Clang 23 建置）自動驗收測試腳本（相容 PowerShell 5.1 & 7.x）。

.DESCRIPTION
    針對 WSL2 或 Colab 編譯產出的 Windows x64 二進位資料夾或 .zip 封存檔執行 5 項完整自動驗收（預設含 Wave 3 BtbN+Gyan 對齊）：
      1) 必要執行檔檢查（ffmpeg / ffprobe / ffplay / mpv）、PE32+ x64 與 GUARD_CF 安全標頭、
         Direct Import DLL 稽核（拒絕偷掛非 Windows 系統 DLL，如 libgcc/libc++/zlib1，允許 vulkan-1.dll），並計算 SHA-256。
      2) 鎖定極簡系統 PATH 後執行 ffmpeg/ffprobe/ffplay -version 與 -buildconf，確認版本一致、
         Clang 建置標記、ThinLTO、--enable-libvmaf（可用 -AllowNoVmaf 豁免）、Wave 1 + Wave 2 核心旗標，
         以及 Wave 3 +21 旗標（可用 -AllowNoWave3 等參數個別豁免）齊全。
      3) 驗證關鍵 Encoders / Decoders / Filters / Muxers / Devices / Protocols / Hwaccels（含 libfdk_aac、
         libfdk_xhe_aac、libmpeghdec、libvvenc/vvdec、liboapv、libxeve/xevd、libsvtjpegxs、liblc3、libvmaf、
         libx264 yuv444p10le，以及 Wave 3 flite / qrencode / quirc / lensfun / vidstab / frei0r / ladspa / lv2 /
         drawvg / ocio / whisper / librsvg / chromaprint / libcdio / caca / rist / zmq / amqp / opencl）皆完成註冊。
      4) 執行跨格式合成訊源（lavfi）實機編解碼煙霧測試（FDK-AAC m4a encode->ffprobe->decode 往返、
         x264 8-bit & 10-bit yuv444p10le、x265 12-bit、SVT-AV1、rav1e、libvmaf 內建模型 vmaf_v0.6.1、
         twolame、speex、codec2、iLBC，以及 Wave 3 flite / drawvg / qrencode+quirc / vidstab / chromaprint）。
      5) 驗證 mpv.com --no-config、vo=gpu-next 與 hwdec (d3d11va / vulkan) 支援度，並檢查 portable_config\mpv.conf。

    【目標自動偵測順序（當省略 -Target 時）】
      1) <本腳本目錄>\releases\latest-clang-x86-64-v3
      2) <本腳本目錄>\releases\latest-clang-x86-64
      3) 啟動當下工作目錄 (Get-Location).Path
      4) %UserProfile%\Downloads\ffmpeg-mpv-nonfree-win64-clang-*（依 LastWriteTime 取最新）

    驗收結束後預設會在目標資料夾寫出 UTF-8（無 BOM）的 windows-verify-report.json；
    若目標為 .zip 封存檔，會解壓至系統暫存目錄驗證並在 finally 自動清理（不遺留暫存檔）。

.PARAMETER Target
    欲驗收的 Windows 二進位資料夾或 .zip 壓縮檔路徑。若省略則依預設順序自動偵測。

.PARAMETER ReportPath
    自訂 JSON 驗收報告輸出路徑；預設對資料夾寫入 <Target>\windows-verify-report.json，對 .zip 則不自動寫入。

.PARAMETER NoMpv
    跳過 mpv.exe / mpv.com 驗收項目。

.PARAMETER AllowNoCfg
    允許缺乏 GUARD_CF (0x4000) 安全標頭（對應編譯時有加 -NoCfg）。

.PARAMETER AllowNoLto
    允許缺乏 --enable-lto=thin 建置旗標（對應編譯時有加 -NoLto）。

.PARAMETER NoX265_12Bit
    改用 8-bit yuv420p 測試 libx265，跳過 12-bit yuv420p12le 煙霧測試。

.PARAMETER AllowNoVmaf
    允許缺乏 --enable-libvmaf / libvmaf 濾鏡與 vmaf_v0.6.1 內建模型測試（適合驗收未含 VMAF 的舊版建置或 -NoVmaf 建置）。

.PARAMETER AllowNoWave3
    允許缺乏 Wave 3 BtbN+Gyan 對齊 21 庫（適合驗收 20261201 等早期 Wave 1+2 建置或編譯時有加 -NoWave3）。

.PARAMETER AllowNoWhisper
    允許缺乏 --enable-whisper 與 whisper 濾鏡（對應編譯時有加 -NoWhisper）。

.PARAMETER AllowNoLibrsvg
    允許缺乏 --enable-librsvg 與 librsvg 解碼器（對應編譯時有加 -NoLibrsvg）。

.PARAMETER AllowNoOpenColorIO
    允許缺乏 --enable-libopencolorio 與 ocio 濾鏡（對應編譯時有加 -NoOpenColorIO）。

.PARAMETER AllowOpenCL
    允許執行檔 Direct Import 內含 opencl.dll。

.PARAMETER SkipSmokeTests
    只檢查 PE / DLL Import / SHA-256 / CLI 版本與旗標 / 註冊清單，跳過耗時的合成媒體編解碼實測。

.PARAMETER NoReport
    不寫出 windows-verify-report.json 報告檔。

.PARAMETER Help
    顯示繁體中文速查說明（亦可使用 -h）。

.EXAMPLE
    .\Verify-WindowsBuild.ps1
    自動偵測 .\releases\latest-clang-*、目前目錄或 Downloads\ffmpeg-mpv-nonfree-win64-clang-* 並執行全套驗收。

.EXAMPLE
    .\Verify-WindowsBuild.ps1 -Target "C:\Users\User\Downloads\ffmpeg-mpv-nonfree-win64-clang-x86-64-v3-cfg-20261201-094652"
    對指定解壓後的成品資料夾執行全套 5 關驗收並產出 windows-verify-report.json。

.EXAMPLE
    .\Verify-WindowsBuild.ps1 -Target ".\releases\ffmpeg-mpv-nonfree-win64-clang-x86-64-v3-cfg-20261201-094652.zip"
    直接對建置產出的 .zip 壓縮檔解壓至暫存區進行完整驗收，結束後自動刪除暫存。

.EXAMPLE
    .\Verify-WindowsBuild.ps1 -SkipSmokeTests
    快速靜態與 CLI 註冊稽核（PE 標頭、非系統 DLL 檢查、buildconf 與 encoders/decoders），數秒內完成。
#>
#requires -Version 5.1
[CmdletBinding()]
param(
    [string]$Target = '',
    [string]$ReportPath = '',
    [ValidateSet('gpl', 'nonfree')]
    [string]$License = 'gpl',
    [ValidateSet('combined', 'ffmpeg', 'mpv')]
    [string]$Package = 'combined',
    [switch]$ExpectCuratedShaders,
    [switch]$NoMpv,
    [switch]$AllowNoCfg,
    [switch]$AllowNoLto,
    [switch]$NoX265_12Bit,
    [switch]$AllowNoVmaf,
    [switch]$AllowNoWave3,
    [switch]$AllowNoWhisper,
    [switch]$AllowNoLibrsvg,
    [switch]$AllowNoOpenColorIO,
    [switch]$AllowOpenCL,
    [switch]$SkipSmokeTests,
    [switch]$NoReport,
    [Alias('h')][switch]$Help
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

function Show-UsageGuide {
    $guide = @'
========================================================================
FFmpeg (+ Portable mpv) Windows 端自動驗收測試速查表
========================================================================

[1] 驗收檢查項目（5 關）
  1. 檔案與 PE32+ 安全標頭 + DLL Import 稽核：
     - 檢查 ffmpeg.exe / ffprobe.exe / ffplay.exe（及 mpv.exe / mpv.com）
     - 驗證 PE32+ x64 (0x8664 / 0x020B)、GUARD_CF (0x4000)、ASLR/DEP
     - 嚴格掃描 Direct Import：拒絕偷掛 libgcc / libwinpthread / libc++ / zlib1 等非系統 DLL（允許 vulkan-1.dll）
     - 計算 SHA-256，若目錄內有 SHA256SUMS.txt 則自動交叉比對
  2. 潔淨 PATH 環境版本與建置參數確認：
     - 將子程序 PATH 鎖為 System32 + Windows，確保不吃系統外掛 DLL
     - 檢查 ffmpeg / ffprobe / ffplay 版本一致與 --enable-lto=thin / Wave 1+2+3 旗標
  3. Encoder / Decoder / Filter / Muxer / Device / Protocol / Hwaccel 註冊檢查：
     - libfdk_aac, libfdk_xhe_aac, libx264 (含 yuv444p10le 10-bit), libx265, libsvtav1, librav1e,
       libvvenc/vvdec, liboapv, libxeve/xevd, libsvtjpegxs, liblc3, libmpeghdec, libaribcaption, libvmaf,
       與 Wave 3 (whisper, librsvg, ocio, flite, drawvg, qrencode/quirc, lensfun, vidstab, chromaprint, rist/zmq/amqp, caca, libcdio, opencl 等)
  4. 合成訊源 (lavfi) 實機編解碼煙霧測試：
     - libfdk_aac 編碼 .m4a -> ffprobe 檢查 AAC 封包 -> 解碼回傳 exit 0
     - libx264 (8-bit & 10-bit), libx265 (12-bit), libsvtav1, librav1e, libvmaf (vmaf_v0.6.1 內建模型),
       libtwolame, libspeex, libcodec2, libilbc, flite, drawvg, qrencode+quirc, vidstab, chromaprint
  5. Portable mpv 檢查：
     - mpv.com --no-config --version、vo=gpu-next、hwdec (d3d11va / vulkan)

[2] 常用 Windows PowerShell 指令（5.1 與 7.x 通用）
  # A. 自動偵測最新建置並執行完整驗收（預設含 Wave 3）
  .\Verify-WindowsBuild.ps1

  # B. 指定資料夾或 .zip 壓縮檔執行完整驗收
  .\Verify-WindowsBuild.ps1 -Target "C:\path\to\ffmpeg-mpv-nonfree-win64-clang-x86-64-v3-..."
  .\Verify-WindowsBuild.ps1 -Target ".\releases\ffmpeg-mpv-nonfree-win64-clang-x86-64-v3-....zip"

  # C. 只檢查 PE / DLL / buildconf / 註冊清單（跳過合成媒體編解碼實測）
  .\Verify-WindowsBuild.ps1 -SkipSmokeTests

  # D. 若驗收早期 Wave 1+2 舊建置，或編譯時加了個別停用開關，帶上對應豁免參數：
  .\Verify-WindowsBuild.ps1 -Target "C:\path\to\old-20261201-build" -AllowNoWave3 -AllowNoVmaf
  .\Verify-WindowsBuild.ps1 -AllowNoCfg -AllowNoLto -NoX265_12Bit -AllowNoVmaf -AllowNoWave3
========================================================================
'@
    Write-Output $guide
}

if ($Help) {
    Show-UsageGuide
    exit 0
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

function Format-NativeArgument {
    param([AllowEmptyString()][string]$Value)
    if ($null -eq $Value -or $Value.Length -eq 0) {
        return '""'
    }
    if ($Value -match '^[A-Za-z0-9_./:-]+$') {
        return $Value
    }
    $escaped = $Value -replace '(\\*)"', '$1$1\"'
    $escaped = $escaped -replace '(\\+)$', '$1$1'
    return '"' + $escaped + '"'
}

function Invoke-CleanCli {
    param(
        [Parameter(Mandatory)][string]$File,
        [string[]]$Arguments = @(),
        [int]$TimeoutMs = 60000,
        [string]$WorkingDirectory = ''
    )
    $quotedArgs = @(foreach ($a in $Arguments) { Format-NativeArgument $a })
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = $File
    $psi.Arguments = ($quotedArgs -join ' ')
    $psi.WorkingDirectory = if (-not [string]::IsNullOrWhiteSpace($WorkingDirectory)) { $WorkingDirectory } else { [System.IO.Path]::GetDirectoryName($File) }
    $psi.UseShellExecute = $false
    $psi.CreateNoWindow = $true
    $psi.RedirectStandardInput = $true
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true
    $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
    $psi.StandardOutputEncoding = $utf8NoBom
    $psi.StandardErrorEncoding = $utf8NoBom

    # Isolate child PATH to Windows core dirs so bundled binaries cannot silently rely on external PATH DLLs.
    $sysRoot = if (-not [string]::IsNullOrWhiteSpace($env:SystemRoot)) { $env:SystemRoot } else { 'C:\Windows' }
    $psi.EnvironmentVariables['PATH'] = "$sysRoot\System32;$sysRoot"

    $proc = $null
    try {
        $proc = [System.Diagnostics.Process]::Start($psi)
    } catch {
        throw "Windows could not start '$File'. $($_.Exception.GetBaseException().Message)"
    }
    try {
        $proc.StandardInput.Close()
        $outTask = $proc.StandardOutput.ReadToEndAsync()
        $errTask = $proc.StandardError.ReadToEndAsync()
        if (-not $proc.WaitForExit($TimeoutMs)) {
            try { $proc.Kill() } catch {}
            throw "$File $($Arguments -join ' ') exceeded the $([int]($TimeoutMs / 1000))-second timeout."
        }
        $proc.WaitForExit()
        $stdOut = $outTask.GetAwaiter().GetResult()
        $stdErr = $errTask.GetAwaiter().GetResult()
        $combined = @((($stdOut + "`n" + $stdErr) -split '\r?\n') | Where-Object { $_ -ne '' })
        return [pscustomobject]@{
            Code   = [int]$proc.ExitCode
            StdOut = $stdOut
            StdErr = $stdErr
            Lines  = [string[]]$combined
        }
    } finally {
        if ($null -ne $proc) { $proc.Dispose() }
    }
}

function Get-PeInfo {
    param([Parameter(Mandatory)][string]$File)
    $stream = [System.IO.File]::OpenRead($File)
    $reader = $null
    try {
        $reader = New-Object System.IO.BinaryReader($stream)
        if ($stream.Length -lt 0x40) { throw "File too small to be a PE binary: $File" }
        if ($reader.ReadUInt16() -ne 0x5A4D) { throw "Missing MZ signature: $File" }
        $stream.Position = 0x3C
        $peOffset = [long]$reader.ReadUInt32()
        if ($peOffset -le 0 -or $peOffset + 24 -ge $stream.Length) { throw "Invalid PE header offset in $File" }
        $stream.Position = $peOffset
        if ($reader.ReadUInt32() -ne 0x4550) { throw "Invalid PE signature: $File" }

        $machine = $reader.ReadUInt16()
        $sectionCount = $reader.ReadUInt16()
        $stream.Position += 12
        $optionalSize = $reader.ReadUInt16()
        $stream.Position += 2
        $optionalPos = $stream.Position

        $magic = $reader.ReadUInt16()
        if ($magic -eq 0x020B) {
            $directoriesPos = $optionalPos + 112
            $stream.Position = $optionalPos + 24
            $imageBase = [uint64]$reader.ReadUInt64()
        } elseif ($magic -eq 0x010B) {
            $directoriesPos = $optionalPos + 96
            $stream.Position = $optionalPos + 28
            $imageBase = [uint64]$reader.ReadUInt32()
        } else {
            throw "Unsupported PE optional magic (0x$($magic.ToString('X4'))) in $File"
        }

        $stream.Position = $optionalPos + 70
        $dllCharacteristics = $reader.ReadUInt16()
        $flagMap = @(
            @{ Bit = 0x0020; Name = 'HIGH_ENTROPY_VA' },
            @{ Bit = 0x0040; Name = 'DYNAMIC_BASE' },
            @{ Bit = 0x0100; Name = 'NX_COMPAT' },
            @{ Bit = 0x4000; Name = 'GUARD_CF' }
        )
        $securityFlags = @(foreach ($f in $flagMap) {
            if (($dllCharacteristics -band $f.Bit) -ne 0) { $f.Name }
        })

        $stream.Position = $directoriesPos - 4
        $dirCount = $reader.ReadUInt32()
        $stream.Position = $optionalPos + $optionalSize

        $sections = @(for ($i = 0; $i -lt $sectionCount; $i++) {
            $stream.Position += 12
            $va = $reader.ReadUInt32()
            $rawSize = $reader.ReadUInt32()
            $rawPtr = $reader.ReadUInt32()
            $stream.Position += 16
            [pscustomobject]@{ Rva = [long]$va; Size = [long]$rawSize; Offset = [long]$rawPtr }
        })

        function Get-RvaOffset([long]$Rva) {
            foreach ($sec in $sections) {
                if ($Rva -ge $sec.Rva -and $Rva -lt ($sec.Rva + $sec.Size)) {
                    return $sec.Offset + ($Rva - $sec.Rva)
                }
            }
            throw "Invalid PE import RVA (0x$($Rva.ToString('X'))) in $File"
        }

        $tables = @{}
        foreach ($idx in @(1, 13)) {
            $names = New-Object 'System.Collections.Generic.List[string]'
            $tables[$idx] = $names
            if ($dirCount -le $idx) { continue }
            $stream.Position = $directoriesPos + 8 * $idx
            $dirRva = [long]$reader.ReadUInt32()
            $dirBytes = [long]$reader.ReadUInt32()
            if ($dirRva -eq 0 -or $dirBytes -eq 0) { continue }

            $tableOffset = Get-RvaOffset $dirRva
            $stride = if ($idx -eq 1) { 20 } else { 32 }
            for ($pos = 0; ($pos + $stride) -le $dirBytes; $pos += $stride) {
                $stream.Position = $tableOffset + $pos
                $attrs = $reader.ReadUInt32()
                if ($idx -eq 1) { $stream.Position += 8 }
                $nameRva = [long]$reader.ReadUInt32()
                if ($nameRva -eq 0) { break }
                if ($idx -eq 13 -and ($attrs -band 1) -eq 0) {
                    $nameRva -= [long]$imageBase
                }
                $stream.Position = Get-RvaOffset $nameRva
                $sb = New-Object System.Text.StringBuilder
                while ($stream.Position -lt $stream.Length) {
                    $b = $reader.ReadByte()
                    if ($b -eq 0) { break }
                    if ($sb.Length -ge 260) { throw "Import DLL name exceeds 260 chars in $File" }
                    [void]$sb.Append([char]$b)
                }
                if ($sb.Length -gt 0) {
                    $names.Add($sb.ToString())
                }
            }
        }

        return [pscustomobject]@{
            Machine            = [int]$machine
            Magic              = [int]$magic
            DllCharacteristics = [int]$dllCharacteristics
            SecurityFlags      = [string[]]$securityFlags
            Direct             = [string[]]@($tables[1].ToArray() | Sort-Object -Unique)
            Delay              = [string[]]@($tables[13].ToArray() | Sort-Object -Unique)
        }
    } finally {
        if ($null -ne $reader) { $reader.Dispose() }
        elseif ($null -ne $stream) { $stream.Dispose() }
    }
}

function Test-SystemImport {
    param(
        [Parameter(Mandatory)][string]$Name,
        [switch]$AllowOpenCL
    )
    if ([string]::IsNullOrWhiteSpace($Name)) { return $false }
    if ($Name -match '^(?i)(api|ext)-ms-win-[a-z0-9-]+\.dll$') { return $true }
    if ($Name -ieq 'winspool.drv') { return $true }
    if ($AllowOpenCL -and $Name -ieq 'opencl.dll') { return $true }
    if ($Name -notmatch '^[A-Za-z0-9_.-]+\.dll$') { return $false }

    $windowsDllBases = @(
        'advapi32','amsi','avicap32','avifil32','avrt','bcrypt','bcryptprimitives','cabinet','cfgmgr32',
        'clbcatq','comctl32','comdlg32','combase','crypt32','cryptbase','cryptsp','cryptui','d2d1','d3d9',
        'd3d10','d3d10_1','d3d10core','d3d11','d3d12','d3dcompiler_47','dbghelp','dcomp','dinput8','dnsapi',
        'dsound','dwmapi','dwrite','dxgi','dxva2','evr','faultrep','fwpuclnt','gdi32','gdiplus','glu32',
        'hid','imagehlp','imm32','iphlpapi','k32','kernel32','kernelbase','ksuser','mf','mfcore','mfplat',
        'mfreadwrite','mfuuid','mmdevapi','mpr','msacm32','msasn1','msimg32','msvcp_win','msvcrt','mswsock',
        'ncrypt','netapi32','normaliz','ntdll','ole32','oleacc','oleaut32','opengl32','powrprof','propsys',
        'psapi','rpcrt4','runtimeobject','secur32','setupapi','shcore','shell32','shlwapi','strmiids',
        'ucrtbase','user32','userenv','usp10','uxtheme','version','vfw32','vulkan-1','wevtapi','windowscodecs',
        'winhttp','wininet','winmm','winspool','wintrust','winusb','wlanapi','wldap32','ws2_32','wsock32',
        'wtsapi32','xaudio2_9','xinput1_4','xinput9_1_0'
    )
    $baseName = [System.IO.Path]::GetFileNameWithoutExtension($Name).ToLowerInvariant()
    if ($windowsDllBases -contains $baseName) { return $true }

    $sysDir = [Environment]::SystemDirectory
    $systemDll = Join-Path $sysDir $Name
    if (-not [System.IO.File]::Exists($systemDll)) { return $false }

    $ver = [System.Diagnostics.FileVersionInfo]::GetVersionInfo($systemDll)
    if ($null -eq $ver -or $ver.ProductName -notmatch 'Microsoft.*Windows.*Operating System') { return $false }

    $sig = Get-AuthenticodeSignature -LiteralPath $systemDll -ErrorAction SilentlyContinue
    return ($null -ne $sig -and $sig.Status -eq 'Valid' -and $null -ne $sig.SignerCertificate -and
        $sig.SignerCertificate.Subject -match 'O=Microsoft Corporation(?:,|$)')
}

function Expand-ZipSafe {
    param(
        [Parameter(Mandatory)][string]$ZipPath,
        [Parameter(Mandatory)][string]$DestinationDir
    )
    $destFull = [System.IO.Path]::GetFullPath($DestinationDir)
    $destRoot = $destFull.TrimEnd('\', '/') + '\'
    [System.IO.Directory]::CreateDirectory($destFull) | Out-Null
    $zip = [System.IO.Compression.ZipFile]::OpenRead($ZipPath)
    try {
        foreach ($entry in $zip.Entries) {
            $rawName = $entry.FullName
            if ([string]::IsNullOrEmpty($rawName) -or $rawName.IndexOf([char]0) -ge 0) {
                throw "Blocked unsafe ZIP entry name: $rawName"
            }
            $normRel = $rawName -replace '/', '\'
            if ($normRel.StartsWith('\') -or $normRel.Contains(':')) {
                throw "Blocked unsafe ZIP entry path traversal: $rawName"
            }
            $targetPath = [System.IO.Path]::GetFullPath((Join-Path $destFull $normRel))
            $isRootDir = ($targetPath.TrimEnd('\') -ieq $destFull.TrimEnd('\'))
            if (-not $isRootDir -and -not $targetPath.StartsWith($destRoot, [System.StringComparison]::OrdinalIgnoreCase)) {
                throw "Blocked unsafe ZIP entry path traversal: $rawName"
            }
            if ([string]::IsNullOrEmpty($entry.Name) -or $rawName.EndsWith('/') -or $rawName.EndsWith('\')) {
                [System.IO.Directory]::CreateDirectory($targetPath) | Out-Null
                continue
            }
            $parentDir = [System.IO.Path]::GetDirectoryName($targetPath)
            if (-not [string]::IsNullOrWhiteSpace($parentDir)) {
                [System.IO.Directory]::CreateDirectory($parentDir) | Out-Null
            }
            $inStream = $entry.Open()
            try {
                $outStream = [System.IO.File]::Create($targetPath)
                try {
                    $inStream.CopyTo($outStream)
                } finally {
                    $outStream.Dispose()
                }
            } finally {
                $inStream.Dispose()
            }
        }
    } finally {
        $zip.Dispose()
    }
}

function Test-HasPackageEntry {
    param(
        [string]$Dir,
        [string]$Pkg = 'combined'
    )
    if ([string]::IsNullOrWhiteSpace($Dir)) { return $false }
    if ($Pkg -eq 'mpv') {
        return ((Test-Path -LiteralPath (Join-Path $Dir 'mpv.com') -PathType Leaf) -or
                (Test-Path -LiteralPath (Join-Path $Dir 'mpv.exe') -PathType Leaf))
    }
    return (Test-Path -LiteralPath (Join-Path $Dir 'ffmpeg.exe') -PathType Leaf)
}

function Resolve-VerifyTarget {
    param(
        [string]$Requested = '',
        [string]$Pkg = 'combined',
        [string]$ScriptRoot = $PSScriptRoot,
        [string]$LaunchDir = (Get-Location).Path
    )
    $sourcePath = ''
    $reason = ''

    if (-not [string]::IsNullOrWhiteSpace($Requested)) {
        $sourcePath = Resolve-WinPath $Requested
        $reason = 'explicit'
    } else {
        $probeDirs = @()
        if (-not [string]::IsNullOrWhiteSpace($ScriptRoot)) {
            $probeDirs += @{ Dir = (Join-Path $ScriptRoot 'releases\latest-clang-x86-64-v3'); Reason = 'script releases\latest-clang-x86-64-v3' }
            $probeDirs += @{ Dir = (Join-Path $ScriptRoot 'releases\latest-clang-x86-64');    Reason = 'script releases\latest-clang-x86-64' }
        }
        if (-not [string]::IsNullOrWhiteSpace($LaunchDir)) {
            $probeDirs += @{ Dir = $LaunchDir; Reason = 'launch working directory' }
        }
        foreach ($cand in $probeDirs) {
            if (Test-HasPackageEntry $cand.Dir $Pkg) {
                $sourcePath = Resolve-WinPath $cand.Dir
                $reason = $cand.Reason
                break
            }
        }
        if ([string]::IsNullOrWhiteSpace($sourcePath) -and -not [string]::IsNullOrWhiteSpace($env:USERPROFILE)) {
            $dl = Join-Path $env:USERPROFILE 'Downloads'
            if (Test-Path -LiteralPath $dl -PathType Container) {
                $dlCands = New-Object 'System.Collections.Generic.List[object]'
                foreach ($pat in @('ffmpeg-gpl-win64-clang-*', 'mpv-gpl-win64-clang-*', 'ffmpeg-mpv-nonfree-win64-clang-*')) {
                    foreach ($item in @(Get-ChildItem -LiteralPath $dl -Directory -Filter $pat -ErrorAction SilentlyContinue)) {
                        $dlCands.Add($item)
                    }
                }
                foreach ($d in @($dlCands | Sort-Object LastWriteTime -Descending)) {
                    if (Test-HasPackageEntry $d.FullName $Pkg) {
                        $sourcePath = Resolve-WinPath $d.FullName
                        $reason = 'Downloads'
                        break
                    }
                }
            }
        }
        if ([string]::IsNullOrWhiteSpace($sourcePath)) {
            throw "Could not auto-detect any Clang $Pkg build directory. Pass -Target <dir|zip>."
        }
    }

    if (Test-Path -LiteralPath $sourcePath -PathType Leaf) {
        if ([System.IO.Path]::GetExtension($sourcePath) -ine '.zip') {
            throw "Target file must be a .zip archive or a directory: $sourcePath"
        }
        Add-Type -AssemblyName System.IO.Compression.FileSystem
        $tempRoot = Join-Path ([System.IO.Path]::GetTempPath()) ('ffverify-' + [guid]::NewGuid().ToString('N'))
        [System.IO.Directory]::CreateDirectory($tempRoot) | Out-Null
        try {
            Expand-ZipSafe -ZipPath $sourcePath -DestinationDir $tempRoot
            $verifyDir = $tempRoot
            if (-not (Test-HasPackageEntry $verifyDir $Pkg)) {
                $subDirs = @(Get-ChildItem -LiteralPath $tempRoot -Directory -ErrorAction SilentlyContinue)
                if ($subDirs.Count -eq 1 -and (Test-HasPackageEntry $subDirs[0].FullName $Pkg)) {
                    $verifyDir = Resolve-WinPath $subDirs[0].FullName
                }
            }
            return [pscustomobject]@{
                VerifyDir      = $verifyDir
                TempRoot       = $tempRoot
                SourceType     = 'zip'
                Reason         = $reason
                OriginalTarget = $sourcePath
            }
        } catch {
            if (Test-Path -LiteralPath $tempRoot) {
                Remove-Item -LiteralPath $tempRoot -Recurse -Force -ErrorAction SilentlyContinue
            }
            throw
        }
    }

    if (Test-Path -LiteralPath $sourcePath -PathType Container) {
        return [pscustomobject]@{
            VerifyDir      = $sourcePath
            TempRoot       = ''
            SourceType     = 'dir'
            Reason         = $reason
            OriginalTarget = $sourcePath
        }
    }

    throw "Verify target does not exist: $sourcePath"
}

function Test-HasRegistration {
    param(
        [string[]]$Lines,
        [Parameter(Mandatory)][string]$Name
    )
    $pattern = '^\s*[A-Za-z.]{1,8}\s+' + [regex]::Escape($Name) + '(?:\s|$)'
    return [bool]($Lines -cmatch $pattern)
}

function Assert-Registration {
    param(
        [string[]]$Lines,
        [Parameter(Mandatory)][string]$Name,
        [Parameter(Mandatory)][string]$Category
    )
    if (-not (Test-HasRegistration -Lines $Lines -Name $Name)) {
        throw "Missing $Category '$Name' in built ffmpeg.exe."
    }
}

function Test-CuratedShadersBundle {
    param([Parameter(Mandatory)][string]$StageDir)

    $portable = Join-Path $StageDir 'portable_config'
    $mpvConf = Join-Path $portable 'mpv.conf'
    if (-not (Test-Path -LiteralPath $mpvConf -PathType Leaf)) {
        throw "Missing required starter config: $mpvConf"
    }
    $confTxt = [System.IO.File]::ReadAllText($mpvConf, (New-Object System.Text.UTF8Encoding($false))).TrimStart([char]0xFEFF)
    if ($confTxt -match '(?m)^\s*glsl-shaders\s*=') {
        throw 'portable_config\mpv.conf must stay clean (found active glsl-shaders= assignment).'
    }

    $shadersDir = Join-Path $portable 'shaders'
    if (-not (Test-Path -LiteralPath $shadersDir -PathType Container)) {
        throw "Missing curated shaders directory: $shadersDir"
    }
    if (Test-Path -LiteralPath (Join-Path $shadersDir 'PlayKit')) {
        throw 'Forbidden directory portable_config\shaders\PlayKit found in public curated-shader archive.'
    }
    if (Test-Path -LiteralPath (Join-Path $portable 'scripts\input_plus.lua')) {
        throw 'Forbidden UNLICENSED script portable_config\scripts\input_plus.lua found in public curated-shader archive.'
    }

    $glslFiles = @(Get-ChildItem -LiteralPath $shadersDir -Recurse -File -Filter '*.glsl')
    if ($glslFiles.Count -ne 25) {
        throw "Expected exactly 25 curated .glsl shaders under '$shadersDir', found $($glslFiles.Count)."
    }

    foreach ($reqRel in @('SHADERS_CATALOG.md', 'mpv-shaders-presets.conf', 'input-shaders.conf', 'shaders-lock.json')) {
        $reqPath = Join-Path $portable $reqRel
        if (-not (Test-Path -LiteralPath $reqPath -PathType Leaf)) {
            throw "Missing curated shader metadata/config file: $reqPath"
        }
    }
    foreach ($rootReq in @('Sync-MpvShaders.ps1', 'README-MPV-SHADERS.txt')) {
        $rp = Join-Path $StageDir $rootReq
        if (-not (Test-Path -LiteralPath $rp -PathType Leaf)) {
            throw "Missing curated shader helper/guide file: $rp"
        }
    }

    $shaderLicDir = Join-Path $StageDir 'LICENSES\shaders'
    $manifestPath = Join-Path $shaderLicDir 'SHADER_LICENSES_MANIFEST.md'
    if (-not (Test-Path -LiteralPath $manifestPath -PathType Leaf)) {
        throw "Missing shader licenses manifest: $manifestPath"
    }
    $licTxts = @(Get-ChildItem -LiteralPath $shaderLicDir -File -Filter '*.txt')
    if ($licTxts.Count -lt 10) {
        throw "Expected >= 10 verbatim shader license .txt files under '$shaderLicDir', found $($licTxts.Count)."
    }

    $allowedSpdx = @(
        'MIT', 'BSD-2-Clause', 'BSD-3-Clause',
        'LGPL-3.0-or-later', 'GPL-3.0-or-later', 'GPL-3.0-only',
        'ISC', 'Apache-2.0', 'Zlib'
    )
    $manifestRows = 0
    foreach ($rawLn in [System.IO.File]::ReadAllLines($manifestPath)) {
        $ln = $rawLn.Trim()
        if (-not $ln.StartsWith('|')) { continue }
        $cells = @($ln.Trim('|').Split('|') | ForEach-Object { $_.Trim() })
        if ($cells.Count -lt 5) { continue }
        if ($cells[0].StartsWith('---') -or $cells[0].StartsWith('Shader (')) { continue }
        $spdxCell = $cells[3].Trim('`', ' ')
        if ($allowedSpdx -notcontains $spdxCell) {
            throw "Disallowed or ambiguous shader SPDX license in SHADER_LICENSES_MANIFEST.md: '$spdxCell'"
        }
        $manifestRows++
    }
    if ($manifestRows -eq 0) {
        throw "No shader license table rows found in $manifestPath"
    }

    Write-Host ("  [SHADERS OK] Verified 25 curated .glsl, clean mpv.conf, 4 config/catalog files, manifest ({0} SPDX rows) + {1} license .txt files (PlayKit & input_plus excluded)" -f $manifestRows, $licTxts.Count) -ForegroundColor Green
    return [ordered]@{
        GlslCount       = $glslFiles.Count
        LicenseTxtCount = $licTxts.Count
        CleanMpvConf    = $true
    }
}

function Assert-Protocol {
    param(
        [string[]]$Lines,
        [Parameter(Mandatory)][string]$Name
    )
    $protos = @($Lines | ForEach-Object { $_.Trim() } | Where-Object { $_ -ne '' -and -not $_.EndsWith(':') })
    if ($protos -notcontains $Name) {
        throw "Missing protocol '$Name' in built ffmpeg.exe."
    }
}

function Invoke-BuildVerification {
    param([Parameter(Mandatory)][pscustomobject]$TargetInfo)

    $dir = $TargetInfo.VerifyDir
    Write-Host "==> Verifying build at: $dir (package=$Package, license=$License, source=$($TargetInfo.SourceType), resolved=$($TargetInfo.Reason))" -ForegroundColor Cyan

    $checkFfmpeg = ($Package -in @('combined', 'ffmpeg'))
    $checkMpv = ($Package -in @('combined', 'mpv')) -and (-not $NoMpv)

    # Check 1: Required executables, PE32+, GUARD_CF, Direct Import DLL audit, SHA-256
    $requiredBins = @()
    if ($checkFfmpeg) {
        $requiredBins += @('ffmpeg.exe', 'ffprobe.exe', 'ffplay.exe')
    }
    if ($checkMpv) {
        $requiredBins += @('mpv.exe', 'mpv.com')
    }
    if ($requiredBins.Count -eq 0) {
        throw 'No executables selected to verify (-Package mpv with -NoMpv).'
    }
    foreach ($name in $requiredBins) {
        $p = Join-Path $dir $name
        if (-not [System.IO.File]::Exists($p)) {
            throw "Missing required executable: $p"
        }
    }

    $peReport = [ordered]@{}
    $hashes = [ordered]@{}
    foreach ($name in $requiredBins) {
        $p = Join-Path $dir $name
        $pe = Get-PeInfo -File $p
        if ($pe.Machine -ne 0x8664 -or $pe.Magic -ne 0x020B) {
            throw "$name is not a Windows x64 PE32+ executable (Machine=0x$($pe.Machine.ToString('X4')), Magic=0x$($pe.Magic.ToString('X4')))."
        }
        if (-not $AllowNoCfg -and ($pe.SecurityFlags -notcontains 'GUARD_CF')) {
            throw "$name is missing GUARD_CF (0x4000) in DllCharacteristics (0x$($pe.DllCharacteristics.ToString('X4'))). Pass -AllowNoCfg if built with -NoCfg."
        }
        $allowOpenClEffective = ($AllowOpenCL -or (-not $AllowNoWave3))
        $badImports = @(foreach ($dll in $pe.Direct) {
            if (-not (Test-SystemImport -Name $dll -AllowOpenCL:$allowOpenClEffective)) { $dll }
        })
        if ($badImports.Count -gt 0) {
            throw "$name directly imports non-system DLL(s): $($badImports -join ', ')"
        }
        $hash = (Get-FileHash -LiteralPath $p -Algorithm SHA256).Hash.ToUpperInvariant()
        $hashes[$name] = $hash
        $peReport[$name] = [ordered]@{
            DllCharacteristics = ('0x{0:X4}' -f $pe.DllCharacteristics)
            SecurityFlags      = $pe.SecurityFlags
            DirectImportsCount = $pe.Direct.Count
            DelayImportsCount  = $pe.Delay.Count
            DirectImports      = $pe.Direct
        }
        Write-Host ("  [PE OK] {0,-11} Flags=[{1}] Imports={2} SHA256={3}" -f $name, ($pe.SecurityFlags -join ', '), $pe.Direct.Count, $hash.Substring(0, 12))
    }

    $sumsFile = Join-Path $dir 'SHA256SUMS.txt'
    $sumsChecked = 0
    if ([System.IO.File]::Exists($sumsFile)) {
        $sumLines = [System.IO.File]::ReadAllLines($sumsFile)
        foreach ($line in $sumLines) {
            if ($line -match '^\s*([A-Fa-f0-9]{64})\s+\*?(.+?)\s*$') {
                $expectedHash = $Matches[1].ToUpperInvariant()
                $relName = $Matches[2].Trim() -replace '^\.[\\/]', ''
                $baseName = [System.IO.Path]::GetFileName($relName)
                if ($hashes.Contains($baseName)) {
                    if ($hashes[$baseName] -ne $expectedHash) {
                        throw "SHA256SUMS.txt mismatch for ${baseName}: expected $expectedHash, got $($hashes[$baseName])"
                    }
                    $sumsChecked++
                }
            }
        }
        Write-Host "  [HASH OK] Verified $sumsChecked binary hash(es) against SHA256SUMS.txt" -ForegroundColor Green
    }

    if ($License -eq 'gpl' -and $Package -in @('ffmpeg', 'mpv')) {
        foreach ($reqDoc in @('LICENSE.txt', 'THIRD_PARTY_LICENSES.md', 'revisions.json')) {
            $docPath = Join-Path $dir $reqDoc
            if (-not (Test-Path -LiteralPath $docPath -PathType Leaf) -or (Get-Item -LiteralPath $docPath).Length -eq 0) {
                throw "Missing required GPLv3 distribution notice/metadata file: $docPath"
            }
        }
        $licPath = Join-Path $dir 'LICENSE.txt'
        $licTxt = [System.IO.File]::ReadAllText($licPath, (New-Object System.Text.UTF8Encoding($false)))
        $hasGpl3 = ($licTxt.IndexOf('GNU GENERAL PUBLIC LICENSE', [System.StringComparison]::Ordinal) -ge 0) -and
                   ($licTxt.IndexOf('Version 3, 29 June 2007', [System.StringComparison]::Ordinal) -ge 0)
        $hasMit = ($licTxt.IndexOf('Permission is hereby granted, free of charge', [System.StringComparison]::Ordinal) -ge 0) -or
                  ($licTxt -match '(?m)^\s*MIT License\s*$')
        if (-not $hasGpl3 -or $hasMit) {
            throw "LICENSE.txt in GPLv3 archive ($dir) must contain full GNU GPLv3 text, not MIT or another license."
        }
    }

    # Checks 2-4: FFmpeg CLI / buildconf / registrations / smoke tests
    $versions = [ordered]@{}
    $compilerInfo = ''
    $smokeResults = [ordered]@{}
    $requiredFlagsOk = $true
    $registrationsOk = $true
    $hasX264_10Bit = $checkFfmpeg
    if ($checkFfmpeg) {
        foreach ($tool in @('ffmpeg', 'ffprobe', 'ffplay')) {
            $exePath = Join-Path $dir "$tool.exe"
            $res = Invoke-CleanCli -File $exePath -Arguments @('-hide_banner', '-version')
            if ($res.Code -ne 0) {
                throw "$tool.exe -version failed with exit code $($res.Code)."
            }
            $joined = $res.Lines -join "`n"
            if ($joined -notmatch ("(?m)^" + [regex]::Escape($tool) + '\s+version\s+(\S+)')) {
                throw "Unexpected -version output from $tool.exe."
            }
            $versions[$tool] = $Matches[1]
            if ($tool -eq 'ffmpeg' -and $joined -match '(?m)^(built with .+)$') {
                $compilerInfo = $Matches[1].Trim()
            }
        }
        if (@($versions.Values | Sort-Object -Unique).Count -ne 1) {
            throw "Version mismatch across ffmpeg/ffprobe/ffplay: $($versions | ConvertTo-Json -Compress)"
        }
        Write-Host "  [CLI OK] Version=$($versions.ffmpeg) | $compilerInfo"

        $ffExe = Join-Path $dir 'ffmpeg.exe'
        $probeExe = Join-Path $dir 'ffprobe.exe'
        $bcRes = Invoke-CleanCli -File $ffExe -Arguments @('-hide_banner', '-buildconf')
        if ($bcRes.Code -ne 0) {
            throw "ffmpeg.exe -buildconf failed with exit code $($bcRes.Code)."
        }
        $flagsText = $bcRes.Lines -join ' '

        if ($License -eq 'gpl') {
            $forbiddenFlags = @(
                '--enable-nonfree', '--enable-libfdk-aac', '--enable-libfdk-xhe-aac', '--enable-libmpeghdec',
                '--enable-libnpp', '--enable-cuda-nvcc', '--enable-decklink', '--enable-libndi-newtek'
            )
            $leakedFlags = @(foreach ($bf in $forbiddenFlags) {
                if ($flagsText -match ('(?<!\S)' + [regex]::Escape($bf) + '(?!\S)')) { $bf }
            })
            if ($leakedFlags.Count -gt 0) {
                throw "GPL license leak detected in ffmpeg -buildconf: $($leakedFlags -join ', ')"
            }
        }

        $requiredFlags = @(
            '--enable-gpl', '--enable-version3',
            '--enable-libx264', '--enable-libx265', '--enable-libsvtav1', '--enable-libaom', '--enable-libdav1d', '--enable-librav1e',
            '--enable-libvvenc', '--enable-libvvdec', '--enable-liboapv', '--enable-libxeve', '--enable-libxevd',
            '--enable-libsvtjpegxs', '--enable-libkvazaar', '--enable-libopenh264', '--enable-liblc3', '--enable-libopenjpeg',
            '--enable-libaribcaption', '--enable-libaribb24', '--enable-libplacebo',
            '--enable-avisynth', '--enable-vapoursynth', '--enable-amf', '--enable-libvpl', '--enable-nvenc', '--enable-nvdec', '--enable-cuda-llvm'
        )
        if ($License -eq 'nonfree') {
            $requiredFlags += @('--enable-nonfree', '--enable-libfdk-aac', '--enable-libfdk-xhe-aac', '--enable-libmpeghdec')
        }
        if (-not $AllowNoLto) {
            $requiredFlags += '--enable-lto=thin'
        }
        if (-not $AllowNoVmaf) {
            $requiredFlags += '--enable-libvmaf'
        }
        if (-not $AllowNoWave3) {
            $requiredFlags += @(
                '--enable-gmp', '--enable-libcurl', '--enable-frei0r', '--enable-ladspa',
                '--enable-opencl', '--enable-libvidstab', '--enable-libqrencode', '--enable-libquirc',
                '--enable-chromaprint', '--enable-librist', '--enable-libzmq', '--enable-librabbitmq',
                '--enable-libcaca', '--enable-libcdio', '--enable-libflite', '--enable-lv2',
                '--enable-cairo', '--enable-liblensfun'
            )
            if (-not $AllowNoLibrsvg)     { $requiredFlags += '--enable-librsvg' }
            if (-not $AllowNoOpenColorIO) { $requiredFlags += '--enable-libopencolorio' }
            if (-not $AllowNoWhisper)     { $requiredFlags += '--enable-whisper' }
        }
        $missingFlags = @(foreach ($flag in $requiredFlags) {
            if ($flagsText -notmatch ('(?<!\S)' + [regex]::Escape($flag) + '(?!\S)')) { $flag }
        })
        if ($missingFlags.Count -gt 0) {
            throw "Missing expected configure flag(s) in ffmpeg -buildconf: $($missingFlags -join ', ')"
        }
        $waveTag = if ($AllowNoWave3) { 'Wave1+2' } else { 'Wave1+2+3' }
        Write-Host "  [CONF OK] All $($requiredFlags.Count) required $License/$waveTag/LTO configure flags present"

        # Check 3: Encoder / Decoder / Filter / Muxer / Device / Protocol / Hwaccel registration + x264 10-bit pixel formats
        $encLines   = (Invoke-CleanCli -File $ffExe -Arguments @('-hide_banner', '-encoders')).Lines
        $decLines   = (Invoke-CleanCli -File $ffExe -Arguments @('-hide_banner', '-decoders')).Lines
        $hwLines    = (Invoke-CleanCli -File $ffExe -Arguments @('-hide_banner', '-hwaccels')).Lines
        $fltLines   = (Invoke-CleanCli -File $ffExe -Arguments @('-hide_banner', '-filters')).Lines
        $muxLines   = if (-not $AllowNoWave3) { (Invoke-CleanCli -File $ffExe -Arguments @('-hide_banner', '-muxers')).Lines } else { @() }
        $devLines   = if (-not $AllowNoWave3) { (Invoke-CleanCli -File $ffExe -Arguments @('-hide_banner', '-devices')).Lines } else { @() }
        $protoLines = if (-not $AllowNoWave3) { (Invoke-CleanCli -File $ffExe -Arguments @('-hide_banner', '-protocols')).Lines } else { @() }

        if ($License -eq 'gpl') {
            foreach ($badEnc in @('libfdk_aac', 'libfdk_xhe_aac')) {
                if (Test-HasRegistration -Lines $encLines -Name $badEnc) {
                    throw "GPL license leak: forbidden non-free encoder '$badEnc' is registered!"
                }
            }
            if (Test-HasRegistration -Lines $decLines -Name 'libmpeghdec') {
                throw "GPL license leak: forbidden non-free decoder 'libmpeghdec' is registered!"
            }
        }

        $reqEncoders = @(
            'libx264', 'libx265', 'libsvtav1', 'librav1e',
            'libvvenc', 'liboapv', 'libxeve', 'libsvtjpegxs', 'libkvazaar', 'libopenh264',
            'liblc3', 'libtwolame', 'libshine', 'libcodec2', 'libilbc'
        )
        if ($License -eq 'nonfree') {
            $reqEncoders = @('libfdk_aac', 'libfdk_xhe_aac') + $reqEncoders
        }
        foreach ($e in $reqEncoders) { Assert-Registration -Lines $encLines -Name $e -Category 'encoder' }

        $x264HelpRes = Invoke-CleanCli -File $ffExe -Arguments @('-hide_banner', '-h', 'encoder=libx264')
        if ($x264HelpRes.Code -ne 0 -or (($x264HelpRes.Lines -join ' ') -notmatch '\byuv444p10le\b')) {
            throw 'libx264 encoder does not advertise 10-bit yuv444p10le support (--bit-depth=all missing).'
        }

        $reqDecoders = @(
            'libvvdec', 'libxevd', 'libsvtjpegxs', 'libaribcaption', 'libaribb24', 'libcodec2', 'libilbc'
        )
        if ($License -eq 'nonfree') {
            $reqDecoders += 'libmpeghdec'
        }
        foreach ($d in $reqDecoders) { Assert-Registration -Lines $decLines -Name $d -Category 'decoder' }

        if (-not $AllowNoVmaf) {
            Assert-Registration -Lines $fltLines -Name 'libvmaf' -Category 'filter'
        }

        if (-not $AllowNoWave3) {
            foreach ($wf in @('flite', 'qrencode', 'quirc', 'lensfun', 'vidstabdetect', 'vidstabtransform', 'frei0r', 'ladspa', 'lv2', 'drawvg')) {
                Assert-Registration -Lines $fltLines -Name $wf -Category 'filter'
            }
            if (-not $AllowNoOpenColorIO) { Assert-Registration -Lines $fltLines -Name 'ocio' -Category 'filter' }
            if (-not $AllowNoWhisper)     { Assert-Registration -Lines $fltLines -Name 'whisper' -Category 'filter' }
            if (-not $AllowNoLibrsvg)     { Assert-Registration -Lines $decLines -Name 'librsvg' -Category 'decoder' }
            Assert-Registration -Lines $muxLines -Name 'chromaprint' -Category 'muxer'
            foreach ($wd in @('libcdio', 'caca')) {
                Assert-Registration -Lines $devLines -Name $wd -Category 'device'
            }
            foreach ($wp in @('rist', 'zmq', 'amqp')) {
                Assert-Protocol -Lines $protoLines -Name $wp
            }
        }

        $reqHwaccels = @('d3d11va', 'd3d12va', 'dxva2', 'cuda', 'qsv', 'vulkan', 'amf')
        if (-not $AllowNoWave3) {
            $reqHwaccels += 'opencl'
        }
        $hwJoined = ($hwLines | ForEach-Object { $_.Trim() }) -join ' '
        foreach ($hw in $reqHwaccels) {
            if ($hwJoined -notmatch ('\b' + [regex]::Escape($hw) + '\b')) {
                throw "Missing hwaccel '$hw' in ffmpeg -hwaccels."
            }
        }
        $vmafTag = if ($AllowNoVmaf) { 'skipped' } else { 'libvmaf' }
        $wave3Status = if ($AllowNoWave3) { 'skipped' } else { 'OK' }
        Write-Host ("  [REG OK] Encoders={0} (x264-10bit=OK), Decoders={1}, Filter={2}, Wave3={3}, Hwaccels={4} verified" -f $reqEncoders.Count, $reqDecoders.Count, $vmafTag, $wave3Status, $reqHwaccels.Count)

        # Check 4: Synthetic lavfi runtime smoke tests
        if (-not $SkipSmokeTests) {
            $smokeDir = Join-Path ([System.IO.Path]::GetTempPath()) ('ffsmoke-' + [guid]::NewGuid().ToString('N'))
            [System.IO.Directory]::CreateDirectory($smokeDir) | Out-Null
            try {
                $aacCodec = if ($License -eq 'nonfree') { 'libfdk_aac' } else { 'aac' }
                $aacFileName = if ($License -eq 'nonfree') { 'fdk_smoke.m4a' } else { 'aac_smoke.m4a' }
                $aacResultKey = if ($License -eq 'nonfree') { 'fdk_aac_roundtrip' } else { 'aac_roundtrip' }
                $m4aFile = Join-Path $smokeDir $aacFileName
                $rEnc = Invoke-CleanCli -File $ffExe -Arguments @('-nostdin', '-v', 'error', '-f', 'lavfi', '-i', 'sine=frequency=1000:sample_rate=48000:duration=0.25', '-c:a', $aacCodec, '-b:a', '96k', $m4aFile) -WorkingDirectory $smokeDir
                if ($rEnc.Code -ne 0) { throw "$aacCodec encode failed ($($rEnc.Code)): $($rEnc.Lines -join ' ')" }

                $rProbe = Invoke-CleanCli -File $probeExe -Arguments @('-v', 'error', '-select_streams', 'a:0', '-count_packets', '-show_entries', 'stream=codec_name,nb_read_packets', '-of', 'json', $m4aFile) -WorkingDirectory $smokeDir
                if ($rProbe.Code -ne 0) { throw "ffprobe failed ($($rProbe.Code)): $($rProbe.Lines -join ' ')" }
                $probeJson = $rProbe.StdOut | ConvertFrom-Json
                if (@($probeJson.streams).Count -ne 1 -or $probeJson.streams[0].codec_name -ne 'aac' -or [int]$probeJson.streams[0].nb_read_packets -lt 1) {
                    throw "ffprobe validation failed on $aacFileName output: $($rProbe.StdOut)"
                }

                $rDec = Invoke-CleanCli -File $ffExe -Arguments @('-nostdin', '-v', 'error', '-xerror', '-i', $m4aFile, '-map', '0:a:0', '-f', 'null', '-') -WorkingDirectory $smokeDir
                if ($rDec.Code -ne 0) { throw "$aacCodec decode verification failed ($($rDec.Code)): $($rDec.Lines -join ' ')" }
                $smokeResults[$aacResultKey] = "PASS (packets=$($probeJson.streams[0].nb_read_packets))"

                $x265Pix = if ($NoX265_12Bit) { 'yuv420p' } else { 'yuv420p12le' }
                $c2File = Join-Path $smokeDir 'smoke.c2'
                $matrix = @(
                    @{ Name = 'x264';       Args = @('-nostdin', '-v', 'error', '-f', 'lavfi', '-i', 'testsrc2=s=320x240:d=0.5', '-c:v', 'libx264', '-f', 'null', '-') },
                    @{ Name = 'x264_10bit'; Args = @('-nostdin', '-v', 'error', '-f', 'lavfi', '-i', 'testsrc2=s=320x240:d=0.5', '-pix_fmt', 'yuv444p10le', '-c:v', 'libx264', '-f', 'null', '-') },
                    @{ Name = 'x265';       Args = @('-nostdin', '-v', 'error', '-f', 'lavfi', '-i', 'testsrc2=s=320x240:d=0.5', '-pix_fmt', $x265Pix, '-c:v', 'libx265', '-f', 'null', '-') },
                    @{ Name = 'svtav1';     Args = @('-nostdin', '-v', 'error', '-f', 'lavfi', '-i', 'testsrc2=s=320x240:d=0.5', '-c:v', 'libsvtav1', '-f', 'null', '-') },
                    @{ Name = 'rav1e';      Args = @('-nostdin', '-v', 'error', '-f', 'lavfi', '-i', 'testsrc2=s=320x240:d=0.5', '-c:v', 'librav1e', '-speed', '10', '-f', 'null', '-') },
                    @{ Name = 'twolame';    Args = @('-nostdin', '-v', 'error', '-f', 'lavfi', '-i', 'sine=f=440:d=0.5', '-c:a', 'libtwolame', '-f', 'null', '-') },
                    @{ Name = 'speex';      Args = @('-nostdin', '-v', 'error', '-f', 'lavfi', '-i', 'sine=f=440:r=16000:d=0.5', '-c:a', 'libspeex', '-f', 'null', '-') },
                    @{ Name = 'codec2';     Args = @('-nostdin', '-v', 'error', '-f', 'lavfi', '-i', 'sine=f=440:r=8000:d=0.5', '-c:a', 'libcodec2', '-f', 'codec2', $c2File) },
                    @{ Name = 'ilbc';       Args = @('-nostdin', '-v', 'error', '-f', 'lavfi', '-i', 'sine=f=440:r=8000:d=0.5', '-c:a', 'libilbc', '-f', 'null', '-') }
                )
                if (-not $AllowNoVmaf) {
                    $matrix += @{
                        Name = 'libvmaf_builtin'
                        Args = @('-nostdin', '-v', 'error', '-f', 'lavfi', '-i', 'testsrc2=s=320x240:d=0.2', '-f', 'lavfi', '-i', 'testsrc2=s=320x240:d=0.2', '-lavfi', '[0:v][1:v]libvmaf=model=version=vmaf_v0.6.1', '-f', 'null', '-')
                    }
                }
                if (-not $AllowNoWave3) {
                    $matrix += @(
                        @{ Name = 'wave3_flite';          Args = @('-nostdin', '-v', 'error', '-f', 'lavfi', '-i', 'flite=text=test:voice=slt', '-t', '0.2', '-f', 'null', '-') },
                        @{ Name = 'wave3_drawvg';         Args = @('-nostdin', '-v', 'error', '-f', 'lavfi', '-i', 'testsrc2=s=160x120:d=0.1', '-vf', "drawvg='moveto 10 10 lineto 100 100 stroke'", '-f', 'null', '-') },
                        @{ Name = 'wave3_qrencode_quirc'; Args = @('-nostdin', '-v', 'error', '-f', 'lavfi', '-i', 'qrencodesrc=text=test', '-t', '0.1', '-vf', 'quirc', '-f', 'null', '-') },
                        @{ Name = 'wave3_vidstab';        Args = @('-nostdin', '-v', 'error', '-f', 'lavfi', '-i', 'testsrc2=s=160x120:d=0.2', '-vf', 'vidstabdetect=result=vidstab.trf', '-f', 'null', '-') },
                        @{ Name = 'wave3_chromaprint';    Args = @('-nostdin', '-v', 'error', '-f', 'lavfi', '-i', 'sine=f=440:d=3.0', '-f', 'chromaprint', '-') }
                    )
                }
                foreach ($item in $matrix) {
                    $r = Invoke-CleanCli -File $ffExe -Arguments $item.Args -TimeoutMs 180000 -WorkingDirectory $smokeDir
                    if ($r.Code -ne 0) {
                        throw "Smoke test '$($item.Name)' failed with exit $($r.Code): $($r.Lines -join ' ')"
                    }
                    $smokeResults[$item.Name] = 'PASS'
                }
                Write-Host ("  [SMOKE OK] Passed $($smokeResults.Count) lavfi encode/decode checks (x265=$x265Pix)") -ForegroundColor Green
            } finally {
                if (Test-Path -LiteralPath $smokeDir) {
                    Remove-Item -LiteralPath $smokeDir -Recurse -Force -ErrorAction SilentlyContinue
                }
            }
        } else {
            $smokeResults['status'] = 'SKIPPED (-SkipSmokeTests)'
            Write-Host '  [SMOKE SKIPPED] Skipped lavfi runtime tests per -SkipSmokeTests' -ForegroundColor Yellow
        }
    } else {
        Write-Host '  [FFMPEG SKIPPED] Skipped FFmpeg checks per -Package mpv' -ForegroundColor Yellow
    }

    # Check 5: Portable mpv CLI check (+ optional curated shaders check)
    $mpvInfo = [ordered]@{ Verified = $false }
    $shadersInfo = $null
    if ($checkMpv) {
        $mpvCom = Join-Path $dir 'mpv.com'
        $mv = Invoke-CleanCli -File $mpvCom -Arguments @('--no-config', '--version')
        if ($mv.Code -ne 0 -or $mv.Lines.Count -lt 1) {
            throw "mpv.com --version failed with exit code $($mv.Code)."
        }
        $mVo = Invoke-CleanCli -File $mpvCom -Arguments @('--no-config', '--vo=help')
        if ($mVo.Code -ne 0 -or ($mVo.Lines -join "`n") -notmatch '\bgpu-next\b') {
            throw 'mpv.com lacks gpu-next video output.'
        }
        $mHw = Invoke-CleanCli -File $mpvCom -Arguments @('--no-config', '--hwdec=help')
        $hwStr = $mHw.Lines -join "`n"
        if ($mHw.Code -ne 0 -or $hwStr -notmatch '\bd3d11va\b' -or $hwStr -notmatch '\bvulkan\b') {
            throw 'mpv.com lacks d3d11va or vulkan hwdec support.'
        }
        $hasCfg = [System.IO.File]::Exists((Join-Path $dir 'portable_config\mpv.conf'))
        $mpvInfo = [ordered]@{
            Verified       = $true
            Version        = $mv.Lines[0].Trim()
            HasGpuNext     = $true
            HasD3D11Vulkan = $true
            HasStarterConf = $hasCfg
        }
        Write-Host "  [MPV OK] $($mpvInfo.Version) | vo=gpu-next | hwdec=d3d11va+vulkan | portable_config=$hasCfg" -ForegroundColor Green
        if ($ExpectCuratedShaders) {
            $shadersInfo = Test-CuratedShadersBundle -StageDir $dir
        }
    } else {
        Write-Host '  [MPV SKIPPED] Skipped mpv checks per -NoMpv' -ForegroundColor Yellow
    }

    $report = [ordered]@{
        SchemaVersion   = 'clang-windows-verify/2'
        VerifiedAtUtc   = [DateTime]::UtcNow.ToString('o')
        Package         = $Package
        License         = $License
        TargetSource    = $TargetInfo.OriginalTarget
        TargetType      = $TargetInfo.SourceType
        ResolveReason   = $TargetInfo.Reason
        Compiler        = $compilerInfo
        Versions        = $versions
        SHA256          = $hashes
        PE              = $peReport
        RequiredFlagsOk = $requiredFlagsOk
        RegistrationsOk = $registrationsOk
        HasX264_10Bit   = $hasX264_10Bit
        HasLibvmaf      = if ($checkFfmpeg) { (-not $AllowNoVmaf) } else { $null }
        HasWave3Parity  = if ($checkFfmpeg) { (-not $AllowNoWave3) } else { $null }
        HasWhisper      = if ($checkFfmpeg) { ((-not $AllowNoWave3) -and (-not $AllowNoWhisper)) } else { $null }
        HasLibrsvg      = if ($checkFfmpeg) { ((-not $AllowNoWave3) -and (-not $AllowNoLibrsvg)) } else { $null }
        HasOpenColorIO  = if ($checkFfmpeg) { ((-not $AllowNoWave3) -and (-not $AllowNoOpenColorIO)) } else { $null }
        CuratedShaders  = $shadersInfo
        SmokeTests      = $smokeResults
        Mpv             = $mpvInfo
    }

    $effectiveReportPath = ''
    if (-not $NoReport) {
        if (-not [string]::IsNullOrWhiteSpace($ReportPath)) {
            $effectiveReportPath = Resolve-WinPath $ReportPath
        } elseif ($TargetInfo.SourceType -eq 'dir') {
            $effectiveReportPath = Join-Path $dir 'windows-verify-report.json'
        }
    }
    if (-not [string]::IsNullOrWhiteSpace($effectiveReportPath)) {
        $parentDir = [System.IO.Path]::GetDirectoryName($effectiveReportPath)
        if (-not [string]::IsNullOrWhiteSpace($parentDir)) {
            [System.IO.Directory]::CreateDirectory($parentDir) | Out-Null
        }
        $json = $report | ConvertTo-Json -Depth 8
        [System.IO.File]::WriteAllText($effectiveReportPath, $json, (New-Object System.Text.UTF8Encoding($false)))
        Write-Host "  [REPORT] Wrote $effectiveReportPath" -ForegroundColor Cyan
    }

    $summaryId = if ($versions.Contains('ffmpeg')) { $versions['ffmpeg'] } else { $mpvInfo.Version }
    Write-Host "==> ALL WINDOWS VERIFICATION CHECKS PASSED ($summaryId)" -ForegroundColor Green
}

$targetInfo = $null
try {
    $targetInfo = Resolve-VerifyTarget -Requested $Target -Pkg $Package
    Invoke-BuildVerification -TargetInfo $targetInfo
} finally {
    if ($null -ne $targetInfo -and -not [string]::IsNullOrWhiteSpace($targetInfo.TempRoot) -and (Test-Path -LiteralPath $targetInfo.TempRoot)) {
        Remove-Item -LiteralPath $targetInfo.TempRoot -Recurse -Force -ErrorAction SilentlyContinue
    }
}

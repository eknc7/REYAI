<#
.SYNOPSIS
    REYAI Tek Tikla Windows Kurulum Betigi.
.DESCRIPTION
    1. Python 3.10+ kontrolu yapar ve proje icinde .venv sanal ortamini olusturur.
    2. .venv\Scripts\pip.exe install -r requirements.txt ile tum paketleri kurar.
    3. bin\llama-server.exe yoksa GitHub ggml-org/llama.cpp uzerinden GPU'ya uygun
       CUDA 12.x (NVIDIA varsa) veya Vulkan/CPU surumunu otomatik indirip bin\ icine cikarir.
    4. create_shortcut.ps1 ile Masaustu ve Baslat Menusu REYAI kisayollarini olusturur.
#>
[CmdletBinding()]
param(
    [switch]$SkipLlamaDownload,
    [switch]$SkipShortcut,
    [switch]$NoPrompt
)

$ErrorActionPreference = "Stop"
$ProjectRoot = $PSScriptRoot
Set-Location -LiteralPath $ProjectRoot

Write-Host "============================================================" -ForegroundColor Cyan
Write-Host "  REYAI - %100 Yerel Yapay Zeka Asistani Kurulum Sihirbazi  " -ForegroundColor Cyan
Write-Host "============================================================" -ForegroundColor Cyan

# 1. Python 3.10+ kontrolu
function Find-Python310 {
    $candidates = @()
    $pyLauncher = Get-Command py -ErrorAction SilentlyContinue
    if ($pyLauncher) {
        foreach ($ver in @("-3.13", "-3.12", "-3.11", "-3.10", "-3")) {
            $candidates += ,@($pyLauncher.Source, @($ver))
        }
    }
    $pyCmd = Get-Command python -ErrorAction SilentlyContinue
    if ($pyCmd) {
        $candidates += ,@($pyCmd.Source, @())
    }
    foreach ($entry in $candidates) {
        $exe = $entry[0]
        $pre = $entry[1]
        try {
            $verStr = (& $exe @pre -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')" 2>$null).Trim()
            if ($verStr -match '^(\d+)\.(\d+)$') {
                $maj = [int]$Matches[1]
                $min = [int]$Matches[2]
                if ($maj -gt 3 -or ($maj -eq 3 -and $min -ge 10)) {
                    return @{ Exe = $exe; Args = $pre; Version = $verStr }
                }
            }
        } catch {
            continue
        }
    }
    return $null
}

Write-Host "`n[1/4] Python 3.10+ kontrol ediliyor..." -ForegroundColor Yellow
$pyInfo = Find-Python310
if ($null -eq $pyInfo) {
    Write-Error "Python 3.10 veya uzeri bulunamadi! Lutfen https://www.python.org/downloads/ adresinden Python 3.11+ yukleyin ve 'Add Python to PATH' secenegini isaretleyin."
    exit 1
}
Write-Host "[OK] Python $($pyInfo.Version) bulundu ($($pyInfo.Exe))." -ForegroundColor Green

# 2. Proje ici .venv sanal ortami ve pip bagimliliklari
$VenvDir = Join-Path $ProjectRoot ".venv"
$VenvPython = Join-Path $VenvDir "Scripts\python.exe"
$VenvPip = Join-Path $VenvDir "Scripts\pip.exe"

if (-not (Test-Path -LiteralPath $VenvPython)) {
    Write-Host "`n[2/4] Proje icinde .venv sanal ortami olusturuluyor..." -ForegroundColor Yellow
    & $pyInfo.Exe @($pyInfo.Args) -m venv $VenvDir
    if ($LASTEXITCODE -ne 0) { throw ".venv olusturulamadi." }
} else {
    Write-Host "`n[2/4] Mevcut .venv sanal ortami kullaniliyor." -ForegroundColor Green
}

$ReqFile = Join-Path $ProjectRoot "requirements.txt"
if (-not (Test-Path -LiteralPath $ReqFile)) {
    throw "requirements.txt bulunamadi: $ReqFile"
}
Write-Host "     Python paketleri kuruluyor (pip install -r requirements.txt)..." -ForegroundColor Gray
& $VenvPython -m pip install --upgrade pip --quiet
& $VenvPip install -r $ReqFile
if ($LASTEXITCODE -ne 0) { throw "Python paketleri kurulurken hata olustu." }
Write-Host "[OK] Tum Python bagimliliklari kuruldu." -ForegroundColor Green

# 3. Gomulu llama-server.exe otomatik indirme (CUDA 12.x veya Vulkan/CPU)
$BinDir = Join-Path $ProjectRoot "bin"
New-Item -ItemType Directory -Force -Path $BinDir | Out-Null
$LlamaExe = Join-Path $BinDir "llama-server.exe"

function Test-NvidiaGpu {
    $nvSmi = Get-Command nvidia-smi -ErrorAction SilentlyContinue
    if ($nvSmi) {
        try {
            & $nvSmi.Source --query-gpu=name --format=csv,noheader 2>$null | Out-Null
            if ($LASTEXITCODE -eq 0) { return $true }
        } catch {}
    }
    try {
        $gpus = Get-CimInstance Win32_VideoController -ErrorAction SilentlyContinue
        foreach ($g in $gpus) {
            if ($g.Name -match "NVIDIA") { return $true }
        }
    } catch {}
    return $false
}

function Expand-LlamaZipToBin {
    param([string]$ZipPath, [string]$DestBin)
    $tmpExtract = Join-Path ([System.IO.Path]::GetTempPath()) ("reyai_llama_" + [guid]::NewGuid().ToString("N"))
    try {
        Expand-Archive -LiteralPath $ZipPath -DestinationPath $tmpExtract -Force
        Get-ChildItem -Path $tmpExtract -Recurse -File | Where-Object {
            $_.Extension -in @(".exe", ".dll")
        } | ForEach-Object {
            Copy-Item -LiteralPath $_.FullName -Destination (Join-Path $DestBin $_.Name) -Force
        }
    } finally {
        Remove-Item -LiteralPath $tmpExtract -Recurse -Force -ErrorAction SilentlyContinue
    }
}

Write-Host "`n[3/4] Gomulu llama-server motoru kontrol ediliyor..." -ForegroundColor Yellow
if (Test-Path -LiteralPath $LlamaExe) {
    Write-Host "[OK] bin\llama-server.exe zaten kurulu." -ForegroundColor Green
} elseif ($SkipLlamaDownload) {
    Write-Host "[ATLANDI] -SkipLlamaDownload belirtildi." -ForegroundColor Gray
} else {
    $hasNvidia = Test-NvidiaGpu
    Write-Host ("     Algilanan donanim: " + ($(if ($hasNvidia) { "NVIDIA GPU (CUDA 12.x surumu aranacak)" } else { "Standart GPU/CPU (Vulkan/CPU surumu aranacak)" }))) -ForegroundColor Gray
    try {
        [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
        $headers = @{ "User-Agent" = "REYAI-Installer/1.0"; "Accept" = "application/vnd.github+json" }
        $release = Invoke-RestMethod -Uri "https://api.github.com/repos/ggml-org/llama.cpp/releases/latest" -Headers $headers -TimeoutSec 30
        $assets = @($release.assets)

        $primaryAsset = $null
        $cudartAsset = $null
        if ($hasNvidia) {
            $primaryAsset = $assets | Where-Object { $_.name -match 'llama-.*-bin-win-cuda-12\..*-x64\.zip$' } | Select-Object -First 1
            if (-not $primaryAsset) {
                $primaryAsset = $assets | Where-Object { $_.name -match 'llama-.*-bin-win-cuda-cu12.*-x64\.zip$' } | Select-Object -First 1
            }
            if ($primaryAsset) {
                $cudartAsset = $assets | Where-Object { $_.name -match 'cudart-llama-bin-win-cuda-12\..*-x64\.zip$' } | Select-Object -First 1
                if (-not $cudartAsset) {
                    $cudartAsset = $assets | Where-Object { $_.name -match 'cudart-llama-bin-win-cuda-cu12.*-x64\.zip$' } | Select-Object -First 1
                }
            }
        }
        if (-not $primaryAsset) {
            $primaryAsset = $assets | Where-Object { $_.name -match 'llama-.*-bin-win-vulkan-x64\.zip$' } | Select-Object -First 1
        }
        if (-not $primaryAsset) {
            $primaryAsset = $assets | Where-Object { $_.name -match 'llama-.*-bin-win-cpu-x64\.zip$' } | Select-Object -First 1
        }
        if (-not $primaryAsset) {
            $primaryAsset = $assets | Where-Object { $_.name -match 'llama-.*-bin-win-.*x64\.zip$' -and $_.name -notmatch 'cudart' } | Select-Object -First 1
        }

        if ($null -eq $primaryAsset) {
            Write-Warning "GitHub surumunde uygun Windows x64 llama.cpp paketi bulunamadi. Daha sonra bin\llama-server.exe ekleyebilirsiniz."
        } else {
            $zipTmp = Join-Path ([System.IO.Path]::GetTempPath()) $primaryAsset.name
            Write-Host "     Indiriliyor: $($primaryAsset.name)..." -ForegroundColor Gray
            Invoke-WebRequest -Uri $primaryAsset.browser_download_url -OutFile $zipTmp -Headers $headers -UseBasicParsing
            Expand-LlamaZipToBin -ZipPath $zipTmp -DestBin $BinDir
            Remove-Item -LiteralPath $zipTmp -Force -ErrorAction SilentlyContinue

            if ($cudartAsset) {
                $cudaTmp = Join-Path ([System.IO.Path]::GetTempPath()) $cudartAsset.name
                Write-Host "     CUDA calisma zamani indiriliyor: $($cudartAsset.name)..." -ForegroundColor Gray
                Invoke-WebRequest -Uri $cudartAsset.browser_download_url -OutFile $cudaTmp -Headers $headers -UseBasicParsing
                Expand-LlamaZipToBin -ZipPath $cudaTmp -DestBin $BinDir
                Remove-Item -LiteralPath $cudaTmp -Force -ErrorAction SilentlyContinue
            }

            if (Test-Path -LiteralPath $LlamaExe) {
                Write-Host "[OK] llama-server.exe basariyla bin\ klasorune kuruldu." -ForegroundColor Green
            } else {
                Write-Warning "Paket cikarildi ancak bin\llama-server.exe bulunamadi."
            }
        }
    } catch {
        Write-Warning "llama-server.exe otomatik indirilemedi ($_). LM Studio/Ollama ile devam edebilir veya bin\llama-server.exe dosyasini elle ekleyebilirsiniz."
    }
}

# 4. Masaustu ve Baslat Menusu kisayolu
Write-Host "`n[4/4] Masaustu ve Baslat Menusu kisayollari olusturuluyor..." -ForegroundColor Yellow
if (-not $SkipShortcut) {
    $shortcutScript = Join-Path $ProjectRoot "create_shortcut.ps1"
    & $shortcutScript -ProjectRoot $ProjectRoot
}

Write-Host "`n============================================================" -ForegroundColor Green
Write-Host "  REYAI kurulumu tamamlandi!                                " -ForegroundColor Green
Write-Host "  Masaustu ve Baslat Menusu 'REYAI' kisayollari hazir.      " -ForegroundColor Green
Write-Host "============================================================" -ForegroundColor Green

if (-not $NoPrompt) {
    $ans = Read-Host "`nREYAI simdi baslatilsin mi? (E/H)"
    if ($ans -match '^[EeYy]') {
        $vbs = Join-Path $ProjectRoot "Start_REYAI.vbs"
        Write-Host "REYAI baslatiliyor..." -ForegroundColor Cyan
        Start-Process -FilePath "wscript.exe" -ArgumentList "//B `"$vbs`"" -WorkingDirectory $ProjectRoot
    }
}

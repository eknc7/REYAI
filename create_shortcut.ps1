<#
.SYNOPSIS
    REYAI Masaustu ve Baslat Menusu kisayollarini olusturur (WScript.Shell).
.DESCRIPTION
    - ui\assets\brand\reyai.ico yoksa mevcut PNG/SVG marka ikonundan Python + Pillow ile otomatik uretir.
    - Desktop\REYAI.lnk ve Start Menu\Programs\REYAI.lnk kisayollarini olusturur.
    - Hedef: wscript.exe //B "Start_REYAI.vbs" (sifir CMD penceresi).
#>
[CmdletBinding()]
param(
    [string]$ProjectRoot = "",
    [string]$DesktopDir = "",
    [string]$StartMenuDir = ""
)

$ErrorActionPreference = "Stop"

if ([string]::IsNullOrWhiteSpace($ProjectRoot)) {
    $ProjectRoot = $PSScriptRoot
}
$ProjectRoot = (Resolve-Path -LiteralPath $ProjectRoot).Path
$VbsPath = Join-Path $ProjectRoot "Start_REYAI.vbs"
if (-not (Test-Path -LiteralPath $VbsPath)) {
    throw "Start_REYAI.vbs bulunamadi: $VbsPath"
}

function Resolve-PythonExe {
    param([string]$Root)
    $parentDir = Split-Path -Parent $Root
    $candidates = @(
        (Join-Path $Root ".venv\Scripts\python.exe"),
        (Join-Path $parentDir ".venv\Scripts\python.exe")
    )
    foreach ($c in $candidates) {
        if (Test-Path -LiteralPath $c) { return $c }
    }
    $cmd = Get-Command python -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    return $null
}

$BrandDir = Join-Path $ProjectRoot "ui\assets\brand"
$IcoPath = Join-Path $BrandDir "reyai.ico"

# Generate reyai.ico automatically from brand PNG/SVG using Python + Pillow if missing
if (-not (Test-Path -LiteralPath $IcoPath)) {
    $pyExe = Resolve-PythonExe -Root $ProjectRoot
    if ($pyExe) {
        $genScript = @'
import sys
from pathlib import Path
from PIL import Image, ImageDraw

brand_dir = Path(sys.argv[1])
ico_path = Path(sys.argv[2])
brand_dir.mkdir(parents=True, exist_ok=True)

img = None
png_candidates = sorted(brand_dir.glob("*.png"))
if png_candidates:
    img = Image.open(png_candidates[0]).convert("RGBA")

if img is None:
    svg_cand = brand_dir / "app_icon_obsidian_mor.svg"
    if svg_cand.is_file():
        try:
            import pymupdf as fitz
            doc = fitz.open(str(svg_cand))
            page = doc.load_page(0)
            pix = page.get_pixmap(alpha=True)
            img = Image.frombytes("RGBA", [pix.width, pix.height], pix.samples)
            doc.close()
        except Exception:
            img = None

if img is None:
    # Crisp Obsidian & Mor Reyhan vector fallback rendered via Pillow
    size = 256
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle([12, 12, size - 12, size - 12], radius=54, fill=(12, 13, 15, 255))
    draw.polygon([(112, 54), (72, 136), (112, 206), (132, 126)], fill=(255, 255, 255, 255))
    draw.polygon([(182, 92), (134, 148), (134, 206), (196, 158)], fill=(166, 120, 196, 255))

png_out = brand_dir / "reyai.png"
if not png_out.is_file():
    img.resize((512, 512), Image.Resampling.LANCZOS).save(png_out, format="PNG")

img.save(ico_path, format="ICO", sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
'@
        $tmpPy = Join-Path ([System.IO.Path]::GetTempPath()) ("reyai_gen_ico_" + [guid]::NewGuid().ToString("N") + ".py")
        try {
            Set-Content -LiteralPath $tmpPy -Value $genScript -Encoding UTF8
            & $pyExe $tmpPy $BrandDir $IcoPath
        } catch {
            Write-Warning "reyai.ico uretilemedi (varsayilan sistem ikonu kullanilacak): $_"
        } finally {
            Remove-Item -LiteralPath $tmpPy -Force -ErrorAction SilentlyContinue
        }
    }
}

$IconLocation = "%SystemRoot%\System32\shell32.dll,220"
if (Test-Path -LiteralPath $IcoPath) {
    $IconLocation = "$IcoPath,0"
}

if ([string]::IsNullOrWhiteSpace($DesktopDir)) {
    $DesktopDir = [Environment]::GetFolderPath("Desktop")
}
if ([string]::IsNullOrWhiteSpace($StartMenuDir)) {
    $StartMenuDir = [Environment]::GetFolderPath("Programs")
}

New-Item -ItemType Directory -Force -Path $DesktopDir | Out-Null
New-Item -ItemType Directory -Force -Path $StartMenuDir | Out-Null

$ws = New-Object -ComObject WScript.Shell
$targets = @(
    (Join-Path $DesktopDir "REYAI.lnk"),
    (Join-Path $StartMenuDir "REYAI.lnk")
)

foreach ($lnkPath in $targets) {
    $sc = $ws.CreateShortcut($lnkPath)
    $sc.TargetPath = "wscript.exe"
    $sc.Arguments = '//B "Start_REYAI.vbs"'
    $sc.WorkingDirectory = $ProjectRoot
    $sc.Description = "REYAI - Yerel Yapay Zeka, Belge (RAG) ve PC Asistani"
    $sc.IconLocation = $IconLocation
    $sc.WindowStyle = 7
    $sc.Save()
    Write-Host "[OK] Kisayol olusturuldu: $lnkPath"
}

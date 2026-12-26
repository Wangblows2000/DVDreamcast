# Builds dist\DVDreamcast-windows-x64.zip from this checkout (may be a \\wsl.localhost path).
#   powershell.exe -NoProfile -ExecutionPolicy Bypass -File packaging\build_windows.ps1
# Everything else (venv, downloads, source copy, output) stays in -BuildDir. Nothing is installed system-wide.
param(
    [string]$BuildDir = "$env:LOCALAPPDATA\DVDreamcast-build",
    [string]$Python = ""
)
$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$Root = Split-Path -Parent $PSScriptRoot
function Check { if ($LASTEXITCODE -ne 0) { throw "a step failed with exit code $LASTEXITCODE" } }
New-Item -ItemType Directory -Force "$BuildDir\dl" | Out-Null

$venvPy = "$BuildDir\venv\Scripts\python.exe"
if (-not (Test-Path $venvPy)) {
    if (-not $Python) {
        $Python = Get-ChildItem "$env:LOCALAPPDATA\Programs\Python\Python3*\python.exe", "$env:ProgramFiles\Python3*\python.exe" `
            -ErrorAction SilentlyContinue | Sort-Object { $_.Directory.Name } | Select-Object -Last 1 -ExpandProperty FullName
    }
    if (-not $Python) { throw "No Python 3.11+ found; pass -Python C:\path\to\python.exe" }
    & $Python -m venv "$BuildDir\venv"; Check
}
# find_spec, not import: a missing module must not print to stderr (fatal with $ErrorActionPreference=Stop)
$need = & $venvPy -c "from importlib.util import find_spec as f; print(all(map(f, ['numpy','PIL','PySide6','PyInstaller'])))"
if ($need -ne "True") {
    & $venvPy -m pip install -q --disable-pip-version-check --no-cache-dir --only-binary=:all: numpy Pillow PySide6-Essentials pyinstaller; Check
}

$ff = "$BuildDir\ffmpeg"
if (-not (Test-Path "$ff\bin\ffprobe.exe")) {
    $zip = "$BuildDir\dl\ffmpeg.zip"
    Invoke-WebRequest -UseBasicParsing -OutFile $zip `
        "https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/ffmpeg-n8.1-latest-win64-gpl-8.1.zip"
    New-Item -ItemType Directory -Force "$ff\bin" | Out-Null
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $z = [IO.Compression.ZipFile]::OpenRead($zip)
    foreach ($e in $z.Entries) {
        if ($e.FullName -match '/bin/(ffmpeg|ffprobe)\.exe$') {
            [IO.Compression.ZipFileExtensions]::ExtractToFile($e, "$ff\bin\$($e.Name)", $true)
        } elseif ($e.Name -eq "LICENSE.txt") {
            [IO.Compression.ZipFileExtensions]::ExtractToFile($e, "$ff\LICENSE.txt", $true)
        }
    }
    $z.Dispose()
    Remove-Item $zip
}

$src = "$BuildDir\src"
if (Test-Path $src) { Remove-Item -Recurse -Force $src }
New-Item -ItemType Directory -Force $src | Out-Null
foreach ($d in "dvdreamcast", "packaging") {
    robocopy "$Root\$d" "$src\$d" /E /XD __pycache__ /NFL /NDL /NJH /NJS /NP | Out-Null
    if ($LASTEXITCODE -ge 8) { throw "copying $d failed" }
}
Set-Location $BuildDir
& $venvPy "$src\packaging\assemble.py" --work "$BuildDir\out" --ffmpeg-bin "$ff\bin" --ffmpeg-license "$ff\LICENSE.txt" `
    --archive "$Root\dist\DVDreamcast-windows-x64.zip"; Check

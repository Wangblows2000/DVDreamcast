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
$src = "$BuildDir\src"
if (Test-Path $src) { Remove-Item -Recurse -Force $src }
New-Item -ItemType Directory -Force $src | Out-Null
foreach ($d in "dvdreamcast", "packaging", "docs") {
    robocopy "$Root\$d" "$src\$d" /E /XD __pycache__ /NFL /NDL /NJH /NJS /NP | Out-Null
    if ($LASTEXITCODE -ge 8) { throw "copying $d failed" }
}
Copy-Item "$Root\LICENSE", "$Root\README.md" $src

& $venvPy -m pip install -q --disable-pip-version-check --no-cache-dir --only-binary=:all: -r "$src\packaging\requirements.txt"; Check
# Pinned version, checked by SHA-256, without DVD libraries. Not $BuildDir\ffmpeg: that may be an older build with libdvdcss.
$ff = "$BuildDir\ffmpeg-new"
& $venvPy "$src\packaging\get_ffmpeg.py" $ff; Check

Set-Location $BuildDir
& $venvPy "$src\packaging\assemble.py" --work "$BuildDir\out" --ffmpeg $ff --archive "$Root\dist\DVDreamcast-windows-x64.zip"; Check

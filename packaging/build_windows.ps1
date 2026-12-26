# Make dist\DVDreamcast\ (a folder that runs without Python). Run on Windows.
#   $env:PYTHON           interpreter with the project's dependencies and pyinstaller (default "python")
#   $env:DVDC_FFMPEG_DIR  folder holding ffmpeg.exe to ship next to the program (else the user's ffmpeg is used).
#                         ffmpeg full builds are GPL: ship their licence and source offer with them.
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$py = if ($env:PYTHON) { $env:PYTHON } else { "python" }
Set-Location $root
if (-not (Test-Path dvdreamcast\data\player.bin)) { throw "dvdreamcast\data\player.bin is missing: build the player first." }
& $py -m PyInstaller --noconfirm --distpath dist --workpath build\pyinstaller packaging\dvdreamcast.spec
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed" }
if ($env:DVDC_FFMPEG_DIR) {
    New-Item -ItemType Directory -Force dist\DVDreamcast\ffmpeg | Out-Null
    Copy-Item (Join-Path $env:DVDC_FFMPEG_DIR "ffmpeg.exe") dist\DVDreamcast\ffmpeg\
}
& dist\DVDreamcast\dvdreamcast-cli.exe --version
if ($LASTEXITCODE -ne 0) { throw "The built program does not start" }
Write-Host "Done: $root\dist\DVDreamcast"

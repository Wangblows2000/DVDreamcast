#!/bin/sh
# Make dist/DVDreamcast/ (a folder that runs without Python). Run from anywhere.
#   PYTHON=...           interpreter with the project's dependencies and pyinstaller (default python3)
#   DVDC_FFMPEG_DIR=...  folder holding a static ffmpeg to ship next to the program (else the user's ffmpeg is used).
#                        ffmpeg full builds are GPL: ship their licence and source offer with them.
set -eu
root=$(cd "$(dirname "$0")/.." && pwd)
py=${PYTHON:-python3}
cd "$root"
[ -s dvdreamcast/data/player.bin ] || { echo "dvdreamcast/data/player.bin is missing: build the player first." >&2; exit 1; }
"$py" -m PyInstaller --noconfirm --distpath dist --workpath build/pyinstaller packaging/dvdreamcast.spec
if [ -n "${DVDC_FFMPEG_DIR:-}" ]; then
    mkdir -p dist/DVDreamcast/ffmpeg
    cp "$DVDC_FFMPEG_DIR/ffmpeg" dist/DVDreamcast/ffmpeg/
fi
dist/DVDreamcast/dvdreamcast-cli --version
echo "Done: $root/dist/DVDreamcast"

#!/usr/bin/env bash
# Builds dist/DVDreamcast-linux-x64.tar.gz. Usage: packaging/build_linux.sh
# Needs curl, apt-get (Debian/Ubuntu, no root) and the network on the first run; everything is cached in $CACHE.
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/.." && pwd)
CACHE=${CACHE:-$HOME/.cache/dvdreamcast}
mkdir -p "$CACHE"

# A portable Python (runs on old distributions), not the system one, so the package is not tied to this glibc.
PY_URL=https://github.com/astral-sh/python-build-standalone/releases/download/20261215/cpython-3.13.18%2B20261215-x86_64-unknown-linux-gnu-install_only_stripped.tar.gz
if [ ! -x "$CACHE/pbs/python/bin/python3" ]; then
    mkdir -p "$CACHE/pbs"
    curl -fL --retry 3 -o "$CACHE/pbs/python.tar.gz" "$PY_URL"
    tar -xzf "$CACHE/pbs/python.tar.gz" -C "$CACHE/pbs"
fi
VENV=$CACHE/venv-package
[ -x "$VENV/bin/python" ] || "$CACHE/pbs/python/bin/python3" -m venv "$VENV"
"$VENV/bin/python" -c 'import numpy, PIL, PySide6.QtWidgets, PyInstaller' 2>/dev/null ||
    "$VENV/bin/python" -m pip install --disable-pip-version-check -q numpy Pillow PySide6-Essentials pyinstaller

# X11 libraries Qt needs that many desktops do not have installed; bundled into the package.
# Two come from Ubuntu 22.04 so that they also load there.
XLIBS=$CACHE/xcblibs2
if [ ! -e "$XLIBS/.done" ]; then
    mkdir -p "$XLIBS/debs"
    (cd "$XLIBS/debs" && apt-get download libxcb-icccm4 libxcb-util1 libxcb-image0 libxcb-keysyms1 \
        libxcb-render-util0 libxcb-shape0 libxcb-xkb1)
    for p in universe/x/xcb-util-cursor/libxcb-cursor0_0.1.1-4ubuntu1 main/libx/libxkbcommon/libxkbcommon-x11-0_1.4.0-1; do
        curl -fL --retry 3 -o "$XLIBS/debs/${p##*/}_amd64.deb" "http://archive.ubuntu.com/ubuntu/pool/${p}_amd64.deb"
    done
    for d in "$XLIBS"/debs/*.deb; do dpkg-deb -x "$d" "$XLIBS/root"; done
    touch "$XLIBS/.done"
fi

FF=$CACHE/ffmpeg
if [ ! -x "$FF/bin/ffmpeg" ] || [ ! -x "$FF/bin/ffprobe" ]; then
    mkdir -p "$FF"
    curl -fL --retry 3 -o "$CACHE/ff.tar.xz" \
        https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/ffmpeg-n8.1-latest-linux64-gpl-8.1.tar.xz
    tar -xJf "$CACHE/ff.tar.xz" -C "$FF" --strip-components=1
fi

LD_LIBRARY_PATH="$XLIBS/root/usr/lib/x86_64-linux-gnu" "$VENV/bin/python" "$ROOT/packaging/assemble.py" \
    --work "$CACHE/package-linux" --ffmpeg-bin "$FF/bin" --ffmpeg-license "$FF/LICENSE.txt" \
    --archive "$ROOT/dist/DVDreamcast-linux-x64.tar.gz"

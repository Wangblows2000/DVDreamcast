# Building and testing

## Python program

Python 3.11 or newer. Dependencies (numpy, Pillow, PySide6) are in `pyproject.toml`. You also need ffmpeg.

```sh
python3 -m venv .venv
. .venv/bin/activate              # Windows: .venv\Scripts\activate
pip install -e ".[test]"
python -m dvdreamcast             # window
python -m dvdreamcast --help      # command line
```

Developed with Python 3.14 and PySide6 6.12 on Linux. Python 3.11 and Windows are targets; we did not confirm them for
this document.

`DVDC_FFMPEG` points to an ffmpeg program or its folder. `DVDC_CONFIG_DIR` moves the settings folder.

## Dreamcast player

You need [KallistiOS](https://github.com/KallistiOS/KallistiOS) with its `sh-elf` toolchain (developed with GCC 15.3).

```sh
. /opt/toolchains/kos/environ.sh
make -C player install
```

`install` builds `player/build/player.bin` and copies it to `dvdreamcast/data/player.bin`. The converter puts this file on
every disc. Without it, a build stops with an error.

Other targets:

| Command | Result |
|---|---|
| `make -C player` | `player.elf` and `player.bin` only |
| `make -C player test` | a player with a disc-change test hook, in `player/build/test`. Never ship it. |
| `make -C player assets` | remakes fonts and icons (`assets/assets.c`). Needs Pillow and the DejaVu fonts. |
| `make -C player clean` | removes `player/build` |

Decoder tools and tests are in `player/tests` (`Makefile.dec`).

## Packages

Build the player first. Each package must be built on its own system. The first run downloads a GPL build of ffmpeg
(from BtbN/FFmpeg-Builds) and missing Python packages.

```sh
packaging/build_linux.sh                                                            # Linux (bash)
powershell.exe -NoProfile -ExecutionPolicy Bypass -File packaging\build_windows.ps1   # Windows
```

| Script | Result | Notes |
|---|---|---|
| `build_linux.sh` | `dist/DVDreamcast-linux-x64.tar.gz` | needs Debian or Ubuntu (`apt-get download`, no root) and `curl`; downloads a portable Python; adds X11 libraries for Qt. Cache: `CACHE`, default `~/.cache/dvdreamcast` |
| `build_windows.ps1` | `dist\DVDreamcast-windows-x64.zip` | needs Python 3.11+ (`-Python`); works in `-BuildDir`, default `%LOCALAPPDATA%\DVDreamcast-build`; can build from a `\\wsl.localhost` path |

Both call `packaging/assemble.py`. It runs PyInstaller, adds `ffmpeg` and `ffprobe` with their licence, checks that
`dvdreamcast-cli --version` starts, and writes the archive. It only warns if the player binary is missing.

The archive holds one folder, `DVDreamcast/`, with `DVDreamcast` (window) and `dvdreamcast-cli`.
Because ffmpeg is included, you must follow its GPL terms when you pass a package on. See `LICENSE`.

## Tests

```sh
python -m pytest
```

Some tests are skipped when something is missing:

| Needed for | What |
|---|---|
| several media and analysis tests | ffmpeg |
| GUI tests | PySide6 (run offscreen) |
| real-disc analysis test | `DVDC_TEST_ISO` (default `~/nanacast.iso`, not in the repository) |
| comparison with KOS tools | KallistiOS `scramble` and `makeip` |
| image boot test (`tests/test_image_boot.py`) | Linux, KallistiOS, headless Flycast (HLE BIOS, full framebuffer emulation) |

`DVDC_SHOTS=folder` makes the GUI tests save screenshots.

`python tests/make_fixture.py OUTDIR` makes a small synthetic disc content without a DVD, for player and image tests.

## Emulator test tool

`tools/emu.py` runs a `.gdi`, `.cdi` or `.elf` file in a headless Flycast with a script of button presses. It saves the
serial log, screenshots and audio.

```sh
python tools/emu.py disc.gdi out --step "S 3000 s DVDC: ready" --step "press A" --step "P shot" --step X
```

It is a developer tool for Linux. The headless front end and the Flycast core are **not** part of this repository.
Set `DVDC_FLYCAST_FE` and `DVDC_FLYCAST_CORE` to their places. The script syntax is in the file header.
The player writes lines that start with `DVDC:` to the serial port.

# DVDreamcast

DVDreamcast is a desktop program. It converts a DVD-Video ISO image into a Sega Dreamcast disc image (GDI or CDI).
The disc starts by itself and works like a simple DVD player: menus, chapters, audio tracks, subtitles and resume.

The computer does the conversion. The Dreamcast only plays the result.

**Nothing has been tested on a real Dreamcast console or drive emulator.** See the status table below.

Copy-protected DVDs are not supported. The program does not remove copy protection.

## Quick start

1. Unpack the package for your computer:
   - Windows: `DVDreamcast-windows-x64.zip`
   - Linux: `DVDreamcast-linux-x64.tar.gz`
2. Keep all files together. The packages contain ffmpeg, so you do not need to install anything else.
3. Start `DVDreamcast` (`DVDreamcast.exe` on Windows).
4. Choose your DVD ISO. Keep or untick titles and tracks.
5. Pick the disc type:
   - **GDI** for optical drive emulators (such as GDEMU or MODE) and software emulators.
   - **CDI** to burn on an 80 minute CD-R.
6. Check the summary and build.
7. Put the GDI folder on your drive emulator, or burn the CDI file to a CD-R.

The full steps and the player controls are in the [user guide](docs/USER_GUIDE.md).

## Status

| Feature | Implemented | Seen in an emulator (Flycast) | Real hardware |
|---|---|---|---|
| GDI and CDI images boot and files can be read | yes | yes, automated test with a small test program | not tested |
| Player starts, shows menus, plays video and sound | yes | yes, in development runs | not tested |
| Chapters, seeking, track and subtitle switching | yes | not confirmed for this document | not tested |
| Resume positions on a memory card (VMU) | yes | not confirmed for this document | not tested |
| Multi-disc sets and disc change | yes | not confirmed for this document | not tested |
| 50 Hz display for PAL discs | yes | not confirmed for this document | not tested |
| Burning a CDI to CD-R and booting it | yes (image file only) | does not apply | not tested |

"Not confirmed" means that the author of this table did not see a test result. It does not mean that it failed.
Speed in an emulator is not the same as speed on a console.

## For developers

```sh
python3 -m venv .venv && . .venv/bin/activate
pip install -e ".[test]"
make -C player install      # needs KallistiOS
python -m dvdreamcast       # window; add arguments for the command line
python -m pytest
```

Command line: `dvdreamcast analyze | estimate | build | validate` (`dvdreamcast-cli` in the packages).
See [building](docs/BUILDING.md).

## Documents

- [User guide](docs/USER_GUIDE.md)
- [Limitations](docs/LIMITATIONS.md)
- [Building and testing](docs/BUILDING.md)
- [File formats](docs/FORMAT.md)
- [Architecture](docs/ARCHITECTURE.md), [assessment](docs/ASSESSMENT.md), [development log](docs/DEVLOG.md)
- [License](LICENSE)

# DVDreamcast

DVDreamcast is a desktop program. It converts a DVD-Video ISO image into a Sega Dreamcast disc image (GDI or CDI).
The disc starts by itself and works like a simple DVD player: menus, chapters, audio tracks, subtitles and resume.

The computer does the conversion. The Dreamcast only plays the result.

**On a real Dreamcast, CDI discs work. GDI discs made with version 1.0.0 did not start; the fix in 1.0.1 has only been tested in an emulator.**

Copy-protected DVDs are not supported. The program does not remove copy protection, and the packages contain no tool that does.

## Screenshots

| Choose what to keep | Choose the disc type |
|---|---|
| ![List of titles, sound tracks and subtitles](docs/images/gui_review.png) | ![Choice of GDI or CDI and of the quality](docs/images/gui_output.png) |
| **Check before building** | **Dark theme** |
| ![Size, changes and bit rates before the build](docs/images/gui_summary.png) | ![The review page in the dark theme](docs/images/gui_review_dark.png) |

The DVD in these pictures is made up.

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
6. Check the summary and build. The program raises the picture bit rate until the disc is full or the console's limit is
   reached. The rest is filler, so every image has the full size of its disc.
7. Put the GDI folder on your drive emulator, or burn the CDI file to a CD-R.

The full steps and the player controls are in the [user guide](docs/USER_GUIDE.md).

## Status

All results are from 26 December 2026. "Emulator" means Flycast with its built-in (HLE) BIOS and full framebuffer emulation.
**No console, no drive emulator and no burned CD-R has been tried.** Speed in an emulator is not speed on a console.

| Feature | Implemented | Result in the emulator | Real hardware |
|---|---|---|---|
| A whole DVD (24 min, PAL, 2 sound and 2 subtitle tracks, menus) as GDI and as CDI | yes | passed: menus, all chapters, sound and subtitle switch, end of film back to the menu | not tested |
| Made-up test DVDs, from ISO to playback | yes | five of five passed: US and European video, setup menus, extras, left-out titles, a CDI set of two discs | not tested |
| Player functions: pause, seeking, winding, repeat, title list, go to time, damaged discs | yes | passed (scripted tests), see note 1 | not tested |
| Picture and sound in step | yes | passed: less than 20 ms apart in the recorded output, note 1 | not tested |
| 50 Hz and VGA display | yes | passed, note 1 | not tested |
| Resume positions on a memory card (VMU) | yes | passed: save, resume, start over, note 1 | not tested |
| Changing discs in a set | yes | only simulated, with a test version of the player: a variable stands for the lid and the second disc | not tested |
| Using the whole disc (bit rate, filler) | yes | see [the log](docs/DEVLOG.md) | not tested |
| Burning a CDI to a CD-R | image file only | does not apply | not tested |

Note 1: `player/tests/run.py`. All cases that existed then passed, but spread over five runs between 21:46 and 22:19, while the
player was still being changed; 11 cases failed at first and passed in a later run. This was not one complete run with the
final player. Newer cases (`menuearly`, `subs`) are not covered.

| Program on the PC | Result |
|---|---|
| Linux | used for all results above |
| Windows package | converted a 90 second cut to a GDI and a CDI; both passed the check of the program, the GDI started in the emulator. The CDI from Windows was not started. |

### Final player and program, 26 December 2026, evening

- Tests of the PC program: 252 passed, 8 skipped (4 that only save screenshots, 4 format combinations that one other case covers).
- Player tests with the final player or a build that differs in one text: menus, chapters, seeking, winding, pause, stop,
  resume with and without a memory card, subtitle timing, 50 Hz proportions, damaged data, simulated disc change: passed.
- A second real DVD (7 titles, 60 animated menus, NTSC) as GDI: all 60 menus reachable with the right pictures and buttons, all
  7 titles start, no late or dropped pictures. That disc was made before the last changes to picture bitrate and disc filling.
- The VMU screen (disc, title, time, progress) was checked by its pixels in the emulator, not on a real memory card.
- Full-length conversions with the final program are recorded in [the log](docs/DEVLOG.md).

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
- [License](LICENSE) and [third-party software](dvdreamcast/data/licenses/THIRD-PARTY-NOTICES.txt). Every disc carries a boot
  sector that is partly Sega's code; [read this](dvdreamcast/data/licenses/makeip-LICENSE.txt) before you pass discs on.

# Engineering assessment (26 December 2026)

## Reference project: alex-free/video2dreamcastdisc 1.1.4
Two shell/batch scripts around other people's programs: ffmpeg (source -> 352x240 MPEG-1 + WAV), `adxencd` and `sfdmux`
(-> Sofdec .SFD), mkisofs + cdi4dc (-> CDI), cdrecord. Output: one file that starts by itself and plays once.

| Part | Use here | Why |
|---|---|---|
| Idea: MPEG-1 video from ffmpeg | kept | Sofdec video is MPEG-1; the format suits the console |
| 2800 kbit/s at 352x240, 396 kbit/s ADX | data point only | stated by that project, not measured by us |
| `SFD_Player` (1ST_READ.BIN, MOVIE.BIN, MANATEE.DRV) | not used | based on leaked Sega SDK code, no source, no menus/tracks/subtitles/seeking |
| adxencd, Sfdmux.dll | not used | from the leaked SDK / Sega's tools; Windows only (wine) |
| IP.BIN in the repo | not used | origin unclear; replaced by the BSD-licensed KallistiOS bootstrap |
| legaladx.c, scripts | not used | nothing left for them to do |
| mkisofs, cdi4dc, cdirip, cdrecord | replaced | own Python writers: no external programs, works on Windows |
| CDI only, 80 min disc, manual splitting | replaced | GDI and CDI, automatic planning and splitting |

So: the concept is reusable, the code is not. No file of that repository is shipped.

## Dependencies and licences
| Dependency | Licence | Shipped? |
|---|---|---|
| KallistiOS (kernel, makeip bootstrap) | BSD-style, attribution needed | linked into the player, bootstrap template; notices in `dvdreamcast/data/licenses/` |
| ffmpeg | LGPL/GPL | separate program, not linked |
| PySide6 (Qt) | LGPL v3 | dynamic, separate files in the packaged program |
| numpy, Pillow | BSD, HPND | yes |
| DejaVu Sans (player font) | Bitstream Vera licence | as bitmaps |

## Risks and answers
| Risk | Answer |
|---|---|
| SH-4 too slow for a good picture size | own decoder tuned for the CPU cache; sizes limited by measurement (docs/DECODER.md) |
| Emulator speed is not console speed | second emulator core with a cache model; margins; still marked "not tested on hardware" |
| Drive seeks (100-300 ms) | everything interleaved in one stream, several MB of read-ahead |
| DVD menu commands are a program, not a link list | the virtual machine is evaluated on the PC, all reachable states become a graph |
| Main feature is not always the longest title | classification with a visible reason; the user decides |
| CDI capacity | profiles, tracks chosen by the user, split at chapters with disc-change prompts |
| Copy-protected DVDs | detected and refused; no circumvention |

## Test levels
Unit tests (PC), decoder bit-comparison with ffmpeg (PC), scripted emulator runs with screenshots and serial log, cache-model
timing. Physical hardware: none available during development.

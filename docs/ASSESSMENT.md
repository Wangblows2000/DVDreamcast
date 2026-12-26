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
| IP.BIN in the repo | not used | origin unclear; replaced by the KallistiOS template (see below: not free in every part) |
| legaladx.c, scripts | not used | nothing left for them to do |
| mkisofs, cdi4dc, cdirip, cdrecord | replaced | own Python writers: no external programs, works on Windows |
| CDI only, 80 min disc, manual splitting | replaced | GDI and CDI, automatic planning and splitting |

So: the concept is reusable, the code is not. No file of that repository is shipped.

## Dependencies and licences
| Dependency | Licence | Shipped? |
|---|---|---|
| KallistiOS (kernel and libraries) | BSD-style, attribution needed | linked into the player; notices in `dvdreamcast/data/licenses/` |
| KallistiOS boot sector template `ip.tmpl` | from 0x6000: BSD. Below: boot code and licence screen with Sega's notices, **no free licence** | on every disc, unchanged |
| ffmpeg | GPL v3 builds | separate program, not linked; builds without DVD libraries |
| PySide6 (Qt) | LGPL v3 | dynamic, separate files in the packaged program |
| numpy, Pillow | BSD, HPND | yes |
| DejaVu Sans (player font) | Bitstream Vera licence | as bitmaps |

**Boot sector.** KallistiOS says that its template uses "the minimum code that can't be removed/altered in any way". Its second
template, `ipalt.tmpl`, has the same first 24 KB, and Sega's AIP library after that, so it is no alternative. No free replacement
for the first part is known to us, and we did not test a disc without it. The template stays as it is; the notices say what it is.

**ffmpeg.** The builds of BtbN/FFmpeg-Builds contain libdvdcss, a decryption library. The project must not contain tools against
copy protection, so the packages use other builds. `packaging/assemble.py` stops when it finds a DVD library in ffmpeg.

## Risks and answers
| Risk | Answer |
|---|---|
| SH-4 too slow for a good picture size | own decoder tuned for the CPU cache; sizes limited by measurement (figures in `dvdreamcast/media/limits.py`) |
| Emulator speed is not console speed | second emulator core with a cache model; margins; still marked "not tested on hardware" |
| Drive seeks (100-300 ms) | everything interleaved in one stream, several MB of read-ahead |
| DVD menu commands are a program, not a link list | the virtual machine is evaluated on the PC, all reachable states become a graph |
| Main feature is not always the longest title | classification with a visible reason; the user decides |
| CDI capacity | bit rate chosen to fill the disc, profiles, tracks chosen by the user, split at chapters with disc-change prompts |
| Copy-protected DVDs | detected and refused; no circumvention |

## Test levels
Unit tests (PC), decoder bit-comparison with ffmpeg (PC), scripted emulator runs with screenshots and serial log, cache-model
timing. Physical hardware: none available during development.

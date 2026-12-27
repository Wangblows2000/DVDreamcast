# Development log
## 2026-12-26
- Reference repo inspected (docs/ASSESSMENT.md). Contracts fixed first: dcfmt.h (disc), model.py (project), results.py.
- Target repository github.com/Wangblows2000/DVDreamcast answers 404 without a login and this machine has no GitHub credentials:
  all work is committed locally, nothing pushed.
- `sudo` needs a password here, so everything is installed per user (ffmpeg static build, Python venv in ~/.cache/dvdreamcast).
- Test disc: PAL 4:3 720x576 progressive title (23:38, 2 AC3, 2 subtitle tracks, 5 chapters) with NTSC menus.
- First complete chain (90 s cut) at 21:28: the C version of the decoder's IDCT took 69 % of the time (57 ms per 512x384 picture in the
  emulator), pictures were torn when frames were dropped. After the assembly IDCT and the row-wise upload: 14-16 ms, none dropped or late.
- Cache-model emulator: 640x480 costs 42 ms per picture on the test film, more than the 40 ms available at 25 pictures/s. The size limit
  therefore stays 512x384 at 25 pictures/s (about 27 ms if scaled by area).
- Full test disc as GDI: 820 s build on a busy 8-core PC, 428 MB. Emulator (HLE BIOS, full framebuffer emulation): menus, all five
  chapters, audio and subtitle switch, end of film back to the menu.
- Rule: all emulator runs use the HLE BIOS and full framebuffer emulation; tools/emu.py refuses anything else.

### Full-length results at the end of the day
| Disc | Content | Picture | Checks |
|---|---|---|---|
| nanacast GDI (maximum quality) | 467 MB, image filled to the full disc | 512x384, 1822 kbit/s | 22 of 22 |
| nanacast CDI | 467 MB, filled to 80 minutes | 512x384, 1822 kbit/s | 22 of 22 |
| bonusdisc CDI (7 titles, 60 menus, 3.86 GB DVD) | 666 MB, filled to 80 minutes, 40 min on a busy PC | 448x336 / 448x256, 342 to 1170 kbit/s | 292 of 292 |

- The nanacast GDI ran from the menu to the end of the film without a break in the emulator (HLE BIOS, full framebuffer emulation):
  35,461 pictures shown, 0 late, 0 dropped, 0 sound gaps, then back to the menu. That was with the player before the compact controls.
- After that the three images got the last player and the disc title "<ISO name> DVDreamcast"; the converted media were not touched.
- 6.12 GB DVD (1:58, made for the test): planned as one GDI, 98.9 % full, 496x368, 483 kbit/s with everything kept, 742 kbit/s at 512x384
  with one audio track less. The full build was stopped for lack of time (picture pass 1 of 2). A piece of 2:40 with the same settings
  reached 494 of 494 kbit/s and played with 0 late or dropped pictures. A complete two-hour image has not been built.
- Volume: the menu's tone measured 1.50 times as loud at 150 % as at 100 %, silent at 0 %.
- Open: a title's audio tracks are converted one after the other; doing it in parallel would shorten builds.
- Not tested: a real console, a drive emulator, a burned CD-R, a set of several discs from a real DVD, live-action film.
- Last player: 44 of 44 player test cases passed. Both packaged programs made a short disc that validates and starts in the emulator.
- Known: when a build has to encode again to hit the size, the program's remaining time ("About 30 seconds left") is far too low.

## 2026-12-27: version 1.0.1
- First report from a real console: CDI discs work, GDI discs fall back to the BIOS. The emulator runs with the HLE BIOS could not show this.
- Two faults in the GDI writer: the player program was at the start of track 3, but a console loads it only from the end of the last data
  track of a GD-ROM (README of GDIBuilder; not so for CD-R); and the image file had the disc's name, while GDEMU only takes "disc.gdi" and
  8.3 names. The validator now checks both. The boot sector and the player program were right: the program in the GDI is byte for byte the
  one in the CDI before scrambling.
- Not confirmed on a console yet.

## 2026-12-27: version 1.0.2
- User report: a build of a real DVD (13 titles, NTSC film) stopped with "Invalid pts (0) <= last (9)". Its first GOP has no colour
  description, the following ones have. ffmpeg restarts the filters at such a change, the `fps` filter then counts from 0 again.
  Reproduced with that DVD and both packaged ffmpeg versions (7.0.2 and 9.1). `-reinit_filter 0`, as the sound already had it.
- The same restart stopped titles whose picture size changes (720 / 704 / 352), and made the analysis lose its interlacing counts and
  crop detection. Deinterlacers need one size: `scale=iw:ih` in front of them, which passes unchanged pictures through bit by bit.
- UDF 2.x images without ISO9660 whose folders are stored inside extended file entries were not recognised.

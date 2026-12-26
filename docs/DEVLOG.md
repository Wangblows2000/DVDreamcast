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

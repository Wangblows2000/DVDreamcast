# The Dreamcast player

`player/` holds the program that every disc starts with. It is the same binary for all discs: it reads `PROJECT.DCM` and
the media files named there ([FORMAT.md](FORMAT.md)). C, KallistiOS. The controls are in the
[user guide](USER_GUIDE.md#player-controls).

## Build

```sh
. /opt/toolchains/kos/environ.sh   # the environ.sh of your own KallistiOS installation, see BUILDING.md
make -C player              # build/player.elf, build/player.bin
make -C player install      # copies player.bin to dvdreamcast/data/
make -C player test         # build/test/: with the disc-change test hook, never shipped
make -C player assets       # font and icons again (Python with Pillow, DejaVu fonts)
```

`make` does not notice a changed `DEF=`; run `make clean` first. The fonts and icons come from `assets/gen_assets.py`;
the DejaVu licence is in `assets/LICENSE-DejaVu.txt`.

## Source files

| File | Task |
|---|---|
| `main.c` | Input, menu graph, title playback, control panel, dialogs, main loop |
| `engine.c` | Reader and decoder threads, picture queue, clock, winding, subtitles, statistics |
| `audio.c` | Two looped AICA channels, IMA ADPCM, cross-fades, exact sample position |
| `gfx.c`, `yuvrow.c` | PVR scenes, 4 bpp textures, text, 50/60 Hz; keeps scenes and YUV conversion apart |
| `disc.c` | Drive, ISO 9660 root directory, DMA reads with retries, lid |
| `manifest.c` | Loads `PROJECT.DCM` and checks every index before use |
| `save.c` | Memory card file |
| `ui.c`, `log.c` | On-screen elements; serial log |
| `m1v.c`, `m1v_sh4.S`, `yuv.c` | MPEG-1 video decoder and YUV upload |

## How it works

- **On-screen text** uses the font in the console's own ROM (12 x 24, read once at the start, log line `font rom`). It is not part
  of this program or of the disc. If it cannot be read, the built-in DejaVu Sans is used (`font built in`). Panels, colours and
  icons are drawn by the player; nothing is copied from the console's menus.
- **Time** is counted in audio samples. While a title plays, the position of the AICA channel is the clock; pictures
  follow it. A stream without sound plays silence, so the same clock is used.
- **Reading:** a thread fills a 6.5 MB ring with chunks. A seek empties the ring, finds the chunk in the index and fills up
  again before sound and picture start together.
- **Pictures:** a thread decodes ahead into six picture buffers in video memory. At each field the newest picture that is
  due is shown. Late B pictures are skipped.
- **Track change:** the sound ring is written again from the present position with the new track, with a short cross-fade.
  The video is not touched.
- **Short menu loops** stay in memory, so the repeat needs no disc access.
- **Damaged chunks** are left out: silence and the last picture, then the film goes on.
- **Drive:** when the ring is full, the drive rests until 1.5 MB are free, or until only 4 s are buffered.
- **Menu pictures:** `MENUS.DCI` up to 1.5 MB stays in RAM. Of a larger file only the sectors of the present menu are read.
- **50 Hz:** the PVR can draw 480 lines, a PAL screen has 576. The picture keeps its proportions (everything is drawn 11/12 as
  wide), so it is a little smaller, with a border on all sides. At 60 Hz it fills the screen.
- **Memory card:** one position per project. An extra (`kind`) never replaces the position in a main title. The card is
  written only while there is no sound, because it blocks the main thread for about a second.
- **YUV conversion:** the start of a PVR render resets the YUV converter. Each macroblock row is therefore a separate
  conversion under a lock that is shared with the scene (`yuvrow.c`, joined to the decoder with `--wrap` at link time).

## Serial log

One event per line, each starting with `DVDC: `. Numbers of nodes, menus, titles, chapters, buttons and tracks count
from 0, as in the manifest. Node -1 means the built-in title list.

| Line | Meaning |
|---|---|
| `ready` | Disc accepted |
| `format DVDCFMT <major>.<minor>` | Format version of the player |
| `node <i> menu <m>`, `node <i> play title <t> chapter <c>`, `node <i> resume title <t>` | Node entered |
| `button <b>` | Menu button activated |
| `audio <i> <lang>`, `audio off`, `sub <i> <lang>`, `sub off` | Track in use |
| `chapter <c>`, `seek <ms>`, `scan <speed>`, `pause`, `resume`, `stop <ms>`, `end` | Playback |
| `stats shown <n> late <n> dropped <n> underruns <n> av_ms <mean> <max> dec_ms <avg> <max>` | Every 10 s and at the end |
| `scan shown <n> in <ms> ms` | Pictures shown while winding |
| `sub show <start ms> at <ms>`, `sub hide <start ms> at <ms>` | Only in the test build: a subtitle appeared or went, and the title time then |
| `buffering` | The disc was too slow; playback waits and goes on |
| `volume <percent>`, `title list`, `repeat <n>`, `shape 4:3`, `shape 16:9`, `display <n> Hz`, `ask <title>` | Screens and settings |
| `insert disc <n>`, `wrong disc <n>`, `disc <n> ok`, `disc removed`, `read retry <n> sector <lba>` | Drive |
| `save ok`, `save failed`, `save none` | Memory card |
| `ram ...` | Memory in use at the start |
| `error <text>` | The text shown on screen |
| `exit` | Back to the BIOS |

`av_ms` is the distance between a picture's time and the moment it is shown, computed by the player itself.
For a measurement from outside, use `tests/avsync.py`.

## Tests

`player/tests/run.py [CASE]...` makes small discs (`mkdisc.py`), runs them in the emulator with scripted input and checks
the log. Pictures of each run stay in the run directory. `avsync.py` compares a white flash in the picture with a beep in
the recorded sound. `PLAYER=`, `PLAYER_TEST=` and `OUT=` select other binaries and another output directory. 
The cases `swap`, `subs` and `forced` need `make test`. In `swap` a variable in RAM stands for the lid and the second disc.
`subs` compares the times of subtitles in the log and in the recorded pictures with the times in the stream.

## Limits

- Tested in an emulator only, not on a console. Reading speed, drive noise during seeks, real lid changes and the picture
  on a real television have not been checked.
- Winding shows single I pictures without sound.
- The largest chunk must fit the ring; the converter keeps to the limits in `dcfmt.h`.

# The Dreamcast player

`player/` holds the program that every disc starts with. It is the same binary for all discs: it reads `PROJECT.DCM` and
the media files named there ([FORMAT.md](FORMAT.md)). C, KallistiOS. The controls are in the
[user guide](USER_GUIDE.md#player-controls).

## Build

```sh
export SATURNCAST_HOME=/opt; . /opt/toolchains/kos/environ.sh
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
| `m1v.c`, `m1v_sh4.S`, `yuv.c`, `yuv_sh4.S` | MPEG-1 video decoder and YUV upload |

## How it works

- **Time** is counted in audio samples. While a title plays, the position of the AICA channel is the clock; pictures
  follow it. A stream without sound plays silence, so the same clock is used.
- **Reading:** a thread fills a 6.5 MB ring with chunks. A seek empties the ring, finds the chunk in the index and fills up
  again before sound and picture start together.
- **Pictures:** a thread decodes ahead into six picture buffers in video memory. At each field the newest picture that is
  due is shown. Late B pictures are skipped.
- **Track change:** the sound ring is written again from the present position with the new track, with a short cross-fade.
  The video is not touched.
- **Short menu loops** stay in memory, so the repeat needs no disc access.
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
| `buffering` | The disc was too slow; playback waits and goes on |
| `title list`, `repeat <n>`, `shape 4:3`, `shape 16:9`, `display <n> Hz`, `ask <title>` | Screens and settings |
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
the recorded sound. The case `swap` needs `make test`: a variable in RAM stands for the lid and the second disc.

## Limits

- Tested in an emulator only, not on a console. Reading speed, drive noise during seeks, real lid changes and the picture
  on a real television have not been checked.
- Winding shows single I pictures without sound.
- The largest chunk must fit the ring; the converter keeps to the limits in `dcfmt.h`.
